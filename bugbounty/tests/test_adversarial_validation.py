"""Adversarial security hardening & full end-to-end workflow validation tests."""

from __future__ import annotations

import concurrent.futures
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BRIDGE_DIR = REPO_ROOT / "bridge"
for p in (str(REPO_ROOT), str(BRIDGE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from bugbounty.core.orchestrator import BugBountyEngine
from bugbounty.core.scope_enforcer import ScopeEnforcer


@pytest.mark.parametrize(
    "bad_target",
    [
        "https://app.acme.example@evil.com/",
        "app.acme.example@evil.com",
        "https://app.acme.example\\@evil.com/",
        "http://2130706433/",            # decimal 127.0.0.1
        "http://0x7f000001/",            # hex 127.0.0.1
        "http://0177.0.0.1/",            # octal 127.0.0.1
        "http://[::1]:3000/",            # IPv6 loopback
        "http://[::ffff:127.0.0.1]/",    # IPv4-mapped IPv6 loopback
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://100.64.0.1/",            # Tailscale CGNAT
        "http://10.0.0.1/",              # RFC1918
        "http://192.168.1.1/",           # RFC1918
        "http://0.0.0.0/",               # unspecified
        "file:///etc/passwd",            # non-http scheme
        "javascript:alert(1)",           # non-http scheme
        "https://sub..acme.example/",    # double dot
        "https://acme.example/",         # apex NOT covered by *.acme.example
        "https://app.acme.example.evil.com/",  # suffix spoofing
        "https://help.zendesk.com/",     # third-party SaaS
        "https://sub.blog.acme.example/", # wildcard out-of-scope
        "https://blog.acme.example/",    # apex of wildcard out-of-scope
        "https://app.acme.example\r\nX-Evil: 1", # CRLF injection
    ],
)
def test_scope_enforcer_blocks_adversarial_bypasses(bad_target: str) -> None:
    enforcer = ScopeEnforcer()
    dec = enforcer.check_target(
        target=bad_target,
        in_scope=["*.acme.example", "api.acme.example"],
        out_of_scope=["*.blog.acme.example"],
        is_local_lab=False,
    )
    assert dec.allowed is False, f"Expected BLOCKED for adversarial target: {bad_target!r}"


def test_scope_enforcer_idn_normalization_and_redirect_chain() -> None:
    enforcer = ScopeEnforcer()
    # IDN homograph must NOT match ASCII in-scope host
    dec_idn = enforcer.check_target(
        target="https://арр.acme.example/",  # Cyrillic 'а', 'р', 'р'
        in_scope=["app.acme.example"],
        out_of_scope=[],
    )
    assert dec_idn.allowed is False

    # Redirect chain escaping scope must be blocked
    dec_redir = enforcer.validate_redirect_chain(
        urls=[
            "https://app.acme.example/start",
            "https://api.acme.example/next",
            "http://169.254.169.254/latest/meta-data/",
        ],
        in_scope=["*.acme.example"],
        out_of_scope=[],
    )
    assert dec_redir.allowed is False and "hop 2" in dec_redir.reason


def test_local_lab_accepts_only_loopback_ipv4_ipv6() -> None:
    enforcer = ScopeEnforcer()
    assert enforcer.check_target(target="http://127.0.0.1:3000", in_scope=["127.0.0.1", "localhost"], out_of_scope=[], is_local_lab=True).allowed is True
    assert enforcer.check_target(target="http://localhost:3000", in_scope=["127.0.0.1", "localhost"], out_of_scope=[], is_local_lab=True).allowed is True
    assert enforcer.check_target(target="http://[::1]:3000", in_scope=["127.0.0.1", "localhost", "::1"], out_of_scope=[], is_local_lab=True).allowed is True
    assert enforcer.check_target(target="https://example.com", in_scope=["127.0.0.1", "localhost", "*.com"], out_of_scope=[], is_local_lab=True).allowed is False


def test_concurrent_writes_and_backup_restore(tmp_path: Path) -> None:
    eng = BugBountyEngine(workspace_dir=tmp_path)
    eng.get_overview()

    def _write(i: int) -> None:
        eng.store.log_audit(
            action=f"concurrent_test_{i}",
            allowed=True,
            reason="synthetic stress check",
            actor="pytest",
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_write, i) for i in range(40)]
        for f in futs:
            f.result()

    backup_file = tmp_path / "backup" / "bugbounty_backup.db"
    eng.store.backup_to(backup_file)
    assert backup_file.is_file()

    # Corrupt original path with a fresh empty DB, then restore from verified backup
    eng.store.db_path.unlink()
    eng.store._initialized = False
    eng.store.restore_from(backup_file)

    entries = eng.store.list_audit(limit=100)
    assert sum(1 for e in entries if e["action"].startswith("concurrent_test_")) == 40


def test_full_end_to_end_api_workflow_local_lab(tmp_path: Path) -> None:
    from friday_api import create_app

    app = create_app(workspace_dir=tmp_path / "ws", live_mode=False, api_token="test-token")
    headers = {"Authorization": "Bearer test-token"}

    with TestClient(app) as client:
        # 1. Overview & auto-seeded local lab
        ov = client.get("/api/bugbounty/overview", headers=headers)
        assert ov.status_code == 200 and ov.json()["counts"]["programs"] == 1

        progs = client.get("/api/bugbounty/programs", headers=headers).json()["programs"]
        lab_id = progs[0]["id"]

        # 2. Scope validation (allow loopback, deny external)
        assert client.post("/api/bugbounty/scope/check", headers=headers, json={"program_id": lab_id, "target": "http://127.0.0.1:3000"}).json()["allowed"] is True
        assert client.post("/api/bugbounty/scope/check", headers=headers, json={"program_id": lab_id, "target": "https://example.com"}).json()["allowed"] is False

        # 3. Research session
        sess = client.post("/api/bugbounty/sessions", headers=headers, json={"program_id": lab_id, "title": "Juice Shop baseline", "stage": "recon"}).json()["session"]
        assert sess["id"].startswith("bbs_")

        # 4. Passive recon
        recon = client.post(
            "/api/bugbounty/recon/passive",
            headers=headers,
            json={
                "program_id": lab_id,
                "assets": ["127.0.0.1", "https://not-in-scope.example"],
                "technologies": ["Express", "Angular"],
                "endpoints": ["/rest/user/login", "/api/BasketItems/1"],
            },
        ).json()
        assert len(recon["accepted"]) == 1 and len(recon["rejected"]) == 1

        # 5. Attack surface analysis
        surf = client.post("/api/bugbounty/surface/analyze", headers=headers, json={"endpoints": ["/rest/user/login", "/api/BasketItems/1"]}).json()
        assert surf["summary"]["auth_flow"] == 1
        assert surf["summary"]["object_identifier"] == 1

        # 6. Controlled safe scan
        scan = client.post(
            "/api/bugbounty/scans/controlled",
            headers=headers,
            json={"program_id": lab_id, "target_asset": "http://127.0.0.1:3000", "active": False, "session_id": sess["id"]},
        ).json()
        assert scan["allowed"] is True and scan["status"] == "completed_safe"

        # 7. Candidate finding (must start as candidate, not confirmed)
        f_resp = client.post(
            "/api/bugbounty/findings",
            headers=headers,
            json={
                "program_id": lab_id,
                "asset": "http://127.0.0.1:3000/api/BasketItems/1",
                "title": "Synthetic IDOR lab test",
                "vuln_class": "idor_bola",
                "severity": "high",
                "summary": "Owned lab test accounts only.",
                "expected_behavior": "Server rejects cross-user access with 403.",
                "actual_behavior": "Server returned basket item for test Account A.",
                "repro_steps": ["Create Account A and B", "Swap basket ID between owned test accounts"],
            },
        ).json()
        fid = f_resp["finding"]["id"]
        assert f_resp["finding"]["status"] == "candidate"

        # 8. Evidence with secret redaction
        ev = client.post(
            "/api/bugbounty/evidence",
            headers=headers,
            json={"finding_id": fid, "kind": "http_trace", "label": "Minimal PoC", "content": "Authorization: Bearer secret_lab_token_999999"},
        ).json()["evidence"]
        assert "secret_lab_token_999999" not in ev["content_redacted"]

        # 9. Validate finding
        val = client.patch(f"/api/bugbounty/findings/{fid}", headers=headers, json={"status": "validated", "confidence": "high"}).json()["finding"]
        assert val["status"] == "validated"

        # 10. Report draft (redacted, draft-only)
        rpt = client.post("/api/bugbounty/reports/draft", headers=headers, json={"finding_id": fid}).json()["report"]
        assert rpt["status"] == "draft" and "secret_lab_token_999999" not in rpt["markdown_body"]

        # 11. Unauthenticated mutation rejected (401)
        unauth = client.post("/api/bugbounty/scope/check", json={"program_id": lab_id, "target": "http://127.0.0.1:3000"})
        assert unauth.status_code == 401
