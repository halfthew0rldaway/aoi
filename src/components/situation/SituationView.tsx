import * as React from "react";
import { Activity, ArrowUpRight, Calendar, Compass, Layers, Radar, RefreshCw, Sliders } from "lucide-react";

import { ActivityCityCard } from "@/components/situation/ActivityCityCard";
import { CampusCommutePanel } from "@/components/situation/CampusCommutePanel";
import { NodeInspectorDrawer } from "@/components/situation/NodeInspectorDrawer";
import { ComputeMeshPanel } from "@/components/situation/ComputeMeshPanel";
import { OpsStudioPanel } from "@/components/situation/OpsStudioPanel";
import { PersonalOSPanel } from "@/components/situation/PersonalOSPanel";
import { PocketDockPanel } from "@/components/situation/PocketDockPanel";
import { TelemetryChartsGrid } from "@/components/situation/TelemetryChartsGrid";
import { TelemetryStrip } from "@/components/situation/TelemetryStrip";
import { WorkerActivityPanel } from "@/components/situation/WorkerActivityPanel";

const LazyAdvancedCalendarView = React.lazy(
  () => import("@/components/situation/AdvancedCalendarView"),
);
import { AnimatedTabs } from "@/components/ui/animated-tabs";
import { Badge } from "@/components/ui/badge";
import { EditorialPageHeader } from "@/components/ui/editorial-header";
import {
  useIntelOperations,
  type IntelOperationsController,
} from "@/hooks/useIntelOperations";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  LiveTelemetryResponse,
  MemoryGraphData,
  NodeInfo,
  PocketDockTask,
  PulseData,
  RadarSyncResponse,
  SentinelReport,
  WorkerActivityDay,
} from "@/types/nexus";

export interface SituationViewProps {
  calendarTarget?: import("@/types/nexus").CalendarReferenceTarget;
  pulse: PulseData | null;
  nodes: NodeInfo[];
  sentinel: SentinelReport | null;
  tasks: PocketDockTask[];
  graphData?: MemoryGraphData | null;
  intelOps?: IntelOperationsController;
  selectedNodeName: string | null;
  onSelectNode: (name: string) => void;
  onCloseNode: () => void;
  onRefreshAll: () => void;
  onAuthRequired: () => void;
  onOpenIntel?: () => void;
  onAskFriday?: import("@/types/nexus").AskFriday;
}

const IS_JSDOM =
  typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent);

export function SituationView({
  calendarTarget,
  pulse,
  nodes,
  sentinel,
  tasks,
  graphData = null,
  intelOps,
  selectedNodeName,
  onSelectNode,
  onCloseNode,
  onRefreshAll,
  onAuthRequired,
  onOpenIntel,
  onAskFriday,
}: SituationViewProps) {
  const [localTasks, setLocalTasks] = React.useState<PocketDockTask[]>(tasks);
  const [liveTelemetry, setLiveTelemetry] =
    React.useState<LiveTelemetryResponse | null>(null);
  const [telemetryError, setTelemetryError] = React.useState<string | null>(
    null,
  );
  const [pollingEnabled, setPollingEnabled] = React.useState<boolean>(
    !IS_JSDOM,
  );
  const [radarData, setRadarData] = React.useState<RadarSyncResponse | null>(
    null,
  );
  const [radarSyncing, setRadarSyncing] = React.useState(false);
  const [healingDoctor, setHealingDoctor] = React.useState(false);
  const [sectionTab, setSectionTab] = React.useState<"overview" | "personal" | "workers" | "ops">(
    calendarTarget ? "workers" : "overview",
  );
  const [commandTab, setCommandTab] = React.useState<"workers" | "calendar">(calendarTarget ? "calendar" : "workers");
  React.useEffect(() => {
    if (calendarTarget) {
      setSectionTab("workers");
      setCommandTab("calendar");
    }
  }, [calendarTarget]);
  const [runningWorkerJobId, setRunningWorkerJobId] = React.useState<string | null>(null);
  const [activityDays, setActivityDays] = React.useState<WorkerActivityDay[]>([]);
  const autoSyncedRef = React.useRef(false);

  const handleWorkerSnapshot = React.useCallback((snap: { activity_days?: WorkerActivityDay[] }) => {
    if (Array.isArray(snap.activity_days)) {
      setActivityDays(snap.activity_days);
    }
  }, []);

  const handleRunWorkerJob = React.useCallback(
    async (jobId: string) => {
      setRunningWorkerJobId(jobId);
      try {
        await nexusApi.runAutomation(jobId);
        onRefreshAll();
      } catch (error) {
        if (error instanceof ApiAuthError) {
          onAuthRequired();
        }
      } finally {
        setRunningWorkerJobId(null);
      }
    },
    [onAuthRequired, onRefreshAll],
  );

  const fallbackIntelOps = useIntelOperations({
    enabled: !intelOps,
    onRefreshAll,
    onAuthRequired,
  });
  const effectiveIntel = intelOps ?? fallbackIntelOps;
  const { loadIntelStatus } = effectiveIntel;

  React.useEffect(() => {
    setLocalTasks(tasks);
  }, [tasks]);

  const sampleTelemetry = React.useCallback(async (force = false) => {
    try {
      const snap = await nexusApi.fetchLiveTelemetry(force);
      setLiveTelemetry(snap);
      setTelemetryError(null);
    } catch (error) {
      setTelemetryError(
        error instanceof Error ? error.message : "Failed to sample telemetry",
      );
    }
  }, []);

  const handleSyncRadar = React.useCallback(async () => {
    setRadarSyncing(true);
    try {
      const synced = await nexusApi.syncRadar();
      setRadarData(synced);
      void loadIntelStatus();
    } catch (error) {
      if (error instanceof ApiAuthError) {
        onAuthRequired();
      }
    } finally {
      setRadarSyncing(false);
    }
  }, [loadIntelStatus, onAuthRequired]);

  const [campusSyncBusy, setCampusSyncBusy] = React.useState(false);
  const [campusSyncFeedback, setCampusSyncFeedback] = React.useState<string | null>(null);
  const changeCampusSync = async (cancel: boolean) => {
    setCampusSyncBusy(true);
    try {
      if (cancel) {
        const result = await nexusApi.cancelCampusSync();
        setCampusSyncFeedback(result.cancelled ? "KULON sync cancelled." : "No KULON sync is pending.");
      } else {
        const result = await nexusApi.queueCampusSync();
        setCampusSyncFeedback(result.deduped
          ? "A KULON sync is already pending. See Worker Activity for progress."
          : "KULON sync queued. It will run when an authorized campus worker is ready.");
      }
    } catch (error) {
      if (error instanceof ApiAuthError) onAuthRequired();
      else setCampusSyncFeedback(error instanceof Error ? error.message : "KULON sync request failed.");
    } finally {
      setCampusSyncBusy(false);
    }
  };

  const handleHealDoctor = React.useCallback(async () => {
    setHealingDoctor(true);
    try {
      const report = await nexusApi.healDoctor();
      setRadarData((prev) => ({
        gaming: prev?.gaming ?? null,
        github: prev?.github ?? null,
        campus: prev?.campus ?? null,
        doctor: report,
        errors: prev?.errors ?? {},
        synced_at: prev?.synced_at ?? report.timestamp,
      }));
      onRefreshAll();
    } catch (error) {
      if (error instanceof ApiAuthError) {
        onAuthRequired();
      }
    } finally {
      setHealingDoctor(false);
    }
  }, [onAuthRequired, onRefreshAll]);

  // Initial telemetry + radar status
  React.useEffect(() => {
    if (IS_JSDOM) {
      return;
    }
    let cancelled = false;
    void sampleTelemetry(false);

    void (async () => {
      try {
        const cached = await nexusApi.fetchRadarStatus();
        if (cancelled) return;
        setRadarData(cached);
        if (!cached.synced_at && !autoSyncedRef.current) {
          autoSyncedRef.current = true;
          setRadarSyncing(true);
          try {
            const synced = await nexusApi.syncRadar();
            if (!cancelled) {
              setRadarData(synced);
            }
          } catch {
            // Keep clean empty states on offline / auth failure
          } finally {
            if (!cancelled) {
              setRadarSyncing(false);
            }
          }
        }
      } catch {
        // Offline / snapshot standalone safety
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [sampleTelemetry]);

  // 8-second real-time host telemetry polling interval when active
  React.useEffect(() => {
    if (!pollingEnabled || IS_JSDOM) {
      return;
    }
    const id = window.setInterval(() => {
      void sampleTelemetry(false);
    }, 8000);
    return () => window.clearInterval(id);
  }, [pollingEnabled, sampleTelemetry]);

  const effectiveNodes = React.useMemo(
    () => (liveTelemetry?.nodes?.length ? liveTelemetry.nodes : nodes),
    [liveTelemetry?.nodes, nodes],
  );

  const effectivePulse: PulseData | null = React.useMemo(() => {
    if (!pulse) return null;
    return {
      ...pulse,
      campus: pulse.campus ?? radarData?.campus ?? null,
      gaming: radarData?.gaming ?? pulse.gaming,
      github: radarData?.github ?? pulse.github,
    };
  }, [pulse, radarData]);

  const selectedNode = React.useMemo(
    () =>
      selectedNodeName
        ? (effectiveNodes.find((node) => node.name === selectedNodeName) ??
          null)
        : null,
    [effectiveNodes, selectedNodeName],
  );

  const onlineNodesCount = effectiveNodes.filter((n) => n.online).length;
  const openTasksCount = localTasks.filter((t) => t.statusName !== "DONE").length;

  return (
    <div className="aoi-page-shell bg-[var(--bg-base)]">
      <EditorialPageHeader
        eyebrow="AOI COMMAND · SITUATIONAL AWARENESS"
        title="Situation HUD"
        subtitle="Live host telemetry, Tailnet mesh latency, autonomous intel crawlers, Personal OS, and daily priorities."
        meta={
          <>
            <span className="font-mono-tabular">
              {onlineNodesCount}/{effectiveNodes.length} nodes online
            </span>
            <span aria-hidden="true">·</span>
            <span className="font-mono-tabular">
              {openTasksCount} open PocketDock tasks
            </span>
            {radarData?.synced_at && (
              <>
                <span aria-hidden="true">·</span>
                <span className="font-mono-tabular">
                  Radar synced {radarData.synced_at.slice(11, 16) || radarData.synced_at}
                </span>
              </>
            )}
          </>
        }
        actions={
          <>
            <button
              type="button"
              onClick={() => void handleSyncRadar()}
              disabled={radarSyncing}
              className="aoi-btn-primary disabled:opacity-50"
            >
              <Radar
                className={radarSyncing ? "size-4 animate-spin text-[var(--accent-soft)]" : "size-4 text-[var(--accent-soft)]"}
                strokeWidth={1.6}
              />
              <span>{radarSyncing ? "Syncing Radar..." : "Sync Radar"}</span>
            </button>

            <button
              type="button"
              onClick={() => {
                void sampleTelemetry(true);
                void loadIntelStatus();
                onRefreshAll();
              }}
              className="aoi-btn-secondary"
            >
              <RefreshCw className="size-4" strokeWidth={1.5} />
              <span>Refresh</span>
            </button>
          </>
        }
      />

      <AnimatedTabs
        ariaLabel="Situation HUD sections"
        layoutId="situation-section-tab"
        variant="underline"
        value={sectionTab}
        onChange={setSectionTab}
        items={[
          { id: "overview", label: "Telemetry & Pulse", icon: Activity },
          { id: "personal", label: "Personal OS", icon: Compass },
          { id: "workers", label: "Workers & Calendar", icon: Calendar },
          { id: "ops", label: "Ops, Mesh & Campus", icon: Sliders },
        ]}
      />

      {sectionTab === "overview" && (
        <div className="space-y-5">
          <TelemetryStrip
            pulse={effectivePulse}
            nodes={effectiveNodes}
            sentinel={sentinel}
            liveTelemetry={liveTelemetry}
            radarSyncing={radarSyncing}
            onSelectNode={onSelectNode}
            onSyncRadar={() => void handleSyncRadar()}
          />

          <TelemetryChartsGrid
            liveTelemetry={liveTelemetry}
            telemetryError={telemetryError}
            pollingEnabled={pollingEnabled}
            onTogglePolling={() => setPollingEnabled((prev) => !prev)}
            onSampleNow={() => void sampleTelemetry(true)}
            graphData={graphData}
            nodes={effectiveNodes}
            pulse={effectivePulse}
            doctor={radarData?.doctor ?? null}
            radarSyncing={radarSyncing}
            healingDoctor={healingDoctor}
            onSyncRadar={() => void handleSyncRadar()}
            onHealDoctor={() => void handleHealDoctor()}
          />

          {/* Balanced 12-Col Row: Activity City + PocketDock Tasks */}
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 xl:items-stretch">
            <div className="min-w-0 xl:col-span-7">
              <ActivityCityCard
                days={activityDays}
                title="Daily Activity City"
                subtitle="One day. One building. Recorded daily research, knowledge, and automation cadence."
              />
            </div>
            <div className="min-w-0 xl:col-span-5">
              <PocketDockPanel
                tasks={localTasks}
                onTasksUpdated={(nextTasks) => setLocalTasks(nextTasks)}
                onRefresh={onRefreshAll}
                onAuthRequired={onAuthRequired}
              />
            </div>
          </div>

          {/* Compact Autonomous Intel Strip */}
          <section
            aria-label="Autonomous Intel Summary"
            className="surface-card flex flex-wrap items-center justify-between gap-3 px-4 py-3"
          >
            <div className="flex min-w-0 flex-wrap items-center gap-2.5">
              <Layers className="size-4 shrink-0 text-[var(--editorial-warm)]" strokeWidth={1.5} />
              <span className="font-display text-[13px] font-medium text-[var(--text-primary)]">
                Autonomous Intel Engine
              </span>
              <Badge variant={effectiveIntel.intelCrawling ? "accent" : "neutral"}>
                {effectiveIntel.intelCrawling
                  ? `Learning · ${effectiveIntel.intelStatus?.progress.percent ?? 0}%`
                  : `${effectiveIntel.intelStatus?.nodes_total ?? effectiveIntel.intelStatus?.nodes.length ?? 0} nodes`}
              </Badge>
              <span className="truncate font-mono-tabular text-xs text-[var(--text-muted)]">
                {effectiveIntel.intelStatus?.progress.stage || "Guarded background research & briefings ready"}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void effectiveIntel.triggerCrawl()}
                disabled={
                  effectiveIntel.intelCrawling ||
                  effectiveIntel.intelStatus?.guard.allow_crawl === false
                }
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-xs font-medium text-[var(--text-secondary)] transition-colors hover:border-[var(--border-default)] hover:text-[var(--text-primary)] disabled:opacity-45"
              >
                <RefreshCw
                  className={
                    effectiveIntel.intelCrawling ? "size-3 animate-spin" : "size-3"
                  }
                  strokeWidth={1.5}
                />
                <span>
                  {effectiveIntel.intelCrawling ? "Learning..." : "Crawl Now"}
                </span>
              </button>

              {onOpenIntel && (
                <button
                  type="button"
                  onClick={onOpenIntel}
                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-[var(--accent-signal)]/40 bg-[var(--accent-signal)]/10 px-3 text-xs font-medium text-[var(--accent-soft)] transition-colors hover:bg-[var(--accent-signal)]/20"
                >
                  <span>Open Intel Feed</span>
                  <ArrowUpRight className="size-3.5" strokeWidth={1.5} />
                </button>
              )}
            </div>
          </section>
        </div>
      )}

      {sectionTab === "personal" && (
        <div className="space-y-4">
          <PersonalOSPanel onAuthRequired={onAuthRequired} onAskFriday={onAskFriday} />
        </div>
      )}

      {sectionTab === "workers" && (
        <section aria-label="Living Workers and Calendar" className="surface-card space-y-4 p-4 sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-subtle)] pb-3">
            <AnimatedTabs
              ariaLabel="Dashboard command center"
              layoutId="situation-worker-calendar-tab"
              value={commandTab}
              onChange={setCommandTab}
              items={[
                { id: "workers", label: "Workers & Pipeline", icon: Activity },
                { id: "calendar", label: "Interactive Calendar", icon: Calendar },
              ]}
            />
            <span className="font-mono text-[11px] text-[var(--text-muted)]">
              {commandTab === "workers"
                ? "Live worker progress & execution pipeline"
                : "FullCalendar · PocketDock tasks · Google Calendar sync"}
            </span>
          </div>

          {commandTab === "workers" ? (
            <WorkerActivityPanel
              showActivityCity={false}
              onSnapshotLoaded={handleWorkerSnapshot}
              onAuthRequired={onAuthRequired}
              onRunAutomation={(jobId) => void handleRunWorkerJob(jobId)}
              runningJobId={runningWorkerJobId}
            />
          ) : (
            <React.Suspense
              fallback={
                <div className="flex min-h-64 items-center justify-center text-xs text-[var(--text-muted)]">
                  Loading interactive calendar…
                </div>
              }
            >
              <LazyAdvancedCalendarView onAuthRequired={onAuthRequired} referenceTarget={calendarTarget} />
            </React.Suspense>
          )}
        </section>
      )}

      {sectionTab === "ops" && (
        <div className="space-y-4">
          <OpsStudioPanel
            onAuthRequired={onAuthRequired}
            onRefreshAll={onRefreshAll}
            onAskFriday={onAskFriday}
          />

          <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
            <div className="min-w-0 xl:col-span-6">
              <ComputeMeshPanel onAuthRequired={onAuthRequired} />
            </div>
            <div className="min-w-0 xl:col-span-6">
              <CampusCommutePanel
                pulse={effectivePulse}
                radarSyncing={radarSyncing}
                campusError={radarData?.errors?.campus ?? null}
                onRefresh={onRefreshAll}
                onSyncRadar={() => void handleSyncRadar()}
                onSyncCampus={() => void changeCampusSync(false)}
                onCancelCampus={() => void changeCampusSync(true)}
                onAskFriday={onAskFriday}
                syncFeedback={campusSyncFeedback}
                campusSyncBusy={campusSyncBusy}
              />
            </div>
          </div>
        </div>
      )}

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
