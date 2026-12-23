export type ActiveSurface =
  | "chat"
  | "situation"
  | "reminders"
  | "intel"
  | "weather"
  | "graph"
  | "council"
  | "capabilities"
  | "drive"
  | "vault"
  | "beam"
  | "control"
  | "awareness"
  | "bugbounty";

export type WeatherLayerId =
  | "wind"
  | "precipitation"
  | "clouds"
  | "temperature"
  | "pressure"
  | "radar"
  | "humidity"
  | "uv";

export interface WeatherSearchLocation {
  name: string;
  display: string;
  country?: string;
  admin1?: string;
  latitude: number;
  longitude: number;
  adm4?: string | null;
  source?: string;
}

export interface WeatherGridPoint {
  lat: number;
  lon: number;
  temperature_c: number | null;
  apparent_temperature_c: number | null;
  humidity_pct: number | null;
  precipitation_mm: number | null;
  precipitation_probability_pct: number | null;
  cloud_cover_pct: number | null;
  pressure_msl_hpa: number | null;
  wind_speed_kmh: number | null;
  wind_direction_deg: number | null;
  wind_gusts_kmh: number | null;
  uv_index: number | null;
  visibility_m: number | null;
}

export interface WeatherGridResponse {
  ok: boolean;
  data_kind: "historical_analysis" | "model_current" | "forecast";
  valid_at: string;
  forecast_hour_offset: number;
  bounds: { north: number; south: number; east: number; west: number };
  grid_size: number;
  points: WeatherGridPoint[];
  frames?: Record<
    string,
    {
      valid_at: string;
      data_kind: "historical_analysis" | "model_current" | "forecast";
      points: WeatherGridPoint[];
    }
  >;
  summary?: {
    temp_min_c: number | null;
    temp_max_c: number | null;
    wind_max_kmh: number | null;
    pressure_min_hpa: number | null;
    pressure_max_hpa: number | null;
    precip_max_mm: number | null;
  };
  attribution?: string;
  error?: string;
}

export interface WeatherRadarFrame {
  time: number;
  valid_at: string | null;
  data_kind: "radar_observation" | "radar_nowcast" | "satellite_infrared";
  tile_url: string;
}

export interface WeatherRadarResponse {
  ok: boolean;
  host?: string;
  radar_past: WeatherRadarFrame[];
  radar_nowcast: WeatherRadarFrame[];
  satellite_infrared: WeatherRadarFrame[];
  attribution?: string;
  error?: string;
}

export interface WeatherAlertItem {
  alert_key: string;
  severity: string;
  location: string;
  title: string;
  summary: string;
  source: string;
  valid_at?: string | null;
  confidence?: string;
}

export interface WeatherAlertsResponse {
  ok: boolean;
  checked_at?: string | null;
  locations: string[];
  alerts: WeatherAlertItem[];
  count: number;
}

export interface WeatherInspectResponse {
  ok: boolean;
  location: {
    requested?: string;
    name?: string;
    display?: string;
    latitude?: number | null;
    longitude?: number | null;
    adm4?: string | null;
  };
  in_indonesia?: boolean;
  providers?: {
    open_meteo?: {
      ok: boolean;
      source?: string;
      source_status?: string;
      retrieved_at?: string | null;
      freshness?: string | null;
      current?: Record<string, any> | null;
      hourly?: Array<Record<string, any>> | null;
      error?: string;
    };
    bmkg?: {
      ok: boolean;
      source?: string;
      source_status?: string;
      retrieved_at?: string | null;
      freshness?: string | null;
      hourly?: Array<Record<string, any>> | null;
      error?: string;
    };
  };
  warnings?: {
    ok?: boolean;
    alerts?: Array<Record<string, any>>;
    note?: string;
  };
  attribution?: string;
  error?: string;
}

export type KnowledgeFilter = "all" | "rules" | "edges" | "skills" | "dreams" | "notes";

export type ProtocolMode =
  | "normal"
  | "workshop"
  | "afterhours"
  | "barndoor"
  | "ghost";

export type HealthStatus = {
  ok: boolean;
  mode: "live" | "snapshot";
  workspace: string;
  db_ok: boolean;
  pocketdock_reachable: boolean;
  auth_required: boolean;
};

export type MoodState = {
  updated_at: string;
  mood_key: string;
  mood_name: string;
  vibe: string;
  loyalty_core?: string;
  intelligence_index: string;
};

export type ProtocolState = {
  mode: ProtocolMode;
  title: string;
  mood?: string | null;
  started_at?: string | null;
  expires_at?: string | null;
  suppress_routine?: boolean;
  suppress_gaming?: boolean;
  suppress_non_urgent_campus?: boolean;
};

export type JourneyEntry = {
  timestamp: string;
  type: string;
  title: string;
  details: string;
};

export type PulseData = {
  mood: MoodState | null;
  protocol: ProtocolState;
  profile: Record<string, unknown> | null;
  campus: Record<string, unknown> | null;
  gaming: Record<string, unknown> | null;
  github: Record<string, unknown> | null;
  journey: JourneyEntry[];
};

export type NodeInfo = {
  name: string;
  ip: string;
  role: string;
  os: string;
  online: boolean;
  latency_ms: number | null;
  last_seen: string | null;
  actions: string[];
};

export type SentinelReport = {
  ssh_failed_count: number;
  listening_ports: number[];
  alerts: string[];
  source: string;
};

export type NodesResponse = {
  nodes: NodeInfo[];
  sentinel: SentinelReport;
};

export type NodeActionResult = {
  ok: boolean;
  node: string;
  action: string;
  output: unknown;
};

export type MemoryRule = {
  id: number;
  timestamp: string;
  category: string;
  lesson: string;
};

export type CausalEdge = {
  id: number;
  cause: string;
  relation: string;
  effect: string;
  confidence: number;
  evidence_count: number;
  updated_at: string;
};

export type SkillSummary = {
  slug: string;
  name: string;
  description: string;
};

export type DreamEntry = {
  title: string;
  date: string;
  summary: string;
};

export type IntelCategory =
  | "silicon"
  | "ai_ml"
  | "infra_security"
  | "dev_tools"
  | "campus"
  | "gaming"
  | "weather_commute"
  | "indonesia_tech";

export type IntelKeyFact = {
  date: string;
  fact: string;
};

export type IntelSourceRef = {
  title: string;
  url: string;
  domain: string;
  published_at: string;
  crawled_at: string;
  trust_score?: number;
};

export type CanonicalIntelNode = {
  id: number;
  topic_key: string;
  category: IntelCategory | string;
  title: string;
  summary: string;
  key_facts: IntelKeyFact[];
  metrics: Record<string, unknown>;
  sources: IntelSourceRef[];
  related_entities: string[];
  personal_relevance: string;
  status: "candidate" | "verified" | "contested" | "archived";
  confidence: number;
  corroboration_count: number;
  affinity_score: number;
  batch_id: string;
  first_seen: string;
  last_updated: string;
  ttl_expires_at: string | null;
  created_ts: number;
  updated_ts: number;
  is_pinned?: boolean;
  is_protected?: boolean;
  protection_reason?: string;
  lifecycle_class?: string;
};

export type IntelResourceGuard = {
  level: "nominal" | "caution" | "critical";
  allow_crawl: boolean;
  allow_llm_heavy: boolean;
  reasons: string[];
  disk_free_gb: number;
  disk_pct: number;
  mem_available_mb: number;
  swap_pct: number;
  checked_at: string;
};

export type IntelLiveProgress = {
  state: "idle" | "preflight" | "crawling" | "synthesizing" | "consolidating" | "paused_resource" | "error";
  stage: string;
  active_cli: string | null;
  active_feed: string | null;
  percent: number;
  scanned: number;
  merged: number;
  created: number;
  rejected: number;
  started_at: string | null;
  finished_at: string | null;
  next_run_at?: string | null;
  last_summary?: string | null;
  last_error: string | null;
  auto_scheduler: boolean;
};

export type IntelFeedBreaker = {
  feed_id: string;
  category: string;
  label: string;
  url: string;
  trust_score: number;
  consecutive_failures: number;
  cooldown_until: number;
  last_status: string;
  last_error: string | null;
  last_ok_at: string | null;
  items_total: number;
};

export type IntelBatchRecord = {
  batch_id: string;
  started_at: string;
  finished_at: string | null;
  categories_json: string;
  scanned_count: number;
  merged_count: number;
  created_count: number;
  rejected_count: number;
  status: string;
  snapshot_path: string | null;
  note: string | null;
};

export type IntelWatchlist = {
  id: string;
  label: string;
  kind: string;
  pattern: string;
  threshold: number | null;
  enabled: number;
  last_triggered: string | null;
  trigger_count: number;
  last_hit_summary: string | null;
};

export type IntelCliEntry = {
  name: string;
  installed: boolean;
  last_run_at: string | null;
  duration_ms: number | null;
  exit_code: number | null;
  status: string;
  summary: string;
};

export type IntelAlertRecord = {
  id: number;
  created_at: string;
  watchlist_id: string;
  severity: "info" | "warning" | "critical" | string;
  title: string;
  message: string;
  channel: string;
  dispatched: number;
  acknowledged?: number;
};

export type IntelHardwareTarget = {
  id: string;
  slot: string;
  baseline: string;
  target: string;
  pattern: string;
  max_price_hint: string;
  verdict: string;
  matched_node_id: number | null;
  matched_title: string | null;
  matched_url: string | null;
  matched_count: number;
  updated_at: string | null;
  target_price_idr?: number | null;
  last_price_idr?: number | null;
  lowest_price_idr?: number | null;
  seller_source?: string | null;
  price_history_json?: string;
};

export type IntelMorningBrief = {
  brief_date: string;
  generated_at: string;
  weather_summary: string;
  campus_summary: string;
  guard_level: string;
  bom_signals: string[];
  overnight_learning?: {
    hours?: number;
    intel_digested: number;
    rules_learned: number;
    edges_learned: number;
    gaps_researched: number;
    top_topics?: string[];
    summary: string;
  };
  friday_feeling?: {
    mood_title: string;
    guard_level: string;
    note: string;
  };
  highlights: Array<{
    id: number;
    category: string;
    title: string;
    summary: string;
  }>;
  spoken_summary: string;
};

export type IntelDailyDigest = {
  digest_date: string;
  generated_at: string;
  total_updated_today: number;
  verified_count: number;
  contested_count: number;
  guard_level: string;
  guard_reasons: string[];
  highlights_by_category: Record<
    string,
    Array<{
      id: number;
      title: string;
      status: string;
      confidence: number;
      personal_relevance: string;
      url?: string | null;
    }>
  >;
};

export type IntelSystemdTimerStatus = {
  installed: boolean;
  enabled: boolean;
  active_state: string;
  timer_path: string;
  service_path: string;
};

export type IntelKnowledgeStatistics = {
  checked_at: string;
  feeds: {
    configured_count: number;
    active_count: number | null;
    active_count_reason: string;
    last_ok_count: number;
    last_ready_count: number;
    last_cooldown_count: number;
    last_status_counts: Record<string, number>;
  };
  articles: {
    total_url_records: number;
    unique_url_records: number;
    duplicate_url_records: number;
    payload_available: number;
    hashable_payloads: number;
    exact_duplicate_content_surplus_records: number;
    processing_status: Record<string, number>;
    pending: number;
    processing: number;
    processed: number;
    failed: number;
    rejected: number;
    legacy_unknown: number;
    linked_records: number;
    queue_remaining: number;
    item_level_coverage_available: boolean;
  };
  canonical: {
    total: number;
    active: number;
    stale: number;
    archived: number;
    quarantined: number;
    pinned: number;
    protected: number;
    by_status: Record<string, number>;
    by_category: Record<string, Record<string, number>>;
    stored_source_references: number;
    key_fact_entries: number;
    related_entity_mentions: number;
    relationship_count: number | null;
    deleted_record_count: number | null;
    deletion_tracking_available: boolean;
  };
  fts_index: {
    indexed_nodes: number;
    pending_nodes: number;
    coverage_percent: number | null;
  };
  vector_index: {
    sync_ledger_known: boolean;
    sync_ledger_document_count: number | null;
    sync_ledger_by_kind: Record<string, number>;
    qdrant_reachable: boolean | null;
    qdrant_points_count: number | null;
    coverage_percent: number | null;
    reason: string;
  };
  usage: {
    observed_event_count: number;
    event_meaning: string;
  };
  retention: {
    expired_review_candidate_count: number;
    automatic_archive_enabled: boolean;
    permanent_deletion_eligible_count: number;
    protected_categories: string[];
  };
  historical_batch_counters: {
    batch_count: number;
    scanned: number;
    created: number;
    merged: number;
    rejected: number;
    reconcilable_to_article_rows: boolean;
  };
  storage: {
    database_bytes: number;
    wal_bytes: number;
    shm_bytes: number;
    snapshot_bytes: number;
  };
};

export type IntelRetentionCandidate = {
  id: number;
  title: string;
  category: string;
  status: string;
  lifecycle_class: string;
  ttl_expires_at: string | null;
  is_pinned: boolean;
  is_protected: boolean;
  category_protected: boolean;
  archive_recommended: boolean;
  requires_review: boolean;
  permanent_deletion_eligible: false;
  reason: string;
};

export type IntelMaintenanceReport = {
  ok: boolean;
  dry_run: true;
  integrity: string;
  archived_stale: 0;
  retention_candidates: {
    count: number;
    items: IntelRetentionCandidate[];
    limit: number;
    has_more: boolean;
    checked_at: string;
    dry_run: true;
  };
  db_size_kb: number;
  snapshot: null;
  checked_at: string;
};

export type IntelAcquiredArticle = {
  url_hash: string;
  url: string;
  feed_id: string;
  title: string;
  published_at: string | null;
  crawled_at: string;
  category: string;
  trust_score: number | null;
  processing_status: string;
  processing_error: string;
  attempt_count: number;
  processed_at: string | null;
  canonical_node_ids: number[];
  canonical_operation: "created" | "merged" | null;
  has_payload: boolean;
  raw_summary_length: number;
  raw_summary: string;
};

export type IntelAcquiredArticlesPage = {
  items: IntelAcquiredArticle[];
  limit: number;
  has_more: boolean;
  next_cursor: string | null;
};

export type IntelNodesPage = {
  items: CanonicalIntelNode[];
  limit: number;
  has_more: boolean;
  next_cursor: number | null;
};

export type IntelStatusResponse = {
  ok: boolean;
  guard: IntelResourceGuard;
  progress: IntelLiveProgress;
  db_size_kb: number;
  knowledge_statistics?: IntelKnowledgeStatistics;
  retention_policies?: Array<{
    category: string;
    protected: boolean;
    lifecycle_class: string;
    updated_at: string | null;
  }>;
  nodes_total?: number;
  nodes_limit?: number;
  nodes_complete?: boolean;
  category_stats: Array<{
    category: string;
    verified: number;
    candidate: number;
    contested: number;
    total: number;
  }>;
  nodes: CanonicalIntelNode[];
  feeds: IntelFeedBreaker[];
  batches: IntelBatchRecord[];
  watchlists: IntelWatchlist[];
  episodes: Array<Record<string, unknown>>;
  affinity: Array<{ category: string; score: number; opens: number; verifies: number; dismisses: number }>;
  clis: IntelCliEntry[];
  alerts?: IntelAlertRecord[];
  unacked_alerts_count?: number;
  hardware_targets?: IntelHardwareTarget[];
  digest?: IntelDailyDigest;
  morning_brief?: IntelMorningBrief;
  systemd_timer?: IntelSystemdTimerStatus;
};

export type BrainNoteItem = {
  id: number;
  note_key: string;
  source_type: string;
  title: string;
  folder_label: string;
  file_path: string;
  tags: string[];
  excerpt?: string;
  content?: string;
  word_count: number;
  updated_at: string;
};

export type GraphPageInfo = {
  total: number;
  limit: number;
  has_more: boolean;
  next_cursor: number | null;
};

export type BrainFolderItem = {
  path: string;
  label: string;
  enabled: number;
  last_synced: string | null;
};

export type MemoryGraphData = {
  rules: MemoryRule[];
  edges: CausalEdge[];
  skills: SkillSummary[];
  dreams: DreamEntry[];
  matched_rule_ids: number[];
  intel_nodes?: CanonicalIntelNode[];
  notes?: BrainNoteItem[];
  rules_page?: GraphPageInfo;
  edges_page?: GraphPageInfo;
  intel_nodes_page?: GraphPageInfo;
  notes_page?: GraphPageInfo;
};

export type CascadeStep = {
  order: string;
  from: string;
  relation: string;
  to: string;
  confidence: string;
  evidence_count: number;
};

export type CascadeChain = {
  trigger: string;
  chain: CascadeStep[];
};

export type SimStreamEvent =
  | {
      type: "telemetry";
      data: {
        scenario: string;
        matched_count: number;
        model: string;
      };
    }
  | {
      type: "cascade";
      data: {
        chains: CascadeChain[];
      };
    }
  | {
      type: "response";
      data: {
        scenario: string;
        model: string;
        friday_response: string;
        preview: boolean;
      };
    };

export type CouncilModelInfo = {
  id: string;
  status: string;
  latency_ms: number | null;
};

export type CouncilStagePayload = {
  model: string;
  latency_ms: number;
  response: string;
  preview: boolean;
};

export type CouncilStreamEvent =
  | {
      type: "models";
      data: {
        models: CouncilModelInfo[];
      };
    }
  | {
      type: "architect" | "red_team" | "verdict";
      data: CouncilStagePayload;
    };

export type PocketDockTask = {
  id: string;
  title: string;
  notes: string | null;
  statusName: "TODO" | "DONE";
  priorityWeight: number;
  dueAt: number | null;
  serializedTags: string;
  sourcePocketItemId: string | null;
  createdAt: number;
  updatedAt: number;
  completedAt: number | null;
};

export type ChatEngineId =
  | "remote_llm"
  | "openclaw_gateway"
  | "ollama"
  | "local_brain"
  | "artifact_renderer";

export type ChatStatusResponse = {
  ok: boolean;
  active_engine: ChatEngineId;
  engines: {
    remote_llm: {
      available: boolean;
      source: string;
      base_url: string;
      models: string[];
    };
    openclaw_gateway?: {
      available: boolean;
      url: string;
    };
    ollama: {
      available: boolean;
      models: string[];
    };
    local_brain: {
      available: boolean;
      loaded_files: string[];
      rules_count: number;
      edges_count: number;
      skills_count: number;
    };
  };
  persona: {
    name: string;
    mood_name: string;
    vibe: string;
    intelligence_index: string;
    protocol_mode: string;
    loaded_files: string[];
  };
};

export type ChatAttachmentMeta = {
  id: string;
  name: string;
  mimeType: string;
  sizeBytes: number;
  previewUrl?: string;
};

export type ArtifactFormat =
  | "pdf"
  | "docx"
  | "xlsx"
  | "pptx"
  | "csv"
  | "txt"
  | "md"
  | "json"
  | "yaml"
  | "html"
  | "svg"
  | "png"
  | "zip";

export type ArtifactSpec = {
  format: ArtifactFormat;
  kind?: string;
  title?: string;
  filename?: string | null;
  page_size?: "A4" | "A5" | "A6" | "Letter" | "Legal" | null;
  page_width_mm?: number | null;
  page_height_mm?: number | null;
  orientation?: "portrait" | "landscape";
  copies?: number;
  content?: Array<Record<string, unknown>>;
  data?: Record<string, unknown> | unknown[] | null;
  archive_entries?: Record<string, string>;
  source_artifact_ids?: string[];
  template_artifact_id?: string | null;
  preferences?: Record<string, string | number | boolean>;
  citations?: string[];
};

export type ArtifactCapabilityStatus =
  | "available"
  | "unavailable"
  | "disabled"
  | "missing_dependency"
  | "unauthorized"
  | "resource_limited";

export type ArtifactCapabilities = {
  formats: Partial<Record<ArtifactFormat, ArtifactCapabilityStatus>>;
  operations: Record<string, ArtifactCapabilityStatus>;
  max_artifact_bytes: number;
};

export type ChatContextLocator = {
  kind: "drive_file" | "note" | "knowledge" | "kulon_activity";
  source_id: string;
  account_key?: string;
};

export type ChatContextSelection = ChatContextLocator & { label: string };
export type AskFriday = (prompt: string, context?: ChatContextSelection) => void;
export type ChatDraft = { id: string; text: string; context?: ChatContextSelection };

export type ChatReference = {
  id: string;
  kind: "drive_file" | "drive_folder" | "google_doc" | "gmail_message" | "google_calendar_event"
    | "calendar_event" | "artifact" | "note" | "saved_content" | "knowledge" | "dossier" | "research" | "kulon_activity";
  title: string;
  source_id: string;
  account_key: string;
  calendar_id: string;
  conversation_id: string;
  signature: string;
  account_label?: string | null;
  mime_type?: string | null;
  size_bytes?: number | null;
  modified_time?: string | null;
};

export type ChatReferenceDetails = {
  ok: boolean;
  title?: string;
  subject?: string;
  from?: string;
  date?: string;
  body?: string;
  account_label?: string;
  url?: string | null;
  start_iso?: string;
  end_iso?: string;
  file?: GoogleDriveFileItem;
  breadcrumbs?: Array<{ id: string; name: string }>;
  attachment_details?: Array<{ id: string; name: string; mime_type: string; size_bytes: number }>;
  artifact?: ArtifactRecord;
};

export type DriveFolderTarget = {
  accountKey: string;
  breadcrumbs: Array<{ id: string; name: string }>;
};

export type CalendarReferenceTarget = { id: string; date: string };

export type ChatMessageRecord = {
  id: string;
  role: "user" | "assistant";
  content: string;
  attachments?: ChatAttachmentMeta[];
  artifacts?: ChatArtifactMeta[];
  references?: ChatReference[];
  selectedContext?: ChatContextLocator;
  createdAt: number;
  engine?: ChatEngineId;
  model?: string;
  fallback?: boolean;
  providerError?: string | null;
  recallCount?: number;
  latencyMs?: number;
  usage?: ChatExecutionUsage;
  personalNote?: string;
  status?: "streaming" | "done" | "interrupted" | "error";
};

export type ChatThread = {
  id: string;
  title: string;
  updatedAt: number;
  messages: ChatMessageRecord[];
  parentThreadId?: string;
  branchFromMessageId?: string;
  isHypothetical?: boolean;
};

export type ChatProviderOverride = {
  baseUrl: string;
  apiKey: string;
  model: string;
};

export type ArtifactRecord = {
  id: string;
  filename: string;
  format: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  created_at: string;
  conversation_id: string;
  turn_id: string;
  parent_id: string | null;
  version: number;
  status: "complete" | "failed";
  renderer: string | null;
  renderer_version: string | null;
  validation: Record<string, unknown>;
};

export type ArtifactLibraryResponse = {
  ok: boolean;
  artifacts: ArtifactRecord[];
  total: number;
  limit: number;
  offset: number;
};

export type ChatArtifactMeta = Pick<
  ArtifactRecord,
  | "id"
  | "filename"
  | "format"
  | "mime_type"
  | "size_bytes"
  | "sha256"
  | "turn_id"
  | "parent_id"
  | "version"
  | "status"
>;

export type ChatExecutionLimits = {
  max_model_calls: number;
  max_output_tokens: number;
  max_seconds: number;
};

export type ChatExecutionUsage = {
  model_calls: number;
  max_model_calls: number;
  max_output_tokens: number;
  output_tokens_remaining: number;
  max_seconds: number;
  seconds_remaining: number;
  per_round: Array<{
    model: string;
    provider?: string;
    phase?: "tool" | "synthesis";
    call_kind?: string;
    status?: string;
    prompt_tokens?: number;
    completion_tokens?: number;
    total_tokens?: number;
    cached_tokens?: number;
    uncached_prompt_tokens?: number;
  }>;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
  reasoning_tokens?: number | null;
  total_tokens?: number | null;
  cached_tokens?: number | null;
  uncached_prompt_tokens?: number | null;
  output_tokens_used?: number | null;
  tool_calls?: number;
  tool_rounds?: number;
  latency_ms?: number | null;
  provider?: string | null;
  model?: string | null;
  usage_source?: "provider_reported" | "estimated" | "unavailable" | string;
  cost_usd: number | null;
  cost_status: "known" | "partial" | "unavailable" | string;
  message_chars?: number;
  tool_result_chars?: number;
  repeated_source_count?: number;
};

export type TokenUsageBucket = {
  turns: number;
  prompt_tokens: number;
  cached_tokens: number;
  uncached_prompt_tokens: number;
  completion_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
  model_calls: number;
  tool_calls: number;
  tool_rounds: number;
  provider_reported_turns: number;
  estimated_turns: number;
  cost_usd: number | null;
  cost_status: "known" | "partial" | "unavailable";
};

export type ChatUsageSummaryResponse = {
  ok: boolean;
  date_wib: string;
  month_wib: string;
  conversation: TokenUsageBucket | null;
  today: TokenUsageBucket;
  month: TokenUsageBucket;
  all_time: TokenUsageBucket;
  by_source_month: Array<{
    source: string;
    turns: number;
    prompt_tokens: number;
    cached_tokens: number;
    completion_tokens: number;
    total_tokens: number;
  }>;
  by_model_month: Array<{
    model: string;
    provider: string;
    turns: number;
    prompt_tokens: number;
    cached_tokens: number;
    completion_tokens: number;
    total_tokens: number;
  }>;
};

export type ChatStreamEvent =
  | {
      type: "meta";
      data: {
        engine: ChatEngineId;
        model: string;
        fallback: boolean;
        provider_error?: string | null;
        recall_count: number;
        recalled_rules: MemoryRule[];
        recalled_edges: CascadeStep[];
        latency_ms: number;
        turn_id?: string;
      };
    }
  | {
      type: "delta";
      data: {
        text: string;
      };
    }
  | {
      type: "reference";
      data: ChatReference & { turn_id: string };
    }
  | {
      type: "artifact";
      data: {
        turn_id: string;
        artifact: ArtifactRecord;
      };
    }
  | {
      type: "done";
      data: {
        full_text: string;
        engine: ChatEngineId;
        model: string;
        fallback: boolean;
        mutated?: boolean;
        latency_ms: number;
        usage?: ChatExecutionUsage;
      };
    };

export type HostMetrics = {
  cpu_count: number;
  load_1m: number;
  load_5m: number;
  load_15m: number;
  cpu_load_pct: number;
  mem_used_mb: number;
  mem_total_mb: number;
  mem_available_mb: number;
  mem_pct: number;
  swap_used_mb: number;
  swap_total_mb: number;
  swap_pct: number;
  disk_used_gb: number;
  disk_total_gb: number;
  disk_free_gb: number;
  disk_pct: number;
  uptime_seconds: number;
};

export type RouterHealthProbe = {
  reachable: boolean;
  base_url: string;
  primary_model: string;
  latency_ms: number | null;
  model_count: number;
  deepseek_models?: string[];
  error: string | null;
};

export type TelemetryHistoryPoint = {
  time: string;
  cpu_load_pct: number;
  mem_pct: number;
  swap_pct: number;
  disk_pct: number;
  router_ms: number;
  gateway_ms: number;
  nodes_online: number;
};

export type LiveTelemetryResponse = {
  ok: boolean;
  timestamp: string;
  host: HostMetrics;
  router: RouterHealthProbe;
  nodes: NodeInfo[];
  nodes_summary: {
    online: number;
    total: number;
  };
  history: TelemetryHistoryPoint[];
};

export type DoctorCheckItem = {
  name: string;
  status: string;
  severity: "ok" | "warning" | "critical";
};

export type DoctorReport = {
  timestamp: string;
  checks: DoctorCheckItem[];
  healed_actions: string[];
  error?: string;
};

export type RadarSyncResponse = {
  gaming: Record<string, unknown> | null;
  github: Record<string, unknown> | null;
  campus: Record<string, unknown> | null;
  doctor: DoctorReport | null;
  errors: Record<string, string>;
  synced_at: string | null;
};

export type QuickDropItem = {
  id: string;
  kind: "text" | "link" | "code" | "file";
  title: string;
  content: string;
  source_device: string;
  file_name?: string | null;
  mime_type?: string | null;
  preview_data_url?: string | null;
  pinned_to_brain: boolean;
  created_at: string;
};

export type KulonClassEvent = {
  id: string;
  course: string;
  lecturer: string;
  day: string;
  time_window: string;
  next_start_iso: string;
  minutes_until: number;
  is_live_now: boolean;
  portal_url: string;
  meet_url: string;
};

export type KulonDeadlineItem = {
  id: string;
  kind: string;
  title: string;
  course: string;
  due: string;
  status: string;
  url: string;
};

export type KulonDraftItem = {
  filename: string;
  format: "json" | "markdown";
  course: string;
  lecturer: string;
  title: string;
  prompt: string;
  subject: string;
  message: string;
  url: string;
  updated_at: string;
};

export type KulonStudioResponse = {
  ok: boolean;
  ics_found: boolean;
  drafts_dir: string;
  upcoming_classes: KulonClassEvent[];
  deadlines: KulonDeadlineItem[];
  drafts: KulonDraftItem[];
  checked_at: string;
};

export type CommuteHourlySlot = {
  hour: string;
  valid_at?: string | null;
  temp_c: number | null;
  rain_prob: number | null;
  rain_mm: number | null;
};

export type CommuteProviderStatus = {
  source?: string;
  source_url?: string;
  source_status?: string;
  retrieved_at?: string | null;
  validated_at?: string | null;
  cache_age_seconds?: number | null;
  freshness?: string;
  current?: {
    valid_at?: string;
    temperature_c?: number;
    precipitation_mm?: number;
    precipitation_validity?: string;
    rain_mm?: number;
    rain_validity?: string;
    wind_speed_kmh?: number;
  };
  forecast?: Array<{
    analysis_at?: string;
    valid_at_local?: string;
    temperature_c?: number;
    condition?: string;
    wind_speed_kmh?: number;
    wind_direction?: string;
  }>;
};

export type CommuteStopForecast = {
  id: string;
  label: string;
  current_temp_c: number | null;
  current_rain_mm: number | null;
  current_valid_at?: string | null;
  current_rain_validity?: string | null;
  wind_kmh: number | null;
  max_rain_prob_6h: number | null;
  risk: "low" | "moderate" | "high" | "unknown";
  risk_source?: string | null;
  risk_basis?: string | null;
  hourly: CommuteHourlySlot[];
  providers?: Record<string, CommuteProviderStatus>;
  error?: string | null;
};

export type CommuteRadarResponse = {
  ok: boolean;
  source: string;
  stale: boolean;
  corridor: string;
  overall_risk: "low" | "moderate" | "high" | "unknown";
  advisory: string;
  error?: string;
  errors?: string[];
  providers?: string[];
  risk_source?: string;
  risk_basis?: string;
  provider_retrieved_at?: string | null;
  campus_weather?: {
    ok: boolean;
    location: string;
    temperature_c: number | null;
    rain_mm: number | null;
    rain_validity?: string | null;
    valid_at?: string | null;
    provider?: string | null;
    retrieved_at?: string | null;
    freshness?: string;
    error?: string | null;
  };
  traffic_status?: "unavailable";
  stops: CommuteStopForecast[];
  checked_at: string;
};

export type TelegramEventItem = {
  id: number;
  direction: "inbound" | "outbound";
  kind: string;
  summary: string;
  ok: boolean;
  error?: string | null;
  created_at: string;
};

export type TelegramStatusResponse = {
  ok: boolean;
  outbound_ready: boolean;
  chat_id_masked: string;
  inbound_mode: string;
  openclaw_conflict_safe: boolean;
  synced_inbound_count: number;
  events: TelegramEventItem[];
};

export type TelegramSendResponse = {
  ok: boolean;
  delivered: boolean;
  fallback_used?: boolean;
  simulated?: boolean;
  kind?: string;
  detail?: string;
  sent_at?: string;
};

export type TelegramInboundSyncResponse = {
  ok: boolean;
  ingested_count: number;
  skipped_count: number;
  ingested: Array<{ source: string; title: string }>;
  checked_at: string;
};

export type AutomationRunRecord = {
  id: number;
  job_id: string;
  status: string;
  summary: string;
  duration_ms: number;
  ran_at: string;
};

export type AutomationJobItem = {
  id: string;
  label: string;
  schedule: string;
  enabled: boolean;
  run_available?: boolean;
  last_run?: AutomationRunRecord | null;
};

export type ServiceHealthItem = {
  id: string;
  label: string;
  unit: string;
  state: string;
};

export type AutomationsOverviewResponse = {
  ok: boolean;
  jobs: AutomationJobItem[];
  services: ServiceHealthItem[];
  recent_runs: AutomationRunRecord[];
  checked_at: string;
};

export type WorkerActivityStatus =
  | "idle"
  | "scheduled"
  | "queued"
  | "running"
  | "waiting_resources"
  | "waiting_authorization"
  | "retrying"
  | "paused"
  | "completed"
  | "partially_completed"
  | "failed"
  | "cancelled"
  | "stale"
  | "unknown";

export type WorkerActivityItem = {
  id: string;
  name: string;
  purpose: string;
  status: WorkerActivityStatus;
  activity: string | null;
  progress: number | null;
  completed_units: Record<string, number> | null;
  remaining_units: Record<string, number> | null;
  stage: string | null;
  elapsed_ms: number | null;
  last_success: string | null;
  schedule: string | null;
  recent_errors: Array<{ summary: string; at: string | null }>;
  source: string | null;
  batch_id?: string | null;
  resource_deferral?: string;
};

export type WorkerActivityDay = {
  date: string;
  automations: number;
  intel_ingestion: number;
  research: number;
};

export type WorkerActivityRun = {
  id: number;
  job_id: string;
  status: string;
  summary: string;
  duration_ms: number;
  ran_at: string;
  source?: string;
  started_at?: string;
  finished_at?: string | null;
};

export type WorkerActivityResponse = {
  ok: boolean;
  workers: WorkerActivityItem[];
  recent_runs: WorkerActivityRun[];
  activity_days: WorkerActivityDay[];
  resource: {
    status: string;
    workload: string | null;
    reason: string | null;
  };
  checked_at: string;
};

export type ServiceLogsResponse = {
  ok: boolean;
  service: string;
  label: string;
  source: string;
  lines: string[];
};

export type SqliteBackupResponse = {
  ok: boolean;
  snapshot_dir: string;
  databases: Array<{ name: string; size_kb: number }>;
  pruned_old_snapshots: number;
  created_at: string;
};

export type LearnedCandidateItem = {
  id: number;
  kind: "rule" | "causal_edge";
  category: string;
  lesson_or_cause: string;
  relation: string;
  effect: string;
  confidence: number;
  source_loop: string;
  source_ref: string;
  status: "candidate" | "approved" | "rejected" | "rolled_back";
  created_at: string;
  decided_at?: string | null;
};

export type ReflexionLessonItem = {
  id: number;
  trigger_keywords: string;
  symptom: string;
  root_cause: string;
  preventive_rule: string;
  source: string;
  times_recalled: number;
  created_at: string;
};

export type PredictionItem = {
  id: number;
  claim: string;
  domain: string;
  probability: number;
  due_date: string;
  causal_cause: string;
  causal_effect: string;
  status: "open" | "correct" | "incorrect" | "void";
  outcome_note: string;
  brier_score: number | null;
  created_at: string;
  resolved_at?: string | null;
};

export type KnowledgeGapItem = {
  id: number;
  topic: string;
  reason: string;
  source_ref: string;
  priority: number;
  status: "open" | "researched" | "dismissed";
  research_summary: string;
  created_at: string;
  resolved_at?: string | null;
};

export type SkillDraftItem = {
  id: number;
  slug: string;
  name: string;
  description: string;
  markdown_content: string;
  vetter_passed: boolean;
  vetter_notes: string[];
  evidence_count: number;
  status: "pending" | "installed" | "rejected";
  installed_path: string;
  created_at: string;
};

export type DreamRunItem = {
  id: number;
  threads_scanned: number;
  notes_scanned: number;
  rules_proposed: number;
  edges_proposed: number;
  gaps_found: number;
  summary: string;
  ran_at: string;
};

export type MarketAssetTicker = {
  symbol: string;
  name: string;
  kind: "crypto" | "gold";
  price_usd: number;
  price_idr: number;
  unit_idr?: string;
  change_24h: number;
};

export type LiveMarketsResponse = {
  ok: boolean;
  source: string;
  stale: boolean;
  usd_idr: number;
  assets: MarketAssetTicker[];
  checked_at: string;
};

export type PersonalFactItem = {
  id: number;
  category: string;
  fact: string;
  evidence: string;
  confidence: number;
  times_recalled: number;
  status: string;
  created_at: string;
  updated_at: string;
  first_mentioned_at?: string | null;
  event_time_start?: string | null;
  event_time_end?: string | null;
  event_time_precision?: string;
  temporal_expression?: string;
  source_platform?: string;
  conversation_id?: string;
  message_id?: string;
  valid_from?: string | null;
  valid_to?: string | null;
  last_discussed_at?: string | null;
  last_confirmed_at?: string | null;
  tier?: number;
  sensitivity?: string;
  superseded_by?: number | null;
  history_json?: string;
};

export type EpisodeItem = {
  episode_id: string;
  source_platform: string;
  conversation_id: string;
  message_id: string;
  source_timestamp?: string | null;
  source_timestamp_known: boolean;
  event_date?: string | null;
  event_date_end?: string | null;
  event_date_precision: string;
  temporal_expression: string;
  topic: string;
  summary: string;
  decisions: string[];
  unresolved: string[];
  tasks: string[];
  discussed_when: string;
  confidence: number;
  related_episode_ids: string[];
};

export type InterestSignalItem = {
  topic: string;
  count: number;
  last_seen: string;
  last_crawled_at?: string | null;
};

export type WebLearningItem = {
  id: number;
  query: string;
  summary: string;
  sources: Array<{ title: string; url: string }>;
  note_key: string;
  created_at: string;
};

export type DailyLearningGrowth = {
  date: string;
  facts_today: number;
  web_today: number;
  gaps_researched_today: number;
  total_personal_facts: number;
  total_web_learnings: number;
};

export type VectorStatusResponse = {
  ok: boolean;
  enabled: boolean;
  qdrant_reachable: boolean;
  qdrant_url: string;
  collection: string;
  points_count: number;
  indexed_docs_by_kind: Record<string, number>;
  embed_model: string;
  embedder_loaded: boolean;
  embedder_error?: string | null;
  rerank_model: string;
  reranker_loaded: boolean;
  reranker_error?: string | null;
  circuit_open: boolean;
  last_error?: string | null;
  query_cache_size: number;
  query_cache_hits: number;
  query_cache_misses: number;
  pending_upserts?: number;
  pending_deletions?: number;
  checked_at: string;
};

export type LearningStatusResponse = {
  ok: boolean;
  installed_learning_skills: string[];
  calibration: {
    total: number;
    open: number;
    scored: number;
    correct: number;
    accuracy_pct: number;
    mean_brier: number | null;
  };
  pending_approvals: number;
  open_gaps_count: number;
  candidates: LearnedCandidateItem[];
  reflexions: ReflexionLessonItem[];
  predictions: PredictionItem[];
  gaps: KnowledgeGapItem[];
  skill_drafts: SkillDraftItem[];
  dream_runs: DreamRunItem[];
  personal_facts?: PersonalFactItem[];
  interest_signals?: InterestSignalItem[];
  web_learnings?: WebLearningItem[];
  daily_growth?: DailyLearningGrowth;
  checked_at: string;
};

export type WorldStateEntry = {
  value: unknown;
  source: string;
  observed_at: string;
  freshness: "fresh" | "aging" | "stale" | "expired" | "unknown";
  confidence: number;
  state_kind: "confirmed" | "last_known" | "inferred" | "historical" | "unknown";
};

export type WorldStateResponse = {
  ok: boolean;
  generated_at: string;
  domains: Record<string, Record<string, WorldStateEntry>>;
  ambient_sessions: Array<{
    session_id: string;
    device_label: string;
    context: Record<string, unknown>;
    expires_at: string;
  }>;
};

export type PersonalGoalItem = {
  id: string;
  title: string;
  domain: string;
  priority: number;
  status: string;
  progress_pct: number;
  linked_project_id: string;
  due_at: string;
  updated_at: string;
};

export type PersonalProjectItem = {
  id: string;
  name: string;
  branch: string;
  summary: string;
  status: string;
  decisions: Array<{ decision: string; rationale: string; recorded_at: string }>;
  next_actions: string[];
  updated_at: string;
};

export type ProactiveNotificationItem = {
  id: string;
  topic: string;
  title: string;
  body: string;
  urgency: string;
  relevance_score: number;
  status: string;
  feedback: string;
  created_at: string;
};

export type AutomationRuleItem = {
  id: string;
  name: string;
  event_type: string;
  action_type: string;
  enabled: boolean;
  run_count: number;
  last_triggered_at: string;
};

export type PersonalOSSearchMode = "exact" | "hybrid" | "semantic";

export type PersonalOSSearchHit = {
  key: string;
  source_type: string;
  title: string;
  snippet: string;
  trust_level: string;
  observed_at: string;
  score: number;
  url?: string;
  account_key?: string;
  platform?: string;
};

export type PersonalOSSearchResponse = {
  ok: boolean;
  query: string;
  mode: PersonalOSSearchMode;
  sources?: string[];
  count: number;
  hits: PersonalOSSearchHit[];
  gmail_searched?: boolean;
};

export type WebResearchSessionSummary = {
  id: string;
  topic: string;
  mode: string;
  status: string;
  stage: string;
  note_key: string;
  dossier_id: string;
  created_at: string;
  updated_at: string;
};

export type WebResearchSessionDetail = WebResearchSessionSummary & {
  queries: Array<{ query: string; locale?: string; purpose?: string }>;
  sources: WebResearchSourceItem[];
  contradictions: string[];
  report_markdown: string;
  claims?: Array<Record<string, unknown>>;
  error?: string;
};

export type ContentResolution = {
  ok: boolean;
  canonical_url: string;
  platform: string;
  content_type: string;
  title?: string;
  creator_or_publisher?: string;
  published_at?: string;
  caption_or_description?: string;
  text_excerpt?: string;
  thumbnail_url?: string;
  embed_url?: string;
  available_transcript?: string;
  actual_retrieved_media: boolean;
  retrieval_timestamp?: string;
  retrieval_method?: string[];
  access_restrictions?: string[];
  evidence_completeness: string;
  trust_level?: string;
};

export type ContentInboxItem = {
  id: string;
  kind: string;
  source_channel: string;
  raw_content: string;
  classification: string;
  routed_to: string;
  status: string;
  metadata: Record<string, unknown> & { resolution?: ContentResolution; original_source_url?: string; platform?: string };
  created_at: string;
};

export type PersonalTaskSession = {
  id: string;
  title: string;
  status: string;
  current_step: number;
  steps: Array<{ id?: string; name: string; status: string; action_type?: string }>;
  retries: number;
  max_retries: number;
  last_error: string;
  updated_at: string;
};

export type PersonalDailyBriefing = {
  ok: boolean;
  suppressed: boolean;
  reason?: string;
  generated_at: string;
  active_goals: Array<{ title: string; priority: number; progress_pct: number }>;
  active_projects: Array<{ name: string; branch: string; summary: string }>;
  open_tasks_count: number;
  top_tasks: string[];
  overdue_deadlines: Array<{ title: string; due_at: string; source_type: string; overdue: boolean }>;
  upcoming_deadlines: Array<{ title: string; due_at: string; source_type: string; overdue: boolean }>;
  campus_preparation?: Array<{
    title: string;
    source_url: string;
    due_at: string;
    course: string;
    observed_at: string;
    reason: string;
    suggested_action: string;
  }>;
  top_intel: Array<{ title: string; category: string }>;
};

export type PersonalOSIntegrationHealth = {
  ok: boolean;
  overall: string;
  checked_at: string;
  checks: Array<{ id: string; status: string; details: string; recovery?: string }>;
};

export type PersonalResearchDossier = {
  id: string;
  topic: string;
  summary: string;
  findings: string[];
  sources: unknown[];
  next_actions: string[];
  created_at: string;
  updated_at: string;
};

export type PersonalTimelineEvent = {
  id: number;
  event_type: string;
  domain: string;
  title: string;
  details: string;
  source: string;
  created_at: string;
};

export type AlertRuleItem = {
  id: number;
  label: string;
  kind: "market_price_idr" | "market_price_usd" | "market_change_abs" | "commute_rain" | "bom_target";
  target: string;
  operator: "lte" | "gte";
  threshold: number;
  cooldown_minutes: number;
  enabled: number;
  last_triggered_at?: string | null;
  created_at: string;
};

export type AlertEventItem = {
  id: number;
  rule_key: string;
  title: string;
  message: string;
  delivered_telegram: number;
  created_at: string;
};

export type ProactiveAlertsResponse = {
  ok: boolean;
  rules: AlertRuleItem[];
  events: AlertEventItem[];
};

export type CustomCalendarEventItem = {
  id: string;
  title: string;
  start_iso: string;
  end_iso: string;
  notes: string;
  all_day?: boolean;
  timezone?: string;
  recurrence_rule?: string;
  reminder_minutes?: number;
  task_id?: string | null;
  revision?: number | string;
  updated_at?: string;
  exceptions?: Array<{
    occurrence_start: string;
    cancelled: boolean;
    overrides?: Partial<CustomCalendarEventItem>;
  }>;
  source?: "aoi" | string;
  read_only?: boolean;
  url?: string | null;
  created_at?: string;
};

export type UnifiedCalendarEvent = CustomCalendarEventItem & {
  source: "aoi" | "task" | "campus" | "google" | "system" | string;
  read_only?: boolean;
  account_key?: string;
  account_label?: string;
  calendar_id?: string;
  calendar_name?: string;
  external_id?: string;
  schedule_detail?: string;
  last_sync_at?: string | null;
  stale?: boolean;
};

export type UnifiedCalendarSnapshot = {
  ok: boolean;
  events: CustomCalendarEventItem[];
  tasks: PocketDockTask[];
  task_source: string;
  system_schedules: UnifiedCalendarEvent[];
  campus_events: UnifiedCalendarEvent[];
  google_events: UnifiedCalendarEvent[];
  google_status: {
    available?: boolean;
    accounts?: Array<{
      account_key: string;
      label: string;
      connected: boolean;
      calendar_access: boolean;
      calendars: Array<{
        id: string;
        name: string;
        selected: boolean;
        last_sync_at?: string | null;
        last_error?: string | null;
      }>;
    }>;
  };
};

export type GoogleCalendarRecord = {
  id: string;
  name: string;
  timezone: string;
  color_id?: string | null;
  primary_calendar: boolean;
  selected: boolean;
  access_role: string;
  last_sync_at?: string | null;
  last_error?: string | null;
};

export type GithubActivityResponse = {
  ok: boolean;
  username: string;
  cached?: boolean;
  stale?: boolean;
  error?: string;
  repos: Array<{
    name: string;
    language?: string | null;
    stars: number;
    open_issues: number;
    pushed_at: string;
    url: string;
  }>;
  events: Array<{
    type: string;
    repo: string;
    created_at: string;
    summary: string;
  }>;
  checked_at?: string;
};

export type GmailDigestResponse = {
  ok: boolean;
  configured: boolean;
  note?: string;
  error?: string;
  messages: Array<{
    subject: string;
    from: string;
    date: string;
  }>;
  checked_at?: string;
};

export type MorningPodcastResponse = {
  ok: boolean;
  filename?: string;
  size_kb?: number;
  script: string;
  telegram_sent?: boolean;
  error?: string;
  generated_at?: string;
};

export type UrlDigestResponse = {
  ok: boolean;
  title?: string;
  url: string;
  tldr?: string;
  note_key?: string;
  error?: string;
  digested_at?: string;
};

export type UniversalClipboardResponse = {
  ok: boolean;
  text: string;
  device: string;
  updated_at: string;
};

export type DeepResearchResponse = {
  ok: boolean;
  topic: string;
  report: string;
  sources_counts: { local: number; web: number; arxiv: number };
  note_key: string;
  generated_at: string;
};

export type WeeklyWrappedResponse = {
  ok: boolean;
  week: string;
  markdown: string;
  telegram_sent: boolean;
  generated_at: string;
};

export type WebResearchSourceItem = {
  index: number;
  title: string;
  url: string;
  domain?: string;
  published_at?: string;
  retrieved_at?: string;
  source_status: "live" | "cached" | "revalidated_304" | "stale_fallback" | "snippet_only";
  read_mode: "full_page" | "snippet_only";
  authority_tier: string;
  excerpt: string;
};

export type WebResearchResponse = {
  ok: boolean;
  session_id: string;
  topic: string;
  status: string;
  queries: Array<{ query: string; locale: string; purpose: string }>;
  internal_hits: number;
  opened_pages: number;
  total_sources: number;
  sources: WebResearchSourceItem[];
  contradictions: string[];
  privacy_redactions: string[];
  report: string;
  note_key: string;
  dossier_id: string;
  completed_at: string;
};

export type WebCacheStatsResponse = {
  ok: boolean;
  search_cache_entries: number;
  search_cache_total_hits: number;
  http_cache_entries: number;
  http_cache_size_kb: number;
  http_cache_total_hits: number;
  research_sessions_count: number;
  research_claims_count: number;
  today_search_hit_rate_pct: number;
  today_fetch_hit_rate_pct: number;
  checked_at: string;
};

export type CurationRecommendation =
  | "RETAIN"
  | "REFRESH"
  | "VERIFY"
  | "MERGE"
  | "CONSOLIDATE"
  | "ARCHIVE"
  | "QUARANTINE"
  | "PROTECT"
  | "REMOVE_CANDIDATE";

export type KnowledgeCurationInventory = {
  checked_at: string;
  raw_feed_items_scanned: number;
  crawl_batches: number;
  unique_articles: number;
  articles_by_status: Record<string, number>;
  canonical_nodes: {
    total: number;
    verified: number;
    unverified: number;
    active: number;
    stale: number;
    expired: number;
    archived: number;
    quarantined: number;
    protected: number;
    superseded: number;
    duplicate_title_groups: number;
    duplicate_extra_nodes: number;
    by_status: Record<string, number>;
    by_category: Record<string, number>;
    by_lifecycle_class: Record<string, number>;
  };
  indexing: {
    fts_indexed: number;
    vector_indexed: number;
    vector_unindexed: number;
    vector_index_eligible: number;
    vector_index_ineligible: number;
    vector_sync_ledger_known: boolean;
    qdrant_reachable: boolean | null;
    qdrant_points_count: number | null;
  };
  review_queue: {
    pending_total: number;
    pending_removal_candidates: number;
    by_recommendation: Record<string, number>;
  };
  tombstones: {
    total: number;
    partial_reconciliation: number;
  };
  usage_telemetry: Record<string, { count: number; distinct_nodes: number }>;
};

export type KnowledgeCurationQueueItem = {
  queue_id: number;
  node_id: number;
  node_exists: boolean;
  title: string;
  content_preview: string;
  category: string;
  node_status: string;
  sources: Array<{ url?: string; domain?: string; trust_score?: number; title?: string }>;
  age_days: number;
  first_seen?: string | null;
  last_updated?: string | null;
  ttl_expires_at?: string | null;
  freshness: "fresh" | "expired" | "no_ttl";
  is_pinned: boolean;
  is_protected: boolean;
  lifecycle_class: string;
  usage_history: Record<string, number>;
  recommendation: CurationRecommendation;
  decision_status: string;
  reason: string;
  evidence: string[];
  stage_a: Record<string, unknown>;
  stage_b: Record<string, unknown>;
  conflicting_node_ids: number[];
  superseding_node_id?: number | null;
  superseding_node?: {
    id: number;
    title: string;
    category: string;
    status: string;
    corroboration_count: number;
  } | null;
  dependencies: Record<string, unknown>;
  estimated_impact: string;
  evaluated_at: string;
  reviewed_at?: string | null;
  reviewed_by?: string | null;
  review_note?: string;
  override_action?: string | null;
  is_irreversible: boolean;
};

export type KnowledgeCurationQueueResponse = {
  pending_total: number;
  pending_by_recommendation: Record<string, number>;
  total: number;
  limit: number;
  offset: number;
  items: KnowledgeCurationQueueItem[];
  checked_at: string;
};

export type KnowledgeCurationRunResult = {
  ok: boolean;
  run_id: string;
  mode: string;
  dry_run: boolean;
  started_at: string;
  finished_at: string;
  nodes_scanned: number;
  stage_b_evaluated: number;
  llm_calls: number;
  counts: Record<string, number>;
  summary: string;
  permanent_deletions_executed: number;
  flagged_count: number;
};

export type CapabilityExecStats = {
  invocations: number;
  successes: number;
  errors: number;
  avg_latency_ms: number;
  last_latency_ms?: number;
  last_called_at?: string | null;
  last_verified_at?: string | null;
  last_error?: string | null;
};

export type AoiNativeCapability = {
  id: string;
  name: string;
  domain: string;
  category: string;
  provider: "aoi_native";
  ownership: "primary" | "complement";
  description: string;
  primary: string;
  fallback: string;
  dependencies: string[];
  tools: string[];
  installed: boolean;
  enabled: boolean;
  configured: boolean;
  missing_config: string[];
  authorization_status: string;
  authorized: boolean;
  operational: boolean;
  tools_detail: {
    name: string;
    disabled_by_user: boolean;
    invocations: number;
    last_latency_ms: number;
    last_verified_at?: string | null;
  }[];
  last_verified_at?: string | null;
  stats: CapabilityExecStats;
};

export type OpenClawPluginTool = {
  capability_id: string;
  tool_id: string;
  label: string;
  description: string;
  mutating: boolean;
  side_effect: "read_only" | "state_changing";
  authorization_status: string;
  authorized_direct: boolean;
  disabled_by_user: boolean;
  operational: boolean;
  policy_reason: string;
  stats: CapabilityExecStats;
};

export type OpenClawPluginRecord = {
  id: string;
  name: string;
  version: string;
  origin: string;
  package_name: string;
  provider: "openclaw_gateway";
  classification:
    | "callable_tools"
    | "runtime_hook"
    | "channel_plugin"
    | "provider_plugin"
    | "background_service"
    | "unconfigured_tool_plugin"
    | "extension_module";
  description: string;
  installed: boolean;
  enabled: boolean;
  configured: boolean;
  missing_config: string[];
  runtime_state: string;
  authorization_status: string;
  authorized: boolean;
  operational: boolean;
  can_authorize: boolean;
  can_toggle_enabled: boolean;
  primary_owner: string;
  fallback: string;
  tools: OpenClawPluginTool[];
  tool_count: number;
  read_only_tool_count: number;
  last_verified_at?: string | null;
  stats: CapabilityExecStats;
};

export type WorkspaceSkillRecord = {
  slug: string;
  name: string;
  description: string;
  provider: string;
  trust_level: string;
};

export type OwnershipMatrixEntry = {
  domain: string;
  primary: string;
  complement: string;
  rationale: string;
};

export type CapabilitiesRegistryResponse = {
  ok: boolean;
  summary: {
    gateway_reachable: boolean;
    gateway_token_configured: boolean;
    discovery_transport: string;
    discovery_ms: number | null;
    checked_ts: number;
    aoi_native_count: number;
    openclaw_plugins_count: number;
    openclaw_authorized_plugins_count: number;
    openclaw_callable_authorized_tools: number;
    openclaw_awaiting_approval_plugins: number;
    openclaw_unconfigured_plugins: number;
    openclaw_total_discovered_tools: number;
    workspace_skills_count: number;
    openclaw_dreaming_active: boolean;
  };
  aoi_capabilities: AoiNativeCapability[];
  openclaw_plugins: OpenClawPluginRecord[];
  openclaw_core_tools: OpenClawPluginTool[];
  workspace_skills: WorkspaceSkillRecord[];
  ownership_matrix: OwnershipMatrixEntry[];
  continuity: {
    web_primary_store: string;
    telegram_live_channel: string;
    telegram_session?: {
      key: string;
      channel: string;
      display_name: string;
      updated_at_ms?: number | null;
    } | null;
    inbound_mirror: string;
    outbound_delivery: string;
    aoi_telegram_configured: boolean;
    aoi_telegram_events_recent: number;
    circular_sync_guard: string;
    workboard_boundary: string;
    openclaw_cron_jobs: {
      id: string;
      key: string;
      name: string;
      enabled: boolean;
      last_status?: string | null;
      last_duration_ms?: number | null;
      running: boolean;
    }[];
  };
  resources: {
    available: boolean;
    cgroup_status?: string;
    memory_current_mb?: number | null;
    memory_peak_mb?: number | null;
    memory_max_mb?: number | null;
    host_available_mb?: number | null;
    memory_events?: Record<string, number>;
    pressure_some_avg10?: number | null;
    pressure_full_avg10?: number | null;
    active_workload?: string | null;
    openclaw_dreaming_active?: boolean;
    recent_denials?: Record<string, unknown>[];
  };
  policy: {
    version: number;
    approved_plugins: string[];
    approved_core_read_tools: string[];
    disabled_tools: string[];
    updated_at: string;
  };
};

export type AiLeaderboardEntry = {
  entry_key: string;
  entity_type: "model" | "agent";
  benchmark_id: string;
  name: string;
  provider: string;
  model_version?: string | null;
  release_date?: string | null;
  reasoning_config?: string | null;
  agent_harness?: string | null;
  score: number | null;
  rank: number | null;
  input_price_per_1m: number | null;
  output_price_per_1m: number | null;
  cached_input_price_per_1m: number | null;
  blended_price_per_1m: number | null;
  value_index: number | null;
  context_window: number | null;
  speed_tps: number | null;
  ttft_ms: number | null;
  open_weight: boolean;
  verification: "independent" | "vendor_reported" | string;
  source_name: string;
  source_url: string;
  docs_url?: string | null;
  benchmark_version?: string | null;
  eval_date?: string | null;
  last_verified_at: string;
};

export type AiLandscapeResponse = {
  ok: boolean;
  entity_type: "model" | "agent";
  benchmark: {
    id: string;
    name: string;
    entity_type: "model" | "agent";
    source_name: string;
    source_url: string;
    methodology: string;
    unit: string;
  };
  available_benchmarks: Array<{
    id: string;
    name: string;
    entity_type: "model" | "agent";
    source_name: string;
    source_url: string;
    methodology: string;
    unit: string;
  }>;
  stale: boolean;
  count: number;
  items: AiLeaderboardEntry[];
  sources: Array<{
    source_id: string;
    source_name: string;
    source_url: string;
    benchmark_version?: string | null;
    status: string;
    item_count: number;
    fetched_at: string;
    error?: string | null;
  }>;
  methodology_notes: {
    separation_rule: string;
    value_formula: string;
    missing_fields: string;
  };
};

export type GoogleAccountRecord = {
  account_key: "college_workspace" | "personal_drive" | string;
  label: string;
  namespace: string;
  description: string;
  google_sub?: string | null;
  email?: string | null;
  display_name?: string | null;
  status: "disconnected" | "connected" | "expired" | string;
  token_health?: "healthy" | "testing_expiring_soon" | "reauthorization_required" | "disconnected" | string;
  connected: boolean;
  calendar_access?: boolean;
  calendar_write_access?: boolean;
  gmail_access?: boolean;
  docs_access?: boolean;
  scopes: string[];
  has_write_scope: boolean;
  missing_optional_scopes?: string[];
  indexing_enabled: boolean;
  auto_sync_enabled: boolean;
  indexing_paused: boolean;
  storage_used_bytes?: number | null;
  storage_limit_bytes?: number | null;
  selected_targets_count: number;
  indexed_docs_count: number;
  connected_at?: string | null;
  last_sync_at?: string | null;
  last_error?: string | null;
  last_sync_run?: {
    id: number;
    kind: string;
    status: string;
    started_at: string;
    finished_at?: string | null;
    discovered_count: number;
    processed_count: number;
    indexed_count: number;
    skipped_count: number;
    error_count: number;
    detail: string;
  } | null;
};

export type GoogleAccountsResponse = {
  ok: boolean;
  oauth: {
    configured: boolean;
    has_client_id: boolean;
    has_client_secret: boolean;
    redirect_uri: string;
    setup_steps: string[];
  };
  accounts: GoogleAccountRecord[];
};

export type GoogleDriveFileItem = {
  id: string;
  name: string;
  mime_type: string;
  extension?: string | null;
  is_folder: boolean;
  size_bytes?: number | null;
  created_time?: string | null;
  modified_time?: string | null;
  web_view_link?: string | null;
  thumbnail_link?: string | null;
  parents: string[];
  starred?: boolean;
  shared?: boolean;
  owner_name?: string | null;
  owner_email?: string | null;
  can_edit?: boolean;
  can_trash?: boolean;
  can_download?: boolean;
  indexable: boolean;
  selected_for_index: boolean;
  indexed: boolean;
};

export type GoogleRichPreviewResponse = {
  ok: boolean;
  error?: string;
  account_key?: string;
  file_id?: string;
  name?: string;
  mime_type?: string;
  extension?: string | null;
  size_bytes?: number | null;
  created_time?: string | null;
  modified_time?: string | null;
  web_view_link?: string | null;
  thumbnail_link?: string | null;
  starred?: boolean;
  shared?: boolean;
  owner_name?: string | null;
  stream_url?: string;
  pdf_stream_url?: string;
  download_url?: string;
  kind?: "image" | "pdf" | "video" | "audio" | "spreadsheet" | "presentation" | "markdown" | "code" | "text" | "archive" | "unsupported";
  content?: string;
  headings?: string[];
  language?: string;
  line_count?: number;
  truncated?: boolean;
  reason?: string;
  sheets?: Array<{
    name: string;
    headers: string[];
    rows: string[][];
    total_rows: number;
    truncated?: boolean;
  }>;
  slides?: Array<{
    index: number;
    title: string;
    bullets: string[];
    notes?: string;
  }>;
  total_slides?: number;
  entries?: Array<{
    name: string;
    size_bytes: number;
    compressed_bytes: number;
    is_dir: boolean;
  }>;
  total_entries?: number;
};

export type GoogleFolderStatsResponse = {
  ok: boolean;
  error?: string;
  account_key?: string;
  folder_id?: string;
  recursive?: boolean;
  immediate_files: number;
  immediate_folders: number;
  immediate_size_bytes: number;
  total_files: number;
  total_folders: number;
  total_size_bytes: number;
  workspace_native_docs: number;
  truncated?: boolean;
  calculated_at?: string;
  cached?: boolean;
};

export type GoogleIndexedDocItem = {
  doc_key: string;
  account_key: string;
  namespace: string;
  file_id: string;
  file_name: string;
  doc_path: string;
  mime_type: string;
  source_url: string;
  modified_time?: string | null;
  char_count: number;
  chunk_count: number;
  indexed_at: string;
  status: string;
};

export type GoogleCollegeOverviewResponse = {
  ok: boolean;
  error?: string;
  account_key: string;
  fetched_at?: string;
  emails: Array<{ id: string; subject: string; from: string; date: string; snippet: string; url: string }>;
  events: Array<{ id: string; summary: string; start?: string | null; end?: string | null; meet_link?: string | null; html_link?: string | null }>;
  courses: Array<{ id: string; name: string; section?: string | null; link?: string | null }>;
  assignments: Array<{ id: string; course: string; title: string; due_date?: string | null; link?: string | null }>;
  warnings?: string[];
};

export type VaultCategory =
  | "vps_server"
  | "email"
  | "api_key"
  | "cloud_account"
  | "database"
  | "web_login"
  | "ssh_key"
  | "domain_dns"
  | "finance_billing"
  | "software_license"
  | "wifi_network"
  | "other";

export type VaultEnvironment = "prod" | "staging" | "dev" | "personal" | "work";

export interface VaultCustomField {
  label: string;
  value: string;
  is_secret: boolean;
}

export interface VaultSecretsPayload {
  password?: string;
  api_key?: string;
  token?: string;
  private_key?: string;
  recovery_codes?: string;
  totp_secret?: string;
  connection_string?: string;
  secret_notes?: string;
  custom_fields?: VaultCustomField[];
}

export interface VaultItemMetadata {
  id: string;
  title: string;
  category: VaultCategory;
  provider: string;
  environment: VaultEnvironment;
  username: string;
  email: string;
  host: string;
  private_ip: string;
  tailscale_ip: string;
  port: string;
  url: string;
  tags: string[];
  public_fields: VaultCustomField[];
  secret_keys: string[];
  has_secret: boolean;
  notes: string;
  password_strength: "none" | "weak" | "good" | "strong";
  password_reused: boolean;
  pinned: boolean;
  expires_at: string;
  rotate_every_days: number;
  last_rotated_at: string;
  history_count: number;
  expiry_status: "none" | "ok" | "expiring_soon" | "expired" | "invalid";
  days_until_expiry: number | null;
  rotation_overdue: boolean;
  created_at: string;
  updated_at: string;
  deleted_at: string;
}

export interface VaultStatusResponse {
  ok: boolean;
  total_active: number;
  trash_count: number;
  by_category: Record<string, number>;
  by_environment: Record<string, number>;
  encryption_backend: string;
  key_source: string;
  categories: VaultCategory[];
  environments: VaultEnvironment[];
  health: {
    expired: number;
    expiring_soon: number;
    rotation_overdue: number;
    weak_passwords: number;
    reused_passwords: number;
  };
}

export interface VaultRevealResponse {
  id: string;
  title: string;
  secrets: VaultSecretsPayload;
  history: Array<{
    version_id: number;
    secret_keys: string[];
    created_at: string;
  }>;
}

export interface VaultAuditEvent {
  id: number;
  item_id: string;
  item_title: string;
  action: string;
  actor: string;
  detail: string;
  created_at: string;
}

export interface BeamShareInfo {
  token: string;
  expires_at: string;
  max_downloads: number;
  downloads: number;
}

export interface BeamItem {
  id: string;
  kind: "file" | "snippet";
  direction: "aoi_to_telegram" | "telegram_to_aoi" | "local_drop";
  filename: string;
  mime_type: string;
  content_format?: string;
  language?: string;
  rich_html?: string;
  word_count?: number;
  est_tokens?: number;
  size_bytes: number;
  size_human: string;
  sha256: string;
  snippet_text: string;
  caption: string;
  tags: string[];
  pinned: boolean;
  previewable: boolean;
  telegram_status: string;
  telegram_detail: string;
  download_count: number;
  expires_at: string;
  created_at: string;
  updated_at: string;
  deleted_at: string;
  active_shares: BeamShareInfo[];
}

export interface BeamStatusResponse {
  ok: boolean;
  active_count: number;
  trash_count: number;
  from_telegram_count: number;
  to_telegram_count: number;
  pending_uploads: number;
  used_bytes: number;
  used_human: string;
  quota_bytes: number;
  quota_human: string;
  disk_free_human: string;
  chunk_size_bytes: number;
  telegram_direct_limit_mb: number;
  telegram_configured: boolean;
  telegram_inbound_dedicated: boolean;
}

export interface FleetSystemInfo {
  id: string;
  name: string;
  host: string;
  status: string;
  cpu_pct: number;
  mem_pct: number;
  disk_pct: number;
  uptime_s: number;
  cores: number;
  agent_version: string;
}

export interface WebWatcherItem {
  id: string;
  label: string;
  url: string;
  selector_keyword: string;
  check_interval_min: number;
  notify_telegram: number;
  enabled: number;
  last_status: number;
  last_excerpt: string;
  last_checked_at: string;
  last_changed_at: string;
  change_count: number;
  last_error: string;
}

export interface HubOverviewResponse {
  ok: boolean;
  fleet: {
    ok: boolean;
    beszel_url: string;
    source: string;
    error: string;
    systems: FleetSystemInfo[];
    alerts: Array<{ severity: string; system: string; message: string }>;
    checked_at: string;
  };
  kulon: {
    ok: boolean;
    region: string;
    cache: { present: boolean; updated_at: string; courses: number; pending_items: number };
    live_probe: { checked: boolean; reachable?: boolean; http_status?: number; cloudflare_blocked?: boolean; error?: string };
  };
  watchers: { watchers: WebWatcherItem[]; total: number };
  renewals: {
    ok: boolean;
    urgent_count: number;
    upcoming_count: number;
    rotation_due_count: number;
    urgent: Array<{ id: string; title: string; category: string; expires_at: string; days_until_expiry: number | null }>;
    upcoming: Array<{ id: string; title: string; category: string; expires_at: string; days_until_expiry: number | null }>;
    rotation_due: Array<{ id: string; title: string; category: string }>;
  };
}

export interface ControlFeatureItem {
  feature_id: string;
  function_name: string;
  human_name: string;
  human_desc: string;
  category: string;
  uses_llm_tokens: boolean;
  token_sources: string[];
  can_run_now: boolean;
  enabled: boolean;
  live_state: "running" | "active" | "sleeping" | "paused" | "budget_capped";
  in_schedule_window: boolean;
  schedule_enabled: boolean;
  active_start_wib: string;
  active_end_wib: string;
  days_of_week: string[];
  interval_minutes: number;
  daily_token_cap: number;
  tokens_today: number;
  tokens_month: number;
  uptime_seconds: number;
  last_started_at: string;
  paused_at: string;
  paused_reason: string;
  last_run_at: string;
  last_run_duration_ms: number;
  last_run_status: string;
  last_run_note: string;
  total_runs: number;
  total_runtime_seconds: number;
}

export interface ControlTimelineDay {
  date_wib: string;
  turns: number;
  prompt_tokens: number;
  cached_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  total_latency_ms: number;
}

export interface ControlOverviewResponse {
  ok: boolean;
  usage: {
    date_wib: string;
    month_wib: string;
    today: { turns: number; prompt_tokens: number; cached_tokens: number; completion_tokens: number; total_tokens: number };
    month: { turns: number; prompt_tokens: number; cached_tokens: number; completion_tokens: number; total_tokens: number };
    all_time: { turns: number; prompt_tokens: number; cached_tokens: number; completion_tokens: number; total_tokens: number };
    by_source_month: Array<{ source: string; turns: number; total_tokens: number }>;
    by_model_month: Array<{ model: string; provider: string; turns: number; total_tokens: number }>;
  };
  timeline: ControlTimelineDay[];
  features: ControlFeatureItem[];
  events: Array<{ id: number; feature_id: string; action: string; detail: string; created_at: string }>;
  intel_scheduler_running: boolean;
  browser_enabled: boolean;
}

export interface AwarenessFact<T = unknown> {
  value: T;
  source: string;
  verified_at: string;
  verification_method: string;
  confidence: string;
}

export interface AwarenessCapabilityItem {
  id: string;
  label: string;
  category: string;
  purpose: string;
  authoritative_owner: string;
  execution_environment: string;
  operational_state:
    | "installed"
    | "registered"
    | "configured"
    | "authorized"
    | "enabled"
    | "healthy"
    | "degraded"
    | "unavailable"
    | "disabled"
    | "awaiting_approval";
  state_reason: string;
  verification_method: string;
  verified_at: string;
  associated_tools: string[];
  constraints: string[];
  fallback: string;
}

export interface AwarenessChangelogEntry {
  id: number;
  change_id: string;
  created_at: string;
  source: string;
  change_type: string;
  git_commit: string;
  summary: string;
  why: string;
  affected_components: string[];
  added_capabilities: string[];
  removed_capabilities: string[];
  config_changes: string[];
  verification_status: string;
  deployment_status: string;
  known_issues: string;
}

export interface AwarenessOverviewResponse {
  ok: boolean;
  changes_detected?: number;
  manifest: {
    generated_at: string;
    trigger: string;
    app_version: string;
    git: {
      available: boolean;
      commit: string;
      branch: string;
      subject?: string;
      commit_date?: string;
      recent_commits?: Array<{ commit: string; date: string; subject: string }>;
    };
    identity: {
      name: string;
      platform: string;
      role: string;
      system_boundaries: Record<string, string>;
      llm_configuration: Record<string, unknown>;
      auth_model: string;
    };
    infrastructure: {
      verified_at: string;
      summary: string;
      hosting_provider: AwarenessFact<string>;
      hostname: AwarenessFact<string>;
      os_distro: AwarenessFact<string>;
      kernel: AwarenessFact<string>;
      architecture: AwarenessFact<string>;
      cpu: {
        allocated_vcpus: AwarenessFact<number>;
        model: AwarenessFact<string>;
        load_avg_1m_5m_15m: AwarenessFact<number[]>;
      };
      memory: {
        allocated_ram_gb: AwarenessFact<number>;
        available_ram_gb: AwarenessFact<number>;
        used_pct: AwarenessFact<number>;
        pressure: AwarenessFact<string>;
        swap_total_gb: AwarenessFact<number>;
        swap_used_gb: AwarenessFact<number>;
      };
      storage: {
        total_gb: AwarenessFact<number>;
        free_gb: AwarenessFact<number>;
        used_pct: AwarenessFact<number>;
      };
      runtimes: Record<string, string>;
      services: AwarenessFact<Record<string, string>>;
      containers: AwarenessFact<string[]>;
      network_topology: Record<string, unknown>;
    };
    installed_components: {
      verified_at: string;
      python_packages: Array<{ name: string; version: string | null; installed: boolean }>;
      cli_utilities: Record<string, boolean>;
      active_sqlite_databases: Array<{ name: string; size_kb: number }>;
      frontend_dependencies_count: number;
      note: string;
    };
    capabilities: AwarenessCapabilityItem[];
    registered_tools: string[];
    api_routes_count: number;
    architecture_relationships: Array<{ id: string; title: string; flow: string[] }>;
    known_limitations: string[];
  };
  awareness_health: {
    last_manifest_refresh: string | null;
    last_sync_duration_ms: number;
    last_sync_trigger: string;
    failed_syncs_24h: number;
    last_error: string;
    snapshots_retained: number;
    changelog_entries: number;
    stale_warning: boolean;
    stale_reason: string;
  };
  recent_changelog: AwarenessChangelogEntry[];
}

/* ── Unified Canonical Reminder System (Phase A & B) ──────────────────────── */

export type ReminderLifecycleState =
  | "draft"
  | "scheduled"
  | "due"
  | "notification_pending"
  | "notified"
  | "acknowledged"
  | "completed"
  | "snoozed"
  | "escalating"
  | "partially_delivered"
  | "delivery_failed"
  | "cancelled"
  | "expired";

export type ReminderPriority = "low" | "normal" | "high" | "urgent" | "critical";
export type ReminderChannel = "telegram" | "desktop" | "web" | "phone_call";
export type ReminderViewFilter =
  | "all"
  | "upcoming"
  | "due"
  | "overdue"
  | "snoozed"
  | "recurring"
  | "completed"
  | "failed"
  | "history";

export interface ReminderEscalationStep {
  step?: number;
  delay_min: number;
  channel: ReminderChannel;
  require_ack?: boolean;
  ring_duration_sec?: number;
}

export interface ReminderAttemptRecord {
  id: string;
  reminder_id: string;
  job_id: string | null;
  escalation_step_idx: number;
  channel: string;
  scheduled_at_ms: number | null;
  attempted_at_ms: number;
  completed_at_ms: number | null;
  provider: string | null;
  provider_ref: string | null;
  provider_status: string | null;
  result: string;
  failure_reason: string | null;
  retry_count: number;
  cost_estimate_usd: number | null;
  acked_at_ms: number | null;
  metadata: Record<string, unknown>;
}

export type NotificationSeverity =
  | "informational"
  | "low"
  | "normal"
  | "high"
  | "urgent"
  | "critical";

export type NotificationMotionProfile =
  | "none"
  | "fade"
  | "slide"
  | "pulse"
  | "shake_medium"
  | "shake_strong";

export interface NotificationPresentation {
  notification_id: string;
  reminder_id: string;
  task_id: string | null;
  revision: number;
  lifecycle_state: string;
  delivery_status: string;
  severity: NotificationSeverity;
  severity_rank: number;
  label: string;
  attention_level: string;
  outline_token: string;
  outline_hex: string;
  motion_profile: NotificationMotionProfile;
  shake_repeats: number;
  animation_duration_ms: number;
  sound_cue: "none" | "soft" | "chime" | "alert" | "urgent";
  auto_dismiss_ms: number;
  is_overdue: boolean;
  overdue_minutes: number;
  due_label: string;
  actionable: boolean;
  available_actions: string[];
  dismissed: boolean;
}

export interface ReminderSyncEvent {
  seq: number;
  event_id: string;
  reminder_id: string | null;
  event_type: string;
  source_interface: string;
  actor: string;
  revision: number;
  payload: Record<string, unknown> & {
    reminder?: CanonicalReminder;
    notification?: NotificationPresentation;
  };
  created_at_ms: number;
}

export interface CanonicalReminder {
  id: string;
  task_id: string | null;
  event_id: string | null;
  scheduled_at_ms: number | null;
  scheduled_at_iso: string | null;
  timezone: string;
  offset_minutes: number;
  status: string;
  muted: boolean;
  snoozed_until_ms: number | null;
  delivery_status: string;
  created_at_ms: number;
  updated_at_ms: number;
  title: string;
  description: string;
  owner_user_id: string;
  thread_id: string | null;
  source_interface: string;
  entity_type: string | null;
  entity_id: string | null;
  reminder_type: string;
  category: string;
  priority: ReminderPriority;
  lifecycle_state: ReminderLifecycleState;
  rrule: string | null;
  recurrence_id: string | null;
  recurrence_paused: boolean;
  exceptions: string[];
  channels: ReminderChannel[];
  escalation_policy: ReminderEscalationStep[];
  allow_phone_call: boolean;
  ack_required: boolean;
  acknowledged_at_ms: number | null;
  acknowledged_via: string | null;
  completed_at_ms: number | null;
  cancelled_at_ms: number | null;
  snooze_count: number;
  revision: number;
  idempotency_key: string | null;
  last_synced_at_ms: number | null;
  metadata: Record<string, unknown>;
  notification_presentation?: NotificationPresentation;
  project_id?: string | null;
  parent_reminder_id?: string | null;
  location_key?: string | null;
  context?: Record<string, unknown>;
  grouping_key?: string | null;
  attempts?: ReminderAttemptRecord[];
  history?: ReminderSyncEvent[];
}

export interface ReminderListResponse {
  ok: boolean;
  view: string;
  items: CanonicalReminder[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  counts: Record<ReminderViewFilter, number> & {
    active?: number;
    attention?: number;
  };
  latest_seq: number;
}

export interface ReminderSettings {
  owner_key: string;
  timezone: string;
  quiet_hours: {
    enabled: boolean;
    start: string;
    end: string;
    timezone: string;
  };
  default_channels: ReminderChannel[];
  default_escalation: ReminderEscalationStep[];
  default_snooze_minutes: number;
  retry_max_attempts: number;
  phone_call_enabled: boolean;
  phone_provider: string;
  verified_phone_masked: string | null;
  phone_verified: boolean;
  phone_verified_at_ms: number | null;
  ring_duration_sec: number;
  max_call_attempts: number;
  retry_interval_sec: number;
  daily_call_cap: number;
  monthly_call_cap: number;
  call_quiet_hours_policy: "block_all" | "block_unless_wakeup" | "allow_urgent";
  allowed_call_priorities: ReminderPriority[];
  answer_counts_as_ack: boolean;
  grouping_enabled?: boolean;
  grouping_window_min?: number;
  cross_device_dedup_enabled?: boolean;
  notification_animation_enabled?: boolean;
  notch_shake_enabled?: boolean;
  animation_intensity?: "subtle" | "balanced" | "strong";
  sound_enabled?: boolean;
  browser_notifications_enabled?: boolean;
  desktop_notch_enabled?: boolean;
  telegram_delivery_enabled?: boolean;
  reduced_motion_override?: "system" | "always" | "never";
  severity_attention_overrides?: Partial<
    Record<
      NotificationSeverity,
      {
        motion_profile?: NotificationMotionProfile;
        shake_repeats?: number;
        sound_cue?: "none" | "soft" | "chime" | "alert" | "urgent";
      }
    >
  >;
  updated_at_ms?: number | null;
}

export interface ReminderCategorySpec {
  id: string;
  label: string;
  color_token: string;
  default_priority: ReminderPriority;
  default_channels: ReminderChannel[];
  default_escalation: ReminderEscalationStep[];
  is_custom: boolean;
  updated_at_ms: number;
}

export interface ReminderDiagnostics {
  ok: boolean;
  scheduler: {
    ok: boolean;
    worker_id: string;
    counts: Record<string, number>;
    overdue_pending: number;
    next_run_at_ms: number | null;
    open_dead_letters: number;
    recent_errors: Array<{
      job_id: string;
      job_type: string;
      entity_id: string;
      error: string;
      updated_at_ms: number;
    }>;
  };
  reminder_counts: Record<string, number>;
  channels_7d: Record<string, Record<string, number>>;
  dead_letters: Array<{
    id: string;
    job_id: string;
    job_type: string;
    entity_id: string;
    attempts: number;
    last_error: string;
    failed_at_ms: number;
  }>;
  recent_failures: Array<{
    id: string;
    reminder_id: string;
    channel: string;
    result: string;
    failure_reason: string | null;
    attempted_at_ms: number;
  }>;
  last_phone_call: {
    id: string;
    reminder_id: string;
    provider: string | null;
    provider_status: string | null;
    result: string;
    failure_reason: string | null;
    attempted_at_ms: number;
  } | null;
  phone_call_enabled: boolean;
  phone_verified: boolean;
  verified_phone_masked: string | null;
  channel_presence?: ReminderChannelPresence;
  grouping_enabled?: boolean;
  grouping_window_min?: number;
  cross_device_dedup_enabled?: boolean;
  latest_event_seq: number;
  last_scheduler_loop_error?: string | null;
}

export interface ReminderNLPlan {
  action: "create" | "snooze" | "ack" | "cancel" | "complete" | "reschedule" | "mute" | "no_op";
  title?: string;
  description?: string;
  reminder_id?: string;
  scheduled_at_ms?: number | null;
  scheduled_local_iso?: string | null;
  timezone?: string;
  category?: string;
  priority?: ReminderPriority;
  reminder_type?: string;
  rrule?: string | null;
  offset_minutes?: number;
  channels?: ReminderChannel[];
  escalation_policy?: ReminderEscalationStep[];
  allow_phone_call?: boolean;
  ack_required?: boolean;
  minutes?: number;
  confidence?: number;
}

export interface ReminderParseNLResponse {
  ok: boolean;
  intents: string[];
  plans: ReminderNLPlan[];
  executed: Array<Record<string, unknown>>;
  reminders: CanonicalReminder[];
  needs_clarification: boolean;
  clarification_resolved?: boolean;
  clarification_requests: Array<{ field: string; question: string; clause_index?: number }>;
  confidence: number;
  phone_call_warning: string | null;
  conversational_preview: string;
}

export interface ReminderEscalationPreviewStep {
  step_idx: number;
  delay_min: number;
  fire_at_ms: number;
  fire_at_iso: string;
  fire_at_label: string;
  channel: ReminderChannel;
  effective_channel: ReminderChannel;
  require_ack: boolean;
  ring_duration_sec: number | null;
  gated_reason: string | null;
}

export interface ReminderEscalationPreviewResponse {
  ok: boolean;
  timezone: string;
  base_at_ms: number;
  base_at_iso: string;
  phone_ready: boolean;
  stops_immediately_on_ack: boolean;
  steps: ReminderEscalationPreviewStep[];
  warnings: string[];
}

export interface PhoneRingStatusResponse {
  ok: boolean;
  phone_call_enabled: boolean;
  phone_verified: boolean;
  verified_phone_masked: string | null;
  phone_verified_at_ms: number | null;
  provider: string;
  provider_configured: boolean;
  provider_issue: string | null;
  env_kill_switch_enabled: boolean;
  ready_to_dial: boolean;
  ring_duration_sec: number;
  max_call_attempts: number;
  retry_interval_sec: number;
  daily_call_cap: number;
  monthly_call_cap: number;
  daily_used: number;
  monthly_used: number;
  call_quiet_hours_policy: "block_all" | "block_unless_wakeup" | "allow_urgent";
  allowed_call_priorities: ReminderPriority[];
  answer_counts_as_ack: boolean;
  last_call: ReminderDiagnostics["last_phone_call"];
  webhook_url_configured: boolean;
  carrier_limitation_note: string;
}

export interface PhoneVerifyStartResponse {
  ok: boolean;
  verification_id: string;
  phone_masked: string;
  expires_at_ms: number;
  delivery: { delivered: boolean; channel: string; error?: string };
  verification_code_local?: string;
  carrier_limitation_note: string;
}

export interface PhoneVerifyConfirmResponse {
  ok: boolean;
  phone_verified: boolean;
  verified_phone_masked: string;
  phone_verified_at_ms: number;
  phone_call_enabled: boolean;
  next_step: string;
}

export interface PhoneTestRingResponse {
  ok: boolean;
  delivered: boolean;
  provider: string;
  call_sid?: string;
  status: string;
  to_masked?: string;
  ring_duration_sec?: number;
  error?: string;
  error_detail?: string;
  fallback_required?: boolean;
  live_carrier_verified: boolean;
  carrier_limitation_note: string;
}

// ── Next-Generation Reminder Intelligence Types (Phases N1–N6) ────────────────

export interface CommuteProfile {
  id: string;
  label: string;
  origin_key: string;
  origin_label: string;
  destination_key: string;
  destination_label: string;
  destination_aliases: string[];
  travel_mode: "motorbike" | "car" | "transit" | "walk" | "bicycle";
  baseline_minutes: number;
  prep_buffer_minutes: number;
  rain_buffer_minutes: number;
  enabled: boolean;
  notes: string;
  created_at_ms: number;
  updated_at_ms: number;
}

export interface ReminderConditionRule {
  id: string;
  task_id: string | null;
  trigger_type:
    | "weather_rain_before_departure"
    | "calendar_event_changed"
    | "task_incomplete_near_deadline"
    | "deadline_incomplete"
    | "price_threshold_crossed"
    | "gmail_response_received"
    | "custom_condition";
  evaluate_at_ms: number;
  action_type: string;
  action_payload: Record<string, unknown>;
  status: "active" | "paused" | "satisfied" | "expired" | "exhausted" | "cancelled";
  fired_count: number;
  max_fires: number;
  expires_at_ms: number;
  created_at_ms: number;
  updated_at_ms: number;
  title: string;
  reminder_id: string | null;
  condition_config: Record<string, unknown>;
  eval_interval_sec: number;
  cooldown_sec: number;
  last_evaluated_at_ms: number | null;
  last_triggered_at_ms: number | null;
  max_freshness_sec: number;
  fallback_notified: boolean;
  source_interface: string;
}

export interface ReminderConditionEvaluation {
  id: string;
  rule_id: string;
  evaluated_at_ms: number;
  outcome: string;
  source_freshness_sec: number | null;
  evidence: Record<string, unknown>;
  triggered_reminder_id: string | null;
  error: string | null;
}

export interface ReminderBlockingStatus {
  ok: boolean;
  reminder_id: string;
  is_blocked: boolean;
  blocking_count: number;
  prerequisites: Array<{
    id: string;
    depends_on_type: string;
    depends_on_id: string;
    relation_type: string;
    status: string;
    note: string;
    target_title: string;
    target_state: string | null;
  }>;
  blocking_items: Array<{ id: string; depends_on_id: string; target_title: string; status: string }>;
  dependents: Array<{ id: string; reminder_id: string; title: string; status: string; lifecycle_state: string | null }>;
  checklist: Array<{ id: string; label: string; done: boolean }>;
  checklist_done: number;
  checklist_total: number;
}

export interface ReminderAdaptiveSuggestion {
  id: string;
  suggestion_type: string;
  reminder_id: string | null;
  title: string;
  message: string;
  rationale: Record<string, unknown>;
  proposed_action: Record<string, unknown>;
  evidence_count: number;
  confidence: number;
  status: "pending" | "accepted" | "dismissed" | "snoozed";
  cooldown_until_ms: number | null;
  dedup_key: string | null;
  created_at_ms: number;
  updated_at_ms: number;
}

export interface ReminderScheduleConflict {
  kind: string;
  severity: "low" | "medium" | "high";
  reminder_id: string;
  other_reminder_id?: string;
  reminder_title?: string;
  day_iso: string;
  colliding_events?: string[];
  colliding_count?: number;
  summary: string;
}

export interface ReminderPersonalizationProfile {
  owner_key: string;
  adaptive_suggestions_enabled: boolean;
  learning_enabled: boolean;
  preferred_snooze_minutes: number | null;
  lead_time_by_category: Record<string, number>;
  preferred_channels_by_priority: Record<string, string[]>;
  availability_blocks: Array<{ label: string; days: string[]; start: string; end: string }>;
  observed_stats: {
    sample_count_completed?: number;
    sample_count_snoozed?: number;
    median_snooze_minutes?: number | null;
    median_early_completion_minutes?: number | null;
    min_samples_required?: number;
    last_computed_at_ms?: number | null;
  };
  updated_at_ms: number | null;
}

export interface CommitmentInboxItem {
  id: string;
  classification: string;
  title: string;
  raw_excerpt: string;
  trigger_condition: string | null;
  suggested_at_ms: number | null;
  confidence: number;
  source_conversation_id: string | null;
  source_interface: string;
  status: "pending" | "promoted_reminder" | "saved_intention" | "dismissed";
  linked_reminder_id: string | null;
  linked_open_loop_id: string | null;
  confirmation_prompt: string;
  created_at_ms: number;
  updated_at_ms: number;
}

export interface ReminderBriefingPayload {
  ok: boolean;
  briefing_type: "daily" | "weekly";
  window_key: string;
  generated_at_ms: number;
  timezone: string;
  max_items_per_section: number;
  summary_text: string;
  sections: Record<string, unknown>;
  counts: Record<string, number>;
}

export interface ReminderBriefingPreferences {
  owner_key: string;
  daily_enabled: boolean;
  daily_time: string;
  weekly_enabled: boolean;
  weekly_day: "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";
  weekly_time: string;
  timezone: string;
  channels: string[];
  categories: string[];
  max_items_per_section: number;
  updated_at_ms: number | null;
}

export interface ReminderChannelPresence {
  web: { connected_subscribers: number; available: boolean; focused: boolean; last_seen_ms: number | null };
  desktop: { connected_subscribers: number; available: boolean; focused: boolean; last_seen_ms: number | null };
  telegram: { connected_subscribers: number; available: boolean; focused: boolean; last_seen_ms: number | null };
}

export interface ReminderSavedView {
  id: string;
  name: string;
  filters: {
    view?: ReminderViewFilter;
    category?: string;
    priority?: string;
    channel?: string;
    q?: string;
  };
  is_pinned: boolean;
  sort_order: number;
  created_at_ms: number;
  updated_at_ms: number;
}
