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
    r"\b(?:that'?s|which\s+is|with|about|from|for|and|or|the\s+one\s+that'?s|longer\s+than|shorter\s+than)\s*(?:\.\.\.|…)?\s*$",
    re.IGNORECASE,
)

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

            if is_partial and _TRAILING_CONNECTOR_RE.search(txt):
                slot_state.awaiting_continuation = True
                return SlotResolutionResult(
                    handled=True,
                    status="incomplete_wait",
                    domain="music",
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


_MUSIC_CACHE_TTL_S = 120.0
_MUSIC_CACHE_MAX = 64
_MUSIC_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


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
    Uses a small 120s in-memory TTL cache to avoid repeated TLS/DNS round trips.
    """
    term = " ".join(part.strip() for part in (artist, track_hint) if part and part.strip()).strip()
    if not term:
        return {"ok": False, "error": "missing_music_query", "candidates": []}

    cache_key = f"{term.lower()}|{duration_min_sec}|{duration_max_sec}|{limit}"
    now_mono = time.monotonic()
    cached = _MUSIC_CACHE.get(cache_key)
    if cached is not None and (now_mono - cached[0]) <= _MUSIC_CACHE_TTL_S:
        out = dict(cached[1])
        out["cache_hit"] = True
        return out

    url = "https://itunes.apple.com/search"
    has_duration_filter = duration_min_sec is not None or duration_max_sec is not None
    params: dict[str, str] = {
        "term": term,
        "entity": "song",
        "limit": "200" if has_duration_filter else "50",
    }
    if artist.strip() and not track_hint.strip():
        params["attribute"] = "artistTerm"
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.get(url, params=params)
        if resp.status_code != 200:
            return {"ok": False, "error": f"music_catalog_http_{resp.status_code}", "candidates": []}
        data = resp.json()
        raw_results = data.get("results") if isinstance(data, dict) else []
    except Exception as exc:
        _LOG.debug("music_catalog_search_failed term=%s err=%s", term, exc)
        return {"ok": False, "error": f"music_catalog_unavailable: {type(exc).__name__}", "candidates": []}

    artist_low = artist.strip().lower()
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
                "source": "itunes_catalog",
            }
        )
        if len(matches) >= max(1, min(10, limit)):
            break

    result_payload = {
        "ok": True,
        "query": term,
        "count": len(matches),
        "candidates": matches,
        "source": "itunes_catalog",
    }
    if len(_MUSIC_CACHE) >= _MUSIC_CACHE_MAX:
        oldest_key = min(_MUSIC_CACHE, key=lambda k: _MUSIC_CACHE[k][0])
        _MUSIC_CACHE.pop(oldest_key, None)
    _MUSIC_CACHE[cache_key] = (time.monotonic(), dict(result_payload))
    return result_payload
