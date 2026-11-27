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

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-4 p-4 sm:p-5">
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-base font-medium text-[#ededec]">Situation HUD</h1>
        <button
          type="button"
          onClick={onRefreshAll}
          className="inline-flex h-7 items-center gap-1.5 rounded border border-white/[0.08] bg-[#0e0e12] px-2.5 text-xs text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
        >
          <RefreshCw className="size-3.5" />
          <span>Refresh</span>
        </button>
      </div>

      <TelemetryStrip
        pulse={pulse}
        nodes={nodes}
        sentinel={sentinel}
        onSelectNode={onSelectNode}
      />

      <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-12">
        <div className="xl:col-span-8">
          <CampusCommutePanel pulse={pulse} />
        </div>
        <div className="xl:col-span-4">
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
