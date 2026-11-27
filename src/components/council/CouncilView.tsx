import * as React from "react";
import { ArrowRight, Play } from "lucide-react";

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
  }, []);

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
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-4 p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-0.5">
          <h1 className="text-base font-medium text-[#ededec]">
            Council War Room
          </h1>
          <p className="text-xs text-[#8e8e93]">
            Multi-brain deliberation across Architect, Red-Team Skeptic, and
            Friday Prime.
          </p>
        </div>

        {verdict && (
          <button
            type="button"
            onClick={() => setDrawerOpen(true)}
            className="inline-flex h-8 items-center gap-1.5 rounded border border-[#2b7fff]/50 bg-[#141419] px-3 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-[#2b7fff]"
          >
            <span>Push Verdict → PocketDock</span>
            <ArrowRight className="size-3.5 text-[#60a5fa]" />
          </button>
        )}
      </div>

      <form
        onSubmit={handleSubmit}
        className="flex flex-col gap-3 rounded-md border border-white/[0.08] bg-[#0e0e12] p-4"
      >
        <div className="space-y-1.5">
          <label
            htmlFor="council-topic-input"
            className="font-mono-tabular text-[11px] uppercase tracking-wider text-[#8e8e93]"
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
            className="w-full resize-none rounded border border-white/[0.08] bg-[#09090b] px-3 py-2 text-xs leading-relaxed text-[#ededec] placeholder:text-[#52525b] focus:border-[#2b7fff] focus:outline-none disabled:opacity-50"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div
            role="group"
            aria-label="Context attachments"
            className="flex flex-wrap items-center gap-1.5"
          >
            {contextChips.map((chip) => (
              <button
                key={chip.id}
                type="button"
                aria-pressed={chip.active}
                disabled={isStreaming}
                onClick={chip.toggle}
                className={cn(
                  "rounded border px-2.5 py-1 text-xs transition-colors duration-150 disabled:opacity-50",
                  chip.active
                    ? "border-[#2b7fff]/60 bg-[#2b7fff]/10 text-[#ededec]"
                    : "border-white/[0.08] bg-[#09090b] text-[#8e8e93] hover:border-white/[0.16] hover:text-[#ededec]",
                )}
              >
                {chip.label}
              </button>
            ))}
          </div>

          <button
            type="submit"
            disabled={isStreaming || topic.trim().length === 0}
            className="inline-flex h-8 items-center gap-1.5 rounded border border-white/[0.16] bg-[#141419] px-3.5 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-white/[0.32] disabled:cursor-not-allowed disabled:opacity-40"
          >
            <Play className="size-3" />
            <span>{isStreaming ? "Convening..." : "Convene Council"}</span>
          </button>
        </div>

        {errorMessage && (
          <div
            role="alert"
            className="rounded border border-[#dc2626]/40 bg-[#dc2626]/10 px-3 py-2 text-xs text-[#ededec]"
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
        onTasksPushed={onTasksPushed}
        onAuthRequired={onAuthRequired}
      />
    </div>
  );
}

export default CouncilView;
