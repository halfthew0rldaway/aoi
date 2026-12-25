import { describe, expect, it } from "vitest";
import {
  acceptCoordinatorEvent,
  shouldWebClientSpeakDialogue,
  type SyncEventGuardState,
} from "../useConversationSync";

describe("Friday 3.0 Multi-Client Conversation Sync Guards", () => {
  it("enforces monotonic sequence ordering and rejects stale or replayed events", () => {
    const guard: SyncEventGuardState = {
      lastSeq: 0,
      lastRevision: 0,
      seenResponseIds: new Set(),
    };
    expect(acceptCoordinatorEvent(guard, 1, 1)).toBe(true);
    expect(acceptCoordinatorEvent(guard, 2, 2)).toBe(true);
    // Replayed or stale events are strictly rejected
    expect(acceptCoordinatorEvent(guard, 2, 2)).toBe(false);
    expect(acceptCoordinatorEvent(guard, 1, 3)).toBe(false);
    expect(acceptCoordinatorEvent(guard, 3, 1)).toBe(false);
    // Newer monotonic event succeeds
    expect(acceptCoordinatorEvent(guard, 4, 3)).toBe(true);
  });

  it("prevents duplicate TTS playback across Desktop Notch and Web App", () => {
    const guard: SyncEventGuardState = {
      lastSeq: 0,
      lastRevision: 0,
      seenResponseIds: new Set(),
    };

    // Owned by Desktop Notch -> Web must NOT speak!
    expect(
      shouldWebClientSpeakDialogue(
        {
          response_id: "resp-1",
          category: "completion_summary",
          priority: "interactive",
          display_text: "Chrome is using 4.2 GB.",
          spoken_text: "Chrome is using 4.2 gigabytes.",
          speakable: true,
          playback_owner_client_id: "desktop-notch-1",
        },
        "aoi-web-9",
        guard,
      ),
    ).toBe(false);

    // Owned by Web -> Web speaks ONCE and deduplicates reconnect replays!
    const webDialogue = {
      response_id: "resp-2",
      category: "conversational_answer",
      priority: "interactive" as const,
      display_text: "Switched audio to Web.",
      spoken_text: "Switched audio to Web.",
      speakable: true,
      playback_owner_client_id: "aoi-web-9",
    };
    expect(shouldWebClientSpeakDialogue(webDialogue, "aoi-web-9", guard)).toBe(true);
    expect(shouldWebClientSpeakDialogue(webDialogue, "aoi-web-9", guard)).toBe(false);
  });
});
