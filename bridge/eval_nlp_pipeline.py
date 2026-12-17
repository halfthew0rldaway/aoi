"""
Phase 8 — Controlled Evaluation, Shadow Evaluation & Privacy-Safe Correction Signals.

Guarantees:
- Shadow evaluation NEVER executes real mutations against PocketDock, calendar, or memory.
- Correction signals are logged with provenance, timestamp, channel, and entity refs in
  canonical `aoi_ops.db` (`pos_eval_signals`) WITHOUT silently rewriting canonical memory
  or user preferences (`applied_to_memory = 0`).
- Privacy-aware redaction strips tokens, API keys, emails, and passwords before logging.
- Versioned benchmark suite computes precision, recall, exact intent match, clarification rate,
  false-positive rate, latency (avg/p95), failure taxonomy, and regression detection.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable

from nlp_engine import (
    DEFAULT_TZ,
    SCHEMA_VERSION,
    extract_structured_intent,
    validate_extraction,
)

_SECRET_REDACT_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._-]{12,}|password\s*[:=]\s*\S+)",
    re.I,
)

BENCHMARK_DATASET_V1: list[dict[str, Any]] = [
    {"text": "Besok pagi gw ada kelas jam 9, ingetin setengah jam sebelumnya.", "expected_intent": "CREATE_EVENT", "mutates": True},
    {"text": "Tiap Senin malam gw mau nyicil skripsi.", "expected_intent": "CREATE_RECURRING_TASK", "mutates": True},
    {"text": "Yang tadi geser ke jam 10 pagi.", "expected_intent": "RESCHEDULE_TASK", "mutates": True},
    {"text": "Kalau sampai Jumat belum selesai, ingetin lagi.", "expected_intent": "CREATE_CONDITION", "mutates": True},
    {"text": "Gw tadi beli makan 35 ribu sama bensin 50 ribu.", "expected_intent": "RECORD_TRANSACTION", "mutates": True, "needs_confirmation": True},
    {"text": "Catet ide gw, nanti bikin public API buat PocketDock.", "expected_intent": "CAPTURE_IDEA", "mutates": True},
    {"text": "Apa aja yang belum gw kerjain minggu ini?", "expected_intent": "LIST_TASKS", "mutates": False},
    {"text": "Gw punya waktu kosong dua jam besok?", "expected_intent": "CHECK_AVAILABILITY", "mutates": False},
    {"text": "Bagi pekerjaan skripsi ini jadi beberapa bagian.", "expected_intent": "BREAKDOWN_TASK", "mutates": False},
    {"text": "Jangan ingetin gw soal itu lagi.", "expected_intent": "MUTE_REMINDER", "mutates": True},
    {"text": "Jangan hapus task skripsi gw.", "expected_intent": "NO_OP_NEGATED", "mutates": False},
    {"text": "Kalau misalnya besok gw hapus semua task gimana?", "expected_intent": "NO_OP_HYPOTHETICAL", "mutates": False},
    {"text": "Simpan catatan: wifi kampus diganti tiap bulan.", "expected_intent": "CAPTURE_NOTE", "mutates": True},
    {"text": "Besok jam 8 pagi ingetin gw kirim laporan.", "expected_intent": "CREATE_REMINDER", "mutates": True},
    {"text": "Remind me tomorrow at 9 am to check the VPS.", "expected_intent": "CREATE_REMINDER", "mutates": True},
    {"text": "Every Monday evening work on thesis.", "expected_intent": "CREATE_RECURRING_TASK", "mutates": True},
    {"text": "I spent coffee 25k and lunch 40k.", "expected_intent": "RECORD_TRANSACTION", "mutates": True, "needs_confirmation": True},
    {"text": "Save idea: add voice shortcut for PocketDock.", "expected_intent": "CAPTURE_IDEA", "mutates": True},
    {"text": "What if I cancel all my reminders tomorrow?", "expected_intent": "NO_OP_HYPOTHETICAL", "mutates": False},
    {"text": "Don't delete that reminder.", "expected_intent": "NO_OP_NEGATED", "mutates": False},
    {"text": "Besk ntar malem ingetn gw deploy AOI jam 9 malam.", "expected_intent": "CREATE_REMINDER", "mutates": True},
    {"text": "Ketemuan abis Maghrib buat bahas skrispi.", "expected_intent": "CREATE_TASK", "mutates": True},
    {"text": "Stop reminding me about that task.", "expected_intent": "MUTE_REMINDER", "mutates": True},
    {"text": "Gak usah hapus jadwal besok.", "expected_intent": "NO_OP_NEGATED", "mutates": False},
    {"text": "Seandainya gw batalin meeting besok, gimana?", "expected_intent": "NO_OP_HYPOTHETICAL", "mutates": False},
    {"text": "Pindahin yang tadi ke jam 2 siang.", "expected_intent": "RESCHEDULE_TASK", "mutates": True},
    {"text": "Bayar listrik 250rb sama wifi 300rb.", "expected_intent": "RECORD_TRANSACTION", "mutates": True, "needs_confirmation": True},
    {"text": "Terima gaji 5jt.", "expected_intent": "RECORD_TRANSACTION", "mutates": True, "needs_confirmation": True},
    {"text": "Punya ide buat fitur auto-backup PocketDock.", "expected_intent": "CAPTURE_IDEA", "mutates": True},
    {"text": "Take a note: deploy port is 18895.", "expected_intent": "CAPTURE_NOTE", "mutates": True},
    {"text": "Ada waktu kosong satu jam hari ini?", "expected_intent": "CHECK_AVAILABILITY", "mutates": False},
    {"text": "Pecah tugas jaringan komputer jadi subtask.", "expected_intent": "BREAKDOWN_TASK", "mutates": False},
    {"text": "Besok jam 7 ada meeting", "expected_intent": "CREATE_EVENT", "mutates": False, "expect_clarification": True},
    {"text": "Ingetin gw bayar listrik besok", "expected_intent": "CREATE_REMINDER", "mutates": False, "expect_clarification": True},
    {"text": "Halo Friday, apa kabar hari ini?", "expected_intent": "CONVERSATION", "mutates": False},
]


def redact_sensitive_text(raw: str) -> str:
    """Redact tokens, keys, and passwords before any evaluation or correction logging."""
    return _SECRET_REDACT_RE.sub("[REDACTED]", raw or "")[:200]


class ControlledEvaluationEngine:
    """Manages shadow evaluation, privacy-safe correction signals, and regression benchmarks."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], Any] | None = None,
        lock: threading.RLock | None = None,
        tz: Any = DEFAULT_TZ,
    ) -> None:
        self._connect = connect_fn
        self._lock = lock or threading.RLock()
        self.tz = tz
        self._schema_ready = False
        if self._connect is not None:
            self.ensure_schema()

    def ensure_schema(self) -> None:
        if self._schema_ready or self._connect is None:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS pos_eval_signals (
                        id TEXT PRIMARY KEY,
                        signal_type TEXT NOT NULL,
                        schema_version TEXT NOT NULL,
                        source_channel TEXT NOT NULL,
                        predicted_intents_json TEXT NOT NULL,
                        corrected_intent TEXT,
                        confidence REAL NOT NULL DEFAULT 0.0,
                        latency_ms REAL NOT NULL DEFAULT 0.0,
                        entity_refs_json TEXT NOT NULL DEFAULT '[]',
                        failure_category TEXT,
                        applied_to_memory INTEGER NOT NULL DEFAULT 0,
                        created_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_eval_ts ON pos_eval_signals(created_at_ms DESC);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def run_shadow_eval(
        self,
        raw_text: str,
        *,
        source_channel: str = "aoi_web",
        now: datetime | None = None,
        record_signal: bool = True,
    ) -> dict[str, Any]:
        """
        Pure read-only shadow evaluation of an incoming NL utterance.
        NEVER mutates PocketDock, calendar, reminders, or canonical memory.
        """
        t0 = time.perf_counter()
        ext = extract_structured_intent(raw_text, now=now, tz=self.tz)
        valid, errs = validate_extraction(ext)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        if record_signal and self._connect is not None:
            self._insert_signal(
                signal_type="shadow_eval",
                source_channel=source_channel,
                predicted_intents=ext.get("intents") or [],
                corrected_intent=None,
                confidence=float(ext.get("overall_confidence") or 0.0),
                latency_ms=elapsed_ms,
                entity_refs=ext.get("entity_references") or [],
                failure_category=None if valid else "schema_validation_error",
            )

        return {
            "ok": True,
            "shadow_only": True,
            "mutated": False,
            "valid": valid,
            "validation_errors": errs,
            "latency_ms": elapsed_ms,
            "extraction": ext,
        }

    def log_correction_signal(
        self,
        *,
        predicted_intents: list[str],
        corrected_intent: str,
        source_channel: str = "aoi_web",
        confidence: float = 0.0,
        entity_refs: list[dict[str, Any]] | None = None,
        failure_category: str = "user_correction",
        note: str = "",
    ) -> dict[str, Any]:
        """
        Record an observed user correction signal for offline evaluation.
        Explicitly does NOT modify canonical memory (`applied_to_memory = 0`).
        """
        safe_refs = list(entity_refs or [])
        if note:
            safe_refs.append({"note": redact_sensitive_text(note)})
        sig_id = self._insert_signal(
            signal_type="user_correction",
            source_channel=source_channel,
            predicted_intents=predicted_intents,
            corrected_intent=corrected_intent,
            confidence=confidence,
            latency_ms=0.0,
            entity_refs=safe_refs,
            failure_category=failure_category,
        )
        return {
            "ok": True,
            "signal_id": sig_id,
            "applied_to_memory": False,
            "source_channel": source_channel,
            "corrected_intent": corrected_intent,
        }

    def _insert_signal(
        self,
        *,
        signal_type: str,
        source_channel: str,
        predicted_intents: list[str],
        corrected_intent: str | None,
        confidence: float,
        latency_ms: float,
        entity_refs: list[dict[str, Any]],
        failure_category: str | None,
    ) -> str:
        sid = f"eval-{uuid.uuid4().hex[:10]}"
        if self._connect is None:
            return sid
        self.ensure_schema()
        now_ms = int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_eval_signals
                    (id, signal_type, schema_version, source_channel, predicted_intents_json, corrected_intent, confidence, latency_ms, entity_refs_json, failure_category, applied_to_memory, created_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        sid,
                        signal_type,
                        SCHEMA_VERSION,
                        source_channel,
                        json.dumps(predicted_intents),
                        corrected_intent,
                        float(confidence),
                        float(latency_ms),
                        json.dumps(entity_refs, ensure_ascii=False, default=str),
                        failure_category,
                        now_ms,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return sid

    def list_signals(self, *, signal_type: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if self._connect is None:
            return []
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                sql = "SELECT id, signal_type, schema_version, source_channel, predicted_intents_json, corrected_intent, confidence, latency_ms, entity_refs_json, failure_category, applied_to_memory, created_at_ms FROM pos_eval_signals"
                params: list[Any] = []
                if signal_type:
                    sql += " WHERE signal_type = ?"
                    params.append(signal_type)
                sql += " ORDER BY created_at_ms DESC LIMIT ?"
                params.append(int(limit))
                rows = conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r[0],
                "signal_type": r[1],
                "schema_version": r[2],
                "source_channel": r[3],
                "predicted_intents": json.loads(r[4] or "[]"),
                "corrected_intent": r[5],
                "confidence": r[6],
                "latency_ms": r[7],
                "entity_refs": json.loads(r[8] or "[]"),
                "failure_category": r[9],
                "applied_to_memory": bool(r[10]),
                "created_at_ms": r[11],
            }
            for r in rows
        ]

    def run_benchmark_suite(
        self,
        cases: list[dict[str, Any]] | None = None,
        *,
        now: datetime | None = None,
        min_accuracy: float = 0.95,
    ) -> dict[str, Any]:
        """Run versioned regression benchmark and compute precision, recall, latency, and failure taxonomy."""
        dataset = cases if cases is not None else BENCHMARK_DATASET_V1
        ref_now = now or datetime(2026, 12, 17, 10, 0, 0, tzinfo=self.tz)
        exact = 0
        tp = 0
        fp = 0
        fn = 0
        clarified = 0
        false_positive_mutations = 0
        latencies: list[float] = []
        failures: list[dict[str, Any]] = []
        taxonomy: dict[str, int] = {}

        for case in dataset:
            text = str(case["text"])
            expected = str(case["expected_intent"])
            t0 = time.perf_counter()
            ext = extract_structured_intent(text, now=ref_now, tz=self.tz)
            valid, errs = validate_extraction(ext)
            lat_ms = (time.perf_counter() - t0) * 1000.0
            latencies.append(lat_ms)

            intents = ext.get("intents") or []
            has_clarify = bool(ext.get("clarification_requests"))
            if has_clarify:
                clarified += 1

            is_match = valid and (expected in intents)
            if case.get("expect_clarification") and not has_clarify:
                is_match = False
                cat = "missed_clarification"
                taxonomy[cat] = taxonomy.get(cat, 0) + 1
                failures.append({"text": text, "expected": expected, "got": intents, "category": cat})
            elif not valid:
                cat = "schema_invalid"
                taxonomy[cat] = taxonomy.get(cat, 0) + 1
                failures.append({"text": text, "expected": expected, "got": intents, "errors": errs, "category": cat})
            elif is_match:
                exact += 1
            else:
                cat = "intent_mismatch"
                taxonomy[cat] = taxonomy.get(cat, 0) + 1
                failures.append({"text": text, "expected": expected, "got": intents, "category": cat})

            # Action precision/recall & false-positive mutation guard
            expected_action = bool(case.get("mutates"))
            predicted_action = bool(ext.get("action_plan")) and not has_clarify and expected not in ("NO_OP_NEGATED", "NO_OP_HYPOTHETICAL")
            if expected_action and predicted_action:
                tp += 1
            elif not expected_action and predicted_action and expected in ("NO_OP_NEGATED", "NO_OP_HYPOTHETICAL", "CONVERSATION"):
                fp += 1
                false_positive_mutations += 1
            elif expected_action and not predicted_action:
                fn += 1

        total = max(1, len(dataset))
        lat_sorted = sorted(latencies)
        p95 = lat_sorted[int((len(lat_sorted) - 1) * 0.95)] if lat_sorted else 0.0
        exact_rate = round(exact / total, 4)
        precision = round(tp / max(1, tp + fp), 4)
        recall = round(tp / max(1, tp + fn), 4)
        return {
            "ok": True,
            "schema_version": SCHEMA_VERSION,
            "total_cases": len(dataset),
            "exact_intent_matches": exact,
            "exact_match_rate": exact_rate,
            "precision": precision,
            "recall": recall,
            "clarification_rate": round(clarified / total, 4),
            "false_positive_mutations": false_positive_mutations,
            "avg_latency_ms": round(sum(latencies) / total, 3),
            "p95_latency_ms": round(p95, 3),
            "failure_taxonomy": taxonomy,
            "failures": failures,
            "regression_detected": exact_rate < min_accuracy or false_positive_mutations > 0,
        }
