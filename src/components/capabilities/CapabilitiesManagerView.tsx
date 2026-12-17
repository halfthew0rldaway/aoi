import * as React from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  Layers,
  Lock,
  Play,
  Power,
  RefreshCw,
  Shield,
  ShieldCheck,
  ShieldOff,
  Wrench,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  FilterPopover,
  SmartFilterBar,
  type ActiveFilterToken,
} from "@/components/filters";
import { EditorialPageHeader } from "@/components/ui/editorial-header";
import { KeyValueStrip } from "@/components/ui/key-value-strip";
import { PaginationControls } from "@/components/ui/pagination-controls";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiAuthError, nexusApi, requiresCredentialPrompt } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  AoiNativeCapability,
  CapabilitiesRegistryResponse,
  OpenClawPluginRecord,
} from "@/types/nexus";

export interface CapabilitiesManagerViewProps {
  onAuthRequired: () => void;
  onAskFriday?: (prompt: string) => void;
}

type ManagerTab = "all" | "aoi" | "openclaw" | "skills" | "ownership";
type KindFilter =
  | "all"
  | "callable_tools"
  | "runtime_hook"
  | "channel_plugin"
  | "provider_plugin"
  | "unconfigured_tool_plugin";
type StatusFilter = "all" | "operational" | "awaiting_approval" | "missing_config";

const KIND_LABELS: Record<string, string> = {
  callable_tools: "Callable Tools",
  runtime_hook: "Runtime Hook",
  channel_plugin: "Channel",
  provider_plugin: "Provider",
  background_service: "Background Service",
  unconfigured_tool_plugin: "Unconfigured Plugin",
  extension_module: "Extension",
};

function formatTimeShort(iso?: string | null): string {
  if (!iso) return "Not yet verified";
  try {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return iso;
    return dt.toLocaleString("en-GB", {
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

function StatusIndicator({
  tone,
  label,
}: {
  tone: "ok" | "warn" | "muted" | "danger";
  label: string;
}) {
  const dotClass =
    tone === "ok"
      ? "bg-emerald-400"
      : tone === "warn"
        ? "bg-amber-400"
        : tone === "danger"
          ? "bg-red-400"
          : "bg-[var(--text-muted)]";
  const textClass =
    tone === "ok"
      ? "text-emerald-700 dark:text-emerald-300"
      : tone === "warn"
        ? "text-amber-700 dark:text-amber-300"
        : tone === "danger"
          ? "text-rose-700 dark:text-rose-300"
          : "text-[var(--text-secondary)]";
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-xs font-medium", textClass)}>
      <span className={cn("size-1.5 shrink-0 rounded-full", dotClass)} aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

function resolvePluginStatus(plugin: OpenClawPluginRecord): {
  tone: "ok" | "warn" | "muted" | "danger";
  label: string;
} {
  if (!plugin.enabled) return { tone: "muted", label: "Disabled" };
  if (!plugin.configured) return { tone: "warn", label: "Missing Config" };
  if (plugin.authorization_status === "awaiting_approval") {
    return { tone: "warn", label: "Awaiting Approval" };
  }
  if (plugin.authorization_status === "aoi_primary_owner") {
    return { tone: "muted", label: "AOI Primary Owner" };
  }
  if (plugin.authorization_status === "gateway_runtime_managed") {
    return { tone: "ok", label: "Gateway Managed" };
  }
  if (plugin.operational) return { tone: "ok", label: "Operational" };
  return { tone: "muted", label: "Standby" };
}

export function CapabilitiesManagerView({
  onAuthRequired,
  onAskFriday,
}: CapabilitiesManagerViewProps) {
  const [registry, setRegistry] = React.useState<CapabilitiesRegistryResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [feedback, setFeedback] = React.useState<{ ok: boolean; text: string } | null>(null);
  const [busyKey, setBusyKey] = React.useState<string | null>(null);

  const [activeTab, setActiveTab] = React.useState<ManagerTab>("all");
  const [query, setQuery] = React.useState("");
  const [kindFilter, setKindFilter] = React.useState<KindFilter>("all");
  const [statusFilter, setStatusFilter] = React.useState<StatusFilter>("all");
  const [expandedIds, setExpandedIds] = React.useState<Set<string>>(() => new Set());
  const [aoiPage, setAoiPage] = React.useState(1);
  const [pluginsPage, setPluginsPage] = React.useState(1);
  const [skillsPage, setSkillsPage] = React.useState(1);

  React.useEffect(() => {
    setAoiPage(1);
    setPluginsPage(1);
    setSkillsPage(1);
  }, [query, kindFilter, statusFilter, activeTab]);

  const loadRegistry = React.useCallback(async (forceRefresh = false) => {
    if (forceRefresh) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    try {
      const data = await nexusApi.fetchCapabilitiesRegistry(forceRefresh);
      setRegistry(data);
      setError(null);
    } catch (err) {
      if (requiresCredentialPrompt(err)) {
        onAuthRequired();
      } else {
        setError(err instanceof Error ? err.message : "Unable to load capabilities registry.");
      }
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [onAuthRequired]);

  React.useEffect(() => {
    void loadRegistry(false);
  }, [loadRegistry]);

  const toggleExpand = React.useCallback((id: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const handleActionError = React.useCallback(
    (err: unknown, fallback: string) => {
      if (requiresCredentialPrompt(err)) {
        onAuthRequired();
        return;
      }
      if (err instanceof ApiAuthError) {
        setFeedback({ ok: false, text: "Authorization required in current session." });
        return;
      }
      setFeedback({ ok: false, text: err instanceof Error ? err.message : fallback });
    },
    [onAuthRequired],
  );

  const handleAuthorizePlugin = React.useCallback(
    async (plugin: OpenClawPluginRecord, authorize: boolean) => {
      const key = `auth:${plugin.id}`;
      setBusyKey(key);
      setFeedback(null);
      try {
        const res = await nexusApi.setOpenClawPluginAuthorization(plugin.id, authorize);
        if (res.ok) {
          setFeedback({
            ok: true,
            text: authorize
              ? `Authorized '${plugin.name}' for direct AOI invocation.`
              : `Revoked direct AOI authorization for '${plugin.name}'.`,
          });
          await loadRegistry(false);
        } else {
          setFeedback({ ok: false, text: res.detail || res.error || "Update failed." });
        }
      } catch (err) {
        handleActionError(err, "Failed to update plugin authorization.");
      } finally {
        setBusyKey(null);
      }
    },
    [handleActionError, loadRegistry],
  );

  const handleTogglePluginEnabled = React.useCallback(
    async (plugin: OpenClawPluginRecord, enabled: boolean) => {
      const key = `en:${plugin.id}`;
      setBusyKey(key);
      setFeedback(null);
      try {
        const res = await nexusApi.setOpenClawPluginEnabled(plugin.id, enabled);
        if (res.ok) {
          setFeedback({
            ok: true,
            text: enabled
              ? `Enabled '${plugin.name}' in OpenClaw Gateway.`
              : `Disabled '${plugin.name}' in OpenClaw Gateway.`,
          });
          await loadRegistry(false);
        } else {
          setFeedback({ ok: false, text: res.detail || res.error || "Gateway toggle failed." });
        }
      } catch (err) {
        handleActionError(err, "Failed to toggle OpenClaw plugin.");
      } finally {
        setBusyKey(null);
      }
    },
    [handleActionError, loadRegistry],
  );

  const handleToggleToolDisabled = React.useCallback(
    async (capabilityId: string, disabled: boolean) => {
      const key = `tool:${capabilityId}`;
      setBusyKey(key);
      setFeedback(null);
      try {
        const res = await nexusApi.setCapabilityDisabled(capabilityId, disabled);
        if (res.ok) {
          setFeedback({
            ok: true,
            text: disabled ? `Disabled '${capabilityId}'.` : `Re-enabled '${capabilityId}'.`,
          });
          await loadRegistry(false);
        }
      } catch (err) {
        handleActionError(err, "Failed to update tool state.");
      } finally {
        setBusyKey(null);
      }
    },
    [handleActionError, loadRegistry],
  );

  const handleVerify = React.useCallback(
    async (capabilityId: string, label: string) => {
      const key = `verify:${capabilityId}`;
      setBusyKey(key);
      setFeedback(null);
      try {
        const res = await nexusApi.verifyCapability(capabilityId);
        if (res.ok) {
          setFeedback({
            ok: true,
            text: `Verified ${label}${res.latency_ms != null ? ` (${res.latency_ms} ms)` : ""}.`,
          });
          await loadRegistry(false);
        } else {
          setFeedback({ ok: false, text: res.detail || res.error || `Verification failed for ${label}.` });
        }
      } catch (err) {
        handleActionError(err, `Verification failed for ${label}.`);
      } finally {
        setBusyKey(null);
      }
    },
    [handleActionError, loadRegistry],
  );

  const q = query.trim().toLowerCase();

  const filteredAoi = React.useMemo(() => {
    const list = registry?.aoi_capabilities ?? [];
    return list.filter((item) => {
      if (kindFilter !== "all" && item.category !== kindFilter) return false;
      if (statusFilter === "operational" && !item.operational) return false;
      if (statusFilter === "awaiting_approval") return false;
      if (statusFilter === "missing_config" && item.configured) return false;
      if (!q) return true;
      const hay = `${item.name} ${item.description} ${item.domain} ${item.tools.join(" ")}`.toLowerCase();
      return hay.includes(q);
    });
  }, [registry?.aoi_capabilities, kindFilter, statusFilter, q]);

  const filteredPlugins = React.useMemo(() => {
    const list = registry?.openclaw_plugins ?? [];
    return list.filter((p) => {
      if (kindFilter !== "all" && p.classification !== kindFilter) return false;
      if (statusFilter === "operational" && !p.operational) return false;
      if (statusFilter === "awaiting_approval" && p.authorization_status !== "awaiting_approval") {
        return false;
      }
      if (statusFilter === "missing_config" && p.configured) return false;
      if (!q) return true;
      const hay = `${p.id} ${p.name} ${p.description} ${p.classification} ${p.tools.map((t) => t.tool_id).join(" ")}`.toLowerCase();
      return hay.includes(q);
    });
  }, [registry?.openclaw_plugins, kindFilter, statusFilter, q]);

  const filteredSkills = React.useMemo(() => {
    const list = registry?.workspace_skills ?? [];
    if (!q) return list;
    return list.filter((s) =>
      `${s.slug} ${s.name} ${s.description}`.toLowerCase().includes(q),
    );
  }, [registry?.workspace_skills, q]);

  if (loading && !registry) {
    return (
      <div className="mx-auto flex w-full max-w-[1760px] lg:px-8 flex-col gap-4 p-4 sm:p-6">
        <Skeleton className="h-8 w-56" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-72 w-full" />
      </div>
    );
  }

  const summary = registry?.summary;
  const res = registry?.resources;
  const continuity = registry?.continuity;

  return (
    <div className="aoi-page-shell">
      {/* Unboxed Editorial Header + Borderless KPI Strip */}
      <EditorialPageHeader
        eyebrow="OPERATIONS · UNIFIED CAPABILITY REGISTRY"
        title="Capabilities & Plugins"
        subtitle="Unified AOI native capabilities, explicitly authorized OpenClaw plugins, shared skills, and resource coordination."
        actions={
          <Button
            variant="secondary"
            size="md"
            onClick={() => void loadRegistry(true)}
            disabled={refreshing}
          >
            <RefreshCw
              className={cn("size-3.5", refreshing && "animate-spin")}
              strokeWidth={1.5}
            />
            <span>{refreshing ? "Refreshing..." : "Refresh Registry"}</span>
          </Button>
        }
      />

      <KeyValueStrip
        items={[
          {
            label: "AOI Native Domains",
            value: summary?.aoi_native_count ?? 0,
            detail: "primary engines",
          },
          {
            label: "OpenClaw Plugins",
            value: `${summary?.openclaw_authorized_plugins_count ?? 0}/${summary?.openclaw_plugins_count ?? 0}`,
            detail: `authorized · ${summary?.openclaw_callable_authorized_tools ?? 0} tools`,
            tone: "accent",
          },
          {
            label: "Gateway Discovery",
            value: summary?.gateway_reachable ? "Connected" : "Offline",
            detail: `${summary?.discovery_transport ?? "cache"}${summary?.discovery_ms != null ? ` · ${summary.discovery_ms}ms` : ""}`,
            tone: summary?.gateway_reachable ? "success" : "warning",
          },
          {
            label: "Cgroup Memory Guard",
            value: res?.memory_current_mb != null
              ? `${res.memory_current_mb}/${res.memory_max_mb ?? "—"} MB`
              : "Host Mode",
            detail: res?.openclaw_dreaming_active
              ? "Dreaming active"
              : res?.active_workload
                ? `Active: ${res.active_workload}`
                : "Headroom clear",
          },
        ]}
      />

      {/* Inline Feedback / Error */}
      {(error || feedback) && (
        <div
          role={error || !feedback?.ok ? "alert" : "status"}
          className={cn(
            "flex items-center justify-between gap-3 rounded-xl border px-4 py-2.5 text-xs",
            error || (feedback && !feedback.ok)
              ? "border-amber-500/35 bg-amber-500/8 text-amber-200"
              : "border-emerald-500/35 bg-emerald-500/8 text-emerald-200",
          )}
        >
          <div className="flex items-center gap-2">
            {error || (feedback && !feedback.ok) ? (
              <AlertCircle className="size-4 shrink-0" strokeWidth={1.5} />
            ) : (
              <CheckCircle2 className="size-4 shrink-0" strokeWidth={1.5} />
            )}
            <span>{error ?? feedback?.text}</span>
          </div>
          <button
            type="button"
            onClick={() => {
              setError(null);
              setFeedback(null);
            }}
            className="text-[11px] opacity-80 hover:opacity-100"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Navigation Tabs + Search & Filter Controls */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div
          role="tablist"
          aria-label="Capability categories"
          className="inline-flex flex-wrap items-center gap-1 rounded-lg border border-[var(--border-subtle)] bg-[var(--surface-1)] p-1"
        >
          {(
            [
              { id: "all", label: "All" },
              { id: "aoi", label: `AOI Native (${summary?.aoi_native_count ?? 0})` },
              { id: "openclaw", label: `OpenClaw Plugins (${summary?.openclaw_plugins_count ?? 0})` },
              { id: "skills", label: `Skills (${summary?.workspace_skills_count ?? 0})` },
              { id: "ownership", label: "Ownership & Continuity" },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={activeTab === tab.id}
              onClick={() => setActiveTab(tab.id)}
              className={cn(
                "rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                activeTab === tab.id
                  ? "border border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] text-[#171717] shadow-[2px_2px_0_var(--memphis-shadow)]"
                  : "border border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]",
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {activeTab !== "ownership" && (() => {
          const capTokens: ActiveFilterToken[] = [];
          if (kindFilter !== "all") {
            capTokens.push({
              id: "kind",
              label: "Kind",
              value: kindFilter.replace(/_/g, " "),
              tone: "cobalt",
              onRemove: () => setKindFilter("all"),
            });
          }
          if (statusFilter !== "all") {
            capTokens.push({
              id: "status",
              label: "State",
              value: statusFilter.replace(/_/g, " "),
              tone: "teal",
              onRemove: () => setStatusFilter("all"),
            });
          }
          if (query.trim()) {
            capTokens.push({
              id: "q",
              label: "Search",
              value: query.trim(),
              tone: "mustard",
              onRemove: () => setQuery(""),
            });
          }

          return (
            <SmartFilterBar
              searchValue={query}
              onSearchChange={setQuery}
              searchPlaceholder="Filter capabilities, plugins, or tools..."
              searchAriaLabel="Filter capabilities"
              activeTokens={capTokens}
              onClearAll={() => {
                setQuery("");
                setKindFilter("all");
                setStatusFilter("all");
              }}
              className="w-full sm:flex-1"
              controls={
                activeTab !== "skills" ? (
                  <FilterPopover
                    label="Facets"
                    activeCount={(kindFilter !== "all" ? 1 : 0) + (statusFilter !== "all" ? 1 : 0)}
                    align="right"
                    widthClassName="w-[min(90vw,360px)]"
                  >
                    {(close) => (
                      <div className="space-y-4">
                        <div className="space-y-1.5">
                          <label className="block font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--text-muted)]">
                            Capability Kind
                          </label>
                          <select
                            aria-label="Filter by kind"
                            value={kindFilter}
                            onChange={(e) => setKindFilter(e.target.value as KindFilter)}
                            className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-inset)] px-2.5 text-xs text-[var(--text-primary)]"
                          >
                            <option value="all">All kinds</option>
                            <option value="callable_tools">Callable Tools</option>
                            <option value="runtime_hook">Runtime Hooks</option>
                            <option value="channel_plugin">Channels</option>
                            <option value="provider_plugin">Providers</option>
                            <option value="unconfigured_tool_plugin">Unconfigured</option>
                          </select>
                        </div>

                        <div className="space-y-1.5">
                          <label className="block font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--text-muted)]">
                            Operational State
                          </label>
                          <select
                            aria-label="Filter by status"
                            value={statusFilter}
                            onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}
                            className="h-9 w-full rounded-lg border border-[var(--border-default)] bg-[var(--surface-inset)] px-2.5 text-xs text-[var(--text-primary)]"
                          >
                            <option value="all">All states</option>
                            <option value="operational">Operational</option>
                            <option value="awaiting_approval">Awaiting Approval</option>
                            <option value="missing_config">Missing Config</option>
                          </select>
                        </div>

                        <div className="flex items-center justify-between pt-1">
                          <button
                            type="button"
                            onClick={() => {
                              setKindFilter("all");
                              setStatusFilter("all");
                            }}
                            className="font-mono text-[11px] font-semibold text-[var(--status-danger-text)] hover:underline"
                          >
                            Clear facets
                          </button>
                          <button
                            type="button"
                            onClick={close}
                            className="aoi-btn-primary h-8 px-3 text-xs"
                          >
                            Done
                          </button>
                        </div>
                      </div>
                    )}
                  </FilterPopover>
                ) : undefined
              }
            />
          );
        })()}
      </div>

      {/* AOI Native Capabilities Section */}
      {(activeTab === "all" || activeTab === "aoi") && (
        <section className="surface-editorial overflow-hidden">
          <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
            <div className="flex items-center gap-2">
              <Layers className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                AOI Native Capabilities
              </h2>
            </div>
            <span className="font-mono-tabular text-xs text-[var(--text-muted)]">
              {filteredAoi.length} domain{filteredAoi.length === 1 ? "" : "s"}
            </span>
          </div>

          {filteredAoi.length === 0 ? (
            <div className="px-4 py-6 text-center text-xs text-[var(--text-muted)]">
              No AOI capabilities match the current filter.
            </div>
          ) : (
            <>
              <div className="divide-y divide-[var(--border-subtle)]">
                {filteredAoi.slice((aoiPage - 1) * 8, aoiPage * 8).map((cap: AoiNativeCapability) => {
                const expanded = expandedIds.has(cap.id);
                return (
                  <div key={cap.id} className="px-4 py-3.5">
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                          <button
                            type="button"
                            onClick={() => toggleExpand(cap.id)}
                            aria-expanded={expanded}
                            className="inline-flex items-center gap-1.5 text-left text-[13px] font-semibold text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
                          >
                            {expanded ? (
                              <ChevronDown className="size-3.5 text-[var(--text-muted)]" />
                            ) : (
                              <ChevronRight className="size-3.5 text-[var(--text-muted)]" />
                            )}
                            <span>{cap.name}</span>
                          </button>
                          <span className="text-[11px] text-[var(--text-muted)]">
                            AOI Native · {KIND_LABELS[cap.category] ?? cap.category}
                          </span>
                          <StatusIndicator
                            tone={cap.operational ? "ok" : "warn"}
                            label={cap.operational ? "Operational" : "Missing Config"}
                          />
                        </div>
                        <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
                          {cap.description}
                        </p>
                        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-[var(--text-muted)]">
                          <span>Primary: {cap.primary}</span>
                          <span className="font-mono-tabular">
                            Calls: {cap.stats.invocations}
                            {cap.stats.avg_latency_ms > 0 ? ` · Avg ${cap.stats.avg_latency_ms}ms` : ""}
                          </span>
                          <span>Verified: {formatTimeShort(cap.last_verified_at)}</span>
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-2">
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={busyKey === `verify:${cap.id}`}
                          onClick={() => void handleVerify(cap.id, cap.name)}
                        >
                          <Play className="size-3" strokeWidth={1.5} />
                          <span>Verify</span>
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => toggleExpand(cap.id)}
                          aria-expanded={expanded}
                        >
                          <span>{expanded ? "Hide" : "Details"}</span>
                        </Button>
                      </div>
                    </div>

                    {expanded && (
                      <div className="mt-3 space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3 text-xs">
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                          <div>
                            <div className="text-[11px] text-[var(--text-muted)]">Fallback</div>
                            <div className="mt-0.5 text-[var(--text-secondary)]">{cap.fallback}</div>
                          </div>
                          <div>
                            <div className="text-[11px] text-[var(--text-muted)]">Dependencies</div>
                            <div className="mt-0.5 text-[var(--text-secondary)]">
                              {cap.dependencies.join(", ")}
                            </div>
                          </div>
                        </div>

                        {cap.missing_config.length > 0 && (
                          <div className="rounded-md border border-amber-500/30 bg-amber-500/8 px-3 py-2 text-amber-200">
                            Missing configuration: {cap.missing_config.join("; ")}
                          </div>
                        )}

                        <div className="space-y-1.5">
                          <div className="text-[11px] font-medium text-[var(--text-muted)]">
                            Registered Tools ({cap.tools_detail.length})
                          </div>
                          <div className="divide-y divide-[var(--border-subtle)] rounded-md border border-[var(--border-subtle)]">
                            {cap.tools_detail.map((t) => (
                              <div
                                key={t.name}
                                className="flex items-center justify-between gap-2 px-3 py-2"
                              >
                                <div className="min-w-0">
                                  <span className="font-mono text-xs text-[var(--text-primary)]">
                                    {t.name}
                                  </span>
                                  <span className="ml-2 font-mono-tabular text-[11px] text-[var(--text-muted)]">
                                    {t.invocations} calls
                                    {t.last_latency_ms > 0 ? ` · ${t.last_latency_ms}ms` : ""}
                                  </span>
                                </div>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  disabled={busyKey === `tool:${t.name}`}
                                  onClick={() =>
                                    void handleToggleToolDisabled(t.name, !t.disabled_by_user)
                                  }
                                >
                                  <span>{t.disabled_by_user ? "Enable" : "Disable"}</span>
                                </Button>
                              </div>
                            ))}
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
              </div>
              <div className="px-4 pb-3">
                <PaginationControls
                  page={aoiPage}
                  pageSize={8}
                  totalItems={filteredAoi.length}
                  onPageChange={setAoiPage}
                  itemLabel="capabilities"
                />
              </div>
            </>
          )}
        </section>
      )}

      {/* OpenClaw Plugins Section */}
      {(activeTab === "all" || activeTab === "openclaw") && (
        <section className="surface-editorial overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-4 py-3">
            <div className="flex items-center gap-2">
              <Shield className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                OpenClaw Gateway Plugins
              </h2>
            </div>
            <span className="text-xs text-[var(--text-muted)]">
              Newly discovered plugins require explicit authorization before direct execution
            </span>
          </div>

          {filteredPlugins.length === 0 ? (
            <div className="px-4 py-6 text-center text-xs text-[var(--text-muted)]">
              No OpenClaw plugins match the current filter.
            </div>
          ) : (
            <>
              <div className="divide-y divide-[var(--border-subtle)]">
                {filteredPlugins.slice((pluginsPage - 1) * 8, pluginsPage * 8).map((plugin: OpenClawPluginRecord) => {
                const expanded = expandedIds.has(`oc:${plugin.id}`);
                const st = resolvePluginStatus(plugin);
                const firstReadOnlyTool = plugin.tools.find(
                  (t) => !t.mutating && t.authorized_direct && !t.disabled_by_user,
                );
                return (
                  <div key={plugin.id} className="px-4 py-3.5">
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                          <button
                            type="button"
                            onClick={() => toggleExpand(`oc:${plugin.id}`)}
                            aria-expanded={expanded}
                            className="inline-flex items-center gap-1.5 text-left text-[13px] font-semibold text-[var(--text-primary)] hover:text-[var(--accent-soft)]"
                          >
                            {expanded ? (
                              <ChevronDown className="size-3.5 text-[var(--text-muted)]" />
                            ) : (
                              <ChevronRight className="size-3.5 text-[var(--text-muted)]" />
                            )}
                            <span>{plugin.name}</span>
                          </button>
                          <span className="font-mono text-[11px] text-[var(--text-muted)]">
                            {plugin.id}
                            {plugin.version ? ` v${plugin.version}` : ""}
                          </span>
                          <span className="text-[11px] text-[var(--text-muted)]">
                            · {KIND_LABELS[plugin.classification] ?? plugin.classification} ({plugin.origin})
                          </span>
                          <StatusIndicator tone={st.tone} label={st.label} />
                        </div>

                        {plugin.description && (
                          <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
                            {plugin.description}
                          </p>
                        )}

                        {plugin.missing_config.length > 0 && (
                          <p className="text-xs text-amber-300">
                            Missing configuration: {plugin.missing_config.join("; ")}
                          </p>
                        )}

                        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-[var(--text-muted)]">
                          <span>Owner: {plugin.primary_owner}</span>
                          {plugin.tool_count > 0 && (
                            <span className="font-mono-tabular">
                              {plugin.tool_count} tools ({plugin.read_only_tool_count} read-only)
                            </span>
                          )}
                          <span className="font-mono-tabular">
                            Calls: {plugin.stats.invocations}
                            {plugin.stats.avg_latency_ms > 0
                              ? ` · Avg ${plugin.stats.avg_latency_ms}ms`
                              : ""}
                          </span>
                          {plugin.last_verified_at && (
                            <span>Verified: {formatTimeShort(plugin.last_verified_at)}</span>
                          )}
                        </div>
                      </div>

                      <div className="flex shrink-0 flex-wrap items-center gap-2">
                        {plugin.can_authorize && (
                          <Button
                            variant={plugin.authorized ? "secondary" : "primary"}
                            size="sm"
                            disabled={busyKey === `auth:${plugin.id}`}
                            onClick={() =>
                              void handleAuthorizePlugin(plugin, !plugin.authorized)
                            }
                          >
                            {plugin.authorized ? (
                              <>
                                <ShieldOff className="size-3" strokeWidth={1.5} />
                                <span>Revoke</span>
                              </>
                            ) : (
                              <>
                                <ShieldCheck className="size-3" strokeWidth={1.5} />
                                <span>Authorize</span>
                              </>
                            )}
                          </Button>
                        )}

                        {firstReadOnlyTool && (
                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={busyKey === `verify:${firstReadOnlyTool.capability_id}`}
                            onClick={() =>
                              void handleVerify(
                                firstReadOnlyTool.capability_id,
                                `${plugin.name} (${firstReadOnlyTool.tool_id})`,
                              )
                            }
                          >
                            <Play className="size-3" strokeWidth={1.5} />
                            <span>Verify</span>
                          </Button>
                        )}

                        {plugin.can_toggle_enabled && (
                          <Button
                            variant="ghost"
                            size="sm"
                            disabled={busyKey === `en:${plugin.id}`}
                            onClick={() =>
                              void handleTogglePluginEnabled(plugin, !plugin.enabled)
                            }
                            title={
                              plugin.enabled
                                ? "Disable plugin in OpenClaw Gateway"
                                : "Enable plugin in OpenClaw Gateway"
                            }
                          >
                            <Power className="size-3" strokeWidth={1.5} />
                            <span>{plugin.enabled ? "Disable" : "Enable"}</span>
                          </Button>
                        )}

                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => toggleExpand(`oc:${plugin.id}`)}
                          aria-expanded={expanded}
                        >
                          <span>{expanded ? "Hide" : "Details"}</span>
                        </Button>
                      </div>
                    </div>

                    {expanded && (
                      <div className="mt-3 space-y-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-3 text-xs">
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                          <div>
                            <div className="text-[11px] text-[var(--text-muted)]">Runtime State</div>
                            <div className="mt-0.5 font-mono text-[var(--text-secondary)]">
                              {plugin.runtime_state} · {plugin.package_name || plugin.origin}
                            </div>
                          </div>
                          <div>
                            <div className="text-[11px] text-[var(--text-muted)]">Fallback</div>
                            <div className="mt-0.5 text-[var(--text-secondary)]">
                              {plugin.fallback}
                            </div>
                          </div>
                          <div>
                            <div className="text-[11px] text-[var(--text-muted)]">
                              Authorization Policy
                            </div>
                            <div className="mt-0.5 font-mono text-[var(--text-secondary)]">
                              {plugin.authorization_status}
                            </div>
                          </div>
                        </div>

                        {plugin.tools.length > 0 ? (
                          <div className="space-y-1.5">
                            <div className="text-[11px] font-medium text-[var(--text-muted)]">
                              Plugin Tools ({plugin.tools.length})
                            </div>
                            <div className="divide-y divide-[var(--border-subtle)] rounded-md border border-[var(--border-subtle)]">
                              {plugin.tools.map((t) => (
                                <div
                                  key={t.capability_id}
                                  className="flex flex-wrap items-center justify-between gap-2 px-3 py-2"
                                >
                                  <div className="min-w-0 flex-1">
                                    <div className="flex flex-wrap items-center gap-2">
                                      <span className="font-mono text-xs text-[var(--text-primary)]">
                                        {t.tool_id}
                                      </span>
                                      <span className="text-[11px] text-[var(--text-muted)]">
                                        {t.mutating ? "State-changing (approval required)" : "Read-only"}
                                      </span>
                                      {t.disabled_by_user && (
                                        <span className="text-[11px] text-amber-300">Disabled</span>
                                      )}
                                    </div>
                                    <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                                      {t.description}
                                    </div>
                                  </div>
                                  <div className="flex items-center gap-2">
                                    <span className="font-mono-tabular text-[11px] text-[var(--text-muted)]">
                                      {t.stats.invocations} calls
                                      {t.stats.last_latency_ms
                                        ? ` · ${t.stats.last_latency_ms}ms`
                                        : ""}
                                    </span>
                                    <Button
                                      variant="ghost"
                                      size="sm"
                                      disabled={busyKey === `tool:${t.capability_id}`}
                                      onClick={() =>
                                        void handleToggleToolDisabled(
                                          t.capability_id,
                                          !t.disabled_by_user,
                                        )
                                      }
                                    >
                                      <span>{t.disabled_by_user ? "Enable" : "Disable"}</span>
                                    </Button>
                                  </div>
                                </div>
                              ))}
                            </div>
                          </div>
                        ) : (
                          <div className="text-[11px] text-[var(--text-muted)]">
                            {plugin.classification === "runtime_hook"
                              ? "Runs as an OpenClaw agent middleware hook during OpenClaw turns (not an RPC tool)."
                              : plugin.classification === "channel_plugin"
                                ? "Messaging channel integration managed by OpenClaw Gateway."
                                : plugin.classification === "unconfigured_tool_plugin"
                                  ? "No tools registered until required credentials are configured."
                                  : "No direct callable RPC tools registered."}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
              </div>
              <div className="px-4 pb-3">
                <PaginationControls
                  page={pluginsPage}
                  pageSize={8}
                  totalItems={filteredPlugins.length}
                  onPageChange={setPluginsPage}
                  itemLabel="plugins"
                />
              </div>
            </>
          )}
        </section>
      )}

      {/* Shared Workspace Skills Tab */}
      {activeTab === "skills" && (
        <section className="surface-editorial overflow-hidden">
          <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
            <div className="flex items-center gap-2">
              <Wrench className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                Shared Workspace Skills (SKILL.md)
              </h2>
            </div>
            <span className="text-xs text-[var(--text-muted)]">
              Loaded on demand · instruction-only trust boundary
            </span>
          </div>

          <div className="divide-y divide-[var(--border-subtle)]">
            {filteredSkills.slice((skillsPage - 1) * 10, skillsPage * 10).map((skill) => (
              <div
                key={skill.slug}
                className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="text-[13px] font-medium text-[var(--text-primary)]">
                      {skill.name}
                    </span>
                    <span className="font-mono text-[11px] text-[var(--text-muted)]">
                      {skill.slug}
                    </span>
                  </div>
                  {skill.description && (
                    <p className="text-xs text-[var(--text-secondary)]">
                      {skill.description}
                    </p>
                  )}
                </div>
                {onAskFriday && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() =>
                      onAskFriday(
                        `Read OpenClaw workspace skill '${skill.slug}' and summarize when to use it.`,
                      )
                    }
                  >
                    <span>Inspect in Friday</span>
                  </Button>
                )}
              </div>
            ))}
          </div>
          <div className="px-4 pb-3">
            <PaginationControls
              page={skillsPage}
              pageSize={10}
              totalItems={filteredSkills.length}
              onPageChange={setSkillsPage}
              itemLabel="skills"
            />
          </div>
        </section>
      )}

      {/* Ownership Matrix, Web <-> Telegram Continuity & Resource Coordination */}
      {activeTab === "ownership" && (
        <div className="space-y-5">
          {/* Continuity & Resource Summary */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <section className="surface-editorial space-y-3 p-4">
              <div className="flex items-center gap-2">
                <Lock className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                  Web &harr; Telegram Continuity &amp; Task Boundaries
                </h2>
              </div>
              <dl className="space-y-2 text-xs">
                <div className="flex justify-between gap-3 border-b border-[var(--border-subtle)] pb-2">
                  <dt className="text-[var(--text-muted)]">Web Chat Store</dt>
                  <dd className="text-right font-mono text-[var(--text-secondary)]">
                    {continuity?.web_primary_store}
                  </dd>
                </div>
                <div className="flex justify-between gap-3 border-b border-[var(--border-subtle)] pb-2">
                  <dt className="text-[var(--text-muted)]">Telegram Live Channel</dt>
                  <dd className="text-right font-mono text-[var(--text-secondary)]">
                    {continuity?.telegram_session?.key || continuity?.telegram_live_channel}
                  </dd>
                </div>
                <div className="flex justify-between gap-3 border-b border-[var(--border-subtle)] pb-2">
                  <dt className="text-[var(--text-muted)]">Inbound Mirroring</dt>
                  <dd className="text-right text-[var(--text-secondary)]">
                    {continuity?.inbound_mirror}
                  </dd>
                </div>
                <div className="flex justify-between gap-3 border-b border-[var(--border-subtle)] pb-2">
                  <dt className="text-[var(--text-muted)]">Workboard Separation</dt>
                  <dd className="text-right text-[var(--text-secondary)]">
                    {continuity?.workboard_boundary}
                  </dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-[var(--text-muted)]">Anti-Loop Guard</dt>
                  <dd className="text-right text-emerald-300">
                    {continuity?.circular_sync_guard}
                  </dd>
                </div>
              </dl>
            </section>

            <section className="surface-editorial space-y-3 p-4">
              <div className="flex items-center gap-2">
                <Cpu className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                  Cgroup Memory &amp; Workload Coordination
                </h2>
              </div>
              <dl className="space-y-2 text-xs">
                <div className="flex justify-between gap-3 border-b border-[var(--border-subtle)] pb-2">
                  <dt className="text-[var(--text-muted)]">AOI Cgroup Current / Peak / Max</dt>
                  <dd className="font-mono-tabular text-[var(--text-primary)]">
                    {res?.memory_current_mb ?? "—"} / {res?.memory_peak_mb ?? "—"} /{" "}
                    {res?.memory_max_mb ?? "—"} MB
                  </dd>
                </div>
                <div className="flex justify-between gap-3 border-b border-[var(--border-subtle)] pb-2">
                  <dt className="text-[var(--text-muted)]">Host Available RAM</dt>
                  <dd className="font-mono-tabular text-[var(--text-secondary)]">
                    {res?.host_available_mb != null ? `${res.host_available_mb} MB` : "—"}
                  </dd>
                </div>
                <div className="flex justify-between gap-3 border-b border-[var(--border-subtle)] pb-2">
                  <dt className="text-[var(--text-muted)]">Cgroup Limit / OOM Events</dt>
                  <dd className="font-mono-tabular text-[var(--text-secondary)]">
                    max: {res?.memory_events?.max ?? 0} · oom_kill:{" "}
                    {res?.memory_events?.oom_kill ?? 0}
                  </dd>
                </div>
                <div className="flex justify-between gap-3 border-b border-[var(--border-subtle)] pb-2">
                  <dt className="text-[var(--text-muted)]">Memory Pressure (avg10)</dt>
                  <dd className="font-mono-tabular text-[var(--text-secondary)]">
                    some: {res?.pressure_some_avg10 ?? 0} · full: {res?.pressure_full_avg10 ?? 0}
                  </dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-[var(--text-muted)]">OpenClaw Memory-Dreaming</dt>
                  <dd className="text-[var(--text-secondary)]">
                    {res?.openclaw_dreaming_active
                      ? "Running (AOI curation deferred)"
                      : "Idle (03:00 WIB · AOI curation 03:30 WIB)"}
                  </dd>
                </div>
              </dl>
            </section>
          </div>

          {/* Authoritative Ownership Matrix Table */}
          <section className="surface-editorial overflow-hidden">
            <div className="border-b border-[var(--border-subtle)] px-4 py-3">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                Authoritative Capability Ownership Matrix
              </h2>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-[var(--border-subtle)] text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
                    <th className="px-4 py-2.5 font-medium">Domain</th>
                    <th className="px-4 py-2.5 font-medium">Primary Owner</th>
                    <th className="px-4 py-2.5 font-medium">Complement / Fallback</th>
                    <th className="px-4 py-2.5 font-medium">Rationale</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {(registry?.ownership_matrix ?? []).map((row) => (
                    <tr key={row.domain} className="align-top">
                      <td className="px-4 py-3 font-medium text-[var(--text-primary)]">
                        {row.domain}
                      </td>
                      <td className="px-4 py-3 text-[var(--text-secondary)]">{row.primary}</td>
                      <td className="px-4 py-3 text-[var(--text-muted)]">{row.complement}</td>
                      <td className="px-4 py-3 text-[var(--text-muted)]">{row.rationale}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}

export default CapabilitiesManagerView;
