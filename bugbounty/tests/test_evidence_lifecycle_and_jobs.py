"""Tests for Evidence Manager uploads, quality gates, finding lifecycle, report editing, and persistent jobs."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
BRIDGE_DIR = REPO_ROOT / "bridge"
for p in (str(REPO_ROOT), str(BRIDGE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

# Minimal valid 1x1 PNG bytes
VALID_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_evidence_upload_quality_gates_lifecycle_and_jobs(tmp_path: Path) -> None:
    from friday_api import create_app

    app = create_app(workspace_dir=tmp_path / "ws", live_mode=False, api_token="tok")
    headers = {"Authorization": "Bearer tok"}

    with TestClient(app) as client:
        progs = client.get("/api/bugbounty/programs", headers=headers).json()["programs"]
        lab_id = progs[0]["id"]

        # Create UI XSS finding (requires screenshot/video for report_ready)
        f_resp = client.post(
            "/api/bugbounty/findings",
            headers=headers,
            json={
                "program_id": lab_id,
                "asset": "http://127.0.0.1:3000/#/search",
                "title": "Reflected XSS in local lab search",
                "vuln_class": "xss",
                "severity": "medium",
                "repro_steps": ["Navigate to search", "Enter harmless canary"],
                "proven_impact": "Script executes in test browser context.",
                "theoretical_impact": "Could read non-HttpOnly cookies if present.",
            },
        ).json()
        fid = f_resp["finding"]["id"]

        # Gate must block report_ready before screenshot is uploaded
        blocked = client.patch(
            f"/api/bugbounty/findings/{fid}",
            headers=headers,
            json={"status": "report_ready"},
        )
        assert blocked.status_code == 400
        assert "screenshot" in blocked.json()["detail"].lower()

        # Reject spoofed HTML disguised as .png
        spoofed = client.post(
            "/api/bugbounty/evidence/upload",
            headers=headers,
            json={
                "finding_id": fid,
                "label": "Spoofed PNG",
                "filename": "evil.png",
                "content_base64": base64.b64encode(b"<html><script>alert(1)</script></html>").decode("ascii"),
            },
        )
        assert spoofed.status_code == 400

        # Upload valid PNG with path traversal filename -> safely stored as UUID
        uploaded = client.post(
            "/api/bugbounty/evidence/upload",
            headers=headers,
            json={
                "finding_id": fid,
                "label": "XSS Canary Screenshot",
                "filename": "../../traversal.png",
                "content_base64": base64.b64encode(VALID_PNG).decode("ascii"),
            },
        )
        assert uploaded.status_code == 200
        ev = uploaded.json()["evidence"]
        assert ".." not in ev["storage_relpath"] and "/" not in ev["storage_relpath"]
        assert ev["kind"] == "screenshot"

        # Serve uploaded image securely
        served = client.get(f"/api/bugbounty/evidence/{ev['id']}/file", headers=headers)
        assert served.status_code == 200
        assert served.headers["x-content-type-options"] == "nosniff"
        assert served.content == VALID_PNG

        # Verify SHA-256 integrity
        ver = client.post(f"/api/bugbounty/evidence/{ev['id']}/verify", headers=headers).json()
        assert ver["ok"] is True

        # Now report_ready passes quality gate
        ready = client.patch(
            f"/api/bugbounty/findings/{fid}",
            headers=headers,
            json={"status": "report_ready", "confidence": "high", "note": "Verified on local lab"},
        )
        assert ready.status_code == 200 and ready.json()["finding"]["status"] == "report_ready"

        # Submitted without manual_confirmation MUST fail
        sub_blocked = client.patch(
            f"/api/bugbounty/findings/{fid}",
            headers=headers,
            json={"status": "submitted", "manual_confirmation": False},
        )
        assert sub_blocked.status_code == 400

        # History tracks transitions
        detail = client.get(f"/api/bugbounty/findings/{fid}", headers=headers).json()
        assert detail["evidence_gate"]["ready"] is True
        assert any(h["to_status"] == "report_ready" for h in detail["history"])

        # Draft + edit report with secret re-redaction
        draft = client.post("/api/bugbounty/reports/draft", headers=headers, json={"finding_id": fid}).json()["report"]
        edited = client.patch(
            f"/api/bugbounty/reports/{draft['id']}",
            headers=headers,
            json={"markdown_body": draft["markdown_body"] + "\nAuthorization: Bearer leaky_token_12345678\n"},
        )
        assert edited.status_code == 200
        assert "leaky_token_12345678" not in edited.json()["report"]["markdown_body"]

        # Auditable soft-delete removes evidence from active list
        deleted = client.delete(f"/api/bugbounty/evidence/{ev['id']}?reason=cleanup", headers=headers)
        assert deleted.status_code == 200
        assert client.get(f"/api/bugbounty/evidence?finding_id={fid}", headers=headers).json()["evidence"] == []
        assert len(client.get(f"/api/bugbounty/evidence?finding_id={fid}&include_deleted=true", headers=headers).json()["evidence"]) == 1

        # Idempotent persistent job queue prevents duplicate jobs
        j1 = client.post(
            "/api/bugbounty/jobs",
            headers=headers,
            json={"program_id": lab_id, "job_type": "passive_inventory", "idempotency_key": "lab-inv-001"},
        ).json()
        j2 = client.post(
            "/api/bugbounty/jobs",
            headers=headers,
            json={"program_id": lab_id, "job_type": "passive_inventory", "idempotency_key": "lab-inv-001"},
        ).json()
        assert j1["deduplicated"] is False and j2["deduplicated"] is True and j1["job"]["id"] == j2["job"]["id"]
