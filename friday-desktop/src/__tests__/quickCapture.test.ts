import { describe, expect, it } from "vitest";
import {
  buildAoiCaptureRequest,
  detectAmbiguousDateTime,
  parseQuickCaptureInput,
} from "../lib/quickCapture";

describe("quickCapture", () => {
  it("classifies natural-language prefixes and project hints deterministically", () => {
    const r1 = parseQuickCaptureInput("Remind me to check the VPS tomorrow.", "auto");
    expect(r1.captureType).toBe("reminder");
    expect(r1.ambiguousReason).not.toBeNull();

    const r2 = parseQuickCaptureInput("Remind me to submit report tomorrow at 09:00", "auto");
    expect(r2.captureType).toBe("reminder");
    expect(r2.ambiguousReason).toBeNull();

    const r3 = parseQuickCaptureInput("Add task: finish the Notch UI", "auto");
    expect(r3.captureType).toBe("task");
    expect(r3.cleanText).toBe("finish the Notch UI");

    const r4 = parseQuickCaptureInput("Note: VALORANT crashed after GPU spike", "auto");
    expect(r4.captureType).toBe("note");

    const r5 = parseQuickCaptureInput("https://github.com/tauri-apps/tauri", "auto");
    expect(r5.captureType).toBe("link");

    const r6 = parseQuickCaptureInput("Save this for my AOI project.", "auto");
    expect(r6.project).toBe("AOI");
  });

  it("flags ambiguous reminder dates without inventing deadlines", () => {
    expect(detectAmbiguousDateTime("besok bayar listrik", "reminder")).not.toBeNull();
    expect(detectAmbiguousDateTime("besok jam 17 bayar listrik", "reminder")).toBeNull();
    expect(detectAmbiguousDateTime("besok bayar listrik", "note")).toBeNull();
  });

  it("maps items onto canonical AOI endpoints with idempotency keys", () => {
    const rem = buildAoiCaptureRequest({
      id: "qc-1",
      captureType: "reminder",
      text: "Check VPS",
      project: "AOI",
      scheduledAt: null,
    });
    expect(rem.endpoint).toBe("/api/reminders");
    expect(rem.body.idempotency_key).toBe("qc-1");
    expect(rem.body.draft).toBe(true);

    const task = buildAoiCaptureRequest({
      id: "qc-2",
      captureType: "task",
      text: "Polish HUD",
      project: "Friday",
    });
    expect(task.endpoint).toBe("/api/os/crud");
    expect(task.body.entity).toBe("task");

    const note = buildAoiCaptureRequest({
      id: "qc-3",
      captureType: "idea",
      text: "Add keyboard palette",
      project: "",
    });
    expect(note.endpoint).toBe("/api/os/crud");
    expect(note.body.entity).toBe("note");
    expect(String((note.body.data as { title: string }).title)).toContain("[Idea]");
  });
});
