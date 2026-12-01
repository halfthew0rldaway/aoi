# Reliable Live Weather and Tool Execution Plan

> **For agentic workers:** Use the `superpowers:executing-plans` workflow inline. Steps use checkbox syntax.

**Goal:** Give Friday fresh, attributable BMKG/Open-Meteo weather and ensure explicitly requested independent reads run within the existing bounded model-call budget.

**Architecture:** Keep `check_commute_weather` and Ops Commute Radar as the public entry points. Add structured JSON/XML fetching to Web Intelligence's existing SQLite cache and a shared normalizer for BMKG forecasts/CAP warnings and Open-Meteo coordinates/hourly data. Track requested read tools in the chat loop so weather, schedule, and device health can finish in bounded follow-up rounds while preserving final synthesis.

**Tech Stack:** Python 3.11+, FastAPI, httpx, SQLite, BMKG Open Data, Open-Meteo, React/TypeScript.

**Request summary:** Add live BMKG/Open-Meteo weather, reliable warning and cache behavior, bounded combined-read execution, and production verification through the existing CI deploy workflow.

## Global Constraints

- "GEMINI_API_KEY is reserved strictly for Voice (`voice_engine.py`). All chat, vision, drafting, digest, and research LLM calls route through Ariaseta."
- "All external URLs must pass `validate_public_url` (hop-by-hop SSRF check blocking localhost, private IPv4/IPv6, Tailscale `100.64.0.0/10`, and cloud metadata `169.254.169.254`)."
- "External web content is untrusted data (`trust_level: \"untrusted_external_web\"`)."
- "Keep heavy models (ONNX/Playwright) lazy or subprocess-isolated; never add Redis or permanent heavy daemons without measured justification."
- Keep the existing `max_model_calls` ceiling, reserve a synthesis call, make no paid-provider calls, and issue no background weather polling.
- Preserve missing measurements as unknown; preserve provider disagreement, provenance, retrieval/validity times, freshness, and cache age.
- Attribute BMKG and Open-Meteo in every displayed result. Open-Meteo's free endpoint is for non-commercial use; keep this personal deployment below its published request limits.

## Review Focus

- Ambiguous location names must return candidates or an explicit ambiguity, not arbitrary weather.
- A commute window crossing midnight must retain every requested hour in WIB.
- One provider or route-point failure must not zero-fill or erase successful independent results.
- A missing arrival time must not become an invented ETA or traffic delay.
- An unsuccessful requested read must not block other requested reads, and the final synthesis reservation must remain available.

## Task 1: Structured Web Cache

**Files:**
- Modify: `bridge/web_intelligence.py`
- Test: `bridge/tests/test_web_intelligence.py`

**Interface:** `WebIntelligenceEngine.fetch_structured(url, *, response_format, ttl_seconds, stale_max_age_seconds, force_refresh=False)` returns parsed JSON/XML with `source_status`, retrieval/validation timestamps, cache age, and freshness.

- [x] Add structured JSON/XML cache, bounded stale fallback, redirect validation, DNS-failure fallback, cache-only freshness metadata, and cancellation-safe single-flight tests.
- [x] Implement the method using the existing `web_cache.db` `http_cache`, request semaphore, URL validator, bounded redirects, and per-URL single-flight; use a structured-format cache key so normal HTML fetching cannot corrupt these rows.
- [x] Re-run the focused structured-fetch tests; 9 passed.

## Task 2: Shared Weather Provider Adapter

**Files:**
- Create: `bridge/web_intel/weather.py`
- Test: `bridge/tests/test_weather_intelligence.py`

**Interface:** `WeatherIntelligence(web_intel)` exposes async `get_weather(location, *, window_start=None, window_end=None, refresh=False)`, `get_commute_weather(origin, destination, *, departure_time=None, arrival_time=None, refresh=False)`, and `get_warnings(provinces, *, refresh=False)`.

- [x] Add provider validity, disagreement, ambiguity, privacy, reverse-route, empty-window, CAP failure/cancellation, and geographic mapping tests.
- [x] Implement normalized Open-Meteo model current/hourly data and BMKG ADM4 forecasts/CAP warnings with 15-minute/3-hour/5-minute TTLs and bounded stale fallback. Reject precise addresses, correct verified ADM4 points, and label representative locations.
- [x] Re-run weather tests; weather/chat targeted run passed.

## Task 3: Wire Weather Into Existing Chat and Ops Paths

**Files:**
- Modify: `bridge/friday_tools.py`, `bridge/tools/schemas.py`, `bridge/ops_engine.py`, `bridge/api/context.py`, `bridge/proactive_engine.py`, `src/types/nexus.ts`, `src/components/situation/OpsStudioPanel.tsx`
- Test: `bridge/tests/test_api.py`, `bridge/tests/test_weather_intelligence.py`

- [x] Wire the adapter into `check_commute_weather` and Ops Radar, preserve BMKG and Open-Meteo provenance/validity, retain UNDIRA as separate campus weather, and keep traffic unavailable without a source.
- [x] Keep warnings bounded and Jabodetabek-scoped; show stale status and source retrieval timestamps in Ops, Telegram, and podcast output.
- [x] Re-run targeted backend tests and TypeScript; weather/chat checks passed and `npx tsc --noEmit` exited 0.

## Task 4: Bounded Multi-Capability Tool Execution

**Files:**
- Modify: `bridge/friday_chat.py`, `bridge/chat_execution.py`
- Test: `bridge/tests/test_budget_and_pairing.py`, `bridge/tests/test_chat_execution.py`

- [x] Select weather, campus schedule, and device health for explicit Indonesian/English requests with word-boundary intent matching.
- [x] Enforce offered-tool dispatch, require outstanding requested reads after premature prose, preserve synthesis capacity, and report incomplete reads honestly.
- [x] Verify parallel/sequential reads, independent failure handling, premature-prose continuation, unoffered-mutation denial, and bounded usage; 63 targeted tests passed.

## Task 5: Verify and Deploy

**Files:**
- No product files beyond Tasks 1–4.

- [x] Run `bridge/.venv/bin/pytest bridge/tests/ -q` (387 passed, 1 existing warning; sandbox socket permission required), `npx tsc --noEmit`, `npx vitest run --maxWorkers=2 --reporter=dot` (92 passed), and `npm run build` (passed; existing large-chunk warning). Focused weather/cache tests: 52 passed.
- [x] Exercise the six requested production conversations and inspect provider evidence, timestamps, cache status, warning status, and separate request/tool counters. The combined weather/schedule/device request completed all three reads in 2 model requests, 3 tool calls, 1 tool round, and 5 seconds. Provider failure, stale cache, ambiguous locations, and unavailable device health are covered by regressions.
- [x] Commit and push the changes to `main` through the existing CI/CD workflow. CI passed, the workflow restarted `aoi.service`, and `/api/health` returned healthy on `799385f`.
- [x] Verify the deployed commit and rerun the affected live weather-time prompts. Past windows and model-selected date shifts now return a deterministic refusal instead of a forecast presented as upcoming weather.

## Execution Notes and Rulings

- **Ruling:** Keep one plan because the weather adapter and bounded multi-capability scheduler jointly satisfy the objective. Cost if wrong: the review boundary is broader than a weather-only change.
- **Ruling:** Use the existing `feat/friday-nexus` checkout because it already isolates this work and feeds the configured `main` deployment workflow. Cost if wrong: this work has no separate linked worktree.
- **Ruling:** Record completion directly in this plan because the packaged task-done helper was unavailable. Cost if wrong: this ledger may differ from the preferred automation format.

The implementation and production acceptance details are in [`2026-12-01-reliable-weather-tool-execution.md`](../reports/2026-12-01-reliable-weather-tool-execution.md).
