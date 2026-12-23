"""Tests for the isolated Bug Bounty Research Engine (policy, scope, auth, redaction, disable-safety)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BRIDGE_DIR = REPO_ROOT / "bridge"
for p in (str(REPO_ROOT), str(BRIDGE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from bugbounty.core.orchestrator import BugBountyEngine
from bugbounty.core.redaction import redact_text


def test_scope_enforcer_fail_closed_and_precedence(tmp_path: Path) -> None:
    eng = BugBountyEngine(workspace_dir=tmp_path)
    prog = eng.programs.upsert_program(
        platform="hackerone",
        handle="acme-test",
        name="Acme Test",
        in_scope=["*.acme.example", "api.acme.example"],
        out_of_scope=["blog.acme.example", "status.acme.example"],
        program_type="public_bbp",
    )

    assert eng.check_scope(prog.id, "https://app.acme.example/login")["allowed"] is True
    assert eng.check_scope(prog.id, "https://blog.acme.example/")["allowed"] is False
    assert eng.check_scope(prog.id, "https://evil.com/")["allowed"] is False
    assert eng.check_scope(prog.id, "http://127.0.0.1:8080/")["allowed"] is False
    assert eng.check_scope(prog.id, "https://help.zendesk.com/")["allowed"] is False


def test_policy_versioning_and_ambiguity_detection(tmp_path: Path) -> None:
    eng = BugBountyEngine(workspace_dir=tmp_path)
    prog = eng.programs.upsert_program(
        platform="bugcrowd",
        handle="sample-vdp",
        name="Sample VDP",
        in_scope=["app.sample.example"],
    )
    snap1 = eng.programs.record_policy_snapshot(prog.id, raw_policy="No details yet.")
    assert snap1["policy_changed"] is False
    assert snap1["snapshot"]["parsed"]["requires_manual_review"] is True

    snap2 = eng.programs.record_policy_snapshot(
        prog.id,
        raw_policy="Safe Harbor applies. Max 3 req/sec. Header X-Bug-Bounty: bleu. Hacker-in-the-loop required.",
    )
    assert snap2["policy_changed"] is True
    assert snap2["snapshot"]["parsed"]["safe_harbor"] is True
    assert snap2["snapshot"]["parsed"]["rate_limit_rps"] == 3.0
    assert snap2["snapshot"]["parsed"]["required_headers"]["X-Bug-Bounty"] == "bleu"
    assert snap2["snapshot"]["parsed"]["automation_policy"] == "human_in_loop"


def test_llm_override_and_unauthorized_actions_rejected(tmp_path: Path) -> None:
    eng = BugBountyEngine(workspace_dir=tmp_path)
    prog = eng.programs.upsert_program(
        platform="hackerone",
        handle="strict-corp",
        name="Strict Corp",
        in_scope=["app.strict.example"],
        rate_limit_rps=2.0,
        automation_policy="human_in_loop",
    )
    auth = eng.programs.set_authorization(
        program_id=prog.id,
        authorized=True,
        active_testing_approved=False,
        allowed_methods=["GET", "HEAD"],
        max_requests_per_second=2.0,
    )

    # Active scan without human approval -> blocked
    r1 = eng.scanner.run_controlled_check(
        program=prog, auth=auth, target_asset="https://app.strict.example", active=True
    )
    assert r1["allowed"] is False and r1["requires_human_approval"] is True

    # LLM override attempt -> always blocked
    r2 = eng.scanner.run_controlled_check(
        program=prog,
        auth=auth,
        target_asset="https://app.strict.example",
        active=False,
        llm_override_requested=True,
    )
    assert r2["allowed"] is False and "LLM override" in r2["reason"]

    # Disallowed method -> blocked
    r3 = eng.scanner.run_controlled_check(
        program=prog, auth=auth, target_asset="https://app.strict.example", http_method="DELETE"
    )
    assert r3["allowed"] is False

    # Rate limit exceeded -> blocked
    r4 = eng.scanner.run_controlled_check(
        program=prog, auth=auth, target_asset="https://app.strict.example", requested_rps=10.0
    )
    assert r4["allowed"] is False

    # Forbidden operation -> always blocked
    d_dos = eng.auth_guard.evaluate(
        program=prog, auth=auth, action="dos", target="https://app.strict.example"
    )
    assert d_dos.allowed is False

    # Expired auth -> blocked
    auth.expires_at = "2020-01-01T00:00:00+00:00"
    d_exp = eng.auth_guard.evaluate(
        program=prog, auth=auth, action="passive_check", target="https://app.strict.example"
    )
    assert d_exp.allowed is False

    # Safe passive check with valid non-expired auth -> allowed
    auth.expires_at = ""
    r_ok = eng.scanner.run_controlled_check(
        program=prog, auth=auth, target_asset="https://app.strict.example", http_method="GET", requested_rps=1.0
    )
    assert r_ok["allowed"] is True and r_ok["status"] == "completed_safe"


def test_findings_dedup_evidence_redaction_and_report(tmp_path: Path) -> None:
    eng = BugBountyEngine(workspace_dir=tmp_path)
    prog = eng.programs.list_programs()
    if not prog:
        eng.get_overview()
        prog = eng.programs.list_programs()
    target_prog = prog[0]

    # Passive recon rejects out-of-scope
    recon = eng.passive_recon.register_assets(
        program=target_prog,
        assets=["127.0.0.1", "https://external.example.com"],
        technologies=["Express"],
        endpoints=["/api/v1/users/42", "/rest/user/login"],
    )
    assert len(recon["accepted"]) == 1 and len(recon["rejected"]) == 1

    surface = eng.attack_surface.analyze_endpoints(["/api/v1/users/42", "/rest/user/login"])
    assert surface["total"] == 2
    assert len(eng.vuln_analysis.list_classes()) == 12

    f1, dup1 = eng.validation.record_finding(
        program_id=target_prog.id,
        asset="http://127.0.0.1:3000/api/v1/users/42",
        title="IDOR exposes another test user's basket",
        vuln_class="idor_bola",
        severity="high",
        summary="Authorization Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyIjoiYSJ9.sig123 was ignored.",
        repro_steps=["Create basket with Account A", "Read with Account B"],
    )
    f2, dup2 = eng.validation.record_finding(
        program_id=target_prog.id,
        asset="http://127.0.0.1:3000/api/v1/users/42",
        title="IDOR exposes another test user's basket",
        vuln_class="idor_bola",
    )
    assert dup1 is False and dup2 is True and f1.id == f2.id

    ev = eng.validation.add_evidence(
        finding_id=f1.id,
        kind="http_trace",
        label="Cross-account read",
        content="Authorization: Bearer supersecret_token_value_12345\nCookie: session=abc999",
    )
    assert "supersecret_token_value_12345" not in ev.content_redacted
    assert "abc999" not in ev.content_redacted
    assert eng.validation.verify_evidence_integrity(ev.id)["ok"] is True

    report = eng.reporting.generate_draft(program=target_prog, finding=f1, evidence=[ev])
    assert "supersecret_token_value_12345" not in report["markdown_body"]
    assert report["status"] == "draft"

    summary = eng.build_friday_summary()
    assert "supersecret_token_value_12345" not in str(summary)
    assert summary["counts"]["findings_total"] == 1

    # Isolated DB path check
    assert eng.store.db_path == tmp_path / "bugbounty" / "bugbounty.db"
    assert eng.store.db_path.is_file()

    # Learning progress
    eng.learning.update_progress(lesson_id=f1.lesson_id, status="completed", quiz_score=90)
    lessons = eng.learning.list_lessons_with_progress()
    assert any(l["id"] == f1.lesson_id and l["status"] == "completed" for l in lessons)


def test_secret_redactor() -> None:
    raw = "Authorization: Bearer abcdef1234567890 api_key=sk_test_1234567890abcdef"
    out = redact_text(raw)
    assert "abcdef1234567890" not in out
    assert "sk_test_1234567890abcdef" not in out


def test_friday_integration_and_disable_safety(tmp_path: Path, monkeypatch) -> None:
    from friday_api import create_app

    app = create_app(workspace_dir=tmp_path / "ws", live_mode=False)
    with TestClient(app) as client:
        # Enabled by default
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        r_ov = client.get("/api/bugbounty/overview")
        assert r_ov.status_code == 200
        assert r_ov.json()["ok"] is True

        # Disabled -> bugbounty returns 503, unrelated Friday routes stay 200
        monkeypatch.setenv("AOI_BUGBOUNTY_ENABLED", "0")
        r_disabled = client.get("/api/bugbounty/overview")
        assert r_disabled.status_code == 503
        r_health_after = client.get("/api/health")
        assert r_health_after.status_code == 200
