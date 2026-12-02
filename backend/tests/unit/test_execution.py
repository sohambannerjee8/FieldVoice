"""Execution, idempotency, partial failure, retry, fencing and receipts (A15-A21), MOCK connectors."""
import datetime as dt

import pytest

from app.execution import Executor
from app.integrations.fakes import FaultInjector
from app.schemas import ActionRecord, ActionState, ActionType, WorkflowState
from app.workflow import ACTIONS, WorkflowError
from tests.conftest import HERO, MANAGER, OTHER_WORKER, WORKER


def run(env, fields=None):
    wf, rb = env.ready(fields)
    plan, _ = env.confirm(wf, rb)
    return wf, plan, env.ex.run_plan(plan.plan_id)


def test_hero_four_actions_exactly_once(env):
    wf, plan, done = run(env)
    assert done.state == WorkflowState.COMPLETED
    assert env.business_writes() == {"sheets": 1, "visits": 1, "claims": 1, "calendar": 1}
    r = env.ex.receipt(WORKER, wf.workflow_id)
    assert [a["state"] for a in r["actions"]] == ["SUCCEEDED"] * 4
    assert all(a["verified"] for a in r["actions"])
    assert {a["mode"] for a in r["actions"]} == {"mock"}
    # repeat execution: no duplicates
    env.ex.run_plan(plan.plan_id)
    env.ex.run_plan(plan.plan_id, retry=True)
    assert env.business_writes() == {"sheets": 1, "visits": 1, "claims": 1, "calendar": 1}
    assert env.sheets.write_calls == 1 and env.calendar.insert_calls == 1


def test_zero_damage_skips_claim(env):
    wf, plan, done = run(env, {**HERO, "damaged_qty": 0})
    r = env.ex.receipt(WORKER, wf.workflow_id)
    claim = next(a for a in r["actions"] if a["action"] == "raise_claim")
    assert claim["state"] == "SKIPPED" and "not applicable" in claim["note"]
    assert env.business_writes()["claims"] == 0 and done.state == WorkflowState.COMPLETED


def test_timeout_after_external_success_reconciles(env):
    env.sheets.lose_response_once = True
    wf, plan, done = run(env)
    assert done.state == WorkflowState.COMPLETED
    assert len(env.sheets.rows) == 1 and env.sheets.write_calls == 1


def test_partial_failure_then_retry_only_failed(env):
    env.connectors[ActionType.RAISE_CLAIM] = FaultInjector(env.connectors[ActionType.RAISE_CLAIM], fail_times=1,
                                                           permanent=True)
    wf, plan, done = run(env)
    assert done.state == WorkflowState.PARTIAL_FAILURE
    r = env.ex.receipt(WORKER, wf.workflow_id)
    states = {a["action"]: a["state"] for a in r["actions"]}
    assert states == {"update_ledger": "SUCCEEDED", "log_visit": "SUCCEEDED", "raise_claim": "FAILED",
                      "set_reminder": "SUCCEEDED"}
    before = env.business_writes()
    # automatic re-run does not touch a permanently failed action
    env.ex.run_plan(plan.plan_id)
    assert env.ex.receipt(WORKER, wf.workflow_id)["actions"][2]["state"] == "FAILED"
    with pytest.raises(WorkflowError):
        env.ex.retry(OTHER_WORKER, wf.workflow_id)
    done2 = env.ex.retry(MANAGER, wf.workflow_id)
    assert done2.state == WorkflowState.COMPLETED
    after = env.business_writes()
    assert after == {**before, "claims": 1}
    assert env.sheets.write_calls == 1 and env.calendar.insert_calls == 1


def test_transient_failure_retried_inline_bounded(env):
    env.connectors[ActionType.SET_REMINDER] = FaultInjector(env.connectors[ActionType.SET_REMINDER], fail_times=10)
    wf, plan, done = run(env)
    assert done.state == WorkflowState.PARTIAL_FAILURE
    rec = ActionRecord.model_validate(env.store.get(ACTIONS, plan.actions[3].action_key))
    assert rec.state == ActionState.FAILED and rec.retryable and rec.attempts == 1
    for _ in range(10):
        try:
            env.ex.retry(WORKER, wf.workflow_id)
        except WorkflowError:
            break
    rec = ActionRecord.model_validate(env.store.get(ACTIONS, plan.actions[3].action_key))
    assert rec.attempts <= 5


def test_conflicting_destination_requires_reconciliation(env):
    wf, rb = env.ready()
    plan, _ = env.confirm(wf, rb)
    ledger_pa = plan.actions[0]
    from app.integrations.sheets import reserve_row
    row = reserve_row(env.store, ledger_pa.action_key, wf.workflow_id)
    env.sheets.rows[row] = ["other-workflow", "other-key"]  # foreign data in reserved row
    done = env.ex.run_plan(plan.plan_id)
    r = env.ex.receipt(WORKER, wf.workflow_id)
    assert r["actions"][0]["state"] == "RECONCILIATION_REQUIRED"
    assert env.sheets.rows[row] == ["other-workflow", "other-key"]  # never overwritten
    assert done.state == WorkflowState.PARTIAL_FAILURE


def test_stale_lease_holder_cannot_overwrite_status(env):
    wf, rb = env.ready()
    plan, _ = env.confirm(wf, rb)
    akey = plan.actions[1].action_key
    owner1, fence1, _ = env.ex._acquire(akey, retry=False)
    env.clock.advance(61)  # lease expires; a second worker takes over
    owner2, fence2, _ = env.ex._acquire(akey, retry=False)
    assert fence2 == fence1 + 1
    assert env.ex._finish(akey, owner1, fence1, ActionState.FAILED, None, "stale", True) is False
    assert env.ex._finish(akey, owner2, fence2, ActionState.SUCCEEDED, "ref", None, None) is True
    kinds = [a["kind"] for a in env.store.dump("audit_events").values()]
    assert "stale_lease_write_rejected" in kinds


def test_tampered_plan_or_workflow_blocks_execution(env):
    wf, rb = env.ready()
    plan, _ = env.confirm(wf, rb)
    raw = env.store.get("workflows", wf.workflow_id)
    raw["canonical_hash"] = "f" * 64  # simulate drift between workflow and approved plan
    env.store.run_transaction(lambda t: t.set("workflows", wf.workflow_id, raw))
    env.ex.run_plan.__self__  # noqa
    for pa in plan.actions:
        env.ex._run_one(pa.action_key, retry=False)
    assert env.business_writes() == {"sheets": 0, "visits": 0, "claims": 0, "calendar": 0}
    kinds = [a["detail"].get("reason") for a in env.store.dump("audit_events").values() if a["kind"] == "execution_denied"]
    assert "hash_mismatch" in kinds


def test_repair_resumes_unfinished_dispatch(env):
    wf, rb = env.ready()
    plan, _ = env.confirm(wf, rb)  # simulated crash: never dispatched
    env.clock.advance(60)
    assert env.ex.repair_pending(older_than_s=30) == [plan.plan_id]
    assert env.svc.get(WORKER, wf.workflow_id).state == WorkflowState.COMPLETED
    assert env.ex.repair_pending() == []


def test_receipt_before_approval_is_truthful(env):
    wf, rb = env.ready()
    r = env.ex.receipt(WORKER, wf.workflow_id)
    assert r["approved"] is False and r["actions"] == []


def test_executor_authorize_rejects_missing_plan(env):
    wf, rb = env.ready()
    plan, _ = env.confirm(wf, rb)
    rec = ActionRecord.model_validate(env.store.get(ACTIONS, plan.actions[0].action_key))
    w = env.svc.get(WORKER, wf.workflow_id)
    assert Executor.authorize(w, None, rec, False) == "no_approved_plan"
    assert Executor.authorize(w, plan, rec, False) is None
    w.state = WorkflowState.PARTIAL_FAILURE
    assert Executor.authorize(w, plan, rec, False) == "workflow_state_partial_failure"
    assert Executor.authorize(w, plan, rec, True) is None
    assert dt  # keep import
