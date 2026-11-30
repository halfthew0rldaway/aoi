"""Regression tests for the three-tier access model.

These pin the security properties of the fix for the recurring
"Bridge Authorization Required" modal:

* a relay-verified owner (``Tailscale-User-Login``) may *read* without a bearer token,
* that same header may never *write*, and may never be forged to escalate when the
  request carries an explicit, wrong ``Authorization`` header,
* ordinary reads are reachable by any recognized caller while mutations stay
  operator-only,
* disabling relay trust restores strict token semantics.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.context import resolve_access
from friday_api import create_app

OWNER = "bleu@example.com"


def _app(tmp_path: Path, *, token: str = "secret123", trust: bool = True):
    return create_app(
        workspace_dir=tmp_path / "workspace",
        live_mode=False,
        api_token=token,
        trust_tailscale_identity=trust,
    )


@pytest.fixture(autouse=True)
def _trusted_login(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AOI_TRUSTED_TAILSCALE_LOGINS", OWNER)
    monkeypatch.setenv("FRIDAY_DIST_DIR", "")


# -- unit level ------------------------------------------------------------


def test_owner_bearer_token_is_operator_regardless_of_transport() -> None:
    level = resolve_access(
        authorization="Bearer secret123",
        api_token="secret123",
        tailscale_login=None,
        trusted_logins=frozenset({OWNER}),
        peer_host="127.0.0.1",
    )
    assert level == "operator"


def test_bearer_attempt_that_fails_cannot_fall_back_to_relay_recognition() -> None:
    # A caller that presents a credential is asserting it *is* the operator. If that
    # fails, granting the weaker discovery tier would silently reward a brute-force
    # attempt with read access, so a rejected credential must yield nothing.
    level = resolve_access(
        authorization="Bearer attacker-guess",
        api_token="secret123",
        tailscale_login=OWNER,
        trusted_logins=frozenset({OWNER}),
        peer_host="127.0.0.1",
    )
    assert level == "none"


def test_unrecognized_identity_and_no_token_is_none() -> None:
    level = resolve_access(
        authorization=None,
        api_token="secret123",
        tailscale_login="stranger@example.com",
        trusted_logins=frozenset({OWNER}),
        peer_host="127.0.0.1",
    )
    assert level == "none"


def test_tokenless_loopback_is_discovery_but_remote_is_none() -> None:
    common = dict(
        authorization=None,
        api_token="",
        tailscale_login=None,
        trusted_logins=frozenset(),
    )
    assert resolve_access(**common, peer_host="127.0.0.1") == "discovery"
    assert resolve_access(**common, peer_host="203.0.113.9") == "none"


# -- HTTP level ------------------------------------------------------------


def test_tailscale_owner_reads_chat_stream_without_bearer(tmp_path: Path) -> None:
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
                headers={"Tailscale-User-Login": OWNER},
            )
    finally:
        friday_api.stream_friday_chat = original

    assert resp.status_code == 200
    # The artifact service is now handed over lazily, so generation works for
    # a recognized reader without implying the turn is privileged.
    assert callable(seen[0]["artifact_service"])


def test_tailscale_owner_cannot_mutate(tmp_path: Path) -> None:
    app = _app(tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/protocol",
            json={"mode": "workshop"},
            headers={"Tailscale-User-Login": OWNER},
        )

    assert resp.status_code == 401


def test_unknown_identity_is_rejected_for_ordinary_reads(tmp_path: Path) -> None:
    app = _app(tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/chat/stream",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers={"Tailscale-User-Login": "stranger@example.com"},
        )

    assert resp.status_code == 401


def test_forged_header_with_wrong_bearer_is_rejected(tmp_path: Path) -> None:
    app = _app(tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/chat/stream",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers={
                "Tailscale-User-Login": OWNER,
                "Authorization": "Bearer wrong",
            },
        )

    assert resp.status_code == 401


def test_bearer_operator_retains_full_privilege(tmp_path: Path) -> None:
    app = _app(tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/protocol",
            json={"mode": "workshop"},
            headers={"Authorization": "Bearer secret123"},
        )

    assert resp.status_code == 200


def test_disabling_relay_trust_restores_strict_tokens(tmp_path: Path) -> None:
    import friday_api

    app = _app(tmp_path, trust=False)

    async def fake_stream(**kwargs):
        yield "done", {"full_text": "hola", "turn_id": kwargs["turn_id"]}

    original = friday_api.stream_friday_chat
    friday_api.stream_friday_chat = fake_stream
    try:
        with TestClient(app) as client:
            owner = client.post(
                "/api/chat/stream",
                json={"messages": [{"role": "user", "content": "hi"}]},
                headers={"Tailscale-User-Login": OWNER},
            )
    finally:
        friday_api.stream_friday_chat = original

    assert owner.status_code == 401


def test_artifact_downloads_stay_operator_only(tmp_path: Path, monkeypatch) -> None:
    from artifacts.service import ArtifactService
    from artifacts.store import ArtifactStore

    monkeypatch.setenv("AOI_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    monkeypatch.setenv("AOI_ARTIFACT_DB", str(tmp_path / "artifacts" / "catalogue.sqlite3"))
    service = ArtifactService(
        ArtifactStore(tmp_path / "artifacts", tmp_path / "artifacts" / "catalogue.sqlite3")
    )
    app = create_app(
        workspace_dir=tmp_path / "workspace",
        api_token="secret123",
        artifact_service=service,
    )

    with TestClient(app) as client:
        as_owner = client.get(
            "/api/artifacts/capabilities", headers={"Tailscale-User-Login": OWNER}
        )
        as_operator = client.get(
            "/api/artifacts/capabilities", headers={"Authorization": "Bearer secret123"}
        )
        anonymous = client.get("/api/artifacts/capabilities")

    assert as_owner.status_code == 401
    assert as_operator.status_code == 200
    assert anonymous.status_code == 401