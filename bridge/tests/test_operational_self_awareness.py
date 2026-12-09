"""Acceptance tests for Operational Self-Awareness, Capability Reconciliation & Watchtower Audit."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from cognitive_continuity import (
    ARCHITECTURAL_INTENT_CATALOG,
    OPENCLAW_RECONCILIATION_MAP,
    build_unified_capability_registry,
)
from learning_engine import SelfLearningEngine
from personal_os import PersonalOSEngine


class _OfflineMeshStub:
    def list_workers(self) -> list[dict[str, object]]:
        return [
            {"worker_id": "desktop-win", "status": "offline"},
            {"worker_id": "fedora-laptop", "status": "offline"},
        ]


def test_openclaw_reconciliation_prevents_false_missing_capabilities() -> None:
    for redundant_plugin in ("document-extract", "web-readability", "agntdata-youtube", "google"):
        entry = OPENCLAW_RECONCILIATION_MAP[redundant_plugin]
        assert entry["status"] == "redundant"
        assert "Native AOI" in entry["preferred_implementation"]

    for disabled_plugin in ("code-mode-quickjs", "microsoft"):
        entry = OPENCLAW_RECONCILIATION_MAP[disabled_plugin]
        assert entry["status"] == "intentionally_disabled"


def test_execution_readiness_separates_vps_from_offline_compute_mesh(tmp_path: Path) -> None:
    pos = PersonalOSEngine(tmp_path)
    reg = pos.get_capability_registry(compute_mesh=_OfflineMeshStub())
    assert reg["ok"] is True

    readiness = reg["execution_readiness"]
    # Offline local Compute Mesh workers must NEVER mark VPS execution unavailable
    assert readiness["vps_immediate"]["status"] == "operational"
    assert readiness["opportunistic_local_mesh"]["status"] == "offline"
    assert readiness["opportunistic_local_mesh"]["workers_online"] == 0
    assert readiness["opportunistic_local_mesh"]["workers_total"] == 2

    mesh_cap = next(c for c in reg["capabilities"] if c["id"] == "compute_mesh")
    assert mesh_cap["state"] == "offline"
    assert "VPS execution remains 100% operational" in mesh_cap["runtime_note"]
    assert "opportunistically" in mesh_cap["purpose"].lower()


def test_architectural_intent_documents_core_capabilities() -> None:
    by_id = {c["id"]: c for c in ARCHITECTURAL_INTENT_CATALOG}
    for required_id in (
        "compute_mesh",
        "kulon_campus_sync",
        "knowledge_curation_intel",
        "resource_coordinator",
        "web_intelligence",
        "document_extraction",
        "google_workspace",
    ):
        assert required_id in by_id
        cap = by_id[required_id]
        assert cap["purpose"]
        assert cap["original_problem"]
        assert cap["authoritative_owner"]
        assert cap["fallback"]


def test_watchlist_deduplication_and_relevance_audit(tmp_path: Path) -> None:
    pytest.importorskip("fcntl")
    from intel_engine import IntelEngine

    intel = IntelEngine(tmp_path)
    wl_crypto = intel.add_watchlist("Crypto Pulse", "topic", r"bitcoin|crypto")
    wl_disk = intel.add_watchlist("Disk Guard", "disk_gb", "", threshold=5.0)

    sample_nodes = [{"title": "Bitcoin hits new weekly range", "summary": "Crypto market update"}]
    # First evaluation triggers + increments count
    hits1 = intel._evaluate_watchlists(sample_nodes, {"disk_free_gb": 28.0})
    assert any(h["id"] == wl_crypto["id"] and not h["deduplicated"] for h in hits1)

    # Identical repeated headline is deduplicated instead of inflating trigger_count
    hits2 = intel._evaluate_watchlists(sample_nodes, {"disk_free_gb": 28.0})
    assert any(h["id"] == wl_crypto["id"] and h["deduplicated"] for h in hits2)

    audit = intel.audit_watchlists()
    assert audit["available"] is True
    by_id = {w["id"]: w for w in audit["watches"]}
    assert by_id[wl_crypto["id"]]["trigger_count"] == 1
    assert by_id[wl_disk["id"]]["trigger_count"] == 0
    assert by_id[wl_disk["id"]]["classification"] == "healthy_guard_silent"


def test_unified_registry_integrates_learning_and_intel_telemetry(tmp_path: Path) -> None:
    pytest.importorskip("fcntl")
    from intel_engine import IntelEngine

    intel = IntelEngine(tmp_path)
    intel.add_watchlist("Disk Guard", "disk_gb", "", threshold=5.0)
    learner = SelfLearningEngine(tmp_path)
    learner.record_contradiction(
        domain="technical",
        claim_a="Old flag",
        claim_b="New flag",
    )

    reg = build_unified_capability_registry(
        compute_mesh=_OfflineMeshStub(),
        intel_engine=intel,
        learning_engine=learner,
        checked_at="2026-12-10T01:10:00+07:00",
    )
    assert reg["watchlist_audit"]["healthy_silent_guards"] >= 1
    assert reg["skill_telemetry"]["open_contradictions"] == 1
    assert reg["skill_telemetry"]["telemetry_coverage"] == "partial_persisted_records"


def test_inspect_aoi_capabilities_tool_executes_cleanly(tmp_path: Path) -> None:
    import asyncio
    import json
    from friday_tools import execute_friday_tool
    from snapshot_store import SnapshotStore

    store = SnapshotStore(tmp_path, live_mode=False)
    out = json.loads(
        asyncio.run(execute_friday_tool("inspect_aoi_capabilities", {"section": "reconciliation"}, store))
    )
    assert out["ok"] is True
    assert out["openclaw_reconciliation"]["document-extract"]["status"] == "redundant"
    assert out["openclaw_reconciliation"]["google"]["status"] == "redundant"


def test_unified_registry_handles_dict_google_accounts_payload() -> None:
    class _GoogleDictStub:
        def list_accounts(self) -> dict[str, object]:
            return {
                "ok": True,
                "accounts": [
                    {"account_key": "college_workspace", "status": "connected"},
                    {"account_key": "personal_drive", "status": "disconnected"},
                ],
            }

    reg = build_unified_capability_registry(
        compute_mesh=_OfflineMeshStub(),
        google_workspace=_GoogleDictStub(),
        checked_at="2026-12-10T01:25:00+07:00",
    )
    gw = next(c for c in reg["capabilities"] if c["id"] == "google_workspace")
    assert gw["state"] == "operational"
    assert gw["details"]["accounts_connected"] == 1
    assert gw["details"]["accounts_configured"] == 2

