"""ENTERPRISE_USER_MAP parsing, fail-closed validation and deploy-script parsing (regression for the
2 Dec 2026 `^@^` delimiter bug that split the map on '@')."""
import os
import re
import subprocess
from pathlib import Path

import pytest

from app.config import Settings, parse_user_map

UID1, UID2 = "SyntheticWorkerUid000001", "SyntheticWorkerUid000002"
CLOUD = {"APP_MODE": "cloud", "GOOGLE_CLOUD_PROJECT": "p", "FIREBASE_PROJECT_ID": "p", "WORKER_UIDS": f"{UID1},{UID2}",
         "MANAGER_UIDS": "mgrUID000001", "ALLOWED_ORIGINS": "https://x", "INTERNAL_AUDIENCE": "https://x"}
ROOT = Path(__file__).resolve().parents[3]


def test_multiple_mappings_with_at_signs():
    m, probs = parse_user_map(f"Owner@Example.com={UID1}, second.user@example.org={UID2}")
    assert probs == [] and m == {"owner@example.com": UID1, "second.user@example.org": UID2}


@pytest.mark.parametrize("raw", ["fv-worker", "owner@example.com", f"={UID1}", "not-an-email=" + UID1,
                                 "a@b.c=", "a@b.c=short", "a@b.c=has space", "a@b@c.d=" + UID1])
def test_malformed_entries_fail_closed_without_leaking_values(raw):
    m, probs = parse_user_map(raw)
    assert m == {} and probs and "malformed" in probs[0]
    s = Settings.from_env({**CLOUD, "ENTERPRISE_USER_MAP": raw})
    problems = s.problems()
    assert any("ENTERPRISE_USER_MAP entry 1" in p for p in problems)
    assert not any(raw and raw in p for p in problems if len(raw) > 3)  # no raw value in diagnostics


def test_bug_shaped_value_is_rejected():
    # what the serving revision actually contained after the delimiter bug
    s = Settings.from_env({**CLOUD, "ENTERPRISE_USER_MAP": "fv-worker"})
    assert s.problems() and s.enterprise_user_map == {}


def test_empty_mapping_is_valid_but_maps_nobody():
    s = Settings.from_env({**CLOUD, "ENTERPRISE_USER_MAP": ""})
    assert s.enterprise_user_map == {} and not any("ENTERPRISE_USER_MAP" in p for p in s.problems())


def test_mapping_to_non_worker_uid_fails_closed():
    s = Settings.from_env({**CLOUD, "ENTERPRISE_USER_MAP": "a@b.co=mgrUID000001"})
    assert "ENTERPRISE_USER_MAP maps to a UID that is not in WORKER_UIDS" in s.problems()


def test_duplicate_email_rejected():
    _, probs = parse_user_map(f"a@b.co={UID1},A@B.CO={UID2}")
    assert any("duplicates" in p for p in probs)


def test_unknown_identity_denied():
    from fastapi.testclient import TestClient
    from tests.integration.test_security import ADAPTER_SA, fake_oidc
    from app.deps import Container
    from app.main import create_app
    s = Settings.from_env({"APP_MODE": "local_mock", "ENTERPRISE_ADAPTER_SA": ADAPTER_SA, "WORKER_UIDS": UID1,
                           "ENTERPRISE_USER_MAP": f"owner@example.com={UID1}"})
    c = Container(s)
    c.auth.oidc = fake_oidc
    cl = TestClient(create_app(s, c))
    h = {"Authorization": "Bearer adapter-token"}
    assert cl.post("/internal/enterprise/search_customers", json={"query": "x"},
                   headers={**h, "X-FV-Enterprise-User": "stranger@example.com"}).status_code == 403
    assert cl.post("/internal/enterprise/search_customers", json={"query": "x"},
                   headers={**h, "X-FV-Enterprise-User": "OWNER@example.com"}).status_code == 200


def _gcloud_split(arg: str) -> dict[str, str]:
    """Emulate gcloud's `^DELIM^k=v<DELIM>k=v` list parsing for --set-env-vars."""
    m = re.match(r"\^(.)\^(.*)", arg, re.S)
    delim, body = (m.group(1), m.group(2)) if m else (",", arg)
    return dict(item.split("=", 1) for item in body.split(delim))


def test_deploy_script_preserves_at_sign_values():
    env = {**os.environ, "WORKER_UIDS": f"{UID1},{UID2}", "MANAGER_UIDS": "mgrUID000001",
           "FIREBASE_WEB_API_KEY": "k", "ENTERPRISE_USER_MAP": f"owner@example.com={UID1},b.user@example.org={UID2}"}
    out = subprocess.run(["bash", str(ROOT / "infra/deploy.sh")], env=env, capture_output=True, text=True,
                         check=True).stdout
    arg = re.search(r"--set-env-vars=(\S+)", out).group(1)
    parsed = _gcloud_split(arg)
    assert parsed["ENTERPRISE_USER_MAP"] == f"owner@example.com={UID1},b.user@example.org={UID2}"
    assert parsed["ENTERPRISE_ADAPTER_SA"].endswith("@fieldvoice-agentforge.iam.gserviceaccount.com")
    assert parsed["WORKER_UIDS"] == f"{UID1},{UID2}"
    assert not any("@" in k or "." in k for k in parsed)  # no accidental variables
    s = Settings.from_env({**CLOUD, **{k: v for k, v in parsed.items() if k in ("ENTERPRISE_USER_MAP", "WORKER_UIDS")}})
    assert s.enterprise_user_map_problems == [] and len(s.enterprise_user_map) == 2
