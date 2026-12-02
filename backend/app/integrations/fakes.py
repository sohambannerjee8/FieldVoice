"""MOCK connectors for local mode and tests. Results are labeled mock and never count as live evidence."""
from __future__ import annotations

import threading

from ..schemas import ActionPlan, PlannedAction
from ..store import Store
from .base import Outcome, PermanentError, TransientError
from .calendar import _same_instant, event_body
from .sheets import ledger_row_values, reserve_row


class FakeSheets:
    name, mode = "mock_sheets", "mock"

    def __init__(self, store: Store):
        self.store = store
        self.rows: dict[int, list[str]] = {}
        self.write_calls = 0
        self.lose_response_once = False  # simulate success with lost response
        self._lock = threading.Lock()

    def inspect(self, pa, plan):
        row = reserve_row(self.store, pa.action_key, pa.payload["workflow_id"])
        got = self.rows.get(row)
        ref = f"mock-sheets:Ledger!A{row}:K{row}"
        if not got:
            return Outcome("absent", external_ref=ref)
        if got == ledger_row_values(pa, plan):
            return Outcome("match", external_ref=ref)
        return Outcome("conflict", external_ref=ref, detail={"reason": "row differs"})

    def write(self, pa, plan):
        row = reserve_row(self.store, pa.action_key, pa.payload["workflow_id"])
        with self._lock:
            if self.rows.get(row):
                return
            self.write_calls += 1
            self.rows[row] = ledger_row_values(pa, plan)
        if self.lose_response_once:
            self.lose_response_once = False
            raise TransientError("simulated timeout after external success")


class FakeCalendar:
    name, mode = "mock_calendar", "mock"

    def __init__(self):
        self.events: dict[str, dict] = {}
        self.insert_calls = 0

    def inspect(self, pa, plan):
        want = event_body(pa)
        got = self.events.get(want["id"])
        ref = f"mock-calendar:event/{want['id']}"
        if got is None:
            return Outcome("absent", external_ref=ref)
        ok = got["extendedProperties"]["private"]["fv_action_key"] == pa.action_key and \
            _same_instant(got["start"]["dateTime"], want["start"]["dateTime"])
        return Outcome("match" if ok else "conflict", external_ref=ref)

    def write(self, pa, plan):
        body = event_body(pa)
        if body["id"] in self.events:
            return
        self.insert_calls += 1
        self.events[body["id"]] = body


class FaultInjector:
    """Wraps a connector; fails the first write attempt(s) for a configured action type (test env only)."""

    def __init__(self, inner, fail_times: int = 1, permanent: bool = False):
        self.inner, self.fail_times, self.permanent = inner, fail_times, permanent
        self.name, self.mode = inner.name, inner.mode

    def inspect(self, pa: PlannedAction, plan: ActionPlan):
        return self.inner.inspect(pa, plan)

    def write(self, pa, plan):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise (PermanentError if self.permanent else TransientError)("injected test failure")
        return self.inner.write(pa, plan)
