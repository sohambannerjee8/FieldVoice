"""Environment configuration. Cloud mode fails closed on missing required config."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _list(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


_EMAIL_RE = __import__("re").compile(r"^[^@\s=,|]+@[^@\s=,|]+\.[^@\s=,|]+$")
_UID_RE = __import__("re").compile(r"^[A-Za-z0-9_-]{6,128}$")


def parse_user_map(v: str | None) -> tuple[dict[str, str], list[str]]:
    """Strictly parse ENTERPRISE_USER_MAP = "email=uid,email2=uid2".

    Returns (mapping, problems). Problems name the entry position only, never the value, so
    diagnostics don't leak emails or UIDs. Any problem makes cloud mode fail closed."""
    out: dict[str, str] = {}
    problems: list[str] = []
    for i, pair in enumerate(_list(v), start=1):
        email, sep, uid = pair.rpartition("=")
        email, uid = email.strip().lower(), uid.strip()
        if not sep or not _EMAIL_RE.match(email) or not _UID_RE.match(uid):
            problems.append(f"ENTERPRISE_USER_MAP entry {i} is malformed (expected email=firebase_uid)")
            continue
        if email in out:
            problems.append(f"ENTERPRISE_USER_MAP entry {i} duplicates an earlier email")
            continue
        out[email] = uid
    return out, problems


def _map(v: str | None) -> dict[str, str]:
    return parse_user_map(v)[0]


@dataclass
class Settings:
    app_mode: str = "local_mock"  # local_mock | cloud
    project: str = ""
    live_model: str = "gemini-3.8-live"
    live_location: str = "asia-south1"
    live_fallback_approval_ref: str = ""
    firestore_database: str = "(default)"
    firestore_prefix: str = ""
    firebase_project: str = ""
    firebase_web_api_key: str = ""  # public browser key (restricted); not a secret
    worker_uids: list[str] = field(default_factory=list)
    manager_uids: list[str] = field(default_factory=list)
    allowed_origins: list[str] = field(default_factory=list)
    sheets_spreadsheet_id: str = ""
    sheets_tab: str = "Ledger"
    calendar_id: str = ""
    internal_audience: str = ""
    enterprise_adapter_sas: list[str] = field(default_factory=list)
    enterprise_user_map: dict[str, str] = field(default_factory=dict)
    pwa_base_url: str = ""
    workspace_impersonate_sa: str = ""  # local cloud-mode only
    max_voice_session_s: int = 300
    challenge_ttl_s: int = 120
    arm_window_s: int = 30
    hold_duration_ms: int = 1500
    task_caller_sa: str = ""
    tasks_location: str = "asia-south1"
    tasks_queue: str = ""
    fault_inject: str = ""  # e.g. "raise_claim:1"; honoured only when fault_injection_allowed
    fault_injection_allowed: bool = False
    voice_enabled: bool = True
    enterprise_user_map_problems: list[str] = field(default_factory=list)

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        e = env if env is not None else os.environ
        return cls(
            app_mode=e.get("APP_MODE", "local_mock"),
            project=e.get("GOOGLE_CLOUD_PROJECT", ""),
            live_model=e.get("LIVE_MODEL", "gemini-3.8-live"),
            live_location=e.get("LIVE_LOCATION", "asia-south1"),
            live_fallback_approval_ref=e.get("LIVE_FALLBACK_APPROVAL_REF", ""),
            firestore_database=e.get("FIRESTORE_DATABASE", "(default)"),
            firestore_prefix=e.get("FIRESTORE_PREFIX", ""),
            firebase_project=e.get("FIREBASE_PROJECT_ID", e.get("GOOGLE_CLOUD_PROJECT", "")),
            firebase_web_api_key=e.get("FIREBASE_WEB_API_KEY", ""),
            worker_uids=_list(e.get("WORKER_UIDS")),
            manager_uids=_list(e.get("MANAGER_UIDS")),
            allowed_origins=_list(e.get("ALLOWED_ORIGINS")),
            sheets_spreadsheet_id=e.get("SHEETS_SPREADSHEET_ID", ""),
            sheets_tab=e.get("SHEETS_LEDGER_TAB", "Ledger"),
            calendar_id=e.get("CALENDAR_ID", ""),
            internal_audience=e.get("INTERNAL_AUDIENCE", ""),
            enterprise_adapter_sas=[s.lower() for s in _list(e.get("ENTERPRISE_ADAPTER_SA"))],
            enterprise_user_map=parse_user_map(e.get("ENTERPRISE_USER_MAP"))[0],
            enterprise_user_map_problems=parse_user_map(e.get("ENTERPRISE_USER_MAP"))[1],
            pwa_base_url=e.get("PWA_BASE_URL", ""),
            workspace_impersonate_sa=e.get("WORKSPACE_IMPERSONATE_SA", ""),
            max_voice_session_s=int(e.get("MAX_VOICE_SESSION_SECONDS", "300")),
            challenge_ttl_s=int(e.get("CHALLENGE_TTL_SECONDS", "120")),
            arm_window_s=int(e.get("ARM_WINDOW_SECONDS", "30")),
            hold_duration_ms=int(e.get("HOLD_DURATION_MS", "1500")),
            task_caller_sa=e.get("TASK_CALLER_SERVICE_ACCOUNT", "").lower(),
            tasks_location=e.get("TASKS_LOCATION", "asia-south1"),
            tasks_queue=e.get("TASKS_QUEUE", ""),
            fault_inject=e.get("FAULT_INJECT", ""),
            fault_injection_allowed=e.get("FAULT_INJECTION_ALLOWED", "false").lower() == "true",
            voice_enabled=e.get("VOICE_ENABLED", "true").lower() == "true",
        )

    def problems(self) -> list[str]:
        """Missing/malformed config. In cloud mode any problem means not ready + no execution."""
        p = []
        if self.app_mode not in ("local_mock", "cloud"):
            p.append("APP_MODE must be local_mock or cloud")
        if self.live_model == "gemini-live-2.5-flash-native-audio" and not self.live_fallback_approval_ref:
            p.append("fallback Live model selected without LIVE_FALLBACK_APPROVAL_REF")
        if not (60 <= self.max_voice_session_s <= 600):
            p.append("MAX_VOICE_SESSION_SECONDS must be 60..600")
        if not (30 <= self.challenge_ttl_s <= 600):
            p.append("CHALLENGE_TTL_SECONDS must be 30..600")
        if self.app_mode == "cloud":
            # Sheets/Calendar are PENDING_SETUP, not required: they need owner Workspace sharing.
            # Their connectors report "not configured" until SHEETS_SPREADSHEET_ID / CALENDAR_ID are set.
            for name, val in [("GOOGLE_CLOUD_PROJECT", self.project), ("FIREBASE_PROJECT_ID", self.firebase_project),
                              ("WORKER_UIDS", self.worker_uids), ("MANAGER_UIDS", self.manager_uids),
                              ("ALLOWED_ORIGINS", self.allowed_origins),
                              ("INTERNAL_AUDIENCE", self.internal_audience), ("LIVE_MODEL", self.live_model),
                              ("LIVE_LOCATION", self.live_location)]:
                if not val:
                    p.append(f"{name} is required in cloud mode")
            if set(self.worker_uids) & set(self.manager_uids):
                p.append("WORKER_UIDS and MANAGER_UIDS overlap")
            p.extend(self.enterprise_user_map_problems)
            if any(uid not in self.worker_uids for uid in self.enterprise_user_map.values()):
                p.append("ENTERPRISE_USER_MAP maps to a UID that is not in WORKER_UIDS")
            if self.fault_inject and not self.fault_injection_allowed:
                p.append("FAULT_INJECT set without FAULT_INJECTION_ALLOWED")
        return p

    @property
    def is_mock(self) -> bool:
        return self.app_mode == "local_mock"
