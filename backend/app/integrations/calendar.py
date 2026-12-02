"""Google Calendar reminder with deterministic base32hex event ID, GET-before-insert, read-back."""
from __future__ import annotations

import datetime as dt

from ..schemas import ActionPlan, PlannedAction
from .base import Outcome, PermanentError, TransientError


def event_body(pa: PlannedAction) -> dict:
    p = pa.payload
    start = dt.datetime.fromisoformat(p["reminder_at"])
    end = start + dt.timedelta(minutes=15)
    return {
        "id": p["event_id"],
        "summary": f"FieldVoice demo: payment due {p['invoice_id']} ({p['customer_display']})",
        "description": (f"Synthetic demo reminder. Invoice {p['invoice_id']}, due {p['payment_due_date']}. "
                        "No payment has been recorded. Workflow " + p["workflow_id"]),
        "start": {"dateTime": start.isoformat(), "timeZone": "Asia/Kolkata"},
        "end": {"dateTime": end.isoformat(), "timeZone": "Asia/Kolkata"},
        "extendedProperties": {"private": {"fv_action_key": pa.action_key, "fv_workflow_id": p["workflow_id"]}},
    }


def _same_instant(a: str | None, b: str | None) -> bool:
    try:
        return dt.datetime.fromisoformat(a.replace("Z", "+00:00")) == dt.datetime.fromisoformat(b.replace("Z", "+00:00"))
    except Exception:
        return False


def _err(e) -> Exception:
    status = getattr(getattr(e, "resp", None), "status", None)
    if status in (429, 500, 502, 503, 504) or status is None:
        return TransientError(f"calendar http {status}")
    return PermanentError(f"calendar http {status}")


class CalendarReminder:
    name, mode = "google_calendar", "cloud"

    def __init__(self, calendar_id: str, credentials):
        from googleapiclient.discovery import build
        self.cal = calendar_id
        self.svc = build("calendar", "v3", credentials=credentials, cache_discovery=False)

    def _get(self, event_id: str) -> dict | None:
        from googleapiclient.errors import HttpError
        try:
            return self.svc.events().get(calendarId=self.cal, eventId=event_id).execute(num_retries=1)
        except HttpError as e:
            if getattr(e.resp, "status", None) in (404, 410):
                return None
            raise _err(e) from e

    def inspect(self, pa, plan):
        want = event_body(pa)
        got = self._get(want["id"])
        ref = f"calendar:event/{want['id']}"
        if got is None:
            return Outcome("absent", external_ref=ref)
        priv = (got.get("extendedProperties") or {}).get("private") or {}
        if got.get("status") != "cancelled" and priv.get("fv_action_key") == pa.action_key and \
                _same_instant(got.get("start", {}).get("dateTime"), want["start"]["dateTime"]):
            return Outcome("match", external_ref=ref, detail={"htmlLink_present": bool(got.get("htmlLink"))})
        return Outcome("conflict", external_ref=ref, detail={"reason": "event id exists with different content/status"})

    def write(self, pa, plan):
        from googleapiclient.errors import HttpError
        if not pa.payload.get("reminder_at"):
            raise PermanentError("no reminder time approved")
        try:
            self.svc.events().insert(calendarId=self.cal, body=event_body(pa), sendUpdates="none").execute(num_retries=0)
        except HttpError as e:
            if getattr(e.resp, "status", None) == 409:
                return  # duplicate ID: inspect() reconciles; never create a second ID
            raise _err(e) from e
