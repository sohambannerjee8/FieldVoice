"""Negative-first validation tests (A05-A08)."""
import datetime as dt

import pytest

from app.schemas import ActionType, DraftFields, WorkflowState
from app.validation import normalise_invoice_id, validate
from app.workflow import WorkflowError
from tests.conftest import HERO, WORKER

TODAY = dt.date(2026, 12, 2)


def codes(env, **f):
    r = validate(DraftFields(**f), env.md, TODAY, set())
    return {i.code for i in r.blocking}, r


def test_missing_invoice_asks_and_cannot_approve(env):
    c, r = codes(env, customer_id="C001", delivered_qty=12, damaged_qty=1, payment_due_text="Friday")
    assert "missing" in c
    inv_issue = next(i for i in r.issues if i.field == "invoice_id")
    assert set(inv_issue.options) == {"INV-2291", "INV-2305", "INV-2418", "INV-2420"}
    wf = env.svc.create_draft(WORKER, {k: v for k, v in HERO.items() if k != "invoice_id"})
    assert wf.state == WorkflowState.DRAFT
    with pytest.raises(WorkflowError) as e:
        env.svc.present_readback(WORKER, wf.workflow_id)
    assert e.value.code == "incomplete"


@pytest.mark.parametrize("f,code", [
    ({"invoice_id": "INV-3310"}, "invoice_customer_mismatch"),
    ({"invoice_id": "INV-9999"}, "unknown_invoice"),
    ({"delivered_qty": -1}, "invalid_quantity"),
    ({"delivered_qty": 0}, "invalid_quantity"),
    ({"damaged_qty": -2}, "invalid_quantity"),
    ({"delivered_qty": 13}, "overdelivery"),
    ({"delivered_qty": 5, "damaged_qty": 6}, "damage_exceeds_delivered"),
    ({"customer_id": "C999"}, "unknown_customer"),
    ({"payment_due_text": "2026-11-01"}, "invalid_date"),
    ({"payment_due_text": "kal"}, "ambiguous_date"),
    ({"reminder_time": "25:99"}, "invalid_time"),
])
def test_rejects_invalid(env, f, code):
    base = {"customer_id": "C001", "invoice_id": "INV-2291", "delivered_qty": 12, "damaged_qty": 1,
            "payment_due_text": "Friday", "reminder_time": "09:00"}
    c, _ = codes(env, **{**base, **f})
    assert code in c


def test_noninteger_quantity_rejected_without_mutation(env):
    wf = env.svc.create_draft(WORKER, HERO)
    with pytest.raises(WorkflowError):
        env.svc.update_draft(WORKER, wf.workflow_id, {"delivered_qty": 2.5})
    assert env.svc.get(WORKER, wf.workflow_id).version == 1


def test_unknown_field_rejected(env):
    with pytest.raises(WorkflowError):
        env.svc.create_draft(WORKER, {**HERO, "approved": True})
    with pytest.raises(WorkflowError):
        env.svc.create_draft(WORKER, {**HERO, "payment_due_date": "2026-12-04"})


def test_reminder_needs_consent(env):
    c, _ = codes(env, customer_id="C001", invoice_id="INV-2291", delivered_qty=12, damaged_qty=1,
                 payment_due_text="Friday")
    assert "consent_needed" in c


def test_hero_grounding_and_amount_from_invoice(env):
    c, r = codes(env, **{k: v for k, v in HERO.items() if k != "reminder_source"})
    assert not c
    assert r.customer_display == "Sharma Traders"
    assert r.amount_minor == 1_200_000
    assert r.payment_due_date == dt.date(2026, 12, 4)
    assert r.reminder_at.isoformat() == "2026-12-04T09:00:00+05:30"
    assert r.action_types == [ActionType.UPDATE_LEDGER, ActionType.LOG_VISIT, ActionType.RAISE_CLAIM,
                              ActionType.SET_REMINDER]


def test_zero_damage_has_no_claim(env):
    _, r = codes(env, **{**HERO, "damaged_qty": 0, "reminder_source": None})
    assert ActionType.RAISE_CLAIM not in r.action_types


@pytest.mark.parametrize("raw,norm", [("inv 2291", "INV-2291"), ("2291", "INV-2291"), ("INV-2291", "INV-2291"),
                                      ("I N V 2 2 9 1", "INV-2291")])
def test_invoice_normalisation(raw, norm):
    assert normalise_invoice_id(raw) == norm
