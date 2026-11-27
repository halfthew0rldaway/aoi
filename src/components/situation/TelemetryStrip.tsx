import {
  OrbConnecting,
  OrbListening,
  OrbSearching,
  OrbWorking,
} from "@/components/ui/thinking-orb";
import {
  countCacheItems,
  extractCommuteWindow,
} from "@/components/situation/pulse-helpers";
import type { NodeInfo, PulseData, SentinelReport } from "@/types/nexus";

export interface TelemetryStripProps {
  pulse: PulseData | null;
  nodes: NodeInfo[];
  sentinel: SentinelReport | null;
  onSelectNode?: (name: string) => void;
}

export function TelemetryStrip({
  pulse,
  nodes,
  sentinel,
  onSelectNode,
}: TelemetryStripProps) {
  const onlineCount = nodes.filter((node) => node.online).length;
  const totalNodes = nodes.length;
  const alertCount = sentinel?.alerts.length ?? 0;

  const moodName = pulse?.mood?.mood_name ?? "Standby";
  const intelligenceIndex = pulse?.mood?.intelligence_index ?? "—";

  const campusCount = countCacheItems(pulse?.campus ?? null, [
    "tasks",
    "schedule",
    "classes",
    "items",
  ]);
  const repoCount = countCacheItems(pulse?.github ?? null, [
    "repos",
    "items",
    "trending",
  ]);
  const hasAnyRadarCache = campusCount !== null || repoCount !== null;
  const radarPrimary = hasAnyRadarCache
    ? `kulon ${campusCount ?? 0} · ghradar ${repoCount ?? 0}`
    : "Awaiting VPS cache";
  const radarSecondary = hasAnyRadarCache
    ? "Live cache synced"
    : "Snapshot runtime offline";

  const protocolMode = pulse?.protocol?.mode ?? "normal";
  const commuteSummary = extractCommuteWindow(pulse?.profile ?? null);

  return (
    <section
      aria-label="System telemetry"
      className="grid grid-cols-1 gap-px overflow-hidden rounded-md border border-white/[0.08] bg-white/[0.08] sm:grid-cols-2 xl:grid-cols-4"
    >
      <div className="flex items-center gap-3.5 bg-[#0e0e12] px-4 py-3">
        <OrbWorking
          size={72}
          surface="dark"
          showCaption={false}
          speed={pulse?.mood ? 1 : 0.45}
          caption="Core Mood"
        />
        <div className="min-w-0 flex-1">
          <h2 className="text-xs font-medium text-[#8e8e93]">Core Mood</h2>
          <p className="truncate text-sm font-medium text-[#ededec]">
            {moodName}
          </p>
          <p className="font-mono-tabular text-xs text-[#8e8e93]">
            Index {intelligenceIndex}
          </p>
        </div>
      </div>

      <div className="flex items-center gap-3.5 bg-[#0e0e12] px-4 py-3">
        <OrbConnecting
          size={72}
          surface="dark"
          showCaption={false}
          speed={onlineCount > 0 ? 1 : 0.35}
          caption="Tailnet Mesh"
        />
        <div className="min-w-0 flex-1">
          <h2 className="text-xs font-medium text-[#8e8e93]">Tailnet Mesh</h2>
          <p className="font-mono-tabular text-sm font-medium text-[#ededec]">
            {onlineCount} / {totalNodes} nodes online
          </p>
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono-tabular text-xs text-[#8e8e93]">
              {alertCount} {alertCount === 1 ? "alert" : "alerts"}
            </span>
            {onSelectNode && nodes[0] && (
              <button
                type="button"
                onClick={() => onSelectNode(nodes[0].name)}
                className="font-mono-tabular text-[11px] text-[#8e8e93] underline-offset-2 transition-colors duration-150 hover:text-[#ededec] hover:underline"
              >
                Inspect {nodes[0].name}
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="flex items-center gap-3.5 bg-[#0e0e12] px-4 py-3">
        <OrbSearching
          size={72}
          surface="dark"
          showCaption={false}
          speed={hasAnyRadarCache ? 1 : 0.5}
          caption="Campus & Repo Radar"
        />
        <div className="min-w-0 flex-1">
          <h2 className="text-xs font-medium text-[#8e8e93]">
            Campus &amp; Repo Radar
          </h2>
          <p className="truncate font-mono-tabular text-sm font-medium text-[#ededec]">
            {radarPrimary}
          </p>
          <p className="truncate text-xs text-[#8e8e93]">{radarSecondary}</p>
        </div>
      </div>

      <div className="flex items-center gap-3.5 bg-[#0e0e12] px-4 py-3">
        <OrbListening
          size={72}
          surface="dark"
          showCaption={false}
          speed={protocolMode === "ghost" ? 0.35 : 0.9}
          caption="Protocol & Commute"
        />
        <div className="min-w-0 flex-1">
          <h2 className="text-xs font-medium text-[#8e8e93]">
            Protocol &amp; Commute
          </h2>
          <p className="font-mono-tabular text-sm font-medium text-[#ededec]">
            {protocolMode}
          </p>
          <p className="truncate text-xs text-[#8e8e93]">{commuteSummary}</p>
        </div>
      </div>
    </section>
  );
}

export default TelemetryStrip;
