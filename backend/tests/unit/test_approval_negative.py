"""Negative-first approval/state tests (A10-A14)."""
import concurrent.futures as cf
import datetime as dt

import pytest

from app.schemas import Actor, Role, WorkflowState
from app.workflow import WorkflowError
from tests.conftest import ADAPTER, HERO, MANAGER, OTHER_WORKER, WORKER

NO_WRITES = {"sheets": 0, "visits": 0, "claims": 0, "calendar": 0}


def test_no_writes_before_confirmation_even_if_executor_called(env):
    wf, rb = env.ready()
    # direct execution attempts without an approved plan
    assert env.svc.get(WORKER, wf.workflow_id).plan_id is None
    with pytest.raises(WorkflowError):
        env.ex.run_plan("forged-plan-id")
    assert env.business_writes() == NO_WRITES


def test_voice_affirmative_only_arms(env):
    wf, rb = env.ready()
    env.svc.mark_readback_spoken(WORKER, wf.workflow_id, rb["challenge_id"])
    env.clock.advance(2)
    armed, reason = env.svc.arm(WORKER, wf.workflow_id, "haan theek hai", env.clock.now())
    assert armed and reason == "affirmative"
    w = env.svc.get(WORKER, wf.workflow_id)
    assert w.state == WorkflowState.ARMED and w.plan_id is None
    assert env.business_writes() == NO_WRITES


@pytest.mark.parametrize("utter", ["हां।", "हाँ।", "Haan.", "yes!", "जी हाँ।", "theek hai.", "हां, कन्फर्म करो।",
                                   "Haan, confirm karo.", "Yes, confirm.", "हां। कंफर्म करो।"])
def test_arming_accepts_affirmatives_with_punctuation(env, utter):
    """Regression: deployed run on 2 Dec 2026 rejected 'हां।' because the danda was kept."""
    wf, rb = env.ready()
    env.svc.mark_readback_spoken(WORKER, wf.workflow_id, rb["challenge_id"])
    env.clock.advance(1)
    assert env.svc.arm(WORKER, wf.workflow_id, utter, env.clock.now()) == (True, "affirmative")


@pytest.mark.parametrize("utter,reason", [("nahi", "negation"), ("haan nahi", "negation"), ("no", "negation"),
                                          ("yes but change quantity", "negation"), ("hmm", "ambiguous"),
                                          ("okay", "ambiguous"), ("haan?", "negation"), ("", "empty"),
                                          ("maybe yes", "negation")])
def test_arming_rejects_negation_and_ambiguity(env, utter, reason):
    wf, rb = env.ready()
    env.svc.mark_readback_spoken(WORKER, wf.workflow_id, rb["challenge_id"])
    env.clock.advance(1)
    armed, why = env.svc.arm(WORKER, wf.workflow_id, utter, env.clock.now())
    assert not armed and why == reason
    assert env.svc.get(WORKER, wf.workflow_id).state == WorkflowState.AWAITING_CONFIRMATION


def test_arming_rejects_before_readback_stale_turn_partial_and_echo(env):
    wf, rb = env.ready()
    t_before = env.clock.now()
    assert env.svc.arm(WORKER, wf.workflow_id, "haan", t_before) == (False, "readback_not_completed")
    env.clock.advance(1)
    env.svc.mark_readback_spoken(WORKER, wf.workflow_id, rb["challenge_id"])
    assert env.svc.arm(WORKER, wf.workflow_id, "haan", t_before) == (False, "turn_not_fresh")
    env.clock.advance(1)
    assert env.svc.arm(WORKER, wf.workflow_id, "haan", env.clock.now(), is_final=False) == (False, "partial_transcript")
    assert env.svc.arm(WORKER, wf.workflow_id, "yes confirm", env.clock.now(),
                       recent_agent_text="please say yes confirm to arm") == (False, "echo")


def test_hold_confirm_works_without_voice(env):
    wf, rb = env.ready()
    plan, created = env.confirm(wf, rb)
    assert created and not plan.voice_armed and plan.confirm_method == "hold"
    assert env.svc.get(WORKER, wf.workflow_id).state == WorkflowState.CONFIRMED


def test_edit_from_armed_returns_to_draft_and_invalidates(env):
    wf, rb = env.ready()
    env.svc.mark_readback_spoken(WORKER, wf.workflow_id, rb["challenge_id"])
    env.clock.advance(1)
    env.svc.arm(WORKER, wf.workflow_id, "haan", env.clock.now())
    w2 = env.svc.update_draft(WORKER, wf.workflow_id, {"delivered_qty": 11})
    assert w2.version == 2 and w2.challenge is None and w2.arm is None
    assert w2.state in (WorkflowState.DRAFT, WorkflowState.VALIDATED)
    assert w2.canonical_hash != rb["canonical_hash"]
    with pytest.raises(WorkflowError) as e:
        env.confirm(wf, rb)
    assert e.value.code in ("invalid_state", "stale_challenge", "stale_version")
    assert env.business_writes() == NO_WRITES


def test_stale_challenge_after_new_readback(env):
    wf, rb1 = env.ready()
    _, rb2 = env.svc.present_readback(WORKER, wf.workflow_id)
    with pytest.raises(WorkflowError) as e:
        env.confirm(wf, rb1)
    assert e.value.code == "stale_challenge"
    plan, _ = env.confirm(wf, rb2)
    assert plan.challenge_id == rb2["challenge_id"]


def test_hash_mismatch_rejected(env):
    wf, rb = env.ready()
    with pytest.raises(WorkflowError) as e:
        env.svc.confirm(WORKER, wf.workflow_id, rb["challenge_id"], rb["version"], "0" * 64, "hold")
    assert e.value.code == "hash_mismatch"


def test_expiry_then_fresh_readback(env):
    wf, rb = env.ready()
    env.clock.advance(121)
    assert env.svc.get(WORKER, wf.workflow_id).state == WorkflowState.EXPIRED
    with pytest.raises(WorkflowError) as e:
        env.confirm(wf, rb)
    assert e.value.code == "challenge_expired"
    w, rb2 = env.svc.present_readback(WORKER, wf.workflow_id)
    assert w.state == WorkflowState.AWAITING_CONFIRMATION and rb2["challenge_id"] != rb["challenge_id"]
    with pytest.raises(WorkflowError):
        env.confirm(wf, rb)  # old challenge stays invalid
    plan, created = env.confirm(wf, rb2)
    assert created


def test_edit_from_expired_returns_to_draft(env):
    wf, rb = env.ready()
    env.clock.advance(200)
    w = env.svc.update_draft(WORKER, wf.workflow_id, {"damaged_qty": 0})
    assert w.version == 2 and w.challenge is None


def test_cancel_then_no_confirm(env):
    wf, rb = env.ready()
    env.svc.cancel(WORKER, wf.workflow_id)
    with pytest.raises(WorkflowError):
        env.confirm(wf, rb)
    assert env.business_writes() == NO_WRITES


def test_cross_user_and_non_worker_cannot_confirm(env):
    wf, rb = env.ready()
    for actor in (OTHER_WORKER, MANAGER, ADAPTER, Actor(uid="uid-worker", role=Role.WORKER, via="enterprise")):
        with pytest.raises(WorkflowError) as e:
            env.confirm(wf, rb, actor=actor)
        assert e.value.status == 403
    with pytest.raises(WorkflowError):
        env.svc.get(OTHER_WORKER, wf.workflow_id)
    denials = [a for a in env.store.dump("audit_events").values() if a["kind"] in
               ("authorization_denied", "confirm_rejected")]
    assert denials


def test_duplicate_confirm_is_idempotent(env):
    wf, rb = env.ready()
    p1, c1 = env.confirm(wf, rb)
    p2, c2 = env.confirm(wf, rb)
    assert c1 and not c2 and p1.plan_id == p2.plan_id
    assert len(env.store.dump("action_plans")) == 1


def test_concurrent_confirms_create_one_plan(env):
    wf, rb = env.ready()
    with cf.ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: env.confirm(wf, rb), range(16)))
    assert sum(1 for _, created in results if created) == 1
    assert len({p.plan_id for p, _ in results}) == 1
    assert len(env.store.dump("action_plans")) == 1
    assert len(env.store.dump("dispatch")) == 1


def test_confirmed_record_is_not_editable(env):
    wf, rb = env.ready()
    env.confirm(wf, rb)
    with pytest.raises(WorkflowError) as e:
        env.svc.update_draft(WORKER, wf.workflow_id, {"delivered_qty": 10})
    assert e.value.code == "not_editable"


def test_arm_window_expiry_returns_to_awaiting(env):
    wf, rb = env.ready()
    env.svc.mark_readback_spoken(WORKER, wf.workflow_id, rb["challenge_id"])
    env.clock.advance(1)
    env.svc.arm(WORKER, wf.workflow_id, "yes", env.clock.now())
    env.clock.advance(31)
    assert env.svc.get(WORKER, wf.workflow_id).state == WorkflowState.AWAITING_CONFIRMATION
    plan, _ = env.confirm(wf, rb)  # hold still authorizes within challenge TTL
    assert not plan.voice_armed


def test_adapter_cannot_present_readback(env):
    wf = env.svc.create_draft(ADAPTER, HERO, source="enterprise")
    with pytest.raises(WorkflowError) as e:
        env.svc.present_readback(ADAPTER, wf.workflow_id)
    assert e.value.status == 403
    # but the owning worker can open it in the PWA and approve
    w, rb = env.svc.present_readback(WORKER, wf.workflow_id)
    plan, created = env.svc.confirm(WORKER, wf.workflow_id, rb["challenge_id"], rb["version"], rb["canonical_hash"],
                                    "accessible")
    assert created and plan.confirm_method == "accessible"


def test_clock_is_injected(env):
    assert env.clock.now().date() == dt.date(2026, 12, 2)
