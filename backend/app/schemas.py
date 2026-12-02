"""Domain models. Server-owned; nothing here is trusted from a model or browser."""
from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class WorkflowState(StrEnum):
    DRAFT = "DRAFT"
    VALIDATED = "VALIDATED"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    ARMED = "ARMED"
    CONFIRMED = "CONFIRMED"
    EXECUTING = "EXECUTING"
    COMPLETED = "COMPLETED"
    PARTIAL_FAILURE = "PARTIAL_FAILURE"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


EDITABLE_STATES = {WorkflowState.DRAFT, WorkflowState.VALIDATED, WorkflowState.AWAITING_CONFIRMATION,
                   WorkflowState.ARMED, WorkflowState.EXPIRED}
CONFIRMABLE_STATES = {WorkflowState.AWAITING_CONFIRMATION, WorkflowState.ARMED}
POST_APPROVAL_STATES = {WorkflowState.CONFIRMED, WorkflowState.EXECUTING, WorkflowState.COMPLETED,
                        WorkflowState.PARTIAL_FAILURE}
CANCELLABLE_STATES = EDITABLE_STATES


class ActionType(StrEnum):
    UPDATE_LEDGER = "update_ledger"
    LOG_VISIT = "log_visit"
    RAISE_CLAIM = "raise_claim"
    SET_REMINDER = "set_reminder"


ACTION_ORDER = [ActionType.UPDATE_LEDGER, ActionType.LOG_VISIT, ActionType.RAISE_CLAIM, ActionType.SET_REMINDER]


class ActionState(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"


TERMINAL_OK = {ActionState.SUCCEEDED, ActionState.SKIPPED}


class Role(StrEnum):
    WORKER = "worker"
    MANAGER = "manager"
    ENTERPRISE_ADAPTER = "enterprise_adapter"
    TASKS = "tasks"


class Actor(BaseModel):
    """Authenticated principal. Built only by auth code from verified tokens."""
    model_config = ConfigDict(frozen=True)
    uid: str
    role: Role
    email: str | None = None
    via: Literal["firebase", "enterprise", "internal", "test"] = "firebase"


class DraftFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: str | None = None
    invoice_id: str | None = None
    delivered_qty: int | None = None
    damaged_qty: int | None = None
    payment_due_date: dt.date | None = None
    payment_due_text: str | None = None  # raw relative phrase kept for audit/clarification
    reminder_time: str | None = None  # "HH:MM" Asia/Kolkata
    reminder_source: Literal["default", "worker"] | None = None
    reminder_opt_out: bool = False
    duplicate_acknowledged: bool = False


class Issue(BaseModel):
    field: str
    code: str
    message: str
    blocking: bool = True
    options: list[str] = Field(default_factory=list)


class Challenge(BaseModel):
    challenge_id: str
    version: int
    canonical_hash: str
    actor_uid: str
    issued_at: dt.datetime
    expires_at: dt.datetime
    readback_spoken_at: dt.datetime | None = None
    consumed_at: dt.datetime | None = None


class ArmState(BaseModel):
    armed_at: dt.datetime
    expires_at: dt.datetime
    version: int
    challenge_id: str
    utterance_digest: str


class Workflow(BaseModel):
    workflow_id: str
    owner_uid: str
    source: Literal["voice", "ui", "enterprise"] = "voice"
    state: WorkflowState = WorkflowState.DRAFT
    version: int = 1
    fields: DraftFields = Field(default_factory=DraftFields)
    customer_display: str | None = None
    amount_minor: int | None = None
    currency: str = "INR"
    reminder_at: dt.datetime | None = None
    action_types: list[ActionType] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    canonical_hash: str | None = None
    challenge: Challenge | None = None
    arm: ArmState | None = None
    plan_id: str | None = None
    created_at: dt.datetime
    updated_at: dt.datetime


class PlannedAction(BaseModel):
    model_config = ConfigDict(frozen=True)
    action_type: ActionType
    action_key: str
    applicable: bool
    payload: dict


class ActionPlan(BaseModel):
    """Immutable approved action plan; created only by a successful confirmation."""
    model_config = ConfigDict(frozen=True)
    plan_id: str
    workflow_id: str
    version: int
    canonical_hash: str
    challenge_id: str
    approved_by: str
    approved_at: dt.datetime
    confirm_method: Literal["hold", "accessible"]
    voice_armed: bool
    actions: list[PlannedAction]


class ActionRecord(BaseModel):
    action_key: str
    plan_id: str
    workflow_id: str
    version: int
    canonical_hash: str
    action_type: ActionType
    state: ActionState = ActionState.PENDING
    attempts: int = 0
    fence: int = 0
    lease_owner: str | None = None
    lease_expires_at: dt.datetime | None = None
    external_ref: str | None = None
    result_digest: str | None = None
    error: str | None = None
    retryable: bool | None = None
    updated_at: dt.datetime


class AuditEvent(BaseModel):
    event_id: str
    workflow_id: str | None
    actor_uid: str | None
    actor_role: str | None
    kind: str
    detail: dict = Field(default_factory=dict)
    at: dt.datetime
