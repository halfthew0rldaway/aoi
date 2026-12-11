"""Persistent SQLite Token Usage Ledger for AOI / Friday.

Domain module in ``bridge/`` (must NEVER import ``friday_api`` or ``api.*``).

Accounting guarantees:
- Persists turn-level usage across restarts in ``memory/token_usage.db`` (WAL mode).
- Never double-counts cached input tokens: ``uncached_prompt_tokens = max(0, prompt_tokens - cached_tokens)``.
- Never assumes cached tokens are free.
- Tracks ``reasoning_tokens`` separately as a subset of ``completion_tokens`` (never double-counted into ``total_tokens``).
- Distinguishes ``provider_reported`` vs ``estimated`` vs ``unavailable`` usage transparently.
- Computes ``cost_usd`` ONLY when explicit per-model pricing is known/configured; never fabricates billing.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _now_wib() -> datetime:
    return datetime.now(WIB)


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None


def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0.0 else None


def _load_configured_pricing() -> dict[str, dict[str, float]]:
    """Load optional exact per-model USD/1M token pricing from FRIDAY_MODEL_PRICING_JSON."""
    raw = os.getenv("FRIDAY_MODEL_PRICING_JSON", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return {}
        out: dict[str, dict[str, float]] = {}
        for model_key, rates in parsed.items():
            if not isinstance(rates, dict):
                continue
            inp = _float_or_none(rates.get("input_per_1m"))
            outp = _float_or_none(rates.get("output_per_1m"))
            if inp is None or outp is None:
                continue
            cached = _float_or_none(rates.get("cached_input_per_1m"))
            entry: dict[str, float] = {"input_per_1m": inp, "output_per_1m": outp}
            if cached is not None:
                entry["cached_input_per_1m"] = cached
            out[str(model_key).strip().lower()] = entry
        return out
    except (json.JSONDecodeError, ValueError):
        return {}


def compute_exact_cost_usd(
    *,
    model: str | None,
    prompt_tokens: int | None,
    cached_tokens: int | None,
    completion_tokens: int | None,
    pricing_override: dict[str, dict[str, float]] | None = None,
) -> tuple[float | None, str]:
    """Compute exact cost ONLY when pricing for the model is explicitly configured.

    Never assumes cached tokens are free: if ``cached_tokens > 0`` and the model
    has no explicit ``cached_input_per_1m`` rate, falls back to ``unavailable``
    rather than guessing a discount or assuming $0.
    """
    if not model or prompt_tokens is None or completion_tokens is None:
        return None, "unavailable"
    rates_map = pricing_override if pricing_override is not None else _load_configured_pricing()
    rates = rates_map.get(model.strip().lower())
    if not rates:
        return None, "unavailable"
    cached = cached_tokens or 0
    uncached = max(0, prompt_tokens - cached)
    if cached > 0 and "cached_input_per_1m" not in rates:
        return None, "unavailable"
    cached_rate = rates.get("cached_input_per_1m", rates["input_per_1m"])
    cost = (
        (uncached * rates["input_per_1m"])
        + (cached * cached_rate)
        + (completion_tokens * rates["output_per_1m"])
    ) / 1_000_000.0
    return round(cost, 6), "known"


def normalize_usage_payload(
    raw_usage: dict[str, Any] | None,
    *,
    model: str | None = None,
    provider: str | None = None,
    tool_calls: int | None = None,
    tool_rounds: int | None = None,
    latency_ms: int | None = None,
    usage_source: str | None = None,
    pricing_override: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Normalize a provider usage dict without double-counting cached or reasoning tokens."""
    u = raw_usage if isinstance(raw_usage, dict) else {}

    prompt = _int_or_none(u.get("prompt_tokens"))
    if prompt is None:
        prompt = _int_or_none(u.get("input_tokens"))

    completion = _int_or_none(u.get("completion_tokens"))
    if completion is None:
        completion = _int_or_none(u.get("output_tokens"))
    if completion is None:
        completion = _int_or_none(u.get("output_tokens_used"))

    cached = _int_or_none(u.get("cached_tokens"))
    if cached is None:
        p_details = u.get("prompt_tokens_details")
        if isinstance(p_details, dict):
            cached = _int_or_none(p_details.get("cached_tokens"))
    if cached is None:
        cached = _int_or_none(u.get("cache_read_input_tokens"))

    uncached = _int_or_none(u.get("uncached_prompt_tokens"))
    if prompt is not None and cached is not None:
        cached = min(cached, prompt)
        uncached = max(0, prompt - cached)
    elif prompt is not None and uncached is None:
        uncached = prompt

    reasoning = _int_or_none(u.get("reasoning_tokens"))
    if reasoning is None:
        c_details = u.get("completion_tokens_details")
        if isinstance(c_details, dict):
            reasoning = _int_or_none(c_details.get("reasoning_tokens"))

    total = _int_or_none(u.get("total_tokens"))
    if total is None and prompt is not None and completion is not None:
        # Reasoning tokens are a subset of completion_tokens (OpenAI/DeepSeek convention); never add twice
        total = prompt + completion

    inferred_source = usage_source or str(u.get("usage_source") or "").strip()
    if not inferred_source:
        inferred_source = "provider_reported" if (prompt is not None or completion is not None) else "unavailable"

    cost_usd, cost_status = compute_exact_cost_usd(
        model=model,
        prompt_tokens=prompt,
        cached_tokens=cached,
        completion_tokens=completion,
        pricing_override=pricing_override,
    )

    m_calls = _int_or_none(u.get("model_calls"))
    t_calls = tool_calls if tool_calls is not None else _int_or_none(u.get("tool_calls"))
    t_rounds = tool_rounds if tool_rounds is not None else _int_or_none(u.get("tool_rounds"))

    return {
        "prompt_tokens": prompt,
        "cached_tokens": cached,
        "uncached_prompt_tokens": uncached,
        "completion_tokens": completion,
        "reasoning_tokens": reasoning,
        "total_tokens": total,
        "model_calls": m_calls if m_calls is not None else 0,
        "tool_calls": t_calls if t_calls is not None else 0,
        "tool_rounds": t_rounds if t_rounds is not None else 0,
        "latency_ms": latency_ms if latency_ms is not None else _int_or_none(u.get("latency_ms")),
        "model": model or str(u.get("model") or "") or None,
        "provider": provider or str(u.get("provider") or "") or None,
        "usage_source": inferred_source,
        "cost_usd": cost_usd,
        "cost_status": cost_status,
    }


class TokenUsageLedger:
    """Thread-safe persistent SQLite ledger for chat, regenerated, delegated, and background LLM usage."""

    def __init__(self, workspace_dir: Path | str, auto_init: bool = True) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.db_path = self.workspace_dir / "memory" / "token_usage.db"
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
                    CREATE TABLE IF NOT EXISTS token_usage_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id TEXT UNIQUE NOT NULL,
                        created_at TEXT NOT NULL,
                        date_wib TEXT NOT NULL,
                        month_wib TEXT NOT NULL,
                        thread_id TEXT,
                        turn_id TEXT,
                        source TEXT NOT NULL,
                        provider TEXT,
                        model TEXT,
                        usage_source TEXT NOT NULL,
                        prompt_tokens INTEGER NOT NULL DEFAULT 0,
                        cached_tokens INTEGER NOT NULL DEFAULT 0,
                        uncached_prompt_tokens INTEGER NOT NULL DEFAULT 0,
                        completion_tokens INTEGER NOT NULL DEFAULT 0,
                        reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                        total_tokens INTEGER NOT NULL DEFAULT 0,
                        model_calls INTEGER NOT NULL DEFAULT 0,
                        tool_calls INTEGER NOT NULL DEFAULT 0,
                        tool_rounds INTEGER NOT NULL DEFAULT 0,
                        latency_ms INTEGER NOT NULL DEFAULT 0,
                        cost_usd REAL,
                        cost_status TEXT NOT NULL DEFAULT 'unavailable',
                        meta_json TEXT NOT NULL DEFAULT '{}'
                    );
                    CREATE INDEX IF NOT EXISTS idx_token_usage_date ON token_usage_events(date_wib);
                    CREATE INDEX IF NOT EXISTS idx_token_usage_month ON token_usage_events(month_wib);
                    CREATE INDEX IF NOT EXISTS idx_token_usage_thread ON token_usage_events(thread_id);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def record_event(
        self,
        *,
        source: str,
        raw_usage: dict[str, Any] | None,
        thread_id: str | None = None,
        turn_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        tool_calls: int | None = None,
        tool_rounds: int | None = None,
        latency_ms: int | None = None,
        usage_source: str | None = None,
        meta: dict[str, Any] | None = None,
        pricing_override: dict[str, dict[str, float]] | None = None,
    ) -> dict[str, Any]:
        """Persist one normalized usage event without losing historical counters."""
        self.ensure_schema()
        norm = normalize_usage_payload(
            raw_usage,
            model=model,
            provider=provider,
            tool_calls=tool_calls,
            tool_rounds=tool_rounds,
            latency_ms=latency_ms,
            usage_source=usage_source,
            pricing_override=pricing_override,
        )
        now_wib = _now_wib()
        event_id = uuid.uuid4().hex[:16]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO token_usage_events (
                        event_id, created_at, date_wib, month_wib,
                        thread_id, turn_id, source, provider, model, usage_source,
                        prompt_tokens, cached_tokens, uncached_prompt_tokens,
                        completion_tokens, reasoning_tokens, total_tokens,
                        model_calls, tool_calls, tool_rounds, latency_ms,
                        cost_usd, cost_status, meta_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        _now_utc_iso(),
                        now_wib.strftime("%Y-%m-%d"),
                        now_wib.strftime("%Y-%m"),
                        (thread_id or "").strip() or None,
                        (turn_id or "").strip() or None,
                        str(source or "friday_chat")[:40],
                        norm["provider"],
                        norm["model"],
                        norm["usage_source"],
                        norm["prompt_tokens"] or 0,
                        norm["cached_tokens"] or 0,
                        norm["uncached_prompt_tokens"] or 0,
                        norm["completion_tokens"] or 0,
                        norm["reasoning_tokens"] or 0,
                        norm["total_tokens"] or 0,
                        norm["model_calls"] or 0,
                        norm["tool_calls"] or 0,
                        norm["tool_rounds"] or 0,
                        norm["latency_ms"] or 0,
                        norm["cost_usd"],
                        norm["cost_status"],
                        json.dumps(meta or {}, ensure_ascii=False)[:1000],
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return {"event_id": event_id, **norm}

    @staticmethod
    def _agg_row(row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {
                "turns": 0,
                "prompt_tokens": 0,
                "cached_tokens": 0,
                "uncached_prompt_tokens": 0,
                "completion_tokens": 0,
                "reasoning_tokens": 0,
                "total_tokens": 0,
                "model_calls": 0,
                "tool_calls": 0,
                "tool_rounds": 0,
                "provider_reported_turns": 0,
                "estimated_turns": 0,
                "cost_usd": None,
                "cost_status": "unavailable",
            }
        known_cost_turns = int(row["known_cost_turns"] or 0)
        turns = int(row["turns"] or 0)
        cost_sum = float(row["cost_usd"]) if row["cost_usd"] is not None else None
        cost_status = (
            "known"
            if turns > 0 and known_cost_turns == turns and cost_sum is not None
            else ("partial" if known_cost_turns > 0 and cost_sum is not None else "unavailable")
        )
        return {
            "turns": turns,
            "prompt_tokens": int(row["prompt_tokens"] or 0),
            "cached_tokens": int(row["cached_tokens"] or 0),
            "uncached_prompt_tokens": int(row["uncached_prompt_tokens"] or 0),
            "completion_tokens": int(row["completion_tokens"] or 0),
            "reasoning_tokens": int(row["reasoning_tokens"] or 0),
            "total_tokens": int(row["total_tokens"] or 0),
            "model_calls": int(row["model_calls"] or 0),
            "tool_calls": int(row["tool_calls"] or 0),
            "tool_rounds": int(row["tool_rounds"] or 0),
            "provider_reported_turns": int(row["provider_reported_turns"] or 0),
            "estimated_turns": int(row["estimated_turns"] or 0),
            "cost_usd": round(cost_sum, 6) if cost_sum is not None and known_cost_turns > 0 else None,
            "cost_status": cost_status,
        }

    def get_summary(self, *, thread_id: str | None = None, recent_limit: int = 12) -> dict[str, Any]:
        """Return conversation, daily (WIB), monthly (WIB), all-time, and per-source/model usage."""
        self.ensure_schema()
        now_wib = _now_wib()
        today_str = now_wib.strftime("%Y-%m-%d")
        month_str = now_wib.strftime("%Y-%m")
        agg_sql = """
            SELECT
                COUNT(*) AS turns,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                COALESCE(SUM(uncached_prompt_tokens), 0) AS uncached_prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(model_calls), 0) AS model_calls,
                COALESCE(SUM(tool_calls), 0) AS tool_calls,
                COALESCE(SUM(tool_rounds), 0) AS tool_rounds,
                SUM(CASE WHEN usage_source = 'provider_reported' THEN 1 ELSE 0 END) AS provider_reported_turns,
                SUM(CASE WHEN usage_source = 'estimated' THEN 1 ELSE 0 END) AS estimated_turns,
                SUM(CASE WHEN cost_status = 'known' THEN 1 ELSE 0 END) AS known_cost_turns,
                SUM(CASE WHEN cost_status = 'known' THEN cost_usd ELSE 0 END) AS cost_usd
            FROM token_usage_events
        """
        with self._lock:
            conn = self._connect()
            try:
                today_row = conn.execute(agg_sql + " WHERE date_wib = ?", (today_str,)).fetchone()
                month_row = conn.execute(agg_sql + " WHERE month_wib = ?", (month_str,)).fetchone()
                all_row = conn.execute(agg_sql).fetchone()
                conv_row = (
                    conn.execute(agg_sql + " WHERE thread_id = ?", (thread_id.strip(),)).fetchone()
                    if thread_id and thread_id.strip()
                    else None
                )
                by_source_rows = conn.execute(
                    """
                    SELECT source, COUNT(*) AS turns,
                           COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                           COALESCE(SUM(total_tokens), 0) AS total_tokens
                    FROM token_usage_events
                    WHERE month_wib = ?
                    GROUP BY source
                    ORDER BY total_tokens DESC
                    """,
                    (month_str,),
                ).fetchall()
                by_model_rows = conn.execute(
                    """
                    SELECT COALESCE(model, 'unknown') AS model,
                           COALESCE(provider, 'unknown') AS provider,
                           COUNT(*) AS turns,
                           COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                           COALESCE(SUM(total_tokens), 0) AS total_tokens
                    FROM token_usage_events
                    WHERE month_wib = ?
                    GROUP BY model, provider
                    ORDER BY total_tokens DESC
                    LIMIT 12
                    """,
                    (month_str,),
                ).fetchall()
                recent_rows = conn.execute(
                    """
                    SELECT event_id, created_at, thread_id, turn_id, source, provider, model,
                           usage_source, prompt_tokens, cached_tokens, uncached_prompt_tokens,
                           completion_tokens, reasoning_tokens, total_tokens,
                           model_calls, tool_calls, tool_rounds, latency_ms, cost_usd, cost_status
                    FROM token_usage_events
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (max(1, min(50, int(recent_limit))),),
                ).fetchall()
            finally:
                conn.close()

        return {
            "ok": True,
            "date_wib": today_str,
            "month_wib": month_str,
            "conversation": self._agg_row(conv_row) if thread_id else None,
            "today": self._agg_row(today_row),
            "month": self._agg_row(month_row),
            "all_time": self._agg_row(all_row),
            "by_source_month": [dict(r) for r in by_source_rows],
            "by_model_month": [dict(r) for r in by_model_rows],
            "recent_events": [dict(r) for r in recent_rows],
        }

    def get_daily_timeline(self, *, days: int = 14) -> list[dict[str, Any]]:
        """Return per-day (WIB) token usage and turns for the last `days` days."""
        self.ensure_schema()
        clamped = max(1, min(90, int(days)))
        start_day = (_now_wib() - timedelta(days=clamped - 1)).strftime("%Y-%m-%d")
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT date_wib,
                           COUNT(*) AS turns,
                           COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                           COALESCE(SUM(total_tokens), 0) AS total_tokens,
                           COALESCE(SUM(latency_ms), 0) AS total_latency_ms
                    FROM token_usage_events
                    WHERE date_wib >= ?
                    GROUP BY date_wib
                    ORDER BY date_wib ASC
                    """,
                    (start_day,),
                ).fetchall()
            finally:
                conn.close()
        by_day = {str(r["date_wib"]): dict(r) for r in rows}
        out: list[dict[str, Any]] = []
        base = _now_wib()
        for offset in range(clamped - 1, -1, -1):
            d = (base - timedelta(days=offset)).strftime("%Y-%m-%d")
            row = by_day.get(d)
            out.append(
                {
                    "date_wib": d,
                    "turns": int(row["turns"]) if row else 0,
                    "prompt_tokens": int(row["prompt_tokens"]) if row else 0,
                    "cached_tokens": int(row["cached_tokens"]) if row else 0,
                    "completion_tokens": int(row["completion_tokens"]) if row else 0,
                    "total_tokens": int(row["total_tokens"]) if row else 0,
                    "total_latency_ms": int(row["total_latency_ms"]) if row else 0,
                }
            )
        return out

    def get_today_tokens_by_source(self) -> dict[str, int]:
        """Return `{source: total_tokens}` for today (WIB) for budget cap enforcement."""
        self.ensure_schema()
        today_str = _now_wib().strftime("%Y-%m-%d")
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT source, COALESCE(SUM(total_tokens), 0) AS total_tokens
                    FROM token_usage_events
                    WHERE date_wib = ?
                    GROUP BY source
                    """,
                    (today_str,),
                ).fetchall()
            finally:
                conn.close()
        return {str(r["source"]): int(r["total_tokens"] or 0) for r in rows}
