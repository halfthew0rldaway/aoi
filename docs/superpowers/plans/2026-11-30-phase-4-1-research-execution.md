# Phase 4.1 Research Context and Bounded Execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Preserve reloadable research evidence while reducing repeated prompt payloads, and enforce one bounded model/tool execution policy across provider candidates and fallback engines.

**Architecture:** Add turn-scoped source-text persistence and a compact evidence ledger around the existing web research tables/cache. Add a turn-scoped execution budget and result ledger used by direct-provider, nested research/digest LLM calls, OpenClaw, and Ollama; expose actual per-round usage and user-configurable call/output-token/time limits without fabricating costs.

**Tech Stack:** Python 3.11+, SQLite, FastAPI/Pydantic, async provider streams, pytest, React, TypeScript, Vitest.

**Spec:** `docs/superpowers/specs/2026-11-30-phase-4-1-design.md`

## Global Constraints

- Reuse `research_sessions`, source URLs/hashes, claims, and the HTTP cache where possible.
- Keep complete fetched text outside model context, bounded by the existing 7,500-character tool fetch limit; retain source provenance.
- Keep citations, numeric values, caveats, contradictions, and original source reload references intact.
- Do not log provider prompts, private source contents, or secrets.
- A cost is reportable only from provider-reported cost or a verified, timestamped model price configuration; otherwise report `cost unavailable` and enforce call, output-token, and time limits.
- Preserve compatibility by making added completion-event fields optional.
- Do not alter external tool authorization or mutate operations without explicit existing authorization.

## Review Focus

- Same URL and same passage arrive from search and fetch in separate rounds; keep one citation while retaining caveats and numeric evidence. Pin in Task 2’s dedupe test.
- A citation is needed after compaction; reload its source by the active session/source ID or return an explicit retention error. Pin in Task 1’s session-scoping tests.
- A provider candidate fails after reporting usage, then another candidate succeeds; include both attempts in totals. Pin in Task 3’s fallback test.
- The tool result contains a temporary failure, an explicit refresh, a poll, or a mutation; apply its declared policy rather than blanket duplicate suppression. Pin in Task 4’s policy tests.
- A client supplies limits at or outside the supported range; reject invalid values and never exceed the server ceiling. Pin in Task 5’s schema and API tests.

---

### Task 1: Persist fetched research source text by turn and source ID

**Files:**
- Modify: `bridge/web_intelligence.py` (schema, session/source persistence, fetch/research APIs)
- Modify: `bridge/friday_tools.py` (`execute_friday_tool` context parameters and source retrieval tool)
- Modify: `bridge/tools/schemas.py`
- Modify: `bridge/tools/discovery.py`
- Create: `bridge/tests/test_research_context.py`
- Modify: `bridge/tests/test_web_intelligence.py`

**Interfaces:**
- Produces: `WebIntelligenceEngine.save_research_source(session_id: str, source: dict[str, Any]) -> str` and `load_research_source(session_id: str, source_id: str) -> dict[str, Any] | None`.
- Produces: optional `research_session_id: str | None` on `execute_friday_tool(...)`; the chat loop supplies its server-generated `turn_id`.
- Produces: `load_research_source` tool accepting only a source ID; the executor scopes lookup to the current turn’s research session.

- [ ] **Step 1: Add source persistence and isolation tests**

Add `test_research_source_reload_is_scoped_to_session_and_preserves_text` and `test_research_source_ids_change_when_content_version_changes`: assert cross-session lookup fails, text is preserved up to 7,500 characters, identical URL/content reuses an ID, and changed content at the same URL gets a distinct ID.

- [ ] **Step 2: Run the focused web tests and confirm failures**

Run: `bridge/.venv/bin/pytest bridge/tests/test_research_context.py bridge/tests/test_web_intelligence.py -q`

Expected: FAIL because source persistence and `load_research_source` do not exist.

- [ ] **Step 3: Add an additive source-text table and bounded persistence methods**

Add `research_source_text` keyed by `(session_id, source_id)` with canonical URL, title, status/freshness, content hash, nullable extracted text, text status, and timestamps. Use `source_id = sha256(canonical_url + NUL + content_hash)[:20]`. Limit one stored extract to 7,500 characters and one turn to 20 distinct sources; later sources return an explicit storage-limit status. Keep a 40 MiB total text-store ceiling; evict oldest stored text first by nulling only the text and marking it expired, so source metadata remains and a reload reports “source text expired” rather than silently returning another source.

- [ ] **Step 4: Link fetched and deep-research results to the current turn**

Pass `research_session_id=turn_id` from `friday_chat.py` through `execute_friday_tool` to `fetch_url(...)` and `research_topic(...)`; persist extracted text from successful fetches and research sources. Add `load_research_source` schema/discovery/executor wiring and ensure it cannot read outside the injected session ID.

- [ ] **Step 5: Re-run focused web and isolation tests**

Run: `bridge/.venv/bin/pytest bridge/tests/test_research_context.py bridge/tests/test_web_intelligence.py -q`

Expected: PASS, including source scoping, bounded storage, and stable version-specific IDs.

- [ ] **Step 6: Commit source persistence**

```bash
git add bridge/web_intelligence.py bridge/friday_tools.py bridge/tools/schemas.py bridge/tools/discovery.py bridge/tests/test_research_context.py bridge/tests/test_web_intelligence.py
git commit -m "feat: retain research source text by turn"
```

### Task 2: Compact repeated evidence in later model rounds

**Files:**
- Create: `bridge/research_context.py`
- Modify: `bridge/friday_chat.py` (tool-result capture and subsequent round messages)
- Create or modify: `bridge/tests/test_research_context.py`

**Interfaces:**
- Produces: `ResearchContext.add_tool_result(tool_name: str, result_json: str) -> str`, returning compact JSON suitable for the matching tool message.
- Produces: `ResearchContext.evidence_summary() -> str`, listing stable citation index, source ID, title, URL, freshness/status, relevant excerpt, and caveat/claim metadata; it also exposes safe counters for message/tool-result characters and repeated-source count.

- [ ] **Step 1: Write evidence compaction tests**

Add `test_evidence_ledger_deduplicates_passage_and_preserves_caveats` and `test_compact_context_tracks_safe_composition_counters`: assert repeated URL/passage is represented once, distinct passages remain, numeric facts/caveats/contradictions/freshness/citation/source ID survive, each excerpt is at most 640 characters, there are at most 20 per-turn entries, and counters contain no source text.

- [ ] **Step 2: Run the focused test and confirm failure**

Run: `bridge/.venv/bin/pytest bridge/tests/test_research_context.py -q`

Expected: FAIL because `ResearchContext` does not exist.

- [ ] **Step 3: Implement the compact evidence ledger**

Parse only recognized successful search/fetch/research result shapes. Deduplicate by canonical URL and passage hash. Keep raw extracted text in the session store from Task 1; include only compact evidence references in tool messages and add the summary once to later model rounds. Do not put raw pages or source contents in logs.

- [ ] **Step 4: Re-run compaction and chat prompt tests**

Run: `bridge/.venv/bin/pytest bridge/tests/test_research_context.py bridge/tests/test_artifact_chat.py -q`

Expected: PASS; later round payloads contain citations and caveats without replaying unchanged full page extracts.

- [ ] **Step 5: Commit compact evidence handling**

```bash
git add bridge/research_context.py bridge/friday_chat.py bridge/tests/test_research_context.py
git commit -m "feat: compact repeated research evidence"
```

### Task 3: Add adaptive turn limits and actual per-round usage

**Files:**
- Create: `bridge/chat_execution.py`
- Modify: `bridge/api/schemas.py` (`ChatStreamRequest`)
- Modify: `bridge/api/routes_chat.py`
- Modify: `bridge/friday_chat.py` (direct-provider, fallback-candidate, and Ollama loops)
- Modify: `bridge/friday_tools.py`, `bridge/proactive_engine.py`, and `bridge/web_intelligence.py` (nested tool-triggered LLM calls)
- Create: `bridge/tests/test_chat_execution.py`
- Modify: `bridge/tests/test_api.py` (request-limit validation)
- Modify: `bridge/tests/test_web_intelligence.py`
- Modify: `src/types/nexus.ts` (limits and optional usage event type)
- Modify: `src/lib/api.ts`
- Modify: `src/components/chat/chat-storage.ts`
- Modify: `src/components/chat/EngineSettingsDrawer.tsx`
- Modify: `src/components/chat/FridayChatView.tsx`
- Modify: `src/components/chat/__tests__/chat.test.tsx`

**Interfaces:**
- Produces: `ChatExecutionLimits = { max_model_calls: number; max_output_tokens: number; max_seconds: number }` in `src/types/nexus.ts`, and matching `TurnLimits(max_model_calls: int = 5, max_output_tokens: int = 8192, max_seconds: int = 180)`; request overrides are validated within `1..5`, `256..8192`, and `15..180` respectively.
- Produces: `ExecutionBudget(limits: TurnLimits, started_at: float)` with `reserve_call(phase: Literal["tool", "synthesis"]) -> bool`, `remaining_output_tokens() -> int`, `remaining_seconds() -> float`, `should_continue(*, task_complete: bool, unresolved: bool, evidence_gap: bool, progress_signature: str | None, error: bool, resource_denied: bool = False) -> bool`, `observe_usage(model: str, usage: dict[str, Any])`, and `usage_report() -> dict[str, Any]`.
- Produces: optional `usage` on `ChatStreamEvent.done.data`, including per-round rows and safe `message_chars`, `tool_result_chars`, and `repeated_source_count` counters; without verified pricing, `cost_usd` is null and `cost_status` is `unavailable`.

- [x] **Step 1: Write budget and usage tests**

Add `test_execution_budget_reserves_synthesis_and_honors_limits`, `test_usage_report_includes_failed_candidate_and_nested_tool_calls`, and API test `test_chat_stream_rejects_limits_above_server_ceiling`: assert no more than five calls including nested tools/retries, synthesis remains reserved, configured ranges/time/resource denial are honored, output tokens never go negative, failed-attempt usage and safe counters remain in totals, and one-call limits withhold tools.

- [x] **Step 2: Run the focused tests and confirm failure**

Run: `bridge/.venv/bin/pytest bridge/tests/test_chat_execution.py -q`

Expected: FAIL because `TurnLimits` and `ExecutionBudget` do not exist.

- [x] **Step 3: Implement the shared turn budget and report**

Create one shared budget before trying model candidates and reuse it through direct-provider fallback, OpenClaw, Ollama, and nested research/digest calls made by tools. Count each AOI-issued model attempt against the five-call maximum; treat an opaque OpenClaw CLI invocation as one attempt, cap its timeout by remaining turn time, parse usage if its JSON response provides it, and otherwise report usage/cost unavailable without claiming visibility into hidden internal calls. Start with one tool-capable round where tools are required; grant one additional round only when prior work made progress and unresolved dependencies/evidence remain. Reserve one synthesis call. Stop on completion, two consecutive no-progress rounds, two consecutive classified errors, time/token limit, or resource denial. Apply provider `max_tokens`/Ollama `num_predict` from the remaining output allowance and cap each tool/HTTP timeout by the remaining turn time. With a one-call limit, do not expose tools because a result would leave no synthesis call.

- [x] **Step 4: Wire validated user limits through API and chat settings**

Persist the three limits (`max_model_calls`, `max_output_tokens`, `max_seconds`) in chat local settings with `loadChatExecutionLimits()` and `saveChatExecutionLimits(...)`, expose bounded controls in `EngineSettingsDrawer`, and send them through `FridayChatView` → `ChatStreamRequest`. Keep defaults at five calls, 8,192 output tokens, and 180 seconds; validate the respective `1..5`, `256..8192`, and `15..180` ranges on the server. Do not expose a cost control until a verified price source is configured.

- [x] **Step 5: Capture direct-provider and Ollama usage without losing failed attempts**

Append a usage row for every response that provides usage, including tool-free retries, failed candidate rounds, and non-streaming nested tool LLM calls. Add an optional `execution_budget` to `_call_ariaseta_llm(...)`, reserve each nested attempt against the shared budget, capture returned usage when supplied, and keep non-chat callers unchanged. Parse Ollama `prompt_eval_count` and `eval_count` when present. Emit cumulative and per-round usage on the existing `done` event; omit unavailable provider values instead of recording zero. Keep the event additions optional for older clients.

- [x] **Step 6: Run budget, route, and UI checks**

Run: `bridge/.venv/bin/pytest bridge/tests/test_chat_execution.py bridge/tests/test_artifact_chat.py bridge/tests/test_api.py -q`

Run: `npx vitest run src/components/chat/__tests__/chat.test.tsx --maxWorkers=2 --reporter=dot`

Expected: PASS; a client limit above the server ceiling gets HTTP 422 and per-round usage crosses candidate fallback intact.

- [x] **Step 7: Commit bounded execution limits and usage reporting**

```bash
git add bridge/chat_execution.py bridge/api/schemas.py bridge/api/routes_chat.py bridge/friday_chat.py bridge/friday_tools.py bridge/proactive_engine.py bridge/web_intelligence.py bridge/tests/test_chat_execution.py bridge/tests/test_api.py bridge/tests/test_web_intelligence.py src/types/nexus.ts src/lib/api.ts src/components/chat/chat-storage.ts src/components/chat/EngineSettingsDrawer.tsx src/components/chat/FridayChatView.tsx src/components/chat/__tests__/chat.test.tsx
git commit -m "feat: bound chat execution and report usage"
```

### Task 4: Reuse successful tool results and apply explicit retry policies

**Files:**
- Modify: `bridge/chat_execution.py`
- Modify: `bridge/friday_chat.py` (both direct-provider and Ollama tool loops)
- Modify: `bridge/friday_tools.py`, `bridge/tools/schemas.py`, `bridge/tools/discovery.py`, and `bridge/web_intelligence.py` for explicit refresh and research-status semantics
- Modify: `bridge/tests/test_chat_execution.py`
- Modify: `bridge/tests/test_capability_discovery.py` if a tool is added to discovery

**Interfaces:**
- Produces: `ToolPolicy(cache_success: bool, retry_transient_once: bool, poll: bool, refresh_argument: str | None, mutation: bool, idempotent: bool)`.
- Produces: `ToolResultLedger.run(tool_name: str, arguments: dict[str, Any], executor: Callable[[], Awaitable[str]], policy: ToolPolicy) -> str`; concurrent identical calls share one task, successful reads reuse the original result, and only declared-safe transient failures retry once.
- Produces: `fetch_webpage` accepts optional `force_refresh: bool = false`; `get_research_session` accepts no model-supplied ID and reads only the injected current-turn session ID.

- [ ] **Step 1: Write ledger behavior tests**

Add `test_tool_result_ledger_reuses_success_and_coalesces_inflight`, `test_tool_result_ledger_retries_only_retryable_read_once`, and `test_poll_refresh_and_mutation_policies_are_distinct`: assert success reuse/coalescing, one retry only for `retryable: true` timeout/429/5xx read failures, no retry for blocked/4xx/validation results, explicit refresh uses a distinct key, session polling is uncached, and repeated mutations return the first result without executing twice.

- [ ] **Step 2: Run the focused tests and confirm failure**

Run: `bridge/.venv/bin/pytest bridge/tests/test_chat_execution.py -q`

Expected: FAIL because `ToolResultLedger` does not exist.

- [ ] **Step 3: Define conservative per-tool policies and implement the ledger**

Cache successful results for `web_search`, `fetch_webpage` without forced refresh, `research_grounded`, and `load_research_source`; coalesce identical concurrent calls. Executors mark only timeout, 429, and 5xx read failures as `retryable: true`; blocked URLs, other 4xx responses, and validation failures are permanent. Retry at most once for a declared temporary read failure. Exclude `get_research_session` polling from result caching, add `force_refresh` to `fetch_webpage` and include it in canonical keys. Apply at-most-once/return-first-result behavior to all `MUTATING_TOOLS`, `create_artifact`, `revise_artifact`, `convert_artifact`, `deliver_artifact`, `run_deep_research`, and `digest_url`; only retry a mutation if its policy explicitly declares safe idempotency. Unknown tools default to at-most-once with no retry.

- [ ] **Step 4: Use the same ledger across provider candidates and fallback loops**

Replace the direct-provider `seen_tool_calls` placeholder response and add the same ledger to Ollama. Preserve artifact operation IDs and authorization checks. Ensure duplicate calls return the stored successful output, not a generic placeholder.

- [ ] **Step 5: Verify failure/retry/mutation compatibility**

Run: `bridge/.venv/bin/pytest bridge/tests/test_chat_execution.py bridge/tests/test_artifact_chat.py bridge/tests/test_intel_lifecycle.py bridge/tests/test_capability_discovery.py bridge/tests/test_web_intelligence.py -q`

Expected: PASS; mutations remain guarded and only declared transient reads retry.

- [ ] **Step 6: Commit tool execution policies**

```bash
git add bridge/chat_execution.py bridge/friday_chat.py bridge/friday_tools.py bridge/tools/schemas.py bridge/tools/discovery.py bridge/tests/test_chat_execution.py bridge/tests/test_capability_discovery.py bridge/tests/test_web_intelligence.py
git commit -m "fix: apply safe tool retry and replay policies"
```

### Task 5: Cross-capability evaluation and research efficiency report

**Files:**
- Modify if needed: `bridge/eval_live_llm.py`
- Create: `docs/superpowers/reports/2026-11-30-phase-4-1-research-evaluation.md`

- [ ] **Step 1: Run bounded cases with user-configured call/token limits**

Evaluate research→PDF, research→spreadsheet, project context plus current docs, personal memory plus tasks, inventory plus learning summary, and device diagnostics plus past troubleshooting. Use the configured per-turn call/output-token/time limits; use a cost ceiling only if a verified provider/model rate is available. Do not print keys or prompts.

- [ ] **Step 2: Record factual per-case results**

For each case record tool routing, completion, citation/source accuracy, artifact validity where applicable, actual per-round and cumulative tokens, safe composition counters, model-call count, latency, admission result, and before/peak/after resource readings. Mark cost unavailable unless sourced. Do not claim long-term stability from these short checks.

- [ ] **Step 3: Commit the evaluation report with the implementation**

Include observed failures and unverified provider capabilities; do not convert a skipped or denied case into a pass.
