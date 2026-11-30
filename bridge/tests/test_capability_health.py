"""Regression tests for operational failure classification, freshness metadata, and
stored-answer sanitization (the "nu" self-addressal contamination)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from friday_tools import _classify_tool_failure
from learning_engine import sanitize_stored_answer


def test_sanitize_stored_answer_rewrites_stale_nickname_address() -> None:
    assert sanitize_stored_answer("Gw harus jujur nu: nggak bisa konfirmasi") == (
        "Gw harus jujur Bleu: nggak bisa konfirmasi"
    )
    assert sanitize_stored_answer("Udah gw coba, hasilnya jujur ya nu: detail harga") == (
        "Udah gw coba, hasilnya jujur ya Bleu: detail harga"
    )


def test_sanitize_stored_answer_leaves_unrelated_text_intact() -> None:
    for text in (
        "SumoPod menyediakan VPS murah di Jakarta.",
        "menu kamu enak",
        "nu adalah kata dalam bahasa Vietnam",
        "Snus bukan sekadar nama",
    ):
        assert sanitize_stored_answer(text) == text


def test_classify_tool_failure_marks_timeouts_retryable() -> None:
    classified = _classify_tool_failure("web_search", TimeoutError("provider timed out"))
    assert classified["ok"] is False
    assert classified["error_class"] == "temporary"
    assert classified["retryable"] is True
    assert "Retry once" in classified["recovery"]


def test_classify_tool_failure_marks_missing_configuration_permanent() -> None:
    classified = _classify_tool_failure("deliver_artifact", RuntimeError("Telegram not configured"))
    assert classified["error_class"] == "missing_configuration"
    assert classified["retryable"] is False
    assert "Do not retry" in classified["recovery"]


def test_classify_tool_failure_marks_authorization_permanent() -> None:
    classified = _classify_tool_failure("create_artifact", RuntimeError("403 forbidden"))
    assert classified["error_class"] == "unauthorized"
    assert classified["retryable"] is False


def _campus_cache(workspace: Path) -> None:
    (workspace / "campus_cache.json").write_text(
        json.dumps(
            {
                "courses": [
                    {"day": "Monday", "time": "08:00", "subject": "Sistem Informasi", "code": "SI101"}
                ],
                "last_synced": "2026-11-30 16:18:53 WIB",
                "user": {},
                "new_items": [],
            }
        ),
        encoding="utf-8",
    )


def test_persisted_web_learning_carries_provenance(tmp_path: Path) -> None:
    """A research answer must never re-enter memory looking like confirmed fact.

    Without this marker a prior assistant synthesis is indistinguishable from the
    user's own statements or from observed tool output, which is how an earlier
    wrong answer becomes its own corroboration.
    """
    from brain_notes import SecondBrainStore
    from learning_engine import SelfLearningEngine

    workspace = tmp_path / "ws"
    workspace.mkdir()
    engine = SelfLearningEngine(workspace, auto_init=True)
    brain = SecondBrainStore(workspace, auto_init=True)

    record = engine.persist_live_web_learning(
        query="sumopod pricing plans",
        answer="SumoPod offers several VPS tiers priced per month in IDR.",
        tool_outputs=[{"results": [{"title": "SumoPod", "url": "https://sumopod.com"}]}],
        second_brain=brain,
    )

    assert record is not None
    assert record["provenance"] == "assistant_synthesis"
    assert record["authority"] == "unverified_summary"

    notes = brain.list_notes(limit=10) if hasattr(brain, "list_notes") else []
    stored = [n for n in notes if str(n.get("note_key", "")).startswith("weblearn:")]
    assert stored, "expected the web learning note to be stored"
    content = stored[0].get("content", "")
    assert "provenance: assistant_synthesis" in content
    assert "do not treat as confirmed fact" in content


def test_campus_schedule_reports_freshness_metadata(tmp_path: Path, monkeypatch) -> None:
    from friday_tools import execute_friday_tool
    from snapshot_store import SnapshotStore

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _campus_cache(workspace)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "freshness")
    store = SnapshotStore(workspace_dir=workspace, live_mode=False)

    raw = asyncio.run(execute_friday_tool("get_campus_schedule", {"date_query": "today"}, store))
    payload = json.loads(raw)

    freshness = payload["freshness"]
    assert freshness["last_successful_sync"] == "2026-11-30 16:18:53 WIB"
    assert freshness["status"] in {"fresh", "stale"}
    assert freshness["timezone"] == "Asia/Jakarta"
    assert freshness["source"] == "kulon"
    # A cached read must not claim a sync happened.
    assert freshness["sync_attempted"] is False
    assert freshness["sync_error"] is None


def test_campus_schedule_never_reports_sync_when_refresh_fails(tmp_path: Path, monkeypatch) -> None:
    from friday_tools import execute_friday_tool
    from snapshot_store import SnapshotStore

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _campus_cache(workspace)
    # Age the cache past the auto-refresh threshold.
    import os
    old = 1_700_000_000
    os.utime(workspace / "campus_cache.json", (old, old))

    store = SnapshotStore(workspace_dir=workspace, live_mode=False)

    async def failing_cli(*_args, **_kwargs):
        return 1, "", "kulon: network unreachable"

    monkeypatch.setattr("friday_tools._exec_allowlisted_cli", failing_cli)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr("friday_tools._is_test_or_disabled", lambda: False)

    raw = asyncio.run(execute_friday_tool("get_campus_schedule", {"date_query": "today"}, store))
    freshness = json.loads(raw)["freshness"]

    assert freshness["sync_attempted"] is True
    assert freshness["sync_succeeded"] is False
    assert "network unreachable" in (freshness["sync_error"] or "")
    # The previous successful sync timestamp must survive a failed attempt.
    assert freshness["last_successful_sync"] == "2026-11-30 16:18:53 WIB"
