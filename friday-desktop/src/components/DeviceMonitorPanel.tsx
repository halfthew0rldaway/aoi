import * as React from "react";
import {
  ArrowDown,
  ArrowUp,
  BatteryCharging,
  Cpu,
  Gamepad2,
  HardDrive,
  MemoryStick,
  Monitor,
  Plug,
} from "lucide-react";
import { desktopBridge } from "../lib/bridge";
import { formatMhz, formatSessionDuration, getTempSeverity } from "../lib/gamingProfiles";
import { notchDataCache } from "../lib/notchDataCache";
import type {
  GamingSessionSummary,
  LocalDeviceMetrics,
  NetworkHealthSnapshot,
  SystemHealthDiagnostics,
} from "../types";

export interface TelemetryPoint {
  ts: number;
  cpu: number;
  ram: number;
  gpu: number | null;
}

const MAX_TELEMETRY_SAMPLES = 24;
const telemetryHistory: TelemetryPoint[] = [];

export function recordTelemetrySample(device: LocalDeviceMetrics): readonly TelemetryPoint[] {
  const gpuVal =
    device.gpu.available && device.gpu.utilizationPercent != null
      ? Math.max(0, Math.min(100, device.gpu.utilizationPercent))
      : null;
  const point: TelemetryPoint = {
    ts: Date.now(),
    cpu: Math.max(0, Math.min(100, device.cpuPercent)),
    ram: Math.max(0, Math.min(100, device.ramPercent)),
    gpu: gpuVal,
  };
  const last = telemetryHistory[telemetryHistory.length - 1];
  // Avoid duplicate identical push within 400ms (e.g., StrictMode double effect)
  if (last && point.ts - last.ts < 400 && last.cpu === point.cpu && last.ram === point.ram && last.gpu === point.gpu) {
    return telemetryHistory;
  }
  telemetryHistory.push(point);
  while (telemetryHistory.length > MAX_TELEMETRY_SAMPLES) {
    telemetryHistory.shift();
  }
  return telemetryHistory;
}

/**
 * Pure SVG sparkline path builder strictly from real observed telemetry samples.
 * Returns null if fewer than 2 real samples exist (NEVER fabricates placeholder curves!).
 */
export function buildTelemetrySparkline(
  values: ReadonlyArray<number>,
  width = 140,
  height = 26,
): { linePath: string; areaPath: string; lastX: number; lastY: number } | null {
  if (values.length < 2) return null;
  const padY = 2.5;
  const usableH = Math.max(1, height - padY * 2);
  const stepX = width / Math.max(1, values.length - 1);
  const pts = values.map((v, idx) => {
    const clamped = Math.max(0, Math.min(100, Number.isFinite(v) ? v : 0));
    const x = Number((idx * stepX).toFixed(1));
    const y = Number((height - padY - (clamped / 100) * usableH).toFixed(1));
    return { x, y };
  });
  const linePath = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x},${p.y}`).join(" ");
  const last = pts[pts.length - 1];
  const areaPath = `${linePath} L${last.x},${height} L0,${height} Z`;
  return { linePath, areaPath, lastX: last.x, lastY: last.y };
}

function formatNetSpeed(kbps: number): string {
  if (!Number.isFinite(kbps) || kbps < 0.5) return "0K";
  if (kbps >= 1024) return `${(kbps / 1024).toFixed(1)}M`;
  return `${Math.round(kbps)}K`;
}

function formatWib(ts: number): string {
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Jakarta",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(new Date(ts));
  } catch {
    return "";
  }
}

function shortenHardwareName(raw: string, fallback: string): string {
  const clean = (raw || "")
    .replace(/\(R\)|\(TM\)|Processor|CPU|with Radeon.*|Six-Core|Eight-Core|Quad-Core/gi, "")
    .replace(/\s+/g, " ")
    .trim();
  return clean || fallback;
}

export interface DeviceMonitorPanelProps {
  device: LocalDeviceMetrics | null;
  deviceErr: string | null;
  netHealth: NetworkHealthSnapshot | null;
  setNetHealth: React.Dispatch<React.SetStateAction<NetworkHealthSnapshot | null>>;
  sysDiag: SystemHealthDiagnostics | null;
  setSysDiag: React.Dispatch<React.SetStateAction<SystemHealthDiagnostics | null>>;
  healthDrawer: "none" | "network" | "diag";
  setHealthDrawer: React.Dispatch<React.SetStateAction<"none" | "network" | "diag">>;
  gamingSessionsOpen: boolean;
  setGamingSessionsOpen: React.Dispatch<React.SetStateAction<boolean>>;
  gamingSessions: GamingSessionSummary[];
  setGamingSessions: React.Dispatch<React.SetStateAction<GamingSessionSummary[]>>;
  probingNet: boolean;
  setProbingNet: React.Dispatch<React.SetStateAction<boolean>>;
}

interface MetricSparklineProps {
  values: ReadonlyArray<number>;
  strokeColor: string;
  gradId: string;
  ariaLabel: string;
}

const MetricSparkline: React.FC<MetricSparklineProps> = ({
  values,
  strokeColor,
  gradId,
  ariaLabel,
}) => {
  const geom = React.useMemo(() => buildTelemetrySparkline(values, 148, 28), [values]);
  return (
    <div className="fd-pc-spark-wrap" role="img" aria-label={ariaLabel}>
      {geom ? (
        <svg viewBox="0 0 148 28" preserveAspectRatio="none" className="fd-pc-spark-svg">
          <defs>
            <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={strokeColor} stopOpacity="0.24" />
              <stop offset="100%" stopColor={strokeColor} stopOpacity="0.01" />
            </linearGradient>
          </defs>
          <line x1="0" y1="14" x2="148" y2="14" className="fd-pc-spark-guide" />
          <path d={geom.areaPath} fill={`url(#${gradId})`} />
          <path
            d={geom.linePath}
            fill="none"
            stroke={strokeColor}
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <circle cx={geom.lastX} cy={geom.lastY} r="2.2" fill={strokeColor} />
        </svg>
      ) : (
        <div className="fd-pc-spark-static" title="Collecting live telemetry samples">
          <span className="fd-pc-spark-baseline" />
        </div>
      )}
    </div>
  );
};

export const DeviceMonitorPanel = React.memo(function DeviceMonitorPanel({
  device,
  deviceErr,
  netHealth,
  setNetHealth,
  sysDiag,
  setSysDiag,
  healthDrawer,
  setHealthDrawer,
  gamingSessionsOpen,
  setGamingSessionsOpen,
  gamingSessions,
  setGamingSessions,
  probingNet,
  setProbingNet,
}: DeviceMonitorPanelProps) {
  const [samples, setSamples] = React.useState<readonly TelemetryPoint[]>(() => [...telemetryHistory]);

  React.useEffect(() => {
    if (!device) return;
    const next = recordTelemetrySample(device);
    setSamples([...next]);
  }, [device]);

  if (deviceErr) {
    return (
      <div className="fd-empty-box">
        <p className="fd-hint">{deviceErr}</p>
      </div>
    );
  }
  if (!device) {
    return (
      <div className="fd-empty-box">
        <p className="fd-hint">Sampling local Windows hardware…</p>
      </div>
    );
  }

  const cpuPct = Math.max(0, Math.min(100, device.cpuPercent));
  const ramPct = Math.max(0, Math.min(100, device.ramPercent));
  const ramFreeGb = Math.max(0, device.ramTotalGb - device.ramUsedGb);
  const gpuHasUtil = Boolean(device.gpu.available && device.gpu.utilizationPercent != null);
  const gpuPct = gpuHasUtil ? Math.max(0, Math.min(100, device.gpu.utilizationPercent!)) : 0;

  const cpuTempSev = getTempSeverity(device.cpuTempC);
  const gpuTempSev = getTempSeverity(device.gpu.temperatureC);

  const cpuSeries = samples.map((s) => s.cpu);
  const ramSeries = samples.map((s) => s.ram);
  const gpuSeries = samples.filter((s): s is TelemetryPoint & { gpu: number } => s.gpu != null).map((s) => s.gpu);

  const netTone =
    !netHealth || netHealth.stale
      ? "stale"
      : netHealth.severity === "critical"
        ? "critical"
        : netHealth.severity === "important"
          ? "warn"
          : "healthy";
  const netLabel = !netHealth
    ? "Net —"
    : netHealth.stale
      ? "Stale"
      : netHealth.state === "healthy" || netHealth.state === "recovered"
        ? netHealth.avgRttMs != null
          ? `${Math.round(netHealth.avgRttMs)}ms`
          : "Healthy"
        : netHealth.stateLabel;
  const cacheDiag = notchDataCache.getDiagnostics();

  const cpuShort = shortenHardwareName(device.cpuBrand, "Local CPU");
  const gpuShort = shortenHardwareName(device.gpu.name || "", "Graphics");
  const vramText =
    device.gpu.memoryUsedMb != null
      ? device.gpu.memoryTotalMb != null
        ? `${(device.gpu.memoryUsedMb / 1024).toFixed(1)}/${(device.gpu.memoryTotalMb / 1024).toFixed(0)}G VRAM`
        : `${(device.gpu.memoryUsedMb / 1024).toFixed(1)}G VRAM`
      : null;

  return (
    <div className="fd-pc-layout">
      {healthDrawer !== "none" ? (
        <div className="fd-gs-popover fd-nh-drawer">
          <div className="fd-row-between" style={{ marginBottom: 6, gap: 6 }}>
            <div className="fd-row-gap" style={{ gap: 5 }}>
              <button
                type="button"
                className={`fd-pc-tab-btn ${healthDrawer === "network" ? "active" : ""}`}
                onClick={() => setHealthDrawer("network")}
              >
                Network{netHealth && netHealth.recentIncidents.length > 0 ? ` (${netHealth.recentIncidents.length})` : ""}
              </button>
              <button
                type="button"
                className={`fd-pc-tab-btn ${healthDrawer === "diag" ? "active" : ""}`}
                onClick={() => {
                  setHealthDrawer("diag");
                  void desktopBridge.getSystemHealthDiagnostics().then(setSysDiag).catch(() => {});
                }}
              >
                Diagnostics
              </button>
              <button
                type="button"
                className="fd-pc-tab-btn"
                disabled={probingNet}
                onClick={() => {
                  setProbingNet(true);
                  void desktopBridge
                    .runNetworkProbeNow()
                    .then((snap) => {
                      if (snap) setNetHealth(snap);
                      return desktopBridge.getSystemHealthDiagnostics();
                    })
                    .then((d) => setSysDiag(d))
                    .catch(() => {})
                    .finally(() => setProbingNet(false));
                }}
              >
                {probingNet ? "Probing…" : "Probe Now"}
              </button>
            </div>
            <button
              type="button"
              className="fd-pc-tab-btn"
              onClick={() => setHealthDrawer("none")}
            >
              Back
            </button>
          </div>

          {healthDrawer === "network" ? (
            <div className="fd-nh-body fd-chat-scroll">
              <div className="fd-nh-metrics-row">
                <span className={`fd-nh-badge tone-${netTone}`}>
                  {netHealth?.stale ? "Stale" : netHealth?.stateLabel || "Checking"}
                </span>
                <span className="fd-nh-kv">
                  GW {netHealth?.gatewayIp || "—"} ({netHealth?.gateway.avgRttMs != null ? `${netHealth.gateway.avgRttMs.toFixed(0)}ms` : "—"})
                </span>
                <span className="fd-nh-kv">RTT {netHealth?.avgRttMs != null ? `${netHealth.avgRttMs.toFixed(0)}ms` : "—"}</span>
                <span className="fd-nh-kv">Loss {netHealth ? `${netHealth.packetLossPct.toFixed(1)}%` : "—"}</span>
                <span className="fd-nh-kv">
                  DNS {netHealth?.dns.sent ? (netHealth.dns.consecutiveFailures >= 2 ? "Fail" : `${Math.round(netHealth.dns.recentRttMs ?? 0)}ms`) : "—"}
                </span>
                <span className="fd-nh-kv">
                  HTTPS {netHealth?.https.sent ? (netHealth.https.consecutiveFailures >= 2 ? "Fail" : `${Math.round(netHealth.https.recentRttMs ?? 0)}ms`) : "—"}
                </span>
                <span className="fd-nh-kv">Avail {netHealth ? `${netHealth.dailyAvailabilityPct.toFixed(1)}%` : "—"}</span>
              </div>
              {netHealth?.icmpFiltered && (
                <p className="fd-muted" style={{ fontSize: 10, margin: "2px 0" }}>
                  ICMP filtered on this network; HTTPS probes confirm internet connectivity.
                </p>
              )}
              {!netHealth || netHealth.recentIncidents.length === 0 ? (
                <p className="fd-hint" style={{ marginTop: 6 }}>No confirmed network incidents recorded.</p>
              ) : (
                netHealth.recentIncidents.slice(0, 4).map((inc) => (
                  <div key={inc.id} className={`fd-gs-row fd-nh-inc sev-${inc.severity}`}>
                    <span className="fd-truncate" style={{ fontWeight: 600 }}>
                      {inc.active ? "● " : "✓ "}
                      {inc.evidenceSummary}
                    </span>
                    <span className="fd-muted" style={{ flexShrink: 0 }}>
                      {formatWib(inc.detectedMs)} WIB · {inc.durationSec}s
                    </span>
                  </div>
                ))
              )}
            </div>
          ) : (
            <div className="fd-nh-body fd-chat-scroll">
              <div className="fd-nh-metrics-row">
                <span className="fd-nh-kv">Probes {sysDiag?.probeCount ?? 0} ({sysDiag?.probeErrorCount ?? 0} err)</span>
                <span className="fd-nh-kv">Exec {sysDiag?.lastProbeExecMs ?? 0}ms</span>
                <span className="fd-nh-kv">Poll {sysDiag?.samplingIntervalSec ?? netHealth?.monitoringIntervalSec ?? 10}s</span>
                <span className="fd-nh-kv">Friday {sysDiag ? `${sysDiag.fridayProcessRamMb.toFixed(1)} MB` : "—"}</span>
                <span className="fd-nh-kv">Storage {sysDiag ? `${sysDiag.storageTotalKb.toFixed(0)} KB` : "—"}</span>
                <span className="fd-nh-kv">Cache {cacheDiag.hits}h/{cacheDiag.misses}m</span>
              </div>
              {sysDiag && sysDiag.recentEvents.length > 0 ? (
                sysDiag.recentEvents.slice(0, 4).map((ev) => (
                  <div key={ev.id} className="fd-gs-row">
                    <span className="fd-truncate">{ev.eventType}: {ev.title}</span>
                    <span className="fd-muted">{formatWib(ev.timestampMs)} WIB</span>
                  </div>
                ))
              ) : (
                <p className="fd-hint" style={{ marginTop: 6 }}>System health nominal · zero recent warnings.</p>
              )}
            </div>
          )}
        </div>
      ) : gamingSessionsOpen ? (
        <div className="fd-gs-popover fd-nh-drawer">
          <div className="fd-row-between" style={{ marginBottom: 6 }}>
            <span className="fd-ctrl-section-label">RECENT GAMING SESSIONS</span>
            <button
              type="button"
              className="fd-pc-tab-btn"
              onClick={() => setGamingSessionsOpen(false)}
            >
              Back to Hardware
            </button>
          </div>
          {gamingSessions.length === 0 ? (
            <p className="fd-hint">No gaming sessions recorded yet.</p>
          ) : (
            <div className="fd-nh-body fd-chat-scroll">
              {gamingSessions.slice(0, 4).map((gs) => (
                <div key={gs.id} className="fd-gs-row">
                  <span className="fd-truncate" style={{ fontWeight: 600 }}>{gs.displayName}</span>
                  <span className="fd-muted">{formatSessionDuration(gs.durationSec)}</span>
                  <span>CPU {Math.round(gs.avgCpuPct)}%</span>
                  <span>{gs.avgGpuPct != null ? `GPU ${Math.round(gs.avgGpuPct)}%` : "GPU —"}</span>
                  <span>{gs.maxGpuTempC != null ? `${Math.round(gs.maxGpuTempC)}°C` : "—"}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : (
        <div className="fd-pc-grid">
          {/* CPU Card — Muted Blue */}
          <section
            className="fd-pc-card tone-cpu"
            title={`${device.cpuBrand}${device.cpuFreqMhz ? ` · ${formatMhz(device.cpuFreqMhz)}` : ""}`}
          >
            <div className="fd-pc-card-head">
              <span className="fd-pc-cat">
                <Cpu size={13} className="fd-pc-cat-icon" />
                <span>CPU</span>
              </span>
              <span className={`fd-pc-meta-badge temp-${cpuTempSev}`}>
                {device.cpuTempC != null
                  ? `${device.cpuTempC.toFixed(0)}°C`
                  : device.cpuFreqMhz
                    ? formatMhz(device.cpuFreqMhz)
                    : "Active"}
              </span>
            </div>

            <div className="fd-pc-val-row">
              <strong className="fd-pc-big-val">
                {cpuPct.toFixed(0)}
                <span className="fd-pc-unit">%</span>
              </strong>
              {device.cpuFreqMhz != null && device.cpuTempC != null && (
                <span className="fd-pc-inline-stat">{formatMhz(device.cpuFreqMhz)}</span>
              )}
            </div>

            <MetricSparkline
              values={cpuSeries}
              strokeColor="#6894d4"
              gradId="fdCpuSparkGrad"
              ariaLabel={`CPU load ${cpuPct.toFixed(0)} percent`}
            />

            <div className="fd-pc-bar">
              <div className="fd-pc-bar-fill" style={{ width: `${cpuPct}%` }} />
            </div>

            <div className="fd-pc-sub-row">
              <span className="fd-truncate">{cpuShort}</span>
            </div>
          </section>

          {/* RAM Card — Restrained Violet */}
          <section
            className="fd-pc-card tone-ram"
            title={`${device.ramUsedGb.toFixed(1)} GB used of ${device.ramTotalGb.toFixed(1)} GB (${ramFreeGb.toFixed(1)} GB available)`}
          >
            <div className="fd-pc-card-head">
              <span className="fd-pc-cat">
                <MemoryStick size={13} className="fd-pc-cat-icon" />
                <span>RAM</span>
              </span>
              <span className="fd-pc-meta-badge">
                {device.ramUsedGb.toFixed(1)}/{device.ramTotalGb.toFixed(0)}G
              </span>
            </div>

            <div className="fd-pc-val-row">
              <strong className="fd-pc-big-val">
                {ramPct.toFixed(0)}
                <span className="fd-pc-unit">%</span>
              </strong>
              <span className="fd-pc-inline-stat">{ramFreeGb.toFixed(1)}G free</span>
            </div>

            <MetricSparkline
              values={ramSeries}
              strokeColor="#9a86cf"
              gradId="fdRamSparkGrad"
              ariaLabel={`Memory usage ${ramPct.toFixed(0)} percent`}
            />

            <div className="fd-pc-bar">
              <div className="fd-pc-bar-fill" style={{ width: `${ramPct}%` }} />
            </div>

            <div className="fd-pc-sub-row">
              <span className="fd-truncate">
                {device.ramTotalGb.toFixed(0)} GB System Memory
              </span>
            </div>
          </section>

          {/* GPU Card — Muted Teal/Cyan */}
          <section
            className="fd-pc-card tone-gpu"
            title={`${device.gpu.name || "GPU"}${device.gpu.clockMhz ? ` · ${formatMhz(device.gpu.clockMhz)}` : ""}${device.gpu.memoryUsedMb != null ? ` · VRAM ${device.gpu.memoryUsedMb}/${device.gpu.memoryTotalMb ?? "?"} MB` : ""}${device.gpu.powerDrawW != null ? ` · ${device.gpu.powerDrawW.toFixed(0)}W` : ""}`}
          >
            <div className="fd-pc-card-head">
              <span className="fd-pc-cat">
                <Monitor size={13} className="fd-pc-cat-icon" />
                <span>GPU</span>
              </span>
              <span className={`fd-pc-meta-badge temp-${gpuTempSev}`}>
                {device.gpu.temperatureC != null ? `${device.gpu.temperatureC.toFixed(0)}°C` : "—"}
              </span>
            </div>

            <div className="fd-pc-val-row">
              <strong className="fd-pc-big-val">
                {gpuHasUtil ? (
                  <>
                    {gpuPct.toFixed(0)}
                    <span className="fd-pc-unit">%</span>
                  </>
                ) : (
                  "—"
                )}
              </strong>
              {device.gpu.powerDrawW != null ? (
                <span className="fd-pc-inline-stat">{device.gpu.powerDrawW.toFixed(0)}W</span>
              ) : vramText ? (
                <span className="fd-pc-inline-stat">{vramText.replace(" VRAM", "")}</span>
              ) : null}
            </div>

            <MetricSparkline
              values={gpuSeries}
              strokeColor="#4db3b3"
              gradId="fdGpuSparkGrad"
              ariaLabel={gpuHasUtil ? `GPU load ${gpuPct.toFixed(0)} percent` : "GPU utilization unavailable"}
            />

            <div className="fd-pc-bar">
              <div className="fd-pc-bar-fill" style={{ width: `${gpuPct}%` }} />
            </div>

            <div className="fd-pc-sub-row">
              <span className="fd-truncate">{vramText ? `${gpuShort} · ${vramText.replace(" VRAM", "")}` : gpuShort}</span>
            </div>
          </section>
        </div>
      )}

      {/* Structured System Health Footer: Left Hardware/Storage · Right Connectivity/Power */}
      <footer className="fd-pc-footer">
        <div className="fd-pc-foot-group">
          {device.disks.slice(0, 2).map((d) => {
            const diskSev = d.percent >= 94 ? "critical" : d.percent >= 84 ? "warn" : "normal";
            return (
              <span
                key={d.mount}
                className={`fd-pc-chip sev-${diskSev}`}
                title={`${d.mount} ${d.usedGb.toFixed(0)} / ${d.totalGb.toFixed(0)} GB used`}
              >
                <HardDrive size={10} className="fd-pc-chip-icon" />
                <span>{d.mount.replace(/\\$/, "")}</span>
                <strong>{d.percent.toFixed(0)}%</strong>
              </span>
            );
          })}
          <button
            type="button"
            className={`fd-pc-chip interactive ${gamingSessionsOpen ? "active" : ""}`}
            onClick={() => {
              setHealthDrawer("none");
              const next = !gamingSessionsOpen;
              setGamingSessionsOpen(next);
              if (next) {
                void desktopBridge.listGamingSessions().then(setGamingSessions).catch(() => {});
              }
            }}
            title="View recorded gaming session telemetry"
          >
            <Gamepad2 size={10} className="fd-pc-chip-icon" />
            <span>Sessions</span>
          </button>
          <span
            className="fd-pc-chip muted"
            title="No PresentMon or frame-capture hook configured — FPS is not fabricated"
          >
            <span>FPS</span>
            <strong>{device.fps != null ? `${Math.round(device.fps)}` : "N/A"}</strong>
          </span>
        </div>

        <div className="fd-pc-foot-group right">
          <button
            type="button"
            className={`fd-pc-chip interactive fd-nh-pill tone-${netTone} ${healthDrawer !== "none" ? "active" : ""}`}
            onClick={() => {
              setGamingSessionsOpen(false);
              setHealthDrawer((prev) => (prev === "network" ? "none" : "network"));
              void desktopBridge.getSystemHealthDiagnostics().then(setSysDiag).catch(() => {});
            }}
            title={`Network: ${netHealth?.stateLabel || "Checking"} · GW ${netHealth?.gatewayIp || "—"} · Loss ${netHealth ? `${netHealth.packetLossPct.toFixed(1)}%` : "—"} · Click for Diagnostics`}
          >
            <span className={`fd-nh-dot tone-${netTone}`} aria-hidden="true" />
            <span>{netLabel}</span>
          </button>
          <span className="fd-pc-chip" title="Live Download / Upload throughput">
            <ArrowDown size={10} className="fd-pc-rx-icon" />
            <strong>{formatNetSpeed(device.netRxKbps)}</strong>
            <ArrowUp size={10} className="fd-pc-tx-icon" />
            <strong>{formatNetSpeed(device.netTxKbps)}</strong>
          </span>
          <span
            className={`fd-pc-chip ${device.battery.present && !device.battery.charging && (device.battery.percent ?? 100) <= 20 ? "sev-warn" : ""}`}
            title={device.battery.statusLabel}
          >
            {device.battery.present ? (
              <BatteryCharging size={10} className="fd-ok" />
            ) : (
              <Plug size={10} className="fd-pc-chip-icon" />
            )}
            <strong>
              {device.battery.present && device.battery.percent != null
                ? `${device.battery.percent}%`
                : "AC"}
            </strong>
          </span>
        </div>
      </footer>
    </div>
  );
});
