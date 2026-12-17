import * as React from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Cpu,
  GitCommit,
  HardDrive,
  Layers,
  Package,
  RefreshCw,
  Server,
  ShieldCheck,
  X,
} from "lucide-react";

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
  healthy: "border-emerald-500/40 bg-emerald-500/15 text-emerald-200",
  authorized: "border-emerald-500/40 bg-emerald-500/15 text-emerald-200",
  enabled: "border-sky-500/40 bg-sky-500/15 text-sky-200",
  configured: "border-indigo-500/40 bg-indigo-500/15 text-indigo-200",
  registered: "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]",
  installed: "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-secondary)]",
  awaiting_approval: "border-amber-500/45 bg-amber-500/15 text-amber-200",
  degraded: "border-amber-500/45 bg-amber-500/15 text-amber-200",
  disabled: "border-zinc-500/40 bg-zinc-500/15 text-zinc-300",
  unavailable: "border-rose-500/45 bg-rose-500/15 text-rose-200",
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

  return (
    <div className="flex h-full min-h-0 w-full flex-1 flex-col gap-3.5 p-4 sm:p-5 lg:overflow-hidden lg:px-7">
      {/* Pinned Header + Sub-Tab Switcher */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-4 py-3.5">
        <div className="flex items-center gap-3">
          <div className="flex size-10 items-center justify-center rounded-xl border border-emerald-500/25 bg-emerald-500/10 text-emerald-400">
            <Cpu className="size-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-base font-semibold text-[var(--text-primary)]">Operational Self-Awareness</h1>
              {manifest?.git.commit && (
                <span className="rounded-full border border-[var(--border-default)] bg-[var(--surface-2)] px-2 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
                  v{manifest.app_version} · {manifest.git.commit}
                </span>
              )}
              {health?.stale_warning && (
                <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[10px] text-amber-200">
                  Stale Warning
                </span>
              )}
            </div>
            <p className="mt-0.5 text-xs text-[var(--text-muted)]">
              Evidence-grounded system manifest, live hosting introspection, 10-state capability registry & deployment changelog.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-1 text-xs">
            {(
              [
                ["overview", "Overview & Infra"],
                ["capabilities", `Capabilities (${caps.length})`],
                ["changelog", `Changelog (${changelog.length})`],
                ["architecture", "Architecture"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setTab(id)}
                className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                  tab === id ? "bg-emerald-500/20 text-emerald-200" : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            type="button"
            disabled={syncing}
            onClick={() => void handleRefresh()}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-emerald-500/35 bg-emerald-500/15 px-3 text-xs font-medium text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50"
          >
            <RefreshCw className={`size-3.5 ${syncing || loading ? "animate-spin" : ""}`} />
            <span>{syncing ? "Reconciling..." : "Reconcile Now"}</span>
          </button>
        </div>
      </div>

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

      {/* Pinned Awareness Health KPI Strip */}
      {manifest && health && (
        <div className="grid shrink-0 grid-cols-2 gap-2.5 lg:grid-cols-4">
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Host Environment</div>
            <div className="mt-0.5 truncate font-mono text-xs font-semibold text-[var(--text-primary)]">
              {manifest.infrastructure.hosting_provider.value}
            </div>
            <div className="mt-0.5 truncate font-mono text-[10px] text-[var(--text-muted)]">
              {manifest.infrastructure.hostname.value} · {manifest.infrastructure.architecture.value} · {manifest.infrastructure.cpu.allocated_vcpus.value} vCPU
            </div>
          </div>
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Allocated vs Available RAM</div>
            <div className="mt-0.5 font-mono text-sm font-semibold text-sky-300">
              {manifest.infrastructure.memory.available_ram_gb.value} / {manifest.infrastructure.memory.allocated_ram_gb.value} GB
            </div>
            <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
              Used {manifest.infrastructure.memory.used_pct.value}% · Pressure: {manifest.infrastructure.memory.pressure.value}
            </div>
          </div>
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Operational Capabilities</div>
            <div className="mt-0.5 font-mono text-sm font-semibold text-emerald-300">
              {healthyCount} / {caps.length} ready
            </div>
            <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
              {manifest.registered_tools.length} native tools · {health.snapshots_retained} snapshots
            </div>
          </div>
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] px-3.5 py-2.5">
            <div className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">Awareness Health</div>
            <div className={`mt-0.5 font-mono text-xs font-semibold ${health.stale_warning ? "text-amber-300" : "text-emerald-300"}`}>
              {health.stale_warning ? "Attention Needed" : "Synchronized"}
            </div>
            <div className="mt-0.5 truncate font-mono text-[10px] text-[var(--text-muted)]">
              {health.last_manifest_refresh
                ? `${health.last_manifest_refresh.slice(0, 19).replace("T", " ")} UTC (${health.last_sync_duration_ms}ms)`
                : "Never synced"}
            </div>
          </div>
        </div>
      )}

      {/* Main Content Area (Viewport-Locked Independent Panes) */}
      {manifest && tab === "overview" && (
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-12 lg:overflow-hidden">
          {/* Left Pane: Hardware, Storage, Services */}
          <div className="flex min-h-0 flex-col gap-3 overflow-y-auto pr-1 lg:col-span-6">
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-3 flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                <Server className="size-4 text-sky-400" />
                <span>Infrastructure & Resource Telemetry</span>
              </div>
              <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-2.5">
                  <div className="text-[10px] text-[var(--text-muted)]">OS / Kernel</div>
                  <div className="mt-0.5 text-[var(--text-primary)]">{manifest.infrastructure.os_distro.value}</div>
                  <div className="text-[10px] text-[var(--text-muted)]">{manifest.infrastructure.kernel.value}</div>
                </div>
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-2.5">
                  <div className="text-[10px] text-[var(--text-muted)]">CPU & Load</div>
                  <div className="mt-0.5 truncate text-[var(--text-primary)]">{manifest.infrastructure.cpu.model.value}</div>
                  <div className="text-[10px] text-[var(--text-muted)]">
                    Load: {manifest.infrastructure.cpu.load_avg_1m_5m_15m.value.join(" / ")}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-2.5">
                  <div className="text-[10px] text-[var(--text-muted)]">Storage (Root)</div>
                  <div className="mt-0.5 text-emerald-300">
                    {manifest.infrastructure.storage.free_gb.value} GB free / {manifest.infrastructure.storage.total_gb.value} GB
                  </div>
                  <div className="text-[10px] text-[var(--text-muted)]">{manifest.infrastructure.storage.used_pct.value}% used</div>
                </div>
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-2.5">
                  <div className="text-[10px] text-[var(--text-muted)]">Runtimes</div>
                  <div className="mt-0.5 text-[var(--text-primary)]">
                    Py {manifest.infrastructure.runtimes.python} · Node {manifest.infrastructure.runtimes.node}
                  </div>
                  <div className="text-[10px] text-[var(--text-muted)]">SQLite {manifest.infrastructure.runtimes.sqlite}</div>
                </div>
              </div>
            </div>

            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                <Activity className="size-4 text-emerald-400" />
                <span>Systemd Services & Docker Containers</span>
              </div>
              <div className="flex flex-wrap gap-1.5 font-mono text-[11px]">
                {Object.entries(manifest.infrastructure.services.value || {}).map(([svc, st]) => (
                  <span
                    key={svc}
                    className={`rounded-md border px-2 py-1 ${
                      st === "active"
                        ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-200"
                        : "border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-muted)]"
                    }`}
                  >
                    {svc}: {st}
                  </span>
                ))}
              </div>
              {manifest.infrastructure.containers.value.length > 0 && (
                <div className="mt-2.5 flex flex-col gap-1 font-mono text-[11px] text-[var(--text-secondary)]">
                  {manifest.infrastructure.containers.value.map((c) => (
                    <div key={c} className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1">
                      Docker: {c}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Right Pane: Installed Dependencies, Databases & Known Limitations */}
          <div className="flex min-h-0 flex-col gap-3 overflow-y-auto pr-1 lg:col-span-6">
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                <Package className="size-4 text-amber-400" />
                <span>Installed Components & CLI Utilities</span>
              </div>
              <p className="mb-2.5 text-[11px] text-[var(--text-muted)]">{manifest.installed_components.note}</p>
              <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                {manifest.installed_components.python_packages.map((p) => (
                  <span
                    key={p.name}
                    className={`rounded border px-2 py-0.5 ${
                      p.installed
                        ? "border-[var(--border-default)] bg-[var(--surface-2)] text-[var(--text-primary)]"
                        : "border-[var(--border-subtle)] bg-transparent text-[#52525b]"
                    }`}
                  >
                    {p.name}{p.version ? `==${p.version}` : " (missing)"}
                  </span>
                ))}
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5 font-mono text-[10px]">
                {Object.entries(manifest.installed_components.cli_utilities).map(([cli, ok]) => (
                  <span
                    key={cli}
                    className={`rounded border px-2 py-0.5 ${
                      ok ? "border-sky-500/30 bg-sky-500/10 text-sky-200" : "border-[var(--border-subtle)] text-[#52525b]"
                    }`}
                  >
                    {cli}: {ok ? "ok" : "absent"}
                  </span>
                ))}
              </div>
            </div>

            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4">
              <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
                <HardDrive className="size-4 text-emerald-400" />
                <span>Active SQLite Stores ({manifest.installed_components.active_sqlite_databases.length})</span>
              </div>
              <div className="grid grid-cols-2 gap-1.5 font-mono text-[11px]">
                {manifest.installed_components.active_sqlite_databases.map((db) => (
                  <div key={db.name} className="flex items-center justify-between rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1.5">
                    <span className="truncate text-[var(--text-primary)]">{db.name}</span>
                    <span className="text-[10px] text-[var(--text-muted)]">{db.size_kb} KB</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {manifest && tab === "capabilities" && (
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/80 p-4">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
              <ShieldCheck className="size-4 text-emerald-400" />
              <span>Explicit 10-State Capability Registry ({filteredCaps.length})</span>
            </div>
            <div className="flex flex-wrap items-center gap-1">
              {["all", "healthy", "authorized", "enabled", "degraded", "awaiting_approval", "disabled", "unavailable"].map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setCapFilter(st)}
                  className={`rounded-md px-2 py-1 font-mono text-[10px] ${
                    capFilter === st ? "bg-emerald-500/20 text-emerald-200" : "bg-[var(--surface-2)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {st}
                </button>
              ))}
            </div>
          </div>

          <div className="grid min-h-0 flex-1 content-start grid-cols-1 gap-3 overflow-y-auto pr-1 xl:grid-cols-2">
            {pagedCaps.map((c) => (
              <div key={c.id} className="flex flex-col justify-between gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] p-3.5">
                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-xs font-semibold text-[var(--text-primary)]">{c.label}</h3>
                    <span className={`rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase ${STATE_BADGE[c.operational_state]}`}>
                      {c.operational_state.replace("_", " ")}
                    </span>
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">{c.purpose}</p>
                  <p className="mt-1.5 font-mono text-[10px] text-sky-300/90">{c.state_reason}</p>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2 font-mono text-[10px] text-[var(--text-muted)]">
                  <span>Owner: {c.authoritative_owner}</span>
                  <span>{c.associated_tools.length} tool(s) · {c.verification_method}</span>
                </div>
              </div>
            ))}
          </div>

          {filteredCaps.length > CAP_PAGE_SIZE && (
            <div className="flex shrink-0 items-center justify-between border-t border-[var(--border-subtle)] pt-2.5 font-mono text-[11px] text-[var(--text-muted)]">
              <span>
                {(safeCapPage - 1) * CAP_PAGE_SIZE + 1}–{Math.min(safeCapPage * CAP_PAGE_SIZE, filteredCaps.length)} of {filteredCaps.length}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={safeCapPage <= 1}
                  onClick={() => setCapPage((p) => Math.max(1, p - 1))}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text-primary)] disabled:opacity-40"
                >
                  Prev
                </button>
                <span>{safeCapPage}/{totalCapPages}</span>
                <button
                  type="button"
                  disabled={safeCapPage >= totalCapPages}
                  onClick={() => setCapPage((p) => Math.min(totalCapPages, p + 1))}
                  className="rounded border border-[var(--border-subtle)] bg-[var(--surface-2)] px-2.5 py-1 text-[var(--text-primary)] disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {manifest && tab === "changelog" && (
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)]/80 p-4">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-[var(--text-primary)]">
              <GitCommit className="size-4 text-sky-400" />
              <span>Chronological System Changelog ({filteredChg.length})</span>
            </div>
            <div className="flex flex-wrap items-center gap-1">
              {["all", "new_feature", "updated_feature", "infrastructure_change", "bug_fix", "temporary_degradation"].map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setChgFilter(t)}
                  className={`rounded-md px-2 py-1 font-mono text-[10px] ${
                    chgFilter === t ? "bg-sky-500/20 text-sky-200" : "bg-[var(--surface-2)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>
          </div>

          <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto pr-1">
            {pagedChg.map((ev) => (
              <div key={ev.change_id} className="rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-2)] px-3.5 py-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-200">
                      {ev.change_type}
                    </span>
                    {ev.git_commit && (
                      <span className="font-mono text-[11px] text-emerald-300">{ev.git_commit}</span>
                    )}
                    <span className="text-xs font-medium text-[var(--text-primary)]">{ev.summary}</span>
                  </div>
                  <span className="font-mono text-[10px] text-[var(--text-muted)]">
                    {ev.created_at.slice(0, 19).replace("T", " ")} UTC · {ev.source}
                  </span>
                </div>
                {ev.why && <p className="mt-1 text-[11px] text-[var(--text-muted)]">{ev.why}</p>}
              </div>
            ))}
          </div>

          {filteredChg.length > CHG_PAGE_SIZE && (
            <div className="flex shrink-0 items-center justify-between border-t border-[var(--border-subtle)] pt-2.5 font-mono text-[11px] text-[var(--text-muted)]">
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
