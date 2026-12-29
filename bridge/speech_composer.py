"""Pure stateless Conversational Speech Composer & cacheability classifier for Friday voice.

Extracted from `voice_resource_manager.py` so callers like `ConversationCoordinator`
can compose spoken English without triggering `VoiceResourceManager` credential/disk
singleton initialization at import time.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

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
    def _naturalize_pronunciation(text: str) -> str:
        t = text
        t = re.sub(
            r"^(?:status\s*:\s*(?:verified|completed|running|executing|ok|failed)\s*[.:\-—–]*\s*|"
            r"step\s+\d+\s+of\s+\d+\s*[:.\-—–]\s*|"
            r"plan\s+v\d+\s*[:.\-—–]\s*)",
            "",
            t,
            flags=re.I,
        )
        exe_map = (
            (r"\bspotify\.exe\b", "Spotify"),
            (r"\bchrome\.exe\b", "Chrome"),
            (r"\bmsedge\.exe\b", "Microsoft Edge"),
            (r"\bfirefox\.exe\b", "Firefox"),
            (r"\bwinword\.exe\b", "Microsoft Word"),
            (r"\bexcel\.exe\b", "Excel"),
            (r"\bpowerpnt\.exe\b", "PowerPoint"),
            (r"\bcode\.exe\b", "VS Code"),
            (r"\bexplorer\.exe\b", "File Explorer"),
            (r"\bpowershell\.exe\b", "PowerShell"),
            (r"\bdiscord\.exe\b", "Discord"),
        )
        for pat, repl in exe_map:
            t = re.sub(pat, repl, t, flags=re.I)
        t = re.sub(r"\bCtrl\s*\+\s*([A-Za-z0-9]+)\b", r"Control \1", t, flags=re.I)
        t = re.sub(r"\bAlt\s*\+\s*([A-Za-z0-9]+)\b", r"Alt \1", t, flags=re.I)
        t = re.sub(r"\bShift\s*\+\s*([A-Za-z0-9]+)\b", r"Shift \1", t, flags=re.I)
        t = re.sub(r"\b([A-Za-z0-9_-]+)\.exe\b", r"\1", t, flags=re.I)
        t = re.sub(r"\bwifi\b", "Wi-Fi", t, flags=re.I)
        t = re.sub(r"\bvscode\b", "VS Code", t, flags=re.I)
        t = re.sub(r"\bkubectl\b", "kube control", t, flags=re.I)
        return t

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
        """Return (is_static_phrase, cache_policy, privacy_reason)."""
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

        if intent_kind == "internal_status" or _INTERNAL_STATUS_ONLY_RE.match(raw_text):
            return ComposedSpeech(
                False, "", intent_kind, skip_reason="internal_status_not_spoken", cache_policy="no_cache"
            )

        txt = _THINK_BLOCK_RE.sub(" ", raw_text).strip()
        if not txt:
            return ComposedSpeech(False, "", intent_kind, skip_reason="reasoning_only", cache_policy="no_cache")

        if _JSON_LIKE_RE.match(txt) and len(txt) > 30:
            try:
                json.loads(txt)
                spoken = "I've displayed the structured data on screen."
                is_static, policy, priv = cls.classify_cacheability(spoken)
                return ComposedSpeech(True, spoken, intent_kind, is_static_phrase=is_static, cache_policy=policy, privacy_reason=priv)
            except Exception:
                pass

        txt = _TELEMETRY_PIPE_RE.sub(cls._expand_telemetry_segment, txt)
        txt = _CODE_FENCE_RE.sub(" I've shared the code snippet on screen. ", txt)
        txt = re.sub(r"`([^`]+)`", r"\1", txt)
        txt = _MD_LINK_RE.sub(r"\1", txt)
        txt = _URL_RE.sub(lambda m: f"on {m.group(1).removeprefix('www.')}", txt)

        txt = re.sub(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$", " ", txt, flags=re.M)
        txt = re.sub(r"^\s*#{1,6}\s+", "", txt, flags=re.M)
        txt = re.sub(r"^\s*[-*•]\s+", "", txt, flags=re.M)
        txt = re.sub(r"^\s*\d+[.)]\s+", "", txt, flags=re.M)
        txt = re.sub(r"\s*[—–]\s*", ", ", txt)
        txt = txt.replace("|", ", ")
        txt = re.sub(r"[#>*_~]+", " ", txt)
        txt = re.sub(r"\[\s*[^\]]{1,80}\s*\]", " ", txt)

        txt = cls._naturalize_pronunciation(txt)
        txt = cls._naturalize_units(txt)
        txt = re.sub(r"\n+", ". ", txt)
        txt = re.sub(r"\.\s*\.", ".", txt)
        txt = re.sub(r"\s+", " ", txt).strip()

        if len(txt) > max_chars:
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
