/**
 * Friday 3.0 — Desktop Conversation Coordinator Client & Local Parallel Diagnostic Executor.
 *
 * Bridges Friday Desktop's native Rust diagnostics (CPU/RAM, Disk, Process Groups,
 * Startup Apps, Win32 Network/DNS/Router/Packet-Loss probes) with AOI Bridge's
 * authoritative `ConversationCoordinator` (`/api/conversation/...`).
 *
 * Guarantees:
 * - Parallel bounded local step execution (max 4 concurrent native checks).
 * - Never marks a step verified without actual native OS evidence.
 * - Supports mid-flight additions ("Also check Chrome"), interim questions
 *   ("What's the most likely cause so far?"), no-modify constraints
 *   ("Don't change anything yet"), approvals, and full-duplex barge-in without
 *   restarting unaffected checks.
 * - Graceful local fallback if AOI Bridge is temporarily unreachable.
 */

import { desktopBridge } from "./bridge";

export type CoordinatorStepStatus =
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

export type CoordinatorTaskStatus =
  | "planned"
  | "started"
  | "running"
  | "partially_completed"
  | "verified"
  | "failed"
  | "blocked"
  | "awaiting_approval"
  | "cancelled"
  | "superseded";

export type CoordinatorStreamId =
  | "audio_perception"
  | "understanding"
  | "planning"
  | "execution"
  | "dialogue"
  | "observer";

export interface CoordinatorStreamEntry {
  stream_id: CoordinatorStreamId;
  status: string;
  headline: string;
  detail: string;
  meta?: Record<string, unknown>;
  task_id?: string | null;
  updated_at_ms: number;
}

export type CoordinatorStreamsMap = Record<CoordinatorStreamId, CoordinatorStreamEntry>;

export interface CoordinatorAppContext {
  last_requested_app: string | null;
  last_launched_app: string | null;
  foreground_app: string | null;
  task_bound_app: string | null;
  running_apps: string[];
  registered_protocols: string[];
  confidence: number;
  expired: boolean;
}

export interface CoordinatorEntityContext {
  last_artist: string | null;
  last_track: string | null;
  last_album: string | null;
  last_playlist: string | null;
  last_media_query: string | null;
  last_media_target_app: string | null;
  last_search_query: string | null;
}

export function createInitialStreamsMap(): CoordinatorStreamsMap {
  const now = Date.now();
  return {
    audio_perception: { stream_id: "audio_perception", status: "idle", headline: "Ready", detail: "", updated_at_ms: now },
    understanding: { stream_id: "understanding", status: "idle", headline: "Standby", detail: "", updated_at_ms: now },
    planning: { stream_id: "planning", status: "idle", headline: "No active plan", detail: "", updated_at_ms: now },
    execution: { stream_id: "execution", status: "idle", headline: "Idle", detail: "", updated_at_ms: now },
    dialogue: { stream_id: "dialogue", status: "idle", headline: "Ready", detail: "", updated_at_ms: now },
    observer: { stream_id: "observer", status: "idle", headline: "No pending checks", detail: "", updated_at_ms: now },
  };
}

export interface CoordinatorPlanStep {
  step_id: string;
  task_id?: string;
  title: string;
  capability: string;
  executor_target: "bridge" | "desktop_local";
  args: Record<string, unknown>;
  depends_on: string[];
  risk_class: string;
  requires_approval: boolean;
  approved_by_user?: boolean;
  status: CoordinatorStepStatus;
  summary: string;
  error?: string | null;
  verification_evidence?: Record<string, unknown> | null;
  started_at_ms?: number | null;
  completed_at_ms?: number | null;
  timeout_s?: number;
}

export interface CoordinatorTaskPlan {
  task_id: string;
  parent_task_id?: string | null;
  target_app?: string | null;
  conversation_id: string;
  goal: string;
  required_outcome: string;
  domain: string;
  plan_version: number;
  status: CoordinatorTaskStatus;
  no_modify_constraint: boolean;
  steps: CoordinatorPlanStep[];
  findings_summary: string;
  recommended_next_step: string;
  owner_client_id?: string;
  origin_device_id?: string;
  origin_device_name?: string;
  target_device_id?: string;
  target_device_name?: string;
  target_os?: string;
  trace_id?: string;
  execution_scope?: "local_desktop" | "remote_device" | "bridge" | string;
  requested_capability?: string;
  selected_adapter?: string;
  routing_reason?: string;
  inherited_from_context?: boolean;
  explicit_device_override?: boolean;
  dispatch_status?: string;
  execution_device_confirmed?: string;
  device_routing?: Record<string, unknown>;
  created_at_ms?: number;
  updated_at_ms: number;
  completed_at_ms?: number | null;
}

export interface CoordinatorSlotState {
  active_domain: string;
  slots: Record<string, unknown>;
  missing_slots: string[];
  awaiting_continuation: boolean;
  candidate_tracks: Array<{
    track_name: string;
    artist_name: string;
    album_name?: string;
    duration_sec: number;
    duration_label: string;
  }>;
  updated_at_ms: number;
}

export interface CoordinatorDialogue {
  response_id: string;
  category: string;
  priority: "interactive" | "background";
  display_text: string;
  spoken_text: string;
  speakable: boolean;
  mode?: "wake_ack" | "short_ack" | "normal";
  playback_owner_client_id?: string;
  playback_owner_surface?: string;
  preempt_progress?: boolean;
}

export interface CoordinatorUtteranceResult {
  ok: boolean;
  conversation_id: string;
  turn_id: string;
  revision: number;
  keep_listening?: boolean;
  delegate_to_chat?: boolean;
  interpreted: {
    raw_transcript: string;
    interpreted_intent: string;
    turn_kind: string;
    confidence: number;
    resolved_references: Record<string, string>;
  };
  dialogue: CoordinatorDialogue | null;
  task: CoordinatorTaskPlan | null;
  active_tasks?: CoordinatorTaskPlan[];
  recent_tasks?: CoordinatorTaskPlan[];
  dispatch_to_client: CoordinatorPlanStep[];
  pending_question: {
    question_id: string;
    prompt: string;
    options: string[];
  } | null;
  slot_state?: CoordinatorSlotState | null;
  app_context?: CoordinatorAppContext | null;
  entity_context?: CoordinatorEntityContext | null;
  streams?: CoordinatorStreamsMap | null;
  latest_seq: number;
}

export const TERMINAL_TASK_STATES: ReadonlySet<CoordinatorTaskStatus> = new Set<CoordinatorTaskStatus>([
  "verified",
  "failed",
  "cancelled",
  "superseded",
  "partially_completed",
  "blocked",
]);

export const TERMINAL_TASK_STATUSES: ReadonlySet<string> = TERMINAL_TASK_STATES;

/**
 * Normalize repeated/punctuated ASR prefixes like "Spotify. Open Spotify." or
 * "Okay, open Chrome." so deterministic local actions never fall through to slow LLM calls.
 */
export function normalizeRepeatedCommand(raw: string): string {
  let clean = (raw || "").trim().replace(/\s+/g, " ");
  clean = clean.replace(
    /^(?:(?:wait(?:\s*[,.\s]+\s*wait)*|hold\s+on|hang\s+on|actually|no\s*[,.\s]+wait|stop\s+talking|and|then|also|so|now|okay|ok|hey|alright|well|um|uh)[,.\s—–-]+\s*)+(?=(?:open|launch|start|switch|focus|play|pause|resume|skip|stop|find|search|google|close|mute|unmute|write|type|save|please|in\s+chrome|on\s+chrome)\b)/i,
    "",
  );
  clean = clean.replace(/\s+instead\s*([.!?]*)$/i, "$1").trim();
  const m = clean.match(
    /^([a-zA-Z0-9 ]{2,24}?)\s*[.,:;!—–-]+\s+(?:(?:could|can|would)\s+you\s+|please\s+)?(open|launch|start|switch\s+to|focus)\s+(?:up\s+)?([a-zA-Z0-9 ._-]{2,32})[.!?]*$/i,
  );
  if (m) {
    const lead = m[1].trim().toLowerCase();
    const verb = m[2].trim();
    const target = m[3].trim().replace(/[.!?\s]+$/, "");
    if (
      target.toLowerCase() === "it" ||
      target.toLowerCase() === "that" ||
      target.toLowerCase() === "this" ||
      target.toLowerCase() === lead ||
      lead.includes(target.toLowerCase()) ||
      target.toLowerCase().includes(lead)
    ) {
      const resolved = ["it", "that", "this"].includes(target.toLowerCase()) ? m[1].trim() : target;
      return `${verb} ${resolved}.`;
    }
  }
  return clean;
}

const SIMPLE_OPEN_CMD_RE =
  /^\s*(?:(?:could|can|would)\s+you\s+|please\s+)?(?:open|launch|start|switch\s+to|focus)\s+(?:up\s+)?(?!.*\b(?:and|then|mute|unmute|volume|play|search|find|check|pause|resume|skip|write|type|save|move|project|in)\b)([a-zA-Z0-9 ._-]{2,40}?)(?:\s+(?:please|now|for\s+me))?\s*[.!?]*$/i;

const COORDINATOR_NEW_REQUEST_RE =
  /(?:\b(?:pc|computer|laptop|system|machine|windows)\b.*\b(?:slow(?:ly|ing|down|ness)?|sluggish|lag|laggy|lagging|freezing|heavy|high\s+(?:cpu|ram|memory|disk))\b|\bwhy\s+is\s+my\s+(?:pc|computer|system)\s+(?:running\s+)?slow(?:ly)?\b|\b(?:check|inspect|diagnose)\s+(?:my\s+)?(?:cpu|ram|memory|disk|startup|background\s+process|network(?:\s+status)?|internet|dns|wifi)\b|\b(?:dns|network|internet|wifi|wi-fi|router|gateway|packet\s+loss)\b.*\b(?:unstable|problem|issue|slow|dropping|check|diagnose|investigate|fix|responsible|status)\b|\b(?:continue|pick\s+up|resume)\s+(?:where\s+we\s+left\s+off|what\s+we\s+were\s+(?:doing|working\s+on)(?:\s+(?:yesterday|earlier))?|the\s+(?:previous|last)\s+(?:task|investigation|check|workflow))\b|^(?:(?:could|can|would)\s+you\s+|please\s+|tolong\s+)?(?:open|launch|start|play|put\s+on|buka|putar|mainkan)\s*(?:\.\.\.|…|[?!,])?$|^\s*(?:(?:yeah|yes|sure|ok(?:ay)?|now|actually|wait|please|tolong|can\s+you|could\s+you)[,.\s]+)*(?:play|put\s+on|listen\s+to|putar|putarin|mainkan|setel)\s+.+|^\s*(?:open|launch|start|buka|bukain)\s+(?:spotify|chrome|google\s+chrome|edge|firefox)\s+(?:and|dan|lalu|terus)\s+(?:play|put\s+on|search|find|putar|putarin|mainkan|cari)\s+.+|^\s*(?:find|search(?:\s+for)?|cari)\s+.+\b(?:in|on|di)\s+(?:spotify|youtube(?:\s+music)?|yt|chrome)\b|^\s*(?:what(?:'s|\s+is)\s+(?:currently\s+)?playing|now\s+playing)\b|^\s*(?:open|launch|start)\s+(?:microsoft\s+)?word\s+and\s+(?:write(?:\s+down)?|type|draft|create)\s+.+|^\s*(?:please\s+|now\s+)?(?:write(?:\s+down)?|type|insert|put)\s+.+\b(?:in|into|on)\s+(?:microsoft\s+)?word\b|^\s*(?:please\s+|now\s+)?save\s+(?:(?:the\s+|this\s+)?(?:document|file|summary)|it\s+as\s+.+)\b|^\s*(?:please\s+|tolong\s+|now\s+|actually[,.\s]+)?(?:open|click|play|putar)\s+(?:the\s+)?(?:first|second|third|1st|2nd|3rd|yang\s+(?:pertama|kedua|ketiga))(?:\s+(?:result|link|one|video|song))?\b|^\s*(?:please\s+|now\s+|actually[,.\s]+)?(?:go\s+back(?:\s+(?:a\s+page|to\s+the\s+(?:search\s+)?results?))?|previous\s+page|open\s+(?:a\s+)?new\s+tab|new\s+tab|close\s+(?:this\s+|the\s+)?tab|next\s+tab|previous\s+tab|refresh(?:\s+(?:the\s+|this\s+)?page)?)\s*[.!?]*$|^\s*(?:please\s+|now\s+|actually[,.\s]+)?(?:minimize|maximize|restore|shrink|enlarge)\s+(?:it|that|this(?:\s+(?:window|app))?|(?:google\s+)?chrome|spotify|(?:microsoft\s+)?word|edge|firefox|discord|notepad|terminal|vs\s*code)\s*[.!?]*$|^\s*(?:please\s+|now\s+|actually[,.\s]+)?close\s+(?:it|that|this(?:\s+(?:window|app))?)\s*[.!?]*$|^\s*(?:please\s+|now\s+|actually[,.\s]+)?make\s+(?:it|that|this(?:\s+window)?)\s+(?:smaller|bigger|larger)\s*[.!?]*$|^\s*(?:please\s+|now\s+)?move\s+.+\s+(?:to|onto)\s+(?:my\s+|the\s+)?(?:primary|main|second(?:ary)?|other|left|right|portrait|landscape)\s+(?:display|monitor|screen)\s*[.!?]*$|^\s*(?:please\s+|now\s+)?(?:summarize\s+(?:this|the)\s+page|what\s+was\s+(?:the\s+)?.+\b(?:about|saying)\??)\s*$|^\s*(?:please\s+|now\s+)?(?:search(?:\s+for)?|look\s+up|cari)\s+.+\b(?:documentation|docs|in\s+chrome|on\s+chrome|on\s+youtube|in\s+youtube|di\s+youtube|di\s+chrome)\b|^\s*(?:wait|actually|no|instead)[,.\s]+.*?\b(?:use|switch\s+to|play\s+(?:it|that)?\s*on)\s+(?:spotify|youtube|yt|chrome|edge|firefox|vlc)\b|^\s*(?:search(?:\s+for)?|look\s+up)\s+.*\b(?:lyrics|album|song|track|artist|music|playlist|podcast|it|that|them|their)\b|^\s*(?:skip(?:\s+(?:this|that|song|track))?|pause(?:\s+(?:it|this|the\s+music))?|resume(?:\s+(?:it|this|the\s+music))?|previous(?:\s+(?:song|track|one))?|jeda|lanjut(?:kan)?)\s*[.!?]*$|^\s*(?:(?:please|can\s+you|could\s+you)\s+)?(?:(?:make|take|save|create|add|jot\s+down)\s+(?:a\s+)?note(?:\s+(?:that|about))?|remember\s+(?:that\s+.+|this(?:\s+for\s+later)?)|(?:find|search|look\s+up|show(?:\s+me)?)\s+(?:my\s+|the\s+)?notes?\s+(?:about|on|for)\s+.+|remind\s+me\s+.+|what\s+(?:was|is)\s+(?:that|the)\s+(?:app|application)\s+we\s+(?:discussed|talked\s+about)|do\s+it\s+again|never\s*mind|continue|try\s+another)\b)/i;

const ACTIVE_TASK_FOLLOWUP_RE =
  /\b(?:also|too\b|as\s+well\b|include|packet\s+loss|router|gateway|chrome|firefox|edge|startup|so\s+far|most\s+likely\s+cause|what\s+(?:have\s+you|did\s+you)\s+found|don'?t\s+(?:change|modify|fix|touch)|just\s+(?:show|tell)\s+me|cancel|stop|abort|never\s*mind|yes|no|approve|deny|skip|proceed|go\s+ahead|instead|second\s+option|first\s+option|other\s+one|this\s+one|previous\s+result|their\s+latest|lower\s+the\s+volume|turn\s+(?:up|down)\s+the\s+volume|try\s+another|continue)\b/i;

const SIMPLE_TIME_GREETING_RE =
  /^(?:hey\s+friday[,.\s!?]*)?(?:good\s+(?:morning|afternoon|evening|night)|morning|afternoon|evening)[.!?\s]*$/i;

const CLEARLY_CASUAL_CONVERSATION_RE =
  /^(?:hey\s+friday[,.\s!?]*)?(?:(?:hi|hello|hey|yo|sup|how(?:'s|\s+is)\s+it\s+going|how\s+are\s+you(?:\s+doing)?|what(?:'s|\s+is)\s+up|good\s+(?:morning|afternoon|evening)|thanks|thank\s+you|cheers)[.!?\s]*$|.*(?:\b(?:what\s+do\s+you\s+think|do\s+you\s+think|how\s+do\s+you\s+feel\s+about|your\s+(?:take|opinion|thoughts?)\s+on|i'?m\s+(?:so\s+|really\s+|pretty\s+)?(?:tired|exhausted|stressed|burned\s+out|bored|overwhelmed|excited|happy|frustrated)|had\s+a\s+(?:long|rough|tough|crazy|weird|good|great)\s+day|you\s+know\s+what\s+happened|guess\s+what|let'?s\s+(?:talk|chat)(?:\s+about)?|just\s+wanted\s+to\s+(?:talk|chat|vent)|tell\s+me\s+what\s+you\s+think)\b))/i;

const MUSIC_SLOT_FOLLOWUP_RE =
  /(?:\b(?:play|put\s+on|listen|song|track|album|playlist|artist|spotify|music|find\s+one|pick\s+one|first|second|third|1st|2nd|3rd|minutes?|longer\s+than|shorter\s+than|pause|resume|skip|next|previous|studio|live|version|original|acoustic|upbeat|energetic|chill|calm|calmer|relaxing|mellow|slower|faster|heavier|lo-?fi|try\s+another|another\s+one|different\s+one)\b|^(?:yes|yeah|yep|sure|that\s+one|this\s+one|the\s+other\s+one|the\s+first|the\s+second|anything|surprise\s+me)[.!?\s]*$)/i;

export function isClearlyCasualConversation(text: string): boolean {
  const clean = (text || "").trim();
  if (!clean) return false;
  if (SIMPLE_OPEN_CMD_RE.test(clean)) return false;
  if (
    /^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:open|launch|start|close|play|pause|resume|skip|stop|mute|unmute|set\s+volume|search(?:\s+for)?|google|write|type|save|check\s+(?:my|what'?s))\b/i.test(
      clean,
    )
  ) {
    return false;
  }
  return CLEARLY_CASUAL_CONVERSATION_RE.test(clean);
}

const LOCAL_WAKE_ACKS = [
  "Hmm? Yeah? Need a hand?",
  "I'm here. What's up?",
  "Yes? What are we doing?",
  "I'm listening.",
  "What's up?",
  "Go ahead.",
  "Need something?",
  "Yeah, I'm here.",
  "Hey — talk to me.",
  "Yep, go for it.",
  "Right here. What do you need?",
  "All ears.",
  "Ready when you are.",
  "Yeah? What's the plan?",
  "Got my attention. Go ahead.",
  "Still here — what's next?",
];

export interface ConversationClientCallbacks {
  onTaskUpdated: (task: CoordinatorTaskPlan | null, allTasks?: { active: CoordinatorTaskPlan[]; recent: CoordinatorTaskPlan[] }) => void;
  onDialogue: (dialogue: CoordinatorDialogue, task: CoordinatorTaskPlan | null) => void;
  onContextUpdated?: (ctx: {
    slotState: CoordinatorSlotState | null;
    pendingOptions: string[];
    appContext?: CoordinatorAppContext | null;
    entityContext?: CoordinatorEntityContext | null;
    streams?: CoordinatorStreamsMap;
  }) => void;
}

export class DesktopConversationClient {
  public readonly clientId: string;
  private conversationId: string;
  private activeTask: CoordinatorTaskPlan | null = null;
  private tasksById = new Map<string, CoordinatorTaskPlan>();
  private taskOrder: string[] = [];
  private slotState: CoordinatorSlotState | null = null;
  private appContext: CoordinatorAppContext | null = null;
  private entityContext: CoordinatorEntityContext | null = null;
  private streams: CoordinatorStreamsMap = createInitialStreamsMap();
  private pendingOptions: string[] = [];
  private localWakeIdx = 0;
  private lastWakeAckAt = 0;
  private readonly callbacks: ConversationClientCallbacks;
  private readonly inFlightSteps = new Set<string>();
  private readonly cancelledTasks = new Set<string>();
  private readonly clearedTaskIds = new Set<string>();
  private readonly seenResponseIds = new Set<string>();
  private lastRevision = 0;
  private lastSeq = 0;
  private lastServerBootId = "";
  private lastPartialSentAt = 0;
  private deviceIdentity: {
    deviceId: string;
    deviceName: string;
    operatingSystem: string;
    architecture: string;
    hostname: string;
    clientType: string;
  } | null = null;

  public clearCompletedTasks(includeLive = false): void {
    const active: CoordinatorTaskPlan[] = [];
    for (const [id, t] of Array.from(this.tasksById.entries())) {
      if (includeLive || TERMINAL_TASK_STATES.has(t.status)) {
        this.tasksById.delete(id);
        this.clearedTaskIds.add(id);
        if (includeLive) {
          this.cancelledTasks.add(id);
          for (const key of Array.from(this.inFlightSteps)) {
            if (key.startsWith(`${id}:`)) this.inFlightSteps.delete(key);
          }
        }
        if (this.clearedTaskIds.size > 80) {
          const oldest = this.clearedTaskIds.values().next().value;
          if (oldest) this.clearedTaskIds.delete(oldest);
        }
      } else {
        active.push(t);
      }
    }
    this.taskOrder = this.taskOrder.filter((id) => this.tasksById.has(id));
    if (includeLive || (this.activeTask && TERMINAL_TASK_STATES.has(this.activeTask.status))) {
      this.activeTask = active[0] ?? null;
    }
    if (includeLive || !this.hasPendingApproval()) {
      this.pendingOptions = [];
    }
    this.streams = createInitialStreamsMap();
    this.callbacks.onTaskUpdated(this.activeTask, { active, recent: [] });
    this.callbacks.onContextUpdated?.({
      slotState: this.slotState,
      pendingOptions: this.pendingOptions,
      appContext: this.appContext,
      entityContext: this.entityContext,
      streams: this.streams,
    });
  }

  private async ensureDeviceIdentity() {
    if (this.deviceIdentity) return this.deviceIdentity;
    try {
      this.deviceIdentity = await desktopBridge.getDeviceIdentity();
    } catch {
      this.deviceIdentity = {
        deviceId: "windows-desktop",
        deviceName: "Windows Desktop",
        operatingSystem: "windows",
        architecture: "x86_64",
        hostname: "windows-desktop",
        clientType: "friday_notch",
      };
    }
    return this.deviceIdentity;
  }

  constructor(clientId: string, conversationId: string, callbacks: ConversationClientCallbacks) {
    this.clientId = clientId;
    this.conversationId = conversationId || "desktop-voice";
    this.callbacks = callbacks;
  }

  public setConversationId(id: string): void {
    const clean = id.trim();
    if (!clean) return;
    if (clean !== this.conversationId) {
      this.conversationId = clean;
      this.lastRevision = 0;
      this.lastSeq = 0;
    }
  }

  /**
   * Hydrate authoritative conversation/task state on Notch reload so background tasks
   * and application context survive UI remounts without waiting for the next SSE event.
   */
  public async hydrateActiveConversation(): Promise<void> {
    try {
      const snap = await desktopBridge.aoiGet<Record<string, unknown>>("/api/conversation/active");
      if (snap && snap.ok) {
        this.handleStreamEvent({
          event: "conversation.snapshot",
          seq: Number(snap.latest_seq ?? 0),
          data: snap,
        });
      }
    } catch {
      // Offline / not configured — non-fatal
    }
  }

  public getConversationId(): string {
    return this.conversationId;
  }

  public getActiveTask(): CoordinatorTaskPlan | null {
    return this.activeTask;
  }

  public getAllTasks(): { active: CoordinatorTaskPlan[]; recent: CoordinatorTaskPlan[] } {
    const recent = this.taskOrder
      .slice(-8)
      .map((id) => this.tasksById.get(id))
      .filter((t): t is CoordinatorTaskPlan => Boolean(t));
    const active = recent.filter((t) => !TERMINAL_TASK_STATES.has(t.status)).reverse();
    return { active, recent: [...recent].reverse() };
  }

  public getStreams(): CoordinatorStreamsMap {
    return { ...this.streams };
  }

  public getAppContext(): CoordinatorAppContext | null {
    return this.appContext;
  }

  private upsertTask(task: CoordinatorTaskPlan | null | undefined): void {
    if (!task || !task.task_id) return;
    if (TERMINAL_TASK_STATES.has(task.status) && this.clearedTaskIds.has(task.task_id)) {
      return;
    }
    if (this.cancelledTasks.has(task.task_id) && !TERMINAL_TASK_STATES.has(task.status)) {
      // Never let a stale in-flight progress event resurrect an explicitly cancelled task!
      return;
    }
    this.tasksById.set(task.task_id, task);
    if (!this.taskOrder.includes(task.task_id)) {
      this.taskOrder.push(task.task_id);
      if (this.taskOrder.length > 20) {
        const drop = this.taskOrder.shift();
        if (drop) this.tasksById.delete(drop);
      }
    }
  }

  public hasLiveTask(): boolean {
    if (this.activeTask !== null && !TERMINAL_TASK_STATES.has(this.activeTask.status)) return true;
    for (const t of this.tasksById.values()) {
      if (!TERMINAL_TASK_STATES.has(t.status)) return true;
    }
    return false;
  }

  public async syncAppContext(
    appName: string,
    opts?: {
      bridgeConfigured?: boolean;
      action?: "requested" | "launched" | "activated";
      verified?: boolean;
      foregroundApp?: string | null;
      runningApps?: string[];
      registeredProtocols?: string[];
    },
  ): Promise<void> {
    const clean = appName.trim();
    if (!clean) return;
    this.appContext = {
      last_requested_app: clean,
      last_launched_app: opts?.action === "requested" ? (this.appContext?.last_launched_app ?? null) : clean,
      foreground_app: opts?.foregroundApp ?? this.appContext?.foreground_app ?? null,
      task_bound_app: clean,
      running_apps: opts?.runningApps ?? this.appContext?.running_apps ?? [clean],
      registered_protocols: opts?.registeredProtocols ?? this.appContext?.registered_protocols ?? [],
      confidence: 0.96,
      expired: false,
    };
    this.callbacks.onContextUpdated?.({
      slotState: this.slotState,
      pendingOptions: this.pendingOptions,
      appContext: this.appContext,
      entityContext: this.entityContext,
      streams: this.getStreams(),
    });
    if (!opts?.bridgeConfigured) return;
    try {
      const res = await desktopBridge.aoiPost<{ ok?: boolean; app_context?: CoordinatorAppContext }>(
        `/api/conversation/${encodeURIComponent(this.conversationId)}/context/app`,
        {
          app_name: clean,
          action: opts.action ?? "launched",
          verified: opts.verified ?? true,
          foreground_app: opts.foregroundApp ?? null,
          running_apps: opts.runningApps ?? [],
          registered_protocols: opts.registeredProtocols ?? [],
          source: "desktop_notch",
        },
      );
      if (res?.ok && res.app_context) {
        this.appContext = res.app_context;
      }
    } catch {
      // Offline — local context already updated
    }
  }

  public hasPendingApproval(): boolean {
    return Boolean(
      this.activeTask?.steps.some((s) => s.status === "awaiting_approval"),
    );
  }

  public getSlotState(): CoordinatorSlotState | null {
    return this.slotState;
  }

  public isAwaitingContinuation(): boolean {
    if (this.pendingOptions.length > 0) return true;
    if (!this.slotState?.awaiting_continuation) return false;
    const updated = Number(this.slotState.updated_at_ms || 0);
    // Bound continuation window to 15s so completed one-shot tasks never trap wake-word listening indefinitely
    if (updated > 0 && Date.now() - updated > 15_000) {
      return false;
    }
    return true;
  }

  public clearContinuation(): void {
    if (this.slotState) {
      this.slotState = { ...this.slotState, awaiting_continuation: false };
    }
    this.pendingOptions = [];
  }

  /**
   * Immediate deterministic wake acknowledgement with anti-repetition & duplicate guard.
   */
  public async triggerWakeAcknowledgement(opts?: {
    bridgeConfigured?: boolean;
    detectMs?: number;
  }): Promise<CoordinatorDialogue | null> {
    const now = Date.now();
    if (now - this.lastWakeAckAt < 1800) return null;
    this.lastWakeAckAt = now;

    if (opts?.bridgeConfigured) {
      try {
        const res = await desktopBridge.aoiPost<{
          ok?: boolean;
          deduplicated?: boolean;
          dialogue?: CoordinatorDialogue | null;
        }>(`/api/conversation/${encodeURIComponent(this.conversationId)}/wake`, {
          client_id: this.clientId,
          surface: "desktop_notch",
          detect_ms: opts.detectMs ?? null,
        });
        if (res?.ok && !res.deduplicated && res.dialogue) {
          const dlg: CoordinatorDialogue = { ...res.dialogue, mode: "wake_ack" };
          this.emitDialogueOnce(dlg, this.activeTask);
          return dlg;
        }
        if (res?.deduplicated) return null;
      } catch {
        // Offline or VPS predates /wake -> use instant local curated variation below
      }
    }

    const phrase = LOCAL_WAKE_ACKS[this.localWakeIdx % LOCAL_WAKE_ACKS.length];
    this.localWakeIdx += 1;
    const dlg: CoordinatorDialogue = {
      response_id: `wake-${now.toString(36)}`,
      category: "short_ack",
      priority: "interactive",
      mode: "wake_ack",
      display_text: phrase,
      spoken_text: phrase,
      speakable: true,
      playback_owner_client_id: this.clientId,
      playback_owner_surface: "desktop_notch",
      preempt_progress: true,
    };
    this.emitDialogueOnce(dlg, this.activeTask);
    return dlg;
  }

  /**
   * Decide whether this utterance belongs to the Friday 3.0 Coordinator
   * (active task follow-up/replan/interim-question/approval, contextual Word/Chrome/Spotify
   * workflow follow-ups, OR multi-step investigation).
   */
  public shouldHandle(text: string): boolean {
    const clean = normalizeRepeatedCommand(text || "");
    if (!clean) return false;
    // Fast time-of-day greetings ("Hey Friday, good morning.") get instant (<5ms) varied coordinator greetings!
    if (SIMPLE_TIME_GREETING_RE.test(clean)) return true;
    // Never hijack natural casual/reflective/opinion conversation into the task coordinator!
    if (isClearlyCasualConversation(clean)) return false;
    if (SIMPLE_OPEN_CMD_RE.test(clean)) return true;
    if (this.slotState?.awaiting_continuation) {
      return true;
    }
    // After opening Spotify, only keep music-relevant follow-ups in the coordinator so casual chat flows naturally to AOI.
    if (this.slotState?.active_domain === "music" || (this.appContext && !this.appContext.expired && (this.appContext.last_launched_app || "").toLowerCase().includes("spotify"))) {
      if (this.pendingOptions.length > 0 && clean.length <= 60) return true;
      if (MUSIC_SLOT_FOLLOWUP_RE.test(clean)) return true;
    }
    // Contextual Word follow-up ("Write down that...", "Save it as project notes") when Microsoft Word is active!
    const activeApp = (this.appContext?.last_launched_app || this.appContext?.task_bound_app || "").toLowerCase();
    if (!this.appContext?.expired && activeApp.includes("word")) {
      if (/^(?:please\s+|now\s+)?(?:write(?:\s+down)?|type|insert|put|add|save)\b/i.test(clean)) {
        return true;
      }
    }
    // Explicit browser open + search ("Open Chrome and search for React documentation") or "In Chrome, search for ..."
    if (
      /^(?:in|on)\s+(?:google\s+)?(?:chrome|edge|firefox)\b[,.\s]*(?:please\s+)?(?:search(?:\s+for)?|look\s+up|google)\b/i.test(clean) ||
      /^(?:please\s+|now\s+)?(?:open|launch|start)\s+(?:google\s+)?(?:chrome|edge|firefox)\s+and\s+(?:search(?:\s+for)?|look\s+up|google)\s+.+/i.test(clean)
    ) {
      return true;
    }
    // Contextual Chrome/Browser follow-up ("Search for React documentation", "Open the second result", "Actually, go back")
    if (!this.appContext?.expired && (activeApp.includes("chrome") || activeApp.includes("edge") || activeApp.includes("firefox"))) {
      if (/^(?:(?:and|then|also|so|now|actually|please)[,.\s]+)*(?:search(?:\s+for)?|look\s+up|google|open\s+(?:the\s+)?(?:first|second|third|that)|go\s+back|summarize|try\s+another)\b/i.test(clean)) {
        return true;
      }
    }
    if (this.hasLiveTask() || this.hasPendingApproval()) {
      if (ACTIVE_TASK_FOLLOWUP_RE.test(clean)) return true;
      // Only treat task-related status/progress questions as coordinated while a task is live
      if (
        clean.endsWith("?") &&
        clean.length < 140 &&
        /\b(?:it|that|this|status|done|ready|playing|running|found|progress|cause|issue|task|working|finish|finished)\b/i.test(clean)
      ) {
        return true;
      }
    }
    return COORDINATOR_NEW_REQUEST_RE.test(clean);
  }

  public async submitUtterance(
    rawTranscript: string,
    opts?: {
      bridgeConfigured?: boolean;
      recentOptions?: string[];
      asrConfidence?: number;
      asrAlternatives?: string[];
      installedApps?: string[];
      foregroundApp?: string | null;
      runningApps?: string[];
      registeredProtocols?: string[];
    },
  ): Promise<CoordinatorUtteranceResult | null> {
    if (!opts?.bridgeConfigured) {
      return this.runOfflineFallback(rawTranscript);
    }
    try {
      const dev = await this.ensureDeviceIdentity();
      const res = await desktopBridge.aoiPost<CoordinatorUtteranceResult>(
        "/api/conversation/utterance",
        {
          conversation_id: this.conversationId,
          raw_transcript: rawTranscript,
          client_id: this.clientId,
          surface: "desktop_notch",
          client_capabilities: ["desktop_local"],
          origin_device_id: dev.deviceId,
          device_name: dev.deviceName,
          operating_system: dev.operatingSystem,
          architecture: dev.architecture,
          hostname: dev.hostname,
          client_type: dev.clientType,
          recent_options: opts?.recentOptions ?? [],
          asr_confidence: opts?.asrConfidence ?? 0.92,
          asr_alternatives: opts?.asrAlternatives ?? [],
          installed_apps: (opts?.installedApps ?? []).slice(0, 120),
          foreground_app: opts?.foregroundApp ?? null,
          running_apps: (opts?.runningApps ?? []).slice(0, 24),
          registered_protocols: opts?.registeredProtocols ?? [],
        },
      );
      if (!res || !res.ok) return null;
      if (res.delegate_to_chat) {
        // Coordinator recognized rich casual/opinion/reflective conversation — hand straight to AOI chat!
        return null;
      }
      if (res.revision >= this.lastRevision) {
        this.lastRevision = res.revision;
        if (Array.isArray(res.recent_tasks)) {
          for (const t of res.recent_tasks) this.upsertTask(t);
        }
        if (Array.isArray(res.active_tasks)) {
          for (const t of res.active_tasks) this.upsertTask(t);
        }
        if (res.task) {
          this.upsertTask(res.task);
          this.activeTask = res.task;
        }
        if (res.slot_state !== undefined) {
          this.slotState = res.slot_state ?? null;
        }
        if (res.app_context !== undefined) {
          this.appContext = res.app_context ?? null;
        }
        if (res.entity_context !== undefined) {
          this.entityContext = res.entity_context ?? null;
        }
        if (res.streams) {
          this.streams = { ...this.streams, ...res.streams };
        }
        this.pendingOptions = res.pending_question?.options ?? [];
        this.callbacks.onContextUpdated?.({
          slotState: this.slotState,
          pendingOptions: this.pendingOptions,
          appContext: this.appContext,
          entityContext: this.entityContext,
          streams: this.getStreams(),
        });
        this.callbacks.onTaskUpdated(this.activeTask, this.getAllTasks());
      }
      if (res.dialogue) {
        this.emitDialogueOnce(res.dialogue, this.activeTask);
      }
      if (Array.isArray(res.dispatch_to_client) && res.dispatch_to_client.length > 0) {
        const grouped = new Map<string, CoordinatorPlanStep[]>();
        for (const step of res.dispatch_to_client) {
          const tid = step.task_id || res.task?.task_id;
          if (!tid) continue;
          const bucket = grouped.get(tid) ?? [];
          bucket.push(step);
          grouped.set(tid, bucket);
        }
        for (const [tid, list] of grouped.entries()) {
          void this.executeClientStepsInParallel(tid, list);
        }
      }
      return res;
    } catch {
      return this.runOfflineFallback(rawTranscript);
    }
  }

  public async approveStep(
    stepId: string,
    approved: boolean,
  ): Promise<CoordinatorTaskPlan | null> {
    if (!this.activeTask) return null;
    const taskId = this.activeTask.task_id;
    try {
      const res = await desktopBridge.aoiPost<{
        ok?: boolean;
        task?: CoordinatorTaskPlan;
        dialogue?: CoordinatorDialogue;
      }>(
        `/api/conversation/${encodeURIComponent(this.conversationId)}/task/${encodeURIComponent(taskId)}/approval`,
        { step_id: stepId, approved },
      );
      if (res?.task) {
        this.upsertTask(res.task);
        this.activeTask = res.task;
        this.callbacks.onTaskUpdated(this.activeTask, this.getAllTasks());
      }
      if (res?.dialogue) {
        this.emitDialogueOnce(res.dialogue, this.activeTask);
      }
      if (res?.task) {
        const ready = res.task.steps.filter((s) => s.status === "awaiting_client");
        if (ready.length > 0) {
          void this.executeClientStepsInParallel(res.task.task_id, ready);
        }
      }
      return this.activeTask;
    } catch {
      return this.activeTask;
    }
  }

  public async cancelTaskById(taskId: string, modificationsOnly = false): Promise<void> {
    if (!taskId) return;
    if (!modificationsOnly) {
      // Immediately signal any in-flight native Rust input/Spotify automation loop to stop.
      void desktopBridge.desktopCancelInputLease().catch(() => {});
      this.cancelledTasks.add(taskId);
      if (this.cancelledTasks.size > 80) {
        const oldest = this.cancelledTasks.values().next().value;
        if (oldest) this.cancelledTasks.delete(oldest);
      }
      // Optimistically mark task cancelled immediately so Stop never blocks 45s on network RTT!
      const cur = this.tasksById.get(taskId);
      if (cur && !TERMINAL_TASK_STATES.has(cur.status)) {
        const now = Date.now();
        const optimistic: CoordinatorTaskPlan = {
          ...cur,
          status: "cancelled",
          completed_at_ms: now,
          updated_at_ms: now,
          steps: cur.steps.map((s) =>
            ["verified", "failed", "blocked", "cancelled", "superseded"].includes(s.status)
              ? s
              : { ...s, status: "cancelled", completed_at_ms: now },
          ),
        };
        this.tasksById.set(taskId, optimistic);
        if (this.activeTask?.task_id === taskId) this.activeTask = optimistic;
        this.callbacks.onTaskUpdated(this.activeTask, this.getAllTasks());
      }
    }
    try {
      const res = await desktopBridge.aoiPost<{ ok?: boolean; task?: CoordinatorTaskPlan }>(
        `/api/conversation/${encodeURIComponent(this.conversationId)}/task/${encodeURIComponent(taskId)}/cancel`,
        { reason: modificationsOnly ? "no_modify_constraint" : "user_cancelled", cancel_modifications_only: modificationsOnly },
      );
      if (res?.task) {
        this.tasksById.set(taskId, res.task);
        if (this.activeTask?.task_id === taskId) {
          this.activeTask = res.task;
        }
        this.callbacks.onTaskUpdated(this.activeTask, this.getAllTasks());
      }
    } catch {
      // Optimistic cancellation already updated local state cleanly
    }
  }

  public async cancelActiveTask(modificationsOnly = false): Promise<void> {
    if (!this.activeTask) return;
    await this.cancelTaskById(this.activeTask.task_id, modificationsOnly);
  }

  public async cancelAllLiveTasks(modificationsOnly = false): Promise<void> {
    const liveIds = new Set<string>();
    if (this.activeTask && !TERMINAL_TASK_STATES.has(this.activeTask.status)) {
      liveIds.add(this.activeTask.task_id);
    }
    for (const t of this.tasksById.values()) {
      if (!TERMINAL_TASK_STATES.has(t.status)) {
        liveIds.add(t.task_id);
      }
    }
    await Promise.all(Array.from(liveIds).map((id) => this.cancelTaskById(id, modificationsOnly)));
  }

  public notifyInterrupt(bargeInMs?: number, cancelTask = false): void {
    void desktopBridge
      .aoiPost(
        `/api/conversation/${encodeURIComponent(this.conversationId)}/interrupt`,
        {
          client_id: this.clientId,
          surface: "desktop_notch",
          reason: "user_barge_in",
          barge_in_ms: bargeInMs ?? null,
          cancel_task: cancelTask,
        },
      )
      .catch(() => {});
  }

  public reportPartialTranscript(partialText: string, firstPartialMs?: number): void {
    const clean = (partialText || "").trim();
    if (!clean) return;
    const now = Date.now();
    if (now - this.lastPartialSentAt < 600) return;
    this.lastPartialSentAt = now;
    void desktopBridge
      .aoiPost(
        `/api/conversation/${encodeURIComponent(this.conversationId)}/partial`,
        {
          partial_text: clean.slice(0, 300),
          client_id: this.clientId,
          surface: "desktop_notch",
          first_partial_ms: firstPartialMs ?? null,
        },
      )
      .catch(() => {});
  }

  /**
   * Process live SSE events from Rust `aoi-conversation-event` so Web-initiated tasks,
   * approvals, cancellations, playback-owner transfers, and milestone progress sync live.
   */
  public handleStreamEvent(ev: {
    event: string;
    seq: number;
    data: Record<string, unknown>;
  }): void {
    const { event, seq, data } = ev;
    if (!data || typeof data !== "object") return;

    if (event === "conversation.snapshot") {
      const rev = Number(data.revision ?? 0);
      const latestSeq = Number(data.latest_seq ?? 0);
      const bootId = typeof data.server_boot_id === "string" ? data.server_boot_id : "";
      // Reset monotonic guards when backend restarts (new server_boot_id or lower revision on snapshot)
      const serverRestarted =
        (Boolean(bootId) && Boolean(this.lastServerBootId) && bootId !== this.lastServerBootId) ||
        (rev > 0 && rev < this.lastRevision) ||
        (latestSeq > 0 && latestSeq < this.lastSeq);
      if (bootId) this.lastServerBootId = bootId;
      if (serverRestarted) {
        this.lastRevision = 0;
        this.lastSeq = 0;
        this.tasksById.clear();
        this.taskOrder = [];
        this.activeTask = null;
      }
      if (latestSeq > this.lastSeq) this.lastSeq = latestSeq;
      if (rev >= this.lastRevision) {
        this.lastRevision = rev;
        if (typeof data.conversation_id === "string" && data.conversation_id) {
          this.conversationId = data.conversation_id;
        }
        const task = (data.active_task as CoordinatorTaskPlan | null) ?? null;
        const recent = Array.isArray(data.recent_tasks) ? (data.recent_tasks as CoordinatorTaskPlan[]) : [];
        for (const t of recent) this.upsertTask(t);
        if (task) this.upsertTask(task);
        const slotSt = (data.slot_state as CoordinatorSlotState | null | undefined) ?? undefined;
        const appCtx = (data.app_context as CoordinatorAppContext | null | undefined) ?? undefined;
        const entCtx = (data.entity_context as CoordinatorEntityContext | null | undefined) ?? undefined;
        const stMap = (data.streams as CoordinatorStreamsMap | undefined) ?? undefined;
        const pq = data.pending_question as { options?: string[] } | null | undefined;
        if (slotSt !== undefined) this.slotState = slotSt;
        if (appCtx !== undefined) this.appContext = appCtx;
        if (entCtx !== undefined) this.entityContext = entCtx;
        if (stMap) this.streams = { ...this.streams, ...stMap };
        if (pq !== undefined) this.pendingOptions = Array.isArray(pq?.options) ? pq.options : [];
        this.callbacks.onContextUpdated?.({
          slotState: this.slotState,
          pendingOptions: this.pendingOptions,
          appContext: this.appContext,
          entityContext: this.entityContext,
          streams: this.getStreams(),
        });
        if (task || recent.length > 0) {
          // Clear stale activeTask when server snapshot explicitly says none is active
          this.activeTask = task;
          this.callbacks.onTaskUpdated(this.activeTask, this.getAllTasks());
        } else if (serverRestarted || (this.activeTask && !TERMINAL_TASK_STATES.has(this.activeTask.status))) {
          this.activeTask = null;
          this.callbacks.onTaskUpdated(null, this.getAllTasks());
        }
      }
      return;
    }

    if (seq > 0 && seq <= this.lastSeq) return;
    const rev = Number(data.revision ?? 0);
    if (rev > 0 && rev < this.lastRevision) return;
    if (seq > this.lastSeq) this.lastSeq = seq;
    if (rev > this.lastRevision) this.lastRevision = rev;

    const payload = (data.payload as Record<string, unknown> | undefined) ?? {};
    const cid = typeof data.conversation_id === "string" ? data.conversation_id : "";
    if (cid) this.conversationId = cid;

    if (payload.stream && typeof payload.stream === "object") {
      const sEntry = payload.stream as CoordinatorStreamEntry;
      if (sEntry.stream_id && sEntry.stream_id in this.streams) {
        this.streams = { ...this.streams, [sEntry.stream_id]: sEntry };
        this.callbacks.onContextUpdated?.({
          slotState: this.slotState,
          pendingOptions: this.pendingOptions,
          appContext: this.appContext,
          entityContext: this.entityContext,
          streams: this.getStreams(),
        });
      }
    }

    if (event === "task.progress" && payload.kind === "dispatch_client_step") {
      const step = payload.step as CoordinatorPlanStep | undefined;
      const taskId = typeof data.task_id === "string" ? data.task_id : this.activeTask?.task_id;
      if (payload.task && typeof payload.task === "object") {
        const t = payload.task as CoordinatorTaskPlan;
        this.upsertTask(t);
        this.activeTask = t;
        this.callbacks.onTaskUpdated(this.activeTask, this.getAllTasks());
      }
      if (step && taskId && step.executor_target === "desktop_local") {
        void this.executeClientStepsInParallel(taskId, [step]);
      }
      return;
    }

    if (payload.task && typeof payload.task === "object") {
      const t = payload.task as CoordinatorTaskPlan;
      this.upsertTask(t);
      this.activeTask = t;
      this.callbacks.onTaskUpdated(this.activeTask, this.getAllTasks());
    }

    if (event === "dialogue.response_ready") {
      if (payload.kind === "playback_owner_changed") return;
      const dlg = payload as unknown as CoordinatorDialogue;
      if (dlg && dlg.response_id && dlg.display_text) {
        this.emitDialogueOnce(dlg, this.activeTask);
      }
    }
  }

  private emitDialogueOnce(dlg: CoordinatorDialogue, task: CoordinatorTaskPlan | null): void {
    if (dlg.response_id) {
      if (this.seenResponseIds.has(dlg.response_id)) return;
      this.seenResponseIds.add(dlg.response_id);
      if (this.seenResponseIds.size > 100) {
        const oldest = this.seenResponseIds.values().next().value;
        if (oldest) this.seenResponseIds.delete(oldest);
      }
    }
    this.callbacks.onDialogue(dlg, task);
  }

  public reportPlaybackLifecycle(
    responseId: string,
    state: "started" | "completed" | "interrupted",
    reason = "",
  ): void {
    if (!responseId) return;
    void desktopBridge
      .aoiPost(
        `/api/conversation/${encodeURIComponent(this.conversationId)}/playback`,
        {
          response_id: responseId,
          client_id: this.clientId,
          surface: "desktop_notch",
          state,
          reason,
        },
      )
      .catch(() => {});
  }

  /**
   * Execute independent `desktop_local` steps concurrently (bounded by 4) using
   * real native Rust Win32 / sysinfo probes and stream each verified observation back.
   */
  public async executeClientStepsInParallel(
    taskId: string,
    steps: CoordinatorPlanStep[],
  ): Promise<void> {
    const queue = steps.filter((s) => {
      const key = `${taskId}:${s.step_id}`;
      if (this.inFlightSteps.has(key)) return false;
      this.inFlightSteps.add(key);
      return true;
    });
    if (queue.length === 0) return;

    const concurrency = Math.min(4, queue.length);
    let cursor = 0;

    const worker = async () => {
      while (cursor < queue.length) {
        const idx = cursor++;
        const step = queue[idx];
        const key = `${taskId}:${step.step_id}`;
        try {
          if (this.cancelledTasks.has(taskId)) continue;
          const dev = await this.ensureDeviceIdentity();
          const pinnedTarget = String(
            step.args?.target_device_id || this.tasksById.get(taskId)?.target_device_id || "",
          ).trim();
          if (
            pinnedTarget &&
            pinnedTarget.toLowerCase() !== dev.deviceId.toLowerCase() &&
            pinnedTarget.toLowerCase() === "fedora"
          ) {
            continue;
          }
          const stepBudgetMs = Math.max(8000, Math.min(25000, ((step.timeout_s || 15) * 1000)));
          let stepTimer: ReturnType<typeof setTimeout> | undefined;
          const obs = await Promise.race([
            this.executeNativeStep(step),
            new Promise<{ ok: boolean; summary: string; error?: string; evidence: Record<string, unknown> }>((resolve) => {
              stepTimer = globalThis.setTimeout(
                () =>
                  resolve({
                    ok: false,
                    summary: `${this.tasksById.get(taskId)?.target_app || "The app"} didn't respond in time.`,
                    error: "client_step_timeout",
                    evidence: { timed_out: true, timeout_ms: stepBudgetMs, capability: step.capability },
                  }),
                stepBudgetMs,
              );
            }),
          ]).finally(() => {
            if (stepTimer !== undefined) globalThis.clearTimeout(stepTimer);
          });
          if (this.cancelledTasks.has(taskId)) continue;
          const postRes = await desktopBridge.aoiPost<{
            ok?: boolean;
            task?: CoordinatorTaskPlan;
          }>(
            `/api/conversation/${encodeURIComponent(this.conversationId)}/task/${encodeURIComponent(taskId)}/observation`,
            {
              step_id: step.step_id,
              ok: obs.ok,
              summary: obs.summary,
              error: obs.error ?? null,
              evidence: obs.evidence,
              source: "desktop_notch",
              device_id: dev.deviceId,
              trace_id: this.tasksById.get(taskId)?.trace_id,
            },
          );
          if (postRes?.task) {
            this.upsertTask(postRes.task);
            this.activeTask = postRes.task;
            this.callbacks.onTaskUpdated(this.activeTask, this.getAllTasks());
            // Dispatch any newly unlocked dependent local steps (e.g. s-media-play after s-media-resolve!)
            const nextReady = postRes.task.steps.filter((s) => s.status === "awaiting_client");
            if (nextReady.length > 0) {
              void this.executeClientStepsInParallel(postRes.task.task_id, nextReady);
            }
            // If backend synthesis completed right after our last observation, hydrate final findings!
            const allLocalDone = postRes.task.steps
              .filter((s) => s.executor_target === "desktop_local")
              .every((s) => ["verified", "failed", "blocked", "cancelled", "superseded"].includes(s.status));
            if (allLocalDone && postRes.task.status === "running") {
              await this.pollCompletionSnapshot(taskId);
            }
          }
        } catch {
          // Observation post failed silently (offline) — keep local state honest
        } finally {
          this.inFlightSteps.delete(key);
        }
      }
    };

    await Promise.all(Array.from({ length: concurrency }, () => worker()));
  }

  private async pollCompletionSnapshot(taskId: string): Promise<void> {
    for (let attempt = 0; attempt < 10; attempt += 1) {
      await new Promise((r) => setTimeout(r, 140));
      try {
        const snap = await desktopBridge.aoiGet<{
          ok?: boolean;
          revision?: number;
          active_task?: CoordinatorTaskPlan | null;
          slot_state?: CoordinatorSlotState | null;
          pending_question?: { options?: string[] } | null;
          recent_options?: string[];
          turns?: Array<{
            role: string;
            response_category?: string;
            response_id?: string;
            spoken_text?: string;
            display_text?: string;
          }>;
        }>(`/api/conversation/${encodeURIComponent(this.conversationId)}/state`);
        if (!snap?.active_task || snap.active_task.task_id !== taskId) return;
        this.activeTask = snap.active_task;
        if (snap.slot_state !== undefined) this.slotState = snap.slot_state;
        this.pendingOptions = snap.pending_question?.options ?? snap.recent_options ?? [];
        this.callbacks.onContextUpdated?.({
          slotState: this.slotState,
          pendingOptions: this.pendingOptions,
        });
        this.callbacks.onTaskUpdated(this.activeTask);
        if (
          TERMINAL_TASK_STATES.has(snap.active_task.status) ||
          snap.active_task.status === "partially_completed" ||
          snap.active_task.status === "awaiting_approval"
        ) {
          const lastAsst = [...(snap.turns || [])]
            .reverse()
            .find((t) => t.role === "assistant" && (t.response_category === "completion_summary" || t.response_category === "important_warning"));
          if (lastAsst?.display_text) {
            this.emitDialogueOnce(
              {
                response_id: lastAsst.response_id || `sync-${taskId}-${snap.active_task.plan_version}`,
                category: lastAsst.response_category || "completion_summary",
                priority: "interactive",
                display_text: lastAsst.display_text,
                spoken_text: lastAsst.spoken_text || lastAsst.display_text,
                speakable: true,
                playback_owner_client_id: this.clientId,
                playback_owner_surface: "desktop_notch",
              },
              this.activeTask,
            );
          }
          return;
        }
      } catch {
        return;
      }
    }
  }

  private async executeNativeStep(step: CoordinatorPlanStep): Promise<{
    ok: boolean;
    summary: string;
    error?: string;
    evidence: Record<string, unknown>;
  }> {
    try {
      switch (step.capability) {
        case "local.diag.cpu_ram": {
          const m = await desktopBridge.getLocalDeviceMetrics();
          return {
            ok: true,
            summary: `CPU ${m.cpuPercent.toFixed(0)}%, RAM ${m.ramPercent.toFixed(0)}% (${m.ramUsedGb.toFixed(1)}/${m.ramTotalGb.toFixed(0)} GB)`,
            evidence: {
              cpu_percent: m.cpuPercent,
              ram_percent: m.ramPercent,
              ram_used_gb: m.ramUsedGb,
              ram_total_gb: m.ramTotalGb,
              gpu_available: m.gpu?.available ?? false,
              gpu_percent: m.gpu?.utilizationPercent ?? null,
            },
          };
        }
        case "local.diag.disk": {
          const m = await desktopBridge.getLocalDeviceMetrics();
          const disks = (m.disks || []).map((d) => ({
            mount: d.mount,
            used_gb: d.usedGb,
            total_gb: d.totalGb,
            percent: d.percent,
          }));
          const top = disks[0];
          return {
            ok: true,
            summary: top
              ? `Drive ${top.mount} is ${top.percent.toFixed(0)}% full (${top.used_gb.toFixed(0)}/${top.total_gb.toFixed(0)} GB)`
              : "Disk telemetry checked",
            evidence: { disks },
          };
        }
        case "local.diag.processes": {
          const limit = Number(step.args?.limit || 10);
          const p = await desktopBridge.getProcessDiagnostics(undefined, limit);
          const top0 = p.topMemory[0];
          return {
            ok: true,
            summary: top0
              ? `Top memory: ${top0.displayName} (${top0.memoryMb.toFixed(0)} MB across ${top0.processCount} procs)`
              : `${p.totalProcessCount} processes inspected`,
            evidence: {
              total_process_count: p.totalProcessCount,
              top_memory: p.topMemory.map((g) => ({
                name: g.displayName,
                exe: g.name,
                memory_mb: g.memoryMb,
                cpu_percent: g.cpuPercent,
                count: g.processCount,
              })),
            },
          };
        }
        case "local.diag.process_group": {
          const target = String(step.args?.target || "");
          const label = String(step.args?.label || target);
          const p = await desktopBridge.getProcessDiagnostics(target, 8);
          const g = p.matchedGroup;
          const memMb = g?.memoryMb ?? 0;
          const cnt = g?.processCount ?? 0;
          const cpu = g?.cpuPercent ?? 0;
          return {
            ok: true,
            summary:
              cnt > 0
                ? `${g?.displayName || label} is using ${memMb >= 1024 ? `${(memMb / 1024).toFixed(1)} GB` : `${memMb.toFixed(0)} MB`} across ${cnt} processes`
                : `${label} is not currently running`,
            evidence: {
              label: g?.displayName || label,
              memory_mb: memMb,
              process_count: cnt,
              cpu_percent: cpu,
            },
          };
        }
        case "local.diag.startup_apps": {
          const s = await desktopBridge.getStartupApps();
          return {
            ok: true,
            summary: `${s.count} startup applications configured`,
            evidence: {
              count: s.count,
              items: s.items.slice(0, 15),
            },
          };
        }
        case "local.diag.network_health":
        case "local.diag.dns_check":
        case "local.diag.router_check":
        case "local.diag.packet_loss": {
          const fresh = (await desktopBridge.runNetworkProbeNow()) || (await desktopBridge.getNetworkHealthSnapshot());
          const gwOk = fresh.gateway.consecutiveFailures === 0 && fresh.gateway.succeeded > 0;
          const dnsOk = fresh.dns.consecutiveFailures === 0 && fresh.dns.succeeded > 0;
          return {
            ok: true,
            summary: `Network ${fresh.stateLabel}, avg RTT ${fresh.avgRttMs != null ? `${fresh.avgRttMs.toFixed(0)} ms` : "n/a"}, loss ${fresh.packetLossPct.toFixed(1)}%, DNS ${dnsOk ? "ok" : "failing"}`,
            evidence: {
              state: fresh.state,
              gateway_ip: fresh.gatewayIp,
              gateway_ok: gwOk,
              dns_ok: dnsOk,
              avg_rtt_ms: fresh.avgRttMs,
              jitter_ms: fresh.jitterMs,
              packet_loss_pct: fresh.packetLossPct,
            },
          };
        }
        case "local.launch_app": {
          const target = String(step.args?.target || "");
          const r = await desktopBridge.localLaunchApp(target);
          const alreadyOpen = ["already_running", "focused", "reused"].includes(String(r.status || "").toLowerCase());
          return {
            ok: r.ok !== false,
            summary: r.ok !== false ? (alreadyOpen ? `${target} is already open.` : `${target} is open.`) : r.message || `Failed to open ${target}`,
            error: r.ok === false ? r.message : undefined,
            evidence: { app: target, status: r.status, launched: r.ok !== false, already_open: alreadyOpen },
          };
        }
        case "local.spotify.search":
        case "local.spotify.play":
        case "local.app.play_media": {
          const targetApp = String(step.args?.target_app || "Spotify");
          const entity = String(step.args?.entity || step.args?.query || "");
          const artist = typeof step.args?.artist === "string" ? step.args.artist : undefined;
          const trackHint = typeof step.args?.track === "string" ? step.args.track : undefined;
          const selectedTitle =
            typeof step.args?.selected_title === "string" ? step.args.selected_title : undefined;
          const directTitle = String(step.args?.direct_match_title || entity);
          const rawUri = typeof step.args?.uri === "string" ? step.args.uri : undefined;
          const searchOnly =
            step.capability === "local.spotify.search" || Boolean(step.args?.search_only);
          const res = await desktopBridge.localSpotifyPlay({
            uri: rawUri,
            query: directTitle || entity,
            autoTriggerPlay: !searchOnly,
            searchOnly,
            artist,
            trackHint,
            selectedTitle,
          });
          // If UIA couldn't locate Spotify's search field/results, capture a fresh Spotify window observation
          // for visual/OCR ROI fallback — NEVER fall back to a browser!
          let visualFrameId: number | null = null;
          if (res.needsOcrFallback && res.openedInApp) {
            const obs = await desktopBridge
              .desktopCaptureFrame({ overrideKind: "window", overrideTarget: "Spotify", force: true })
              .catch(() => null);
            if (obs?.frameId) visualFrameId = obs.frameId;
          }
          const evidence = {
            target_app: targetApp,
            uri: res.uri || rawUri || null,
            adapter: res.executionMethod || "spotify_desktop_uia_search",
            execution_method: res.executionMethod || "spotify_desktop_uia_search",
            window_identity: res.windowIdentity || null,
            search_query: res.searchQuery || entity || null,
            candidates: res.candidates || [],
            selected_track: res.selectedTrack || null,
            playback_state:
              res.playbackState ||
              (res.playbackVerified
                ? "playback_verified"
                : searchOnly
                  ? "candidates_ready"
                  : res.openedInApp
                    ? "playback_dispatched"
                    : "failed"),
            playback_dispatch_result: res.playbackDispatchResult || null,
            gsmtc_verification_result: res.gsmtcVerificationResult || null,
            needs_ocr_fallback: Boolean(res.needsOcrFallback),
            failed_stage: res.failedStage || null,
            visual_frame_id: visualFrameId,
            browser_adapter_invocations: 0,
            status: res.status,
            direct_match_title: res.observedTitle || directTitle,
            opened_in_app: res.openedInApp,
            playing: res.playbackVerified || res.status === "playing_unmatched",
            playback_verified: res.playbackVerified,
            playback_confirmed: res.playbackVerified,
            observed_title: res.observedTitle || null,
            observed_media_title: res.observedTitle || null,
            observed_artist: res.observedArtist || null,
          };
          if (!res.ok) {
            return {
              ok: false,
              summary: res.message || `Could not operate ${targetApp}.`,
              error: res.message || `${targetApp} is not available`,
              evidence,
            };
          }
          return {
            ok: true,
            summary: res.message || (res.playbackVerified ? `Playing ${res.observedTitle || entity} on ${targetApp}.` : `Searched ${entity} in ${targetApp}.`),
            evidence,
          };
        }
        case "local.word.create_doc":
        case "local.word.write_text":
        case "local.word.read_content":
        case "local.word.save_doc": {
          const action =
            step.capability === "local.word.create_doc"
              ? "create_doc"
              : step.capability === "local.word.write_text"
                ? "write_text"
                : step.capability === "local.word.read_content"
                  ? "read_content"
                  : "save_doc";
          const rawFileName =
            typeof step.args?.file_name === "string"
              ? step.args.file_name
              : typeof step.args?.filename === "string"
                ? step.args.filename
                : undefined;
          const res = await desktopBridge.localWordAction({
            action,
            text: typeof step.args?.text === "string" ? step.args.text : undefined,
            fileName: rawFileName || undefined,
            replace: Boolean(step.args?.replace),
          });
          return {
            ok: Boolean(res.ok && res.verified),
            summary: res.message || (res.ok ? `Microsoft Word ${action} verified.` : `Microsoft Word ${action} failed.`),
            error: res.ok && res.verified ? undefined : res.blocker || res.message || `word_${action}_failed`,
            evidence: {
              adapter: "word_com",
              action: res.action,
              status: res.status,
              verified: res.verified,
              doc_name: res.documentName || null,
              doc_path: res.filePath || null,
              preview: res.contentPreview || null,
              saved: action === "save_doc" && res.ok && res.verified,
            },
          };
        }
        case "local.desktop.focus_window": {
          const target = String(step.args?.target || step.args?.target_app || "");
          const res = await desktopBridge.localDesktopFocusWindow(target);
          return {
            ok: res.ok,
            summary: res.message,
            error: res.ok ? undefined : res.message,
            evidence: {
              adapter: "win32_window",
              target,
              window_title: res.targetWindow || null,
              verified: res.verified,
            },
          };
        }
        case "local.desktop.type_text": {
          const text = String(step.args?.text || "");
          const target = typeof step.args?.target === "string" ? step.args.target : undefined;
          const res = await desktopBridge.localDesktopTypeText(text, target);
          return {
            ok: res.ok,
            summary: res.message,
            error: res.ok ? undefined : res.message,
            evidence: {
              adapter: "win32_sendinput",
              target_window: res.targetWindow || null,
              verified: res.verified,
              duration_ms: res.totalMs,
            },
          };
        }
        case "local.desktop.list_monitors": {
          const summary = await desktopBridge.desktopListMonitorsDetailed();
          const desc = summary.monitors
            .map((m) => `${m.label}: ${m.width}×${m.height} (${m.orientation}, ${Math.round(m.scaleFactor * 100)}%)`)
            .join(" · ");
          return {
            ok: summary.monitors.length > 0,
            summary: desc || "No displays detected.",
            evidence: {
              adapter: "win32_enum_display_monitors",
              monitors: summary.monitors,
              virtual_desktop: summary.virtualDesktop,
              duration_ms: summary.captureLatencyMs,
              verified: summary.monitors.length > 0,
            },
          };
        }
        case "local.desktop.list_windows": {
          const wins = await desktopBridge.desktopListWindowsDetailed();
          const targetMon = String(step.args?.target_monitor || "").toLowerCase();
          const filtered = targetMon
            ? wins.filter(
                (w) =>
                  w.monitorLabel.toLowerCase().includes(targetMon) ||
                  w.monitorId.toLowerCase() === targetMon,
              )
            : wins;
          const list = (filtered.length > 0 ? filtered : wins)
            .slice(0, 8)
            .map((w) => `${w.title} (${w.monitorLabel})`)
            .join(", ");
          return {
            ok: true,
            summary: list || "No visible windows found.",
            evidence: {
              adapter: "win32_enum_windows",
              window_count: filtered.length,
              windows: filtered.slice(0, 12),
              verified: true,
            },
          };
        }
        case "local.desktop.manage_window": {
          const action = String(step.args?.action || "activate");
          const target = typeof step.args?.target === "string" ? step.args.target : undefined;
          const targetMonitor = typeof step.args?.target_monitor === "string" && step.args.target_monitor ? step.args.target_monitor : undefined;
          const snap = typeof step.args?.snap === "string" && step.args.snap ? step.args.snap : undefined;
          const x = typeof step.args?.x === "number" ? step.args.x : undefined;
          const y = typeof step.args?.y === "number" ? step.args.y : undefined;
          const width = typeof step.args?.width === "number" ? step.args.width : undefined;
          const height = typeof step.args?.height === "number" ? step.args.height : undefined;
          const res = await desktopBridge.desktopManageWindow({
            query: target,
            action,
            targetMonitor,
            snap,
            x,
            y,
            width,
            height,
          });
          return {
            ok: res.ok,
            summary: res.message,
            error: res.ok ? undefined : res.message,
            evidence: {
              adapter: "win32_window_manager",
              action: res.action,
              hwnd: res.hwnd ?? null,
              window_title: res.windowTitle ?? null,
              monitor_id: res.monitorId ?? null,
              monitor_label: res.monitorLabel ?? null,
              bounds: res.bounds ?? null,
              maximized: res.maximized,
              minimized: res.minimized,
              verified: res.verified,
              duration_ms: res.durationMs,
            },
          };
        }
        case "local.open_folder": {
          const folder = String(step.args?.folder || step.args?.path || step.args?.target || "Documents");
          const r = await desktopBridge.localOpenFolder(folder);
          return {
            ok: r.ok !== false,
            summary: r.ok !== false ? r.message || `Opened ${folder}.` : r.message || `Couldn't open ${folder}.`,
            error: r.ok === false ? r.message : undefined,
            evidence: {
              adapter: "win32_explorer_folder",
              folder,
              status: r.status,
              verified: r.ok !== false,
              duration_ms: r.totalMs,
            },
          };
        }
        case "local.browser.go_back": {
          const prevUrl = typeof step.args?.previous_url === "string" ? step.args.previous_url.trim() : "";
          const prevTitle = typeof step.args?.previous_title === "string" ? step.args.previous_title.trim() : "previous page";
          const targetBrowser = String(step.args?.target_app || "Google Chrome");
          // Prefer navigating cleanly to the known previous URL when tracked in browser history,
          // falling back to allowlisted native Alt+Left hotkey on the actual target browser.
          if (prevUrl && /^https?:\/\//i.test(prevUrl)) {
            const r = await desktopBridge.localOpenUrl(prevUrl);
            return {
              ok: r.ok !== false,
              summary: r.ok !== false ? `Back on ${prevTitle}.` : r.message || "Couldn't return to the previous page.",
              error: r.ok === false ? r.message : undefined,
              evidence: {
                adapter: "browser_history_back",
                target_app: targetBrowser,
                previous_url: prevUrl,
                previous_title: prevTitle,
                verified: r.ok !== false,
              },
            };
          }
          const hk = await desktopBridge.localBrowserHotkey(targetBrowser, ["alt", "left"]);
          return {
            ok: hk.ok,
            summary: hk.ok ? `Went back in ${targetBrowser}.` : hk.message || `Couldn't go back in ${targetBrowser}.`,
            error: hk.ok ? undefined : hk.status || hk.message,
            evidence: {
              adapter: "win32_browser_hotkey",
              target_app: targetBrowser,
              verified: hk.verified,
              status: hk.status,
              duration_ms: hk.totalMs,
            },
          };
        }
        case "local.browser.tab_control": {
          const tabAct = String(step.args?.tab_action || "new_tab");
          const targetBrowser = String(step.args?.target_app || "Google Chrome");
          const keyMap: Record<string, string[]> = {
            new_tab: ["ctrl", "t"],
            close_tab: ["ctrl", "w"],
            next_tab: ["ctrl", "tab"],
            prev_tab: ["ctrl", "shift", "tab"],
            refresh: ["ctrl", "r"],
          };
          const keys = keyMap[tabAct] || ["ctrl", "t"];
          const hk = await desktopBridge.localBrowserHotkey(targetBrowser, keys);
          return {
            ok: hk.ok,
            summary: hk.ok
              ? `Done (${tabAct.replace("_", " ")} in ${targetBrowser}).`
              : hk.message || `Couldn't change tab in ${targetBrowser}.`,
            error: hk.ok ? undefined : hk.status || hk.message,
            evidence: {
              adapter: "win32_browser_tab_hotkey",
              target_app: targetBrowser,
              tab_action: tabAct,
              verified: hk.verified,
              status: hk.status,
              duration_ms: hk.totalMs,
            },
          };
        }
        case "local.desktop.inspect_ui": {
          const target = typeof step.args?.target === "string" ? step.args.target : undefined;
          const res = await desktopBridge.desktopInspectUi({ query: target, maxNodes: 60 });
          return {
            ok: res.ok,
            summary: res.ok
              ? `Found ${res.elementCount} accessible controls in ${res.windowTitle} (${res.durationMs}ms).`
              : res.error || "UI inspection failed.",
            error: res.ok ? undefined : res.error || "ui_inspect_failed",
            evidence: {
              adapter: "win32_inproc_uia",
              hwnd: res.hwnd,
              rect_fingerprint: res.rectFingerprint,
              element_count: res.elementCount,
              elements: res.elements.slice(0, 20),
              duration_ms: res.durationMs,
              verified: res.ok,
            },
          };
        }
        case "local.desktop.click_element": {
          const target = typeof step.args?.target === "string" ? step.args.target : undefined;
          const element = String(step.args?.element || "");
          const fp = typeof step.args?.expected_fingerprint === "string" ? step.args.expected_fingerprint : undefined;
          const res = await desktopBridge.desktopClickElement({
            query: target,
            elementNameOrId: element,
            expectedFingerprint: fp,
          });
          return {
            ok: res.ok,
            summary: res.message,
            error: res.ok ? undefined : res.message,
            evidence: {
              adapter: "win32_inproc_uia_or_guarded_click",
              status: res.status,
              verified: res.verified,
              duration_ms: res.durationMs,
            },
          };
        }
        case "local.desktop.capture_frame": {
          const tkRaw = String(step.args?.target_kind || "monitor");
          const targetKind: "monitor" | "all" | "window" =
            tkRaw === "all" || tkRaw === "window" ? tkRaw : "monitor";
          const targetId = typeof step.args?.target_id === "string" ? step.args.target_id : "primary";
          const force = Boolean(step.args?.force);
          const frame = await desktopBridge.desktopCaptureFrame({
            overrideKind: targetKind,
            overrideTarget: targetId,
            force,
          });
          return {
            ok: frame.ok,
            summary: frame.ok
              ? `Captured ${frame.targetLabel} (frame #${frame.frameId}, ${frame.captureMs}ms).`
              : frame.error || "Desktop capture unavailable or unauthorized.",
            error: frame.ok ? undefined : frame.blockedReason || frame.error || "capture_failed",
            evidence: {
              adapter: "win32_gdi_wic_capture",
              frame_id: frame.frameId,
              target_kind: frame.targetKind,
              target_id: frame.targetId,
              src_x: frame.srcX,
              src_y: frame.srcY,
              src_w: frame.srcW,
              src_h: frame.srcH,
              width: frame.width,
              height: frame.height,
              scale_factor: frame.scaleFactor,
              changed: frame.changed,
              change_ratio: frame.changeRatio,
              cursor_x: frame.cursorX,
              cursor_y: frame.cursorY,
              blocked_reason: frame.blockedReason ?? null,
              capture_ms: frame.captureMs,
              encode_ms: frame.encodeMs,
              verified: frame.ok,
            },
          };
        }
        case "local.desktop.dispatch_input": {
          const actRaw = String(step.args?.action || "move");
          const allowedActions = [
            "click",
            "double_click",
            "right_click",
            "move",
            "drag",
            "scroll",
            "key_tap",
            "hotkey",
            "type_text",
          ] as const;
          type AllowedAct = (typeof allowedActions)[number];
          const action: AllowedAct = (allowedActions as readonly string[]).includes(actRaw)
            ? (actRaw as AllowedAct)
            : "move";
          const res = await desktopBridge.desktopDispatchInput({
            action,
            x: typeof step.args?.x === "number" ? step.args.x : undefined,
            y: typeof step.args?.y === "number" ? step.args.y : undefined,
            endX: typeof step.args?.end_x === "number" ? step.args.end_x : undefined,
            endY: typeof step.args?.end_y === "number" ? step.args.end_y : undefined,
            steps: typeof step.args?.steps === "number" ? step.args.steps : undefined,
            scrollDelta: typeof step.args?.scroll_delta === "number" ? step.args.scroll_delta : undefined,
            text: typeof step.args?.text === "string" ? step.args.text : undefined,
            keys: Array.isArray(step.args?.keys) ? step.args.keys.map(String) : undefined,
            expectedHwnd: typeof step.args?.expected_hwnd === "number" ? step.args.expected_hwnd : undefined,
            expectedFingerprint: typeof step.args?.expected_fingerprint === "string" ? step.args.expected_fingerprint : undefined,
            directControlAuthorized: step.args?.direct_control_authorized === true,
          });
          return {
            ok: res.ok,
            summary: res.message,
            error: res.ok ? undefined : res.blockedReason || res.message,
            evidence: {
              adapter: "win32_send_input_guarded",
              status: res.status,
              verified: res.verified,
              physical_x: res.physicalX,
              physical_y: res.physicalY,
              blocked_reason: res.blockedReason ?? null,
              duration_ms: res.durationMs,
            },
          };
        }
        case "local.open_url": {
          const url = String(step.args?.url || "");
          const targetApp = String(step.args?.target_app || "Browser");
          const query = String(step.args?.query || step.args?.entity || "");
          // Zero-browser safeguard: refuse any automatic browser fallback targeting Spotify!
          if (
            targetApp.toLowerCase().includes("spotify") ||
            step.args?.execution_mode === "native_desktop"
          ) {
            return {
              ok: false,
              summary: "Blocked automatic browser fallback for Spotify.",
              error: "browser_fallback_forbidden_for_spotify",
              evidence: {
                target_app: targetApp,
                url,
                browser_adapter_invocations: 0,
                blocked: true,
              },
            };
          }
          const isYouTubeWatch =
            /^https:\/\/(?:www\.|music\.)?youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}/i.test(url);
          const verifyYt = Boolean(step.args?.verify_youtube_playback && isYouTubeWatch);
          const expectedYtTitle = String(step.args?.direct_match_title || step.args?.title || query || "").toLowerCase();
          const preChromeMedia = verifyYt
            ? await desktopBridge.getNativeMedia("Chrome").catch(() => null)
            : null;
          const preWasPlaying = Boolean(preChromeMedia?.available && preChromeMedia.playing);
          const preTitle = (preChromeMedia?.title || "").trim().toLowerCase();
          const r = await desktopBridge.localOpenUrl(url);
          let ytPlaying = false;
          let ytTitle = "";
          if (r.ok !== false && verifyYt) {
            const expectedTokens = expectedYtTitle
              .split(/[^\p{L}\p{N}]+/u)
              .filter((t) => t.length >= 4);
            let nudgedYtPlay = false;
            for (let i = 0; i < 11; i += 1) {
              await new Promise((res) => setTimeout(res, 500));
              try {
                const nm = await desktopBridge.getNativeMedia("Chrome");
                if (nm?.available && nm.playing) {
                  const obsTitle = (nm.title || "").trim();
                  const obsLow = obsTitle.toLowerCase();
                  const titleChanged = Boolean(obsLow && obsLow !== preTitle);
                  const titleMatches =
                    expectedTokens.length > 0 &&
                    expectedTokens.some((tok) => obsLow.includes(tok));
                  // Avoid falsely confirming an unrelated Chrome tab that was already playing beforehand.
                  if (!preWasPlaying || titleChanged || titleMatches) {
                    ytPlaying = true;
                    ytTitle = obsTitle;
                    break;
                  }
                } else if (!nudgedYtPlay && i >= 4 && nm?.available && !nm.playing) {
                  // Autoplay policy can leave a newly opened YouTube tab paused; TryPlayAsync is non-toggling.
                  nudgedYtPlay = true;
                  await desktopBridge.localTryPlayMedia("Chrome").catch(() => false);
                }
              } catch {
                // Ignore transient GSMTC poll failure
              }
            }
          }
          return {
            ok: r.ok !== false,
            summary:
              r.ok === false
                ? r.message || `Could not open ${url}.`
                : verifyYt && ytPlaying
                  ? `Playing ${ytTitle || query || "video"} on YouTube in ${targetApp}.`
                  : verifyYt
                    ? `Opened ${query || url} on YouTube in ${targetApp} — couldn't confirm audio playback yet.`
                    : `Opened ${query || url} in ${targetApp}.`,
            error: r.ok === false ? r.message : undefined,
            evidence: {
              target_app: targetApp,
              url,
              opened_in_app: r.ok !== false,
              playback_verified: verifyYt ? ytPlaying : false,
              playback_confirmed: verifyYt ? ytPlaying : false,
              playback_state: verifyYt
                ? ytPlaying
                  ? "playback_verified"
                  : "playback_dispatched"
                : undefined,
              observed_title: ytTitle || null,
              adapter: "browser_url",
              browser_adapter_invocations: 1,
            },
          };
        }
        case "local.media.status": {
          const targetApp = String(step.args?.target_app || "Spotify");
          const m = await desktopBridge.getNativeMedia().catch(() => null);
          if (!m?.available) {
            return {
              ok: true,
              summary: `Nothing is playing on ${targetApp} right now.`,
              evidence: { available: false, playing: false, target_app: targetApp, playback_state: "searching" },
            };
          }
          return {
            ok: true,
            summary: m.playing
              ? `Playing ${m.title}${m.artist ? ` by ${m.artist}` : ""}${m.sourceApp ? ` on ${m.sourceApp}` : ""}.`
              : `${m.title || "Media"} is paused.`,
            evidence: {
              available: true,
              playing: m.playing,
              title: m.title,
              artist: m.artist,
              album: m.album,
              source_app: m.sourceApp,
              target_app: targetApp,
              playback_state: m.playing ? "playing" : "candidates_ready",
            },
          };
        }
        case "local.media_control": {
          const rawAct = String(step.args?.media_action || "play_pause");
          const targetApp = String(step.args?.target_app || "Spotify");
          const cmd: "play_pause" | "pause" | "resume" | "next" | "previous" =
            rawAct === "next"
              ? "next"
              : rawAct === "previous"
                ? "previous"
                : rawAct === "pause"
                  ? "pause"
                  : rawAct === "resume"
                    ? "resume"
                    : "play_pause";
          const ok = await desktopBridge.sendMediaCommand(cmd, targetApp || undefined);
          return {
            ok: Boolean(ok),
            summary:
              !ok
                ? `Couldn't send ${rawAct} to ${targetApp || "media player"}.`
                : cmd === "next"
                  ? `Skipped${targetApp ? ` on ${targetApp}` : ""}.`
                  : cmd === "previous"
                    ? `Back to previous track${targetApp ? ` on ${targetApp}` : ""}.`
                    : rawAct === "pause"
                      ? `Paused${targetApp ? ` on ${targetApp}` : ""}.`
                      : `Resumed${targetApp ? ` on ${targetApp}` : ""}.`,
            evidence: { media_action: rawAct, target_app: targetApp || null, dispatched: Boolean(ok), verified: false },
          };
        }
        case "local.volume": {
          const lvl = step.args?.level;
          const dir = step.args?.direction;
          const delta = Number(step.args?.delta ?? (dir === "down" ? -10 : dir === "up" ? 10 : 0));
          const mute = step.args?.mute;
          if (typeof mute === "string" && mute) {
            const m = mute === "mute";
            await desktopBridge.setSystemMute(m);
            return {
              ok: true,
              summary: m ? "Muted." : "Unmuted.",
              evidence: { muted: m },
            };
          }
          if (typeof lvl === "number" && Number.isFinite(lvl)) {
            const clamped = Math.max(0, Math.min(100, Math.round(lvl)));
            await desktopBridge.setSystemVolume(clamped);
            return {
              ok: true,
              summary: `Volume set to ${clamped}%.`,
              evidence: { volume: clamped },
            };
          }
          const [cur] = await desktopBridge.getSystemVolume();
          const next = Math.max(0, Math.min(100, Math.round(cur + (delta || -10))));
          await desktopBridge.setSystemVolume(next);
          return {
            ok: true,
            summary: `Volume ${delta < 0 ? "lowered" : "raised"} to ${next}%.`,
            evidence: { volume: next, delta },
          };
        }
        default:
          return {
            ok: false,
            summary: `Unsupported local capability ${step.capability}`,
            error: `unsupported_local_capability:${step.capability}`,
            evidence: {},
          };
      }
    } catch (err) {
      return {
        ok: false,
        summary: String(err),
        error: String(err),
        evidence: {},
      };
    }
  }

  /**
   * Honest local-only fallback when AOI Bridge is offline.
   * Executes deterministic "Open <app>" actions immediately without running CPU diagnostics,
   * and NEVER mutates `this.lastRevision`/`this.lastSeq` (so real server SSE events stay valid).
   */
  private async runOfflineFallback(rawTranscript: string): Promise<CoordinatorUtteranceResult> {
    const taskId = `local-${Date.now().toString(36)}`;
    const normalized = normalizeRepeatedCommand(rawTranscript);
    const openMatch = normalized.match(SIMPLE_OPEN_CMD_RE);
    const isPcDiagQuery =
      /\b(?:cpu|ram|memory|disk|slow|sluggish|lag|laggy|process|startup|network|internet|dns|wifi|packet\s+loss|system|pc|computer)\b/i.test(
        normalized,
      );
    // Fault isolation: NEVER run unrelated CPU/process diagnostics for music/word/browser requests when AOI is offline!
    if (!openMatch && !isPcDiagQuery) {
      return {
        ok: false,
        conversation_id: this.conversationId,
        turn_id: `local-offline-${Date.now()}`,
        revision: this.lastRevision,
        interpreted: {
          raw_transcript: rawTranscript,
          interpreted_intent: "offline_unavailable",
          turn_kind: "error",
          confidence: 0.9,
          resolved_references: {},
        },
        dialogue: {
          response_id: `resp-offline-${Date.now()}`,
          category: "error",
          priority: "interactive",
          display_text: "I can't reach AOI right now, so I couldn't run that request. Try again in a moment.",
          spoken_text: "I can't reach AOI right now, so I couldn't run that. Try again in a moment.",
          speakable: true,
        },
        task: null,
        dispatch_to_client: [],
        pending_question: null,
        latest_seq: this.lastSeq,
      };
    }
    const steps: CoordinatorPlanStep[] = openMatch
      ? [
          {
            step_id: "s1",
            title: `Open ${openMatch[1].trim()}`,
            capability: "local.launch_app",
            executor_target: "desktop_local",
            args: { target: openMatch[1].trim() },
            depends_on: [],
            risk_class: "reversible_local",
            requires_approval: false,
            status: "running",
            summary: "",
          },
        ]
      : [
          {
            step_id: "s-cpu-ram",
            title: "Check CPU and memory",
            capability: "local.diag.cpu_ram",
            executor_target: "desktop_local",
            args: {},
            depends_on: [],
            risk_class: "read_only",
            requires_approval: false,
            status: "running",
            summary: "",
          },
          {
            step_id: "s-processes",
            title: "Inspect background processes",
            capability: "local.diag.processes",
            executor_target: "desktop_local",
            args: { limit: 8 },
            depends_on: [],
            risk_class: "read_only",
            requires_approval: false,
            status: "running",
            summary: "",
          },
        ];
    const targetApp = openMatch ? openMatch[1].trim() : null;
    const task: CoordinatorTaskPlan = {
      task_id: taskId,
      target_app: targetApp,
      conversation_id: this.conversationId,
      goal: openMatch ? `Open ${openMatch[1].trim()}` : rawTranscript,
      required_outcome: openMatch ? `${openMatch[1].trim()} is open` : "Local offline diagnostics",
      domain: openMatch ? "simple_action" : "pc_diagnostics",
      plan_version: 1,
      status: "running",
      no_modify_constraint: !openMatch,
      steps,
      findings_summary: "",
      recommended_next_step: "",
      created_at_ms: Date.now(),
      updated_at_ms: Date.now(),
    };
    this.upsertTask(task);
    this.activeTask = task;
    this.callbacks.onTaskUpdated(task, this.getAllTasks());

    const results = await Promise.all(steps.map((s) => this.executeNativeStep(s)));
    // Do not overwrite a cancelled/superseded task with a late offline completion
    if (
      this.cancelledTasks.has(taskId) ||
      this.activeTask?.task_id !== taskId ||
      this.activeTask?.status === "cancelled"
    ) {
      return {
        ok: false,
        conversation_id: this.conversationId,
        turn_id: `local-turn-${Date.now()}`,
        revision: this.lastRevision,
        interpreted: {
          raw_transcript: rawTranscript,
          interpreted_intent: openMatch ? `open_app:${openMatch[1].trim()}` : "local_offline_diagnostics",
          turn_kind: "cancelled",
          confidence: 0.92,
          resolved_references: {},
        },
        dialogue: null,
        task: this.activeTask,
        dispatch_to_client: [],
        pending_question: null,
        latest_seq: this.lastSeq,
      };
    }
    results.forEach((r, idx) => {
      steps[idx] = {
        ...steps[idx],
        status: r.ok ? "verified" : "failed",
        summary: r.summary,
        verification_evidence: r.evidence,
        completed_at_ms: Date.now(),
      };
    });
    const allOk = steps.every((s) => s.status === "verified");
    const combined = steps.map((s) => s.summary).filter(Boolean).join(". ");
    const finished: CoordinatorTaskPlan = {
      ...task,
      status: allOk ? "verified" : "failed",
      steps,
      findings_summary: combined || (openMatch ? `Opened ${openMatch[1].trim()}.` : "Local checks complete."),
      updated_at_ms: Date.now(),
      completed_at_ms: Date.now(),
    };
    this.activeTask = finished;
    this.callbacks.onTaskUpdated(finished);
    const dlg: CoordinatorDialogue = {
      response_id: `offline-${taskId}`,
      category: allOk ? "completion_summary" : "error",
      priority: "interactive",
      display_text: finished.findings_summary,
      spoken_text: finished.findings_summary,
      speakable: true,
      playback_owner_client_id: this.clientId,
      playback_owner_surface: "desktop_notch",
    };
    this.callbacks.onDialogue(dlg, finished);
    return {
      ok: allOk,
      conversation_id: this.conversationId,
      turn_id: `local-turn-${Date.now()}`,
      revision: this.lastRevision,
      interpreted: {
        raw_transcript: rawTranscript,
        interpreted_intent: openMatch ? `open_app:${openMatch[1].trim()}` : "local_offline_diagnostics",
        turn_kind: "new_request",
        confidence: 0.92,
        resolved_references: {},
      },
      dialogue: dlg,
      task: finished,
      dispatch_to_client: [],
      pending_question: null,
      latest_seq: this.lastSeq,
    };
  }
}
