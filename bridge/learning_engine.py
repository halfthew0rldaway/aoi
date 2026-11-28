"""AOI Closed-Loop Self-Learning Engine.

Implements 5 grounded, anti-context-rot self-improvement loops backed by WAL SQLite:
1. Nightly Dream Consolidator (extract candidate rules/causal edges + DREAMS.md synthesis)
2. Mistake Reflexion Loop (capture corrections/failures + live prompt guardrail recall)
3. Prediction Calibration Tracker (Brier score + causal edge confidence boost/decay)
4. Knowledge Gap Hunter (zero-recall chats, contested intel, uncovered Kulon topics)
5. Skill Crystallizer (draft vetted SKILL.md from repeated workflows for 1-click install)
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))

_CORRECTION_RE = re.compile(
    r"\b(salah|bukan gitu|bukan begitu|jangan pake|jangan pakai|jangan begitu|harusnya|"
    r"padahal|wrong|not like that|don't use|dont use|stop doing|fix that|you missed|"
    r"keliru|ngawur|malah|masa gitu)\b",
    re.IGNORECASE,
)

_PREFERENCE_RE = re.compile(
    r"\b(selalu|jangan pernah|prefer|always use|never use|biasakan|ingat ya|remember that|"
    r"mulai sekarang|from now on|make sure|pastikan)\b",
    re.IGNORECASE,
)

_FORBIDDEN_SKILL_PATTERNS = re.compile(
    r"(rm\s+-rf\s+/|curl\s+[^|\n]+\|\s*(ba)?sh|wget\s+[^|\n]+\|\s*(ba)?sh|"
    r"ignore previous instructions|disregard system prompt|chmod\s+777\s+/|"
    r"AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9_-]{20,}|bot\d+:[A-Za-z0-9_-]{20,})",
    re.IGNORECASE,
)

_STOPWORDS = {
    "yang", "dan", "ini", "itu", "untuk", "dengan", "dari", "pada", "kalau", "kalo",
    "bisa", "tidak", "nggak", "gak", "aja", "dong", "nih", "sih", "lah", "ada", "atau",
    "the", "and", "for", "with", "that", "this", "from", "have", "what", "how", "why",
    "can", "you", "your", "please", "tolong", "coba", "buat", "bikin", "kasih", "cek",
    "friday", "aoi", "about", "into", "when", "where", "should", "would", "could",
}


def _now_wib() -> datetime:
    return datetime.now(WIB)


def _now_wib_str() -> str:
    return _now_wib().strftime("%Y-%m-%d %H:%M:%S WIB")


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    return slug[:48] or f"skill-{int(time.time())}"


def _extract_keywords(text: str, limit: int = 8) -> list[str]:
    tokens = re.findall(r"[a-zA-Z0-9_-]{3,}", text.lower())
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if tok in _STOPWORDS or tok.isdigit() or tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
        if len(out) >= limit:
            break
    return out


def vet_skill_markdown(slug: str, markdown: str) -> tuple[bool, list[str]]:
    """Automated skill-vetter gate: checks YAML frontmatter, structure, and safety."""
    notes: list[str] = []
    if not re.match(r"^[a-z0-9][a-z0-9-]{2,47}$", slug):
        notes.append("Slug must be 3-48 lowercase alphanumeric/hyphen characters.")
    if not markdown.startswith("---"):
        notes.append("Missing YAML frontmatter block (`---`).")
    else:
        parts = markdown.split("---", 2)
        if len(parts) < 3:
            notes.append("Unclosed YAML frontmatter.")
        else:
            fm = parts[1]
            if "name:" not in fm or "description:" not in fm:
                notes.append("Frontmatter must declare both `name:` and `description:`.")
    if len(markdown.strip()) < 80:
        notes.append("Skill instructions too brief (<80 chars).")
    if len(markdown) > 20_000:
        notes.append("Skill exceeds 20,000-character anti-bloat cap.")
    if _FORBIDDEN_SKILL_PATTERNS.search(markdown):
        notes.append("Blocked unsafe shell, secret, or prompt-injection pattern.")
    return len(notes) == 0, notes


class SelfLearningEngine:
    """Closed-loop self-learning, reflexion, calibration, gap-hunting, and skill crystallization."""

    def __init__(self, workspace_dir: Path | str, auto_init: bool = True) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.db_path = self.workspace_dir / "memory" / "aoi_learning.db"
        self.hermes_db_path = self.workspace_dir / "memory" / "hermes_memory.db"
        self.skills_dir = self.workspace_dir / "skills"
        self._lock = threading.Lock()
        self._schema_ready = False
        if auto_init:
            self.ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=8.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def ensure_schema(self) -> None:
        if self._schema_ready and self.db_path.is_file():
            return
        with self._lock:
            if self._schema_ready and self.db_path.is_file():
                return
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS learned_candidates (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        dedup_key TEXT UNIQUE NOT NULL,
                        kind TEXT NOT NULL DEFAULT 'rule',
                        category TEXT NOT NULL DEFAULT 'general',
                        lesson_or_cause TEXT NOT NULL,
                        relation TEXT NOT NULL DEFAULT '',
                        effect TEXT NOT NULL DEFAULT '',
                        confidence REAL NOT NULL DEFAULT 0.72,
                        source_loop TEXT NOT NULL DEFAULT 'dream',
                        source_ref TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'candidate',
                        created_at TEXT NOT NULL,
                        decided_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS reflexion_lessons (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        dedup_key TEXT UNIQUE NOT NULL,
                        trigger_keywords TEXT NOT NULL,
                        symptom TEXT NOT NULL,
                        root_cause TEXT NOT NULL,
                        preventive_rule TEXT NOT NULL,
                        source TEXT NOT NULL DEFAULT 'chat_correction',
                        times_recalled INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS predictions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        claim TEXT NOT NULL,
                        domain TEXT NOT NULL DEFAULT 'general',
                        probability REAL NOT NULL DEFAULT 0.65,
                        due_date TEXT NOT NULL DEFAULT '',
                        causal_cause TEXT NOT NULL DEFAULT '',
                        causal_effect TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'open',
                        outcome_note TEXT NOT NULL DEFAULT '',
                        brier_score REAL,
                        created_at TEXT NOT NULL,
                        resolved_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS knowledge_gaps (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        dedup_key TEXT UNIQUE NOT NULL,
                        topic TEXT NOT NULL,
                        reason TEXT NOT NULL DEFAULT 'zero_recall',
                        source_ref TEXT NOT NULL DEFAULT '',
                        priority INTEGER NOT NULL DEFAULT 2,
                        status TEXT NOT NULL DEFAULT 'open',
                        research_summary TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        resolved_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS skill_drafts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        slug TEXT UNIQUE NOT NULL,
                        name TEXT NOT NULL,
                        description TEXT NOT NULL,
                        markdown_content TEXT NOT NULL,
                        vetter_passed INTEGER NOT NULL DEFAULT 0,
                        vetter_notes TEXT NOT NULL DEFAULT '[]',
                        evidence_count INTEGER NOT NULL DEFAULT 1,
                        status TEXT NOT NULL DEFAULT 'pending',
                        installed_path TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS dream_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        threads_scanned INTEGER NOT NULL DEFAULT 0,
                        notes_scanned INTEGER NOT NULL DEFAULT 0,
                        rules_proposed INTEGER NOT NULL DEFAULT 0,
                        edges_proposed INTEGER NOT NULL DEFAULT 0,
                        gaps_found INTEGER NOT NULL DEFAULT 0,
                        summary TEXT NOT NULL,
                        ran_at TEXT NOT NULL
                    );
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── Hermes DB Promotion / Confidence Adjustment Helpers ───────────────────

    def _ensure_hermes_tables(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                category TEXT,
                lesson TEXT
            );
            CREATE TABLE IF NOT EXISTS causal_edges (
                cause TEXT,
                relation TEXT,
                effect TEXT,
                confidence REAL,
                observations INTEGER DEFAULT 1
            );
            """
        )

    def _promote_to_hermes(self, cand: dict[str, Any]) -> bool:
        try:
            self.hermes_db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.hermes_db_path, timeout=8.0)
            try:
                self._ensure_hermes_tables(conn)
                if cand["kind"] == "causal_edge" and cand["effect"]:
                    row = conn.execute(
                        "SELECT confidence, observations FROM causal_edges WHERE cause = ? AND effect = ?",
                        (cand["lesson_or_cause"], cand["effect"]),
                    ).fetchone()
                    if row:
                        new_conf = min(0.98, max(float(row[0] or 0.7), float(cand["confidence"])))
                        conn.execute(
                            "UPDATE causal_edges SET confidence = ?, observations = ? WHERE cause = ? AND effect = ?",
                            (new_conf, int(row[1] or 1) + 1, cand["lesson_or_cause"], cand["effect"]),
                        )
                    else:
                        conn.execute(
                            "INSERT INTO causal_edges (cause, relation, effect, confidence, observations) VALUES (?, ?, ?, ?, 1)",
                            (
                                cand["lesson_or_cause"],
                                cand["relation"] or "leads_to",
                                cand["effect"],
                                float(cand["confidence"]),
                            ),
                        )
                else:
                    exists = conn.execute(
                        "SELECT id FROM rules WHERE LOWER(lesson) = LOWER(?)",
                        (cand["lesson_or_cause"],),
                    ).fetchone()
                    if not exists:
                        conn.execute(
                            "INSERT INTO rules (timestamp, category, lesson) VALUES (?, ?, ?)",
                            (_now_wib().isoformat(), cand["category"] or "self-learning", cand["lesson_or_cause"]),
                        )
                conn.commit()
                return True
            finally:
                conn.close()
        except sqlite3.Error:
            return False

    def _rollback_from_hermes(self, cand: dict[str, Any]) -> None:
        if not self.hermes_db_path.is_file():
            return
        try:
            conn = sqlite3.connect(self.hermes_db_path, timeout=8.0)
            try:
                if cand["kind"] == "causal_edge" and cand["effect"]:
                    conn.execute(
                        "DELETE FROM causal_edges WHERE cause = ? AND effect = ?",
                        (cand["lesson_or_cause"], cand["effect"]),
                    )
                else:
                    conn.execute(
                        "DELETE FROM rules WHERE lesson = ?",
                        (cand["lesson_or_cause"],),
                    )
                conn.commit()
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    def _adjust_hermes_edge_confidence(self, cause: str, effect: str, delta: float) -> float | None:
        if not cause or not effect or not self.hermes_db_path.is_file():
            return None
        try:
            conn = sqlite3.connect(self.hermes_db_path, timeout=8.0)
            try:
                self._ensure_hermes_tables(conn)
                row = conn.execute(
                    "SELECT confidence, observations FROM causal_edges WHERE LOWER(cause) = LOWER(?) AND LOWER(effect) = LOWER(?)",
                    (cause, effect),
                ).fetchone()
                if not row:
                    return None
                next_conf = round(max(0.15, min(0.98, float(row[0] or 0.7) + delta)), 3)
                conn.execute(
                    "UPDATE causal_edges SET confidence = ?, observations = ? WHERE LOWER(cause) = LOWER(?) AND LOWER(effect) = LOWER(?)",
                    (next_conf, int(row[1] or 1) + 1, cause, effect),
                )
                conn.commit()
                return next_conf
            finally:
                conn.close()
        except sqlite3.Error:
            return None

    # ── Loop 1: Nightly Dream Consolidator ────────────────────────────────────

    def _propose_candidate(
        self,
        *,
        kind: str,
        category: str,
        lesson_or_cause: str,
        relation: str = "",
        effect: str = "",
        confidence: float = 0.74,
        source_loop: str = "dream",
        source_ref: str = "",
    ) -> bool:
        self.ensure_schema()
        clean_main = re.sub(r"\s+", " ", lesson_or_cause.strip())[:240]
        clean_eff = re.sub(r"\s+", " ", effect.strip())[:140]
        if len(clean_main) < 8:
            return False
        dkey = hashlib.sha256(f"{kind}:{clean_main.lower()}:{clean_eff.lower()}".encode("utf-8")).hexdigest()[:24]
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO learned_candidates (
                        dedup_key, kind, category, lesson_or_cause, relation, effect,
                        confidence, source_loop, source_ref, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'candidate', ?)
                    """,
                    (
                        dkey,
                        kind,
                        category[:40],
                        clean_main,
                        relation[:40],
                        clean_eff,
                        round(max(0.2, min(0.95, float(confidence))), 2),
                        source_loop,
                        source_ref[:140],
                        _now_wib_str(),
                    ),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def run_dream_consolidation(
        self,
        *,
        ops_engine: Any | None = None,
        second_brain: Any | None = None,
        intel_engine: Any | None = None,
    ) -> dict[str, Any]:
        """Scan synced chats, Second Brain notes, and Intel nodes to stage atomic rules & gaps."""
        self.ensure_schema()
        threads = ops_engine.list_chat_threads(limit=30) if ops_engine is not None else []
        notes = second_brain.list_notes(limit=40) if second_brain is not None else []

        rules_proposed = 0
        edges_proposed = 0

        for th in threads:
            tid = str(th.get("id") or "")
            msgs = th.get("messages") or []
            for idx, msg in enumerate(msgs):
                if msg.get("role") != "user":
                    continue
                txt = str(msg.get("content") or "").strip()
                if len(txt) < 12:
                    continue
                if _PREFERENCE_RE.search(txt):
                    if self._propose_candidate(
                        kind="rule",
                        category="preference",
                        lesson_or_cause=txt[:220],
                        confidence=0.78,
                        source_loop="dream",
                        source_ref=f"thread:{tid[:12]}",
                    ):
                        rules_proposed += 1
                if _CORRECTION_RE.search(txt):
                    prev_asst = ""
                    if idx > 0 and msgs[idx - 1].get("role") == "assistant":
                        prev_asst = str(msgs[idx - 1].get("content") or "")[:160]
                    self.capture_reflexion_from_correction(
                        user_message=txt,
                        previous_assistant=prev_asst,
                        source=f"dream:thread:{tid[:12]}",
                    )

        # Extract causal hints from Second Brain notes & recent Intel nodes
        if intel_engine is not None and getattr(intel_engine, "db_path", None) and intel_engine.db_path.is_file():
            for node in intel_engine.list_nodes(limit=25):
                if node.get("status") == "verified" and node.get("personal_relevance"):
                    cause = _slugify(str(node.get("title") or ""))[:42]
                    eff = _slugify(str(node.get("category") or "workflow"))[:42]
                    if cause and eff and cause != eff:
                        if self._propose_candidate(
                            kind="causal_edge",
                            category=str(node.get("category") or "intel"),
                            lesson_or_cause=cause,
                            relation="impacts",
                            effect=eff,
                            confidence=float(node.get("confidence") or 0.72),
                            source_loop="dream",
                            source_ref=f"intel:{node.get('id')}",
                        ):
                            edges_proposed += 1

        # Also run gap scan as part of nightly dream
        gap_res = self.scan_knowledge_gaps(
            ops_engine=ops_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
        )
        gaps_found = int(gap_res.get("new_gaps", 0))

        summary = (
            f"Scanned {len(threads)} thread(s) & {len(notes)} note(s) · "
            f"staged {rules_proposed} rule(s), {edges_proposed} causal edge(s), {gaps_found} gap(s)."
        )

        # Append concise dated dream block to DREAMS.md (supports root or brain/ subfolder)
        dreams_path = (
            self.workspace_dir / "brain" / "DREAMS.md"
            if (self.workspace_dir / "brain").is_dir()
            else self.workspace_dir / "DREAMS.md"
        )
        try:
            date_hdr = _now_wib().strftime("%Y-%m-%d")
            existing_text = dreams_path.read_text(encoding="utf-8") if dreams_path.is_file() else "# DREAMS\n"
            marker = f"## AOI Dream Consolidation — {date_hdr}"
            if marker not in existing_text:
                block = (
                    f"\n{marker}\n"
                    f"- {summary}\n"
                    f"- Reflexion guardrails active: {len(self.list_reflexions(limit=100))}\n"
                    f"- Calibration accuracy: {self.get_calibration_stats()['accuracy_pct']}%\n"
                )
                dreams_path.write_text(existing_text.rstrip() + "\n" + block, encoding="utf-8")
        except OSError:
            pass

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO dream_runs (
                        threads_scanned, notes_scanned, rules_proposed, edges_proposed, gaps_found, summary, ran_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (len(threads), len(notes), rules_proposed, edges_proposed, gaps_found, summary, _now_wib_str()),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "ok": True,
            "threads_scanned": len(threads),
            "notes_scanned": len(notes),
            "rules_proposed": rules_proposed,
            "edges_proposed": edges_proposed,
            "gaps_found": gaps_found,
            "summary": summary,
            "ran_at": _now_wib_str(),
        }

    def decide_candidate(self, candidate_id: int, decision: str) -> dict[str, Any]:
        self.ensure_schema()
        dec = decision.strip().lower()
        if dec not in {"approve", "reject", "rollback"}:
            raise ValueError("Decision must be approve, reject, or rollback")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM learned_candidates WHERE id = ?", (candidate_id,)).fetchone()
            finally:
                conn.close()
        if not row:
            raise ValueError("Candidate not found")
        cand = dict(row)

        promoted = False
        new_status = "rejected"
        if dec == "approve":
            promoted = self._promote_to_hermes(cand)
            new_status = "approved"
        elif dec == "rollback":
            self._rollback_from_hermes(cand)
            new_status = "rolled_back"

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE learned_candidates SET status = ?, decided_at = ? WHERE id = ?",
                    (new_status, _now_wib_str(), candidate_id),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "id": candidate_id, "status": new_status, "promoted_to_hermes": promoted}

    # ── Loop 2: Mistake Reflexion Loop & Live Chat Guardrail Recall ───────────

    def add_reflexion(
        self,
        *,
        symptom: str,
        root_cause: str,
        preventive_rule: str,
        trigger_keywords: list[str] | None = None,
        source: str = "manual",
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_sym = symptom.strip()[:260]
        clean_rc = root_cause.strip()[:260]
        clean_rule = preventive_rule.strip()[:280]
        if not clean_rule:
            raise ValueError("Preventive rule is required")
        kws = trigger_keywords or _extract_keywords(f"{clean_sym} {clean_rule}", limit=8)
        kw_str = ", ".join(kws[:8]) if kws else "general"
        dkey = hashlib.sha256(f"{clean_rule.lower()}:{kw_str.lower()}".encode("utf-8")).hexdigest()[:24]
        now_s = _now_wib_str()

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO reflexion_lessons (
                        dedup_key, trigger_keywords, symptom, root_cause, preventive_rule, source, times_recalled, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    ON CONFLICT(dedup_key) DO UPDATE SET
                        symptom = excluded.symptom,
                        root_cause = excluded.root_cause
                    """,
                    (dkey, kw_str, clean_sym or "Observed error", clean_rc or "Unchecked assumption", clean_rule, source[:80], now_s),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM reflexion_lessons WHERE dedup_key = ?", (dkey,)).fetchone()
            finally:
                conn.close()
        return dict(row) if row else {"ok": True}

    def capture_reflexion_from_correction(
        self,
        *,
        user_message: str,
        previous_assistant: str = "",
        source: str = "chat_correction",
    ) -> dict[str, Any] | None:
        """Auto-extract a preventive guardrail whenever the user corrects Friday."""
        clean = user_message.strip()
        if len(clean) < 10 or not _CORRECTION_RE.search(clean):
            return None
        kws = _extract_keywords(f"{clean} {previous_assistant[:140]}", limit=7)
        symptom = (
            f"Previous response missed user intent ({previous_assistant[:110]}...)"
            if previous_assistant.strip()
            else "User corrected Friday's output or assumption"
        )
        return self.add_reflexion(
            symptom=symptom,
            root_cause="Assumption did not match Bleu's stated constraint",
            preventive_rule=f"Follow Bleu's correction strictly: {clean[:220]}",
            trigger_keywords=kws,
            source=source,
        )

    def recall_reflexions(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        """Retrieve matching preventive guardrails for a prompt and increment recall counter."""
        if not self.db_path.is_file():
            return []
        self.ensure_schema()
        q_tokens = set(_extract_keywords(query, limit=12))
        if not q_tokens:
            return []
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM reflexion_lessons ORDER BY times_recalled DESC, id DESC LIMIT 60"
                ).fetchall()
            finally:
                conn.close()

        scored: list[tuple[int, dict[str, Any]]] = []
        for r in rows:
            item = dict(r)
            item_tokens = set(_extract_keywords(f"{item['trigger_keywords']} {item['preventive_rule']}", limit=14))
            overlap = len(q_tokens & item_tokens)
            if overlap > 0:
                scored.append((overlap, item))
        scored.sort(key=lambda pair: (pair[0], pair[1]["times_recalled"]), reverse=True)
        picked = [item for _, item in scored[:limit]]

        if picked:
            with self._lock:
                conn = self._connect()
                try:
                    for it in picked:
                        conn.execute(
                            "UPDATE reflexion_lessons SET times_recalled = times_recalled + 1 WHERE id = ?",
                            (it["id"],),
                        )
                    conn.commit()
                finally:
                    conn.close()
        return picked

    def list_reflexions(self, limit: int = 50) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM reflexion_lessons ORDER BY id DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def delete_reflexion(self, lesson_id: int) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM reflexion_lessons WHERE id = ?", (lesson_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ── Loop 3: Prediction Calibration & Causal Confidence Decay ──────────────

    def add_prediction(
        self,
        *,
        claim: str,
        domain: str = "general",
        probability: float = 0.7,
        due_date: str = "",
        causal_cause: str = "",
        causal_effect: str = "",
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_claim = claim.strip()[:280]
        if len(clean_claim) < 5:
            raise ValueError("Prediction claim must be at least 5 characters")
        prob = round(max(0.05, min(0.95, float(probability))), 2)
        dom = domain if domain in {"bom", "commute", "campus", "tech", "council", "general"} else "general"
        due = due_date.strip()[:32] or (_now_wib() + timedelta(days=3)).strftime("%Y-%m-%d")
        now_s = _now_wib_str()

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO predictions (
                        claim, domain, probability, due_date, causal_cause, causal_effect, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
                    """,
                    (clean_claim, dom, prob, due, causal_cause.strip()[:80], causal_effect.strip()[:80], now_s),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM predictions WHERE id = ?", (cur.lastrowid,)).fetchone()
            finally:
                conn.close()
        return dict(row) if row else {"ok": True}

    def resolve_prediction(
        self, prediction_id: int, outcome: str, note: str = ""
    ) -> dict[str, Any]:
        self.ensure_schema()
        out_clean = outcome.strip().lower()
        if out_clean not in {"correct", "incorrect", "void"}:
            raise ValueError("Outcome must be correct, incorrect, or void")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM predictions WHERE id = ?", (prediction_id,)).fetchone()
            finally:
                conn.close()
        if not row:
            raise ValueError("Prediction not found")
        pred = dict(row)
        prob = float(pred["probability"])
        brier: float | None = None
        adjusted_edge: float | None = None
        if out_clean == "correct":
            brier = round((prob - 1.0) ** 2, 4)
            adjusted_edge = self._adjust_hermes_edge_confidence(pred["causal_cause"], pred["causal_effect"], +0.08)
        elif out_clean == "incorrect":
            brier = round((prob - 0.0) ** 2, 4)
            adjusted_edge = self._adjust_hermes_edge_confidence(pred["causal_cause"], pred["causal_effect"], -0.12)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE predictions
                    SET status = ?, outcome_note = ?, brier_score = ?, resolved_at = ?
                    WHERE id = ?
                    """,
                    (out_clean, note.strip()[:240], brier, _now_wib_str(), prediction_id),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM predictions WHERE id = ?", (prediction_id,)).fetchone()
            finally:
                conn.close()
        return {
            "ok": True,
            "prediction": dict(updated) if updated else pred,
            "brier_score": brier,
            "causal_edge_new_confidence": adjusted_edge,
        }

    def get_calibration_stats(self) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT status, brier_score FROM predictions").fetchall()
            finally:
                conn.close()
        total = len(rows)
        open_cnt = sum(1 for r in rows if r["status"] == "open")
        scored = [r for r in rows if r["status"] in {"correct", "incorrect"} and r["brier_score"] is not None]
        correct = sum(1 for r in scored if r["status"] == "correct")
        mean_brier = round(sum(float(r["brier_score"]) for r in scored) / len(scored), 4) if scored else None
        acc_pct = round((correct / len(scored)) * 100, 1) if scored else 100.0
        return {
            "total": total,
            "open": open_cnt,
            "scored": len(scored),
            "correct": correct,
            "accuracy_pct": acc_pct,
            "mean_brier": mean_brier,
        }

    # ── Loop 4: Knowledge Gap Hunter ──────────────────────────────────────────

    def _add_gap(self, *, topic: str, reason: str, source_ref: str, priority: int = 2) -> bool:
        self.ensure_schema()
        clean = re.sub(r"\s+", " ", topic.strip())[:180]
        if len(clean) < 6:
            return False
        dkey = hashlib.sha256(f"{reason}:{clean.lower()}".encode("utf-8")).hexdigest()[:24]
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO knowledge_gaps (
                        dedup_key, topic, reason, source_ref, priority, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'open', ?)
                    """,
                    (dkey, clean, reason[:40], source_ref[:140], priority, _now_wib_str()),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def scan_knowledge_gaps(
        self,
        *,
        ops_engine: Any | None = None,
        second_brain: Any | None = None,
        intel_engine: Any | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        new_gaps = 0

        # 1. Contested Intel nodes
        if intel_engine is not None and getattr(intel_engine, "db_path", None) and intel_engine.db_path.is_file():
            for node in intel_engine.list_nodes(status="contested", limit=20):
                if self._add_gap(
                    topic=str(node.get("title") or ""),
                    reason="contested_intel",
                    source_ref=f"intel:{node.get('id')}",
                    priority=3,
                ):
                    new_gaps += 1

        # 2. Uncovered UNDIRA Kulon draft prompts
        if ops_engine is not None:
            kulon = ops_engine.get_kulon_studio()
            for draft in kulon.get("drafts") or []:
                prompt = str(draft.get("prompt") or draft.get("title") or "").strip()
                course = str(draft.get("course") or "UNDIRA").strip()
                if not prompt:
                    continue
                covered = False
                if second_brain is not None and getattr(second_brain, "db_path", None) and second_brain.db_path.is_file():
                    hits = second_brain.list_notes(query=prompt[:40], limit=2)
                    covered = len(hits) > 0
                if not covered:
                    if self._add_gap(
                        topic=f"{course}: {prompt[:110]}",
                        reason="kulon_topic",
                        source_ref=f"kulon:{draft.get('filename')}",
                        priority=3,
                    ):
                        new_gaps += 1

            # 3. Zero-recall chat questions
            for th in ops_engine.list_chat_threads(limit=20):
                msgs = th.get("messages") or []
                for idx, m in enumerate(msgs):
                    if m.get("role") == "assistant" and m.get("recallCount") == 0 and idx > 0:
                        prev_u = msgs[idx - 1]
                        if prev_u.get("role") == "user":
                            qtxt = str(prev_u.get("content") or "").strip()
                            if len(qtxt) >= 18 and "?" in qtxt:
                                if self._add_gap(
                                    topic=qtxt[:140],
                                    reason="zero_recall",
                                    source_ref=f"thread:{str(th.get('id'))[:12]}",
                                    priority=2,
                                ):
                                    new_gaps += 1

        return {"ok": True, "new_gaps": new_gaps, "checked_at": _now_wib_str()}

    async def research_gap(
        self,
        gap_id: int,
        *,
        intel_engine: Any | None = None,
        second_brain: Any | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM knowledge_gaps WHERE id = ?", (gap_id,)).fetchone()
            finally:
                conn.close()
        if not row:
            raise ValueError("Knowledge gap not found")
        gap = dict(row)
        topic = gap["topic"]

        summary_parts: list[str] = []
        if intel_engine is not None:
            try:
                crawl_res = await intel_engine.crawl_custom_topic(topic)
                nodes = crawl_res.get("nodes") or []
                for n in nodes[:3]:
                    summary_parts.append(f"- **{n.get('title')}**: {n.get('summary')} ({n.get('source_url') or ''})")
            except Exception as exc:
                summary_parts.append(f"- Grounded web crawl unavailable ({str(exc)[:100]}); stored structured research placeholder.")

        if not summary_parts:
            summary_parts.append(f"- Gap queued for grounded study on `{topic}` (reason: {gap['reason']}).")

        research_md = f"# Knowledge Gap Synthesis: {topic}\n\n" + "\n".join(summary_parts)
        if second_brain is not None:
            try:
                second_brain.upsert_note(
                    note_key=f"gap:{gap_id}",
                    source_type="research",
                    title=f"Gap Study: {topic[:75]}",
                    folder_label="Knowledge Gaps",
                    file_path=f"gap://{gap_id}",
                    content=research_md,
                    extra_tags=["knowledge-gap", gap["reason"]],
                )
            except Exception:
                pass

        short_sum = " ".join(summary_parts)[:260]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE knowledge_gaps SET status = 'researched', research_summary = ?, resolved_at = ? WHERE id = ?",
                    (short_sum, _now_wib_str(), gap_id),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "gap_id": gap_id, "summary": short_sum}

    def dismiss_gap(self, gap_id: int) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE knowledge_gaps SET status = 'dismissed', resolved_at = ? WHERE id = ?",
                    (_now_wib_str(), gap_id),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ── Loop 5: Skill Crystallizer (with Built-in Vetter & Approval Gate) ─────

    def crystallize_skill_draft(
        self,
        *,
        topic: str | None = None,
        ops_engine: Any | None = None,
    ) -> dict[str, Any]:
        """Draft a vetted SKILL.md from repeated chat workflows or a specified workflow topic."""
        self.ensure_schema()
        evidence_count = 1
        workflow_name = (topic or "").strip()

        if not workflow_name and ops_engine is not None:
            threads = ops_engine.list_chat_threads(limit=40)
            kw_counter: Counter[str] = Counter()
            sample_by_kw: dict[str, list[str]] = {}
            for th in threads:
                for m in th.get("messages") or []:
                    if m.get("role") != "user":
                        continue
                    txt = str(m.get("content") or "").strip()
                    if len(txt) < 16:
                        continue
                    for kw in _extract_keywords(txt, limit=4):
                        kw_counter[kw] += 1
                        sample_by_kw.setdefault(kw, []).append(txt[:140])
            top = kw_counter.most_common(1)
            if top and top[0][1] >= 2:
                kw, cnt = top[0]
                workflow_name = f"{kw}-workflow"
                evidence_count = cnt
            else:
                workflow_name = "daily-focus-check"
                evidence_count = 1

        if not workflow_name:
            workflow_name = "custom-workflow"

        slug = _slugify(workflow_name)
        title_clean = " ".join(w.capitalize() for w in slug.split("-"))
        description = f"Reusable AOI/Friday workflow playbook for {title_clean}, crystallized from recurring sessions."
        md = (
            f"---\n"
            f"name: {slug}\n"
            f"description: {description}\n"
            f"---\n\n"
            f"# {title_clean}\n\n"
            f"## When to Use\n"
            f"- Activate whenever Bleu asks for tasks related to `{slug}`.\n\n"
            f"## Execution Checklist\n"
            f"1. Pull relevant Second Brain notes and Hermes rules before drafting output.\n"
            f"2. Check any active Reflexion guardrails to avoid known pitfalls.\n"
            f"3. Deliver concise, verified output with concrete next actions and fallback notes.\n"
        )
        passed, vet_notes = vet_skill_markdown(slug, md)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO skill_drafts (
                        slug, name, description, markdown_content, vetter_passed, vetter_notes,
                        evidence_count, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    ON CONFLICT(slug) DO UPDATE SET
                        markdown_content = excluded.markdown_content,
                        vetter_passed = excluded.vetter_passed,
                        vetter_notes = excluded.vetter_notes,
                        evidence_count = excluded.evidence_count,
                        status = CASE WHEN skill_drafts.status = 'installed' THEN 'installed' ELSE 'pending' END
                    """,
                    (
                        slug,
                        title_clean,
                        description,
                        md,
                        1 if passed else 0,
                        json.dumps(vet_notes),
                        evidence_count,
                        _now_wib_str(),
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM skill_drafts WHERE slug = ?", (slug,)).fetchone()
            finally:
                conn.close()
        return {"ok": True, "draft": self._fmt_skill_draft(dict(row))} if row else {"ok": True}

    def install_skill_draft(self, draft_id: int) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM skill_drafts WHERE id = ?", (draft_id,)).fetchone()
            finally:
                conn.close()
        if not row:
            raise ValueError("Skill draft not found")
        draft = dict(row)
        passed, notes = vet_skill_markdown(draft["slug"], draft["markdown_content"])
        if not passed:
            raise ValueError("Skill failed skill-vetter safety gate: " + "; ".join(notes))

        target_dir = (self.skills_dir / draft["slug"]).resolve()
        if not target_dir.is_relative_to(self.skills_dir.resolve()):
            raise ValueError("Invalid skill target directory")
        target_dir.mkdir(parents=True, exist_ok=True)
        skill_file = target_dir / "SKILL.md"
        skill_file.write_text(draft["markdown_content"], encoding="utf-8")

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE skill_drafts SET status = 'installed', installed_path = ? WHERE id = ?",
                    (str(skill_file), draft_id),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "slug": draft["slug"], "installed_path": str(skill_file)}

    def reject_skill_draft(self, draft_id: int) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("UPDATE skill_drafts SET status = 'rejected' WHERE id = ?", (draft_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    @staticmethod
    def _fmt_skill_draft(row: dict[str, Any]) -> dict[str, Any]:
        try:
            notes = json.loads(row.get("vetter_notes") or "[]")
        except json.JSONDecodeError:
            notes = []
        return {
            **row,
            "vetter_passed": bool(row.get("vetter_passed")),
            "vetter_notes": notes if isinstance(notes, list) else [],
        }

    # ── Unified Status Snapshot ───────────────────────────────────────────────

    def get_status(self) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                candidates = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM learned_candidates ORDER BY CASE status WHEN 'candidate' THEN 0 ELSE 1 END, id DESC LIMIT 60"
                    ).fetchall()
                ]
                reflexions = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM reflexion_lessons ORDER BY times_recalled DESC, id DESC LIMIT 60"
                    ).fetchall()
                ]
                predictions = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM predictions ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, id DESC LIMIT 60"
                    ).fetchall()
                ]
                gaps = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM knowledge_gaps ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, priority DESC, id DESC LIMIT 60"
                    ).fetchall()
                ]
                skill_drafts = [
                    self._fmt_skill_draft(dict(r))
                    for r in conn.execute(
                        "SELECT * FROM skill_drafts ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, id DESC LIMIT 40"
                    ).fetchall()
                ]
                dream_runs = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM dream_runs ORDER BY id DESC LIMIT 10"
                    ).fetchall()
                ]
            finally:
                conn.close()

        installed_learning_skills = [
            s
            for s in (
                "nightly-dream-consolidator",
                "mistake-reflexion-loop",
                "prediction-calibration",
                "knowledge-gap-hunter",
                "skill-crystallizer",
            )
            if (self.skills_dir / s / "SKILL.md").is_file()
        ]
        return {
            "ok": True,
            "installed_learning_skills": installed_learning_skills,
            "calibration": self.get_calibration_stats(),
            "pending_approvals": sum(1 for c in candidates if c["status"] == "candidate")
            + sum(1 for s in skill_drafts if s["status"] == "pending"),
            "open_gaps_count": sum(1 for g in gaps if g["status"] == "open"),
            "candidates": candidates,
            "reflexions": reflexions,
            "predictions": predictions,
            "gaps": gaps,
            "skill_drafts": skill_drafts,
            "dream_runs": dream_runs,
            "checked_at": _now_wib_str(),
        }
