import * as React from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  GitCommit,
  Layers,
  RefreshCw,
  Server,
  ShieldCheck,
  X,
} from "lucide-react";

import { AnimatedTabs } from "@/components/ui/animated-tabs";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { EditorialPageHeader } from "@/components/ui/editorial-header";
import { EditorialSection } from "@/components/ui/editorial-section";
import { KeyValueStrip } from "@/components/ui/key-value-strip";
import { ApiAuthError, nexusApi } from "@/lib/api";
import type {
  AwarenessCapabilityItem,
  AwarenessOverviewResponse,
} from "@/types/nexus";

export interface SystemAwarenessViewProps {
  onAuthRequired?: () => void;
}

type AwarenessTab = "overview" | "capabilities" | "changelog" | "architecture";

const STATE_BADGE: Record<AwarenessCapabilityItem["operational_state"], string> = {
  healthy: "border-emerald-500/40 bg-emerald-500/15 text-emerald-700 dark:text-emerald-200",
  authorized: "border-emerald-500/40 bg-emerald-500/15 text-emerald-700 dark:text-emerald-200",
  enabled: "border-sky-500/40 bg-sky-500/15 text-sky-700 dark:text-sky-200",
  configured: "border-indigo-500/40 bg-indigo-500/15 text-indigo-700 dark:text-indigo-200",
  registered: "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]",
  installed: "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]",
  awaiting_approval: "border-amber-500/45 bg-amber-500/15 text-amber-700 dark:text-amber-200",
  degraded: "border-amber-500/45 bg-amber-500/15 text-amber-700 dark:text-amber-200",
  disabled: "border-zinc-500/40 bg-zinc-500/15 text-zinc-600 dark:text-zinc-300",
  unavailable: "border-rose-500/45 bg-rose-500/15 text-rose-700 dark:text-rose-200",
};

export function SystemAwarenessView({ onAuthRequired }: SystemAwarenessViewProps) {
  const [data, setData] = React.useState<AwarenessOverviewResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [syncing, setSyncing] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [tab, setTab] = React.useState<AwarenessTab>("overview");
  const [capFilter, setCapFilter] = React.useState<string>("all");
  const [capPage, setCapPage] = React.useState(1);
  const [chgFilter, setChgFilter] = React.useState<string>("all");
  const [chgPage, setChgPage] = React.useState(1);

  const CAP_PAGE_SIZE = 6;
  const CHG_PAGE_SIZE = 8;

  const load = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await nexusApi.fetchAwarenessOverview();
      setData(res);
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired?.();
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load Operational Self-Awareness.");
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  React.useEffect(() => {
    void load();
  }, [load]);

  React.useEffect(() => {
    setCapPage(1);
  }, [capFilter]);

  React.useEffect(() => {
    setChgPage(1);
  }, [chgFilter]);

  const handleRefresh = async () => {
    setSyncing(true);
    setError(null);
    try {
      const res = await nexusApi.refreshAwareness("ui_manual_refresh");
      setData(res);
      setNotice(
        res.changes_detected && res.changes_detected > 0
          ? `Reconciled self-model — recorded ${res.changes_detected} new change(s).`
          : "Reconciled self-model — manifest verified up to date.",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Reconciliation failed.");
    } finally {
      setSyncing(false);
    }
  };

  const manifest = data?.manifest;
  const health = data?.awareness_health;
  const caps = manifest?.capabilities ?? [];
  const filteredCaps = React.useMemo(
    () => (capFilter === "all" ? caps : caps.filter((c) => c.operational_state === capFilter)),
    [caps, capFilter],
  );
  const totalCapPages = Math.max(1, Math.ceil(filteredCaps.length / CAP_PAGE_SIZE));
  const safeCapPage = Math.min(capPage, totalCapPages);
  const pagedCaps = filteredCaps.slice((safeCapPage - 1) * CAP_PAGE_SIZE, safeCapPage * CAP_PAGE_SIZE);

  const changelog = data?.recent_changelog ?? [];
  const filteredChg = React.useMemo(
    () => (chgFilter === "all" ? changelog : changelog.filter((c) => c.change_type === chgFilter)),
    [changelog, chgFilter],
  );
  const totalChgPages = Math.max(1, Math.ceil(filteredChg.length / CHG_PAGE_SIZE));
  const safeChgPage = Math.min(chgPage, totalChgPages);
  const pagedChg = filteredChg.slice((safeChgPage - 1) * CHG_PAGE_SIZE, safeChgPage * CHG_PAGE_SIZE);

  const healthyCount = caps.filter((c) =>
    c.operational_state === "healthy" || c.operational_state === "authorized" || c.operational_state === "enabled",
  ).length;

  const serviceRows = React.useMemo(
    () =>
      Object.entries(manifest?.infrastructure.services.value || {}).map(([name, status]) => ({
        name,
        status: String(status),
      })),
    [manifest],
  );

  const serviceColumns: readonly DataTableColumn<{ name: string; status: string }>[] = React.useMemo(
    () => [
      {
        key: "name",
        header: "Service Unit",
        sortValue: (r) => r.name,
        render: (r) => <span className="font-mono text-xs font-medium">{r.name}</span>,
      },
      {
        key: "status",
        header: "State",
        align: "right",
        sortValue: (r) => r.status,
        render: (r) => (
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[10.5px] uppercase ${
              r.status === "active"
                ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-200"
                : "border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-muted)]"
            }`}
          >
            <span
              aria-hidden="true"
              className={`size-1.5 rounded-full ${r.status === "active" ? "bg-[var(--status-success)]" : "bg-[var(--text-muted)]"}`}
            />
            {r.status}
          </span>
        ),
      },
    ],
    [],
  );

  const dbColumns: readonly DataTableColumn<{ name: string; size_kb: number }>[] = React.useMemo(
    () => [
      {
        key: "name",
        header: "SQLite Store",
        sortValue: (r) => r.name,
        render: (r) => <span className="font-mono text-xs font-medium">{r.name}</span>,
      },
      {
        key: "size_kb",
        header: "Footprint",
        numeric: true,
        sortValue: (r) => r.size_kb,
        render: (r) => <span>{r.size_kb.toLocaleString()} KB</span>,
      },
    ],
    [],
  );

  const capColumns: readonly DataTableColumn<AwarenessCapabilityItem>[] = React.useMemo(
    () => [
      {
        key: "label",
        header: "Capability",
        sortValue: (c) => c.label,
        render: (c) => (
          <div className="min-w-[180px] space-y-0.5">
            <div className="font-medium text-[var(--text-primary)]">{c.label}</div>
            <div className="line-clamp-1 text-xs text-[var(--text-secondary)]">{c.purpose}</div>
          </div>
        ),
      },
      {
        key: "owner",
        header: "Owner",
        sortValue: (c) => c.authoritative_owner,
        render: (c) => <span className="font-mono text-xs text-[var(--text-secondary)]">{c.authoritative_owner}</span>,
      },
      {
        key: "state",
        header: "State",
        sortValue: (c) => c.operational_state,
        render: (c) => (
          <span className={`inline-flex rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase ${STATE_BADGE[c.operational_state]}`}>
            {c.operational_state.replace("_", " ")}
          </span>
        ),
      },
      {
        key: "tools",
        header: "Tools",
        numeric: true,
        sortValue: (c) => c.associated_tools.length,
        render: (c) => <span>{c.associated_tools.length}</span>,
      },
      {
        key: "reason",
        header: "Evidence / Reason",
        render: (c) => (
          <span className="block max-w-[260px] truncate font-mono text-[11px] text-[var(--text-muted)]" title={c.state_reason}>
            {c.state_reason}
          </span>
        ),
      },
    ],
    [],
  );

  return (
    <div className="flex h-full min-h-0 w-full flex-1 flex-col gap-5 p-4 sm:p-6 lg:overflow-hidden lg:px-8">
      <EditorialPageHeader
        tone="lavender"
        eyebrow="OPERATIONS · SYSTEM SELF-MODEL"
        title="Operational Self-Awareness"
        subtitle="Evidence-grounded system manifest, live hosting introspection, 10-state capability registry, and chronological changelog."
        className="shrink-0 pb-3"
        meta={
          manifest?.git.commit ? (
            <>
              <span className="font-mono-tabular">v{manifest.app_version} · {manifest.git.commit}</span>
              {health?.stale_warning && (
                <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[10px] text-amber-200">
                  Stale Warning
                </span>
              )}
            </>
          ) : undefined
        }
        actions={
          <button
            type="button"
            disabled={syncing}
            onClick={() => void handleRefresh()}
            className="aoi-btn-primary disabled:opacity-50"
          >
            <RefreshCw className={`size-3.5 ${syncing || loading ? "animate-spin" : ""}`} />
            <span>{syncing ? "Reconciling..." : "Reconcile Now"}</span>
          </button>
        }
      />

      {error && (
        <div role="alert" className="flex shrink-0 items-center justify-between rounded-lg border border-rose-500/35 bg-rose-500/10 px-4 py-2 text-xs text-rose-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => setError(null)}><X className="size-3.5" /></button>
        </div>
      )}

      {notice && (
        <div className="flex shrink-0 items-center justify-between rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-200">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)}><X className="size-3.5" /></button>
        </div>
      )}

      {/* Borderless Hairline Telemetry Strip */}
      {manifest && health && (
        <KeyValueStrip
          className="shrink-0 py-3"
          items={[
            {
              label: "Host Environment",
              value: manifest.infrastructure.hostname.value,
              detail: `${manifest.infrastructure.hosting_provider.value} · ${manifest.infrastructure.architecture.value} · ${manifest.infrastructure.cpu.allocated_vcpus.value} vCPU`,
            },
            {
              label: "Available / Allocated RAM",
              value: `${manifest.infrastructure.memory.available_ram_gb.value} / ${manifest.infrastructure.memory.allocated_ram_gb.value} GB`,
              detail: `Used ${manifest.infrastructure.memory.used_pct.value}% · Pressure: ${manifest.infrastructure.memory.pressure.value}`,
              tone: "accent",
            },
            {
              label: "Operational Capabilities",
              value: `${healthyCount} / ${caps.length}`,
              detail: `${manifest.registered_tools.length} native tools · ${health.snapshots_retained} snapshots`,
              tone: "success",
            },
            {
              label: "Awareness Health",
              value: health.stale_warning ? "Attention" : "Synchronized",
              detail: health.last_manifest_refresh
                ? `${health.last_manifest_refresh.slice(0, 19).replace("T", " ")} UTC (${health.last_sync_duration_ms}ms)`
                : "Never synced",
              tone: health.stale_warning ? "warning" : "success",
            },
          ]}
        />
      )}

      <div className="shrink-0">
        <AnimatedTabs
          ariaLabel="Self-Awareness views"
          layoutId="awareness-section-tab"
          variant="underline"
          value={tab}
          onChange={setTab}
          items={[
            { id: "overview", label: "Overview & Infra", icon: Server },
            { id: "capabilities", label: "Capabilities", icon: ShieldCheck, badge: caps.length },
            { id: "changelog", label: "Changelog", icon: GitCommit, badge: changelog.length },
            { id: "architecture", label: "Architecture", icon: Layers },
          ]}
        />
      </div>

      {/* Main Content Area — Asymmetric 12-Col Swiss Grid + Real DataTables */}
      {manifest && tab === "overview" && (
        <div className="aoi-grid-12 min-h-0 flex-1 lg:overflow-hidden">
          {/* Left 7 Cols: Host Telemetry & Active SQLite Table */}
          <div className="flex min-h-0 flex-col gap-6 overflow-y-auto pr-1 lg:col-span-7">
            <EditorialSection index="01" title="Infrastructure & Resource Telemetry" noTopBorder>
              <dl className="grid grid-cols-1 divide-y divide-[var(--border-subtle)] border-y border-[var(--border-subtle)] sm:grid-cols-2 sm:divide-x sm:divide-y-0">
                <div className="space-y-2.5 py-3 sm:pr-5">
                  <div className="flex items-baseline justify-between gap-2">
                    <dt className="eyebrow-label">OS / Kernel</dt>
                    <dd className="font-mono text-xs text-[var(--text-primary)]">{manifest.infrastructure.os_distro.value}</dd>
                  </div>
                  <div className="flex items-baseline justify-between gap-2">
                    <dt className="eyebrow-label">Kernel</dt>
                    <dd className="truncate font-mono text-xs text-[var(--text-secondary)]">{manifest.infrastructure.kernel.value}</dd>
                  </div>
                  <div className="flex items-baseline justify-between gap-2">
                    <dt className="eyebrow-label">CPU Load (1/5/15m)</dt>
                    <dd className="font-mono-tabular text-xs text-[var(--text-primary)]">
                      {manifest.infrastructure.cpu.load_avg_1m_5m_15m.value.join(" / ")}
                    </dd>
                  </div>
                </div>
                <div className="space-y-2.5 py-3 sm:pl-5">
                  <div className="flex items-baseline justify-between gap-2">
                    <dt className="eyebrow-label">Root Storage</dt>
                    <dd className="font-mono-tabular text-xs text-[var(--status-success-text)]">
                      {manifest.infrastructure.storage.free_gb.value} / {manifest.infrastructure.storage.total_gb.value} GB free
                    </dd>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-3)]">
                    <div
                      className="h-full rounded-full bg-[var(--accent-signal)]"
                      style={{ width: `${Math.min(100, Number(manifest.infrastructure.storage.used_pct.value) || 0)}%` }}
                    />
                  </div>
                  <div className="flex items-baseline justify-between gap-2">
                    <dt className="eyebrow-label">Runtimes</dt>
                    <dd className="font-mono text-xs text-[var(--text-secondary)]">
                      Py {manifest.infrastructure.runtimes.python} · Node {manifest.infrastructure.runtimes.node}
                    </dd>
                  </div>
                </div>
              </dl>
            </EditorialSection>

            <EditorialSection
              index="02"
              title={`Active SQLite Stores (${manifest.installed_components.active_sqlite_databases.length})`}
              noTopBorder
            >
              <DataTable
                ariaLabel="Active SQLite stores"
                compact
                columns={dbColumns}
                rows={manifest.installed_components.active_sqlite_databases}
                rowKey={(db) => db.name}
                emptyMessage="No SQLite stores detected."
              />
            </EditorialSection>
          </div>

          {/* Right 5 Cols: Services Table + Installed Packages/CLI */}
          <div className="flex min-h-0 flex-col gap-6 overflow-y-auto lg:col-span-5 lg:border-l lg:border-[var(--border-subtle)] lg:pl-6">
            <EditorialSection index="03" title="Systemd Services & Containers" noTopBorder>
              <DataTable
                ariaLabel="Systemd services"
                compact
                columns={serviceColumns}
                rows={serviceRows}
                rowKey={(r) => r.name}
                emptyMessage="No services reported."
                footer={
                  manifest.infrastructure.containers.value.length > 0 ? (
                    <span className="font-mono text-[11px]">
                      Docker: {manifest.infrastructure.containers.value.join(" · ")}
                    </span>
                  ) : undefined
                }
              />
            </EditorialSection>

            <EditorialSection index="04" title="Installed Components & CLI Utilities" noTopBorder>
              <p className="mb-2.5 text-xs text-[var(--text-muted)]">{manifest.installed_components.note}</p>
              <div className="flex flex-wrap gap-1.5 font-mono text-[10.5px]">
                {manifest.installed_components.python_packages.map((p) => (
                  <span
                    key={p.name}
                    className={`rounded border px-2 py-0.5 ${
                      p.installed
                        ? "border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-primary)]"
                        : "border-[var(--border-subtle)] bg-transparent text-[var(--text-muted)] line-through"
                    }`}
                  >
                    {p.name}{p.version ? `==${p.version}` : ""}
                  </span>
                ))}
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5 border-t border-[var(--border-subtle)] pt-3 font-mono text-[10.5px]">
                {Object.entries(manifest.installed_components.cli_utilities).map(([cli, ok]) => (
                  <span
                    key={cli}
                    className={`rounded border px-2 py-0.5 ${
                      ok ? "border-[var(--accent-signal)]/35 bg-[var(--accent-muted)] text-[var(--accent-soft)]" : "border-[var(--border-subtle)] text-[var(--text-muted)]"
                    }`}
                  >
                    {cli}: {ok ? "ok" : "absent"}
                  </span>
                ))}
              </div>
            </EditorialSection>
          </div>
        </div>
      )}

      {manifest && tab === "capabilities" && (
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
            <span className="eyebrow-label">
              10-STATE CAPABILITY REGISTRY · {filteredCaps.length} MATCHING
            </span>
            <div className="flex flex-wrap items-center gap-1">
              {["all", "healthy", "authorized", "enabled", "degraded", "awaiting_approval", "disabled", "unavailable"].map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setCapFilter(st)}
                  className={`rounded-md border px-2 py-1 font-mono text-[10px] transition-colors ${
                    capFilter === st
                      ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                      : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {st}
                </button>
              ))}
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto">
            <DataTable
              ariaLabel="10-state capability registry"
              columns={capColumns}
              rows={pagedCaps}
              rowKey={(c) => c.id}
              emptyMessage="No capabilities match this filter."
              footer={
                filteredCaps.length > CAP_PAGE_SIZE ? (
                  <>
                    <span className="font-mono-tabular">
                      {(safeCapPage - 1) * CAP_PAGE_SIZE + 1}–{Math.min(safeCapPage * CAP_PAGE_SIZE, filteredCaps.length)} of {filteredCaps.length}
                    </span>
                    <div className="flex items-center gap-1.5 font-mono-tabular">
                      <button
                        type="button"
                        disabled={safeCapPage <= 1}
                        onClick={() => setCapPage((p) => Math.max(1, p - 1))}
                        className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-1 text-[var(--text-primary)] disabled:opacity-40"
                      >
                        Prev
                      </button>
                      <span>{safeCapPage}/{totalCapPages}</span>
                      <button
                        type="button"
                        disabled={safeCapPage >= totalCapPages}
                        onClick={() => setCapPage((p) => Math.min(totalCapPages, p + 1))}
                        className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2.5 py-1 text-[var(--text-primary)] disabled:opacity-40"
                      >
                        Next
                      </button>
                    </div>
                  </>
                ) : undefined
              }
            />
          </div>
        </div>
      )}

      {manifest && tab === "changelog" && (
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
            <span className="eyebrow-label">
              CHRONOLOGICAL SYSTEM TIMELINE · {filteredChg.length} EVENTS
            </span>
            <div className="flex flex-wrap items-center gap-1">
              {["all", "new_feature", "updated_feature", "infrastructure_change", "bug_fix", "temporary_degradation"].map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setChgFilter(t)}
                  className={`rounded-md border px-2 py-1 font-mono text-[10px] transition-colors ${
                    chgFilter === t
                      ? "border-[var(--accent-signal)]/50 bg-[var(--accent-muted)] text-[var(--accent-soft)]"
                      : "border-[var(--border-subtle)] bg-[var(--surface-1)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>
          </div>

          <ol className="min-h-0 flex-1 divide-y divide-[var(--border-subtle)] overflow-y-auto border-y border-[var(--border-subtle)]">
            {pagedChg.map((ev) => (
              <li key={ev.change_id} className="grid grid-cols-1 gap-2 py-3 sm:grid-cols-12 sm:items-baseline sm:gap-4">
                <div className="font-mono-tabular text-[11px] text-[var(--text-muted)] sm:col-span-3">
                  {ev.created_at.slice(0, 19).replace("T", " ")} UTC
                </div>
                <div className="space-y-1 sm:col-span-9">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded border border-[var(--border-default)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
                      {ev.change_type}
                    </span>
                    {ev.git_commit && (
                      <span className="font-mono text-[11px] text-[var(--editorial-warm)]">{ev.git_commit}</span>
                    )}
                    <span className="text-[13px] font-medium text-[var(--text-primary)]">{ev.summary}</span>
                  </div>
                  {ev.why && <p className="text-xs leading-relaxed text-[var(--text-secondary)]">{ev.why}</p>}
                </div>
              </li>
            ))}
          </ol>

          {filteredChg.length > CHG_PAGE_SIZE && (
            <div className="flex shrink-0 items-center justify-between pt-1 font-mono text-[11px] text-[var(--text-muted)]">
              <span>
                {(safeChgPage - 1) * CHG_PAGE_SIZE + 1}–{Math.min(safeChgPage * CHG_PAGE_SIZE, filteredChg.length)} of {filteredChg.length}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={safeChgPage <= 1}
                  onClick={() => setChgPage((p) => Math.max(1, p - 1))}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text-primary)] disabled:opacity-40"
                >
                  Prev
                </button>
                <span>{safeChgPage}/{totalChgPages}</span>
                <button
                  type="button"
                  disabled={safeChgPage >= totalChgPages}
                  onClick={() => setChgPage((p) => Math.min(totalChgPages, p + 1))}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text-primary)] disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {manifest && tab === "architecture" && (
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-12 lg:overflow-hidden">
          <div className="flex min-h-0 flex-col gap-3 overflow-y-auto pr-1 lg:col-span-5">
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                <CheckCircle2 className="size-4 text-emerald-400" />
                <span>Identity & System Boundaries</span>
              </div>
              <p className="text-xs leading-relaxed text-[var(--text-secondary)]">{manifest.identity.role}</p>
              <div className="mt-3 flex flex-col gap-2">
                {Object.entries(manifest.identity.system_boundaries).map(([k, v]) => (
                  <div key={k} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-2.5 text-xs">
                    <div className="font-mono font-semibold text-sky-300">{k.replace("_", " ")}</div>
                    <div className="mt-0.5 text-[11px] text-[var(--text-secondary)]">{v}</div>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-2 text-xs font-semibold text-[var(--text-primary)]">Known Operational Limitations</div>
              <ul className="space-y-1.5 text-xs text-[var(--text-secondary)]">
                {manifest.known_limitations.map((lim) => (
                  <li key={lim} className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1.5">
                    {lim}
                  </li>
                ))}
              </ul>
            </div>
          </div>

          <div className="flex min-h-0 flex-col gap-3 overflow-y-auto pr-1 lg:col-span-7">
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-3 flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                <Layers className="size-4 text-sky-400" />
                <span>Architecture Component Relationships</span>
              </div>
              <div className="flex flex-col gap-3">
                {manifest.architecture_relationships.map((rel) => (
                  <div key={rel.id} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-3">
                    <div className="mb-2 text-xs font-semibold text-[var(--text-primary)]">{rel.title}</div>
                    <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px]">
                      {rel.flow.map((step, idx) => (
                        <React.Fragment key={step}>
                          <span className="rounded border border-[var(--border-subtle)] bg-[var(--surface-1)] px-2 py-1 text-[var(--text-secondary)]">
                            {step}
                          </span>
                          {idx < rel.flow.length - 1 && <ArrowRight className="size-3 text-[var(--text-muted)]" />}
                        </React.Fragment>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default SystemAwarenessView;
