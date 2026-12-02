"""DEMO claims REST adapter (Firestore-backed). Clearly labeled synthetic; not a real insurer/ERP.

Claims are created only by the executor for an approved action plan (no public write route).
Reads require an authenticated manager or the owning worker; nothing is readable anonymously.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ..integrations.records import DEMO_LABEL
from ..schemas import Role
from ..workflow import WorkflowError


def build_demo_claims_router(c) -> APIRouter:
    r = APIRouter(prefix="/demo-claims/v1")

    def current(request: Request):
        return c.auth.user(request)

    @r.get("/claims/{claim_id}")
    def get_claim(claim_id: str, actor=Depends(current)):
        claim = c.demo_claims.get_claim(claim_id)
        if not claim:
            raise HTTPException(status_code=404, detail={"status": "not_found", "system": DEMO_LABEL})
        if actor.role != Role.MANAGER:
            try:
                c.svc.get(actor, claim["workflow_id"])  # ownership check
            except WorkflowError as e:
                raise HTTPException(status_code=403, detail={"code": "forbidden"}) from e
        return {"system": DEMO_LABEL, "claim": claim}

    @r.get("/_meta")
    def meta():
        return {"system": DEMO_LABEL, "writable_via": "approved workflow execution only",
                "real_insurer": False, "settles_payments": False}

    return r
