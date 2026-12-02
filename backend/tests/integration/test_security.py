"""Pre-public-access security regression tests (A23, A30) and dispatch recovery (A21)."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthError
from app.clock import IST, FixedClock
from app.config import Settings
from app.deps import Container
from app.dispatch import CloudTasksDispatcher
from app.main import create_app

WORKER_UID = "mock-worker-uid"
ADAPTER_SA = "fv-adapter@fieldvoice-agentforge.iam.gserviceaccount.com"
TASKS_SA = "fv-tasks@fieldvoice-agentforge.iam.gserviceaccount.com"
HERO = {"customer_id": "C001", "invoice_id": "INV-2291", "delivered_qty": 12, "damaged_qty": 1,
        "payment_due_text": "Friday", "reminder_time": "09:00", "reminder_source": "default"}
W = {"Authorization": "Bearer mock-worker-token"}


def fake_oidc(token: str) -> dict:
    """Stand-in for Google OIDC verification: token text names the caller identity."""
    table = {"adapter-token": ADAPTER_SA, "tasks-token": TASKS_SA, "owner-token": "owner@example.com"}
    if token not in table:
        raise AuthError(401, "invalid OIDC token")
    return {"email": table[token], "email_verified": True, "iss": "https://accounts.google.com"}


@pytest.fixture
def env():
    s = Settings.from_env({"APP_MODE": "local_mock", "ENTERPRISE_ADAPTER_SA": ADAPTER_SA,
                           "TASK_CALLER_SERVICE_ACCOUNT": TASKS_SA,
                           "ENTERPRISE_USER_MAP": f"worker@example.test={WORKER_UID}",
                           "WORKER_UIDS": WORKER_UID})
    c = Container(s, clock=FixedClock(dt.datetime(2026, 12, 2, 10, 0, tzinfo=IST)))
    c.auth.oidc = fake_oidc
    return TestClient(create_app(s, c)), c


def ent(token, user=None):
    h = {"Authorization": f"Bearer {token}"}
    if user:
        h["X-FV-Enterprise-User"] = user
    return h


def test_cloud_mode_hides_api_docs():
    s = Settings.from_env({"APP_MODE": "cloud"})  # incomplete config -> no container, fail closed
    cl = TestClient(create_app(s))
    for p in ("/docs", "/openapi.json", "/redoc"):
        r = cl.get(p)  # may fall through to the SPA shell, but must never expose Swagger/OpenAPI
        assert "swagger" not in r.text.lower() and '"openapi"' not in r.text and "redoc" not in r.text.lower()
    r = cl.get("/readyz")
    assert r.status_code == 503 and "WORKER_UIDS is required in cloud mode" in str(r.json())
    assert cl.post("/api/workflows", json={}).status_code in (404, 405)  # no business routes when not ready


def test_body_size_limit(env):
    cl, _ = env
    r = cl.post("/api/workflows", content=b"x" * 40000, headers={**W, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_claims_not_readable_anonymously(env):
    cl, _ = env
    assert cl.get("/demo-claims/v1/claims/DEMO-CLM-X").status_code == 401


def test_enterprise_adapter_happy_path_draft_only(env):
    cl, c = env
    r = cl.post("/internal/enterprise/create_draft", json={"patch": HERO}, headers=ent("adapter-token", "worker@example.test"))
    assert r.status_code == 200, r.text
    wid = r.json()["workflow"]["workflow_id"]
    assert r.json()["pwa_link"].endswith(f"/w/{wid}")
    assert c.store.get("workflows", wid)["owner_uid"] == WORKER_UID
    assert c.store.get("workflows", wid)["source"] == "enterprise"


@pytest.mark.parametrize("token,user,status", [
    ("owner-token", "worker@example.test", 403),      # valid Google identity, but not the adapter SA
    ("tasks-token", "worker@example.test", 403),      # tasks SA cannot act as Enterprise adapter
    ("adapter-token", None, 403),                     # adapter without trusted end-user identity
    ("adapter-token", "attacker@example.test", 403),  # unmapped / forged email
    ("forged", "worker@example.test", 401),           # not a Google-signed token
])
def test_enterprise_identity_forgery_denied(env, token, user, status):
    cl, c = env
    r = cl.post("/internal/enterprise/create_draft", json={"patch": HERO}, headers=ent(token, user))
    assert r.status_code == status
    assert c.store.dump("workflows") == {}


def test_enterprise_tool_args_cannot_set_identity(env):
    cl, c = env
    r = cl.post("/internal/enterprise/create_draft",
                json={"patch": {**HERO, "owner_uid": "someone-else"}, "user_id": "someone-else"},
                headers=ent("adapter-token", "worker@example.test"))
    # unknown identity fields are ignored or rejected; owner always comes from the trusted mapping
    if r.status_code == 200:
        wid = r.json()["workflow"]["workflow_id"]
        assert c.store.get("workflows", wid)["owner_uid"] == WORKER_UID
    else:
        assert r.status_code == 422


@pytest.mark.parametrize("path", ["approve", "confirm", "execute", "retry", "update_ledger", "raise_claim",
                                  "set_reminder"])
def test_enterprise_prohibited_operations_do_not_exist(env, path):
    cl, _ = env
    r = cl.post(f"/internal/enterprise/{path}", json={}, headers=ent("adapter-token", "worker@example.test"))
    assert r.status_code in (404, 405)


def test_adapter_cannot_reach_worker_confirm(env):
    cl, c = env
    wid = cl.post("/internal/enterprise/create_draft", json={"patch": HERO},
                  headers=ent("adapter-token", "worker@example.test")).json()["workflow"]["workflow_id"]
    # adapter SA token is not a Firebase token -> rejected on every worker route
    for m, p in [("POST", f"/api/workflows/{wid}/readback"), ("POST", f"/api/workflows/{wid}/confirm"),
                 ("POST", f"/api/workflows/{wid}/retry")]:
        assert cl.request(m, p, json={"challenge_id": "x", "version": 1, "canonical_hash": "x", "method": "hold"},
                          headers=ent("adapter-token", "worker@example.test")).status_code == 401
    assert c.store.dump("action_plans") == {}


def test_tasks_endpoint_requires_tasks_sa(env):
    cl, _ = env
    assert cl.post("/internal/tasks/execute", json={"plan_id": "p"}, headers=ent("adapter-token")).status_code == 403
    assert cl.post("/internal/tasks/execute", json={"plan_id": "p"}, headers=W).status_code == 401
    assert cl.post("/internal/tasks/execute", json={"plan_id": "nope"}, headers=ent("tasks-token")).status_code == 404


def _worker():
    from app.schemas import Actor
    return Actor(uid=WORKER_UID, role="worker", via="firebase")


def test_ws_ticket_single_use_and_bound(env):
    _, c = env
    sid, t, _ = c.auth.mint_ticket(_worker(), None)
    c.auth.redeem_ticket(t, sid)
    with pytest.raises(AuthError):
        c.auth.redeem_ticket(t, sid)  # replay
    with pytest.raises(AuthError):
        c.auth.redeem_ticket("forged-ticket", sid)
    sid2, t2, _ = c.auth.mint_ticket(_worker(), None)
    with pytest.raises(AuthError):
        c.auth.redeem_ticket(t2, "other-session")  # wrong session binding...
    with pytest.raises(AuthError):
        c.auth.redeem_ticket(t2, sid2)  # ...also burns the ticket


def test_ws_ticket_expiry_and_legacy_schema(env):
    _, c = env
    sid, t, _ = c.auth.mint_ticket(_worker(), None)
    c.clock.advance(31)
    with pytest.raises(AuthError):
        c.auth.redeem_ticket(t, sid)
    import hashlib
    legacy = {"uid": WORKER_UID, "role": "worker", "workflow_id": None, "used": False,
              "expires_at": (c.clock.now() + dt.timedelta(seconds=60)).isoformat()}  # v1: no schema/session
    c.store.run_transaction(lambda tx: tx.set("ws_tickets", hashlib.sha256(b"legacy").hexdigest(), legacy))
    with pytest.raises(AuthError):
        c.auth.redeem_ticket("legacy", "s")


def test_session_for_other_users_workflow_denied(env):
    cl, c = env
    from app.schemas import Actor
    other = Actor(uid="someone-else", role="worker", via="firebase")
    wid = c.svc.create_draft(other, HERO).workflow_id
    r = cl.post("/api/sessions", json={"workflow_id": wid}, headers=W)
    assert r.status_code == 403
    assert "ws_ticket" not in r.text


def _ws_close_code(cl, url, first=None, origin="http://testserver"):
    from starlette.websockets import WebSocketDisconnect
    try:
        with cl.websocket_connect(url, headers={"origin": origin}) as ws:
            if first is not None:
                ws.send_text(first)
            msg = ws.receive()
            return ("message", msg)
    except WebSocketDisconnect as e:
        return ("closed", e.code)


def test_ws_rejects_ticket_in_url(env):
    cl, c = env
    sid, t, _ = c.auth.mint_ticket(_worker(), None)
    kind, code = _ws_close_code(cl, f"/ws/voice/{sid}?ticket={t}")
    assert kind == "closed" or code.get("code") == 4400
    # and that URL ticket was not consumed by anything else: still valid in the message flow
    c.auth.redeem_ticket(t, sid)


@pytest.mark.parametrize("first", [None, "not json", '{"type":"hello"}', '{"type":"auth","ticket":"forged"}',
                                   '{"type":"auth","ticket":' + '"x"' * 1 + '}', "x" * 600])
def test_ws_requires_auth_message(env, first):
    cl, _ = env
    import app.main as m
    m.WS_AUTH_TIMEOUT_S = 0.5
    kind, val = _ws_close_code(cl, "/ws/voice/s1", first)
    code = val if kind == "closed" else val.get("code")
    assert code in (4401, 4408), (kind, val)


def test_ws_replay_and_cross_session(env):
    cl, c = env
    sid, t, _ = c.auth.mint_ticket(_worker(), None)
    c.settings.voice_enabled = False  # authenticate only; do not open a Live session in tests
    kind, msg = _ws_close_code(cl, f"/ws/voice/{sid}", '{"type":"auth","ticket":"%s"}' % t)
    assert kind == "message" and '"authenticated"' in msg.get("text", "")
    kind, val = _ws_close_code(cl, f"/ws/voice/{sid}", '{"type":"auth","ticket":"%s"}' % t)  # replay
    assert (val if kind == "closed" else val.get("code")) == 4401
    sid2, t2, _ = c.auth.mint_ticket(_worker(), None)
    kind, val = _ws_close_code(cl, "/ws/voice/attacker-session", '{"type":"auth","ticket":"%s"}' % t2)
    assert (val if kind == "closed" else val.get("code")) == 4401


def test_ws_bad_origin(env):
    cl, c = env
    c.settings.allowed_origins = ["https://fieldvoice.example"]
    sid, t, _ = c.auth.mint_ticket(_worker(), None)
    kind, val = _ws_close_code(cl, f"/ws/voice/{sid}", '{"type":"auth","ticket":"%s"}' % t, origin="https://evil.example")
    assert (val if kind == "closed" else val.get("code")) == 4403


class _FailingTasks:
    def create_task(self, **kw):
        raise RuntimeError("enqueue failed")


class _OkTasks:
    def __init__(self):
        self.tasks = []

    def create_task(self, parent, task):
        self.tasks.append(task)


def _confirmed_plan(c):
    from app.schemas import Actor
    a = Actor(uid=WORKER_UID, role="worker", via="firebase")
    wf = c.svc.create_draft(a, HERO)
    wf, rb = c.svc.present_readback(a, wf.workflow_id)
    plan, _ = c.svc.confirm(a, wf.workflow_id, rb["challenge_id"], rb["version"], rb["canonical_hash"], "hold")
    return a, wf, plan


def test_failed_enqueue_falls_back_inline_and_is_recorded(env):
    _, c = env
    a, wf, plan = _confirmed_plan(c)
    d = CloudTasksDispatcher(c.executor, c.store, "p", "asia-south1", "q", "https://svc", TASKS_SA, "https://svc",
                             client=_FailingTasks())
    assert d.dispatch(plan.plan_id) == "inline_fallback"
    assert c.svc.get(a, wf.workflow_id).state.value == "COMPLETED"
    assert c.store.get("dispatch", plan.plan_id)["status"] == "DONE"


def test_enqueue_uses_oidc_and_deterministic_name(env):
    _, c = env
    _, _, plan = _confirmed_plan(c)
    fake = _OkTasks()
    d = CloudTasksDispatcher(c.executor, c.store, "p", "asia-south1", "q", "https://svc", TASKS_SA, "https://svc",
                             client=fake)
    assert d.dispatch(plan.plan_id) == "cloud_tasks"
    t = fake.tasks[0]
    assert t["name"].endswith(f"/tasks/plan-{plan.plan_id}")
    assert t["http_request"]["oidc_token"] == {"service_account_email": TASKS_SA, "audience": "https://svc"}
    assert t["http_request"]["url"] == "https://svc/internal/tasks/execute"


def test_lost_task_is_repaired(env):
    cl, c = env
    a, wf, plan = _confirmed_plan(c)
    d = CloudTasksDispatcher(c.executor, c.store, "p", "asia-south1", "q", "https://svc", TASKS_SA, "https://svc",
                             client=_OkTasks())
    d.dispatch(plan.plan_id)  # enqueued, but the task never arrives
    c.clock.advance(120)
    r = cl.post("/internal/tasks/repair", headers=ent("tasks-token"))
    assert r.status_code == 200 and plan.plan_id in r.json()["repaired"]
    assert c.svc.get(a, wf.workflow_id).state.value == "COMPLETED"
