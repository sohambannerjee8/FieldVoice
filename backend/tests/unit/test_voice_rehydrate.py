"""Reconnect/rehydrate (A04): a resumed voice session continues the durable server draft."""
from app.voice import VoiceSession
from tests.conftest import HERO, OTHER_WORKER, WORKER


class _C:
    def __init__(self, env):
        self.svc, self.clock = env.svc, env.clock


def test_rehydration_uses_persisted_draft(env):
    wf = env.svc.create_draft(WORKER, {k: v for k, v in HERO.items() if k != "invoice_id"})
    vs = VoiceSession(_C(env), WORKER, ws=None, workflow_id=wf.workflow_id)
    note = vs.rehydration_note()
    assert wf.workflow_id in note and "Sharma Traders" in note and "invoice number" in note.lower()
    assert vs.state["workflow_id"] == wf.workflow_id
    # still exactly one draft; reconnect creates nothing
    assert len(env.store.dump("workflows")) == 1


def test_no_rehydration_after_confirmation(env):
    wf, rb = env.ready()
    env.confirm(wf, rb)
    vs = VoiceSession(_C(env), WORKER, ws=None, workflow_id=wf.workflow_id)
    assert vs.rehydration_note() is None  # confirmed records are not reopened for voice edits


def test_cannot_rehydrate_someone_elses_draft(env):
    import pytest
    from app.workflow import WorkflowError
    wf = env.svc.create_draft(OTHER_WORKER, HERO)
    vs = VoiceSession(_C(env), WORKER, ws=None, workflow_id=wf.workflow_id)
    with pytest.raises(WorkflowError):
        vs.rehydration_note()
