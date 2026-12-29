"""Cost-Aware Response Length Policy Engine & Sentence-Level Speech Chunker for Friday.

Keeps Friday natural, warm, and responsive while preventing wasted Gemini TTS synthesis:
- Classifies utterances into conversational categories (casual, simple command, follow-up,
  technical question, detailed explanation, important warning, short acknowledgement).
- Shapes overly long visual responses into concise spoken summaries (full text stays on screen)
  without EVER truncating safety warnings or explicitly requested detailed explanations.
- Segments multi-sentence speech into coherent sentence-level chunks so chunk 1 plays fast
  and chunks 2..N are NEVER even dispatched to Gemini if the user interrupts during chunk 1.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

SpeechIntentCategory = Literal[
    "short_ack",
    "casual_conversation",
    "simple_command",
    "contextual_followup",
    "technical_question",
    "important_warning",
    "detailed_explanation",
]

_DETAIL_REQUEST_RE = re.compile(
    r"\b(explain\s+in\s+detail|detailed|step\s+by\s+step|walk\s+me\s+through|full\s+explanation|elaborate|break\s+it\s+down|in\s+depth|tell\s+me\s+everything)\b",
    re.I,
)
_CASUAL_CHECKIN_RE = re.compile(
    r"^(?:hey\s+friday[,\s!?]*)?(?:how(?:'s|\s+is)\s+it\s+going|how\s+are\s+you(?:\s+doing)?|what(?:'s|\s+is)\s+up|you\s+good|how\s+you\s+doing|sup|(?:good\s+)?(?:morning|afternoon|evening)(?:\s+friday)?)[?!.\s]*$",
    re.I,
)
_REFLECTIVE_OR_OPINION_RE = re.compile(
    r"\b(?:what\s+do\s+you\s+think|do\s+you\s+think|how\s+do\s+you\s+feel\s+about|your\s+(?:take|opinion|thoughts?)\s+on|"
    r"i'?m\s+(?:so\s+|really\s+|pretty\s+)?(?:tired|exhausted|stressed|burned\s+out|bored|overwhelmed|excited|happy|frustrated)|"
    r"had\s+a\s+(?:long|rough|tough|crazy|weird|good|great)\s+day|"
    r"you\s+know\s+what\s+happened|guess\s+what|let'?s\s+(?:talk|chat)(?:\s+about)?)\b",
    re.I,
)
_SIMPLE_COMMAND_RE = re.compile(
    r"^(?:hey\s+friday[,\s]*)?(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:open|launch|start|close|mute|unmute|pause|resume|play|stop|volume|turn\s+(?:up|down))\b",
    re.I,
)
_TECH_QUESTION_RE = re.compile(
    r"\b(why\s+is|disconnect|network|wifi|wi-fi|latency|packet\s+loss|cpu|gpu|ram|memory|slow|lag|crash|error|bug|build|port|dns|ssh|docker|server)\b",
    re.I,
)
_WARNING_RE = re.compile(
    r"\b(warning|critical|danger|outage|offline|overheating|thermal|security|unauthorized|failed\s+authentication|quota\s+exhausted|irreversible|destructive)\b",
    re.I,
)

# Abbreviations that never end a sentence before a name/noun vs title/geo abbreviations that may end a sentence before a capitalized word
_NON_BREAKING_ABBREV_RE = re.compile(r"(?:\b(?:Mr|Mrs|Ms|Dr|Prof|Jr|Sr|vs|etc|e\.g|i\.e|St)\.$|\bv\d+\.$)", re.I)
_GEO_ABBREV_RE = re.compile(r"\b(?:U\.K|U\.S|W\.I\.B)\.$", re.I)

# Spoken budgets per category: concise for commands/acks, generous for thoughtful casual conversation
# so human discussions, reflections, and opinions are never chopped arbitrarily mid-thought.
_CATEGORY_SPEECH_BUDGETS: dict[SpeechIntentCategory, tuple[int, int]] = {
    "short_ack": (100, 2),
    "simple_command": (180, 2),
    "casual_conversation": (900, 8),
    "contextual_followup": (360, 4),
    "technical_question": (420, 4),
    "important_warning": (680, 5),
    "detailed_explanation": (1800, 14),
}


@dataclass(frozen=True)
class ShapedSpeechPlan:
    category: SpeechIntentCategory
    spoken_text: str
    chunks: tuple[str, ...]
    truncated_for_speech: bool
    full_text_on_screen: bool
    max_chars_applied: int


def is_casual_checkin(user_text: str) -> bool:
    clean = re.sub(r"\s+", " ", (user_text or "").strip())
    return bool(clean and _CASUAL_CHECKIN_RE.match(clean))


def classify_speech_category(
    *,
    user_text: str = "",
    response_text: str = "",
    intent_kind: str = "answer",
    user_requested_detail: bool = False,
) -> SpeechIntentCategory:
    ik = (intent_kind or "answer").strip().lower()
    if ik in {"short_ack", "wake_acknowledgement", "task_acknowledgement", "completion"}:
        return "short_ack"
    if ik in {"important_warning", "warning", "alert"} or _WARNING_RE.search(response_text or ""):
        return "important_warning"
    if ik == "detailed_explanation" or user_requested_detail or _DETAIL_REQUEST_RE.search(user_text or ""):
        return "detailed_explanation"
    if ik in {"clarification_question", "contextual_followup"}:
        return "contextual_followup"
    if is_casual_checkin(user_text) or (
        _REFLECTIVE_OR_OPINION_RE.search(user_text or "") and not _SIMPLE_COMMAND_RE.match((user_text or "").strip())
    ):
        return "casual_conversation"
    if _SIMPLE_COMMAND_RE.match((user_text or "").strip()):
        return "simple_command"
    if _TECH_QUESTION_RE.search(user_text or "") or _TECH_QUESTION_RE.search(response_text or ""):
        return "technical_question"
    return "casual_conversation"


def split_into_sentences(text: str) -> list[str]:
    """Split English prose into coherent sentences without breaking decimals, versions, or abbreviations."""
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return []
    parts: list[str] = []
    start = 0
    n = len(clean)
    i = 0
    while i < n:
        ch = clean[i]
        if ch in ".!?":
            # Skip decimal points (e.g. 24.5, v2.2)
            if ch == "." and i > 0 and i + 1 < n and clean[i - 1].isdigit() and clean[i + 1].isdigit():
                i += 1
                continue
            # Advance across repeated punctuation (?!, ...)
            end = i + 1
            while end < n and clean[end] in ".!?\"')":
                end += 1
            if end < n and not clean[end].isspace():
                i += 1
                continue
            candidate = clean[start:end].strip()
            if ch == "." and _NON_BREAKING_ABBREV_RE.search(candidate):
                i = end
                continue
            if ch == "." and _GEO_ABBREV_RE.search(candidate):
                # Only keep joined if the next non-space word starts lowercase (e.g., "in the U.K. today.")
                peek = end
                while peek < n and clean[peek].isspace():
                    peek += 1
                if peek < n and clean[peek].islower():
                    i = end
                    continue
            if candidate:
                parts.append(candidate)
            start = end
            while start < n and clean[start].isspace():
                start += 1
            i = start
            continue
        i += 1
    rem = clean[start:].strip()
    if rem:
        parts.append(rem)
    return parts


def segment_speech_chunks(
    text: str,
    *,
    first_chunk_target_chars: int = 135,
    max_chunk_chars: int = 210,
) -> list[str]:
    """Group coherent sentences into natural prosody-preserving TTS chunks.

    Chunk 1 is kept crisp (~1–2 short sentences) so audio starts quickly and subsequent
    chunks are NEVER sent to Gemini if the user interrupts early.
    """
    sentences = split_into_sentences(text)
    if not sentences:
        return []
    chunks: list[str] = []
    buf = ""
    for sent in sentences:
        limit = first_chunk_target_chars if not chunks else max_chunk_chars
        if not buf:
            buf = sent
        elif len(buf) + 1 + len(sent) <= limit:
            buf = f"{buf} {sent}"
        else:
            chunks.append(buf)
            buf = sent
    if buf:
        # Avoid tiny 1–2 word trailing orphan chunk if it merges cleanly with previous chunk
        if chunks and len(buf) < 24 and len(chunks[-1]) + 1 + len(buf) <= max_chunk_chars + 32:
            chunks[-1] = f"{chunks[-1]} {buf}"
        else:
            chunks.append(buf)
    return chunks


class ResponseLengthPolicyEngine:
    """Shapes spoken text according to conversation intent, user interruption history, and detail requests."""

    @classmethod
    def shape_for_speech(
        cls,
        spoken_text: str,
        *,
        user_text: str = "",
        intent_kind: str = "answer",
        recent_interruptions: int = 0,
        user_requested_detail: bool = False,
    ) -> ShapedSpeechPlan:
        clean = re.sub(r"\s+", " ", (spoken_text or "").strip())
        category = classify_speech_category(
            user_text=user_text,
            response_text=clean,
            intent_kind=intent_kind,
            user_requested_detail=user_requested_detail,
        )
        max_chars, max_sentences = _CATEGORY_SPEECH_BUDGETS[category]

        # Adapt gently when user has been interrupting frequently (never shorten warnings or requested detail!)
        if recent_interruptions >= 2 and category not in {"important_warning", "detailed_explanation", "short_ack"}:
            max_chars = max(90, int(max_chars * 0.72))
            max_sentences = max(1, max_sentences - 1)

        sentences = split_into_sentences(clean)
        if not sentences:
            return ShapedSpeechPlan(
                category=category,
                spoken_text="",
                chunks=(),
                truncated_for_speech=False,
                full_text_on_screen=False,
                max_chars_applied=max_chars,
            )

        selected: list[str] = []
        used_chars = 0
        truncated = False
        for idx, sent in enumerate(sentences):
            add_len = len(sent) + (1 if selected else 0)
            if idx == 0:
                if len(sent) <= max_chars or category == "important_warning":
                    selected.append(sent)
                    used_chars = len(sent)
                else:
                    # Trim overly long first sentence cleanly at clause boundary
                    cut = sent[:max_chars]
                    pivot = max(cut.rfind(", "), cut.rfind("; "), cut.rfind(" — "), cut.rfind(" "))
                    trimmed = (cut[:pivot] if pivot > max_chars // 2 else cut).rstrip(" ,;:-") + "."
                    selected.append(trimmed)
                    used_chars = len(trimmed)
                    truncated = True
                    break
            elif len(selected) < max_sentences and (used_chars + add_len) <= max_chars:
                selected.append(sent)
                used_chars += add_len
            else:
                truncated = True
                break

        shaped = " ".join(selected).strip()
        if truncated and category == "technical_question" and "on screen" not in shaped.lower():
            shaped = f"{shaped} Full details are on screen."

        chunks = tuple(segment_speech_chunks(shaped))
        return ShapedSpeechPlan(
            category=category,
            spoken_text=shaped,
            chunks=chunks,
            truncated_for_speech=truncated,
            full_text_on_screen=truncated,
            max_chars_applied=max_chars,
        )
