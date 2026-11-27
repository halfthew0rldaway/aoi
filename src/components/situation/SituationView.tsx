import * as React from "react";
import { RefreshCw } from "lucide-react";

import { CampusCommutePanel } from "@/components/situation/CampusCommutePanel";
import { NodeInspectorDrawer } from "@/components/situation/NodeInspectorDrawer";
import { PocketDockPanel } from "@/components/situation/PocketDockPanel";
import { TelemetryStrip } from "@/components/situation/TelemetryStrip";
import type {
  NodeInfo,
  PocketDockTask,
  PulseData,
  SentinelReport,
} from "@/types/nexus";

export interface SituationViewProps {
  pulse: PulseData | null;
  nodes: NodeInfo[];
  sentinel: SentinelReport | null;
  tasks: PocketDockTask[];
  selectedNodeName: string | null;
  onSelectNode: (name: string) => void;
  onCloseNode: () => void;
  onRefreshAll: () => void;
  onAuthRequired: () => void;
}

export function SituationView({
  pulse,
  nodes,
  sentinel,
  tasks,
  selectedNodeName,
  onSelectNode,
  onCloseNode,
  onRefreshAll,
  onAuthRequired,
}: SituationViewProps) {
  const [localTasks, setLocalTasks] = React.useState<PocketDockTask[]>(tasks);

  React.useEffect(() => {
    setLocalTasks(tasks);
  }, [tasks]);

  const selectedNode = React.useMemo(
    () =>
      selectedNodeName
        ? (nodes.find((node) => node.name === selectedNodeName) ?? null)
        : null,
    [nodes, selectedNodeName],
  );

  const hasFedoraNode = React.useMemo(
    () => nodes.some((node) => node.name === "fedora"),
    [nodes],
  );

  return (
    <div className="mx-auto flex w-full max-w-[1600px] flex-col gap-5 p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 space-y-0.5">
          <h1 className="heading-page text-[var(--text-primary)]">
            Situation HUD
          </h1>
          <p className="text-[13px] text-[var(--text-secondary)]">
            Live telemetry, tailnet health, and active daily priorities.
          </p>
        </div>

        <button
          type="button"
          onClick={onRefreshAll}
          className="inline-flex h-9 items-center gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3 text-[13px] font-medium text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:bg-[var(--surface-2)] hover:text-[var(--text-primary)]"
        >
          <RefreshCw className="size-4" strokeWidth={1.5} />
          <span>Refresh</span>
        </button>
      </div>

      <TelemetryStrip
        pulse={pulse}
        nodes={nodes}
        sentinel={sentinel}
        onSelectNode={onSelectNode}
      />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:items-stretch">
        <div className="min-w-0 xl:col-span-8">
          <CampusCommutePanel
            pulse={pulse}
            onRefresh={onRefreshAll}
            onSyncCampus={
              hasFedoraNode ? () => onSelectNode("fedora") : undefined
            }
          />
        </div>
        <div className="min-w-0 xl:col-span-4">
          <PocketDockPanel
            tasks={localTasks}
            onTasksUpdated={(nextTasks) => setLocalTasks(nextTasks)}
            onRefresh={onRefreshAll}
            onAuthRequired={onAuthRequired}
          />
        </div>
      </div>

      <NodeInspectorDrawer
        node={selectedNode}
        sentinel={sentinel}
        onClose={onCloseNode}
        onActionResult={() => onRefreshAll()}
        onAuthRequired={onAuthRequired}
      />
    </div>
  );
}

export default SituationView;
