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

    # Research status is a poll of server-injected turn state; the model supplies no ID.
    payload_research, schemas_research = discover_tools(
        FRIDAY_TOOL_SCHEMAS,
        query="check the current research session status",
        domain="research",
    )
    research_names = {(s.get("function") or {}).get("name") for s in schemas_research}
    assert "get_research_session" in research_names
    research_schema = next(s for s in schemas_research if (s.get("function") or {}).get("name") == "get_research_session")
    assert research_schema["function"]["parameters"]["properties"] == {}
    assert payload_research["newly_loaded_count"] == len(schemas_research)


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


def test_dsml_stream_filter_blocks_fragmented_leaks_and_preserves_prose() -> None:
    from friday_chat import DsmlStreamFilter, _strip_dsml_markup

    # 1. Fragmented <｜DSML｜function_calls> across chunk boundaries
    f1 = DsmlStreamFilter()
    chunks = ["Halo Bleu, ini ringkasan. ", "<｜DS", "ML｜function_calls>", "<｜DSML｜invoke name=\"web_search\">"]
    out = "".join(f1.feed(c) for c in chunks) + f1.flush()
    assert out == "Halo Bleu, ini ringkasan. "

    # 2. Orphaned calls> name= tail (real production DeepSeek leak pattern)
    f2 = DsmlStreamFilter()
    chunks2 = ["Cek harganya dulu", "calls> name=\"fetch_webpage\">", "url=\"https://example.com\""]
    out2 = "".join(f2.feed(c) for c in chunks2) + f2.flush()
    assert out2 == "Cek harganya dulu"

    # 3. Legitimate prose with HTML/angle brackets is preserved intact
    f3 = DsmlStreamFilter()
    prose = "Gunakan tag `<div>` dan `a < b` untuk contoh HTML."
    out3 = "".join(f3.feed(prose[i : i + 3]) for i in range(0, len(prose), 3)) + f3.flush()
    assert out3 == prose

    # 4. Direct _strip_dsml_markup cleans both full and orphaned DSML
    assert _strip_dsml_markup("Ringkasan.<｜DSML｜function_calls>junk") == "Ringkasan."
    assert _strip_dsml_markup("Ringkasan. calls> name=\"fetch_webpage\">junk") == "Ringkasan."


def test_progressive_casual_context_is_compact(tmp_path) -> None:
    from friday_chat import _build_system_prompt
    from snapshot_store import SnapshotStore

    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)
    casual_prompt, casual_meta = _build_system_prompt(store, "hi", True, False, False, False, False)
    full_prompt, full_meta = _build_system_prompt(
        store,
        "cek jadwal kuliah undira dan berita tech hari ini",
        True,
        False,
        False,
        False,
        False,
    )
    assert casual_meta["recall_mode"] == "progressive_casual"
    assert full_meta["recall_mode"] != "progressive_casual"
    assert "Bleu" in casual_prompt
    # Casual prompt must be dramatically smaller than full contextual prompt
    assert len(casual_prompt) < len(full_prompt) * 0.35
