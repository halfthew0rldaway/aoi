---
name: nightly-dream-consolidator
description: Consolidate daily AOI chats, Second Brain notes, Telegram drops, and Intel episodes into atomic Hermes rules, causal edges, and DREAMS.md synthesis without context rot.
---

# Nightly Dream Consolidator

Run a structured consolidation pass across the day's operational traces (`aoi_ops.db` chat threads, `second_brain.db` notes, `intel_engine.db` episodes, and `brain-dump.md`).

## Protocol

1. **Extract high-signal deltas only:**
   - Capture explicit user preferences, engineering conventions, recurring habits, and verified architectural decisions.
   - Ignore small talk, one-off queries, and unverified speculation.
2. **Stage as candidates first:**
   - Emit atomic Hermes rules (`category`, concise 1–2 sentence `lesson`, `confidence`) and causal edges (`cause -> relation -> effect`, `confidence`).
   - Always attach a `source_ref` pointing to the thread, note, or episode that produced the insight.
   - Never auto-overwrite existing verified rules without deduplication.
3. **Synthesize `DREAMS.md`:**
   - Append a concise dated synthesis block summarizing key themes, open knowledge gaps, and proposed memory upgrades.
4. **Prevent context rot:**
   - Deduplicate near-identical lessons before staging.
   - Keep every lesson actionable, falsifiable, and under 220 characters.
