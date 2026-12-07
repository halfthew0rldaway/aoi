from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from snapshot_store import SnapshotStore


def test_memory_graph_pages_rules_and_edges_with_exact_totals(tmp_path: Path) -> None:
    memory_dir = tmp_path / "memory"
    memory_dir.mkdir()
    conn = sqlite3.connect(memory_dir / "hermes_memory.db")
    try:
        conn.executescript(
            """
            CREATE TABLE rules (
                id INTEGER PRIMARY KEY,
                timestamp TEXT,
                category TEXT,
                lesson TEXT
            );
            CREATE VIRTUAL TABLE rules_fts USING fts5(category, lesson);
            CREATE TABLE causal_edges (
                id INTEGER PRIMARY KEY,
                cause TEXT NOT NULL,
                relation TEXT NOT NULL,
                effect TEXT NOT NULL,
                confidence REAL DEFAULT 0.8,
                evidence_count INTEGER DEFAULT 1,
                updated_at TEXT
            );
            """
        )
        for rule_id in range(1, 6):
            category = "graph" if rule_id % 2 == 0 else "other"
            lesson = f"Graph search target {rule_id}" if category == "graph" else f"Rule {rule_id}"
            conn.execute(
                "INSERT INTO rules VALUES (?, ?, ?, ?)",
                (rule_id, "2026-01-01T00:00:00Z", category, lesson),
            )
            conn.execute(
                "INSERT INTO rules_fts (rowid, category, lesson) VALUES (?, ?, ?)",
                (rule_id, category, lesson),
            )
            conn.execute(
                "INSERT INTO causal_edges VALUES (?, ?, ?, ?, ?, ?, ?)",
                (rule_id, f"cause-{rule_id}", "leads to", f"effect-{rule_id}", 0.8, 1, "2026-01-01"),
            )
        conn.commit()
    finally:
        conn.close()

    store = SnapshotStore(tmp_path, live_mode=True)
    first = store.get_memory_graph_page(limit=2)
    second = store.get_memory_graph_page(
        limit=2,
        rules_after_id=first["rules_page"]["next_cursor"],
        edges_after_id=first["edges_page"]["next_cursor"],
    )
    matching = store.get_memory_graph_page(q="graph", limit=1)

    assert [rule["id"] for rule in first["rules"]] == [1, 2]
    assert [edge["id"] for edge in first["edges"]] == [1, 2]
    assert first["rules_page"] == {
        "total": 5,
        "limit": 2,
        "has_more": True,
        "next_cursor": 2,
    }
    assert first["edges_page"]["total"] == 5
    assert [rule["id"] for rule in second["rules"]] == [3, 4]
    assert [edge["id"] for edge in second["edges"]] == [3, 4]
    assert matching["rules_page"]["total"] == 2
    assert [rule["id"] for rule in matching["rules"]] == [2]
    assert matching["matched_rule_ids"] == [2]
