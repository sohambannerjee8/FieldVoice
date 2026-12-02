"""Worker/manager REST routes. Every route derives the actor from a verified token."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ..schemas import Role, Workflow
from ..workflow import WorkflowError
from .models import ConfirmBody, CreateDraftBody, SessionBody, UpdateDraftBody


def _handle(fn):
    try:
        return fn()
    except WorkflowError as e:
        raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message}) from e


def build_router(c) -> APIRouter:
    r = APIRouter()

    def current(request: Request):
        return c.auth.user(request)

    def wf_public(wf: Workflow) -> dict:
        d = wf.model_dump(mode="json")
        if wf.challenge:
            d["challenge"] = {"challenge_id": wf.challenge.challenge_id, "version": wf.challenge.version,
                              "canonical_hash": wf.challenge.canonical_hash,
                              "expires_at": wf.challenge.expires_at.isoformat(),
                              "readback_spoken": wf.challenge.readback_spoken_at is not None}
        return d

    @r.post("/api/sessions")
    def create_session(body: SessionBody, actor=Depends(current)):
        if body.workflow_id:  # resuming a draft requires ownership now, not just at connect
            _handle(lambda: c.svc.get(actor, body.workflow_id))
            wf = c.svc.get(actor, body.workflow_id)
            if wf.owner_uid != actor.uid:
                raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "not your workflow"})
        session_id, ticket, exp = c.auth.mint_ticket(actor, body.workflow_id)
        # The ticket goes in the first WS message, never in the URL.
        return {"session_id": session_id, "ws_ticket": ticket, "expires_at": exp.isoformat(), "uid": actor.uid,
                "role": actor.role.value, "max_session_seconds": c.settings.max_voice_session_s,
                "hold_duration_ms": c.settings.hold_duration_ms}

    @r.post("/api/workflows")
    def create_draft(body: CreateDraftBody, actor=Depends(current)):
        wf = _handle(lambda: c.svc.create_draft(actor, body.patch.as_patch(), source=body.source))
        return wf_public(wf)

    @r.get("/api/workflows/{wf_id}")
    def get_wf(wf_id: str, actor=Depends(current)):
        return wf_public(_handle(lambda: c.svc.get(actor, wf_id)))

    @r.patch("/api/workflows/{wf_id}/draft")
    def update_draft(wf_id: str, body: UpdateDraftBody, actor=Depends(current)):
        return wf_public(_handle(lambda: c.svc.update_draft(actor, wf_id, body.patch.as_patch(), body.expected_version)))

    @r.post("/api/workflows/{wf_id}/readback")
    def readback(wf_id: str, actor=Depends(current)):
        wf, rb = _handle(lambda: c.svc.present_readback(actor, wf_id))
        return {"workflow": wf_public(wf), "readback": rb}

    @r.post("/api/workflows/{wf_id}/confirm")
    def confirm(wf_id: str, body: ConfirmBody, actor=Depends(current)):
        plan, created = _handle(lambda: c.svc.confirm(actor, wf_id, body.challenge_id, body.version,
                                                       body.canonical_hash, body.method))
        via = c.dispatcher.dispatch(plan.plan_id) if created else "already_dispatched"
        return {"created": created, "dispatch": via, "receipt": c.executor.receipt(actor, wf_id)}

    @r.post("/api/workflows/{wf_id}/cancel")
    def cancel(wf_id: str, actor=Depends(current)):
        return wf_public(_handle(lambda: c.svc.cancel(actor, wf_id)))

    @r.post("/api/workflows/{wf_id}/retry")
    def retry(wf_id: str, actor=Depends(current)):
        _handle(lambda: c.executor.retry(actor, wf_id))
        return c.executor.receipt(actor, wf_id)

    @r.get("/api/workflows/{wf_id}/receipt")
    def receipt(wf_id: str, actor=Depends(current)):
        return _handle(lambda: c.executor.receipt(actor, wf_id))

    @r.get("/api/manager/workflows")
    def manager_list(actor=Depends(current)):
        if actor.role != Role.MANAGER:
            raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "manager role required"})
        rows = c.store.list("workflows", limit=100, order_by="updated_at")
        out = []
        for raw in rows:
            wf = Workflow.model_validate(raw)
            out.append({"workflow_id": wf.workflow_id, "owner_uid": wf.owner_uid, "state": wf.state.value,
                        "version": wf.version, "customer_display": wf.customer_display,
                        "invoice_id": wf.fields.invoice_id, "updated_at": wf.updated_at.isoformat(),
                        "receipt": c.executor.receipt(actor, wf.workflow_id)})
        return {"workflows": out}

    @r.get("/api/manager/audit/{wf_id}")
    def manager_audit(wf_id: str, actor=Depends(current)):
        if actor.role != Role.MANAGER:
            raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "manager role required"})
        events = [e for e in c.store.list("audit_events", limit=500, order_by="at", descending=False)
                  if e.get("workflow_id") == wf_id]
        return {"workflow_id": wf_id, "events": events}

    return r
