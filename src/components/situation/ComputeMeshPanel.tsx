import * as React from "react";
import { Cpu, OctagonAlert, ShieldCheck, Zap } from "lucide-react";

import { ApiAuthError, nexusApi } from "@/lib/api";
import { cn } from "@/lib/utils";

type MeshStatusData = Awaited<ReturnType<typeof nexusApi.fetchMeshStatus>>;

export interface ComputeMeshPanelProps {
  onAuthRequired: () => void;
}

export function ComputeMeshPanel({ onAuthRequired }: ComputeMeshPanelProps) {
  const [mesh, setMesh] = React.useState<MeshStatusData | null>(null);
  const [scope, setScope] = React.useState<"session" | "15m" | "30m" | "1h" | "manual">("session");
  const [profile, setProfile] = React.useState<"eco" | "balanced" | "performance">("eco");
  const [busy, setBusy] = React.useState(false);
  const [notice, setNotice] = React.useState<string | null>(null);

  const loadMesh = React.useCallback(async () => {
    try {
      const res = await nexusApi.fetchMeshStatus();
      if (res?.ok) setMesh(res);
    } catch {
      // Cloud-only fallback if mesh endpoint unavailable
    }
  }, []);

  React.useEffect(() => {
    void loadMesh();
    const timer = window.setInterval(() => void loadMesh(), 15000);
    return () => window.clearInterval(timer);
  }, [loadMesh]);

  // Renew session-scoped leases while AOI tab remains open
  React.useEffect(() => {
    if (!mesh) return;
    const sessionWorkers = mesh.workers.filter(
      (w) => w.online && w.profile !== "disabled" && w.status === "authorized",
    );
    if (sessionWorkers.length === 0) return;
    const timer = window.setInterval(() => {
      for (const w of sessionWorkers) {
        void nexusApi.renewMeshLease(w.worker_id).catch(() => {});
      }
    }, 30000);
    return () => window.clearInterval(timer);
  }, [mesh]);

  const handleAuthorize = async (workerId: string) => {
    setBusy(true);
    setNotice(null);
    try {
      const res = await nexusApi.authorizeMeshWorker(workerId, scope, profile);
      setNotice(`Authorized ${workerId} (${profile}, ${scope}, TTL ${res.expires_in_sec}s)`);
      await loadMesh();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Failed to authorize worker");
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (workerId: string) => {
    setBusy(true);
    try {
      await nexusApi.revokeMeshWorker(workerId);
      setNotice(`Revoked compute lease for ${workerId}`);
      await loadMesh();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    } finally {
      setBusy(false);
    }
  };

  const handleEmergencyStop = async () => {
    setBusy(true);
    try {
      const res = await nexusApi.emergencyStopMesh();
      setNotice(
        `Emergency Stop: revoked ${res.revoked_leases} lease(s), cancelled ${res.cancelled_jobs} job(s).`,
      );
      await loadMesh();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
    } finally {
      setBusy(false);
    }
  };

  const handleDiagnostic = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const res = await nexusApi.runMeshDiagnostic();
      setNotice(`Diagnostic embed_batch queued (${res.job.job_id}). Refreshing...`);
      await loadMesh();
    } catch (err) {
      if (err instanceof ApiAuthError) onAuthRequired();
      else setNotice(err instanceof Error ? err.message : "Diagnostic failed");
    } finally {
      setBusy(false);
    }
  };

  const workers = mesh?.workers ?? [];
  const isComputing = workers.some((w) => w.online && Boolean(w.active_job_id));
  const isHybrid = mesh?.mode === "hybrid_active";
  const queued = (mesh?.queue_counts?.queued ?? 0) + (mesh?.queue_counts?.leased ?? 0);

  return (
    <section
      aria-label="Hybrid Compute Mesh"
      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-1)] p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Cpu className="size-4 text-[var(--accent-soft)]" strokeWidth={1.5} />
          <h2 className="text-xs font-medium uppercase tracking-[0.06em] text-[var(--text-primary)]">
            Hybrid Compute Mesh
          </h2>
          <span
            className={cn(
              "rounded px-1.5 py-0.5 font-mono text-[10px]",
              isComputing
                ? "bg-amber-500/20 text-amber-300"
                : isHybrid
                  ? "bg-emerald-500/15 text-emerald-300"
                  : "bg-[var(--bg-base)] text-[var(--text-muted)]",
            )}
          >
            {isComputing
              ? "COMPUTING"
              : isHybrid
                ? "AUTHORIZED · IDLE"
                : "CLOUD ONLY"}
          </span>
          {queued > 0 && (
            <span className="rounded bg-[var(--bg-base)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
              Queue: {queued}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <select
            aria-label="Compute profile"
            value={profile}
            onChange={(e) => setProfile(e.target.value as typeof profile)}
            className="h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-[11px] text-[var(--text-secondary)]"
          >
            <option value="eco">Eco (10-20%)</option>
            <option value="balanced">Balanced (25-40%)</option>
            <option value="performance">Performance (50-70%)</option>
          </select>

          <select
            aria-label="Authorization lease duration"
            value={scope}
            onChange={(e) => setScope(e.target.value as typeof scope)}
            className="h-7 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2 text-[11px] text-[var(--text-secondary)]"
          >
            <option value="session">This Session</option>
            <option value="15m">15 min</option>
            <option value="30m">30 min</option>
            <option value="1h">1 hour</option>
            <option value="manual">Until Disabled</option>
          </select>

          {isHybrid && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleDiagnostic()}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-subtle)] bg-[var(--bg-base)] px-2.5 text-[11px] text-[var(--text-secondary)] hover:border-[var(--accent-signal)]/50 hover:text-[var(--text-primary)] disabled:opacity-50"
            >
              <span>Run Diagnostic</span>
            </button>
          )}

          <button
            type="button"
            disabled={busy}
            onClick={() => void handleEmergencyStop()}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-red-500/40 bg-red-500/10 px-2.5 text-[11px] font-medium text-red-300 transition-colors hover:bg-red-500/20 disabled:opacity-50"
          >
            <OctagonAlert className="size-3" strokeWidth={1.5} />
            <span>Emergency Stop</span>
          </button>
        </div>
      </div>

      {notice && (
        <p className="mt-2 text-[11px] text-[var(--accent-soft)]">{notice}</p>
      )}

      {workers.length === 0 ? (
        <p className="mt-2.5 text-xs text-[var(--text-muted)]">
          No local companion workers connected. AOI is running 100% autonomously on the Cloud VPS.
        </p>
      ) : (
        <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
          {workers.map((w) => {
            const temp = w.telemetry?.gpu_temp_c;
            const util = w.telemetry?.gpu_util_pct;
            const isAuthorized = w.online && w.profile !== "disabled" && w.status === "authorized";
            return (
              <div
                key={w.worker_id}
                className="flex items-center justify-between gap-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-base)] p-2.5"
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="flex items-center gap-1.5">
                    <span className="truncate text-xs font-medium text-[var(--text-primary)]">
                      {w.device_name}
                    </span>
                    <span className="rounded bg-[var(--surface-1)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-secondary)]">
                      {w.status}
                    </span>
                  </div>
                  <p className="truncate text-[11px] text-[var(--text-secondary)]">
                    {w.gpu_name ? `${w.gpu_name} (${w.gpu_vram_total_mb} MB)` : w.cpu_model} · {w.ram_total_mb} MB RAM
                  </p>
                  <p className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                    {temp !== undefined && temp !== null ? `GPU ${temp}°C · ${util ?? 0}% · ` : ""}
                    Done: {w.completed_jobs}
                    {w.last_execution_provider
                      ? ` · ${w.last_execution_provider === "CUDAExecutionProvider" ? "CUDA GPU" : "CPU Fallback"}${w.last_job_ms ? ` (${w.last_job_ms}ms)` : ""}`
                      : ""}
                    {w.active_job_id ? ` · Running ${w.active_job_id}` : ""}
                    {w.pause_reason ? ` · ${w.pause_reason}` : ""}
                  </p>
                </div>

                {w.online && (
                  <div className="shrink-0">
                    {isAuthorized ? (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleRevoke(w.worker_id)}
                        className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--surface-1)] px-2.5 text-[11px] text-[var(--text-primary)] hover:border-red-400/50"
                      >
                        <ShieldCheck className="size-3" />
                        <span>Revoke</span>
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleAuthorize(w.worker_id)}
                        className="inline-flex h-7 items-center gap-1 rounded-md border border-[var(--accent-signal)]/40 bg-[var(--accent-muted)] px-2.5 text-[11px] font-medium text-[var(--accent-soft)] hover:border-[var(--accent-signal)]"
                      >
                        <Zap className="size-3" />
                        <span>Enable Local Compute</span>
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
