import json
from pathlib import Path

import friday_chat


def _resolve(tmp_path: Path, payload: dict) -> str | None:
    """Exercise the resolver against a real config file without touching host paths."""
    cfg = tmp_path / "openclaw.json"
    cfg.write_text(json.dumps(payload), encoding="utf-8")
    return friday_chat._openclaw_gateway_url_from_config(cfg)


def test_local_gateway_resolves_to_loopback(tmp_path: Path) -> None:
    """A local gateway binds a port, not a remote URL.

    Regression: only `gateway.remote.url` was read, so a `mode: "local"` install reported
    no reachable backend while its gateway was running and healthy.
    """
    url = _resolve(tmp_path, {"gateway": {"mode": "local", "port": 18789}})
    assert url == "http://127.0.0.1:18789"


def test_local_gateway_defaults_to_standard_port(tmp_path: Path) -> None:
    assert _resolve(tmp_path, {"gateway": {"mode": "local"}}) == "http://127.0.0.1:18789"


def test_remote_gateway_still_wins(tmp_path: Path) -> None:
    url = _resolve(
        tmp_path,
        {"gateway": {"mode": "local", "remote": {"url": "wss://gw.example.test/ws"}}},
    )
    assert url == "https://gw.example.test/ws"


def test_unparsable_or_absent_config_returns_none(tmp_path: Path) -> None:
    assert _resolve(tmp_path, {"gateway": "not-an-object"}) is None
    assert _resolve(tmp_path, {}) is None
    missing = tmp_path / "absent.json"
    assert friday_chat._openclaw_gateway_url_from_config(missing) is None
