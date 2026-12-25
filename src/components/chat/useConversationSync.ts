import * as React from "react";
import {
  nexusApi,
  type ConversationSnapshot,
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

export interface SyncEventGuardState {
  lastSeq: number;
  lastRevision: number;
  seenResponseIds: Set<string>;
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
}

export interface ConversationSyncHandle {
  webClientId: string;
  connected: boolean;
  snapshot: ConversationSnapshot | null;
  activeTask: ConversationTaskPlan | null;
  playbackOwnerSurface: string;
  playbackOwnedByWeb: boolean;
  claimWebPlayback: () => Promise<void>;
  approveStep: (stepId: string, approved: boolean) => Promise<void>;
  cancelTask: (modificationsOnly?: boolean) => Promise<void>;
  notifyInterrupt: (bargeInMs?: number) => void;
}

export function useConversationSync(
  options: UseConversationSyncOptions,
): ConversationSyncHandle {
  const { enabled, conversationId, onSpokenDialogue } = options;
  const webClientId = React.useMemo(
    () => `aoi-web-${Math.random().toString(36).slice(2, 8)}`,
    [],
  );
  const [connected, setConnected] = React.useState(false);
  const [snapshot, setSnapshot] = React.useState<ConversationSnapshot | null>(null);

  const guardRef = React.useRef<SyncEventGuardState>({
    lastSeq: 0,
    lastRevision: 0,
    seenResponseIds: new Set<string>(),
  });
  const onSpokenRef = React.useRef(onSpokenDialogue);
  onSpokenRef.current = onSpokenDialogue;

  React.useEffect(() => {
    if (!enabled || typeof window === "undefined") return;
    let disposed = false;
    let source: EventSource | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let retryDelayMs = 1500;

    const refreshSnapshot = async (cid?: string) => {
      try {
        const res = cid
          ? await nexusApi.fetchConversationState(cid)
          : await nexusApi.fetchActiveConversation();
        if (!disposed && res?.ok) {
          setSnapshot(res);
          if (typeof res.latest_seq === "number" && res.latest_seq > guardRef.current.lastSeq) {
            guardRef.current.lastSeq = res.latest_seq;
          }
          if (typeof res.revision === "number" && res.revision > guardRef.current.lastRevision) {
            guardRef.current.lastRevision = res.revision;
          }
        }
      } catch {
        // Offline / unauthenticated — keep last known state cleanly
      }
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
        return;
      }

      source.onopen = () => {
        if (disposed) return;
        retryDelayMs = 1500;
        setConnected(true);
      };

      source.addEventListener("conversation.snapshot", (ev: MessageEvent) => {
        if (disposed) return;
        try {
          const data = JSON.parse(String(ev.data)) as ConversationSnapshot;
          if (data && typeof data.revision === "number" && data.revision >= guardRef.current.lastRevision) {
            guardRef.current.lastRevision = data.revision;
            if (typeof data.latest_seq === "number") {
              guardRef.current.lastSeq = Math.max(guardRef.current.lastSeq, data.latest_seq);
            }
            setSnapshot(data);
          }
        } catch {}
      });

      const handleTaskEvent = (ev: MessageEvent) => {
        if (disposed) return;
        try {
          const parsed = JSON.parse(String(ev.data)) as {
            seq?: number;
            revision?: number;
            conversation_id?: string;
            payload?: { task?: ConversationTaskPlan };
          };
          if (!acceptCoordinatorEvent(guardRef.current, parsed.seq ?? 0, parsed.revision)) return;
          if (parsed.payload?.task) {
            const nextTask = parsed.payload.task;
            setSnapshot((prev) =>
              prev
                ? {
                    ...prev,
                    revision: parsed.revision ?? prev.revision,
                    active_task_id: nextTask.task_id,
                    active_task: nextTask,
                  }
                : prev,
            );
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
      ]) {
        source.addEventListener(name, handleTaskEvent);
      }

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

      source.onerror = () => {
        if (disposed) return;
        setConnected(false);
        source?.close();
        source = null;
        retryTimer = setTimeout(() => {
          retryDelayMs = Math.min(12000, retryDelayMs * 2);
          connect();
        }, retryDelayMs);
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
    async (modificationsOnly = false) => {
      if (!activeTask) return;
      try {
        const res = await nexusApi.cancelConversationTask(
          activeConvId,
          activeTask.task_id,
          modificationsOnly,
        );
        if (res?.task) {
          setSnapshot((prev) => (prev ? { ...prev, active_task: res.task ?? prev.active_task } : prev));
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

  return {
    webClientId,
    connected,
    snapshot,
    activeTask,
    playbackOwnerSurface,
    playbackOwnedByWeb,
    claimWebPlayback,
    approveStep,
    cancelTask,
    notifyInterrupt,
  };
}
