import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.clock import IST, FixedClock  # noqa: E402
from app.execution import Executor  # noqa: E402
from app.integrations.fakes import FakeCalendar, FakeSheets  # noqa: E402
from app.integrations.records import ClaimConnector, VisitConnector  # noqa: E402
from app.schemas import ActionType, Actor, Role  # noqa: E402
from app.seed_data import CUSTOMERS, INVOICES  # noqa: E402
from app.store import MemoryStore  # noqa: E402
from app.validation import MasterData  # noqa: E402
from app.workflow import WorkflowService  # noqa: E402

WORKER = Actor(uid="uid-worker", role=Role.WORKER, via="firebase")
OTHER_WORKER = Actor(uid="uid-other", role=Role.WORKER, via="firebase")
MANAGER = Actor(uid="uid-manager", role=Role.MANAGER, via="firebase")
ADAPTER = Actor(uid="uid-worker", role=Role.ENTERPRISE_ADAPTER, via="enterprise")

HERO = {"customer_id": "C001", "invoice_id": "INV-2291", "delivered_qty": 12, "damaged_qty": 1,
        "payment_due_text": "Friday", "reminder_time": "09:00", "reminder_source": "default"}


class Env:
    def __init__(self):
        self.clock = FixedClock(dt.datetime(2026, 12, 2, 10, 0, tzinfo=IST))
        self.store = MemoryStore()
        self.md = MasterData.from_lists(CUSTOMERS, INVOICES)
        self.svc = WorkflowService(self.store, self.md, self.clock)
        self.sheets = FakeSheets(self.store)
        self.calendar = FakeCalendar()
        self.connectors = {ActionType.UPDATE_LEDGER: self.sheets, ActionType.LOG_VISIT: VisitConnector(self.store),
                           ActionType.RAISE_CLAIM: ClaimConnector(self.store),
                           ActionType.SET_REMINDER: self.calendar}
        self.ex = Executor(self.store, self.svc, self.connectors, sleep=lambda s: None)

    def business_writes(self) -> dict:
        return {"sheets": len(self.sheets.rows), "visits": len(self.store.dump("visits")),
                "claims": len(self.store.dump("demo_claims")), "calendar": len(self.calendar.events)}

    def ready(self, fields=None, actor=WORKER):
        wf = self.svc.create_draft(actor, fields or HERO)
        wf, rb = self.svc.present_readback(actor, wf.workflow_id)
        return wf, rb

    def confirm(self, wf, rb, actor=WORKER, method="hold"):
        return self.svc.confirm(actor, wf.workflow_id, rb["challenge_id"], rb["version"], rb["canonical_hash"], method)


@pytest.fixture
def env():
    return Env()
