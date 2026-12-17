import type { ComponentType } from "react";
import { Compass, Scale, ShieldAlert } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { stripEmojis } from "@/lib/humanize";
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
  roleLabel: string;
  modelIndex: number;
  Icon: ComponentType<{ className?: string; strokeWidth?: number }>;
  idleHint: string;
}

const COLUMNS: readonly ColumnConfig[] = [
  {
    key: "architect",
    title: "The Pragmatic Architect",
    roleLabel: "Structure & Rollout",
    modelIndex: 0,
    Icon: Compass,
    idleHint:
      "Synthesizes a concrete execution plan, constraints, and safe rollout path.",
  },
  {
    key: "red_team",
    title: "Red-Team Devil's Advocate",
    roleLabel: "Risk & Adversary",
    modelIndex: 1,
    Icon: ShieldAlert,
    idleHint:
      "Interrogates blind spots, edge cases, and irreversible operational risk.",
  },
  {
    key: "verdict",
    title: "Friday Prime Verdict",
    roleLabel: "Final Consensus",
    modelIndex: 2,
    Icon: Scale,
    idleHint:
      "Resolves tension into a final ruling and PocketDock-ready action items.",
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
      <div className="space-y-2.5">
        <Skeleton className="h-3.5 w-5/6" />
        <Skeleton className="h-3.5 w-full" />
        <Skeleton className="h-3.5 w-4/5" />
        <Skeleton className="h-3.5 w-2/3" />
      </div>
      <p className="font-mono-tabular text-xs text-[var(--text-muted)]">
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
      className="grid grid-cols-1 gap-4 lg:grid-cols-3 lg:items-stretch"
    >
      {COLUMNS.map((col, idx) => {
        const stage = stageMap[col.key];
        const modelInfo = models[col.modelIndex];
        const isPending = isStreaming && stage === null;
        const activeModelId = stage?.model ?? modelInfo?.id ?? "unassigned";
        const latencyLabel = formatLatency(stage, modelInfo, isStreaming);
        const Icon = col.Icon;
        const isVerdictCol = col.key === "verdict";

        const colAccent =
          col.key === "architect"
            ? { bar: "bg-[var(--memphis-cobalt)]", iconBg: "bg-[var(--memphis-cobalt-bg)] text-[var(--status-info-text)]" }
            : col.key === "red_team"
              ? { bar: "bg-[var(--memphis-coral)]", iconBg: "bg-[var(--memphis-coral-bg)] text-[var(--status-danger-text)]" }
              : { bar: "bg-[var(--memphis-mustard)]", iconBg: "bg-[var(--memphis-mustard)] text-[#171717]" };

        return (
          <article
            key={col.key}
            aria-label={col.title}
            className={cn(
              "flex min-h-[300px] min-w-0 flex-col overflow-hidden lg:h-[460px]",
              isVerdictCol ? "surface-memphis" : "surface-editorial",
            )}
          >
            {/* Distinct Editorial Color Rule */}
            <div aria-hidden="true" className={cn("h-1.5 w-full shrink-0", colAccent.bar)} />
            <header className="flex shrink-0 items-start gap-3 border-b border-[var(--border-subtle)] p-4">
              <div
                className={cn(
                  "flex size-9 shrink-0 items-center justify-center rounded-lg border border-[var(--memphis-ink-border)] transition-colors duration-150",
                  colAccent.iconBg,
                )}
              >
                <Icon className="size-4" strokeWidth={1.8} />
              </div>

              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-[10px] uppercase tracking-[0.12em] text-[var(--text-muted)]">
                    0{idx + 1} · {col.roleLabel}
                  </span>
                  {stage?.preview === true && (
                    <Badge variant="warning">[LOCAL PREVIEW]</Badge>
                  )}
                </div>
                <h2 className="font-editorial truncate text-[21px] leading-[1.15] text-[var(--text-primary)]">
                  {col.title}
                </h2>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono-tabular text-xs">
                  <span
                    className={cn(
                      "truncate",
                      stage || modelInfo
                        ? "text-[var(--text-primary)]"
                        : "text-[var(--text-muted)]",
                    )}
                  >
                    {activeModelId}
                  </span>
                  <span className="text-[var(--text-muted)]">·</span>
                  <span className="text-[var(--text-secondary)]">
                    {latencyLabel}
                  </span>
                </div>
              </div>
            </header>

            <ScrollArea className="min-h-0 flex-1">
              <div className="p-4">
                {stage ? (
                  <div className="whitespace-pre-wrap text-[13.5px] leading-[1.7] text-[var(--text-primary)]">
                    {stripEmojis(stage.response)}
                  </div>
                ) : isPending ? (
                  <StageSkeleton
                    label={`Streaming ${col.key.replace("_", " ")}...`}
                  />
                ) : (
                  <p className="text-[13px] leading-relaxed text-[var(--text-secondary)]">
                    {col.idleHint}
                  </p>
                )}
              </div>
            </ScrollArea>
          </article>
        );
      })}
    </section>
  );
}

export default CouncilArena;
