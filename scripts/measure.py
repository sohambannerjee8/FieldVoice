"""Record paired manual-vs-voice trials (A27). No invented numbers: every row is a measured trial.

Manual trial: the operator enters the same synthetic delivery into the four destinations by hand
(Sheet row, Firestore-console visit, demo claim, Calendar event) and presses Enter to start/stop.
Voice trial: pass --from-evidence to import measured durations from evidence/a26-browser-voice-*.json
or cloud-e2e-*.json, or time a live phone run with the same stopwatch.

Usage:
  python scripts/measure.py stopwatch --mode manual --trial M1 --language hinglish
  python scripts/measure.py stopwatch --mode voice  --trial V1 --language hinglish
  python scripts/measure.py report
"""
import argparse
import csv
import datetime as dt
import statistics
import time
from pathlib import Path

CSV = Path(__file__).resolve().parents[1] / "evidence" / "measurements.csv"
FIELDS = ["utc", "trial", "mode", "language", "seconds", "fields_correct", "fields_required", "clarifications",
          "outcome", "retries", "note"]


def stopwatch(a):
    input(f"[{a.trial}] Press Enter to START ({a.mode})...")
    t = time.monotonic()
    input("Press Enter when ALL actions are verified complete...")
    secs = round(time.monotonic() - t, 1)
    fc = int(input("Fields correct (of 7: customer, invoice, delivered, damaged, due date, reminder, amount): ") or 0)
    cl = int(input("Clarification questions asked: ") or 0)
    out = input("Outcome [success/partial/failed]: ") or "success"
    rt = int(input("Retries: ") or 0)
    note = input("Note: ")
    new = not CSV.exists()
    CSV.parent.mkdir(exist_ok=True)
    with CSV.open("a", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerow({"utc": dt.datetime.now(dt.timezone.utc).isoformat(), "trial": a.trial, "mode": a.mode,
                    "language": a.language, "seconds": secs, "fields_correct": fc, "fields_required": 7,
                    "clarifications": cl, "outcome": out, "retries": rt, "note": note})
    print("recorded", secs, "s")


def report(_):
    if not CSV.exists():
        print("No measurements recorded yet (evidence/measurements.csv missing).")
        return
    rows = list(csv.DictReader(CSV.open()))
    for mode in ("manual", "voice"):
        ok = [float(r["seconds"]) for r in rows if r["mode"] == mode and r["outcome"] == "success"]
        print(f"{mode}: n={len(ok)} median={statistics.median(ok) if ok else 'n/a'}")
    m = [float(r["seconds"]) for r in rows if r["mode"] == "manual" and r["outcome"] == "success"]
    v = [float(r["seconds"]) for r in rows if r["mode"] == "voice" and r["outcome"] == "success"]
    if m and v:
        red = (statistics.median(m) - statistics.median(v)) / statistics.median(m) * 100
        print(f"reduction = {red:.0f}% (demo benchmark on synthetic cases, n_manual={len(m)}, n_voice={len(v)}; "
              "not a production study)")
    else:
        print("Need at least one successful manual AND voice trial for a comparison.")


ap = argparse.ArgumentParser()
sub = ap.add_subparsers(dest="cmd", required=True)
s = sub.add_parser("stopwatch")
s.add_argument("--mode", choices=["manual", "voice"], required=True)
s.add_argument("--trial", required=True)
s.add_argument("--language", default="hinglish")
sub.add_parser("report")
args = ap.parse_args()
{"stopwatch": stopwatch, "report": report}[args.cmd](args)
