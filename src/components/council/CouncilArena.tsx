import type { ComponentType } from "react";

import {
  OrbComposing,
  OrbSolving,
  OrbWeaving,
} from "@/components/ui/thinking-orb";
import type { ThinkingOrbProps } from "@/components/ui/thinking-orb";
import { cn } from "@/lib/utils";
import type { CouncilModelInfo, CouncilStagePayload } from "@/types/nexus";

export interface CouncilArenaProps {
  models: CouncilModelInfo[];
  architect: CouncilStagePayload | null;
  redTeam: CouncilStagePayload | null;
  verdict: CouncilStagePayload | null;
  isStreaming: boolean;
}

interface ColumnConfig {
  key: "architect" | "red_team" | "verdict";
  title: string;
  roleCode: string;
  modelIndex: number;
  Orb: ComponentType<ThinkingOrbProps>;
  idleHint: string;
}

const COLUMNS: readonly ColumnConfig[] = [
  {
    key: "architect",
    title: "The Pragmatic Architect",
    roleCode: "01 // STRUCTURE",
    modelIndex: 0,
    Orb: OrbWeaving,
    idleHint: "Synthesizes a concrete execution plan, constraints, and safe rollout path.",
  },
  {
    key: "red_team",
    title: "Red-Team Devil's Advocate",
    roleCode: "02 // ADVERSARY",
    modelIndex: 1,
    Orb: OrbSolving,
    idleHint: "Interrogates blind spots, edge cases, and irreversible operational risk.",
  },
  {
    key: "verdict",
    title: "Friday Prime Verdict",
    roleCode: "03 // CONSENSUS",
    modelIndex: 2,
    Orb: OrbComposing,
    idleHint: "Resolves tension into a final ruling and PocketDock-ready action items.",
  },
];

function formatLatency(
  stage: CouncilStagePayload | null,
  modelInfo: CouncilModelInfo | undefined,
  isStreaming: boolean,
): string {
  if (stage) {
    return `${stage.latency_ms} ms`;
  }
  if (modelInfo?.latency_ms !== null && modelInfo?.latency_ms !== undefined) {
    return `${modelInfo.latency_ms} ms`;
  }
  if (modelInfo?.status) {
    return modelInfo.status;
  }
  return isStreaming ? "pending" : "standby";
}

function StageSkeleton({ label }: { label: string }) {
  return (
    <div aria-busy="true" aria-label={label} className="space-y-3 pt-1">
      <div className="space-y-2">
        <div className="h-3 w-5/6 rounded-sm bg-white/[0.06] motion-safe:animate-pulse" />
        <div className="h-3 w-full rounded-sm bg-white/[0.05] motion-safe:animate-pulse" />
        <div className="h-3 w-4/5 rounded-sm bg-white/[0.05] motion-safe:animate-pulse" />
        <div className="h-3 w-2/3 rounded-sm bg-white/[0.04] motion-safe:animate-pulse" />
      </div>
      <p className="font-mono-tabular text-[11px] text-[#52525b]">
        {label}
      </p>
    </div>
  );
}

export function CouncilArena({
  models,
  architect,
  redTeam,
  verdict,
  isStreaming,
}: CouncilArenaProps) {
  const stageMap: Record<ColumnConfig["key"], CouncilStagePayload | null> = {
    architect,
    red_team: redTeam,
    verdict,
  };

  return (
    <section
      aria-label="Council Broadsheet Arena"
      className="overflow-hidden rounded-md border border-white/[0.08] bg-[#0e0e12]"
    >
      <div className="grid grid-cols-1 divide-y divide-white/[0.08] lg:grid-cols-3 lg:divide-x lg:divide-y-0">
        {COLUMNS.map((col) => {
          const stage = stageMap[col.key];
          const modelInfo = models[col.modelIndex];
          const isPending = isStreaming && stage === null;
          const activeModelId = stage?.model ?? modelInfo?.id ?? "unassigned";
          const latencyLabel = formatLatency(stage, modelInfo, isStreaming);
          const Orb = col.Orb;

          return (
            <article
              key={col.key}
              aria-label={col.title}
              className="flex min-h-[280px] flex-col"
            >
              <header className="flex items-start gap-3 border-b border-white/[0.08] px-4 py-3.5">
                <div className="shrink-0">
                  <Orb
                    size={52}
                    surface="dark"
                    showCaption={false}
                    speed={isPending ? 1.35 : stage ? 0.85 : 0.45}
                    caption={col.title}
                  />
                </div>
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono-tabular text-[10px] tracking-wider text-[#52525b]">
                      {col.roleCode}
                    </span>
                    {stage?.preview === true && (
                      <span className="rounded border border-[#d97706]/40 bg-[#d97706]/10 px-1.5 py-0.5 font-mono-tabular text-[10px] text-[#d97706]">
                        [LOCAL PREVIEW]
                      </span>
                    )}
                  </div>
                  <h2 className="text-sm font-medium text-[#ededec]">
                    {col.title}
                  </h2>
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono-tabular text-[11px]">
                    <span
                      className={cn(
                        "truncate",
                        stage || modelInfo ? "text-[#ededec]" : "text-[#52525b]",
                      )}
                    >
                      {activeModelId}
                    </span>
                    <span className="text-[#52525b]">·</span>
                    <span className="text-[#8e8e93]">{latencyLabel}</span>
                  </div>
                </div>
              </header>

              <div className="flex-1 px-4 py-4">
                {stage ? (
                  <div className="whitespace-pre-wrap text-[13px] leading-relaxed text-[#ededec]">
                    {stage.response}
                  </div>
                ) : isPending ? (
                  <StageSkeleton label={`Streaming ${col.key.replace("_", " ")}...`} />
                ) : (
                  <p className="text-xs leading-relaxed text-[#52525b]">
                    {col.idleHint}
                  </p>
                )}
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
}

export default CouncilArena;
