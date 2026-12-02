"""Action plan derivation and deterministic destination IDs."""
from __future__ import annotations

from .canonical import base32hex_id, canonical_hash, sha256_hex
from .schemas import ACTION_ORDER, ActionType, PlannedAction, Workflow


def action_key(workflow_id: str, version: int, action_type: ActionType | str) -> str:
    at = action_type.value if isinstance(action_type, ActionType) else action_type
    return sha256_hex(f"{workflow_id}:{version}:{at}")[:40]


def plan_id_for(workflow_id: str, version: int, chash: str) -> str:
    return sha256_hex(f"plan:{workflow_id}:{version}:{chash}")[:32]


def calendar_event_id(akey: str) -> str:
    return base32hex_id("fv-cal:" + akey, 40)


def visit_doc_id(akey: str) -> str:
    return "visit-" + akey[:32]


def claim_doc_id(akey: str) -> str:
    return "DEMO-CLM-" + akey[:20].upper()


def hashed_content(wf: Workflow) -> dict:
    """Exactly the normalised, approval-relevant content. Version is bound separately."""
    f = wf.fields
    return {
        "workflow_id": wf.workflow_id,
        "customer_id": f.customer_id,
        "customer_display": wf.customer_display,
        "invoice_id": f.invoice_id,
        "delivered_qty": f.delivered_qty,
        "damaged_qty": f.damaged_qty,
        "payment_due_date": f.payment_due_date.isoformat() if f.payment_due_date else None,
        "reminder_at": wf.reminder_at.isoformat() if wf.reminder_at else None,
        "amount_minor": wf.amount_minor,
        "currency": wf.currency,
        "action_types": sorted(a.value for a in wf.action_types),
    }


def compute_hash(wf: Workflow) -> str:
    return canonical_hash(hashed_content(wf))


def derive_plan_actions(wf: Workflow) -> list[PlannedAction]:
    f = wf.fields
    base = {
        "workflow_id": wf.workflow_id, "version": wf.version, "customer_id": f.customer_id,
        "customer_display": wf.customer_display, "invoice_id": f.invoice_id, "delivered_qty": f.delivered_qty,
        "damaged_qty": f.damaged_qty, "amount_minor": wf.amount_minor, "currency": wf.currency,
        "payment_due_date": f.payment_due_date.isoformat() if f.payment_due_date else None,
    }
    out = []
    for at in ACTION_ORDER:
        k = action_key(wf.workflow_id, wf.version, at)
        applicable = at in wf.action_types
        payload = dict(base)
        if at == ActionType.SET_REMINDER:
            payload["reminder_at"] = wf.reminder_at.isoformat() if wf.reminder_at else None
            payload["event_id"] = calendar_event_id(k)
        elif at == ActionType.LOG_VISIT:
            payload["doc_id"] = visit_doc_id(k)
        elif at == ActionType.RAISE_CLAIM:
            payload["claim_id"] = claim_doc_id(k)
        out.append(PlannedAction(action_type=at, action_key=k, applicable=applicable, payload=payload))
    return out
