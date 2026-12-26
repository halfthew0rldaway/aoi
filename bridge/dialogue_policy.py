"""
Friday — Proactive Dialogue Policy Engine & Response Variation Manager (Stream F).

Clean, modular, independently testable dialogue selection layer:
- Curated, extensible phrase pools per response category.
- Per-conversation anti-repetition history (never loops the same acknowledgement).
- Wake-acknowledgement deduplication guard (prevents double acks on rapid retriggers).
- Context-aware follow-up selection (e.g., Spotify verified open -> contextual music prompt;
  incomplete command -> gentle continuation cue; music artist without song -> slot prompt).
- Strict completion honesty: completion phrases are ONLY returned when `verified=True`.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

# Curated, extensible phrase pools (natural British-friendly conversational tone, never theatrical)
DEFAULT_PHRASE_POOLS: dict[str, tuple[str, ...]] = {
    "wake_acknowledgement": (
        "Hmm? Yeah? Need a hand?",
        "I'm here. What's up?",
        "Hmm? What can I do for you?",
        "Yes? What are we doing?",
        "I'm listening.",
        "What's up?",
        "Go ahead.",
        "Need something?",
        "Yeah, I'm here.",
        "Right here. What do you need?",
        "Mhm? Go ahead.",
        "What's happening?",
    ),
    "task_acknowledgement": (
        "On it.",
        "Sure.",
        "Got it. I'll take care of that.",
        "Give me a second.",
        "Right away.",
        "Let me take a look.",
    ),
    "progress_update": (
        "Working on it.",
        "Checking that now.",
        "That part worked — moving to the next step.",
        "Almost there.",
    ),
    "clarification": (
        "Which one did you mean?",
        "I found a few matches — which one should we go with?",
        "Could you give me a little more detail?",
        "I don't want to pick the wrong one — which did you have in mind?",
    ),
    "completion": (
        "Done.",
        "All set.",
        "That worked. You're good to go.",
        "It's ready.",
    ),
    "failure": (
        "I couldn't get that to work.",
        "That didn't go through.",
        "I hit a snag before I could verify it.",
        "Something stopped that step from finishing.",
    ),
    "interruption": (
        "Stopping that.",
        "Got it. I'll let go of the controls.",
        "Paused — go ahead.",
        "Okay, dropping that.",
    ),
    "attention": (
        "Need your help with this one.",
        "Can you confirm this?",
        "Hold on — I need your call before continuing.",
    ),
    "recovery": (
        "I lost the window. Let me recover.",
        "That didn't go through. Trying another route.",
        "Re-checking the screen before trying again.",
    ),
    "presence_return": (
        "Welcome back. Ready when you are.",
        "Hey, good to have you back.",
        "Back at the desk. What are we working on?",
        "Welcome back. Picking up where we left off?",
    ),
    "casual_greeting": (
        "Morning. Ready when you are.",
        "Hey, good to have you back.",
        "All good here — what's up?",
        "Pretty good, thanks. Need a hand?",
    ),
}

CONTEXTUAL_FOLLOWUP_POOLS: dict[str, tuple[str, ...]] = {
    "spotify_ready": (
        "There we go. Would you like me to play something? Any particular song or playlist?",
        "Spotify is open. Want me to put something on — a song or a playlist?",
        "All set, Spotify's up. Anything particular you'd like to hear?",
    ),
    "browser_ready": (
        "There we go. Want me to search for something or open a specific page?",
        "It's open. Anything you'd like me to pull up?",
    ),
    "music_artist_only": (
        "Sure. Any particular song, or should I find one for you?",
        "Got it. Any particular song, or would you like me to put together a playlist?",
        "Did you have a specific track in mind, or should I look one up for you?",
    ),
    "file_folder_needed": (
        "Which folder should I use?",
        "Where would you like me to put that?",
    ),
    "diagnostics_fix_offer": (
        "I found the likely issue. Would you like me to apply the fix?",
        "Would you like me to dig into the top cause or leave things as they are?",
    ),
    "incomplete_open": (
        "Sure, what are we opening?",
        "Go ahead — which app did you want to open?",
    ),
    "incomplete_play": (
        "Go ahead — what would you like to listen to?",
        "I'm listening — which song or artist?",
    ),
    "incomplete_duration": (
        "Longer than how many minutes? I'm listening.",
        "Go on — how long was the track?",
    ),
    "diagnostics_done": (
        "Would you like me to take a closer look at any of those?",
        "Want me to dig into the top cause or leave things as they are?",
    ),
}


@dataclass
class ConversationVariationMemory:
    recent_by_category: dict[str, deque[str]] = field(default_factory=dict)
    last_wake_ack_ms: int = 0
    last_wake_phrase: str = ""
    last_short_ack_ms: int = 0
    turn_counter: int = 0


class ResponseVariationManager:
    """Selects context-appropriate, non-repetitive conversational responses per conversation."""

    WAKE_DEDUP_WINDOW_MS = 1800

    def __init__(
        self,
        *,
        custom_pools: dict[str, tuple[str, ...]] | None = None,
        custom_followups: dict[str, tuple[str, ...]] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._pools: dict[str, tuple[str, ...]] = {
            **DEFAULT_PHRASE_POOLS,
            **(custom_pools or {}),
        }
        self._followups: dict[str, tuple[str, ...]] = {
            **CONTEXTUAL_FOLLOWUP_POOLS,
            **(custom_followups or {}),
        }
        self._memory: dict[str, ConversationVariationMemory] = {}

    def register_pool(self, category: str, phrases: list[str] | tuple[str, ...]) -> None:
        clean = tuple(p.strip() for p in phrases if p and p.strip())
        if not clean:
            return
        with self._lock:
            self._pools[category.strip().lower()] = clean

    def _get_mem(self, conversation_id: str) -> ConversationVariationMemory:
        cid = (conversation_id or "default").strip() or "default"
        mem = self._memory.get(cid)
        if mem is None:
            mem = ConversationVariationMemory()
            self._memory[cid] = mem
            if len(self._memory) > 64:
                oldest = next(iter(self._memory))
                if oldest != cid:
                    self._memory.pop(oldest, None)
        return mem

    def _pick_from_pool(
        self,
        conversation_id: str,
        key: str,
        pool: tuple[str, ...],
        *,
        prefer_first_if_unused: bool = False,
    ) -> str:
        if not pool:
            return ""
        if len(pool) == 1:
            return pool[0]
        with self._lock:
            mem = self._get_mem(conversation_id)
            hist = mem.recent_by_category.get(key)
            if hist is None:
                hist = deque(maxlen=max(1, min(len(pool) - 1, 5)))
                mem.recent_by_category[key] = hist
            recent_set = set(hist)
            candidates = [p for p in pool if p not in recent_set]
            if not candidates:
                # Cycle cleanly without repeating the immediate last item
                last = hist[-1] if hist else ""
                candidates = [p for p in pool if p != last] or list(pool)
            mem.turn_counter += 1
            if prefer_first_if_unused and pool[0] in candidates and not hist:
                chosen = pool[0]
            else:
                chosen = candidates[(mem.turn_counter - 1) % len(candidates)]
            hist.append(chosen)
            return chosen

    def choose_wake_ack(
        self,
        conversation_id: str,
        *,
        active_task_running: bool = False,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Return a natural, varied, duplicate-protected wake acknowledgement."""
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            mem = self._get_mem(conversation_id)
            if ts - mem.last_wake_ack_ms < self.WAKE_DEDUP_WINDOW_MS and mem.last_wake_phrase:
                return {
                    "deduplicated": True,
                    "phrase": mem.last_wake_phrase,
                    "speakable": False,
                    "category": "wake_acknowledgement",
                }
            pool = (
                ("I'm listening — go ahead.", "Yeah, I'm here. What's up?", "Mhm? Go ahead.")
                if active_task_running
                else self._pools["wake_acknowledgement"]
            )
            phrase = self._pick_from_pool(
                conversation_id,
                "wake_running" if active_task_running else "wake_acknowledgement",
                pool,
                prefer_first_if_unused=not active_task_running,
            )
            mem.last_wake_ack_ms = ts
            mem.last_wake_phrase = phrase
            return {
                "deduplicated": False,
                "phrase": phrase,
                "speakable": True,
                "category": "wake_acknowledgement",
            }

    def choose_task_ack(self, conversation_id: str) -> str:
        return self._pick_from_pool(conversation_id, "task_acknowledgement", self._pools["task_acknowledgement"])

    def should_speak_short_ack(
        self,
        conversation_id: str,
        *,
        is_partial: bool = False,
        min_gap_ms: int = 1400,
        now_ms: int | None = None,
    ) -> bool:
        """Prevent excessive chatter: never speak acks on unstable partials or back-to-back < 1.4s."""
        if is_partial:
            return False
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            mem = self._get_mem(conversation_id)
            if ts - mem.last_short_ack_ms < min_gap_ms:
                return False
            mem.last_short_ack_ms = ts
            return True

    def choose_contextual_followup(self, conversation_id: str, context_key: str) -> str:
        pool = self._followups.get(context_key)
        if not pool:
            return ""
        return self._pick_from_pool(
            conversation_id,
            f"followup:{context_key}",
            pool,
            prefer_first_if_unused=True,
        )

    def choose_completion(self, conversation_id: str, *, verified: bool) -> str:
        """Guardrail: never emit completion language unless verified=True."""
        if not verified:
            return ""
        return self._pick_from_pool(conversation_id, "completion", self._pools["completion"], prefer_first_if_unused=True)

    def choose_clarification(self, conversation_id: str) -> str:
        return self._pick_from_pool(conversation_id, "clarification", self._pools["clarification"])


class ProactiveDialoguePolicy:
    """Decides when to acknowledge, stay silent, ask a follow-up, or offer next steps."""

    def __init__(self, variation: ResponseVariationManager | None = None) -> None:
        self.variation = variation or ResponseVariationManager()

    def on_wake_detected(self, conversation_id: str, *, active_task_running: bool = False) -> dict[str, Any]:
        return self.variation.choose_wake_ack(conversation_id, active_task_running=active_task_running)

    def on_casual_checkin(self, conversation_id: str) -> str:
        """Select a short, natural, pre-cacheable casual reply without calling an LLM."""
        return self.variation._pick_from_pool(
            conversation_id,
            "casual_greeting",
            self.variation._pools["casual_greeting"],
            prefer_first_if_unused=True,
        )

    def on_incomplete_utterance(
        self,
        conversation_id: str,
        *,
        domain: str,
        missing_slot: str,
        is_partial: bool,
    ) -> dict[str, Any]:
        """Never interrupt mid-partial; offer a brief helpful cue only after a paused incomplete turn."""
        if is_partial:
            return {"action": "wait_silent", "spoken_text": "", "display_text": "Listening for the rest…"}
        if domain == "app_launch" and missing_slot == "target":
            phrase = self.variation.choose_contextual_followup(conversation_id, "incomplete_open")
            return {"action": "prompt_continuation", "spoken_text": phrase, "display_text": phrase}
        if domain == "music" and missing_slot == "duration_value":
            phrase = self.variation.choose_contextual_followup(conversation_id, "incomplete_duration")
            return {"action": "prompt_continuation", "spoken_text": phrase, "display_text": phrase}
        if domain == "music":
            phrase = self.variation.choose_contextual_followup(conversation_id, "incomplete_play")
            return {"action": "prompt_continuation", "spoken_text": phrase, "display_text": phrase}
        return {"action": "wait_silent", "spoken_text": "", "display_text": "Go ahead, I'm still listening."}

    def on_app_verified_open(self, conversation_id: str, app_name: str) -> dict[str, Any]:
        low = (app_name or "").strip().lower()
        if "spotify" in low:
            phrase = self.variation.choose_contextual_followup(conversation_id, "spotify_ready")
            return {
                "followup_domain": "music",
                "platform": "Spotify",
                "display_text": phrase,
                "spoken_text": phrase,
                "options": ["Play a song", "Play a playlist"],
            }
        if any(b in low for b in ("chrome", "firefox", "edge", "browser")):
            phrase = self.variation.choose_contextual_followup(conversation_id, "browser_ready")
            return {
                "followup_domain": "browser_search",
                "platform": app_name,
                "display_text": f"{app_name} is open. {phrase}",
                "spoken_text": phrase,
                "options": [],
            }
        comp = self.variation.choose_completion(conversation_id, verified=True)
        return {
            "followup_domain": "",
            "platform": app_name,
            "display_text": f"{comp} {app_name} is open.".strip(),
            "spoken_text": f"{app_name} is open.",
            "options": [],
        }
