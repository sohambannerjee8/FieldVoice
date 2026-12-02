"""Relative date resolution against the injected clock (Asia/Kolkata)."""
from __future__ import annotations

import datetime as dt
import re

WEEKDAYS = {
    0: ["monday", "mon", "somvar", "सोमवार", "मंडे"],
    1: ["tuesday", "tue", "mangalvar", "मंगलवार", "ट्यूजडे"],
    2: ["wednesday", "wed", "budhvar", "बुधवार", "वेडनेसडे"],
    3: ["thursday", "thu", "guruvar", "गुरुवार", "थर्सडे"],
    4: ["friday", "fri", "shukravar", "शुक्रवार", "फ्राइडे", "फ्राईडे"],
    5: ["saturday", "sat", "shanivar", "शनिवार", "सैटरडे"],
    6: ["sunday", "sun", "ravivar", "रविवार", "संडे"],
}
_TODAY = ["today", "aaj", "आज"]
_TOMORROW = ["tomorrow", "kal", "कल"]  # 'kal' is ambiguous (yesterday/tomorrow) -> handled below
_NEXT = ["next", "agle", "agla", "अगले", "अगला"]
_THIS = ["this", "is", "इस"]


class DateResolution(dict):
    """{date: date|None, explicit: str|None, ambiguous: bool, reason: str}"""


def resolve(text: str | None, today: dt.date) -> DateResolution:
    if not text or not text.strip():
        return DateResolution(date=None, explicit=None, ambiguous=False, reason="empty")
    t = " ".join(text.lower().split())
    # ISO date
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        try:
            d = dt.date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return DateResolution(date=None, explicit=None, ambiguous=False, reason="invalid_date")
        if d < today:
            return DateResolution(date=None, explicit=None, ambiguous=False, reason="past_date")
        return DateResolution(date=d, explicit=_fmt(d), ambiguous=False, reason="iso")
    words = set(re.findall(r"[\w\u0900-\u097F]+", t))
    if words & set(_TODAY):
        return DateResolution(date=today, explicit=_fmt(today), ambiguous=False, reason="today")
    if words & {"tomorrow"}:
        d = today + dt.timedelta(days=1)
        return DateResolution(date=d, explicit=_fmt(d), ambiguous=False, reason="tomorrow")
    if words & {"kal", "कल"}:
        return DateResolution(date=None, explicit=None, ambiguous=True, reason="kal_ambiguous")
    hits = [wd for wd, names in WEEKDAYS.items() if words & set(names)]
    if len(hits) != 1:
        return DateResolution(date=None, explicit=None, ambiguous=len(hits) > 1,
                              reason="multiple_weekdays" if hits else "unrecognized")
    wd = hits[0]
    delta = (wd - today.weekday()) % 7
    has_next = bool(words & set(_NEXT))
    if delta == 0:
        # "Friday" said on a Friday: today or a week later? Ask.
        if not has_next:
            return DateResolution(date=None, explicit=None, ambiguous=True, reason="same_weekday")
        delta = 7
    elif has_next:
        # "next Friday" when Friday is later this week is genuinely ambiguous.
        return DateResolution(date=None, explicit=None, ambiguous=True, reason="next_weekday_ambiguous")
    d = today + dt.timedelta(days=delta)
    return DateResolution(date=d, explicit=_fmt(d), ambiguous=False, reason="weekday")


def _fmt(d: dt.date) -> str:
    return d.strftime("%A, %d %B %Y")


def parse_hhmm(s: str | None) -> tuple[int, int] | None:
    if not s:
        return None
    m = re.fullmatch(r"\s*([01]?\d|2[0-3]):([0-5]\d)\s*", s)
    return (int(m[1]), int(m[2])) if m else None
