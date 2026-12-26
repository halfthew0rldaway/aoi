"""
Friday — Natural Conversational Response Style Policy.

Separates everyday natural voice communication from technical diagnostic reporting:
- Everyday interactions: short, direct, human-sounding replies ("Spotify is open.", "Playing Alkaleri on Spotify.").
- Ongoing execution: brief, useful updates without narrating every internal processing stage.
- Failures: plain-English explanation + practical next step, never exposing raw exceptions or adapter jargon.
- Technical troubleshooting / diagnostics: deeper technical detail ONLY when the user asks for it
  (while the UI stream cards can always show expandable structured diagnostics independently).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

ResponseStyle = Literal[
    "everyday",
    "ongoing",
    "failure",
    "troubleshooting",
    "diagnostics",
]

_TECH_DETAIL_REQUEST_RE = re.compile(
    r"\b(?:technical\s+details?|why\s+did\s+(?:it|that)\s+fail|show\s+(?:me\s+)?(?:the\s+)?(?:logs?|error|stack|trace|diagnostics?|debug)|"
    r"troubleshoot|diagnose|adapter|protocol|latency|rtt|packet\s+loss|dns|cpu|ram|memory\s+usage|process(?:es)?)\b",
    re.IGNORECASE,
)

# Jargon replacements for spoken everyday output (technical detail remains preserved in UI streams)
_JARGON_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"application\s+target\s+resolution\s+completed\.?\s*the\s+execution\s+adapter\s+returned\s+a\s+successful\s+response\.?", re.I),
        "Done.",
    ),
    (
        re.compile(r"the\s+requested\s+media\s+entity\s+could\s+not\s+be\s+resolved\s+by\s+the\s+application\s+integration\.?", re.I),
        "I couldn't find that.",
    ),
    (
        re.compile(r"network\s+connectivity\s+has\s+been\s+restored\s+following\s+a\s+transient\s+connectivity\s+interruption\.?", re.I),
        "Your internet connection is back.",
    ),
    (
        re.compile(r"the\s+operation\s+is\s+pending\s+asynchronous\s+execution\s+completion\.?", re.I),
        "I'm still waiting for it to finish.",
    ),
    (
        re.compile(r"an\s+exception\s+occurred\s+during\s+the\s+application\s+activation\s+process\.?", re.I),
        "I couldn't open that app. Want me to try again?",
    ),
    (
        re.compile(r"windows\s+shellexecutew\s+rejected\s+launch\s*\(code\s*\d+\)", re.I),
        "Windows couldn't start that app",
    ),
    (
        re.compile(r"step_timeout_after_[\d.]+s", re.I),
        "it took too long to respond",
    ),
    (
        re.compile(r"unsupported_(?:local_)?capability:[a-z0-9_.:-]+", re.I),
        "that action isn't supported yet",
    ),
    (
        re.compile(r"music_catalog_unavailable:\s*[A-Za-z0-9_]+", re.I),
        "I couldn't reach the music catalog right now",
    ),
    (
        re.compile(r"\b(?:Traceback|Exception|RuntimeError|ValueError|TimeoutError|OSError):.*", re.I | re.S),
        "Something went wrong while running that.",
    ),
)


@dataclass(frozen=True)
class FormattedResponse:
    style: ResponseStyle
    spoken_text: str
    display_text: str
    technical_detail: str = ""


class ResponseStylePolicy:
    """Chooses natural phrasing vs technical detail based on user intent and outcome."""

    @staticmethod
    def detect_style(
        user_text: str,
        *,
        is_failure: bool = False,
        is_ongoing: bool = False,
    ) -> ResponseStyle:
        if _TECH_DETAIL_REQUEST_RE.search(user_text or ""):
            if re.search(r"\b(?:logs?|diagnostics?|debug|stack|trace)\b", user_text or "", re.I):
                return "diagnostics"
            return "troubleshooting"
        if is_failure:
            return "failure"
        if is_ongoing:
            return "ongoing"
        return "everyday"

    @classmethod
    def sanitize_for_speech(cls, text: str, *, allow_technical: bool = False) -> str:
        clean = re.sub(r"\s+", " ", (text or "").strip())
        if not clean:
            return ""
        if allow_technical:
            return clean
        out = clean
        for pat, repl in _JARGON_REWRITES:
            out = pat.sub(repl, out)
        # Strip noisy inline parentheses containing raw error codes like "(HTTP 500)" or "(code 2)"
        out = re.sub(r"\s*\((?:code|err|status|http)\s*[:=]?\s*[A-Za-z0-9_-]+\)", "", out, flags=re.I)
        return re.sub(r"\s+", " ", out).strip()

    @classmethod
    def format_app_opened(cls, app_name: str, *, already_open: bool = False) -> FormattedResponse:
        if already_open:
            msg = f"{app_name} is ready."
        else:
            msg = f"{app_name} is open."
        return FormattedResponse(
            style="everyday",
            spoken_text=msg,
            display_text=msg,
            technical_detail=f"Target: {app_name} · Status: verified open",
        )

    @classmethod
    def format_app_failed(
        cls,
        app_name: str,
        raw_error: str = "",
        *,
        user_text: str = "",
    ) -> FormattedResponse:
        style = cls.detect_style(user_text, is_failure=True)
        if style in {"troubleshooting", "diagnostics"} and raw_error:
            msg = f"I couldn't open {app_name} ({raw_error}). Want me to try again?"
        else:
            msg = f"I couldn't open {app_name}. Want me to try again?"
        return FormattedResponse(
            style=style,
            spoken_text=msg,
            display_text=msg,
            technical_detail=raw_error or f"{app_name} launch failed",
        )

    @classmethod
    def format_media_result(
        cls,
        *,
        entity: str,
        target_app: str,
        ok: bool,
        playback_confirmed: bool,
        opened_in_app: bool,
        direct_match_title: str = "",
        raw_error: str = "",
        user_text: str = "",
    ) -> FormattedResponse:
        style = cls.detect_style(user_text, is_failure=not ok)
        label = direct_match_title or entity or "that"

        if not ok:
            if "not installed" in (raw_error or "").lower() or "protocol" in (raw_error or "").lower():
                spoken = f"{target_app} isn't available right now. Want me to try YouTube instead?"
            elif style in {"troubleshooting", "diagnostics"} and raw_error:
                spoken = f"I couldn't play {label} in {target_app} ({raw_error})."
            else:
                spoken = f"I couldn't find or open {label} in {target_app}. Want me to try somewhere else?"
            return FormattedResponse(
                style=style,
                spoken_text=spoken,
                display_text=spoken,
                technical_detail=raw_error or f"{target_app} playback failed",
            )

        if playback_confirmed:
            spoken = f"Playing {label} on {target_app}."
            return FormattedResponse(
                style="everyday",
                spoken_text=spoken,
                display_text=spoken,
                technical_detail=f"Target: {target_app} · Verification: playback confirmed",
            )

        if opened_in_app:
            spoken = (
                f"{target_app} received the request, but I couldn't confirm playback."
                if target_app.lower() == "spotify"
                else f"Opened {label} in {target_app}."
            )
            return FormattedResponse(
                style="ongoing",
                spoken_text=spoken,
                display_text=spoken,
                technical_detail=f"Target: {target_app} · Dispatched; GSMTC playback not confirmed",
            )

        spoken = f"I found {label}, but {target_app} didn't confirm playback yet."
        return FormattedResponse(
            style="ongoing",
            spoken_text=spoken,
            display_text=spoken,
            technical_detail=f"Target: {target_app} · Playback unconfirmed",
        )

    @classmethod
    def format_media_control(cls, action: str, target_app: str | None = None, ok: bool = True) -> FormattedResponse:
        if not ok:
            msg = "Nothing seems to be playing right now."
            return FormattedResponse(style="failure", spoken_text=msg, display_text=msg)
        app_suffix = f" on {target_app}" if target_app else ""
        if action == "next":
            msg = f"Skipped{app_suffix}."
        elif action == "previous":
            msg = f"Back to the previous track{app_suffix}."
        elif action == "pause":
            msg = f"Paused{app_suffix}."
        elif action == "resume":
            msg = f"Resumed{app_suffix}."
        else:
            msg = "Done."
        return FormattedResponse(style="everyday", spoken_text=msg, display_text=msg)

    @classmethod
    def format_cancellation(cls, *, cancelled_goal: str = "", kept_count: int = 0) -> FormattedResponse:
        if kept_count > 0:
            msg = "Stopped that. Your other task is still running."
        elif cancelled_goal:
            msg = "Stopped."
        else:
            msg = "Cancelled."
        return FormattedResponse(style="everyday", spoken_text=msg, display_text=msg)
