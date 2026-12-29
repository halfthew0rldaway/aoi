"""
Deepgram Voice Provider Adapter for Friday / AOI (Reversible Migration).

Verified live against Deepgram API:
- Streaming & Batch STT: Deepgram Nova-3 (`wss://api.deepgram.com/v1/listen`, `https://api.deepgram.com/v1/listen`)
  with `model=nova-3`, `language=en-US`, `interim_results=true`, `smart_format=true`, `punctuate=true`,
  `vad_events=true`, configurable `endpointing` (default 350ms — never 10ms), and bounded Nova-3 `keyterm`
  prompting.
- Streaming & Batch TTS: Deepgram Flux TTS (`/v2/speak`, `wss://api.deepgram.com/v2/speak` &
  `https://api.deepgram.com/v2/speak`) using:
    * `flux-jess-en`   (Jess — American female, initial candidate)
    * `flux-sienna-en` (Sienna — American female, configurable comparison voice)
  Output format: raw 24 kHz 16-bit mono PCM (`encoding=linear16&sample_rate=24000`), matching AOI & Desktop
  streaming audio pipelines natively with ~340ms TTFA and native WebSocket `Interrupt` cancellation.

Reversibility & Safety:
- Controlled via `FRIDAY_VOICE_PROVIDER` (`deepgram` | `gemini`) and `FRIDAY_GEMINI_VOICE_STATUS`.
- When `deepgram` is active, Gemini voice generation/STT is explicitly disabled (`disabled_temporarily`)
  and NEVER invoked as a silent fallback.
- All Deepgram credentials stay strictly server-side in `os.environ` / gitignored `bridge/.env`.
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
import urllib.parse
import weakref
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

_LOG = logging.getLogger("aoi.voice.deepgram")

DEEPGRAM_LISTEN_WS_URL = "wss://api.deepgram.com/v1/listen"
DEEPGRAM_LISTEN_HTTP_URL = "https://api.deepgram.com/v1/listen"
DEEPGRAM_SPEAK_V1_WS_URL = "wss://api.deepgram.com/v1/speak"
DEEPGRAM_SPEAK_V1_HTTP_URL = "https://api.deepgram.com/v1/speak"
DEEPGRAM_SPEAK_V2_WS_URL = "wss://api.deepgram.com/v2/speak"
DEEPGRAM_SPEAK_V2_HTTP_URL = "https://api.deepgram.com/v2/speak"

DEEPGRAM_STT_MODEL_DEFAULT = "nova-3"
DEEPGRAM_STT_LANGUAGE_DEFAULT = "multi"
DEEPGRAM_ENDPOINTING_MS_DEFAULT = 350
DEEPGRAM_UTTERANCE_END_MS_DEFAULT = 1100
DEEPGRAM_TTS_SAMPLE_RATE = 24000
DEEPGRAM_TTS_CHANNELS = 1
DEEPGRAM_MAX_KEYTERMS = 45

DEEPGRAM_TTS_VOICES: dict[str, dict[str, str]] = {
    "jess": {
        "voice_key": "jess",
        "voice_id": "deepgram:jess",
        "voice_name": "Jess",
        "tts_provider": "deepgram_jess",
        "model": "flux-jess-en",
        "endpoint": "/v2/speak",
        "language": "en-US",
        "accent": "American English",
        "gender": "female",
        "characteristic": "Natural Conversational",
        "label": "Friday · Deepgram Jess (American English)",
    },
    "sienna": {
        "voice_key": "sienna",
        "voice_id": "deepgram:sienna",
        "voice_name": "Sienna",
        "tts_provider": "deepgram_sienna",
        "model": "flux-sienna-en",
        "endpoint": "/v2/speak",
        "language": "en-US",
        "accent": "American English",
        "gender": "female",
        "characteristic": "Warm Expressive",
        "label": "Friday · Deepgram Sienna (American English)",
    },
    "pandora": {
        "voice_key": "pandora",
        "voice_id": "deepgram:pandora",
        "voice_name": "Pandora",
        "tts_provider": "deepgram_pandora",
        "model": "aura-2-pandora-en",
        "endpoint": "/v1/speak",
        "language": "en-GB",
        "accent": "British English",
        "gender": "female",
        "characteristic": "Smooth, Calm, Melodic",
        "label": "Friday · Deepgram Pandora (British English)",
    },
    "draco": {
        "voice_key": "draco",
        "voice_id": "deepgram:draco",
        "voice_name": "Draco",
        "tts_provider": "deepgram_draco",
        "model": "aura-2-draco-en",
        "endpoint": "/v1/speak",
        "language": "en-GB",
        "accent": "British English",
        "gender": "male",
        "characteristic": "Warm, Approachable",
        "label": "Friday · Deepgram Draco (British English)",
    },
}

_RUNTIME_LOCK = threading.Lock()
_RUNTIME_OVERRIDES: dict[str, Any] = {}
_ENV_FILE_PATH = Path(__file__).resolve().parent / ".env"
# Cache parsed bridge/.env: (last_stat_mono, mtime_ns, size, parsed_map)
_DOTENV_CACHE: tuple[float, int, int, dict[str, str]] | None = None
_DOTENV_STAT_TTL_S = 2.0


def _read_dotenv_cached() -> dict[str, str]:
    global _DOTENV_CACHE
    now_mono = time.monotonic()
    cached = _DOTENV_CACHE
    if cached is not None and (now_mono - cached[0]) < _DOTENV_STAT_TTL_S:
        return cached[3]
    try:
        st = _ENV_FILE_PATH.stat()
    except OSError:
        _DOTENV_CACHE = (now_mono, -1, -1, {})
        return {}
    if cached is not None and cached[1] == st.st_mtime_ns and cached[2] == st.st_size:
        _DOTENV_CACHE = (now_mono, st.st_mtime_ns, st.st_size, cached[3])
        return cached[3]
    parsed: dict[str, str] = {}
    try:
        for raw_line in _ENV_FILE_PATH.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if key and val:
                parsed[key] = val
    except OSError:
        parsed = {}
    _DOTENV_CACHE = (now_mono, st.st_mtime_ns, st.st_size, parsed)
    return parsed


def _read_env_map() -> dict[str, str]:
    """Read voice config from gitignored bridge/.env (outside pytest unless opted in) + os.environ."""
    read_dotenv = (not os.getenv("PYTEST_CURRENT_TEST")) or os.getenv("FRIDAY_VOICE_READ_DOTENV") == "1"
    out = dict(_read_dotenv_cached()) if read_dotenv else {}
    for k, v in os.environ.items():
        if k.startswith(("FRIDAY_", "DEEPGRAM_", "GEMINI_")):
            if v.strip():
                out[k] = v.strip()
    return out


def get_deepgram_api_key() -> str:
    """Return Deepgram API key strictly for server-side outbound auth headers (never log/return to clients)."""
    env = _read_env_map()
    return env.get("DEEPGRAM_API_KEY", "").strip()


def get_deepgram_key_fingerprint() -> str:
    key = get_deepgram_api_key()
    if not key:
        return ""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]


def get_deepgram_project_id() -> str:
    env = _read_env_map()
    return env.get("FRIDAY_DEEPGRAM_PROJECT_ID", "").strip() or "deepgram_default"


def resolve_deepgram_tts_voice(voice_hint: str | None = None) -> dict[str, str]:
    """Resolve requested Deepgram TTS voice (`jess` default American, `sienna` American, `pandora`/`draco` British).

    Never silently swaps the configured `jess` voice to another voice; exposes exact actual locale/accent.
    """
    with _RUNTIME_LOCK:
        override_voice = str(_RUNTIME_OVERRIDES.get("deepgram_voice") or "").strip().lower()
    env = _read_env_map()
    raw = (
        (voice_hint or "").strip().lower()
        or override_voice
        or env.get("FRIDAY_DEEPGRAM_TTS_VOICE", "jess").strip().lower()
    )
    for key in ("pandora", "draco", "sienna", "jess"):
        if key in raw:
            return dict(DEEPGRAM_TTS_VOICES[key])
    return dict(DEEPGRAM_TTS_VOICES["jess"])


def get_deepgram_endpointing_ms() -> int:
    with _RUNTIME_LOCK:
        ov = _RUNTIME_OVERRIDES.get("endpointing_ms")
    if isinstance(ov, int) and 150 <= ov <= 2000:
        return ov
    env = _read_env_map()
    raw = env.get("FRIDAY_DEEPGRAM_ENDPOINTING_MS", str(DEEPGRAM_ENDPOINTING_MS_DEFAULT))
    try:
        val = int(raw)
        # Guardrail: never allow ultra-short Playground 10ms endpointing that chops mid-sentence pauses
        return max(150, min(2000, val))
    except ValueError:
        return DEEPGRAM_ENDPOINTING_MS_DEFAULT


def get_deepgram_stt_fallback_policy() -> str:
    """Explicit fallback policy if Deepgram STT becomes unavailable (`local_sherpa` | `none` — NEVER Gemini)."""
    env = _read_env_map()
    pol = env.get("FRIDAY_DEEPGRAM_STT_FALLBACK", "local_sherpa").strip().lower()
    if pol in {"local_sherpa", "none"}:
        return pol
    return "none"


def get_deepgram_tts_fallback_policy() -> str:
    """Explicit fallback policy if Deepgram TTS becomes unavailable (`none` — NEVER Gemini)."""
    env = _read_env_map()
    pol = env.get("FRIDAY_DEEPGRAM_TTS_FALLBACK", "none").strip().lower()
    # Hard guardrail: never silently fall back to Gemini
    if pol == "gemini":
        return "none"
    return pol or "none"


def get_voice_provider_status() -> dict[str, Any]:
    """Authoritative voice provider & reversible switch status."""
    env = _read_env_map()
    with _RUNTIME_LOCK:
        ov_provider = str(_RUNTIME_OVERRIDES.get("voice_provider") or "").strip().lower()
        ov_voice = str(_RUNTIME_OVERRIDES.get("deepgram_voice") or "").strip().lower()
        ov_ep = _RUNTIME_OVERRIDES.get("endpointing_ms")

    provider = ov_provider or env.get("FRIDAY_VOICE_PROVIDER", "").strip().lower()
    if provider not in {"deepgram", "gemini"}:
        # Respect explicit FRIDAY_TTS_PROVIDER when FRIDAY_VOICE_PROVIDER is unset
        tts_prov = env.get("FRIDAY_TTS_PROVIDER", "").strip().lower()
        if tts_prov == "deepgram":
            provider = "deepgram"
        else:
            provider = "gemini"

    raw_voice = ov_voice or env.get("FRIDAY_DEEPGRAM_TTS_VOICE", "jess").strip().lower()
    dg_voice = dict(DEEPGRAM_TTS_VOICES["jess"])
    for key in ("pandora", "draco", "sienna", "jess"):
        if key in raw_voice:
            dg_voice = dict(DEEPGRAM_TTS_VOICES[key])
            break

    dg_key = env.get("DEEPGRAM_API_KEY", "").strip()
    dg_configured = bool(dg_key)
    dg_fp = hashlib.sha256(dg_key.encode("utf-8")).hexdigest()[:10] if dg_key else ""
    dg_project = env.get("FRIDAY_DEEPGRAM_PROJECT_ID", "").strip() or "deepgram_default"

    if isinstance(ov_ep, int) and 150 <= ov_ep <= 2000:
        endpointing_ms = ov_ep
    else:
        try:
            endpointing_ms = max(150, min(2000, int(env.get("FRIDAY_DEEPGRAM_ENDPOINTING_MS", str(DEEPGRAM_ENDPOINTING_MS_DEFAULT)))))
        except ValueError:
            endpointing_ms = DEEPGRAM_ENDPOINTING_MS_DEFAULT

    stt_fb_raw = env.get("FRIDAY_DEEPGRAM_STT_FALLBACK", "local_sherpa").strip().lower()
    stt_fb = stt_fb_raw if stt_fb_raw in {"local_sherpa", "none"} else "none"
    tts_fb_raw = env.get("FRIDAY_DEEPGRAM_TTS_FALLBACK", "none").strip().lower()
    tts_fb = "none" if tts_fb_raw == "gemini" else (tts_fb_raw or "none")

    if provider == "deepgram":
        gemini_status = "disabled_temporarily"
        stt_provider = "deepgram_nova3"
        tts_provider = dg_voice["tts_provider"]
    else:
        gemini_status = "enabled"
        stt_provider = env.get("FRIDAY_STT_PROVIDER", "gemini_flash").strip().lower() or "gemini_flash"
        tts_provider = "gemini_aoede"

    return {
        "voice_provider": provider,
        "stt_provider": stt_provider,
        "tts_provider": tts_provider,
        "gemini_voice_status": gemini_status,
        "deepgram_configured": dg_configured,
        "deepgram_key_fingerprint": dg_fp,
        "deepgram_project_id": dg_project,
        "deepgram_stt_model": env.get("FRIDAY_DEEPGRAM_STT_MODEL", DEEPGRAM_STT_MODEL_DEFAULT).strip() or DEEPGRAM_STT_MODEL_DEFAULT,
        "deepgram_stt_language": env.get("FRIDAY_DEEPGRAM_STT_LANGUAGE", DEEPGRAM_STT_LANGUAGE_DEFAULT).strip() or DEEPGRAM_STT_LANGUAGE_DEFAULT,
        "deepgram_endpointing_ms": endpointing_ms,
        "deepgram_voice": dg_voice["voice_key"],
        "deepgram_tts_model": dg_voice["model"],
        "deepgram_tts_voice_id": dg_voice["voice_id"],
        "deepgram_tts_voice_name": dg_voice["voice_name"],
        "deepgram_tts_language": dg_voice["language"],
        "deepgram_tts_accent": dg_voice["accent"],
        "deepgram_tts_endpoint": dg_voice["endpoint"],
        "requested_tts_accent": env.get("FRIDAY_TTS_REQUESTED_ACCENT", "British English (en-GB)"),
        "voice_accent_matches_british": dg_voice["language"].lower() == "en-gb",
        "supported_british_alternatives": [
            v for v in DEEPGRAM_TTS_VOICES.values() if v["language"].lower() == "en-gb"
        ],
        "preferred_response_language": env.get("FRIDAY_RESPONSE_LANGUAGE", "en").strip() or "en",
        "input_language_mode": env.get("FRIDAY_INPUT_LANGUAGE", "auto").strip() or "auto",
        "available_deepgram_voices": list(DEEPGRAM_TTS_VOICES.values()),
        "stt_fallback_policy": stt_fb,
        "tts_fallback_policy": tts_fb,
        "allow_silent_gemini_fallback": False,
        "reversible": True,
    }


def is_deepgram_voice_active() -> bool:
    return get_voice_provider_status()["voice_provider"] == "deepgram"


def is_gemini_voice_disabled() -> bool:
    status = get_voice_provider_status()
    env = _read_env_map()
    if status["voice_provider"] == "deepgram":
        return True
    return env.get("FRIDAY_GEMINI_VOICE_STATUS", "").strip().lower() == "disabled_temporarily"


def set_runtime_voice_provider(
    *,
    voice_provider: str | None = None,
    deepgram_voice: str | None = None,
    endpointing_ms: int | None = None,
) -> dict[str, Any]:
    """Reversibly switch active voice provider (`deepgram` <-> `gemini`) or Deepgram voice (`jess` <-> `sienna`)."""
    with _RUNTIME_LOCK:
        if voice_provider is not None:
            vp = voice_provider.strip().lower()
            if vp not in {"deepgram", "gemini"}:
                raise ValueError(f"Unsupported voice_provider '{voice_provider}'. Expected 'deepgram' or 'gemini'.")
            _RUNTIME_OVERRIDES["voice_provider"] = vp
        if deepgram_voice is not None:
            dv = deepgram_voice.strip().lower()
            if "sienna" in dv:
                _RUNTIME_OVERRIDES["deepgram_voice"] = "sienna"
            elif "jess" in dv:
                _RUNTIME_OVERRIDES["deepgram_voice"] = "jess"
            else:
                raise ValueError(f"Unsupported Deepgram voice '{deepgram_voice}'. Expected 'jess' or 'sienna'.")
        if endpointing_ms is not None:
            _RUNTIME_OVERRIDES["endpointing_ms"] = max(150, min(2000, int(endpointing_ms)))
    return get_voice_provider_status()


def clear_runtime_voice_overrides() -> None:
    with _RUNTIME_LOCK:
        _RUNTIME_OVERRIDES.clear()


# ── Dynamic Bounded Keyterms Builder (Nova-3 Plain Text Only) ─────────────────

_CORE_AOI_KEYTERMS: tuple[str, ...] = (
    "Friday",
    "Hey Friday",
    "AOI",
    "Spotify",
    "Google Chrome",
    "Chrome",
    "VS Code",
    "Visual Studio Code",
    "Discord",
    "YouTube",
    "YouTube Music",
    "GitHub",
    "Telegram",
    "File Explorer",
    "Windows Terminal",
    "Task Manager",
    "VALORANT",
    "Steam",
    "Alkaline Trio",
    "Alkateri",
    "Deepgram",
    "Nova-3",
    "PocketDock",
    "Beam",
    "Tailscale",
    "Ryzen",
    "Pekayon",
    "Bekasi",
    "Fajr",
    "Dhuhr",
    "Asr",
    "Maghrib",
    "Isha",
)


def _clean_keyterm(raw: str) -> str:
    txt = re.sub(r"[:;|\\/<>\[\]{}()]+", " ", (raw or "").strip())
    txt = re.sub(r"\s+", " ", txt).strip()
    if len(txt) < 2 or len(txt) > 40:
        return ""
    # Reject raw filenames/paths (e.g. spotify.exe)
    if txt.lower().endswith((".exe", ".dll", ".lnk", ".bat", ".ps1")):
        txt = txt.rsplit(".", 1)[0].strip()
    return txt


def build_deepgram_keyterms(
    *,
    app_names: list[str] | None = None,
    aliases: list[str] | None = None,
    extra_terms: list[str] | None = None,
    hotwords_csv: str = "",
    max_terms: int = DEEPGRAM_MAX_KEYTERMS,
) -> list[str]:
    """Build a bounded, deduplicated plain-text keyterm list for Deepgram Nova-3.

    Priority order:
      1. User-confirmed aliases / explicit extra terms (highest relevance).
      2. Hotwords passed with the active request.
      3. Top/recent installed application names (bounded — never dumps 400+ apps).
      4. Curated AOI / music / technical core vocabulary.
    """
    cap = max(5, min(60, int(max_terms)))
    seen: set[str] = set()
    ordered: list[str] = []

    def _add(term: str) -> None:
        if len(ordered) >= cap:
            return
        cleaned = _clean_keyterm(term)
        if not cleaned:
            return
        key = cleaned.lower()
        if key in seen:
            return
        seen.add(key)
        ordered.append(cleaned)

    for src in (aliases or []):
        _add(src)
    for src in (extra_terms or []):
        _add(src)
    if hotwords_csv:
        for tok in hotwords_csv.split(","):
            _add(tok)
    for src in (app_names or [])[:20]:
        _add(src)
    for src in _CORE_AOI_KEYTERMS:
        _add(src)
    return ordered


def build_deepgram_listen_params(
    *,
    model: str | None = None,
    language: str | None = None,
    endpointing_ms: int | None = None,
    utterance_end_ms: int = DEEPGRAM_UTTERANCE_END_MS_DEFAULT,
    sample_rate: int = 16000,
    channels: int = 1,
    streaming: bool = True,
    keyterms: list[str] | None = None,
) -> list[tuple[str, str]]:
    """Build exact verified Deepgram Nova-3 query parameters (using `keyterm`, never Nova-2 `keywords`)."""
    st = get_voice_provider_status()
    eff_model = (model or st["deepgram_stt_model"] or DEEPGRAM_STT_MODEL_DEFAULT).strip()
    eff_lang = (language or st["deepgram_stt_language"] or DEEPGRAM_STT_LANGUAGE_DEFAULT).strip()
    # Default "multi" + id/en hints enables seamless English + Indonesian code-switching (e.g. "play Alkateri").
    # Explicit "en-US" / "en" / "en-GB" stays monolingual English when requested.
    lang_low = eff_lang.lower()
    lang_hints: list[str] = []
    if lang_low in {"auto", "multi", "id", "id-id", "en-id", "id-en"} or lang_low.startswith("id"):
        eff_lang = "multi"
        lang_hints = ["id", "en"]
    elif lang_low in {"en", "en-gb", "en-us"}:
        eff_lang = "en-US"

    eff_ep = max(150, min(2000, int(endpointing_ms if endpointing_ms is not None else st["deepgram_endpointing_ms"])))
    params: list[tuple[str, str]] = [
        ("model", eff_model),
        ("language", eff_lang),
        *[("language_hint", h) for h in lang_hints],
        ("smart_format", "true"),
        ("punctuate", "true"),
    ]
    if streaming:
        params.extend(
            [
                ("encoding", "linear16"),
                ("sample_rate", str(int(sample_rate))),
                ("channels", str(int(channels))),
                ("interim_results", "true"),
                ("vad_events", "true"),
                ("endpointing", str(eff_ep)),
                ("utterance_end_ms", str(max(eff_ep + 400, int(utterance_end_ms)))),
            ]
        )
    for kt in (keyterms if keyterms is not None else build_deepgram_keyterms())[:DEEPGRAM_MAX_KEYTERMS]:
        params.append(("keyterm", kt))
    return params


# ── Phase 2: Utterance-Safe Nova-3 Transcript Accumulator ─────────────────────

@dataclass
class DeepgramTranscriptUpdate:
    event_kind: str  # "vad_speech_started" | "interim" | "segment_final" | "utterance_final" | "metadata"
    raw_transcript: str = ""
    interim_transcript: str = ""
    finalized_segments: list[str] = field(default_factory=list)
    full_utterance: str = ""
    is_final: bool = False
    speech_final: bool = False
    words: list[dict[str, Any]] = field(default_factory=list)
    confidence: float | None = None
    provider_metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_INCOMPLETE_TRAILING_RE = re.compile(
    r"(?:\b(?:and|or|then|but|so|with|for|to|in|on|at|of|from|into|the|a|an|my|that'?s|which\s+is|about|open|launch|start|play|search|find|close|put)|(?:\.\.\.|…))\s*$",
    re.IGNORECASE,
)


def is_incomplete_utterance(text: str) -> bool:
    """Return True when a transcript ends mid-clause (dangling connector/preposition/verb)."""
    clean = re.sub(r"[,.!?;:]+$", "", re.sub(r"\s+", " ", (text or "").strip())).strip()
    if not clean:
        return False
    return bool(_INCOMPLETE_TRAILING_RE.search(clean))


class DeepgramNova3TranscriptAccumulator:
    """Reconstructs complete spoken utterances from Deepgram Nova-3 streaming messages.

    Guarantees:
    - Never treats `speech_final` segment text alone as the full utterance; accumulates all
      prior `is_final=True` segments until `speech_final=True` or `UtteranceEnd`.
    - Never treats `is_final=False` interim text as a final command.
    - Preserves raw transcript, interim transcript, finalized segments, word timing,
      confidence scores, and provider metadata.
    """

    def __init__(self) -> None:
        self._finalized_segments: list[str] = []
        self._finalized_words: list[dict[str, Any]] = []
        self._confidences: list[float] = []
        self._interim_text: str = ""
        self._last_metadata: dict[str, Any] = {}
        self.speech_started_count: int = 0

    def reset_utterance(self) -> None:
        self._finalized_segments.clear()
        self._finalized_words.clear()
        self._confidences.clear()
        self._interim_text = ""

    def current_accumulated_text(self) -> str:
        parts = list(self._finalized_segments)
        if self._interim_text:
            parts.append(self._interim_text)
        return re.sub(r"\s+", " ", " ".join(parts)).strip()

    def avg_confidence(self) -> float | None:
        if not self._confidences:
            return None
        return round(sum(self._confidences) / len(self._confidences), 4)

    def feed_message(self, msg: dict[str, Any]) -> DeepgramTranscriptUpdate | None:
        msg_type = str(msg.get("type") or "")

        if msg_type == "SpeechStarted":
            self.speech_started_count += 1
            return DeepgramTranscriptUpdate(
                event_kind="vad_speech_started",
                raw_transcript=self.current_accumulated_text(),
                interim_transcript=self._interim_text,
                finalized_segments=list(self._finalized_segments),
                provider_metadata={"timestamp": msg.get("timestamp"), "channel": msg.get("channel")},
            )

        if msg_type == "Metadata":
            self._last_metadata = {
                "request_id": msg.get("request_id"),
                "duration_sec": msg.get("duration"),
                "channels": msg.get("channels"),
                "models": msg.get("models"),
                "model_info": msg.get("model_info"),
            }
            return DeepgramTranscriptUpdate(
                event_kind="metadata",
                provider_metadata=dict(self._last_metadata),
            )

        if msg_type == "UtteranceEnd":
            # Only finalize if we have accumulated finalized segments (or pending speech after pause)
            if not self._finalized_segments:
                return None
            full_text = re.sub(r"\s+", " ", " ".join(self._finalized_segments)).strip()
            segs = list(self._finalized_segments)
            words = list(self._finalized_words)
            conf = self.avg_confidence()
            self.reset_utterance()
            return DeepgramTranscriptUpdate(
                event_kind="utterance_final",
                raw_transcript=full_text,
                interim_transcript="",
                finalized_segments=segs,
                full_utterance=full_text,
                is_final=True,
                speech_final=True,
                words=words,
                confidence=conf,
                provider_metadata={"trigger": "UtteranceEnd", "last_word_end": msg.get("last_word_end"), **self._last_metadata},
            )

        if msg_type != "Results":
            return None

        channel = msg.get("channel") or {}
        alts = channel.get("alternatives") or []
        alt = alts[0] if alts and isinstance(alts[0], dict) else {}
        seg_text = re.sub(r"\s+", " ", str(alt.get("transcript") or "")).strip()
        is_final = bool(msg.get("is_final"))
        speech_final = bool(msg.get("speech_final"))
        raw_words = alt.get("words") if isinstance(alt.get("words"), list) else []
        words = [
            {
                "word": w.get("word"),
                "punctuated_word": w.get("punctuated_word", w.get("word")),
                "start": w.get("start"),
                "end": w.get("end"),
                "confidence": w.get("confidence"),
            }
            for w in raw_words
            if isinstance(w, dict)
        ]
        conf_val = alt.get("confidence")
        conf = float(conf_val) if isinstance(conf_val, (int, float)) and conf_val > 0 else None
        meta = {
            "start": msg.get("start"),
            "duration": msg.get("duration"),
            "from_finalize": bool(msg.get("from_finalize")),
            "request_id": (msg.get("metadata") or {}).get("request_id") if isinstance(msg.get("metadata"), dict) else None,
            "model_info": (msg.get("metadata") or {}).get("model_info") if isinstance(msg.get("metadata"), dict) else None,
        }

        if not is_final:
            if not seg_text and not self._finalized_segments:
                return None
            self._interim_text = seg_text
            combined = self.current_accumulated_text()
            return DeepgramTranscriptUpdate(
                event_kind="interim",
                raw_transcript=combined,
                interim_transcript=seg_text,
                finalized_segments=list(self._finalized_segments),
                full_utterance="",
                is_final=False,
                speech_final=False,
                words=list(self._finalized_words) + words,
                confidence=conf if conf is not None else self.avg_confidence(),
                provider_metadata=meta,
            )

        # is_final == True
        if seg_text:
            self._finalized_segments.append(seg_text)
            self._finalized_words.extend(words)
            if conf is not None:
                self._confidences.append(conf)
        self._interim_text = ""

        if speech_final or bool(msg.get("from_finalize")):
            full_text = re.sub(r"\s+", " ", " ".join(self._finalized_segments)).strip()
            if not full_text:
                return None
            # Defer finalizing mid-clause transcripts on normal speech_final so "Open Chrome and..."
            # waits for the rest of the sentence (or UtteranceEnd / explicit finalize).
            if speech_final and not bool(msg.get("from_finalize")) and is_incomplete_utterance(full_text):
                return DeepgramTranscriptUpdate(
                    event_kind="segment_final",
                    raw_transcript=full_text,
                    interim_transcript="",
                    finalized_segments=list(self._finalized_segments),
                    full_utterance="",
                    is_final=True,
                    speech_final=False,
                    words=list(self._finalized_words),
                    confidence=self.avg_confidence(),
                    provider_metadata={**meta, "held_incomplete": True},
                )
            segs = list(self._finalized_segments)
            all_words = list(self._finalized_words)
            avg_c = self.avg_confidence()
            self.reset_utterance()
            return DeepgramTranscriptUpdate(
                event_kind="utterance_final",
                raw_transcript=full_text,
                interim_transcript="",
                finalized_segments=segs,
                full_utterance=full_text,
                is_final=True,
                speech_final=True,
                words=all_words,
                confidence=avg_c,
                provider_metadata=meta,
            )

        # Finalized segment without speech_final yet: user paused briefly and may continue!
        if not self._finalized_segments:
            return None
        combined = re.sub(r"\s+", " ", " ".join(self._finalized_segments)).strip()
        return DeepgramTranscriptUpdate(
            event_kind="segment_final",
            raw_transcript=combined,
            interim_transcript="",
            finalized_segments=list(self._finalized_segments),
            full_utterance="",
            is_final=True,
            speech_final=False,
            words=list(self._finalized_words),
            confidence=self.avg_confidence(),
            provider_metadata=meta,
        )

    def flush_pending(self) -> DeepgramTranscriptUpdate | None:
        """Emit any buffered finalized/interim segments when a session closes explicitly."""
        full_text = self.current_accumulated_text()
        if not full_text:
            return None
        had_interim = bool(self._interim_text)
        segs = list(self._finalized_segments)
        if self._interim_text:
            segs.append(self._interim_text)
        all_words = list(self._finalized_words)
        avg_c = self.avg_confidence()
        self.reset_utterance()
        return DeepgramTranscriptUpdate(
            event_kind="utterance_final",
            raw_transcript=full_text,
            interim_transcript="",
            finalized_segments=segs,
            full_utterance=full_text,
            is_final=True,
            speech_final=True,
            words=all_words,
            confidence=avg_c,
            provider_metadata={
                "trigger": "session_flush",
                "from_interim": had_interim,
                "incomplete": is_incomplete_utterance(full_text),
                **self._last_metadata,
            },
        )


# ── Deepgram Nova-3 HTTP Batch Transcription ──────────────────────────────────

async def transcribe_wav_deepgram_nova3(
    wav_bytes: bytes,
    *,
    lang: str = "en-US",
    hotwords: str = "",
    keyterms: list[str] | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Transcribe a WAV clip via Deepgram Nova-3 HTTP `/v1/listen` with keyterm prompting."""
    t0 = time.perf_counter()
    key = (api_key if api_key is not None else get_deepgram_api_key()).strip()
    if not key:
        return {
            "ok": False,
            "provider": "deepgram_nova3",
            "model": DEEPGRAM_STT_MODEL_DEFAULT,
            "error": "DEEPGRAM_API_KEY is not configured on AOI Bridge.",
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }

    terms = keyterms if keyterms is not None else build_deepgram_keyterms(hotwords_csv=hotwords)
    params = build_deepgram_listen_params(language=lang, streaming=False, keyterms=terms)
    qs = urllib.parse.urlencode(params)
    url = f"{DEEPGRAM_LISTEN_HTTP_URL}?{qs}"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                url,
                headers={
                    "Authorization": f"Token {key}",
                    "Content-Type": "audio/wav",
                },
                content=wav_bytes,
            )
        latency_ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code != 200:
            err_code = f"deepgram_http_{resp.status_code}"
            return {
                "ok": False,
                "provider": "deepgram_nova3",
                "model": DEEPGRAM_STT_MODEL_DEFAULT,
                "error": f"Deepgram Nova-3 returned HTTP {resp.status_code}",
                "error_code": err_code,
                "latency_ms": latency_ms,
                "project_id": resp.headers.get("dg-project-id") or get_deepgram_project_id(),
                "provider_request_id": resp.headers.get("dg-request-id") or "",
            }

        data = resp.json()
        meta = data.get("metadata") or {}
        dur_sec = float(meta.get("duration") or 0.0)
        alt = ((((data.get("results") or {}).get("channels") or [{}])[0]).get("alternatives") or [{}])[0]
        raw_txt = re.sub(r"\s+", " ", str(alt.get("transcript") or "")).strip()
        conf = float(alt["confidence"]) if isinstance(alt.get("confidence"), (int, float)) else None
        words = alt.get("words") if isinstance(alt.get("words"), list) else []
        proj_id = resp.headers.get("dg-project-id") or get_deepgram_project_id()
        dg_req_id = resp.headers.get("dg-request-id") or str(meta.get("request_id") or "")

        return {
            "ok": bool(raw_txt),
            "provider": "deepgram_nova3",
            "engine": "deepgram_nova3",
            "model": DEEPGRAM_STT_MODEL_DEFAULT,
            "raw_transcript": raw_txt,
            "text": raw_txt,
            "final_transcript": raw_txt,
            "finalized_segments": [raw_txt] if raw_txt else [],
            "speech_final": True,
            "language": lang,
            "confidence": conf,
            "words": words,
            "latency_ms": latency_ms,
            "audio_duration_ms": int(round(dur_sec * 1000.0)),
            "project_id": proj_id,
            "provider_request_id": dg_req_id,
            "provider_metadata": {
                "request_id": dg_req_id,
                "duration_sec": dur_sec,
                "models": meta.get("models"),
                "keyterms_count": len(terms),
            },
            "error": None if raw_txt else "Could not recognize clear speech.",
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": "deepgram_nova3",
            "model": DEEPGRAM_STT_MODEL_DEFAULT,
            "error": f"Deepgram Nova-3 connection failed ({type(exc).__name__})",
            "error_code": type(exc).__name__,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "project_id": get_deepgram_project_id(),
        }


# ── Phase 4: Deepgram Flux TTS Streaming (`/v2/speak` — Jess / Sienna) ────────

@dataclass
class DeepgramTtsStreamResult:
    audio_bytes: bytes = b""
    ttfa_ms: float | None = None
    total_ms: float = 0.0
    connection_duration_ms: float = 0.0
    audio_duration_ms: int = 0
    input_characters: int = 0
    billable_characters: int = 0
    provider_request_id: str = ""
    project_id: str = ""
    model_id: str = ""
    voice_id: str = ""
    cancelled: bool = False
    cancel_reason: str = ""
    transport: str = "websocket_v2"


_TTS_HTTP_CLIENTS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = weakref.WeakKeyDictionary()


def _get_deepgram_tts_http_client() -> httpx.AsyncClient:
    """Return a shared keep-alive httpx.AsyncClient bound to the current asyncio loop.

    Reusing TLS connections cuts Deepgram Flux `/v2/speak` TTFA from ~1,150–3,350 ms down to ~500 ms
    and supports concurrent 1-sentence lookahead prefetching without socket churn.
    """
    loop = asyncio.get_running_loop()
    client = _TTS_HTTP_CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=8.0, read=25.0, write=10.0, pool=10.0),
            limits=httpx.Limits(max_keepalive_connections=8, max_connections=16, keepalive_expiry=90.0),
        )
        _TTS_HTTP_CLIENTS[loop] = client
    return client


async def stream_deepgram_flux_pcm(
    spoken_text: str,
    *,
    voice_hint: str | None = None,
    cancel_event: asyncio.Event | None = None,
    api_key: str | None = None,
    on_meta: Any | None = None,
) -> tuple[AsyncIterator[bytes], dict[str, str]]:
    """Open an interruptible Deepgram Flux TTS stream (`/v2/speak`) returning 24 kHz linear16 PCM.

    Primary transport: pooled keep-alive `POST https://api.deepgram.com/v2/speak` chunked stream
    (~500ms warm TTFA, concurrent-safe for 1-sentence lookahead prefetch, immediate cancellation).
    Same-provider fallback: `wss://api.deepgram.com/v2/speak` (fixed so `Flushed` before audio never drops frames).
    NEVER falls back to Gemini.
    """
    key = (api_key if api_key is not None else get_deepgram_api_key()).strip()
    voice_spec = resolve_deepgram_tts_voice(voice_hint)
    model_name = voice_spec["model"]
    proj_id = get_deepgram_project_id()
    ev_cancel = cancel_event or asyncio.Event()

    if not key:
        raise RuntimeError("DEEPGRAM_API_KEY is not configured for Deepgram Flux TTS.")

    if ev_cancel.is_set():
        raise asyncio.CancelledError("cancelled_before_speak")

    t0 = time.perf_counter()
    is_v1_speak = voice_spec.get("endpoint") == "/v1/speak"
    http_transport = "http_v1_stream" if is_v1_speak else "http_v2_stream"
    http_base = DEEPGRAM_SPEAK_V1_HTTP_URL if is_v1_speak else DEEPGRAM_SPEAK_V2_HTTP_URL
    http_url = (
        f"{http_base}?model={urllib.parse.quote(model_name)}"
        f"&encoding=linear16&sample_rate={DEEPGRAM_TTS_SAMPLE_RATE}&container=none"
    )

    # 1. Primary: pooled keep-alive HTTP chunked stream (warm TTFA ~500ms, zero cold WS handshake)
    http_error: Exception | None = None
    try:
        client = _get_deepgram_tts_http_client()
        stream_cm = client.stream(
            "POST",
            http_url,
            headers={
                "Authorization": f"Token {key}",
                "Content-Type": "application/json",
            },
            json={"text": spoken_text},
        )
        resp = await stream_cm.__aenter__()
        if resp.status_code != 200:
            err_body = (await resp.aread()).decode("utf-8", errors="ignore")[:500]
            await stream_cm.__aexit__(None, None, None)
            raise RuntimeError(f"Deepgram Flux TTS returned HTTP {resp.status_code}: {err_body[:160]}")

        dg_request_id = resp.headers.get("dg-request-id") or ""
        proj_id = resp.headers.get("dg-project-id") or proj_id
        dg_chars = int(resp.headers.get("dg-char-count") or len(spoken_text))
        byte_iter = resp.aiter_bytes(chunk_size=4800)

        async def _next_http_chunk() -> bytes | None:
            if ev_cancel.is_set():
                return None
            next_task = asyncio.create_task(byte_iter.__anext__())
            cancel_task = asyncio.create_task(ev_cancel.wait())
            done, pending = await asyncio.wait(
                {next_task, cancel_task},
                timeout=15.0,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
                try:
                    await p
                except BaseException:
                    pass
            if ev_cancel.is_set() or next_task not in done:
                return None
            try:
                return next_task.result()
            except StopAsyncIteration:
                return None

        first_http_chunk: bytes | None = None
        ttfa_ms: float | None = None
        while not ev_cancel.is_set():
            ch = await _next_http_chunk()
            if ch is None:
                break
            if ch:
                first_http_chunk = ch
                ttfa_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                break

        if first_http_chunk is None:
            await stream_cm.__aexit__(None, None, None)
            if ev_cancel.is_set():
                raise asyncio.CancelledError("cancelled_before_first_audio")
            raise RuntimeError("Deepgram Flux TTS returned empty audio stream.")

        meta = {
            "provider": "deepgram",
            "engine": voice_spec["tts_provider"],
            "voice_id": voice_spec["voice_id"],
            "voice_name": voice_spec["voice_name"],
            "language": voice_spec["language"],
            "accent": voice_spec["accent"],
            "model": model_name,
            "resource_id": f"deepgram:{proj_id[:12]}",
            "project_id": proj_id,
            "provider_request_id": dg_request_id,
            "sample_rate": str(DEEPGRAM_TTS_SAMPLE_RATE),
            "ttfa_ms": str(ttfa_ms or 0.0),
            "transport": http_transport,
        }

        async def _http_pcm_gen() -> AsyncIterator[bytes]:
            total_bytes = 0
            interrupted = False
            completed_cleanly = False
            try:
                if not ev_cancel.is_set():
                    total_bytes += len(first_http_chunk)
                    yield first_http_chunk
                while not ev_cancel.is_set():
                    ch = await _next_http_chunk()
                    if ch is None:
                        if ev_cancel.is_set():
                            interrupted = True
                        break
                    if ch:
                        total_bytes += len(ch)
                        yield ch
                if not ev_cancel.is_set() and not interrupted:
                    completed_cleanly = True
                else:
                    interrupted = True
            except asyncio.CancelledError:
                interrupted = True
                raise
            finally:
                try:
                    await stream_cm.__aexit__(None, None, None)
                except Exception:
                    pass
                total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                calc_audio_ms = int(round((total_bytes / (DEEPGRAM_TTS_SAMPLE_RATE * 2)) * 1000.0))
                if callable(on_meta):
                    on_meta(
                        {
                            "completed_cleanly": completed_cleanly and not interrupted,
                            "interrupted": interrupted,
                            "total_bytes": total_bytes,
                            "generated_audio_ms": calc_audio_ms,
                            "ttfa_ms": ttfa_ms,
                            "generation_duration_ms": total_ms,
                            "connection_duration_ms": total_ms,
                            "input_characters": len(spoken_text),
                            "billable_characters": dg_chars,
                            "provider_request_id": dg_request_id,
                            "project_id": proj_id,
                            "model_id": model_name,
                            "voice_id": voice_spec["voice_id"],
                        }
                    )

        return _http_pcm_gen(), meta
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        http_error = exc

    # 2. Same-provider WebSocket fallback (NEVER Gemini!)
    ws_base = DEEPGRAM_SPEAK_V1_WS_URL if is_v1_speak else DEEPGRAM_SPEAK_V2_WS_URL
    ws_url = (
        f"{ws_base}?model={urllib.parse.quote(model_name)}"
        f"&encoding=linear16&sample_rate={DEEPGRAM_TTS_SAMPLE_RATE}"
    )

    ws_conn: Any = None
    dg_request_id = ""
    ttfa_ms = None
    first_chunk: bytes | None = None
    transport = "websocket_v1" if is_v1_speak else "websocket_v2"

    try:
        import websockets  # type: ignore

        ws_conn = await websockets.connect(
            ws_url,
            additional_headers={"Authorization": f"Token {key}"},
            open_timeout=8.0,
            ping_interval=15.0,
            max_size=4 * 1024 * 1024,
        )
        if ev_cancel.is_set():
            await ws_conn.close()
            raise asyncio.CancelledError("cancelled_before_speak")

        await ws_conn.send(json.dumps({"type": "Speak", "text": spoken_text}))
        await ws_conn.send(json.dumps({"type": "Flush"}))

        async def _recv_cancellable(timeout_s: float = 12.0) -> bytes | str | None:
            if ev_cancel.is_set():
                return None
            recv_task = asyncio.create_task(ws_conn.recv())
            cancel_task = asyncio.create_task(ev_cancel.wait())
            done, pending = await asyncio.wait(
                {recv_task, cancel_task},
                timeout=timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
                try:
                    await p
                except BaseException:
                    pass
            if ev_cancel.is_set() or recv_task not in done:
                return None
            return recv_task.result()

        # Pull frames until first audio chunk arrives; note Flux /v2/speak sends `Flushed`
        # BEFORE binary PCM frames, so NEVER break on `Flushed` prior to receiving audio!
        while not ev_cancel.is_set():
            msg = await _recv_cancellable(timeout_s=12.0)
            if msg is None:
                break
            if isinstance(msg, bytes):
                if msg:
                    first_chunk = msg
                    ttfa_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    break
            else:
                try:
                    obj = json.loads(msg)
                except json.JSONDecodeError:
                    continue
                mtype = obj.get("type")
                if mtype == "Connected":
                    dg_request_id = str(obj.get("request_id") or dg_request_id)
                elif mtype == "Error":
                    raise RuntimeError(str(obj.get("description") or obj.get("message") or "Deepgram Flux WS error"))
                elif mtype == "SpeechMetadata":
                    break
    except asyncio.CancelledError:
        if ws_conn is not None:
            try:
                await ws_conn.send(json.dumps({"type": "Clear" if is_v1_speak else "Interrupt"}))
                await ws_conn.close()
            except Exception:
                pass
        raise
    except Exception as exc:
        if ws_conn is not None:
            try:
                await ws_conn.close()
            except Exception:
                pass
        raise RuntimeError(
            f"Deepgram Flux TTS connection failed (http={type(http_error).__name__ if http_error else 'none'}; ws={type(exc).__name__})"
        ) from exc

    if ws_conn is None or first_chunk is None:
        if ws_conn is not None:
            try:
                await ws_conn.close()
            except Exception:
                pass
        raise RuntimeError(
            f"Deepgram Flux TTS returned empty audio stream (http={type(http_error).__name__ if http_error else 'none'})."
        )

    meta = {
        "provider": "deepgram",
        "engine": voice_spec["tts_provider"],
        "voice_id": voice_spec["voice_id"],
        "voice_name": voice_spec["voice_name"],
        "language": voice_spec["language"],
        "accent": voice_spec["accent"],
        "model": model_name,
        "resource_id": f"deepgram:{proj_id[:12]}",
        "project_id": proj_id,
        "provider_request_id": dg_request_id,
        "sample_rate": str(DEEPGRAM_TTS_SAMPLE_RATE),
        "ttfa_ms": str(ttfa_ms or 0.0),
        "transport": transport,
    }

    async def _ws_pcm_gen() -> AsyncIterator[bytes]:
        total_bytes = 0
        billable_chars = len(spoken_text)
        input_chars = len(spoken_text)
        provider_audio_ms: int | None = None
        interrupted = False
        completed_cleanly = False
        try:
            if not ev_cancel.is_set():
                total_bytes += len(first_chunk)
                yield first_chunk

            while not ev_cancel.is_set():
                recv_task = asyncio.create_task(ws_conn.recv())
                cancel_task = asyncio.create_task(ev_cancel.wait())
                done, pending = await asyncio.wait(
                    {recv_task, cancel_task},
                    timeout=12.0,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p in pending:
                    p.cancel()
                    try:
                        await p
                    except BaseException:
                        pass
                if ev_cancel.is_set():
                    interrupted = True
                    break
                if recv_task not in done:
                    break
                try:
                    frame = recv_task.result()
                except Exception:
                    break
                if isinstance(frame, bytes):
                    if frame:
                        total_bytes += len(frame)
                        yield frame
                else:
                    try:
                        obj = json.loads(frame)
                    except json.JSONDecodeError:
                        continue
                    mtype = obj.get("type")
                    if mtype == "SpeechMetadata" or (mtype == "Flushed" and is_v1_speak):
                        provider_audio_ms = int(obj.get("audio_duration_ms") or 0) or None
                        billable_chars = int(obj.get("billable_character_count") or billable_chars)
                        input_chars = int(obj.get("input_character_count") or input_chars)
                        completed_cleanly = True
                        break
                    if mtype in {"SpeechInterrupted", "Cleared"}:
                        md = obj.get("metadata") or {}
                        provider_audio_ms = int(md.get("audio_duration_ms") or 0) or None
                        billable_chars = int(md.get("billable_character_count") or billable_chars)
                        interrupted = True
                        break
                    if mtype == "Error":
                        break
            if ev_cancel.is_set():
                interrupted = True
        except asyncio.CancelledError:
            interrupted = True
            raise
        finally:
            if interrupted:
                try:
                    await ws_conn.send(json.dumps({"type": "Clear" if is_v1_speak else "Interrupt"}))
                    try:
                        fin_raw = await asyncio.wait_for(ws_conn.recv(), timeout=0.12)
                        if isinstance(fin_raw, str):
                            fin_obj = json.loads(fin_raw)
                            if fin_obj.get("type") in {"SpeechInterrupted", "Cleared"}:
                                md = fin_obj.get("metadata") or {}
                                if md.get("billable_character_count") is not None:
                                    billable_chars = int(md["billable_character_count"])
                                if md.get("audio_duration_ms") is not None:
                                    provider_audio_ms = int(md["audio_duration_ms"])
                    except Exception:
                        pass
                except Exception:
                    pass
            try:
                await ws_conn.send(json.dumps({"type": "Close"}))
            except Exception:
                pass
            try:
                await ws_conn.close()
            except Exception:
                pass

            total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            calc_audio_ms = int(round((total_bytes / (DEEPGRAM_TTS_SAMPLE_RATE * 2)) * 1000.0))
            if callable(on_meta):
                on_meta(
                    {
                        "completed_cleanly": completed_cleanly and not interrupted,
                        "interrupted": interrupted,
                        "total_bytes": total_bytes,
                        "generated_audio_ms": provider_audio_ms or calc_audio_ms,
                        "ttfa_ms": ttfa_ms,
                        "generation_duration_ms": total_ms,
                        "connection_duration_ms": total_ms,
                        "input_characters": input_chars,
                        "billable_characters": billable_chars,
                        "provider_request_id": dg_request_id,
                        "project_id": proj_id,
                        "model_id": model_name,
                        "voice_id": voice_spec["voice_id"],
                    }
                )

    return _ws_pcm_gen(), meta
