import * as React from "react";
import { motion } from "motion/react";
import { Server, ShieldAlert, Terminal, X } from "lucide-react";

import { asRecord } from "@/components/situation/pulse-helpers";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { usePrefersReducedMotion } from "@/components/ui/tree-nav-utils/use-typewriter";
import { ApiAuthError, nexusApi } from "@/lib/api";
import { formatShortTimestamp, stripEmojis } from "@/lib/humanize";
import { cn } from "@/lib/utils";
import type {
  NodeActionResult,
  NodeInfo,
  SentinelReport,
} from "@/types/nexus";

export interface NodeInspectorDrawerProps {
  node: NodeInfo | null;
  sentinel: SentinelReport | null;
  onClose: () => void;
  onActionResult?: (result: NodeActionResult) => void;
  onAuthRequired: () => void;
}

const PC_LAUNCH_APPS = ["steam", "discord", "spotify", "code"] as const;

const PC_KILL_PROCESSES = [
  "steam",
  "VALORANT",
  "LeagueClient",
  "cs2",
  "GenshinImpact",
  "RobloxPlayerBeta",
  "chrome",
  "discord",
  "spotify",
  "code",
] as const;

interface DoctorCheckRow {
  name: string;
  status: string;
  detail: string;
}

function extractDoctorChecks(output: unknown): DoctorCheckRow[] | null {
  const obj = asRecord(output);
  if (!obj) {
    return null;
  }
  const rawList = Array.isArray(obj.checks)
    ? obj.checks
    : Array.isArray(obj.results)
      ? obj.results
      : null;
  if (!rawList) {
    return null;
  }

  return rawList.map((entry, idx) => {
    const rec = asRecord(entry);
    if (!rec) {
      return {
        name: `check_${idx + 1}`,
        status: "INFO",
        detail: stripEmojis(String(entry)),
      };
    }
    const name = stripEmojis(
      String(rec.name ?? rec.check ?? rec.id ?? `check_${idx + 1}`),
    );
    const status =
      typeof rec.status === "string"
        ? stripEmojis(rec.status)
        : typeof rec.ok === "boolean"
          ? rec.ok
            ? "PASS"
            : "FAIL"
          : "INFO";
    const detail = stripEmojis(
      String(rec.detail ?? rec.message ?? rec.summary ?? rec.output ?? ""),
    );
    return { name, status, detail };
  });
}

function ActionOutputView({ result }: { result: NodeActionResult }) {
  const checks =
    result.action === "doctor_heal" ? extractDoctorChecks(result.output) : null;

  if (checks && checks.length > 0) {
    return (
      <div className="overflow-hidden rounded-lg border border-[var(--border-subtle)]">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-[var(--border-subtle)] bg-[var(--surface-2)] text-[var(--text-secondary)]">
              <th className="px-3 py-2 font-medium">Check</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium">Detail</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border-subtle)] font-mono-tabular">
            {checks.map((row) => (
              <tr key={row.name} className="bg-[var(--bg-base)]">
                <td className="px-3 py-2 text-[var(--text-primary)]">
                  {row.name}
                </td>
                <td
                  className={cn(
                    "px-3 py-2 font-medium",
                    row.status.toUpperCase().includes("FAIL")
                      ? "text-[#f87171]"
                      : row.status.toUpperCase().includes("WARN")
                        ? "text-[#facc15]"
                        : "text-[#4ade80]",
                  )}
                >
                  {row.status}
                </td>
                <td className="px-3 py-2 text-[var(--text-secondary)]">
                  {row.detail}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  const formatted = stripEmojis(
    typeof result.output === "string"
      ? result.output
      : JSON.stringify(result.output, null, 2),
  );

  return (
    <pre className="max-h-56 overflow-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-3 font-mono-tabular text-xs leading-relaxed text-[var(--text-primary)]">
      {formatted}
    </pre>
  );
}

export function NodeInspectorDrawer({
  node,
  sentinel,
  onClose,
  onActionResult,
  onAuthRequired,
}: NodeInspectorDrawerProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [killTarget, setKillTarget] = React.useState<string>(
    PC_KILL_PROCESSES[0],
  );
  const [runningKey, setRunningKey] = React.useState<string | null>(null);
  const [lastResult, setLastResult] = React.useState<NodeActionResult | null>(
    null,
  );
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);

  const mountedRef = React.useRef(true);
  const activeNodeNameRef = React.useRef<string | null>(node?.name ?? null);
  const requestTokenRef = React.useRef(0);

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  React.useEffect(() => {
    activeNodeNameRef.current = node?.name ?? null;
    requestTokenRef.current += 1;
    setLastResult(null);
    setErrorMessage(null);
    setRunningKey(null);
  }, [node?.name]);

  React.useEffect(() => {
    if (!node) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [node, onClose]);

  if (!node) {
    return null;
  }

  const executeAction = async (action: string, target?: string) => {
    const targetNodeName = node.name;
    const requestToken = requestTokenRef.current;
    const key = target ? `${action}:${target}` : action;
    setRunningKey(key);
    setErrorMessage(null);
    try {
      const result =
        target !== undefined
          ? await nexusApi.runNodeAction(targetNodeName, action, target)
          : await nexusApi.runNodeAction(targetNodeName, action);
      if (
        !mountedRef.current ||
        activeNodeNameRef.current !== targetNodeName ||
        requestTokenRef.current !== requestToken
      ) {
        return;
      }
      setLastResult(result);
      onActionResult?.(result);
    } catch (error) {
      if (
        !mountedRef.current ||
        activeNodeNameRef.current !== targetNodeName ||
        requestTokenRef.current !== requestToken
      ) {
        return;
      }
      if (error instanceof ApiAuthError) {
        onAuthRequired();
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : "Node action failed",
        );
      }
    } finally {
      if (
        mountedRef.current &&
        activeNodeNameRef.current === targetNodeName &&
        requestTokenRef.current === requestToken
      ) {
        setRunningKey(null);
      }
    }
  };

  const isBusy = runningKey !== null;

  return (
    <motion.aside
      key={node.name}
      initial={reducedMotion ? false : { x: 28, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
      aria-label={`Node inspector for ${node.name}`}
      className="fixed inset-y-0 right-0 z-40 flex w-full max-w-md flex-col border-l border-[var(--border-default)] bg-[var(--surface-1)] text-[var(--text-primary)] shadow-2xl"
    >
      <div className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-subtle)] px-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <Server
            className="size-4 shrink-0 text-[var(--text-secondary)]"
            strokeWidth={1.5}
          />
          <h2 className="truncate font-mono text-sm font-medium text-[var(--text-primary)]">
            {node.name}
          </h2>
          <Badge variant={node.online ? "success" : "neutral"}>
            {node.online ? "Online" : "Offline"}
          </Badge>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close node inspector"
          className="inline-flex size-9 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] text-[var(--text-secondary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:text-[var(--text-primary)]"
        >
          <X className="size-4" strokeWidth={1.5} />
        </button>
      </div>

      <ScrollArea className="min-h-0 flex-1">
        <div className="space-y-5 p-4">
          <dl className="grid grid-cols-2 gap-3 border-b border-[var(--border-subtle)] pb-4 text-[13px]">
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-2.5">
              <dt className="text-xs text-[var(--text-secondary)]">
                Tailscale IP
              </dt>
              <dd className="mt-1 font-mono-tabular text-[13px] text-[var(--text-primary)]">
                {node.ip}
              </dd>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-2.5">
              <dt className="text-xs text-[var(--text-secondary)]">OS / Role</dt>
              <dd className="mt-1 truncate text-[13px] text-[var(--text-primary)]">
                {node.os} · {node.role}
              </dd>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-2.5">
              <dt className="text-xs text-[var(--text-secondary)]">Latency</dt>
              <dd className="mt-1 font-mono-tabular text-[13px] text-[var(--text-primary)]">
                {node.latency_ms !== null ? `${node.latency_ms} ms` : "—"}
              </dd>
            </div>
            <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-2.5">
              <dt className="text-xs text-[var(--text-secondary)]">Last Seen</dt>
              <dd className="mt-1 truncate font-mono-tabular text-[13px] text-[var(--text-primary)]">
                {node.last_seen ? formatShortTimestamp(node.last_seen) : "—"}
              </dd>
            </div>
          </dl>

          {node.name === "vps" && sentinel && (
            <section
              aria-label="Sentinel audit"
              className="space-y-3 border-b border-[var(--border-subtle)] pb-4"
            >
              <h3 className="text-[13px] font-medium text-[var(--text-primary)]">
                Sentinel Telemetry
              </h3>
              <div className="grid grid-cols-2 gap-3 text-[13px]">
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-2.5">
                  <span className="block text-xs text-[var(--text-secondary)]">
                    Listening Ports
                  </span>
                  <span className="mt-1 block font-mono-tabular text-xs text-[var(--text-primary)]">
                    {sentinel.listening_ports.length > 0
                      ? sentinel.listening_ports.join(", ")
                      : "None"}
                  </span>
                </div>
                <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)]/60 p-2.5">
                  <span className="block text-xs text-[var(--text-secondary)]">
                    SSH Auth Audit
                  </span>
                  <span
                    className={cn(
                      "mt-1 block font-mono-tabular text-xs font-medium",
                      sentinel.ssh_failed_count > 0
                        ? "text-[#facc15]"
                        : "text-[var(--text-primary)]",
                    )}
                  >
                    {sentinel.ssh_failed_count} failed
                  </span>
                </div>
              </div>
              {sentinel.alerts.length > 0 && (
                <ul className="space-y-1.5 rounded-lg border border-[var(--status-warning)]/30 bg-[var(--status-warning-bg)] p-3 text-xs">
                  {sentinel.alerts.map((alert) => (
                    <li
                      key={alert}
                      className="flex items-start gap-2 text-[#fde047]"
                    >
                      <ShieldAlert
                        className="mt-0.5 size-4 shrink-0"
                        strokeWidth={1.5}
                      />
                      <span>{stripEmojis(alert)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}

          <section aria-label="Node actions" className="space-y-3">
            <h3 className="text-[13px] font-medium text-[var(--text-primary)]">
              Allowlisted Actions
            </h3>

            {node.name === "vps" && (
              <button
                type="button"
                disabled={isBusy}
                onClick={() => void executeAction("doctor_heal")}
                className="inline-flex min-h-[40px] w-full items-center justify-between rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3.5 py-2 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-strong)] hover:bg-[var(--surface-3)] disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span>Run friday-doctor --heal</span>
                <span className="font-mono-tabular text-xs text-[var(--text-secondary)]">
                  {runningKey === "doctor_heal" ? "running..." : "doctor_heal"}
                </span>
              </button>
            )}

            {node.name === "fedora" && (
              <button
                type="button"
                disabled={isBusy}
                onClick={() => void executeAction("kulon_sync")}
                className="inline-flex min-h-[40px] w-full items-center justify-between rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3.5 py-2 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-strong)] hover:bg-[var(--surface-3)] disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span>Sync UNDIRA Kulon</span>
                <span className="font-mono-tabular text-xs text-[var(--text-secondary)]">
                  {runningKey === "kulon_sync" ? "running..." : "kulon_sync"}
                </span>
              </button>
            )}

            {node.name === "DESKTOP-8M96RAT" && (
              <div className="space-y-3">
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => void executeAction("pc_stats")}
                  className="inline-flex min-h-[40px] w-full items-center justify-between rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3.5 py-2 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-strong)] hover:bg-[var(--surface-3)] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <span>Inspect Processes</span>
                  <span className="font-mono-tabular text-xs text-[var(--text-secondary)]">
                    {runningKey === "pc_stats" ? "running..." : "pc_stats"}
                  </span>
                </button>

                <div className="space-y-1.5">
                  <span className="block text-xs text-[var(--text-secondary)]">
                    Quick Launch
                  </span>
                  <div className="grid grid-cols-2 gap-2">
                    {PC_LAUNCH_APPS.map((app) => (
                      <button
                        key={app}
                        type="button"
                        disabled={isBusy}
                        onClick={() => void executeAction("pc_launch", app)}
                        className="min-h-[38px] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-1.5 font-mono text-[13px] text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:bg-[var(--surface-2)] disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {app}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-2 border-t border-[var(--border-subtle)] pt-3">
                  <label
                    htmlFor="pc-kill-select"
                    className="block text-xs text-[var(--text-secondary)]"
                  >
                    Allowlisted process to terminate
                  </label>
                  <div className="flex items-center gap-2">
                    <select
                      id="pc-kill-select"
                      value={killTarget}
                      onChange={(event) => setKillTarget(event.target.value)}
                      className="h-9 min-w-0 flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--bg-base)] px-2.5 font-mono text-[13px] text-[var(--text-primary)] focus:border-[var(--accent-signal)] focus:outline-none"
                    >
                      {PC_KILL_PROCESSES.map((proc) => (
                        <option key={proc} value={proc}>
                          {proc}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => void executeAction("pc_kill", killTarget)}
                      className="h-9 shrink-0 rounded-lg border border-[var(--border-default)] bg-[var(--surface-2)] px-3 text-[13px] font-medium text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--status-danger)] hover:text-[#f87171] disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      Kill Process
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-2 border-t border-[var(--border-subtle)] pt-3">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void executeAction("pc_lock")}
                    className="min-h-[38px] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-1.5 text-[13px] text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:bg-[var(--surface-2)] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    Lock PC
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void executeAction("pc_sleep")}
                    className="min-h-[38px] rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] px-3 py-1.5 text-[13px] text-[var(--text-primary)] transition-colors duration-150 hover:border-[var(--border-default)] hover:bg-[var(--surface-2)] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    Sleep PC
                  </button>
                </div>
              </div>
            )}

            {node.name !== "vps" &&
              node.name !== "fedora" &&
              node.name !== "DESKTOP-8M96RAT" && (
                <p className="text-[13px] text-[var(--text-secondary)]">
                  No remote actions configured for this peer.
                </p>
              )}
          </section>

          {errorMessage && (
            <div
              role="alert"
              className="rounded-lg border border-[var(--status-danger)]/40 bg-[var(--status-danger-bg)] px-3.5 py-2.5 text-[13px] text-[#fca5a5]"
            >
              {errorMessage}
            </div>
          )}

          {lastResult && (
            <section aria-label="Action output" className="space-y-2">
              <div className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
                <Terminal className="size-3.5" strokeWidth={1.5} />
                <span className="font-mono-tabular">
                  {lastResult.node} · {lastResult.action}
                </span>
              </div>
              <ActionOutputView result={lastResult} />
            </section>
          )}
        </div>
      </ScrollArea>
    </motion.aside>
  );
}

export default NodeInspectorDrawer;
