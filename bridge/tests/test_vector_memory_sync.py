from __future__ import annotations

from pathlib import Path

from vector_engine import VectorRecallEngine


class _Response:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        self.text = ""


class _Client:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code

    def put(self, *_args, **_kwargs) -> _Response:
        return _Response(self.status_code)


def test_failed_memory_upsert_stays_pending_until_sync_succeeds(tmp_path: Path, monkeypatch) -> None:
    vector = VectorRecallEngine(tmp_path, auto_init=False)
    vector._collection_ready = True
    vector._client = _Client(503)  # type: ignore[assignment]
    monkeypatch.setattr(vector, "embed_texts", lambda chunks, **_kwargs: [[0.1, 0.2] for _ in chunks])
    monkeypatch.setattr(vector, "_delete_qdrant_points_for_doc", lambda _key: True)

    changed = vector.upsert_document(
        doc_key="personal_fact:12",
        kind="personal_fact",
        title="Personal (context)",
        text="My current GPU is RTX 2060",
        meta={"id": 12, "status": "active"},
    )
    assert changed is False
    assert vector._document_index_pending("personal_fact:12") is True
    assert vector._pending_vector_operation_counts() == {"pending_upserts": 1, "pending_deletions": 0}

    vector._client.status_code = 200  # type: ignore[attr-defined]
    assert vector.upsert_document(
        doc_key="personal_fact:12",
        kind="personal_fact",
        title="Personal (context)",
        text="My current GPU is RTX 2060",
        meta={"id": 12, "status": "active"},
    ) is True
    assert vector._document_index_pending("personal_fact:12") is False
    assert vector._pending_vector_operation_counts() == {"pending_upserts": 0, "pending_deletions": 0}
    vector.close()


def test_failed_vector_delete_keeps_a_reconciliation_tombstone(tmp_path: Path, monkeypatch) -> None:
    vector = VectorRecallEngine(tmp_path, auto_init=False)
    vector.ensure_sync_schema()
    with vector._lock:
        conn = vector._connect_sync()
        try:
            conn.execute(
                "INSERT INTO vector_sync_state(doc_key, kind, content_hash, chunk_count, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("personal_fact:5", "personal_fact", "old-hash", 1, "2026-12-07"),
            )
            conn.commit()
        finally:
            conn.close()
    monkeypatch.setattr(vector, "_delete_qdrant_points_for_doc", lambda _key: False)

    assert vector.delete_document("personal_fact:5") is False
    assert vector._pending_vector_operation_counts() == {"pending_upserts": 0, "pending_deletions": 1}
    with vector._lock:
        conn = vector._connect_sync()
        try:
            row = conn.execute("SELECT content_hash FROM vector_sync_state WHERE doc_key='personal_fact:5'").fetchone()
            assert row["content_hash"] == "__pending_delete__"
        finally:
            conn.close()
    vector.close()
