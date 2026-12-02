"""Composition root: build the store, connectors, services and auth from Settings."""
from __future__ import annotations

from .auth import Authenticator, FirebaseVerifier, OidcVerifier
from .clock import SystemClock
from .config import Settings
from .execution import Executor
from .integrations.fakes import FakeCalendar, FakeSheets, FaultInjector
from .integrations.records import ClaimConnector, DemoClaimsService, VisitConnector
from .schemas import ActionType
from .seed_data import CUSTOMERS, INVOICES
from .store import FirestoreStore, MemoryStore, Store
from .validation import MasterData
from .workflow import ApprovalConfig, WorkflowService


def _workspace_credentials(settings: Settings):
    """ADC, optionally impersonating the connector SA, with Workspace scopes (cloud mode)."""
    import google.auth
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/calendar",
              "https://www.googleapis.com/auth/cloud-platform"]
    creds, _ = google.auth.default(scopes=scopes)
    if settings.workspace_impersonate_sa:
        from google.auth import impersonated_credentials
        creds = impersonated_credentials.Credentials(source_credentials=creds,
                                                     target_principal=settings.workspace_impersonate_sa,
                                                     target_scopes=scopes)
    return creds


class Container:
    def __init__(self, settings: Settings, store: Store | None = None, clock=None):
        self.settings = settings
        self.clock = clock or SystemClock()
        self.md = MasterData.from_lists(CUSTOMERS, INVOICES)
        self.store = store or self._build_store()
        self.demo_claims = DemoClaimsService(self.store)
        self.connectors = self._build_connectors()
        self.svc = WorkflowService(self.store, self.md, self.clock,
                                   ApprovalConfig(settings.challenge_ttl_s, settings.arm_window_s))
        self.executor = Executor(self.store, self.svc, self.connectors)
        self.auth = self._build_auth()
        self.dispatcher = self._build_dispatcher()

    def _build_dispatcher(self):
        from .dispatch import CloudTasksDispatcher, InlineDispatcher
        s = self.settings
        if s.is_mock or not (s.tasks_queue and s.task_caller_sa and s.internal_audience):
            return InlineDispatcher(self.executor)
        return CloudTasksDispatcher(self.executor, self.store, s.project, s.tasks_location, s.tasks_queue,
                                    s.internal_audience, s.task_caller_sa, s.internal_audience)

    def _build_store(self) -> Store:
        if self.settings.is_mock:
            return MemoryStore()
        return FirestoreStore(self.settings.project, self.settings.firestore_database, self.settings.firestore_prefix)

    def _build_connectors(self) -> dict:
        s = self.settings
        if s.is_mock:
            conns = {ActionType.UPDATE_LEDGER: FakeSheets(self.store), ActionType.LOG_VISIT: VisitConnector(self.store),
                     ActionType.RAISE_CLAIM: ClaimConnector(self.store, self.demo_claims),
                     ActionType.SET_REMINDER: FakeCalendar()}
        else:
            from .integrations.base import NotConfiguredConnector
            from .integrations.calendar import CalendarReminder
            from .integrations.sheets import SheetsLedger
            creds = _workspace_credentials(s) if (s.sheets_spreadsheet_id or s.calendar_id) else None
            ledger = (SheetsLedger(self.store, s.sheets_spreadsheet_id, s.sheets_tab, creds)
                      if s.sheets_spreadsheet_id else NotConfiguredConnector("google_sheets", "Google Sheet ledger"))
            reminder = (CalendarReminder(s.calendar_id, creds)
                        if s.calendar_id else NotConfiguredConnector("google_calendar", "Google Calendar"))
            conns = {ActionType.UPDATE_LEDGER: ledger, ActionType.LOG_VISIT: VisitConnector(self.store),
                     ActionType.RAISE_CLAIM: ClaimConnector(self.store, self.demo_claims),
                     ActionType.SET_REMINDER: reminder}
        if s.fault_inject and s.fault_injection_allowed:
            for spec in s.fault_inject.split(","):
                name, _, n = spec.partition(":")
                try:
                    at = ActionType(name.strip())
                except ValueError:
                    continue
                conns[at] = FaultInjector(conns[at], fail_times=int(n or "1"))
        return conns

    def _build_auth(self) -> Authenticator:
        s = self.settings
        firebase = None if s.is_mock else FirebaseVerifier(s.firebase_project)
        oidc = None if (s.is_mock and not s.internal_audience) else (
            OidcVerifier(s.internal_audience) if s.internal_audience else None)
        return Authenticator(s, self.store, firebase, oidc, self.clock)
