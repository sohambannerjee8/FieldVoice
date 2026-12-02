"""Draft-capable, execution-restricted Enterprise internal API.

This router physically exposes ONLY read + draft operations. There is no approve,
execute, retry, ledger, claim or reminder handler here. The adapter SA holds no
business-write IAM. Identity comes from the adapter SA OIDC token plus the trusted
end-user identity the adapter forwards from platform invocation context (never from
a model tool argument).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..schemas import Role, Workflow
from ..workflow import WorkflowError
from .models import DraftPatch


class EntDraftBody(BaseModel):
    patch: DraftPatch = DraftPatch()


class EntUpdateBody(BaseModel):
    workflow_id: str
    patch: DraftPatch
    expected_version: int | None = None


class EntLookupBody(BaseModel):
    query: str | None = None
    customer_id: str | None = None
    invoice_id: str | None = None
    workflow_id: str | None = None


def _ok(fn):
    try:
        return fn()
    except WorkflowError as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message}) from e


def build_enterprise_router(c) -> APIRouter:
    r = APIRouter(prefix="/internal/enterprise")

    def actor(request: Request):
        return c.auth.enterprise_actor(request)

    def _summary(wf: Workflow) -> dict:
        return {"workflow_id": wf.workflow_id, "state": wf.state.value, "version": wf.version,
                "customer_display": wf.customer_display, "invoice_id": wf.fields.invoice_id,
                "delivered_qty": wf.fields.delivered_qty, "damaged_qty": wf.fields.damaged_qty,
                "issues": [i.model_dump() for i in wf.issues], "actions": [a.value for a in wf.action_types],
                "note": "Approval and execution happen only in the FieldVoice PWA by the worker."}

    @r.post("/search_customers")
    def search_customers(body: EntLookupBody, a=Depends(actor)):
        return {"customers": c.md.search_customers(body.query or "")}

    @r.post("/lookup_invoice")
    def lookup_invoice(body: EntLookupBody, a=Depends(actor)):
        if body.invoice_id:
            inv = c.md.invoices.get(body.invoice_id)
            return {"invoice": inv, "status": "ok" if inv else "no_results", "retryable": False,
                    "message": "found" if inv else f"No invoice {body.invoice_id}."}
        if body.customer_id:
            return {"invoices": c.md.open_invoices(body.customer_id), "status": "ok", "retryable": False,
                    "message": "open invoices"}
        return {"status": "invalid_argument", "retryable": False, "message": "provide invoice_id or customer_id"}

    @r.post("/get_context")
    def get_context(body: EntLookupBody, a=Depends(actor)):
        wf = _ok(lambda: c.svc.get(a, body.workflow_id))
        return {"status": "ok", "retryable": False, "context": _summary(wf)}

    @r.post("/create_draft")
    def create_draft(body: EntDraftBody, a=Depends(actor)):
        wf = _ok(lambda: c.svc.create_draft(a, body.patch.as_patch(), source="enterprise"))
        return {"status": "ok", "retryable": False, "message": "draft created; open it in the PWA to approve",
                "workflow": _summary(wf), "pwa_link": _pwa(c, wf.workflow_id)}

    @r.post("/update_draft")
    def update_draft(body: EntUpdateBody, a=Depends(actor)):
        wf = _ok(lambda: c.svc.update_draft(a, body.workflow_id, body.patch.as_patch(), body.expected_version))
        return {"status": "ok", "retryable": False, "workflow": _summary(wf)}

    @r.post("/get_status")
    def get_status(body: EntLookupBody, a=Depends(actor)):
        wf = _ok(lambda: c.svc.get(a, body.workflow_id))
        return {"status": "ok", "retryable": False, "workflow_state": wf.state.value, "workflow": _summary(wf)}

    @r.post("/get_receipt")
    def get_receipt(body: EntLookupBody, a=Depends(actor)):
        return {"status": "ok", "retryable": False, "receipt": _ok(lambda: c.executor.receipt(a, body.workflow_id))}

    @r.post("/get_pwa_link")
    def get_pwa_link(body: EntLookupBody, a=Depends(actor)):
        _ok(lambda: c.svc.get(a, body.workflow_id))  # ownership check
        return {"status": "ok", "retryable": False, "pwa_link": _pwa(c, body.workflow_id)}

    return r


def _pwa(c, workflow_id: str) -> str:
    base = c.settings.pwa_base_url.rstrip("/")
    return f"{base}/w/{workflow_id}" if base else f"/w/{workflow_id}"
