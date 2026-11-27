import * as React from "react";
import { ShieldAlert, Terminal, X } from "lucide-react";

import { asRecord } from "@/components/situation/pulse-helpers";
import { ApiAuthError, nexusApi } from "@/lib/api";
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
        detail: String(entry),
      };
    }
    const name = String(rec.name ?? rec.check ?? rec.id ?? `check_${idx + 1}`);
    const status =
      typeof rec.status === "string"
        ? rec.status
        : typeof rec.ok === "boolean"
          ? rec.ok
            ? "PASS"
            : "FAIL"
          : "INFO";
    const detail = String(
      rec.detail ?? rec.message ?? rec.summary ?? rec.output ?? "",
    );
    return { name, status, detail };
  });
}

function ActionOutputView({ result }: { result: NodeActionResult }) {
  const checks =
    result.action === "doctor_heal" ? extractDoctorChecks(result.output) : null;

  if (checks && checks.length > 0) {
    return (
      <div className="overflow-hidden rounded border border-white/[0.08]">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-white/[0.08] bg-[#141419] text-[#8e8e93]">
              <th className="px-2.5 py-1.5 font-medium">Check</th>
              <th className="px-2.5 py-1.5 font-medium">Status</th>
              <th className="px-2.5 py-1.5 font-medium">Detail</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/[0.08] font-mono-tabular">
            {checks.map((row) => (
              <tr key={row.name} className="bg-[#09090b]">
                <td className="px-2.5 py-1.5 text-[#ededec]">{row.name}</td>
                <td
                  className={cn(
                    "px-2.5 py-1.5",
                    row.status.toUpperCase().includes("FAIL")
                      ? "text-[#dc2626]"
                      : row.status.toUpperCase().includes("WARN")
                        ? "text-[#d97706]"
                        : "text-[#ededec]",
                  )}
                >
                  {row.status}
                </td>
                <td className="px-2.5 py-1.5 text-[#8e8e93]">{row.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  const formatted =
    typeof result.output === "string"
      ? result.output
      : JSON.stringify(result.output, null, 2);

  return (
    <pre className="max-h-56 overflow-auto rounded border border-white/[0.08] bg-[#09090b] p-3 font-mono-tabular text-[11px] leading-relaxed text-[#ededec]">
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
    <aside
      aria-label={`Node inspector for ${node.name}`}
      className="fixed inset-y-0 right-0 z-40 flex w-full max-w-md flex-col border-l border-white/[0.08] bg-[#0e0e12] text-[#ededec]"
    >
      <div className="flex items-center justify-between gap-3 border-b border-white/[0.08] px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <h2 className="truncate font-mono text-sm font-medium text-[#ededec]">
            {node.name}
          </h2>
          <span
            className={cn(
              "rounded border px-1.5 py-0.5 font-mono-tabular text-[10px] font-medium",
              node.online
                ? "border-white/[0.16] bg-[#141419] text-[#ededec]"
                : "border-white/[0.08] bg-[#09090b] text-[#8e8e93]",
            )}
          >
            {node.online ? "ONLINE" : "OFFLINE"}
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close node inspector"
          className="inline-flex size-7 items-center justify-center rounded border border-white/[0.08] bg-[#09090b] text-[#8e8e93] transition-colors duration-150 hover:border-white/[0.16] hover:text-[#ededec]"
        >
          <X className="size-3.5" />
        </button>
      </div>

      <div className="flex-1 space-y-5 overflow-y-auto px-4 py-4">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 border-b border-white/[0.08] pb-4 text-xs">
          <div>
            <dt className="text-[#8e8e93]">Tailscale IP</dt>
            <dd className="mt-0.5 font-mono-tabular text-[#ededec]">
              {node.ip}
            </dd>
          </div>
          <div>
            <dt className="text-[#8e8e93]">OS / Role</dt>
            <dd className="mt-0.5 font-mono text-[#ededec]">
              {node.os} · {node.role}
            </dd>
          </div>
          <div>
            <dt className="text-[#8e8e93]">Latency</dt>
            <dd className="mt-0.5 font-mono-tabular text-[#ededec]">
              {node.latency_ms !== null ? `${node.latency_ms} ms` : "—"}
            </dd>
          </div>
          <div>
            <dt className="text-[#8e8e93]">Last Seen</dt>
            <dd className="mt-0.5 truncate font-mono-tabular text-[#ededec]">
              {node.last_seen ?? "—"}
            </dd>
          </div>
        </dl>

        {node.name === "vps" && sentinel && (
          <section
            aria-label="Sentinel audit"
            className="space-y-2.5 border-b border-white/[0.08] pb-4"
          >
            <h3 className="text-xs font-medium text-[#ededec]">
              Sentinel Telemetry
            </h3>
            <div className="grid grid-cols-2 gap-3 text-xs">
              <div>
                <span className="block text-[#8e8e93]">Listening Ports</span>
                <span className="mt-0.5 block font-mono-tabular text-[#ededec]">
                  {sentinel.listening_ports.length > 0
                    ? sentinel.listening_ports.join(", ")
                    : "None"}
                </span>
              </div>
              <div>
                <span className="block text-[#8e8e93]">SSH Auth Audit</span>
                <span
                  className={cn(
                    "mt-0.5 block font-mono-tabular",
                    sentinel.ssh_failed_count > 0
                      ? "text-[#d97706]"
                      : "text-[#ededec]",
                  )}
                >
                  {sentinel.ssh_failed_count} failed
                </span>
              </div>
            </div>
            {sentinel.alerts.length > 0 && (
              <ul className="space-y-1 border-t border-white/[0.08] pt-2 text-xs">
                {sentinel.alerts.map((alert) => (
                  <li
                    key={alert}
                    className="flex items-start gap-2 text-[#d97706]"
                  >
                    <ShieldAlert className="mt-0.5 size-3.5 shrink-0" />
                    <span>{alert}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        <section aria-label="Node actions" className="space-y-3">
          <h3 className="text-xs font-medium text-[#ededec]">
            Allowlisted Actions
          </h3>

          {node.name === "vps" && (
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void executeAction("doctor_heal")}
              className="inline-flex w-full items-center justify-between rounded border border-white/[0.16] bg-[#141419] px-3 py-2 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-white/[0.32] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span>Run friday-doctor --heal</span>
              <span className="font-mono-tabular text-[11px] text-[#8e8e93]">
                {runningKey === "doctor_heal" ? "running..." : "doctor_heal"}
              </span>
            </button>
          )}

          {node.name === "fedora" && (
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void executeAction("kulon_sync")}
              className="inline-flex w-full items-center justify-between rounded border border-white/[0.16] bg-[#141419] px-3 py-2 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-white/[0.32] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span>Sync UNDIRA Kulon</span>
              <span className="font-mono-tabular text-[11px] text-[#8e8e93]">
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
                className="inline-flex w-full items-center justify-between rounded border border-white/[0.16] bg-[#141419] px-3 py-2 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-white/[0.32] disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span>Inspect Processes</span>
                <span className="font-mono-tabular text-[11px] text-[#8e8e93]">
                  {runningKey === "pc_stats" ? "running..." : "pc_stats"}
                </span>
              </button>

              <div className="space-y-1.5">
                <span className="block text-xs text-[#8e8e93]">
                  Quick Launch
                </span>
                <div className="grid grid-cols-2 gap-2">
                  {PC_LAUNCH_APPS.map((app) => (
                    <button
                      key={app}
                      type="button"
                      disabled={isBusy}
                      onClick={() => void executeAction("pc_launch", app)}
                      className="rounded border border-white/[0.08] bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-[#ededec] transition-colors duration-150 hover:border-white/[0.16] hover:bg-[#141419] disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {app}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-1.5 border-t border-white/[0.08] pt-3">
                <label
                  htmlFor="pc-kill-select"
                  className="block text-xs text-[#8e8e93]"
                >
                  Allowlisted process to terminate
                </label>
                <div className="flex items-center gap-2">
                  <select
                    id="pc-kill-select"
                    value={killTarget}
                    onChange={(event) => setKillTarget(event.target.value)}
                    className="min-w-0 flex-1 rounded border border-white/[0.16] bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-[#ededec] focus:border-[#2b7fff] focus:outline-none"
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
                    className="shrink-0 rounded border border-white/[0.16] bg-[#141419] px-3 py-1.5 text-xs font-medium text-[#ededec] transition-colors duration-150 hover:border-[#dc2626] hover:text-[#dc2626] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    Kill Process
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2 border-t border-white/[0.08] pt-3">
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => void executeAction("pc_lock")}
                  className="rounded border border-white/[0.08] bg-[#09090b] px-3 py-1.5 text-xs text-[#ededec] transition-colors duration-150 hover:border-white/[0.16] hover:bg-[#141419] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Lock PC
                </button>
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => void executeAction("pc_sleep")}
                  className="rounded border border-white/[0.08] bg-[#09090b] px-3 py-1.5 text-xs text-[#ededec] transition-colors duration-150 hover:border-white/[0.16] hover:bg-[#141419] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Sleep PC
                </button>
              </div>
            </div>
          )}

          {node.name !== "vps" &&
            node.name !== "fedora" &&
            node.name !== "DESKTOP-8M96RAT" && (
              <p className="text-xs text-[#8e8e93]">
                No remote actions configured for this peer.
              </p>
            )}
        </section>

        {errorMessage && (
          <div
            role="alert"
            className="rounded border border-[#dc2626]/40 bg-[#09090b] px-3 py-2 text-xs text-[#dc2626]"
          >
            {errorMessage}
          </div>
        )}

        {lastResult && (
          <section aria-label="Action output" className="space-y-2">
            <div className="flex items-center gap-1.5 text-xs text-[#8e8e93]">
              <Terminal className="size-3.5" />
              <span className="font-mono-tabular">
                {lastResult.node} · {lastResult.action}
              </span>
            </div>
            <ActionOutputView result={lastResult} />
          </section>
        )}
      </div>
    </aside>
  );
}

export default NodeInspectorDrawer;
