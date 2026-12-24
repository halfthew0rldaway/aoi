import * as React from "react";
import { Activity, ArrowUpRight, Calendar, Compass, Layers, Radar, RefreshCw, Sliders } from "lucide-react";

import { ActivityCityCard } from "@/components/situation/ActivityCityCard";
import { DesktopCompanionCard } from "@/components/situation/DesktopCompanionCard";
import { LivingOSPanel } from "@/components/situation/LivingOSPanel";
import { CampusCommutePanel } from "@/components/situation/CampusCommutePanel";
import { NodeInspectorDrawer } from "@/components/situation/NodeInspectorDrawer";
import { ComputeMeshPanel } from "@/components/situation/ComputeMeshPanel";
import { OpsStudioPanel } from "@/components/situation/OpsStudioPanel";
import { PersonalOSPanel } from "@/components/situation/PersonalOSPanel";
import { PocketDockPanel } from "@/components/situation/PocketDockPanel";
import { TelemetryChartsGrid } from "@/components/situation/TelemetryChartsGrid";
import { WorkerActivityPanel } from "@/components/situation/WorkerActivityPanel";

const LazyAdvancedCalendarView = React.lazy(
  () => import("@/components/situation/AdvancedCalendarView"),
);
import { AnimatedTabs } from "@/components/ui/animated-tabs";
import { Badge } from "@/components/ui/badge";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { EditorialPageHeader } from "@/components/ui/editorial-header";
import { EditorialSection } from "@/components/ui/editorial-section";
import { KeyValueStrip } from "@/components/ui/key-value-strip";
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
  const primaryNode = effectiveNodes.find((n) => n.online) ?? effectiveNodes[0] ?? null;
  const alertCount = sentinel?.alerts?.length ?? 0;

  const fleetColumns: DataTableColumn<NodeInfo>[] = React.useMemo(
    () => [
      {
        key: "name",
        header: "Node",
        sortValue: (n) => n.name,
        render: (n) => (
          <div className="flex items-center gap-2">
            <span
              className={
                n.online
                  ? "size-1.5 shrink-0 rounded-full bg-emerald-400"
                  : "size-1.5 shrink-0 rounded-full bg-rose-400"
              }
            />
            <span className="font-mono text-xs font-medium text-[var(--text-primary)]">
              {n.name}
            </span>
          </div>
        ),
      },
      {
        key: "role",
        header: "Role",
        sortValue: (n) => n.role ?? "",
        render: (n) => (
          <span className="text-xs text-[var(--text-secondary)]">{n.role || "Peer"}</span>
        ),
      },
      {
        key: "ip",
        header: "Tailscale IP",
        sortValue: (n) => n.ip ?? "",
        render: (n) => (
          <span className="font-mono text-xs tabular-nums text-[var(--text-muted)]">
            {n.ip || "—"}
          </span>
        ),
      },
      {
        key: "os",
        header: "OS",
        sortValue: (n) => n.os ?? "",
        render: (n) => (
          <span className="font-mono text-[11px] uppercase text-[var(--text-muted)]">
            {n.os || "—"}
          </span>
        ),
      },
      {
        key: "latency",
        header: "Latency",
        align: "right",
        numeric: true,
        sortValue: (n) => (typeof n.latency_ms === "number" ? n.latency_ms : 9999),
        render: (n) => (
          <span className="font-mono text-xs tabular-nums text-[var(--text-primary)]">
            {typeof n.latency_ms === "number" ? `${n.latency_ms} ms` : "—"}
          </span>
        ),
      },
    ],
    [],
  );

  return (
    <div className="aoi-page-shell">
      <EditorialPageHeader
        tone="mustard"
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
        <div className="space-y-8">
          {/* Unboxed Borderless Editorial Telemetry Strip */}
          <KeyValueStrip
            items={[
              {
                label: "Core Mood",
                value: effectivePulse?.mood?.intelligence_index?.split(" ")[0] || "Lv.206",
                detail: effectivePulse?.mood?.mood_name || "Focused Sentinel",
                tone: "accent",
              },
              {
                label: "Tailnet Mesh",
                value: `${onlineNodesCount}/${effectiveNodes.length}`,
                detail: primaryNode ? `Primary ${primaryNode.name} · ${primaryNode.latency_ms ?? "—"}ms` : "No peers",
                tone: onlineNodesCount === effectiveNodes.length && effectiveNodes.length > 0 ? "success" : "warning",
              },
              {
                label: "Sentinel",
                value: alertCount === 0 ? "0 alerts" : `${alertCount} alerts`,
                detail: sentinel?.listening_ports?.length ? `${sentinel.listening_ports.length} ports guarded` : "Nominal",
                tone: alertCount === 0 ? "success" : "danger",
              },
              {
                label: "Protocol & Host",
                value: effectivePulse?.protocol?.mode ? effectivePulse.protocol.mode.toUpperCase() : "NORMAL",
                detail: effectivePulse?.protocol?.title || "Standard Ops",
              },
              {
                label: "PocketDock",
                value: `${openTasksCount} open`,
                detail: `${localTasks.length} total tasks`,
                tone: openTasksCount > 0 ? "accent" : "default",
              },
            ]}
          />

          {/* 01 — Live Host Telemetry & Diagnostics */}
          <EditorialSection
            index="01"
            title="Live Host Telemetry & Diagnostics"
            subtitle="Real-time compute stream, Hermes neural memory distribution, and system doctor probe"
          >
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
          </EditorialSection>

          {/* Balanced Asymmetric 7/5 Swiss Grid — ZERO empty void, ZERO duplicate card headers */}
          <div className="aoi-grid-12">
            {/* Left 7-Col Stream: Tailnet Fleet + Daily Activity City */}
            <div className="min-w-0 space-y-8 lg:col-span-7">
              <EditorialSection
                index="02"
                title="Tailnet Fleet"
                subtitle="Click any peer to open the live Node Inspector & remote actions"
                actions={
                  <span className="font-mono text-[11px] tabular-nums text-[var(--text-muted)]">
                    {onlineNodesCount}/{effectiveNodes.length} online
                  </span>
                }
              >
                <DataTable
                  columns={fleetColumns}
                  rows={effectiveNodes}
                  rowKey={(n) => n.name}
                  ariaLabel="Tailnet fleet nodes"
                  onRowClick={(n) => onSelectNode(n.name)}
                  emptyMessage="No Tailnet peers discovered yet."
                  footer={
                    <div className="flex w-full items-center justify-between gap-4 text-[11px] text-[var(--text-muted)]">
                      <span>Mesh latency sampled over WireGuard Tailnet</span>
                      {primaryNode && (
                        <button
                          type="button"
                          onClick={() => onSelectNode(primaryNode.name)}
                          className="shrink-0 font-mono text-[var(--accent-soft)] hover:underline"
                        >
                          Inspect {primaryNode.name} →
                        </button>
                      )}
                    </div>
                  }
                />
              </EditorialSection>

              <EditorialSection
                index="03"
                title="Living Personal OS & Activity City"
                subtitle="Event Fabric, Focus sessions, verified Activity City, Momentum, Knowledge Connections & Weekly Receipts."
              >
                <LivingOSPanel />
                <div className="mt-4">
                  <ActivityCityCard
                    embedded
                    days={activityDays}
                    title="Daily Worker & System Cadence"
                    subtitle="Background research, knowledge, and automation cadence."
                  />
                </div>
              </EditorialSection>
            </div>

            {/* Right 5-Col Rail: PocketDock Tasks + Autonomous Intel */}
            <aside className="min-w-0 space-y-8 lg:col-span-5 lg:border-l lg:border-[var(--border-subtle)] lg:pl-6">
              <EditorialSection
                index="04"
                title="PocketDock Tasks"
                subtitle="Canonical task queue synchronized with Friday Personal OS"
                actions={
                  <Badge variant="neutral" className="font-mono-tabular">
                    {openTasksCount} open / {localTasks.length}
                  </Badge>
                }
              >
                <PocketDockPanel
                  embedded
                  tasks={localTasks}
                  onTasksUpdated={(nextTasks) => setLocalTasks(nextTasks)}
                  onRefresh={onRefreshAll}
                  onAuthRequired={onAuthRequired}
                />
              </EditorialSection>

              <EditorialSection
                index="05"
                title="Autonomous Intel"
                subtitle="Background crawler & 12-hour digest readiness"
                actions={
                  <Badge variant={effectiveIntel.intelCrawling ? "accent" : "neutral"}>
                    {effectiveIntel.intelCrawling
                      ? `Learning · ${effectiveIntel.intelStatus?.progress.percent ?? 0}%`
                      : `${effectiveIntel.intelStatus?.nodes_total ?? effectiveIntel.intelStatus?.nodes.length ?? 0} nodes`}
                  </Badge>
                }
              >
                <section aria-label="Autonomous Intel Summary" className="space-y-4">
                  <div className="flex items-start gap-2.5">
                    <Layers className="mt-0.5 size-4 shrink-0 text-[var(--editorial-warm)]" strokeWidth={1.5} />
                    <div className="min-w-0 space-y-1">
                      <div className="font-display text-xs font-medium text-[var(--text-primary)]">
                        Autonomous Intel Engine
                      </div>
                      <p className="font-mono-tabular text-xs text-[var(--text-muted)]">
                        {effectiveIntel.intelStatus?.progress.stage || "Guarded background research & briefings ready"}
                      </p>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-3">
                    <button
                      type="button"
                      onClick={() => void effectiveIntel.triggerCrawl()}
                      disabled={
                        effectiveIntel.intelCrawling ||
                        effectiveIntel.intelStatus?.guard.allow_crawl === false
                      }
                      className="aoi-btn-secondary h-8 px-3 text-xs disabled:opacity-45"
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
                        className="aoi-btn-primary h-8 px-3 text-xs"
                      >
                        <span>Open Intel Feed</span>
                        <ArrowUpRight className="size-3.5" strokeWidth={1.5} />
                      </button>
                    )}
                  </div>
                </section>
              </EditorialSection>

              <EditorialSection
                index="06"
                title="Friday Desktop Sync"
                subtitle="Live activity, prayer phase, canonical hydration & shared preferences"
              >
                <DesktopCompanionCard onAuthRequired={onAuthRequired} />
              </EditorialSection>
            </aside>
          </div>
        </div>
      )}

      {sectionTab === "personal" && (
        <div className="space-y-4">
          <PersonalOSPanel
            onAuthRequired={onAuthRequired}
            onAskFriday={onAskFriday}
            onRefreshAll={onRefreshAll}
          />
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
              <LazyAdvancedCalendarView
                onAuthRequired={onAuthRequired}
                referenceTarget={calendarTarget}
                onTasksChanged={onRefreshAll}
              />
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
