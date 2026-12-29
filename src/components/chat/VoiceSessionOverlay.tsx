import * as React from "react";
import { motion } from "motion/react";
import {
  AlertTriangle,
  AudioLines,
  Globe,
  Mic,
  MicOff,
  Send,
  Square,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";

import type {
  FridayVoiceControls,
  VoiceLanguage,
} from "@/components/chat/useFridayVoice";
import {
  useConversationSync,
  type ConversationSyncHandle,
} from "@/components/chat/useConversationSync";
import { Badge } from "@/components/ui/badge";
import {
  OrbComposing,
  OrbConnecting,
  OrbListening,
  OrbWorking,
} from "@/components/ui/thinking-orb";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { stripEmojis } from "@/lib/humanize";
import { cn } from "@/lib/utils";

export interface VoiceSessionOverlayProps {
  open: boolean;
  voice: FridayVoiceControls;
  convSync?: ConversationSyncHandle;
  isStreaming: boolean;
  handsFree: boolean;
  onToggleHandsFree: () => void;
  lastUserText: string;
  lastAssistantText: string;
  moodTitle: string;
  engineLabel: string;
  onSendMessage: (text: string) => void;
  onStopGeneration: () => void;
  onClose: () => void;
}

export function VoiceSessionOverlay({
  open,
  voice,
  convSync: sharedConvSync,
  isStreaming,
  handsFree,
  onToggleHandsFree,
  lastUserText,
  lastAssistantText,
  moodTitle,
  engineLabel,
  onSendMessage,
  onStopGeneration,
  onClose,
}: VoiceSessionOverlayProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [fallbackDraft, setFallbackDraft] = React.useState("");
  const localConvSync = useConversationSync({
    enabled: open && !sharedConvSync,
    onSpokenDialogue: (dlg) => {
      if (voice.autoSpeak && dlg.spoken_text) {
        if (dlg.preempt_progress) {
          voice.stopSpeaking("preempted");
        }
        voice.speak(dlg.spoken_text, undefined, {
          responseId: dlg.response_id,
        });
      }
    },
    onInterrupted: () => {
      // Immediately silence Web TTS and clear stale Speaking state when interrupted on Notch or Web
      voiceRef.current.stopSpeaking("remote_barge_in");
    },
  });
  const convSync = sharedConvSync ?? localConvSync;
  const voiceRef = React.useRef(voice);
  voiceRef.current = voice;

  React.useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        voiceRef.current.stopListening();
        voiceRef.current.stopSpeaking();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const humanizeWebPipelineText = (raw?: string | null): string => {
    const clean = (raw || "").trim();
    if (!clean) return "";
    if (/^analy[sz]e\s+request\s+with\s+aoi\b/i.test(clean)) return "Thinking through your request";
    return clean.replace(/^answer:\s*/i, "");
  };

  const humanizeWebStatus = (raw?: string | null): string => {
    switch ((raw || "").toLowerCase()) {
      case "verified":
        return "Done";
      case "running":
      case "started":
        return "Running";
      case "awaiting_client":
        return "Waiting for app";
      case "awaiting_approval":
        return "Needs approval";
      case "partially_completed":
        return "Partial";
      case "cancelled":
        return "Cancelled";
      case "superseded":
        return "Replaced";
      case "failed":
        return "Failed";
      case "planned":
        return "Planned";
      case "completed":
        return "Completed";
      case "idle":
      case "":
        return "Standby";
      default:
        return raw || "Standby";
    }
  };

  if (!open) {
    return null;
  }

  const phase: "listening" | "thinking" | "speaking" | "idle" =
    voice.isListening && !voice.providerDisconnected && voice.sttSupported
      ? "listening"
      : isStreaming || voice.isTranscribing || voice.connectingProvider
        ? "thinking"
        : voice.isSpeaking
          ? "speaking"
          : "idle";

  const statusCopy = voice.providerDisconnected
    ? "Voice provider disconnected — tap to retry"
    : voice.connectingProvider
      ? "Connecting to Deepgram..."
      : voice.isTranscribing
        ? "Transcribing speech..."
        : phase === "listening"
          ? "Listening to you..."
          : phase === "thinking"
            ? "Friday is thinking..."
            : phase === "speaking"
              ? "Friday is speaking..."
              : voice.sttSupported
                ? "Tap the orb or microphone to talk"
                : "Voice input unavailable — type below to hear Friday";

  const cycleLang = () => {
    const order: VoiceLanguage[] = ["en-GB", "en-US", "auto", "id-ID"];
    const next = order[(order.indexOf(voice.lang) + 1) % order.length];
    voice.setLang(next);
  };

  const langBadge =
    voice.lang === "en-GB"
      ? "EN-GB"
      : voice.lang === "auto"
        ? "AUTO"
        : voice.lang === "id-ID"
          ? "ID"
          : "EN";

  const handleOrbClick = () => {
    if (phase === "thinking") {
      onStopGeneration();
      return;
    }
    if (phase === "speaking") {
      const t0 = performance.now();
      voice.stopSpeaking("barge_in");
      convSync.notifyInterrupt(Math.round((performance.now() - t0) * 100) / 100);
      if (voice.sttSupported) {
        void voice.startListening();
      }
      return;
    }
    if (voice.isListening) {
      voice.stopListening();
    } else {
      void voice.startListening();
    }
  };

  const handleFallbackSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = fallbackDraft.trim();
    if (!trimmed || isStreaming) return;
    setFallbackDraft("");
    if (convSync.shouldRouteUtterance(trimmed)) {
      void convSync.submitUtterance(trimmed).then((res) => {
        if (!res.ok) onSendMessage(trimmed);
      });
      return;
    }
    onSendMessage(trimmed);
  };

  const ringScale = 1 + Math.min(0.24, voice.audioLevel * 0.35);

  return (
    <motion.div
      role="dialog"
      aria-modal="true"
      aria-label="Friday Voice Session"
      initial={reducedMotion ? false : { opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.2, ease: "easeOut" }}
      className="fixed inset-0 z-50 flex flex-col bg-[var(--bg-base)]/98 text-[var(--text-primary)] backdrop-blur-md"
    >
      {/* Top Bar */}
      <header className="flex h-16 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-4 sm:px-6">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex size-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--accent-soft)]">
            <AudioLines className="size-4" strokeWidth={1.5} />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h2 className="truncate text-sm font-medium text-[var(--text-primary)]">
                Friday Live Voice
              </h2>
              <Badge
                variant="accent"
                title={`Active voice: ${voice.activeVoiceLabel} (${voice.ttsBackend.toUpperCase()})`}
                className="hidden border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] font-mono text-[10px] text-[var(--accent-soft)] sm:inline-flex"
              >
                Active: {voice.activeVoiceLabel} · {voice.ttsBackend.toUpperCase()}
              </Badge>
            </div>
            <p className="truncate text-xs text-[var(--text-secondary)]">
              {moodTitle} · {engineLabel}
              {voice.voiceFallbackNotice ? ` · ${voice.voiceFallbackNotice}` : ""}
            </p>
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <div
            aria-label="Active Friday Voice"
            title={`Provider: ${voice.ttsBackend} · STT: ${voice.sttProvider} · Gemini voice: ${voice.geminiVoiceStatus}`}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs font-medium text-[var(--text-secondary)]"
          >
            <span className="font-mono text-[11px] text-[var(--accent-soft)]">
              {voice.ttsBackend === "deepgram"
                ? voice.activeVoiceLabel.includes("Sienna")
                  ? "Sienna · DG"
                  : "Jess · DG"
                : "Aoede · UK"}
            </span>
          </div>

          <button
            type="button"
            onClick={cycleLang}
            aria-label="Switch speech language"
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 text-xs font-medium text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <Globe className="size-3.5" strokeWidth={1.5} />
            <span className="font-mono">{langBadge}</span>
          </button>

          <button
            type="button"
            onClick={() => {
              const speeds = [1.0, 1.06, 1.18];
              const idx = speeds.findIndex((s) => Math.abs(s - voice.speechRate) < 0.03);
              voice.setSpeechRate(speeds[(idx + 1) % speeds.length]);
            }}
            aria-label="Cycle speech rate"
            className="hidden h-9 items-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 text-xs font-mono text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)] sm:inline-flex"
          >
            {voice.speechRate.toFixed(2).replace(/0$/, "")}x
          </button>

          <button
            type="button"
            onClick={onToggleHandsFree}
            aria-pressed={handsFree}
            title={
              handsFree
                ? "Hands-Free On: automatically re-opens your microphone after Friday finishes speaking"
                : "Hands-Free Off: tap the orb or mic button manually when you want to speak"
            }
            className={cn(
              "hidden h-9 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors duration-150 sm:inline-flex",
              handsFree
                ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--text-primary)]"
                : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] hover:border-[var(--border-default)]",
            )}
          >
            <span>Hands-Free {handsFree ? "On" : "Off"}</span>
          </button>

          <button
            type="button"
            onClick={() => {
              voice.stopListening();
              voice.stopSpeaking();
              onClose();
            }}
            aria-label="Close voice session"
            className="inline-flex size-9 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
          >
            <X className="size-4" strokeWidth={1.5} />
          </button>
        </div>
      </header>

      {/* Center Stage: Reactive ThinkingOrb + Live Transcript */}
      <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-6 overflow-y-auto px-6 py-8 text-center">
        <div className="relative flex items-center justify-center">
          {/* Audio-level reactive halo ring */}
          <motion.div
            aria-hidden="true"
            animate={
              reducedMotion
                ? undefined
                : {
                    scale:
                      phase === "listening"
                        ? ringScale
                        : phase === "speaking"
                          ? [1, 1.08, 1]
                          : 1,
                    opacity: phase === "idle" ? 0.25 : 0.75,
                  }
            }
            transition={
              phase === "speaking"
                ? { duration: 1.6, repeat: Infinity, ease: "easeInOut" }
                : { duration: 0.12, ease: "easeOut" }
            }
            className={cn(
              "pointer-events-none absolute size-[244px] rounded-full border transition-colors duration-300",
              phase === "listening"
                ? "border-[var(--accent-signal)]/60"
                : phase === "speaking"
                  ? "border-white/30"
                  : phase === "thinking"
                    ? "border-[var(--accent-soft)]/45"
                    : "border-[var(--border-subtle)]",
            )}
          />

          <button
            type="button"
            onClick={handleOrbClick}
            aria-label={
              phase === "listening"
                ? "Stop listening"
                : phase === "thinking"
                  ? "Stop Friday response"
                  : "Start talking to Friday"
            }
            className="relative flex size-[220px] items-center justify-center rounded-full focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--accent-signal)]"
          >
            {phase === "listening" ? (
              <OrbListening
                size={210}
                surface="dark"
                showCaption={false}
                speed={1.25 + voice.audioLevel * 1.1}
                caption="Listening"
              />
            ) : phase === "thinking" ? (
              <OrbWorking
                size={210}
                surface="dark"
                showCaption={false}
                speed={1.45}
                caption="Thinking"
              />
            ) : phase === "speaking" ? (
              <OrbComposing
                size={210}
                surface="dark"
                showCaption={false}
                speed={1.15}
                caption="Speaking"
              />
            ) : (
              <OrbConnecting
                size={210}
                surface="dark"
                showCaption={false}
                speed={0.55}
                caption="Ready"
              />
            )}
          </button>
        </div>

        <div className="max-w-xl space-y-3">
          <div className="flex items-center justify-center gap-2">
            <Badge
              variant={
                phase === "listening"
                  ? "accent"
                  : phase === "speaking"
                    ? "success"
                    : "neutral"
              }
            >
              {statusCopy}
            </Badge>
          </div>

          {voice.interimTranscript && (
            <p className="text-base font-medium text-[var(--text-primary)]">
              &ldquo;{voice.interimTranscript}&rdquo;
            </p>
          )}

          {!voice.interimTranscript && lastAssistantText && (
            <p className="line-clamp-4 text-sm leading-relaxed text-[var(--text-secondary)]">
              {stripEmojis(lastAssistantText)}
            </p>
          )}

          {!voice.interimTranscript && !lastAssistantText && lastUserText && (
            <p className="text-xs text-[var(--text-muted)]">
              You: {lastUserText}
            </p>
          )}

          {(convSync.activeTask || Object.keys(convSync.streams).length > 0) && (
            <div className="mx-auto mt-3 w-full max-w-2xl space-y-2.5 text-left">
              {/* Coordinated Multi-Stream Strip */}
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {(
                  [
                    ["audio_perception", "Audio", "bg-[#6894d4]"],
                    ["understanding", "Understanding", "bg-[#9a86cf]"],
                    ["planning", "Planning", "bg-[#c4924c]"],
                    ["execution", "Execution", "bg-[#4db3b3]"],
                  ] as const
                ).map(([sid, label, dotCls]) => {
                  const st = convSync.streams[sid];
                  return (
                    <div
                      key={sid}
                      className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-2"
                    >
                      <div className="flex items-center justify-between gap-1 text-[10px] font-semibold uppercase tracking-wide text-[var(--text-muted)]">
                        <span className="inline-flex items-center gap-1.5">
                          <span className={cn("size-1.5 rounded-full", dotCls)} />
                          {label}
                        </span>
                        <span className="font-mono font-normal text-[var(--text-secondary)]">
                          {humanizeWebStatus(st?.status)}
                        </span>
                      </div>
                      <p className="mt-1 truncate text-xs font-medium text-[var(--text-primary)]">
                        {humanizeWebPipelineText(st?.headline) || "Standby"}
                      </p>
                      {st?.detail && (
                        <p className="truncate text-[10px] text-[var(--text-muted)]">
                          {humanizeWebPipelineText(st.detail)}
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>

              {convSync.activeTask && (
                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-3">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="truncate font-medium text-[var(--text-primary)]">
                        {humanizeWebPipelineText(convSync.activeTask.goal)}
                      </span>
                      {convSync.activeTargetApp && (
                        <span className="shrink-0 rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-secondary)]">
                          {convSync.activeTargetApp}
                        </span>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
                        {humanizeWebStatus(convSync.activeTask.status)}
                      </span>
                      {convSync.activeTask.no_modify_constraint && (
                        <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
                          Read-only
                        </span>
                      )}
                      {!convSync.playbackOwnedByWeb && (
                        <button
                          type="button"
                          onClick={() => void convSync.claimWebPlayback()}
                          className="rounded border border-[var(--border-default)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                        >
                          Speak on Web
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {convSync.activeTask.steps.map((step) => (
                      <span
                        key={step.step_id}
                        title={step.summary || step.error || step.title}
                        className={cn(
                          "inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px]",
                          step.status === "verified"
                            ? "border-[#2b4737] bg-[#1a2920] text-[#9ad1b3]"
                            : step.status === "running" || step.status === "awaiting_client"
                              ? "border-[#363e52] bg-[#1d222e] text-[var(--text-primary)]"
                              : step.status === "awaiting_approval"
                                ? "border-[#453723] bg-[#282117] text-[#dfb97e]"
                                : step.status === "failed" || step.status === "blocked"
                                  ? "border-[#47282b] bg-[#2a191b] text-[#e4a1a1]"
                                  : "border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-muted)]",
                        )}
                      >
                        {step.status === "verified"
                          ? "✓"
                          : step.status === "running" || step.status === "awaiting_client"
                            ? "…"
                            : step.status === "awaiting_approval"
                              ? "!"
                              : step.status === "failed"
                                ? "✕"
                                : "·"}{" "}
                        {step.title}
                      </span>
                    ))}
                  </div>
                  {convSync.activeTasks.length > 1 && (
                    <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-[var(--border-subtle)] pt-2">
                      <span className="text-[10px] font-semibold uppercase tracking-wide text-[var(--text-muted)]">
                        Concurrent tasks:
                      </span>
                      {convSync.activeTasks.map((t) => (
                        <span
                          key={t.task_id}
                          className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)]"
                        >
                          {t.goal}
                          <button
                            type="button"
                            onClick={() => void convSync.cancelTask(false, t.task_id)}
                            aria-label={`Cancel ${t.goal}`}
                            className="ml-0.5 text-[var(--text-muted)] hover:text-[#e4a1a1]"
                          >
                            ×
                          </button>
                        </span>
                      ))}
                    </div>
                  )}
                  {convSync.activeTask.findings_summary && (
                    <p className="mt-2 text-xs leading-relaxed text-[var(--text-secondary)]">
                      {convSync.activeTask.findings_summary}
                    </p>
                  )}
                  {convSync.activeTask.steps.some((s) => s.status === "awaiting_approval") && (
                    <div className="mt-2 flex flex-wrap gap-2">
                      {convSync.activeTask.steps
                        .filter((s) => s.status === "awaiting_approval")
                        .map((step) => (
                          <React.Fragment key={step.step_id}>
                            <button
                              type="button"
                              onClick={() => void convSync.approveStep(step.step_id, true)}
                              className="rounded-md border border-[#2b4737] bg-[#1a2920] px-2.5 py-1 text-[11px] font-medium text-[#9ad1b3] hover:bg-[#22362a]"
                            >
                              Approve: {step.title}
                            </button>
                            <button
                              type="button"
                              onClick={() => void convSync.approveStep(step.step_id, false)}
                              className="rounded-md border border-[#47282b] bg-[#2a191b] px-2.5 py-1 text-[11px] font-medium text-[#e4a1a1] hover:bg-[#382023]"
                            >
                              Skip
                            </button>
                          </React.Fragment>
                        ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {voice.voiceError && (
            <div
              role="alert"
              className="mx-auto flex max-w-md items-center gap-2 rounded-xl border border-[var(--status-warning)]/40 bg-[var(--status-warning-bg)] px-3.5 py-2.5 text-left text-xs text-[#fde047]"
            >
              <AlertTriangle className="size-4 shrink-0" strokeWidth={1.5} />
              <span className="flex-1">{voice.voiceError}</span>
              {voice.canRetrySpeech && (
                <button
                  type="button"
                  onClick={() => voice.retryLastSpeech()}
                  className="shrink-0 rounded-md border border-[#fde047]/40 bg-black/20 px-2 py-1 text-[11px] font-medium text-[#fef08a] hover:bg-black/35"
                >
                  Retry Voice
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Bottom Controls + Guaranteed Keyboard Fallback */}
      <footer className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--surface-1)]/90 px-4 py-4 sm:px-6">
        <div className="mx-auto flex w-full max-w-2xl flex-col gap-3">
          <div className="flex flex-wrap items-center justify-center gap-2.5">
            <button
              type="button"
              onClick={() =>
                voice.isListening
                  ? voice.stopListening()
                  : void voice.startListening()
              }
              disabled={isStreaming}
              className={cn(
                "inline-flex h-11 items-center gap-2 rounded-xl border px-5 text-[13px] font-medium transition-colors duration-150 disabled:opacity-40",
                voice.isListening
                  ? "border-[var(--status-danger)]/60 bg-[var(--status-danger-bg)] text-[#fca5a5]"
                  : "border-[var(--accent-signal)]/60 bg-[var(--accent-muted)] text-[var(--text-primary)] hover:border-[var(--accent-signal)]",
              )}
            >
              {voice.isListening ? (
                <>
                  <MicOff className="size-4" strokeWidth={1.5} />
                  <span>Stop Mic</span>
                </>
              ) : (
                <>
                  <Mic className="size-4" strokeWidth={1.5} />
                  <span>{voice.sttSupported ? "Speak to Friday" : "Mic Unavailable"}</span>
                </>
              )}
            </button>

            <button
              type="button"
              onClick={() => {
                if (voice.isSpeaking) {
                  voice.stopSpeaking();
                } else {
                  voice.setAutoSpeak(!voice.autoSpeak);
                }
              }}
              className="inline-flex h-11 items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-2)] px-4 text-[13px] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              {voice.isSpeaking ? (
                <>
                  <Square className="size-3.5" strokeWidth={1.5} />
                  <span>Stop Speaking</span>
                </>
              ) : voice.autoSpeak ? (
                <>
                  <Volume2 className="size-4" strokeWidth={1.5} />
                  <span>Voice Out On</span>
                </>
              ) : (
                <>
                  <VolumeX className="size-4" strokeWidth={1.5} />
                  <span>Muted</span>
                </>
              )}
            </button>
          </div>

          {/* Always-ready keyboard fallback inside Voice Mode */}
          <form
            onSubmit={handleFallbackSubmit}
            className="flex items-center gap-2"
          >
            <input
              type="text"
              value={fallbackDraft}
              onChange={(e) => setFallbackDraft(e.target.value)}
              placeholder="Or type here — Friday will respond and speak aloud..."
              aria-label="Voice mode fallback message input"
              disabled={isStreaming}
              className="h-10 min-w-0 flex-1 rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)] px-3.5 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none disabled:opacity-50"
            />
            <button
              type="submit"
              disabled={isStreaming || fallbackDraft.trim().length === 0}
              aria-label="Send voice fallback message"
              className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-xl border border-[var(--border-default)] bg-[var(--surface-2)] px-3.5 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--accent-signal)] disabled:opacity-40"
            >
              <Send className="size-4" strokeWidth={1.5} />
              <span>Send</span>
            </button>
          </form>
        </div>
      </footer>
    </motion.div>
  );
}

export default VoiceSessionOverlay;
