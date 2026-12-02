"""Deployed security/concurrency checks (A12, A14, A21, A23) against real Firestore + Cloud Tasks.

- stale challenge after a fresh read-back -> 409; tampered version -> 409; tampered hash -> 409
- 8 concurrent confirms of one challenge -> exactly one created, one plan, one dispatch
- /internal/tasks/* with a valid Google OIDC token for the WRONG service account -> 403
- /internal/tasks/repair with the real fv-tasks OIDC token -> 200 (recovery path is live)
OIDC tokens are minted by short-lived impersonation (owner holds TokenCreator only during the run).
"""
import concurrent.futures as cf
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from cloud_e2e import BASE, HERO, Api, login, secret  # noqa: E402

P = "fieldvoice-agentforge"
EVID = Path(__file__).resolve().parents[1] / "evidence"


def oidc(sa: str) -> str:
    return subprocess.run(["gcloud", "auth", "print-identity-token", f"--impersonate-service-account={sa}",
                           f"--audiences={BASE}", "--include-email"], check=True, capture_output=True,
                          text=True).stdout.strip()


def main():
    w = Api(BASE, login(BASE, "fv-worker@fieldvoice-agentforge.test", secret("fv-worker-password")))
    ck = {}
    s, wf = w("POST", "/api/workflows", {"patch": {**HERO, "invoice_id": "INV-2305", "delivered_qty": 8},
                                          "source": "ui"})
    wid = wf["workflow_id"]
    s, r1 = w("POST", f"/api/workflows/{wid}/readback")
    s, r2 = w("POST", f"/api/workflows/{wid}/readback")
    a, b = r1["readback"], r2["readback"]

    def confirm(rb, **over):
        body = {"challenge_id": rb["challenge_id"], "version": rb["version"], "canonical_hash": rb["canonical_hash"],
                "method": "accessible", **over}
        return w("POST", f"/api/workflows/{wid}/confirm", body)

    ck["stale_challenge"] = confirm(a)[0]
    ck["tampered_version"] = confirm(b, version=b["version"] + 1)[0]
    ck["tampered_hash"] = confirm(b, canonical_hash="f" * 64)[0]
    with cf.ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: confirm(b), range(8)))
    ck["concurrent_status_codes"] = sorted(s for s, _ in results)
    ck["concurrent_created_true"] = sum(1 for s, r in results if s == 200 and r.get("created") is True)
    ck["concurrent_plan_ids"] = len({json.dumps(r.get("receipt", {}).get("plan_id")) for s, r in results if s == 200})

    adapter_tok = oidc(f"fv-adapter@{P}.iam.gserviceaccount.com")
    ck["tasks_execute_with_adapter_oidc"] = requests.post(f"{BASE}/internal/tasks/execute", json={"plan_id": "x"},
                                                          headers={"Authorization": f"Bearer {adapter_tok}"},
                                                          timeout=30).status_code
    tasks_tok = oidc(f"fv-tasks@{P}.iam.gserviceaccount.com")
    r = requests.post(f"{BASE}/internal/tasks/repair", headers={"Authorization": f"Bearer {tasks_tok}"}, timeout=120)
    ck["tasks_repair_with_tasks_oidc"] = {"status": r.status_code, "repaired": len(r.json().get("repaired", []))}
    ck["enterprise_with_tasks_oidc"] = requests.post(f"{BASE}/internal/enterprise/create_draft",
                                                     json={"patch": HERO},
                                                     headers={"Authorization": f"Bearer {tasks_tok}",
                                                              "X-FV-Enterprise-User": "fv-worker@fieldvoice-agentforge.test"},
                                                     timeout=30).status_code
    out = {"environment": "DEPLOYED", "utc": dt.datetime.now(dt.timezone.utc).isoformat(), "workflow_id": wid,
           "checks": ck}
    p = EVID / f"security-deployed-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    p.write_text(json.dumps(out, indent=2))
    print(json.dumps(ck, indent=1))
    print("evidence:", p)


main()
