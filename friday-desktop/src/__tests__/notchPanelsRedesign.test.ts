import { describe, expect, it } from "vitest";
import { buildTelemetrySparkline, recordTelemetrySample } from "../components/DeviceMonitorPanel";
import { mapVoiceSnapshotToNotchState } from "../lib/miniskydiveAdapter";
import { getTargetExpandedDimensions } from "../lib/motionController";
import type { LocalDeviceMetrics } from "../types";

function makeDevice(cpuPercent: number, ramPercent: number, gpuPercent: number | null): LocalDeviceMetrics {
  return {
    deviceName: "TestPC",
    osName: "Windows 11",
    cpuBrand: "AMD Ryzen 5 2600 Six-Core Processor",
    cpuPercent,
    cpuFreqMhz: 3600,
    cpuTempC: 52,
    ramUsedGb: 10.4,
    ramTotalGb: 16,
    ramPercent,
    gpu: {
      available: gpuPercent !== null,
      name: "NVIDIA GeForce RTX 2060",
      utilizationPercent: gpuPercent ?? undefined,
      temperatureC: 44,
      memoryUsedMb: 1536,
      memoryTotalMb: 6144,
      clockMhz: 1680,
      powerDrawW: 28,
    },
    disks: [{ mount: "C:\\", usedGb: 180, totalGb: 500, percent: 36 }],
    battery: { present: false, charging: true, statusLabel: "AC Power" },
    networkOnline: true,
    netRxKbps: 120,
    netTxKbps: 42,
    fullscreenActive: false,
  };
}

describe("Redesigned Notch panels geometry, real telemetry sparklines & honest recovery states", () => {
  it("never fabricates a sparkline curve when fewer than 2 real telemetry samples exist", () => {
    expect(buildTelemetrySparkline([])).toBeNull();
    expect(buildTelemetrySparkline([42])).toBeNull();

    const spark = buildTelemetrySparkline([20, 45, 30, 80], 140, 28);
    expect(spark).not.toBeNull();
    expect(spark!.linePath.startsWith("M0,")).toBe(true);
    expect(spark!.areaPath.endsWith("Z")).toBe(true);
    expect(spark!.lastX).toBe(140);
  });

  it("records bounded real telemetry history samples without fabricating values", () => {
    const out = recordTelemetrySample(makeDevice(31, 64, 18));
    expect(out.length).toBeGreaterThanOrEqual(1);
    const latest = out[out.length - 1];
    expect(latest.cpu).toBe(31);
    expect(latest.ram).toBe(64);
    expect(latest.gpu).toBe(18);
  });

  it("assigns deliberate spacious dimensions for Alerts, Apps, Controls, and This PC", () => {
    const alerts = getTargetExpandedDimensions("notifications", { chatOpen: false, lyricsOpen: false });
    const apps = getTargetExpandedDimensions("launcher", { chatOpen: false, lyricsOpen: false });
    const controls = getTargetExpandedDimensions("controls", { chatOpen: false, lyricsOpen: false });
    const device = getTargetExpandedDimensions("device", { chatOpen: false, lyricsOpen: false });

    expect(alerts.width).toBeGreaterThanOrEqual(668);
    expect(alerts.height).toBeGreaterThanOrEqual(270);
    expect(apps.width).toBeGreaterThanOrEqual(648);
    expect(apps.height).toBeGreaterThanOrEqual(270);
    expect(controls.width).toBeGreaterThanOrEqual(540);
    expect(controls.height).toBeGreaterThanOrEqual(220);
    expect(device.width).toBeGreaterThanOrEqual(600);
    expect(device.height).toBeGreaterThanOrEqual(230);
  });

  it("maps recovery and unavailable runtime states honestly without prematurely showing Ready", () => {
    const base = { state: "idle" as const, partialTranscript: "", errorText: null, wakeActive: true };

    expect(
      mapVoiceSnapshotToNotchState({
        ...base,
        recoveryState: "REINITIALIZE_CAPTURE",
        recoveryTargetSubsystem: "capture",
      }),
    ).toBe("recovering_microphone");

    expect(
      mapVoiceSnapshotToNotchState({
        ...base,
        recoveryState: "RESTART_DETECTOR",
        recoveryTargetSubsystem: "detector",
      }),
    ).toBe("recovering_wake_detector");

    expect(
      mapVoiceSnapshotToNotchState({
        ...base,
        recoveryState: "BACKOFF_RETRY",
        recoveryTargetSubsystem: "detector",
      }),
    ).toBe("wake_detector_unavailable");

    expect(
      mapVoiceSnapshotToNotchState({
        ...base,
        recoveryState: "HEALTHY",
        wakeOperational: true,
        framesArriving: true,
        wakeInferenceActive: true,
      }),
    ).toBe("wake_listening");
  });
});
