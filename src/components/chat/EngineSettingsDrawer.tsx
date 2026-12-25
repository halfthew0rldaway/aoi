import * as React from "react";
import { motion } from "motion/react";
import {
  CheckCircle2,
  Cpu,
  Download,
  RefreshCw,
  ShieldCheck,
  Sliders,
  Trash2,
  Volume2,
  X,
} from "lucide-react";

import type {
  FridayVoiceControls,
  VoiceLanguage,
} from "@/components/chat/useFridayVoice";

import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { nexusApi } from "@/lib/api";
import type {
  ChatExecutionLimits,
  ChatProviderOverride,
  ChatStatusResponse,
} from "@/types/nexus";

export interface EngineSettingsDrawerProps {
  open: boolean;
  status: ChatStatusResponse | null;
  executionLimits: ChatExecutionLimits;
  providerOverride: ChatProviderOverride;
  sttSupported: boolean;
  ttsSupported: boolean;
  voice?: FridayVoiceControls;
  onSaveProvider: (next: ChatProviderOverride) => Promise<void>;
  onSaveExecutionLimits: (next: ChatExecutionLimits) => void;
  onExportActiveThread: () => void;
  onResetAllThreads: () => void;
  onRefreshStatus: () => void;
  onClose: () => void;
}

const PROVIDER_PRESETS = [
  {
    label: "Ariaseta Router",
    baseUrl: "https://router.ariaseta.com/v1",
    model: "deepseek-v4.1-flash:fast",
  },
  {
    label: "OpenAI",
    baseUrl: "https://api.openai.com/v1",
    model: "gpt-4o-mini",
  },
  {
    label: "OpenRouter",
    baseUrl: "https://openrouter.ai/api/v1",
    model: "google/gemini-2.5-flash",
  },
] as const;

export function EngineSettingsDrawer({
  open,
  status,
  executionLimits,
  providerOverride,
  sttSupported,
  ttsSupported,
  voice,
  onSaveProvider,
  onSaveExecutionLimits,
  onExportActiveThread,
  onResetAllThreads,
  onRefreshStatus,
  onClose,
}: EngineSettingsDrawerProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [baseUrl, setBaseUrl] = React.useState(providerOverride.baseUrl);
  const [apiKey, setApiKey] = React.useState(providerOverride.apiKey);
  const [model, setModel] = React.useState(providerOverride.model);
  const [limitsDraft, setLimitsDraft] = React.useState(executionLimits);
  const [saving, setSaving] = React.useState(false);
  const [savedNotice, setSavedNotice] = React.useState<string | null>(null);
  const [limitsNotice, setLimitsNotice] = React.useState<string | null>(null);
  const [voiceDiag, setVoiceDiag] = React.useState<Awaited<ReturnType<typeof nexusApi.getVoiceDiagnostics>> | null>(null);
  const [voiceDiagBusy, setVoiceDiagBusy] = React.useState(false);

  const loadVoiceDiag = React.useCallback(() => {
    if (typeof nexusApi.getVoiceDiagnostics !== "function") return;
    void nexusApi
      .getVoiceDiagnostics()
      .then((d) => {
        if (d?.ok) setVoiceDiag(d);
      })
      .catch(() => {});
  }, []);

  React.useEffect(() => {
    if (open) {
      setBaseUrl(providerOverride.baseUrl);
      setApiKey(providerOverride.apiKey);
      setModel(providerOverride.model);
      setSavedNotice(null);
      setLimitsNotice(null);
      loadVoiceDiag();
    }
  }, [open, providerOverride, loadVoiceDiag]);

  React.useEffect(() => {
    if (open) setLimitsDraft(executionLimits);
  }, [open, executionLimits]);

  React.useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setSavedNotice(null);
    try {
      await onSaveProvider({
        baseUrl: baseUrl.trim(),
        apiKey: apiKey.trim(),
        model: model.trim(),
      });
      setSavedNotice("Engine configuration updated and probed.");
    } finally {
      setSaving(false);
    }
  };

  const handleClearOverride = async () => {
    setBaseUrl("");
    setApiKey("");
    setModel("");
    setSaving(true);
    try {
      await onSaveProvider({ baseUrl: "", apiKey: "", model: "" });
      setSavedNotice("Cleared client override. Reverted to server/fallback chain.");
    } finally {
      setSaving(false);
    }
  };

  const handleSaveExecutionLimits = () => {
    const valid =
      Number.isInteger(limitsDraft.max_model_calls) &&
      limitsDraft.max_model_calls >= 1 &&
      limitsDraft.max_model_calls <= 5 &&
      Number.isInteger(limitsDraft.max_output_tokens) &&
      limitsDraft.max_output_tokens >= 256 &&
      limitsDraft.max_output_tokens <= 8192 &&
      Number.isInteger(limitsDraft.max_seconds) &&
      limitsDraft.max_seconds >= 15 &&
      limitsDraft.max_seconds <= 180;
    if (!valid) {
      setLimitsNotice("Use values within the displayed ranges.");
      return;
    }
    onSaveExecutionLimits(limitsDraft);
    setLimitsNotice("Execution limits saved on this device.");
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Friday Engine and Fallbacks"
      className="fixed inset-0 z-50 flex justify-end"
    >
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 bg-[var(--overlay-backdrop)]"
      />

      <motion.aside
        initial={reducedMotion ? false : { x: 28, opacity: 0 }}
        animate={{ x: 0, opacity: 1 }}
        transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
        className="relative z-10 flex h-full w-full max-w-md flex-col border-l border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-2xl"
      >
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-5">
          <div className="flex items-center gap-2">
            <Sliders
              className="size-4 text-[var(--text-secondary)]"
              strokeWidth={1.5}
            />
            <h2 className="text-sm font-medium text-[var(--text-primary)]">
              Friday Engine &amp; Fallbacks
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close engine settings"
            className="inline-flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <X className="size-4" strokeWidth={1.5} />
          </button>
        </header>

        <ScrollArea className="min-h-0 flex-1">
          <div className="space-y-5 p-5">
            {/* Automatic Failover Chain Status */}
            <section className="space-y-2.5">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-medium text-[var(--text-secondary)]">
                  Automatic Failover Chain
                </h3>
                <button
                  type="button"
                  onClick={onRefreshStatus}
                  className="inline-flex items-center gap-1 text-xs text-[var(--accent-soft)] hover:text-[var(--text-primary)]"
                >
                  <RefreshCw className="size-3" strokeWidth={1.5} />
                  <span>Re-probe</span>
                </button>
              </div>

              <div className="divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-base)]/60">
                <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 text-[13px]">
                  <div className="min-w-0">
                    <p className="font-medium text-[var(--text-primary)]">
                      1. Direct LLM Router
                    </p>
                    <p className="truncate font-mono text-xs text-[var(--text-muted)]">
                      {status?.engines.remote_llm.base_url || "https://router.ariaseta.com/v1"}
                    </p>
                  </div>
                  <Badge
                    variant={
                      status?.engines.remote_llm.available ? "success" : "neutral"
                    }
                  >
                    {status?.engines.remote_llm.available ? "Ready" : "Optional"}
                  </Badge>
                </div>

                <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 text-[13px]">
                  <div className="min-w-0">
                    <p className="font-medium text-[var(--text-primary)]">
                      2. Friday VPS Gateway (Live LLMs)
                    </p>
                    <p className="truncate font-mono text-xs text-[var(--text-muted)]">
                      {status?.engines.openclaw_gateway?.url || "100.111.24.88:18789"}
                    </p>
                  </div>
                  <Badge
                    variant={
                      status?.engines.openclaw_gateway?.available
                        ? "success"
                        : "neutral"
                    }
                  >
                    {status?.engines.openclaw_gateway?.available
                      ? "Live"
                      : "Offline"}
                  </Badge>
                </div>

                <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 text-[13px]">
                  <div className="min-w-0">
                    <p className="font-medium text-[var(--text-primary)]">
                      3. Local Friday Brain
                    </p>
                    <p className="truncate text-xs text-[var(--text-muted)]">
                      SOUL + FTS5 ({status?.engines.local_brain.rules_count ?? 0} rules,{" "}
                      {status?.engines.local_brain.edges_count ?? 0} edges)
                    </p>
                  </div>
                  <Badge variant="success">Always On</Badge>
                </div>

                <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 text-[13px]">
                  <div className="min-w-0">
                    <p className="font-medium text-[var(--text-primary)]">
                      5. Browser Voice (STT / TTS)
                    </p>
                    <p className="text-xs text-[var(--text-muted)]">
                      Keyboard fallback active if mic unavailable
                    </p>
                  </div>
                  <Badge variant={sttSupported && ttsSupported ? "success" : "warning"}>
                    {sttSupported ? "STT" : "No STT"} · {ttsSupported ? "TTS" : "No TTS"}
                  </Badge>
                </div>
              </div>
            </section>

            <section className="space-y-3 border-t border-[var(--border-subtle)] pt-4">
              <div>
                <h3 className="text-[13px] font-medium text-[var(--text-primary)]">
                  Per-turn execution limits
                </h3>
                <p className="mt-1 text-xs text-[var(--text-muted)]">
                  These caps apply to each new chat turn. The server enforces the same ranges.
                </p>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label
                    htmlFor="friday-max-model-calls"
                    className="mb-1 block text-xs text-[var(--text-secondary)]"
                  >
                    Model calls (1–5)
                  </label>
                  <input
                    id="friday-max-model-calls"
                    aria-label="Maximum model calls"
                    type="number"
                    min={1}
                    max={5}
                    step={1}
                    value={limitsDraft.max_model_calls}
                    onChange={(event) =>
                      setLimitsDraft((current) => ({
                        ...current,
                        max_model_calls: Number(event.target.value),
                      }))
                    }
                    className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)] focus:border-[var(--accent-signal)] focus:outline-none"
                  />
                </div>
                <div>
                  <label htmlFor="friday-max-output-tokens" className="mb-1 block text-xs text-[var(--text-secondary)]">
                    Output tokens
                  </label>
                  <input
                    id="friday-max-output-tokens"
                    aria-label="Maximum output tokens"
                    type="number"
                    min={256}
                    max={8192}
                    step={256}
                    value={limitsDraft.max_output_tokens}
                    onChange={(event) =>
                      setLimitsDraft((current) => ({
                        ...current,
                        max_output_tokens: Number(event.target.value),
                      }))
                    }
                    className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)] focus:border-[var(--accent-signal)] focus:outline-none"
                  />
                </div>
                <div>
                  <label htmlFor="friday-max-seconds" className="mb-1 block text-xs text-[var(--text-secondary)]">
                    Time (seconds)
                  </label>
                  <input
                    id="friday-max-seconds"
                    aria-label="Maximum turn seconds"
                    type="number"
                    min={15}
                    max={180}
                    step={15}
                    value={limitsDraft.max_seconds}
                    onChange={(event) =>
                      setLimitsDraft((current) => ({
                        ...current,
                        max_seconds: Number(event.target.value),
                      }))
                    }
                    className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2 font-mono text-xs text-[var(--text-primary)] focus:border-[var(--accent-signal)] focus:outline-none"
                  />
                </div>
              </div>
              <button
                type="button"
                onClick={handleSaveExecutionLimits}
                className="inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 text-[13px] font-medium text-[var(--text-primary)] hover:border-[var(--accent-signal)]"
              >
                <ShieldCheck className="size-4" strokeWidth={1.5} />
                <span>Save execution limits</span>
              </button>
              {limitsNotice && (
                <p
                  className={`flex items-center gap-1.5 text-xs ${limitsNotice.startsWith("Use") ? "text-[var(--status-warning)]" : "text-[#4ade80]"}`}
                  role="status"
                >
                  <CheckCircle2 className="size-3.5 shrink-0" strokeWidth={1.5} />
                  <span>{limitsNotice}</span>
                </p>
              )}
            </section>

            {/* Connect Direct LLM Provider */}
            <section className="space-y-3 border-t border-[var(--border-subtle)] pt-4">
              <div className="flex items-center gap-2">
                <Cpu className="size-4 text-[var(--text-secondary)]" strokeWidth={1.5} />
                <h3 className="text-[13px] font-medium text-[var(--text-primary)]">
                  Connect Live LLM Provider
                </h3>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {PROVIDER_PRESETS.map((preset) => (
                  <button
                    key={preset.label}
                    type="button"
                    onClick={() => {
                      setBaseUrl(preset.baseUrl);
                      setModel(preset.model);
                    }}
                    className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 py-1 text-xs text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
                  >
                    {preset.label}
                  </button>
                ))}
              </div>

              <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3">
                <div>
                  <label
                    htmlFor="friday-provider-url"
                    className="mb-1 block text-xs text-[var(--text-secondary)]"
                  >
                    OpenAI-Compatible Base URL
                  </label>
                  <input
                    id="friday-provider-url"
                    type="url"
                    value={baseUrl}
                    onChange={(e) => setBaseUrl(e.target.value)}
                    placeholder="https://router.ariaseta.com/v1"
                    className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
                  />
                </div>

                <div>
                  <label
                    htmlFor="friday-provider-key"
                    className="mb-1 block text-xs text-[var(--text-secondary)]"
                  >
                    API Key (stored only in your browser)
                  </label>
                  <input
                    id="friday-provider-key"
                    type="password"
                    autoComplete="off"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder="sk-..."
                    className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
                  />
                </div>

                <div>
                  <label
                    htmlFor="friday-provider-model"
                    className="mb-1 block text-xs text-[var(--text-secondary)]"
                  >
                    Preferred Model
                  </label>
                  <input
                    id="friday-provider-model"
                    type="text"
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    placeholder="deepseek-v4.1-flash:fast"
                    className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none"
                  />
                </div>

                <div className="flex items-center gap-2 pt-1">
                  <button
                    type="submit"
                    disabled={saving}
                    className="inline-flex h-9 flex-1 items-center justify-center gap-1.5 rounded-lg bg-[var(--text-primary)] px-3 text-[13px] font-medium text-[var(--bg-base)] transition-colors duration-150 hover:bg-white disabled:opacity-40"
                  >
                    <ShieldCheck className="size-4" strokeWidth={1.5} />
                    <span>{saving ? "Probing..." : "Save & Probe"}</span>
                  </button>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => void handleClearOverride()}
                    className="h-9 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 text-xs text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
                  >
                    Clear
                  </button>
                </div>

                {savedNotice && (
                  <p className="flex items-center gap-1.5 text-xs text-[#4ade80]">
                    <CheckCircle2 className="size-3.5 shrink-0" strokeWidth={1.5} />
                    <span>{savedNotice}</span>
                  </p>
                )}
              </form>
            </section>

            {/* Voice & Speech Output */}
            {voice && (
              <section className="space-y-3 border-t border-[var(--border-subtle)] pt-4">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Volume2 className="size-4 text-[var(--text-secondary)]" strokeWidth={1.5} />
                    <h3 className="text-[13px] font-medium text-[var(--text-primary)]">
                      Voice &amp; Speech Output
                    </h3>
                  </div>
                  <span
                    title={`Active Voice: ${voice.activeVoiceLabel}`}
                    className="truncate rounded border border-[var(--border-subtle)] bg-[var(--bg-base)] px-1.5 py-0.5 text-[11px] font-mono text-[var(--accent-soft)]"
                  >
                    Active: {voice.activeVoiceLabel} ({voice.ttsBackend.toUpperCase()})
                  </span>
                </div>
                {voice.voiceFallbackNotice && (
                  <p className="text-[11px] text-[var(--status-warning)]">
                    {voice.voiceFallbackNotice}
                  </p>
                )}

                <div>
                  <div className="mb-1 block text-xs text-[var(--text-secondary)]">
                    Active Voice Provider (Desktop Notch &amp; Web App)
                  </div>
                  <div
                    id="friday-default-voice"
                    className="flex h-9 w-full items-center justify-between rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)]"
                  >
                    <span className="truncate font-medium">{voice.activeVoiceLabel}</span>
                    <span className="shrink-0 font-mono text-[10px] text-[var(--accent-soft)]">
                      {voice.ttsBackend === "deepgram"
                        ? "Nova-3 · Flux TTS · Gemini disabled"
                        : "en-GB · British · No fallback"}
                    </span>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label
                      htmlFor="friday-voice-lang"
                      className="mb-1 block text-xs text-[var(--text-secondary)]"
                    >
                      Voice Accent / STT Hint
                    </label>
                    <select
                      id="friday-voice-lang"
                      value={voice.lang}
                      onChange={(e) => voice.setLang(e.target.value as VoiceLanguage)}
                      className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent-signal)] focus:outline-none"
                    >
                      <option value="en-GB">English (UK · en-GB)</option>
                      <option value="en-US">English (General)</option>
                      <option value="auto">Auto</option>
                      <option value="id-ID">Indonesian (STT)</option>
                    </select>
                  </div>
                  <div>
                    <label
                      htmlFor="friday-voice-speed"
                      className="mb-1 block text-xs text-[var(--text-secondary)]"
                    >
                      Speech Speed
                    </label>
                    <select
                      id="friday-voice-speed"
                      value={String(voice.speechRate)}
                      onChange={(e) => voice.setSpeechRate(Number(e.target.value))}
                      className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent-signal)] focus:outline-none"
                    >
                      <option value="0.96">0.96x Relaxed</option>
                      <option value="1">1.00x Normal</option>
                      <option value="1.06">1.06x Sharp</option>
                      <option value="1.18">1.18x Fast</option>
                    </select>
                  </div>
                </div>

                {/* Voice Resource Manager Diagnostics (zero secrets exposed) */}
                {voiceDiag && (
                  <div className="space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5 text-[11px]">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-[var(--text-primary)]">
                        Voice Resource Manager
                      </span>
                      <Badge
                        variant={
                          voiceDiag.active_resource_health === "healthy"
                            ? "success"
                            : voiceDiag.active_resource_health === "unverified"
                              ? "neutral"
                              : "warning"
                        }
                      >
                        {voiceDiag.active_resource_id} · {voiceDiag.active_resource_health}
                      </Badge>
                    </div>
                    <div className="grid grid-cols-2 gap-x-3 gap-y-1 font-mono text-[10px] text-[var(--text-secondary)]">
                      <span>Model: {voiceDiag.voice.model}</span>
                      <span>Policy: {voiceDiag.selection_policy}</span>
                      <span>Req today: {voiceDiag.requests_today_measured}</span>
                      <span>Quota errs: {voiceDiag.quota_errors_today_measured}</span>
                      <span>Tokens today: {voiceDiag.tokens_today_measured ?? 0}</span>
                      <span>Error rate: {voiceDiag.error_rate_pct ?? 0}%</span>
                      <span>Cache hit: {voiceDiag.cache.hit_rate_pct}%</span>
                      <span>
                        Cache: {voiceDiag.cache.disk_kb} KB / {voiceDiag.cache.disk_cap_mb} MB
                      </span>
                      <span>
                        Active: {voiceDiag.active_synthesis_sessions}/{voiceDiag.max_concurrent_synthesis}
                      </span>
                      <span>
                        TTFA: {voiceDiag.metrics.last_ttfa_ms != null ? `${voiceDiag.metrics.last_ttfa_ms} ms` : "—"}
                      </span>
                      <span>Quota left: Unknown</span>
                      <span className="truncate">
                        Last ok: {voiceDiag.last_success_at ? voiceDiag.last_success_at.slice(11, 19) + "Z" : "—"}
                      </span>
                    </div>
                    {voiceDiag.recent_failures && voiceDiag.recent_failures.length > 0 && (
                      <div className="truncate rounded bg-[var(--status-warning-bg)] px-2 py-1 font-mono text-[10px] text-[#fde047]">
                        Last failure: {voiceDiag.recent_failures[0].failure_kind} ({voiceDiag.recent_failures[0].status_code}) on {voiceDiag.recent_failures[0].model}
                      </div>
                    )}
                    {voiceDiag.resources.length > 0 && (
                      <div className="space-y-1 border-t border-[var(--border-subtle)] pt-1.5">
                        {voiceDiag.resources.map((r) => (
                          <div key={r.resource_id} className="flex items-center justify-between gap-2 text-[10px]">
                            <span className="truncate font-mono text-[var(--text-secondary)]">
                              [{r.slot}] {r.project_id} · #{r.key_fingerprint} ({r.health})
                            </span>
                            {r.resource_id !== voiceDiag.active_resource_id && r.enabled && (
                              <button
                                type="button"
                                disabled={voiceDiagBusy}
                                onClick={() => {
                                  setVoiceDiagBusy(true);
                                  void nexusApi
                                    .selectVoiceResource(r.resource_id)
                                    .finally(() => {
                                      setVoiceDiagBusy(false);
                                      loadVoiceDiag();
                                    });
                                }}
                                className="rounded border border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] text-[var(--text-primary)] hover:border-[var(--accent-signal)]"
                              >
                                Use
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                    <div className="flex items-center gap-1.5 pt-0.5">
                      <button
                        type="button"
                        disabled={voiceDiagBusy}
                        onClick={() => {
                          setVoiceDiagBusy(true);
                          void nexusApi.validateVoiceResources().finally(() => {
                            setVoiceDiagBusy(false);
                            loadVoiceDiag();
                          });
                        }}
                        className="rounded border border-[var(--border-subtle)] px-2 py-1 text-[10px] text-[var(--text-primary)] hover:border-[var(--border-default)]"
                      >
                        {voiceDiagBusy ? "Checking..." : "Validate"}
                      </button>
                      <button
                        type="button"
                        disabled={voiceDiagBusy}
                        onClick={() => {
                          setVoiceDiagBusy(true);
                          void nexusApi.clearVoiceCache("all").finally(() => {
                            setVoiceDiagBusy(false);
                            loadVoiceDiag();
                          });
                        }}
                        className="rounded border border-[var(--border-subtle)] px-2 py-1 text-[10px] text-[var(--text-secondary)] hover:border-[var(--status-danger)] hover:text-[#f87171]"
                      >
                        Clear Audio Cache
                      </button>
                    </div>
                  </div>
                )}
              </section>
            )}

            {/* Local Recovery Tools */}
            <section className="space-y-2.5 border-t border-[var(--border-subtle)] pt-4">
              <h3 className="text-xs font-medium text-[var(--text-secondary)]">
                Backup &amp; Recovery
              </h3>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={onExportActiveThread}
                  className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 text-xs font-medium text-[var(--text-primary)] hover:border-[var(--border-default)]"
                >
                  <Download className="size-3.5" strokeWidth={1.5} />
                  <span>Export .md</span>
                </button>
                <button
                  type="button"
                  onClick={onResetAllThreads}
                  className="inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 text-xs font-medium text-[var(--text-secondary)] hover:border-[var(--status-danger)] hover:text-[#f87171]"
                >
                  <Trash2 className="size-3.5" strokeWidth={1.5} />
                  <span>Clear History</span>
                </button>
              </div>
            </section>
          </div>
        </ScrollArea>
      </motion.aside>
    </div>
  );
}

export default EngineSettingsDrawer;
