import * as React from "react";
import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";

import type { WorkerActivityItem } from "@/types/nexus";

type StageState = "complete" | "active" | "upcoming" | "unreported";
type Stage = {
  id: string;
  label: string;
  detail: string;
  runtimeState: string;
};

const INTEL_STAGES: Stage[] = [
  {
    id: "preflight",
    label: "Preflight",
    detail: "Resource and crawl guards run before source work begins.",
    runtimeState: "preflight",
  },
  {
    id: "crawling",
    label: "Fetch feeds",
    detail: "Configured sources are fetched, parsed, and deduplicated.",
    runtimeState: "crawling",
  },
  {
    id: "synthesizing",
    label: "Extract evidence",
    detail: "New or changed sources are extracted and checked for evidence.",
    runtimeState: "synthesizing",
  },
  {
    id: "consolidating",
    label: "Persist and index",
    detail: "Validated nodes are written and eligible records are indexed.",
    runtimeState: "consolidating",
  },
];

const nodePositions = [
  { x: 0, y: 30 },
  { x: 255, y: 30 },
  { x: 510, y: 30 },
  { x: 765, y: 30 },
];

function statusFor(stageIndex: number, activeIndex: number | null, running: boolean): StageState {
  if (!running || activeIndex === null) return "unreported";
  if (stageIndex < activeIndex) return "complete";
  if (stageIndex === activeIndex) return "active";
  return "upcoming";
}

function stageLabel(state: StageState): string {
  if (state === "complete") return "Completed";
  if (state === "active") return "Running";
  if (state === "upcoming") return "Next";
  return "Not reported";
}

function stageStyle(state: StageState): React.CSSProperties {
  const base: React.CSSProperties = {
    minWidth: 195,
    borderRadius: 8,
    border: "1px solid var(--border-default)",
    background: "var(--surface-2)",
    color: "var(--text-primary)",
    padding: "11px 13px",
    fontSize: 12,
    lineHeight: 1.45,
    boxShadow: "0 6px 16px rgba(0,0,0,.18)",
  };
  if (state === "complete") return { ...base, borderColor: "var(--status-success)", background: "var(--status-success-bg)" };
  if (state === "active") return { ...base, borderColor: "var(--accent-soft)", background: "var(--accent-muted)" };
  if (state === "upcoming") return { ...base, background: "var(--surface-1)" };
  return { ...base, borderStyle: "dashed", background: "var(--bg-base)", color: "var(--text-secondary)" };
}

export function WorkerWorkflowCanvas({ worker }: { worker: WorkerActivityItem }) {
  const [selectedStageId, setSelectedStageId] = React.useState<string>(INTEL_STAGES[0].id);
  const currentStage = (worker.stage || "").toLowerCase();
  const activeIndex = INTEL_STAGES.findIndex((stage) => stage.runtimeState === currentStage);
  const actualIndex = activeIndex >= 0 ? activeIndex : null;
  const isRunning = worker.status === "running";
  const selectedStage = INTEL_STAGES.find((stage) => stage.id === selectedStageId) ?? INTEL_STAGES[0];
  const selectedIndex = INTEL_STAGES.findIndex((stage) => stage.id === selectedStage.id);
  const selectedState = statusFor(selectedIndex, actualIndex, isRunning);

  const nodes = React.useMemo<Node[]>(() =>
    INTEL_STAGES.map((stage, index) => {
      const state = statusFor(index, actualIndex, isRunning);
      return {
        id: stage.id,
        position: nodePositions[index],
        data: { label: `${stage.label}\n${stageLabel(state)}` },
        style: stageStyle(state),
        selectable: true,
        draggable: false,
      };
    }), [actualIndex, isRunning]);

  const edges = React.useMemo<Edge[]>(() =>
    INTEL_STAGES.slice(0, -1).map((stage, index) => {
      const targetState = statusFor(index + 1, actualIndex, isRunning);
      return {
        id: `${stage.id}-${INTEL_STAGES[index + 1].id}`,
        source: stage.id,
        target: INTEL_STAGES[index + 1].id,
        type: "smoothstep",
        animated: targetState === "active",
        markerEnd: { type: MarkerType.ArrowClosed, color: targetState === "active" ? "var(--accent-soft)" : "var(--text-muted)" },
        style: { stroke: targetState === "active" ? "var(--accent-soft)" : "var(--border-strong)", strokeWidth: targetState === "active" ? 2 : 1.25 },
      };
    }), [actualIndex, isRunning]);

  return (
    <div className="mt-4">
      <div className="worker-flow hidden h-[218px] overflow-hidden rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] md:block" aria-label="Intel feed execution workflow">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          fitView
          fitViewOptions={{ padding: 0.18 }}
          minZoom={0.45}
          maxZoom={1.4}
          nodesConnectable={false}
          nodesDraggable={false}
          elementsSelectable
          onNodeClick={(_event, node) => setSelectedStageId(node.id)}
          proOptions={{ hideAttribution: false }}
        >
          <Background color="var(--border-subtle)" gap={24} size={1} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>

      <ol className="divide-y divide-[var(--border-subtle)] rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] md:hidden">
        {INTEL_STAGES.map((stage, index) => {
          const state = statusFor(index, actualIndex, isRunning);
          return (
            <li key={stage.id} className="flex items-start gap-3 px-3 py-2.5">
              <span className={`mt-0.5 grid size-5 shrink-0 place-items-center rounded-full border text-[10px] ${state === "active" ? "border-[var(--accent-soft)] text-[var(--accent-soft)]" : state === "complete" ? "border-[var(--status-success)] text-[var(--status-success)]" : "border-[var(--border-default)] text-[var(--text-muted)]"}`}>
                {index + 1}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block text-xs font-medium text-[var(--text-primary)]">{stage.label}</span>
                <span className="block text-[11px] text-[var(--text-secondary)]">{stage.detail}</span>
              </span>
              <span className="text-[10px] text-[var(--text-muted)]">{stageLabel(state)}</span>
            </li>
          );
        })}
      </ol>

      <div className="mt-3 grid gap-2 rounded-md border border-[var(--border-subtle)] bg-[var(--surface-2)] px-3 py-2.5 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
        <div>
          <p className="text-xs font-medium text-[var(--text-primary)]">{selectedStage.label}</p>
          <p className="mt-0.5 text-xs text-[var(--text-secondary)]">{selectedStage.detail}</p>
        </div>
        <span className="text-xs text-[var(--text-muted)]">{stageLabel(selectedState)}{selectedState === "active" && worker.activity ? ` · ${worker.activity}` : ""}</span>
      </div>
      <p className="mt-2 text-[11px] text-[var(--text-muted)]">Some internal substeps do not publish runtime events yet, so they remain unreported.</p>
    </div>
  );
}
