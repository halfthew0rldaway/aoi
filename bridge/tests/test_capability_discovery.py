"""Tests for dynamic capability discovery, permission gating, and tool-result bounding."""

from __future__ import annotations

import json


def test_dynamic_capability_discovery_respects_authorization_boundaries() -> None:
    from tools.discovery import ARTIFACT_TOOL_NAMES, discover_tools
    from tools.schemas import FRIDAY_TOOL_SCHEMAS

    # 1. When artifact_enabled=False, artifact tools MUST NOT be exposed (security gate!)
    payload_denied, schemas_denied = discover_tools(
        FRIDAY_TOOL_SCHEMAS,
        query="generate a PDF report and deliver it",
        domain="artifacts",
        artifact_enabled=False,
    )
    denied_names = {(s.get("function") or {}).get("name") for s in schemas_denied}
    assert denied_names.isdisjoint(ARTIFACT_TOOL_NAMES)
    assert len(payload_denied["unavailable"]) >= 1

    # 2. When artifact_enabled=True, artifact tools are discovered cleanly
    payload_ok, schemas_ok = discover_tools(
        FRIDAY_TOOL_SCHEMAS,
        query="generate a PDF report",
        domain="artifacts",
        artifact_enabled=True,
    )
    ok_names = {(s.get("function") or {}).get("name") for s in schemas_ok}
    assert "create_artifact" in ok_names
    assert payload_ok["newly_loaded_count"] == len(schemas_ok)

    # 3. Already-loaded tools are not duplicated in returned schemas
    payload_dup, schemas_dup = discover_tools(
        FRIDAY_TOOL_SCHEMAS,
        query="generate a PDF report",
        domain="artifacts",
        artifact_enabled=True,
        already_loaded=ok_names,
    )
    assert schemas_dup == []
    assert payload_dup["newly_loaded_count"] == 0

    # 4. Indonesian cross-domain discovery (campus schedule) recovers from missed initial routing
    payload_id, schemas_id = discover_tools(
        FRIDAY_TOOL_SCHEMAS,
        query="cek jadwal kuliah undira dan tugas kulon",
    )
    id_names = {(s.get("function") or {}).get("name") for s in schemas_id}
    assert "get_campus_schedule" in id_names


def test_bound_tool_result_preserves_valid_json_under_budget() -> None:
    from tools.discovery import bound_tool_result

    small = json.dumps({"ok": True, "count": 2})
    assert bound_tool_result("web_search", small, max_chars=2000) == small

    huge = json.dumps(
        {
            "ok": True,
            "text": "A" * 12000,
            "items": [{"id": i, "title": f"Item {i}"} for i in range(40)],
        }
    )
    bounded = bound_tool_result("fetch_webpage", huge, max_chars=4000)
    assert len(bounded) <= 4000
    parsed = json.loads(bounded)
    assert parsed["ok"] is True
    assert parsed.get("_context_bounded") is True or parsed.get("truncated") is True
