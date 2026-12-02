"""Request bodies. These carry data only; never identity, role or approval authority."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DraftPatch(BaseModel):
    customer_id: str | None = None
    invoice_id: str | None = None
    delivered_qty: int | None = None
    damaged_qty: int | None = None
    payment_due_text: str | None = None
    reminder_time: str | None = None
    reminder_source: Literal["default", "worker"] | None = None
    reminder_opt_out: bool | None = None
    duplicate_acknowledged: bool | None = None

    def as_patch(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if v is not None}


class CreateDraftBody(BaseModel):
    patch: DraftPatch = Field(default_factory=DraftPatch)
    source: Literal["voice", "ui"] = "ui"


class UpdateDraftBody(BaseModel):
    patch: DraftPatch
    expected_version: int | None = None


class ConfirmBody(BaseModel):
    challenge_id: str
    version: int
    canonical_hash: str
    method: Literal["hold", "accessible"]


class SessionBody(BaseModel):
    workflow_id: str | None = None
