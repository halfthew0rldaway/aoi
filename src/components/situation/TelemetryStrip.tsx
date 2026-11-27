import * as React from "react";
import { motion } from "motion/react";
import {
  AlertTriangle,
  ArrowUpRight,
  Cpu,
  EyeOff,
  Lock,
  Moon,
  Network,
  Radar,
  Shield,
  Wrench,
} from "lucide-react";
import { Cell, Pie, PieChart } from "recharts";

import {
  countCacheItems,
  extractCommuteWindow,
} from "@/components/situation/pulse-helpers";
import { Badge } from "@/components/ui/badge";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import {
  PROTOCOL_META,
  parseMoodDisplay,
  stripEmojis,
} from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type {
  NodeInfo,
  ProtocolMode,
  PulseData,
  SentinelReport,
} from "@/types/nexus";

export interface TelemetryStripProps {
  pulse: PulseData | null;
  nodes: NodeInfo[];
  sentinel: SentinelReport | null;
  onSelectNode?: (name: string) => void;
}

const PROTOCOL_ICONS: Record<
  ProtocolMode,
  React.ComponentType<{ className?: string; strokeWidth?: number }>
> = {
  normal: Shield,
  workshop: Wrench,
  afterhours: Moon,
  barndoor: Lock,
  ghost: EyeOff,
};

interface RadialGaugeProps {
  value: number;
  max: number;
  color: string;
  label: string;
  centerText: string;
  animate: boolean;
}

function RadialGauge({
  value,
  max,
  color,
  label,
  centerText,
  animate,
}: RadialGaugeProps) {
  const safeMax = max > 0 ? max : 1;
  const clamped = Math.max(0, Math.min(safeMax, value));
  const data = [
    { name: "filled", value: clamped },
    { name: "rest", value: Math.max(0, safeMax - clamped) },
  ];

  return (
    <div
      role="img"
      aria-label={label}
      className="relative hidden size-12 shrink-0 items-center justify-center @[210px]/kpi:flex"
    >
      <PieChart width={48} height={48}>
        <Pie
          data={data}
          dataKey="value"
          cx="50%"
          cy="50%"
          innerRadius={16}
          outerRadius={22}
          startAngle={90}
          endAngle={-270}
          stroke="none"
          isAnimationActive={animate}
          animationDuration={650}
          animationEasing="ease-out"
        >
          <Cell fill={color} />
          <Cell fill="rgba(255, 255, 255, 0.08)" />
        </Pie>
      </PieChart>
      <span className="pointer-events-none absolute inset-0 flex items-center justify-center font-mono-tabular text-[11px] font-medium text-[var(--text-primary)]">
        {centerText}
      </span>
    </div>
  );
}

export function TelemetryStrip({
  pulse,
  nodes,
  sentinel,
  onSelectNode,
}: TelemetryStripProps) {
  const reducedMotion = usePrefersReducedMotion();

  const onlineCount = nodes.filter((node) => node.online).length;
  const totalNodes = nodes.length;
  const alertCount = sentinel?.alerts.length ?? 0;

  const mood = parseMoodDisplay(pulse?.mood ?? null);
  const levelProgress =
    mood.levelNumber !== null
      ? Math.min(100, mood.levelNumber % 100 || 100)
      : 0;

  const campusCount = countCacheItems(pulse?.campus ?? null, [
    "tasks",
    "schedule",
    "classes",
    "items",
  ]);
  const gamingCount = countCacheItems(pulse?.gaming ?? null, [
    "deals",
    "items",
    "games",
  ]);
  const repoCount = countCacheItems(pulse?.github ?? null, [
    "repos",
    "items",
    "trending",
  ]);
  const activeCaches = [campusCount, gamingCount, repoCount].filter(
    (c) => c !== null,
  ).length;
  const totalRadarItems =
    (campusCount ?? 0) + (gamingCount ?? 0) + (repoCount ?? 0);
  const hasAnyRadarCache = activeCaches > 0;

  const protocolMode: ProtocolMode = pulse?.protocol?.mode ?? "normal";
  const protocolMeta = PROTOCOL_META[protocolMode] ?? PROTOCOL_META.normal;
  const ProtocolIcon = PROTOCOL_ICONS[protocolMode] ?? Shield;
  const commuteSummary = stripEmojis(
    extractCommuteWindow(pulse?.profile ?? null),
  );

  const cardMotion = (index: number) =>
    reducedMotion
      ? {}
      : {
          initial: { opacity: 0, y: 8 },
          animate: { opacity: 1, y: 0 },
          transition: {
            duration: 0.22,
            delay: index * 0.05,
            ease: "easeOut" as const,
          },
        };

  return (
    <section
      aria-label="System telemetry"
      className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4"
    >
      {/* Card 1: Core Mood & Intelligence Index */}
      <motion.article
        {...cardMotion(0)}
        className="@container/kpi surface-card flex min-w-0 flex-col justify-between gap-3 p-4 transition-[border-color,transform] duration-200 hover:-translate-y-0.5 hover:border-[var(--border-default)]"
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2 text-[var(--text-secondary)]">
            <Cpu className="size-4 shrink-0" strokeWidth={1.5} />
            <h2 className="truncate text-[13px] font-medium">Core Mood</h2>
          </div>
          <Badge variant="accent" className="font-mono-tabular">
            {mood.compactSummary}
          </Badge>
        </div>

        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1">
            <p className="heading-kpi font-mono-tabular text-[var(--text-primary)]">
              {mood.level}
            </p>
            <Tooltip>
              <TooltipTrigger asChild>
                <p className="truncate text-[13px] text-[var(--text-secondary)]">
                  {mood.title}
                </p>
              </TooltipTrigger>
              <TooltipContent side="bottom" align="start" className="max-w-xs">
                <p className="font-medium text-[var(--text-primary)]">
                  {mood.title}
                  {mood.role ? ` (${mood.role})` : ""}
                </p>
                {mood.vibe && (
                  <p className="mt-1 text-xs text-[var(--text-secondary)]">
                    {mood.vibe}
                  </p>
                )}
              </TooltipContent>
            </Tooltip>
          </div>

          <RadialGauge
            value={mood.levelNumber !== null ? levelProgress : 10}
            max={100}
            color="#3b82f6"
            label={`Intelligence index ${mood.level}`}
            centerText={
              mood.skillsCount !== null
                ? `${mood.skillsCount}s`
                : mood.level.replace("Lv.", "")
            }
            animate={!reducedMotion}
          />
        </div>
      </motion.article>

      {/* Card 2: Tailnet Mesh */}
      <motion.article
        {...cardMotion(1)}
        className="@container/kpi surface-card flex min-w-0 flex-col justify-between gap-3 p-4 transition-[border-color,transform] duration-200 hover:-translate-y-0.5 hover:border-[var(--border-default)]"
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2 text-[var(--text-secondary)]">
            <Network className="size-4 shrink-0" strokeWidth={1.5} />
            <h2 className="truncate text-[13px] font-medium">Tailnet Mesh</h2>
          </div>
          <Badge variant={alertCount > 0 ? "warning" : "success"}>
            {alertCount > 0 ? (
              <>
                <AlertTriangle className="size-3" strokeWidth={1.5} />
                <span className="font-mono-tabular">
                  {alertCount} {alertCount === 1 ? "alert" : "alerts"}
                </span>
              </>
            ) : (
              <span className="inline-flex items-center gap-1.5 font-mono-tabular">
                <span
                  aria-hidden="true"
                  className="size-1.5 rounded-full bg-[var(--status-success)] motion-safe:animate-pulse"
                />
                0 alerts
              </span>
            )}
          </Badge>
        </div>

        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1">
            <p className="heading-kpi font-mono-tabular text-[var(--text-primary)]">
              {onlineCount} / {totalNodes}
              <span className="ml-1.5 font-sans text-[13px] font-normal text-[var(--text-secondary)]">
                online
              </span>
            </p>
            <div className="flex items-center gap-2">
              {onSelectNode && nodes[0] ? (
                <button
                  type="button"
                  onClick={() => onSelectNode(nodes[0].name)}
                  className="inline-flex items-center gap-1 text-[13px] font-medium text-[var(--accent-soft)] transition-colors duration-150 hover:text-[var(--text-primary)]"
                >
                  <span className="truncate">Inspect {nodes[0].name}</span>
                  <ArrowUpRight className="size-3.5 shrink-0" strokeWidth={1.5} />
                </button>
              ) : (
                <span className="truncate text-[13px] text-[var(--text-secondary)]">
                  Mesh telemetry ready
                </span>
              )}
            </div>
          </div>

          <RadialGauge
            value={onlineCount}
            max={Math.max(1, totalNodes)}
            color={
              onlineCount === totalNodes && totalNodes > 0
                ? "#22c55e"
                : "#eab308"
            }
            label={`Tailnet mesh: ${onlineCount} of ${totalNodes} nodes online`}
            centerText={`${
              totalNodes > 0 ? Math.round((onlineCount / totalNodes) * 100) : 0
            }%`}
            animate={!reducedMotion}
          />
        </div>
      </motion.article>

      {/* Card 3: Campus & Repo Radar */}
      <motion.article
        {...cardMotion(2)}
        className="@container/kpi surface-card flex min-w-0 flex-col justify-between gap-3 p-4 transition-[border-color,transform] duration-200 hover:-translate-y-0.5 hover:border-[var(--border-default)]"
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2 text-[var(--text-secondary)]">
            <Radar className="size-4 shrink-0" strokeWidth={1.5} />
            <h2 className="truncate text-[13px] font-medium">
              Campus &amp; Repo Radar
            </h2>
          </div>
          <Badge variant={hasAnyRadarCache ? "success" : "neutral"}>
            {hasAnyRadarCache ? "Synced" : "Standby"}
          </Badge>
        </div>

        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1">
            <p className="heading-kpi font-mono-tabular text-[var(--text-primary)]">
              {hasAnyRadarCache ? totalRadarItems : "0 / 3"}
              <span className="ml-1.5 font-sans text-[13px] font-normal text-[var(--text-secondary)]">
                {hasAnyRadarCache
                  ? totalRadarItems === 1
                    ? "item"
                    : "items"
                  : "feeds"}
              </span>
            </p>
            <Tooltip>
              <TooltipTrigger asChild>
                <p className="truncate text-[13px] text-[var(--text-secondary)]">
                  {hasAnyRadarCache
                    ? `${activeCaches} of 3 feeds active`
                    : "Awaiting VPS sync"}
                </p>
              </TooltipTrigger>
              <TooltipContent side="bottom" align="start" className="max-w-xs">
                {hasAnyRadarCache
                  ? `Campus: ${campusCount ?? 0} · Deals: ${gamingCount ?? 0} · Repos: ${repoCount ?? 0}`
                  : "Live campus, gaming, and GitHub caches populate when connected to the VPS bridge."}
              </TooltipContent>
            </Tooltip>
          </div>

          <RadialGauge
            value={activeCaches}
            max={3}
            color={hasAnyRadarCache ? "#3b82f6" : "#52525b"}
            label={`Radar feeds active: ${activeCaches} of 3`}
            centerText={`${activeCaches}/3`}
            animate={!reducedMotion}
          />
        </div>
      </motion.article>

      {/* Card 4: Protocol & Commute */}
      <motion.article
        {...cardMotion(3)}
        className="@container/kpi surface-card flex min-w-0 flex-col justify-between gap-3 p-4 transition-[border-color,transform] duration-200 hover:-translate-y-0.5 hover:border-[var(--border-default)]"
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2 text-[var(--text-secondary)]">
            <ProtocolIcon className="size-4 shrink-0" strokeWidth={1.5} />
            <h2 className="truncate text-[13px] font-medium">
              Protocol &amp; Commute
            </h2>
          </div>
          <Badge variant={protocolMode === "ghost" ? "neutral" : "accent"}>
            {protocolMode === "ghost" ? "Quiet" : "Active"}
          </Badge>
        </div>

        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1">
            <Tooltip>
              <TooltipTrigger asChild>
                <p className="heading-kpi truncate text-[var(--text-primary)]">
                  {protocolMeta.label}
                </p>
              </TooltipTrigger>
              <TooltipContent side="bottom" align="start" className="max-w-xs">
                {protocolMeta.description}
              </TooltipContent>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger asChild>
                <p className="truncate text-[13px] text-[var(--text-secondary)]">
                  {commuteSummary}
                </p>
              </TooltipTrigger>
              <TooltipContent side="bottom" align="start" className="max-w-xs">
                {commuteSummary}
              </TooltipContent>
            </Tooltip>
          </div>

          {/* 5-segment protocol posture indicator */}
          <div
            role="img"
            aria-label={`Protocol mode ${protocolMeta.label}`}
            className="hidden shrink-0 items-end gap-1 @[210px]/kpi:flex"
          >
            {(
              ["normal", "workshop", "afterhours", "barndoor", "ghost"] as const
            ).map((mode, idx) => {
              const isActive = mode === protocolMode;
              return (
                <motion.span
                  key={mode}
                  initial={reducedMotion ? false : { scaleY: 0.4, opacity: 0.3 }}
                  animate={{ scaleY: 1, opacity: 1 }}
                  transition={{
                    duration: 0.28,
                    delay: idx * 0.04,
                    ease: "easeOut",
                  }}
                  style={{
                    height: `${14 + idx * 4}px`,
                    transformOrigin: "bottom",
                  }}
                  className={cn(
                    "w-1.5 rounded-full transition-colors duration-150",
                    isActive
                      ? "bg-[var(--accent-signal)]"
                      : "bg-white/[0.1]",
                  )}
                />
              );
            })}
          </div>
        </div>
      </motion.article>
    </section>
  );
}

export default TelemetryStrip;
