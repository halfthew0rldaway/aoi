"""Pydantic request/response schemas and artifact size-limit middleware for AOI Bridge."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from artifacts.models import ArtifactFormat, ArtifactSpec

class ProtocolRequest(BaseModel):
    mode: str
    hours: float | None = Field(default=None, gt=0, le=8760)

    @field_validator("hours")
    @classmethod
    def validate_hours_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("hours must be a finite number")
        return value


class NodeActionRequest(BaseModel):
    action: str
    target: str | None = None


class ForgetRequest(BaseModel):
    query: str = Field(min_length=1)


class LinkEdgeRequest(BaseModel):
    cause: str = Field(min_length=1)
    relation: str = Field(min_length=1)
    effect: str = Field(min_length=1)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class SimRequest(BaseModel):
    scenario: str = Field(min_length=1)


class CouncilRequest(BaseModel):
    topic: str = Field(min_length=1)
    include_campus: bool = False
    include_graph: bool = False
    include_health: bool = False


class PocketDockPushRequest(BaseModel):
    tasks: list[dict[str, Any]]


class IntelCrawlRequest(BaseModel):
    categories: list[str] | None = None
    force: bool = False
    sync: bool = False


class IntelNodeStatusRequest(BaseModel):
    status: str = Field(min_length=1)


class IntelNodePinRequest(BaseModel):
    pinned: bool


class IntelNodeProtectionRequest(BaseModel):
    protected: bool
    reason: str = Field(default="", max_length=160)


class IntelNodeLifecycleRequest(BaseModel):
    lifecycle_class: str = Field(min_length=1, max_length=40)


class IntelCategoryProtectionRequest(BaseModel):
    protected: bool


class IntelCategoryLifecycleRequest(BaseModel):
    lifecycle_class: str = Field(min_length=1, max_length=40)


class IntelRollbackRequest(BaseModel):
    batch_id: str | None = None


class IntelSchedulerRequest(BaseModel):
    enabled: bool


class IntelWatchlistCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=140)
    kind: str = Field(default="topic")
    pattern: str = Field(min_length=1, max_length=200)
    threshold: float | None = None


class IntelToggleRequest(BaseModel):
    enabled: bool


class IntelCustomTopicRequest(BaseModel):
    topic: str = Field(min_length=2, max_length=160)
    category: str | None = None


class IntelSystemdTimerRequest(BaseModel):
    enabled: bool


class IntelCurationRunRequest(BaseModel):
    mode: str = Field(default="on_demand", max_length=24)
    dry_run: bool = True
    use_stage_b: bool = True
    use_llm: bool = False
    force_reevaluate: bool = False
    limit: int | None = Field(default=None, ge=1, le=5000)


class IntelCurationDecisionRequest(BaseModel):
    decision: str = Field(min_length=1, max_length=32)
    override_action: str | None = Field(default=None, max_length=32)
    note: str = Field(default="", max_length=300)
    confirm_permanent_removal: bool = False


class IntelCurationBulkDecisionRequest(BaseModel):
    queue_ids: list[int] = Field(default_factory=list, max_length=200)
    approve_all_reviewed: bool = False
    decision: str = Field(default="approve", max_length=32)
    override_action: str | None = Field(default=None, max_length=32)
    note: str = Field(default="", max_length=300)
    confirm_permanent_removal: bool = False


class OpenClawToolInvokeRequest(BaseModel):
    tool: str = Field(min_length=1, max_length=120)
    args: dict[str, Any] = Field(default_factory=dict)
    session_key: str = Field(default="main", max_length=80)
    allow_mutating: bool = False


class OpenClawPluginAuthorizationRequest(BaseModel):
    authorized: bool


class OpenClawPluginEnabledRequest(BaseModel):
    enabled: bool


class CapabilityDisableRequest(BaseModel):
    capability_id: str = Field(min_length=1, max_length=140)
    disabled: bool


class CapabilityVerifyRequest(BaseModel):
    capability_id: str = Field(min_length=1, max_length=140)


class GoogleOAuthStartRequest(BaseModel):
    account_key: str = Field(min_length=1, max_length=60)
    include_write_scope: bool = False
    include_gmail_scope: bool = False
    include_calendar_scope: bool = False
    include_calendar_write_scope: bool = False
    include_classroom_scope: bool = False


class GoogleAccountSettingsRequest(BaseModel):
    label: str | None = Field(default=None, max_length=64)
    indexing_enabled: bool | None = None
    auto_sync_enabled: bool | None = None
    indexing_paused: bool | None = None


class GoogleCalendarSelectionRequest(BaseModel):
    calendar_ids: list[str] = Field(default_factory=list, max_length=100)


class GoogleCalendarEventWriteRequest(BaseModel):
    summary: str = Field(min_length=1, max_length=160)
    start_iso: str = Field(min_length=8, max_length=40)
    end_iso: str = Field(min_length=8, max_length=40)
    calendar_id: str = Field(default="primary", max_length=160)
    description: str = Field(default="", max_length=500)
    timezone: str = Field(default="Asia/Jakarta", max_length=80)
    all_day: bool = False


class GoogleCalendarEventPatchRequest(BaseModel):
    summary: str | None = Field(default=None, min_length=1, max_length=160)
    start_iso: str | None = Field(default=None, min_length=8, max_length=40)
    end_iso: str | None = Field(default=None, min_length=8, max_length=40)
    description: str | None = Field(default=None, max_length=500)
    timezone: str = Field(default="Asia/Jakarta", max_length=80)
    all_day: bool = False


class GoogleIndexSelectionRequest(BaseModel):
    account_key: str = Field(min_length=1, max_length=60)
    target_id: str = Field(min_length=1, max_length=160)
    target_kind: str = Field(default="folder", max_length=20)
    name: str = Field(min_length=1, max_length=180)
    include_subfolders: bool = True
    enabled: bool = True
    excluded: bool = False


class GoogleDriveFolderCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_id: str = Field(default="root", max_length=160)


class GoogleDriveRenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class GoogleDriveMoveRequest(BaseModel):
    target_folder_id: str = Field(min_length=1, max_length=160)


class GoogleDriveStarRequest(BaseModel):
    starred: bool = True


class GoogleDriveCopyRequest(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    parent_id: str | None = Field(default=None, max_length=160)


class GoogleDriveTrashRequest(BaseModel):
    trashed: bool = True


class GoogleDriveUploadFileRequest(BaseModel):
    file_name: str = Field(min_length=1, max_length=160)
    mime_type: str = Field(default="application/octet-stream", max_length=120)
    data_base64: str = Field(min_length=1, max_length=35_000_000)
    folder_id: str = Field(default="root", max_length=160)
    overwrite: bool = False


class GoogleDriveUploadArtifactRequest(BaseModel):
    artifact_id: str = Field(min_length=1, max_length=120)
    folder_id: str = Field(default="root", max_length=160)
    file_name: str | None = Field(default=None, max_length=160)
    overwrite: bool = False


class GoogleDocCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    content: str = Field(default="", max_length=100_000)
    folder_id: str = Field(default="root", max_length=160)
    overwrite: bool = False


class VoiceTtsRequest(BaseModel):
    text: str = Field(min_length=1, max_length=3000)
    lang: str = "en-GB"
    voice_id: str | None = None
    rate: float = Field(default=1.0, ge=0.75, le=1.5)
    response_id: str = Field(default="", max_length=128)
    conversation_id: str = Field(default="", max_length=128)
    turn_id: str = Field(default="", max_length=128)
    client_id: str = Field(default="", max_length=96)
    surface: str = Field(default="", max_length=48)
    intent_kind: str = Field(default="answer", max_length=32)
    priority: str = Field(default="interactive", max_length=24)
    user_text: str = Field(default="", max_length=400)
    user_requested_detail: bool = False


class VoiceCancelRequest(BaseModel):
    request_id: str = Field(default="", max_length=128)
    response_id: str = Field(default="", max_length=128)
    conversation_id: str = Field(default="", max_length=128)
    client_id: str = Field(default="", max_length=96)
    reason: str = Field(default="user_stopped", max_length=160)
    played_audio_duration_ms: int | None = Field(default=None, ge=0, le=3_600_000)


class VoiceWarmStaticCacheRequest(BaseModel):
    phrases: list[str] | None = Field(default=None, max_length=24)
    max_phrases: int = Field(default=12, ge=1, le=24)


class VoiceResourceSelectRequest(BaseModel):
    resource_id: str = Field(min_length=1, max_length=64)


class VoiceResourceValidateRequest(BaseModel):
    resource_id: str | None = Field(default=None, max_length=64)


class VoiceCacheClearRequest(BaseModel):
    namespace: str = Field(default="all", max_length=24)


class VoicePlaybackClaimRequest(BaseModel):
    response_id: str = Field(min_length=1, max_length=128)
    client_id: str = Field(min_length=1, max_length=96)
    surface: str = Field(default="web_app", max_length=48)
    multi_device: bool = False


class VoicePlaybackStateRequest(BaseModel):
    request_id: str = Field(default="", max_length=128)
    response_id: str = Field(default="", max_length=128)
    client_id: str = Field(min_length=1, max_length=96)
    state: str = Field(min_length=1, max_length=32)
    reason: str = Field(default="", max_length=160)
    played_audio_duration_ms: int | None = Field(default=None, ge=0, le=3_600_000)


class ChatAttachmentItem(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    mime_type: str = Field(default="text/plain", max_length=120)
    data_base64: str | None = Field(default=None, max_length=8_500_000)
    text_content: str | None = Field(default=None, max_length=120_000)


class ChatMessageItem(BaseModel):
    role: str
    content: str = Field(default="", max_length=64000)
    id: str | None = Field(default=None, max_length=120)
    created_at: str | None = Field(default=None, max_length=64)
    created_at_ms: int | None = Field(default=None, ge=0, le=9_999_999_999_999)
    updated_at: str | None = Field(default=None, max_length=64)
    updated_at_ms: int | None = Field(default=None, ge=0, le=9_999_999_999_999)
    recorded_at_ms: int | None = Field(default=None, ge=0, le=9_999_999_999_999)
    timezone: str | None = Field(default=None, max_length=64)
    sequence: int | None = Field(default=None, ge=1)
    source_surface: str | None = Field(default=None, max_length=64)

    @field_validator("role")
    @classmethod
    def validate_role(cls, value: str) -> str:
        if value not in {"user", "assistant"}:
            raise ValueError("role must be 'user' or 'assistant'")
        return value


class ChatContextSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["drive_file", "note", "knowledge", "kulon_activity"]
    source_id: str = Field(min_length=1, max_length=300)
    account_key: str = Field(default="", max_length=64)


class ChatStreamRequest(BaseModel):
    messages: list[ChatMessageItem] = Field(min_length=1, max_length=120)
    include_memory: bool = True
    include_pulse: bool = True
    include_graph: bool = True
    include_tasks: bool = True
    voice_mode: bool = False
    response_mode: Literal["simple", "auto", "thinking"] = "auto"
    max_model_calls: int = Field(default=5, ge=1, le=8)
    max_output_tokens: int = Field(default=8192, ge=256, le=12288)
    max_seconds: int = Field(default=180, ge=15, le=240)
    session_id: str | None = Field(default=None, max_length=80)
    thread_id: str | None = Field(default=None, max_length=120)
    is_regenerate: bool = False
    model: str | None = Field(default=None, max_length=120)
    attachments: list[ChatAttachmentItem] = Field(default_factory=list, max_length=6)
    client_surface: Literal[
        "web",
        "aoi_web",
        "desktop_notch",
        "friday_notch",
        "desktop_mascot",
        "friday_desktop",
        "pocketdock",
        "pocketdock_android",
        "pocketdock_desktop",
        "telegram",
    ] = "web"
    device_id: str | None = Field(default=None, max_length=96)
    persist_to_thread: bool = False
    selected_context: ChatContextSelection | None = None


class BomTargetBudgetRequest(BaseModel):
    target_price_idr: int = Field(ge=0, le=500_000_000)


class BrainFolderRequest(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    label: str | None = Field(default=None, max_length=80)


class BrainUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=160)
    content: str | None = Field(default=None, max_length=250_000)
    data_base64: str | None = Field(default=None, max_length=8_500_000)
    folder_label: str = Field(default="Uploads & Kuliah", max_length=60)
    tags: list[str] = Field(default_factory=list, max_length=12)


class ChatReferenceRequest(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{20}$")
    kind: str = Field(pattern=r"^(drive_file|drive_folder|google_doc|gmail_message|google_calendar_event|calendar_event|artifact|note|saved_content|knowledge|dossier|research|kulon_activity)$")
    source_id: str = Field(min_length=1, max_length=300)
    account_key: str = Field(default="", max_length=64)
    calendar_id: str = Field(default="", max_length=256)
    conversation_id: str = Field(min_length=1, max_length=128)
    signature: str = Field(pattern=r"^[a-f0-9]{64}$")


class ChatThreadUpsertRequest(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    title: str = Field(default="New conversation", max_length=120)
    updatedAt: int = Field(default=0)
    messages: list[dict[str, Any]] = Field(default_factory=list)


class ChatThreadsSyncRequest(BaseModel):
    threads: list[ChatThreadUpsertRequest] = Field(default_factory=list)


class AoiPreferencesUpdateRequest(BaseModel):
    voice_preset: str | None = Field(default=None, max_length=80)
    voice_lang: str | None = Field(default=None, max_length=16)
    voice_rate: float | None = Field(default=None, ge=0.75, le=1.5)
    auto_speak: bool | None = None
    ai_model: str | None = Field(default=None, max_length=120)


class QuickDropCreateRequest(BaseModel):
    content: str = Field(default="", max_length=40_000)
    title: str = Field(default="", max_length=120)
    kind: str = Field(default="text")
    source_device: str = Field(default="web", max_length=40)
    file_name: str | None = Field(default=None, max_length=160)
    mime_type: str | None = Field(default=None, max_length=100)
    data_base64: str | None = Field(default=None, max_length=8_500_000)
    pin_to_brain: bool = False


class KulonDraftSaveRequest(BaseModel):
    filename: str | None = Field(default=None, max_length=120)
    course: str = Field(default="UNDIRA", max_length=120)
    title: str = Field(min_length=1, max_length=160)
    message: str = Field(min_length=1, max_length=60_000)
    lecturer: str = Field(default="", max_length=120)
    prompt: str = Field(default="", max_length=4_000)
    subject: str = Field(default="", max_length=200)
    url: str = Field(default="", max_length=500)


class TelegramSendRequest(BaseModel):
    text: str | None = Field(default=None, max_length=4_000)
    kind: str = Field(default="custom")  # custom | morning_brief | bom | kulon


class TelegramArtifactSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str = Field(pattern=r"^[A-Za-z0-9_-]{24}$")
    caption: str | None = Field(default=None, max_length=1_000)


class LearningCandidateDecisionRequest(BaseModel):
    decision: str = Field(min_length=1, max_length=20)


class ReflexionCreateRequest(BaseModel):
    symptom: str = Field(default="", max_length=260)
    root_cause: str = Field(default="", max_length=260)
    preventive_rule: str = Field(min_length=3, max_length=280)
    trigger_keywords: list[str] | None = None


class PredictionCreateRequest(BaseModel):
    claim: str = Field(min_length=5, max_length=280)
    domain: str = Field(default="general", max_length=32)
    probability: float = Field(default=0.7, ge=0.05, le=0.95)
    due_date: str = Field(default="", max_length=32)
    causal_cause: str = Field(default="", max_length=80)
    causal_effect: str = Field(default="", max_length=80)


class PredictionResolveRequest(BaseModel):
    outcome: str = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=240)


class SkillCrystallizeRequest(BaseModel):
    topic: str | None = Field(default=None, max_length=120)


class HybridOrchestrateRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    module: str = Field(default="chat", max_length=40)
    domain_context: dict[str, Any] | None = None
    allow_external: bool | None = None
    explicit_tier: int | None = Field(default=None, ge=0, le=4)


class CapabilityResearchRequest(BaseModel):
    tool_name: str = Field(min_length=1, max_length=160)
    question: str = Field(default="", max_length=1000)
    allow_external: bool = True


class PersonalFactCreateRequest(BaseModel):
    fact: str = Field(min_length=6, max_length=280)
    category: str = Field(default="context", max_length=24)
    evidence: str = Field(default="manual", max_length=120)


class OcrExtractRequest(BaseModel):
    data_base64: str = Field(min_length=8)
    mime_type: str = Field(default="image/png", max_length=80)
    filename: str = Field(default="upload.png", max_length=160)


class AlertRuleCreateRequest(BaseModel):
    label: str = Field(min_length=3, max_length=120)
    kind: str = Field(min_length=3, max_length=40)
    target: str = Field(default="", max_length=60)
    operator: str = Field(default="lte", max_length=8)
    threshold: float = Field(default=0.0)
    cooldown_minutes: int = Field(default=180, ge=10, le=10080)


class AlertEvaluateRequest(BaseModel):
    notify_telegram: bool = True


class KulonAutoDraftRequest(BaseModel):
    course: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=160)
    prompt: str = Field(default="", max_length=4000)
    lecturer: str = Field(default="", max_length=120)
    filename: str = Field(default="", max_length=120)


class CalendarEventCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=160)
    start_iso: str = Field(min_length=8, max_length=40)
    end_iso: str = Field(default="", max_length=40)
    notes: str = Field(default="", max_length=500)
    location: str = Field(default="", max_length=200)
    all_day: bool = False
    timezone: str = Field(default="Asia/Jakarta", max_length=80)
    recurrence_rule: str = Field(default="", max_length=256)
    reminder_minutes: int = Field(default=0, ge=0, le=10080)
    task_id: str | None = Field(default=None, max_length=160)
    linked_task_ids: list[str] = Field(default_factory=list, max_length=32)
    block_category: str = Field(default="general", max_length=32)
    project_id: str | None = Field(default=None, max_length=120)
    color_token: str = Field(default="", max_length=32)
    completed: bool = False
    client_id: str | None = Field(default=None, max_length=120)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CalendarEventUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    occurrence_start: str | None = Field(default=None, max_length=40)
    title: str | None = Field(default=None, min_length=2, max_length=160)
    start_iso: str | None = Field(default=None, min_length=8, max_length=40)
    end_iso: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=500)
    location: str | None = Field(default=None, max_length=200)
    all_day: bool | None = None
    timezone: str | None = Field(default=None, max_length=80)
    recurrence_rule: str | None = Field(default=None, max_length=256)
    reminder_minutes: int | None = Field(default=None, ge=0, le=10080)
    task_id: str | None = Field(default=None, max_length=160)
    linked_task_ids: list[str] | None = Field(default=None, max_length=32)
    block_category: str | None = Field(default=None, max_length=32)
    project_id: str | None = Field(default=None, max_length=120)
    color_token: str | None = Field(default=None, max_length=32)
    completed: bool | None = None
    metadata: dict[str, Any] | None = None


class CalendarEventDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    occurrence_start: str | None = Field(default=None, max_length=40)


class PodcastGenerateRequest(BaseModel):
    send_to_telegram: bool = True


class UrlDigestRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    send_to_telegram: bool = False


class ClipboardSetRequest(BaseModel):
    text: str = Field(default="", max_length=20_000)
    device: str = Field(default="web", max_length=40)


class DeepResearchRequest(BaseModel):
    topic: str = Field(min_length=4, max_length=200)


class WeeklyWrappedRequest(BaseModel):
    send_to_telegram: bool = True


class WebSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=280)
    category: str = Field(default="general", max_length=32)
    locale: str = Field(default="auto", max_length=12)
    limit: int = Field(default=8, ge=1, le=15)
    domain_filter: str = Field(default="", max_length=120)
    exclude_domains: list[str] = Field(default_factory=list, max_length=10)
    force_refresh: bool = False


class VoiceProviderSwitchRequest(BaseModel):
    voice_provider: str | None = Field(default=None, max_length=32)
    deepgram_voice: str | None = Field(default=None, max_length=32)
    endpointing_ms: int | None = Field(default=None, ge=150, le=2000)


class VoiceSttUsageReportRequest(BaseModel):
    provider: str = Field(default="deepgram_nova3", max_length=40)
    model_id: str = Field(default="nova-3", max_length=60)
    project_id: str = Field(default="", max_length=80)
    language: str = Field(default="en-US", max_length=24)
    streaming: bool = True
    connection_duration_ms: float = Field(default=0.0, ge=0.0)
    audio_duration_ms: int = Field(default=0, ge=0)
    transcript_chars: int = Field(default=0, ge=0)
    first_partial_ms: float | None = Field(default=None, ge=0.0)
    latency_ms: float | None = Field(default=None, ge=0.0)
    status: str = Field(default="completed", max_length=32)
    error_code: str | None = Field(default=None, max_length=80)
    provider_request_id: str = Field(default="", max_length=80)
    session_id: str = Field(default="", max_length=100)
    conversation_id: str = Field(default="", max_length=100)
    client_id: str = Field(default="", max_length=100)
    surface: str = Field(default="desktop_daemon", max_length=40)


class WebFetchRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    force_refresh: bool = False
    allow_browser_escalation: bool = True


class WebBrowseRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    actions: list[dict[str, Any]] = Field(default_factory=list, max_length=12)
    selectors: list[str] = Field(default_factory=list, max_length=10)
    capture_json: bool = False
    network_url_filter: str = Field(default="", max_length=160)
    include_a11y: bool = False
    allow_downloads: bool = False
    screenshot: bool = False
    full_page: bool = False
    screenshot_selector: str = Field(default="", max_length=160)
    prefer_static: bool = False


class WebCrawlRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    max_pages: int = Field(default=5, ge=1, le=20)
    max_depth: int = Field(default=2, ge=1, le=3)
    render_js: bool = False
    discover_sitemap: bool = False
    allowed_domains: list[str] = Field(default_factory=list, max_length=6)
    selectors: list[str] = Field(default_factory=list, max_length=10)
    background: bool = False


class WebResearchRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=240)
    category: str = Field(default="general", max_length=32)
    max_queries: int = Field(default=3, ge=1, le=4)
    max_pages: int = Field(default=3, ge=1, le=6)
    session_id: str | None = Field(default=None, max_length=64)
    assimilate: bool = True


class ArtifactCreateRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=256)
    turn_id: str = Field(min_length=1, max_length=256)
    spec: ArtifactSpec


class ArtifactReviseRequest(BaseModel):
    turn_id: str = Field(min_length=1, max_length=256)
    spec: ArtifactSpec


class ArtifactConvertRequest(BaseModel):
    turn_id: str = Field(min_length=1, max_length=256)
    target_format: ArtifactFormat


class ArtifactRequestSizeLimitMiddleware:
    """Bounds JSON artifact requests before FastAPI buffers or parses them."""

    def __init__(self, app, *, max_body_bytes: int = 8_000_000) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or not (scope.get("path") == "/api/artifacts" or scope.get("path", "").startswith("/api/artifacts/"))
        ):
            await self.app(scope, receive, send)
            return

        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        raw_length = headers.get(b"content-length")
        if raw_length is not None:
            try:
                if int(raw_length) > self.max_body_bytes:
                    await self._too_large(send)
                    return
            except ValueError:
                await self._too_large(send)
                return

        messages = []
        body_size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body_size += len(message.get("body", b""))
            if body_size > self.max_body_bytes:
                await self._too_large(send)
                return
            messages.append(message)
            if not message.get("more_body", False):
                break

        message_index = 0

        async def replay_receive():
            nonlocal message_index
            if message_index < len(messages):
                message = messages[message_index]
                message_index += 1
                return message
            return await receive()

        await self.app(scope, replay_receive, send)

    @staticmethod
    async def _too_large(send) -> None:
        payload = b'{"detail":"Artifact request body exceeds the 8 MB limit"}'
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": payload})

