from __future__ import annotations

from pathlib import Path
import sys

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from brain_notes import SecondBrainStore


def test_graph_note_pages_return_exact_totals_without_body_content(tmp_path: Path) -> None:
    notes = SecondBrainStore(tmp_path)
    for index in range(5):
        notes.upsert_note(
            note_key=f"graph-page:{index}",
            source_type="text",
            title=f"Graph note {index}",
            folder_label="testing",
            file_path="",
            content=f"graph body content {index}",
        )

    first = notes.list_notes_page(limit=2, include_content=False)
    second = notes.list_notes_page(
        after_id=first["next_cursor"], limit=2, include_content=False
    )
    matching = notes.list_notes_page(
        limit=2, query="graph body", include_content=False
    )

    assert first["total"] == 5
    assert first["has_more"] is True
    assert len(first["items"]) == 2
    assert first["items"][0]["content"] == ""
    assert len(second["items"]) == 2
    assert second["items"][0]["id"] > first["items"][-1]["id"]
    assert matching["total"] == 5
    assert notes.get_note(first["items"][0]["id"])["content"].startswith("graph body content")
