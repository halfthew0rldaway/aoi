import { describe, expect, it } from "vitest";
import { isIslandExpanded, transitionIslandState } from "../lib/islandMachine";

describe("Friday Island interaction state machine", () => {
  it("expands smoothly on hover and collapses cleanly on leave", () => {
    let s = transitionIslandState("collapsed", { type: "POINTER_ENTER" });
    expect(s).toBe("hovering");
    expect(isIslandExpanded(s)).toBe(false);

    s = transitionIslandState(s, { type: "HOVER_TIMER_FIRED" });
    expect(s).toBe("expanded");
    expect(isIslandExpanded(s)).toBe(true);

    s = transitionIslandState(s, { type: "COLLAPSE_TIMER_FIRED" });
    expect(s).toBe("collapsed");
  });

  it("prevents accidental collapse when pinned and respects Escape", () => {
    let s = transitionIslandState("expanded", { type: "TOGGLE_PIN" });
    expect(s).toBe("pinned");
    // Collapse timer must NOT close a pinned Island
    s = transitionIslandState(s, { type: "COLLAPSE_TIMER_FIRED" });
    expect(s).toBe("pinned");
    // Escape closes pinned Island cleanly
    s = transitionIslandState(s, { type: "ESCAPE" });
    expect(s).toBe("collapsed");
  });

  it("handles pulling Friday out of the notch and returning him home", () => {
    let s = transitionIslandState("expanded", { type: "BEGIN_DETACH" });
    expect(s).toBe("detaching_mascot");
    s = transitionIslandState(s, { type: "COMPLETE_DETACH" });
    expect(s).toBe("detached_mascot");
    s = transitionIslandState(s, { type: "RETURN_MASCOT" });
    expect(s).toBe("collapsed");
  });

  it("handles fullscreen hide/show and offline reconnection states", () => {
    let s = transitionIslandState("collapsed", { type: "HIDE" });
    expect(s).toBe("hidden");
    s = transitionIslandState(s, { type: "SHOW" });
    expect(s).toBe("collapsed");
    s = transitionIslandState(s, { type: "DISCONNECTED" });
    expect(s).toBe("reconnecting");
    s = transitionIslandState(s, { type: "RECONNECTED" });
    expect(s).toBe("collapsed");
  });
});
