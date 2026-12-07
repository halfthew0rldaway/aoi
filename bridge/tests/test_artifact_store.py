from __future__ import annotations

import hashlib
import stat
from pathlib import Path

import pytest

from artifacts.store import ArtifactQuotaExceeded, ArtifactStore


def _source(tmp_path: Path, name: str, data: bytes) -> Path:
    source = tmp_path / name
    source.write_bytes(data)
    return source


def _store(tmp_path: Path, *, quota_bytes: int | None = None) -> ArtifactStore:
    return ArtifactStore(
        root=tmp_path / "private-artifacts",
        db_path=tmp_path / "catalogue.sqlite3",
        quota_bytes=quota_bytes,
    )


def test_save_file_records_hash_metadata_and_private_file_mode(tmp_path: Path) -> None:
    payload = b"Friday artifact bytes\n"
    store = _store(tmp_path)

    record = store.save_file(
        _source(tmp_path, "source.pdf", payload),
        filename="weekly-report.pdf",
        mime_type="application/pdf",
        format="pdf",
        conversation_id="conversation-1",
        turn_id="turn-1",
    )

    saved = store.resolve_path(record.id)
    assert saved is not None
    assert saved.read_bytes() == payload
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert record.sha256 == hashlib.sha256(payload).hexdigest()
    assert record.size_bytes == len(payload)
    assert record.filename == "weekly-report.pdf"
    assert record.conversation_id == "conversation-1"
    assert record.turn_id == "turn-1"
    assert store.get(record.id) == record


def test_identical_bytes_share_storage_without_collapsing_file_records(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.save_file(
        _source(tmp_path, "first.txt", b"same bytes"),
        filename="first.txt",
        mime_type="text/plain",
        format="txt",
        conversation_id="conversation-1",
        turn_id="turn-1",
    )
    second = store.save_file(
        _source(tmp_path, "second.txt", b"same bytes"),
        filename="second.txt",
        mime_type="text/plain",
        format="txt",
        conversation_id="conversation-1",
        turn_id="turn-2",
    )

    assert first.id != second.id
    assert first.filename == "first.txt"
    assert second.filename == "second.txt"
    assert store.resolve_path(first.id) == store.resolve_path(second.id)
    assert len(list((tmp_path / "private-artifacts").rglob("*.blob"))) == 1


def test_parent_version_keeps_both_records_in_turn_catalogue(tmp_path: Path) -> None:
    store = _store(tmp_path)
    original = store.save_file(
        _source(tmp_path, "original.txt", b"original"),
        filename="draft.txt",
        mime_type="text/plain",
        format="txt",
        conversation_id="conversation-1",
        turn_id="turn-1",
    )
    revision = store.save_file(
        _source(tmp_path, "revision.txt", b"revised"),
        filename="draft.txt",
        mime_type="text/plain",
        format="txt",
        conversation_id="conversation-1",
        turn_id="turn-2",
        parent_id=original.id,
    )

    assert store.get(revision.id).parent_id == original.id
    assert store.get(original.id).parent_id is None
    assert store.list_turn("turn-2") == [revision]
    assert store.resolve_path(original.id).read_bytes() == b"original"
    assert store.resolve_path(revision.id).read_bytes() == b"revised"


def test_catalogue_search_is_bounded_and_returns_revision_lineage(tmp_path: Path) -> None:
    store = _store(tmp_path)
    original = store.save_file(
        _source(tmp_path, "original.txt", b"original"),
        filename="Weekly Raft Notes.txt",
        mime_type="text/plain",
        format="txt",
        conversation_id="conversation-raft",
        turn_id="turn-1",
    )
    revision = store.save_file(
        _source(tmp_path, "revision.txt", b"revised"),
        filename="Weekly Raft Notes.txt",
        mime_type="text/plain",
        format="txt",
        conversation_id="conversation-raft",
        turn_id="turn-2",
        parent_id=original.id,
    )
    unrelated = store.save_file(
        _source(tmp_path, "other.csv", b"x,y\n1,2"),
        filename="Budget.csv",
        mime_type="text/csv",
        format="csv",
        conversation_id="conversation-budget",
        turn_id="turn-3",
    )

    page, total = store.search(query="raft", limit=1, offset=0)
    assert total == 2
    assert len(page) == 1
    assert page[0].filename == "Weekly Raft Notes.txt"
    assert store.search(file_format="csv")[0] == [unrelated]
    assert store.search(conversation_id="conversation-budget")[0] == [unrelated]
    assert [record.id for record in store.list_versions(revision.id)] == [original.id, revision.id]
    assert store.list_versions("invalid") == []


def test_unknown_or_traversal_shaped_ids_do_not_resolve(tmp_path: Path) -> None:
    store = _store(tmp_path)

    assert store.get("missing") is None
    assert store.resolve_path("missing") is None
    assert store.resolve_path("../../etc/passwd") is None


def test_traversal_filename_is_reduced_to_a_display_name(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record = store.save_file(
        _source(tmp_path, "source.txt", b"safe"),
        filename="../../private/notes.txt",
        mime_type="text/plain",
        format="txt",
        conversation_id="conversation-1",
        turn_id="turn-1",
    )

    assert record.filename == "notes.txt"
    saved = store.resolve_path(record.id)
    assert saved is not None
    assert saved.read_bytes() == b"safe"
    assert saved.parent.parent.parent == (tmp_path / "private-artifacts")


def test_storage_quota_refusal_preserves_existing_artifact_and_source(tmp_path: Path) -> None:
    store = _store(tmp_path, quota_bytes=8)
    first = store.save_file(
        _source(tmp_path, "first.txt", b"123456"),
        filename="first.txt",
        mime_type="text/plain",
        format="txt",
        conversation_id="conversation-1",
        turn_id="turn-1",
    )
    second_source = _source(tmp_path, "second.txt", b"abcdef")

    with pytest.raises(ArtifactQuotaExceeded):
        store.save_file(
            second_source,
            filename="second.txt",
            mime_type="text/plain",
            format="txt",
            conversation_id="conversation-1",
            turn_id="turn-2",
        )

    assert store.resolve_path(first.id).read_bytes() == b"123456"
    assert second_source.read_bytes() == b"abcdef"
    assert store.list_turn("turn-2") == []
    assert len(list((tmp_path / "private-artifacts").rglob("*.blob"))) == 1
