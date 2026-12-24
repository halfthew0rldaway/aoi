"""Zero-LLM speculative partial-command matcher & mid-utterance correction detector.

Adapts MiniSkydive's `match_instant_partial_prep` idea to Friday's Indonesian + English
fast path while strictly blocking destructive, financial, external-comm, or negated phrases.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_DESTRUCTIVE_OR_NEGATED_RE = re.compile(
    r"\b(delete|remove|erase|format|wipe|kill|close|quit|exit|shutdown|restart|uninstall|send|pay|buy|"
    r"don'?t|do\s+not|never\s*mind|cancel|stop|batal|hapus|buang|tutup|jangan|gak\s+usah|ga\s+usah|nggak\s+usah|tidak\s+perlu|kirim|bayar)\b",
    re.IGNORECASE,
)

_OPEN_VERB_RE = re.compile(
    r"\b(open|launch|start|switch\s+to|focus|buka|nyalain|pindah\s+ke|ganti\s+ke)\b",
    re.IGNORECASE,
)

_CORRECTION_RE = re.compile(
    r"^\s*(?:wait|no|sorry|actually|hold\s+on|tunggu|eh|maaf|bukan|nggak|gak|ga)[,.\s]+(?:not\s+|bukan\s+)?([^.,]+?)[,.\s]+(?:open|launch|switch\s+to|buka|pindah\s+ke|ganti\s+ke)\s+(.+?)\s*[.!?]*$",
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


def match_speculative_command(partial_text: str) -> SpeculativeCommand | None:
    text = re.sub(r"^\s*open_(?:app|url)\b", "open", (partial_text or "").strip(), flags=re.IGNORECASE)
    if len(text) < 6:
        return None
    if _DESTRUCTIVE_OR_NEGATED_RE.search(text):
        return None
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
    """Detect natural interruption/redirect like 'Wait, not Chrome. Open VS Code.'."""
    text = (utterance or "").strip()
    m = _CORRECTION_RE.match(text)
    if not m:
        return CorrectionResult(is_correction=False, cancelled_target="", replacement=None)
    cancelled_raw = m.group(1).strip()
    new_cmd_raw = f"open {m.group(2).strip()}"
    replacement = match_speculative_command(new_cmd_raw)
    return CorrectionResult(
        is_correction=True,
        cancelled_target=cancelled_raw,
        replacement=replacement,
    )
