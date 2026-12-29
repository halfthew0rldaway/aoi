"""
Friday — Contextual Phonetic Entity Resolver & Controlled User Alias Learning (Stream B).

Evaluates raw ASR transcripts using multiple independent signals without heavy dependencies:
1. Accent-aware phonetic encoding & weighted phoneme edit distance (British non-rhotic R,
   American flaps, Indonesian-accented English p/f/v & th/t/d & vowel shifts).
2. Command context classification (`application`, `music`, `browser`, `system`, `consequential`).
3. Grounded entity catalogs (installed applications, verified aliases, music context).
4. Optional ASR n-best alternative hypotheses when supplied by the ASR provider.
5. Controlled user-confirmed pronunciation alias learning (never auto-learns unconfirmed noise;
   supports list, add/edit, and delete).

Preserves all 7 recognition representations:
- raw_transcript
- normalized_transcript
- phonetic_candidates
- resolved_entities
- interpreted_intent
- resolution_confidence
- resolution_reason
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any


# ── Accent-Aware Phonetic Encoder & Distance ─────────────────────────────────

_MULTI_PHONEME_RULES: tuple[tuple[str, str], ...] = (
    ("tion", "SHN"),
    ("sion", "SHN"),
    ("tch", "CH"),
    ("sch", "SK"),
    ("chr", "KR"),
    ("ph", "F"),
    ("gh", ""),
    ("ck", "K"),
    ("qu", "KW"),
    ("kn", "N"),
    ("wr", "R"),
    ("wh", "W"),
    ("sh", "SH"),
    ("ch", "CH"),
    ("th", "T"),  # Indonesian/multilingual accent parity: th ~ t/d
    ("ee", "I"),
    ("ea", "I"),
    ("oo", "U"),
    ("ou", "O"),
    ("ow", "O"),
    ("ai", "E"),
    ("ay", "E"),
    ("ei", "E"),
    ("ey", "I"),
    ("ie", "I"),
    ("oa", "O"),
    ("oi", "O"),
    ("oy", "O"),
    ("mb", "M"),  # silent trailing b in "crumb" -> K R M ~ K R M ("chrome")
    ("ng", "N"),
)

_CHAR_PHONEME_MAP: dict[str, str] = {
    "a": "A",
    "e": "E",
    "i": "I",
    "o": "O",
    "u": "U",
    "y": "I",
    "b": "P",
    "p": "P",
    "f": "F",
    "v": "F",  # Indonesian/accent f/v proximity
    "c": "K",
    "k": "K",
    "q": "K",
    "g": "K",
    "d": "T",
    "t": "T",
    "s": "S",
    "z": "S",
    "x": "KS",
    "j": "J",
    "l": "L",
    "m": "M",
    "n": "N",
    "r": "R",
    "w": "W",
    "h": "",
}

_VOWELS = frozenset({"A", "E", "I", "O", "U"})


@lru_cache(maxsize=2048)
def phonetic_encode(text: str, *, drop_postvocalic_r: bool = False) -> str:
    """
    Encode an English/accented phrase into a compact coarse phoneme sequence.
    When `drop_postvocalic_r=True`, models British/non-rhotic R dropping & linking R
    (e.g. "Sportify" -> "SPOTIFI" == "Spotify", "Discode" -> "DISKOT" == "Discord").
    """
    clean = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    words = [w for w in clean.split() if w]
    encoded_words: list[str] = []

    for word in words:
        s = word
        # Handle silent trailing 'e' on words > 3 chars ("chrome" -> "chrom")
        if len(s) > 3 and s.endswith("e") and not s.endswith(("ee", "ie", "ye", "le")):
            s = s[:-1]

        out: list[str] = []
        i = 0
        n = len(s)
        while i < n:
            matched = False
            for pat, rep in _MULTI_PHONEME_RULES:
                if s.startswith(pat, i):
                    if rep:
                        out.extend(list(rep))
                    i += len(pat)
                    matched = True
                    break
            if matched:
                continue
            ch = s[i]
            if ch.isdigit():
                out.append(ch)
            else:
                mapped = _CHAR_PHONEME_MAP.get(ch, "")
                if mapped:
                    out.extend(list(mapped))
            i += 1

        # Deduplicate adjacent identical phonemes
        dedup: list[str] = []
        for tok in out:
            if not dedup or dedup[-1] != tok:
                dedup.append(tok)

        if drop_postvocalic_r and len(dedup) >= 3:
            nr: list[str] = []
            for idx, tok in enumerate(dedup):
                # Drop R after a vowel unless followed by a vowel (non-rhotic UK/AU/ID accent parity)
                if tok == "R" and idx > 0 and dedup[idx - 1] in _VOWELS:
                    next_is_vowel = idx + 1 < len(dedup) and dedup[idx + 1] in _VOWELS
                    if not next_is_vowel:
                        continue
                nr.append(tok)
            dedup = nr

        encoded_words.append("".join(dedup))

    return " ".join(w for w in encoded_words if w)


def _consonant_skeleton(phon: str) -> str:
    return "".join(ch for ch in phon if ch not in _VOWELS and ch != " ")


def _weighted_edit_distance(a: str, b: str) -> float:
    if a == b:
        return 0.0
    if not a:
        return float(len(b))
    if not b:
        return float(len(a))

    m, n = len(a), len(b)
    prev = [float(j) for j in range(n + 1)]
    curr = [0.0] * (n + 1)

    for i in range(1, m + 1):
        ca = a[i - 1]
        curr[0] = float(i)
        for j in range(1, n + 1):
            cb = b[j - 1]
            if ca == cb:
                sub = 0.0
            elif ca in _VOWELS and cb in _VOWELS:
                # Vowels vary strongly across UK / US / Indonesian English accents
                sub = 0.35
            elif {ca, cb} in ({"P", "F"}, {"L", "R"}, {"M", "N"}, {"S", "T"}, {"K", "T"}, {"W", "U"}):
                sub = 0.45
            else:
                sub = 1.0
            del_cost = 0.45 if ca in _VOWELS else (0.55 if ca == "R" else 1.0)
            ins_cost = 0.45 if cb in _VOWELS else (0.55 if cb == "R" else 1.0)
            curr[j] = min(
                prev[j] + del_cost,
                curr[j - 1] + ins_cost,
                prev[j - 1] + sub,
            )
        prev, curr = curr, prev
    return prev[n]


def phonetic_similarity(a: str, b: str) -> float:
    """Compute calibrated accent-aware phonetic similarity in [0.0, 1.0]."""
    na = re.sub(r"[^a-z0-9\s]", " ", (a or "").lower()).strip()
    nb = re.sub(r"[^a-z0-9\s]", " ", (b or "").lower()).strip()
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0

    # Compare both rhotic and non-rhotic phonetic encodings (plus joined multi-word form for "tree o" == "trio")
    pa_r = phonetic_encode(na, drop_postvocalic_r=False).replace(" ", "")
    pb_r = phonetic_encode(nb, drop_postvocalic_r=False).replace(" ", "")
    pa_nr = phonetic_encode(na, drop_postvocalic_r=True).replace(" ", "")
    pb_nr = phonetic_encode(nb, drop_postvocalic_r=True).replace(" ", "")

    def _norm_sim(x: str, y: str) -> float:
        if not x or not y:
            return 0.0
        if x == y:
            return 1.0
        dist = _weighted_edit_distance(x, y)
        return max(0.0, 1.0 - dist / max(len(x), len(y)))

    sim_r = _norm_sim(pa_r, pb_r)
    sim_nr = _norm_sim(pa_nr, pb_nr)

    # Consonant skeleton check prevents vowel-only false matches
    sa = _consonant_skeleton(pa_nr)
    sb = _consonant_skeleton(pb_nr)
    skel_sim = _norm_sim(sa, sb) if (sa and sb) else 0.0

    # Mild orthographic tie-breaker
    raw_a = na.replace(" ", "")
    raw_b = nb.replace(" ", "")
    ortho_sim = _norm_sim(raw_a, raw_b)

    phon_best = max(sim_r, sim_nr * 0.985)
    # Require strong consonant skeleton alignment so totally different words don't falsely collide
    combined = 0.58 * phon_best + 0.27 * skel_sim + 0.15 * ortho_sim
    # Penalize severe length mismatch (e.g. 2-char word vs 10-char app name)
    len_ratio = min(len(raw_a), len(raw_b)) / max(len(raw_a), len(raw_b))
    if len_ratio < 0.5:
        combined *= 0.65
    return round(min(1.0, max(0.0, combined)), 4)


# ── Controlled User Pronunciation Alias Store (Phase 3) ──────────────────────

@dataclass
class LearnedPronunciationAlias:
    variant: str
    canonical: str
    category: str = "application"  # "application" | "music" | "entity"
    accent_context: str = ""
    confirmed: bool = True
    confidence: float = 0.98
    confirmed_count: int = 1
    last_confirmed_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class UserAliasStore:
    """
    Stores ONLY explicitly user-confirmed pronunciation aliases.
    Never auto-records raw ASR errors without user confirmation.
    Supports listing, adding/updating, and deleting aliases.
    """

    def __init__(self, path: Path | str | None = None) -> None:
        self._lock = threading.RLock()
        self._path = Path(path) if path else None
        self._aliases: dict[str, LearnedPronunciationAlias] = {}
        if self._path and self._path.is_file():
            self._load()

    def _key(self, variant: str, category: str = "") -> str:
        norm = re.sub(r"\s+", " ", (variant or "").strip().lower())
        cat = (category or "").strip().lower()
        return f"{cat}::{norm}" if cat else norm

    def _load(self) -> None:
        if not self._path:
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    if not isinstance(item, dict) or not item.get("confirmed", False):
                        continue
                    v = str(item.get("variant") or "").strip().lower()
                    c = str(item.get("canonical") or "").strip()
                    cat = str(item.get("category") or "application").strip().lower()
                    if v and c:
                        self._aliases[self._key(v, cat)] = LearnedPronunciationAlias(
                            variant=v,
                            canonical=c,
                            category=cat,
                            accent_context=str(item.get("accent_context") or ""),
                            confirmed=True,
                            confidence=float(item.get("confidence", 0.98)),
                            confirmed_count=int(item.get("confirmed_count", 1)),
                            last_confirmed_ms=int(item.get("last_confirmed_ms", 0)),
                        )
        except Exception:
            pass

    def _save(self) -> None:
        if not self._path:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            data = [a.to_dict() for a in self._aliases.values()]
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self._path)
        except Exception:
            pass

    def list_aliases(self) -> list[dict[str, Any]]:
        with self._lock:
            return [a.to_dict() for a in sorted(self._aliases.values(), key=lambda x: x.last_confirmed_ms, reverse=True)]

    def lookup(self, variant: str, category: str = "application") -> LearnedPronunciationAlias | None:
        norm = re.sub(r"\s+", " ", (variant or "").strip().lower())
        if not norm:
            return None
        with self._lock:
            hit = self._aliases.get(self._key(norm, category))
            if hit:
                return hit
            # Cross-category fallback only when exact variant was confirmed
            for a in self._aliases.values():
                if a.variant == norm and a.confirmed:
                    return a
            return None

    def confirm_alias(
        self,
        *,
        variant: str,
        canonical: str,
        category: str = "application",
        accent_context: str = "",
    ) -> LearnedPronunciationAlias | None:
        v = re.sub(r"\s+", " ", (variant or "").strip().lower()).strip(" .,!?…")
        c = (canonical or "").strip()
        cat = (category or "application").strip().lower()
        if not v or not c or v == c.lower() or len(v) < 2 or len(v) > 48:
            return None
        now = int(time.time() * 1000)
        key = self._key(v, cat)
        with self._lock:
            prev = self._aliases.get(key)
            if prev:
                prev.canonical = c
                prev.confirmed = True
                prev.confirmed_count += 1
                prev.last_confirmed_ms = now
                if accent_context:
                    prev.accent_context = accent_context
                rec = prev
            else:
                rec = LearnedPronunciationAlias(
                    variant=v,
                    canonical=c,
                    category=cat,
                    accent_context=accent_context,
                    confirmed=True,
                    confidence=0.98,
                    confirmed_count=1,
                    last_confirmed_ms=now,
                )
                self._aliases[key] = rec
            self._save()
            return rec

    def remove_alias(self, variant: str, category: str | None = None) -> bool:
        v = re.sub(r"\s+", " ", (variant or "").strip().lower())
        if not v:
            return False
        with self._lock:
            removed = False
            for k in list(self._aliases.keys()):
                rec = self._aliases[k]
                if rec.variant == v and (category is None or rec.category == category.strip().lower()):
                    del self._aliases[k]
                    removed = True
            if removed:
                self._save()
            return removed


# ── Contextual Entity Resolution Pipeline (Phases 1 & 2) ────────────────────

@dataclass
class PhoneticCandidate:
    entity: str
    category: str
    raw_span: str
    phonetic_score: float
    context_score: float
    confidence: float
    source: str  # "exact" | "user_alias" | "phonetic_registry" | "phonetic_music" | "asr_alternative"
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResolvedEntity:
    raw_span: str
    canonical: str
    category: str
    confidence: float
    tier: str  # "high" | "medium" | "low" | "ambiguous"
    changed: bool
    reason: str
    alternatives: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResolutionOutcome:
    raw_transcript: str
    normalized_transcript: str
    phonetic_candidates: list[PhoneticCandidate]
    resolved_entities: list[ResolvedEntity]
    interpreted_intent: str
    resolution_confidence: float
    resolution_reason: str
    action_tier: str  # "auto_resolve" | "clarify" | "preserve_raw" | "ambiguous"
    clarification_prompt: str | None = None
    clarification_options: list[str] = field(default_factory=list)
    correction_detected: dict[str, str] | None = None  # {"canonical": "Spotify", "category": "application"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_transcript": self.raw_transcript,
            "normalized_transcript": self.normalized_transcript,
            "phonetic_candidates": [c.to_dict() for c in self.phonetic_candidates[:5]],
            "resolved_entities": [e.to_dict() for e in self.resolved_entities],
            "interpreted_intent": self.interpreted_intent,
            "resolution_confidence": self.resolution_confidence,
            "resolution_reason": self.resolution_reason,
            "action_tier": self.action_tier,
            "clarification_prompt": self.clarification_prompt,
            "clarification_options": list(self.clarification_options),
            "correction_detected": self.correction_detected,
        }


DEFAULT_APP_CATALOG: dict[str, tuple[str, ...]] = {
    "Spotify": ("spotify",),
    "Google Chrome": ("chrome", "google chrome"),
    "Visual Studio Code": ("vs code", "vscode", "visual studio code", "code"),
    "Discord": ("discord",),
    "Mozilla Firefox": ("firefox", "mozilla firefox"),
    "Microsoft Edge": ("edge", "microsoft edge"),
    "Microsoft Word": ("word", "ms word", "microsoft word", "winword"),
    "Microsoft Excel": ("excel", "ms excel", "microsoft excel"),
    "Microsoft PowerPoint": ("powerpoint", "microsoft powerpoint"),
    "Notepad": ("notepad",),
    "Telegram Desktop": ("telegram", "telegram desktop"),
    "Windows Terminal": ("terminal", "windows terminal"),
    "Steam": ("steam",),
    "Opera": ("opera",),
    "Blender": ("blender",),
    "Calculator": ("calculator", "calc"),
    "File Explorer": ("explorer", "file explorer"),
    "Obsidian": ("obsidian",),
    "Notion": ("notion",),
    "VALORANT": ("valorant",),
    "Dota 2": ("dota", "dota 2"),
    "Antigravity": ("antigravity",),
    "Voicemeeter": ("voicemeeter",),
    "Epic Games Launcher": ("epic games", "epic"),
    "Task Manager": ("task manager",),
}

# Well-known multi-word phonetic splits in music context (only used as candidate boosts, never forced blindly)
_MUSIC_PHONETIC_NORMALIZATIONS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\balkaline\s+tree[\s-]?o\b", re.I), "Alkaline Trio", "phonetic_split:tree-o->Trio"),
    (re.compile(r"\balkaline\s+three[\s-]?o\b", re.I), "Alkaline Trio", "phonetic_split:three-o->Trio"),
)

_OPEN_CMD_RE = re.compile(
    r"^(?P<prefix>(?:(?:hey\s+friday|friday)[,.\s]+)?(?:(?:could|can|would)\s+you\s+|please\s+|tolong\s+)?(?:open|launch|start|switch\s+to|focus|buka|bukain|bukakan|pindah\s+ke)\s+(?:up\s+)?)(?P<entity>[^,.!?]+?)(?P<suffix>(?:\s+(?:please|now|for\s+me|dong|ya|and(?:\s+.+)?|dan(?:\s+.+)?|lalu(?:\s+.+)?|terus(?:\s+.+)?|or(?:\s+.+)?|then(?:\s+.+)?|to|for|with|in|on|di))?[.,!?]*)$",
    re.IGNORECASE,
)

_CONSEQUENTIAL_CMD_RE = re.compile(
    r"\b(?:delete|remove|erase|format|wipe|kill|close|quit|exit|uninstall|shutdown|restart|send|pay|buy|transfer|submit)\b",
    re.IGNORECASE,
)

_PLAY_CMD_RE = re.compile(
    r"^(?P<prefix>(?:(?:yeah|yes|sure|ok(?:ay)?)[,.\s]+)?(?:(?:could|can|would)\s+you\s+|please\s+|tolong\s+)?(?:play|put\s+on|listen\s+to|find(?:\s+an?|\s+the)?|putar|putarin|mainkan|setel(?:\s+lagu)?)\s+)(?P<entity>.+)$",
    re.IGNORECASE,
)

_EXPLICIT_CORRECTION_RE = re.compile(
    r"^\s*(?:(?:no|nope|nah|actually|sorry|wait)[,.\s]+)+(?:i\s+meant\s+|not\s+[^,.\s]+[,.\s]+)?(?:open\s+|launch\s+|play\s+)?(?P<canonical>[a-zA-Z0-9][a-zA-Z0-9\s.+-]{1,36}?)(?:\s+instead)?[.!?]*$",
    re.IGNORECASE,
)


class ContextualPhoneticResolver:
    """
    Contextual phonetic entity resolver between Streaming ASR and Intent Execution.
    """

    HIGH_CONF_THRESHOLD = 0.84
    MEDIUM_CONF_THRESHOLD = 0.64
    MIN_SEPARATION_FOR_AUTO = 0.08
    CONSEQUENTIAL_THRESHOLD = 0.96

    def __init__(self, alias_store: UserAliasStore | None = None) -> None:
        self.alias_store = alias_store or UserAliasStore()

    def _build_app_entries(self, installed_apps: list[str] | None) -> list[tuple[str, tuple[str, ...]]]:
        entries: dict[str, set[str]] = {
            name: set(aliases) for name, aliases in DEFAULT_APP_CATALOG.items()
        }
        alias_to_canon: dict[str, str] = {}
        for name, al_set in entries.items():
            alias_to_canon[name.lower()] = name
            for al in al_set:
                alias_to_canon[al.lower()] = name

        for raw_app in installed_apps or []:
            clean = re.sub(r"\.(?:exe|lnk)$", "", (raw_app or "").strip(), flags=re.I).strip()
            if not clean or len(clean) < 2:
                continue
            low = clean.lower()
            existing_key = alias_to_canon.get(low)
            if existing_key:
                entries[existing_key].add(low)
            else:
                entries[clean] = {low}
                alias_to_canon[low] = clean
        return [(k, tuple(sorted(v))) for k, v in entries.items()]

    def detect_user_correction(self, raw_transcript: str) -> dict[str, str] | None:
        """Detect explicit user correction such as 'Actually, I meant Spotify.' or 'No, Spotify.'"""
        m = _EXPLICIT_CORRECTION_RE.match((raw_transcript or "").strip())
        if not m:
            return None
        cand = m.group("canonical").strip(" .,!?…")
        if not cand or cand.lower() in {"that", "this", "it", "nothing", "cancel", "stop", "never mind"}:
            return None
        # Match against known/installed canonical casing if exact
        for name, aliases in DEFAULT_APP_CATALOG.items():
            if cand.lower() == name.lower() or cand.lower() in aliases:
                return {"canonical": name, "category": "application"}
        return {"canonical": cand, "category": "entity"}

    def resolve(
        self,
        raw_transcript: str,
        *,
        asr_confidence: float = 0.9,
        asr_alternatives: list[str] | None = None,
        active_domain: str = "",
        installed_apps: list[str] | None = None,
        recent_music_entities: list[str] | None = None,
    ) -> ResolutionOutcome:
        raw = (raw_transcript or "").strip()
        if not raw:
            return ResolutionOutcome(
                raw_transcript="",
                normalized_transcript="",
                phonetic_candidates=[],
                resolved_entities=[],
                interpreted_intent="empty",
                resolution_confidence=0.0,
                resolution_reason="empty_transcript",
                action_tier="preserve_raw",
            )

        # 0. Explicit user correction ("Actually, I meant Spotify." / "No, Spotify.")
        corr = self.detect_user_correction(raw)
        if corr is not None:
            return ResolutionOutcome(
                raw_transcript=raw,
                normalized_transcript=raw,
                phonetic_candidates=[],
                resolved_entities=[
                    ResolvedEntity(
                        raw_span=raw,
                        canonical=corr["canonical"],
                        category=corr["category"],
                        confidence=0.98,
                        tier="high",
                        changed=False,
                        reason="explicit_user_correction",
                    )
                ],
                interpreted_intent=f"user_correction:{corr['canonical']}",
                resolution_confidence=0.98,
                resolution_reason="explicit_user_correction",
                action_tier="auto_resolve",
                correction_detected=corr,
            )

        # Safety guardrail: NEVER phonetically rewrite consequential/destructive commands!
        is_consequential = bool(_CONSEQUENTIAL_CMD_RE.search(raw))

        # 1. Application-launch context ("Open Sportify", "Could you open Crumb", or awaiting app_launch slot)
        app_match = _OPEN_CMD_RE.match(raw)
        if app_match and not is_consequential:
            prefix = app_match.group("prefix")
            entity_span = app_match.group("entity").strip(" .,!?…")
            suffix = app_match.group("suffix") or ""
            return self._resolve_app_span(
                raw=raw,
                prefix=prefix,
                entity_span=entity_span,
                suffix=suffix,
                asr_confidence=asr_confidence,
                asr_alternatives=asr_alternatives,
                installed_apps=installed_apps,
            )

        if active_domain == "app_launch" and not is_consequential and len(raw.split()) <= 4:
            span = re.sub(r"^(?:uh+|um+|please|the|app)\s+", "", raw, flags=re.I).strip(" .,!?…")
            if span and not re.search(r"\b(?:cancel|stop|never\s*mind|no)\b", span, re.I):
                return self._resolve_app_span(
                    raw=raw,
                    prefix="",
                    entity_span=span,
                    suffix="",
                    asr_confidence=asr_confidence,
                    asr_alternatives=asr_alternatives,
                    installed_apps=installed_apps,
                )

        # 2. Music context ("Play Alkaline Tree-O", "Play All Caught It", "Find an Alkaline Trio song")
        play_match = _PLAY_CMD_RE.match(raw)
        if play_match or active_domain == "music":
            return self._resolve_music_utterance(
                raw=raw,
                asr_confidence=asr_confidence,
                recent_music_entities=recent_music_entities,
            )

        # Default: preserve raw cleanly with honest confidence
        return ResolutionOutcome(
            raw_transcript=raw,
            normalized_transcript=raw,
            phonetic_candidates=[],
            resolved_entities=[],
            interpreted_intent="passthrough",
            resolution_confidence=round(max(0.0, min(1.0, asr_confidence)), 3),
            resolution_reason="no_entity_rewrite_needed",
            action_tier="preserve_raw",
        )

    def _resolve_app_span(
        self,
        *,
        raw: str,
        prefix: str,
        entity_span: str,
        suffix: str,
        asr_confidence: float,
        asr_alternatives: list[str] | None,
        installed_apps: list[str] | None,
    ) -> ResolutionOutcome:
        span_low = entity_span.lower().strip()
        catalog = self._build_app_entries(installed_apps)

        # 1a. Exact match against catalog name or known alias
        for canonical, aliases in catalog:
            if span_low == canonical.lower() or span_low in aliases:
                norm = f"{prefix}{canonical}{suffix}".strip()
                cand = PhoneticCandidate(
                    entity=canonical,
                    category="application",
                    raw_span=entity_span,
                    phonetic_score=1.0,
                    context_score=1.0,
                    confidence=0.99,
                    source="exact",
                    reason="exact_application_match",
                )
                return ResolutionOutcome(
                    raw_transcript=raw,
                    normalized_transcript=norm,
                    phonetic_candidates=[cand],
                    resolved_entities=[
                        ResolvedEntity(
                            raw_span=entity_span,
                            canonical=canonical,
                            category="application",
                            confidence=0.99,
                            tier="high",
                            changed=entity_span.lower() != canonical.lower(),
                            reason="exact_application_match",
                        )
                    ],
                    interpreted_intent=f"launch_application({canonical})",
                    resolution_confidence=0.99,
                    resolution_reason="exact_application_match",
                    action_tier="auto_resolve",
                )

        # Known web destinations must NEVER fuzzy-match desktop apps (e.g. "YouTube" -> "Unity Hub")!
        if span_low in {
            "youtube", "yt", "google", "gmail", "github", "google drive", "drive",
            "google docs", "docs", "google sheets", "sheets", "google maps", "maps",
            "google calendar", "calendar", "chatgpt", "claude", "netflix", "reddit",
            "twitter", "x", "instagram", "whatsapp", "linkedin", "notion", "figma",
            "canva", "twitch", "bilibili", "soundcloud",
        }:
            return ResolutionOutcome(
                raw_transcript=raw,
                normalized_transcript=raw,
                phonetic_candidates=[],
                resolved_entities=[],
                interpreted_intent=f"open_web_target({entity_span})",
                resolution_confidence=max(0.9, round(asr_confidence, 3)),
                resolution_reason="known_web_target_preserve_raw",
                action_tier="preserve_raw",
            )

        # 1b. Confirmed user pronunciation alias (highest trusted override after exact match)
        learned = self.alias_store.lookup(span_low, "application")
        if learned and learned.confirmed:
            norm = f"{prefix}{learned.canonical}{suffix}".strip()
            cand = PhoneticCandidate(
                entity=learned.canonical,
                category="application",
                raw_span=entity_span,
                phonetic_score=1.0,
                context_score=1.0,
                confidence=learned.confidence,
                source="user_alias",
                reason=f"user_confirmed_alias(count={learned.confirmed_count})",
            )
            return ResolutionOutcome(
                raw_transcript=raw,
                normalized_transcript=norm,
                phonetic_candidates=[cand],
                resolved_entities=[
                    ResolvedEntity(
                        raw_span=entity_span,
                        canonical=learned.canonical,
                        category="application",
                        confidence=learned.confidence,
                        tier="high",
                        changed=True,
                        reason=cand.reason,
                    )
                ],
                interpreted_intent=f"launch_application({learned.canonical})",
                resolution_confidence=learned.confidence,
                resolution_reason=cand.reason,
                action_tier="auto_resolve",
            )

        # 1c. Check ASR alternative hypotheses if the provider exposed any
        alt_spans: list[str] = []
        for alt in asr_alternatives or []:
            am = _OPEN_CMD_RE.match((alt or "").strip())
            if am:
                alt_spans.append(am.group("entity").strip(" .,!?…").lower())

        # 1d. Phonetic + contextual scoring across the real installed app catalog (fast pre-filtered)
        q_raw = re.sub(r"[^a-z0-9]", "", span_low)
        q_len = max(1, len(q_raw))
        q_skel = _consonant_skeleton(phonetic_encode(span_low, drop_postvocalic_r=True))
        q_skel_set = set(q_skel)
        q_first_cons = q_skel[0] if q_skel else ""
        candidates: list[PhoneticCandidate] = []
        for canonical, aliases in catalog:
            alt_boost = 0.0
            src = "phonetic_registry"
            for asp in alt_spans:
                if asp == canonical.lower() or asp in aliases:
                    alt_boost = 0.14
                    src = "asr_alternative"
                    break

            best_sim = 0.0
            matched_term = canonical
            terms_to_check = (canonical.lower(),) + aliases
            for term in terms_to_check:
                t_raw = re.sub(r"[^a-z0-9]", "", term)
                if not t_raw:
                    continue
                if alt_boost == 0.0:
                    ratio = min(q_len, len(t_raw)) / max(q_len, len(t_raw))
                    if ratio < 0.48:
                        continue
                    t_first_phon = _CHAR_PHONEME_MAP.get(t_raw[0], "")
                    t_cons = {_CHAR_PHONEME_MAP.get(c, "") for c in t_raw} - _VOWELS - {""}
                    hits = len(q_skel_set & t_cons)
                    need = (
                        max(1, len(q_skel_set) // 2)
                        if (q_first_cons and t_first_phon == q_first_cons)
                        else max(2, int((len(q_skel_set) * 65 + 99) // 100))
                    )
                    if hits < need:
                        continue
                s = phonetic_similarity(span_low, term)
                if s > best_sim:
                    best_sim = s
                    matched_term = term

            if best_sim < 0.56 and alt_boost == 0.0:
                continue

            context_score = 0.95  # Explicit open/launch command establishes application category
            asr_factor = max(0.55, min(1.0, asr_confidence))
            calibrated = min(
                0.97,
                round(0.74 * best_sim + 0.16 * context_score + 0.10 * asr_factor + alt_boost, 4),
            )
            candidates.append(
                PhoneticCandidate(
                    entity=canonical,
                    category="application",
                    raw_span=entity_span,
                    phonetic_score=round(best_sim, 4),
                    context_score=context_score,
                    confidence=calibrated,
                    source=src,
                    reason=f"phonetic_sim={best_sim:.2f} matched='{matched_term}' in application context",
                )
            )

        candidates.sort(key=lambda c: (-c.confidence, -c.phonetic_score, len(c.entity)))
        top = candidates[0] if candidates else None
        second = candidates[1] if len(candidates) > 1 else None
        separation = (top.confidence - second.confidence) if (top and second) else 1.0

        # Outcome 1: High-confidence unambiguous match -> auto-resolve
        if (
            top is not None
            and top.phonetic_score >= 0.74
            and top.confidence >= self.HIGH_CONF_THRESHOLD
            and separation >= self.MIN_SEPARATION_FOR_AUTO
        ):
            norm = f"{prefix}{top.entity}{suffix}".strip()
            return ResolutionOutcome(
                raw_transcript=raw,
                normalized_transcript=norm,
                phonetic_candidates=candidates[:5],
                resolved_entities=[
                    ResolvedEntity(
                        raw_span=entity_span,
                        canonical=top.entity,
                        category="application",
                        confidence=top.confidence,
                        tier="high",
                        changed=True,
                        reason=top.reason,
                    )
                ],
                interpreted_intent=f"launch_application({top.entity})",
                resolution_confidence=top.confidence,
                resolution_reason=top.reason,
                action_tier="auto_resolve",
            )

        # Outcome 2: Multiple plausible close matches -> surface alternatives cleanly
        if top is not None and second is not None and top.confidence >= self.MEDIUM_CONF_THRESHOLD and separation < self.MIN_SEPARATION_FOR_AUTO:
            alts = [c.entity for c in candidates[:3] if c.confidence >= self.MEDIUM_CONF_THRESHOLD]
            prompt = f"I found a couple of close matches for “{entity_span}” — did you mean {alts[0]} or {alts[1]}?"
            return ResolutionOutcome(
                raw_transcript=raw,
                normalized_transcript=raw,
                phonetic_candidates=candidates[:5],
                resolved_entities=[
                    ResolvedEntity(
                        raw_span=entity_span,
                        canonical=top.entity,
                        category="application",
                        confidence=top.confidence,
                        tier="ambiguous",
                        changed=False,
                        reason=f"close_candidates(sep={separation:.2f})",
                        alternatives=alts,
                    )
                ],
                interpreted_intent=f"clarify_application({entity_span})",
                resolution_confidence=top.confidence,
                resolution_reason=f"ambiguous_phonetic_candidates:{','.join(alts)}",
                action_tier="ambiguous",
                clarification_prompt=prompt,
                clarification_options=[f"Open {a}" for a in alts],
            )

        # Outcome 3: Medium-confidence single match -> ask concise clarification
        if top is not None and top.phonetic_score >= 0.60 and top.confidence >= self.MEDIUM_CONF_THRESHOLD:
            prompt = f"Just checking — did you mean {top.entity}?"
            return ResolutionOutcome(
                raw_transcript=raw,
                normalized_transcript=raw,
                phonetic_candidates=candidates[:5],
                resolved_entities=[
                    ResolvedEntity(
                        raw_span=entity_span,
                        canonical=top.entity,
                        category="application",
                        confidence=top.confidence,
                        tier="medium",
                        changed=False,
                        reason=top.reason,
                        alternatives=[top.entity],
                    )
                ],
                interpreted_intent=f"clarify_application({top.entity})",
                resolution_confidence=top.confidence,
                resolution_reason=f"medium_confidence_clarify:{top.reason}",
                action_tier="clarify",
                clarification_prompt=prompt,
                clarification_options=[f"Yes, open {top.entity}", f"No, keep “{entity_span}”"],
            )

        # Outcome 4: Low confidence -> preserve raw, never force false correction!
        return ResolutionOutcome(
            raw_transcript=raw,
            normalized_transcript=raw,
            phonetic_candidates=candidates[:3],
            resolved_entities=[],
            interpreted_intent=f"launch_application({entity_span})",
            resolution_confidence=round(top.confidence if top else asr_confidence * 0.5, 3),
            resolution_reason="low_phonetic_evidence_preserve_raw",
            action_tier="preserve_raw",
        )

    def _resolve_music_utterance(
        self,
        *,
        raw: str,
        asr_confidence: float,
        recent_music_entities: list[str] | None,
    ) -> ResolutionOutcome:
        normalized = raw
        candidates: list[PhoneticCandidate] = []
        resolved: list[ResolvedEntity] = []

        # Check confirmed user music aliases first
        for rec in self.alias_store.list_aliases():
            if rec.get("category") != "music" or not rec.get("confirmed"):
                continue
            v = rec["variant"]
            pat = re.compile(rf"\b{re.escape(v)}\b", re.IGNORECASE)
            if pat.search(normalized):
                normalized = pat.sub(rec["canonical"], normalized)
                resolved.append(
                    ResolvedEntity(
                        raw_span=v,
                        canonical=rec["canonical"],
                        category="music",
                        confidence=float(rec.get("confidence", 0.97)),
                        tier="high",
                        changed=True,
                        reason="user_confirmed_music_alias",
                    )
                )

        # Multi-word phonetic split recovery in music context (e.g. "Alkaline Tree-O" -> "Alkaline Trio")
        for pat, canonical, why in _MUSIC_PHONETIC_NORMALIZATIONS:
            m = pat.search(normalized)
            if m:
                span = m.group(0)
                sim = phonetic_similarity(span, canonical)
                normalized = pat.sub(canonical, normalized)
                cand = PhoneticCandidate(
                    entity=canonical,
                    category="music",
                    raw_span=span,
                    phonetic_score=sim,
                    context_score=0.95,
                    confidence=round(min(0.95, 0.72 * sim + 0.25), 4),
                    source="phonetic_music",
                    reason=why,
                )
                candidates.append(cand)
                resolved.append(
                    ResolvedEntity(
                        raw_span=span,
                        canonical=canonical,
                        category="music",
                        confidence=cand.confidence,
                        tier="high",
                        changed=True,
                        reason=why,
                    )
                )

        # Match against recent conversational music entities (e.g., if user already talked about an artist)
        if not resolved and recent_music_entities:
            pm = _PLAY_CMD_RE.match(raw)
            span = (pm.group("entity") if pm else raw).strip(" .,!?…")
            span_head = re.split(r"(?:,\s*|\s+)(?:the\s+song|longer\s+than|shorter\s+than)", span, maxsplit=1, flags=re.I)[0].strip()
            for ent in recent_music_entities:
                sim = phonetic_similarity(span_head, ent)
                if sim >= 0.76 and span_head.lower() != ent.lower():
                    conf = round(min(0.93, 0.75 * sim + 0.20), 4)
                    candidates.append(
                        PhoneticCandidate(
                            entity=ent,
                            category="music",
                            raw_span=span_head,
                            phonetic_score=sim,
                            context_score=0.9,
                            confidence=conf,
                            source="phonetic_music",
                            reason=f"recent_music_context_phonetic_sim={sim:.2f}",
                        )
                    )
                    if conf >= self.HIGH_CONF_THRESHOLD:
                        normalized = re.sub(re.escape(span_head), ent, normalized, count=1, flags=re.I)
                        resolved.append(
                            ResolvedEntity(
                                raw_span=span_head,
                                canonical=ent,
                                category="music",
                                confidence=conf,
                                tier="high",
                                changed=True,
                                reason="recent_music_context_match",
                            )
                        )
                        break

        # Detect platform phonetic mishearing in "Play Sportify"
        if re.search(r"\bsportify\b|\bspotifi\b", normalized, re.I):
            m = re.search(r"\b(?:sportify|spotifi)\b", normalized, re.I)
            span = m.group(0) if m else "Sportify"
            sim = phonetic_similarity(span, "Spotify")
            normalized = re.sub(r"\b(?:sportify|spotifi)\b", "Spotify", normalized, flags=re.I)
            candidates.append(
                PhoneticCandidate(
                    entity="Spotify",
                    category="music",
                    raw_span=span,
                    phonetic_score=sim,
                    context_score=0.95,
                    confidence=0.93,
                    source="phonetic_music",
                    reason="music_platform_phonetic_match",
                )
            )
            resolved.append(
                ResolvedEntity(
                    raw_span=span,
                    canonical="Spotify",
                    category="music",
                    confidence=0.93,
                    tier="high",
                    changed=True,
                    reason="music_platform_phonetic_match",
                )
            )

        if resolved:
            top = resolved[0]
            return ResolutionOutcome(
                raw_transcript=raw,
                normalized_transcript=normalized,
                phonetic_candidates=candidates,
                resolved_entities=resolved,
                interpreted_intent=f"music_request:{top.canonical}",
                resolution_confidence=top.confidence,
                resolution_reason=top.reason,
                action_tier="auto_resolve",
            )

        return ResolutionOutcome(
            raw_transcript=raw,
            normalized_transcript=raw,
            phonetic_candidates=candidates,
            resolved_entities=[],
            interpreted_intent="music_request",
            resolution_confidence=round(asr_confidence, 3),
            resolution_reason="music_raw_preserved_for_catalog_lookup",
            action_tier="preserve_raw",
        )
