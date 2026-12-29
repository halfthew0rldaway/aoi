import type {
  ArtifactCapabilities,
  ArtifactFormat,
  ArtifactRecord,
  ArtifactSpec,
  AlertRuleItem,
  AutomationsOverviewResponse,
  BrainNoteItem,
  CanonicalIntelNode,
  CausalEdge,
  ChatProviderOverride,
  ChatStatusResponse,
  ChatStreamEvent,
  ChatThread,
  CommuteRadarResponse,
  CouncilStreamEvent,
  CustomCalendarEventItem,
  DeepResearchResponse,
  DoctorReport,
  GithubActivityResponse,
  GmailDigestResponse,
  HealthStatus,
  IntelLiveProgress,
  IntelMaintenanceReport,
  IntelAcquiredArticlesPage,
  IntelNodesPage,
  IntelResourceGuard,
  IntelStatusResponse,
  IntelWatchlist,
  KnowledgeCurationInventory,
  KnowledgeCurationQueueResponse,
  KnowledgeCurationRunResult,
  KulonStudioResponse,
  LearningStatusResponse,
  LiveMarketsResponse,
  LiveTelemetryResponse,
  MemoryGraphData,
  MorningPodcastResponse,
  NodeActionResult,
  NodesResponse,
  PocketDockTask,
  ProactiveAlertsResponse,
  ProtocolMode,
  ProtocolState,
  PulseData,
  QuickDropItem,
  RadarSyncResponse,
  ServiceLogsResponse,
  SimStreamEvent,
  SqliteBackupResponse,
  TelegramInboundSyncResponse,
  TelegramSendResponse,
  TelegramStatusResponse,
  UniversalClipboardResponse,
  UrlDigestResponse,
  VectorStatusResponse,
  WorkerActivityResponse,
  WeeklyWrappedResponse,
} from "@/types/nexus";

import {
  ApiAuthError,
  buildHeaders,
  createArtifactTurnId,
  ensureOk,
  getAuthToken,
  parseSseStream,
  requestArtifactBlob,
  requestJson,
  requiresCredentialPrompt,
  setAuthToken,
} from "./api/http";

export {
  ApiAuthError,
  getAuthToken,
  parseSseStream,
  requiresCredentialPrompt,
  setAuthToken,
};

export type CouncilRequestPayload = {
  topic: string;
  include_campus?: boolean;
  include_graph?: boolean;
  include_health?: boolean;
};

export type ProtocolResponse = {
  ok: boolean;
  protocol: ProtocolState;
};

export type ForgetRuleResponse = {
  ok: boolean;
  removed: number;
};

export type LinkEdgeResponse = {
  ok: boolean;
  edge: CausalEdge;
};

export type PocketDockTasksResponse = {
  ok: boolean;
  reachable: boolean;
  tasks: PocketDockTask[];
};

export type PocketDockPushResponse = {
  ok: boolean;
  reachable: boolean;
  applied: number;
  tasks: PocketDockTask[];
};

export type PocketDockTaskPayload = Partial<PocketDockTask> & {
  id: string;
  title: string;
};

export type ChatAttachmentPayload = {
  name: string;
  mime_type: string;
  data_base64?: string;
  text_content?: string;
};

export type ChatStreamRequestPayload = {
  messages: Array<{
    role: "user" | "assistant";
    content: string;
    id?: string;
    created_at_ms?: number;
  }>;
  attachments?: ChatAttachmentPayload[];
  selected_context?: import("@/types/nexus").ChatContextLocator;
  include_memory?: boolean;
  include_pulse?: boolean;
  include_graph?: boolean;
  include_tasks?: boolean;
  voice_mode?: boolean;
  response_mode?: "simple" | "auto" | "thinking";
  max_model_calls?: number;
  max_output_tokens?: number;
  max_seconds?: number;
  session_id?: string;
  thread_id?: string;
  is_regenerate?: boolean;
  model?: string;
};

function applyProviderHeaders(
  headers: Headers,
  override?: ChatProviderOverride | null,
): void {
  if (!override) return;
  if (override.baseUrl.trim()) {
    headers.set("X-Friday-Provider-Url", override.baseUrl.trim());
  }
  if (override.apiKey.trim()) {
    headers.set("X-Friday-Provider-Key", override.apiKey.trim());
  }
  if (override.model.trim()) {
    headers.set("X-Friday-Model", override.model.trim());
  }
}

export const nexusApi = {
  fetchArtifactMetadata(artifactId: string, signal?: AbortSignal): Promise<ArtifactRecord> {
    return requestJson<ArtifactRecord>(
      `/api/artifacts/${encodeURIComponent(artifactId)}`,
      { signal },
      true,
    );
  },

  fetchArtifactLibrary(options: {
    query?: string;
    format?: string;
    limit?: number;
    offset?: number;
    signal?: AbortSignal;
  } = {}): Promise<import("@/types/nexus").ArtifactLibraryResponse> {
    const params = new URLSearchParams({
      q: options.query ?? "",
      format: options.format ?? "",
      limit: String(options.limit ?? 40),
      offset: String(options.offset ?? 0),
    });
    return requestJson("/api/artifacts?" + params.toString(), { signal: options.signal }, true);
  },

  fetchArtifactVersions(artifactId: string, signal?: AbortSignal): Promise<{
    ok: boolean;
    artifacts: ArtifactRecord[];
  }> {
    return requestJson(
      `/api/artifacts/${encodeURIComponent(artifactId)}/versions`,
      { signal },
      true,
    );
  },

  previewArtifact(artifactId: string, signal?: AbortSignal): Promise<Blob> {
    return requestArtifactBlob(`/api/artifacts/${encodeURIComponent(artifactId)}/preview`, signal);
  },

  downloadArtifact(artifactId: string, signal?: AbortSignal): Promise<Blob> {
    return requestArtifactBlob(`/api/artifacts/${encodeURIComponent(artifactId)}/download`, signal);
  },

  reviseArtifact(
    artifactId: string,
    spec: ArtifactSpec,
    turnId = createArtifactTurnId(),
  ): Promise<ArtifactRecord> {
    return requestJson<ArtifactRecord>(`/api/artifacts/${encodeURIComponent(artifactId)}/revise`, {
      method: "POST",
      body: JSON.stringify({ turn_id: turnId, spec }),
    });
  },

  convertArtifact(
    artifactId: string,
    targetFormat: ArtifactFormat,
    turnId = createArtifactTurnId(),
  ): Promise<ArtifactRecord> {
    return requestJson<ArtifactRecord>(`/api/artifacts/${encodeURIComponent(artifactId)}/convert`, {
      method: "POST",
      body: JSON.stringify({ turn_id: turnId, target_format: targetFormat }),
    });
  },

  fetchArtifactCapabilities(signal?: AbortSignal): Promise<ArtifactCapabilities> {
    return requestJson<ArtifactCapabilities>("/api/artifacts/capabilities", { signal }, true);
  },

  fetchChatStatus(
    override?: ChatProviderOverride | null,
  ): Promise<ChatStatusResponse> {
    const headers = new Headers();
    applyProviderHeaders(headers, override);
    return requestJson<ChatStatusResponse>("/api/chat/status", { headers });
  },

  async streamChat(
    payload: ChatStreamRequestPayload,
    onEvent: (event: ChatStreamEvent) => void,
    options?: {
      signal?: AbortSignal;
      providerOverride?: ChatProviderOverride | null;
    },
  ): Promise<void> {
    const headers = buildHeaders("POST", true);
    applyProviderHeaders(headers, options?.providerOverride);
    const response = await fetch("/api/chat/stream", {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal: options?.signal,
    });
    await ensureOk(response);
    await parseSseStream<ChatStreamEvent["data"]>(
      response,
      (eventName, data) => {
        if (eventName === "meta" || eventName === "delta" || eventName === "artifact" || eventName === "reference" || eventName === "done") {
          onEvent({ type: eventName, data } as ChatStreamEvent);
        }
      },
    );
  },

  resolveChatReference(reference: import("@/types/nexus").ChatReference, signal?: AbortSignal) {
    return requestJson<import("@/types/nexus").ChatReferenceDetails>("/api/chat/references/resolve", {
      method: "POST", body: JSON.stringify(reference), signal,
    });
  },

  fetchGoogleUpdates(signal?: AbortSignal) {
    return requestJson<{
      items: Array<{ account_key: string; service: "gmail" | "drive"; source_id: string; title: string; category: string; url: string }>;
      statuses: Array<{ account_key: string; service: string; last_success?: number | null; error?: string | null }>;
      upcoming?: Array<{ id: string; title: string; start_iso: string; url: string | null }>;
    }>("/api/google/updates", { signal }, true);
  },

  fetchGmailAttachment(accountKey: string, messageId: string, attachmentId: string, signal?: AbortSignal) {
    const base = "/api/google/gmail/" + encodeURIComponent(accountKey) + "/messages/" + encodeURIComponent(messageId);
    return requestArtifactBlob(base + "/attachments/" + encodeURIComponent(attachmentId), signal);
  },

  queueCampusSync() {
    return requestJson<{ ok: boolean; job_id: string; deduped: boolean }>("/api/mesh/campus/sync", { method: "POST" });
  },

  cancelCampusSync() {
    return requestJson<{ ok: boolean; cancelled: boolean }>("/api/mesh/campus/sync", { method: "DELETE" });
  },

  fetchHealth(): Promise<HealthStatus> {
    return requestJson<HealthStatus>("/api/health");
  },

  fetchPulse(): Promise<PulseData> {
    return requestJson<PulseData>("/api/pulse");
  },

  fetchLiveTelemetry(force = false): Promise<LiveTelemetryResponse> {
    const suffix = force ? "?force=true" : "";
    return requestJson<LiveTelemetryResponse>(`/api/telemetry/live${suffix}`);
  },

  fetchRadarStatus(): Promise<RadarSyncResponse> {
    return requestJson<RadarSyncResponse>("/api/radar/status");
  },

  syncRadar(): Promise<RadarSyncResponse> {
    return requestJson<RadarSyncResponse>("/api/radar/sync", {
      method: "POST",
    });
  },

  healDoctor(): Promise<DoctorReport> {
    return requestJson<DoctorReport>("/api/doctor/heal", {
      method: "POST",
    });
  },

  fetchIntelStatus(): Promise<IntelStatusResponse> {
    return requestJson<IntelStatusResponse>("/api/intel/status");
  },

  fetchLiveMarkets(force = false): Promise<LiveMarketsResponse> {
    return requestJson<LiveMarketsResponse>(
      force ? "/api/intel/markets?force=true" : "/api/intel/markets",
    );
  },

  fetchIntelProgress(): Promise<IntelLiveProgress & { guard: IntelResourceGuard; checked_at: string }> {
    return requestJson<IntelLiveProgress & { guard: IntelResourceGuard; checked_at: string }>("/api/intel/progress");
  },

  triggerIntelCrawl(payload?: { categories?: string[]; force?: boolean; sync?: boolean }): Promise<Record<string, unknown>> {
    return requestJson<Record<string, unknown>>("/api/intel/crawl", {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    });
  },

  updateIntelNodeStatus(nodeId: number, status: "candidate" | "verified" | "contested" | "archived"): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(`/api/intel/nodes/${nodeId}/status`, {
      method: "POST",
      body: JSON.stringify({ status }),
    });
  },

  rollbackIntelBatch(batchId?: string): Promise<{ ok: boolean; batch_id?: string; removed: number }> {
    return requestJson<{ ok: boolean; batch_id?: string; removed: number }>("/api/intel/rollback", {
      method: "POST",
      body: JSON.stringify(batchId ? { batch_id: batchId } : {}),
    });
  },

  maintainIntelDb(): Promise<IntelMaintenanceReport> {
    return requestJson<IntelMaintenanceReport>("/api/intel/maintain", {
      method: "POST",
    });
  },

  fetchAcquiredIntelArticles(params: {
    limit?: number;
    after_url_hash?: string | null;
    status?: string;
    query?: string;
  } = {}): Promise<IntelAcquiredArticlesPage> {
    const search = new URLSearchParams();
    search.set("limit", String(params.limit ?? 20));
    if (params.after_url_hash) search.set("after_url_hash", params.after_url_hash);
    if (params.status) search.set("status", params.status);
    if (params.query?.trim()) search.set("q", params.query.trim());
    return requestJson<IntelAcquiredArticlesPage>(`/api/intel/articles?${search.toString()}`);
  },

  fetchIntelNodes(params: {
    limit?: number;
    after_id?: number | null;
    status?: string;
    include_archived?: boolean;
    include_expired?: boolean;
  } = {}): Promise<IntelNodesPage> {
    const search = new URLSearchParams();
    search.set("limit", String(params.limit ?? 20));
    if (params.after_id !== null && params.after_id !== undefined) search.set("after_id", String(params.after_id));
    if (params.status) search.set("status", params.status);
    if (params.include_archived) search.set("include_archived", "true");
    if (params.include_expired) search.set("include_expired", "true");
    return requestJson<IntelNodesPage>(`/api/intel/nodes?${search.toString()}`);
  },

  fetchIntelNodeDetail(
    nodeId: number,
    signal?: AbortSignal,
  ): Promise<{ node: CanonicalIntelNode }> {
    return requestJson<{ node: CanonicalIntelNode }>(
      `/api/intel/nodes/${nodeId}`,
      signal ? { signal } : {},
    );
  },

  setIntelNodePin(nodeId: number, pinned: boolean): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(`/api/intel/nodes/${nodeId}/pin`, {
      method: "POST",
      body: JSON.stringify({ pinned }),
    });
  },

  setIntelNodeProtection(nodeId: number, protectedState: boolean, reason = ""): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(`/api/intel/nodes/${nodeId}/protection`, {
      method: "POST",
      body: JSON.stringify({ protected: protectedState, reason }),
    });
  },

  setIntelCategoryProtection(category: string, protectedState: boolean): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(`/api/intel/categories/${encodeURIComponent(category)}/protection`, {
      method: "POST",
      body: JSON.stringify({ protected: protectedState }),
    });
  },

  setIntelCategoryLifecycle(category: string, lifecycleClass: string): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(`/api/intel/categories/${encodeURIComponent(category)}/lifecycle`, {
      method: "POST",
      body: JSON.stringify({ lifecycle_class: lifecycleClass }),
    });
  },

  restoreIntelNode(nodeId: number): Promise<{ ok: boolean; node: CanonicalIntelNode; reindex_required: boolean }> {
    return requestJson<{ ok: boolean; node: CanonicalIntelNode; reindex_required: boolean }>(`/api/intel/nodes/${nodeId}/restore`, {
      method: "POST",
    });
  },

  getKnowledgeCurationInventory(): Promise<KnowledgeCurationInventory> {
    return requestJson<KnowledgeCurationInventory>("/api/intel/curation/inventory");
  },

  getKnowledgeCurationQueue(params?: {
    category?: string;
    recommendation?: string;
    decision_status?: string;
    freshness?: string;
    reason?: string;
    q?: string;
    sort?: string;
    limit?: number;
    offset?: number;
  }): Promise<KnowledgeCurationQueueResponse> {
    const search = new URLSearchParams();
    if (params?.category && params.category !== "all") search.set("category", params.category);
    if (params?.recommendation && params.recommendation !== "all") search.set("recommendation", params.recommendation);
    if (params?.decision_status) search.set("decision_status", params.decision_status);
    if (params?.freshness && params.freshness !== "all") search.set("freshness", params.freshness);
    if (params?.reason) search.set("reason", params.reason);
    if (params?.q) search.set("q", params.q);
    if (params?.sort) search.set("sort", params.sort);
    if (params?.limit) search.set("limit", String(params.limit));
    if (params?.offset) search.set("offset", String(params.offset));
    const qs = search.toString();
    return requestJson<KnowledgeCurationQueueResponse>(`/api/intel/curation/queue${qs ? `?${qs}` : ""}`);
  },

  runKnowledgeCuration(payload?: {
    mode?: string;
    dry_run?: boolean;
    use_stage_b?: boolean;
    use_llm?: boolean;
    force_reevaluate?: boolean;
    limit?: number;
  }): Promise<KnowledgeCurationRunResult> {
    return requestJson<KnowledgeCurationRunResult>("/api/intel/curation/run", {
      method: "POST",
      body: JSON.stringify(payload ?? { mode: "on_demand", dry_run: false, use_stage_b: true, use_llm: false }),
    });
  },

  decideKnowledgeCurationItem(
    queueId: number,
    payload: {
      decision: "approve" | "reject" | "defer" | "change_action" | "request_verification";
      override_action?: string;
      note?: string;
      confirm_permanent_removal?: boolean;
    },
  ): Promise<Record<string, unknown>> {
    return requestJson<Record<string, unknown>>(`/api/intel/curation/queue/${queueId}/decide`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  bulkDecideKnowledgeCuration(payload: {
    queue_ids?: number[];
    approve_all_reviewed?: boolean;
    decision?: "approve" | "reject" | "defer" | "change_action";
    override_action?: string;
    note?: string;
    confirm_permanent_removal?: boolean;
  }): Promise<{ ok: boolean; processed: number; succeeded: number; failed: number }> {
    return requestJson<{ ok: boolean; processed: number; succeeded: number; failed: number }>(
      "/api/intel/curation/queue/bulk-decide",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  reconcileKnowledgeTombstones(): Promise<{ ok: boolean; checked: number; reconciled: number; still_partial: number }> {
    return requestJson<{ ok: boolean; checked: number; reconciled: number; still_partial: number }>(
      "/api/intel/curation/reconcile",
      { method: "POST" },
    );
  },

  toggleIntelScheduler(enabled: boolean): Promise<{ ok: boolean; auto_scheduler: boolean }> {
    return requestJson<{ ok: boolean; auto_scheduler: boolean }>("/api/intel/scheduler", {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
  },

  createWatchlist(payload: { label: string; kind: string; pattern: string; threshold?: number }): Promise<{ ok: boolean; watchlist: IntelWatchlist }> {
    return requestJson<{ ok: boolean; watchlist: IntelWatchlist }>("/api/intel/watchlists", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  toggleWatchlist(wlId: string, enabled: boolean): Promise<{ ok: boolean; watchlist: IntelWatchlist }> {
    return requestJson<{ ok: boolean; watchlist: IntelWatchlist }>(`/api/intel/watchlists/${encodeURIComponent(wlId)}/toggle`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
  },

  runIntelCli(cliName: string): Promise<{ ok: boolean; cli_name: string; duration_ms: number; exit_code: number; output: string; error: string }> {
    return requestJson<{ ok: boolean; cli_name: string; duration_ms: number; exit_code: number; output: string; error: string }>(
      `/api/intel/cli/${encodeURIComponent(cliName)}/run`,
      { method: "POST" },
    );
  },

  crawlCustomTopic(topic: string, category?: string): Promise<{ ok: boolean; batch_id?: string; scanned?: number; created?: number; merged?: number; nodes?: CanonicalIntelNode[] }> {
    return requestJson(`/api/intel/crawl-topic`, {
      method: "POST",
      body: JSON.stringify(category ? { topic, category } : { topic }),
    });
  },

  refreshDigest(): Promise<{ ok: boolean; digest: Record<string, unknown> }> {
    return requestJson(`/api/intel/digest`, { method: "POST" });
  },

  refreshBom(): Promise<{ ok: boolean; targets: Array<Record<string, unknown>> }> {
    return requestJson(`/api/intel/bom/refresh`, { method: "POST" });
  },

  updateBomTargetBudget(bomId: string, targetPriceIdr: number): Promise<{ ok: boolean; target: Record<string, unknown> }> {
    return requestJson(`/api/intel/bom/${encodeURIComponent(bomId)}/target`, {
      method: "POST",
      body: JSON.stringify({ target_price_idr: targetPriceIdr }),
    });
  },

  generateMorningBrief(): Promise<{ ok: boolean; brief: Record<string, unknown> }> {
    return requestJson(`/api/intel/morning-brief`, { method: "POST" });
  },

  ackAlert(alertId: number): Promise<{ ok: boolean; acknowledged: number }> {
    return requestJson(`/api/intel/alerts/${alertId}/ack`, { method: "POST" });
  },

  ackAllAlerts(): Promise<{ ok: boolean; acknowledged: number }> {
    return requestJson(`/api/intel/alerts/ack-all`, { method: "POST" });
  },

  fetchBrainNotes(q?: string): Promise<{ ok: boolean; notes: import("@/types/nexus").BrainNoteItem[]; folders: import("@/types/nexus").BrainFolderItem[] }> {
    const suffix = q?.trim() ? `?q=${encodeURIComponent(q.trim())}` : "";
    return requestJson(`/api/brain/notes${suffix}`);
  },

  syncBrainNotes(): Promise<{ ok: boolean; scanned: number; indexed: number; notes: import("@/types/nexus").BrainNoteItem[]; folders: import("@/types/nexus").BrainFolderItem[] }> {
    return requestJson(`/api/brain/sync`, { method: "POST" });
  },

  addBrainFolder(path: string, label?: string): Promise<{ ok: boolean; notes: import("@/types/nexus").BrainNoteItem[]; folders: import("@/types/nexus").BrainFolderItem[] }> {
    return requestJson(`/api/brain/folders`, {
      method: "POST",
      body: JSON.stringify({ path, label }),
    });
  },

  uploadBrainNote(payload: { filename: string; content?: string; data_base64?: string; folder_label?: string; tags?: string[] }): Promise<{ ok: boolean; note: import("@/types/nexus").BrainNoteItem }> {
    return requestJson(`/api/brain/notes/upload`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  deleteBrainNote(noteId: number): Promise<{ ok: boolean }> {
    return requestJson(`/api/brain/notes/${noteId}`, { method: "DELETE" });
  },

  linkIntelNodeEdge(nodeId: number): Promise<{ ok: boolean; edge: CausalEdge }> {
    return requestJson<{ ok: boolean; edge: CausalEdge }>(`/api/intel/nodes/${nodeId}/link-edge`, {
      method: "POST",
    });
  },

  toggleSystemdTimer(enabled: boolean): Promise<{ ok: boolean; installed: boolean; enabled: boolean; active_state: string }> {
    return requestJson(`/api/intel/scheduler/systemd`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
  },

  async getVoiceConfig(): Promise<{
    ok: boolean;
    config: {
      provider: string;
      voice_provider?: string;
      stt_provider?: string;
      tts_provider?: string;
      gemini_voice_status?: string;
      voice: string;
      voice_id: string;
      language: string;
      accent: string;
      gender: string;
      characteristic: string;
      model: string;
      streaming_supported: boolean;
      sample_rate_hz: number;
      enabled: boolean;
      fallback_voice: string;
      api_configured: boolean;
      rate_limited?: boolean;
    };
    provider_status?: Record<string, unknown>;
  }> {
    return requestJson("/api/voice/config");
  },

  async claimVoicePlayback(payload: {
    response_id: string;
    client_id: string;
    surface?: "web_app" | "desktop_notch";
    multi_device?: boolean;
  }): Promise<{
    ok: boolean;
    granted: boolean;
    reason?: string;
    owner_client_id?: string;
    owner_surface?: string;
    superseded_response_id?: string | null;
  }> {
    return requestJson("/api/voice/playback/claim", {
      method: "POST",
      body: JSON.stringify({
        response_id: payload.response_id,
        client_id: payload.client_id,
        surface: payload.surface ?? "web_app",
        multi_device: Boolean(payload.multi_device),
      }),
    });
  },

  async reportVoicePlaybackState(payload: {
    request_id?: string;
    response_id: string;
    client_id: string;
    state: "started" | "completed" | "cancelled" | "failed" | "barge_in";
    reason?: string;
    played_audio_duration_ms?: number;
  }): Promise<{ ok: boolean }> {
    return requestJson("/api/voice/playback/state", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async cancelVoiceGeneration(payload: {
    request_id?: string;
    response_id?: string;
    conversation_id?: string;
    client_id?: string;
    reason?: string;
    played_audio_duration_ms?: number;
  }): Promise<{ ok: boolean; active_generation_aborted?: boolean }> {
    return requestJson("/api/voice/cancel", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async getVoiceUsage(limit = 20): Promise<{
    ok: boolean;
    date_wib: string;
    daily: Record<string, unknown>;
    by_model: Array<Record<string, unknown>>;
    by_project: Array<Record<string, unknown>>;
    recent_requests: Array<Record<string, unknown>>;
  }> {
    return requestJson(`/api/voice/usage?limit=${Math.max(1, Math.min(100, limit))}`);
  },

  async warmVoiceStaticCache(phrases?: string[]): Promise<{
    ok: boolean;
    warmed: string[];
    already_cached: string[];
  }> {
    return requestJson("/api/voice/cache/warm-static", {
      method: "POST",
      body: JSON.stringify({ phrases: phrases ?? null }),
    });
  },

  async getVoicePlaybackState(): Promise<{
    ok: boolean;
    speaking: boolean;
    active: { response_id: string; client_id: string; surface: string; state: string } | null;
    superseded_ids: string[];
  }> {
    return requestJson("/api/voice/playback/state");
  },

  async getVoiceDiagnostics(): Promise<{
    ok: boolean;
    voice: {
      provider: string;
      voice: string;
      voice_id: string;
      language: string;
      accent: string;
      model: string;
      enabled: boolean;
      fallback_voice: string;
      api_configured: boolean;
    };
    active_resource_id: string;
    active_resource_health: string;
    last_success_at: string | null;
    selection_policy: string;
    quota_bypass_rotation_allowed: boolean;
    active_synthesis_sessions: number;
    max_concurrent_synthesis: number;
    requests_today_measured: number;
    quota_errors_today_measured: number;
    tokens_today_measured: number;
    error_rate_pct: number;
    remaining_quota: number | null;
    remaining_quota_status: string;
    resources: Array<{
      resource_id: string;
      slot: string;
      project_id: string;
      tier: string;
      enabled: boolean;
      key_kind: string;
      key_fingerprint: string;
      duplicate_of: string | null;
      health: string;
      model_access: string[];
      last_success_at: string | null;
      last_failure_at: string | null;
      last_failure_kind: string | null;
      requests_today_measured: number;
      quota_errors_today_measured: number;
      remaining_quota_status: string;
      project_cooldown_remaining_sec: number;
      project_quota_state: string;
    }>;
    cache: {
      hit_rate_pct: number;
      hits_total: number;
      hits_static: number;
      hits_exact_turn: number;
      hits_session: number;
      hits_inflight_dedup: number;
      misses: number;
      privacy_skipped_disk: number;
      corrupt_rejected: number;
      mem_entries: number;
      mem_kb: number;
      disk_static_entries: number;
      disk_turn_entries: number;
      disk_kb: number;
      disk_cap_mb: number;
    };
    metrics: {
      requests_total: number;
      cache_hits: number;
      inflight_dedup_hits: number;
      failed_requests: number;
      rate_limited_requests: number;
      last_ttfa_ms: number | null;
      last_total_ms: number | null;
      last_model: string;
      last_resource_id: string;
      last_error: string | null;
    };
    recent_failures: Array<{
      timestamp: string;
      resource_id: string;
      model: string;
      status_code: number;
      failure_kind: string;
      cooldown_sec: number;
    }>;
  }> {
    return requestJson("/api/voice/diagnostics");
  },

  async validateVoiceResources(resourceId?: string): Promise<{ ok: boolean }> {
    return requestJson("/api/voice/resources/validate", {
      method: "POST",
      body: JSON.stringify({ resource_id: resourceId ?? null }),
    });
  },

  async selectVoiceResource(resourceId: string): Promise<{ ok: boolean; active_resource_id: string }> {
    return requestJson("/api/voice/resources/select", {
      method: "POST",
      body: JSON.stringify({ resource_id: resourceId }),
    });
  },

  async clearVoiceCache(namespace: "all" | "static" | "turns" | "session" = "all"): Promise<{
    ok: boolean;
    removed_mem: number;
    removed_disk: number;
  }> {
    return requestJson("/api/voice/cache/clear", {
      method: "POST",
      body: JSON.stringify({ namespace }),
    });
  },

  async synthesizeSpeechStream(
    text: string,
    opts?: {
      lang?: string;
      voice_id?: string;
      rate?: number;
      response_id?: string;
      conversation_id?: string;
      client_id?: string;
      priority?: "interactive" | "background";
      signal?: AbortSignal;
    },
  ): Promise<{
    reader: ReadableStreamDefaultReader<Uint8Array>;
    sampleRate: number;
    requestId?: string;
    voiceEngine: string;
    voiceId: string;
    model: string;
    ttfaMs?: number;
    cached: boolean;
  }> {
    const response = await fetch("/api/voice/tts/stream", {
      method: "POST",
      headers: buildHeaders("POST", true),
      signal: opts?.signal,
      body: JSON.stringify({
        text,
        lang: opts?.lang ?? "",
        voice_id: opts?.voice_id ?? "",
        rate: opts?.rate ?? 1.0,
        response_id: opts?.response_id ?? "",
        conversation_id: opts?.conversation_id ?? "",
        client_id: opts?.client_id ?? "",
        surface: "web_app",
        priority: opts?.priority ?? "interactive",
      }),
    });
    if (!response.ok) {
      let detail = `Friday voice service unavailable (HTTP ${response.status})`;
      try {
        const errJson = (await response.json()) as { message?: string; detail?: string };
        if (errJson?.message) detail = errJson.message;
        else if (errJson?.detail) detail = errJson.detail;
      } catch {
        // non-JSON error
      }
      const err = new Error(detail) as Error & { status?: number };
      err.status = response.status;
      throw err;
    }
    if (!response.body) {
      throw new Error("Streaming body not supported in this browser");
    }
    const srRaw = Number(response.headers.get("X-Friday-Voice-Sample-Rate") || "24000");
    const ttfaRaw = Number(response.headers.get("X-Friday-Voice-TTFA-Ms") || "");
    return {
      reader: response.body.getReader(),
      sampleRate: Number.isFinite(srRaw) && srRaw >= 8000 ? srRaw : 24000,
      requestId: response.headers.get("X-Friday-Voice-Request-Id") ?? undefined,
      voiceEngine: response.headers.get("X-Friday-Voice-Provider") ?? response.headers.get("X-Friday-Voice-Engine") ?? "deepgram",
      voiceId: response.headers.get("X-Friday-Voice-Id") ?? "deepgram:jess",
      model: response.headers.get("X-Friday-Voice-Model") ?? "flux-jess-en",
      ttfaMs: Number.isFinite(ttfaRaw) ? ttfaRaw : undefined,
      cached: response.headers.get("X-Friday-Voice-Cached") === "1",
    };
  },

  async synthesizeSpeechBlob(
    text: string,
    opts?: {
      lang?: string;
      voice_id?: string;
      rate?: number;
      response_id?: string;
      conversation_id?: string;
      client_id?: string;
      priority?: "interactive" | "background";
      signal?: AbortSignal;
    },
  ): Promise<Blob> {
    const response = await fetch("/api/voice/tts", {
      method: "POST",
      headers: buildHeaders("POST", true),
      signal: opts?.signal,
      body: JSON.stringify({
        text,
        lang: opts?.lang ?? "",
        voice_id: opts?.voice_id ?? "",
        rate: opts?.rate ?? 1.0,
        response_id: opts?.response_id ?? "",
        conversation_id: opts?.conversation_id ?? "",
        client_id: opts?.client_id ?? "",
        surface: "web_app",
        priority: opts?.priority ?? "interactive",
      }),
    });
    if (!response.ok) {
      let detail = `Friday voice service unavailable (HTTP ${response.status})`;
      try {
        const errJson = (await response.json()) as { message?: string; detail?: string };
        if (errJson?.message) detail = errJson.message;
        else if (errJson?.detail) detail = errJson.detail;
      } catch {
        // non-JSON error
      }
      const err = new Error(detail) as Error & { status?: number };
      err.status = response.status;
      throw err;
    }
    const blob = await response.blob();
    const enriched = blob as Blob & {
      requestId?: string;
      voiceEngine?: string;
      voiceId?: string;
      voiceModel?: string;
      voiceLanguage?: string;
    };
    enriched.requestId = response.headers.get("X-Friday-Voice-Request-Id") ?? undefined;
    enriched.voiceEngine = response.headers.get("X-Friday-Voice-Provider") ?? response.headers.get("X-Friday-Voice-Engine") ?? "deepgram";
    enriched.voiceId = response.headers.get("X-Friday-Voice-Id") ?? "deepgram:jess";
    enriched.voiceModel = response.headers.get("X-Friday-Voice-Model") ?? undefined;
    enriched.voiceLanguage = response.headers.get("X-Friday-Voice-Language") ?? "en-US";
    return blob;
  },

  async switchVoiceProvider(payload: {
    voice_provider?: "deepgram" | "gemini";
    deepgram_voice?: "jess" | "sienna";
    endpointing_ms?: number;
  }): Promise<{ ok: boolean; provider_status?: Record<string, unknown> }> {
    return requestJson("/api/voice/provider", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async fetchPreferences(): Promise<{
    ok: boolean;
    preferences: {
      voice_preset: string;
      voice_lang: string;
      voice_rate: number;
      auto_speak: boolean;
      ai_model: string;
      updated_at?: string;
    };
    sync?: {
      openclaw_reachable: boolean;
      openclaw_url: string;
      active_engine: string;
      active_model: string;
    };
  }> {
    return requestJson("/api/ops/preferences");
  },

  async savePreferences(patch: {
    voice_preset?: string;
    voice_lang?: string;
    voice_rate?: number;
    auto_speak?: boolean;
    ai_model?: string;
  }): Promise<{
    ok: boolean;
    preferences: {
      voice_preset: string;
      voice_lang: string;
      voice_rate: number;
      auto_speak: boolean;
      ai_model: string;
      updated_at?: string;
    };
    sync?: {
      openclaw_reachable: boolean;
      openclaw_url: string;
      active_engine: string;
      active_model: string;
    };
  }> {
    return requestJson("/api/ops/preferences", {
      method: "PUT",
      body: JSON.stringify(patch),
    });
  },

  fetchMeshStatus(): Promise<{
    ok: boolean;
    mode: "cloud_only" | "hybrid_active";
    workers: Array<{
      worker_id: string;
      device_name: string;
      platform: string;
      cpu_model: string;
      cpu_cores: number;
      ram_total_mb: number;
      gpu_name: string;
      gpu_vram_total_mb: number;
      capabilities: string[];
      status: string;
      profile: string;
      pause_reason: string;
      telemetry: Record<string, unknown>;
      online: boolean;
      last_heartbeat_at: string;
      completed_jobs: number;
      failed_jobs: number;
      active_job_id?: string;
      last_execution_provider?: string;
      last_job_ms?: number;
    }>;
    queue_counts: Record<string, number>;
    checked_at: string;
  }> {
    return requestJson("/api/mesh/status");
  },

  runMeshDiagnostic(): Promise<{ ok: boolean; job: { job_id: string } }> {
    return requestJson("/api/mesh/diagnostic", {
      method: "POST",
    });
  },

  fetchCognitiveState(): Promise<{
    identity: {
      name: string;
      role: string;
      owner: string;
      version: number;
      updated_at: string;
    };
    personality: {
      frozen: boolean;
      traits: Array<{ trait: string; value: number; evidence_count: number; last_reason: string }>;
      history: Array<{ id: number; trait: string; old_value: number; new_value: number; reason: string; status: string; created_at: string }>;
    };
    audit: {
      notes_indexed: number;
      fresh_intel_nodes: number;
      stale_intel_nodes: number;
      active_personal_facts: number;
      active_reflexions: number;
      open_gaps: number;
    };
    learningPaused: boolean;
    journal: Array<{ id: number; event_type: string; stage: string; status: string; summary: string; created_at: string }>;
  }> {
    return Promise.all([
      requestJson<{ ok: boolean; identity: any }>("/api/cognitive/identity"),
      requestJson<{ ok: boolean; frozen: boolean; traits: any[]; history: any[] }>("/api/cognitive/personality"),
      requestJson<any>("/api/cognitive/audit"),
      requestJson<{ ok: boolean; paused: boolean; entries: any[] }>("/api/cognitive/journal?limit=12"),
    ]).then(([idRes, persRes, auditRes, journalRes]) => ({
      identity: idRes.identity,
      personality: {
        frozen: persRes.frozen,
        traits: persRes.traits,
        history: persRes.history,
      },
      audit: auditRes,
      learningPaused: Boolean(journalRes.paused),
      journal: journalRes.entries ?? [],
    }));
  },

  runCognitiveCycle(): Promise<{ ok: boolean; skipped?: boolean; reason?: string; nodes_assimilated?: number; personality_applied?: number }> {
    return requestJson("/api/cognitive/cycle", {
      method: "POST",
      body: JSON.stringify({ mode: "manual" }),
    });
  },

  setLearningPaused(paused: boolean): Promise<{ ok: boolean; paused: boolean }> {
    return requestJson("/api/cognitive/pause", {
      method: "POST",
      body: JSON.stringify({ paused }),
    });
  },

  setPersonalityFrozen(frozen: boolean): Promise<{ ok: boolean; frozen: boolean }> {
    return requestJson("/api/cognitive/personality/freeze", {
      method: "POST",
      body: JSON.stringify({ frozen }),
    });
  },

  revertPersonalityChange(historyId: number): Promise<{ ok: boolean }> {
    return requestJson(`/api/cognitive/personality/revert/${historyId}`, {
      method: "POST",
    });
  },

  correctPersonalFact(factId: number, fact: string, category?: string): Promise<{ ok: boolean }> {
    return requestJson(`/api/learning/facts/${factId}`, {
      method: "PUT",
      body: JSON.stringify({ fact, category }),
    });
  },

  authorizeMeshWorker(
    workerId: string,
    scope: "session" | "15m" | "30m" | "1h" | "manual",
    profile: "eco" | "balanced" | "performance",
  ): Promise<{ ok: boolean; lease_id: string; expires_in_sec: number }> {
    return requestJson("/api/mesh/authorize", {
      method: "POST",
      body: JSON.stringify({ worker_id: workerId, scope, profile }),
    });
  },

  renewMeshLease(workerId: string): Promise<{ ok: boolean; active: boolean }> {
    return requestJson("/api/mesh/renew", {
      method: "POST",
      body: JSON.stringify({ worker_id: workerId }),
    });
  },

  revokeMeshWorker(workerId: string): Promise<{ ok: boolean }> {
    return requestJson("/api/mesh/revoke", {
      method: "POST",
      body: JSON.stringify({ worker_id: workerId, reason: "user_revoked" }),
    });
  },

  emergencyStopMesh(): Promise<{
    ok: boolean;
    revoked_leases: number;
    cancelled_jobs: number;
  }> {
    return requestJson("/api/mesh/emergency-stop", {
      method: "POST",
    });
  },

  async transcribeAudioBlob(
    blob: Blob,
    lang = "auto",
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; text: string; lang?: string; error?: string }> {
    const headers = buildHeaders("POST", false);
    if (blob.type) {
      headers.set("Content-Type", blob.type);
    }
    const timeoutAc = new AbortController();
    const timer = window.setTimeout(() => timeoutAc.abort(), 15_000);
    const onExtAbort = () => timeoutAc.abort();
    signal?.addEventListener("abort", onExtAbort, { once: true });
    try {
      const response = await fetch(`/api/voice/stt?lang=${encodeURIComponent(lang)}`, {
        method: "POST",
        headers,
        body: blob,
        signal: timeoutAc.signal,
      });
      await ensureOk(response);
      return response.json() as Promise<{ ok: boolean; text: string; lang?: string; error?: string }>;
    } finally {
      window.clearTimeout(timer);
      signal?.removeEventListener("abort", onExtAbort);
    }
  },

  setProtocol(mode: ProtocolMode, hours?: number): Promise<ProtocolResponse> {
    return requestJson<ProtocolResponse>("/api/protocol", {
      method: "POST",
      body: JSON.stringify(hours !== undefined ? { mode, hours } : { mode }),
    });
  },

  fetchNodes(): Promise<NodesResponse> {
    return requestJson<NodesResponse>("/api/nodes");
  },

  runNodeAction(
    node: string,
    action: string,
    target?: string,
  ): Promise<NodeActionResult> {
    return requestJson<NodeActionResult>(
      `/api/nodes/${encodeURIComponent(node)}/action`,
      {
        method: "POST",
        body: JSON.stringify(
          target !== undefined ? { action, target } : { action },
        ),
      },
    );
  },

  fetchMemoryGraph(
    q?: string,
    options: {
      limit?: number;
      rules_after_id?: number | null;
      edges_after_id?: number | null;
      intel_after_id?: number | null;
      notes_after_id?: number | null;
      signal?: AbortSignal;
    } = {},
  ): Promise<MemoryGraphData> {
    const params = new URLSearchParams();
    const query = q?.trim();
    if (query) params.set("q", query);
    if (options.limit !== undefined) params.set("limit", String(options.limit));
    if (options.rules_after_id != null) params.set("rules_after_id", String(options.rules_after_id));
    if (options.edges_after_id != null) params.set("edges_after_id", String(options.edges_after_id));
    if (options.intel_after_id != null) params.set("intel_after_id", String(options.intel_after_id));
    if (options.notes_after_id != null) params.set("notes_after_id", String(options.notes_after_id));
    const suffix = params.toString();
    return requestJson<MemoryGraphData>(
      `/api/memory/graph${suffix ? `?${suffix}` : ""}`,
      options.signal ? { signal: options.signal } : {},
    );
  },

  fetchBrainNote(
    noteId: number,
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; note: BrainNoteItem }> {
    return requestJson<{ ok: boolean; note: BrainNoteItem }>(
      `/api/brain/notes/${noteId}`,
      signal ? { signal } : {},
    );
  },

  forgetRule(query: string): Promise<ForgetRuleResponse> {
    return requestJson<ForgetRuleResponse>("/api/memory/forget", {
      method: "POST",
      body: JSON.stringify({ query }),
    });
  },

  fetchLifecycleOverview(): Promise<{
    ok: boolean;
    counts: {
      active_knowledge: number;
      archived_knowledge: number;
      superseded_knowledge: number;
      pending_review: number;
      quarantined: number;
      automatically_cleaned: number;
      estimated_bytes_reclaimed: number;
    };
    classification_distribution: Record<string, number>;
    pending_reviews: Array<{
      item_key: string;
      item_type: string;
      item_id: string;
      title_preview: string;
      level: number;
      reason: string;
      retention_score: number;
      review_deadline: string;
      reassessment_count: number;
    }>;
    quarantined_items: Array<{
      item_key: string;
      item_type: string;
      item_id: string;
      title_preview: string;
      reason: string;
      quarantine_until: string;
    }>;
    recent_cleanup_activity: Array<{
      id: number;
      item_key: string;
      action: string;
      reason: string;
      bytes_reclaimed: number;
      created_at: string;
    }>;
    config: { review_days: number; quarantine_hours: number; auto_purge_paused: boolean };
  }> {
    return requestJson("/api/learning/lifecycle/overview");
  },

  runLifecycleAudit(batch_limit = 40): Promise<{
    ok: boolean;
    assessed: number;
    queued_for_review: number;
    reassessed_reviews: number;
    quarantined: number;
    purged: number;
    bytes_reclaimed: number;
  }> {
    return requestJson("/api/learning/lifecycle/run", {
      method: "POST",
      body: JSON.stringify({ batch_limit }),
    });
  },

  applyLifecycleAction(
    itemType: string,
    itemId: string,
    action: "protect" | "unprotect" | "mark_historical" | "approve_delete" | "reject_keep" | "restore" | "set_level",
    level?: number,
  ): Promise<{ ok: boolean }> {
    return requestJson(`/api/learning/lifecycle/items/${encodeURIComponent(itemType)}/${encodeURIComponent(itemId)}/action`, {
      method: "POST",
      body: JSON.stringify(level !== undefined ? { action, level } : { action }),
    });
  },

  updateLifecycleConfig(patch: {
    review_days?: number;
    quarantine_hours?: number;
    auto_purge_paused?: boolean;
  }): Promise<{ ok: boolean; config: { review_days: number; quarantine_hours: number; auto_purge_paused: boolean } }> {
    return requestJson("/api/learning/lifecycle/config", {
      method: "POST",
      body: JSON.stringify(patch),
    });
  },

  linkEdge(
    cause: string,
    relation: string,
    effect: string,
    confidence?: number,
  ): Promise<LinkEdgeResponse> {
    return requestJson<LinkEdgeResponse>("/api/memory/link", {
      method: "POST",
      body: JSON.stringify(
        confidence !== undefined
          ? { cause, relation, effect, confidence }
          : { cause, relation, effect },
      ),
    });
  },

  async streamSim(
    scenario: string,
    onEvent: (event: SimStreamEvent) => void,
  ): Promise<void> {
    const response = await fetch("/api/sim", {
      method: "POST",
      headers: buildHeaders("POST", true),
      body: JSON.stringify({ scenario }),
    });
    await ensureOk(response);
    await parseSseStream<SimStreamEvent["data"]>(response, (eventName, data) => {
      if (
        eventName === "telemetry" ||
        eventName === "cascade" ||
        eventName === "response"
      ) {
        onEvent({ type: eventName, data } as SimStreamEvent);
      }
    });
  },

  async streamCouncil(
    payload: CouncilRequestPayload,
    onEvent: (event: CouncilStreamEvent) => void,
  ): Promise<void> {
    const response = await fetch("/api/council", {
      method: "POST",
      headers: buildHeaders("POST", true),
      body: JSON.stringify(payload),
    });
    await ensureOk(response);
    await parseSseStream<CouncilStreamEvent["data"]>(
      response,
      (eventName, data) => {
        if (
          eventName === "models" ||
          eventName === "architect" ||
          eventName === "red_team" ||
          eventName === "verdict"
        ) {
          onEvent({ type: eventName, data } as CouncilStreamEvent);
        }
      },
    );
  },

  fetchPocketDockTasks(): Promise<PocketDockTasksResponse> {
    return requestJson<PocketDockTasksResponse>("/api/pocketdock/tasks");
  },

  pushPocketDockTasks(
    tasks: PocketDockTaskPayload[],
  ): Promise<PocketDockPushResponse> {
    return requestJson<PocketDockPushResponse>("/api/pocketdock/push", {
      method: "POST",
      body: JSON.stringify({ tasks }),
    });
  },

  // ── Chat Thread Cloud Sync ──────────────────────────────────────────────
  fetchChatThreads(): Promise<{ ok: boolean; threads: ChatThread[] }> {
    return requestJson<{ ok: boolean; threads: ChatThread[] }>("/api/chat/threads");
  },

  upsertChatThread(thread: ChatThread): Promise<{ ok: boolean; thread: ChatThread }> {
    return requestJson<{ ok: boolean; thread: ChatThread }>(
      `/api/chat/threads/${encodeURIComponent(thread.id)}`,
      {
        method: "PUT",
        body: JSON.stringify(thread),
      },
    );
  },

  syncChatThreads(threads: ChatThread[]): Promise<{ ok: boolean; threads: ChatThread[] }> {
    return requestJson<{ ok: boolean; threads: ChatThread[] }>("/api/chat/threads/sync", {
      method: "POST",
      body: JSON.stringify({ threads }),
    });
  },

  deleteChatThread(threadId: string): Promise<{ ok: boolean; removed: boolean }> {
    return requestJson<{ ok: boolean; removed: boolean }>(
      `/api/chat/threads/${encodeURIComponent(threadId)}`,
      { method: "DELETE" },
    );
  },

  async streamChatThreadEvents(options: {
    sinceSeq?: number;
    signal?: AbortSignal;
    onEvent: (eventName: string, data: Record<string, unknown>) => void;
  }): Promise<void> {
    const hasSeq = typeof options.sinceSeq === "number" && Number.isFinite(options.sinceSeq) && options.sinceSeq > 0;
    const seq = hasSeq ? Math.floor(options.sinceSeq!) : 0;
    const headers = buildHeaders("GET", false, true);
    headers.set("Accept", "text/event-stream");
    if (hasSeq) {
      headers.set("Last-Event-ID", String(seq));
    }
    const url = hasSeq
      ? `/api/chat/threads/stream?since_seq=${seq}`
      : "/api/chat/threads/stream";
    const response = await fetch(url, {
      method: "GET",
      headers,
      credentials: "same-origin",
      signal: options.signal,
    });
    await ensureOk(response);
    await parseSseStream<Record<string, unknown>>(response, options.onEvent);
  },

  // ── Companion Devices (Seamless Pairing + Per-Device Revocable Tokens) ──
  startDevicePairing(payload?: { device_name?: string; platform?: string; server_url?: string; ttl_seconds?: number }): Promise<{
    ok: boolean;
    pairing: {
      id: string;
      pairing_code: string;
      code_preview: string;
      pairing_uri: string;
      qr_svg: string;
      server_url: string;
      suggested_name: string;
      platform: string;
      ttl_seconds: number;
      created_at_ms: number;
      expires_at_ms: number;
    };
  }> {
    return requestJson("/api/auth/pairing/start", { method: "POST", body: JSON.stringify(payload ?? {}) }, true);
  },

  listAuthDevices(includeRevoked = false): Promise<{
    ok: boolean;
    devices: Array<{
      id: string;
      device_name: string;
      device_id: string;
      platform: string;
      token_preview: string;
      created_at_ms: number;
      last_used_at_ms: number | null;
      last_sync_at_ms?: number | null;
      active: boolean;
      credential_status?: string;
      connection_status?: string;
    }>;
  }> {
    return requestJson(`/api/auth/devices?include_revoked=${includeRevoked ? "true" : "false"}`, {}, true);
  },

  mintAuthDevice(payload: { device_name: string; platform: string }): Promise<{
    ok: boolean;
    device: { id: string; device_name: string; device_id: string; platform: string; token: string; token_preview: string };
  }> {
    return requestJson("/api/auth/devices", { method: "POST", body: JSON.stringify(payload) }, true);
  },

  renameAuthDevice(tokenId: string, device_name: string): Promise<{
    ok: boolean;
    device: { id: string; device_name: string; platform: string; connection_status?: string };
  }> {
    return requestJson(
      `/api/auth/devices/${encodeURIComponent(tokenId)}`,
      { method: "PATCH", body: JSON.stringify({ device_name }) },
      true,
    );
  },

  revokeAuthDevice(tokenId: string): Promise<{ ok: boolean; revoked: boolean; id: string }> {
    return requestJson(`/api/auth/devices/${encodeURIComponent(tokenId)}`, { method: "DELETE" }, true);
  },

  // ── Friday Desktop / Island Live Sync ───────────────────────────────────
  fetchDesktopSyncBundle(): Promise<{
    ok: boolean;
    serverTimeMs: number;
    desktop: {
      connected: boolean;
      commandChannelConnected: boolean;
      syncStatus: "live" | "stale" | "offline";
      lastSyncAtMs: number | null;
      staleSec: number | null;
      deviceId: string | null;
      modules: {
        activity?: {
          currentApp?: string;
          activeMode?: string;
          category?: string;
          sessionSec?: number;
          visibleOtherMonitors?: Array<{ displayName: string; monitorLabel: string }>;
        };
        prayer?: {
          city?: string;
          phase?: string;
          phaseLabel?: string;
          nextPrayer?: string;
          nextTime?: string;
          countdown?: string;
          shiftMin?: number;
          isNight?: boolean;
        };
      };
    };
    water: {
      date: string;
      intakeMl: number;
      goalMl: number;
      entries: Array<{ id: string; ml: number; time: string }>;
      updatedAt: number;
      version: number;
      lastSource?: string;
    };
    preferences: {
      waterGoalMl: number;
      waterBottleMl: number;
      waterReminders: boolean;
      prayerCity: string;
      prayerShiftMin: number;
      weatherLocation: string;
      updatedAt: number;
      version: number;
      lastSource?: string;
    };
    activitySummary?: {
      date?: string;
      totalActiveMs?: number;
      sessionCount?: number;
      topApps?: Array<{ displayName: string; activeMs: number }>;
    } | null;
  }> {
    return requestJson("/api/desktop/sync/bundle", {}, true);
  },

  updateDesktopWater(payload: {
    addMl?: number;
    intakeMl?: number;
    goalMl?: number;
    date?: string;
    updatedAt?: number;
    source?: string;
  }): Promise<{
    ok: boolean;
    staleRejected?: boolean;
    water: { date: string; intakeMl: number; goalMl: number; updatedAt: number; version: number };
  }> {
    return requestJson(
      "/api/desktop/water",
      { method: "POST", body: JSON.stringify({ ...payload, source: payload.source ?? "web" }) },
      true,
    );
  },

  updateDesktopPreferences(patch: {
    waterGoalMl?: number;
    waterBottleMl?: number;
    waterReminders?: boolean;
    prayerCity?: string;
    prayerShiftMin?: number;
    weatherLocation?: string;
    updatedAt?: number;
  }): Promise<{
    ok: boolean;
    staleRejected?: boolean;
    preferences: {
      waterGoalMl: number;
      waterBottleMl: number;
      waterReminders: boolean;
      prayerCity: string;
      prayerShiftMin: number;
      weatherLocation: string;
      updatedAt: number;
      version: number;
    };
  }> {
    return requestJson(
      "/api/desktop/preferences",
      { method: "POST", body: JSON.stringify({ ...patch, source: "web" }) },
      true,
    );
  },

  fetchIntegrationsStatus(): Promise<{
    ok: boolean;
    integrations: Record<
      string,
      { name: string; state: string; label: string; optional: boolean; detail: string }
    >;
  }> {
    return requestJson("/api/integrations/status", {}, true);
  },

  // ── Canonical Routines & Habits ─────────────────────────────────────────
  fetchRoutines(): Promise<{
    ok: boolean;
    date: string;
    routines: Array<{
      id: string;
      title: string;
      schedule_type: string;
      category: string;
      preferred_time: string;
      duration_min: number;
      today_status: string;
      streak_days: number;
    }>;
    summary: { total: number; completed_today: number; rest_today: number; remaining_today: number };
  }> {
    return requestJson("/api/living/routines", {}, true);
  },

  createRoutine(payload: { title: string; schedule_type?: string; category?: string; duration_min?: number }): Promise<{ ok: boolean; routine: Record<string, unknown> }> {
    return requestJson("/api/living/routines", { method: "POST", body: JSON.stringify(payload) }, true);
  },

  checkinRoutine(routineId: string, status: "completed" | "skipped_rest" | "undo"): Promise<{ ok: boolean; routine: Record<string, unknown> }> {
    return requestJson(
      `/api/living/routines/${encodeURIComponent(routineId)}/checkin`,
      { method: "POST", body: JSON.stringify({ status, source_interface: "aoi_web" }) },
      true,
    );
  },

  // ── Cross-Device Quick Drop ─────────────────────────────────────────────
  fetchDrops(): Promise<{ ok: boolean; drops: QuickDropItem[] }> {
    return requestJson<{ ok: boolean; drops: QuickDropItem[] }>("/api/ops/drops");
  },

  createDrop(payload: {
    content?: string;
    title?: string;
    kind?: "text" | "link" | "code" | "file";
    source_device?: string;
    file_name?: string;
    mime_type?: string;
    data_base64?: string;
    pin_to_brain?: boolean;
  }): Promise<{ ok: boolean; drop: QuickDropItem }> {
    return requestJson<{ ok: boolean; drop: QuickDropItem }>("/api/ops/drops", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  pinDropToBrain(dropId: string): Promise<{ ok: boolean; drop_id: string }> {
    return requestJson<{ ok: boolean; drop_id: string }>(
      `/api/ops/drops/${encodeURIComponent(dropId)}/to-brain`,
      { method: "POST" },
    );
  },

  deleteDrop(dropId: string): Promise<{ ok: boolean; removed: boolean }> {
    return requestJson<{ ok: boolean; removed: boolean }>(
      `/api/ops/drops/${encodeURIComponent(dropId)}`,
      { method: "DELETE" },
    );
  },

  // ── Kulon Drafts & Assignment Studio ────────────────────────────────────
  fetchKulonStudio(): Promise<KulonStudioResponse> {
    return requestJson<KulonStudioResponse>("/api/ops/kulon");
  },

  saveKulonDraft(payload: {
    filename?: string | null;
    course: string;
    title: string;
    message: string;
    lecturer?: string;
    prompt?: string;
    subject?: string;
    url?: string;
  }): Promise<{ ok: boolean; filename: string; saved_at: string }> {
    return requestJson<{ ok: boolean; filename: string; saved_at: string }>(
      "/api/ops/kulon/drafts",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  deleteKulonDraft(filename: string): Promise<{ ok: boolean; removed: boolean }> {
    return requestJson<{ ok: boolean; removed: boolean }>(
      `/api/ops/kulon/drafts/${encodeURIComponent(filename)}`,
      { method: "DELETE" },
    );
  },

  // ── Live Commute Radar ──────────────────────────────────────────────────
  fetchCommuteRadar(force = false): Promise<CommuteRadarResponse> {
    const q = force ? "?force=true" : "";
    return requestJson<CommuteRadarResponse>(`/api/ops/commute${q}`);
  },

  // ── Telegram Two-Way Sync ───────────────────────────────────────────────
  fetchTelegramStatus(): Promise<TelegramStatusResponse> {
    return requestJson<TelegramStatusResponse>("/api/ops/telegram/status");
  },

  sendTelegram(payload: {
    text?: string;
    kind?: "custom" | "morning_brief" | "bom" | "kulon";
  }): Promise<TelegramSendResponse> {
    return requestJson<TelegramSendResponse>("/api/ops/telegram/send", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  syncTelegramInbound(): Promise<TelegramInboundSyncResponse> {
    return requestJson<TelegramInboundSyncResponse>("/api/ops/telegram/sync-inbound", {
      method: "POST",
    });
  },

  // ── Automations, Live Logs & SQLite Backup ──────────────────────────────
  fetchAutomations(): Promise<AutomationsOverviewResponse> {
    return requestJson<AutomationsOverviewResponse>("/api/ops/automations");
  },

  fetchWorkerActivity(): Promise<WorkerActivityResponse> {
    return requestJson<WorkerActivityResponse>("/api/ops/workers");
  },

  runAutomation(jobId: string): Promise<{
    ok: boolean;
    job_id: string;
    summary: string;
    duration_ms: number;
  }> {
    return requestJson(`/api/ops/automations/${encodeURIComponent(jobId)}/run`, {
      method: "POST",
    });
  },

  fetchServiceLogs(service: string, lines = 80): Promise<ServiceLogsResponse> {
    return requestJson<ServiceLogsResponse>(
      `/api/ops/logs?service=${encodeURIComponent(service)}&lines=${lines}`,
    );
  },

  runSqliteBackup(): Promise<SqliteBackupResponse> {
    return requestJson<SqliteBackupResponse>("/api/ops/backup", { method: "POST" });
  },

  // ── Closed-Loop Self-Learning Lab ───────────────────────────────────────
  fetchLearningStatus(): Promise<LearningStatusResponse> {
    return requestJson<LearningStatusResponse>("/api/learning/status");
  },

  runDreamConsolidation(): Promise<{ ok: boolean; summary: string }> {
    return requestJson<{ ok: boolean; summary: string }>("/api/learning/dream", {
      method: "POST",
    });
  },

  decideLearningCandidate(
    candidateId: number,
    decision: "approve" | "reject" | "rollback",
  ): Promise<{ ok: boolean; status: string; promoted_to_hermes: boolean }> {
    return requestJson(`/api/learning/candidates/${candidateId}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision }),
    });
  },

  addReflexionLesson(payload: {
    symptom?: string;
    root_cause?: string;
    preventive_rule: string;
    trigger_keywords?: string[];
  }): Promise<{ ok: boolean }> {
    return requestJson("/api/learning/reflexions", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  deleteReflexionLesson(lessonId: number): Promise<{ ok: boolean }> {
    return requestJson(`/api/learning/reflexions/${lessonId}`, {
      method: "DELETE",
    });
  },

  addPrediction(payload: {
    claim: string;
    domain?: string;
    probability?: number;
    due_date?: string;
    causal_cause?: string;
    causal_effect?: string;
  }): Promise<{ ok: boolean }> {
    return requestJson("/api/learning/predictions", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  resolvePrediction(
    predictionId: number,
    outcome: "correct" | "incorrect" | "void",
    note = "",
  ): Promise<{ ok: boolean; brier_score: number | null }> {
    return requestJson(`/api/learning/predictions/${predictionId}/resolve`, {
      method: "POST",
      body: JSON.stringify({ outcome, note }),
    });
  },

  scanKnowledgeGaps(): Promise<{ ok: boolean; new_gaps: number }> {
    return requestJson("/api/learning/gaps/scan", { method: "POST" });
  },

  researchKnowledgeGap(gapId: number): Promise<{ ok: boolean; summary: string }> {
    return requestJson(`/api/learning/gaps/${gapId}/research`, { method: "POST" });
  },

  dismissKnowledgeGap(gapId: number): Promise<{ ok: boolean }> {
    return requestJson(`/api/learning/gaps/${gapId}/dismiss`, { method: "POST" });
  },

  crystallizeSkill(topic?: string): Promise<{ ok: boolean }> {
    return requestJson("/api/learning/skills/crystallize", {
      method: "POST",
      body: JSON.stringify(topic ? { topic } : {}),
    });
  },

  installSkillDraft(draftId: number): Promise<{ ok: boolean; slug: string; installed_path: string }> {
    return requestJson(`/api/learning/skills/${draftId}/install`, { method: "POST" });
  },

  rejectSkillDraft(draftId: number): Promise<{ ok: boolean }> {
    return requestJson(`/api/learning/skills/${draftId}/reject`, { method: "POST" });
  },

  addPersonalFact(payload: {
    fact: string;
    category?: string;
  }): Promise<{ ok: boolean }> {
    return requestJson("/api/learning/facts", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  deletePersonalFact(factId: number): Promise<{ ok: boolean }> {
    return requestJson(`/api/learning/facts/${factId}`, {
      method: "DELETE",
    });
  },

  fetchArchivedPersonalFacts(): Promise<{ ok: boolean; facts: import("@/types/nexus").PersonalFactItem[] }> {
    return requestJson("/api/learning/facts/archived");
  },

  restorePersonalFact(factId: number): Promise<{ ok: boolean; fact: import("@/types/nexus").PersonalFactItem }> {
    return requestJson(`/api/learning/facts/${factId}/restore`, { method: "POST" });
  },

  fetchLearningEpisodes(limit = 30): Promise<{ ok: boolean; episodes: import("@/types/nexus").EpisodeItem[] }> {
    return requestJson(`/api/learning/episodes?limit=${Math.max(1, Math.min(100, limit))}`);
  },

  fetchVectorStatus(): Promise<VectorStatusResponse> {
    return requestJson<VectorStatusResponse>("/api/vector/status");
  },

  syncVectorMemory(force = false): Promise<{
    ok: boolean;
    scanned?: number;
    upserted?: number;
    skipped?: number;
    pruned?: number;
    duration_ms?: number;
    error?: string;
  }> {
    return requestJson(`/api/vector/sync?force=${force ? "true" : "false"}`, {
      method: "POST",
    });
  },

  // ── Personal OS (World State, Goals, Projects, Proactive, Rules, Inbox) ─
  fetchContentInbox(): Promise<{ ok: boolean; items: import("@/types/nexus").ContentInboxItem[] }> {
    return requestJson("/api/os/inbox?limit=50", {}, true);
  },

  captureContentItem(content: string, source_channel = "web"): Promise<{
    ok: boolean;
    duplicate: boolean;
    id: string;
    item: import("@/types/nexus").ContentInboxItem;
  }> {
    return requestJson("/api/os/inbox/capture", {
      method: "POST",
      body: JSON.stringify({ content, source_channel }),
    });
  },

  resolveContentItem(id: string): Promise<{
    ok: boolean;
    item: import("@/types/nexus").ContentInboxItem;
    resolution: import("@/types/nexus").ContentResolution;
  }> {
    return requestJson("/api/os/inbox/" + encodeURIComponent(id) + "/resolve", { method: "POST" });
  },

  decideContentItem(
    id: string,
    action: "keep" | "bookmark" | "discard" | "associate_project" | "create_task" | "add_to_knowledge",
    project_id?: string,
  ): Promise<{ ok: boolean; action: string; item: import("@/types/nexus").ContentInboxItem }> {
    return requestJson("/api/os/inbox/" + encodeURIComponent(id) + "/decision", {
      method: "POST",
      body: JSON.stringify({ action, project_id }),
    });
  },

  searchPersonalOS(
    query: string,
    options: {
      mode?: import("@/types/nexus").PersonalOSSearchMode;
      source?: string;
      includeGmail?: boolean;
      signal?: AbortSignal;
      limit?: number;
    } = {},
  ): Promise<import("@/types/nexus").PersonalOSSearchResponse> {
    const params = new URLSearchParams({
      q: query,
      mode: options.mode ?? "hybrid",
      limit: String(options.limit ?? 12),
    });
    if (options.source) params.set("sources", options.source);
    if (options.includeGmail) params.set("include_gmail", "true");
    return requestJson("/api/os/search?" + params.toString(), { signal: options.signal }, true);
  },

  fetchOsTaskSessions(): Promise<{ ok: boolean; sessions: import("@/types/nexus").PersonalTaskSession[] }> {
    return requestJson("/api/os/tasks/sessions", {}, true);
  },

  resumeOsTaskSession(id: string): Promise<{ ok: boolean; session: import("@/types/nexus").PersonalTaskSession }> {
    return requestJson("/api/os/tasks/sessions/" + encodeURIComponent(id) + "/resume", { method: "POST" });
  },

  cancelOsTaskSession(id: string): Promise<{ ok: boolean; session: import("@/types/nexus").PersonalTaskSession }> {
    return requestJson("/api/os/tasks/sessions/" + encodeURIComponent(id) + "/cancel", { method: "POST" });
  },

  fetchOsDossiers(): Promise<{ ok: boolean; dossiers: import("@/types/nexus").PersonalResearchDossier[] }> {
    return requestJson("/api/os/dossiers?limit=8", {}, true);
  },

  fetchWebResearchSessions(limit = 20): Promise<{
    ok: boolean;
    sessions: import("@/types/nexus").WebResearchSessionSummary[];
  }> {
    return requestJson(`/api/web/research/sessions?limit=${Math.max(1, Math.min(50, limit))}`, {}, true);
  },

  fetchWebResearchSession(id: string): Promise<{
    ok: boolean;
    session: import("@/types/nexus").WebResearchSessionDetail;
  }> {
    return requestJson(`/api/web/research/sessions/${encodeURIComponent(id)}`, {}, true);
  },

  resumeWebResearchSession(id: string): Promise<{
    ok: boolean;
    session_id: string;
    status: string;
  }> {
    return requestJson(`/api/web/research/sessions/${encodeURIComponent(id)}/resume`, { method: "POST" });
  },

  cancelWebResearchSession(id: string): Promise<{
    ok: boolean;
    session_id: string;
    status: string;
  }> {
    return requestJson(`/api/web/research/sessions/${encodeURIComponent(id)}/cancel`, { method: "POST" });
  },

  fetchOsTimeline(): Promise<{ ok: boolean; events: import("@/types/nexus").PersonalTimelineEvent[] }> {
    return requestJson("/api/os/timeline?limit=12", {}, true);
  },

  fetchOsHealth(): Promise<import("@/types/nexus").PersonalOSIntegrationHealth> {
    return requestJson("/api/os/health", {}, true);
  },

  fetchOsBriefing(): Promise<import("@/types/nexus").PersonalDailyBriefing> {
    return requestJson("/api/os/briefing", {}, true);
  },

  createStudyPack(topic: string, mode = "flashcards"): Promise<{
    ok: boolean;
    topic: string;
    mode: string;
    grounded_notes_count: number;
    items: Array<{ prompt: string; hint: string }>;
    generated_at: string;
  }> {
    return requestJson("/api/os/study-pack", {
      method: "POST",
      body: JSON.stringify({ topic, mode }),
    });
  },

  fetchWorldState(refresh = false): Promise<import("@/types/nexus").WorldStateResponse> {
    return requestJson(`/api/os/world-state${refresh ? "?refresh=true" : ""}`);
  },

  fetchGoals(): Promise<{ ok: boolean; goals: import("@/types/nexus").PersonalGoalItem[] }> {
    return requestJson("/api/os/goals");
  },

  saveGoal(payload: {
    title: string;
    domain?: string;
    priority?: number;
    progress_pct?: number;
  }): Promise<{ ok: boolean; goal: import("@/types/nexus").PersonalGoalItem }> {
    return requestJson("/api/os/goals", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  fetchProjects(): Promise<{ ok: boolean; projects: import("@/types/nexus").PersonalProjectItem[] }> {
    return requestJson("/api/os/projects");
  },

  fetchProactive(): Promise<{ ok: boolean; notifications: import("@/types/nexus").ProactiveNotificationItem[] }> {
    return requestJson("/api/os/proactive");
  },

  evaluateProactive(): Promise<{ ok: boolean; emitted: unknown[]; suppressed: unknown[] }> {
    return requestJson("/api/os/proactive/evaluate", { method: "POST" });
  },

  sendProactiveFeedback(id: string, feedback: "useful" | "not_relevant" | "mute_topic" | "snooze"): Promise<{ ok: boolean }> {
    return requestJson(`/api/os/proactive/${encodeURIComponent(id)}/feedback`, {
      method: "POST",
      body: JSON.stringify({ feedback }),
    });
  },

  fetchOsAutomations(): Promise<{ ok: boolean; rules: import("@/types/nexus").AutomationRuleItem[]; audit: unknown[] }> {
    return requestJson("/api/os/automations");
  },

  ingestInbox(content: string): Promise<{ ok: boolean; classification: string; routed_to: string; duplicate: boolean }> {
    return requestJson("/api/os/inbox", {
      method: "POST",
      body: JSON.stringify({ content, source_channel: "web" }),
    });
  },

  setAmbientContext(payload: {
    session_id: string;
    device_label: string;
    opted_in: boolean;
    context?: Record<string, unknown>;
  }): Promise<{ ok: boolean; opted_in: boolean }> {
    return requestJson("/api/os/ambient", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  // ── Proactive Hub (Alerts, Auto-Draft, Calendar, GitHub, Podcast, Digest, Research, Wrapped) ──
  fetchProactiveAlerts(): Promise<ProactiveAlertsResponse> {
    return requestJson<ProactiveAlertsResponse>("/api/ops/alerts");
  },

  createAlertRule(payload: {
    label: string;
    kind: AlertRuleItem["kind"];
    target: string;
    operator: "lte" | "gte";
    threshold: number;
    cooldown_minutes?: number;
  }): Promise<{ ok: boolean; rule: AlertRuleItem }> {
    return requestJson("/api/ops/alerts/rules", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  deleteAlertRule(ruleId: number): Promise<{ ok: boolean; deleted: number }> {
    return requestJson(`/api/ops/alerts/rules/${ruleId}`, { method: "DELETE" });
  },

  evaluateProactiveAlerts(notify_telegram = true): Promise<{
    ok: boolean;
    triggered_count: number;
    delivered_telegram: number;
    checked_at: string;
  }> {
    return requestJson("/api/ops/alerts/evaluate", {
      method: "POST",
      body: JSON.stringify({ notify_telegram }),
    });
  },

  autoDraftKulonResponse(payload: {
    course: string;
    title: string;
    prompt: string;
    lecturer?: string;
    filename?: string;
  }): Promise<{
    ok: boolean;
    draft: { filename: string; course: string; title: string; message: string; saved_at?: string };
    grounded_notes_used: number;
    generated_at: string;
  }> {
    return requestJson("/api/ops/kulon/auto-draft", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  fetchCalendarEvents(): Promise<import("@/types/nexus").UnifiedCalendarSnapshot> {
    return requestJson("/api/ops/calendar/events");
  },

  createCalendarEvent(payload: {
    title: string;
    start_iso: string;
    end_iso?: string;
    notes?: string;
    all_day?: boolean;
    timezone?: string;
    recurrence_rule?: string;
    reminder_minutes?: number;
    task_id?: string | null;
  }): Promise<{ ok: boolean; event: CustomCalendarEventItem }> {
    return requestJson("/api/ops/calendar/events", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  updateCalendarEvent(
    eventId: string,
    payload: {
      expected_revision: number;
      occurrence_start?: string;
      title?: string;
      start_iso?: string;
      end_iso?: string;
      notes?: string;
      all_day?: boolean;
      timezone?: string;
      recurrence_rule?: string;
      reminder_minutes?: number;
    },
  ): Promise<{ ok: boolean; event: CustomCalendarEventItem }> {
    return requestJson(`/api/ops/calendar/events/${encodeURIComponent(eventId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  deleteCalendarEvent(
    eventId: string,
    payload: { expected_revision: number; occurrence_start?: string },
  ): Promise<{ ok: boolean; deleted?: boolean; cancelled_occurrence?: boolean }> {
    return requestJson(`/api/ops/calendar/events/${encodeURIComponent(eventId)}`, {
      method: "DELETE",
      body: JSON.stringify(payload),
    });
  },

  createCalendarFeedToken(): Promise<{ ok: boolean; token: string }> {
    return requestJson("/api/ops/calendar/feed-token", { method: "POST" });
  },

  revokeCalendarFeedToken(): Promise<{ ok: boolean; revoked: boolean }> {
    return requestJson("/api/ops/calendar/feed-token", { method: "DELETE" });
  },

  fetchGoogleCalendars(accountKey: string): Promise<{
    ok: boolean;
    error?: string;
    calendars: import("@/types/nexus").GoogleCalendarRecord[];
  }> {
    return requestJson(`/api/google/calendar/${encodeURIComponent(accountKey)}/calendars`, {}, true);
  },

  saveGoogleCalendarSelection(accountKey: string, calendarIds: string[]): Promise<{ ok: boolean; error?: string }> {
    return requestJson(`/api/google/calendar/${encodeURIComponent(accountKey)}/selection`, {
      method: "PUT",
      body: JSON.stringify({ calendar_ids: calendarIds }),
    });
  },

  syncGoogleCalendars(accountKey: string): Promise<{
    ok: boolean;
    error?: string;
    synced: number;
    calendar_count?: number;
    full_resync_count?: number;
  }> {
    return requestJson(`/api/google/calendar/${encodeURIComponent(accountKey)}/sync`, { method: "POST" });
  },

  fetchGmailDigest(limit = 8): Promise<GmailDigestResponse> {
    return requestJson<GmailDigestResponse>(`/api/ops/gmail/digest?limit=${limit}`);
  },

  fetchGithubActivity(username = "halfthew0rldaway", force = false): Promise<GithubActivityResponse> {
    return requestJson<GithubActivityResponse>(
      `/api/ops/github/activity?username=${encodeURIComponent(username)}&force=${force ? "true" : "false"}`,
    );
  },

  generateMorningPodcast(send_to_telegram = true): Promise<MorningPodcastResponse> {
    return requestJson<MorningPodcastResponse>("/api/ops/briefing/podcast", {
      method: "POST",
      body: JSON.stringify({ send_to_telegram }),
    });
  },

  digestWatchLaterUrl(url: string, send_to_telegram = false): Promise<UrlDigestResponse> {
    return requestJson<UrlDigestResponse>("/api/ops/digest/url", {
      method: "POST",
      body: JSON.stringify({ url, send_to_telegram }),
    });
  },

  fetchUniversalClipboard(): Promise<UniversalClipboardResponse> {
    return requestJson<UniversalClipboardResponse>("/api/ops/clipboard");
  },

  setUniversalClipboard(text: string, device = "web"): Promise<UniversalClipboardResponse> {
    return requestJson<UniversalClipboardResponse>("/api/ops/clipboard", {
      method: "POST",
      body: JSON.stringify({ text, device }),
    });
  },

  runRemoteMacro(
    macroId: "coding_mode" | "health_sweep" | "kulon_fresh" | "lock_pc" | "sleep_pc",
  ): Promise<{ ok: boolean; macro: string; summary: string }> {
    return requestJson(`/api/ops/macros/${encodeURIComponent(macroId)}`, { method: "POST" });
  },

  runDeepResearch(topic: string): Promise<DeepResearchResponse> {
    return requestJson<DeepResearchResponse>("/api/ops/research/deep", {
      method: "POST",
      body: JSON.stringify({ topic }),
    });
  },

  generateWeeklyWrapped(send_to_telegram = true): Promise<WeeklyWrappedResponse> {
    return requestJson<WeeklyWrappedResponse>("/api/ops/wrapped/weekly", {
      method: "POST",
      body: JSON.stringify({ send_to_telegram }),
    });
  },

  // ── Unified Web Intelligence & Caching ─────────────────────────────────
  fetchWebCacheStats(): Promise<import("@/types/nexus").WebCacheStatsResponse> {
    return requestJson("/api/web/cache/stats");
  },

  runUnifiedWebResearch(payload: {
    topic: string;
    category?: string;
    max_queries?: number;
    max_pages?: number;
  }): Promise<import("@/types/nexus").WebResearchResponse> {
    return requestJson("/api/web/research", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  fetchChatUsage(
    threadId?: string,
  ): Promise<import("@/types/nexus").ChatUsageSummaryResponse> {
    const qs = threadId ? `?thread_id=${encodeURIComponent(threadId)}` : "";
    return requestJson(`/api/chat/usage${qs}`);
  },

  // ── Unified Capabilities & Plugins Manager ─────────────────────────────
  fetchCapabilitiesRegistry(
    refresh = false,
  ): Promise<import("@/types/nexus").CapabilitiesRegistryResponse> {
    return requestJson(
      `/api/capabilities/registry${refresh ? "?refresh=true" : ""}`,
    );
  },

  setOpenClawPluginAuthorization(
    pluginId: string,
    authorized: boolean,
  ): Promise<{ ok: boolean; plugin_id: string; authorized: boolean; error?: string; detail?: string }> {
    return requestJson(
      `/api/openclaw/plugins/${encodeURIComponent(pluginId)}/authorization`,
      {
        method: "POST",
        body: JSON.stringify({ authorized }),
      },
    );
  },

  setOpenClawPluginEnabled(
    pluginId: string,
    enabled: boolean,
  ): Promise<{ ok: boolean; plugin_id: string; enabled: boolean; error?: string; detail?: string }> {
    return requestJson(
      `/api/openclaw/plugins/${encodeURIComponent(pluginId)}/enabled`,
      {
        method: "POST",
        body: JSON.stringify({ enabled }),
      },
    );
  },

  setCapabilityDisabled(
    capabilityId: string,
    disabled: boolean,
  ): Promise<{ ok: boolean; capability_id: string; disabled: boolean }> {
    return requestJson("/api/capabilities/disable", {
      method: "POST",
      body: JSON.stringify({ capability_id: capabilityId, disabled }),
    });
  },

  verifyCapability(
    capabilityId: string,
  ): Promise<{ ok: boolean; latency_ms?: number; detail?: string; text?: string; error?: string }> {
    return requestJson("/api/capabilities/verify", {
      method: "POST",
      body: JSON.stringify({ capability_id: capabilityId }),
    });
  },

  // ── Evidence-Based AI Landscape & Benchmarks ───────────────────────────
  fetchAiLandscape(params?: {
    entity_type?: "model" | "agent";
    benchmark_id?: string;
    view?: string;
    open_weight_only?: boolean;
    independent_only?: boolean;
    q?: string;
    sort_by?: string;
    limit?: number;
  }): Promise<import("@/types/nexus").AiLandscapeResponse> {
    const sp = new URLSearchParams();
    if (params?.entity_type) sp.set("entity_type", params.entity_type);
    if (params?.benchmark_id) sp.set("benchmark_id", params.benchmark_id);
    if (params?.view) sp.set("view", params.view);
    if (params?.open_weight_only) sp.set("open_weight_only", "true");
    if (params?.independent_only) sp.set("independent_only", "true");
    if (params?.q) sp.set("q", params.q);
    if (params?.sort_by) sp.set("sort_by", params.sort_by);
    if (params?.limit) sp.set("limit", String(params.limit));
    const qs = sp.toString();
    return requestJson(`/api/intel/ai-landscape${qs ? `?${qs}` : ""}`);
  },

  refreshAiLandscape(): Promise<{ ok: boolean; refreshed_at?: string; results?: Record<string, string> }> {
    return requestJson("/api/intel/ai-landscape/refresh", { method: "POST" });
  },

  // ── Multi-Account Google Drive & Workspace ─────────────────────────────
  fetchGoogleAccounts(): Promise<import("@/types/nexus").GoogleAccountsResponse> {
    return requestJson("/api/google/accounts", {}, true);
  },

  startGoogleOAuth(
    accountKey: string,
    includeWriteScope = false,
    options?: { includeGmailScope?: boolean; includeCalendarScope?: boolean; includeCalendarWriteScope?: boolean; includeClassroomScope?: boolean },
  ): Promise<{ ok: boolean; authorization_url?: string; error?: string; detail?: string; setup_steps?: string[] }> {
    return requestJson("/api/google/oauth/start", {
      method: "POST",
      body: JSON.stringify({
        account_key: accountKey,
        include_write_scope: includeWriteScope,
        include_gmail_scope: Boolean(options?.includeGmailScope),
        include_calendar_scope: Boolean(options?.includeCalendarScope),
        include_calendar_write_scope: Boolean(options?.includeCalendarWriteScope),
        include_classroom_scope: Boolean(options?.includeClassroomScope),
      }),
    });
  },

  refreshGoogleQuota(accountKey: string): Promise<{ ok: boolean; storage_used_bytes?: number | null; storage_limit_bytes?: number | null; error?: string }> {
    return requestJson(`/api/google/accounts/${encodeURIComponent(accountKey)}/refresh-quota`, {
      method: "POST",
    });
  },

  updateGoogleAccountSettings(
    accountKey: string,
    payload: { label?: string; indexing_enabled?: boolean; auto_sync_enabled?: boolean; indexing_paused?: boolean },
  ): Promise<{ ok: boolean }> {
    return requestJson(`/api/google/accounts/${encodeURIComponent(accountKey)}/settings`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  disconnectGoogleAccount(accountKey: string): Promise<{ ok: boolean; purged_indexed_docs?: number }> {
    return requestJson(`/api/google/accounts/${encodeURIComponent(accountKey)}/disconnect`, {
      method: "POST",
    });
  },

  fetchGoogleDriveFiles(
    accountKey: string,
    params?: {
      folder_id?: string;
      q?: string;
      recent?: boolean;
      shared_with_me?: boolean;
      starred?: boolean;
      mime_filter?: string;
      page_token?: string;
      page_size?: number;
      order_by?: string;
    },
  ): Promise<{ ok: boolean; files: import("@/types/nexus").GoogleDriveFileItem[]; next_page_token?: string | null; error?: string }> {
    const sp = new URLSearchParams();
    if (params?.folder_id) sp.set("folder_id", params.folder_id);
    if (params?.q) sp.set("q", params.q);
    if (params?.recent) sp.set("recent", "true");
    if (params?.shared_with_me) sp.set("shared_with_me", "true");
    if (params?.starred) sp.set("starred", "true");
    if (params?.mime_filter) sp.set("mime_filter", params.mime_filter);
    if (params?.page_token) sp.set("page_token", params.page_token);
    if (params?.page_size) sp.set("page_size", String(params.page_size));
    if (params?.order_by) sp.set("order_by", params.order_by);
    const qs = sp.toString();
    return requestJson(`/api/google/drive/${encodeURIComponent(accountKey)}/files${qs ? `?${qs}` : ""}`, {}, true);
  },

  previewGoogleDriveFile(
    accountKey: string,
    fileId: string,
  ): Promise<{ ok: boolean; name?: string; preview?: string; truncated?: boolean; web_view_link?: string; error?: string }> {
    return requestJson(
      `/api/google/drive/${encodeURIComponent(accountKey)}/files/${encodeURIComponent(fileId)}/preview`, {}, true);
  },

  previewGoogleDriveFileRich(
    accountKey: string,
    fileId: string,
  ): Promise<import("@/types/nexus").GoogleRichPreviewResponse> {
    return requestJson(
      `/api/google/drive/${encodeURIComponent(accountKey)}/files/${encodeURIComponent(fileId)}/preview-rich`, {}, true);
  },

  downloadGoogleDriveFile(accountKey: string, fileId: string, office = false) {
    const path = "/api/google/drive/" + encodeURIComponent(accountKey) + "/files/" + encodeURIComponent(fileId);
    return requestArtifactBlob(path + "/download" + (office ? "?export=office" : ""));
  },

  fetchGoogleFolderStats(
    accountKey: string,
    folderId: string,
    recursive = false,
  ): Promise<import("@/types/nexus").GoogleFolderStatsResponse> {
    return requestJson(
      `/api/google/drive/${encodeURIComponent(accountKey)}/folders/${encodeURIComponent(folderId)}/stats?recursive=${recursive ? "true" : "false"}`, {}, true);
  },

  starGoogleDriveFile(
    accountKey: string,
    fileId: string,
    starred: boolean,
  ): Promise<{ ok: boolean; error?: string; detail?: string }> {
    return requestJson(`/api/google/drive/${encodeURIComponent(accountKey)}/files/${encodeURIComponent(fileId)}/star`, {
      method: "PATCH",
      body: JSON.stringify({ starred }),
    });
  },

  copyGoogleDriveFile(
    accountKey: string,
    fileId: string,
    payload?: { name?: string; parent_id?: string },
  ): Promise<{ ok: boolean; error?: string; detail?: string }> {
    return requestJson(`/api/google/drive/${encodeURIComponent(accountKey)}/files/${encodeURIComponent(fileId)}/copy`, {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    });
  },

  trashGoogleDriveFile(
    accountKey: string,
    fileId: string,
    trashed = true,
  ): Promise<{ ok: boolean; reversible?: boolean; error?: string; detail?: string }> {
    return requestJson(`/api/google/drive/${encodeURIComponent(accountKey)}/files/${encodeURIComponent(fileId)}/trash`, {
      method: "PATCH",
      body: JSON.stringify({ trashed }),
    });
  },

  readGoogleDoc(
    accountKey: string,
    documentId: string,
  ): Promise<{ ok: boolean; title?: string; content?: string; headings?: string[]; truncated?: boolean; web_view_link?: string; error?: string }> {
    return requestJson(`/api/google/docs/${encodeURIComponent(accountKey)}/${encodeURIComponent(documentId)}`, {}, true);
  },

  searchGoogleGmail(
    accountKey: string,
    q = "newer_than:14d",
    limit = 10,
  ): Promise<{ ok: boolean; messages: Array<{ id: string; subject: string; from: string; date: string; snippet: string; url: string }>; error?: string }> {
    const sp = new URLSearchParams({ q, limit: String(limit) });
    return requestJson(`/api/google/gmail/${encodeURIComponent(accountKey)}/messages?${sp.toString()}`, {}, true);
  },

  readGoogleGmailMessage(
    accountKey: string,
    messageId: string,
  ): Promise<{ ok: boolean; subject?: string; from?: string; date?: string; body?: string; meet_links?: string[]; attachments?: string[]; url?: string; error?: string }> {
    return requestJson(`/api/google/gmail/${encodeURIComponent(accountKey)}/messages/${encodeURIComponent(messageId)}`, {}, true);
  },

  createGoogleDriveFolder(
    accountKey: string,
    name: string,
    parentId = "root",
  ): Promise<{ ok: boolean; error?: string; detail?: string }> {
    return requestJson(`/api/google/drive/${encodeURIComponent(accountKey)}/folders`, {
      method: "POST",
      body: JSON.stringify({ name, parent_id: parentId }),
    });
  },

  renameGoogleDriveFile(
    accountKey: string,
    fileId: string,
    name: string,
  ): Promise<{ ok: boolean; error?: string; detail?: string }> {
    return requestJson(`/api/google/drive/${encodeURIComponent(accountKey)}/files/${encodeURIComponent(fileId)}/rename`, {
      method: "PATCH",
      body: JSON.stringify({ name }),
    });
  },

  createGoogleDoc(
    accountKey: string,
    payload: { title: string; content: string; folder_id?: string; overwrite?: boolean },
  ): Promise<{ ok: boolean; file?: { id: string; name: string; web_view_link?: string }; error?: string; detail?: string }> {
    return requestJson(`/api/google/docs/${encodeURIComponent(accountKey)}`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async uploadGoogleDriveFile(
    accountKey: string,
    file: File,
    folderId = "root",
    overwrite = false,
  ): Promise<{ ok: boolean; file?: { id: string; name: string; web_view_link?: string }; error?: string; detail?: string }> {
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let binary = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    const data_base64 = btoa(binary);
    return requestJson(`/api/google/drive/${encodeURIComponent(accountKey)}/upload`, {
      method: "POST",
      body: JSON.stringify({
        file_name: file.name,
        mime_type: file.type || "application/octet-stream",
        data_base64,
        folder_id: folderId,
        overwrite,
      }),
    });
  },

  uploadArtifactToDrive(accountKey: string, artifactId: string) {
    return requestJson<{ ok: boolean; error?: string; detail?: string }>(
      "/api/google/drive/" + encodeURIComponent(accountKey) + "/upload-artifact",
      { method: "POST", body: JSON.stringify({ artifact_id: artifactId }) },
    );
  },

  fetchGoogleIndex(accountKey?: string): Promise<{
    ok: boolean;
    selections: Array<{ account_key: string; target_id: string; target_kind: string; name: string; include_subfolders: number; enabled: number }>;
    indexed_docs: import("@/types/nexus").GoogleIndexedDocItem[];
  }> {
    const qs = accountKey ? `?account_key=${encodeURIComponent(accountKey)}` : "";
    return requestJson(`/api/google/index${qs}`, {}, true);
  },

  setGoogleIndexSelection(payload: {
    account_key: string;
    target_id: string;
    target_kind: "file" | "folder";
    name: string;
    include_subfolders?: boolean;
    enabled: boolean;
  }): Promise<{ ok: boolean }> {
    return requestJson("/api/google/index/selection", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  syncGoogleIndex(accountKey: string): Promise<{ ok: boolean; indexed?: number; skipped?: number; errors?: string[]; error?: string; detail?: string }> {
    return requestJson(`/api/google/index/${encodeURIComponent(accountKey)}/sync`, { method: "POST" });
  },

  removeGoogleIndexedDoc(accountKey: string, fileId: string): Promise<{ ok: boolean; removed: boolean }> {
    return requestJson(
      `/api/google/index/${encodeURIComponent(accountKey)}/docs/${encodeURIComponent(fileId)}`,
      { method: "DELETE" },
    );
  },

  searchGoogleKnowledge(
    q: string,
    accountKey?: string,
  ): Promise<{
    ok: boolean;
    results: Array<{
      doc_key: string;
      account_key: string;
      namespace: string;
      file_name: string;
      section_ref: string;
      excerpt: string;
      source_url: string;
    }>;
  }> {
    const sp = new URLSearchParams({ q });
    if (accountKey) sp.set("account_key", accountKey);
    return requestJson(`/api/google/knowledge/search?${sp.toString()}`, {}, true);
  },

  fetchGoogleCollegeOverview(gmailQ = "newer_than:14d"): Promise<import("@/types/nexus").GoogleCollegeOverviewResponse> {
    return requestJson(`/api/google/college/overview?gmail_q=${encodeURIComponent(gmailQ)}`, {}, true);
  },

  // ── Encrypted Credentials Vault ─────────────────────────────────────────
  fetchVaultStatus(): Promise<import("@/types/nexus").VaultStatusResponse> {
    return requestJson("/api/vault/status", {}, true);
  },

  fetchVaultItems(params?: {
    q?: string;
    category?: string;
    environment?: string;
    trash?: boolean;
    pinned?: boolean;
  }): Promise<{ items: import("@/types/nexus").VaultItemMetadata[]; total: number }> {
    const sp = new URLSearchParams();
    if (params?.q) sp.set("q", params.q);
    if (params?.category && params.category !== "all") sp.set("category", params.category);
    if (params?.environment && params.environment !== "all") sp.set("environment", params.environment);
    if (params?.trash) sp.set("trash", "true");
    if (params?.pinned) sp.set("pinned", "true");
    const qs = sp.toString();
    return requestJson(`/api/vault/items${qs ? `?${qs}` : ""}`, {}, true);
  },

  createVaultItem(payload: Record<string, unknown>): Promise<{ ok: boolean; item: import("@/types/nexus").VaultItemMetadata }> {
    return requestJson("/api/vault/items", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  updateVaultItem(
    itemId: string,
    payload: Record<string, unknown>,
  ): Promise<{ ok: boolean; item: import("@/types/nexus").VaultItemMetadata }> {
    return requestJson(`/api/vault/items/${encodeURIComponent(itemId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  revealVaultItem(itemId: string): Promise<import("@/types/nexus").VaultRevealResponse> {
    return requestJson(`/api/vault/items/${encodeURIComponent(itemId)}/reveal`, {
      method: "POST",
    });
  },

  revealVaultHistory(
    itemId: string,
    versionId: number,
  ): Promise<{ id: string; version_id: number; created_at: string; secrets: import("@/types/nexus").VaultSecretsPayload }> {
    return requestJson(
      `/api/vault/items/${encodeURIComponent(itemId)}/history/${versionId}/reveal`,
      { method: "POST" },
    );
  },

  deleteVaultItem(itemId: string, permanent = false): Promise<{ ok: boolean; id: string; purged: boolean }> {
    return requestJson(
      `/api/vault/items/${encodeURIComponent(itemId)}${permanent ? "?permanent=true" : ""}`,
      { method: "DELETE" },
    );
  },

  restoreVaultItem(itemId: string): Promise<{ ok: boolean; item: import("@/types/nexus").VaultItemMetadata }> {
    return requestJson(`/api/vault/items/${encodeURIComponent(itemId)}/restore`, {
      method: "POST",
    });
  },

  fetchVaultAudit(limit = 80): Promise<{ events: import("@/types/nexus").VaultAuditEvent[] }> {
    return requestJson(`/api/vault/audit?limit=${limit}`, {}, true);
  },

  generateVaultSecret(payload: {
    length?: number;
    mode?: "password" | "hex" | "urlsafe";
    include_symbols?: boolean;
  }): Promise<{ value: string; length: number; entropy_bits: number; strength: string }> {
    return requestJson("/api/vault/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  exportVaultBundle(passphrase: string): Promise<Record<string, unknown>> {
    return requestJson("/api/vault/export", {
      method: "POST",
      body: JSON.stringify({ passphrase }),
    });
  },

  importVaultBundle(bundle: Record<string, unknown>, passphrase: string): Promise<{ ok: boolean; imported: number }> {
    return requestJson("/api/vault/import", {
      method: "POST",
      body: JSON.stringify({ bundle, passphrase }),
    });
  },

  // ── AOI Beam (2-Way Chunked Transfer & Telegram Bridge) ─────────────────
  fetchBeamStatus(): Promise<import("@/types/nexus").BeamStatusResponse> {
    return requestJson("/api/beam/status", {}, true);
  },

  fetchBeamItems(params?: {
    q?: string;
    direction?: string;
    kind?: string;
    trash?: boolean;
  }): Promise<{ items: import("@/types/nexus").BeamItem[]; total: number }> {
    const sp = new URLSearchParams();
    if (params?.q) sp.set("q", params.q);
    if (params?.direction && params.direction !== "all") sp.set("direction", params.direction);
    if (params?.kind && params.kind !== "all") sp.set("kind", params.kind);
    if (params?.trash) sp.set("trash", "true");
    const qs = sp.toString();
    return requestJson(`/api/beam/items${qs ? `?${qs}` : ""}`, {}, true);
  },

  initBeamUpload(payload: {
    filename: string;
    total_size: number;
    mime_type?: string;
    caption?: string;
    ttl_preset?: string;
    send_to_telegram?: boolean;
    chunk_size?: number;
  }): Promise<{ upload_id: string; chunk_size: number; total_chunks: number; received_chunks: number[] }> {
    return requestJson("/api/beam/uploads/init", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async uploadBeamChunk(uploadId: string, index: number, chunk: Blob): Promise<{ received_count: number; total_chunks: number }> {
    const resp = await fetch(`/api/beam/uploads/${encodeURIComponent(uploadId)}/chunk?index=${index}`, {
      method: "PUT",
      credentials: "include",
      body: chunk,
    });
    if (!resp.ok) {
      throw new Error(`Chunk ${index} failed (HTTP ${resp.status})`);
    }
    return resp.json();
  },

  completeBeamUpload(uploadId: string): Promise<{ ok: boolean; item: import("@/types/nexus").BeamItem; telegram?: Record<string, unknown> | null }> {
    return requestJson(`/api/beam/uploads/${encodeURIComponent(uploadId)}/complete`, { method: "POST" });
  },

  createBeamSnippet(payload: {
    title?: string;
    text: string;
    rich_html?: string;
    content_format?: string;
    language?: string;
    send_to_telegram?: boolean;
    ttl_preset?: string;
  }): Promise<{ ok: boolean; item: import("@/types/nexus").BeamItem }> {
    return requestJson("/api/beam/snippet", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  sendBeamToTelegram(itemId: string): Promise<{ ok: boolean; status: string; detail?: string }> {
    return requestJson(`/api/beam/items/${encodeURIComponent(itemId)}/send-telegram`, { method: "POST" });
  },

  syncBeamFromTelegram(): Promise<{ ok: boolean; ingested: number }> {
    return requestJson("/api/beam/sync-telegram", { method: "POST" });
  },

  createBeamShare(
    itemId: string,
    payload: { hours?: number; max_downloads?: number },
  ): Promise<{ ok: boolean; token: string; url: string; expires_at: string; max_downloads: number }> {
    return requestJson(`/api/beam/items/${encodeURIComponent(itemId)}/share`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  revokeBeamShare(token: string): Promise<{ ok: boolean }> {
    return requestJson(`/api/beam/shares/${encodeURIComponent(token)}`, { method: "DELETE" });
  },

  patchBeamItem(itemId: string, payload: { pinned?: boolean; caption?: string }): Promise<{ ok: boolean; item: import("@/types/nexus").BeamItem }> {
    return requestJson(`/api/beam/items/${encodeURIComponent(itemId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  deleteBeamItem(itemId: string, permanent = false): Promise<{ ok: boolean; purged: boolean }> {
    return requestJson(`/api/beam/items/${encodeURIComponent(itemId)}${permanent ? "?permanent=true" : ""}`, {
      method: "DELETE",
    });
  },

  restoreBeamItem(itemId: string): Promise<{ ok: boolean; item: import("@/types/nexus").BeamItem }> {
    return requestJson(`/api/beam/items/${encodeURIComponent(itemId)}/restore`, { method: "POST" });
  },

  // ── Automation Hub (Fleet Radar, Watchers, Renewals, Kulon 24/7) ────────
  fetchHubOverview(probeKulon = false): Promise<import("@/types/nexus").HubOverviewResponse> {
    return requestJson(`/api/hub/overview${probeKulon ? "?probe_kulon=true" : ""}`, {}, true);
  },

  createHubWatcher(payload: {
    label: string;
    url: string;
    selector_keyword?: string;
    check_interval_min?: number;
    notify_telegram?: boolean;
  }): Promise<{ ok: boolean; watcher: import("@/types/nexus").WebWatcherItem }> {
    return requestJson("/api/hub/watchers", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  checkHubWatcher(watcherId: string): Promise<{ ok: boolean; changed: boolean; watcher: import("@/types/nexus").WebWatcherItem; error?: string }> {
    return requestJson(`/api/hub/watchers/${encodeURIComponent(watcherId)}/check`, { method: "POST" });
  },

  deleteHubWatcher(watcherId: string): Promise<{ ok: boolean }> {
    return requestJson(`/api/hub/watchers/${encodeURIComponent(watcherId)}`, { method: "DELETE" });
  },

  // ── Token Usage & Ops Control Center ────────────────────────────────────
  fetchControlOverview(days = 14): Promise<import("@/types/nexus").ControlOverviewResponse> {
    return requestJson(`/api/control/overview?days=${days}`, {}, true);
  },

  patchControlFeature(
    featureId: string,
    payload: {
      enabled?: boolean;
      schedule_enabled?: boolean;
      active_start_wib?: string;
      active_end_wib?: string;
      days_of_week?: string[];
      interval_minutes?: number;
      daily_token_cap?: number;
      paused_reason?: string;
    },
  ): Promise<{ ok: boolean; feature: import("@/types/nexus").ControlFeatureItem }> {
    return requestJson(`/api/control/features/${encodeURIComponent(featureId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  runControlFeatureNow(featureId: string): Promise<{ ok: boolean; feature: import("@/types/nexus").ControlFeatureItem; note: string }> {
    return requestJson(`/api/control/features/${encodeURIComponent(featureId)}/run`, { method: "POST" });
  },

  freezeAllBackground(): Promise<{ ok: boolean; paused: boolean; affected: string[] }> {
    return requestJson("/api/control/freeze-all", { method: "POST" });
  },

  resumeAllBackground(): Promise<{ ok: boolean; paused: boolean; affected: string[] }> {
    return requestJson("/api/control/resume-all", { method: "POST" });
  },

  fetchAwarenessOverview(): Promise<import("@/types/nexus").AwarenessOverviewResponse> {
    return requestJson("/api/awareness/overview", {});
  },

  refreshAwareness(trigger = "ui_manual_refresh"): Promise<import("@/types/nexus").AwarenessOverviewResponse> {
    return requestJson(`/api/awareness/refresh?trigger=${encodeURIComponent(trigger)}`, { method: "POST" });
  },

  webFetch(
    url: string,
    options?: { allowBrowserEscalation?: boolean; forceRefresh?: boolean; signal?: AbortSignal },
  ): Promise<{
    ok: boolean;
    url: string;
    final_url?: string;
    title?: string;
    text?: string;
    markdown?: string;
    domain?: string;
    author?: string;
    published_at?: string;
    status_code?: number;
    error?: string;
    blocked?: boolean;
  }> {
    return requestJson("/api/web/fetch", {
      method: "POST",
      body: JSON.stringify({
        url,
        force_refresh: options?.forceRefresh ?? false,
        allow_browser_escalation: options?.allowBrowserEscalation ?? true,
      }),
      signal: options?.signal,
    });
  },

  webSnapshot(
    url: string,
    options?: { fullPage?: boolean; signal?: AbortSignal },
  ): Promise<{
    ok: boolean;
    url: string;
    final_url?: string;
    title?: string;
    screenshot_data_url?: string;
    error?: string;
    blocked?: boolean;
  }> {
    return requestJson("/api/web/browse", {
      method: "POST",
      body: JSON.stringify({
        url,
        screenshot: true,
        full_page: options?.fullPage ?? false,
        prefer_static: true,
      }),
      signal: options?.signal,
    });
  },

  // ── Global Weather Intelligence Center ──────────────────────────────────
  fetchWeatherInspect(
    params: { lat?: number; lon?: number; location?: string; label?: string; refresh?: boolean },
    signal?: AbortSignal,
  ): Promise<import("@/types/nexus").WeatherInspectResponse> {
    const qs = new URLSearchParams();
    if (params.lat !== undefined && params.lon !== undefined) {
      qs.set("lat", String(params.lat));
      qs.set("lon", String(params.lon));
    } else if (params.location) {
      qs.set("location", params.location);
    }
    if (params.label) qs.set("label", params.label);
    if (params.refresh) qs.set("refresh", "true");
    return requestJson(`/api/weather/inspect?${qs.toString()}`, { signal });
  },

  searchWeatherLocations(
    query: string,
    limit = 8,
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; query: string; results: import("@/types/nexus").WeatherSearchLocation[] }> {
    return requestJson(
      `/api/weather/search?q=${encodeURIComponent(query)}&limit=${limit}`,
      { signal },
    );
  },

  fetchWeatherGrid(
    params: {
      north: number;
      south: number;
      east: number;
      west: number;
      offset?: number;
      size?: number;
      refresh?: boolean;
    },
    signal?: AbortSignal,
  ): Promise<import("@/types/nexus").WeatherGridResponse> {
    const qs = new URLSearchParams({
      north: params.north.toFixed(3),
      south: params.south.toFixed(3),
      east: params.east.toFixed(3),
      west: params.west.toFixed(3),
      offset: String(params.offset ?? 0),
      size: String(params.size ?? 6),
    });
    if (params.refresh) qs.set("refresh", "true");
    return requestJson(`/api/weather/grid?${qs.toString()}`, { signal });
  },

  fetchWeatherRadar(
    refresh = false,
    signal?: AbortSignal,
  ): Promise<import("@/types/nexus").WeatherRadarResponse> {
    return requestJson(`/api/weather/radar${refresh ? "?refresh=true" : ""}`, { signal });
  },

  fetchWeatherAlerts(
    locations: string[] = ["pekayon", "waluya"],
    refresh = false,
    signal?: AbortSignal,
  ): Promise<import("@/types/nexus").WeatherAlertsResponse> {
    const qs = new URLSearchParams({ locations: locations.join(",") });
    if (refresh) qs.set("refresh", "true");
    return requestJson(`/api/weather/alerts?${qs.toString()}`, { signal });
  },

  /* ── Unified Canonical Reminders (Phase A & B) ───────────────────────── */

  fetchReminders(
    params: {
      view?: import("@/types/nexus").ReminderViewFilter | "active";
      category?: string;
      priority?: string;
      channel?: string;
      task_id?: string;
      event_id?: string;
      q?: string;
      include_muted?: boolean;
      page?: number;
      page_size?: number;
    } = {},
    signal?: AbortSignal,
  ): Promise<import("@/types/nexus").ReminderListResponse> {
    const qs = new URLSearchParams();
    if (params.view) qs.set("view", params.view);
    if (params.category) qs.set("category", params.category);
    if (params.priority) qs.set("priority", params.priority);
    if (params.channel) qs.set("channel", params.channel);
    if (params.task_id) qs.set("task_id", params.task_id);
    if (params.event_id) qs.set("event_id", params.event_id);
    if (params.q) qs.set("q", params.q);
    if (params.include_muted !== undefined) qs.set("include_muted", String(params.include_muted));
    if (params.page) qs.set("page", String(params.page));
    if (params.page_size) qs.set("page_size", String(params.page_size));
    const query = qs.toString();
    return requestJson(`/api/reminders${query ? `?${query}` : ""}`, { signal }, true);
  },

  fetchReminderDetail(
    reminderId: string,
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; reminder: import("@/types/nexus").CanonicalReminder }> {
    return requestJson(
      `/api/reminders/${encodeURIComponent(reminderId)}?include_attempts=true&include_events=true`,
      { signal },
      true,
    );
  },

  createReminder(payload: {
    title: string;
    description?: string;
    scheduled_at?: string | number | null;
    scheduled_at_ms?: number | null;
    timezone?: string;
    offset_minutes?: number;
    task_id?: string | null;
    event_id?: string | null;
    reminder_type?: string;
    category?: string;
    priority?: import("@/types/nexus").ReminderPriority;
    rrule?: string | null;
    channels?: import("@/types/nexus").ReminderChannel[];
    escalation_policy?: import("@/types/nexus").ReminderEscalationStep[];
    allow_phone_call?: boolean;
    ack_required?: boolean;
    draft?: boolean;
    source_interface?: string;
    idempotency_key?: string;
  }): Promise<{ ok: boolean; deduplicated?: boolean; reminder: import("@/types/nexus").CanonicalReminder }> {
    return requestJson(
      "/api/reminders",
      {
        method: "POST",
        body: JSON.stringify({ source_interface: "web", ...payload }),
      },
      true,
    );
  },

  async updateReminder(
    reminderId: string,
    patch: Record<string, unknown> & { expected_revision?: number; source_interface?: string },
  ): Promise<
    | { ok: true; conflict: false; reminder: import("@/types/nexus").CanonicalReminder }
    | { ok: false; conflict: true; detail: string; current: import("@/types/nexus").CanonicalReminder }
  > {
    const response = await fetch(`/api/reminders/${encodeURIComponent(reminderId)}`, {
      method: "PATCH",
      headers: buildHeaders("PATCH", true, true),
      credentials: "same-origin",
      body: JSON.stringify({ source_interface: "web", ...patch }),
    });
    if (response.status === 409) {
      const body = (await response.json()) as {
        detail?: string;
        current: import("@/types/nexus").CanonicalReminder;
      };
      return {
        ok: false,
        conflict: true,
        detail: body.detail ?? "Revision conflict",
        current: body.current,
      };
    }
    await ensureOk(response);
    const data = (await response.json()) as { ok: boolean; reminder: import("@/types/nexus").CanonicalReminder };
    return { ok: true, conflict: false, reminder: data.reminder };
  },

  async ackReminder(
    reminderId: string,
    via = "web",
    opts: { expected_revision?: number; idempotency_key?: string } = {},
  ): Promise<{ ok: boolean; reminder: import("@/types/nexus").CanonicalReminder; cancelled_jobs: number; already_resolved?: boolean }> {
    const response = await fetch(`/api/reminders/${encodeURIComponent(reminderId)}/ack`, {
      method: "POST",
      headers: buildHeaders("POST", true, true),
      credentials: "same-origin",
      body: JSON.stringify({ via, ...opts }),
    });
    if (response.status === 409) {
      const body = (await response.json()) as { detail?: string; current: import("@/types/nexus").CanonicalReminder };
      const err = new Error(body.detail ?? "Reminder was updated on another device.") as Error & {
        status: number;
        current: import("@/types/nexus").CanonicalReminder;
      };
      err.status = 409;
      err.current = body.current;
      throw err;
    }
    await ensureOk(response);
    return (await response.json()) as { ok: boolean; reminder: import("@/types/nexus").CanonicalReminder; cancelled_jobs: number; already_resolved?: boolean };
  },

  async dismissReminder(
    reminderId: string,
    opts: { via?: string; expected_revision?: number; idempotency_key?: string } = {},
  ): Promise<{ ok: boolean; reminder: import("@/types/nexus").CanonicalReminder; cancelled_jobs?: number }> {
    const response = await fetch(`/api/reminders/${encodeURIComponent(reminderId)}/dismiss`, {
      method: "POST",
      headers: buildHeaders("POST", true, true),
      credentials: "same-origin",
      body: JSON.stringify({ via: opts.via ?? "web", expected_revision: opts.expected_revision, idempotency_key: opts.idempotency_key }),
    });
    if (response.status === 409) {
      const body = (await response.json()) as { detail?: string; current: import("@/types/nexus").CanonicalReminder };
      const err = new Error(body.detail ?? "Reminder was updated on another device.") as Error & {
        status: number;
        current: import("@/types/nexus").CanonicalReminder;
      };
      err.status = 409;
      err.current = body.current;
      throw err;
    }
    await ensureOk(response);
    return (await response.json()) as { ok: boolean; reminder: import("@/types/nexus").CanonicalReminder; cancelled_jobs?: number };
  },

  async snoozeReminder(
    reminderId: string,
    opts: {
      minutes?: number;
      until_ms?: number;
      until_iso?: string;
      source_interface?: string;
      expected_revision?: number;
      idempotency_key?: string;
    } = {},
  ): Promise<{ ok: boolean; reminder: import("@/types/nexus").CanonicalReminder }> {
    const response = await fetch(`/api/reminders/${encodeURIComponent(reminderId)}/snooze`, {
      method: "POST",
      headers: buildHeaders("POST", true, true),
      credentials: "same-origin",
      body: JSON.stringify({ source_interface: "web", ...opts }),
    });
    if (response.status === 409) {
      const body = (await response.json()) as { detail?: string; current: import("@/types/nexus").CanonicalReminder };
      const err = new Error(body.detail ?? "Reminder was updated on another device.") as Error & {
        status: number;
        current: import("@/types/nexus").CanonicalReminder;
      };
      err.status = 409;
      err.current = body.current;
      throw err;
    }
    await ensureOk(response);
    return (await response.json()) as { ok: boolean; reminder: import("@/types/nexus").CanonicalReminder };
  },

  async completeReminder(
    reminderId: string,
    opts: {
      sync_task?: boolean;
      source_interface?: string;
      expected_revision?: number;
      idempotency_key?: string;
    } = {},
  ): Promise<{ ok: boolean; reminder: import("@/types/nexus").CanonicalReminder; next_occurrence_ms?: number | null; already_resolved?: boolean }> {
    const response = await fetch(`/api/reminders/${encodeURIComponent(reminderId)}/complete`, {
      method: "POST",
      headers: buildHeaders("POST", true, true),
      credentials: "same-origin",
      body: JSON.stringify({ source_interface: "web", ...opts }),
    });
    if (response.status === 409) {
      const body = (await response.json()) as { detail?: string; current: import("@/types/nexus").CanonicalReminder };
      const err = new Error(body.detail ?? "Reminder was updated on another device.") as Error & {
        status: number;
        current: import("@/types/nexus").CanonicalReminder;
      };
      err.status = 409;
      err.current = body.current;
      throw err;
    }
    await ensureOk(response);
    return (await response.json()) as { ok: boolean; reminder: import("@/types/nexus").CanonicalReminder; next_occurrence_ms?: number | null; already_resolved?: boolean };
  },

  async cancelReminder(
    reminderId: string,
    opts: {
      scope?: "series" | "future" | "single";
      occurrence_date?: string;
      source_interface?: string;
      expected_revision?: number;
      idempotency_key?: string;
    } = {},
  ): Promise<{ ok: boolean; reminder: import("@/types/nexus").CanonicalReminder; already_resolved?: boolean }> {
    const response = await fetch(`/api/reminders/${encodeURIComponent(reminderId)}/cancel`, {
      method: "POST",
      headers: buildHeaders("POST", true, true),
      credentials: "same-origin",
      body: JSON.stringify({ source_interface: "web", ...opts }),
    });
    if (response.status === 409) {
      const body = (await response.json()) as { detail?: string; current: import("@/types/nexus").CanonicalReminder };
      const err = new Error(body.detail ?? "Reminder was updated on another device.") as Error & {
        status: number;
        current: import("@/types/nexus").CanonicalReminder;
      };
      err.status = 409;
      err.current = body.current;
      throw err;
    }
    await ensureOk(response);
    return (await response.json()) as { ok: boolean; reminder: import("@/types/nexus").CanonicalReminder; already_resolved?: boolean };
  },

  manageReminderRecurrence(
    reminderId: string,
    payload: { action: "pause" | "resume" | "skip_next" | "modify_future"; rrule?: string; skip_date?: string; source_interface?: string },
  ): Promise<{ ok: boolean; reminder: import("@/types/nexus").CanonicalReminder }> {
    return requestJson(
      `/api/reminders/${encodeURIComponent(reminderId)}/recurrence`,
      { method: "POST", body: JSON.stringify({ source_interface: "web", ...payload }) },
      true,
    );
  },

  retryReminderDelivery(
    reminderId: string,
  ): Promise<{ ok: boolean; reminder: import("@/types/nexus").CanonicalReminder }> {
    return requestJson(`/api/reminders/${encodeURIComponent(reminderId)}/retry`, { method: "POST" }, true);
  },

  bulkReminderAction(payload: {
    reminder_ids: string[];
    action: "ack" | "dismiss" | "snooze" | "complete" | "cancel";
    minutes?: number;
    source_interface?: string;
  }): Promise<{ ok: boolean; succeeded: number; total: number }> {
    return requestJson(
      "/api/reminders/bulk",
      { method: "POST", body: JSON.stringify({ source_interface: "web", ...payload }) },
      true,
    );
  },

  fetchReminderSettings(
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; settings: import("@/types/nexus").ReminderSettings }> {
    return requestJson("/api/reminders/settings", { signal }, true);
  },

  patchReminderSettings(
    patch: Partial<import("@/types/nexus").ReminderSettings> & { source_interface?: string },
  ): Promise<{ ok: boolean; settings: import("@/types/nexus").ReminderSettings }> {
    return requestJson(
      "/api/reminders/settings",
      { method: "PATCH", body: JSON.stringify({ source_interface: "web", ...patch }) },
      true,
    );
  },

  fetchReminderCategories(
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; categories: import("@/types/nexus").ReminderCategorySpec[] }> {
    return requestJson("/api/reminders/categories", { signal }, true);
  },

  fetchReminderDiagnostics(
    signal?: AbortSignal,
  ): Promise<import("@/types/nexus").ReminderDiagnostics> {
    return requestJson("/api/reminders/diagnostics", { signal }, true);
  },

  requeueReminderDeadLetter(dlqId: string): Promise<{ ok: boolean; job?: Record<string, unknown> }> {
    return requestJson(`/api/reminders/dlq/${encodeURIComponent(dlqId)}/requeue`, { method: "POST" }, true);
  },

  parseReminderNL(payload: {
    text: string;
    thread_id?: string;
    timezone?: string;
    source_interface?: string;
    execute?: boolean;
  }): Promise<import("@/types/nexus").ReminderParseNLResponse> {
    return requestJson(
      "/api/reminders/parse-nl",
      { method: "POST", body: JSON.stringify({ source_interface: "web", ...payload }) },
      true,
    );
  },

  previewReminderEscalation(payload: {
    scheduled_at?: string | number | null;
    scheduled_at_ms?: number | null;
    timezone?: string;
    escalation_policy: import("@/types/nexus").ReminderEscalationStep[];
    allow_phone_call?: boolean;
    priority?: import("@/types/nexus").ReminderPriority;
    category?: string;
  }): Promise<import("@/types/nexus").ReminderEscalationPreviewResponse> {
    return requestJson(
      "/api/reminders/escalation-preview",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  },

  fetchPhoneRingStatus(
    signal?: AbortSignal,
  ): Promise<import("@/types/nexus").PhoneRingStatusResponse> {
    return requestJson("/api/reminders/phone/status", { signal }, true);
  },

  startPhoneVerification(payload: {
    phone_number: string;
    consent_confirmed: boolean;
  }): Promise<import("@/types/nexus").PhoneVerifyStartResponse> {
    return requestJson(
      "/api/reminders/phone/verify/start",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  },

  confirmPhoneVerification(payload: {
    verification_id: string;
    code: string;
  }): Promise<import("@/types/nexus").PhoneVerifyConfirmResponse> {
    return requestJson(
      "/api/reminders/phone/verify/confirm",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  },

  revokeVerifiedPhone(): Promise<{ ok: boolean; phone_verified: boolean; phone_call_enabled: boolean }> {
    return requestJson("/api/reminders/phone/revoke", { method: "POST" }, true);
  },

  triggerPhoneTestRing(
    ringDurationSec?: number,
  ): Promise<import("@/types/nexus").PhoneTestRingResponse> {
    return requestJson(
      "/api/reminders/phone/test-ring",
      { method: "POST", body: JSON.stringify(ringDurationSec ? { ring_duration_sec: ringDurationSec } : {}) },
      true,
    );
  },

  fetchReminderEventsSince(
    sinceSeq: number,
    limit = 100,
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; events: import("@/types/nexus").ReminderSyncEvent[]; latest_seq: number }> {
    return requestJson(
      `/api/reminders/events?since_seq=${Math.max(0, Math.floor(sinceSeq))}&limit=${limit}`,
      { signal },
      true,
    );
  },

  async streamReminderEvents(
    options: {
      sinceSeq?: number;
      signal?: AbortSignal;
      onEvent: (eventName: string, data: Record<string, unknown>) => void;
    },
  ): Promise<void> {
    const seq = Math.max(0, Math.floor(options.sinceSeq ?? 0));
    const headers = buildHeaders("GET", false, true);
    headers.set("Accept", "text/event-stream");
    if (seq > 0) {
      headers.set("Last-Event-ID", String(seq));
    }
    const response = await fetch(`/api/reminders/stream?since_seq=${seq}&client=web`, {
      method: "GET",
      headers,
      credentials: "same-origin",
      signal: options.signal,
    });
    await ensureOk(response);
    await parseSseStream<Record<string, unknown>>(response, options.onEvent);
  },

  // ── Next-Generation Reminder Intelligence (Phases N1–N6) ────────────────

  fetchCommuteProfiles(
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; profiles: import("@/types/nexus").CommuteProfile[] }> {
    return requestJson("/api/reminders/commute-profiles", { signal }, true);
  },

  upsertCommuteProfile(
    payload: Partial<import("@/types/nexus").CommuteProfile> & {
      label: string;
      destination_key: string;
      destination_label: string;
    },
  ): Promise<{ ok: boolean; profile: import("@/types/nexus").CommuteProfile }> {
    return requestJson("/api/reminders/commute-profiles", { method: "POST", body: JSON.stringify(payload) }, true);
  },

  deleteCommuteProfile(profileId: string): Promise<{ ok: boolean; deleted: boolean }> {
    return requestJson(`/api/reminders/commute-profiles/${encodeURIComponent(profileId)}`, { method: "DELETE" }, true);
  },

  fetchReminderConditions(
    status?: string,
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; rules: import("@/types/nexus").ReminderConditionRule[] }> {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return requestJson(`/api/reminders/conditions${qs}`, { signal }, true);
  },

  createReminderCondition(payload: {
    title: string;
    trigger_type: import("@/types/nexus").ReminderConditionRule["trigger_type"];
    condition_config?: Record<string, unknown>;
    task_id?: string | null;
    eval_interval_sec?: number;
    cooldown_sec?: number;
    max_fires?: number;
    ttl_hours?: number;
  }): Promise<{ ok: boolean; rule: import("@/types/nexus").ReminderConditionRule }> {
    return requestJson("/api/reminders/conditions", { method: "POST", body: JSON.stringify(payload) }, true);
  },

  patchReminderCondition(
    ruleId: string,
    patch: Partial<import("@/types/nexus").ReminderConditionRule>,
  ): Promise<{ ok: boolean; rule: import("@/types/nexus").ReminderConditionRule }> {
    return requestJson(
      `/api/reminders/conditions/${encodeURIComponent(ruleId)}`,
      { method: "PATCH", body: JSON.stringify(patch) },
      true,
    );
  },

  deleteReminderCondition(ruleId: string): Promise<{ ok: boolean; deleted: boolean }> {
    return requestJson(`/api/reminders/conditions/${encodeURIComponent(ruleId)}`, { method: "DELETE" }, true);
  },

  evaluateReminderConditionsNow(): Promise<{ ok: boolean; evaluated: number; triggered: number; degraded_fallbacks: number }> {
    return requestJson("/api/reminders/conditions/evaluate", { method: "POST" }, true);
  },

  fetchConditionEvaluations(
    ruleId: string,
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; evaluations: import("@/types/nexus").ReminderConditionEvaluation[] }> {
    return requestJson(`/api/reminders/conditions/${encodeURIComponent(ruleId)}/evaluations`, { signal }, true);
  },

  fetchReminderDependencies(
    reminderId: string,
    signal?: AbortSignal,
  ): Promise<import("@/types/nexus").ReminderBlockingStatus> {
    return requestJson(`/api/reminders/${encodeURIComponent(reminderId)}/dependencies`, { signal }, true);
  },

  addReminderDependency(
    reminderId: string,
    payload: { depends_on_type?: string; depends_on_id: string; relation_type?: string; note?: string },
  ): Promise<{ ok: boolean; dependency: Record<string, unknown> }> {
    return requestJson(
      `/api/reminders/${encodeURIComponent(reminderId)}/dependencies`,
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  },

  removeReminderDependency(reminderId: string, depId: string): Promise<{ ok: boolean; deleted: boolean }> {
    return requestJson(
      `/api/reminders/${encodeURIComponent(reminderId)}/dependencies/${encodeURIComponent(depId)}`,
      { method: "DELETE" },
      true,
    );
  },

  toggleReminderChecklist(
    reminderId: string,
    payload: { item_id?: string; label?: string; done?: boolean },
  ): Promise<{ ok: boolean; reminder: import("@/types/nexus").CanonicalReminder }> {
    return requestJson(
      `/api/reminders/${encodeURIComponent(reminderId)}/checklist`,
      { method: "POST", body: JSON.stringify({ source_interface: "web", ...payload }) },
      true,
    );
  },

  fetchReminderSuggestions(
    status = "pending",
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; enabled: boolean; suggestions: import("@/types/nexus").ReminderAdaptiveSuggestion[] }> {
    return requestJson(`/api/reminders/suggestions?status=${encodeURIComponent(status)}`, { signal }, true);
  },

  analyzeReminderSuggestions(): Promise<{
    ok: boolean;
    enabled: boolean;
    generated: number;
    conflicts: import("@/types/nexus").ReminderScheduleConflict[];
    suggestions: import("@/types/nexus").ReminderAdaptiveSuggestion[];
  }> {
    return requestJson("/api/reminders/suggestions/analyze", { method: "POST" }, true);
  },

  respondReminderSuggestion(
    suggestionId: string,
    action: "accept" | "dismiss" | "snooze",
  ): Promise<{ ok: boolean; status: string }> {
    return requestJson(
      `/api/reminders/suggestions/${encodeURIComponent(suggestionId)}/respond`,
      { method: "POST", body: JSON.stringify({ action, source_interface: "web" }) },
      true,
    );
  },

  fetchReminderConflicts(
    horizonDays = 7,
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; conflicts: import("@/types/nexus").ReminderScheduleConflict[] }> {
    return requestJson(`/api/reminders/conflicts?horizon_days=${horizonDays}`, { signal }, true);
  },

  fetchReminderPersonalization(
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; personalization: import("@/types/nexus").ReminderPersonalizationProfile }> {
    return requestJson("/api/reminders/personalization", { signal }, true);
  },

  patchReminderPersonalization(
    patch: Partial<import("@/types/nexus").ReminderPersonalizationProfile>,
  ): Promise<{ ok: boolean; personalization: import("@/types/nexus").ReminderPersonalizationProfile }> {
    return requestJson("/api/reminders/personalization", { method: "PATCH", body: JSON.stringify(patch) }, true);
  },

  resetReminderPersonalization(): Promise<{ ok: boolean; personalization: import("@/types/nexus").ReminderPersonalizationProfile }> {
    return requestJson("/api/reminders/personalization", { method: "DELETE" }, true);
  },

  fetchCommitmentInbox(
    status = "pending",
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; items: import("@/types/nexus").CommitmentInboxItem[] }> {
    return requestJson(`/api/reminders/inbox?status=${encodeURIComponent(status)}`, { signal }, true);
  },

  promoteCommitmentItem(
    itemId: string,
    payload: { target?: "reminder" | "intention"; scheduled_at_ms?: number | null; title_override?: string; category?: string; priority?: string },
  ): Promise<{ ok: boolean; status: string; reminder?: import("@/types/nexus").CanonicalReminder | null }> {
    return requestJson(
      `/api/reminders/inbox/${encodeURIComponent(itemId)}/promote`,
      { method: "POST", body: JSON.stringify({ source_interface: "web", ...payload }) },
      true,
    );
  },

  dismissCommitmentItem(itemId: string): Promise<{ ok: boolean; status: string }> {
    return requestJson(`/api/reminders/inbox/${encodeURIComponent(itemId)}/dismiss`, { method: "POST" }, true);
  },

  fetchDailyBriefing(signal?: AbortSignal): Promise<import("@/types/nexus").ReminderBriefingPayload> {
    return requestJson("/api/reminders/briefings/daily", { signal }, true);
  },

  fetchWeeklyBriefing(signal?: AbortSignal): Promise<import("@/types/nexus").ReminderBriefingPayload> {
    return requestJson("/api/reminders/briefings/weekly", { signal }, true);
  },

  fetchBriefingPreferences(
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; preferences: import("@/types/nexus").ReminderBriefingPreferences }> {
    return requestJson("/api/reminders/briefings/preferences", { signal }, true);
  },

  patchBriefingPreferences(
    patch: Partial<import("@/types/nexus").ReminderBriefingPreferences>,
  ): Promise<{ ok: boolean; preferences: import("@/types/nexus").ReminderBriefingPreferences }> {
    return requestJson("/api/reminders/briefings/preferences", { method: "PATCH", body: JSON.stringify(patch) }, true);
  },

  deliverBriefingNow(payload: {
    briefing_type: "daily" | "weekly";
    dry_run?: boolean;
    force?: boolean;
  }): Promise<{ ok: boolean; delivered: boolean; deduplicated?: boolean; skipped_reason?: string; briefing?: import("@/types/nexus").ReminderBriefingPayload }> {
    return requestJson("/api/reminders/briefings/deliver", { method: "POST", body: JSON.stringify(payload) }, true);
  },

  sendReminderPresence(payload: {
    channel: "web" | "desktop";
    client_id?: string;
    focused: boolean;
  }): Promise<{ ok: boolean; presence: import("@/types/nexus").ReminderChannelPresence }> {
    return requestJson("/api/reminders/presence", { method: "POST", body: JSON.stringify(payload) }, true);
  },

  fetchSavedReminderViews(
    signal?: AbortSignal,
  ): Promise<{ ok: boolean; views: import("@/types/nexus").ReminderSavedView[] }> {
    return requestJson("/api/reminders/saved-views", { signal }, true);
  },

  upsertSavedReminderView(payload: {
    id?: string;
    name: string;
    filters: import("@/types/nexus").ReminderSavedView["filters"];
    is_pinned?: boolean;
  }): Promise<{ ok: boolean; view: import("@/types/nexus").ReminderSavedView }> {
    return requestJson("/api/reminders/saved-views", { method: "POST", body: JSON.stringify(payload) }, true);
  },

  deleteSavedReminderView(viewId: string): Promise<{ ok: boolean; deleted: boolean }> {
    return requestJson(`/api/reminders/saved-views/${encodeURIComponent(viewId)}`, { method: "DELETE" }, true);
  },

  // ── Friday 3.0 Authoritative Conversation Coordinator & Multi-Client Sync ─
  fetchActiveConversation(signal?: AbortSignal): Promise<{ ok: boolean } & ConversationSnapshot> {
    return requestJson("/api/conversation/active", { signal }, true);
  },

  fetchConversationState(
    conversationId: string,
    signal?: AbortSignal,
  ): Promise<{ ok: boolean } & ConversationSnapshot> {
    return requestJson(`/api/conversation/${encodeURIComponent(conversationId)}/state`, { signal }, true);
  },

  submitConversationUtterance(payload: {
    conversation_id: string;
    raw_transcript: string;
    client_id: string;
    surface?: string;
    recent_options?: string[];
  }): Promise<Record<string, unknown>> {
    return requestJson("/api/conversation/utterance", {
      method: "POST",
      body: JSON.stringify({ surface: "aoi_web", ...payload }),
    });
  },

  approveConversationStep(
    conversationId: string,
    taskId: string,
    stepId: string,
    approved: boolean,
  ): Promise<{ ok: boolean; task?: ConversationTaskPlan }> {
    return requestJson(
      `/api/conversation/${encodeURIComponent(conversationId)}/task/${encodeURIComponent(taskId)}/approval`,
      { method: "POST", body: JSON.stringify({ step_id: stepId, approved }) },
    );
  },

  cancelConversationTask(
    conversationId: string,
    taskId: string,
    modificationsOnly = false,
  ): Promise<{ ok: boolean; task?: ConversationTaskPlan }> {
    return requestJson(
      `/api/conversation/${encodeURIComponent(conversationId)}/task/${encodeURIComponent(taskId)}/cancel`,
      {
        method: "POST",
        body: JSON.stringify({
          reason: modificationsOnly ? "no_modify_constraint" : "user_cancelled",
          cancel_modifications_only: modificationsOnly,
        }),
      },
    );
  },

  interruptConversation(
    conversationId: string,
    payload: { client_id: string; surface?: string; barge_in_ms?: number; cancel_task?: boolean },
  ): Promise<{ ok: boolean; task_preserved: boolean }> {
    return requestJson(`/api/conversation/${encodeURIComponent(conversationId)}/interrupt`, {
      method: "POST",
      body: JSON.stringify({ surface: "aoi_web", ...payload }),
    });
  },

  switchConversationPlaybackOwner(
    conversationId: string,
    clientId: string,
    surface = "aoi_web",
  ): Promise<{ ok: boolean; playback_owner_client_id: string; playback_owner_surface: string }> {
    return requestJson(`/api/conversation/${encodeURIComponent(conversationId)}/playback-owner`, {
      method: "POST",
      body: JSON.stringify({ client_id: clientId, surface }),
    });
  },

  fetchConversationMetrics(signal?: AbortSignal): Promise<{ ok: boolean; metrics: Record<string, unknown> }> {
    return requestJson("/api/conversation/metrics", { signal }, true);
  },

  conversationEventsUrl(opts?: {
    conversationId?: string;
    sinceSeq?: number;
    clientId?: string;
    surface?: string;
  }): string {
    const params = new URLSearchParams();
    if (opts?.conversationId) params.set("conversation_id", opts.conversationId);
    if (opts?.sinceSeq && opts.sinceSeq > 0) params.set("since_seq", String(opts.sinceSeq));
    if (opts?.clientId) params.set("client_id", opts.clientId);
    params.set("surface", opts?.surface || "aoi_web");
    const qs = params.toString();
    return qs ? `/api/conversation/events?${qs}` : "/api/conversation/events";
  },
};

export interface ConversationPlanStep {
  step_id: string;
  title: string;
  capability: string;
  executor_target: "bridge" | "desktop_local";
  args: Record<string, unknown>;
  depends_on: string[];
  risk_class: string;
  requires_approval: boolean;
  approved_by_user?: boolean;
  status:
    | "planned"
    | "started"
    | "running"
    | "awaiting_client"
    | "awaiting_approval"
    | "verified"
    | "failed"
    | "blocked"
    | "cancelled"
    | "superseded";
  summary: string;
  error?: string | null;
}

export interface ConversationStreamEntry {
  stream_id: "audio_perception" | "understanding" | "planning" | "execution" | "dialogue" | "observer";
  status: string;
  headline: string;
  detail: string;
  meta?: Record<string, unknown>;
  task_id?: string | null;
  updated_at_ms: number;
}

export interface ConversationTaskPlan {
  task_id: string;
  parent_task_id?: string | null;
  target_app?: string | null;
  conversation_id: string;
  goal: string;
  required_outcome: string;
  domain: string;
  plan_version: number;
  status: string;
  task_lifecycle?: string;
  resumable?: boolean;
  waiting_reason?: string | null;
  no_modify_constraint: boolean;
  steps: ConversationPlanStep[];
  findings_summary: string;
  recommended_next_step: string;
  created_at_ms?: number;
  updated_at_ms: number;
  completed_at_ms?: number | null;
}

export interface ConversationSnapshot {
  conversation_id: string;
  revision: number;
  active_topic: string;
  current_intent: string;
  active_task_id: string | null;
  active_task: ConversationTaskPlan | null;
  active_tasks?: ConversationTaskPlan[];
  recent_tasks?: ConversationTaskPlan[];
  app_context?: {
    last_launched_app: string | null;
    last_requested_app: string | null;
    foreground_app: string | null;
    task_bound_app: string | null;
    confidence: number;
    expired: boolean;
  };
  streams?: Record<string, ConversationStreamEntry>;
  playback_owner_client_id: string;
  playback_owner_surface: string;
  speaking_response_id: string | null;
  speaking_active: boolean;
  latest_seq: number;
}
