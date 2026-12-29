"""
Friday — Incremental Utterance Understanding, Multi-Domain Slot-Filling Engine
& Honest Music Track Candidate Resolution (Stream B / Stream E).

Capabilities:
- Recognizes incomplete spoken utterances ("Could you open...", "Play Alkaline Trio,
  the song that's longer than...") without rejecting or guessing targets.
- Maintains multi-turn conversational slot state across domains (`music`, `app_launch`,
  `browser_search`, `weather`, `reminder`, `network_diag`, `system_control`) so users
  never repeat information already provided.
- Merges follow-up constraints ("five minutes", "Also make it a playlist instead") into
  the active domain context cleanly.
- Resolves real music track candidates via the free, unauthenticated Apple iTunes Search
  API (with real track duration filtering) and NEVER invents titles or claims unverified
  Spotify playback.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

_LOG = logging.getLogger("aoi.slot_filling")

DOMAIN_SCHEMAS: dict[str, dict[str, Any]] = {
    "app_launch": {"required": ("target",), "optional": ("folder",)},
    "music": {
        "required": ("action",),
        "optional": (
            "platform",
            "artist",
            "track",
            "album",
            "playlist",
            "duration_min_sec",
            "duration_max_sec",
            "version",
            "search_constraints",
            "playback_preference",
        ),
    },
    "browser_search": {"required": ("query",), "optional": ("browser",)},
    "weather": {"required": (), "optional": ("location", "timeframe")},
    "reminder": {"required": ("title",), "optional": ("time_hint",)},
    "network_diag": {"required": (), "optional": ("focus", "target")},
    "system_control": {"required": ("control",), "optional": ("value",)},
}

_INCOMPLETE_OPEN_RE = re.compile(
    r"^\s*(?:(?:could|can|would)\s+you\s+|please\s+)?(?:open|launch|start|switch\s+to)\s*(?:up\s+)?(?:\.\.\.|…)?\s*$",
    re.IGNORECASE,
)
_INCOMPLETE_PLAY_RE = re.compile(
    r"^\s*(?:(?:yeah|yes|sure|ok(?:ay)?)[,.\s]+)?(?:(?:could|can|would)\s+you\s+|please\s+)?(?:play|put\s+on)\s*(?:\.\.\.|…)?\s*$",
    re.IGNORECASE,
)
_INCOMPLETE_DURATION_CLUE_RE = re.compile(
    r"\b(?:longer|more|shorter|less|over|under)\s+than\s*(?:\.\.\.|…)?\s*$",
    re.IGNORECASE,
)
_TRAILING_CONNECTOR_RE = re.compile(
    r"\b(?:that'?s|which\s+is|with|about|from|for|to|in|on|at|of|into|and|or|then|the|a|an|the\s+one\s+that'?s|longer\s+than|shorter\s+than)\s*(?:\.\.\.|…)?\s*$",
    re.IGNORECASE,
)


def has_incomplete_trailing_connector(text: str) -> bool:
    clean = re.sub(r"[,.!?;:]+$", "", re.sub(r"\s+", " ", (text or "").strip())).strip()
    return bool(clean and _TRAILING_CONNECTOR_RE.search(clean))

_DURATION_MIN_RE = re.compile(
    r"\b(?:longer\s+than|more\s+than|over|at\s+least)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s*(?:min(?:ute)?s?|m\b|sec(?:ond)?s?|s\b)?",
    re.IGNORECASE,
)
_DURATION_MAX_RE = re.compile(
    r"\b(?:shorter\s+than|less\s+than|under)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s*(?:min(?:ute)?s?|m\b|sec(?:ond)?s?|s\b)?",
    re.IGNORECASE,
)
_BARE_DURATION_RE = re.compile(
    r"^\s*(?:about\s+|like\s+|maybe\s+)?(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s*(min(?:ute)?s?|m|sec(?:ond)?s?|s)\s*[.!?]*$",
    re.IGNORECASE,
)

_PLAY_ARTIST_TRACK_RE = re.compile(
    r"(?:^|\b)(?:play|put\s+on|listen\s+to|find(?:\s+an?|\s+the)?)\s+(?:a\s+playlist\s+(?:of|by)\s+|some\s+)?(.+)",
    re.IGNORECASE,
)
_PLAYLIST_PREF_RE = re.compile(r"\bplaylist\b", re.IGNORECASE)
_SONG_PREF_RE = re.compile(r"\b(?:song|track|single)\b", re.IGNORECASE)
_KNOWN_APPS: dict[str, str] = {
    "spotify": "Spotify",
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "firefox": "Mozilla Firefox",
    "edge": "Microsoft Edge",
    "discord": "Discord",
    "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "visual studio code": "Visual Studio Code",
    "steam": "Steam",
    "notepad": "Notepad",
    "calculator": "Calculator",
    "terminal": "Terminal",
    "explorer": "Explorer",
}

_NUMBER_WORDS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}


def _parse_num(tok: str) -> int | None:
    low = (tok or "").strip().lower()
    if low.isdigit():
        return int(low)
    return _NUMBER_WORDS.get(low)


def _format_duration(sec: float | int) -> str:
    s = max(0, int(round(float(sec))))
    return f"{s // 60}:{s % 60:02d}"


@dataclass
class ConversationSlotState:
    active_domain: str = ""
    slots: dict[str, Any] = field(default_factory=dict)
    missing_slots: list[str] = field(default_factory=list)
    awaiting_continuation: bool = False
    candidate_tracks: list[dict[str, Any]] = field(default_factory=list)
    updated_at_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def set_context(self, domain: str, initial_slots: dict[str, Any] | None = None, *, awaiting: bool = False) -> None:
        self.active_domain = domain
        if initial_slots:
            self.slots.update({k: v for k, v in initial_slots.items() if v is not None})
        self.awaiting_continuation = awaiting
        self.updated_at_ms = int(time.time() * 1000)

    def clear(self) -> None:
        self.active_domain = ""
        self.slots.clear()
        self.missing_slots.clear()
        self.awaiting_continuation = False
        self.candidate_tracks.clear()
        self.updated_at_ms = int(time.time() * 1000)

    def to_dict(self) -> dict[str, Any]:
        return {
            "active_domain": self.active_domain,
            "slots": dict(self.slots),
            "missing_slots": list(self.missing_slots),
            "awaiting_continuation": self.awaiting_continuation,
            "candidate_tracks": list(self.candidate_tracks[:5]),
            "updated_at_ms": self.updated_at_ms,
        }


@dataclass
class SlotResolutionResult:
    handled: bool
    status: str  # "incomplete_wait" | "ready_app_launch" | "ready_music_search" | "music_clarify" | "music_plan_updated" | "none"
    domain: str = ""
    missing_slot: str = ""
    slots: dict[str, Any] = field(default_factory=dict)
    resolved_entity: str = ""
    note: str = ""


class SlotFillingEngine:
    """Incremental understanding and multi-turn slot-filling across Friday domains."""

    @classmethod
    def evaluate(
        cls,
        clean_text: str,
        slot_state: ConversationSlotState,
        *,
        is_partial: bool = False,
    ) -> SlotResolutionResult:
        txt = (clean_text or "").strip()
        low = txt.lower()
        if not txt:
            return SlotResolutionResult(handled=False, status="none")

        # 1. Incomplete application-launch start ("Could you open...")
        if _INCOMPLETE_OPEN_RE.match(txt):
            slot_state.set_context("app_launch", {"action": "open_app"}, awaiting=True)
            slot_state.missing_slots = ["target"]
            return SlotResolutionResult(
                handled=True,
                status="incomplete_wait",
                domain="app_launch",
                missing_slot="target",
                slots=dict(slot_state.slots),
            )

        # 2. Continuation filling an awaiting `app_launch` slot ("Spotify.")
        if slot_state.active_domain == "app_launch" and "target" in slot_state.missing_slots:
            stripped_target = re.sub(r"^(?:uh+|um+|please|the|app)\s+", "", low).strip(" .,!?…")
            resolved_app = _KNOWN_APPS.get(stripped_target)
            if not resolved_app and 2 <= len(stripped_target) <= 32 and len(stripped_target.split()) <= 3:
                # Accept clean single/short app names like "Notion" or "Blender"
                if not re.search(r"\b(cancel|stop|never\s*mind|no|nope|don'?t)\b", stripped_target):
                    resolved_app = txt.strip(" .,!?…")
            if resolved_app:
                slot_state.slots["target"] = resolved_app
                slot_state.missing_slots = []
                slot_state.awaiting_continuation = False
                slot_state.updated_at_ms = int(time.time() * 1000)
                return SlotResolutionResult(
                    handled=True,
                    status="ready_app_launch",
                    domain="app_launch",
                    slots=dict(slot_state.slots),
                    resolved_entity=resolved_app,
                )

        # 3. Incomplete music start ("Play...")
        if _INCOMPLETE_PLAY_RE.match(txt):
            slot_state.set_context("music", {"action": "play"}, awaiting=True)
            slot_state.missing_slots = ["artist_or_track"]
            return SlotResolutionResult(
                handled=True,
                status="incomplete_wait",
                domain="music",
                missing_slot="artist_or_track",
                slots=dict(slot_state.slots),
            )

        # 4. Active music context modifications & slot completions
        in_music = slot_state.active_domain == "music"
        music_trigger = bool(
            _PLAY_ARTIST_TRACK_RE.search(txt)
            and (
                in_music
                or _PLAYLIST_PREF_RE.search(txt)
                or _SONG_PREF_RE.search(txt)
                or _DURATION_MIN_RE.search(txt)
                or _DURATION_MAX_RE.search(txt)
                or _INCOMPLETE_DURATION_CLUE_RE.search(txt)
                or re.search(r"\b(?:spotify|play\s+[A-Z]|listen\s+to)\b", txt)
            )
        )

        # 4a. Modification to existing music task ("Also make it a playlist instead.")
        if in_music and _PLAYLIST_PREF_RE.search(txt) and re.search(r"\b(?:also|instead|make\s+it|switch\s+to|change\s+to)\b", low):
            slot_state.slots["playback_preference"] = "playlist"
            slot_state.slots["action"] = "play"
            slot_state.updated_at_ms = int(time.time() * 1000)
            return SlotResolutionResult(
                handled=True,
                status="music_plan_updated",
                domain="music",
                slots=dict(slot_state.slots),
                resolved_entity=str(slot_state.slots.get("artist") or slot_state.slots.get("track") or "playlist"),
                note="playback_preference=playlist",
            )

        # 4b. Completing a missing duration value ("five minutes." or "longer than five minutes.")
        if in_music and (
            _BARE_DURATION_RE.match(txt)
            or _DURATION_MIN_RE.search(txt)
            or _DURATION_MAX_RE.search(txt)
        ):
            updated = cls._extract_duration_slots(txt, slot_state.slots)
            if updated:
                slot_state.missing_slots = [m for m in slot_state.missing_slots if m != "duration_value"]
                slot_state.awaiting_continuation = False
                slot_state.updated_at_ms = int(time.time() * 1000)
                if slot_state.slots.get("artist") or slot_state.slots.get("track"):
                    return SlotResolutionResult(
                        handled=True,
                        status="ready_music_search",
                        domain="music",
                        slots=dict(slot_state.slots),
                        resolved_entity=str(slot_state.slots.get("artist") or slot_state.slots.get("track")),
                    )

        # 4c. New or continued music request ("Yeah, play Alkaline Trio, the song that's longer than...")
        if music_trigger or (in_music and re.match(r"^\s*(?:yeah|yes|sure|play|put\s+on)\b", low)):
            slot_state.set_context("music", {"action": "play"}, awaiting=False)
            cls._extract_music_slots(txt, slot_state.slots)
            cls._extract_duration_slots(txt, slot_state.slots)

            # Detect incomplete trailing clue ("...the song that's longer than...")
            if _INCOMPLETE_DURATION_CLUE_RE.search(txt):
                slot_state.awaiting_continuation = True
                slot_state.missing_slots = ["duration_value"]
                return SlotResolutionResult(
                    handled=True,
                    status="incomplete_wait",
                    domain="music",
                    missing_slot="duration_value",
                    slots=dict(slot_state.slots),
                    resolved_entity=str(slot_state.slots.get("artist") or ""),
                )

            if has_incomplete_trailing_connector(txt):
                slot_state.awaiting_continuation = True
                return SlotResolutionResult(
                    handled=True,
                    status="incomplete_wait",
                    domain=slot_state.active_domain or "music",
                    missing_slot="continuation",
                    slots=dict(slot_state.slots),
                    resolved_entity=str(slot_state.slots.get("artist") or ""),
                )

            if slot_state.slots.get("artist") or slot_state.slots.get("track"):
                has_constraint = bool(
                    slot_state.slots.get("track")
                    or slot_state.slots.get("duration_min_sec")
                    or slot_state.slots.get("duration_max_sec")
                    or slot_state.slots.get("playback_preference") == "playlist"
                )
                if not has_constraint:
                    slot_state.missing_slots = ["track_or_preference"]
                    return SlotResolutionResult(
                        handled=True,
                        status="music_clarify",
                        domain="music",
                        missing_slot="track_or_preference",
                        slots=dict(slot_state.slots),
                        resolved_entity=str(slot_state.slots.get("artist") or ""),
                    )
                slot_state.missing_slots = []
                return SlotResolutionResult(
                    handled=True,
                    status="ready_music_search",
                    domain="music",
                    slots=dict(slot_state.slots),
                    resolved_entity=str(slot_state.slots.get("artist") or slot_state.slots.get("track")),
                )

        return SlotResolutionResult(handled=False, status="none")

    @staticmethod
    def _extract_duration_slots(txt: str, slots: dict[str, Any]) -> bool:
        changed = False
        m_min = _DURATION_MIN_RE.search(txt)
        if m_min:
            n = _parse_num(m_min.group(1))
            if n is not None:
                is_sec = bool(re.search(r"\bsec", m_min.group(0), re.I))
                slots["duration_min_sec"] = n if is_sec else n * 60
                changed = True
        m_max = _DURATION_MAX_RE.search(txt)
        if m_max:
            n = _parse_num(m_max.group(1))
            if n is not None:
                is_sec = bool(re.search(r"\bsec", m_max.group(0), re.I))
                slots["duration_max_sec"] = n if is_sec else n * 60
                changed = True
        m_bare = _BARE_DURATION_RE.match(txt)
        if m_bare and not changed:
            n = _parse_num(m_bare.group(1))
            if n is not None:
                unit = m_bare.group(2).lower()
                sec_val = n if unit.startswith("s") else n * 60
                slots["duration_min_sec"] = sec_val
                changed = True
        return changed

    @staticmethod
    def _extract_music_slots(txt: str, slots: dict[str, Any]) -> None:
        if _PLAYLIST_PREF_RE.search(txt):
            slots["playback_preference"] = "playlist"
        elif _SONG_PREF_RE.search(txt) and not slots.get("playback_preference"):
            slots["playback_preference"] = "song"
        if re.search(r"\bspotify\b", txt, re.I):
            slots["platform"] = "Spotify"

        # Pattern: "play <track> by <artist>"
        m_by = re.search(
            r"\b(?:play|put\s+on|find)\s+(?:the\s+song\s+)?([^,.!?]+?)\s+by\s+([^,.!?]+)",
            txt,
            re.IGNORECASE,
        )
        if m_by:
            t_cand = m_by.group(1).strip()
            a_cand = m_by.group(2).strip()
            if t_cand.lower() not in {"a song", "some music", "something", "a playlist"}:
                slots["track"] = t_cand
            slots["artist"] = a_cand
            return

        # Pattern: "play <artist>, the song that's ..." or "play <artist>"
        m_play = _PLAY_ARTIST_TRACK_RE.search(txt)
        if m_play:
            tail = m_play.group(1).strip()
            # Split before descriptive clauses like ", the song that's ..." or " song that ..."
            head = re.split(
                r"(?:,\s*|\s+)(?:the\s+song|the\s+track|the\s+one|that'?s|which\s+is|longer\s+than|shorter\s+than|on\s+spotify)",
                tail,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0].strip(" .,!?…")
            head = re.sub(r"\b(?:song|track|playlist|music)\b\s*$", "", head, flags=re.IGNORECASE).strip(" .,!?…")
            if head and head.lower() not in {"something", "anything", "music", "it", "that", "one"}:
                if not slots.get("artist"):
                    slots["artist"] = head
                elif head.lower() != str(slots.get("artist")).lower():
                    slots["track"] = head


import asyncio

_MUSIC_CACHE_TTL_S = 120.0
_MUSIC_CACHE_MAX = 64
_MUSIC_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_MUSIC_CACHE_STATS = {"hits": 0, "misses": 0, "evictions": 0}
_MUSIC_HTTP_CLIENTS: dict[int, httpx.AsyncClient] = {}

MUSIC_PLAYBACK_STATES: tuple[str, ...] = (
    "searching",
    "candidates_ready",
    "awaiting_selection",
    "resolving_spotify_item",
    "playback_dispatched",
    "playing",
    "playback_verified",
    "failed",
)

_STOPWORDS = frozenset({"the", "a", "an", "my", "on", "in", "to", "for", "of", "by", "and", "song", "track", "music", "play", "spotify"})


def clear_music_cache() -> None:
    """Clear bounded music metadata cache and reset stats (used in tests/invalidation)."""
    _MUSIC_CACHE.clear()
    _MUSIC_CACHE_STATS["hits"] = 0
    _MUSIC_CACHE_STATS["misses"] = 0
    _MUSIC_CACHE_STATS["evictions"] = 0


def get_music_cache_stats() -> dict[str, int]:
    return {
        "entries": len(_MUSIC_CACHE),
        "max_entries": _MUSIC_CACHE_MAX,
        "ttl_s": int(_MUSIC_CACHE_TTL_S),
        **_MUSIC_CACHE_STATS,
    }


def _normalize_music_cache_key(
    term: str,
    artist: str,
    duration_min_sec: int | None,
    duration_max_sec: int | None,
    limit: int,
) -> str:
    norm_term = " ".join(term.lower().split())
    norm_artist = " ".join(artist.lower().split())
    return f"{norm_term}|a={norm_artist}|d={duration_min_sec}:{duration_max_sec}|l={limit}"


async def init_music_http_client(timeout_s: float = 5.0) -> httpx.AsyncClient:
    """Return a shared lifecycle-managed AsyncClient bound to the current running event loop."""
    loop = asyncio.get_running_loop()
    loop_id = id(loop)
    client = _MUSIC_HTTP_CLIENTS.get(loop_id)
    if client is None or getattr(client, "is_closed", True):
        # Avoid passing httpx.Limits to minimal test doubles monkeypatched onto httpx.AsyncClient.
        if httpx.AsyncClient.__module__.startswith("httpx"):
            client = httpx.AsyncClient(
                timeout=timeout_s,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=60.0),
            )
        else:
            client = httpx.AsyncClient(timeout=timeout_s)
        if hasattr(client, "is_closed") and hasattr(client, "aclose"):
            _MUSIC_HTTP_CLIENTS[loop_id] = client
    return client


async def close_music_http_client() -> None:
    """Cleanly close shared HTTP client(s) owned by the current loop (called from FastAPI lifespan)."""
    try:
        loop_id = id(asyncio.get_running_loop())
        client = _MUSIC_HTTP_CLIENTS.pop(loop_id, None)
        if client is not None and not getattr(client, "is_closed", False) and hasattr(client, "aclose"):
            await client.aclose()
    except RuntimeError:
        for lid in list(_MUSIC_HTTP_CLIENTS):
            c = _MUSIC_HTTP_CLIENTS.pop(lid, None)
            if c is not None and not getattr(c, "is_closed", False) and hasattr(c, "aclose"):
                try:
                    await c.aclose()
                except Exception:
                    pass


def detect_track_version_tag(title: str) -> str:
    """Classify track version markers so standard studio recordings win over live/variant editions."""
    low = (title or "").replace("\u2019", "'").replace("\u2018", "'").lower()
    if "taylor's version" in low or "taylors version" in low:
        return "taylors_version"
    if any(k in low for k in ("cma awards", "live", "concert", "performance", "session")):
        return "live"
    if "acoustic" in low:
        return "acoustic"
    if "remix" in low:
        return "remix"
    if any(k in low for k in ("sped up", "slowed", "nightcore")):
        return "sped_up"
    if "radio edit" in low:
        return "radio_edit"
    if any(k in low for k in ("karaoke", "instrumental", "tribute", "cover")):
        return "derivative"
    if any(k in low for k in ("deluxe", "extended", "bonus")):
        return "deluxe"
    if "remaster" in low:
        return "remastered"
    if "from the vault" in low:
        return "vault"
    return "standard"


def rank_and_select_track_candidate(
    candidates: list[dict[str, Any]],
    *,
    artist: str = "",
    track: str = "",
    version_hint: str = "",
    duration_min_sec: float | None = None,
    duration_max_sec: float | None = None,
    explicit_selection: bool = False,
    selected_title: str = "",
    selected_index: int | None = None,
) -> dict[str, Any]:
    """Deterministically rank music candidates using title, artist, duration, and version tag.

    Prefers the matching standard studio recording when no specific version is requested;
    returns `ambiguous` instead of guessing when multiple plausible editions remain.
    """
    if not candidates:
        return {"decision": "none", "selected": None, "candidates": [], "reason": "no_candidates"}
    if explicit_selection:
        chosen = candidates[0]
        if isinstance(selected_index, int) and 0 <= selected_index < len(candidates):
            chosen = candidates[selected_index]
        elif selected_title:
            want = " ".join(selected_title.lower().split())
            for c in candidates:
                ct = " ".join(str(c.get("track_name") or c.get("title") or "").lower().split())
                if ct == want or want in ct:
                    chosen = c
                    break
        return {
            "decision": "selected",
            "selected": chosen,
            "candidates": candidates[:5],
            "reason": "explicit_user_selection",
        }

    artist_low = " ".join((artist or "").lower().split())
    track_low = " ".join((track or "").lower().split())
    req_ver = detect_track_version_tag(f"{track} {version_hint}".strip())
    wants_variant = req_ver != "standard"

    scored: list[tuple[int, dict[str, Any]]] = []
    for raw in candidates:
        if not isinstance(raw, dict):
            continue
        t_name = str(raw.get("track_name") or raw.get("title") or "").strip()
        a_name = str(raw.get("artist_name") or raw.get("artist") or "").strip()
        if not t_name:
            continue
        dur = raw.get("duration_sec")
        if isinstance(dur, (int, float)):
            if duration_min_sec is not None and float(dur) < float(duration_min_sec):
                continue
            if duration_max_sec is not None and float(dur) > float(duration_max_sec):
                continue
        t_low = " ".join(t_name.lower().split())
        a_low = " ".join(a_name.lower().split())
        tag = str(raw.get("version_tag") or detect_track_version_tag(t_name))

        score = 0
        if track_low:
            if t_low == track_low:
                score += 120
            elif t_low.startswith(track_low) and "(" in t_low:
                score += 75
            elif track_low in t_low:
                score += 55
        else:
            score += 40
        if artist_low:
            if a_low == artist_low:
                score += 60
            elif artist_low in a_low:
                score += 40
            elif a_low:
                score -= 20
        if wants_variant:
            if tag == req_ver:
                score += 60
        else:
            if tag == "standard":
                score += 45
            elif tag == "deluxe":
                score += 10
            elif tag == "taylors_version":
                score -= 10
            elif tag in {"live", "acoustic", "remix"}:
                score -= 35
            elif tag == "derivative":
                score -= 70
        if score > 0:
            enriched = dict(raw)
            enriched["version_tag"] = tag
            enriched["match_score"] = score
            scored.append((score, enriched))

    if not scored:
        return {"decision": "none", "selected": None, "candidates": [], "reason": "no_matching_edition"}

    scored.sort(key=lambda pair: pair[0], reverse=True)
    ranked = [item for _, item in scored[:5]]
    if len(scored) == 1:
        sole_tag = str(ranked[0].get("version_tag") or "standard")
        # Never auto-play a karaoke/cover/live/remix edition without asking when user requested the standard track
        if not wants_variant and sole_tag in {"derivative", "live", "remix", "sped_up"}:
            return {
                "decision": "ambiguous",
                "selected": None,
                "candidates": ranked,
                "reason": f"only_non_standard_{sole_tag}",
            }
        return {"decision": "selected", "selected": ranked[0], "candidates": ranked, "reason": "unique_match"}

    top_score = scored[0][0]
    second_score = scored[1][0]
    if top_score >= 110 and (top_score - second_score) >= 25:
        return {
            "decision": "selected",
            "selected": ranked[0],
            "candidates": ranked,
            "reason": "exact_standard_match" if not wants_variant else f"requested_version_{req_ver}",
        }
    return {
        "decision": "ambiguous",
        "selected": None,
        "candidates": ranked,
        "reason": "multiple_plausible_versions",
    }


def classify_music_playback_state(
    *,
    candidates: list[dict[str, Any]] | None = None,
    explicit_selection: bool = False,
    spotify_uri: str | None = None,
    dispatched: bool = False,
    playing: bool = False,
    playback_verified: bool = False,
    failed: bool = False,
) -> str:
    """
    Map verified evidence onto the canonical 8-state music playback lifecycle.
    Catalog results (iTunes/Deezer) can NEVER yield `playback_verified` or `playing`.
    """
    if failed:
        return "failed"
    if playback_verified and playing:
        return "playback_verified"
    if playing:
        return "playing"
    if dispatched:
        return "playback_dispatched"
    if spotify_uri and spotify_uri.lower().startswith("spotify:") and explicit_selection:
        return "resolving_spotify_item"
    cands = candidates or []
    if cands:
        if len(cands) > 1 and not explicit_selection:
            return "awaiting_selection"
        return "candidates_ready"
    return "searching"


def _levenshtein_bounded(a: str, b: str, max_dist: int = 2) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > max_dist:
        return max_dist + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * len(b)
        row_min = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr[j] = val
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return max_dist + 1
        prev = curr
    return prev[-1]


def _token_matches_fuzzy(query_tok: str, hay_tokens: set[str]) -> bool:
    if query_tok in hay_tokens:
        return True
    max_d = 2 if len(query_tok) >= 9 else (1 if len(query_tok) >= 5 else 0)
    if max_d == 0:
        return False
    return any(_levenshtein_bounded(query_tok, ht, max_d) <= max_d for ht in hay_tokens if len(ht) >= 4)


def spotify_media_matches_query(
    query: str,
    title: str,
    artist: str,
    *,
    selected_title: str = "",
) -> bool:
    """Return True only when whole-word meaningful query tokens (with 1-edit typo tolerance on >=5 char
    tokens such as 'Alkatiri' <-> 'Alkateri') AND version tags match GSMTC title/artist.

    Prevents false positives like 'red' matching 'tired'/'credit' or 'Red' matching
    'Red (Taylor's Version)' / 'Red (Live)' when a standard recording was requested,
    while honoring an explicit `selected_title` chosen by the user or candidate selector.
    """
    eff_query = (selected_title or query or "").strip()
    raw_tokens = [
        tok for tok in re.findall(r"\w+", eff_query.lower())
        if len(tok) >= 2 and tok not in _STOPWORDS
    ]
    if not raw_tokens:
        return False
    unique_tokens = list(dict.fromkeys(raw_tokens))
    hay = f"{title or ''} {artist or ''}".lower()
    hay_tokens = set(re.findall(r"\w+", hay))
    matched = sum(1 for tok in unique_tokens if _token_matches_fuzzy(tok, hay_tokens))
    required = len(unique_tokens) if len(unique_tokens) <= 4 else max(3, int((len(unique_tokens) * 3 + 3) // 4))
    if matched < required:
        return False
    # Enforce version-tag compatibility against the chosen/requested version
    req_ver = detect_track_version_tag(eff_query)
    obs_ver = detect_track_version_tag(title)
    if req_ver != obs_ver:
        return False
    return True


async def search_music_candidates(
    *,
    artist: str = "",
    track_hint: str = "",
    duration_min_sec: int | None = None,
    duration_max_sec: int | None = None,
    limit: int = 5,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """
    Search genuine track metadata via the free public iTunes Search API (no API key).
    Never invents track titles; gracefully returns ok=False when offline/unreachable.
    Uses a lifecycle-managed HTTP client and a bounded 120s in-memory TTL cache.
    """
    term = " ".join(part.strip() for part in (artist, track_hint) if part and part.strip()).strip()
    if not term:
        return {"ok": False, "error": "missing_music_query", "candidates": [], "playback_state": "failed"}

    eff_limit = max(1, min(10, int(limit)))
    cache_key = _normalize_music_cache_key(term, artist, duration_min_sec, duration_max_sec, eff_limit)
    now_mono = time.monotonic()
    cached = _MUSIC_CACHE.get(cache_key)
    if cached is not None and (now_mono - cached[0]) <= _MUSIC_CACHE_TTL_S:
        _MUSIC_CACHE_STATS["hits"] += 1
        out = dict(cached[1])
        out["cache_hit"] = True
        return out
    _MUSIC_CACHE_STATS["misses"] += 1

    url = "https://itunes.apple.com/search"
    has_duration_filter = duration_min_sec is not None or duration_max_sec is not None
    fetch_limit = 200 if has_duration_filter else max(12, min(50, eff_limit * 3))
    params: dict[str, str] = {
        "term": term,
        "entity": "song",
        "limit": str(fetch_limit),
    }
    if artist.strip() and not track_hint.strip():
        params["attribute"] = "artistTerm"
    try:
        client = await init_music_http_client(timeout_s=timeout_s)
        resp = await client.get(url, params=params, timeout=timeout_s)
        if resp.status_code != 200:
            return {
                "ok": False,
                "error": f"music_catalog_http_{resp.status_code}",
                "candidates": [],
                "playback_state": "failed",
            }
        data = resp.json()
        raw_results = data.get("results") if isinstance(data, dict) else []
    except Exception as exc:
        _LOG.debug("music_catalog_search_failed term=%s err=%s", term, exc)
        return {
            "ok": False,
            "error": f"music_catalog_unavailable: {type(exc).__name__}",
            "candidates": [],
            "playback_state": "failed",
        }

    artist_low = " ".join(artist.lower().split())
    seen_titles: set[str] = set()
    matches: list[dict[str, Any]] = []
    for item in raw_results or []:
        if not isinstance(item, dict):
            continue
        t_name = str(item.get("trackName") or "").strip()
        a_name = str(item.get("artistName") or "").strip()
        ms = item.get("trackTimeMillis")
        if not t_name or not isinstance(ms, (int, float)):
            continue
        if artist_low and artist_low not in a_name.lower():
            continue
        dur_sec = round(float(ms) / 1000.0, 1)
        if duration_min_sec is not None and dur_sec < float(duration_min_sec):
            continue
        if duration_max_sec is not None and dur_sec > float(duration_max_sec):
            continue
        dedup = f"{a_name.lower()}::{t_name.lower()}"
        if dedup in seen_titles:
            continue
        seen_titles.add(dedup)
        matches.append(
            {
                "track_name": t_name,
                "artist_name": a_name,
                "album_name": str(item.get("collectionName") or "").strip(),
                "duration_sec": dur_sec,
                "duration_label": _format_duration(dur_sec),
                "version_tag": detect_track_version_tag(t_name),
                "source": "itunes_catalog",
                "is_spotify_id": False,
            }
        )
    # Prefer matching standard studio recordings before truncating to eff_limit
    req_ver = detect_track_version_tag(track_hint)
    matches.sort(key=lambda c: (0 if c.get("version_tag") == req_ver else 1, 0 if c.get("version_tag") == "standard" else 1))
    matches = matches[:eff_limit]

    result_payload = {
        "ok": True,
        "query": term,
        "count": len(matches),
        "candidates": matches,
        "source": "itunes_catalog",
        "playback_state": classify_music_playback_state(candidates=matches, failed=(len(matches) == 0))
        if matches
        else "failed",
        "cache_hit": False,
    }
    if len(_MUSIC_CACHE) >= _MUSIC_CACHE_MAX:
        oldest_key = min(_MUSIC_CACHE, key=lambda k: _MUSIC_CACHE[k][0])
        _MUSIC_CACHE.pop(oldest_key, None)
        _MUSIC_CACHE_STATS["evictions"] += 1
    _MUSIC_CACHE[cache_key] = (time.monotonic(), dict(result_payload))
    return result_payload
