"""Zero-LLM speculative partial-command matcher & mid-utterance correction detector.

Adapts MiniSkydive's `match_instant_partial_prep` idea to Friday's Indonesian + English
fast path while strictly blocking destructive, financial, external-comm, or negated phrases.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_DESTRUCTIVE_OR_NEGATED_RE = re.compile(
    r"\b(delete|remove|erase|format|wipe|kill|close|quit|exit|shutdown|restart|uninstall|send|pay|buy|purchase|submit|transfer|archive|"
    r"don'?t|do\s+not|never\s*mind|cancel|stop|batal|hapus|buang|tutup|jangan|gak\s+usah|ga\s+usah|nggak\s+usah|tidak\s+perlu|kirim|bayar)\b",
    re.IGNORECASE,
)

_CONSEQUENTIAL_RE = re.compile(
    r"\b(delete|remove|erase|format|wipe|kill|close|quit|exit|shutdown|restart|uninstall|send|pay|buy|purchase|submit|transfer|archive)\b",
    re.IGNORECASE,
)

_AMBIGUOUS_RE = re.compile(
    r"^\s*(?:open|close|send|delete|search\s+for|find|show)\s+(?:that|this|it|them|the\s+other\s+one|the)\s*[.!?…]*$",
    re.IGNORECASE,
)

_SPEECH_PAUSE_RE = re.compile(
    r"^\s*(?:(?:hey\s+friday|okay|ok|uh|um)[,.\s]+)*"
    r"(?:wait(?:\s*[,.\s]+\s*wait)*|hold\s+on(?:\s+a\s+(?:sec|second|minute))?|hang\s+on(?:\s+a\s+(?:sec|second|minute))?|"
    r"one\s+(?:sec|second|moment)|give\s+me\s+a\s+(?:sec|second)|"
    r"stop\s+(?:talking|speaking|for\s+a\s+(?:sec|second|moment))|be\s+quiet|quiet\s+for\s+a\s+(?:sec|second)|shh+|"
    r"actually|let\s+me\s+explain|no\s*[,.\s]+that'?s\s+not\s+what\s+i\s+meant)\s*[.!?…]*$",
    re.IGNORECASE,
)

_CANCEL_RE = re.compile(
    r"^\s*(?:(?:actually|wait|hey\s+friday|okay|ok)[,.\s]+)*"
    r"(?:stop\s+(?:what\s+you'?re\s+doing|the\s+task|that|it|everything|now)|"
    r"cancel(?:\s+(?:that|it|the\s+task|everything))?|"
    r"don'?t\s+do\s+that|never\s*mind(?:\s*[,.\s]*cancel(?:\s+that)?)?|forget\s+it|abort|drop\s+(?:that|the\s+task))\s*[.!?]*$",
    re.IGNORECASE,
)

_GOODBYE_RE = re.compile(
    r"^\s*(?:(?:okay|ok|alright|thanks|thank\s+you)[,.\s]+)*(?:(?:goodbye|bye)(?:\s+friday)?|that'?s\s+all|we'?re\s+done|go\s+to\s+sleep|never\s*mind\s+bye)\s*[.!?]*$",
    re.IGNORECASE,
)

_OPEN_VERB_RE = re.compile(
    r"\b(open|launch|start|switch\s+to|focus|show|buka|nyalain|pindah\s+ke|ganti\s+ke)\b",
    re.IGNORECASE,
)

_MEDIA_WEATHER_RULES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\b(?:pause|resume|play)\s+(?:the\s+)?(?:music|media|spotify|playback)\b", re.IGNORECASE), "media_play_pause", "toggle"),
    (re.compile(r"\b(?:check|show|what'?s)\s+(?:the\s+)?weather\b", re.IGNORECASE), "check_weather", "current"),
)

_VOLUME_CMD_RULES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\b(?:increase|raise|turn\s+up|bump\s+up)\s+(?:the\s+)?volume\b|\bvolume\s+up\b|\blouder\b", re.IGNORECASE), "volume_up", "+10"),
    (re.compile(r"\b(?:decrease|lower|turn\s+down)\s+(?:the\s+)?volume\b|\bvolume\s+down\b|\bquieter\b|\bsofter\b", re.IGNORECASE), "volume_down", "-10"),
    (re.compile(r"\bunmute(?:\s+(?:the\s+)?(?:audio|volume|sound))?\b", re.IGNORECASE), "set_mute", "false"),
    (re.compile(r"\bmute(?:\s+(?:the\s+)?(?:audio|volume|sound))?\b", re.IGNORECASE), "set_mute", "true"),
)

_CORRECTION_PREAMBLE = r"(?:(?:wait|no|sorry|actually|hold\s+on|instead|tunggu|eh|maaf|bukan|nggak|gak|ga)[,.\s]+)+"

_CORRECTION_RE = re.compile(
    rf"^\s*{_CORRECTION_PREAMBLE}(?:not\s+|bukan\s+)?([^.,]+?)[,.\s]+(?:open|launch|use|switch\s+to|buka|pindah\s+ke|ganti\s+ke)\s+(.+?)(?:\s+instead)?\s*[.!?]*$",
    re.IGNORECASE,
)

_CORRECTION_INSTEAD_RE = re.compile(
    rf"^\s*{_CORRECTION_PREAMBLE}(?:open|launch|use|switch\s+to|buka|pindah\s+ke|ganti\s+ke)\s+(.+?)(?:\s+instead)?\s*[.!?]*$",
    re.IGNORECASE,
)

_MID_UTTERANCE_CORRECTION_RE = re.compile(
    rf"^\s*(.+?)[,.\s]+{_CORRECTION_PREAMBLE}(?:open|launch|use|switch\s+to|buka|pindah\s+ke|ganti\s+ke)\s+(.+?)(?:\s+instead)?\s*[.!?]*$",
    re.IGNORECASE,
)

_WINDOWS_APP_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:vs\s*code|visual\s*studio\s*code)\b", re.IGNORECASE), "Visual Studio Code"),
    (re.compile(r"\b(?:google\s+)?chrome\b", re.IGNORECASE), "Google Chrome"),
    (re.compile(r"\bspotify\b", re.IGNORECASE), "Spotify"),
    (re.compile(r"\b(?:microsoft\s+)?edge\b", re.IGNORECASE), "Microsoft Edge"),
    (re.compile(r"\bfirefox\b", re.IGNORECASE), "Mozilla Firefox"),
    (re.compile(r"\bdiscord\b", re.IGNORECASE), "Discord"),
    (re.compile(r"\b(?:windows\s+)?terminal\b", re.IGNORECASE), "Terminal"),
    (re.compile(r"\bnotepad\b", re.IGNORECASE), "Notepad"),
    (re.compile(r"\bcalculator\b|\bcalc\b", re.IGNORECASE), "Calculator"),
    (re.compile(r"\bexplorer\b", re.IGNORECASE), "Explorer"),
    (re.compile(r"\bsettings\b", re.IGNORECASE), "Settings"),
)

_SITE_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\byoutube\b", re.IGNORECASE), "https://www.youtube.com"),
    (re.compile(r"\bgmail\b", re.IGNORECASE), "https://mail.google.com"),
    (re.compile(r"\bgithub\b", re.IGNORECASE), "https://github.com"),
)


@dataclass(frozen=True)
class SpeculativeCommand:
    verb: str
    target: str
    canonical_key: str
    requires_llm: bool = False


@dataclass(frozen=True)
class CorrectionResult:
    is_correction: bool
    cancelled_target: str
    replacement: SpeculativeCommand | None


def classify_interruption_intent(utterance: str) -> str:
    """Strictly separate speech pause/hold ('wait', 'hold on', 'stop talking') from explicit task cancellation."""
    clean = (utterance or "").strip()
    if not clean:
        return "none"
    if _SPEECH_PAUSE_RE.match(clean):
        return "speech_pause"
    if _CANCEL_RE.match(clean):
        return "task_cancel"
    return "none"


def detect_cancellation(utterance: str) -> bool:
    return classify_interruption_intent(utterance) == "task_cancel"


def detect_session_goodbye(utterance: str) -> bool:
    return bool(_GOODBYE_RE.match((utterance or "").strip()))


def classify_execution_class(text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return "B_ambiguous"
    if _CONSEQUENTIAL_RE.search(clean):
        return "C_consequential"
    if _AMBIGUOUS_RE.match(clean):
        return "B_ambiguous"
    if match_speculative_command(clean) is not None:
        return "A_safe_reversible"
    return "B_ambiguous"


def match_speculative_command(partial_text: str) -> SpeculativeCommand | None:
    text = re.sub(r"^\s*open_(?:app|url)\b", "open", (partial_text or "").strip(), flags=re.IGNORECASE)
    if len(text) < 4:
        return None
    if _DESTRUCTIVE_OR_NEGATED_RE.search(text):
        return None
    for pat, verb, target in _VOLUME_CMD_RULES:
        if pat.search(text):
            return SpeculativeCommand(
                verb=verb,
                target=target,
                canonical_key=f"{verb}:{target}",
            )
    for pat, verb, target in _MEDIA_WEATHER_RULES:
        if pat.search(text):
            return SpeculativeCommand(
                verb=verb,
                target=target,
                canonical_key=f"{verb}:{target}",
            )
    if not _OPEN_VERB_RE.search(text):
        return None
    for pat, app_name in _WINDOWS_APP_RULES:
        if pat.search(text):
            return SpeculativeCommand(
                verb="open_app",
                target=app_name,
                canonical_key=f"open_app:{app_name.lower()}",
            )
    for pat, url in _SITE_RULES:
        if pat.search(text):
            return SpeculativeCommand(
                verb="open_url",
                target=url,
                canonical_key=f"open_url:{url.lower()}",
            )
    return None


def detect_correction(utterance: str) -> CorrectionResult:
    """Detect natural interruption/redirect like 'Actually, wait. Use Firefox instead.' or 'Wait, not Chrome. Open VS Code.'"""
    text = (utterance or "").strip()
    # Try direct preamble + verb first ("Actually, wait. Use Firefox instead.")
    m2 = _CORRECTION_INSTEAD_RE.match(text)
    if m2:
        new_cmd_raw = f"open {m2.group(1).strip()}"
        replacement = match_speculative_command(new_cmd_raw)
        if replacement is not None:
            return CorrectionResult(
                is_correction=True,
                cancelled_target="previous",
                replacement=replacement,
            )
    m = _CORRECTION_RE.match(text)
    if m:
        cancelled_raw = m.group(1).strip()
        new_cmd_raw = f"open {m.group(2).strip()}"
        replacement = match_speculative_command(new_cmd_raw)
        return CorrectionResult(
            is_correction=True,
            cancelled_target=cancelled_raw,
            replacement=replacement,
        )
    # Single-utterance self-correction with Nova-3 smart punctuation: "Open Chrome. Actually, no. Open Spotify instead."
    m3 = _MID_UTTERANCE_CORRECTION_RE.match(text)
    if m3:
        prev_cmd = match_speculative_command(m3.group(1).strip())
        replacement = match_speculative_command(f"open {m3.group(2).strip()}")
        if replacement is not None:
            return CorrectionResult(
                is_correction=True,
                cancelled_target=prev_cmd.target if prev_cmd else m3.group(1).strip(),
                replacement=replacement,
            )
    return CorrectionResult(is_correction=False, cancelled_target="", replacement=None)
