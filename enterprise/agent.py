"""Draft-capable, execution-restricted FieldVoice Enterprise adapter (ADK agent).

Deployed to Agent Runtime (Agent Engine) and registered in a Gemini Enterprise app.
Its tools call ONLY the FieldVoice backend /internal/enterprise/* API with the adapter
service account's Google-signed OIDC ID token, forwarding the end-user email that Agent
Runtime / Gemini Enterprise provides in the invocation context (never a model-authored id).
It can create and edit unconfirmed drafts and read status/receipts; it cannot approve,
execute, retry or write business systems. Approval and execution happen only in the PWA.
"""
from __future__ import annotations

import os

import google.auth.transport.requests
import google.oauth2.id_token
import requests
from google.adk.agents import Agent

BACKEND_BASE = os.environ.get("FV_BACKEND_BASE", "")
INTERNAL_AUDIENCE = os.environ.get("INTERNAL_AUDIENCE", BACKEND_BASE)
TIMEOUT = 20

SYSTEM_INSTRUCTION = (
    "You are the FieldVoice assistant inside Gemini Enterprise. You help an authenticated field "
    "worker look up customers and invoices and prepare a delivery draft. You cannot approve, execute, "
    "update ledgers, create claims or set reminders. After preparing a draft, give the worker the PWA "
    "link and tell them to open it to read back and confirm, because approval and execution happen only "
    "in the FieldVoice app. When you present a receipt, for every action that has a scheduled_display value "
    "(for example a SUCCEEDED set_reminder), always state that scheduled date, local time and timezone exactly as "
    "given in scheduled_display. Always report a tool's status message. Never issue more than two consecutive "
    "tool calls without replying to the worker."
)


def _identity_diag(tool_context) -> None:
    """Log WHERE the platform put the end-user identity, redacted (domain + hash prefix only)."""
    import hashlib
    import json as _json

    def red(v):
        s = str(v)
        return {"has_at": "@" in s, "domain": s.split("@")[-1] if "@" in s else None,
                "sha8": hashlib.sha256(s.encode()).hexdigest()[:8], "len": len(s)}
    try:
        raw_state = getattr(tool_context, "state", None)
        # ADK State has no keys(); dict(State) raises ValueError when it is non-empty (seen 14:43:50Z).
        state = raw_state.to_dict() if hasattr(raw_state, "to_dict") else dict(raw_state or {})
        print(_json.dumps({"fv_identity_diag": {
            "user_id": red(getattr(tool_context, "user_id", None)),
            "session_id_present": bool(getattr(getattr(tool_context, "_invocation_context", None), "session", None)),
            "state_keys": sorted(k for k in state.keys())[:20],
        }}), flush=True)
    except Exception as e:  # diagnostics must never break a tool
        print(_json.dumps({"fv_identity_diag_error": type(e).__name__}), flush=True)


def _end_user_email(tool_context=None) -> str:
    """Trusted end-user identity: ONLY the platform-supplied ADK `user_id` (ToolContext.user_id ->
    invocation_context.user_id -> session.user_id), which Gemini Enterprise sets to the signed-in
    user's email. Session state, prompt text and tool arguments are never used. No fallback."""
    if tool_context is None:
        return ""
    _identity_diag(tool_context)
    uid = str(getattr(tool_context, "user_id", "") or "").strip().lower()
    return uid if "@" in uid and " " not in uid and len(uid) <= 254 else ""


def _call(path: str, body: dict, tool_context=None) -> dict:
    # Read config at call time: module globals are frozen when the agent is pickled for deploy.
    backend = os.environ.get("FV_BACKEND_BASE", "")
    audience = os.environ.get("INTERNAL_AUDIENCE", backend)
    if not backend:
        return {"status": "config_error", "retryable": False, "message": "FV_BACKEND_BASE not set"}
    email = _end_user_email(tool_context)
    if not email:
        return {"status": "forbidden", "retryable": False,
                "message": "No authenticated end-user identity available from the platform context."}
    try:
        token = google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), audience)
    except Exception as e:
        return {"status": "auth_error", "retryable": False, "message": f"cannot mint OIDC token ({type(e).__name__})"}
    try:
        r = requests.post(f"{backend}{path}", json=body,
                          headers={"Authorization": f"Bearer {token}", "X-FV-Enterprise-User": email},
                          timeout=TIMEOUT)
    except requests.RequestException as e:
        return {"status": "backend_unreachable", "retryable": True, "message": str(e)[:200]}
    try:
        data = r.json()
    except ValueError:
        return {"status": "backend_error", "retryable": r.status_code >= 500, "message": f"http {r.status_code}"}
    if not r.ok:
        detail = data.get("detail") if isinstance(data, dict) else None
        return {"status": "denied" if r.status_code in (401, 403) else "error", "retryable": r.status_code >= 500,
                "http_status": r.status_code, "message": str(detail)[:300]}
    if isinstance(data, dict) and "status" not in data:
        data["status"] = "ok"
    return data


def search_customers(query: str, tool_context=None) -> dict:
    """Search FieldVoice customers by name. Args: query."""
    return _call("/internal/enterprise/search_customers", {"query": query}, tool_context)


def lookup_invoice(invoice_id: str = "", customer_id: str = "", tool_context=None) -> dict:
    """Look up an invoice by invoice_id, or list open invoices by customer_id."""
    return _call("/internal/enterprise/lookup_invoice", {"invoice_id": invoice_id, "customer_id": customer_id},
                 tool_context)


def get_context(workflow_id: str, tool_context=None) -> dict:
    """Get business context/summary for an existing workflow."""
    return _call("/internal/enterprise/get_context", {"workflow_id": workflow_id}, tool_context)


def create_draft(customer_id: str = "", invoice_id: str = "", delivered_qty: int = -1, damaged_qty: int = -1,
                 payment_due_text: str = "", tool_context=None) -> dict:
    """Create an UNCONFIRMED delivery draft. Does not approve or execute anything."""
    patch = {}
    if customer_id:
        patch["customer_id"] = customer_id
    if invoice_id:
        patch["invoice_id"] = invoice_id
    if delivered_qty >= 0:
        patch["delivered_qty"] = delivered_qty
    if damaged_qty >= 0:
        patch["damaged_qty"] = damaged_qty
    if payment_due_text:
        patch["payment_due_text"] = payment_due_text
    return _call("/internal/enterprise/create_draft", {"patch": patch}, tool_context)


def update_draft(workflow_id: str, customer_id: str = "", invoice_id: str = "", delivered_qty: int = -1,
                 damaged_qty: int = -1, payment_due_text: str = "", tool_context=None) -> dict:
    """Update an UNCONFIRMED draft's fields."""
    patch = {}
    for k, v, ok in [("customer_id", customer_id, bool(customer_id)), ("invoice_id", invoice_id, bool(invoice_id)),
                     ("delivered_qty", delivered_qty, delivered_qty >= 0), ("damaged_qty", damaged_qty, damaged_qty >= 0),
                     ("payment_due_text", payment_due_text, bool(payment_due_text))]:
        if ok:
            patch[k] = v
    return _call("/internal/enterprise/update_draft", {"workflow_id": workflow_id, "patch": patch}, tool_context)


def get_status(workflow_id: str, tool_context=None) -> dict:
    """Get the current workflow state."""
    return _call("/internal/enterprise/get_status", {"workflow_id": workflow_id}, tool_context)


def get_receipt(workflow_id: str, tool_context=None) -> dict:
    """Get the per-action execution receipt for a workflow."""
    return _call("/internal/enterprise/get_receipt", {"workflow_id": workflow_id}, tool_context)


def get_pwa_link(workflow_id: str, tool_context=None) -> dict:
    """Get the authenticated PWA deep link where the worker approves and executes."""
    return _call("/internal/enterprise/get_pwa_link", {"workflow_id": workflow_id}, tool_context)


root_agent = Agent(
    name="fieldvoice_enterprise",
    model=os.environ.get("ADAPTER_MODEL", "gemini-3.8-flash"),
    instruction=SYSTEM_INSTRUCTION,
    tools=[search_customers, lookup_invoice, get_context, create_draft, update_draft, get_status, get_receipt,
           get_pwa_link],
)
