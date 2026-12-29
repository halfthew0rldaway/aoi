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
import threading
from dataclasses import dataclass
from typing import Literal

_PICK_LOCK = threading.Lock()
_LAST_PICK_INDEX: dict[str, int] = {}


def _pick(key: str, options: tuple[str, ...], *, conversation_id: str | None = None) -> str:
    """Cycle naturally through response variants without immediate back-to-back repeats.

    Starts at index 0 on the first call for deterministic baseline behavior.
    """
    if len(options) <= 1:
        return options[0]
    scoped_key = f"{conversation_id}:{key}" if conversation_id else key
    with _PICK_LOCK:
        prev = _LAST_PICK_INDEX.get(scoped_key)
        idx = 0 if prev is None else (prev + 1) % len(options)
        _LAST_PICK_INDEX[scoped_key] = idx
        if len(_LAST_PICK_INDEX) > 512:
            oldest = next(iter(_LAST_PICK_INDEX))
            if oldest != scoped_key:
                _LAST_PICK_INDEX.pop(oldest, None)
    return options[idx]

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
        re.compile(r"task\s+execution\s+completed\s+successfully\.?\s*(?:the\s+requested\s+application\s+was\s+initialized\.?)?", re.I),
        "Done.",
    ),
    (
        re.compile(r"playback\s+verification\s+returned\s+a\s+successful\s+state\.?", re.I),
        "Yep, it's playing.",
    ),
    (
        re.compile(r"an\s+execution\s+error\s+occurred\s+during\s+the\s+application\s+interaction\s+phase\.?", re.I),
        "I couldn't get that to work.",
    ),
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
        "it stopped responding in time",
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
            msg = _pick(
                "app_already_open",
                (
                    f"{app_name} is ready.",
                    f"{app_name} is already up — brought it forward.",
                    f"Switched over to {app_name}.",
                    f"{app_name} is right in front of you.",
                ),
            )
        else:
            msg = _pick(
                "app_opened",
                (
                    f"{app_name} is open.",
                    f"{app_name}'s open.",
                    f"Got {app_name} up.",
                    f"There's {app_name}.",
                    f"Opened {app_name}.",
                ),
            )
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
        low_err = (raw_error or "").lower()
        if style in {"troubleshooting", "diagnostics"} and raw_error:
            msg = f"I couldn't open {app_name} ({raw_error})."
        elif "timeout" in low_err or "not responding" in low_err or "hung" in low_err:
            msg = f"I couldn't get that to work. {app_name} stopped responding."
        else:
            msg = _pick(
                "app_failed",
                (
                    f"I couldn't get {app_name} to open.",
                    f"Couldn't open {app_name} right now.",
                    f"Well, that didn't go as planned — {app_name} wouldn't open.",
                ),
            )
        return FormattedResponse(
            style=style,
            spoken_text=msg,
            display_text=msg,
            technical_detail=raw_error or f"{app_name} launch failed",
        )

    @classmethod
    def format_document_result(
        cls,
        *,
        action: str,
        doc_name: str = "the document",
        ok: bool = True,
        opened_only: bool = False,
        unsaved: bool = False,
        raw_error: str = "",
        user_text: str = "",
    ) -> FormattedResponse:
        style = cls.detect_style(user_text, is_failure=not ok)
        generic_doc = doc_name in {"the document", "Friday Document.docx", ""}
        if ok and not unsaved:
            if action == "save":
                msg = (
                    _pick("doc_saved_generic", ("Saved.", "All saved.", "Got the document saved."))
                    if generic_doc
                    else _pick("doc_saved_named", (f"Saved {doc_name}.", f"{doc_name} is saved."))
                )
            elif action == "write":
                msg = (
                    _pick("doc_written_generic", ("Done, wrote that into Word.", "Got that written down in Word."))
                    if generic_doc
                    else f"Done, wrote that into {doc_name}."
                )
            else:
                msg = f"Word's open with {doc_name}." if not generic_doc else "Word's open."
            return FormattedResponse(style="everyday", spoken_text=msg, display_text=msg)

        if opened_only or unsaved:
            msg = "Word's open, but I haven't saved the document yet."
            return FormattedResponse(
                style="ongoing",
                spoken_text=msg,
                display_text=msg,
                technical_detail=raw_error or "Word opened; save step did not complete",
            )

        low_err = (raw_error or "").lower()
        if "dialog" in low_err or "busy" in low_err:
            msg = "Word has a popup dialog open right now — close it and try again."
        elif "not installed" in low_err or "progid" in low_err:
            msg = "Word isn't available for automation on this PC right now."
        elif style in {"troubleshooting", "diagnostics"} and raw_error:
            msg = f"I couldn't finish that in Word ({raw_error})."
        else:
            msg = _pick(
                "doc_failed",
                (
                    "I couldn't get that to finish in Word.",
                    "Well, that didn't go as planned — Word didn't take the change.",
                ),
            )
        return FormattedResponse(
            style=style,
            spoken_text=msg,
            display_text=msg,
            technical_detail=raw_error or "Word automation failed",
        )

    @classmethod
    def format_browser_result(
        cls,
        *,
        query: str,
        ok: bool,
        opened_but_search_failed: bool = False,
        top_title: str = "",
        raw_error: str = "",
        user_text: str = "",
    ) -> FormattedResponse:
        style = cls.detect_style(user_text, is_failure=not ok)
        if opened_but_search_failed:
            msg = "Chrome opened, but the search didn't go through."
            return FormattedResponse(
                style="ongoing",
                spoken_text=msg,
                display_text=msg,
                technical_detail=raw_error or f"Chrome opened; search for {query} failed",
            )
        if ok:
            if top_title:
                msg = _pick(
                    "browser_search_top",
                    (
                        f"Pulled up {query} in Chrome — top result is {top_title}.",
                        f"Found it — {query} is up in Chrome, starting with {top_title}.",
                        f"Searched for {query} in Chrome. Top result is {top_title}.",
                    ),
                )
            else:
                msg = _pick(
                    "browser_search_ok",
                    (
                        f"Pulled up {query} in Chrome.",
                        f"Found it — {query} is up in Chrome.",
                        f"Searched for {query} in Chrome.",
                    ),
                )
            return FormattedResponse(style="everyday", spoken_text=msg, display_text=msg)

        if "timeout" in (raw_error or "").lower() or "not responding" in (raw_error or "").lower():
            msg = "I couldn't get that to work. Chrome stopped responding."
        elif style in {"troubleshooting", "diagnostics"} and raw_error:
            msg = f"I couldn't run that search in Chrome ({raw_error})."
        else:
            msg = f"I couldn't get the Chrome search for {query} to go through."
        return FormattedResponse(
            style=style,
            spoken_text=msg,
            display_text=msg,
            technical_detail=raw_error or f"Chrome search failed for {query}",
        )

    @classmethod
    def format_partial_completion(
        cls,
        *,
        worked: str,
        missed: str,
        raw_error: str = "",
    ) -> FormattedResponse:
        w = cls.sanitize_for_speech(worked).rstrip(".")
        m = cls.sanitize_for_speech(missed).rstrip(".")
        if w and m:
            msg = f"{w}, but {m[0].lower() + m[1:] if len(m) > 1 and not m[:2].isupper() else m}."
        elif w:
            msg = f"{w}, though the rest didn't finish."
        else:
            msg = "Part of that went through, but the rest didn't finish."
        return FormattedResponse(
            style="ongoing",
            spoken_text=msg,
            display_text=msg,
            technical_detail=raw_error or f"Partial: worked={worked} | missed={missed}",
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
        conversation_id: str = "",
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
            spoken = _pick(
                "media_playing",
                (
                    f"Playing {label} on {target_app}.",
                    f"Got {label} going on {target_app}.",
                    f"Now playing {label} in {target_app}.",
                    f"Queued up {label} on {target_app} — enjoy.",
                ),
                conversation_id=conversation_id,
            )
            return FormattedResponse(
                style="everyday",
                spoken_text=spoken,
                display_text=spoken,
                technical_detail=f"Target: {target_app} · Verification: playback confirmed",
            )

        if opened_in_app:
            spoken = (
                _pick(
                    "media_spotify_unconfirmed",
                    (
                        f"{target_app} received the request, but I couldn't confirm playback.",
                        f"I sent {label} to {target_app}, though playback hasn't confirmed yet.",
                        f"{label} is queued in {target_app} — I'm waiting to confirm it's playing.",
                    ),
                )
                if target_app.lower() == "spotify"
                else _pick(
                    "media_opened",
                    (
                        f"Opened {label} in {target_app}.",
                        f"Pulled up {label} in {target_app}.",
                        f"{label} is open in {target_app}.",
                    ),
                )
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
            msg = _pick(
                "media_nothing_playing",
                (
                    "Nothing seems to be playing right now.",
                    "No active media to control at the moment.",
                    "Looks like nothing is playing right now.",
                ),
            )
            return FormattedResponse(style="failure", spoken_text=msg, display_text=msg)
        app_suffix = f" on {target_app}" if target_app else ""
        if action == "next":
            msg = _pick("media_next", (f"Skipped{app_suffix}.", f"Next track{app_suffix}.", f"Moved ahead{app_suffix}.", f"Skipping that one{app_suffix}."))
        elif action == "previous":
            msg = _pick("media_prev", (f"Back to the previous track{app_suffix}.", f"Rewound to the last song{app_suffix}.", f"Going back one{app_suffix}."))
        elif action == "pause":
            msg = _pick("media_pause", (f"Paused{app_suffix}.", f"Holding playback{app_suffix}.", f"Music paused{app_suffix}."))
        elif action == "resume":
            msg = _pick("media_resume", (f"Resumed{app_suffix}.", f"Back on{app_suffix}.", f"Picking it back up{app_suffix}."))
        else:
            msg = _pick("media_done", ("Done.", "Sorted.", "All set."))
        return FormattedResponse(style="everyday", spoken_text=msg, display_text=msg)

    @classmethod
    def format_cancellation(cls, *, cancelled_goal: str = "", kept_count: int = 0) -> FormattedResponse:
        if kept_count > 0:
            msg = _pick(
                "cancel_keep",
                (
                    "Stopped that. Your other task is still running.",
                    "Cancelled that one — the rest is still going.",
                    "Dropped it. Everything else stays on track.",
                ),
            )
        elif cancelled_goal:
            msg = _pick("cancel_goal", ("Stopped.", "Cancelled that one.", "Alright, dropped it.", "Done — stopped that."))
        else:
            msg = _pick("cancel_plain", ("Cancelled.", "Cleared.", "Never mind then — stopped.", "Alright, cancelled."))
        return FormattedResponse(style="everyday", spoken_text=msg, display_text=msg)
