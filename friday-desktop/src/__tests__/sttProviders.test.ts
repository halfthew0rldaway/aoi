import { describe, expect, it } from "vitest";
import { resolveSttRoute } from "../lib/sttProviders";

describe("Cloud-First STT Routing & Privacy Policy", () => {
  it("defaults to cloud_first without requiring local GPU", () => {
    const r = resolveSttRoute("cloud_first", false);
    expect(r.allowCloud).toBe(true);
    expect(r.allowLocalCpu).toBe(true);
    expect(r.allowLocalGpu).toBe(false);
    expect(r.order).toEqual(["cloud", "local_cpu"]);
  });

  it("includes optional local_gpu only when explicitly enabled", () => {
    const r = resolveSttRoute("hybrid", true);
    expect(r.order).toEqual(["cloud", "local_cpu", "local_gpu"]);
  });

  it("never permits cloud upload in local_only or offline_only modes", () => {
    for (const mode of ["local_only", "offline_only"] as const) {
      const cpuOnly = resolveSttRoute(mode, false);
      expect(cpuOnly.allowCloud).toBe(false);
      expect(cpuOnly.order).toEqual(["local_cpu"]);

      const withGpu = resolveSttRoute(mode, true);
      expect(withGpu.allowCloud).toBe(false);
      expect(withGpu.order).toEqual(["local_cpu", "local_gpu"]);
    }
  });
});
