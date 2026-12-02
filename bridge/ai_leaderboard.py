"""Evidence-Based AI Landscape & Benchmark Intelligence Engine.

Domain module in ``bridge/`` (must NEVER import ``friday_api`` or ``api.*``).

Guarantees:
- Zero LLM-hallucinated scores: pulls only official/independent structured sources
  (LiveBench official CSV/JSON, SWE-bench official JSON, Aider Polyglot YAML,
  and OpenRouter live pricing/context API).
- Strictly separates standalone **Models** (`entity_type="model"`) from complete
  **Agent Systems** (`entity_type="agent"`).
- Preserves benchmark version, evaluation date, configuration/reasoning effort,
  agent harness, and verification provenance (`independent` vs `vendor_reported`).
- Never fabricates missing scores, speed, or pricing — returns ``None`` / unranked.
- Persistent SQLite cache (``memory/ai_leaderboards.db``) with 6-hour freshness
  and graceful stale-fallback if any upstream source fails.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

LIVEBENCH_TREE_URL = "https://api.github.com/repos/LiveBench/livebench.github.io/contents/public"
LIVEBENCH_RAW_BASE = "https://raw.githubusercontent.com/LiveBench/livebench.github.io/main/public"
SWEBENCH_JSON_URL = "https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json"
AIDER_POLYGLOT_URL = "https://raw.githubusercontent.com/Aider-AI/aider/main/aider/website/_data/polyglot_leaderboard.yml"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"

_HEADERS = {"User-Agent": "AOI-AI-Landscape/1.0 (+https://aoi.local)"}

_OPEN_WEIGHT_HINTS = (
    "deepseek",
    "qwen",
    "llama",
    "mistral",
    "mixtral",
    "gemma",
    "phi-",
    "glm-",
    "kimi",
    "minimax",
    "nemotron",
    "olmo",
    "command-",
    "yi-",
    "internlm",
    "codestral",
    "devstral",
    "gpt-oss",
    "step-",
    "mercury",
)

BENCHMARK_DEFINITIONS: dict[str, dict[str, str]] = {
    "livebench_global": {
        "id": "livebench_global",
        "name": "LiveBench Global Average",
        "entity_type": "model",
        "source_name": "LiveBench",
        "source_url": "https://livebench.ai/",
        "methodology": "Contamination-free monthly refreshed benchmark averaging Reasoning, Coding, Math, Data Analysis, Language, and Instruction Following.",
        "unit": "%",
    },
    "livebench_reasoning": {
        "id": "livebench_reasoning",
        "name": "LiveBench Reasoning",
        "entity_type": "model",
        "source_name": "LiveBench",
        "source_url": "https://livebench.ai/",
        "methodology": "Independent multi-step logic, spatial, zebra-puzzle, and deduction tasks.",
        "unit": "%",
    },
    "livebench_coding": {
        "id": "livebench_coding",
        "name": "LiveBench Coding",
        "entity_type": "model",
        "source_name": "LiveBench",
        "source_url": "https://livebench.ai/",
        "methodology": "Contamination-free code generation and completion tasks.",
        "unit": "%",
    },
    "swebench_verified": {
        "id": "swebench_verified",
        "name": "SWE-bench Verified",
        "entity_type": "agent",
        "source_name": "SWE-bench",
        "source_url": "https://www.swebench.com/",
        "methodology": "Human-validated real GitHub software engineering issues solved end-to-end by an agent harness + model.",
        "unit": "% resolved",
    },
    "swebench_multimodal": {
        "id": "swebench_multimodal",
        "name": "SWE-bench Multimodal",
        "entity_type": "agent",
        "source_name": "SWE-bench",
        "source_url": "https://www.swebench.com/",
        "methodology": "Visual/frontend JavaScript software engineering tasks solved by multimodal coding agents.",
        "unit": "% resolved",
    },
    "aider_polyglot": {
        "id": "aider_polyglot",
        "name": "Aider Polyglot Coding",
        "entity_type": "agent",
        "source_name": "Aider",
        "source_url": "https://aider.chat/docs/leaderboards/",
        "methodology": "225 hard multi-language Exercism coding exercises executed through the Aider agent harness (pass@2).",
        "unit": "% pass",
    },
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm_key(name: str) -> str:
    s = (name or "").lower().strip()
    s = re.sub(r"^(openai|anthropic|google|deepseek|qwen|meta-llama|mistralai|x-ai|cohere|amazon)/", "", s)
    s = re.sub(r"-(thinking|high|medium|low|xhigh|minimal|none|preview|latest|free).*$", "", s)
    s = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", s)
    s = re.sub(r"-\d{8}$", "", s)
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def _infer_provider(name: str) -> str:
    low = (name or "").lower()
    if "/" in low:
        prefix = low.split("/", 1)[0]
        mapping = {
            "openai": "OpenAI",
            "anthropic": "Anthropic",
            "google": "Google",
            "deepseek": "DeepSeek",
            "qwen": "Alibaba Qwen",
            "meta-llama": "Meta",
            "mistralai": "Mistral",
            "x-ai": "xAI",
            "cohere": "Cohere",
            "amazon": "Amazon",
            "z-ai": "Zhipu GLM",
            "moonshotai": "Moonshot Kimi",
            "minimax": "MiniMax",
            "nvidia": "NVIDIA",
        }
        if prefix in mapping:
            return mapping[prefix]
    for pat, prov in (
        ("claude", "Anthropic"),
        ("gpt-", "OpenAI"),
        ("o1", "OpenAI"),
        ("o3", "OpenAI"),
        ("o4", "OpenAI"),
        ("gemini", "Google"),
        ("gemma", "Google"),
        ("deepseek", "DeepSeek"),
        ("qwen", "Alibaba Qwen"),
        ("llama", "Meta"),
        ("grok", "xAI"),
        ("mistral", "Mistral"),
        ("mixtral", "Mistral"),
        ("devstral", "Mistral"),
        ("glm", "Zhipu GLM"),
        ("kimi", "Moonshot Kimi"),
        ("minimax", "MiniMax"),
        ("nova", "Amazon"),
        ("command", "Cohere"),
        ("phi-", "Microsoft"),
    ):
        if pat in low:
            return prov
    return "Other"


def _is_open_weight(name: str) -> bool:
    low = (name or "").lower()
    return any(h in low for h in _OPEN_WEIGHT_HINTS)


def _extract_reasoning_config(model_id: str) -> str | None:
    low = (model_id or "").lower()
    parts: list[str] = []
    if "thinking" in low:
        m = re.search(r"thinking[-_]?(\d+k)", low)
        parts.append(f"thinking {m.group(1)}" if m else "thinking")
    for eff in ("xhigh", "high-effort", "medium-effort", "low-effort", "high", "medium", "low"):
        if re.search(rf"(?:^|[-_]){eff}(?:$|[-_])", low):
            parts.append(eff.replace("-", " "))
            break
    return ", ".join(parts) if parts else None


def _parse_aider_yaml_simple(raw_text: str) -> list[dict[str, Any]]:
    """Dependency-free parser for Aider's flat list-of-dicts YAML leaderboard."""
    entries: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in (raw_text or "").splitlines():
        if line.startswith("- "):
            if cur:
                entries.append(cur)
            cur = {}
            rest = line[2:].strip()
            if ":" in rest:
                k, v = rest.split(":", 1)
                cur[k.strip()] = v.strip().strip("'\"")
        elif cur is not None and line.startswith("  ") and not line.startswith("    "):
            stripped = line.strip()
            if ":" in stripped and not stripped.startswith("#"):
                k, v = stripped.split(":", 1)
                cur[k.strip()] = v.strip().strip("'\"")
    if cur:
        entries.append(cur)
    return entries


class AiLeaderboardEngine:
    """Fetches, normalizes, caches, and queries verified AI model & agent benchmarks."""

    def __init__(
        self,
        workspace_dir: Path | str,
        *,
        auto_init: bool = True,
        cache_ttl_seconds: float = 6 * 3600.0,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.db_path = self.workspace_dir / "memory" / "ai_leaderboards.db"
        self.cache_ttl_seconds = float(cache_ttl_seconds)
        self._lock = threading.RLock()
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
                    CREATE TABLE IF NOT EXISTS leaderboard_entries (
                        entry_key TEXT PRIMARY KEY,
                        entity_type TEXT NOT NULL,
                        benchmark_id TEXT NOT NULL,
                        name TEXT NOT NULL,
                        provider TEXT NOT NULL,
                        model_version TEXT,
                        release_date TEXT,
                        reasoning_config TEXT,
                        agent_harness TEXT,
                        score REAL,
                        rank INTEGER,
                        input_price_per_1m REAL,
                        output_price_per_1m REAL,
                        cached_input_price_per_1m REAL,
                        context_window INTEGER,
                        speed_tps REAL,
                        ttft_ms REAL,
                        open_weight INTEGER NOT NULL DEFAULT 0,
                        verification TEXT NOT NULL DEFAULT 'independent',
                        source_name TEXT NOT NULL,
                        source_url TEXT NOT NULL,
                        docs_url TEXT,
                        benchmark_version TEXT,
                        eval_date TEXT,
                        last_verified_at TEXT NOT NULL,
                        extra_json TEXT NOT NULL DEFAULT '{}'
                    );
                    CREATE INDEX IF NOT EXISTS idx_lb_entity_bench ON leaderboard_entries(entity_type, benchmark_id, rank);

                    CREATE TABLE IF NOT EXISTS leaderboard_sources (
                        source_id TEXT PRIMARY KEY,
                        source_name TEXT NOT NULL,
                        source_url TEXT NOT NULL,
                        benchmark_version TEXT,
                        status TEXT NOT NULL,
                        item_count INTEGER NOT NULL DEFAULT 0,
                        fetched_at TEXT NOT NULL,
                        fetched_ts REAL NOT NULL,
                        error TEXT
                    );
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def _is_stale(self) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT MAX(fetched_ts) AS ts FROM leaderboard_sources").fetchone()
                if not row or not row["ts"]:
                    return True
                return (time.time() - float(row["ts"])) > self.cache_ttl_seconds
            finally:
                conn.close()

    def _save_source_entries(
        self,
        source_id: str,
        source_name: str,
        source_url: str,
        benchmark_ids: list[str],
        entries: list[dict[str, Any]],
        *,
        benchmark_version: str | None = None,
        status: str = "ok",
        error: str | None = None,
    ) -> None:
        self.ensure_schema()
        now_iso = _utc_now_iso()
        now_ts = time.time()
        with self._lock:
            conn = self._connect()
            try:
                if entries:
                    for bid in benchmark_ids:
                        conn.execute("DELETE FROM leaderboard_entries WHERE benchmark_id = ?", (bid,))
                    for e in entries:
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO leaderboard_entries (
                                entry_key, entity_type, benchmark_id, name, provider,
                                model_version, release_date, reasoning_config, agent_harness,
                                score, rank, input_price_per_1m, output_price_per_1m,
                                cached_input_price_per_1m, context_window, speed_tps, ttft_ms,
                                open_weight, verification, source_name, source_url, docs_url,
                                benchmark_version, eval_date, last_verified_at, extra_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                e["entry_key"],
                                e["entity_type"],
                                e["benchmark_id"],
                                e["name"],
                                e["provider"],
                                e.get("model_version"),
                                e.get("release_date"),
                                e.get("reasoning_config"),
                                e.get("agent_harness"),
                                e.get("score"),
                                e.get("rank"),
                                e.get("input_price_per_1m"),
                                e.get("output_price_per_1m"),
                                e.get("cached_input_price_per_1m"),
                                e.get("context_window"),
                                e.get("speed_tps"),
                                e.get("ttft_ms"),
                                1 if e.get("open_weight") else 0,
                                e.get("verification") or "independent",
                                e["source_name"],
                                e["source_url"],
                                e.get("docs_url"),
                                e.get("benchmark_version"),
                                e.get("eval_date"),
                                e.get("last_verified_at") or now_iso,
                                json.dumps(e.get("extra") or {}, ensure_ascii=False)[:1200],
                            ),
                        )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO leaderboard_sources (
                        source_id, source_name, source_url, benchmark_version,
                        status, item_count, fetched_at, fetched_ts, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_id,
                        source_name,
                        source_url,
                        benchmark_version,
                        status,
                        len(entries),
                        now_iso,
                        now_ts,
                        error[:240] if error else None,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    # ── Live Fetchers (Official / Independent Structured Datasets) ───────────

    async def _fetch_openrouter_pricing(self, client: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
        """Fetch live pricing, cached-input pricing, context window, and release date."""
        resp = await client.get(OPENROUTER_MODELS_URL)
        resp.raise_for_status()
        data = resp.json().get("data") or []
        by_norm: dict[str, dict[str, Any]] = {}
        for m in data:
            mid = str(m.get("id") or "").strip()
            if not mid or mid.endswith(":free"):
                continue
            pricing = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
            try:
                p_in = float(pricing["prompt"]) * 1_000_000 if pricing.get("prompt") is not None else None
                p_out = float(pricing["completion"]) * 1_000_000 if pricing.get("completion") is not None else None
                p_cache = (
                    float(pricing["input_cache_read"]) * 1_000_000
                    if pricing.get("input_cache_read") is not None
                    else None
                )
            except (TypeError, ValueError):
                p_in, p_out, p_cache = None, None, None
            if p_in is not None and p_in < 0:
                p_in = None
            if p_out is not None and p_out < 0:
                p_out = None
            if p_cache is not None and p_cache < 0:
                p_cache = None
            created = m.get("created")
            rel_date = None
            if isinstance(created, (int, float)) and created > 1_500_000_000:
                rel_date = datetime.fromtimestamp(float(created), tz=timezone.utc).strftime("%Y-%m-%d")
            ctx_len = int(m["context_length"]) if isinstance(m.get("context_length"), (int, float)) and m["context_length"] > 0 else None
            nk = _norm_key(mid)
            if nk and nk not in by_norm:
                by_norm[nk] = {
                    "id": mid,
                    "input_price_per_1m": round(p_in, 4) if p_in is not None else None,
                    "output_price_per_1m": round(p_out, 4) if p_out is not None else None,
                    "cached_input_price_per_1m": round(p_cache, 4) if p_cache is not None else None,
                    "context_window": ctx_len,
                    "release_date": rel_date,
                    "docs_url": f"https://openrouter.ai/{mid}",
                }
        return by_norm

    async def _fetch_livebench(
        self,
        client: httpx.AsyncClient,
        pricing_map: dict[str, dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], str]:
        """Fetch latest LiveBench CSV + category map from LiveBench GitHub repository."""
        tree_resp = await client.get(LIVEBENCH_TREE_URL)
        tree_resp.raise_for_status()
        files = tree_resp.json()
        tables = sorted(f["name"] for f in files if isinstance(f, dict) and str(f.get("name", "")).startswith("table_") and str(f.get("name", "")).endswith(".csv"))
        cats_files = sorted(f["name"] for f in files if isinstance(f, dict) and str(f.get("name", "")).startswith("categories_") and str(f.get("name", "")).endswith(".json"))
        if not tables:
            raise RuntimeError("No LiveBench table CSV found")
        latest_table = tables[-1]
        version_tag = latest_table.replace("table_", "").replace(".csv", "").replace("_", "-")
        cat_file = f"categories_{latest_table.replace('table_', '').replace('.csv', '')}.json"
        if cat_file not in cats_files and cats_files:
            cat_file = cats_files[-1]

        csv_resp = await client.get(f"{LIVEBENCH_RAW_BASE}/{latest_table}")
        csv_resp.raise_for_status()
        cat_map: dict[str, list[str]] = {}
        if cat_file:
            c_resp = await client.get(f"{LIVEBENCH_RAW_BASE}/{cat_file}")
            if c_resp.status_code == 200:
                cat_map = c_resp.json()

        reader = csv.DictReader(io.StringIO(csv_resp.text))
        global_rows: list[dict[str, Any]] = []
        reasoning_rows: list[dict[str, Any]] = []
        coding_rows: list[dict[str, Any]] = []
        now_iso = _utc_now_iso()

        reasoning_cols = set(cat_map.get("Reasoning") or [])
        coding_cols = set(cat_map.get("Coding") or []) | set(cat_map.get("Agentic Coding") or [])

        for row in reader:
            model_id = str(row.get("model") or "").strip()
            if not model_id:
                continue
            vals_by_cat: dict[str, list[float]] = {}
            all_vals: list[float] = []
            r_vals: list[float] = []
            c_vals: list[float] = []
            for col, raw_v in row.items():
                if col == "model" or raw_v in (None, "", "nan", "NaN"):
                    continue
                try:
                    num = float(raw_v)
                except ValueError:
                    continue
                all_vals.append(num)
                if col in reasoning_cols:
                    r_vals.append(num)
                if col in coding_cols:
                    c_vals.append(num)
                for cname, ccols in cat_map.items():
                    if col in ccols:
                        vals_by_cat.setdefault(cname, []).append(num)

            # LiveBench Global Average averages category means (matches official site methodology)
            cat_means = [sum(v) / len(v) for v in vals_by_cat.values() if v]
            global_score = round(sum(cat_means) / len(cat_means), 2) if cat_means else (round(sum(all_vals) / len(all_vals), 2) if all_vals else None)
            reasoning_score = round(sum(r_vals) / len(r_vals), 2) if r_vals else None
            coding_score = round(sum(c_vals) / len(c_vals), 2) if c_vals else None

            pm = pricing_map.get(_norm_key(model_id)) or {}
            base_fields = {
                "entity_type": "model",
                "name": model_id,
                "provider": _infer_provider(model_id),
                "model_version": model_id,
                "release_date": pm.get("release_date"),
                "reasoning_config": _extract_reasoning_config(model_id),
                "agent_harness": None,
                "input_price_per_1m": pm.get("input_price_per_1m"),
                "output_price_per_1m": pm.get("output_price_per_1m"),
                "cached_input_price_per_1m": pm.get("cached_input_price_per_1m"),
                "context_window": pm.get("context_window"),
                "speed_tps": None,
                "ttft_ms": None,
                "open_weight": _is_open_weight(model_id),
                "verification": "independent",
                "source_name": "LiveBench",
                "source_url": "https://livebench.ai/",
                "docs_url": pm.get("docs_url"),
                "benchmark_version": f"LiveBench {version_tag}",
                "eval_date": version_tag,
                "last_verified_at": now_iso,
            }
            if global_score is not None:
                global_rows.append({**base_fields, "benchmark_id": "livebench_global", "entry_key": f"livebench_global:{model_id}", "score": global_score})
            if reasoning_score is not None:
                reasoning_rows.append({**base_fields, "benchmark_id": "livebench_reasoning", "entry_key": f"livebench_reasoning:{model_id}", "score": reasoning_score})
            if coding_score is not None:
                coding_rows.append({**base_fields, "benchmark_id": "livebench_coding", "entry_key": f"livebench_coding:{model_id}", "score": coding_score})

        out: list[dict[str, Any]] = []
        for bucket in (global_rows, reasoning_rows, coding_rows):
            bucket.sort(key=lambda x: -(x["score"] or 0.0))
            for idx, item in enumerate(bucket, start=1):
                item["rank"] = idx
                out.append(item)
        return out, version_tag

    async def _fetch_swebench(self, client: httpx.AsyncClient) -> tuple[list[dict[str, Any]], str]:
        """Fetch SWE-bench Verified and Multimodal agent leaderboards."""
        resp = await client.get(SWEBENCH_JSON_URL)
        resp.raise_for_status()
        payload = resp.json()
        now_iso = _utc_now_iso()
        out: list[dict[str, Any]] = []
        latest_date = ""

        board_map = {"Verified": "swebench_verified", "Multimodal": "swebench_multimodal"}
        for board in payload.get("leaderboards") or []:
            bname = str(board.get("name") or "")
            bid = board_map.get(bname)
            if not bid:
                continue
            bucket: list[dict[str, Any]] = []
            for item in board.get("results") or []:
                name = str(item.get("name") or item.get("agent") or "").strip()
                if not name:
                    continue
                try:
                    score = round(float(item["resolved"]), 2)
                except (KeyError, TypeError, ValueError):
                    continue
                eval_date = str(item.get("date") or "")[:10]
                if eval_date > latest_date:
                    latest_date = eval_date
                checked = bool(item.get("checked"))
                is_os = bool(item.get("os_model") or item.get("os_system"))
                site = str(item.get("site") or "").strip() or None
                agent_org = str(item.get("agent_org") or "").strip() or _infer_provider(name)
                bucket.append(
                    {
                        "entry_key": f"{bid}:{item.get('folder') or name}",
                        "entity_type": "agent",
                        "benchmark_id": bid,
                        "name": name,
                        "provider": agent_org,
                        "model_version": name,
                        "release_date": eval_date or None,
                        "reasoning_config": None,
                        "agent_harness": str(item.get("agent") or name),
                        "score": score,
                        "input_price_per_1m": None,
                        "output_price_per_1m": None,
                        "cached_input_price_per_1m": None,
                        "context_window": None,
                        "speed_tps": None,
                        "ttft_ms": None,
                        "open_weight": is_os,
                        "verification": "independent" if checked else "vendor_reported",
                        "source_name": f"SWE-bench {bname}",
                        "source_url": "https://www.swebench.com/",
                        "docs_url": site,
                        "benchmark_version": f"SWE-bench {bname}",
                        "eval_date": eval_date or None,
                        "last_verified_at": now_iso,
                        "extra": {"per_instance_cost_usd": item.get("cost"), "checked": checked},
                    }
                )
            bucket.sort(key=lambda x: -(x["score"] or 0.0))
            for idx, row in enumerate(bucket[:80], start=1):
                row["rank"] = idx
                out.append(row)
        return out, latest_date or "live"

    async def _fetch_aider_polyglot(
        self,
        client: httpx.AsyncClient,
        pricing_map: dict[str, dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], str]:
        """Fetch Aider Polyglot coding agent leaderboard YAML."""
        resp = await client.get(AIDER_POLYGLOT_URL)
        resp.raise_for_status()
        parsed = _parse_aider_yaml_simple(resp.text)
        now_iso = _utc_now_iso()
        bucket: list[dict[str, Any]] = []
        latest_date = ""
        seen: set[str] = set()
        for row in parsed:
            model_name = str(row.get("model") or "").strip()
            if not model_name or model_name in seen:
                continue
            try:
                score = round(float(row["pass_rate_2"]), 2)
            except (KeyError, TypeError, ValueError):
                continue
            seen.add(model_name)
            eval_date = str(row.get("date") or "")[:10]
            if eval_date > latest_date:
                latest_date = eval_date
            edit_fmt = str(row.get("edit_format") or "diff")
            pm = pricing_map.get(_norm_key(model_name)) or {}
            bucket.append(
                {
                    "entry_key": f"aider_polyglot:{model_name}",
                    "entity_type": "agent",
                    "benchmark_id": "aider_polyglot",
                    "name": model_name,
                    "provider": _infer_provider(model_name),
                    "model_version": model_name,
                    "release_date": pm.get("release_date") or eval_date or None,
                    "reasoning_config": _extract_reasoning_config(model_name),
                    "agent_harness": f"Aider ({edit_fmt})",
                    "score": score,
                    "input_price_per_1m": pm.get("input_price_per_1m"),
                    "output_price_per_1m": pm.get("output_price_per_1m"),
                    "cached_input_price_per_1m": pm.get("cached_input_price_per_1m"),
                    "context_window": pm.get("context_window"),
                    "speed_tps": None,
                    "ttft_ms": None,
                    "open_weight": _is_open_weight(model_name),
                    "verification": "independent",
                    "source_name": "Aider Polyglot",
                    "source_url": "https://aider.chat/docs/leaderboards/",
                    "docs_url": pm.get("docs_url"),
                    "benchmark_version": "Aider Polyglot (225 exercises, pass@2)",
                    "eval_date": eval_date or None,
                    "last_verified_at": now_iso,
                    "extra": {"total_benchmark_cost_usd": row.get("total_cost")},
                }
            )
        bucket.sort(key=lambda x: -(x["score"] or 0.0))
        for idx, item in enumerate(bucket[:80], start=1):
            item["rank"] = idx
        return bucket[:80], latest_date or "live"

    async def refresh_all(self) -> dict[str, Any]:
        """Incrementally refresh all verified benchmark sources; preserve stale cache on failure."""
        self.ensure_schema()
        if os.getenv("PYTEST_CURRENT_TEST"):
            return {"ok": True, "skipped": "pytest_mode", "sources": self.get_sources_status()}

        results: dict[str, str] = {}
        async with httpx.AsyncClient(timeout=18.0, headers=_HEADERS, follow_redirects=True) as client:
            pricing_map: dict[str, dict[str, Any]] = {}
            try:
                pricing_map = await self._fetch_openrouter_pricing(client)
                self._save_source_entries(
                    "openrouter_pricing",
                    "OpenRouter Models & Pricing API",
                    OPENROUTER_MODELS_URL,
                    [],
                    [],
                    benchmark_version=f"{len(pricing_map)} models",
                    status="ok",
                )
                results["openrouter_pricing"] = f"ok ({len(pricing_map)} models)"
            except Exception as exc:
                self._save_source_entries(
                    "openrouter_pricing",
                    "OpenRouter Models & Pricing API",
                    OPENROUTER_MODELS_URL,
                    [],
                    [],
                    status="error",
                    error=str(exc),
                )
                results["openrouter_pricing"] = f"error: {exc}"

            try:
                lb_entries, lb_ver = await self._fetch_livebench(client, pricing_map)
                self._save_source_entries(
                    "livebench",
                    "LiveBench",
                    "https://livebench.ai/",
                    ["livebench_global", "livebench_reasoning", "livebench_coding"],
                    lb_entries,
                    benchmark_version=f"LiveBench {lb_ver}",
                    status="ok",
                )
                results["livebench"] = f"ok ({len(lb_entries)} rows, {lb_ver})"
            except Exception as exc:
                self._save_source_entries(
                    "livebench",
                    "LiveBench",
                    "https://livebench.ai/",
                    [],
                    [],
                    status="stale_fallback",
                    error=str(exc),
                )
                results["livebench"] = f"stale_fallback: {exc}"

            try:
                swe_entries, swe_ver = await self._fetch_swebench(client)
                self._save_source_entries(
                    "swebench",
                    "SWE-bench Official",
                    "https://www.swebench.com/",
                    ["swebench_verified", "swebench_multimodal"],
                    swe_entries,
                    benchmark_version=f"SWE-bench ({swe_ver})",
                    status="ok",
                )
                results["swebench"] = f"ok ({len(swe_entries)} rows)"
            except Exception as exc:
                self._save_source_entries(
                    "swebench",
                    "SWE-bench Official",
                    "https://www.swebench.com/",
                    [],
                    [],
                    status="stale_fallback",
                    error=str(exc),
                )
                results["swebench"] = f"stale_fallback: {exc}"

            try:
                aider_entries, aider_ver = await self._fetch_aider_polyglot(client, pricing_map)
                self._save_source_entries(
                    "aider_polyglot",
                    "Aider Polyglot",
                    "https://aider.chat/docs/leaderboards/",
                    ["aider_polyglot"],
                    aider_entries,
                    benchmark_version=f"Aider Polyglot ({aider_ver})",
                    status="ok",
                )
                results["aider_polyglot"] = f"ok ({len(aider_entries)} rows)"
            except Exception as exc:
                self._save_source_entries(
                    "aider_polyglot",
                    "Aider Polyglot",
                    "https://aider.chat/docs/leaderboards/",
                    [],
                    [],
                    status="stale_fallback",
                    error=str(exc),
                )
                results["aider_polyglot"] = f"stale_fallback: {exc}"

        return {"ok": True, "refreshed_at": _utc_now_iso(), "results": results, "sources": self.get_sources_status()}

    def get_sources_status(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM leaderboard_sources ORDER BY source_id").fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def query_landscape(
        self,
        *,
        entity_type: str = "model",
        benchmark_id: str | None = None,
        view: str | None = None,
        open_weight_only: bool = False,
        independent_only: bool = False,
        query: str | None = None,
        sort_by: str = "rank",
        limit: int = 50,
    ) -> dict[str, Any]:
        """Query cached verified leaderboard rankings with transparent value-for-money analysis."""
        self.ensure_schema()
        clean_entity = "agent" if entity_type == "agent" else "model"
        default_bench = "livebench_global" if clean_entity == "model" else "swebench_verified"
        active_bench = benchmark_id or default_bench
        # Enforce strict model vs agent separation
        bench_def = BENCHMARK_DEFINITIONS.get(active_bench)
        if bench_def and bench_def["entity_type"] != clean_entity:
            active_bench = default_bench
            bench_def = BENCHMARK_DEFINITIONS[active_bench]

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM leaderboard_entries
                    WHERE entity_type = ? AND benchmark_id = ?
                    ORDER BY rank ASC
                    """,
                    (clean_entity, active_bench),
                ).fetchall()
                sources = [dict(r) for r in conn.execute("SELECT * FROM leaderboard_sources ORDER BY source_id").fetchall()]
            finally:
                conn.close()

        items: list[dict[str, Any]] = []
        q_low = (query or "").strip().lower()
        for r in rows:
            item = dict(r)
            item["open_weight"] = bool(item.get("open_weight"))
            p_in = item.get("input_price_per_1m")
            p_out = item.get("output_price_per_1m")
            blended = round((0.75 * p_in) + (0.25 * p_out), 4) if (p_in is not None and p_out is not None) else None
            item["blended_price_per_1m"] = blended
            # Value-for-money index ONLY when compatible score & positive blended price exist
            if blended is not None and blended > 0 and item.get("score") is not None:
                item["value_index"] = round(float(item["score"]) / blended, 2)
            else:
                item["value_index"] = None

            if open_weight_only and not item["open_weight"]:
                continue
            if independent_only and item.get("verification") != "independent":
                continue
            if view == "open_weight" and not item["open_weight"]:
                continue
            if view == "budget" and (blended is None or blended > 1.25):
                continue
            if view == "best_value" and item["value_index"] is None:
                continue
            if q_low and q_low not in f"{item['name']} {item['provider']} {item.get('agent_harness') or ''}".lower():
                continue
            items.append(item)

        if view == "best_value" or sort_by == "value":
            items.sort(key=lambda x: (x["value_index"] is None, -(x["value_index"] or 0.0), x["rank"] or 9999))
        elif view == "budget" or sort_by == "price":
            items.sort(key=lambda x: (x["blended_price_per_1m"] is None, x["blended_price_per_1m"] or 1e9, -(x["score"] or 0.0)))
        elif sort_by == "context":
            items.sort(key=lambda x: (x["context_window"] is None, -(x["context_window"] or 0), x["rank"] or 9999))
        elif sort_by == "score":
            items.sort(key=lambda x: (x["score"] is None, -(x["score"] or 0.0)))
        else:
            items.sort(key=lambda x: (x["rank"] is None, x["rank"] or 9999))

        return {
            "ok": True,
            "entity_type": clean_entity,
            "benchmark": bench_def or BENCHMARK_DEFINITIONS[default_bench],
            "available_benchmarks": [b for b in BENCHMARK_DEFINITIONS.values() if b["entity_type"] == clean_entity],
            "stale": self._is_stale(),
            "count": len(items),
            "items": items[: max(1, min(100, int(limit)))],
            "sources": sources,
            "methodology_notes": {
                "separation_rule": "Standalone LLMs (LiveBench) and full Agent Systems (SWE-bench, Aider Polyglot) are ranked strictly separately.",
                "value_formula": "value_index = benchmark_score / (0.75 * input_price_per_1m + 0.25 * output_price_per_1m). Entries without verified pricing are unranked rather than estimated.",
                "missing_fields": "Inference speed (TPS), TTFT, and browser-agent benchmarks show unavailable unless sourced from an open verified feed.",
            },
        }
