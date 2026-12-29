"""
Friday — Context-Aware Application Context, Capability Registry & Target Resolution Engine.

Separates:
- ApplicationContext (requested, launched, foreground, task-bound, preferred, recent interactions, TTL)
- EntityContext (active artist, track, album, playlist, media platform, search query, TTL)
- AppCapabilityRegistry (launch mechanism, URI protocol support, supported operations, execution adapter)
- ContextualTargetResolver with strict 6-level precedence:
    1. Explicit application mentioned in the current utterance.
    2. Explicit application referenced by the active task.
    3. Strongly established application context from the active conversation (if semantically relevant).
    4. Currently active/foreground application when semantically relevant.
    5. User-confirmed application preference.
    6. Verified available application integrations as a final fallback.

Guarantees:
- Never silently substitutes a browser when a desktop app target (e.g. Spotify) is clear.
- Distinguishes conversational continuation from explicit target changes ("Play it on YouTube")
  and non-playback intents ("Search for Alkaleri lyrics").
- Expires or invalidates superseded/cancelled contexts cleanly.
"""

from __future__ import annotations

import ast
import operator as _op
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Literal

IntentCategory = Literal[
    "app_launch",
    "media_play",
    "media_control",
    "media_status",
    "search",
    "browser_open_result",
    "browser_go_back",
    "browser_tab_control",
    "browser_summarize",
    "document_write",
    "document_write_from_summary",
    "document_save",
    "app_navigation",
    "volume_control",
    "playlist_select",
    "artist_album_lookup",
    "quick_calculation",
    "note_capture",
    "note_search",
    "reminder_create",
    "memory_recall",
    "repeat_last_action",
    "network_check",
    "pc_diagnostics",
    "cancel_task",
    "general_question",
]

ContextSource = Literal[
    "explicit_utterance",
    "active_task",
    "previous_app_launch",
    "conversation_context",
    "foreground_app",
    "user_preference",
    "integration_fallback",
    "none",
]


def _now_ms() -> int:
    return int(time.time() * 1000)


# ── Application Capability Registry ───────────────────────────────────────────

@dataclass(frozen=True)
class AppCapabilityProfile:
    app_id: str
    display_name: str
    aliases: tuple[str, ...]
    launch_mechanism: str  # "shell_execute" | "apps_folder" | "uri_protocol" | "web_url"
    uri_protocols: tuple[str, ...] = ()
    cli_capabilities: tuple[str, ...] = ()
    supported_operations: tuple[str, ...] = ()
    media_playback: bool = False
    web_only: bool = False
    execution_adapter: str = "local_launch"
    preferred_play_adapter: str = ""

    def supports(self, operation: str) -> bool:
        return operation in self.supported_operations

    def to_dict(self, *, running: bool = False, protocol_registered: bool | None = None) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "display_name": self.display_name,
            "aliases": list(self.aliases),
            "launch_mechanism": self.launch_mechanism,
            "uri_protocols": list(self.uri_protocols),
            "cli_capabilities": list(self.cli_capabilities),
            "supported_operations": list(self.supported_operations),
            "media_playback": self.media_playback,
            "web_only": self.web_only,
            "running": running,
            "protocol_registered": protocol_registered,
            "execution_adapter": self.execution_adapter,
            "preferred_play_adapter": self.preferred_play_adapter,
        }


DEFAULT_APP_CAPABILITIES: dict[str, AppCapabilityProfile] = {
    "spotify": AppCapabilityProfile(
        app_id="spotify",
        display_name="Spotify",
        aliases=("spotify", "spotifay", "spotifi"),
        launch_mechanism="shell_execute",
        uri_protocols=("spotify:",),
        cli_capabilities=("--protocol-uri",),
        supported_operations=(
            "app_launch",
            "media_play",
            "media_control",
            "playlist_select",
            "artist_album_lookup",
            "app_navigation",
        ),
        media_playback=True,
        execution_adapter="spotify_uri",
        preferred_play_adapter="spotify_uri",
    ),
    "youtube": AppCapabilityProfile(
        app_id="youtube",
        display_name="YouTube",
        aliases=("youtube", "yt", "you tube"),
        launch_mechanism="web_url",
        uri_protocols=("https:",),
        supported_operations=("media_play", "search", "playlist_select", "artist_album_lookup", "app_navigation"),
        media_playback=True,
        web_only=True,
        execution_adapter="browser_url",
        preferred_play_adapter="youtube_url",
    ),
    "youtube_music": AppCapabilityProfile(
        app_id="youtube_music",
        display_name="YouTube Music",
        aliases=("youtube music", "yt music"),
        launch_mechanism="web_url",
        uri_protocols=("https:",),
        supported_operations=("media_play", "search", "playlist_select", "artist_album_lookup"),
        media_playback=True,
        web_only=True,
        execution_adapter="browser_url",
        preferred_play_adapter="youtube_music_url",
    ),
    "chrome": AppCapabilityProfile(
        app_id="chrome",
        display_name="Google Chrome",
        aliases=("chrome", "google chrome", "browser"),
        launch_mechanism="shell_execute",
        uri_protocols=("https:", "http:"),
        cli_capabilities=("--new-tab",),
        supported_operations=("app_launch", "search", "app_navigation"),
        media_playback=False,
        execution_adapter="local_launch",
    ),
    "edge": AppCapabilityProfile(
        app_id="edge",
        display_name="Microsoft Edge",
        aliases=("edge", "microsoft edge"),
        launch_mechanism="shell_execute",
        uri_protocols=("https:", "http:"),
        supported_operations=("app_launch", "search", "app_navigation"),
        media_playback=False,
        execution_adapter="local_launch",
    ),
    "firefox": AppCapabilityProfile(
        app_id="firefox",
        display_name="Mozilla Firefox",
        aliases=("firefox", "mozilla firefox"),
        launch_mechanism="shell_execute",
        uri_protocols=("https:", "http:"),
        supported_operations=("app_launch", "search", "app_navigation"),
        media_playback=False,
        execution_adapter="local_launch",
    ),
    "discord": AppCapabilityProfile(
        app_id="discord",
        display_name="Discord",
        aliases=("discord",),
        launch_mechanism="shell_execute",
        uri_protocols=("discord:",),
        supported_operations=("app_launch", "app_navigation"),
        media_playback=False,
        execution_adapter="local_launch",
    ),
    "vscode": AppCapabilityProfile(
        app_id="vscode",
        display_name="Visual Studio Code",
        aliases=("vs code", "vscode", "visual studio code", "code"),
        launch_mechanism="shell_execute",
        uri_protocols=("vscode:",),
        cli_capabilities=("--reuse-window",),
        supported_operations=("app_launch", "app_navigation"),
        media_playback=False,
        execution_adapter="local_launch",
    ),
    "vlc": AppCapabilityProfile(
        app_id="vlc",
        display_name="VLC Media Player",
        aliases=("vlc", "vlc media player"),
        launch_mechanism="shell_execute",
        supported_operations=("app_launch", "media_control"),
        media_playback=True,
        execution_adapter="local_launch",
    ),
    "steam": AppCapabilityProfile(
        app_id="steam",
        display_name="Steam",
        aliases=("steam",),
        launch_mechanism="shell_execute",
        uri_protocols=("steam:",),
        supported_operations=("app_launch", "app_navigation"),
        media_playback=False,
        execution_adapter="local_launch",
    ),
    "notion": AppCapabilityProfile(
        app_id="notion",
        display_name="Notion",
        aliases=("notion",),
        launch_mechanism="shell_execute",
        uri_protocols=("notion:",),
        supported_operations=("app_launch", "app_navigation"),
        media_playback=False,
        execution_adapter="local_launch",
    ),
    "terminal": AppCapabilityProfile(
        app_id="terminal",
        display_name="Windows Terminal",
        aliases=("terminal", "windows terminal", "wt"),
        launch_mechanism="direct_spawn",
        supported_operations=("app_launch",),
        media_playback=False,
        execution_adapter="local_launch",
    ),
    "word": AppCapabilityProfile(
        app_id="word",
        display_name="Microsoft Word",
        aliases=("word", "microsoft word", "ms word", "winword", "winword.exe"),
        launch_mechanism="shell_execute",
        supported_operations=(
            "app_launch",
            "document_write",
            "document_write_from_summary",
            "document_save",
        ),
        media_playback=False,
        execution_adapter="win32_word_com",
    ),
}


class AppCapabilityRegistry:
    """Canonical registry combining static capability metadata with live desktop state."""

    def __init__(self) -> None:
        self._profiles: dict[str, AppCapabilityProfile] = dict(DEFAULT_APP_CAPABILITIES)

    def normalize_app_id(self, name: str | None) -> str | None:
        raw = (name or "").strip().lower()
        if not raw:
            return None
        raw = re.sub(r"\.exe$", "", raw).strip()
        if raw in self._profiles:
            return raw
        for app_id, prof in self._profiles.items():
            if raw == prof.display_name.lower() or raw in prof.aliases:
                return app_id
        for app_id, prof in self._profiles.items():
            if any(alias and re.search(rf"\b{re.escape(alias)}\b", raw) for alias in prof.aliases):
                return app_id
        return None

    def get(self, name_or_id: str | None) -> AppCapabilityProfile | None:
        app_id = self.normalize_app_id(name_or_id)
        if not app_id:
            return None
        return self._profiles.get(app_id)

    def display_name(self, name_or_id: str | None) -> str:
        prof = self.get(name_or_id)
        if prof:
            return prof.display_name
        return (name_or_id or "").strip()

    def build_spotify_uri(
        self,
        *,
        spotify_uri: str | None = None,
        spotify_web_url: str | None = None,
        query: str = "",
        kind: str = "track",
    ) -> dict[str, Any]:
        """
        Build a verified native `spotify:` deep-link URI so Windows routes playback directly
        into the installed Spotify desktop app (`Spotify.exe --protocol-uri`) rather than a browser.
        """
        if spotify_uri and spotify_uri.lower().startswith("spotify:"):
            return {
                "uri": spotify_uri.strip(),
                "adapter": "spotify_uri_direct",
                "direct_entity": True,
            }
        if spotify_web_url:
            m = re.search(
                r"open\.spotify\.com/(track|album|artist|playlist|episode|show)/([A-Za-z0-9]+)",
                spotify_web_url,
                re.IGNORECASE,
            )
            if m:
                ent_kind = m.group(1).lower()
                ent_id = m.group(2)
                return {
                    "uri": f"spotify:{ent_kind}:{ent_id}",
                    "adapter": "spotify_uri_direct",
                    "direct_entity": True,
                }
        clean_q = re.sub(r"\s+", " ", (query or "").strip())
        if clean_q:
            encoded = urllib.parse.quote(clean_q, safe="")
            # Spotify desktop native protocol supports `spotify:search:<query>` natively!
            return {
                "uri": f"spotify:search:{encoded}",
                "adapter": "spotify_uri_search",
                "direct_entity": False,
                "query": clean_q,
                "requested_kind": kind,
            }
        return {
            "uri": "spotify:",
            "adapter": "spotify_launch",
            "direct_entity": False,
        }

    def build_youtube_url(self, query: str) -> str:
        clean_q = re.sub(r"\s+", " ", (query or "").strip())
        return f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(clean_q)}"

    def build_web_search_url(self, query: str) -> str:
        clean_q = re.sub(r"\s+", " ", (query or "").strip())
        return f"https://www.google.com/search?q={urllib.parse.quote_plus(clean_q)}"


APP_CAPABILITY_REGISTRY = AppCapabilityRegistry()


# ── Separated Context Models ──────────────────────────────────────────────────

@dataclass
class AppInteractionRecord:
    app_id: str
    display_name: str
    action: str  # "requested" | "launched" | "activated" | "media_play" | "closed"
    source: str
    timestamp_ms: int = field(default_factory=_now_ms)
    task_id: str | None = None
    verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "display_name": self.display_name,
            "action": self.action,
            "source": self.source,
            "timestamp_ms": self.timestamp_ms,
            "task_id": self.task_id,
            "verified": self.verified,
        }


@dataclass
class ApplicationContext:
    """Explicit, expiring application context separated from task & entity contexts."""

    DEFAULT_TTL_MS: int = 10 * 60 * 1000  # 10 minutes conversational continuity

    last_requested_app: str | None = None
    last_launched_app: str | None = None
    foreground_app: str | None = None
    task_bound_app: str | None = None
    active_document: str | None = None
    active_document_updated_at_ms: int = 0
    active_media_session: dict[str, Any] | None = None
    interaction_target: str | None = None
    preferred_app_by_domain: dict[str, str] = field(default_factory=dict)
    running_apps: list[str] = field(default_factory=list)
    installed_apps: list[str] = field(default_factory=list)
    registered_protocols: list[str] = field(default_factory=list)
    recent_interactions: list[AppInteractionRecord] = field(default_factory=list)
    confidence: float = 0.0
    created_at_ms: int = 0
    updated_at_ms: int = 0
    expires_at_ms: int = 0
    superseded_reason: str | None = None

    def is_expired(self, now_ms: int | None = None) -> bool:
        if not self.last_launched_app and not self.last_requested_app and not self.task_bound_app:
            return True
        now = now_ms if now_ms is not None else _now_ms()
        return self.expires_at_ms > 0 and now > self.expires_at_ms

    def record_requested(self, app_name: str, *, task_id: str | None = None, now_ms: int | None = None) -> str:
        now = now_ms if now_ms is not None else _now_ms()
        canonical = APP_CAPABILITY_REGISTRY.display_name(app_name)
        app_id = APP_CAPABILITY_REGISTRY.normalize_app_id(app_name) or canonical.lower()
        self.last_requested_app = canonical
        self.task_bound_app = canonical
        self.confidence = max(self.confidence, 0.80)
        if not self.created_at_ms:
            self.created_at_ms = now
        self.updated_at_ms = now
        self.expires_at_ms = now + self.DEFAULT_TTL_MS
        self.superseded_reason = None
        self._push_interaction(
            AppInteractionRecord(
                app_id=app_id,
                display_name=canonical,
                action="requested",
                source="utterance",
                timestamp_ms=now,
                task_id=task_id,
                verified=False,
            )
        )
        return canonical

    def record_launched(
        self,
        app_name: str,
        *,
        task_id: str | None = None,
        verified: bool = True,
        source: str = "desktop_launch",
        now_ms: int | None = None,
    ) -> str:
        now = now_ms if now_ms is not None else _now_ms()
        canonical = APP_CAPABILITY_REGISTRY.display_name(app_name)
        app_id = APP_CAPABILITY_REGISTRY.normalize_app_id(app_name) or canonical.lower()
        if verified:
            self.last_requested_app = canonical
            self.last_launched_app = canonical
            self.task_bound_app = canonical
            self.interaction_target = canonical
            self.confidence = 0.96
            if canonical not in self.running_apps:
                self.running_apps.append(canonical)
        self.created_at_ms = self.created_at_ms or now
        self.updated_at_ms = now
        self.expires_at_ms = now + self.DEFAULT_TTL_MS
        self.superseded_reason = None
        self._push_interaction(
            AppInteractionRecord(
                app_id=app_id,
                display_name=canonical,
                action="launched",
                source=source,
                timestamp_ms=now,
                task_id=task_id,
                verified=verified,
            )
        )
        return canonical

    def update_desktop_telemetry(
        self,
        *,
        foreground_app: str | None = None,
        running_apps: list[str] | None = None,
        installed_apps: list[str] | None = None,
        registered_protocols: list[str] | None = None,
    ) -> None:
        if foreground_app is not None and foreground_app.strip():
            self.foreground_app = APP_CAPABILITY_REGISTRY.display_name(foreground_app)
        if running_apps is not None:
            self.running_apps = [APP_CAPABILITY_REGISTRY.display_name(a) for a in running_apps if a and a.strip()][:30]
        if installed_apps is not None and installed_apps:
            self.installed_apps = [a.strip() for a in installed_apps if a and a.strip()][:120]
        if registered_protocols is not None:
            self.registered_protocols = [p.strip().lower() for p in registered_protocols if p and p.strip()]

    def set_user_preference(self, domain: str, app_name: str) -> None:
        self.preferred_app_by_domain[domain.strip().lower()] = APP_CAPABILITY_REGISTRY.display_name(app_name)

    def invalidate(self, reason: str) -> None:
        self.last_requested_app = None
        self.last_launched_app = None
        self.task_bound_app = None
        self.confidence = 0.0
        self.expires_at_ms = 0
        self.superseded_reason = reason
        self.updated_at_ms = _now_ms()

    def _push_interaction(self, rec: AppInteractionRecord) -> None:
        self.recent_interactions.append(rec)
        if len(self.recent_interactions) > 12:
            self.recent_interactions = self.recent_interactions[-12:]

    def is_app_running(self, app_name: str) -> bool:
        target_id = APP_CAPABILITY_REGISTRY.normalize_app_id(app_name) or app_name.lower()
        for r in self.running_apps:
            rid = APP_CAPABILITY_REGISTRY.normalize_app_id(r) or r.lower()
            if rid == target_id:
                return True
        if self.foreground_app:
            fid = APP_CAPABILITY_REGISTRY.normalize_app_id(self.foreground_app) or self.foreground_app.lower()
            if fid == target_id:
                return True
        return False

    def has_protocol(self, protocol: str) -> bool | None:
        if not self.registered_protocols:
            return None
        clean = protocol.lower().rstrip(":") + ":"
        return clean in {p.lower().rstrip(":") + ":" for p in self.registered_protocols}

    def to_dict(self) -> dict[str, Any]:
        return {
            "last_requested_app": self.last_requested_app,
            "last_launched_app": self.last_launched_app,
            "foreground_app": self.foreground_app,
            "task_bound_app": self.task_bound_app,
            "active_document": self.active_document,
            "active_media_session": dict(self.active_media_session) if isinstance(self.active_media_session, dict) else None,
            "interaction_target": self.interaction_target,
            "preferred_app_by_domain": dict(self.preferred_app_by_domain),
            "running_apps": list(self.running_apps[:12]),
            "registered_protocols": list(self.registered_protocols[:10]),
            "confidence": round(self.confidence, 2),
            "expired": self.is_expired(),
            "created_at_ms": self.created_at_ms,
            "updated_at_ms": self.updated_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "superseded_reason": self.superseded_reason,
            "recent_interactions": [r.to_dict() for r in self.recent_interactions[-6:]],
        }


@dataclass
class EntityContext:
    """Tracks conversational media/search entities for pronoun & follow-up resolution."""

    DEFAULT_TTL_MS: int = 10 * 60 * 1000

    last_artist: str | None = None
    last_track: str | None = None
    last_album: str | None = None
    last_playlist: str | None = None
    last_media_query: str | None = None
    last_media_target_app: str | None = None
    last_search_query: str | None = None
    previous_media_query: str | None = None
    updated_at_ms: int = 0
    expires_at_ms: int = 0

    def is_expired(self, now_ms: int | None = None) -> bool:
        now = now_ms if now_ms is not None else _now_ms()
        return self.expires_at_ms > 0 and now > self.expires_at_ms

    def record_media(
        self,
        *,
        query: str | None = None,
        artist: str | None = None,
        track: str | None = None,
        album: str | None = None,
        playlist: str | None = None,
        target_app: str | None = None,
        now_ms: int | None = None,
    ) -> None:
        now = now_ms if now_ms is not None else _now_ms()
        if query and query.strip():
            clean_q = query.strip()
            if self.last_media_query and self.last_media_query.lower() != clean_q.lower():
                self.previous_media_query = self.last_media_query
            self.last_media_query = clean_q
        if artist and artist.strip():
            self.last_artist = artist.strip()
        if track and track.strip():
            self.last_track = track.strip()
        if album and album.strip():
            self.last_album = album.strip()
        if playlist and playlist.strip():
            self.last_playlist = playlist.strip()
        if target_app and target_app.strip():
            self.last_media_target_app = APP_CAPABILITY_REGISTRY.display_name(target_app)
        self.updated_at_ms = now
        self.expires_at_ms = now + self.DEFAULT_TTL_MS

    def active_subject(self) -> str | None:
        if self.is_expired():
            return None
        return self.last_artist or self.last_track or self.last_media_query or self.last_playlist

    def to_dict(self) -> dict[str, Any]:
        return {
            "last_artist": self.last_artist,
            "last_track": self.last_track,
            "last_album": self.last_album,
            "last_playlist": self.last_playlist,
            "last_media_query": self.last_media_query,
            "last_media_target_app": self.last_media_target_app,
            "previous_media_query": self.previous_media_query,
            "last_search_query": self.last_search_query,
            "expired": self.is_expired(),
            "updated_at_ms": self.updated_at_ms,
        }


@dataclass
class WorkflowContext:
    """Persistent multi-turn workflow state across Word, Chrome/Browser, and chained tasks.

    Completing an individual task never wipes this context so follow-ups like
    'Open the first result', 'Summarize this page', 'Save the summary to a document',
    or 'What was the Laravel documentation about?' work seamlessly across turns and
    stay isolated from concurrent Spotify/media context.
    """

    active_document_app: str | None = None
    active_document_name: str | None = None
    active_document_path: str | None = None
    active_document_saved: bool = False
    pending_document_content: bool = False
    pending_document_topic: str = ""
    browser_search_query: str | None = None
    browser_search_results: list[dict[str, str]] = field(default_factory=list)
    browser_active_url: str | None = None
    browser_active_title: str | None = None
    browser_history: list[dict[str, str]] = field(default_factory=list)
    browser_last_opened_index: int = -1
    last_page_summary: str | None = None
    last_page_source_url: str | None = None
    last_task_output: str | None = None
    updated_at_ms: int = field(default_factory=_now_ms)

    def record_browser_search(self, query: str, results: list[dict[str, str]], *, search_url: str = "") -> None:
        self.browser_search_query = query.strip()
        self.browser_search_results = list(results[:8])
        self.browser_last_opened_index = -1
        if search_url.strip():
            self.record_browser_page(search_url.strip(), f"Search: {query.strip()}")
        self.updated_at_ms = _now_ms()

    def record_browser_page(self, url: str, title: str = "", *, result_index: int | None = None) -> None:
        clean_url = url.strip()
        if not clean_url:
            return
        if self.browser_active_url and self.browser_active_url != clean_url:
            self.browser_history.append({
                "url": self.browser_active_url,
                "title": self.browser_active_title or self.browser_active_url,
            })
            if len(self.browser_history) > 16:
                self.browser_history = self.browser_history[-16:]
        self.browser_active_url = clean_url
        if title.strip():
            self.browser_active_title = title.strip()
        if result_index is not None:
            self.browser_last_opened_index = result_index
        self.updated_at_ms = _now_ms()

    def pop_browser_history(self) -> dict[str, str] | None:
        if not self.browser_history:
            return None
        prev = self.browser_history.pop()
        self.browser_active_url = prev.get("url") or None
        self.browser_active_title = prev.get("title") or None
        self.updated_at_ms = _now_ms()
        return prev

    def record_page_summary(self, summary: str, url: str = "") -> None:
        self.last_page_summary = summary.strip()
        if url.strip():
            self.last_page_source_url = url.strip()
        self.last_task_output = summary.strip()
        self.updated_at_ms = _now_ms()

    def record_document(
        self,
        *,
        app: str = "Microsoft Word",
        name: str | None = None,
        path: str | None = None,
        saved: bool | None = None,
    ) -> None:
        self.active_document_app = app
        if name:
            self.active_document_name = name
        if path:
            self.active_document_path = path
        if saved is not None:
            self.active_document_saved = saved
        self.updated_at_ms = _now_ms()

    def to_dict(self) -> dict[str, Any]:
        return {
            "active_document_app": self.active_document_app,
            "active_document_name": self.active_document_name,
            "active_document_path": self.active_document_path,
            "active_document_saved": self.active_document_saved,
            "pending_document_content": self.pending_document_content,
            "pending_document_topic": self.pending_document_topic,
            "browser_search_query": self.browser_search_query,
            "browser_result_count": len(self.browser_search_results),
            "browser_active_url": self.browser_active_url,
            "browser_active_title": self.browser_active_title,
            "browser_history_depth": len(self.browser_history),
            "has_page_summary": bool(self.last_page_summary),
            "updated_at_ms": self.updated_at_ms,
        }


# ── Contextual Target Resolution & Follow-up Intent Parser ────────────────────

@dataclass
class TargetResolution:
    target_app: str | None
    app_id: str | None
    context_source: ContextSource
    confidence: float
    capability_profile: AppCapabilityProfile | None = None
    explicit_override: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_app": self.target_app,
            "app_id": self.app_id,
            "context_source": self.context_source,
            "confidence": round(self.confidence, 2),
            "explicit_override": self.explicit_override,
            "adapter": self.capability_profile.execution_adapter if self.capability_profile else None,
            "reason": self.reason,
        }


@dataclass
class ContextualIntentResult:
    matched: bool
    intent: IntentCategory
    entity: str = ""
    artist: str = ""
    track: str = ""
    album_request: bool = False
    playlist_request: bool = False
    similar_request: bool = False
    media_action: str = ""  # "next" | "previous" | "pause" | "resume" | "play_pause"
    volume_action: dict[str, Any] = field(default_factory=dict)
    explicit_app: str | None = None
    ensure_launch_app: str | None = None
    document_text: str = ""
    document_file_name: str = ""
    result_index: int = 0
    browser_tab_action: str = ""  # "new_tab" | "close_tab" | "next_tab" | "prev_tab" | "refresh"
    calc_expression: str = ""
    calc_result: str = ""
    note_content: str = ""
    note_query: str = ""
    reminder_title: str = ""
    reminder_time_hint: str = ""
    mood_modifier: str = ""
    retry_another: bool = False
    ambiguous_reference: bool = False
    needs_content_clarification: bool = False
    target: TargetResolution | None = None
    resolved_references: dict[str, str] = field(default_factory=dict)
    needs_clarification: bool = False
    clarification_prompt: str = ""
    clarification_options: list[str] = field(default_factory=list)
    is_target_switch: bool = False
    raw_text: str = ""


_EXPLICIT_APP_CLAUSE_RE = re.compile(
    r"\b(?:on|in|using|via|with|through|to|di|pakai)\s+(spotify|youtube\s+music|youtube|yt|google\s+chrome|chrome|edge|firefox|discord|vs\s*code|visual\s+studio\s+code|vlc|steam|notion|microsoft\s+word|ms\s+word|word)\b",
    re.IGNORECASE,
)
_COMPOUND_SPOTIFY_PLAY_RE = re.compile(
    r"^\s*(?:(?:please|tolong|now|can\s+you|could\s+you)\s+)*(?:open|launch|start|buka|bukain|bukakan)\s+(spotify|youtube\s+music|youtube)\s+(?:and|dan|lalu|terus|,?\s*then)\s+(?:play|put\s+on|listen\s+to|putar|putarin|mainkan|setel(?:\s+lagu)?)\s+(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)
_COMPOUND_WORD_WRITE_RE = re.compile(
    r"^\s*(?:(?:please|now|can\s+you|could\s+you)\s+)*(?:open|launch|start)\s+(?:microsoft\s+|ms\s+)?word\s+(?:and|,?\s*then)\s+(?:write(?:\s+down)?(?:\s+that)?|type|insert|create)\s+(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)
_COMPOUND_YOUTUBE_SEARCH_PLAY_RE = re.compile(
    r"^\s*(?:(?:please|tolong|now|actually|can\s+you|could\s+you)[,.\s]+)*"
    r"(?:(?:open|launch|start|buka|bukain)\s+(?:(google\s+)?chrome|(?:microsoft\s+)?edge|(?:mozilla\s+)?firefox|browser)(?:[.,;]\s*|\s+)(?:and|dan|lalu|terus|then|kemudian)\s+)?"
    r"(?:(?:search(?:\s+for)?|cari|look\s+up)\s+(.+?)\s+(?:on|in|di|pakai)\s+(youtube\s+music|youtube|yt)(?:\s+(?:on|in|di)\s+(?:(?:google\s+)?chrome|(?:microsoft\s+)?edge|(?:mozilla\s+)?firefox|browser))?(?:[.,;]\s*|\s+)(?:and|dan|lalu|terus|then|kemudian)\s+(?:play(?:\s+it|\s+that|\s+the\s+(?:first|1st|top)\s+(?:one|video|result|song|track|lagu))?|putar(?:\s+yang\s+pertama)?|mainkan(?:\s+yang\s+pertama)?)"
    r"|(?:search\s+and\s+play|play|put\s+on|putar|putarin|mainkan|setel(?:\s+lagu)?)\s+(.+?)\s+(?:on|in|di|pakai)\s+(youtube\s+music|youtube|yt)(?:\s+(?:on|in|di)\s+(?:(?:google\s+)?chrome|(?:microsoft\s+)?edge|(?:mozilla\s+)?firefox|browser))?)\s*[.!?]*$",
    re.IGNORECASE,
)
_COMPOUND_BROWSER_SEARCH_RE = re.compile(
    r"^\s*(?:(?:please|tolong|now|actually|can\s+you|could\s+you)[,.\s]+)*(?:open|launch|start|buka|bukain)\s+(?:(google\s+)?chrome|(?:microsoft\s+)?edge|(?:mozilla\s+)?firefox|browser)\s+(?:and|dan|lalu|terus|,?\s*then)\s+(?:search(?:\s+(?:the\s+web|online|google))?(?:\s+for)?|look\s+up|google|find|cari(?:\s+lagu)?)\s+(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)
_ON_YOUTUBE_TAIL_RE = re.compile(
    r"\s+(?:on|in|di|pakai)\s+(youtube\s+music|youtube|yt)(?:\s+(?:on|in|di)\s+(?:(?:google\s+)?chrome|(?:microsoft\s+)?edge|(?:mozilla\s+)?firefox|browser))?\s*$",
    re.IGNORECASE,
)
_YT_PLAY_FOLLOWUP_RE = re.compile(
    r"^\s*(?:(?:please|tolong|now|ok(?:ay)?|yeah|yes)[,.\s]+)*(?:play|open|putar|putarin|mainkan)\s+(?:it|that|this|the\s+video|the\s+song|the\s+(first|1st|top|second|2nd|third|3rd|fourth|4th)(?:\s+(?:one|video|result|song|link))?|yang\s+(pertama|kedua|ketiga))\s*[.!?]*$",
    re.IGNORECASE,
)
_SAVE_SUMMARY_DOC_RE = re.compile(
    r"^\s*(?:(?:please|now|can\s+you|could\s+you)\s+)*(?:(?:save|put|write|copy)\s+(?:the|that|this)\s+summary\s+(?:to|in|into)\s+(?:a\s+)?(?:word\s+)?document|create\s+a\s+(?:word\s+)?document\s+with\s+(?:the|that|this)\s+summary)\s*[.!?]*$",
    re.IGNORECASE,
)
_DOC_WRITE_RE = re.compile(
    r"^\s*(?:(?:please|now|can\s+you|could\s+you)\s+)*(?:write(?:\s+down)?(?:\s+that)?|type|insert)\s+(.+?)(?:\s+(?:in|into|on)\s+(?:microsoft\s+|ms\s+)?(?:word|the\s+document|it))?\s*[.!?]*$",
    re.IGNORECASE,
)
_DOC_SAVE_RE = re.compile(
    r"^\s*(?:(?:please|now|can\s+you|could\s+you)\s+)*save\s+(?:the\s+document|this\s+document|it|word|the\s+file)(?:\s+as\s+(.+?))?\s*[.!?]*$",
    re.IGNORECASE,
)
_BROWSER_OPEN_RESULT_RE = re.compile(
    r"^\s*(?:(?:please|now|actually|can\s+you|could\s+you)[,.\s]+)*open\s+(?:the\s+)?(first|1st|second|2nd|third|3rd|fourth|4th|top)\s+(?:search\s+)?(?:result|link|one)\s*[.!?]*$",
    re.IGNORECASE,
)
_BROWSER_GO_BACK_RE = re.compile(
    r"^\s*(?:(?:actually|wait|okay|ok|please|now|can\s+you|could\s+you)[,.\s]+)*(?:go\s+back(?:\s+(?:a\s+page|to\s+the\s+(?:previous\s+page|search\s+results?|results?)))?|previous\s+page|back\s+to\s+(?:the\s+)?(?:search\s+)?results?)\s*[.!?]*$",
    re.IGNORECASE,
)
_BROWSER_TAB_CONTROL_RE = re.compile(
    r"^\s*(?:(?:please|now|can\s+you|could\s+you)[,.\s]+)*(?:(open\s+(?:a\s+)?new\s+tab|new\s+tab)|(close\s+(?:this\s+|the\s+|current\s+)?tab)|(next\s+tab|switch\s+to\s+(?:the\s+)?next\s+tab)|(previous\s+tab|last\s+tab|switch\s+to\s+(?:the\s+)?previous\s+tab)|(refresh(?:\s+(?:the\s+|this\s+)?page)?|reload(?:\s+(?:the\s+|this\s+)?page)?))\s*[.!?]*$",
    re.IGNORECASE,
)
_MUSIC_MOOD_REFINEMENT_RE = re.compile(
    r"^\s*(?:(?:actually|maybe|play|put\s+on|try|give\s+me|let'?s\s+do)[,.\s]+)*(?:something\s+(?:a\s+bit\s+|a\s+little\s+)?(?:more\s+)?(upbeat|energetic|hype|chill|calm|calmer|relaxing|mellow|slower|faster|louder|softer|acoustic|happy|sad|heavier|rock|lo-?fi|instrumental))\s*[.!?]*$",
    re.IGNORECASE,
)
_TRY_ANOTHER_RE = re.compile(
    r"^\s*(?:(?:actually|hmm|nah|no|please)[,.\s]+)*(?:try\s+another(?:\s+(?:one|song|track|result))?|another\s+(?:one|song|track)|different\s+(?:one|song|track)|play\s+(?:another|a\s+different)\s+(?:one|song|track))\s*[.!?]*$",
    re.IGNORECASE,
)
_REPEAT_LAST_ACTION_RE = re.compile(
    r"^\s*(?:(?:please|can\s+you|could\s+you)\s+)?(?:do\s+(?:it|that)\s+again|repeat\s+(?:that|it)|one\s+more\s+time)\s*[.!?]*$",
    re.IGNORECASE,
)
_NOTE_CAPTURE_RE = re.compile(
    r"^\s*(?:(?:please|can\s+you|could\s+you)\s+)?(?:(?:make|take|save|create|add|jot\s+down)\s+(?:a\s+)?note(?:\s+(?:that|about))?\s*[:,-]?\s*(.+)|remember\s+that\s+(.+)|remember\s+(this|that)(?:\s+for\s+later)?)\s*[.!?]*$",
    re.IGNORECASE,
)
_NOTE_SEARCH_RE = re.compile(
    r"^\s*(?:(?:please|can\s+you|could\s+you)\s+)?(?:(?:find|search|look\s+up|pull\s+up|open|show(?:\s+me)?)\s+(?:my\s+|the\s+)?notes?\s+(?:about|on|for)\s+(.+)|where\s+is\s+(?:my|the)\s+note\s+(?:about|on)\s+(.+)|what\s+did\s+(?:i|we)\s+(?:save|note|write(?:\s+down)?)\s+(?:about|on|for)\s+(.+))\s*[.!?]*$",
    re.IGNORECASE,
)
_REMINDER_CREATE_RE = re.compile(
    r"^\s*(?:(?:please|can\s+you|could\s+you)\s+)?remind\s+me\s+(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)
_MEMORY_RECALL_RE = re.compile(
    r"^\s*(?:what\s+(?:was|is)\s+(?:that|the)\s+(?:app|application|program|song|track|page|website|thing|topic)\s+we\s+(?:discussed|talked\s+about|opened|used)|what\s+were\s+we\s+(?:talking\s+about|discussing|working\s+on)|which\s+(?:app|application)\s+were\s+we\s+(?:using|talking\s+about))\s*[?!.]*$",
    re.IGNORECASE,
)
_BROWSER_SUMMARIZE_RE = re.compile(
    r"^\s*(?:(?:please|now|can\s+you|could\s+you)\s+)*(?:summarize\s+(?:this|that|the)\s+(?:page|article|site|tab|documentation|docs)|what\s+(?:was|is)\s+(?:this\s+page|the\s+.+?\s+documentation|that\s+page)\s+about)\s*[.!?]*$",
    re.IGNORECASE,
)
_SWITCH_TARGET_RE = re.compile(
    r"^\s*(?:wait|actually|no|instead|sorry|hold\s+on)[,.\s]+.*?\b(?:use|switch\s+to|play\s+(?:it|that|this)?\s*on|open\s+it\s+in|try)\s+(spotify|youtube\s+music|youtube|yt|chrome|edge|firefox|vlc)\b",
    re.IGNORECASE,
)
_SEARCH_WEB_RE = re.compile(
    r"^\s*(?:(?:can|could)\s+you\s+|please\s+)?(?:search(?:\s+(?:the\s+web|online|google))?(?:\s+for)?|look\s+up|google|find)\s+(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)
_MEDIA_STATUS_RE = re.compile(
    r"^\s*(?:what(?:'s|\s+is)\s+(?:currently\s+)?playing(?:\s+(?:on|in)\s+spotify)?|which\s+(?:song|track)\s+is\s+(?:playing|this)|now\s+playing)\s*[?!.]*$",
    re.IGNORECASE,
)
_PLAY_MEDIA_RE = re.compile(
    r"^\s*(?:(?:yeah|yes|sure|ok(?:ay)?|now|actually|please|tolong|can\s+you|could\s+you)[,.\s]+)*"
    r"(?:play|put\s+on|listen\s+to|queue|putar|putarin|mainkan|setel(?:\s+lagu)?)\s+(.+?)\s*[.!?]*$",
    re.IGNORECASE,
)
_MEDIA_CONTROL_RE = re.compile(
    r"^\s*(?:(?:please|tolong|can\s+you|could\s+you|ok(?:ay)?)[,.\s]+)*"
    r"(?:(skip(?:\s+(?:this|that|it|song|track))?|next(?:\s+(?:song|track|one))?|ganti\s+lagu|lagu\s+berikutnya)|"
    r"(previous(?:\s+(?:song|track|one))?|go\s+back(?:\s+a\s+(?:song|track))?|play\s+the\s+previous\s+one|lagu\s+sebelumnya)|"
    r"(pause(?:\s+(?:it|this|that|the\s+music|spotify|playback|lagu(?:nya)?|musik(?:nya)?))?|jeda(?:\s+(?:lagu(?:nya)?|musik(?:nya)?))?)|"
    r"(resume(?:\s+(?:it|this|that|the\s+music|spotify|playback|lagu(?:nya)?|musik(?:nya)?))?|unpause(?:\s+(?:it|the\s+music))?|lanjut(?:kan)?(?:\s+(?:lagu(?:nya)?|musik(?:nya)?))?))\s*[.!?]*$",
    re.IGNORECASE,
)
_VOLUME_NATURAL_RE = re.compile(
    r"\b(?:(lower|turn\s+down|decrease|quieter|softer)\s+(?:the\s+)?(?:volume|sound|audio)?|"
    r"(raise|turn\s+up|increase|louder|bump\s+up)\s+(?:the\s+)?(?:volume|sound|audio)?|"
    r"set\s+(?:the\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?|"
    r"(mute|unmute)(?:\s+(?:the\s+)?(?:volume|sound|audio|it))?)\b",
    re.IGNORECASE,
)
_OPEN_NOW_RE = re.compile(
    r"^\s*(?:(?:actually|wait|no|instead|now|ok(?:ay)?|alright|next|please|tolong|can\s+you|could\s+you)[,.\s]+)*"
    r"(?:open|launch|start|switch\s+to|focus|buka|bukain|bukakan|pindah\s+ke)\s+(?:up\s+)?([a-zA-Z0-9 ._-]{2,40}?)(?:\s+(?:instead|please|now|for\s+me|dong|ya))*\s*[.!?]*$",
    re.IGNORECASE,
)
_PRONOUN_LATEST_ALBUM_RE = re.compile(
    r"\b(?:their|his|her|its|the)\s+(?:latest|newest|new|last)\s+album\b",
    re.IGNORECASE,
)
_PRONOUN_SIMILAR_RE = re.compile(
    r"\b(?:something\s+similar|similar\s+(?:songs?|tracks?|music|artists?)|more\s+like\s+(?:this|that))\b",
    re.IGNORECASE,
)
_PRONOUN_DIRECT_RE = re.compile(
    r"^(?:it|that|this|the\s+song|that\s+song|this\s+song|the\s+track|that\s+track)$",
    re.IGNORECASE,
)
_LYRICS_OR_INFO_RE = re.compile(r"\b(?:lyrics|meaning|biography|wiki|news|chords|tabs|review|release\s+date)\b", re.IGNORECASE)

# ── Safe Deterministic Quick Calculations & Unit Conversions (< 1ms, zero eval) ──

_SAFE_BIN_OPS = {
    ast.Add: _op.add,
    ast.Sub: _op.sub,
    ast.Mult: _op.mul,
    ast.Div: _op.truediv,
    ast.Mod: _op.mod,
    ast.Pow: _op.pow,
}

_UNIT_FACTORS: dict[str, tuple[str, float, str]] = {
    # Length -> meters
    "mm": ("length", 0.001, "mm"),
    "millimeter": ("length", 0.001, "mm"),
    "millimeters": ("length", 0.001, "mm"),
    "cm": ("length", 0.01, "cm"),
    "centimeter": ("length", 0.01, "cm"),
    "centimeters": ("length", 0.01, "cm"),
    "m": ("length", 1.0, "m"),
    "meter": ("length", 1.0, "m"),
    "meters": ("length", 1.0, "m"),
    "km": ("length", 1000.0, "km"),
    "kilometer": ("length", 1000.0, "km"),
    "kilometers": ("length", 1000.0, "km"),
    "in": ("length", 0.0254, "in"),
    "inch": ("length", 0.0254, "in"),
    "inches": ("length", 0.0254, "in"),
    "ft": ("length", 0.3048, "ft"),
    "foot": ("length", 0.3048, "ft"),
    "feet": ("length", 0.3048, "ft"),
    "yd": ("length", 0.9144, "yd"),
    "yard": ("length", 0.9144, "yd"),
    "yards": ("length", 0.9144, "yd"),
    "mi": ("length", 1609.344, "miles"),
    "mile": ("length", 1609.344, "miles"),
    "miles": ("length", 1609.344, "miles"),
    # Mass -> grams
    "mg": ("mass", 0.001, "mg"),
    "g": ("mass", 1.0, "g"),
    "gram": ("mass", 1.0, "g"),
    "grams": ("mass", 1.0, "g"),
    "kg": ("mass", 1000.0, "kg"),
    "kilogram": ("mass", 1000.0, "kg"),
    "kilograms": ("mass", 1000.0, "kg"),
    "oz": ("mass", 28.349523125, "oz"),
    "ounce": ("mass", 28.349523125, "oz"),
    "ounces": ("mass", 28.349523125, "oz"),
    "lb": ("mass", 453.59237, "lbs"),
    "lbs": ("mass", 453.59237, "lbs"),
    "pound": ("mass", 453.59237, "lbs"),
    "pounds": ("mass", 453.59237, "lbs"),
    # Data -> bytes (binary-friendly everyday decimal/1024 standard: 1024)
    "kb": ("data", 1024.0, "KB"),
    "mb": ("data", 1024.0**2, "MB"),
    "gb": ("data", 1024.0**3, "GB"),
    "tb": ("data", 1024.0**4, "TB"),
    # Time -> seconds
    "sec": ("time", 1.0, "seconds"),
    "second": ("time", 1.0, "seconds"),
    "seconds": ("time", 1.0, "seconds"),
    "min": ("time", 60.0, "minutes"),
    "minute": ("time", 60.0, "minutes"),
    "minutes": ("time", 60.0, "minutes"),
    "hr": ("time", 3600.0, "hours"),
    "hour": ("time", 3600.0, "hours"),
    "hours": ("time", 3600.0, "hours"),
    "day": ("time", 86400.0, "days"),
    "days": ("time", 86400.0, "days"),
}

_TEMP_ALIASES = {
    "c": "C",
    "celsius": "C",
    "°c": "C",
    "f": "F",
    "fahrenheit": "F",
    "°f": "F",
    "k": "K",
    "kelvin": "K",
}


def _fmt_number(val: float) -> str:
    if abs(val - round(val)) < 1e-9:
        return f"{int(round(val)):,}"
    rounded = round(val, 2)
    if abs(rounded - round(rounded)) < 1e-9:
        return f"{int(round(rounded)):,}"
    return f"{rounded:,.2f}".rstrip("0").rstrip(".")


def _safe_eval_ast(node: ast.AST, depth: int = 0) -> float:
    if depth > 12:
        raise ValueError("expression_too_deep")
    if isinstance(node, ast.Expression):
        return _safe_eval_ast(node.body, depth + 1)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _safe_eval_ast(node.operand, depth + 1)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
        left = _safe_eval_ast(node.left, depth + 1)
        right = _safe_eval_ast(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and (abs(right) > 12 or abs(left) > 1e6):
            raise ValueError("exponent_too_large")
        if isinstance(node.op, (ast.Div, ast.Mod)) and right == 0:
            raise ValueError("division_by_zero")
        return float(_SAFE_BIN_OPS[type(node.op)](left, right))
    raise ValueError("unsupported_ast")


def evaluate_quick_calculation(text: str) -> tuple[str, str] | None:
    """Evaluate everyday arithmetic, percentages, and standard unit conversions in < 1 ms."""
    clean = " ".join((text or "").strip().split())
    if not clean or len(clean) > 140:
        return None

    # 1. Percentage: "What is 15% of 240?" / "20 percent of 850"
    m_pct = re.match(
        r"^(?:(?:what(?:'s|\s+is)|how\s+much\s+is|calculate|compute)\s+)?(-?\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*[?!.]*$",
        clean,
        re.IGNORECASE,
    )
    if m_pct:
        pct = float(m_pct.group(1))
        base = float(m_pct.group(2).replace(",", ""))
        res = (pct / 100.0) * base
        expr = f"{_fmt_number(pct)}% of {_fmt_number(base)}"
        return expr, f"{expr} is {_fmt_number(res)}."

    # 2. Unit conversion: "Convert 5 miles to km" / "100 F to C" / "How many MB in 2.5 GB?"
    m_conv = re.match(
        r"^(?:(?:please\s+)?(?:convert|what(?:'s|\s+is)|how\s+many\s+([a-zA-Z°]+)\s+(?:are\s+)?in)\s+)?(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*(°?[a-zA-Z]+)(?:\s+(?:to|in|into)\s+(°?[a-zA-Z]+))?\s*[?!.]*$",
        clean,
        re.IGNORECASE,
    )
    if m_conv:
        val = float(m_conv.group(2).replace(",", ""))
        src_raw = m_conv.group(3).lower()
        dst_raw = (m_conv.group(4) or m_conv.group(1) or "").lower()
        if dst_raw:
            if src_raw in _TEMP_ALIASES and dst_raw in _TEMP_ALIASES:
                s_u, d_u = _TEMP_ALIASES[src_raw], _TEMP_ALIASES[dst_raw]
                c_val = val if s_u == "C" else ((val - 32.0) * 5.0 / 9.0 if s_u == "F" else val - 273.15)
                out = c_val if d_u == "C" else (c_val * 9.0 / 5.0 + 32.0 if d_u == "F" else c_val + 273.15)
                expr = f"{_fmt_number(val)}°{s_u} to °{d_u}"
                return expr, f"{_fmt_number(val)}°{s_u} is {_fmt_number(out)}°{d_u}."
            if src_raw in _UNIT_FACTORS and dst_raw in _UNIT_FACTORS:
                s_dim, s_fac, s_lbl = _UNIT_FACTORS[src_raw]
                d_dim, d_fac, d_lbl = _UNIT_FACTORS[dst_raw]
                if s_dim == d_dim:
                    out = (val * s_fac) / d_fac
                    expr = f"{_fmt_number(val)} {s_lbl} to {d_lbl}"
                    return expr, f"{_fmt_number(val)} {s_lbl} is {_fmt_number(out)} {d_lbl}."

    # 3. Direct arithmetic: "What is 18 * 24?" / "Calculate (120 + 45) / 3" / "250 divided by 5"
    m_math = re.match(
        r"^(?:(?:what(?:'s|\s+is)|how\s+much\s+is|calculate|compute|solve)\s+)?([0-9.,\s+\-*/()xX×÷^]+|(?:\d+(?:\.\d+)?\s+(?:plus|minus|times|multiplied\s+by|divided\s+by)\s+\d+(?:\.\d+)?(?:\s+(?:plus|minus|times|divided\s+by)\s+\d+(?:\.\d+)?)*))\s*[?!.]*$",
        clean,
        re.IGNORECASE,
    )
    if m_math:
        raw_expr = m_math.group(1).strip()
        if re.search(r"[+\-*/xX×÷^]|\b(?:plus|minus|times|multiplied\s+by|divided\s+by)\b", raw_expr, re.I):
            norm = raw_expr.replace(",", "")
            norm = re.sub(r"\bmultiplied\s+by\b|\btimes\b|[xX×]", "*", norm, flags=re.I)
            norm = re.sub(r"\bdivided\s+by\b|÷", "/", norm, flags=re.I)
            norm = re.sub(r"\bplus\b", "+", norm, flags=re.I)
            norm = re.sub(r"\bminus\b", "-", norm, flags=re.I)
            norm = norm.replace("^", "**")
            if re.fullmatch(r"[0-9.\s+\-*/()]+", norm):
                try:
                    tree = ast.parse(norm, mode="eval")
                    val = _safe_eval_ast(tree)
                    return raw_expr, f"{raw_expr} is {_fmt_number(val)}."
                except Exception:
                    return None
    return None


class ContextualTargetResolver:
    """
    Applies the strict 6-level target resolution precedence and resolves follow-up pronouns
    against `ApplicationContext`, `EntityContext`, and active task context.
    """

    @classmethod
    def resolve_target(
        cls,
        *,
        intent: IntentCategory,
        explicit_app: str | None,
        app_context: ApplicationContext,
        active_task_app: str | None = None,
        now_ms: int | None = None,
    ) -> TargetResolution:
        # Precedence 1: Explicit application mentioned in the current utterance
        if explicit_app:
            prof = APP_CAPABILITY_REGISTRY.get(explicit_app)
            name = prof.display_name if prof else explicit_app.strip()
            app_id = prof.app_id if prof else name.lower()
            return TargetResolution(
                target_app=name,
                app_id=app_id,
                context_source="explicit_utterance",
                confidence=0.99,
                capability_profile=prof,
                explicit_override=True,
                reason=f"Explicitly requested {name}",
            )

        # Search intent defaults to web search unless user explicitly asked for an app (e.g. "Search ... on Spotify")
        if intent == "search":
            return TargetResolution(
                target_app="Web Search",
                app_id="web_search",
                context_source="integration_fallback",
                confidence=0.92,
                capability_profile=None,
                reason="Web search request without explicit media app override",
            )

        # Precedence 2: Explicit application referenced by the active task
        if active_task_app:
            prof = APP_CAPABILITY_REGISTRY.get(active_task_app)
            if prof and prof.supports(intent):
                return TargetResolution(
                    target_app=prof.display_name,
                    app_id=prof.app_id,
                    context_source="active_task",
                    confidence=0.95,
                    capability_profile=prof,
                    reason=f"Active task target ({prof.display_name})",
                )

        # Precedence 3: Strongly established application context from active conversation (non-expired)
        if not app_context.is_expired(now_ms):
            for candidate, src in (
                (app_context.last_launched_app, "previous_app_launch"),
                (app_context.task_bound_app, "conversation_context"),
                (app_context.last_requested_app, "conversation_context"),
            ):
                if not candidate:
                    continue
                prof = APP_CAPABILITY_REGISTRY.get(candidate)
                if prof and prof.supports(intent):
                    return TargetResolution(
                        target_app=prof.display_name,
                        app_id=prof.app_id,
                        context_source=src,  # type: ignore[arg-type]
                        confidence=max(0.88, app_context.confidence),
                        capability_profile=prof,
                        reason=f"Previous {prof.display_name} context",
                    )

        # Precedence 4: Currently active / foreground application when semantically relevant
        if app_context.foreground_app:
            prof = APP_CAPABILITY_REGISTRY.get(app_context.foreground_app)
            if prof and prof.supports(intent):
                return TargetResolution(
                    target_app=prof.display_name,
                    app_id=prof.app_id,
                    context_source="foreground_app",
                    confidence=0.84,
                    capability_profile=prof,
                    reason=f"Active foreground app ({prof.display_name})",
                )

        # Precedence 5: User-confirmed application preference
        domain_key = "media" if intent in {"media_play", "playlist_select", "artist_album_lookup"} else intent
        pref = app_context.preferred_app_by_domain.get(domain_key)
        if pref:
            prof = APP_CAPABILITY_REGISTRY.get(pref)
            if prof and prof.supports(intent):
                return TargetResolution(
                    target_app=prof.display_name,
                    app_id=prof.app_id,
                    context_source="user_preference",
                    confidence=0.82,
                    capability_profile=prof,
                    reason=f"User preference ({prof.display_name})",
                )

        # Precedence 6: Default music playback to native Spotify desktop — NEVER silently substitute YouTube/browser!
        if intent in {"media_play", "playlist_select", "artist_album_lookup"}:
            prof = APP_CAPABILITY_REGISTRY.get("spotify")
            return TargetResolution(
                target_app="Spotify",
                app_id="spotify",
                context_source="integration_fallback",
                confidence=0.78,
                capability_profile=prof,
                reason="Default native Spotify desktop target (zero silent browser fallback)",
            )

        return TargetResolution(
            target_app=None,
            app_id=None,
            context_source="none",
            confidence=0.5,
            reason="No specialized application target required",
        )

    @classmethod
    def interpret(
        cls,
        clean_text: str,
        *,
        app_context: ApplicationContext,
        entity_context: EntityContext,
        workflow_context: WorkflowContext | None = None,
        active_task_app: str | None = None,
        now_ms: int | None = None,
    ) -> ContextualIntentResult:
        txt = (clean_text or "").strip()
        if not txt:
            return ContextualIntentResult(matched=False, intent="general_question", raw_text=txt)

        # 0A. Compound "Open Spotify and play Alkaleri" / "Open Spotify and play Red by Taylor Swift"
        m_cplay = _COMPOUND_SPOTIFY_PLAY_RE.match(txt)
        if m_cplay:
            app_raw = m_cplay.group(1).strip()
            media_raw = m_cplay.group(2).strip(" .,!?")
            resolved_track = ""
            resolved_artist = media_raw
            resolved_entity = media_raw
            m_some_from = re.match(
                r"^(?:something|anything|some\s+(?:music|songs?|tracks?)|a\s+(?:song|track))\s+(?:from|by|of)\s+(.+)$",
                media_raw,
                re.I,
            )
            if m_some_from:
                resolved_artist = m_some_from.group(1).strip(" .,!?")
                resolved_entity = resolved_artist
            else:
                m_by = re.match(r"^(?:the\s+song\s+)?(.+?)\s+by\s+(.+)$", media_raw, re.I)
                if m_by:
                    resolved_track = m_by.group(1).strip(" .,!?")
                    resolved_artist = m_by.group(2).strip(" .,!?")
                    resolved_entity = f"{resolved_track} {resolved_artist}"
            target = cls.resolve_target(
                intent="media_play",
                explicit_app=app_raw,
                app_context=app_context,
                active_task_app=active_task_app,
                now_ms=now_ms,
            )
            return ContextualIntentResult(
                matched=True,
                intent="media_play",
                entity=resolved_entity,
                artist=resolved_artist,
                track=resolved_track,
                explicit_app=target.target_app or app_raw,
                ensure_launch_app=target.target_app or app_raw,
                target=target,
                raw_text=txt,
            )

        # 0B. Compound "Open Microsoft Word and write A B C D E F G" or "Open Word and write the report"
        m_cword = _COMPOUND_WORD_WRITE_RE.match(txt)
        if m_cword:
            body = m_cword.group(1).strip(" .,!?")
            q_match = re.search(r"""["“']([^"”']{1,600})["”']""", body)
            literal_text = q_match.group(1).strip() if q_match else body
            vague_doc = literal_text.lower() in {
                "the report", "a report", "report", "a document", "the document", "a note", "my notes", "a letter",
            }
            prof = APP_CAPABILITY_REGISTRY.get("word")
            target = TargetResolution(
                target_app="Microsoft Word",
                app_id="word",
                context_source="explicit_utterance",
                confidence=0.98,
                capability_profile=prof,
                explicit_override=True,
                reason="Explicit Microsoft Word workflow",
            )
            return ContextualIntentResult(
                matched=True,
                intent="document_write",
                entity=literal_text,
                document_text="" if vague_doc else literal_text,
                ensure_launch_app="Microsoft Word",
                explicit_app="Microsoft Word",
                needs_content_clarification=vague_doc,
                clarification_prompt=f"Word is open. What should {literal_text} contain?" if vague_doc else "",
                target=target,
                raw_text=txt,
            )

        # 0B-1. Compound YouTube search+play ("Open Chrome and search Alkatiri on YouTube and play it", "Play Alkatiri on YouTube")
        m_ytplay = _COMPOUND_YOUTUBE_SEARCH_PLAY_RE.match(txt)
        if m_ytplay:
            yt_q = (m_ytplay.group(2) or m_ytplay.group(4) or "").strip(" .,!?")
            yt_svc_raw = (m_ytplay.group(3) or m_ytplay.group(5) or "YouTube").lower()
            yt_name = "YouTube Music" if "music" in yt_svc_raw else "YouTube"
            head = txt.lower().split(" and ")[0].split(" dan ")[0]
            browser_name = (
                "Microsoft Edge" if "edge" in head else "Mozilla Firefox" if "firefox" in head else "Google Chrome"
            )
            if yt_q:
                target = cls.resolve_target(
                    intent="media_play",
                    explicit_app=yt_name,
                    app_context=app_context,
                    active_task_app=active_task_app,
                    now_ms=now_ms,
                )
                return ContextualIntentResult(
                    matched=True,
                    intent="media_play",
                    entity=yt_q,
                    explicit_app=yt_name,
                    ensure_launch_app=browser_name if re.match(r"^\s*(?:open|launch|start|buka|bukain)\b", head) else None,
                    target=target,
                    raw_text=txt,
                )

        # 0B-2. Compound "Open Chrome and search for React documentation" / "Open Chrome and search Alkatiri on YouTube"
        m_cbrowser = _COMPOUND_BROWSER_SEARCH_RE.match(txt)
        if m_cbrowser:
            raw_browser_q = m_cbrowser.group(2).strip(" .,!?")
            low_txt = txt.lower()
            head = low_txt.split(" and ")[0].split(" dan ")[0]
            browser_name = (
                "Microsoft Edge"
                if "edge" in head
                else "Mozilla Firefox"
                if "firefox" in head
                else "Google Chrome"
            )
            m_yt_tail = _ON_YOUTUBE_TAIL_RE.search(raw_browser_q)
            if m_yt_tail:
                yt_svc = "YouTube Music" if "music" in m_yt_tail.group(1).lower() else "YouTube"
                clean_yt_q = _ON_YOUTUBE_TAIL_RE.sub("", raw_browser_q).strip(" .,!?")
                target = cls.resolve_target(
                    intent="search",
                    explicit_app=yt_svc,
                    app_context=app_context,
                    active_task_app=active_task_app,
                    now_ms=now_ms,
                )
                return ContextualIntentResult(
                    matched=True,
                    intent="search",
                    entity=clean_yt_q or raw_browser_q,
                    explicit_app=yt_svc,
                    ensure_launch_app=browser_name,
                    target=target,
                    raw_text=txt,
                )
            target = cls.resolve_target(
                intent="search",
                explicit_app=browser_name,
                app_context=app_context,
                active_task_app=active_task_app,
                now_ms=now_ms,
            )
            return ContextualIntentResult(
                matched=True,
                intent="search",
                entity=raw_browser_q,
                explicit_app=browser_name,
                ensure_launch_app=browser_name,
                target=target,
                raw_text=txt,
            )

        # 0C. "Save the summary to a document" / "Create a document with that summary"
        if _SAVE_SUMMARY_DOC_RE.match(txt):
            summary_txt = (workflow_context.last_page_summary if workflow_context else None) or (
                workflow_context.last_task_output if workflow_context else None
            ) or ""
            prof = APP_CAPABILITY_REGISTRY.get("word")
            target = TargetResolution(
                target_app="Microsoft Word",
                app_id="word",
                context_source="conversation_context",
                confidence=0.95,
                capability_profile=prof,
                reason="Save workflow summary to Microsoft Word",
            )
            return ContextualIntentResult(
                matched=True,
                intent="document_write_from_summary",
                entity=summary_txt[:80],
                document_text=summary_txt,
                ensure_launch_app="Microsoft Word",
                target=target,
                resolved_references={"summary_source": workflow_context.last_page_source_url or "previous_summary"} if workflow_context else {},
                needs_clarification=not bool(summary_txt),
                clarification_prompt="I don't have a page summary yet. Which page or text would you like me to put in Word?" if not summary_txt else "",
                raw_text=txt,
            )

        # 0D. Browser / YouTube follow-ups: "Open the first result", "Play it", "Play the first one", "Putar yang pertama"
        m_res = _BROWSER_OPEN_RESULT_RE.match(txt)
        m_yt_fu = _YT_PLAY_FOLLOWUP_RE.match(txt) if (
            not m_res
            and workflow_context
            and workflow_context.browser_search_results
            and any("youtube.com/watch?v=" in str(r.get("url") or "") for r in workflow_context.browser_search_results)
        ) else None
        if m_res or m_yt_fu:
            ord_tok = (
                m_res.group(1).lower()
                if m_res
                else (m_yt_fu.group(1) or m_yt_fu.group(2) or "first").lower()
            )
            idx_map = {
                "first": 0, "1st": 0, "top": 0, "pertama": 0,
                "second": 1, "2nd": 1, "kedua": 1,
                "third": 2, "3rd": 2, "ketiga": 2,
                "fourth": 3, "4th": 3,
            }
            res_idx = idx_map.get(ord_tok, 0)
            prof = APP_CAPABILITY_REGISTRY.get("chrome")
            target = TargetResolution(
                target_app="Google Chrome",
                app_id="chrome",
                context_source="conversation_context",
                confidence=0.95,
                capability_profile=prof,
                reason="Browser/YouTube search workflow continuation",
            )
            return ContextualIntentResult(
                matched=True,
                intent="browser_open_result",
                result_index=res_idx,
                target=target,
                resolved_references={"search_query": (workflow_context.browser_search_query or "") if workflow_context else ""},
                raw_text=txt,
            )

        # 0D-2. Browser go back ("Actually, go back", "Go back", "Back to the search results")
        # Route to browser when Chrome/browser is active or browser_history is non-empty (and Spotify isn't foreground/active)
        if _BROWSER_GO_BACK_RE.match(txt):
            ctx_app_low = (
                active_task_app
                or (None if app_context.is_expired(now_ms) else (app_context.last_launched_app or app_context.task_bound_app))
                or app_context.foreground_app
                or ""
            ).lower()
            explicit_browser_phrase = bool(re.search(r"\b(?:page|results?|search)\b", txt, re.I))
            has_browser_ctx = (
                explicit_browser_phrase
                or any(b in ctx_app_low for b in ("chrome", "edge", "firefox", "browser"))
                or bool(
                    workflow_context
                    and (workflow_context.browser_history or workflow_context.browser_active_url or workflow_context.browser_search_results)
                    and "spotify" not in ctx_app_low
                )
            )
            if has_browser_ctx:
                prof = APP_CAPABILITY_REGISTRY.get("chrome")
                prev_entry = workflow_context.browser_history[-1] if (workflow_context and workflow_context.browser_history) else None
                target = TargetResolution(
                    target_app="Google Chrome",
                    app_id="chrome",
                    context_source="conversation_context",
                    confidence=0.95,
                    capability_profile=prof,
                    reason="Browser back navigation in active browsing context",
                )
                return ContextualIntentResult(
                    matched=True,
                    intent="browser_go_back",
                    entity=(prev_entry.get("title") if prev_entry else "previous page") or "previous page",
                    target=target,
                    resolved_references={
                        "previous_url": (prev_entry.get("url") if prev_entry else "") or "",
                        "previous_title": (prev_entry.get("title") if prev_entry else "") or "",
                    },
                    raw_text=txt,
                )

        # 0D-3. Browser tab controls ("Open a new tab", "Close this tab", "Refresh the page")
        m_tab = _BROWSER_TAB_CONTROL_RE.match(txt)
        if m_tab:
            tab_act = (
                "new_tab"
                if m_tab.group(1)
                else "close_tab"
                if m_tab.group(2)
                else "next_tab"
                if m_tab.group(3)
                else "prev_tab"
                if m_tab.group(4)
                else "refresh"
            )
            ctx_browser_raw = (
                active_task_app
                or (None if app_context.is_expired(now_ms) else (app_context.last_launched_app or app_context.task_bound_app))
                or app_context.foreground_app
                or ""
            ).lower()
            if "edge" in ctx_browser_raw:
                browser_name, browser_id = "Microsoft Edge", "edge"
            elif "firefox" in ctx_browser_raw:
                browser_name, browser_id = "Mozilla Firefox", "firefox"
            else:
                browser_name, browser_id = "Google Chrome", "chrome"
            prof = APP_CAPABILITY_REGISTRY.get(browser_id) or APP_CAPABILITY_REGISTRY.get("chrome")
            target = TargetResolution(
                target_app=browser_name,
                app_id=browser_id,
                context_source="conversation_context",
                confidence=0.93,
                capability_profile=prof,
                reason=f"Browser tab action ({tab_act}) in {browser_name}",
            )
            return ContextualIntentResult(
                matched=True,
                intent="browser_tab_control",
                browser_tab_action=tab_act,
                target=target,
                raw_text=txt,
            )

        if _BROWSER_SUMMARIZE_RE.match(txt):
            prof = APP_CAPABILITY_REGISTRY.get("chrome")
            target = TargetResolution(
                target_app="Google Chrome",
                app_id="chrome",
                context_source="conversation_context",
                confidence=0.93,
                capability_profile=prof,
                reason="Active browser page inspection",
            )
            return ContextualIntentResult(
                matched=True,
                intent="browser_summarize",
                entity=(workflow_context.browser_active_url or workflow_context.browser_search_query or "") if workflow_context else "",
                target=target,
                resolved_references={"active_url": (workflow_context.browser_active_url or "") if workflow_context else ""},
                raw_text=txt,
            )

        # 0E. Document save ("Save the document" / "Save it as React Notes")
        m_save = _DOC_SAVE_RE.match(txt)
        if m_save and (
            re.search(r"\b(?:document|word|file)\b", txt, re.I)
            or (workflow_context and workflow_context.active_document_app)
            or (app_context.last_launched_app and "word" in app_context.last_launched_app.lower())
            or (app_context.foreground_app and "word" in app_context.foreground_app.lower())
        ):
            fname = (m_save.group(1) or "").strip(" \"'.,!?")
            prof = APP_CAPABILITY_REGISTRY.get("word")
            target = TargetResolution(
                target_app="Microsoft Word",
                app_id="word",
                context_source="previous_app_launch" if app_context.last_launched_app else "conversation_context",
                confidence=0.95,
                capability_profile=prof,
                reason="Active Microsoft Word document context",
            )
            return ContextualIntentResult(
                matched=True,
                intent="document_save",
                document_file_name=fname,
                target=target,
                raw_text=txt,
            )

        # 0F. Document write ("Write A B C D E F G" after "Open Microsoft Word", or 'Write "Selamat pagi" in Word')
        m_write = _DOC_WRITE_RE.match(txt)
        if m_write:
            has_word_explicit = bool(re.search(r"\b(?:microsoft\s+word|ms\s+word|word|the\s+document)\b", txt, re.I))
            word_ctx_active = bool(
                (workflow_context and workflow_context.active_document_app)
                or (app_context.last_launched_app and "word" in app_context.last_launched_app.lower())
                or (app_context.foreground_app and "word" in app_context.foreground_app.lower())
                or (active_task_app and "word" in active_task_app.lower())
            )
            if has_word_explicit or word_ctx_active:
                q_match = re.search(r"""["“']([^"”']{1,600})["”']""", txt)
                body = q_match.group(1).strip() if q_match else m_write.group(1).strip(" .,!?")
                prof = APP_CAPABILITY_REGISTRY.get("word")
                target = TargetResolution(
                    target_app="Microsoft Word",
                    app_id="word",
                    context_source="explicit_utterance" if has_word_explicit else "previous_app_launch",
                    confidence=0.96,
                    capability_profile=prof,
                    explicit_override=has_word_explicit,
                    reason="Microsoft Word document writing",
                )
                return ContextualIntentResult(
                    matched=True,
                    intent="document_write",
                    entity=body[:80],
                    document_text=body,
                    explicit_app="Microsoft Word" if has_word_explicit else None,
                    target=target,
                    raw_text=txt,
                )

        # 0G. Everyday Productivity: Notes, Reminders, Memory Recall, Repeat & Quick Calculations
        # Checked BEFORE _SEARCH_WEB_RE so "Find the note about the project" NEVER hijacks into Google/Spotify!
        m_note_search = _NOTE_SEARCH_RE.match(txt)
        if m_note_search:
            nq = (m_note_search.group(1) or m_note_search.group(2) or m_note_search.group(3) or "").strip(" \"'.,!?")
            nq = re.sub(r"^(?:the|my)\s+", "", nq, flags=re.I).strip()
            return ContextualIntentResult(
                matched=True,
                intent="note_search",
                entity=nq,
                note_query=nq,
                raw_text=txt,
            )

        m_note_cap = _NOTE_CAPTURE_RE.match(txt)
        if m_note_cap:
            explicit_body = (m_note_cap.group(1) or m_note_cap.group(2) or "").strip(" \"'.,!?")
            pronoun_ref = (m_note_cap.group(3) or "").strip().lower()
            return ContextualIntentResult(
                matched=True,
                intent="note_capture",
                entity=explicit_body or pronoun_ref,
                note_content=explicit_body,
                ambiguous_reference=bool(pronoun_ref and not explicit_body),
                raw_text=txt,
            )

        m_rem = _REMINDER_CREATE_RE.match(txt)
        if m_rem:
            rem_raw = m_rem.group(1).strip(" .,!?")
            is_ambig_ref = bool(re.match(r"^about\s+(?:this|that)\b", rem_raw, re.I))
            m_time = re.search(
                r"\b((?:tomorrow|today|tonight|next\s+(?:week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|this\s+(?:evening|afternoon|weekend)|in\s+\d+\s+(?:minutes?|hours?|days?)|at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)(?:\s+at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)?)\b",
                rem_raw,
                re.I,
            )
            time_hint = m_time.group(1).strip() if m_time else ""
            title_clean = re.sub(r"^(?:to|about)\s+", "", rem_raw, flags=re.I)
            if time_hint:
                title_clean = re.sub(re.escape(time_hint), "", title_clean, flags=re.I).strip(" ,.-")
                title_clean = re.sub(r"^(?:to|about)\s+", "", title_clean, flags=re.I).strip(" ,.-")
            return ContextualIntentResult(
                matched=True,
                intent="reminder_create",
                entity=title_clean or rem_raw,
                reminder_title=title_clean,
                reminder_time_hint=time_hint,
                ambiguous_reference=is_ambig_ref,
                raw_text=txt,
            )

        if _MEMORY_RECALL_RE.match(txt):
            return ContextualIntentResult(
                matched=True,
                intent="memory_recall",
                entity=txt,
                raw_text=txt,
            )

        if _REPEAT_LAST_ACTION_RE.match(txt):
            return ContextualIntentResult(
                matched=True,
                intent="repeat_last_action",
                entity="repeat",
                raw_text=txt,
            )

        calc_res = evaluate_quick_calculation(txt)
        if calc_res is not None:
            expr, answer = calc_res
            return ContextualIntentResult(
                matched=True,
                intent="quick_calculation",
                entity=expr,
                calc_expression=expr,
                calc_result=answer,
                raw_text=txt,
            )

        # 0H. Music mood refinement ("Something more upbeat", "Something chill") & "Try another"
        m_mood = _MUSIC_MOOD_REFINEMENT_RE.match(txt)
        if m_mood:
            mood = m_mood.group(1).strip().lower()
            subj = entity_context.last_artist or entity_context.active_subject()
            if subj or (not app_context.is_expired(now_ms) and "spotify" in (app_context.last_launched_app or app_context.task_bound_app or "").lower()):
                query_text = f"{subj} {mood}" if subj else mood
                target = cls.resolve_target(
                    intent="media_play",
                    explicit_app=None,
                    app_context=app_context,
                    active_task_app=active_task_app,
                    now_ms=now_ms,
                )
                return ContextualIntentResult(
                    matched=True,
                    intent="media_play",
                    entity=query_text,
                    artist=subj or "",
                    mood_modifier=mood,
                    target=target,
                    resolved_references={"mood_refinement": mood, **({"artist": subj} if subj else {})},
                    raw_text=txt,
                )

        if _TRY_ANOTHER_RE.match(txt):
            ctx_app_low = (
                active_task_app
                or (None if app_context.is_expired(now_ms) else (app_context.last_launched_app or app_context.task_bound_app))
                or ""
            ).lower()
            if "chrome" in ctx_app_low or (
                workflow_context
                and workflow_context.browser_search_results
                and "spotify" not in ctx_app_low
            ):
                next_idx = (workflow_context.browser_last_opened_index + 1) if workflow_context else 1
                if workflow_context and workflow_context.browser_search_results:
                    next_idx = min(max(0, next_idx), len(workflow_context.browser_search_results) - 1)
                prof = APP_CAPABILITY_REGISTRY.get("chrome")
                return ContextualIntentResult(
                    matched=True,
                    intent="browser_open_result",
                    result_index=next_idx,
                    retry_another=True,
                    target=TargetResolution(
                        target_app="Google Chrome",
                        app_id="chrome",
                        context_source="conversation_context",
                        confidence=0.92,
                        capability_profile=prof,
                        reason="Open next search result",
                    ),
                    resolved_references={"try_another": f"result_{next_idx + 1}"},
                    raw_text=txt,
                )
            if entity_context.active_subject() or "spotify" in ctx_app_low:
                target = cls.resolve_target(
                    intent="media_control",
                    explicit_app=None,
                    app_context=app_context,
                    active_task_app=active_task_app,
                    now_ms=now_ms,
                )
                return ContextualIntentResult(
                    matched=True,
                    intent="media_control",
                    entity=entity_context.active_subject() or "",
                    media_action="next",
                    retry_another=True,
                    target=target,
                    resolved_references={"try_another": entity_context.active_subject() or "next_track"},
                    raw_text=txt,
                )

        # 1. Explicit target-switch correction ("Wait, use YouTube instead", "Actually, play it on YouTube")
        m_sw = _SWITCH_TARGET_RE.match(txt)
        if m_sw:
            explicit_app = m_sw.group(1).strip()
            subject = entity_context.active_subject()
            target = cls.resolve_target(
                intent="media_play",
                explicit_app=explicit_app,
                app_context=app_context,
                active_task_app=active_task_app,
                now_ms=now_ms,
            )
            refs: dict[str, str] = {"target_switch": target.target_app or explicit_app}
            if subject:
                refs["entity"] = subject
            return ContextualIntentResult(
                matched=True,
                intent="media_play",
                entity=subject or "",
                artist=entity_context.last_artist or "",
                track=entity_context.last_track or "",
                explicit_app=explicit_app,
                target=target,
                resolved_references=refs,
                is_target_switch=True,
                needs_clarification=not bool(subject),
                clarification_prompt=(
                    f"What would you like me to play on {target.target_app}?"
                    if not subject
                    else ""
                ),
                raw_text=txt,
            )

        # 1b. Live GSMTC playback inquiry ("What's playing?")
        if _MEDIA_STATUS_RE.match(txt):
            target = cls.resolve_target(
                intent="media_control",
                explicit_app="Spotify" if re.search(r"\bspotify\b", txt, re.I) else None,
                app_context=app_context,
                active_task_app=active_task_app,
                now_ms=now_ms,
            )
            return ContextualIntentResult(
                matched=True,
                intent="media_status",
                target=target,
                raw_text=txt,
            )

        # 2. Search / Find intent ("Find Taylor Swift in Spotify", "Search Google for Taylor Swift", "Find Taylor Swift")
        m_search = _SEARCH_WEB_RE.match(txt)
        if m_search:
            raw_q = m_search.group(1).strip()
            is_google_explicit = bool(re.match(r"^\s*(?:(?:can|could)\s+you\s+|please\s+)?(?:search\s+(?:the\s+web|online|google)|google)\b", txt, re.I))
            is_find_verb = bool(re.match(r"^\s*(?:(?:can|could)\s+you\s+|please\s+)?find\b", txt, re.I))
            exp_m = _EXPLICIT_APP_CLAUSE_RE.search(raw_q)
            explicit_app = exp_m.group(1).strip() if exp_m else ("Google Chrome" if is_google_explicit else None)
            clean_q = _EXPLICIT_APP_CLAUSE_RE.sub("", raw_q).strip(" .,!?")
            # Avoid hijacking generic pronoun/superlative follow-ups ("Find the best one", "find one for me")
            if re.match(
                r"^(?:one|it|that|this|something|a\s+file|my\s+file|(?:the\s+)?(?:best|first|second|third|other|last|right|cheapest|fastest)\s+one|the\s+best)$",
                clean_q,
                re.I,
            ):
                pass
            else:
                if (
                    not explicit_app
                    and is_find_verb
                    and not is_google_explicit
                    and not re.search(r"\b(?:docs|documentation|tutorial|wiki|news|meaning|lyrics|how\s+to|error|bug)\b", clean_q, re.I)
                ):
                    ctx_app = (
                        active_task_app
                        or (None if app_context.is_expired(now_ms) else (app_context.last_launched_app or app_context.task_bound_app))
                    )
                    if ctx_app and "spotify" in ctx_app.lower():
                        explicit_app = "Spotify"
                target = cls.resolve_target(
                    intent="search",
                    explicit_app=explicit_app,
                    app_context=app_context,
                    active_task_app=active_task_app,
                    now_ms=now_ms,
                )
                return ContextualIntentResult(
                    matched=True,
                    intent="search",
                    entity=clean_q,
                    explicit_app=explicit_app,
                    target=target,
                    raw_text=txt,
                )

        # 3. Media transport control ("Skip this", "Pause", "Resume", "Play the previous one")
        m_mc = _MEDIA_CONTROL_RE.match(txt)
        if m_mc:
            action = (
                "next"
                if m_mc.group(1)
                else "previous"
                if m_mc.group(2)
                else "pause"
                if m_mc.group(3)
                else "resume"
            )
            exp_m = _EXPLICIT_APP_CLAUSE_RE.search(txt)
            explicit_app = exp_m.group(1).strip() if exp_m else None
            target = cls.resolve_target(
                intent="media_control",
                explicit_app=explicit_app,
                app_context=app_context,
                active_task_app=active_task_app,
                now_ms=now_ms,
            )
            refs = {}
            if entity_context.active_subject():
                refs["active_media"] = entity_context.active_subject() or ""
            return ContextualIntentResult(
                matched=True,
                intent="media_control",
                entity=entity_context.active_subject() or "",
                media_action=action,
                explicit_app=explicit_app,
                target=target,
                resolved_references=refs,
                raw_text=txt,
            )

        # 4. Natural volume control ("Lower the volume", "Turn down the volume", "Set volume to 40%")
        m_vol = _VOLUME_NATURAL_RE.search(txt)
        if m_vol and len(txt.split()) <= 8 and not re.search(r"\b(?:play|open|search|check)\b", txt, re.I):
            vol_spec: dict[str, Any] = {}
            if m_vol.group(1):
                vol_spec = {"direction": "down", "delta": -10}
            elif m_vol.group(2):
                vol_spec = {"direction": "up", "delta": 10}
            elif m_vol.group(3):
                vol_spec = {"level": max(0, min(100, int(m_vol.group(3))))}
            elif m_vol.group(4):
                vol_spec = {"mute": m_vol.group(4).lower()}
            return ContextualIntentResult(
                matched=True,
                intent="volume_control",
                volume_action=vol_spec,
                raw_text=txt,
            )

        # 5. Play media / Playlist / Artist album / Pronoun follow-up ("Play Alkaleri", "Play their latest album", "Play it on YouTube")
        m_play = _PLAY_MEDIA_RE.match(txt)
        if m_play:
            tail = m_play.group(1).strip()
            exp_m = _EXPLICIT_APP_CLAUSE_RE.search(tail)
            explicit_app = exp_m.group(1).strip() if exp_m else None
            core = _EXPLICIT_APP_CLAUSE_RE.sub("", tail).strip(" .,!?")
            is_switch = bool(explicit_app and re.match(r"^\s*(?:actually|wait|no|instead)\b", txt, re.I))

            # Guard: don't hijack lyrics searches phrased casually
            if _LYRICS_OR_INFO_RE.search(core) and not explicit_app:
                return ContextualIntentResult(matched=False, intent="general_question", raw_text=txt)

            refs: dict[str, str] = {}
            album_req = False
            playlist_req = bool(re.search(r"\bplaylist\b", core, re.I))
            similar_req = False
            resolved_entity = core
            resolved_artist = ""
            resolved_track = ""

            if _PRONOUN_LATEST_ALBUM_RE.search(core):
                album_req = True
                subj = entity_context.last_artist or entity_context.active_subject()
                if not subj:
                    return ContextualIntentResult(
                        matched=True,
                        intent="artist_album_lookup",
                        album_request=True,
                        needs_clarification=True,
                        clarification_prompt="Which artist's latest album would you like me to play?",
                        raw_text=txt,
                    )
                resolved_artist = subj
                resolved_entity = f"{subj} latest album"
                refs["pronoun:their"] = subj
            elif _PRONOUN_SIMILAR_RE.search(core):
                similar_req = True
                subj = entity_context.active_subject()
                if not subj:
                    return ContextualIntentResult(
                        matched=True,
                        intent="media_play",
                        similar_request=True,
                        needs_clarification=True,
                        clarification_prompt="What artist or song should I base that on?",
                        raw_text=txt,
                    )
                resolved_artist = subj
                resolved_entity = f"{subj} radio"
                refs["pronoun:similar"] = subj
            elif _PRONOUN_DIRECT_RE.match(core):
                subj = entity_context.active_subject()
                if not subj:
                    return ContextualIntentResult(
                        matched=True,
                        intent="media_play",
                        needs_clarification=True,
                        clarification_prompt="What would you like me to play?",
                        raw_text=txt,
                    )
                resolved_entity = subj
                resolved_artist = entity_context.last_artist or subj
                resolved_track = entity_context.last_track or ""
                refs[f"pronoun:{core.lower()}"] = subj
            elif re.match(r"^(?:the\s+)?previous\s+(?:one|song|track)$", core, re.I):
                prev = entity_context.previous_media_query or entity_context.active_subject()
                if prev:
                    resolved_entity = prev
                    refs["pronoun:previous"] = prev
                else:
                    return ContextualIntentResult(
                        matched=True,
                        intent="media_control",
                        media_action="previous",
                        target=cls.resolve_target(
                            intent="media_control",
                            explicit_app=explicit_app,
                            app_context=app_context,
                            active_task_app=active_task_app,
                            now_ms=now_ms,
                        ),
                        raw_text=txt,
                    )
            else:
                # Extract "something from/by <artist>" ("Play something from The 1975") before generic "track by artist"
                m_some_from = re.match(
                    r"^(?:something|anything|some\s+(?:music|songs?|tracks?)|a\s+(?:song|track))\s+(?:from|by|of)\s+(.+)$",
                    core,
                    re.I,
                )
                if m_some_from:
                    resolved_artist = m_some_from.group(1).strip(" .,!?")
                    resolved_entity = resolved_artist
                else:
                    # Extract "track by artist" if present
                    m_by = re.match(r"^(?:the\s+song\s+)?(.+?)\s+by\s+(.+)$", core, re.I)
                    if m_by:
                        resolved_track = m_by.group(1).strip(" .,!?")
                        resolved_artist = m_by.group(2).strip(" .,!?")
                        resolved_entity = f"{resolved_track} {resolved_artist}"
                    else:
                        # Clean trailing filler like "song" or "music"
                        cleaned_ent = re.sub(r"^(?:some|a|the)\s+(?:playlist\s+(?:of|by)\s+)?", "", core, flags=re.I).strip()
                        resolved_entity = cleaned_ent or core
                        if not playlist_req:
                            resolved_artist = resolved_entity

            intent_cat: IntentCategory = (
                "artist_album_lookup"
                if album_req
                else "playlist_select"
                if playlist_req
                else "media_play"
            )
            target = cls.resolve_target(
                intent=intent_cat,
                explicit_app=explicit_app,
                app_context=app_context,
                active_task_app=active_task_app,
                now_ms=now_ms,
            )
            return ContextualIntentResult(
                matched=True,
                intent=intent_cat,
                entity=resolved_entity,
                artist=resolved_artist,
                track=resolved_track,
                album_request=album_req,
                playlist_request=playlist_req,
                similar_request=similar_req,
                explicit_app=explicit_app,
                target=target,
                resolved_references=refs,
                is_target_switch=is_switch,
                raw_text=txt,
            )

        # 6. Explicit app launch / switch ("Now open Discord", "Open Spotify")
        m_open = _OPEN_NOW_RE.match(txt)
        if m_open:
            raw_target = m_open.group(1).strip()
            # Guard against multi-clause compound phrases like "Spotify and play Alkaleri"
            if not re.search(r"\b(?:and\s+play|and\s+then|then\s+play|and\s+check)\b", raw_target, re.I):
                prof = APP_CAPABILITY_REGISTRY.get(raw_target)
                canonical = prof.display_name if prof else raw_target
                target = TargetResolution(
                    target_app=canonical,
                    app_id=prof.app_id if prof else canonical.lower(),
                    context_source="explicit_utterance",
                    confidence=0.98,
                    capability_profile=prof,
                    explicit_override=True,
                    reason=f"Explicit app launch ({canonical})",
                )
                return ContextualIntentResult(
                    matched=True,
                    intent="app_launch",
                    entity=canonical,
                    explicit_app=canonical,
                    target=target,
                    raw_text=txt,
                )

        return ContextualIntentResult(matched=False, intent="general_question", raw_text=txt)
