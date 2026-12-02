"""Adapter identity extraction: only the platform-supplied ADK user_id is trusted."""
import inspect
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent  # noqa: E402


def ctx(user_id=None, state=None):
    return SimpleNamespace(user_id=user_id, state=state or {}, _invocation_context=SimpleNamespace(session=object()))


def test_uses_platform_user_id_normalised():
    assert agent._end_user_email(ctx(" Owner@Example.COM ")) == "owner@example.com"


def test_ignores_session_state_identity():
    c = ctx(user_id="real@example.com", state={"user:email": "attacker@example.com", "email": "x@y.z"})
    assert agent._end_user_email(c) == "real@example.com"
    assert agent._end_user_email(ctx(None, {"user:email": "attacker@example.com"})) == ""


def test_no_context_or_non_email_user_id_fails_closed(monkeypatch):
    monkeypatch.setenv("FV_DEV_ENTERPRISE_USER", "dev@example.com")  # legacy dev fallback must be gone
    assert agent._end_user_email(None) == ""
    assert agent._end_user_email(ctx("anonymous-12345")) == ""
    assert agent._end_user_email(ctx("a b@c.d")) == ""


def test_diag_handles_real_adk_state_and_never_trusts_it(capsys):
    from google.adk.sessions.state import State
    st = State(value={"_gemini_enterprise_meta": "x", "user:email": "attacker@example.com"}, delta={})
    c = SimpleNamespace(user_id="owner@example.com", state=st, _invocation_context=SimpleNamespace(session=object()))
    assert agent._end_user_email(c) == "owner@example.com"
    out = capsys.readouterr().out
    assert "fv_identity_diag_error" not in out and "fv_identity_diag" in out
    assert "attacker@example.com" not in out and "owner@example.com" not in out  # redacted


def test_instruction_requires_scheduled_reminder_without_hardcoded_date():
    ins = agent.SYSTEM_INSTRUCTION
    assert "scheduled_display" in ins and "timezone" in ins
    assert "2026" not in ins and "09:00" not in ins and "December" not in ins


def test_tools_expose_no_identity_parameters():
    for fn in agent.root_agent.tools:
        params = set(inspect.signature(fn).parameters)
        assert not params & {"user_id", "email", "user_email", "owner_uid", "role", "actor"}, fn.__name__


def test_adapter_has_no_write_tools():
    names = {fn.__name__ for fn in agent.root_agent.tools}
    assert names == {"search_customers", "lookup_invoice", "get_context", "create_draft", "update_draft",
                     "get_status", "get_receipt", "get_pwa_link"}


def test_unmapped_returns_before_network_when_no_identity(monkeypatch):
    monkeypatch.setenv("FV_BACKEND_BASE", "https://backend.invalid")
    r = agent.create_draft(customer_id="C001", tool_context=ctx(None))
    assert r["status"] == "forbidden" and r["retryable"] is False
