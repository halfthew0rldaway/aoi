# Phase 4.1 Operational Stabilization and Research Efficiency

**Status:** Proposed for review
**Base:** `aa9bc85` (`feat/friday-nexus`)
**Scope:** Focused, staged refinement of prompt identity, research context, tool execution budgets, duplicate handling, and measured resource admission. Preserve the modular monolith and existing API behavior.

## Goals

- Stop conflicting workspace instructions and old assistant replies from teaching Friday to address Bleu as “nu”; make using Bleu’s name optional.
- Make the Blob test verify browser behavior rather than JavaScript constructor identity.
- Keep research evidence, citations, caveats, and original extracted passages available while sending compact, deduplicated context in later model rounds.
- Replace fixed tool-round transitions with per-request bounded budgets and reserve a final synthesis call.
- Reuse completed tool results, allow safe retries and polling, and protect mutations from accidental repeats.
- Admit memory-heavy work against the AOI service’s actual cgroup and serialize overlapping work across tool-created engine instances.
- Measure real token usage, completion, citations, latency, and resource use without claiming unobserved long-term stability.

## Read-only findings

### Blob/download path

- `requestArtifactBlob()` checks the response and returns `response.blob()`; the stored-artifact drawer uses `URL.createObjectURL()` and a download anchor.
- The focused Vitest file passes 10/10 and the complete frontend suite passes 97/97 on this checkout.
- Local Chrome 147 returned a valid PDF Blob from another frame: its MIME type and bytes were correct, `URL.createObjectURL()` succeeded, and the download produced the expected 31 bytes even though parent-frame `blob instanceof Blob` was false. A PNG screenshot was also produced.
- Production has neither Playwright nor Chromium installed, so no browser package will be installed on the VPS for this phase.

### Identity and history

- The production `identity_core.owner` is `Bleu`; no active personal-fact or reflexion row with a `nu` addressing rule was found.
- Production `IDENTITY.md`, `SOUL.md`, and `AGENTS.md` list `nu` as an allowed/current form of address. `USER.md` contradicts itself: it says only Bleu, then later lists `nu`, `bleu`, `blu`, and `wizzy` as permitted.
- The saved AOI chat store has 10 threads and 47 assistant messages. 29 exact standalone “nu” references occur in 8 threads, and those messages are marked `remote_llm`.
- Direct-provider prompt construction reads the contradictory persona files, appends a current preference block, then replays up to 16 recent messages. Old assistant replies therefore remain part of resumed context. The separate OpenClaw path sends a user message into the persisted OpenClaw workspace and session.
- The expected OpenClaw session directory was empty at inspection. No chat history will be erased or rewritten. The alias conflict in workspace instructions is already a sufficient root cause; history is an additional source of reinforcement.

### Research, execution, and duplicate calls

- A direct-provider turn has a fixed five model rounds, with tools permitted in the first four and a forced final-synthesis prompt in round five. The Ollama path uses four rounds. Per-round prompt usage is folded into totals, but per-round composition is not exposed, and failed model-candidate usage can be lost when candidate state resets.
- Each round resends the system prompt, selected tool schemas, recent chat messages, and prior tool-call/results. `bound_tool_result()` limits an individual result, but does not stop unchanged evidence from being resent on every round.
- `research_sessions` already preserve queries, source references, excerpts, claims, contradictions, and reports. The web cache retains extracted page text. `run_deep_research` creates a separate session instead of linking it to the current chat turn.
- Duplicate calls are marked seen before execution. A repeated call gets a generic “already called” response instead of the successful result; a transient failure, status poll, or explicit refresh is also suppressed.
- The current loop has no user-configurable financial cap. No trusted price map or actual per-model charge source is recorded in this checkout.

### Live VPS resources and sync

Read-only samples were taken on 2026-11-30. At `02:43:58 +08:00`, the AOI service cgroup reported `MemoryCurrent=358,531,072` bytes, `MemoryPeak=1,006,632,960`, `MemoryMax=1,006,632,960` (960 MiB), `MemoryHigh=infinity`, `memory.events max=749`, and `oom=0`. The host reported about 1.54 GB available, about 0.90 GiB swap in use, and zero recent memory PSI averages. A previous sample showed 318 `max` events; the interval included the next hourly sync, so that increase cannot be attributed solely to the sync.

The `aoi-sync.timer` completed successfully at `02:42:01–02:42:06 +08:00`. Its script posts to `/api/vector/sync`; the vector ledger’s latest update was `01:42:06 WIB`, with 43 `brain_note` records updated. Vector inference is therefore still triggered in the hourly window; it was moved out of startup, not eliminated. The ONNX worker is a child of `aoi.service`, is configured to exit after 60 idle seconds, and was absent at the later snapshot. The separate `aoi-sync.service` only runs the curl orchestration and has no memory limit; the endpoint and ONNX child remain under `aoi.service`’s 960 MiB cap.

`VectorRecallEngine._is_memory_tight()` checks `/sys/fs/cgroup/memory.current` and `memory.max`. Those root files do not exist on the VPS; the corresponding files do exist under `/sys/fs/cgroup/system.slice/aoi.service/`. Its cgroup-specific check is therefore ineffective there and falls back to host `MemAvailable` only. The service has hit its memory maximum repeatedly, though no OOM kill was recorded.

Production has Playwright and Chromium unavailable, with browser enablement unset (the code default is disabled). Keep browser execution disabled on the VPS and do not install browser packages or raise systemd limits. Before the new admission guard is deployed, do not run heavyweight OCR or ONNX workloads against the live service. Afterward, run at most one bounded workload at a time and only when a fresh cgroup sample leaves the guard’s reserve; abort on threshold breach or service degradation. If the live gate denies admission, characterize that workload locally or in a separately measured staging environment and report production behavior as unverified. Do not run Chromium on the VPS in this phase.

## Proposed design

### 1. Canonical, optional address preference

- Reconcile only the addressing directives in the production workspace’s `IDENTITY.md`, `USER.md`, `SOUL.md`, and `AGENTS.md`: Bleu is the confirmed owner name; use a name only when it sounds natural or avoids ambiguity; otherwise omit it. Remove the contradictory alias directives from current instructions.
- Before touching those production files, create timestamped same-directory backups. Change no unrelated profile content, personal facts, reflective lessons, or conversation history. Verify changed lines and preserve a direct rollback path.
- Adjust the bridge authority helper so it states the canonical preference without requiring every response to use a name. Keep it as the final authority section after retrieved context.
- Preserve saved messages as-is. For prompt reconstruction, make the distinction between past assistant wording and current user preferences explicit without rewriting historical records.
- Add coverage for new chats, resumed histories containing old `nu` replies, casual turns, tool turns, voice mode, the OpenClaw adapter, and the offline fallback. Evaluate Telegram only through a verified owner chat already in the allowlist; do not contact a group or another recipient.

### 2. Blob contract test

- Replace the realm-sensitive `toBeInstanceOf(Blob)` checks with assertions on returned MIME type and exact preview/download bytes through `blob.text()` or `arrayBuffer()`.
- Keep auth-header, route, and HTTP-error checks. Do not change the production `response.blob()` path unless the stronger contract test exposes a real failure.
- Retain the local Chrome cross-realm, object-URL, screenshot, and download result as browser evidence; label it local, not VPS.

### 3. Task-scoped research evidence

- Reuse `research_sessions`, source URLs/hashes, claims, and the HTTP cache. Link a chat research task to its session instead of starting unassociated research state.
- Keep a compact evidence ledger in the model context: source ID, title, URL, retrieval/freshness status, relevant excerpt, claim/caveat, and citation index. Deduplicate the same source and passage across search/fetch rounds.
- Preserve the complete extracted text used for a research task outside the model context and allow it to be reloaded by session/source ID. Keep original text bounded by existing fetch limits and retain provenance; do not compress contradictions, numeric values, caveats, or citation links away.
- Append compact source references to later rounds rather than replaying large unchanged webpage payloads. Keep raw provider/tool messages out of operational logs.
- Capture per-round provider usage plus safe composition counters (message/tool-result character counts and repeated-source counts), and aggregate across model fallback attempts. Do not log prompts or private source contents.
- Cost is reportable only from provider-reported cost or a verified, timestamped model price configuration. When price data is absent, report token counts and “cost unavailable”; do not invent a charge.

### 4. Adaptive bounded execution

- Replace numeric round checks with an execution-budget object that reserves one model call for final synthesis.
- Start simple tasks with the smallest budget; grant extra bounded rounds only for required capabilities, unresolved dependencies, evidence gaps, observed progress, and remaining time/token/cost budget. Stop early on task completion, repeated no-progress, repeated errors, resource denial, or user limit.
- Enforce a hard ceiling across the entire turn, including model-candidate fallback and retries. Keep existing timeouts and add a user-configurable per-turn cost ceiling only when the selected model has verified pricing; otherwise enforce token/time ceilings and report cost as unavailable.
- Emit cumulative and per-round usage in the existing completion event. Preserve compatibility by making added fields optional.

### 5. Tool retry and idempotency policy

- Cache the completed result by tool name and canonical arguments. For an identical concurrent call, coalesce and return the same result instead of a placeholder.
- Reuse successful read results within the turn. Permit a bounded retry after classified temporary failures. Allow status polling and explicit refresh/revalidation when tool arguments or refresh intent make the request distinct.
- Treat mutations separately: use existing turn/operation IDs where available, prevent accidental repeats, and only retry operations that declare safe idempotency.
- Keep an explicit per-tool policy for polling, refresh, retryable failures, and mutation semantics; use a conservative default when semantics are unknown.

### 6. Shared memory-aware work admission

- Resolve the current process’s cgroup from `/proc/self/cgroup`, support cgroup v2 and fallback behavior, and read that cgroup’s `memory.current`, `memory.high`, `memory.max`, and `memory.events`. Retain host available-memory, swap, and pressure checks.
- Put admission and bounded concurrency in the existing shared application context so separately constructed tool engines share the same gate. Coordinate vector sync/inference, OCR, PDF conversion, and any future browser work; degrade to FTS or an honest unavailable response when admission is denied.
- Apply limits to both subprocess and in-process fallbacks. Give the ONNX pipe call a real timeout and guaranteed termination/recovery path. Keep the worker’s idle reclamation and verify the child exits after use.
- Instrument workload classes with before/peak/after cgroup and process RSS snapshots. Do not set `MemoryHigh` or change `MemoryMax` in this phase.
- Keep Playwright disabled on production. Before any future enablement, require process-level network isolation (including redirects, subresources, service workers and WebSockets), verified cleanup/cancellation, and a measured memory envelope that leaves ordinary chat headroom. Local headless Chrome does not qualify as production feasibility evidence.

### 7. Live evaluation and rollout

- Run the requested cross-capability cases with explicit task completion checks: research→PDF, research→spreadsheet, project context+current docs, personal memory+tasks, inventory+learning summary, and device diagnostics+past troubleshooting.
- For each case, record routing, tools executed, cited source accuracy, artifact validity, per-round/cumulative tokens, model rounds, latency, admission result, and pre/peak/post resource readings. Use bounded provider calls and the user-configured cost ceiling.
- Run component checks for first semantic retrieval, embedding, reranking, vector sync, cognitive processing, artifacts/PDF, OCR, and concurrent chat only where the deployed resource gate and a fresh host sample permit. Use one heavy workload at a time with an abort threshold. If the live gate denies work, use local/staging measurements and clearly mark the production workload unverified. Do not claim a live browser workload on a host without the browser runtime.
- Run full backend/frontend/type/build/security/architecture checks before release. Commit and push the verified repository branch as previously requested. Preserve the existing systemd limits and browser-disabled setting. Production rollout and the backed-up workspace preference update occur only after tests and a fresh cgroup safety sample; record the deployed commit and rollback to the prior commit plus restore instructions for the four backed-up files.

## Acceptance criteria

- A cross-realm valid Blob passes by content/MIME contract; the real-browser download works with the exact expected bytes.
- New and resumed direct-provider prompts have no conflicting current address directive, and test outputs do not require a name in every response. Historical data remains unchanged.
- Research round payloads no longer repeat unchanged full page extracts; cited claims retain source IDs and can retrieve original extracted passages. Token usage is actual provider usage, round by round, and costs are explicitly sourced or marked unavailable.
- Simple tasks use fewer model rounds than complex evidence-gathering tasks. The global maximum is never exceeded and a final synthesis call remains available.
- Duplicate successful reads reuse their result; transient errors can retry within policy; polling/refresh works; mutations do not execute twice accidentally.
- Cgroup admission reads the actual AOI service limit and prevents heavy work from starting without measured headroom. Worker timeout, failure recovery, and memory reclamation are observed.
- The hourly vector sync’s measured effects are distinguished from startup behavior. No 24-hour or seven-day stability claim is made from short samples.
- The production browser remains disabled unless a separately reviewed security and resource evaluation passes.
- Full suites and representative live evaluations are reported with actual outcomes and limitations.

## Rollback

- Revert the application commit to the last deployed commit; do not reverse additive SQLite schema changes.
- Restore only the timestamped workspace identity backups if the new text causes a regression. Conversation history, personal facts, research records, and caches remain intact.
- Keep the prior systemd unit and browser-disabled configuration unchanged; no new browser packages need removal.

## Approval gate

This document is the design proposal for the selected bounded staged approach. Implementation and production writes wait until Bleu approves this design. After approval, prepare a separate implementation plan that splits frontend/identity, research/loop/tool policy, and resource operations into independently verifiable workstreams.
