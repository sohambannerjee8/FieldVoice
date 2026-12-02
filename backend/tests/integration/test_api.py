"""API-level tests via FastAPI TestClient in mock mode (A10-A24), auth/route inventory (A23)."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app.clock import IST, FixedClock
from app.config import Settings
from app.deps import Container
from app.main import create_app

def _iter_routes(app):
    """Flatten FastAPI routes, descending into included sub-routers."""
    seen = []
    stack = list(app.routes)
    while stack:
        r = stack.pop()
        orig = getattr(r, "original_router", None)
        if orig is not None:
            stack.extend(orig.routes)
            continue
        if getattr(r, "path", None):
            seen.append(r)
    return seen


WORKER = {"Authorization": "Bearer mock-worker-token"}
MANAGER = {"Authorization": "Bearer mock-manager-token"}
HERO = {"customer_id": "C001", "invoice_id": "INV-2291", "delivered_qty": 12, "damaged_qty": 1,
        "payment_due_text": "Friday", "reminder_time": "09:00", "reminder_source": "default"}


@pytest.fixture
def client():
    settings = Settings.from_env({"APP_MODE": "local_mock", "ALLOWED_ORIGINS": "http://localhost:5173"})
    c = Container(settings, clock=FixedClock(dt.datetime(2026, 12, 2, 10, 0, tzinfo=IST)))
    app = create_app(settings, c)
    cl = TestClient(app)
    cl._fv_app = app
    return cl, c


def _ready(cl):
    wid = cl.post("/api/workflows", json={"patch": HERO, "source": "ui"}, headers=WORKER).json()["workflow_id"]
    rb = cl.post(f"/api/workflows/{wid}/readback", headers=WORKER).json()["readback"]
    return wid, rb


def test_health_and_ready(client):
    cl, _ = client
    assert cl.get("/healthz").json()["live_model"] == "gemini-3.8-live"
    assert cl.get("/readyz").json()["ready"] is True


def test_full_hero_flow_over_api(client):
    cl, c = client
    wid, rb = _ready(cl)
    body = {"challenge_id": rb["challenge_id"], "version": rb["version"], "canonical_hash": rb["canonical_hash"],
            "method": "hold"}
    r = cl.post(f"/api/workflows/{wid}/confirm", json=body, headers=WORKER).json()
    assert r["created"] is True
    states = {a["action"]: a["state"] for a in r["receipt"]["actions"]}
    assert states == {"update_ledger": "SUCCEEDED", "log_visit": "SUCCEEDED", "raise_claim": "SUCCEEDED",
                      "set_reminder": "SUCCEEDED"}
    # idempotent duplicate confirm
    assert cl.post(f"/api/workflows/{wid}/confirm", json=body, headers=WORKER).json()["created"] is False


def test_unauthenticated_and_cross_user(client):
    cl, _ = client
    wid, rb = _ready(cl)
    assert cl.get(f"/api/workflows/{wid}").status_code == 401
    assert cl.post("/api/workflows", json={"patch": HERO}, headers={"Authorization": "Bearer nope"}).status_code == 401
    # manager may read but not confirm
    assert cl.get(f"/api/workflows/{wid}", headers=MANAGER).status_code == 200
    body = {"challenge_id": rb["challenge_id"], "version": rb["version"], "canonical_hash": rb["canonical_hash"],
            "method": "hold"}
    assert cl.post(f"/api/workflows/{wid}/confirm", json=body, headers=MANAGER).status_code == 403


def test_manager_sees_audit_worker_cannot(client):
    cl, _ = client
    wid, rb = _ready(cl)
    cl.post(f"/api/workflows/{wid}/confirm", json={"challenge_id": rb["challenge_id"], "version": rb["version"],
            "canonical_hash": rb["canonical_hash"], "method": "hold"}, headers=WORKER)
    assert cl.get("/api/manager/workflows", headers=WORKER).status_code == 403
    mgr = cl.get("/api/manager/workflows", headers=MANAGER).json()
    assert mgr["workflows"][0]["workflow_id"] == wid
    audit = cl.get(f"/api/manager/audit/{wid}", headers=MANAGER).json()
    kinds = [e["kind"] for e in audit["events"]]
    assert "confirmed" in kinds and "draft_created" in kinds
    blob = str(audit)
    assert "mock-worker-token" not in blob and "password" not in blob.lower()


def test_every_non_health_route_requires_auth(client):
    cl, _ = client
    routes = _iter_routes(cl._fv_app)
    skip = {"/healthz", "/readyz", "/api/public-config"}
    checked = 0
    for route in routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        if not path.startswith(("/api/", "/internal/")) or path in skip:
            continue
        for m in methods & {"GET", "POST", "PATCH"}:
            url = path.replace("{wf_id}", "x").replace("{session_id}", "x").replace("{claim_id}", "x") \
                      .replace("{full_path:path}", "x")
            resp = cl.request(m, url, json={})
            assert resp.status_code in (401, 403, 503), f"{m} {path} -> {resp.status_code} (no auth!)"
            checked += 1
    assert checked >= 8


def test_internal_routes_have_no_write_approve(client):
    cl, _ = client
    ent_paths = {r.path for r in _iter_routes(cl._fv_app) if getattr(r, "path", "").startswith("/internal/enterprise")}
    for bad in ("approve", "confirm", "execute", "retry", "ledger", "claim", "reminder"):
        assert not any(bad in p for p in ent_paths), f"enterprise router exposes {bad}"
    assert "/internal/enterprise/create_draft" in ent_paths


def test_enterprise_adapter_requires_oidc(client):
    cl, _ = client
    # No OIDC verifier configured in pure mock mode -> adapter calls are refused, never anonymous.
    r = cl.post("/internal/enterprise/create_draft", json={"patch": HERO})
    assert r.status_code in (401, 403, 503)
    r2 = cl.post("/internal/tasks/execute", json={"plan_id": "x"})
    assert r2.status_code in (401, 403, 503)


def test_text_fallback_draft_and_cancel(client):
    cl, _ = client
    wid = cl.post("/api/workflows", json={"patch": {"customer_id": "C001"}, "source": "ui"},
                  headers=WORKER).json()["workflow_id"]
    got = cl.get(f"/api/workflows/{wid}", headers=WORKER).json()
    assert got["state"] == "DRAFT" and any(i["field"] == "invoice_id" for i in got["issues"])
    assert cl.post(f"/api/workflows/{wid}/cancel", headers=WORKER).json()["state"] == "CANCELLED"


def test_demo_claims_labeled(client):
    cl, _ = client
    assert cl.get("/demo-claims/v1/_meta").json()["real_insurer"] is False
