"""Receipt reminder timestamp (regression for the 2 Dec 2026 Enterprise receipt omission)."""
from tests.conftest import HERO, WORKER


def _receipt(env, fields):
    wf, rb = env.ready(fields)
    plan, _ = env.confirm(wf, rb)
    env.ex.run_plan(plan.plan_id)
    return env.ex.receipt(WORKER, wf.workflow_id)


def _rem(r):
    return next(a for a in r["actions"] if a["action"] == "set_reminder")


def test_scheduled_reminder_in_receipt_from_persisted_plan(env):
    r = _receipt(env, {**HERO, "damaged_qty": 0})
    rem = _rem(r)
    assert rem["state"] == "SUCCEEDED" and rem["verified"]
    assert rem["scheduled_at"] == "2026-12-04T09:00:00+05:30"
    assert rem["scheduled_display"] == "December 4, 2026, 09:00 IST"
    assert all(a["scheduled_at"] is None for a in r["actions"] if a["action"] != "set_reminder")


def test_custom_reminder_time_is_not_hardcoded(env):
    r = _receipt(env, {**HERO, "reminder_time": "17:30", "reminder_source": "worker"})
    assert _rem(r)["scheduled_at"] == "2026-12-04T17:30:00+05:30"
    assert _rem(r)["scheduled_display"] == "December 4, 2026, 17:30 IST"


def test_skipped_reminder_has_no_schedule(env):
    fields = {k: v for k, v in HERO.items() if k not in ("payment_due_text", "reminder_time", "reminder_source")}
    rem = _rem(_receipt(env, fields))
    assert rem["state"] == "SKIPPED" and rem["scheduled_at"] is None and rem["scheduled_display"] is None


def test_unapproved_receipt_has_no_actions(env):
    wf, _ = env.ready()
    r = env.ex.receipt(WORKER, wf.workflow_id)
    assert r["approved"] is False and r["actions"] == []
