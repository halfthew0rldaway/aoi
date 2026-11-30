# Phase 4.1 Cgroup-Aware Resource Admission Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Admit memory-intensive AOI work against the running service’s actual cgroup, share one concurrency gate across tool-created engines, and bound/recover the isolated vector worker.

**Architecture:** Add a reusable cgroup/host sampler and one `ResourceCoordinator` owned by `AppContext`. Inject the same coordinator into vector, OCR, artifact/PDF, web/browser, and chat tool paths; deny new heavy work when memory reserve or serialized capacity is unavailable.

**Tech Stack:** Python 3.11+, Linux cgroup v2, `/proc`, FastAPI, SQLite-backed vector pipeline, pytest, systemd read-only inspection.

**Spec:** `docs/superpowers/specs/2026-11-30-phase-4-1-design.md`

## Global Constraints

- Resolve the current process cgroup from `/proc/self/cgroup`; read that cgroup’s `memory.current`, `memory.high`, `memory.max`, and `memory.events`.
- Retain host available-memory, swap, and memory-pressure checks.
- Keep one shared admission/concurrency coordinator in the application context.
- Do not change `MemoryHigh`, `MemoryMax`, systemd configuration, or browser enablement.
- Keep Playwright disabled on production; do not install browser packages or run Chromium on the VPS.
- Before any future browser enablement require process-level network isolation, verified cleanup/cancellation, and a measured memory envelope that leaves ordinary chat headroom.
- Run at most one bounded heavy live workload at a time; deny/stop when the measured reserve is exceeded.

## Review Focus

- `/sys/fs/cgroup` is mounted but the service lives below `system.slice/aoi.service`; read the service cgroup instead of silently falling back to host memory. Pin in `test_cgroup_probe_resolves_nested_v2_hierarchy`.
- `memory.high` or `memory.max` contains `max`, or cgroup files are unavailable; preserve correct fallback/unknown behavior. Pin in `test_resource_admission_parses_unlimited_and_host_fallback`.
- Two independently constructed tool engines request heavy work simultaneously; they must share one gate. Pin in `test_shared_coordinator_denies_concurrent_heavy_work`.
- The persistent worker stops writing or hangs before a newline; `call(timeout=...)` must actually time out, terminate, and recover. Pin in `test_subprocess_call_times_out_terminates_and_recovers`.
- A live heavy check starts near the admission threshold; deny it before launch and record the reason rather than bypassing the guard. Pin in Task 2’s near-threshold admission test and Task 4’s live-check record.

---

### Task 1: Resolve cgroup paths and expose bounded resource snapshots

**Files:**
- Create: `bridge/runtime_resources.py`
- Create: `bridge/tests/test_runtime_resources.py`
- Modify: `bridge/vector_engine.py` (`_is_memory_tight` integration)

**Interfaces:**
- Produces: `CgroupProbe.read() -> CgroupSnapshot` with cgroup path, current/high/max bytes, `memory.events`, host available memory, available swap, memory PSI averages, and process RSS.
- Produces: `ResourceSnapshot` with the same measurements and an explicit `cgroup_status` of `available`, `unlimited`, or `unavailable`.
- Produces: `ResourceCoordinator.try_acquire(workload: str) -> ResourceLease | None`; admission denies when one heavy lease is active, current usage is at least 78% of the effective finite limit (`memory.high`/`memory.max`), host `MemAvailable` is below 420 MiB, free swap is below 128 MiB, or memory PSI `full avg10` is at least 1.0%.

- [ ] **Step 1: Write cgroup and threshold tests**

Add `test_cgroup_probe_resolves_nested_v2_hierarchy`, `test_resource_admission_parses_unlimited_and_host_fallback`, and `test_resource_coordinator_limits_one_heavy_lease`. Use temporary fake `/proc/self/cgroup`, `/proc/self/mountinfo`, cgroup files, `/proc/meminfo`, swap and pressure files to test v2 path resolution, finite versus `max` limits, `memory.events`, host reserve denial, low-swap/full-pressure denial, and the 78% threshold.

- [ ] **Step 2: Run the focused test and confirm failure**

Run: `bridge/.venv/bin/pytest bridge/tests/test_runtime_resources.py -q`

Expected: FAIL because the cgroup probe and coordinator do not exist.

- [ ] **Step 3: Implement cgroup v2 resolution and snapshots**

Resolve the unified hierarchy entry from `/proc/self/cgroup` against the cgroup2 mount in `/proc/self/mountinfo`; do not assume the process cgroup is the mount root. Treat literal `max` as unlimited. When cgroup data is unavailable, return an explicit unavailable status and use host reserve/pressure values for fallback admission.

- [ ] **Step 4: Implement serialized admission and workload sampling**

Add a process-shared coordinator with one heavy-work lease. Record before, sampled peak, and after cgroup/process RSS values by workload; expose denial reason and whether the cgroup limit was observed. Use a bounded wait and deny instead of running when the gate is occupied or reserve checks fail.

- [ ] **Step 5: Adapt the vector engine’s memory check**

Have `VectorRecallEngine._is_memory_tight()` consult the injected coordinator snapshot. Preserve standalone fallback behavior for tests/CLI-created engines without an application context.

- [ ] **Step 6: Re-run resource tests**

Run: `bridge/.venv/bin/pytest bridge/tests/test_runtime_resources.py -q`

Expected: PASS for nested cgroup, host fallback, finite/unlimited limits, pressure, threshold, and lease serialization cases.

- [ ] **Step 7: Commit cgroup snapshots and admission**

```bash
git add bridge/runtime_resources.py bridge/vector_engine.py bridge/tests/test_runtime_resources.py
git commit -m "feat: add cgroup-aware resource admission"
```

### Task 2: Share admission across application and heavy tool paths

**Files:**
- Modify: `bridge/api/context.py` (`AppContext`)
- Modify: `bridge/friday_api.py` (single coordinator construction and dependency injection)
- Modify: `bridge/api/routes_core.py` (OCR and vector sync routes)
- Modify: `bridge/api/routes_artifacts.py` (direct artifact/PDF endpoints)
- Modify: `bridge/friday_chat.py` (tool invocation context)
- Modify: `bridge/friday_tools.py` (tool engines and artifact/PDF work)
- Modify: `bridge/artifacts/service.py` if a shared service-level lease is required to cover tool and API entry points
- Modify: `bridge/vector_engine.py`
- Modify: `bridge/web_intelligence.py` (browser escalation gate)
- Modify: `bridge/tests/test_runtime_resources.py`, `bridge/tests/test_api.py`, `bridge/tests/test_artifact_api.py`

**Interfaces:**
- Consumes: `ResourceCoordinator.try_acquire(workload)` and `ResourceLease.close()` from Task 1.
- Produces: `AppContext.resource_coordinator: ResourceCoordinator`; tool executor accepts optional `resource_coordinator`, `vector_engine`, and `web_intel` references so production-created tools reuse shared services.

- [ ] **Step 1: Write tests for shared ownership and denied workloads**

Add `test_shared_coordinator_denies_concurrent_heavy_work`, `test_ocr_and_vector_sync_return_denied_without_work`, `test_artifact_generation_returns_denied_without_renderer`, `test_near_threshold_heavy_work_is_denied`, and `test_browser_gate_stays_disabled_without_flag`. Assert separately invoked vector/web tool paths receive the same coordinator instance; an occupied lease denies a second heavy task; denied/near-threshold OCR, vector-sync, and direct artifact/PDF requests return structured unavailable responses without calling OCR, inference, or renderer; and browser execution remains disabled when its feature flag is unset.

- [ ] **Step 2: Wire one coordinator through `AppContext`**

Construct the coordinator once in `create_app()`, pass it to the shared `VectorRecallEngine` and `WebIntelligenceEngine`, and pass the same instance through the chat tool closure into `execute_friday_tool`. Avoid constructing independent production gates in each tool call.

- [ ] **Step 3: Gate OCR, vector sync/inference, artifact conversion, and browser work**

Acquire a workload lease before OCR/PDF conversion, vector sync/model loads, and browser launch. Return an honest unavailable/denied response when admission fails; preserve FTS fallback for semantic retrieval. Keep browser disabled under current production configuration and leave its enable flag untouched.

- [ ] **Step 4: Verify shared gate tests and route compatibility**

Run: `bridge/.venv/bin/pytest bridge/tests/test_runtime_resources.py bridge/tests/test_api.py bridge/tests/test_artifact_api.py bridge/tests/test_web_intelligence.py -q`

Expected: PASS; route auth remains enforced and denied workloads do not invoke expensive implementations.

- [ ] **Step 5: Commit shared resource admission wiring**

```bash
git add bridge/api/context.py bridge/friday_api.py bridge/api/routes_core.py bridge/api/routes_artifacts.py bridge/friday_chat.py bridge/friday_tools.py bridge/artifacts/service.py bridge/vector_engine.py bridge/web_intelligence.py bridge/tests/test_runtime_resources.py bridge/tests/test_api.py bridge/tests/test_artifact_api.py
git commit -m "feat: share resource gate across heavy workloads"
```

### Task 3: Enforce subprocess timeout and recovery

**Files:**
- Modify: `bridge/vector_engine.py` (`_SubprocessInferenceClient.call`)
- Modify: `bridge/tests/test_runtime_resources.py`

**Interfaces:**
- Consumes: existing `call(payload: dict[str, Any], timeout: float = 45.0) -> dict[str, Any] | None` API.
- Produces: a call that honors its timeout while waiting for worker output, terminates and reaps a hung worker, and can start a clean worker on a later call.

- [ ] **Step 1: Add a hung-worker and recovery test**

Run a temporary worker that accepts one request but delays its response beyond a short test timeout. Assert `call(...)` returns `None` within the bound and its process is no longer alive; then replace the worker with a responding fixture and assert the next call succeeds.

- [ ] **Step 2: Run the test and confirm it exposes the blocking read**

Run: `bridge/.venv/bin/pytest bridge/tests/test_runtime_resources.py::test_subprocess_call_times_out_terminates_and_recovers -q`

Expected: FAIL or exceed the test timeout under the current blocking `stdout.readline()` implementation.

- [ ] **Step 3: Implement a real pipe-read deadline and guaranteed cleanup**

Use a deadline-aware pipe wait on the supported Linux runtime. On timeout, close/terminate/kill as needed, reap the child, clear the cached process, and keep request serialization under the existing client lock.

- [ ] **Step 4: Verify timeout and normal request behavior**

Run: `bridge/.venv/bin/pytest bridge/tests/test_runtime_resources.py -q`

Expected: PASS; ordinary worker responses still parse and a timed-out worker is fully reaped before retry.

- [ ] **Step 5: Commit worker timeout recovery**

```bash
git add bridge/vector_engine.py bridge/tests/test_runtime_resources.py
git commit -m "fix: enforce vector worker read timeout"
```

### Task 4: Deploy behind the guard and run safe live workload checks

**Files:**
- Create: `docs/superpowers/reports/2026-11-30-phase-4-1-resource-evaluation.md`
- No systemd or browser configuration changes.

- [ ] **Step 1: Complete full release verification before push/deploy**

Run: `bridge/.venv/bin/pytest bridge/tests/ -q`

Run: `npx tsc --noEmit`

Run: `npx vitest run --maxWorkers=2 --reporter=dot`

Run: `npm run build`

Run: `bridge/.venv/bin/pytest bridge/tests/test_architecture_boundaries.py -q`

Run: `npm audit --omit=dev`

Run: `bridge/.venv/bin/pip-audit` when installed; otherwise record the tool as unavailable.

Expected: tests, typecheck, build, and architecture checks pass; security results are recorded and resolved before release (or explicitly reported unavailable). Commit and push the verified `feat/friday-nexus` branch. Promote that reviewed commit through the repository’s normal main-branch release path before using the documented VPS deployment command; do not deploy an unmerged feature branch by resetting production to it.

Before pushing, include the approved design and four plans:

```bash
git add docs/superpowers/specs/2026-11-30-phase-4-1-design.md docs/superpowers/plans/2026-11-30-phase-4-1-identity.md docs/superpowers/plans/2026-11-30-phase-4-1-blob-contract.md docs/superpowers/plans/2026-11-30-phase-4-1-research-execution.md docs/superpowers/plans/2026-11-30-phase-4-1-resource-admission.md
git commit -m "docs: plan Phase 4.1 operational hardening"
git push origin feat/friday-nexus
```

- [ ] **Step 2: Capture a fresh pre-deploy service sample and deploy the pushed commit**

Record service cgroup `memory.current`, `memory.peak`, `memory.high`, `memory.max`, `memory.events`, host available memory/swap/pressure, running commit, service state, and browser enablement. Deploy only the reviewed commit now present on `origin/main` using the repository’s documented procedure. Preserve the existing systemd limits and browser-disabled config; record the rollback commit.

- [ ] **Step 3: Verify the deployed cgroup probe before any heavy live workload**

Read the application’s own resource snapshot and compare it with the service cgroup files. Expected: resolved cgroup path and limits match `/sys/fs/cgroup/system.slice/aoi.service/`; if not, stop live workloads and fix the probe locally.

- [ ] **Step 4: Run one semantic retrieval and embedding check**


Record admission and before/peak/after cgroup/process RSS for one first semantic retrieval and one explicit embedding request. If the gate denies either operation, record it as unverified and do not bypass it. Re-sample before continuing.

- [ ] **Step 5: Run one reranker check**

Only if the fresh sample still leaves reserve and Task 4’s admission gate grants it, run one reranker request and record before/peak/after readings. Stop if the check is denied or the service degrades.

- [ ] **Step 6: Measure one vector sync separately from startup**

Check whether `aoi-sync.timer` or `aoi-sync.service` is currently running; do not overlap a manual sync with the scheduled one. If admission is granted, run one sync and record before/peak/after cgroup/RSS, service/timer timestamps, and vector-ledger delta. Do not attribute all `memory.events max` changes to one sync without an interval measurement.

- [ ] **Step 7: Run one cognitive processing check**

If the latest sample and admission gate allow it, run one bounded cognitive-processing request and record its resource readings. Otherwise record it as production-unverified.

- [ ] **Step 8: Run one small PDF artifact check**

If admitted, create or convert one small PDF through the normal authenticated application path, verify the artifact, and record resource readings. Do not issue a batch.

- [ ] **Step 9: Run one OCR check**

Only if the sample leaves reserve and the gate grants it, run OCR on one small existing test fixture and record resource readings. Do not upload or persist unrelated user documents for this check.

- [ ] **Step 10: Check ordinary chat concurrency**

If the guard, service health, and fresh sample leave headroom, run one short chat while at most one admitted heavy workload is active. Otherwise run a standalone bounded chat and mark concurrency unverified. Never start a second heavy workload concurrently.

- [ ] **Step 11: Reconcile the four approved production identity files**

After the fresh resource sample and release checks pass, execute Task 2 of `2026-11-30-phase-4-1-identity.md`: create timestamped same-directory backups, make only the approved address-line replacements, and verify unrelated workspace files, history, personal facts, and reflexions remain unchanged.

- [ ] **Step 12: Verify worker idle reclamation and production browser state**

After the admitted vector workload, confirm the worker exits after its configured 60-second idle timeout. Verify browser enablement remains disabled and no Chromium/Playwright package was installed. Do not run browser work on the VPS.

- [ ] **Step 13: Record rollout and rollback evidence**

Record deployed commit, service health, cgroup sample, workload results, explicit unverified checks, prior commit rollback command, and the four identity backup restore paths from the identity plan. Run the identity plan’s bounded production chat evaluation after those files are updated. Do not claim 24-hour or seven-day stability from short observations.
