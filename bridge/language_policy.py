"""Separated Language & Voice Policy for Friday (Part 6).

Separates:
1. Input language detection (auto-detect)
2. Preferred response language (English default unless explicitly overridden)
3. TTS output language & voice identity (verified actual voice accent — never fakes British!)
4. Preserved user-requested content language (e.g. writing Indonesian text into Word while
   confirming in natural English).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class LanguageConfig:
    input_language: str = "auto"
    preferred_response_language: str = "en"
    tts_language: str = "en"
    tts_voice: str = "jess"
    tts_requested_locale: str = "en-GB"
    tts_actual_locale: str = "en-US"
    tts_actual_accent: str = "American English"
    ui_language: str = "en"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_EXPLICIT_ID_OVERRIDE_RE = re.compile(
    r"\b(?:speak\s+(?:in\s+)?(?:indonesian|bahasa)|reply\s+in\s+(?:indonesian|bahasa)|"
    r"answer\s+in\s+(?:indonesian|bahasa)|switch\s+to\s+(?:indonesian|bahasa)|"
    r"jawab\s+(?:pakai|dalam|dengan)\s+bahasa\s+indonesia|ngomong\s+(?:pakai\s+)?bahasa\s+indonesia)\b",
    re.IGNORECASE,
)

_EXPLICIT_EN_OVERRIDE_RE = re.compile(
    r"\b(?:speak\s+(?:in\s+)?english|reply\s+in\s+english|switch\s+back\s+to\s+english|"
    r"answer\s+in\s+english|pakai\s+bahasa\s+inggris)\b",
    re.IGNORECASE,
)

# Common accidental Indonesian system/UI phrases that must never leak when English is preferred
_ID_TO_EN_PHRASES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^\s*sip,?\s*aksi\s+dibatalkan\.?\s*$", re.IGNORECASE), "Cancelled."),
    (re.compile(r"^\s*berhasil\s+dikonfirmasi\.?\s*$", re.IGNORECASE), "Confirmed."),
    (re.compile(r"^\s*konfirmasi\s+gagal\s+atau\s+kedaluwarsa\.?\s*$", re.IGNORECASE), "Confirmation failed or expired."),
    (re.compile(r"^\s*berhasil\s+diproses\.?\s*$", re.IGNORECASE), "Done."),
    (re.compile(r"^\s*gagal\s+memproses\s+permintaan\.?\s*$", re.IGNORECASE), "I couldn't complete that request."),
)

# Developer / internal architecture jargon that must never be spoken in ordinary responses
_TTS_JARGON_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bexecution\s+adapter\s+dispatched\s+the\s+requested\s+operation\b", re.IGNORECASE), "I'm on it"),
    (re.compile(r"\bapplication\s+context\s+resolution\s+completed(?:\s+successfully)?\b", re.IGNORECASE), "Ready"),
    (re.compile(r"\bmedia\s+entity\s+resolution\s+failed\b", re.IGNORECASE), "I couldn't find that"),
    (re.compile(r"\bthe\s+browser\s+integration\s+is\s+not\s+authorized\s+to\s+access\s+the\s+active\s+tab\b", re.IGNORECASE),
     "I can't read this tab yet. You'll need to allow browser access first"),
    (re.compile(r"\b(?:COM|UIA|GSMTC|IPC|HTTP\s+\d{3}|RPC_E_[A-Z_]+|protocol\s+URI)\b"), ""),
)


def detect_language_override_request(utterance: str) -> str | None:
    """Return 'id' or 'en' ONLY if the user explicitly asks to change response language."""
    clean = (utterance or "").strip()
    if not clean:
        return None
    if _EXPLICIT_EN_OVERRIDE_RE.search(clean):
        return "en"
    if _EXPLICIT_ID_OVERRIDE_RE.search(clean):
        return "id"
    return None


def resolve_response_language(
    utterance: str,
    *,
    conversation_override: str | None = None,
    preferred: str = "en",
) -> str:
    """Resolve authoritative response language.

    English stays the default unless the user explicitly overrides it.
    Never switches to Indonesian merely because of OS locale, location,
    Indonesian tool output, or quoted Indonesian document content
    (e.g. `Write "Selamat pagi" in Word`).
    """
    explicit = detect_language_override_request(utterance)
    if explicit:
        return explicit
    if conversation_override in {"en", "id"}:
        return conversation_override
    return "id" if (preferred or "en").lower().startswith("id") else "en"


def extract_preserved_document_content(utterance: str) -> str | None:
    """Extract literal text the user asked to write/type without translating its language."""
    clean = (utterance or "").strip()
    # Quoted text first: Write "Selamat pagi" in Word
    q_match = re.search(r"""["“']([^"”']{1,600})["”']""", clean)
    if q_match:
        return q_match.group(1).strip()
    # Unquoted: Write A B C D E F G [in Word]
    m = re.match(
        r"^(?:(?:please|now|can\s+you|could\s+you|open\s+(?:microsoft\s+)?word\s+and)\s+)*"
        r"(?:write|type|insert|put)\s+(.+?)(?:\s+(?:in|into|on)\s+(?:microsoft\s+)?(?:word|the\s+document|notepad|it))?[.!?]*$",
        clean,
        re.IGNORECASE,
    )
    if m:
        content = m.group(1).strip()
        if content and content.lower() not in {"the report", "a report", "a document", "a summary", "that summary", "the summary"}:
            return content
    return None


def sanitize_spoken_response(
    text: str,
    *,
    preferred_language: str = "en",
    preserve_technical: bool = False,
) -> str:
    """Prepare final assistant response for natural TTS output.

    - Enforces English preference on stray system phrases.
    - Strips internal logs/adapter jargon unless technical troubleshooting is requested.
    - Preserves quoted content and proper nouns.
    """
    out = " ".join((text or "").strip().split())
    if not out:
        return ""
    if preferred_language == "en":
        for pat, repl in _ID_TO_EN_PHRASES:
            if pat.match(out):
                out = repl
                break
    if not preserve_technical:
        for pat, repl in _TTS_JARGON_REPLACEMENTS:
            out = pat.sub(repl, out)
        out = re.sub(r"\s{2,}", " ", out).strip(" ,;-")
    return out


def build_voice_language_directive(preferred_language: str = "en") -> str:
    """Concise system prompt instruction enforcing language consistency for LLM voice turns."""
    if preferred_language == "id":
        return (
            "Respond concisely in natural Indonesian unless the user explicitly asks for English."
        )
    return (
        "Respond concisely in natural conversational English by default, even if the user's location, "
        "OS locale, tool outputs, or quoted document content are in Indonesian. Preserve any quoted "
        "non-English text verbatim when creating documents or messages, while keeping your spoken "
        "explanation in English unless the user explicitly asks you to switch languages. "
        "Avoid developer jargon (adapters, protocols, endpoints, APIs) unless asked for diagnostics."
    )
