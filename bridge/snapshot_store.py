from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from compute_mesh import ComputeMeshStore


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _default_protocol() -> dict[str, Any]:
    return {
        "mode": "normal",
        "title": "Normal Operations",
        "mood": "steady",
        "started_at": None,
        "expires_at": None,
        "suppress_routine": False,
        "suppress_gaming": False,
        "suppress_non_urgent_campus": False,
    }


def _build_protocol(mode: str, hours: float | None = None) -> dict[str, Any]:
    titles = {
        "normal": ("Normal Operations", "steady", False, False, False),
        "workshop": ("Workshop Deep Focus", "locked_in", True, True, False),
        "afterhours": ("Afterhours Wind-Down", "reflective", False, False, True),
        "barndoor": ("Barndoor Lockdown", "guarded", True, True, True),
        "ghost": ("Ghost Protocol", "silent", True, True, True),
    }
    title, mood, sup_routine, sup_gaming, sup_campus = titles[mode]
    now = datetime.now(timezone.utc).replace(microsecond=0)
    expires_at = (
        (now + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")
        if hours is not None and hours > 0
        else None
    )
    return {
        "mode": mode,
        "title": title,
        "mood": mood,
        "started_at": now.isoformat().replace("+00:00", "Z"),
        "expires_at": expires_at,
        "suppress_routine": sup_routine,
        "suppress_gaming": sup_gaming,
        "suppress_non_urgent_campus": sup_campus,
    }


def _parse_skill_frontmatter(text: str, fallback_slug: str) -> dict[str, str]:
    name = fallback_slug
    description = ""
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            fm = parts[1]
            for raw_line in fm.splitlines():
                line = raw_line.strip()
                if not line or ":" not in line:
                    continue
                key, val = line.split(":", 1)
                key = key.strip().lower()
                val = val.strip().strip('"').strip("'")
                if key == "name" and val:
                    name = val
                elif key == "description" and val:
                    description = val
    return {"slug": fallback_slug, "name": name, "description": description}


def _parse_dreams_markdown(text: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current_title = "Dreams"
    current_items: list[str] = []
    current_lines: list[str] = []

    def _flush() -> None:
        if current_items or current_lines:
            entries.append(
                {
                    "title": current_title,
                    "items": list(current_items),
                    "content": "\n".join(current_lines).strip(),
                }
            )

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            _flush()
            current_title = line.lstrip("#").strip() or "Dreams"
            current_items = []
            current_lines = []
        elif line.startswith("- ") or line.startswith("* "):
            item = line[2:].strip()
            current_items.append(item)
            current_lines.append(item)
        else:
            current_lines.append(line)

    _flush()
    return entries


class SnapshotStore:
    """Read-only workspace reader with an ephemeral in-memory overlay for snapshot mode."""

    def __init__(self, workspace_dir: Path | str, live_mode: bool = False,
                 campus_mesh: ComputeMeshStore | None = None) -> None:
        self.campus_mesh = campus_mesh
        self.workspace_dir = Path(workspace_dir)
        self.live_mode = live_mode

        # Ephemeral overlay state (only used when live_mode=False)
        self.forgotten_queries: list[str] = []
        self.added_edges: dict[tuple[str, str], dict[str, Any]] = {}
        self.protocol_override: dict[str, Any] | None = None
        self.ephemeral_tasks: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _sanitize_fts_query(q: str) -> str:
        tokens = re.findall(r"[A-Za-z0-9_]+", q)
        if not tokens:
            return ""
        return " ".join(f'"{tok}"' for tok in tokens)

    def _resolve_existing(self, candidates: list[str]) -> Path | None:
        for rel in candidates:
            path = self.workspace_dir / rel
            if path.is_file():
                return path
        return None

    def _read_json(self, candidates: list[str]) -> Any:
        path = self._resolve_existing(candidates)
        if path is None:
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _open_ro_db(self) -> sqlite3.Connection | None:
        db_path = self._resolve_existing(["memory/hermes_memory.db", "hermes_memory.db"])
        if db_path is None:
            return None
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def check_db_ok(self) -> bool:
        try:
            conn = self._open_ro_db()
            if conn is None:
                return False
            try:
                conn.execute("SELECT 1").fetchone()
                return True
            finally:
                conn.close()
        except sqlite3.Error:
            return False

    def get_mood(self) -> dict[str, Any] | None:
        data = self._read_json(["brain/friday_mood.json", "friday_mood.json"])
        return data if isinstance(data, dict) else None

    def get_protocol(self) -> dict[str, Any]:
        if not self.live_mode and self.protocol_override is not None:
            return dict(self.protocol_override)
        data = self._read_json(["friday_protocol.json", "brain/friday_protocol.json"])
        if isinstance(data, dict) and data.get("mode"):
            return data
        return _default_protocol()

    def set_protocol_overlay(self, mode: str, hours: float | None = None) -> dict[str, Any]:
        proto = _build_protocol(mode, hours=hours)
        self.protocol_override = proto
        return dict(proto)

    def get_profile(self) -> dict[str, Any] | None:
        data = self._read_json(["config/profile.json", "profile.json"])
        return data if isinstance(data, dict) else None

    def get_campus(self) -> dict[str, Any] | None:
        data = self._read_json(["campus_cache.json", "cache/campus_cache.json", "brain/campus_cache.json"])
        legacy = data if isinstance(data, dict) else None
        worker = self.campus_mesh.get_campus_snapshot() if self.campus_mesh else None
        if worker and self.campus_sync_timestamp(worker) >= self.campus_sync_timestamp(legacy):
            return worker
        return legacy

    @staticmethod
    def campus_sync_timestamp(data: dict[str, Any] | None) -> float:
        stamp = str((data or {}).get("last_synced") or "")
        try:
            if stamp.endswith(" WIB"):
                return datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S WIB").replace(
                    tzinfo=timezone(timedelta(hours=7))
                ).timestamp()
            parsed = datetime.fromisoformat(stamp)
            return parsed.timestamp() if parsed.tzinfo else 0
        except ValueError:
            return 0

    def get_gaming(self) -> dict[str, Any] | None:
        data = self._read_json(["gaming_cache.json", "cache/gaming_cache.json", "brain/gaming_cache.json"])
        return data if isinstance(data, dict) else None

    def get_github(self) -> dict[str, Any] | None:
        data = self._read_json(
            ["github_trending_cache.json", "cache/github_trending_cache.json", "brain/github_trending_cache.json"]
        )
        return data if isinstance(data, dict) else None

    def get_journey(self) -> list[dict[str, Any]]:
        path = self._resolve_existing(["memory/learning-journey.jsonl", "learning-journey.jsonl"])
        if path is None:
            return []
        entries: list[dict[str, Any]] = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        entries.append(obj)
                except json.JSONDecodeError:
                    continue
        except OSError:
            return []
        return entries

    def get_skills(self) -> list[dict[str, str]]:
        skills_dir = self.workspace_dir / "skills"
        if not skills_dir.is_dir():
            return []
        skills: list[dict[str, str]] = []
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            try:
                content = skill_md.read_text(encoding="utf-8")
            except OSError:
                continue
            skills.append(_parse_skill_frontmatter(content, skill_md.parent.name))
        return skills

    def get_dreams(self) -> list[dict[str, Any]]:
        path = self._resolve_existing(["brain/DREAMS.md", "DREAMS.md"])
        if path is None:
            return []
        try:
            return _parse_dreams_markdown(path.read_text(encoding="utf-8"))
        except OSError:
            return []

    def _load_db_rules_and_edges(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        conn = self._open_ro_db()
        if conn is None:
            return [], []
        try:
            rules = [
                dict(row)
                for row in conn.execute(
                    "SELECT id, timestamp, category, lesson FROM rules ORDER BY id ASC"
                ).fetchall()
            ]
            edges = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT id, cause, relation, effect, confidence, evidence_count, updated_at
                    FROM causal_edges
                    ORDER BY id ASC
                    """
                ).fetchall()
            ]
            return rules, edges
        except sqlite3.Error:
            return [], []
        finally:
            conn.close()

    def _is_forgotten(self, rule: dict[str, Any]) -> bool:
        if self.live_mode or not self.forgotten_queries:
            return False
        cat = (rule.get("category") or "").lower()
        lesson = (rule.get("lesson") or "").lower()
        return any(q in cat or q in lesson for q in self.forgotten_queries)

    def _merged_rules_and_edges(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        db_rules, db_edges = self._load_db_rules_and_edges()
        visible_rules = [r for r in db_rules if not self._is_forgotten(r)]

        if self.live_mode or not self.added_edges:
            return visible_rules, db_edges

        merged_map: dict[tuple[str, str], dict[str, Any]] = {}
        ordered_keys: list[tuple[str, str]] = []
        for edge in db_edges:
            key = (str(edge["cause"]), str(edge["effect"]))
            merged_map[key] = dict(edge)
            ordered_keys.append(key)

        for key, overlay_edge in self.added_edges.items():
            if key not in merged_map:
                ordered_keys.append(key)
            merged_map[key] = dict(overlay_edge)

        return visible_rules, [merged_map[k] for k in ordered_keys]

    def get_memory_graph(self, q: str = "") -> dict[str, Any]:
        rules, edges = self._merged_rules_and_edges()
        visible_ids = {int(r["id"]) for r in rules}
        matched_rule_ids: list[int] = []

        query_text = q.strip()
        if query_text:
            sanitized = self._sanitize_fts_query(query_text)
            if sanitized:
                conn = self._open_ro_db()
                if conn is not None:
                    try:
                        rows = conn.execute(
                            "SELECT rowid FROM rules_fts WHERE rules_fts MATCH ?",
                            (sanitized,),
                        ).fetchall()
                        matched_rule_ids = [
                            int(row[0]) for row in rows if int(row[0]) in visible_ids
                        ]
                    except sqlite3.Error:
                        tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_]+", query_text)]
                        matched_rule_ids = [
                            int(r["id"])
                            for r in rules
                            if all(
                                tok in f"{r.get('category', '')} {r.get('lesson', '')}".lower()
                                for tok in tokens
                            )
                        ]
                    finally:
                        conn.close()

        return {
            "rules": rules,
            "edges": edges,
            "skills": self.get_skills(),
            "dreams": self.get_dreams(),
            "matched_rule_ids": matched_rule_ids,
        }

    def get_memory_graph_page(
        self,
        *,
        q: str = "",
        limit: int = 100,
        rules_after_id: int | None = None,
        edges_after_id: int | None = None,
    ) -> dict[str, Any]:
        """Read a bounded graph page while preserving complete graph totals."""
        bounded_limit = max(1, min(int(limit), 100))
        rules_cursor = max(0, int(rules_after_id or 0))
        edges_cursor = max(0, int(edges_after_id or 0))
        query_text = q.strip()
        sanitized = self._sanitize_fts_query(query_text) if query_text else ""

        # Snapshot overlays can replace or hide records in memory, so use the same
        # merged view as the legacy endpoint when those overlays are active.
        if not self.live_mode and (self.forgotten_queries or self.added_edges):
            graph = self.get_memory_graph(q=query_text)
            all_rules = graph["rules"]
            if sanitized:
                matched = set(graph["matched_rule_ids"])
                all_rules = [rule for rule in all_rules if int(rule["id"]) in matched]
            all_edges = graph["edges"]
            rules_total = len(all_rules)
            edges_total = len(all_edges)
            rule_rows = [rule for rule in all_rules if int(rule["id"]) > rules_cursor]
            edge_rows = [edge for edge in all_edges if int(edge["id"]) > edges_cursor]
            rules = rule_rows[: bounded_limit + 1]
            edges = edge_rows[: bounded_limit + 1]
        else:
            conn = self._open_ro_db()
            if conn is None:
                rules_total = edges_total = 0
                rules = []
                edges = []
            else:
                try:
                    if sanitized:
                        rules_from = "rules r JOIN rules_fts ON rules_fts.rowid = r.id"
                        rules_filter = "rules_fts MATCH ?"
                        rules_params: list[Any] = [sanitized]
                        rule_page_filter = "rules_fts MATCH ? AND r.id > ?"
                        rule_page_params: list[Any] = [sanitized, rules_cursor]
                    else:
                        rules_from = "rules r"
                        rules_filter = "1 = 1"
                        rules_params = []
                        rule_page_filter = "r.id > ?"
                        rule_page_params = [rules_cursor]
                    rules_total = int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM {rules_from} WHERE {rules_filter}",
                            rules_params,
                        ).fetchone()[0]
                    )
                    rule_rows = conn.execute(
                        f"""
                        SELECT r.id, r.timestamp, r.category, r.lesson
                        FROM {rules_from} WHERE {rule_page_filter}
                        ORDER BY r.id ASC LIMIT ?
                        """,
                        [*rule_page_params, bounded_limit + 1],
                    ).fetchall()
                    rules = [dict(row) for row in rule_rows]

                    edges_total = int(
                        conn.execute("SELECT COUNT(*) FROM causal_edges").fetchone()[0]
                    )
                    edge_rows = conn.execute(
                        """
                        SELECT id, cause, relation, effect, confidence, evidence_count, updated_at
                        FROM causal_edges WHERE id > ? ORDER BY id ASC LIMIT ?
                        """,
                        (edges_cursor, bounded_limit + 1),
                    ).fetchall()
                    edges = [dict(row) for row in edge_rows]
                except sqlite3.Error:
                    graph = self.get_memory_graph(q=query_text)
                    all_rules = graph["rules"]
                    if sanitized:
                        matched = set(graph["matched_rule_ids"])
                        all_rules = [rule for rule in all_rules if int(rule["id"]) in matched]
                    all_edges = graph["edges"]
                    rules_total = len(all_rules)
                    edges_total = len(all_edges)
                    rule_rows = [rule for rule in all_rules if int(rule["id"]) > rules_cursor]
                    edge_rows = [edge for edge in all_edges if int(edge["id"]) > edges_cursor]
                    rules = rule_rows[: bounded_limit + 1]
                    edges = edge_rows[: bounded_limit + 1]
                finally:
                    conn.close()

        rules_has_more = len(rules) > bounded_limit
        edges_has_more = len(edges) > bounded_limit
        rules = rules[:bounded_limit]
        edges = edges[:bounded_limit]
        return {
            "rules": rules,
            "edges": edges,
            "skills": self.get_skills(),
            "dreams": self.get_dreams(),
            "matched_rule_ids": [int(rule["id"]) for rule in rules] if sanitized else [],
            "rules_page": {
                "total": rules_total,
                "limit": bounded_limit,
                "has_more": rules_has_more,
                "next_cursor": int(rules[-1]["id"]) if rules_has_more and rules else None,
            },
            "edges_page": {
                "total": edges_total,
                "limit": bounded_limit,
                "has_more": edges_has_more,
                "next_cursor": int(edges[-1]["id"]) if edges_has_more and edges else None,
            },
        }

    def forget_overlay(self, query: str) -> int:
        q_norm = query.strip().lower()
        if not q_norm:
            return 0
        visible_rules, _ = self._merged_rules_and_edges()
        matches = [
            r
            for r in visible_rules
            if q_norm in (r.get("category") or "").lower()
            or q_norm in (r.get("lesson") or "").lower()
        ]
        if matches:
            self.forgotten_queries.append(q_norm)
        return len(matches)

    def link_overlay(
        self,
        cause: str,
        relation: str,
        effect: str,
        confidence: float = 0.8,
    ) -> dict[str, Any]:
        _, edges = self._merged_rules_and_edges()
        key = (cause, effect)
        existing = next((e for e in edges if (e["cause"], e["effect"]) == key), None)
        now = _utc_now_iso()
        if existing is not None:
            updated = {
                "id": existing["id"],
                "cause": cause,
                "relation": relation,
                "effect": effect,
                "confidence": float(confidence),
                "evidence_count": int(existing.get("evidence_count", 1)) + 1,
                "updated_at": now,
            }
        else:
            next_id = max((int(e["id"]) for e in edges), default=0) + 1
            updated = {
                "id": next_id,
                "cause": cause,
                "relation": relation,
                "effect": effect,
                "confidence": float(confidence),
                "evidence_count": 1,
                "updated_at": now,
            }
        self.added_edges[key] = updated
        return dict(updated)

    def predict_chain(self, scenario: str, max_depth: int = 5) -> list[dict[str, Any]]:
        _, edges = self._merged_rules_and_edges()
        if not edges:
            return []

        scenario_lower = scenario.strip().lower()
        tokens = [t for t in re.findall(r"[A-Za-z0-9_]+", scenario_lower) if len(t) >= 2]
        if not tokens:
            return []

        adjacency: dict[str, list[dict[str, Any]]] = {}
        for edge in edges:
            adjacency.setdefault(str(edge["cause"]), []).append(edge)

        seed_edges: list[dict[str, Any]] = []
        for edge in edges:
            haystack = f"{edge['cause']} {edge['relation']} {edge['effect']}".lower()
            if any(tok in haystack for tok in tokens) or any(
                part in scenario_lower for part in str(edge["cause"]).lower().split("_") if len(part) >= 3
            ):
                seed_edges.append(edge)

        chains: list[dict[str, Any]] = []
        seen_triggers: set[str] = set()
        for seed in seed_edges:
            trigger = str(seed["cause"])
            if trigger in seen_triggers:
                continue
            seen_triggers.add(trigger)

            chain_steps: list[dict[str, Any]] = []
            visited_edges: set[tuple[str, str]] = set()
            queue: deque[tuple[dict[str, Any], int]] = deque([(seed, 1)])

            while queue:
                edge, depth = queue.popleft()
                ekey = (str(edge["cause"]), str(edge["effect"]))
                if ekey in visited_edges or depth > max_depth:
                    continue
                visited_edges.add(ekey)
                chain_steps.append(
                    {
                        "order": str(depth),
                        "from": str(edge["cause"]),
                        "relation": str(edge["relation"]),
                        "to": str(edge["effect"]),
                        "confidence": f"{float(edge.get('confidence', 0.8)):.2f}",
                        "evidence_count": int(edge.get("evidence_count", 1)),
                    }
                )
                if depth < max_depth:
                    for nxt in adjacency.get(str(edge["effect"]), []):
                        nkey = (str(nxt["cause"]), str(nxt["effect"]))
                        if nkey not in visited_edges:
                            queue.append((nxt, depth + 1))

            if chain_steps:
                chains.append({"trigger": trigger, "chain": chain_steps})

        return chains

    @staticmethod
    def _parse_int(value: Any, field_name: str, *, allow_none: bool = False) -> int | None:
        if value is None:
            if allow_none:
                return None
            raise ValueError(f"Field '{field_name}' must be an integer, got null")
        if isinstance(value, bool):
            raise ValueError(f"Field '{field_name}' must be an integer, got boolean")
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            if not math.isfinite(value) or not value.is_integer():
                raise ValueError(f"Field '{field_name}' must be a finite integer")
            return int(value)
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError(f"Field '{field_name}' must be an integer, got empty string")
            try:
                return int(stripped, 10)
            except ValueError as exc:
                raise ValueError(f"Field '{field_name}' must be an integer: {value!r}") from exc
        raise ValueError(f"Field '{field_name}' must be an integer, got {type(value).__name__}")

    @classmethod
    def _safe_sort_int(cls, value: Any, fallback: int = 0) -> int:
        try:
            parsed = cls._parse_int(value, "sort", allow_none=True)
            return fallback if parsed is None else parsed
        except ValueError:
            return fallback

    @classmethod
    def normalize_ephemeral_tasks(cls, incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        normalized: list[dict[str, Any]] = []
        for raw in incoming:
            if not isinstance(raw, dict):
                raise ValueError("Each task must be an object")
            task = dict(raw)
            task_id = str(task.get("id") or uuid.uuid4())
            task["id"] = task_id
            task.setdefault("notes", "")
            task.setdefault("statusName", "TODO")
            task.setdefault("priorityWeight", 2)
            task.setdefault("dueAt", None)
            task.setdefault("serializedTags", "[]")
            task.setdefault("sourcePocketItemId", None)
            task.setdefault("createdAt", now_ms)
            task.setdefault("updatedAt", now_ms)
            task.setdefault("completedAt", None)

            task["priorityWeight"] = cls._parse_int(task["priorityWeight"], "priorityWeight")
            task["createdAt"] = cls._parse_int(task["createdAt"], "createdAt")
            task["updatedAt"] = cls._parse_int(task["updatedAt"], "updatedAt")
            task["dueAt"] = cls._parse_int(task["dueAt"], "dueAt", allow_none=True)
            task["completedAt"] = cls._parse_int(task["completedAt"], "completedAt", allow_none=True)
            normalized.append(task)
        return normalized

    def list_ephemeral_tasks(self) -> list[dict[str, Any]]:
        return sorted(
            self.ephemeral_tasks.values(),
            key=lambda t: (
                self._safe_sort_int(t.get("priorityWeight"), 2),
                self._safe_sort_int(t.get("updatedAt"), 0),
            ),
            reverse=True,
        )

    def upsert_ephemeral_tasks(self, incoming: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
        normalized = self.normalize_ephemeral_tasks(incoming)
        applied = 0
        for task in normalized:
            task_id = str(task["id"])
            existing = self.ephemeral_tasks.get(task_id)
            existing_updated = (
                self._safe_sort_int(existing.get("updatedAt"), 0)
                if existing is not None
                else 0
            )
            if existing is None or int(task["updatedAt"]) >= existing_updated:
                self.ephemeral_tasks[task_id] = task
                applied += 1

        return applied, self.list_ephemeral_tasks()
