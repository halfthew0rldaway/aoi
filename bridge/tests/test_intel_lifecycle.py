from __future__ import annotations

import asyncio
import hashlib
import sqlite3
from pathlib import Path

import intel_engine as intel_module
from intel_engine import IntelEngine


def _add_node(engine: IntelEngine, key: str, *, ttl_days: int = 21) -> dict:
    categories = ["silicon", "ai_ml", "infra_security", "dev_tools", "campus", "gaming"]
    category = categories[sum(ord(char) for char in key) % len(categories)]
    token = hashlib.sha256(key.encode()).hexdigest()
    _, node = engine.upsert_canonical_node(
        topic_key=key,
        category=category,
        title=token[:20],
        summary=f"{token[20:32]} {token[32:44]} {token[44:56]} {token[56:64]} measurement {int(token[:8], 16)}.",
        key_facts=[{"date": "2026-11-29", "fact": f"Unique evidence for {key}"}],
        source={"url": f"https://example.test/{key}", "domain": "example.test", "trust_score": 0.9},
        ttl_days=ttl_days,
    )
    return node


def test_legacy_article_rows_are_unknown_and_inventory_counts_are_exact(tmp_path: Path) -> None:
    db_path = tmp_path / "memory" / "intel_brain.db"
    db_path.parent.mkdir(parents=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE seen_articles (
            url_hash TEXT PRIMARY KEY, url TEXT NOT NULL, feed_id TEXT NOT NULL,
            title TEXT NOT NULL, published_at TEXT, crawled_at TEXT NOT NULL, topic_key TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO seen_articles VALUES (?, ?, ?, ?, ?, ?, NULL)",
        (
            hashlib.sha256(b"https://example.test/old").hexdigest()[:24],
            "https://example.test/old",
            "feed-old",
            "Old source title",
            None,
            "2026-11-20 10:00 WIB",
        ),
    )
    conn.commit()
    conn.close()

    engine = IntelEngine(tmp_path)
    stats = engine.get_knowledge_statistics()

    assert stats["articles"]["total_url_records"] == 1
    assert stats["articles"]["unique_url_records"] == 1
    assert stats["articles"]["payload_available"] == 0
    assert stats["articles"]["processing_status"] == {"legacy_unknown": 1}
    assert stats["canonical"]["total"] == 0
    assert stats["feeds"]["active_count"] is None
    assert stats["checked_at"]

    page = engine.browse_articles(limit=10)
    assert page["items"][0]["processing_status"] == "legacy_unknown"
    assert page["items"][0]["raw_summary"] == ""

    # If the original feed later republishes payload for this URL, resume the
    # previously unknown record instead of silently skipping it forever.
    assert engine.acquire_articles(
        "feed-old",
        [{
            "url": "https://example.test/old",
            "title": "Old source title",
            "summary": "Recovered summary with enough source context to process safely.",
            "category": "ai_ml",
            "trust_score": 0.8,
        }],
    ) == 0
    recovered = engine.claim_pending_articles("recovery-batch")
    assert len(recovered) == 1
    assert recovered[0]["summary"].startswith("Recovered summary")


def test_node_browsing_is_bounded_and_includes_historical_records_on_request(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)
    first = _add_node(engine, "page-first")
    second = _add_node(engine, "page-second")
    third = _add_node(engine, "page-third")
    expired = _add_node(engine, "page-expired", ttl_days=0)
    archived = _add_node(engine, "page-archived")
    conn = engine._connect()
    try:
        conn.execute("UPDATE canonical_nodes SET ttl_expires_at = '2000-01-01 00:00:00 WIB' WHERE id = ?", (expired["id"],))
        conn.commit()
    finally:
        conn.close()
    engine.archive_node(archived["id"])

    page_one = engine.browse_nodes(limit=2)
    page_two = engine.browse_nodes(limit=2, after_id=page_one["next_cursor"])

    assert [item["id"] for item in page_one["items"]] == [first["id"], second["id"]]
    assert page_one["total"] == 3
    assert page_one["has_more"] is True
    assert [item["id"] for item in page_two["items"]] == [third["id"]]
    assert page_two["total"] == 3
    assert page_two["has_more"] is False

    historical = engine.browse_nodes(limit=10, include_archived=True, include_expired=True)
    assert len(historical["items"]) == 5
    assert {item["id"] for item in historical["items"]} == {
        first["id"], second["id"], third["id"], expired["id"], archived["id"]
    }


def test_maintenance_is_read_only_and_archive_restore_preserves_provenance(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)
    stale = _add_node(engine, "stale-candidate", ttl_days=0)
    conn = engine._connect()
    try:
        conn.execute("UPDATE canonical_nodes SET ttl_expires_at = '2000-01-01 00:00:00 WIB' WHERE id = ?", (stale["id"],))
        conn.commit()
    finally:
        conn.close()
    confidence = stale["confidence"]
    original_status = stale["status"]
    source_url = stale["sources"][0]["url"]

    report = engine.maintain_database()
    assert report["dry_run"] is True
    assert report["archived_stale"] == 0
    assert report["retention_candidates"]["count"] >= 1
    assert list(engine.snapshots_dir.glob("intel_brain.*.bak")) == []
    assert engine.get_node(stale["id"], include_archived=True)["status"] == original_status

    archived = engine.archive_node(stale["id"])
    assert archived["status"] == "archived"
    assert archived["confidence"] == confidence
    assert archived["sources"][0]["url"] == source_url
    assert engine.get_knowledge_coverage()["fts_indexed_nodes"] == 1

    restored = engine.restore_archived_node(stale["id"])
    assert restored["status"] == original_status
    assert restored["confidence"] == confidence
    assert restored["sources"][0]["url"] == source_url


def test_stale_running_batch_is_marked_interrupted_without_discarding_queue(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)
    conn = engine._connect()
    try:
        conn.execute(
            "INSERT INTO intel_batches (batch_id, started_at, categories_json, status) VALUES (?, ?, '[]', 'running')",
            ("stale-run", "2026-11-27 03:00:00 WIB"),
        )
        conn.execute(
            "INSERT INTO intel_batches (batch_id, started_at, categories_json, status) VALUES (?, ?, '[]', 'running')",
            ("recent-run", "2099-01-01 00:00:00 WIB"),
        )
        conn.commit()
    finally:
        conn.close()
    engine.acquire_articles(
        "feed-pending",
        [{"url": "https://example.test/pending", "title": "Pending item", "summary": "Queued record for recovery."}],
    )

    assert engine.reconcile_interrupted_batches(stale_after_seconds=3600) == 1
    conn = engine._connect()
    try:
        states = {row["batch_id"]: row["status"] for row in conn.execute("SELECT batch_id,status FROM intel_batches")}
    finally:
        conn.close()
    assert states["stale-run"] == "interrupted"
    assert states["recent-run"] == "running"
    assert engine.article_backlog_count() == 1


def test_expired_durable_knowledge_stays_retrievable_and_ttl_review_respects_policy(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)
    durable = _add_node(engine, "durable-unused-paper", ttl_days=0)
    conn = engine._connect()
    try:
        conn.execute(
            "UPDATE canonical_nodes SET ttl_expires_at = '2000-01-01 00:00:00 WIB' WHERE id = ?",
            (durable["id"],),
        )
        conn.commit()
    finally:
        conn.close()
    engine.set_node_lifecycle_class(durable["id"], "durable_technical")

    visible = engine.browse_nodes(limit=20, category=durable["category"])
    assert durable["id"] in {item["id"] for item in visible["items"]}
    stats = engine.get_knowledge_statistics()
    assert stats["canonical"]["active"] == 1
    assert stats["canonical"]["stale"] == 0
    candidate = next(item for item in engine.review_retention_candidates()["items"] if item["id"] == durable["id"])
    assert candidate["archive_recommended"] is False
    assert candidate["permanent_deletion_eligible"] is False
    assert "historical retrieval" in candidate["reason"]

    temporary = _add_node(engine, "temporary-sale-signal", ttl_days=0)
    conn = engine._connect()
    try:
        conn.execute(
            "UPDATE canonical_nodes SET ttl_expires_at = '2000-01-01 00:00:00 WIB' WHERE id = ?",
            (temporary["id"],),
        )
        conn.commit()
    finally:
        conn.close()
    engine.set_category_lifecycle_class(temporary["category"], "temporary_intel")
    current_context = engine.browse_nodes(limit=20, category=temporary["category"])
    assert temporary["id"] not in {item["id"] for item in current_context["items"]}
    candidates = {item["id"]: item for item in engine.review_retention_candidates()["items"]}
    assert candidates[temporary["id"]]["archive_recommended"] is True
    engine.set_category_protection(temporary["category"], True)
    protected = {item["id"]: item for item in engine.review_retention_candidates()["items"]}
    assert protected[temporary["id"]]["archive_recommended"] is False
    assert protected[temporary["id"]]["category_protected"] is True


def test_canonical_merge_preserves_unique_claims_and_source_provenance(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)
    node = None
    for idx in range(16):
        _, node = engine.upsert_canonical_node(
            topic_key="shared-durable-technical-topic",
            category="ai_ml",
            title="Shared durable technical topic",
            summary="A stable summary with independent source evidence.",
            key_facts=[{"date": "2026-11-29", "fact": f"Distinct verified measurement {idx}"}],
            source={
                "url": f"https://source-{idx}.example.test/report",
                "domain": f"source-{idx}.example.test",
                "trust_score": 0.8,
            },
        )

    assert node is not None
    assert len(node["sources"]) == 16
    assert len(node["key_facts"]) == 16


def test_crawl_persists_every_acquired_article_and_processes_a_bounded_queue(
    tmp_path: Path, monkeypatch
) -> None:
    engine = IntelEngine(tmp_path)
    articles = []
    terms = [
        "amber birch cobalt",
        "cedar dune ember",
        "frost garnet harbor",
        "indigo juniper kelp",
        "linen maple nectar",
        "ochre pebble quartz",
        "river saffron thistle",
        "umber velvet willow",
        "xenon yarrow zephyr",
        "acorn basil clover",
    ]
    for idx in range(30):
        left = terms[idx % len(terms)]
        right = terms[(idx + 3) % len(terms)]
        articles.append(
            {
                "url": f"https://example.test/item-{idx}",
                "title": f"{left} {idx}",
                "summary": f"{right} findings quantify {idx * 13} distinct units in this source record.",
                "published_at": "2026-11-29",
                "category": "silicon" if idx % 2 else "ai_ml",
                "trust_score": 0.9,
            }
        )

    assert engine.acquire_articles("feed-test", articles) == 30
    monkeypatch.setattr(intel_module, "DEFAULT_FEEDS", [])
    monkeypatch.setattr(intel_module, "resolve_provider_config", lambda: {"configured": False})
    monkeypatch.setattr(intel_module, "check_resource_guard", lambda: {
        "level": "nominal", "allow_crawl": True, "allow_llm_heavy": True, "reasons": []
    })
    monkeypatch.setattr(engine, "create_snapshot", lambda: None)
    monkeypatch.setattr(engine, "refresh_hardware_targets", lambda: [])
    monkeypatch.setattr(engine, "get_daily_digest", lambda force=False: {})
    monkeypatch.setattr(engine, "_evaluate_watchlists", lambda *args: [])

    first = asyncio.run(engine.run_autonomous_cycle())
    second = asyncio.run(engine.run_autonomous_cycle())

    assert first["processed"] == 24
    assert first["pending_remaining"] == 6
    assert second["processed"] == 6
    assert second["pending_remaining"] == 0
    stats = engine.get_knowledge_statistics()
    assert stats["articles"]["processing_status"]["processed"] == 30
    assert stats["articles"]["pending"] == 0
    linked = engine.browse_articles(limit=50)["items"]
    assert len(linked) == 30
    assert all(item["canonical_node_ids"] for item in linked)


def test_vector_sync_does_not_prune_after_authoritative_scan_failure(tmp_path: Path, monkeypatch) -> None:
    from vector_engine import VectorRecallEngine

    vector = VectorRecallEngine(tmp_path)
    vector.ensure_sync_schema()
    vector.is_qdrant_healthy = lambda **_kwargs: True  # type: ignore[method-assign]
    vector.upsert_document = lambda **_kwargs: False  # type: ignore[method-assign]
    deleted: list[str] = []
    vector.delete_document = lambda key: deleted.append(key)  # type: ignore[method-assign]
    with vector._lock:
        conn = vector._connect_sync()
        try:
            conn.execute(
                "INSERT INTO vector_sync_state (doc_key, kind, content_hash, chunk_count, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("intel_node:old", "intel_node", "hash", 1, "2026-11-29"),
            )
            conn.commit()
        finally:
            conn.close()

    db_path = tmp_path / "memory" / "intel_brain.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.touch()

    class BrokenIntel:
        def browse_nodes(self, **_kwargs):
            raise RuntimeError("temporary database read failure")

    broken_intel = BrokenIntel()
    broken_intel.db_path = db_path

    result = vector.sync_all(intel_engine=broken_intel)

    assert result["ok"] is True
    assert result["pruned"] == 0
    assert "intel_node" in result["incomplete_sources"]
    assert deleted == []
    vector.close()


def test_vector_sync_pages_large_note_sources_without_materializing_the_collection(
    tmp_path: Path,
) -> None:
    from vector_engine import VectorRecallEngine

    vector = VectorRecallEngine(tmp_path)
    vector.is_qdrant_healthy = lambda **_kwargs: True  # type: ignore[method-assign]
    indexed: list[str] = []
    vector.upsert_document = lambda **kwargs: indexed.append(kwargs["doc_key"]) or True  # type: ignore[method-assign]

    class PagedNotes:
        db_path = tmp_path / "memory" / "second_brain.db"

        def __init__(self) -> None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self.db_path.touch()
            self.page_sizes: list[int] = []

        def list_notes(self, **_kwargs):
            raise AssertionError("full collection materialization should not be used")

        def list_notes_page(self, *, after_id: int, limit: int):
            ids = list(range(after_id + 1, min(after_id + 1 + limit, 257)))
            items = [
                {
                    "id": note_id,
                    "note_key": f"note-{note_id}",
                    "title": f"Note {note_id}",
                    "content": f"Content for note {note_id}",
                    "folder_label": "test",
                    "source_type": "test",
                    "tags": [],
                }
                for note_id in ids
            ]
            self.page_sizes.append(len(items))
            has_more = bool(ids) and ids[-1] < 256
            return {
                "items": items,
                "limit": limit,
                "has_more": has_more,
                "next_cursor": ids[-1] if has_more else None,
            }

    notes = PagedNotes()
    result = vector.sync_all(second_brain=notes)

    assert result["scanned"] == 256
    assert len(indexed) == 256
    assert len(notes.page_sizes) == 3
    assert max(notes.page_sizes) <= 100
    assert result["incomplete_sources"] == []
    vector.close()


def test_second_brain_and_personal_memory_index_pages_are_bounded_and_ordered(tmp_path: Path) -> None:
    from brain_notes import SecondBrainStore
    from learning_engine import SelfLearningEngine

    notes = SecondBrainStore(tmp_path)
    for idx in range(3):
        notes.upsert_note(
            note_key=f"page-note-{idx}",
            source_type="test",
            title=f"Page note {idx}",
            folder_label="test",
            file_path="",
            content=f"Page note body {idx}. " + ("Context " * 1200),
        )
    first = notes.list_notes_page(limit=2)
    second = notes.list_notes_page(after_id=first["next_cursor"], limit=2)
    assert [item["id"] for item in first["items"]] == sorted(item["id"] for item in first["items"])
    assert first["has_more"] is True
    assert len(first["items"][0]["content"]) == 4000
    assert len(second["items"]) == 1

    learner = SelfLearningEngine(tmp_path)
    conn = learner._connect()
    try:
        for idx in range(3):
            conn.execute(
                """
                INSERT INTO personal_facts (dedup_key, category, fact, evidence, confidence, status, created_at, updated_at)
                VALUES (?, 'project', ?, '', 0.8, 'active', '2026-11-29', '2026-11-29')
                """,
                (f"paged-fact-{idx}", f"Paged fact {idx}"),
            )
            conn.execute(
                """
                INSERT INTO reflexion_lessons (dedup_key, trigger_keywords, symptom, root_cause, preventive_rule, created_at)
                VALUES (?, 'test', 'symptom', 'cause', ?, '2026-11-29')
                """,
                (f"paged-reflexion-{idx}", f"Preventive rule {idx}"),
            )
        conn.commit()
    finally:
        conn.close()

    facts_page = learner.list_personal_facts_page(limit=2)
    reflexion_page = learner.list_reflexions_page(limit=2)
    assert len(facts_page["items"]) == 2 and facts_page["has_more"] is True
    assert len(learner.list_personal_facts_page(after_id=facts_page["next_cursor"], limit=2)["items"]) == 1
    assert len(reflexion_page["items"]) == 2 and reflexion_page["has_more"] is True
    assert len(learner.list_reflexions_page(after_id=reflexion_page["next_cursor"], limit=2)["items"]) == 1


def test_intel_api_bounds_browsing_and_authenticates_lifecycle_actions(tmp_path: Path) -> None:
    import httpx
    from friday_api import create_app

    engine = IntelEngine(tmp_path)
    node = _add_node(engine, "api-archive-review")
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="test-token")

    async def exercise() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            stats = await client.get("/api/intel/statistics")
            assert stats.status_code == 200
            assert stats.json()["canonical"]["total"] == 1
            assert (await client.get("/api/intel/nodes", params={"limit": 101})).status_code == 422
            assert (await client.get("/api/intel/articles", params={"include_content": "true"})).status_code == 401
            assert (await client.get("/api/intel/retention-candidates")).status_code == 401
            assert (await client.post(f"/api/intel/nodes/{node['id']}/archive")).status_code == 401

            headers = {"Authorization": "Bearer test-token"}
            article_response = await client.get("/api/intel/articles", headers=headers, params={"limit": 1})
            assert article_response.status_code == 200
            archive_via_status = await client.post(
                f"/api/intel/nodes/{node['id']}/status",
                headers=headers,
                json={"status": "archived"},
            )
            assert archive_via_status.status_code == 200
            assert archive_via_status.json()["node"]["archived_from_status"] == node["status"]
            restore_via_status = await client.post(
                f"/api/intel/nodes/{node['id']}/restore", headers=headers
            )
            assert restore_via_status.status_code == 200
            assert restore_via_status.json()["node"]["status"] == node["status"]
            archived = await client.post(f"/api/intel/nodes/{node['id']}/archive", headers=headers)
            assert archived.status_code == 200
            assert archived.json()["permanent_deletion"] is False
            restored = await client.post(f"/api/intel/nodes/{node['id']}/restore", headers=headers)
            assert restored.status_code == 200
            assert restored.json()["reindex_required"] is True
            maintenance = await client.post("/api/intel/maintain", headers=headers)
            assert maintenance.status_code == 200
            assert maintenance.json()["dry_run"] is True

    asyncio.run(exercise())


def test_friday_inventory_tools_are_read_only_and_never_rollback_or_forget(tmp_path: Path) -> None:
    from friday_chat import _select_tools_for_message
    from friday_tools import FRIDAY_TOOL_SCHEMAS, MUTATING_TOOLS, execute_friday_tool
    from snapshot_store import SnapshotStore

    names = {schema["function"]["name"] for schema in FRIDAY_TOOL_SCHEMAS}
    assert {"get_intel_statistics", "list_intel_nodes", "get_intel_coverage", "review_retention_candidates"} <= names
    assert "rollback_learning_batch" not in names
    assert "rollback_learning_batch" not in MUTATING_TOOLS
    memory_schema = next(schema for schema in FRIDAY_TOOL_SCHEMAS if schema["function"]["name"] == "manage_friday_memory")
    assert "forget" not in memory_schema["function"]["parameters"]["properties"]["action"]["enum"]

    selected = {
        schema["function"]["name"]
        for schema in _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "How many acquired feed items are processed?", False)
    }
    assert "get_intel_statistics" in selected
    assert "list_acquired_articles" in selected

    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)
    denied = asyncio.run(execute_friday_tool("rollback_learning_batch", {}, store))
    assert "authenticated API action" in denied
    denied_forget = asyncio.run(execute_friday_tool("manage_friday_memory", {"action": "forget", "query": "old rule"}, store))
    assert "authenticated API action" in denied_forget
