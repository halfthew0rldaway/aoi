import * as React from "react";
import { motion } from "motion/react";
import {
  Activity,
  Brain,
  CheckCircle2,
  Cpu,
  HardDrive,
  HeartPulse,
  Pause,
  Play,
  RefreshCw,
  ShieldAlert,
  Wrench,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { cn } from "@/lib/utils";
import type {
  DoctorReport,
  LiveTelemetryResponse,
  MemoryGraphData,
  NodeInfo,
  PulseData,
} from "@/types/nexus";

export interface TelemetryChartsGridProps {
  liveTelemetry: LiveTelemetryResponse | null;
  telemetryError?: string | null;
  pollingEnabled: boolean;
  onTogglePolling: () => void;
  onSampleNow: () => void;
  graphData: MemoryGraphData | null;
  nodes: NodeInfo[];
  pulse: PulseData | null;
  doctor: DoctorReport | null;
  radarSyncing: boolean;
  healingDoctor: boolean;
  onSyncRadar: () => void;
  onHealDoctor: () => void;
}

type TelemetryChartMode = "compute" | "latency";
type KnowledgeChartMode = "brain" | "mesh";

function formatUptime(totalSec: number): string {
  if (!totalSec || totalSec < 60) return `${totalSec}s`;
  const days = Math.floor(totalSec / 86400);
  const hours = Math.floor((totalSec % 86400) / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  return `${hours}h ${mins}m`;
}

export function TelemetryChartsGrid({
  liveTelemetry,
  telemetryError,
  pollingEnabled,
  onTogglePolling,
  onSampleNow,
  graphData,
  nodes,
  pulse,
  doctor,
  radarSyncing,
  healingDoctor,
  onSyncRadar,
  onHealDoctor,
}: TelemetryChartsGridProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [telemetryMode, setTelemetryMode] =
    React.useState<TelemetryChartMode>("compute");
  const [knowledgeMode, setKnowledgeMode] =
    React.useState<KnowledgeChartMode>("brain");

  const host = liveTelemetry?.host;
  const router = liveTelemetry?.router;
  const history = liveTelemetry?.history ?? [];

  const brainBreakdownData = React.useMemo(() => {
    const rules = graphData?.rules ?? [];
    const edges = graphData?.edges ?? [];
    const skills = graphData?.skills ?? [];
    const dreams = graphData?.dreams ?? [];
    const journey = pulse?.journey ?? [];

    const avgConf =
      edges.length > 0
        ? Math.round(
            (edges.reduce((sum, e) => sum + Number(e.confidence || 0), 0) /
              edges.length) *
              100,
          )
        : 0;

    return [
      {
        name: "Skills",
        count: skills.length,
        detail: `${skills.length} procedural skills`,
        fill: "#3b82f6",
      },
      {
        name: "Journey",
        count: journey.length,
        detail: `${journey.length} recorded logs`,
        fill: "#60a5fa",
      },
      {
        name: "Causal",
        count: edges.length,
        detail: `${edges.length} edges · ${avgConf}% avg conf`,
        fill: "#22c55e",
      },
      {
        name: "Dreams",
        count: dreams.length,
        detail: `${dreams.length} synthesis blocks`,
        fill: "#a855f7",
      },
      {
        name: "Rules",
        count: rules.length,
        detail: `${rules.length} FTS5 rules`,
        fill: "#eab308",
      },
    ];
  }, [graphData, pulse?.journey]);

  const meshLatencyData = React.useMemo(() => {
    const items: Array<{ name: string; ms: number; status: string; fill: string }> =
      nodes.map((node) => ({
        name: node.name.slice(0, 12),
        ms: node.latency_ms ?? 0,
        status: node.online ? "online" : "offline",
        fill: !node.online
          ? "#52525b"
          : (node.latency_ms ?? 0) > 80
            ? "#eab308"
            : "#22c55e",
      }));

    if (router) {
      items.unshift({
        name: "Ariaseta AI",
        ms: router.latency_ms ?? 0,
        status: router.reachable ? "ready" : router.error || "offline",
        fill: router.reachable ? "#3b82f6" : "#ef4444",
      });
    }
    return items;
  }, [nodes, router]);

  const cardMotion = (delay: number) =>
    reducedMotion
      ? {}
      : {
          initial: { opacity: 0, y: 8 },
          animate: { opacity: 1, y: 0 },
          transition: { duration: 0.24, delay, ease: "easeOut" as const },
        };

  return (
    <section
      aria-label="Live telemetry and diagnostics charts"
      className="grid grid-cols-1 gap-4 xl:grid-cols-12"
    >
      {/* 1. Real-Time Compute & Network Telemetry Time-Series */}
      <motion.article
        {...cardMotion(0.04)}
        className="surface-card flex min-w-0 flex-col overflow-hidden xl:col-span-5"
      >
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <Activity
              className="size-4 shrink-0 text-[var(--accent-soft)]"
              strokeWidth={1.5}
            />
            <div className="min-w-0">
              <h2 className="truncate text-sm font-medium text-[var(--text-primary)]">
                Live Host &amp; Network Stream
              </h2>
              <p className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                {host
                  ? `Up ${formatUptime(host.uptime_seconds)} · ${host.cpu_count} vCPU · Load ${host.load_1m}/${host.load_5m}`
                  : "Sampling system telemetry"}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            <div className="flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setTelemetryMode("compute")}
                className={cn(
                  "rounded-md px-2 py-0.5 font-medium transition-colors",
                  telemetryMode === "compute"
                    ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                Compute
              </button>
              <button
                type="button"
                onClick={() => setTelemetryMode("latency")}
                className={cn(
                  "rounded-md px-2 py-0.5 font-medium transition-colors",
                  telemetryMode === "latency"
                    ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
                )}
              >
                RTT ms
              </button>
            </div>

            <button
              type="button"
              onClick={onTogglePolling}
              aria-label={pollingEnabled ? "Pause live polling" : "Resume live polling"}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-[11px] text-[var(--text-secondary)] transition-colors hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              {pollingEnabled ? (
                <>
                  <Pause className="size-3 text-[var(--status-success)]" strokeWidth={1.5} />
                  <span>Live</span>
                </>
              ) : (
                <>
                  <Play className="size-3" strokeWidth={1.5} />
                  <span>Paused</span>
                </>
              )}
            </button>

            <button
              type="button"
              onClick={onSampleNow}
              aria-label="Sample host telemetry now"
              className="inline-flex size-7 items-center justify-center rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
            >
              <RefreshCw className="size-3.5" strokeWidth={1.5} />
            </button>
          </div>
        </header>

        {/* Live numeric readout bar */}
        {host && (
          <div className="grid grid-cols-4 divide-x divide-[var(--border-subtle)] border-b border-[var(--border-subtle)] bg-[var(--bg-base)]/40 text-center">
            <div className="px-2 py-2">
              <span className="block text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                CPU Load
              </span>
              <span className="font-mono-tabular text-xs font-medium text-[var(--text-primary)]">
                {host.cpu_load_pct}%
              </span>
            </div>
            <div className="px-2 py-2">
              <span className="block text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                RAM
              </span>
              <span
                className={cn(
                  "font-mono-tabular text-xs font-medium",
                  host.mem_pct >= 85
                    ? "text-[var(--status-warning)]"
                    : "text-[var(--text-primary)]",
                )}
              >
                {host.mem_pct}%
              </span>
            </div>
            <div className="px-2 py-2">
              <span className="block text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                Swap
              </span>
              <span
                className={cn(
                  "font-mono-tabular text-xs font-medium",
                  host.swap_pct >= 85
                    ? "text-[var(--status-danger)]"
                    : "text-[var(--text-primary)]",
                )}
              >
                {host.swap_pct}%
              </span>
            </div>
            <div className="px-2 py-2">
              <span className="block text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                Root Disk
              </span>
              <span
                className={cn(
                  "font-mono-tabular text-xs font-medium",
                  host.disk_pct >= 88
                    ? "text-[var(--status-warning)]"
                    : "text-[var(--text-primary)]",
                )}
              >
                {host.disk_pct}%
              </span>
            </div>
          </div>
        )}

        <div className="flex flex-1 flex-col gap-2 p-3.5">
          {telemetryError && history.length === 0 ? (
            <EmptyState
              compact
              icon={<Cpu className="size-4" strokeWidth={1.5} />}
              title="Host telemetry unavailable"
              description={telemetryError}
              action={{ label: "Retry Sample", onClick: onSampleNow }}
            />
          ) : history.length > 0 ? (
            <div
              role="img"
              aria-label="Live host resource and latency chart"
              className="min-h-[180px] w-full min-w-0 flex-1"
            >
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart
                  data={history}
                  margin={{ top: 6, right: 8, left: -22, bottom: 0 }}
                >
                  <defs>
                    <linearGradient id="memGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#3b82f6" stopOpacity={0.35} />
                      <stop offset="95%" stopColor="#3b82f6" stopOpacity={0} />
                    </linearGradient>
                    <linearGradient id="cpuGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#22c55e" stopOpacity={0.3} />
                      <stop offset="95%" stopColor="#22c55e" stopOpacity={0} />
                    </linearGradient>
                    <linearGradient id="rttGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#a855f7" stopOpacity={0.35} />
                      <stop offset="95%" stopColor="#a855f7" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid
                    stroke="var(--chart-grid)"
                    strokeDasharray="3 3"
                    vertical={false}
                  />
                  <XAxis
                    dataKey="time"
                    tick={{ fill: "#71717a", fontSize: 10 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    tick={{ fill: "#71717a", fontSize: 10 }}
                    axisLine={false}
                    tickLine={false}
                    domain={telemetryMode === "compute" ? [0, 100] : [0, "auto"]}
                  />
                  <Tooltip
                    cursor={{
                      stroke: "var(--border-strong)",
                      strokeDasharray: "3 3",
                    }}
                    contentStyle={{
                      backgroundColor: "var(--chart-tooltip-bg)",
                      border: "1px solid var(--chart-tooltip-border)",
                      borderRadius: "8px",
                      fontSize: "11px",
                      color: "var(--text-primary)",
                    }}
                  />
                  {telemetryMode === "compute" ? (
                    <>
                      <Area
                        type="monotone"
                        dataKey="mem_pct"
                        name="RAM %"
                        stroke="#3b82f6"
                        strokeWidth={2}
                        fill="url(#memGrad)"
                        isAnimationActive={!reducedMotion}
                      />
                      <Area
                        type="monotone"
                        dataKey="cpu_load_pct"
                        name="CPU Load %"
                        stroke="#22c55e"
                        strokeWidth={1.75}
                        fill="url(#cpuGrad)"
                        isAnimationActive={!reducedMotion}
                      />
                      <Area
                        type="monotone"
                        dataKey="disk_pct"
                        name="Disk %"
                        stroke="#eab308"
                        strokeWidth={1.25}
                        fillOpacity={0}
                        isAnimationActive={!reducedMotion}
                      />
                    </>
                  ) : (
                    <>
                      <Area
                        type="monotone"
                        dataKey="router_ms"
                        name="Ariaseta Router (ms)"
                        stroke="#3b82f6"
                        strokeWidth={2}
                        fill="url(#memGrad)"
                        isAnimationActive={!reducedMotion}
                      />
                      <Area
                        type="monotone"
                        dataKey="gateway_ms"
                        name="VPS Gateway (ms)"
                        stroke="#a855f7"
                        strokeWidth={1.75}
                        fill="url(#rttGrad)"
                        isAnimationActive={!reducedMotion}
                      />
                    </>
                  )}
                </AreaChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="flex h-[168px] items-center justify-center text-xs text-[var(--text-muted)]">
              Collecting initial live samples...
            </div>
          )}

          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2 text-[11px] text-[var(--text-muted)]">
            <span className="inline-flex items-center gap-1.5 font-mono-tabular">
              <HardDrive className="size-3" strokeWidth={1.5} />
              {host
                ? `${host.mem_used_mb}/${host.mem_total_mb} MB · ${host.disk_free_gb} GB free on /`
                : "Host metrics pending"}
            </span>
            <span className="font-mono-tabular">
              {history.length} sample{history.length === 1 ? "" : "s"}
            </span>
          </div>
        </div>
      </motion.article>

      {/* 2. Knowledge Graph & Mesh RTT Bar Breakdown */}
      <motion.article
        {...cardMotion(0.08)}
        className="surface-card flex min-w-0 flex-col overflow-hidden xl:col-span-4"
      >
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <Brain
              className="size-4 shrink-0 text-[var(--accent-soft)]"
              strokeWidth={1.5}
            />
            <div className="min-w-0">
              <h2 className="truncate text-sm font-medium text-[var(--text-primary)]">
                {knowledgeMode === "brain"
                  ? "Neural Store Breakdown"
                  : "Router & Tailnet RTT"}
              </h2>
              <p className="truncate text-[11px] text-[var(--text-muted)]">
                {knowledgeMode === "brain"
                  ? "Hermes SQLite rules, causal edges, skills & logs"
                  : router?.reachable
                    ? `${router.primary_model} (${router.model_count} router models)`
                    : "Measured endpoint latencies"}
              </p>
            </div>
          </div>

          <div className="flex rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setKnowledgeMode("brain")}
              className={cn(
                "rounded-md px-2 py-0.5 font-medium transition-colors",
                knowledgeMode === "brain"
                  ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
              )}
            >
              Memory
            </button>
            <button
              type="button"
              onClick={() => setKnowledgeMode("mesh")}
              className={cn(
                "rounded-md px-2 py-0.5 font-medium transition-colors",
                knowledgeMode === "mesh"
                  ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
              )}
            >
              Router/Mesh
            </button>
          </div>
        </header>

        <div className="flex flex-1 flex-col gap-2 p-3.5">
          <div
            role="img"
            aria-label={
              knowledgeMode === "brain"
                ? "Hermes neural store distribution chart"
                : "LLM router and Tailnet node latency chart"
            }
            className="min-h-[212px] w-full min-w-0 flex-1"
          >
            <ResponsiveContainer width="100%" height="100%">
              {knowledgeMode === "brain" ? (
                <BarChart
                  data={brainBreakdownData}
                  margin={{ top: 8, right: 8, left: -24, bottom: 0 }}
                >
                  <CartesianGrid
                    stroke="var(--chart-grid)"
                    strokeDasharray="3 3"
                    vertical={false}
                  />
                  <XAxis
                    dataKey="name"
                    tick={{ fill: "var(--chart-axis)", fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    tick={{ fill: "#71717a", fontSize: 10 }}
                    axisLine={false}
                    tickLine={false}
                    allowDecimals={false}
                  />
                  <Tooltip
                    cursor={{ fill: "var(--border-subtle)" }}
                    formatter={(value, _name, item) => [
                      item?.payload?.detail || String(value),
                      "Count",
                    ]}
                    contentStyle={{
                      backgroundColor: "var(--chart-tooltip-bg)",
                      border: "1px solid var(--chart-tooltip-border)",
                      borderRadius: "8px",
                      fontSize: "11px",
                      color: "var(--text-primary)",
                    }}
                  />
                  <Bar
                    dataKey="count"
                    radius={[5, 5, 0, 0]}
                    isAnimationActive={!reducedMotion}
                  >
                    {brainBreakdownData.map((entry) => (
                      <Cell key={entry.name} fill={entry.fill} />
                    ))}
                  </Bar>
                </BarChart>
              ) : (
                <BarChart
                  data={meshLatencyData}
                  margin={{ top: 8, right: 8, left: -18, bottom: 0 }}
                >
                  <CartesianGrid
                    stroke="var(--chart-grid)"
                    strokeDasharray="3 3"
                    vertical={false}
                  />
                  <XAxis
                    dataKey="name"
                    tick={{ fill: "var(--chart-axis)", fontSize: 10 }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    tick={{ fill: "#71717a", fontSize: 10 }}
                    axisLine={false}
                    tickLine={false}
                    unit="ms"
                  />
                  <Tooltip
                    cursor={{ fill: "var(--border-subtle)" }}
                    formatter={(value, _name, item) => [
                      `${value} ms (${item?.payload?.status})`,
                      "Latency",
                    ]}
                    contentStyle={{
                      backgroundColor: "var(--chart-tooltip-bg)",
                      border: "1px solid var(--chart-tooltip-border)",
                      borderRadius: "8px",
                      fontSize: "11px",
                      color: "var(--text-primary)",
                    }}
                  />
                  <Bar
                    dataKey="ms"
                    radius={[5, 5, 0, 0]}
                    isAnimationActive={!reducedMotion}
                  >
                    {meshLatencyData.map((entry) => (
                      <Cell key={entry.name} fill={entry.fill} />
                    ))}
                  </Bar>
                </BarChart>
              )}
            </ResponsiveContainer>
          </div>

          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2 text-[11px] text-[var(--text-secondary)]">
            <span className="truncate font-mono">
              {router?.primary_model || "deepseek-v4.1-flash:fast"}
            </span>
            <Badge variant={router?.reachable ? "success" : "neutral"}>
              {router?.reachable
                ? `${router.latency_ms ?? 0}ms · Ready`
                : router?.error || "Checking router"}
            </Badge>
          </div>
        </div>
      </motion.article>

      {/* 3. Live Friday Doctor Subsystem Health & One-Click Heal */}
      <motion.article
        {...cardMotion(0.12)}
        className="surface-card flex min-w-0 flex-col overflow-hidden xl:col-span-3"
      >
        <header className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <HeartPulse
              className="size-4 shrink-0 text-[var(--status-success)]"
              strokeWidth={1.5}
            />
            <div className="min-w-0">
              <h2 className="truncate text-sm font-medium text-[var(--text-primary)]">
                System Diagnostics
              </h2>
              <p className="truncate text-[11px] text-[var(--text-muted)]">
                friday-doctor
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onHealDoctor}
            disabled={healingDoctor}
            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-2.5 text-xs font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--surface-3)] disabled:opacity-50"
          >
            <Wrench
              className={healingDoctor ? "size-3 animate-spin" : "size-3"}
              strokeWidth={1.5}
            />
            <span>{healingDoctor ? "Healing" : "Auto-Heal"}</span>
          </button>
        </header>

        <div className="flex flex-1 flex-col justify-between gap-2 p-3.5">
          {doctor && doctor.checks.length > 0 ? (
            <ul className="max-h-[224px] space-y-1.5 overflow-y-auto pr-1">
              {doctor.checks.map((item) => (
                <li
                  key={item.name}
                  className="flex items-start justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/50 px-2.5 py-2 text-xs"
                >
                  <div className="flex min-w-0 items-start gap-2">
                    {item.severity === "ok" ? (
                      <CheckCircle2
                        className="mt-0.5 size-3.5 shrink-0 text-[var(--status-success)]"
                        strokeWidth={1.5}
                      />
                    ) : (
                      <ShieldAlert
                        className={cn(
                          "mt-0.5 size-3.5 shrink-0",
                          item.severity === "critical"
                            ? "text-[var(--status-danger)]"
                            : "text-[var(--status-warning)]",
                        )}
                        strokeWidth={1.5}
                      />
                    )}
                    <div className="min-w-0">
                      <p className="font-medium text-[var(--text-primary)]">
                        {item.name}
                      </p>
                      <p className="mt-0.5 break-words text-[11px] text-[var(--text-secondary)]">
                        {item.status}
                      </p>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState
              compact
              icon={<HeartPulse className="size-4" strokeWidth={1.5} />}
              title="Diagnostics not run yet"
              description="Run live radar sync to probe FTS5 DB, protocol TTL, caches, and storage."
              action={{
                label: radarSyncing ? "Syncing..." : "Run Probe",
                onClick: onSyncRadar,
              }}
            />
          )}

          {doctor?.healed_actions && doctor.healed_actions.length > 0 && (
            <div className="mt-2 rounded-md border border-[var(--status-success)]/30 bg-[var(--status-success)]/10 px-2.5 py-1.5 text-[11px] text-[#86efac]">
              Repaired: {doctor.healed_actions.join(" · ")}
            </div>
          )}

          <div className="mt-2 flex items-center justify-between border-t border-[var(--border-subtle)] pt-2 text-[11px] text-[var(--text-muted)]">
            <span>{doctor?.timestamp || "Awaiting sync"}</span>
            {doctor && doctor.checks.length > 0 && (
              <button
                type="button"
                onClick={onSyncRadar}
                disabled={radarSyncing}
                className="font-medium text-[var(--accent-soft)] hover:text-[var(--text-primary)] disabled:opacity-50"
              >
                {radarSyncing ? "Syncing..." : "Sync All"}
              </button>
            )}
          </div>
        </div>
      </motion.article>
    </section>
  );
}

export default TelemetryChartsGrid;
