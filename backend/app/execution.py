"""Executor: runs ONLY actions of an immutable approved ActionPlan, with fenced leases,
reconcile-before-write, independent read-back verification and truthful receipts."""
from __future__ import annotations

import datetime as dt
import time
import uuid

from .clock import IST
from .integrations.base import Connector, PermanentError, TransientError
from .schemas import (
    TERMINAL_OK, ActionPlan, ActionRecord, ActionState, ActionType, Actor, Role, Workflow, WorkflowState,
)
from .store import Store
from .workflow import ACTIONS, AUDIT, DISPATCH, PLANS, WF, WorkflowError, WorkflowService, dump

LEASE_S = 60
MAX_ATTEMPTS = 5
INLINE_TRANSIENT_RETRIES = 2
EXECUTABLE = {WorkflowState.CONFIRMED, WorkflowState.EXECUTING}
RETRYABLE_STATES = {ActionState.FAILED, ActionState.RECONCILIATION_REQUIRED}


class Executor:
    def __init__(self, store: Store, svc: WorkflowService, connectors: dict[ActionType, Connector],
                 sleep=time.sleep):
        self.store, self.svc, self.connectors, self.sleep = store, svc, connectors, sleep
        self.clock = svc.clock

    # ---- authorization of a single action write (pure check on loaded docs) ----
    @staticmethod
    def authorize(wf: Workflow, plan: ActionPlan | None, rec: ActionRecord, retry: bool) -> str | None:
        if plan is None:
            return "no_approved_plan"
        if wf.plan_id != plan.plan_id or rec.plan_id != plan.plan_id:
            return "plan_mismatch"
        if not (wf.version == plan.version == rec.version):
            return "version_mismatch"
        if not (wf.canonical_hash == plan.canonical_hash == rec.canonical_hash):
            return "hash_mismatch"
        pa = next((a for a in plan.actions if a.action_key == rec.action_key), None)
        if pa is None or pa.action_type != rec.action_type or not pa.applicable:
            return "action_not_in_plan"
        allowed = EXECUTABLE | ({WorkflowState.PARTIAL_FAILURE} if retry else set())
        if wf.state not in allowed:
            return f"workflow_state_{wf.state.value.lower()}"
        return None

    def _acquire(self, akey: str, retry: bool) -> tuple[str, int, ActionPlan] | None:
        now = self.clock.now()
        owner = uuid.uuid4().hex

        def fn(t):
            rec = ActionRecord.model_validate(t.get(ACTIONS, akey))
            wf = Workflow.model_validate(t.get(WF, rec.workflow_id))
            raw_plan = t.get(PLANS, rec.plan_id)
            plan = ActionPlan.model_validate(raw_plan) if raw_plan else None
            denied = self.authorize(wf, plan, rec, retry)
            if denied:
                self.svc._audit(t, rec.workflow_id, None, "execution_denied", action_key=akey, reason=denied)
                return None
            eligible = rec.state == ActionState.PENDING or (retry and rec.state in RETRYABLE_STATES) or (
                rec.state == ActionState.RUNNING and rec.lease_expires_at and rec.lease_expires_at <= now)
            if not eligible or rec.attempts >= MAX_ATTEMPTS:
                return None
            rec.fence += 1
            rec.attempts += 1
            rec.state, rec.lease_owner = ActionState.RUNNING, owner
            rec.lease_expires_at, rec.updated_at = now + dt.timedelta(seconds=LEASE_S), now
            t.set(ACTIONS, akey, dump(rec))
            if wf.state != WorkflowState.EXECUTING:
                wf.state, wf.updated_at = WorkflowState.EXECUTING, now
                t.set(WF, wf.workflow_id, dump(wf))
            self.svc._audit(t, rec.workflow_id, None, "action_lease", action_key=akey, action=rec.action_type.value,
                            attempt=rec.attempts, fence=rec.fence)
            return owner, rec.fence, plan
        return self.store.run_transaction(fn)

    def _finish(self, akey: str, owner: str, fence: int, state: ActionState, ref: str | None, err: str | None,
                retryable: bool | None, digest: str | None = None) -> bool:
        now = self.clock.now()

        def fn(t):
            rec = ActionRecord.model_validate(t.get(ACTIONS, akey))
            if rec.fence != fence or rec.lease_owner != owner:
                self.svc._audit(t, rec.workflow_id, None, "stale_lease_write_rejected", action_key=akey,
                                fence=fence, current_fence=rec.fence)
                return False
            rec.state, rec.external_ref, rec.error, rec.retryable = state, ref, err, retryable
            rec.result_digest = digest
            rec.lease_owner, rec.lease_expires_at, rec.updated_at = None, None, now
            t.set(ACTIONS, akey, dump(rec))
            self.svc._audit(t, rec.workflow_id, None, "action_result", action_key=akey, action=rec.action_type.value,
                            state=state.value, external_ref=ref, error=err, attempt=rec.attempts)
            return True
        return self.store.run_transaction(fn)

    def _run_one(self, akey: str, retry: bool) -> None:
        got = self._acquire(akey, retry)
        if not got:
            return
        owner, fence, plan = got
        pa = next(a for a in plan.actions if a.action_key == akey)
        conn = self.connectors[pa.action_type]
        state, ref, err, retryable = ActionState.FAILED, None, "not attempted", True
        for i in range(INLINE_TRANSIENT_RETRIES + 1):
            try:
                o = conn.inspect(pa, plan)  # reconcile before any write
                if o.status == "absent":
                    try:
                        conn.write(pa, plan)
                    except TransientError as te:
                        err = f"transient: {te}"  # unknown outcome: verify by read-back below
                    o = conn.inspect(pa, plan)  # independent read-back
                ref = o.external_ref
                if o.status == "match":
                    state, err, retryable = ActionState.SUCCEEDED, None, None
                elif o.status == "conflict":
                    state, err, retryable = ActionState.RECONCILIATION_REQUIRED, o.detail.get("reason", "conflict"), False
                else:
                    state, retryable = ActionState.FAILED, True
                    err = err if err != "not attempted" else "write not verified by read-back"
            except PermanentError as pe:
                state, err, retryable = ActionState.FAILED, f"permanent: {pe}"[:300], False
            except TransientError as te:
                state, err, retryable = ActionState.FAILED, f"transient: {te}"[:300], True
            except Exception as e:  # unknown failure: fail closed, require reconcile on retry
                state, err, retryable = ActionState.FAILED, f"error: {type(e).__name__}"[:300], True
            if state != ActionState.FAILED or not retryable or i == INLINE_TRANSIENT_RETRIES:
                break
            self.sleep(min(2 ** i, 4))
        self._finish(akey, owner, fence, state, ref, err, retryable)

    def _rollup(self, wf_id: str) -> Workflow:
        now = self.clock.now()

        def fn(t):
            wf = Workflow.model_validate(t.get(WF, wf_id))
            plan = ActionPlan.model_validate(t.get(PLANS, wf.plan_id))
            states = [ActionRecord.model_validate(t.get(ACTIONS, a.action_key)).state for a in plan.actions]
            if all(s in TERMINAL_OK for s in states):
                new = WorkflowState.COMPLETED
            elif any(s in (ActionState.PENDING, ActionState.RUNNING) for s in states):
                new = WorkflowState.EXECUTING
            else:
                new = WorkflowState.PARTIAL_FAILURE
            if new != wf.state:
                self.svc._audit(t, wf_id, None, "workflow_state", from_state=wf.state.value, state=new.value)
                wf.state, wf.updated_at = new, now
                t.set(WF, wf_id, dump(wf))
            d = t.get(DISPATCH, plan.plan_id) or {}
            if new != WorkflowState.EXECUTING and d.get("status") != "DONE":
                d.update({"status": "DONE", "finished_at": now.isoformat()})
                t.set(DISPATCH, plan.plan_id, d)
            return wf
        return self.store.run_transaction(fn)

    def run_plan(self, plan_id: str, retry: bool = False) -> Workflow:
        raw = self.store.get(PLANS, plan_id)
        if raw is None:
            raise WorkflowError("no_approved_plan", "No approved plan.", 404)
        plan = ActionPlan.model_validate(raw)
        for pa in plan.actions:
            if pa.applicable:
                self._run_one(pa.action_key, retry)
        return self._rollup(plan.workflow_id)

    def retry(self, actor: Actor, wf_id: str) -> Workflow:
        wf = self.svc.get(actor, wf_id)
        if actor.role not in (Role.WORKER, Role.MANAGER) or actor.via != "firebase":
            self.svc.audit_denial(actor, wf_id, "retry_forbidden")
            raise WorkflowError("forbidden", "Retry requires an authenticated worker or manager.", 403)
        if actor.role == Role.WORKER and actor.uid != wf.owner_uid:
            raise WorkflowError("forbidden", "Not the owner.", 403)
        if wf.state not in (WorkflowState.PARTIAL_FAILURE, WorkflowState.EXECUTING) or not wf.plan_id:
            raise WorkflowError("not_retryable", f"Workflow is {wf.state}.", 409)
        self.store.run_transaction(lambda t: self.svc._audit(t, wf_id, actor, "retry_requested", plan_id=wf.plan_id))
        return self.run_plan(wf.plan_id, retry=True)

    def repair_pending(self, older_than_s: int = 30) -> list[str]:
        """Resume approved-but-unfinished dispatch intents (crash, failed enqueue, lost task).

        Safe to run repeatedly: execution is plan-authorized, lease-fenced and reconcile-first."""
        cutoff = (self.clock.now() - dt.timedelta(seconds=older_than_s)).isoformat()
        done = []
        for status in ("PENDING", "ENQUEUED"):
            for d in self.store.query(DISPATCH, "status", status, limit=50):
                if (d.get("updated_at") or d.get("created_at", "")) <= cutoff:
                    self.run_plan(d["plan_id"])
                    done.append(d["plan_id"])
        return done

    def receipt(self, actor: Actor, wf_id: str) -> dict:
        wf = self.svc.get(actor, wf_id)
        if not wf.plan_id:
            return {"workflow_id": wf_id, "state": wf.state.value, "approved": False, "actions": [],
                    "message": "Not approved; no business actions have run."}
        plan = ActionPlan.model_validate(self.store.get(PLANS, wf.plan_id))
        acts = []
        for pa in plan.actions:
            rec = ActionRecord.model_validate(self.store.get(ACTIONS, pa.action_key))
            conn = self.connectors.get(pa.action_type)
            sched = sched_disp = None
            if pa.action_type == ActionType.SET_REMINDER and pa.applicable and pa.payload.get("reminder_at"):
                # From the immutable approved plan; SUCCEEDED means the Calendar read-back matched this instant.
                at = dt.datetime.fromisoformat(pa.payload["reminder_at"]).astimezone(IST)
                sched, sched_disp = at.isoformat(), at.strftime("%B %-d, %Y, %H:%M IST")
            acts.append({"action": pa.action_type.value, "state": rec.state.value,
                         "scheduled_at": sched, "scheduled_display": sched_disp,
                         "verified": rec.state == ActionState.SUCCEEDED, "external_ref": rec.external_ref,
                         "attempts": rec.attempts, "error": rec.error, "retryable": rec.retryable,
                         "mode": getattr(conn, "mode", "unknown"),
                         "note": "not applicable (no damaged cartons)" if pa.action_type == ActionType.RAISE_CLAIM
                         and not pa.applicable else ("not applicable (no reminder)" if not pa.applicable else None)})
        return {"workflow_id": wf_id, "state": wf.state.value, "approved": True, "plan_id": plan.plan_id,
                "version": plan.version, "canonical_hash": plan.canonical_hash, "approved_by": plan.approved_by,
                "approved_at": plan.approved_at.isoformat(), "confirm_method": plan.confirm_method,
                "voice_armed": plan.voice_armed, "actions": acts}


__all__ = ["Executor", "AUDIT"]
