"""Regression tests for the owner trust boundary.

These pin the security properties of the fix for two distinct problems:

* the recurring "Bridge Authorization Required" modal, and
* a real privilege-escalation hole, where a bare ``Tailscale-User-Login`` header was
  accepted as proof of identity even though any caller in front of the process can
  print that header.

The contract now is: an identity header is only believed when it arrives behind a
secret the trusted ingress alone knows, and a recognized owner receives a signed
HttpOnly session so ordinary use needs no credential at all.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.context import resolve_access
from api.session import SESSION_COOKIE, issue_session, verify_session
from friday_api import create_app

OWNER = "bleu@example.com"
INGRESS_SECRET = "ingress-secret-value"


def _app(tmp_path: Path, *, token: str = "secret123", trust: bool = True):
    return create_app(
        workspace_dir=tmp_path / "workspace",
        live_mode=False,
        api_token=token,
        trust_tailscale_identity=trust,
    )


@pytest.fixture(autouse=True)
def _identity_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AOI_TRUSTED_TAILSCALE_LOGINS", OWNER)
    monkeypatch.setenv("AOI_INGRESS_ASSERTION_SECRET", INGRESS_SECRET)
    monkeypatch.setenv("AOI_SESSION_SIGNING_KEY", "session-key-for-tests")
    monkeypatch.setenv("FRIDAY_DIST_DIR", "")


def _ingress_headers(login: str = OWNER) -> dict[str, str]:
    return {"Tailscale-User-Login": login, "X-AOI-Ingress": INGRESS_SECRET}


# -- unit level: pure resolution -------------------------------------------


def test_owner_bearer_token_is_operator() -> None:
    level = resolve_access(
        authorization="Bearer secret123",
        api_token="secret123",
        ingress_login=None,
        trusted_logins=frozenset({OWNER}),
        peer_host="127.0.0.1",
    )
    assert level == "operator"


def test_bearer_attempt_that_fails_yields_nothing() -> None:
    # A caller presenting a credential is asserting it is the operator. Granting a
    # weaker tier on failure would reward brute force with read access.
    level = resolve_access(
        authorization="Bearer attacker-guess",
        api_token="secret123",
        ingress_login=OWNER,
        trusted_logins=frozenset({OWNER}),
        peer_host="127.0.0.1",
    )
    assert level == "none"


def test_unrecognized_ingress_login_is_none() -> None:
    level = resolve_access(
        authorization=None,
        api_token="secret123",
        ingress_login="stranger@example.com",
        trusted_logins=frozenset({OWNER}),
        peer_host="127.0.0.1",
    )
    assert level == "none"


def test_recognized_ingress_login_may_mint_a_session() -> None:
    assert (
        resolve_access(
            authorization=None,
            api_token="secret123",
            ingress_login=OWNER,
            trusted_logins=frozenset({OWNER}),
            peer_host="127.0.0.1",
        )
        == "session_source"
    )


def test_tokenless_loopback_is_discovery_but_remote_is_none() -> None:
    common = dict(
        authorization=None,
        api_token="",
        ingress_login=None,
        trusted_logins=frozenset(),
    )
    assert resolve_access(**common, peer_host="127.0.0.1") == "discovery"
    assert resolve_access(**common, peer_host="203.0.113.9") == "none"


# -- unit level: session tokens --------------------------------------------


def test_issued_session_round_trips() -> None:
    token = issue_session(OWNER)
    assert token is not None
    claims = verify_session(token)
    assert claims is not None
    assert claims.login == OWNER


def test_tampered_session_is_rejected() -> None:
    token = issue_session(OWNER)
    assert token is not None
    payload, signature = token.split(".", 1)
    # Extend expiry by swapping in a different payload: the signature must not match.
    forged = f"{payload[:-2]}AA.{signature}"
    assert verify_session(forged) is None


def test_expired_session_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AOI_SESSION_TTL_SECONDS", "60")
    token = issue_session(OWNER, now=1000.0)
    assert token is not None
    assert verify_session(token, now=1030.0) is not None
    assert verify_session(token, now=2000.0) is None


def test_session_signed_with_unknown_key_is_rejected() -> None:
    assert verify_session("eyJzdWIiOiJ4In0.bogus-signature") is None


# -- HTTP level: the real trust boundary -----------------------------------


def test_bare_identity_header_without_ingress_secret_is_rejected(tmp_path: Path) -> None:
    """The whole point of the fix: a header alone is a string, not an identity."""
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/api/chat/stream",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers={"Tailscale-User-Login": OWNER},
        )
    assert resp.status_code == 401


def test_identity_header_with_wrong_ingress_secret_is_rejected(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/api/chat/stream",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers={"Tailscale-User-Login": OWNER, "X-AOI-Ingress": "guess"},
        )
    assert resp.status_code == 401


def test_verified_ingress_owner_reads_and_receives_session(tmp_path: Path) -> None:
    import friday_api

    app = _app(tmp_path)
    seen: list[dict] = []

    async def fake_stream(**kwargs):
        seen.append(kwargs)
        yield "done", {"full_text": "hola", "turn_id": kwargs["turn_id"]}

    original = friday_api.stream_friday_chat
    friday_api.stream_friday_chat = fake_stream
    try:
        with TestClient(app) as client:
            resp = client.post(
                "/api/chat/stream",
                json={"messages": [{"role": "user", "content": "hi"}]},
                headers=_ingress_headers(),
            )
    finally:
        friday_api.stream_friday_chat = original

    assert resp.status_code == 200
    # The owner is handed a signed session so subsequent requests need no credential.
    assert SESSION_COOKIE in resp.cookies
    assert verify_session(resp.cookies[SESSION_COOKIE]) is not None
    # Artifacts are still passed lazily so generation works for an owner.
    assert callable(seen[0]["artifact_service"])


def test_session_cookie_alone_authorizes_private_artifact_download(tmp_path: Path) -> None:
    """This is the actual requirement: the owner downloads without any token."""
    app = _app(tmp_path)
    cookie_value = issue_session(OWNER)
    assert cookie_value is not None

    with TestClient(app) as client:
        client.cookies.set(SESSION_COOKIE, cookie_value)
        resp = client.get("/api/artifacts/capabilities")

    # The route is open to the owner; contents depend on configuration, not on 401.
    assert resp.status_code != 401


def test_bare_identity_header_cannot_download_private_artifacts(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.get(
            "/api/artifacts/capabilities",
            headers={"Tailscale-User-Login": OWNER},
        )
    assert resp.status_code == 401


def test_stranger_identity_with_valid_ingress_secret_is_rejected(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/api/chat/stream",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers=_ingress_headers("stranger@example.com"),
        )
    assert resp.status_code == 401


def test_forged_header_with_wrong_bearer_is_rejected(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/api/chat/stream",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers={**_ingress_headers(), "Authorization": "Bearer wrong"},
        )
    assert resp.status_code == 401


def test_owner_session_cannot_use_privileged_routes(tmp_path: Path) -> None:
    """A stolen browser session must not be able to exfiltrate over Telegram."""
    app = _app(tmp_path)
    cookie_value = issue_session(OWNER)
    assert cookie_value is not None
    with TestClient(app) as client:
        client.cookies.set(SESSION_COOKIE, cookie_value)
        resp = client.post(
            "/api/ops/telegram/send-document",
            json={"artifact_id": "A" * 24},
        )
    assert resp.status_code in (401, 403)


def test_bearer_operator_retains_full_privilege(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.post(
            "/api/protocol",
            json={"mode": "workshop"},
            headers={"Authorization": "Bearer secret123"},
        )
    assert resp.status_code == 200


def test_auth_session_endpoint_reports_state(tmp_path: Path) -> None:
    app = _app(tmp_path)
    with TestClient(app) as client:
        anon = client.get("/api/auth/session")
        assert anon.json()["authenticated"] is False
        assert anon.json()["requires_prompt"] is True

        owner = client.get("/api/auth/session", headers=_ingress_headers())
        assert owner.json()["authenticated"] is True
        assert owner.json()["level"] == "owner_ingress"


def test_research_history_requires_owner_access_and_can_resume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _app(tmp_path)
    web_intel = app.state.ctx.web_intel
    web_intel.ensure_schema()
    web_intel._save_session(
        session_id="res-owner-check",
        topic="AOI personal intelligence",
        mode="deep_research",
        status="cancelled",
        stage="cancelled",
        queries=[],
        sources=[],
        contradictions=[],
    )
    resumed: list[str] = []

    async def fake_research_topic(**kwargs):
        resumed.append(kwargs["session_id"])
        return {"ok": True, "session_id": kwargs["session_id"], "status": "completed"}

    monkeypatch.setattr(web_intel, "research_topic", fake_research_topic)
    with TestClient(app) as client:
        anonymous = client.get("/api/web/research/sessions")
        owner = client.get("/api/web/research/sessions", headers={"Authorization": "Bearer secret123"})
        detail = client.get("/api/web/research/sessions/res-owner-check")
        resumed_response = client.post(
            "/api/web/research/sessions/res-owner-check/resume",
            headers={"Authorization": "Bearer secret123"},
        )

    assert anonymous.status_code == 401
    assert owner.status_code == 200
    assert detail.status_code == 401
    assert resumed_response.status_code == 200
    assert resumed_response.json()["status"] == "queued"
    assert resumed == ["res-owner-check"]


def test_disabling_identity_trust_ignores_even_verified_ingress(tmp_path: Path) -> None:
    app = _app(tmp_path, trust=False)
    with TestClient(app) as client:
        resp = client.post(
            "/api/chat/stream",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers=_ingress_headers(),
        )
    assert resp.status_code == 401


def test_no_signing_key_means_no_sessions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a signing key there is no way to mint or verify a session."""
    monkeypatch.delenv("AOI_SESSION_SIGNING_KEY", raising=False)
    assert issue_session(OWNER) is None
    assert verify_session("anything.at-all") is None


def test_basic_auth_account_with_ingress_secret_is_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tunnel path authenticates with a shared password, not Tailscale identity.

    Caddy proves possession of the password and reports the account it accepted, so a
    matching account plus the ingress secret is a legitimate owner.
    """
    monkeypatch.setenv("AOI_INGRESS_OWNER_ACCOUNT", "aoi")
    app = _app(tmp_path)
    headers = {"X-AOI-Ingress": INGRESS_SECRET, "X-AOI-Basic-User": "aoi"}

    with TestClient(app) as client:
        resp = client.get("/api/auth/session", headers=headers)
        assert resp.json()["authenticated"] is True
        assert resp.json()["level"] == "owner_ingress"
        assert SESSION_COOKIE in resp.cookies


def test_basic_auth_account_without_ingress_secret_is_anonymous(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AOI_INGRESS_OWNER_ACCOUNT", "aoi")
    app = _app(tmp_path)
    with TestClient(app) as client:
        resp = client.get("/api/auth/session", headers={"X-AOI-Basic-User": "aoi"})
    assert resp.json()["authenticated"] is False


def test_wrong_basic_auth_account_is_anonymous(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AOI_INGRESS_OWNER_ACCOUNT", "aoi")
    app = _app(tmp_path)
    headers = {"X-AOI-Ingress": INGRESS_SECRET, "X-AOI-Basic-User": "someone-else"}
    with TestClient(app) as client:
        resp = client.get("/api/auth/session", headers=headers)
    assert resp.json()["authenticated"] is False
