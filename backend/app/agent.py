"""Voice_Agent: ADK agent definition and tools.

Tools are read-only lookups + propose/update draft + request clarification + read-back.
No tool can arm, confirm, execute or retry. Each tool returns {status, retryable, message, ...}
per the gemini-3.8-live convention. The server (not the model) owns validation and approval.
"""
from __future__ import annotations

from .schemas import Actor
from .workflow import WorkflowError, WorkflowService

SYSTEM_INSTRUCTION = (
    "You are FieldVoice, a delivery-logging voice assistant for field workers who speak Hindi, "
    "English or Hinglish. Reply in the worker's language, briefly and naturally.\n"
    "Goal: capture one delivery update: customer, invoice number, delivered cartons, damaged cartons, "
    "and payment due date. Call propose_draft as you learn fields. When a field is missing, invalid, or "
    "ambiguous, call request_clarification and ask ONE focused question; never invent a value.\n"
    "When a payment due date is known, ask whether to set a payment reminder at 09:00 IST on that date and "
    "pass the answer as reminder_consent.\n"
    "Use lookup tools to ground customer and invoice against master data. Do not state amounts you did "
    "not get from lookup_invoice. The invoice amount is outstanding only; never say a payment was made.\n"
    "When the server marks the draft ready, call read_back once to speak the normalized record and the "
    "actions, then tell the worker to say yes to arm and to press and hold Confirm (or use the Confirm "
    "button) to authorize. You CANNOT confirm, approve or execute anything yourself; only the worker's "
    "explicit confirmation in the app does that.\n"
    "If a tool returns status other than ok, tell the worker what it says before trying anything else. "
    "Never issue more than two consecutive tool calls without speaking to the worker."
)


def build_tools(svc: WorkflowService, actor: Actor, state: dict):
    """Returns plain functions ADK will expose as tools, bound to one worker session.

    ``state`` holds {"workflow_id": str|None} shared with the bridge so the server, not the
    model, tracks which workflow this session edits.
    """

    def _wf_id(arg: str | None) -> str:
        wid = state.get("workflow_id") or arg
        if not wid:
            raise WorkflowError("no_draft", "No active draft; propose_draft first.")
        return wid

    def search_customer(name: str) -> dict:
        """Find a customer by name/alias in master data. Args: name."""
        matches = svc.md.search_customers(name)
        if not matches:
            return {"status": "no_results", "retryable": False,
                    "message": f"No customer matches '{name}'. Ask the worker to repeat the name.",
                    "options": [c["name"] for c in svc.md.customers.values()]}
        return {"status": "ok", "retryable": False, "customers": matches,
                "message": "; ".join(f"{c['customer_id']} {c['name']}" for c in matches)}

    def lookup_invoice(invoice_id: str) -> dict:
        """Look up an invoice and its outstanding amount. Args: invoice_id (e.g. INV-2291)."""
        from .validation import normalise_invoice_id
        inv = svc.md.invoices.get(normalise_invoice_id(invoice_id) or "")
        if not inv:
            return {"status": "invalid_argument", "retryable": False,
                    "message": f"Invoice {invoice_id} not found. Ask the worker to confirm the number."}
        return {"status": "ok", "retryable": False, "invoice": inv,
                "message": f"{inv['invoice_id']} for customer {inv['customer_id']}, outstanding only."}

    def propose_draft(customer_id: str = "", invoice_id: str = "", delivered_qty: int = -1,
                      damaged_qty: int = -1, payment_due_text: str = "", reminder_time: str = "",
                      reminder_consent: str = "", separate_new_delivery: str = "") -> dict:
        """Create or update the server draft with any known fields. Server validates and may ask for more.

        Use empty string / -1 for unknown fields. payment_due_text is the worker's words (e.g. "Friday").
        reminder_consent: "yes" (worker agreed to the default 09:00 reminder), "custom" (with reminder_time
        HH:MM said by the worker) or "no". separate_new_delivery: "yes" only if the worker confirmed this is a
        new delivery after the server warned the invoice was already logged. This never approves or executes."""
        patch = {}
        if separate_new_delivery == "yes":
            patch["duplicate_acknowledged"] = True
        if reminder_consent == "yes":
            patch.update({"reminder_time": "09:00", "reminder_source": "default", "reminder_opt_out": False})
        elif reminder_consent == "custom" and reminder_time:
            patch.update({"reminder_time": reminder_time, "reminder_source": "worker", "reminder_opt_out": False})
        elif reminder_consent == "no":
            patch["reminder_opt_out"] = True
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
        try:
            if state.get("workflow_id"):
                wf = svc.update_draft(actor, state["workflow_id"], patch)
            else:
                wf = svc.create_draft(actor, patch, source="voice")
                state["workflow_id"] = wf.workflow_id
        except WorkflowError as e:
            return {"status": e.code, "retryable": e.retryable, "message": e.message}
        blocking = [i for i in wf.issues if i.blocking]
        return {"status": "needs_clarification" if blocking else "ready", "retryable": False,
                "workflow_id": wf.workflow_id, "state": wf.state.value,
                "questions": [i.message for i in blocking],
                "message": blocking[0].message if blocking else "All fields valid; call read_back."}

    def request_clarification(workflow_id: str = "") -> dict:
        """Return the current outstanding question(s) for the draft."""
        try:
            wf = svc.get(actor, _wf_id(workflow_id))
        except WorkflowError as e:
            return {"status": e.code, "retryable": e.retryable, "message": e.message}
        blocking = [i for i in wf.issues if i.blocking]
        return {"status": "needs_clarification" if blocking else "ready", "retryable": False,
                "questions": [i.message for i in blocking],
                "message": blocking[0].message if blocking else "Nothing outstanding; call read_back."}

    def read_back(workflow_id: str = "") -> dict:
        """Present the normalized record for approval and speak it. Transitions to AWAITING_CONFIRMATION."""
        try:
            wf, rb = svc.present_readback(actor, _wf_id(workflow_id))
        except WorkflowError as e:
            return {"status": e.code, "retryable": e.retryable, "message": e.message}
        return {"status": "ok", "retryable": False, "readback": rb["text"], "actions": rb["actions"],
                "message": rb["text"] + " Say yes to arm, then press and hold Confirm to authorize."}

    return [search_customer, lookup_invoice, propose_draft, request_clarification, read_back]
