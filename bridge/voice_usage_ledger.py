"""Persistent Provider-Aware Voice TTS Usage Ledger for AOI / Friday.

Reuses the existing ``memory/token_usage.db`` SQLite database (WAL mode — zero duplicate DBs).

Accounting invariants:
- Every TTS request (live, cached, completed, interrupted, cancelled, or failed) gets an
  independent record keyed by ``request_id``.
- Clearly separates:
    1. Text input tokens submitted to Gemini (`input_token_count`, `input_text_token_count`)
    2. Audio output tokens reported by Gemini (`output_audio_token_count`)
    3. Generated audio duration (`generated_audio_duration_ms`)
    4. Audio actually played (`played_audio_duration_ms`)
    5. Audio generated but discarded (`discarded_audio_duration_ms`)
    6. Estimated vs provider-confirmed billing (`estimated_cost_usd` vs `confirmed_cost_usd`)
- NEVER equates played duration with billed duration.
- NEVER fabricates billing numbers when pricing or provider metadata is unavailable.
- NEVER logs or stores raw API keys or sensitive user content (masks sensitive input previews).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))

_SENSITIVE_PREVIEW_RE = re.compile(
    r"(?:AIza[0-9A-Za-z_-]{12,}|AQ\.[0-9A-Za-z_-]{12,}|sk-[0-9A-Za-z]{12,}|ghp_[0-9A-Za-z]{12,}"
    r"|\b(?:password|passcode|otp|pin\s+code|api\s*key|secret\s+key|bearer\s+token|cvv|card\s+number)\b)",
    re.I,
)


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today_wib() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d")


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = int(value)
        return v if v >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
        return v if v >= 0.0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def pcm_bytes_to_duration_ms(byte_count: int, sample_rate: int = 24000, channels: int = 1) -> int:
    """Convert raw 16-bit PCM byte length to exact audio duration in milliseconds."""
    if byte_count <= 0 or sample_rate <= 0 or channels <= 0:
        return 0
    bytes_per_sec = sample_rate * 2 * channels
    return max(0, int(round((byte_count / bytes_per_sec) * 1000.0)))


def extract_gemini_tts_usage(usage_metadata: dict[str, Any] | None) -> dict[str, int | None]:
    """Parse Gemini `usageMetadata` cleanly, distinguishing text input vs audio output tokens.

    Verified against live Gemini TTS SSE output:
      promptTokenCount: total input tokens (text + voice audio conditioning)
      promptTokensDetails: [{"modality": "TEXT", "tokenCount": ...}, {"modality": "AUDIO", ...}]
      candidatesTokenCount / candidatesTokensDetails[AUDIO]: generated audio output tokens
      totalTokenCount: total tokens reported by Gemini
    """
    if not isinstance(usage_metadata, dict):
        return {
            "input_token_count": None,
            "input_text_token_count": None,
            "output_audio_token_count": None,
            "total_token_count": None,
        }

    prompt_total = _int_or_none(usage_metadata.get("promptTokenCount"))
    cand_total = _int_or_none(usage_metadata.get("candidatesTokenCount"))
    total_tokens = _int_or_none(usage_metadata.get("totalTokenCount"))

    input_text_tokens: int | None = None
    for item in usage_metadata.get("promptTokensDetails") or []:
        if isinstance(item, dict) and str(item.get("modality", "")).upper() == "TEXT":
            input_text_tokens = _int_or_none(item.get("tokenCount"))
            break

    output_audio_tokens: int | None = None
    for item in usage_metadata.get("candidatesTokensDetails") or []:
        if isinstance(item, dict) and str(item.get("modality", "")).upper() == "AUDIO":
            output_audio_tokens = _int_or_none(item.get("tokenCount"))
            break
    if output_audio_tokens is None:
        output_audio_tokens = cand_total

    if total_tokens is None and prompt_total is not None and output_audio_tokens is not None:
        total_tokens = prompt_total + output_audio_tokens

    return {
        "input_token_count": prompt_total,
        "input_text_token_count": input_text_tokens if input_text_tokens is not None else prompt_total,
        "output_audio_token_count": output_audio_tokens,
        "total_token_count": total_tokens,
    }


def _load_voice_pricing() -> dict[str, dict[str, float]]:
    """Load optional explicit per-model USD/1M token pricing from FRIDAY_VOICE_PRICING_JSON or FRIDAY_MODEL_PRICING_JSON."""
    out: dict[str, dict[str, float]] = {}
    for env_key in ("FRIDAY_MODEL_PRICING_JSON", "FRIDAY_VOICE_PRICING_JSON"):
        raw = os.getenv(env_key, "").strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(parsed, dict):
            continue
        for model_key, rates in parsed.items():
            if not isinstance(rates, dict):
                continue
            inp = _float_or_none(rates.get("input_per_1m"))
            out_audio = _float_or_none(rates.get("output_audio_per_1m"))
            if out_audio is None:
                out_audio = _float_or_none(rates.get("output_per_1m"))
            if inp is None or out_audio is None:
                continue
            out[str(model_key).strip().lower()] = {
                "input_per_1m": inp,
                "output_audio_per_1m": out_audio,
            }
    return out


def compute_voice_estimated_cost(
    *,
    model_id: str,
    input_tokens: int | None,
    output_audio_tokens: int | None,
    cache_hit: bool,
    pricing_override: dict[str, dict[str, float]] | None = None,
) -> tuple[float | None, str]:
    """Compute estimated cost ONLY from explicitly configured rates or cache hits.

    Never fabricates dollar figures when provider pricing is unknown/unconfigured.
    """
    if cache_hit:
        return 0.0, "cached_zero_api"
    if input_tokens is None and output_audio_tokens is None:
        return None, "unavailable"
    rates_map = pricing_override if pricing_override is not None else _load_voice_pricing()
    rates = rates_map.get((model_id or "").strip().lower())
    if not rates:
        return None, "unpriced_provider_tokens"
    in_tok = input_tokens or 0
    out_tok = output_audio_tokens or 0
    est = ((in_tok * rates["input_per_1m"]) + (out_tok * rates["output_audio_per_1m"])) / 1_000_000.0
    return round(est, 6), "estimated_from_configured_rates"


def sanitize_input_preview(text: str, max_len: int = 200) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return ""
    if _SENSITIVE_PREVIEW_RE.search(clean):
        return "[REDACTED_SENSITIVE]"
    return clean[:max_len]


def default_voice_ledger_db_path() -> Path:
    """Resolve the existing AOI token_usage.db path (zero second database)."""
    override = os.getenv("FRIDAY_VOICE_LEDGER_DB", "").strip()
    if override:
        return Path(override)
    if os.getenv("PYTEST_CURRENT_TEST"):
        import tempfile

        return Path(tempfile.gettempdir()) / f"friday-voice-ledger-pytest-{os.getpid()}.db"
    for env_key in ("OPENCLAW_WORKSPACE_DIR", "AOI_WORKSPACE_DIR", "WORKSPACE_DIR"):
        ws = os.getenv(env_key, "").strip()
        if ws:
            return Path(ws) / "memory" / "token_usage.db"
    repo_root = Path(__file__).resolve().parents[1]
    return repo_root / "memory" / "token_usage.db"


class VoiceUsageLedger:
    """Thread-safe persistent per-request Gemini TTS usage & cost accounting ledger."""

    def __init__(self, db_path: Path | str | None = None, *, auto_init: bool = True) -> None:
        self.db_path = Path(db_path) if db_path else default_voice_ledger_db_path()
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
                    CREATE TABLE IF NOT EXISTS voice_tts_usage_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        request_id TEXT UNIQUE NOT NULL,
                        conversation_id TEXT,
                        turn_id TEXT,
                        response_id TEXT,
                        client_id TEXT,
                        surface TEXT,
                        provider TEXT NOT NULL DEFAULT 'gemini',
                        model_id TEXT NOT NULL,
                        voice_id TEXT NOT NULL DEFAULT 'gemini:Aoede',
                        project_id TEXT,
                        credential_reference TEXT,
                        input_text TEXT,
                        input_char_count INTEGER NOT NULL DEFAULT 0,
                        input_token_count INTEGER,
                        input_text_token_count INTEGER,
                        output_audio_token_count INTEGER,
                        total_token_count INTEGER,
                        usage_source TEXT NOT NULL DEFAULT 'unavailable',
                        usage_metadata_json TEXT,
                        generation_started_at TEXT,
                        generation_finished_at TEXT,
                        playback_started_at TEXT,
                        playback_finished_at TEXT,
                        cancelled_at TEXT,
                        cancel_reason TEXT,
                        ttfa_ms REAL,
                        generation_duration_ms REAL,
                        generated_audio_duration_ms INTEGER NOT NULL DEFAULT 0,
                        played_audio_duration_ms INTEGER NOT NULL DEFAULT 0,
                        discarded_audio_duration_ms INTEGER NOT NULL DEFAULT 0,
                        cache_hit INTEGER NOT NULL DEFAULT 0,
                        cache_layer TEXT NOT NULL DEFAULT 'miss',
                        request_status TEXT NOT NULL DEFAULT 'generating',
                        estimated_cost_usd REAL,
                        confirmed_cost_usd REAL,
                        cost_status TEXT NOT NULL DEFAULT 'unavailable',
                        date_wib TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_voice_usage_date ON voice_tts_usage_events(date_wib);
                    CREATE INDEX IF NOT EXISTS idx_voice_usage_response ON voice_tts_usage_events(response_id);
                    CREATE INDEX IF NOT EXISTS idx_voice_usage_model ON voice_tts_usage_events(model_id);
                    CREATE INDEX IF NOT EXISTS idx_voice_usage_project ON voice_tts_usage_events(project_id);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def new_request_id(self) -> str:
        return f"vreq-{uuid.uuid4().hex[:10]}"

    def record_start(
        self,
        *,
        request_id: str,
        model_id: str,
        voice_id: str = "gemini:Aoede",
        provider: str = "gemini",
        project_id: str = "",
        credential_reference: str = "",
        input_text: str = "",
        conversation_id: str = "",
        turn_id: str = "",
        response_id: str = "",
        client_id: str = "",
        surface: str = "",
    ) -> str:
        self.ensure_schema()
        now_iso = _utc_iso_now()
        today = _today_wib()
        preview = sanitize_input_preview(input_text)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO voice_tts_usage_events (
                        request_id, conversation_id, turn_id, response_id, client_id, surface,
                        provider, model_id, voice_id, project_id, credential_reference,
                        input_text, input_char_count, generation_started_at, request_status,
                        cache_hit, cache_layer, date_wib, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'generating', 0, 'miss', ?, ?)
                    """,
                    (
                        request_id,
                        conversation_id or None,
                        turn_id or None,
                        response_id or None,
                        client_id or None,
                        surface or None,
                        provider,
                        model_id,
                        voice_id,
                        project_id or None,
                        credential_reference or None,
                        preview,
                        len(input_text or ""),
                        now_iso,
                        today,
                        now_iso,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return request_id

    def record_cache_hit(
        self,
        *,
        request_id: str,
        model_id: str,
        cache_layer: str,
        generated_audio_duration_ms: int,
        voice_id: str = "gemini:Aoede",
        provider: str = "gemini",
        project_id: str = "",
        credential_reference: str = "",
        input_text: str = "",
        conversation_id: str = "",
        turn_id: str = "",
        response_id: str = "",
        client_id: str = "",
        surface: str = "",
    ) -> str:
        self.ensure_schema()
        now_iso = _utc_iso_now()
        today = _today_wib()
        preview = sanitize_input_preview(input_text)
        dur = max(0, int(generated_audio_duration_ms))
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO voice_tts_usage_events (
                        request_id, conversation_id, turn_id, response_id, client_id, surface,
                        provider, model_id, voice_id, project_id, credential_reference,
                        input_text, input_char_count, input_token_count, input_text_token_count,
                        output_audio_token_count, total_token_count, usage_source,
                        generation_started_at, generation_finished_at, ttfa_ms, generation_duration_ms,
                        generated_audio_duration_ms, played_audio_duration_ms, discarded_audio_duration_ms,
                        cache_hit, cache_layer, request_status, estimated_cost_usd, confirmed_cost_usd,
                        cost_status, date_wib, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 'cached_zero_api',
                              ?, ?, 0.0, 0.0, ?, 0, 0, 1, ?, 'cached', 0.0, 0.0, 'cached_zero_api', ?, ?)
                    """,
                    (
                        request_id,
                        conversation_id or None,
                        turn_id or None,
                        response_id or None,
                        client_id or None,
                        surface or None,
                        provider,
                        model_id,
                        voice_id,
                        project_id or None,
                        credential_reference or None,
                        preview,
                        len(input_text or ""),
                        now_iso,
                        now_iso,
                        dur,
                        cache_layer,
                        today,
                        now_iso,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return request_id

    def finalize_generation(
        self,
        *,
        request_id: str,
        status: str,  # completed | interrupted | cancelled | failed
        model_id: str | None = None,
        generated_audio_duration_ms: int = 0,
        ttfa_ms: float | None = None,
        generation_duration_ms: float | None = None,
        usage_metadata: dict[str, Any] | None = None,
        cancel_reason: str | None = None,
        pricing_override: dict[str, dict[str, float]] | None = None,
    ) -> dict[str, Any]:
        """Finalize generation metrics while faithfully preserving provider usageMetadata even on cancel."""
        self.ensure_schema()
        now_iso = _utc_iso_now()
        parsed = extract_gemini_tts_usage(usage_metadata)
        has_provider_tokens = (
            parsed["input_token_count"] is not None
            or parsed["output_audio_token_count"] is not None
        )
        is_cancelled = status in {"interrupted", "cancelled"}

        if has_provider_tokens:
            usage_source = "provider_partial_before_cancel" if is_cancelled else "provider_reported"
        elif generated_audio_duration_ms > 0:
            # Conservative audio-token estimate (~25 audio tokens/sec = 1 token per 40ms PCM) ONLY marked as estimated!
            parsed["output_audio_token_count"] = max(1, int(round(generated_audio_duration_ms / 40.0)))
            usage_source = "estimated"
        else:
            usage_source = "unavailable"

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT model_id, played_audio_duration_ms, input_char_count FROM voice_tts_usage_events WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                eff_model = model_id or (str(row["model_id"]) if row else "gemini-3.8-flash-lite-tts")
                played_ms = int(row["played_audio_duration_ms"]) if row else 0
                if not has_provider_tokens and usage_source == "estimated" and row:
                    chars = int(row["input_char_count"] or 0)
                    if chars > 0:
                        parsed["input_text_token_count"] = max(1, int(round(chars / 4.0)))
                        parsed["input_token_count"] = parsed["input_text_token_count"]
                        parsed["total_token_count"] = (parsed["input_token_count"] or 0) + (
                            parsed["output_audio_token_count"] or 0
                        )

                gen_ms = max(0, int(generated_audio_duration_ms))
                discarded_ms = max(0, gen_ms - played_ms) if is_cancelled else 0
                est_cost, cost_status = compute_voice_estimated_cost(
                    model_id=eff_model,
                    input_tokens=parsed["input_token_count"],
                    output_audio_tokens=parsed["output_audio_token_count"],
                    cache_hit=False,
                    pricing_override=pricing_override,
                )
                meta_json = json.dumps(usage_metadata, ensure_ascii=False) if isinstance(usage_metadata, dict) else None

                conn.execute(
                    """
                    UPDATE voice_tts_usage_events
                    SET model_id = ?,
                        input_token_count = COALESCE(?, input_token_count),
                        input_text_token_count = COALESCE(?, input_text_token_count),
                        output_audio_token_count = COALESCE(?, output_audio_token_count),
                        total_token_count = COALESCE(?, total_token_count),
                        usage_source = ?,
                        usage_metadata_json = COALESCE(?, usage_metadata_json),
                        generation_finished_at = ?,
                        cancelled_at = CASE WHEN ? THEN COALESCE(cancelled_at, ?) ELSE cancelled_at END,
                        cancel_reason = COALESCE(?, cancel_reason),
                        ttfa_ms = COALESCE(?, ttfa_ms),
                        generation_duration_ms = COALESCE(?, generation_duration_ms),
                        generated_audio_duration_ms = MAX(generated_audio_duration_ms, ?),
                        discarded_audio_duration_ms = ?,
                        request_status = ?,
                        estimated_cost_usd = ?,
                        confirmed_cost_usd = NULL,
                        cost_status = ?
                    WHERE request_id = ?
                    """,
                    (
                        eff_model,
                        parsed["input_token_count"],
                        parsed["input_text_token_count"],
                        parsed["output_audio_token_count"],
                        parsed["total_token_count"],
                        usage_source,
                        meta_json,
                        now_iso,
                        1 if is_cancelled else 0,
                        now_iso,
                        cancel_reason,
                        ttfa_ms,
                        generation_duration_ms,
                        gen_ms,
                        discarded_ms,
                        status,
                        est_cost,
                        cost_status,
                        request_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "request_id": request_id,
            "status": status,
            "usage_source": usage_source,
            "input_token_count": parsed["input_token_count"],
            "output_audio_token_count": parsed["output_audio_token_count"],
            "generated_audio_duration_ms": generated_audio_duration_ms,
            "estimated_cost_usd": est_cost,
            "cost_status": cost_status,
        }

    def update_playback_metrics(
        self,
        *,
        request_id: str = "",
        response_id: str = "",
        state: str = "",
        played_audio_duration_ms: int | None = None,
        cancel_reason: str | None = None,
    ) -> dict[str, Any] | None:
        """Update playback timestamps and actual played vs discarded audio duration on a ledger record."""
        self.ensure_schema()
        rid = (request_id or "").strip()
        resp_id = (response_id or "").strip()
        if not rid and not resp_id:
            return None
        now_iso = _utc_iso_now()
        st = (state or "").strip().lower()

        with self._lock:
            conn = self._connect()
            try:
                if rid:
                    row = conn.execute(
                        "SELECT * FROM voice_tts_usage_events WHERE request_id = ?",
                        (rid,),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT * FROM voice_tts_usage_events WHERE response_id = ? ORDER BY id DESC LIMIT 1",
                        (resp_id,),
                    ).fetchone()
                if not row:
                    return None

                target_rid = str(row["request_id"])
                gen_ms = int(row["generated_audio_duration_ms"] or 0)
                cur_played = int(row["played_audio_duration_ms"] or 0)
                new_played = cur_played
                if played_audio_duration_ms is not None:
                    new_played = max(cur_played, max(0, int(played_audio_duration_ms)))
                elif st == "completed" and gen_ms > 0:
                    new_played = gen_ms
                if gen_ms > 0:
                    new_played = min(new_played, gen_ms)
                discarded_ms = max(0, gen_ms - new_played)

                pb_started = row["playback_started_at"]
                pb_finished = row["playback_finished_at"]
                cancelled_at = row["cancelled_at"]
                req_status = str(row["request_status"] or "completed")

                if st == "started" and not pb_started:
                    pb_started = now_iso
                elif st == "completed":
                    if not pb_started:
                        pb_started = now_iso
                    pb_finished = now_iso
                    if req_status not in {"cached", "interrupted", "cancelled"}:
                        req_status = "completed"
                elif st in {"cancelled", "barge_in", "interrupted"}:
                    pb_finished = now_iso
                    cancelled_at = cancelled_at or now_iso
                    req_status = "interrupted" if st in {"barge_in", "interrupted"} else "cancelled"

                conn.execute(
                    """
                    UPDATE voice_tts_usage_events
                    SET playback_started_at = ?,
                        playback_finished_at = ?,
                        cancelled_at = ?,
                        cancel_reason = COALESCE(?, cancel_reason),
                        played_audio_duration_ms = ?,
                        discarded_audio_duration_ms = ?,
                        request_status = ?
                    WHERE request_id = ?
                    """,
                    (
                        pb_started,
                        pb_finished,
                        cancelled_at,
                        cancel_reason,
                        new_played,
                        discarded_ms,
                        req_status,
                        target_rid,
                    ),
                )
                conn.commit()
                return {
                    "request_id": target_rid,
                    "generated_audio_duration_ms": gen_ms,
                    "played_audio_duration_ms": new_played,
                    "discarded_audio_duration_ms": discarded_ms,
                    "request_status": req_status,
                }
            finally:
                conn.close()

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM voice_tts_usage_events WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                return self._format_row(row) if row else None
            finally:
                conn.close()

    @staticmethod
    def _format_row(row: sqlite3.Row) -> dict[str, Any]:
        meta = None
        if row["usage_metadata_json"]:
            try:
                meta = json.loads(row["usage_metadata_json"])
            except Exception:
                meta = None
        return {
            "id": int(row["id"]),
            "request_id": row["request_id"],
            "conversation_id": row["conversation_id"],
            "turn_id": row["turn_id"],
            "response_id": row["response_id"],
            "client_id": row["client_id"],
            "surface": row["surface"],
            "provider": row["provider"],
            "model_id": row["model_id"],
            "voice_id": row["voice_id"],
            "project_id": row["project_id"],
            "credential_reference": row["credential_reference"],
            "input_text": row["input_text"],
            "input_char_count": int(row["input_char_count"] or 0),
            "input_token_count": row["input_token_count"],
            "input_text_token_count": row["input_text_token_count"],
            "output_audio_token_count": row["output_audio_token_count"],
            "total_token_count": row["total_token_count"],
            "usage_source": row["usage_source"],
            "usage_metadata": meta,
            "generation_started_at": row["generation_started_at"],
            "generation_finished_at": row["generation_finished_at"],
            "playback_started_at": row["playback_started_at"],
            "playback_finished_at": row["playback_finished_at"],
            "cancelled_at": row["cancelled_at"],
            "cancel_reason": row["cancel_reason"],
            "ttfa_ms": row["ttfa_ms"],
            "generation_duration_ms": row["generation_duration_ms"],
            "generated_audio_duration_ms": int(row["generated_audio_duration_ms"] or 0),
            "played_audio_duration_ms": int(row["played_audio_duration_ms"] or 0),
            "discarded_audio_duration_ms": int(row["discarded_audio_duration_ms"] or 0),
            "cache_hit": bool(row["cache_hit"]),
            "cache_layer": row["cache_layer"],
            "request_status": row["request_status"],
            "estimated_cost_usd": row["estimated_cost_usd"],
            "confirmed_cost_usd": row["confirmed_cost_usd"],
            "cost_status": row["cost_status"],
            "date_wib": row["date_wib"],
            "created_at": row["created_at"],
        }

    def summary_and_recent(self, *, date_wib: str | None = None, limit: int = 20) -> dict[str, Any]:
        """Return measured daily rollup, by-model, by-project, and recent per-request details."""
        self.ensure_schema()
        day = date_wib or _today_wib()
        lim = max(1, min(100, int(limit)))

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM voice_tts_usage_events WHERE date_wib = ? ORDER BY id DESC",
                    (day,),
                ).fetchall()
                recent_rows = conn.execute(
                    "SELECT * FROM voice_tts_usage_events ORDER BY id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            finally:
                conn.close()

        total_reqs = len(rows)
        api_reqs = sum(1 for r in rows if not r["cache_hit"])
        cache_hits = sum(1 for r in rows if r["cache_hit"])
        cancelled_reqs = sum(1 for r in rows if r["request_status"] in {"cancelled", "interrupted"})
        failed_reqs = sum(1 for r in rows if r["request_status"] == "failed")

        input_tokens = sum(int(r["input_token_count"] or 0) for r in rows)
        input_text_tokens = sum(int(r["input_text_token_count"] or 0) for r in rows)
        output_audio_tokens = sum(int(r["output_audio_token_count"] or 0) for r in rows)
        gen_ms_sum = sum(int(r["generated_audio_duration_ms"] or 0) for r in rows)
        played_ms_sum = sum(int(r["played_audio_duration_ms"] or 0) for r in rows)
        discarded_ms_sum = sum(int(r["discarded_audio_duration_ms"] or 0) for r in rows)

        ttfa_vals = [float(r["ttfa_ms"]) for r in rows if r["ttfa_ms"] is not None and not r["cache_hit"]]
        gen_dur_vals = [
            float(r["generation_duration_ms"])
            for r in rows
            if r["generation_duration_ms"] is not None and not r["cache_hit"]
        ]
        spoken_vals = [int(r["played_audio_duration_ms"] or 0) for r in rows if int(r["played_audio_duration_ms"] or 0) > 0]

        est_costs = [float(r["estimated_cost_usd"]) for r in rows if r["estimated_cost_usd"] is not None]
        conf_costs = [float(r["confirmed_cost_usd"]) for r in rows if r["confirmed_cost_usd"] is not None]
        unpriced_api = sum(1 for r in rows if not r["cache_hit"] and r["estimated_cost_usd"] is None)

        by_model: dict[str, dict[str, Any]] = {}
        by_project: dict[str, dict[str, Any]] = {}
        for r in rows:
            m = str(r["model_id"] or "unknown")
            bm = by_model.setdefault(
                m,
                {
                    "model_id": m,
                    "requests": 0,
                    "api_requests": 0,
                    "cache_hits": 0,
                    "cancelled": 0,
                    "input_tokens": 0,
                    "output_audio_tokens": 0,
                    "generated_audio_ms": 0,
                    "discarded_audio_ms": 0,
                },
            )
            bm["requests"] += 1
            bm["cache_hits" if r["cache_hit"] else "api_requests"] += 1
            if r["request_status"] in {"cancelled", "interrupted"}:
                bm["cancelled"] += 1
            bm["input_tokens"] += int(r["input_token_count"] or 0)
            bm["output_audio_tokens"] += int(r["output_audio_token_count"] or 0)
            bm["generated_audio_ms"] += int(r["generated_audio_duration_ms"] or 0)
            bm["discarded_audio_ms"] += int(r["discarded_audio_duration_ms"] or 0)

            p = str(r["project_id"] or "unassigned")
            bp = by_project.setdefault(
                p,
                {
                    "project_id": p,
                    "requests": 0,
                    "api_requests": 0,
                    "cache_hits": 0,
                    "cancelled": 0,
                    "input_tokens": 0,
                    "output_audio_tokens": 0,
                    "generated_audio_ms": 0,
                    "discarded_audio_ms": 0,
                },
            )
            bp["requests"] += 1
            bp["cache_hits" if r["cache_hit"] else "api_requests"] += 1
            if r["request_status"] in {"cancelled", "interrupted"}:
                bp["cancelled"] += 1
            bp["input_tokens"] += int(r["input_token_count"] or 0)
            bp["output_audio_tokens"] += int(r["output_audio_token_count"] or 0)
            bp["generated_audio_ms"] += int(r["generated_audio_duration_ms"] or 0)
            bp["discarded_audio_ms"] += int(r["discarded_audio_duration_ms"] or 0)

        cache_hit_rate = round((cache_hits / total_reqs) * 100.0, 1) if total_reqs > 0 else 0.0
        return {
            "ok": True,
            "date_wib": day,
            "db_path": str(self.db_path),
            "daily": {
                "requests_total": total_reqs,
                "api_requests": api_reqs,
                "cache_hits": cache_hits,
                "cache_hit_rate_pct": cache_hit_rate,
                "cancelled_requests": cancelled_reqs,
                "failed_requests": failed_reqs,
                "input_tokens": input_tokens,
                "input_text_tokens": input_text_tokens,
                "output_audio_tokens": output_audio_tokens,
                "generated_audio_ms": gen_ms_sum,
                "played_audio_ms": played_ms_sum,
                "discarded_audio_ms": discarded_ms_sum,
                "avg_spoken_duration_ms": round(sum(spoken_vals) / len(spoken_vals), 1) if spoken_vals else None,
                "avg_generation_duration_ms": round(sum(gen_dur_vals) / len(gen_dur_vals), 1) if gen_dur_vals else None,
                "avg_ttfa_ms": round(sum(ttfa_vals) / len(ttfa_vals), 1) if ttfa_vals else None,
                "estimated_cost_usd": round(sum(est_costs), 6) if (est_costs and unpriced_api == 0) else (0.0 if api_reqs == 0 and total_reqs > 0 else None),
                "confirmed_cost_usd": round(sum(conf_costs), 6) if (conf_costs and api_reqs == 0) else None,
                "cost_note": (
                    "All requests served from local cache ($0 API)."
                    if total_reqs > 0 and api_reqs == 0
                    else (
                        "Provider token counts recorded; configure FRIDAY_VOICE_PRICING_JSON for USD estimates."
                        if unpriced_api > 0
                        else "Estimated from configured rates (not provider-invoiced billing)."
                    )
                ),
            },
            "by_model": list(by_model.values()),
            "by_project": list(by_project.values()),
            "recent_requests": [self._format_row(r) for r in recent_rows],
        }


VOICE_USAGE_LEDGER = VoiceUsageLedger(auto_init=False)
