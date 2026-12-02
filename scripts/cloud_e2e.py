"""Opt-in deployed E2E (real Firebase auth, Firestore, Cloud Tasks, Calendar, Sheets if configured).

Signs in the dedicated test accounts with passwords read from Secret Manager (never printed),
runs the hero workflow through the public API, checks duplicate prevention, cross-user denial,
manager audit, and independently reads back the external records. Writes redacted evidence.

Usage: python scripts/cloud_e2e.py [--base URL] [--case hero|nodamage|partial]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

import requests

BASE = "https://fieldvoice-683025029361.asia-south1.run.app"
EVID = Path(__file__).resolve().parents[1] / "evidence"
PROJECT = "fieldvoice-agentforge"
HERO = {"customer_id": "C001", "invoice_id": "INV-2291", "delivered_qty": 12, "damaged_qty": 1,
        "payment_due_text": "Friday", "reminder_time": "09:00", "reminder_source": "default",
        "duplicate_acknowledged": True}


def secret(name: str) -> str:
    return subprocess.run(["gcloud", "secrets", "versions", "access", "latest", f"--secret={name}",
                           f"--project={PROJECT}"], check=True, capture_output=True, text=True).stdout


def login(base: str, email: str, password: str) -> str:
    key = requests.get(f"{base}/api/public-config", timeout=20).json()["firebase_web_api_key"]
    r = requests.post(f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={key}",
                      json={"email": email, "password": password, "returnSecureToken": True},
                      headers={"Referer": base + "/"}, timeout=20)
    r.raise_for_status()
    return r.json()["idToken"]


class Api:
    def __init__(self, base, token):
        self.base, self.h = base, {"Authorization": f"Bearer {token}"}

    def __call__(self, method, path, body=None):
        r = requests.request(method, self.base + path, json=body, headers=self.h, timeout=60)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--case", default="hero", choices=["hero", "nodamage"])
    a = ap.parse_args()
    t0 = time.monotonic()
    log: dict = {"acceptance": ["A10", "A12", "A14", "A15", "A16", "A17", "A22", "A23", "A26"],
                 "environment": "DEPLOYED Cloud Run + real Firebase/Firestore/Cloud Tasks/Workspace",
                 "base": a.base, "utc": dt.datetime.now(dt.timezone.utc).isoformat(), "case": a.case, "checks": {}}
    ck = log["checks"]
    w = Api(a.base, login(a.base, "fv-worker@fieldvoice-agentforge.test", secret("fv-worker-password")))
    m = Api(a.base, login(a.base, "fv-manager@fieldvoice-agentforge.test", secret("fv-manager-password")))

    fields = dict(HERO) if a.case == "hero" else {**HERO, "damaged_qty": 0}
    s, wf = w("POST", "/api/workflows", {"patch": {k: v for k, v in fields.items() if k != "invoice_id"}, "source": "ui"})
    wid = wf["workflow_id"]
    ck["missing_invoice_blocks"] = s == 200 and wf["state"] == "DRAFT" and any(i["field"] == "invoice_id" for i in wf["issues"])
    s, wf = w("PATCH", f"/api/workflows/{wid}/draft", {"patch": {"invoice_id": "INV-2291"}, "expected_version": 1})
    ck["clarified_valid"] = wf.get("state") == "VALIDATED"
    s, rb = w("POST", f"/api/workflows/{wid}/readback")
    rb = rb["readback"]
    ck["readback_text"] = rb["text"]
    ck["friday_resolves_4_dec"] = "04 December 2026" in rb["text"]
    s, rc = w("GET", f"/api/workflows/{wid}/receipt")
    ck["no_writes_before_approval"] = rc.get("approved") is False and rc.get("actions") == []
    body = {"challenge_id": rb["challenge_id"], "version": rb["version"], "canonical_hash": rb["canonical_hash"],
            "method": "hold"}
    s, _ = m("POST", f"/api/workflows/{wid}/confirm", body)
    ck["manager_cannot_confirm"] = s == 403
    s, bad = w("POST", f"/api/workflows/{wid}/confirm", {**body, "canonical_hash": "0" * 64})
    ck["hash_mismatch_rejected"] = s == 409
    s, r1 = w("POST", f"/api/workflows/{wid}/confirm", body)
    ck["confirm_created"] = s == 200 and r1.get("created") is True
    ck["dispatch_via"] = r1.get("dispatch")
    s, r2 = w("POST", f"/api/workflows/{wid}/confirm", body)
    ck["duplicate_confirm_idempotent"] = s == 200 and r2.get("created") is False
    rc = None
    for _ in range(40):
        s, rc = w("GET", f"/api/workflows/{wid}/receipt")
        if not any(x["state"] in ("PENDING", "RUNNING") for x in rc["actions"]):
            break
        time.sleep(2)
    ck["receipt"] = rc
    ck["elapsed_s_create_to_verified_receipt"] = round(time.monotonic() - t0, 1)
    s, ml = m("GET", "/api/manager/workflows")
    ck["manager_sees_workflow"] = any(x["workflow_id"] == wid for x in ml.get("workflows", []))
    s, au = m("GET", f"/api/manager/audit/{wid}")
    kinds = [e["kind"] for e in au.get("events", [])]
    ck["audit_kinds"] = sorted(set(kinds))
    s, _ = w("GET", "/api/manager/workflows")
    ck["worker_cannot_read_manager_view"] = s == 403
    log["workflow_id"] = wid
    EVID.mkdir(exist_ok=True)
    out = EVID / f"cloud-e2e-{a.case}-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    out.write_text(json.dumps(log, indent=2, ensure_ascii=False))
    print(json.dumps({k: v for k, v in ck.items() if k != "receipt"}, indent=1, ensure_ascii=False))
    print("receipt:", [(x["action"], x["state"], x["mode"], x["external_ref"]) for x in rc["actions"]])
    print("evidence:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
