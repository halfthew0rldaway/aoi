"""Centralized Friday Voice Resource Manager.

Owns all Gemini voice-exclusive resources, project-level quota tracking,
conversational speech composition, multi-layer privacy-aware audio caching,
in-flight deduplication, backpressure, and non-secret usage analytics.

Security & compliance invariants:
- Credentials (`FRIDAY_VOICE_GEMINI_KEY_{A,B,C}`) are strictly restricted to
  Friday TTS voice synthesis and NEVER exposed to LLM reasoning, research,
  weather, embeddings, frontend bundles, logs, AOI memory, or error strings.
- Never silently rotates across free-tier Google accounts/projects to bypass
  free-tier quotas (`FRIDAY_VOICE_SELECTION_POLICY=primary_only` by default).
- Same-project credentials share one project-level quota bucket.
- Never fabricates unknown remaining quota (explicitly reports `None` / "unknown").
- Exclusive canonical voice identity: Google Gemini TTS · `Aoede` · `en-GB` (British English).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

_LOG = logging.getLogger("aoi.voice.resource_manager")

# ── Canonical Voice & Cache Constants ─────────────────────────────────────────
CANONICAL_PROVIDER = "gemini"
CANONICAL_VOICE_NAME = "Aoede"
CANONICAL_VOICE_ID = "gemini:Aoede"
CANONICAL_LANGUAGE = "en-GB"
CANONICAL_ACCENT = "British English"
CANONICAL_STYLE_TAG = "en-GB:aoede:natural"
CANONICAL_PRIMARY_MODEL = "gemini-3.8-flash-lite-tts"
CANONICAL_SECONDARY_MODEL = "gemini-3.8-flash-tts"
CANONICAL_COMPATIBLE_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash-lite-tts",
    "gemini-3.8-flash-tts",
    "gemini-3.1-flash-tts-preview",
    "gemini-2.5-flash-preview-tts",
)
CANONICAL_SAMPLE_RATE = 24000
CANONICAL_AUDIO_FORMAT = "pcm_s16le"
CACHE_SCHEMA_VERSION = "v2"

# Layer A: Curated genuinely reusable static phrases (normalized lowercase keys)
STATIC_REUSABLE_PHRASES: frozenset[str] = frozenset(
    {
        "hmm?",
        "yeah?",
        "yes?",
        "i'm here.",
        "need a hand?",
        "one moment.",
        "done.",
        "standing by.",
        "all set.",
        "there we go.",
        "that's done.",
        "it's ready.",
        "hmm? yeah? need a hand?",
        "i'm here. what's up?",
        "hmm? what can i do for you?",
        "yes? what are we doing?",
        "i'm listening.",
        "what's up?",
        "what's happening?",
        "go ahead.",
        "need something?",
        "yeah, i'm here.",
        "right here. what do you need?",
        "mhm? go ahead.",
        "pretty good! what's up?",
        "doing well! what's up?",
        "all good here — what's up?",
        "all good here, what's up?",
        "pretty good, thanks. need a hand?",
        "anytime. just let me know if you need anything else.",
        "sure.",
        "on it.",
        "absolutely.",
        "got it.",
        "opening it now.",
        "right away.",
        "sure. any particular artist?",
        "sure. opening chrome.",
        "sure. opening spotify.",
        "i'm listening — go ahead.",
        "yeah, i'm here. what's up?",
        "sure, what are we opening?",
        "go ahead — which app did you want to open?",
        "i'm checking that now.",
        "i couldn't complete that.",
        "your connection has recovered.",
        "network connectivity has recovered.",
        "the microphone is unavailable.",
        "opening chrome now.",
        "done. opening chrome now.",
        "volume muted.",
        "volume unmuted.",
        "cancelled.",
        "stopped.",
        "sure, go ahead.",
        "ready whenever you are.",
    }
)

# Sensitive content patterns that MUST NEVER be persistently cached on disk
_SENSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(password|passcode|passphrase|pin\s+code|secret\s+key|api\s*key|access\s*token|refresh\s*token|bearer\s+token)\b", re.I),
    re.compile(r"\b(AIza[0-9A-Za-z_-]{16,}|AQ\.[0-9A-Za-z_-]{16,}|sk-[0-9A-Za-z]{16,}|ghp_[0-9A-Za-z]{16,})\b"),
    re.compile(r"\b(otp|one[- ]time\s+code|verification\s+code|2fa|security\s+code|cvv|card\s+number|iban|routing\s+number)\b", re.I),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b(?:\+?\d{1,3}[\s-]?)?(?:\(?\d{3,4}\)?[\s-]?)?\d{3,4}[\s-]?\d{4}\b"),
    re.compile(r"\b(balance\s+is|account\s+balance|bank\s+account|salary|income|private\s+message|direct\s+message|dm\s+from)\b", re.I),
    re.compile(r"\b(?:\$|rp\.?|idr|usd|eur|gbp)\s*\d[\d.,]*\b", re.I),
)

# Strict non-cacheable live/time-sensitive/stateful responses (NEVER reuse stale audio!)
_STALE_LIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(weather|forecast|rain|raining|thunderstorm|drizzle|humidity|uv\s+index|sunrise|sunset|wind\s+speed|degrees?\s+celsius|°c|°f)\b",
        re.I,
    ),
    re.compile(
        r"\b(price|prices|stock|stocks|bitcoin|btc|eth|crypto|exchange\s+rate|market\s+cap|costs?\s+around)\b",
        re.I,
    ),
    re.compile(
        r"\b(packet\s+loss|ping|latency|outage|disconnect(?:ed|ing)?|offline|reachable|unreachable|dns\s+failed|network\s+(?:health|status|is|state|dropping)|wi-?fi\s+signal)\b",
        re.I,
    ),
    re.compile(
        r"\b(cpu\s+(?:is|usage)|gpu\s+(?:is|usage|temp)|memory\s+usage|ram\s+(?:is|usage)|disk\s+usage|battery\s+(?:is|at|level)|processes?\s+using|uptime)\b",
        re.I,
    ),
    re.compile(
        r"\b(news|headline|breaking|calendar|schedule|meeting|reminder|prayer\s+time|maghrib|fajr|dhuhr|asr|isha|water\s+intake|hydration)\b",
        re.I,
    ),
    re.compile(r"\b\d+(?:\.\d+)?\s*(?:percent|%|gigabytes?|megabytes?|milliseconds?|rpm|fps|mbps|gbps)\b", re.I),
    re.compile(r"\b(?:currently|right\s+now|at\s+the\s+moment|today|tomorrow|yesterday|tonight|this\s+morning|this\s+evening|just\s+now)\b", re.I),
    re.compile(r"\b\d{1,2}:\d{2}\b"),
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"),  # IPv4 addresses
)


def _utc_day_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_voice_env_map() -> dict[str, str]:
    """Read voice-only configuration from os.environ and gitignored bridge/.env (never exported externally)."""
    out: dict[str, str] = {}
    if not os.getenv("PYTEST_CURRENT_TEST"):
        env_path = Path(__file__).resolve().parent / ".env"
        if env_path.is_file():
            try:
                for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, _, v = line.partition("=")
                    key = k.strip()
                    val = v.strip().strip('"').strip("'")
                    if key and val:
                        out[key] = val
            except OSError:
                pass
    # Process environment overrides file values
    for k, v in os.environ.items():
        if k.startswith(("FRIDAY_VOICE_", "FRIDAY_TTS_", "GEMINI_TTS_", "GEMINI_API_KEY")):
            if v.strip():
                out[k] = v.strip()
    return out


def default_voice_cache_dir() -> Path:
    """Resolve persistent audio cache location strictly OUTSIDE the source repository."""
    override = _read_voice_env_map().get("FRIDAY_VOICE_CACHE_DIR", "").strip()
    if override:
        return Path(override)
    if os.getenv("PYTEST_CURRENT_TEST"):
        import tempfile

        return Path(tempfile.gettempdir()) / f"friday-voice-cache-pytest-{os.getpid()}"
    if os.name == "nt":
        local_app = os.getenv("LOCALAPPDATA") or os.getenv("APPDATA")
        if local_app:
            return Path(local_app) / "friday-voice-cache"
    xdg = os.getenv("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "aoi-friday-voice"
    return Path.home() / ".cache" / "aoi-friday-voice"


# ── 1. Conversation Speech Composer ───────────────────────────────────────────

_THINK_BLOCK_RE = re.compile(r"<(?:think|thinking|reasoning)>[\s\S]*?</(?:think|thinking|reasoning)>", re.I)
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|file://)[^)]+\)")
_URL_RE = re.compile(r"https?://([A-Za-z0-9.-]+)(?:/\S*)?")
_JSON_LIKE_RE = re.compile(r"^\s*[\[{][\s\S]*[\]}]\s*$")
_TELEMETRY_PIPE_RE = re.compile(
    r"(?:CPU|RAM|Memory|GPU|Disk)\s*:\s*[^|\n]+(?:\s*\|\s*(?:CPU|RAM|Memory|GPU|Disk)\s*:\s*[^|\n]+)+",
    re.I,
)
_INTERNAL_STATUS_ONLY_RE = re.compile(
    r"^\s*(?:\[(?:tool|debug|trace|status|internal)[^\]]*\]|running\s+tool\b|executing\s+step\b|fetching\s+context\b)",
    re.I,
)


@dataclass(frozen=True)
class ComposedSpeech:
    speakable: bool
    spoken_text: str
    intent_kind: str
    skip_reason: str | None = None
    is_static_phrase: bool = False
    cache_policy: str = "exact_turn"  # static | exact_turn | memory_only | no_cache
    privacy_reason: str | None = None


class ConversationSpeechComposer:
    """
    Transforms visual assistant responses into natural, conversational spoken English
    without inventing facts, reading markdown/JSON/code literally, or voicing internal traces.
    """

    @staticmethod
    def _expand_telemetry_segment(match: re.Match[str]) -> str:
        raw = match.group(0)
        parts = [p.strip() for p in raw.split("|") if p.strip()]
        clauses: list[str] = []
        for idx, part in enumerate(parts):
            label, _, val = part.partition(":")
            lbl = label.strip().upper()
            v = val.strip()
            if not v:
                continue
            if lbl == "CPU":
                clauses.append(f"{'Your ' if idx == 0 else ''}CPU is at {v}")
            elif lbl in {"RAM", "MEMORY"}:
                clauses.append(f"memory usage is around {v}")
            elif lbl == "GPU":
                clauses.append(f"GPU usage is at {v}")
            elif lbl == "DISK":
                clauses.append(f"disk usage is at {v}")
            else:
                clauses.append(f"{label.strip()} is {v}")
        if not clauses:
            return raw
        if len(clauses) == 1:
            return clauses[0] + "."
        return ", ".join(clauses[:-1]) + ", and " + clauses[-1] + "."

    @staticmethod
    def _naturalize_units(text: str) -> str:
        t = text
        t = re.sub(r"\b(\d+(?:\.\d+)?)\s*ms\b", r"\1 milliseconds", t)
        t = re.sub(r"\b(\d+(?:\.\d+)?)\s*GB\b", r"\1 gigabytes", t)
        t = re.sub(r"\b(\d+(?:\.\d+)?)\s*MB\b", r"\1 megabytes", t)
        t = re.sub(r"\b(\d+(?:\.\d+)?)\s*KB\b", r"\1 kilobytes", t)
        t = re.sub(r"\b(\d+(?:\.\d+)?)\s*Gbps\b", r"\1 gigabits per second", t)
        t = re.sub(r"\b(\d+(?:\.\d+)?)\s*Mbps\b", r"\1 megabits per second", t)
        t = re.sub(r"\b(\d+(?:\.\d+)?)\s*°C\b", r"\1 degrees Celsius", t)
        t = re.sub(r"\b(\d+(?:\.\d+)?)\s*%", r"\1 percent", t)
        t = re.sub(r"\bWIB\b", "W.I.B.", t)
        return t

    @classmethod
    def classify_cacheability(cls, spoken_text: str) -> tuple[bool, str, str | None]:
        """Return (is_static_phrase, cache_policy, privacy_reason).

        Separated cache policies:
        - `static`: curated reusable short phrases (static phrase audio cache, 30d TTL).
        - `no_cache`: sensitive content OR live/time-sensitive info (weather, prices, network,
          system diagnostics, schedules) — strictly NEVER cached or reused stale.
        - `dynamic_audio`: stable, non-time-sensitive, non-personalized explanations/help
          (dynamic response audio cache, bounded TTL).
        """
        norm = spoken_text.strip().lower()
        if norm in STATIC_REUSABLE_PHRASES:
            return True, "static", None
        for pat in _SENSITIVE_PATTERNS:
            if pat.search(spoken_text):
                return False, "no_cache", "sensitive_content_excluded"
        for pat in _STALE_LIVE_PATTERNS:
            if pat.search(spoken_text):
                return False, "no_cache", "live_or_time_sensitive_excluded"
        return False, "dynamic_audio", None

    @classmethod
    def compose(
        cls,
        raw_text: str,
        *,
        intent_kind: str = "answer",
        max_chars: int = 2200,
    ) -> ComposedSpeech:
        if not raw_text or not raw_text.strip():
            return ComposedSpeech(False, "", intent_kind, skip_reason="empty_text", cache_policy="no_cache")

        # Never speak internal tool/debug progress events
        if intent_kind == "internal_status" or _INTERNAL_STATUS_ONLY_RE.match(raw_text):
            return ComposedSpeech(
                False, "", intent_kind, skip_reason="internal_status_not_spoken", cache_policy="no_cache"
            )

        # Strip hidden chain-of-thought blocks
        txt = _THINK_BLOCK_RE.sub(" ", raw_text).strip()
        if not txt:
            return ComposedSpeech(False, "", intent_kind, skip_reason="reasoning_only", cache_policy="no_cache")

        # Pure JSON payloads are visual-only
        if _JSON_LIKE_RE.match(txt) and len(txt) > 30:
            try:
                json.loads(txt)
                spoken = "I've displayed the structured data on screen."
                is_static, policy, priv = cls.classify_cacheability(spoken)
                return ComposedSpeech(True, spoken, intent_kind, is_static_phrase=is_static, cache_policy=policy, privacy_reason=priv)
            except Exception:
                pass

        # Naturalize compact pipe-delimited telemetry summaries ("CPU: 78% | RAM: 12.4 GB | GPU: 65%")
        txt = _TELEMETRY_PIPE_RE.sub(cls._expand_telemetry_segment, txt)

        # Replace code fences with natural spoken handoff
        txt = _CODE_FENCE_RE.sub(" I've shared the code snippet on screen. ", txt)
        txt = re.sub(r"`([^`]+)`", r"\1", txt)

        # Naturalize markdown links and bare URLs (speak domain cleanly, not raw query params)
        txt = _MD_LINK_RE.sub(r"\1", txt)
        txt = _URL_RE.sub(lambda m: f"on {m.group(1).removeprefix('www.')}", txt)

        # Remove markdown table separator rows and formatting chrome
        txt = re.sub(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$", " ", txt, flags=re.M)
        txt = re.sub(r"^\s*#{1,6}\s+", "", txt, flags=re.M)
        txt = re.sub(r"^\s*[-*•]\s+", "", txt, flags=re.M)
        txt = re.sub(r"\s*[—–]\s*", ", ", txt)
        txt = txt.replace("|", ", ")
        txt = re.sub(r"[#>*_~]+", " ", txt)

        # Strip inline bracket directives from user text so only Friday's canonical style tag controls delivery
        txt = re.sub(r"\[\s*[^\]]{1,80}\s*\]", " ", txt)

        # Naturalize units & whitespace
        txt = cls._naturalize_units(txt)
        txt = re.sub(r"\n+", ". ", txt)
        txt = re.sub(r"\.\s*\.", ".", txt)
        txt = re.sub(r"\s+", " ", txt).strip()

        if len(txt) > max_chars:
            # Trim at sentence boundary cleanly
            cut = txt[:max_chars]
            last_end = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
            txt = cut[: last_end + 1].strip() if last_end > max_chars // 2 else cut.strip()

        if not txt:
            return ComposedSpeech(False, "", intent_kind, skip_reason="non_speakable_markup", cache_policy="no_cache")

        is_static, cache_policy, priv_reason = cls.classify_cacheability(txt)
        return ComposedSpeech(
            speakable=True,
            spoken_text=txt,
            intent_kind=intent_kind,
            is_static_phrase=is_static,
            cache_policy=cache_policy,
            privacy_reason=priv_reason,
        )


# ── 2. Credential Registry & Project-Level Quota Manager ──────────────────────

@dataclass
class VoiceResourceRecord:
    resource_id: str          # e.g. "gemini_project_a"
    slot: str                 # "A" | "B" | "C" | "LEGACY"
    project_id: str           # explicit project identifier (same project => shared quota bucket!)
    tier: str                 # "free" | "paid" | "unknown"
    provider: str = CANONICAL_PROVIDER
    enabled: bool = True
    key_kind: str = "unknown" # "aistudio_aiza" | "gcloud_aq" | "other"
    key_fingerprint_10: str = ""
    duplicate_of: str | None = None
    _secret_key: str = field(default="", repr=False)

    # Observed runtime health & usage (strictly non-secret, never fabricated)
    health: str = "unverified"  # unverified | healthy | rate_limited | quota_exhausted | auth_invalid | permission_denied | degraded | disabled
    model_access: list[str] = field(default_factory=list)
    incompatible_models: set[str] = field(default_factory=set)
    last_success_at: str | None = None
    last_failure_at: str | None = None
    last_failure_kind: str | None = None
    last_failure_detail: str | None = None
    requests_today: int = 0
    requests_today_day: str = field(default_factory=_utc_day_key)
    quota_errors_today: int = 0
    tokens_today: int = 0
    in_flight: int = 0

    def public_dict(self, bucket: ProjectQuotaBucket) -> dict[str, Any]:
        self._roll_day()
        now_m = time.monotonic()
        bucket_cool = max(0.0, round(bucket.cooldown_until - now_m, 1))
        return {
            "resource_id": self.resource_id,
            "slot": self.slot,
            "project_id": self.project_id,
            "tier": self.tier,
            "provider": self.provider,
            "enabled": self.enabled,
            "key_kind": self.key_kind,
            "key_fingerprint": self.key_fingerprint_10,
            "duplicate_of": self.duplicate_of,
            "health": "disabled" if not self.enabled else self.health,
            "model_access": list(self.model_access),
            "incompatible_models": sorted(self.incompatible_models),
            "last_success_at": self.last_success_at,
            "last_failure_at": self.last_failure_at,
            "last_failure_kind": self.last_failure_kind,
            "last_failure_detail": self.last_failure_detail,
            "requests_today_measured": self.requests_today,
            "quota_errors_today_measured": self.quota_errors_today,
            "tokens_today_measured": self.tokens_today,
            "remaining_quota": None,  # Never fabricate provider quota; unknown until provider exposes headers
            "remaining_quota_status": "unknown",
            "project_requests_last_minute": bucket.count_last_minute(),
            "project_in_flight": bucket.in_flight,
            "project_cooldown_remaining_sec": bucket_cool,
            "project_quota_state": bucket.quota_state(now_m),
        }

    def _roll_day(self) -> None:
        today = _utc_day_key()
        if self.requests_today_day != today:
            self.requests_today_day = today
            self.requests_today = 0
            self.quota_errors_today = 0
            self.tokens_today = 0


@dataclass
class ProjectQuotaBucket:
    """Shared quota & concurrency state for all credentials belonging to the same Google Cloud/AI Studio project."""
    project_id: str
    tier: str = "free"
    request_timestamps: deque[float] = field(default_factory=deque)
    in_flight: int = 0
    cooldown_until: float = 0.0
    cooldown_reason: str | None = None
    model_cooldowns: dict[str, float] = field(default_factory=dict)
    requests_today: int = 0
    requests_today_day: str = field(default_factory=_utc_day_key)
    quota_errors_today: int = 0
    tokens_today: int = 0

    def _roll_day(self) -> None:
        today = _utc_day_key()
        if self.requests_today_day != today:
            self.requests_today_day = today
            self.requests_today = 0
            self.quota_errors_today = 0
            self.tokens_today = 0

    def record_dispatch(self) -> None:
        self._roll_day()
        now_m = time.monotonic()
        self.request_timestamps.append(now_m)
        self.requests_today += 1
        self._prune_minute(now_m)

    def _prune_minute(self, now_m: float) -> None:
        cutoff = now_m - 60.0
        while self.request_timestamps and self.request_timestamps[0] < cutoff:
            self.request_timestamps.popleft()

    def count_last_minute(self) -> int:
        self._prune_minute(time.monotonic())
        return len(self.request_timestamps)

    def quota_state(self, now_m: float | None = None) -> str:
        t = now_m if now_m is not None else time.monotonic()
        if self.cooldown_until > t:
            return self.cooldown_reason or "cooldown"
        return "available"

    def available_models(self, candidates: list[str], now_m: float | None = None) -> list[str]:
        t = now_m if now_m is not None else time.monotonic()
        return [m for m in candidates if self.model_cooldowns.get(m, 0.0) <= t]


def classify_gemini_http_failure(
    status_code: int,
    body_text: str,
    retry_after_header: str = "",
) -> tuple[str, float, bool]:
    """
    Classify Gemini API errors accurately instead of treating every 429 identically.
    Returns (failure_kind, recommended_cooldown_sec, retryable).
    """
    low = (body_text or "").lower()
    retry_after_s: float | None = None
    if retry_after_header.strip():
        try:
            retry_after_s = max(5.0, min(3600.0, float(retry_after_header.strip())))
        except ValueError:
            retry_after_s = None

    if status_code == 401 or "api_key_invalid" in low or "unauthenticated" in low:
        return "auth_error", 300.0, False
    if status_code == 403 or "permission_denied" in low:
        return "permission_error", 300.0, False
    if status_code == 404 or "not_found" in low or "is not found" in low:
        return "model_unavailable", 600.0, False
    if status_code == 429 or "resource_exhausted" in low:
        if any(k in low for k in ("per day", "per_day", "rpd", "daily", "requestsperday")):
            return "daily_quota_exhausted", retry_after_s or 900.0, True
        if "concurren" in low:
            return "concurrency_limit", retry_after_s or 8.0, True
        return "rate_limit_rpm", retry_after_s or 30.0, True
    if status_code >= 500:
        return "provider_transient", retry_after_s or 15.0, True
    return "provider_error", 10.0, True


# ── 3. Multi-Layer Privacy-Aware Audio Cache (Layers A, B, C, D) ──────────────

@dataclass
class _MemCacheEntry:
    pcm: bytes
    meta: dict[str, str]
    created_at: float
    expires_at: float
    namespace: str
    sha256: str


class DynamicResponseTextCache:
    """Separate bounded TTL cache for stable, non-time-sensitive dynamic text responses.

    Strictly separated from static phrase audio cache and dynamic response audio cache.
    Never caches live, time-sensitive, or private/sensitive content.
    """

    def __init__(self, *, max_entries: int = 64, default_ttl_sec: float = 900.0) -> None:
        self._lock = threading.Lock()
        self.max_entries = max(8, max_entries)
        self.default_ttl_sec = default_ttl_sec
        self._store: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self.hits = 0
        self.misses = 0
        self.rejected_stale_or_private = 0

    @staticmethod
    def _norm_key(prompt: str) -> str:
        return hashlib.sha256(re.sub(r"\s+", " ", (prompt or "").strip().lower()).encode("utf-8")).hexdigest()

    def get(self, prompt: str) -> str | None:
        _, policy, _ = ConversationSpeechComposer.classify_cacheability(prompt)
        if policy == "no_cache":
            with self._lock:
                self.rejected_stale_or_private += 1
            return None
        key = self._norm_key(prompt)
        now = time.time()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return None
            val, exp = entry
            if exp <= now:
                self._store.pop(key, None)
                self.misses += 1
                return None
            self._store.move_to_end(key)
            self.hits += 1
            return val

    def put(self, prompt: str, response_text: str, *, ttl_sec: float | None = None) -> bool:
        _, p_pol, _ = ConversationSpeechComposer.classify_cacheability(prompt)
        _, r_pol, _ = ConversationSpeechComposer.classify_cacheability(response_text)
        if p_pol == "no_cache" or r_pol == "no_cache":
            with self._lock:
                self.rejected_stale_or_private += 1
            return False
        key = self._norm_key(prompt)
        exp = time.time() + (ttl_sec if ttl_sec is not None else self.default_ttl_sec)
        with self._lock:
            self._store[key] = (response_text, exp)
            self._store.move_to_end(key)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)
        return True

    def clear(self) -> int:
        with self._lock:
            n = len(self._store)
            self._store.clear()
            return n

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total = self.hits + self.misses
            return {
                "entries": len(self._store),
                "hits": self.hits,
                "misses": self.misses,
                "hit_rate_pct": round((self.hits / total) * 100.0, 1) if total > 0 else 0.0,
                "rejected_stale_or_private": self.rejected_stale_or_private,
            }


class MultiLayerVoiceCache:
    """
    Four-layer audio caching & request deduplication system:
      - Layer A: Persistent static phrase cache (`static/`, 30d TTL, SHA-256 verified)
      - Layer B: Persistent exact-turn cache (`turns/`, full 9-tuple crypto key, privacy-filtered, bounded disk & LRU)
      - Layer C: Ephemeral conversation session cache (in-memory, prevents Desktop/Web/reconnect duplicate synth)
      - Layer D: In-flight single-flight deduplication (concurrent callers share 1 Gemini request)
    """

    def __init__(
        self,
        *,
        cache_dir: Path | None = None,
        max_disk_mb: float = 32.0,
        max_disk_entries: int = 200,
        max_mem_entries: int = 96,
        static_ttl_sec: float = 30 * 86400.0,
        turn_ttl_sec: float = 3600.0,
        memory_only_ttl_sec: float = 300.0,
        session_ttl_sec: float = 300.0,
    ) -> None:
        self._lock = threading.Lock()
        self.cache_dir = cache_dir or default_voice_cache_dir()
        self.max_disk_bytes = int(max(0.01, max_disk_mb) * 1024 * 1024)
        self.max_disk_entries = max(16, max_disk_entries)
        self.max_mem_entries = max(16, max_mem_entries)
        self.static_ttl_sec = static_ttl_sec
        self.turn_ttl_sec = turn_ttl_sec
        self.memory_only_ttl_sec = memory_only_ttl_sec
        self.session_ttl_sec = session_ttl_sec

        self._mem: OrderedDict[str, _MemCacheEntry] = OrderedDict()
        self._session_map: OrderedDict[str, tuple[str, float]] = OrderedDict()  # (conv:resp) -> (cache_key, expires)
        self._inflight: dict[str, asyncio.Future[tuple[bytes, dict[str, str]]]] = {}

        # Metrics
        self.hits_static = 0
        self.hits_exact_turn = 0
        self.hits_session = 0
        self.hits_inflight_dedup = 0
        self.misses = 0
        self.privacy_skipped_disk = 0
        self.corrupt_rejected = 0
        self.dynamic_text_cache = DynamicResponseTextCache()

        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        for sub in ("static", "turns"):
            p = self.cache_dir / sub
            try:
                p.mkdir(parents=True, exist_ok=True)
                if os.name != "nt":
                    os.chmod(self.cache_dir, 0o700)
                    os.chmod(p, 0o700)
            except OSError:
                pass

    @staticmethod
    def build_cache_key(
        *,
        spoken_text: str,
        provider: str = CANONICAL_PROVIDER,
        voice_id: str = CANONICAL_VOICE_ID,
        model: str = CANONICAL_PRIMARY_MODEL,
        language: str = CANONICAL_LANGUAGE,
        style_tag: str = CANONICAL_STYLE_TAG,
        audio_format: str = CANONICAL_AUDIO_FORMAT,
        sample_rate: int = CANONICAL_SAMPLE_RATE,
        schema_version: str = CACHE_SCHEMA_VERSION,
    ) -> str:
        payload = json.dumps(
            [
                schema_version,
                provider,
                voice_id,
                model,
                language,
                style_tag,
                audio_format,
                sample_rate,
                spoken_text,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def lookup(
        self,
        cache_key: str,
        *,
        namespace_hint: str = "turns",
        session_turn_id: str = "",
    ) -> tuple[bytes, dict[str, str], str] | None:
        """
        Look up cached PCM audio across Layers C -> A/B memory -> A/B disk.
        Returns (pcm_bytes, metadata, hit_layer) or None on miss.
        """
        now = time.time()
        with self._lock:
            # Layer C: Session-level lookup by (conversation_id:response_id)
            if session_turn_id:
                sess = self._session_map.get(session_turn_id)
                if sess is not None:
                    mapped_key, exp = sess
                    if exp > now and mapped_key == cache_key:
                        mem_hit = self._mem.get(mapped_key)
                        if mem_hit and mem_hit.expires_at > now:
                            self._mem.move_to_end(mapped_key)
                            self.hits_session += 1
                            return mem_hit.pcm, dict(mem_hit.meta), "session"
                    else:
                        self._session_map.pop(session_turn_id, None)

            # Layer A / B in-memory LRU hit
            mem_entry = self._mem.get(cache_key)
            if mem_entry is not None:
                if mem_entry.expires_at > now:
                    self._mem.move_to_end(cache_key)
                    if mem_entry.namespace == "static":
                        self.hits_static += 1
                        return mem_entry.pcm, dict(mem_entry.meta), "static"
                    self.hits_exact_turn += 1
                    return mem_entry.pcm, dict(mem_entry.meta), "exact_turn"
                self._mem.pop(cache_key, None)

        # Layer A / B persistent disk lookup (outside lock for non-blocking I/O)
        for ns in ("static", "turns") if namespace_hint == "static" else ("turns", "static"):
            disk_hit = self._read_disk_entry(ns, cache_key, now)
            if disk_hit is not None:
                pcm, meta, exp = disk_hit
                with self._lock:
                    self._put_mem_locked(cache_key, pcm, meta, ns, exp)
                    if session_turn_id:
                        self._put_session_locked(session_turn_id, cache_key, now + self.session_ttl_sec)
                    if ns == "static":
                        self.hits_static += 1
                        return pcm, meta, "static"
                    self.hits_exact_turn += 1
                    return pcm, meta, "exact_turn"

        with self._lock:
            self.misses += 1
        return None

    def store(
        self,
        cache_key: str,
        pcm: bytes,
        meta: dict[str, str],
        *,
        cache_policy: str,
        session_turn_id: str = "",
    ) -> None:
        if len(pcm) < 64:
            return
        now = time.time()
        digest = hashlib.sha256(pcm).hexdigest()

        if cache_policy == "no_cache":
            with self._lock:
                self.privacy_skipped_disk += 1
            return

        if cache_policy == "memory_only":
            with self._lock:
                self.privacy_skipped_disk += 1
                self._put_mem_locked(cache_key, pcm, meta, "memory", now + self.memory_only_ttl_sec, digest)
                if session_turn_id:
                    self._put_session_locked(session_turn_id, cache_key, now + self.session_ttl_sec)
            return

        ns = "static" if cache_policy == "static" else "turns"
        ttl = self.static_ttl_sec if ns == "static" else self.turn_ttl_sec
        expires_at = now + ttl

        with self._lock:
            self._put_mem_locked(cache_key, pcm, meta, ns, expires_at, digest)
            if session_turn_id:
                self._put_session_locked(session_turn_id, cache_key, now + self.session_ttl_sec)

        # Write atomically to bounded disk cache outside source repo
        self._write_disk_entry(ns, cache_key, pcm, meta, expires_at, digest)
        self._enforce_disk_bounds()

    def _put_mem_locked(
        self,
        cache_key: str,
        pcm: bytes,
        meta: dict[str, str],
        namespace: str,
        expires_at: float,
        digest: str | None = None,
    ) -> None:
        self._mem[cache_key] = _MemCacheEntry(
            pcm=pcm,
            meta=dict(meta),
            created_at=time.time(),
            expires_at=expires_at,
            namespace=namespace,
            sha256=digest or hashlib.sha256(pcm).hexdigest(),
        )
        self._mem.move_to_end(cache_key)
        while len(self._mem) > self.max_mem_entries:
            self._mem.popitem(last=False)

    def _put_session_locked(self, session_turn_id: str, cache_key: str, expires_at: float) -> None:
        self._session_map[session_turn_id] = (cache_key, expires_at)
        self._session_map.move_to_end(session_turn_id)
        while len(self._session_map) > 64:
            self._session_map.popitem(last=False)

    def _read_disk_entry(
        self, namespace: str, cache_key: str, now: float
    ) -> tuple[bytes, dict[str, str], float] | None:
        pcm_path = self.cache_dir / namespace / f"{cache_key}.pcm"
        meta_path = self.cache_dir / namespace / f"{cache_key}.json"
        if not pcm_path.is_file() or not meta_path.is_file():
            return None
        try:
            meta_obj = json.loads(meta_path.read_text(encoding="utf-8"))
            expires_at = float(meta_obj.get("expires_at", 0.0))
            expected_sha = str(meta_obj.get("sha256", ""))
            if expires_at <= now or meta_obj.get("schema_version") != CACHE_SCHEMA_VERSION:
                pcm_path.unlink(missing_ok=True)
                meta_path.unlink(missing_ok=True)
                return None
            pcm = pcm_path.read_bytes()
            actual_sha = hashlib.sha256(pcm).hexdigest()
            if len(pcm) < 64 or not expected_sha or actual_sha != expected_sha:
                # Reject corrupted audio immediately!
                pcm_path.unlink(missing_ok=True)
                meta_path.unlink(missing_ok=True)
                with self._lock:
                    self.corrupt_rejected += 1
                return None
            # Touch mtime for LRU tracking
            try:
                os.utime(pcm_path, None)
            except OSError:
                pass
            meta_dict = {
                str(k): str(v)
                for k, v in (meta_obj.get("meta") or {}).items()
            }
            return pcm, meta_dict, expires_at
        except Exception:
            pcm_path.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            with self._lock:
                self.corrupt_rejected += 1
            return None

    def _write_disk_entry(
        self,
        namespace: str,
        cache_key: str,
        pcm: bytes,
        meta: dict[str, str],
        expires_at: float,
        digest: str,
    ) -> None:
        ns_dir = self.cache_dir / namespace
        try:
            ns_dir.mkdir(parents=True, exist_ok=True)
            pcm_tmp = ns_dir / f"{cache_key}.pcm.tmp"
            meta_tmp = ns_dir / f"{cache_key}.json.tmp"
            pcm_final = ns_dir / f"{cache_key}.pcm"
            meta_final = ns_dir / f"{cache_key}.json"
            pcm_tmp.write_bytes(pcm)
            meta_payload = {
                "schema_version": CACHE_SCHEMA_VERSION,
                "namespace": namespace,
                "sha256": digest,
                "bytes": len(pcm),
                "created_at": time.time(),
                "expires_at": expires_at,
                "meta": meta,
            }
            meta_tmp.write_text(json.dumps(meta_payload), encoding="utf-8")
            os.replace(pcm_tmp, pcm_final)
            os.replace(meta_tmp, meta_final)
            if os.name != "nt":
                os.chmod(pcm_final, 0o600)
                os.chmod(meta_final, 0o600)
        except OSError:
            pass

    def _enforce_disk_bounds(self) -> None:
        """Enforce bounded disk size & entry count via LRU eviction (prioritize keeping static phrases)."""
        entries: list[tuple[int, float, int, Path, Path]] = []
        total_bytes = 0
        for priority, ns in ((0, "turns"), (1, "static")):
            ns_dir = self.cache_dir / ns
            if not ns_dir.is_dir():
                continue
            for p in ns_dir.glob("*.pcm"):
                try:
                    st = p.stat()
                    total_bytes += st.st_size
                    entries.append((priority, st.st_mtime, st.st_size, p, p.with_suffix(".json")))
                except OSError:
                    continue
        if total_bytes <= self.max_disk_bytes and len(entries) <= self.max_disk_entries:
            return
        # Evict oldest `turns` first, then oldest `static`
        entries.sort(key=lambda item: (item[0], item[1]))
        count = len(entries)
        for _prio, _mtime, size, pcm_p, meta_p in entries:
            if total_bytes <= self.max_disk_bytes and count <= self.max_disk_entries:
                break
            pcm_p.unlink(missing_ok=True)
            meta_p.unlink(missing_ok=True)
            total_bytes -= size
            count -= 1

    def clear(self, namespace: str = "all") -> dict[str, int]:
        removed_mem = 0
        removed_disk = 0
        with self._lock:
            if namespace == "all":
                removed_mem = len(self._mem)
                self._mem.clear()
                self._session_map.clear()
            else:
                keys = [k for k, v in self._mem.items() if v.namespace == namespace]
                for k in keys:
                    self._mem.pop(k, None)
                    removed_mem += 1
                if namespace == "session":
                    self._session_map.clear()
        targets = ("static", "turns") if namespace == "all" else (namespace,) if namespace in ("static", "turns") else ()
        for ns in targets:
            ns_dir = self.cache_dir / ns
            if not ns_dir.is_dir():
                continue
            for f in ns_dir.iterdir():
                if f.is_file():
                    try:
                        f.unlink()
                        if f.suffix == ".pcm":
                            removed_disk += 1
                    except OSError:
                        pass
        if namespace in {"all", "dynamic_text"}:
            removed_mem += self.dynamic_text_cache.clear()
        return {"removed_mem": removed_mem, "removed_disk": removed_disk}

    def stats(self) -> dict[str, Any]:
        disk_bytes = 0
        static_files = 0
        turn_files = 0
        for ns in ("static", "turns"):
            ns_dir = self.cache_dir / ns
            if not ns_dir.is_dir():
                continue
            for p in ns_dir.glob("*.pcm"):
                try:
                    disk_bytes += p.stat().st_size
                    if ns == "static":
                        static_files += 1
                    else:
                        turn_files += 1
                except OSError:
                    continue
        with self._lock:
            total_hits = self.hits_static + self.hits_exact_turn + self.hits_session + self.hits_inflight_dedup
            total_lookups = total_hits + self.misses
            hit_pct = round((total_hits / total_lookups) * 100.0, 1) if total_lookups > 0 else 0.0
            mem_bytes = sum(len(v.pcm) for v in self._mem.values())
            return {
                "cache_dir": str(self.cache_dir),
                "schema_version": CACHE_SCHEMA_VERSION,
                "hit_rate_pct": hit_pct,
                "hits_total": total_hits,
                "hits_static": self.hits_static,
                "hits_exact_turn": self.hits_exact_turn,
                "hits_dynamic_audio": self.hits_exact_turn,
                "hits_session": self.hits_session,
                "hits_inflight_dedup": self.hits_inflight_dedup,
                "misses": self.misses,
                "privacy_skipped_disk": self.privacy_skipped_disk,
                "corrupt_rejected": self.corrupt_rejected,
                "mem_entries": len(self._mem),
                "mem_kb": round(mem_bytes / 1024.0, 1),
                "session_entries": len(self._session_map),
                "disk_static_entries": static_files,
                "disk_turn_entries": turn_files,
                "disk_dynamic_audio_entries": turn_files,
                "disk_kb": round(disk_bytes / 1024.0, 1),
                "disk_cap_mb": round(self.max_disk_bytes / (1024 * 1024), 1),
                "dynamic_text_cache": self.dynamic_text_cache.stats(),
            }


# ── 4. Centralized Voice Resource Manager ─────────────────────────────────────

class PrioritySynthesisGate:
    """Bounded concurrency gate prioritizing interactive speech ahead of background announcements."""

    def __init__(self, max_concurrent: int = 2) -> None:
        self.max_concurrent = max(1, max_concurrent)
        self._active = 0
        self._interactive_waiters: deque[asyncio.Future[None]] = deque()
        self._background_waiters: deque[asyncio.Future[None]] = deque()

    async def acquire(self, priority: str = "interactive") -> None:
        is_bg = priority == "background"
        # Reserve headroom for interactive speech when background traffic competes
        limit = max(1, self.max_concurrent - 1) if (is_bg and self.max_concurrent > 1) else self.max_concurrent
        if self._active < limit and (not is_bg or not self._interactive_waiters):
            self._active += 1
            return
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        if is_bg:
            self._background_waiters.append(fut)
        else:
            self._interactive_waiters.append(fut)
        try:
            await fut
        except BaseException:
            if not fut.done():
                try:
                    (self._background_waiters if is_bg else self._interactive_waiters).remove(fut)
                except ValueError:
                    pass
            else:
                self.release()
            raise

    def release(self) -> None:
        self._active = max(0, self._active - 1)
        # Always wake interactive waiters before background waiters
        while self._interactive_waiters and self._active < self.max_concurrent:
            fut = self._interactive_waiters.popleft()
            if not fut.done():
                self._active += 1
                fut.set_result(None)
                return
        bg_limit = max(1, self.max_concurrent - 1) if self.max_concurrent > 1 else self.max_concurrent
        while self._background_waiters and self._active < bg_limit and not self._interactive_waiters:
            fut = self._background_waiters.popleft()
            if not fut.done():
                self._active += 1
                fut.set_result(None)
                return


class VoiceResourceManager:
    """
    Central authority coordinating:
    - Voice-exclusive Gemini credentials (`FRIDAY_VOICE_GEMINI_KEY_{A,B,C}`)
    - Project-level quota tracking & non-circumvention selection policy
    - Priority backpressure & concurrency control
    - ConversationSpeechComposer
    - MultiLayerVoiceCache + in-flight deduplication
    - Redacted non-secret usage analytics
    """

    def __init__(self, *, cache_dir: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._resources: OrderedDict[str, VoiceResourceRecord] = OrderedDict()
        self._projects: dict[str, ProjectQuotaBucket] = {}
        self._selection_policy: str = "primary_only"
        self._active_resource_id: str = "gemini_project_a"
        self._allow_quota_bypass_rotation: bool = False  # Strictly FALSE by policy
        self._recent_failures: deque[dict[str, Any]] = deque(maxlen=25)
        self._priority_gate: PrioritySynthesisGate | None = None
        self._active_synthesis_count = 0
        self._max_concurrency = 2

        self.cache = MultiLayerVoiceCache(cache_dir=cache_dir)
        self.composer = ConversationSpeechComposer()
        self.reload_credentials()

    def reload_credentials(self) -> None:
        env = _read_voice_env_map()
        policy = env.get("FRIDAY_VOICE_SELECTION_POLICY", "primary_only").strip().lower()
        if policy not in {"primary_only", "explicit_project", "authorized_failover"}:
            policy = "primary_only"

        with self._lock:
            self._selection_policy = policy
            self._allow_quota_bypass_rotation = False  # Hard compliance guardrail: NEVER circumvent free-tier quotas
            prev_resources = dict(self._resources)
            self._resources.clear()

            seen_fingerprints: dict[str, tuple[str, str]] = {}  # fp -> (resource_id, project_id)
            loaded_slots = 0

            for slot in ("A", "B", "C"):
                raw_key = env.get(f"FRIDAY_VOICE_GEMINI_KEY_{slot}", "").strip()
                if not raw_key:
                    continue
                loaded_slots += 1
                res_id = f"gemini_project_{slot.lower()}"
                proj_id = env.get(f"FRIDAY_VOICE_GEMINI_PROJECT_{slot}", f"project_{slot.lower()}").strip() or f"project_{slot.lower()}"
                tier = env.get(f"FRIDAY_VOICE_GEMINI_TIER_{slot}", "free").strip().lower() or "free"
                enabled = env.get(f"FRIDAY_VOICE_GEMINI_ENABLED_{slot}", "true").strip().lower() not in {"0", "false", "no", "off"}
                fp = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:10]
                key_kind = (
                    "aistudio_aiza"
                    if raw_key.startswith("AIza")
                    else ("gcloud_aq" if raw_key.startswith("AQ.") else "other")
                )

                duplicate_of: str | None = None
                if fp in seen_fingerprints:
                    dup_res_id, dup_proj_id = seen_fingerprints[fp]
                    duplicate_of = dup_res_id
                    proj_id = dup_proj_id  # Identical credentials MUST share one quota bucket!
                else:
                    seen_fingerprints[fp] = (res_id, proj_id)

                prev = prev_resources.get(res_id)
                rec = VoiceResourceRecord(
                    resource_id=res_id,
                    slot=slot,
                    project_id=proj_id,
                    tier=tier,
                    enabled=enabled,
                    key_kind=key_kind,
                    key_fingerprint_10=fp,
                    duplicate_of=duplicate_of,
                    _secret_key=raw_key,
                    health=prev.health if prev and prev.key_fingerprint_10 == fp else "unverified",
                    model_access=list(prev.model_access) if prev and prev.key_fingerprint_10 == fp else [],
                    last_success_at=prev.last_success_at if prev else None,
                    last_failure_at=prev.last_failure_at if prev else None,
                    last_failure_kind=prev.last_failure_kind if prev else None,
                    requests_today=prev.requests_today if prev else 0,
                    quota_errors_today=prev.quota_errors_today if prev else 0,
                )
                self._resources[res_id] = rec
                if proj_id not in self._projects:
                    self._projects[proj_id] = ProjectQuotaBucket(project_id=proj_id, tier=tier)

            # Backward-compatible fallback if operator hasn't migrated legacy GEMINI_API_KEY yet
            if loaded_slots == 0:
                legacy_key = env.get("GEMINI_API_KEY", "").strip()
                if legacy_key:
                    fp = hashlib.sha256(legacy_key.encode("utf-8")).hexdigest()[:10]
                    key_kind = "aistudio_aiza" if legacy_key.startswith("AIza") else ("gcloud_aq" if legacy_key.startswith("AQ.") else "other")
                    rec = VoiceResourceRecord(
                        resource_id="gemini_legacy_primary",
                        slot="LEGACY",
                        project_id="legacy_default_project",
                        tier="free",
                        enabled=True,
                        key_kind=key_kind,
                        key_fingerprint_10=fp,
                        _secret_key=legacy_key,
                    )
                    self._resources[rec.resource_id] = rec
                    if rec.project_id not in self._projects:
                        self._projects[rec.project_id] = ProjectQuotaBucket(project_id=rec.project_id, tier="free")

            configured_active = env.get("FRIDAY_VOICE_ACTIVE_RESOURCE", "").strip()
            if configured_active and configured_active in self._resources:
                self._active_resource_id = configured_active
            elif self._active_resource_id not in self._resources and self._resources:
                self._active_resource_id = next(iter(self._resources.keys()))

    def redact_secrets(self, text: str) -> str:
        """Guaranteed secret scrubbing before any error string or diagnostic message is logged or returned."""
        out = str(text or "")
        with self._lock:
            for rec in self._resources.values():
                if rec._secret_key and rec._secret_key in out:
                    out = out.replace(rec._secret_key, "[REDACTED_VOICE_KEY]")
        out = re.sub(r"\b(?:AIza[0-9A-Za-z_-]{12,}|AQ\.[0-9A-Za-z_-]{12,})\b", "[REDACTED_VOICE_KEY]", out)
        return out

    def has_any_credential(self) -> bool:
        with self._lock:
            return any(r.enabled and bool(r._secret_key) for r in self._resources.values())

    def set_active_resource(self, resource_id: str) -> dict[str, Any]:
        with self._lock:
            if resource_id not in self._resources:
                raise KeyError(f"Unknown voice resource: {resource_id}")
            rec = self._resources[resource_id]
            if not rec.enabled:
                raise ValueError(f"Voice resource {resource_id} is disabled.")
            self._active_resource_id = resource_id
            bucket = self._projects[rec.project_id]
            return {"ok": True, "active_resource_id": resource_id, "resource": rec.public_dict(bucket)}

    def select_resource_and_models(
        self,
        candidate_models: list[str],
    ) -> tuple[VoiceResourceRecord | None, list[str], tuple[str, int, str] | None]:
        """
        Explicit non-circumvention credential selection policy.
        Returns (selected_record, ready_models, error_tuple_or_none).
        error_tuple = (error_code, http_status, safe_message)
        """
        now_m = time.monotonic()
        with self._lock:
            if not self._resources:
                return None, [], (
                    "tts_not_configured",
                    503,
                    "Friday's Gemini Aoede voice service has no authorized voice credential configured.",
                )

            ordered_ids: list[str] = []
            if self._active_resource_id in self._resources:
                ordered_ids.append(self._active_resource_id)

            # In `authorized_failover`, non-quota failures (e.g. auth/transient 5xx) may check other enabled
            # distinct-project resources ONLY if they are not blocked for free-tier quota bypass.
            if self._selection_policy == "authorized_failover":
                for rid in self._resources:
                    if rid not in ordered_ids:
                        ordered_ids.append(rid)

            last_block: tuple[str, int, str] | None = None
            seen_projects: set[str] = set()

            for idx, rid in enumerate(ordered_ids):
                rec = self._resources[rid]
                if not rec.enabled or not rec._secret_key:
                    continue
                if rec.project_id in seen_projects:
                    continue
                seen_projects.add(rec.project_id)
                bucket = self._projects[rec.project_id]

                if rec.health in {"auth_invalid", "permission_denied"} and bucket.cooldown_until > now_m:
                    last_block = (
                        "tts_auth_error",
                        503,
                        f"Active voice resource ({rec.resource_id}) failed authentication/permissions.",
                    )
                    continue

                if bucket.cooldown_until > now_m:
                    rem = max(1, int(round(bucket.cooldown_until - now_m)))
                    reason = bucket.cooldown_reason or "rate_limit_rpm"
                    last_block = (
                        "tts_rate_limited",
                        429,
                        f"Friday's Gemini Aoede voice resource ({rec.resource_id}) is quota-limited ({reason}). Retry in {rem}s.",
                    )
                    # STRICT COMPLIANCE: NEVER auto-rotate away from a free-tier project due to quota exhaustion!
                    if rec.tier == "free" or self._selection_policy != "authorized_failover":
                        return None, [], last_block
                    continue

                compat = [m for m in candidate_models if m not in rec.incompatible_models]
                ready = bucket.available_models(compat, now_m)
                if not ready:
                    next_avail = min(
                        (bucket.model_cooldowns.get(m, now_m + 30.0) for m in compat),
                        default=now_m + 30.0,
                    )
                    rem = max(1, int(round(next_avail - now_m)))
                    last_block = (
                        "tts_rate_limited",
                        429,
                        f"Friday's Gemini Aoede models on {rec.resource_id} are cooling down. Retry in {rem}s.",
                    )
                    if rec.tier == "free" or self._selection_policy != "authorized_failover":
                        return None, [], last_block
                    continue

                # If this is a secondary resource in failover mode, ensure primary wasn't quota-blocked
                if idx > 0 and last_block and last_block[0] == "tts_rate_limited" and rec.tier == "free":
                    return None, [], last_block

                return rec, ready, None

            return None, [], last_block or (
                "tts_unavailable",
                503,
                "No healthy authorized Gemini Aoede voice resource is currently available.",
            )

    def mark_dispatch_start(self, resource_id: str) -> None:
        with self._lock:
            rec = self._resources.get(resource_id)
            if not rec:
                return
            rec._roll_day()
            rec.in_flight += 1
            rec.requests_today += 1
            bucket = self._projects[rec.project_id]
            bucket.in_flight += 1
            bucket.record_dispatch()
            self._active_synthesis_count += 1

    def mark_dispatch_end(self, resource_id: str) -> None:
        with self._lock:
            rec = self._resources.get(resource_id)
            if rec:
                rec.in_flight = max(0, rec.in_flight - 1)
                bucket = self._projects[rec.project_id]
                bucket.in_flight = max(0, bucket.in_flight - 1)
            self._active_synthesis_count = max(0, self._active_synthesis_count - 1)

    def record_success(self, resource_id: str, model_name: str, *, tokens_used: int = 0) -> None:
        with self._lock:
            rec = self._resources.get(resource_id)
            if not rec:
                return
            rec._roll_day()
            rec.health = "healthy"
            rec.last_success_at = _utc_iso_now()
            rec.last_failure_kind = None
            rec.last_failure_detail = None
            if tokens_used > 0:
                rec.tokens_today += tokens_used
                bucket = self._projects[rec.project_id]
                bucket._roll_day()
                bucket.tokens_today += tokens_used
            if model_name and model_name not in rec.model_access:
                rec.model_access.append(model_name)

    def record_usage_tokens(self, resource_id: str, total_tokens: int) -> None:
        if total_tokens <= 0:
            return
        with self._lock:
            rec = self._resources.get(resource_id)
            if not rec:
                return
            rec._roll_day()
            rec.tokens_today += total_tokens
            bucket = self._projects[rec.project_id]
            bucket._roll_day()
            bucket.tokens_today += total_tokens

    def record_failure(
        self,
        resource_id: str,
        model_name: str,
        *,
        status_code: int,
        body_text: str = "",
        retry_after_header: str = "",
        explicit_kind: str | None = None,
    ) -> tuple[str, float, bool]:
        if explicit_kind:
            kind, cooldown, retryable = explicit_kind, 15.0, True
        else:
            kind, cooldown, retryable = classify_gemini_http_failure(
                status_code, body_text, retry_after_header
            )

        safe_detail = self.redact_secrets(body_text)[:180]
        now_m = time.monotonic()
        now_iso = _utc_iso_now()

        with self._lock:
            rec = self._resources.get(resource_id)
            if rec:
                rec._roll_day()
                rec.last_failure_at = now_iso
                rec.last_failure_kind = kind
                rec.last_failure_detail = safe_detail or kind
                bucket = self._projects[rec.project_id]
                bucket._roll_day()

                if kind == "auth_error":
                    rec.health = "auth_invalid"
                    bucket.cooldown_until = now_m + cooldown
                    bucket.cooldown_reason = kind
                elif kind == "permission_error":
                    rec.health = "permission_denied"
                    bucket.cooldown_until = now_m + cooldown
                    bucket.cooldown_reason = kind
                elif kind == "model_unavailable":
                    rec.incompatible_models.add(model_name)
                    bucket.model_cooldowns[model_name] = now_m + cooldown
                elif kind == "daily_quota_exhausted":
                    rec.health = "quota_exhausted"
                    rec.quota_errors_today += 1
                    bucket.quota_errors_today += 1
                    bucket.model_cooldowns[model_name] = now_m + cooldown
                elif kind in {"rate_limit_rpm", "concurrency_limit"}:
                    rec.health = "rate_limited"
                    rec.quota_errors_today += 1
                    bucket.quota_errors_today += 1
                    bucket.model_cooldowns[model_name] = now_m + cooldown
                else:
                    rec.health = "degraded"

            self._recent_failures.appendleft(
                {
                    "timestamp": now_iso,
                    "resource_id": resource_id,
                    "model": model_name,
                    "status_code": status_code,
                    "failure_kind": kind,
                    "cooldown_sec": cooldown,
                }
            )
        _LOG.warning(
            "voice_resource_failure resource=%s model=%s status=%s kind=%s cooldown_s=%s",
            resource_id,
            model_name,
            status_code,
            kind,
            cooldown,
        )
        return kind, cooldown, retryable

    async def validate_resource(self, resource_id: str | None = None) -> dict[str, Any]:
        """Safely probe model catalog access for one or all registered voice credentials (never prints keys)."""
        with self._lock:
            targets = (
                [self._resources[resource_id]]
                if resource_id and resource_id in self._resources
                else list(self._resources.values())
            )
        results: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=12.0) as client:
            for rec in targets:
                if not rec._secret_key:
                    results.append({"resource_id": rec.resource_id, "ok": False, "health": "missing_key"})
                    continue
                if os.getenv("PYTEST_CURRENT_TEST") and not os.getenv("FRIDAY_TTS_LIVE_TEST"):
                    with self._lock:
                        rec.health = "healthy"
                        rec.model_access = [CANONICAL_PRIMARY_MODEL, CANONICAL_SECONDARY_MODEL]
                        rec.last_success_at = _utc_iso_now()
                        bucket = self._projects[rec.project_id]
                        results.append({"resource_id": rec.resource_id, "ok": True, "resource": rec.public_dict(bucket)})
                    continue
                try:
                    resp = await client.get(
                        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                        headers={"x-goog-api-key": rec._secret_key},
                    )
                    if resp.status_code == 200:
                        models = resp.json().get("models") or []
                        tts_models = [
                            str(m.get("name", "")).replace("models/", "")
                            for m in models
                            if "tts" in str(m.get("name", "")).lower()
                        ]
                        with self._lock:
                            rec.health = "healthy"
                            rec.model_access = tts_models
                            rec.last_success_at = _utc_iso_now()
                            rec.last_failure_kind = None
                            bucket = self._projects[rec.project_id]
                            results.append({"resource_id": rec.resource_id, "ok": True, "resource": rec.public_dict(bucket)})
                    else:
                        kind, _, _ = self.record_failure(
                            rec.resource_id, "models.list", status_code=resp.status_code, body_text=resp.text
                        )
                        with self._lock:
                            bucket = self._projects[rec.project_id]
                            results.append({
                                "resource_id": rec.resource_id,
                                "ok": False,
                                "failure_kind": kind,
                                "resource": rec.public_dict(bucket),
                            })
                except Exception as exc:
                    self.record_failure(
                        rec.resource_id,
                        "models.list",
                        status_code=0,
                        body_text=type(exc).__name__,
                        explicit_kind="network_timeout",
                    )
                    results.append({"resource_id": rec.resource_id, "ok": False, "failure_kind": "network_timeout"})
        return {"ok": all(r.get("ok") for r in results) if results else False, "results": results}

    def get_priority_gate(self) -> PrioritySynthesisGate:
        if self._priority_gate is None:
            self._priority_gate = PrioritySynthesisGate(self._max_concurrency)
        return self._priority_gate

    def diagnostics_snapshot(self, *, voice_config: dict[str, Any], metrics: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            resources = [
                rec.public_dict(self._projects[rec.project_id])
                for rec in self._resources.values()
            ]
            active_rec = self._resources.get(self._active_resource_id)
            active_health = active_rec.health if active_rec else "unconfigured"
            last_success = active_rec.last_success_at if active_rec else None
            projects = []
            for pid, b in self._projects.items():
                b._roll_day()
                projects.append(
                    {
                        "project_id": pid,
                        "tier": b.tier,
                        "requests_today_measured": b.requests_today,
                        "requests_last_minute": b.count_last_minute(),
                        "quota_errors_today_measured": b.quota_errors_today,
                        "tokens_today_measured": b.tokens_today,
                        "in_flight": b.in_flight,
                        "quota_state": b.quota_state(),
                        "remaining_quota": None,
                        "remaining_quota_status": "unknown",
                    }
                )
            recent_failures = list(self._recent_failures)
            total_today = sum(r["requests_today_measured"] for r in resources)
            quota_errs_today = sum(r["quota_errors_today_measured"] for r in resources)
            tokens_today = sum(r["tokens_today_measured"] for r in resources)
            active_synth = self._active_synthesis_count
            policy = self._selection_policy
            active_id = self._active_resource_id

        req_total = int(metrics.get("requests_total") or 0)
        err_total = int(metrics.get("failed_requests") or 0) + int(metrics.get("rate_limited_requests") or 0)
        error_rate_pct = round((err_total / req_total) * 100.0, 1) if req_total > 0 else 0.0

        return {
            "ok": True,
            "voice": voice_config,
            "active_resource_id": active_id,
            "active_resource_health": active_health,
            "last_success_at": last_success,
            "selection_policy": policy,
            "quota_bypass_rotation_allowed": False,
            "active_synthesis_sessions": active_synth,
            "max_concurrent_synthesis": self._max_concurrency,
            "requests_today_measured": total_today,
            "quota_errors_today_measured": quota_errs_today,
            "tokens_today_measured": tokens_today,
            "error_rate_pct": error_rate_pct,
            "remaining_quota": None,
            "remaining_quota_status": "unknown",
            "resources": resources,
            "projects": projects,
            "cache": self.cache.stats(),
            "metrics": metrics,
            "recent_failures": recent_failures,
        }


VOICE_RESOURCE_MANAGER = VoiceResourceManager()
