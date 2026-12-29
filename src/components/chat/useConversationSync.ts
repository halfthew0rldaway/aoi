import * as React from "react";
import {
  nexusApi,
  type ConversationSnapshot,
  type ConversationStreamEntry,
  type ConversationTaskPlan,
} from "@/lib/api";

export interface CoordinatorDialogueEvent {
  response_id: string;
  category: string;
  priority: "interactive" | "background";
  display_text: string;
  spoken_text: string;
  speakable: boolean;
  playback_owner_client_id?: string;
  playback_owner_surface?: string;
  preempt_progress?: boolean;
}

export interface SyncedConversationTurn {
  turn_id: string;
  role: "user" | "assistant";
  content: string;
  source?: string;
  conversation_id: string;
  timestamp_ms: number;
}

export interface SyncEventGuardState {
  lastSeq: number;
  lastRevision: number;
  lastServerBootId?: string;
  seenResponseIds: Set<string>;
  interruptedResponseIds?: Set<string>;
  seenTurnIds?: Set<string>;
}

/**
 * Pure monotonic sequence & stale-event guard (shared by hook and unit tests).
 */
export function acceptCoordinatorEvent(
  guard: SyncEventGuardState,
  seq: number,
  revision?: number,
): boolean {
  if (seq > 0 && seq <= guard.lastSeq) return false;
  if (typeof revision === "number" && revision > 0 && revision < guard.lastRevision) {
    return false;
  }
  if (seq > guard.lastSeq) guard.lastSeq = seq;
  if (typeof revision === "number" && revision > guard.lastRevision) {
    guard.lastRevision = revision;
  }
  return true;
}

/**
 * Decide whether the Web client should play a dialogue response aloud
 * (strict single-owner rule: never double-speak when Desktop Notch owns playback!).
 */
export function shouldWebClientSpeakDialogue(
  dialogue: CoordinatorDialogueEvent,
  webClientId: string,
  guard: SyncEventGuardState,
): boolean {
  if (!dialogue.speakable || !dialogue.spoken_text.trim()) return false;
  if (!dialogue.response_id) return false;
  if (guard.seenResponseIds.has(dialogue.response_id)) return false;
  const owner = (dialogue.playback_owner_client_id || "").trim();
  if (owner && owner !== webClientId) return false;
  guard.seenResponseIds.add(dialogue.response_id);
  if (guard.seenResponseIds.size > 80) {
    const first = guard.seenResponseIds.values().next().value;
    if (first) guard.seenResponseIds.delete(first);
  }
  return true;
}

export interface UseConversationSyncOptions {
  enabled: boolean;
  conversationId?: string;
  onSpokenDialogue?: (dialogue: CoordinatorDialogueEvent) => void;
  onTurnRecorded?: (turn: SyncedConversationTurn) => void;
  onInterrupted?: (info: { responseId: string | null; reason: string; seq: number }) => void;
}

export interface ConversationSyncHandle {
  webClientId: string;
  connected: boolean;
  snapshot: ConversationSnapshot | null;
  activeTask: ConversationTaskPlan | null;
  activeTasks: ConversationTaskPlan[];
  recentTasks: ConversationTaskPlan[];
  streams: Record<string, ConversationStreamEntry>;
  activeTargetApp: string | null;
  playbackOwnerSurface: string;
  playbackOwnedByWeb: boolean;
  shouldRouteUtterance: (text: string) => boolean;
  submitUtterance: (text: string) => Promise<{ ok: boolean; replyText?: string }>;
  claimWebPlayback: () => Promise<void>;
  approveStep: (stepId: string, approved: boolean) => Promise<void>;
  cancelTask: (modificationsOnly?: boolean, taskId?: string) => Promise<void>;
  notifyInterrupt: (bargeInMs?: number) => void;
}

const WEB_COORD_START_RE =
  /(?:\b(?:(?:pc|computer|laptop|system|machine|windows)\b.*\b(?:slow(?:ly|ing|down|ness)?|sluggish|lag|laggy|lagging|freezing|heavy|high\s+(?:cpu|ram|memory|disk))|why\s+is\s+my\s+(?:pc|computer|system)\s+(?:running\s+)?slow(?:ly)?|(?:check|inspect|diagnose)\s+(?:my\s+)?(?:cpu|ram|memory|disk|startup|background\s+process|network(?:\s+status)?|internet|dns)|(?:dns|network|internet|wifi|wi-fi|router|gateway|packet\s+loss)\b.*\b(?:unstable|problem|issue|slow|dropping|check|diagnose|investigate|fix|responsible|status)|(?:continue|pick\s+up|resume)\s+(?:where\s+we\s+left\s+off|what\s+we\s+were\s+(?:doing|working\s+on)|the\s+(?:previous|last)\s+(?:task|investigation|check))|(?:take|make|save|jot|add|create)\s+(?:a\s+)?(?:quick\s+)?note\b|(?:find|search|show|open)\s+(?:the|my)\s+notes?\b|remind\s+me\b|remember\s+(?:that|this)\b|what\s+did\s+(?:i|we)\s+(?:note|save|say|write)|do\s+it\s+again|repeat\s+(?:that|the\s+last\s+(?:action|command)))\b|^\s*(?:(?:now|please|can\s+you|could\s+you|actually|wait|okay|alright)[,.\s]+)*(?:open|launch|play|put\s+on|skip|pause|resume|close|minimi[sz]e|maximi[sz]e|snap|move|make\s+it\s+(?:smaller|bigger|larger)|put\s+it\s+back|write(?:\s+down)?|type|save(?:\s+it)?|search|google|look\s+up|go\s+back|previous\s+page)\b)/i;

const WEB_COORD_FOLLOWUP_RE =
  /\b(?:also|too\b|as\s+well\b|include|prioriti[sz]e|first\b|packet\s+loss|router|gateway|chrome|firefox|edge|startup|so\s+far|most\s+likely\s+cause|what\s+(?:have\s+you|did\s+you)\s+found|don'?t\s+(?:change|modify|fix|touch)|just\s+(?:show|tell)\s+me|cancel|stop|abort|never\s*mind|yes|no|approve|deny|skip|proceed|go\s+ahead|instead|second\s+(?:option|result|one)|first\s+(?:option|result|one)|third\s+(?:option|result|one)|other\s+one|previous\s+(?:result|page)|go\s+back|try\s+another|next\s+(?:result|tab|one)|open\s+(?:that|this|it)|save\s+it|write\s+down|something\s+(?:more\s+)?(?:upbeat|chill|calm|faster|slower|else|different)|close\s+(?:it|that|this)|make\s+it\s+(?:smaller|bigger)|put\s+it\s+back|do\s+it\s+again|repeat\s+(?:that|it))\b/i;

const TERMINAL_STATUSES = new Set([
  "verified",
  "failed",
  "cancelled",
  "superseded",
  "partially_completed",
]);

export function shouldWebCoordinatorRoute(text: string, hasLiveTask = false): boolean {
  const clean = (text || "").trim();
  if (!clean) return false;
  if (hasLiveTask && (WEB_COORD_FOLLOWUP_RE.test(clean) || (clean.endsWith("?") && clean.length < 140))) {
    return true;
  }
  return WEB_COORD_START_RE.test(clean);
}

export function useConversationSync(
  options: UseConversationSyncOptions,
): ConversationSyncHandle {
  const { enabled, conversationId, onSpokenDialogue, onTurnRecorded, onInterrupted } = options;
  const webClientId = React.useMemo(
    () => `aoi-web-${Math.random().toString(36).slice(2, 8)}`,
    [],
  );
  const [connected, setConnected] = React.useState(false);
  const [snapshot, setSnapshot] = React.useState<ConversationSnapshot | null>(null);

  const guardRef = React.useRef<SyncEventGuardState>({
    lastSeq: 0,
    lastRevision: 0,
    lastServerBootId: "",
    seenResponseIds: new Set<string>(),
    interruptedResponseIds: new Set<string>(),
    seenTurnIds: new Set<string>(),
  });
  const onSpokenRef = React.useRef(onSpokenDialogue);
  onSpokenRef.current = onSpokenDialogue;
  const onTurnRef = React.useRef(onTurnRecorded);
  onTurnRef.current = onTurnRecorded;
  const onInterruptedRef = React.useRef(onInterrupted);
  onInterruptedRef.current = onInterrupted;

  React.useEffect(() => {
    // Reset monotonic guards when switching conversations so lower seq/revision values are never dropped
    guardRef.current = {
      lastSeq: 0,
      lastRevision: 0,
      lastServerBootId: "",
      seenResponseIds: new Set<string>(),
      interruptedResponseIds: new Set<string>(),
      seenTurnIds: new Set<string>(),
    };
    if (!enabled || typeof window === "undefined") return;
    let disposed = false;
    let source: EventSource | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let retryDelayMs = 1500;
    let snapshotReqSeq = 0;
    let hasConnectedOnce = false;

    const applySnapshot = (data: ConversationSnapshot & { server_boot_id?: string }) => {
      const bootId = typeof data.server_boot_id === "string" ? data.server_boot_id : "";
      const rev = typeof data.revision === "number" ? data.revision : 0;
      const latestSeq = typeof data.latest_seq === "number" ? data.latest_seq : 0;
      const restarted =
        (Boolean(bootId) && Boolean(guardRef.current.lastServerBootId) && bootId !== guardRef.current.lastServerBootId) ||
        (rev > 0 && rev < guardRef.current.lastRevision) ||
        (latestSeq > 0 && latestSeq < guardRef.current.lastSeq);
      if (bootId) guardRef.current.lastServerBootId = bootId;
      if (restarted) {
        guardRef.current.lastSeq = 0;
        guardRef.current.lastRevision = 0;
      }
      if (rev >= guardRef.current.lastRevision) {
        guardRef.current.lastRevision = rev;
        if (latestSeq > guardRef.current.lastSeq) {
          guardRef.current.lastSeq = latestSeq;
        }
        setSnapshot(data);
      }
    };

    const refreshSnapshot = async (cid?: string) => {
      const reqId = ++snapshotReqSeq;
      try {
        const res = cid
          ? await nexusApi.fetchConversationState(cid)
          : await nexusApi.fetchActiveConversation();
        if (!disposed && reqId === snapshotReqSeq && res?.ok) {
          applySnapshot(res as ConversationSnapshot & { server_boot_id?: string });
        }
      } catch {
        // Offline / unauthenticated — keep last known state cleanly
      }
    };

    const scheduleReconnect = () => {
      if (disposed) return;
      if (retryTimer) clearTimeout(retryTimer);
      retryTimer = setTimeout(() => {
        retryDelayMs = Math.min(12000, retryDelayMs * 2);
        connect();
      }, retryDelayMs);
    };

    const connect = () => {
      if (disposed || typeof EventSource === "undefined") return;
      const url = nexusApi.conversationEventsUrl({
        conversationId,
        sinceSeq: guardRef.current.lastSeq,
        clientId: webClientId,
        surface: "aoi_web",
      });
      try {
        source = new EventSource(url);
      } catch {
        setConnected(false);
        scheduleReconnect();
        return;
      }

      source.onopen = () => {
        if (disposed) return;
        retryDelayMs = 1500;
        setConnected(true);
        // Reconcile full authoritative state after reconnect so missed events never leave stale UI
        if (hasConnectedOnce) {
          void refreshSnapshot(conversationId);
        }
        hasConnectedOnce = true;
      };

      source.addEventListener("conversation.snapshot", (ev: MessageEvent) => {
        if (disposed) return;
        try {
          const data = JSON.parse(String(ev.data)) as ConversationSnapshot & { server_boot_id?: string };
          if (data) applySnapshot(data);
        } catch {}
      });

      const handleTaskEvent = (ev: MessageEvent) => {
        if (disposed) return;
        try {
          const parsed = JSON.parse(String(ev.data)) as {
            seq?: number;
            revision?: number;
            conversation_id?: string;
            payload?: { stream?: ConversationStreamEntry; task?: ConversationTaskPlan };
          };
          if (!acceptCoordinatorEvent(guardRef.current, parsed.seq ?? 0, parsed.revision)) return;
          if (parsed.payload?.stream) {
            const stEntry = parsed.payload.stream;
            setSnapshot((prev) =>
              prev
                ? {
                    ...prev,
                    streams: { ...(prev.streams || {}), [stEntry.stream_id]: stEntry },
                  }
                : prev,
            );
          }
          if (parsed.payload?.task) {
            const nextTask = parsed.payload.task;
            setSnapshot((prev) => {
              if (!prev) return prev;
              const mergedRecent = [
                ...(prev.recent_tasks || []).filter((t) => t.task_id !== nextTask.task_id),
                nextTask,
              ].slice(-8);
              const mergedActive = mergedRecent.filter((t) => !TERMINAL_STATUSES.has(t.status));
              // Never let a late terminal event from an older task clobber a currently live active task.
              const prevActiveLive = Boolean(prev.active_task && !TERMINAL_STATUSES.has(prev.active_task.status));
              const nextIsTerminal = TERMINAL_STATUSES.has(nextTask.status);
              const shouldReplaceActive =
                !prevActiveLive ||
                nextTask.task_id === prev.active_task_id ||
                !nextIsTerminal;
              return {
                ...prev,
                revision: parsed.revision ?? prev.revision,
                active_task_id: shouldReplaceActive ? nextTask.task_id : prev.active_task_id,
                active_task: shouldReplaceActive ? nextTask : prev.active_task,
                active_tasks: mergedActive,
                recent_tasks: mergedRecent,
              };
            });
          } else {
            void refreshSnapshot(parsed.conversation_id || conversationId);
          }
        } catch {}
      };

      for (const name of [
        "plan.created",
        "plan.updated",
        "task.started",
        "task.progress",
        "task.completed",
        "task.failed",
        "task.cancelled",
        "observation.received",
        "understanding.intent_resolved",
        "understanding.target_resolved",
        "planning.task_created",
        "execution.started",
        "execution.completed",
        "execution.failed",
        "execution.cancelled",
        "observer.verification_completed",
        "observer.verification_failed",
      ]) {
        source.addEventListener(name, (ev: MessageEvent) => {
          if (disposed) return;
          handleTaskEvent(ev);
        });
      }

      source.addEventListener("conversation.turn_recorded", (ev: MessageEvent) => {
        if (disposed) return;
        try {
          const parsed = JSON.parse(String(ev.data)) as {
            seq?: number;
            revision?: number;
            conversation_id?: string;
            source?: string;
            payload?: {
              turn_id?: string;
              role?: "user" | "assistant";
              content?: string;
              text?: string;
              source?: string;
              timestamp_ms?: number;
            };
          };
          if (!acceptCoordinatorEvent(guardRef.current, parsed.seq ?? 0, parsed.revision)) return;
          const p = parsed.payload;
          const turnId = String(p?.turn_id || "").trim();
          const content = String(p?.content || p?.text || "").trim();
          if (!turnId || !content) return;
          const seenTurns = guardRef.current.seenTurnIds ?? (guardRef.current.seenTurnIds = new Set<string>());
          if (seenTurns.has(turnId)) return;
          seenTurns.add(turnId);
          if (seenTurns.size > 160) {
            const oldest = seenTurns.values().next().value;
            if (oldest) seenTurns.delete(oldest);
          }
          onTurnRef.current?.({
            turn_id: turnId,
            role: p?.role === "assistant" ? "assistant" : "user",
            content,
            source: p?.source || parsed.source || "coordinator",
            conversation_id: parsed.conversation_id || conversationId || "default",
            timestamp_ms: Number(p?.timestamp_ms || Date.now()),
          });
        } catch {}
      });

      source.addEventListener("dialogue.response_ready", (ev: MessageEvent) => {
        if (disposed) return;
        try {
          const parsed = JSON.parse(String(ev.data)) as {
            seq?: number;
            revision?: number;
            payload?: CoordinatorDialogueEvent & {
              kind?: string;
              playback_owner_client_id?: string;
              playback_owner_surface?: string;
            };
          };
          if (!acceptCoordinatorEvent(guardRef.current, parsed.seq ?? 0, parsed.revision)) return;
          const payload = parsed.payload;
          if (!payload) return;
          if (payload.kind === "playback_owner_changed") {
            setSnapshot((prev) =>
              prev
                ? {
                    ...prev,
                    playback_owner_client_id: payload.playback_owner_client_id || prev.playback_owner_client_id,
                    playback_owner_surface: payload.playback_owner_surface || prev.playback_owner_surface,
                  }
                : prev,
            );
            return;
          }
          if (shouldWebClientSpeakDialogue(payload, webClientId, guardRef.current)) {
            onSpokenRef.current?.(payload);
          }
        } catch {}
      });

      const handlePlaybackInterrupted = (ev: MessageEvent) => {
        if (disposed) return;
        try {
          const parsed = JSON.parse(String(ev.data)) as {
            seq?: number;
            revision?: number;
            payload?: { response_id?: string | null; reason?: string; stream?: ConversationStreamEntry };
          };
          const seq = parsed.seq ?? 0;
          if (!acceptCoordinatorEvent(guardRef.current, seq, parsed.revision)) return;
          const rid = parsed.payload?.response_id ?? null;
          // Track interrupted response_id separately from seenResponseIds so genuine playback_started
          // for Web-spoken dialogues isn't dropped, while interrupted ones can NEVER resurrect Speaking!
          if (rid) {
            guardRef.current.seenResponseIds.add(rid);
            const intSet =
              guardRef.current.interruptedResponseIds ??
              (guardRef.current.interruptedResponseIds = new Set<string>());
            intSet.add(rid);
            if (intSet.size > 80) {
              const oldest = intSet.values().next().value;
              if (oldest) intSet.delete(oldest);
            }
          }
          setSnapshot((prev) =>
            prev
              ? {
                  ...prev,
                  speaking_active: false,
                  speaking_response_id: null,
                  ...(parsed.payload?.stream
                    ? { streams: { ...(prev.streams || {}), [parsed.payload.stream.stream_id]: parsed.payload.stream } }
                    : {}),
                }
              : prev,
          );
          onInterruptedRef.current?.({
            responseId: rid,
            reason: parsed.payload?.reason || "barge_in",
            seq,
          });
        } catch {}
      };

      source.addEventListener("voice.playback_interrupted", handlePlaybackInterrupted);
      source.addEventListener("dialogue.response_interrupted", handlePlaybackInterrupted);

      source.addEventListener("voice.playback_started", (ev: MessageEvent) => {
        if (disposed) return;
        try {
          const parsed = JSON.parse(String(ev.data)) as {
            seq?: number;
            revision?: number;
            payload?: { response_id?: string | null };
          };
          if (!acceptCoordinatorEvent(guardRef.current, parsed.seq ?? 0, parsed.revision)) return;
          const rid = parsed.payload?.response_id ?? null;
          if (rid && guardRef.current.interruptedResponseIds?.has(rid)) return;
          setSnapshot((prev) =>
            prev ? { ...prev, speaking_active: true, speaking_response_id: rid } : prev,
          );
        } catch {}
      });

      source.addEventListener("voice.playback_completed", (ev: MessageEvent) => {
        if (disposed) return;
        try {
          const parsed = JSON.parse(String(ev.data)) as {
            seq?: number;
            revision?: number;
            payload?: { response_id?: string | null };
          };
          if (!acceptCoordinatorEvent(guardRef.current, parsed.seq ?? 0, parsed.revision)) return;
          const rid = parsed.payload?.response_id ?? null;
          setSnapshot((prev) =>
            prev && (!rid || !prev.speaking_response_id || prev.speaking_response_id === rid)
              ? { ...prev, speaking_active: false, speaking_response_id: null }
              : prev,
          );
        } catch {}
      });

      source.onerror = () => {
        if (disposed) return;
        setConnected(false);
        source?.close();
        source = null;
        scheduleReconnect();
      };
    };

    void refreshSnapshot(conversationId);
    connect();

    return () => {
      disposed = true;
      if (retryTimer) clearTimeout(retryTimer);
      source?.close();
    };
  }, [enabled, conversationId, webClientId]);

  const activeConvId = snapshot?.conversation_id || conversationId || "default";
  const activeTask = snapshot?.active_task ?? null;
  const playbackOwnerSurface = snapshot?.playback_owner_surface || "aoi_web";
  const playbackOwnedByWeb =
    !snapshot?.playback_owner_client_id || snapshot.playback_owner_client_id === webClientId;

  const claimWebPlayback = React.useCallback(async () => {
    try {
      const res = await nexusApi.switchConversationPlaybackOwner(
        activeConvId,
        webClientId,
        "aoi_web",
      );
      if (res?.ok) {
        setSnapshot((prev) =>
          prev
            ? {
                ...prev,
                playback_owner_client_id: res.playback_owner_client_id,
                playback_owner_surface: res.playback_owner_surface,
              }
            : prev,
        );
      }
    } catch {}
  }, [activeConvId, webClientId]);

  const approveStep = React.useCallback(
    async (stepId: string, approved: boolean) => {
      if (!activeTask) return;
      try {
        const res = await nexusApi.approveConversationStep(
          activeConvId,
          activeTask.task_id,
          stepId,
          approved,
        );
        if (res?.task) {
          setSnapshot((prev) => (prev ? { ...prev, active_task: res.task ?? prev.active_task } : prev));
        }
      } catch {}
    },
    [activeConvId, activeTask],
  );

  const cancelTask = React.useCallback(
    async (modificationsOnly = false, taskIdOverride?: string) => {
      const targetId = taskIdOverride || activeTask?.task_id;
      if (!targetId) return;
      try {
        const res = await nexusApi.cancelConversationTask(
          activeConvId,
          targetId,
          modificationsOnly,
        );
        if (res?.task) {
          setSnapshot((prev) =>
            prev
              ? {
                  ...prev,
                  active_task: prev.active_task?.task_id === targetId ? (res.task ?? prev.active_task) : prev.active_task,
                  active_tasks: (prev.active_tasks || []).filter((t) => t.task_id !== targetId),
                }
              : prev,
          );
        }
      } catch {}
    },
    [activeConvId, activeTask],
  );

  const notifyInterrupt = React.useCallback(
    (bargeInMs?: number) => {
      void nexusApi
        .interruptConversation(activeConvId, {
          client_id: webClientId,
          surface: "aoi_web",
          barge_in_ms: bargeInMs,
          cancel_task: false,
        })
        .catch(() => {});
    },
    [activeConvId, webClientId],
  );

  const shouldRouteUtterance = React.useCallback(
    (text: string): boolean => {
      const isLive = Boolean(activeTask && !TERMINAL_STATUSES.has(activeTask.status));
      return shouldWebCoordinatorRoute(text, isLive);
    },
    [activeTask],
  );

  const submitUtterance = React.useCallback(
    async (text: string): Promise<{ ok: boolean; replyText?: string }> => {
      try {
        const res = (await nexusApi.submitConversationUtterance({
          conversation_id: activeConvId,
          raw_transcript: text,
          client_id: webClientId,
          surface: "aoi_web",
        })) as {
          ok?: boolean;
          revision?: number;
          task?: ConversationTaskPlan | null;
          dialogue?: CoordinatorDialogueEvent | null;
        };
        if (res?.ok) {
          if (res.task) {
            setSnapshot((prev) =>
              prev
                ? {
                    ...prev,
                    revision: res.revision ?? prev.revision,
                    active_task_id: res.task?.task_id ?? prev.active_task_id,
                    active_task: res.task ?? prev.active_task,
                    playback_owner_client_id: webClientId,
                    playback_owner_surface: "aoi_web",
                  }
                : {
                    conversation_id: activeConvId,
                    revision: res.revision ?? 1,
                    active_topic: res.task?.goal ?? "",
                    current_intent: "",
                    active_task_id: res.task?.task_id ?? null,
                    active_task: res.task ?? null,
                    playback_owner_client_id: webClientId,
                    playback_owner_surface: "aoi_web",
                    speaking_response_id: null,
                    speaking_active: false,
                    latest_seq: guardRef.current.lastSeq,
                  },
            );
          }
          if (res.dialogue && shouldWebClientSpeakDialogue(res.dialogue, webClientId, guardRef.current)) {
            onSpokenRef.current?.(res.dialogue);
          }
          return { ok: true, replyText: res.dialogue?.display_text };
        }
      } catch {
        // Fallback to standard chat path
      }
      return { ok: false };
    },
    [activeConvId, webClientId],
  );

  const activeTasks = snapshot?.active_tasks ?? (activeTask && !TERMINAL_STATUSES.has(activeTask.status) ? [activeTask] : []);
  const recentTasks = snapshot?.recent_tasks ?? (activeTask ? [activeTask] : []);
  const streams = snapshot?.streams ?? {};
  const activeTargetApp =
    activeTask?.target_app ||
    snapshot?.app_context?.last_launched_app ||
    snapshot?.app_context?.task_bound_app ||
    null;

  return {
    webClientId,
    connected,
    snapshot,
    activeTask,
    activeTasks,
    recentTasks,
    streams,
    activeTargetApp,
    playbackOwnerSurface,
    playbackOwnedByWeb,
    shouldRouteUtterance,
    submitUtterance,
    claimWebPlayback,
    approveStep,
    cancelTask,
    notifyInterrupt,
  };
}
