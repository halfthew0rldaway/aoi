import { describe, expect, it } from "vitest";
import {
  addWaterEntry,
  clampDrinkMl,
  getHydrationMilestones,
  getTotalWaterMl,
  normalizeWaterLedger,
  removeWaterEntry,
  resetWaterLedger,
  undoLastWaterEntry,
} from "../lib/waterLedger";

describe("waterLedger", () => {
  it("resets automatically when local date changes and migrates legacy arrays", () => {
    const stale = normalizeWaterLedger(
      { date: "2026-12-23", entries: [{ id: "1", ml: 500, time: "10:00" }] },
      "2026-12-24",
    );
    expect(stale.date).toBe("2026-12-24");
    expect(stale.entries).toEqual([]);

    const legacy = normalizeWaterLedger([{ id: "old", ml: 250, time: "08:30" }], "2026-12-24");
    expect(legacy.date).toBe("2026-12-24");
    expect(getTotalWaterMl(legacy)).toBe(250);
  });

  it("adds, removes, undoes, and resets entries strictly on persisted values", () => {
    const now = new Date(2026, 11, 24, 9, 15, 0);
    let ledger = resetWaterLedger("2026-12-24");
    ledger = addWaterEntry(ledger, 250, now);
    ledger = addWaterEntry(ledger, 350, new Date(2026, 11, 24, 10, 0, 0));
    expect(getTotalWaterMl(ledger)).toBe(600);
    expect(ledger.entries).toHaveLength(2);

    const { next: afterUndo, removed } = undoLastWaterEntry(ledger, "2026-12-24");
    expect(removed?.ml).toBe(350);
    expect(getTotalWaterMl(afterUndo)).toBe(250);

    const removedId = afterUndo.entries[0].id;
    const afterDel = removeWaterEntry(afterUndo, removedId, "2026-12-24");
    expect(getTotalWaterMl(afterDel)).toBe(0);
  });

  it("validates custom drink bounds and calculates 25/50/75/100 milestones", () => {
    expect(clampDrinkMl(10)).toBeNull();
    expect(clampDrinkMl(5000)).toBeNull();
    expect(clampDrinkMl(333.4)).toBe(333);

    const ms = getHydrationMilestones(1200, 2400);
    expect(ms.map((m) => m.reached)).toEqual([true, true, false, false]);
  });

  it("retains overflow intake in archivedMl when more than 24 drinks are logged", () => {
    let ledger = resetWaterLedger("2026-12-24");
    for (let i = 0; i < 30; i++) {
      ledger = addWaterEntry(ledger, 100, new Date(2026, 11, 24, 8, i, 0));
    }
    expect(ledger.entries).toHaveLength(24);
    expect(ledger.archivedMl).toBe(600);
    expect(getTotalWaterMl(ledger)).toBe(3000);
  });
});
