"""Workflow_Engine and Approval_Service: state machine, read-back, two-stage approval.

Security boundary for execution: authenticated Firebase worker identity + explicit
confirm request + single-use server challenge bound to (actor, workflow, version,
canonical hash, expiry). Voice arming and the hold gesture are UX safeguards only.
"""
from __future__ import annotations

import datetime as dt
import secrets
import uuid
from dataclasses import dataclass

from pydantic import ValidationError

from . import grammar
from .actions import compute_hash, derive_plan_actions, plan_id_for
from .canonical import sha256_hex
from .clock import IST, Clock, today_ist
from .schemas import (
    CANCELLABLE_STATES, CONFIRMABLE_STATES, EDITABLE_STATES, POST_APPROVAL_STATES, ActionPlan, ActionRecord,
    ActionState, Actor, ArmState, AuditEvent, Challenge, DraftFields, Role, Workflow, WorkflowState,
)
from .store import AlreadyExists, Store, Txn
from .validation import MasterData, normalise_invoice_id, validate

WF, PLANS, ACTIONS, AUDIT, DISPATCH = "workflows", "action_plans", "actions", "audit_events", "dispatch"
EDITABLE_FIELDS = set(DraftFields.model_fields) - {"payment_due_date"}


class WorkflowError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, retryable: bool = False):
        super().__init__(message)
        self.code, self.message, self.status, self.retryable = code, message, status, retryable

    def as_tool_response(self) -> dict:
        return {"status": self.code, "retryable": self.retryable, "message": self.message}


@dataclass
class ApprovalConfig:
    challenge_ttl_s: int = 120
    arm_window_s: int = 30


def _iso(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).isoformat()


def dump(model) -> dict:
    return model.model_dump(mode="json")


class WorkflowService:
    def __init__(self, store: Store, md: MasterData, clock: Clock, cfg: ApprovalConfig | None = None):
        self.store, self.md, self.clock, self.cfg = store, md, clock, cfg or ApprovalConfig()

    # ---------- helpers ----------
    def _audit(self, txn: Txn, wf_id: str | None, actor: Actor | None, kind: str, **detail) -> None:
        ev = AuditEvent(event_id=f"{_iso(self.clock.now())}-{uuid.uuid4().hex[:12]}", workflow_id=wf_id,
                        actor_uid=actor.uid if actor else None, actor_role=actor.role.value if actor else None,
                        kind=kind, detail=detail, at=self.clock.now())
        txn.create(AUDIT, ev.event_id, dump(ev))

    def audit_denial(self, actor: Actor | None, wf_id: str | None, reason: str, **detail) -> None:
        self.store.run_transaction(lambda t: self._audit(t, wf_id, actor, "authorization_denied", reason=reason, **detail))

    def _load(self, txn: Txn, wf_id: str) -> Workflow:
        raw = txn.get(WF, wf_id)
        if raw is None:
            raise WorkflowError("not_found", "Workflow not found.", 404)
        return Workflow.model_validate(raw)

    def _check_access(self, wf: Workflow, actor: Actor, write: bool) -> None:
        if actor.role == Role.MANAGER and not write:
            return
        if actor.uid != wf.owner_uid:
            raise WorkflowError("forbidden", "Not the owner of this workflow.", 403)

    def _apply_expiry(self, txn: Txn, wf: Workflow) -> bool:
        now = self.clock.now()
        changed = False
        if wf.state == WorkflowState.ARMED and wf.arm and now >= wf.arm.expires_at:
            wf.state, wf.arm, changed = WorkflowState.AWAITING_CONFIRMATION, None, True
            self._audit(txn, wf.workflow_id, None, "arm_window_expired", version=wf.version)
        if wf.state in CONFIRMABLE_STATES and wf.challenge and now >= wf.challenge.expires_at:
            wf.state, wf.arm, changed = WorkflowState.EXPIRED, None, True
            self._audit(txn, wf.workflow_id, None, "challenge_expired", version=wf.version,
                        challenge_id=wf.challenge.challenge_id)
        return changed

    def _revalidate(self, wf: Workflow) -> None:
        logged = self._logged_invoices(exclude=wf.workflow_id)
        res = validate(wf.fields, self.md, today_ist(self.clock), logged)
        if res.payment_due_date is not None:
            wf.fields.payment_due_date = res.payment_due_date
        wf.issues = res.issues
        wf.customer_display = res.customer_display
        wf.amount_minor = res.amount_minor
        wf.reminder_at = res.reminder_at
        wf.action_types = res.action_types
        wf.canonical_hash = compute_hash(wf)
        wf.state = WorkflowState.VALIDATED if not res.blocking else WorkflowState.DRAFT

    def _logged_invoices(self, exclude: str) -> set[str]:
        out = set()
        for st in (WorkflowState.COMPLETED, WorkflowState.PARTIAL_FAILURE, WorkflowState.EXECUTING,
                   WorkflowState.CONFIRMED):
            for w in self.store.query(WF, "state", st.value, limit=200):
                if w.get("workflow_id") != exclude and (w.get("fields") or {}).get("invoice_id"):
                    out.add(w["fields"]["invoice_id"])
        return out

    @staticmethod
    def _apply_patch(fields: DraftFields, patch: dict) -> DraftFields:
        unknown = set(patch) - EDITABLE_FIELDS
        if unknown:
            raise WorkflowError("invalid_argument", f"Unknown or non-editable fields: {sorted(unknown)}")
        data = fields.model_dump()
        if "invoice_id" in patch:
            patch = {**patch, "invoice_id": normalise_invoice_id(patch["invoice_id"])}
        if "payment_due_text" in patch:
            data["payment_due_date"] = None
        if "customer_id" in patch and patch["customer_id"] != data.get("customer_id"):
            data["duplicate_acknowledged"] = False
        data.update(patch)
        for q in ("delivered_qty", "damaged_qty"):
            v = data.get(q)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
                if isinstance(v, float) and v.is_integer():
                    data[q] = int(v)
                else:
                    raise WorkflowError("invalid_argument", f"{q} must be a whole number.")
        try:
            return DraftFields.model_validate(data)
        except ValidationError as e:
            raise WorkflowError("invalid_argument", f"Invalid draft fields: {e.errors()[0]['msg']}") from e

    # ---------- reads ----------
    def get(self, actor: Actor, wf_id: str) -> Workflow:
        def fn(txn):
            wf = self._load(txn, wf_id)
            self._check_access(wf, actor, write=False)
            if self._apply_expiry(txn, wf):
                wf.updated_at = self.clock.now()
                txn.set(WF, wf_id, dump(wf))
            return wf
        try:
            return self.store.run_transaction(fn)
        except WorkflowError as e:
            if e.status == 403:
                self.audit_denial(actor, wf_id, "read_forbidden")
            raise

    # ---------- draft lifecycle ----------
    def create_draft(self, actor: Actor, patch: dict | None = None, source: str = "voice") -> Workflow:
        if actor.role not in (Role.WORKER, Role.ENTERPRISE_ADAPTER):
            raise WorkflowError("forbidden", "Only workers create drafts.", 403)
        now = self.clock.now()
        wf = Workflow(workflow_id=str(uuid.uuid4()), owner_uid=actor.uid, source=source, created_at=now, updated_at=now)
        wf.fields = self._apply_patch(wf.fields, patch or {})
        self._revalidate(wf)

        def fn(txn):
            txn.create(WF, wf.workflow_id, dump(wf))
            self._audit(txn, wf.workflow_id, actor, "draft_created", version=wf.version, source=source,
                        state=wf.state.value)
            return wf
        return self.store.run_transaction(fn)

    def update_draft(self, actor: Actor, wf_id: str, patch: dict, expected_version: int | None = None) -> Workflow:
        # Validation is computed outside the transaction (pure + advisory duplicate query); the
        # transaction re-checks version/state so a concurrent edit cannot be lost.
        current = self.get(actor, wf_id)
        self._check_access(current, actor, write=True)
        if current.state not in EDITABLE_STATES:
            raise WorkflowError("not_editable", f"Workflow is {current.state}; edits need a separate amendment.", 409)
        if expected_version is not None and expected_version != current.version:
            raise WorkflowError("stale_version", "Draft changed; reload and try again.", 409, retryable=True)
        new = current.model_copy(deep=True)
        new.fields = self._apply_patch(current.fields, patch)
        new.version = current.version + 1
        new.challenge, new.arm = None, None
        new.state = WorkflowState.DRAFT
        self._revalidate(new)
        new.updated_at = self.clock.now()

        def fn(txn):
            wf = self._load(txn, wf_id)
            if wf.version != current.version or wf.state not in EDITABLE_STATES:
                raise WorkflowError("stale_version", "Draft changed concurrently; reload.", 409, retryable=True)
            txn.set(WF, wf_id, dump(new))
            self._audit(txn, wf_id, actor, "draft_updated", from_version=wf.version, version=new.version,
                        from_state=wf.state.value, state=new.state.value, invalidated_challenge=bool(wf.challenge),
                        fields=sorted(patch))
            return new
        return self.store.run_transaction(fn)

    def cancel(self, actor: Actor, wf_id: str) -> Workflow:
        def fn(txn):
            wf = self._load(txn, wf_id)
            self._check_access(wf, actor, write=True)
            if actor.role != Role.WORKER:
                raise WorkflowError("forbidden", "Only the worker can cancel.", 403)
            if wf.state not in CANCELLABLE_STATES:
                raise WorkflowError("not_cancellable", f"Workflow is {wf.state}.", 409)
            prev = wf.state
            wf.state, wf.challenge, wf.arm, wf.updated_at = WorkflowState.CANCELLED, None, None, self.clock.now()
            txn.set(WF, wf_id, dump(wf))
            self._audit(txn, wf_id, actor, "cancelled", from_state=prev.value, version=wf.version)
            return wf
        return self.store.run_transaction(fn)

    # ---------- read-back and approval ----------
    def present_readback(self, actor: Actor, wf_id: str) -> tuple[Workflow, dict]:
        """VALIDATED/EXPIRED/AWAITING/ARMED -> AWAITING_CONFIRMATION with a NEW challenge."""
        current = self.get(actor, wf_id)
        self._check_access(current, actor, write=True)
        if actor.role != Role.WORKER:
            raise WorkflowError("forbidden", "Read-back for approval is only offered to the worker in the PWA.", 403)
        if current.state == WorkflowState.EXPIRED:
            fresh = current.model_copy(deep=True)
            self._revalidate(fresh)  # re-validate against today's data before a fresh challenge
            if fresh.state != WorkflowState.VALIDATED or fresh.canonical_hash != current.canonical_hash:
                raise WorkflowError("revalidation_changed", "Record changed on re-validation; edit and review again.", 409)
        elif current.state not in (WorkflowState.VALIDATED, *CONFIRMABLE_STATES):
            if current.state == WorkflowState.DRAFT:
                raise WorkflowError("incomplete", "Draft has unresolved fields; clarify first.", 409)
            raise WorkflowError("invalid_state", f"Workflow is {current.state}.", 409)
        now = self.clock.now()

        def fn(txn):
            wf = self._load(txn, wf_id)
            if wf.version != current.version:
                raise WorkflowError("stale_version", "Draft changed; read back again.", 409, retryable=True)
            prev = wf.state
            wf.challenge = Challenge(challenge_id=secrets.token_urlsafe(18), version=wf.version,
                                     canonical_hash=wf.canonical_hash, actor_uid=actor.uid, issued_at=now,
                                     expires_at=now + dt.timedelta(seconds=self.cfg.challenge_ttl_s))
            wf.arm = None
            wf.state, wf.updated_at = WorkflowState.AWAITING_CONFIRMATION, now
            txn.set(WF, wf_id, dump(wf))
            self._audit(txn, wf_id, actor, "readback_presented", from_state=prev.value, version=wf.version,
                        canonical_hash=wf.canonical_hash, challenge_expires_at=_iso(wf.challenge.expires_at))
            return wf
        wf = self.store.run_transaction(fn)
        return wf, self.readback(wf)

    def mark_readback_spoken(self, actor: Actor, wf_id: str, challenge_id: str) -> None:
        now = self.clock.now()

        def fn(txn):
            wf = self._load(txn, wf_id)
            self._check_access(wf, actor, write=True)
            if wf.state in CONFIRMABLE_STATES and wf.challenge and wf.challenge.challenge_id == challenge_id \
                    and wf.challenge.readback_spoken_at is None:
                wf.challenge.readback_spoken_at = now
                txn.set(WF, wf_id, dump(wf))
                self._audit(txn, wf_id, actor, "readback_spoken", version=wf.version)
        self.store.run_transaction(fn)

    def arm(self, actor: Actor, wf_id: str, final_transcript: str, turn_started_at: dt.datetime,
            recent_agent_text: str = "", is_final: bool = True) -> tuple[bool, str]:
        """Server-side voice arming. Called by the voice bridge on a FINAL input transcription only.

        Never confirms and never executes. Returns (armed, reason)."""
        verdict = grammar.evaluate(final_transcript)
        now = self.clock.now()

        def fn(txn):
            wf = self._load(txn, wf_id)
            self._check_access(wf, actor, write=True)
            changed = self._apply_expiry(txn, wf)
            reason = None
            if actor.role != Role.WORKER:
                reason = "not_worker"
            elif not is_final:
                reason = "partial_transcript"
            elif wf.state != WorkflowState.AWAITING_CONFIRMATION or not wf.challenge:
                reason = f"state_{wf.state.value.lower()}"
            elif wf.challenge.readback_spoken_at is None:
                reason = "readback_not_completed"
            elif turn_started_at < wf.challenge.readback_spoken_at:
                reason = "turn_not_fresh"
            elif now - wf.challenge.readback_spoken_at > dt.timedelta(seconds=self.cfg.arm_window_s * 4):
                reason = "out_of_window"
            elif grammar.looks_like_echo(final_transcript, recent_agent_text):
                reason = "echo"
            elif not verdict.armed:
                reason = verdict.reason
            if reason is None:
                wf.arm = ArmState(armed_at=now, expires_at=now + dt.timedelta(seconds=self.cfg.arm_window_s),
                                  version=wf.version, challenge_id=wf.challenge.challenge_id,
                                  utterance_digest=sha256_hex(final_transcript)[:16])
                wf.state = WorkflowState.ARMED
                changed = True
            if changed:
                wf.updated_at = now
                txn.set(WF, wf_id, dump(wf))
            self._audit(txn, wf_id, actor, "arm_attempt", armed=reason is None, reason=reason or "affirmative",
                        version=wf.version)
            return (reason is None, reason or "affirmative")
        return self.store.run_transaction(fn)

    def confirm(self, actor: Actor, wf_id: str, challenge_id: str, version: int, chash: str,
                method: str) -> tuple[ActionPlan, bool]:
        """Explicit hold-to-confirm / accessible confirm. Atomically: consume challenge, persist the
        immutable ActionPlan, the per-action records and the dispatch intent. Returns (plan, created)."""
        if method not in ("hold", "accessible"):
            raise WorkflowError("invalid_argument", "Unknown confirmation method.")
        if actor.role != Role.WORKER or actor.via != "firebase":
            self.audit_denial(actor, wf_id, "confirm_requires_authenticated_worker")
            raise WorkflowError("forbidden", "Only the authenticated worker can confirm in the PWA.", 403)
        now = self.clock.now()

        def fn(txn):
            wf = self._load(txn, wf_id)
            if actor.uid != wf.owner_uid:
                raise WorkflowError("forbidden", "Not the owner of this workflow.", 403)
            # Idempotent duplicate of an already successful approval.
            if wf.state in POST_APPROVAL_STATES and wf.plan_id:
                plan = ActionPlan.model_validate(txn.get(PLANS, wf.plan_id))
                if plan.challenge_id == challenge_id and plan.version == version and plan.canonical_hash == chash:
                    self._audit(txn, wf_id, actor, "confirm_duplicate_ignored", plan_id=plan.plan_id)
                    return plan, False
                raise WorkflowError("already_confirmed", "This workflow was already approved.", 409)
            expired = self._apply_expiry(txn, wf)
            err = None
            if wf.state not in CONFIRMABLE_STATES or wf.challenge is None:
                err = WorkflowError("challenge_expired" if wf.state == WorkflowState.EXPIRED else "invalid_state",
                                    "Approval expired; review the read-back again." if wf.state == WorkflowState.EXPIRED
                                    else f"Workflow is {wf.state}; not awaiting confirmation.", 409)
            elif wf.challenge.consumed_at is not None or wf.challenge.challenge_id != challenge_id:
                err = WorkflowError("stale_challenge", "Approval code is stale; review the read-back again.", 409)
            elif version != wf.version or wf.challenge.version != wf.version:
                err = WorkflowError("stale_version", "Record changed; review the new read-back.", 409)
            elif chash != wf.canonical_hash or wf.challenge.canonical_hash != wf.canonical_hash:
                err = WorkflowError("hash_mismatch", "Record content does not match the read-back.", 409)
            elif wf.challenge.actor_uid != actor.uid:
                err = WorkflowError("forbidden", "Approval code was issued to another user.", 403)
            if err:
                if expired:
                    wf.updated_at = now
                    txn.set(WF, wf_id, dump(wf))
                self._audit(txn, wf_id, actor, "confirm_rejected", reason=err.code, version=version)
                return err
            voice_armed = wf.state == WorkflowState.ARMED and wf.arm is not None and wf.arm.version == wf.version
            pid = plan_id_for(wf.workflow_id, wf.version, wf.canonical_hash)
            plan = ActionPlan(plan_id=pid, workflow_id=wf_id, version=wf.version, canonical_hash=wf.canonical_hash,
                              challenge_id=challenge_id, approved_by=actor.uid, approved_at=now,
                              confirm_method=method, voice_armed=voice_armed, actions=derive_plan_actions(wf))
            txn.create(PLANS, pid, dump(plan))
            for pa in plan.actions:
                rec = ActionRecord(action_key=pa.action_key, plan_id=pid, workflow_id=wf_id, version=wf.version,
                                   canonical_hash=wf.canonical_hash, action_type=pa.action_type,
                                   state=ActionState.PENDING if pa.applicable else ActionState.SKIPPED,
                                   updated_at=now)
                txn.create(ACTIONS, pa.action_key, dump(rec))
            txn.create(DISPATCH, pid, {"plan_id": pid, "workflow_id": wf_id, "status": "PENDING",
                                       "created_at": _iso(now), "attempts": 0})
            wf.challenge.consumed_at = now
            wf.state, wf.plan_id, wf.updated_at = WorkflowState.CONFIRMED, pid, now
            txn.set(WF, wf_id, dump(wf))
            self._audit(txn, wf_id, actor, "confirmed", plan_id=pid, version=wf.version, canonical_hash=wf.canonical_hash,
                        method=method, voice_armed=voice_armed,
                        actions=[a.action_type.value for a in plan.actions if a.applicable])
            return plan, True

        try:
            out = self.store.run_transaction(fn)
        except AlreadyExists:
            # A concurrent confirm won the race; return the winner idempotently if it matches.
            wf = self.get(actor, wf_id)
            if wf.plan_id:
                plan = ActionPlan.model_validate(self.store.get(PLANS, wf.plan_id))
                if plan.challenge_id == challenge_id:
                    return plan, False
            raise WorkflowError("already_confirmed", "This workflow was already approved.", 409)
        if isinstance(out, WorkflowError):
            raise out
        return out

    # ---------- presentation ----------
    def readback(self, wf: Workflow) -> dict:
        f = wf.fields
        due = f.payment_due_date.strftime("%A, %d %B %Y") if f.payment_due_date else None
        rem = wf.reminder_at.astimezone(IST).strftime("%d %B %Y, %H:%M IST") if wf.reminder_at else None
        amount = f"INR {wf.amount_minor / 100:,.2f}" if wf.amount_minor is not None else None
        acts = [a.value for a in wf.action_types]
        lines = [
            f"Customer: {wf.customer_display} ({f.customer_id})", f"Invoice: {f.invoice_id} (amount from invoice: {amount}; "
            "no payment is recorded)", f"Delivered: {f.delivered_qty} cartons, damaged: {f.damaged_qty}",
            f"Payment due: {due or 'not given'}",
            f"Reminder: {rem + ' (' + (f.reminder_source or 'worker') + ')' if rem else 'none'}",
            "Actions: " + ", ".join(acts),
        ]
        return {"workflow_id": wf.workflow_id, "version": wf.version, "canonical_hash": wf.canonical_hash,
                "challenge_id": wf.challenge.challenge_id if wf.challenge else None,
                "challenge_expires_at": _iso(wf.challenge.expires_at) if wf.challenge else None,
                "text": "; ".join(lines), "lines": lines, "actions": acts, "amount_display": amount,
                "payment_due_display": due, "reminder_display": rem}
