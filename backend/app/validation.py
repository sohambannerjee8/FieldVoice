"""Grounding and validation against synthetic master data. Pure functions."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from .clock import IST
from .dates import parse_hhmm, resolve
from .schemas import ActionType, DraftFields, Issue

DEFAULT_REMINDER = "09:00"


@dataclass
class MasterData:
    customers: dict[str, dict]
    invoices: dict[str, dict]

    @classmethod
    def from_lists(cls, customers: list[dict], invoices: list[dict]) -> "MasterData":
        return cls({c["customer_id"]: c for c in customers}, {i["invoice_id"]: i for i in invoices})

    def search_customers(self, query: str) -> list[dict]:
        q = " ".join((query or "").lower().split())
        if not q:
            return []
        out = []
        for c in self.customers.values():
            names = [c["name"].lower(), *c.get("aliases", [])]
            if q == c["customer_id"].lower() or any(q == n or q in n or n in q for n in names):
                out.append(c)
        return out

    def open_invoices(self, customer_id: str) -> list[dict]:
        return [i for i in self.invoices.values() if i["customer_id"] == customer_id and i["status"] == "OPEN"]


def normalise_invoice_id(raw: str | None) -> str | None:
    if raw is None:
        return None
    s = re.sub(r"[\s_.]+", "", str(raw).upper())
    m = re.fullmatch(r"(?:INV)?-?(\d{3,6})", s)
    return f"INV-{m[1]}" if m else s


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)
    customer_display: str | None = None
    amount_minor: int | None = None
    payment_due_date: dt.date | None = None
    reminder_at: dt.datetime | None = None
    action_types: list[ActionType] = field(default_factory=list)

    @property
    def blocking(self) -> list[Issue]:
        return [i for i in self.issues if i.blocking]


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def validate(fields: DraftFields, md: MasterData, today: dt.date, already_logged_invoices: set[str]) -> ValidationResult:
    r = ValidationResult()
    add = r.issues.append

    cust = md.customers.get(fields.customer_id) if fields.customer_id else None
    if not fields.customer_id:
        add(Issue(field="customer_id", code="missing", message="Which customer was this delivery for?"))
    elif cust is None:
        add(Issue(field="customer_id", code="unknown_customer", message="Customer not found in master data.",
                  options=[c["name"] for c in md.customers.values()]))
    else:
        r.customer_display = cust["name"]

    inv = None
    if not fields.invoice_id:
        opts = [i["invoice_id"] for i in md.open_invoices(cust["customer_id"])] if cust else []
        add(Issue(field="invoice_id", code="missing", message="Which invoice number is this delivery against?",
                  options=opts))
    else:
        inv = md.invoices.get(fields.invoice_id)
        if inv is None:
            add(Issue(field="invoice_id", code="unknown_invoice", message=f"Invoice {fields.invoice_id} not found."))
        elif cust is not None and inv["customer_id"] != cust["customer_id"]:
            add(Issue(field="invoice_id", code="invoice_customer_mismatch",
                      message=f"Invoice {inv['invoice_id']} belongs to a different customer.",
                      options=[i["invoice_id"] for i in md.open_invoices(cust["customer_id"])]))
            inv = None
        elif inv["status"] != "OPEN":
            add(Issue(field="invoice_id", code="invoice_not_open", message="Invoice is not open."))
            inv = None
        else:
            r.amount_minor = int(inv["amount_minor"])

    dq, gq = fields.delivered_qty, fields.damaged_qty
    if dq is None:
        add(Issue(field="delivered_qty", code="missing", message="How many cartons were delivered?"))
    elif not _is_int(dq) or dq <= 0:
        add(Issue(field="delivered_qty", code="invalid_quantity", message="Delivered quantity must be a positive whole number."))
    elif inv is not None and dq > int(inv["cartons"]):
        add(Issue(field="delivered_qty", code="overdelivery",
                  message=f"Delivered {dq} exceeds invoice quantity {inv['cartons']}. Please check."))
    if gq is None:
        add(Issue(field="damaged_qty", code="missing", message="Were any cartons damaged? How many?"))
    elif not _is_int(gq) or gq < 0:
        add(Issue(field="damaged_qty", code="invalid_quantity", message="Damaged quantity must be zero or a positive whole number."))
    elif _is_int(dq) and dq is not None and dq > 0 and gq > dq:
        add(Issue(field="damaged_qty", code="damage_exceeds_delivered", message="Damaged cannot exceed delivered."))

    due = fields.payment_due_date
    if due is None and fields.payment_due_text:
        res = resolve(fields.payment_due_text, today)
        if res["date"] is None:
            add(Issue(field="payment_due_date", code="ambiguous_date" if res["ambiguous"] else "invalid_date",
                      message=f"Please give the exact payment due date for '{fields.payment_due_text}'."))
        else:
            due = res["date"]
    if due is not None and due < today:
        add(Issue(field="payment_due_date", code="past_date", message="Payment due date is in the past."))
        due = None
    r.payment_due_date = due

    if due is not None and not fields.reminder_opt_out:
        hm = parse_hhmm(fields.reminder_time)
        if fields.reminder_time and hm is None:
            add(Issue(field="reminder_time", code="invalid_time", message="Reminder time must be HH:MM."))
        elif hm is None:
            add(Issue(field="reminder_time", code="consent_needed",
                      message=f"Shall I set a payment reminder at {DEFAULT_REMINDER} IST on the due date?"))
        else:
            r.reminder_at = dt.datetime(due.year, due.month, due.day, hm[0], hm[1], tzinfo=IST)

    if fields.invoice_id and fields.invoice_id in already_logged_invoices and not fields.duplicate_acknowledged:
        add(Issue(field="invoice_id", code="invoice_already_logged",
                  message=f"A delivery for {fields.invoice_id} was already logged. Is this a separate new delivery?"))

    acts = [ActionType.UPDATE_LEDGER, ActionType.LOG_VISIT]
    if _is_int(gq) and gq is not None and gq > 0:
        acts.append(ActionType.RAISE_CLAIM)
    if r.reminder_at is not None:
        acts.append(ActionType.SET_REMINDER)
    r.action_types = acts
    return r
