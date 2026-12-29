import { describe, expect, it } from "vitest";
import {
  acceptCoordinatorEvent,
  shouldWebClientSpeakDialogue,
  shouldWebCoordinatorRoute,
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

  it("routes everyday commands and contextual follow-ups consistently with Desktop", () => {
    expect(shouldWebCoordinatorRoute("Open Spotify and play The 1975", false)).toBe(true);
    expect(shouldWebCoordinatorRoute("Take a note that I need to send the report tomorrow", false)).toBe(true);
    expect(shouldWebCoordinatorRoute("Find the note about the project", false)).toBe(true);
    expect(shouldWebCoordinatorRoute("Remind me tomorrow at 9am to call the client", false)).toBe(true);
    expect(shouldWebCoordinatorRoute("Continue what we were doing yesterday", false)).toBe(true);
    expect(shouldWebCoordinatorRoute("Make it smaller", false)).toBe(true);
    expect(shouldWebCoordinatorRoute("Go back", false)).toBe(true);
    expect(shouldWebCoordinatorRoute("Do it again", false)).toBe(true);

    // Follow-up utterances while a task is live
    expect(shouldWebCoordinatorRoute("Open the second result", true)).toBe(true);
    expect(shouldWebCoordinatorRoute("Something more upbeat", true)).toBe(true);
    expect(shouldWebCoordinatorRoute("Save it as project notes", true)).toBe(true);
    expect(shouldWebCoordinatorRoute("Never mind", true)).toBe(true);

    // Casual chat without active task stays on standard AOI chat stream
    expect(shouldWebCoordinatorRoute("Hey Friday, how's it going?", false)).toBe(false);
    expect(shouldWebCoordinatorRoute("I'm so tired today.", false)).toBe(false);
  });
});
