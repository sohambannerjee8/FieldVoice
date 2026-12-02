"""Firestore-backed visit log and DEMO claims adapter (not a real insurer/ERP)."""
from __future__ import annotations

import datetime as dt

from ..canonical import canonical_hash
from ..schemas import ActionPlan, PlannedAction
from ..store import AlreadyExists, Store
from .base import Outcome, PermanentError

VISITS, CLAIMS = "visits", "demo_claims"
DEMO_LABEL = "DEMO claims system (synthetic; not a real insurer or ERP; no settlement)"


def _visit_body(pa: PlannedAction, plan: ActionPlan) -> dict:
    p = pa.payload
    return {"visit_id": p["doc_id"], "workflow_id": p["workflow_id"], "version": p["version"],
            "action_key": pa.action_key, "customer_id": p["customer_id"], "customer_display": p["customer_display"],
            "invoice_id": p["invoice_id"], "delivered_qty": p["delivered_qty"], "damaged_qty": p["damaged_qty"],
            "approved_by": plan.approved_by, "approved_at": plan.approved_at.isoformat()}


def _claim_body(pa: PlannedAction, plan: ActionPlan) -> dict:
    p = pa.payload
    return {"claim_id": p["claim_id"], "workflow_id": p["workflow_id"], "version": p["version"],
            "action_key": pa.action_key, "customer_id": p["customer_id"], "invoice_id": p["invoice_id"],
            "damaged_qty": p["damaged_qty"], "status": "OPEN", "system": DEMO_LABEL,
            "raised_by": plan.approved_by, "raised_at": plan.approved_at.isoformat()}


class _DocConnector:
    mode = "cloud"
    coll = ""
    id_field = ""

    def __init__(self, store: Store):
        self.store = store
        self.mode = "cloud" if store.kind == "firestore" else "mock"

    def body(self, pa, plan) -> dict:
        raise NotImplementedError

    def inspect(self, pa, plan):
        want = self.body(pa, plan)
        doc_id = want[self.id_field]
        got = self.store.get(self.coll, doc_id)
        if got is None:
            return Outcome("absent")
        got_cmp = {k: got.get(k) for k in want}
        if got_cmp == want:
            return Outcome("match", external_ref=f"{self.store.kind}:{self.coll}/{doc_id}", digest=canonical_hash(want)[:16])
        return Outcome("conflict", external_ref=f"{self.store.kind}:{self.coll}/{doc_id}",
                       detail={"reason": "existing document differs from approved payload"})

    def write(self, pa, plan):
        want = self.body(pa, plan)
        want["created_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        try:
            self.store.run_transaction(lambda t: t.create(self.coll, want[self.id_field], want))
        except AlreadyExists:
            return  # inspect() decides match vs conflict; never overwrite


class VisitConnector(_DocConnector):
    name, coll, id_field = "firestore_visit", VISITS, "visit_id"

    def body(self, pa, plan):
        return _visit_body(pa, plan)


class DemoClaimsService:
    """Firestore-backed demo claims REST adapter core. Exposed at /demo-claims/v1 and used by the executor."""

    def __init__(self, store: Store):
        self.store = store

    def put_claim(self, body: dict) -> tuple[dict, bool]:
        for k in ("claim_id", "workflow_id", "action_key", "customer_id", "invoice_id", "damaged_qty"):
            if body.get(k) in (None, ""):
                raise PermanentError(f"claim field {k} required")
        if not isinstance(body["damaged_qty"], int) or body["damaged_qty"] <= 0:
            raise PermanentError("damaged_qty must be a positive integer")
        doc = {**body, "status": "OPEN", "system": DEMO_LABEL,
               "created_at": dt.datetime.now(dt.timezone.utc).isoformat()}
        try:
            self.store.run_transaction(lambda t: t.create(CLAIMS, body["claim_id"], doc))
            return doc, True
        except AlreadyExists:
            return self.store.get(CLAIMS, body["claim_id"]), False

    def get_claim(self, claim_id: str) -> dict | None:
        return self.store.get(CLAIMS, claim_id)


class ClaimConnector(_DocConnector):
    name, coll, id_field = "demo_claims", CLAIMS, "claim_id"

    def __init__(self, store: Store, service: DemoClaimsService | None = None):
        super().__init__(store)
        self.service = service or DemoClaimsService(store)

    def body(self, pa, plan):
        return _claim_body(pa, plan)

    def write(self, pa, plan):
        self.service.put_claim({k: v for k, v in self.body(pa, plan).items() if k not in ("status", "system")}
                               | {"raised_by": plan.approved_by, "raised_at": plan.approved_at.isoformat()})
