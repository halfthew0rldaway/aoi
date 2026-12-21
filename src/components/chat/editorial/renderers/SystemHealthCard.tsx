import * as React from "react";
import { Activity, AlertTriangle, Server, Wifi, WifiOff } from "lucide-react";

import {
  AnimatedBar,
  EditorialHero,
  ExpandableDetails,
  FollowUpChips,
  MemphisSectionHeader,
  MetricStrip,
  RichResponseShell,
  StatusBadge,
  TactileCard,
} from "@/components/chat/editorial/primitives";
import type { InfraNodeItem, SystemHealthBriefBlock } from "@/components/chat/editorial/types";
import { cn } from "@/lib/utils";

function nodeTone(status: InfraNodeItem["status"]) {
  if (status === "online" || status === "healthy") return "success" as const;
  if (status === "degraded") return "warning" as const;
  if (status === "offline") return "danger" as const;
  return "neutral" as const;
}

function shortNodeLabel(name: string, maxLen = 10): string {
  const token = name.split(/[\s(]+/)[0] || name;
  return token.length > maxLen ? token.slice(0, maxLen) : token;
}

function NodeTopologyMap({
  nodes,
  selectedIdx,
  onSelect,
}: {
  nodes: InfraNodeItem[];
  selectedIdx: number;
  onSelect: (idx: number) => void;
}) {
  const hub = nodes[0];
  const spokes = nodes.slice(1, 6);
  const hiddenCount = Math.max(0, nodes.length - 6);
  const cx = 140;
  const cy = spokes.length === 0 ? 96 : 92;
  const radius = 66;

  return (
    <svg
      viewBox="0 0 280 192"
      className="h-auto w-full rounded-xl border border-[var(--border-default)] bg-[var(--bg-base)]/75"
      role="img"
      aria-label="Service topology map"
    >
      {/* Spokes */}
      {spokes.map((node, i) => {
        const angle = (Math.PI * 2 * i) / Math.max(1, spokes.length) - Math.PI / 2;
        const x = cx + Math.cos(angle) * radius;
        const y = cy + Math.sin(angle) * radius;
        const online = node.status === "online" || node.status === "healthy";
        const color =
          node.status === "offline"
            ? "#F04432"
            : node.status === "degraded"
              ? "#FFD400"
              : online
                ? "#16A995"
                : "#7A6982";
        return (
          <line
            key={`l-${node.name}-${i}`}
            x1={cx}
            y1={cy}
            x2={x}
            y2={y}
            stroke={color}
            strokeWidth={selectedIdx === i + 1 ? 3 : 2}
            strokeDasharray={online ? undefined : "5 4"}
            opacity={0.85}
          />
        );
      })}

      {/* Hub node */}
      {hub && (
        <g
          role="button"
          tabIndex={0}
          aria-label={`Select hub node ${hub.name} (${hub.status})`}
          aria-pressed={selectedIdx === 0}
          onClick={() => onSelect(0)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              onSelect(0);
            }
          }}
          className="cursor-pointer focus:outline-none focus-visible:opacity-90"
        >
          <circle
            cx={cx}
            cy={cy}
            r={27}
            fill="var(--surface-2)"
            stroke={selectedIdx === 0 ? "#FFD400" : hub.status === "offline" ? "#F04432" : "#16A995"}
            strokeWidth={selectedIdx === 0 ? 3.5 : 2.5}
          />
          <text
            x={cx}
            y={cy + 3}
            textAnchor="middle"
            fill="var(--text-primary)"
            fontSize="7.8"
            fontFamily="var(--font-mono)"
            fontWeight="700"
          >
            {shortNodeLabel(hub.name, 9)}
          </text>
        </g>
      )}

      {/* Spoke nodes */}
      {spokes.map((node, i) => {
        const angle = (Math.PI * 2 * i) / Math.max(1, spokes.length) - Math.PI / 2;
        const x = cx + Math.cos(angle) * radius;
        const y = cy + Math.sin(angle) * radius;
        const idx = i + 1;
        const fillStroke =
          node.status === "offline"
            ? "#F04432"
            : node.status === "degraded"
              ? "#FFD400"
              : node.status === "online" || node.status === "healthy"
                ? "#16A995"
                : "#7A6982";
        return (
          <g
            key={`n-${node.name}-${i}`}
            role="button"
            tabIndex={0}
            aria-label={`Select node ${node.name} (${node.status})`}
            aria-pressed={selectedIdx === idx}
            onClick={() => onSelect(idx)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelect(idx);
              }
            }}
            className="cursor-pointer focus:outline-none focus-visible:opacity-90"
          >
            <circle
              cx={x}
              cy={y}
              r={15}
              fill="var(--surface-1)"
              stroke={selectedIdx === idx ? "var(--text-primary)" : fillStroke}
              strokeWidth={selectedIdx === idx ? 3 : 2.2}
            />
            <circle cx={x} cy={y} r={4.5} fill={fillStroke} />
            <text
              x={x}
              y={y + 25}
              textAnchor="middle"
              fill="var(--text-secondary)"
              fontSize="8"
              fontFamily="var(--font-mono)"
            >
              {shortNodeLabel(node.name, 11)}
            </text>
          </g>
        );
      })}
      {hiddenCount > 0 && (
        <text
          x={cx}
          y={184}
          textAnchor="middle"
          fill="var(--text-muted)"
          fontSize="8.5"
          fontFamily="var(--font-mono)"
        >
          +{hiddenCount} more in ledger
        </text>
      )}
    </svg>
  );
}

export function SystemHealthCard({
  block,
  onSendPrompt,
}: {
  block: SystemHealthBriefBlock;
  onSendPrompt?: (prompt: string) => void;
}) {
  const lang = block.language === "en" ? "en" : "id";
  const [selectedIdx, setSelectedIdx] = React.useState(0);
  const activeNode = block.nodes[selectedIdx] ?? block.nodes[0];

  const heroColor =
    block.overallStatus === "healthy"
      ? "#16A995"
      : block.overallStatus === "degraded"
        ? "#FFD400"
        : block.overallStatus === "offline"
          ? "#F04432"
          : "#6B86AD";
  const heroInk = block.overallStatus === "degraded" ? "#171717" : "#FFFDF7";
  const statusLabel =
    block.overallStatus === "healthy"
      ? lang === "id"
        ? "Sehat"
        : "Healthy"
      : block.overallStatus === "degraded"
        ? lang === "id"
          ? "Degradasi"
          : "Degraded"
        : block.overallStatus === "offline"
          ? "Offline"
          : lang === "id"
            ? "Belum Pasti"
            : "Unknown";

  const hasDiagnostics = Boolean(
    (block.incidents && block.incidents.length > 0) ||
      (block.unavailableIntegrations && block.unavailableIntegrations.length > 0) ||
      (block.recommendations && block.recommendations.length > 0),
  );

  return (
    <RichResponseShell category="health" ariaLabel={block.headline} testId="system-health-card">
      <EditorialHero
        category="health"
        eyebrow={block.eyebrow || (lang === "id" ? "STATUS INFRASTRUKTUR" : "INFRASTRUCTURE HEALTH")}
        headline={block.headline}
        summary={block.dataNote}
        meta={
          <span className="font-mono text-[10.5px] text-[var(--text-muted)]">
            {lang === "id" ? "Diperiksa: " : "Checked: "}
            {block.lastChecked}
          </span>
        }
        rightBgOverride={heroColor}
        rightTextOverride={heroInk}
        rightPlaque={
          <div className="space-y-1">
            <div className="mx-auto inline-flex size-12 items-center justify-center rounded-xl border-2 border-[#171717] bg-[#FFFDF7] text-[#171717] shadow-[3px_3px_0_#171717]">
              <Activity className="size-6" strokeWidth={2.2} />
            </div>
            <div className="font-display text-[22px] font-bold uppercase tracking-wide">
              {statusLabel}
            </div>
            <div className="font-mono text-[11px] opacity-90">
              {block.nodes.filter((n) => n.status === "online" || n.status === "healthy").length}/
              {block.nodes.length} online
            </div>
          </div>
        }
      />

      <MetricStrip items={block.metrics} />

      {/* Asymmetric Split: Interactive Node Ledger + SVG Topology Map */}
      <div className="grid grid-cols-1 gap-4 p-4 sm:p-5 lg:grid-cols-12">
        <div className="space-y-2 lg:col-span-7">
          <MemphisSectionHeader
            title={lang === "id" ? "Status Node & Layanan" : "Nodes & Services"}
            count={block.nodes.length}
          />
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {block.nodes.map((node, idx) => {
              const online = node.status === "online" || node.status === "healthy";
              return (
                <TactileCard
                  key={`${node.name}-${idx}`}
                  interactive
                  ariaPressed={selectedIdx === idx}
                  onClick={() => setSelectedIdx(idx)}
                  className={cn(
                    "space-y-2",
                    block.nodes.length % 2 === 1 && idx === block.nodes.length - 1 && "sm:col-span-2",
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        {online ? (
                          <Wifi className="size-3.5 shrink-0 text-[var(--status-success)]" />
                        ) : (
                          <WifiOff className="size-3.5 shrink-0 text-[var(--status-danger)]" />
                        )}
                        <span className="truncate font-display text-[13px] font-bold text-[var(--text-primary)]">
                          {node.name}
                        </span>
                      </div>
                      <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                        {node.role || "node"}
                        {node.ip ? ` · ${node.ip}` : ""}
                      </div>
                    </div>
                    <StatusBadge label={node.status} tone={nodeTone(node.status)} />
                  </div>
                  {(node.cpuPct != null || node.memPct != null || node.latencyMs != null) && (
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-[var(--border-subtle)] pt-1.5 font-mono-tabular text-[10.5px] text-[var(--text-secondary)]">
                      {node.cpuPct != null && <span>CPU {node.cpuPct}%</span>}
                      {node.memPct != null && <span>RAM {node.memPct}%</span>}
                      {node.diskPct != null && <span>Disk {node.diskPct}%</span>}
                      {node.latencyMs != null && <span>{node.latencyMs} ms</span>}
                    </div>
                  )}
                </TactileCard>
              );
            })}
          </div>
        </div>

        <div className="space-y-2.5 lg:col-span-5">
          <MemphisSectionHeader
            title={lang === "id" ? "Peta Topologi" : "Topology Map"}
          />
          <NodeTopologyMap nodes={block.nodes} selectedIdx={selectedIdx} onSelect={setSelectedIdx} />
          {activeNode && (
            <div className="rounded-xl border border-[var(--border-default)] bg-[var(--surface-2)]/60 p-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 font-display text-[12.5px] font-bold text-[var(--text-primary)]">
                  <Server className="size-3.5" />
                  {activeNode.name}
                </span>
                <StatusBadge label={activeNode.status} tone={nodeTone(activeNode.status)} />
              </div>
              {activeNode.memPct != null && (
                <div className="space-y-0.5">
                  <div className="flex justify-between font-mono text-[10px] text-[var(--text-muted)]">
                    <span>RAM</span>
                    <span>{activeNode.memPct}%</span>
                  </div>
                  <AnimatedBar
                    value={activeNode.memPct}
                    max={100}
                    color={activeNode.memPct >= 90 ? "#F04432" : "#16A995"}
                    heightClass="h-2"
                  />
                </div>
              )}
              {activeNode.note && (
                <p className="font-sans text-[11.5px] text-[var(--text-secondary)]">{activeNode.note}</p>
              )}
            </div>
          )}
        </div>
      </div>

      {hasDiagnostics && (
        <ExpandableDetails
          label={
            lang === "id"
              ? `Detail Insiden & Diagnostik (${block.incidents?.length ?? 0})`
              : `Incidents & Diagnostics (${block.incidents?.length ?? 0})`
          }
          defaultOpen={Boolean(block.incidents && block.incidents.length > 0)}
        >
          <div className="space-y-2.5 text-[12.5px]">
            {(block.incidents ?? []).map((inc, idx) => (
              <div
                key={idx}
                className={cn(
                  "flex items-start gap-2 rounded-lg border p-2.5",
                  inc.severity === "high"
                    ? "border-[var(--status-danger)]/50 bg-[var(--status-danger-bg)]"
                    : "border-[var(--border-default)] bg-[var(--surface-1)]",
                )}
              >
                <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[var(--status-danger-text)]" />
                <div>
                  <div className="font-display font-bold text-[var(--text-primary)]">{inc.title}</div>
                  <div className="text-[var(--text-secondary)]">{inc.detail}</div>
                </div>
              </div>
            ))}
            {block.unavailableIntegrations && block.unavailableIntegrations.length > 0 && (
              <div className="font-mono text-[11px] text-[var(--text-muted)]">
                {lang === "id" ? "Integrasi belum tersedia: " : "Unavailable integrations: "}
                {block.unavailableIntegrations.join(", ")}
              </div>
            )}
            {block.recommendations && block.recommendations.length > 0 && (
              <ul className="list-disc space-y-1 pl-5 text-[var(--text-secondary)]">
                {block.recommendations.map((rec, i) => (
                  <li key={i}>{rec}</li>
                ))}
              </ul>
            )}
          </div>
        </ExpandableDetails>
      )}

      <FollowUpChips prompts={block.follow_ups} onSendPrompt={onSendPrompt} />
    </RichResponseShell>
  );
}

export default SystemHealthCard;
