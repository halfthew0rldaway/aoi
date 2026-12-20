/**
 * Provider-Abstracted Real-Time STT Client Layer for Friday Desktop.
 *
 * Enforces Cloud-First, GPU-Independent routing:
 * 1. Local microphone capture + VAD (always local; silence never uploaded)
 * 2. Primary Cloud Provider via AOI Bridge (Deepgram Nova-3 / Groq Whisper Turbo / Gemini Flash)
 * 3. Local CPU Fallback (zero RTX 2060 VRAM)
 * 4. Optional Local GPU Fallback (ONLY when explicitly enabled by user)
 *
 * API keys NEVER reside in the frontend bundle; all cloud calls authenticate to AOI Bridge.
 */

import { desktopBridge } from "./bridge";

export type SttPrivacyMode = "cloud_first" | "hybrid" | "local_only" | "offline_only";

export interface SttProviderCapabilities {
  providerId: string;
  displayName: string;
  model: string;
  supportsStreaming: boolean;
  supportsInterim: boolean;
  supportsMultilingualIdEn: boolean;
  requiresLocalGpu: boolean;
  estimatedCostPerHourUsd: number;
  configured: boolean;
}

export interface SttTranscriptEvent {
  ok: boolean;
  provider: string;
  model: string;
  rawTranscript: string;
  finalTranscript: string;
  partialTranscript: string;
  isFinal: boolean;
  language: string;
  confidence: number | null;
  words?: Array<Record<string, unknown>>;
  connectionState: "connected" | "closed" | "error" | "idle";
  error: string | null;
  latencyMs: number;
  firstPartialMs: number | null;
  usedFallback: boolean;
}

export interface SttProvider {
  connect(opts?: { lang?: string; hotwords?: string }): Promise<boolean>;
  disconnect(): Promise<void>;
  sendAudio(base64WavOrPcm: string): Promise<void>;
  receivePartial(): Promise<SttTranscriptEvent | null>;
  receiveFinal(): Promise<SttTranscriptEvent>;
  cancel(): Promise<void>;
  healthCheck(): Promise<{ ok: boolean; provider: string; state: string }>;
  getCapabilities(): SttProviderCapabilities;
}

export interface SttRouteDecision {
  privacyMode: SttPrivacyMode;
  allowCloud: boolean;
  allowLocalCpu: boolean;
  allowLocalGpu: boolean;
  order: Array<"cloud" | "local_cpu" | "local_gpu">;
}

/**
 * Pure deterministic STT routing policy.
 * Guarantees RTX 2060 is never mandatory and local_only/offline_only never touch the cloud.
 */
export function resolveSttRoute(
  privacyMode: SttPrivacyMode = "cloud_first",
  allowLocalGpu = false,
): SttRouteDecision {
  const mode: SttPrivacyMode =
    privacyMode === "hybrid" || privacyMode === "local_only" || privacyMode === "offline_only"
      ? privacyMode
      : "cloud_first";

  if (mode === "local_only" || mode === "offline_only") {
    const order: Array<"cloud" | "local_cpu" | "local_gpu"> = allowLocalGpu
      ? ["local_cpu", "local_gpu"]
      : ["local_cpu"];
    return {
      privacyMode: mode,
      allowCloud: false,
      allowLocalCpu: true,
      allowLocalGpu,
      order,
    };
  }

  const order: Array<"cloud" | "local_cpu" | "local_gpu"> = allowLocalGpu
    ? ["cloud", "local_cpu", "local_gpu"]
    : ["cloud", "local_cpu"];
  return {
    privacyMode: mode,
    allowCloud: true,
    allowLocalCpu: true,
    allowLocalGpu,
    order,
  };
}

/**
 * AOI Bridge Cloud-First Provider (zero API keys in frontend; routes to Deepgram/Groq/Gemini on VPS).
 */
export class AoiBridgeSttProvider implements SttProvider {
  private lastPayload = "";
  private lang = "auto";
  private hotwords = "";
  private prompt = "";
  private connected = false;
  private cancelled = false;

  constructor(private readonly preferredProvider = "auto") {}

  async connect(opts?: { lang?: string; hotwords?: string; prompt?: string }): Promise<boolean> {
    this.lang = opts?.lang || "auto";
    this.hotwords = opts?.hotwords || "";
    this.prompt = opts?.prompt || "";
    this.lastPayload = "";
    this.cancelled = false;
    this.connected = true;
    return true;
  }

  async disconnect(): Promise<void> {
    this.connected = false;
    this.lastPayload = "";
  }

  async sendAudio(base64Wav: string): Promise<void> {
    if (!this.cancelled) {
      this.lastPayload = base64Wav;
    }
  }

  async receivePartial(): Promise<SttTranscriptEvent | null> {
    if (!this.connected || this.cancelled || !this.lastPayload) return null;
    return null;
  }

  async receiveFinal(): Promise<SttTranscriptEvent> {
    const t0 = performance.now();
    if (this.cancelled || !this.lastPayload) {
      return {
        ok: false,
        provider: this.preferredProvider,
        model: "",
        rawTranscript: "",
        finalTranscript: "",
        partialTranscript: "",
        isFinal: true,
        language: this.lang,
        confidence: null,
        connectionState: "closed",
        error: "Cancelled or empty audio.",
        latencyMs: 0,
        firstPartialMs: null,
        usedFallback: false,
      };
    }
    const res = await desktopBridge.voiceSttTranscribe(this.lastPayload, {
      lang: this.lang,
      hotwords: this.hotwords,
      prompt: this.prompt,
      isPartial: false,
    });
    return {
      ok: Boolean(res.ok && res.text?.trim()),
      provider: res.engine || this.preferredProvider,
      model: res.device || "",
      rawTranscript: res.text || "",
      finalTranscript: res.text || "",
      partialTranscript: res.text || "",
      isFinal: true,
      language: res.language || this.lang,
      confidence: typeof res.confidence === "number" ? res.confidence : null,
      connectionState: "closed",
      error: res.error || null,
      latencyMs: res.latencyMs || Math.round(performance.now() - t0),
      firstPartialMs: null,
      usedFallback: Boolean(res.usedFallback),
    };
  }

  async cancel(): Promise<void> {
    this.cancelled = true;
    this.lastPayload = "";
    this.connected = false;
  }

  async healthCheck(): Promise<{ ok: boolean; provider: string; state: string }> {
    try {
      const res = await desktopBridge.aoiGet<{ ok?: boolean }>("/api/voice/stt/providers");
      return { ok: Boolean(res?.ok), provider: "aoi_cloud_router", state: res?.ok ? "ready" : "unavailable" };
    } catch {
      return { ok: false, provider: "aoi_cloud_router", state: "offline" };
    }
  }

  getCapabilities(): SttProviderCapabilities {
    return {
      providerId: "aoi_cloud_router",
      displayName: "AOI Cloud STT (Deepgram / Groq / Gemini)",
      model: this.preferredProvider,
      supportsStreaming: true,
      supportsInterim: true,
      supportsMultilingualIdEn: true,
      requiresLocalGpu: false,
      estimatedCostPerHourUsd: 0.04,
      configured: true,
    };
  }
}
