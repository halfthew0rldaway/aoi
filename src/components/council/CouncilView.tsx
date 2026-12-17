import * as React from "react";
import { ArrowRight, Check, Pin, Play, Users } from "lucide-react";

import { fridayCharacterController } from "@/character/controller";

import {
  loadPinboardCards,
  savePinboardCards,
  type PinboardCard,
} from "@/components/chat/PinboardView";
import { CouncilArena } from "@/components/council/CouncilArena";
import { VerdictPushDrawer } from "@/components/council/VerdictPushDrawer";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { CouncilModelInfo, CouncilStagePayload } from "@/types/nexus";

export interface CouncilViewProps {
  onTasksPushed: () => void;
  onAuthRequired: () => void;
}

export function CouncilView({
  onTasksPushed,
  onAuthRequired,
}: CouncilViewProps) {
  const [topic, setTopic] = React.useState("");
  const [includeCampus, setIncludeCampus] = React.useState(false);
  const [includeGraph, setIncludeGraph] = React.useState(false);
  const [includeHealth, setIncludeHealth] = React.useState(false);

  const [isStreaming, setIsStreaming] = React.useState(false);
  const [models, setModels] = React.useState<CouncilModelInfo[]>([]);
  const [architect, setArchitect] = React.useState<CouncilStagePayload | null>(
    null,
  );
  const [redTeam, setRedTeam] = React.useState<CouncilStagePayload | null>(
    null,
  );
  const [verdict, setVerdict] = React.useState<CouncilStagePayload | null>(
    null,
  );
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);
  const [drawerOpen, setDrawerOpen] = React.useState(false);
  const [pinnedVerdict, setPinnedVerdict] = React.useState(false);

  const mountedRef = React.useRef(true);
  const onAuthRequiredRef = React.useRef(onAuthRequired);

  React.useEffect(() => {
    onAuthRequiredRef.current = onAuthRequired;
  }, [onAuthRequired]);

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const conveneCouncil = React.useCallback(async () => {
    const trimmed = topic.trim();
    if (!trimmed || isStreaming) {
      return;
    }

    setIsStreaming(true);
    setErrorMessage(null);
    setModels([]);
    setArchitect(null);
    setRedTeam(null);
    setVerdict(null);
    setDrawerOpen(false);
    setPinnedVerdict(false);

    try {
      await nexusApi.streamCouncil(
        {
          topic: trimmed,
          include_campus: includeCampus,
          include_graph: includeGraph,
          include_health: includeHealth,
        },
        (event) => {
          if (!mountedRef.current) {
            return;
          }
          if (event.type === "models") {
            setModels(event.data.models);
          } else if (event.type === "architect") {
            setArchitect(event.data);
          } else if (event.type === "red_team") {
            setRedTeam(event.data);
          } else if (event.type === "verdict") {
            setVerdict(event.data);
          }
        },
      );
    } catch (error) {
      if (!mountedRef.current) {
        return;
      }
      if (error instanceof ApiAuthError) {
        onAuthRequiredRef.current();
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : "Council stream failed",
        );
      }
    } finally {
      if (mountedRef.current) {
        setIsStreaming(false);
      }
    }
  }, [topic, isStreaming, includeCampus, includeGraph, includeHealth]);

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void conveneCouncil();
  };

  const handleCloseDrawer = React.useCallback(() => {
    setDrawerOpen(false);
    setPinnedVerdict(false);
  }, []);

  const handlePinVerdictToBoard = React.useCallback(() => {
    if (!verdict) return;
    const existing = loadPinboardCards();
    const nextCard: PinboardCard = {
      id: `pin-council-${Date.now()}`,
      title: topic.trim().slice(0, 90) || "Council Verdict",
      subtitle: verdict.response.slice(0, 240),
      note: `Council verdict (${verdict.model})`,
      lane: "Prioritas",
      tag: "Council",
      priority: true,
      done: false,
      createdAt: Date.now(),
    };
    savePinboardCards([nextCard, ...existing]);
    setPinnedVerdict(true);
    window.setTimeout(() => setPinnedVerdict(false), 2600);
  }, [topic, verdict]);

  const contextChips = [
    {
      id: "campus",
      label: "Include Campus",
      active: includeCampus,
      toggle: () => setIncludeCampus((prev) => !prev),
    },
    {
      id: "graph",
      label: "Include Causal Graph",
      active: includeGraph,
      toggle: () => setIncludeGraph((prev) => !prev),
    },
    {
      id: "health",
      label: "Include Health Profile",
      active: includeHealth,
      toggle: () => setIncludeHealth((prev) => !prev),
    },
  ];

  return (
    <div className="mx-auto flex w-full max-w-[1760px] flex-col gap-5 p-4 sm:p-6 lg:px-8">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
        <div className="min-w-0 space-y-1">
          <span className="font-hand text-[20px] leading-none text-[var(--accent-soft)]">
            adversarial symposium
          </span>
          <h1 className="font-editorial flex items-center gap-2.5 text-[30px] leading-[1.08] text-[var(--text-primary)] sm:text-[36px]">
            <Users
              className="size-5 shrink-0 text-[var(--accent-soft)]"
              strokeWidth={1.5}
            />
            <span>Council War Room</span>
          </h1>
          <p className="text-[13px] text-[var(--text-secondary)]">
            Multi-brain deliberation across Architect, Red-Team Skeptic, and
            Friday Prime.
          </p>
        </div>

        {verdict && (
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handlePinVerdictToBoard}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[#121319] px-3 text-[12.5px] font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--accent-signal)]/60"
            >
              {pinnedVerdict ? (
                <Check className="size-3.5 text-emerald-400" strokeWidth={1.8} />
              ) : (
                <Pin className="size-3.5 text-[var(--accent-soft)]" strokeWidth={1.6} />
              )}
              <span>{pinnedVerdict ? "Pinned to Board" : "Pin Verdict → Board"}</span>
            </button>
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              className="inline-flex h-9 items-center gap-2 rounded-lg border border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] px-3.5 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--accent-signal)]"
            >
              <span>Push Verdict → PocketDock</span>
              <ArrowRight
                className="size-4 text-[var(--accent-soft)]"
                strokeWidth={1.5}
              />
            </button>
          </div>
        )}
      </div>

      <form
        onSubmit={handleSubmit}
        className="surface-card flex flex-col gap-3.5 p-4"
      >
        <div className="space-y-1.5">
          <label
            htmlFor="council-topic-input"
            className="block text-xs font-medium text-[var(--text-secondary)]"
          >
            Council topic
          </label>
          <textarea
            id="council-topic-input"
            rows={2}
            value={topic}
            onChange={(event) => setTopic(event.target.value)}
            placeholder="Pose a technical trade-off, deployment decision, or schedule dilemma..."
            disabled={isStreaming}
            className="w-full resize-none rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-3.5 py-2.5 text-[13px] leading-relaxed text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-signal)] focus:outline-none disabled:opacity-50"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div
            role="group"
            aria-label="Context attachments"
            className="flex flex-wrap items-center gap-2"
          >
            {contextChips.map((chip) => (
              <button
                key={chip.id}
                type="button"
                aria-pressed={chip.active}
                disabled={isStreaming}
                onClick={chip.toggle}
                className={cn(
                  "min-h-[34px] rounded-lg border px-3 py-1 text-xs font-medium transition-colors duration-150 disabled:opacity-50",
                  chip.active
                    ? "border-[var(--accent-signal)]/60 bg-[var(--accent-muted)] text-[var(--text-primary)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] hover:border-[var(--border-default)] hover:text-[var(--text-primary)]",
                )}
              >
                {chip.label}
              </button>
            ))}
          </div>

          <button
            type="submit"
            disabled={isStreaming || topic.trim().length === 0}
            className="inline-flex h-9 items-center gap-2 rounded-lg border border-transparent bg-[var(--text-primary)] px-4 text-[13px] font-medium text-[var(--bg-base)] transition-all duration-150 hover:bg-white active:scale-[0.98] disabled:cursor-not-allowed disabled:border-[var(--border-subtle)] disabled:bg-[var(--surface-2)] disabled:text-[var(--text-muted)] disabled:active:scale-100"
          >
            <Play className="size-3.5" strokeWidth={1.5} />
            <span>{isStreaming ? "Convening..." : "Convene Council"}</span>
          </button>
        </div>

        {errorMessage && (
          <div
            role="alert"
            className="rounded-lg border border-[var(--status-danger)]/40 bg-[var(--status-danger-bg)] px-3.5 py-2.5 text-[13px] text-[#fca5a5]"
          >
            {errorMessage}
          </div>
        )}
      </form>

      <CouncilArena
        models={models}
        architect={architect}
        redTeam={redTeam}
        verdict={verdict}
        isStreaming={isStreaming}
      />

      <VerdictPushDrawer
        open={drawerOpen}
        verdict={verdict}
        onClose={handleCloseDrawer}
        onTasksPushed={() => {
          fridayCharacterController.dispatchEvent({
            type: "module.event",
            sourceModule: "council",
            action: "task_completed",
            label: "Council tasks pushed",
          });
          onTasksPushed();
        }}
        onAuthRequired={onAuthRequired}
      />
    </div>
  );
}

export default CouncilView;
