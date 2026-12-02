"""Connector contract. Each connector inspects a deterministic destination and writes idempotently."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from ..schemas import ActionPlan, PlannedAction


class TransientError(Exception):
    """429/5xx/network: safe to retry after reconciliation."""


class PermanentError(Exception):
    """4xx/validation: do not retry automatically."""


@dataclass
class Outcome:
    status: Literal["match", "absent", "conflict"]
    external_ref: str | None = None
    digest: str | None = None
    detail: dict = field(default_factory=dict)


class NotConfiguredConnector:
    """Cloud-mode placeholder when a Workspace resource (Sheet/Calendar) is not yet shared.

    Never writes and never reports success; the receipt shows the action is blocked on setup.
    """

    mode = "pending_setup"

    def __init__(self, name: str, what: str):
        self.name, self.what = name, what

    def inspect(self, pa, plan):
        return Outcome("absent", external_ref=None)

    def write(self, pa, plan):
        # FAILED (not reconciliation): nothing external exists; an authorized retry after setup is safe.
        raise PermanentError(f"{self.what} not configured (PENDING_SETUP)")


class Connector(Protocol):
    name: str
    mode: Literal["mock", "cloud"]

    def inspect(self, pa: PlannedAction, plan: ActionPlan) -> Outcome:
        """Independent read of the deterministic destination; never writes."""

    def write(self, pa: PlannedAction, plan: ActionPlan) -> None:
        """Idempotent create/update of the deterministic destination."""
