export type ActiveSurface = "chat" | "situation" | "graph" | "sim" | "council";

export type KnowledgeFilter = "all" | "rules" | "edges" | "skills" | "dreams";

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

export type MemoryGraphData = {
  rules: MemoryRule[];
  edges: CausalEdge[];
  skills: SkillSummary[];
  dreams: DreamEntry[];
  matched_rule_ids: number[];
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
  | "local_brain";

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

export type ChatMessageRecord = {
  id: string;
  role: "user" | "assistant";
  content: string;
  createdAt: number;
  engine?: ChatEngineId;
  model?: string;
  fallback?: boolean;
  providerError?: string | null;
  recallCount?: number;
  latencyMs?: number;
  status?: "streaming" | "done" | "interrupted" | "error";
};

export type ChatThread = {
  id: string;
  title: string;
  updatedAt: number;
  messages: ChatMessageRecord[];
};

export type ChatProviderOverride = {
  baseUrl: string;
  apiKey: string;
  model: string;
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
      };
    }
  | {
      type: "delta";
      data: {
        text: string;
      };
    }
  | {
      type: "done";
      data: {
        full_text: string;
        engine: ChatEngineId;
        model: string;
        fallback: boolean;
        latency_ms: number;
      };
    };
