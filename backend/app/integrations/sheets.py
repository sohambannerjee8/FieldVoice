"""Google Sheets ledger: reserved row + fixed-range RAW update + read-back. Never appends."""
from __future__ import annotations

from ..clock import IST
from ..schemas import ActionPlan, PlannedAction
from ..store import Store
from .base import Outcome, PermanentError, TransientError

RESERVATIONS, COUNTERS = "ledger_row_reservations", "counters"
HEADER = ["workflow_id", "action_key", "approved_at_ist", "customer_id", "customer", "invoice_id", "delivered_qty",
          "damaged_qty", "payment_due_date", "invoice_amount_inr", "source"]
FIRST_DATA_ROW = 2


def ledger_row_values(pa: PlannedAction, plan: ActionPlan) -> list[str]:
    p = pa.payload
    amt = f"{p['amount_minor'] / 100:.2f}" if p.get("amount_minor") is not None else ""
    return [p["workflow_id"], pa.action_key, plan.approved_at.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S"),
            p["customer_id"], p["customer_display"], p["invoice_id"], str(p["delivered_qty"]), str(p["damaged_qty"]),
            p.get("payment_due_date") or "", amt, "FieldVoice (synthetic demo data)"]


def reserve_row(store: Store, akey: str, workflow_id: str) -> int:
    """Transactionally reserve a unique ledger row for this action key (stable across retries)."""
    def fn(t):
        r = t.get(RESERVATIONS, akey)
        if r:
            return int(r["row"])
        c = t.get(COUNTERS, "ledger") or {"next_row": FIRST_DATA_ROW}
        row = int(c["next_row"])
        t.set(COUNTERS, "ledger", {"next_row": row + 1})
        t.create(RESERVATIONS, akey, {"row": row, "workflow_id": workflow_id, "action_key": akey})
        return row
    return store.run_transaction(fn)


def _http_error(e) -> Exception:
    status = getattr(getattr(e, "resp", None), "status", None)
    if status in (429, 500, 502, 503, 504) or status is None:
        return TransientError(f"sheets http {status}")
    return PermanentError(f"sheets http {status}")


class SheetsLedger:
    name, mode = "google_sheets", "cloud"

    def __init__(self, store: Store, spreadsheet_id: str, tab: str, credentials):
        from googleapiclient.discovery import build
        self.store, self.sid, self.tab = store, spreadsheet_id, tab
        self.svc = build("sheets", "v4", credentials=credentials, cache_discovery=False)

    def _range(self, row: int) -> str:
        return f"{self.tab}!A{row}:K{row}"

    def read_row(self, row: int) -> list[str]:
        from googleapiclient.errors import HttpError
        try:
            res = self.svc.spreadsheets().values().get(spreadsheetId=self.sid, range=self._range(row),
                                                       valueRenderOption="FORMATTED_VALUE").execute(num_retries=1)
        except HttpError as e:
            raise _http_error(e) from e
        vals = (res.get("values") or [[]])[0]
        return [str(v) for v in vals]

    def inspect(self, pa, plan):
        row = reserve_row(self.store, pa.action_key, pa.payload["workflow_id"])
        got = self.read_row(row)
        ref = f"sheets:{self.sid[:6]}…/{self._range(row)}"
        if not any(got):
            return Outcome("absent", external_ref=ref)
        want = ledger_row_values(pa, plan)
        if got[:len(want)] == want:
            return Outcome("match", external_ref=ref)
        foreign = len(got) > 1 and got[1] != pa.action_key
        return Outcome("conflict", external_ref=ref,
                       detail={"reason": "row holds another workflow" if foreign else "row differs from approved values"})

    def write(self, pa, plan):
        from googleapiclient.errors import HttpError
        row = reserve_row(self.store, pa.action_key, pa.payload["workflow_id"])
        if any(self.read_row(row)):
            return  # never overwrite; inspect() classifies
        try:
            self.svc.spreadsheets().values().update(
                spreadsheetId=self.sid, range=self._range(row), valueInputOption="RAW",
                body={"values": [ledger_row_values(pa, plan)]}).execute(num_retries=0)
        except HttpError as e:
            raise _http_error(e) from e

    def ensure_header(self) -> None:
        self.svc.spreadsheets().values().update(spreadsheetId=self.sid, range=f"{self.tab}!A1:K1",
                                                valueInputOption="RAW", body={"values": [HEADER]}).execute()
