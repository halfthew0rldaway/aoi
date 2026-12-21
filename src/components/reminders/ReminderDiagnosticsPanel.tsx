import * as React from "react";
import {
  Activity,
  AlertOctagon,
  CheckCircle2,
  PhoneCall,
  RefreshCw,
  RotateCcw,
  Server,
} from "lucide-react";

import { PaginationControls } from "@/components/ui/pagination-controls";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { PhoneRingStatusResponse, ReminderDiagnostics } from "@/types/nexus";

export interface ReminderDiagnosticsPanelProps {
  onAuthRequired: () => void;
}

function fmtTs(ms: number | null | undefined): string {
  if (!ms) return "—";
  try {
    return new Date(ms).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  } catch {
    return String(ms);
  }
}

export function ReminderDiagnosticsPanel({ onAuthRequired }: ReminderDiagnosticsPanelProps) {
  const [diag, setDiag] = React.useState<ReminderDiagnostics | null>(null);
  const [phoneStatus, setPhoneStatus] = React.useState<PhoneRingStatusResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [busyDlqId, setBusyDlqId] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [dlqPage, setDlqPage] = React.useState(1);
  const [failPage, setFailPage] = React.useState(1);

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const [res, pRes] = await Promise.all([
        nexusApi.fetchReminderDiagnostics(),
        nexusApi.fetchPhoneRingStatus().catch(() => null),
      ]);
      setDiag(res);
      setPhoneStatus(pRes);
      const maxDlqPages = Math.max(1, Math.ceil(res.dead_letters.length / 5));
      const maxFailPages = Math.max(1, Math.ceil(res.recent_failures.length / 5));
      setDlqPage((p) => Math.min(p, maxDlqPages));
      setFailPage((p) => Math.min(p, maxFailPages));
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setNotice(err instanceof Error ? err.message : "Failed to load scheduler diagnostics.");
      }
    } finally {
      setLoading(false);
    }
  }, [onAuthRequired]);

  React.useEffect(() => {
    void load();
  }, [load]);

  const handleRequeue = async (dlqId: string) => {
    setBusyDlqId(dlqId);
    setNotice(null);
    try {
      await nexusApi.requeueReminderDeadLetter(dlqId);
      setNotice(`Dead-letter ${dlqId} requeued into scheduler.`);
      await load();
    } catch (err) {
      if (err instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setNotice(err instanceof Error ? err.message : "Requeue failed.");
      }
    } finally {
      setBusyDlqId(null);
    }
  };

  if (loading && !diag) {
    return (
      <div className="flex flex-1 items-center justify-center p-8 text-sm text-[var(--text-secondary)]">
        <RefreshCw className="mr-2 size-4 animate-spin" />
        Loading scheduler diagnostics…
      </div>
    );
  }

  if (!diag) {
    return (
      <div className="flex flex-1 items-center justify-center p-6">
        <div role="alert" className="space-y-3 rounded-[10px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-5 text-center shadow-[var(--shadow-memphis-sm)]">
          <p className="text-xs text-[var(--text-secondary)]">{notice ?? "Diagnostics unavailable."}</p>
          <button
            type="button"
            onClick={() => void load()}
            className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-3 font-display text-xs font-bold text-[#171717]"
          >
            <RefreshCw className="size-3.5" />
            <span>Retry</span>
          </button>
        </div>
      </div>
    );
  }

  const PAGE_SIZE = 5;
  const dlqSlice = diag.dead_letters.slice((dlqPage - 1) * PAGE_SIZE, dlqPage * PAGE_SIZE);
  const failSlice = diag.recent_failures.slice((failPage - 1) * PAGE_SIZE, failPage * PAGE_SIZE);
  const channelRows = Object.entries(diag.channels_7d);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-4 sm:p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="font-display text-base font-bold text-[var(--text-primary)]">
            Scheduler, Delivery &amp; Dead-Letter Diagnostics
          </h2>
          <p className="text-xs text-[var(--text-secondary)]">
            Live SQLite job leases, retry queue, 7-day channel telemetry, and last phone call record.
          </p>
        </div>
        <button
          type="button"
          disabled={loading}
          onClick={() => void load()}
          className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-3 font-display text-xs font-bold text-[var(--text-primary)] shadow-[var(--shadow-memphis-xs)] disabled:opacity-40"
        >
          <RefreshCw className={cn("size-3.5", loading && "animate-spin")} />
          <span>Refresh</span>
        </button>
      </div>

      {diag.last_scheduler_loop_error && (
        <div
          role="alert"
          className="mb-4 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-coral)] px-3.5 py-2.5 font-mono text-xs text-white"
        >
          Scheduler loop error: {diag.last_scheduler_loop_error}
        </div>
      )}

      {notice && (
        <div
          role="status"
          className="mb-4 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-3 py-2 font-mono text-xs font-bold text-[#171717]"
        >
          {notice}
        </div>
      )}

      {/* KPI Strip */}
      <div className="mb-5 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-xs)]">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
              Scheduler Worker
            </span>
            <Server className="size-4 text-[var(--memphis-teal)]" />
          </div>
          <div className="mt-1.5 truncate font-mono text-xs font-bold text-[var(--text-primary)]">
            {diag.scheduler.worker_id}
          </div>
          <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
            Next fire: <span className="font-mono">{fmtTs(diag.scheduler.next_run_at_ms)}</span>
          </div>
        </div>

        <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-xs)]">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
              Overdue / Queued Jobs
            </span>
            <Activity className="size-4 text-[var(--memphis-cobalt)]" />
          </div>
          <div className="mt-1.5 font-mono-tabular text-xl font-bold text-[var(--text-primary)]">
            {diag.scheduler.overdue_pending} overdue · {diag.scheduler.counts.queued ?? 0} queued
          </div>
          <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
            Delivered jobs: <span className="font-mono">{diag.scheduler.counts.delivered ?? 0}</span>
          </div>
        </div>

        <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-xs)]">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
              Dead-Letter Queue
            </span>
            <AlertOctagon
              className={cn(
                "size-4",
                diag.scheduler.open_dead_letters > 0 ? "text-[var(--memphis-coral)]" : "text-[var(--memphis-teal)]",
              )}
            />
          </div>
          <div className="mt-1.5 font-mono-tabular text-xl font-bold text-[var(--text-primary)]">
            {diag.scheduler.open_dead_letters}
          </div>
          <div className="mt-1 text-[11px] text-[var(--text-secondary)]">
            Sync seq: <span className="font-mono">#{diag.latest_event_seq}</span>
          </div>
        </div>

        <div className="rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] p-3.5 shadow-[var(--shadow-memphis-xs)]">
          <div className="flex items-center justify-between">
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
              Phone Wake-Up Ring
            </span>
            <PhoneCall className="size-4 text-[var(--memphis-mustard)]" />
          </div>
          <div className="mt-1.5 font-mono text-xs font-bold text-[var(--text-primary)]">
            {phoneStatus
              ? phoneStatus.ready_to_dial
                ? "READY"
                : diag.phone_call_enabled
                  ? "GATED (KILL-SWITCH / ENV)"
                  : "OFF"
              : diag.phone_call_enabled
                ? "ENABLED (UNVERIFIED ENV)"
                : "OFF"}{" "}
            · {diag.verified_phone_masked ?? "Unverified"}
          </div>
          <div className="mt-1 truncate text-[11px] text-[var(--text-secondary)]">
            {diag.last_phone_call
              ? `Last: ${diag.last_phone_call.result} (${fmtTs(diag.last_phone_call.attempted_at_ms)})`
              : "No outbound calls logged"}
          </div>
        </div>
      </div>

      {/* Phase N5: Live Channel Presence & Grouping Status */}
      {diag.channel_presence && (
        <div className="mb-5 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] px-3.5 py-2.5 shadow-[var(--shadow-memphis-xs)]">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
              Channel Presence
            </span>
            {(["web", "desktop", "telegram"] as const).map((ch) => {
              const info = diag.channel_presence?.[ch];
              return (
                <span
                  key={ch}
                  className={cn(
                    "inline-flex items-center gap-1 rounded-[4px] border border-[var(--memphis-ink-border)] px-2 py-0.5 font-mono text-[10.5px] font-bold uppercase",
                    info?.focused
                      ? "bg-[var(--memphis-mint)] text-[#171717]"
                      : info?.available
                        ? "bg-[var(--surface-2)] text-[var(--text-primary)]"
                        : "bg-[var(--surface-2)] text-[var(--text-muted)]",
                  )}
                >
                  <span>{ch}</span>
                  <span>
                    {info?.focused
                      ? "· focused"
                      : info?.available
                        ? `· live (${info.connected_subscribers})`
                        : "· offline"}
                  </span>
                </span>
              );
            })}
          </div>
          <div className="font-mono text-[10.5px] text-[var(--text-secondary)]">
            Grouping: {diag.grouping_enabled === false ? "OFF" : `ON (${diag.grouping_window_min ?? 5}m)`} ·
            Cross-Device Dedup: {diag.cross_device_dedup_enabled === false ? "OFF" : "ON"}
          </div>
        </div>
      )}

      {/* 7-Day Channel Stats Table */}
      <div className="mb-5 overflow-hidden rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)]">
        <div className="border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-4 py-2.5 font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
          7-Day Delivery Telemetry by Channel
        </div>
        {channelRows.length === 0 ? (
          <div className="p-4 text-xs text-[var(--text-secondary)]">
            No delivery attempts recorded in the last 7 days yet.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[440px] text-left text-xs">
            <thead className="border-b border-[var(--border-subtle)] bg-[var(--bg-base)] font-mono text-[10px] uppercase text-[var(--text-muted)]">
              <tr>
                <th className="px-4 py-2">Channel</th>
                <th className="px-4 py-2 text-right">Sent / OK</th>
                <th className="px-4 py-2 text-right">Failed</th>
                <th className="px-4 py-2 text-right">Deferred / Blocked</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)] font-mono-tabular">
              {channelRows.map(([ch, stats]) => {
                const okCount =
                  (stats.sent ?? 0) +
                  (stats.initiated ?? 0) +
                  (stats.ring_completed_unanswered ?? 0) +
                  (stats.answered_and_hung_up ?? 0);
                const failCount = (stats.failed ?? 0) + (stats.carrier_rejected ?? 0);
                const deferCount = (stats.suppressed_quiet_hours ?? 0) + (stats.blocked_policy ?? 0);
                return (
                  <tr key={ch}>
                    <td className="px-4 py-2 font-display font-semibold capitalize text-[var(--text-primary)]">
                      {ch.replace("_", " ")}
                    </td>
                    <td className="px-4 py-2 text-right text-[var(--memphis-teal)]">{okCount}</td>
                    <td className="px-4 py-2 text-right text-[var(--memphis-coral)]">{failCount}</td>
                    <td className="px-4 py-2 text-right text-[var(--text-secondary)]">{deferCount}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          </div>
        )}
      </div>

      {diag.scheduler.recent_errors && diag.scheduler.recent_errors.length > 0 && (
        <div className="mb-5 overflow-hidden rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-xs)]">
          <div className="border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-4 py-2 font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
            Recent Scheduler Job Errors ({diag.scheduler.recent_errors.length})
          </div>
          <ul className="divide-y divide-[var(--border-subtle)]">
            {diag.scheduler.recent_errors.slice(0, 6).map((se) => (
              <li key={se.job_id} className="flex items-center justify-between gap-2 px-4 py-2 font-mono text-[11px]">
                <span className="min-w-0 truncate text-[var(--memphis-coral)]">
                  {se.job_type}/{se.entity_id}: {se.error}
                </span>
                <span className="shrink-0 text-[10px] text-[var(--text-muted)]">{fmtTs(se.updated_at_ms)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Dead-Letter Queue + Recent Failures */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
        <div className="overflow-hidden rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)]">
          <div className="border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-4 py-2.5 font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
            Dead-Letter Queue ({diag.dead_letters.length})
          </div>
          {diag.dead_letters.length === 0 ? (
            <div className="flex items-center gap-2 p-4 text-xs text-[var(--text-secondary)]">
              <CheckCircle2 className="size-4 text-[var(--memphis-teal)]" />
              <span>No dead-lettered jobs.</span>
            </div>
          ) : (
            <>
              <ul className="divide-y divide-[var(--border-subtle)]">
                {dlqSlice.map((dlq) => (
                  <li key={dlq.id} className="flex items-start justify-between gap-3 px-4 py-2.5 text-xs">
                    <div className="min-w-0 flex-1">
                      <div className="font-mono font-bold text-[var(--text-primary)]">
                        {dlq.entity_id} · {dlq.attempts} attempts
                      </div>
                      <div className="mt-0.5 truncate text-[11px] text-[var(--memphis-coral)]">
                        {dlq.last_error}
                      </div>
                      <div className="mt-0.5 font-mono text-[10px] text-[var(--text-muted)]">
                        Failed {fmtTs(dlq.failed_at_ms)}
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={busyDlqId === dlq.id}
                      onClick={() => void handleRequeue(dlq.id)}
                      className="inline-flex h-7 shrink-0 items-center gap-1 rounded-[5px] border-2 border-[var(--memphis-ink-border)] bg-[var(--memphis-mustard)] px-2 font-display text-[11px] font-bold text-[#171717] disabled:opacity-40"
                    >
                      <RotateCcw className="size-3" />
                      <span>Requeue</span>
                    </button>
                  </li>
                ))}
              </ul>
              {diag.dead_letters.length > PAGE_SIZE && (
                <PaginationControls
                  page={dlqPage}
                  pageSize={PAGE_SIZE}
                  totalItems={diag.dead_letters.length}
                  onPageChange={setDlqPage}
                  itemLabel="dead letters"
                  className="border-t border-[var(--border-subtle)] px-4 py-2"
                />
              )}
            </>
          )}
        </div>

        <div className="overflow-hidden rounded-[8px] border-2 border-[var(--memphis-ink-border)] bg-[var(--surface-1)] shadow-[var(--shadow-memphis-sm)]">
          <div className="border-b-2 border-[var(--memphis-ink-border)] bg-[var(--surface-2)] px-4 py-2.5 font-display text-xs font-bold uppercase tracking-wider text-[var(--text-primary)]">
            Recent Delivery Failures ({diag.recent_failures.length})
          </div>
          {diag.recent_failures.length === 0 ? (
            <div className="flex items-center gap-2 p-4 text-xs text-[var(--text-secondary)]">
              <CheckCircle2 className="size-4 text-[var(--memphis-teal)]" />
              <span>Zero recent delivery failures.</span>
            </div>
          ) : (
            <>
              <ul className="divide-y divide-[var(--border-subtle)]">
                {failSlice.map((f) => (
                  <li key={f.id} className="px-4 py-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-bold text-[var(--text-primary)]">
                        {f.channel} · {f.reminder_id}
                      </span>
                      <span className="font-mono text-[10px] text-[var(--text-muted)]">
                        {fmtTs(f.attempted_at_ms)}
                      </span>
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--memphis-coral)]">
                      {f.failure_reason ?? f.result}
                    </div>
                  </li>
                ))}
              </ul>
              {diag.recent_failures.length > PAGE_SIZE && (
                <PaginationControls
                  page={failPage}
                  pageSize={PAGE_SIZE}
                  totalItems={diag.recent_failures.length}
                  onPageChange={setFailPage}
                  itemLabel="failures"
                  className="border-t border-[var(--border-subtle)] px-4 py-2"
                />
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export default ReminderDiagnosticsPanel;
