# AOI Living Worker Activity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make AOI background work observable through persisted execution history, a truthful worker panel, real-stage workflow inspection, and an execution-count activity city.

**Architecture:** Extend the existing AOI automation ledger with lifecycle state and aggregate it with the already persisted Intel and research state. Keep other engines as the workers they already are; the UI reads one bounded snapshot and does not create agents or schedulers.

**Tech Stack:** Python 3.11+, FastAPI, SQLite, React 19, TypeScript, React Flow (`@xyflow/react`, MIT), hand-built SVG, AOI tokens and `motion`.

**Spec:** `docs/superpowers/specs/2026-12-02-living-worker-calendar-design.md` (Execution visibility, Activity city, and Security/performance/accessibility sections)

## Global Constraints

- Include manual and app-owned scheduled runs in execution history; systemd and OpenClaw remain reported by their existing telemetry.
- Never invent progress or focus minutes; show indeterminate progress when totals are unknown.
- Close persisted `running` records as interrupted on startup and prevent a second active run for the same job.
- Expose only implemented controls; protect Telegram delivery with `require_privileged`.
- Do not add another scheduler, worker runtime, or permanent process.
- Preserve AOI theme tokens; honor keyboard, touch, reduced motion, and mobile timeline behavior.
- Keep API response history bounded and poll only while the panel is visible.

## Review Focus

- A run left active by a process restart → mark interrupted with its prior start time retained.
- Two concurrent run requests for the same job → one atomic claim wins.
- Unknown or stale work totals → indeterminate/stale UI with no synthetic percentage.
- Resource admission denied → worker shows deferred status and the real denial reason.
- City date boundaries → count records by Asia/Jakarta calendar date, including midnight UTC edges.

---

### Task 1: Durable execution lifecycle and worker snapshot

**Files:**
- Modify: `bridge/ops_engine.py`
- Modify: `bridge/intel_engine.py`, `bridge/api/context.py`
- Modify: `bridge/api/routes_ops.py`
- Modify: `bridge/api/routes_intel.py` only where an existing scheduled crawl is entered
- Test: `bridge/tests/test_worker_activity.py`

**Interfaces:**
- Produce `OpsEngine.start_automation_run(job_id: str, source: str) -> dict[str, Any] | None`, `finish_automation_run(run_id: int, status: str, summary: str) -> None`, and `get_worker_activity(intel_engine: Any, web_intel: Any | None = None) -> dict[str, Any]`.
- The snapshot includes bounded workers, recent run history, daily category counts, and `checked_at`; `progress` is `None` when totals are unknown.
- Manual Run Now and app-owned scheduled invocations share lifecycle methods. Existing Intel/research tables remain the source for those workers.

- [ ] **Step 1: Write failing tests** for start/finish, interruption recovery, unique active claims, Asia/Jakarta activity-day grouping, and unknown progress.
- [ ] **Step 2: Run** `bridge/.venv/bin/pytest bridge/tests/test_worker_activity.py -q`; confirm failures describe missing lifecycle behavior.
- [ ] **Step 3: Implement** atomic run claims, bounded retention, recovery, and a worker snapshot from current automation/Intel/research/resource telemetry.
- [ ] **Step 4: Write failing route tests** for authenticated `GET /api/ops/workers`, worker status composition, and operator-only morning-brief execution.
- [ ] **Step 5: Run** the focused route tests and confirm auth/denial cases fail as expected.
- [ ] **Step 6: Implement** the snapshot route and wire manual plus app-owned scheduled execution lifecycle without storing external systemd/OpenClaw runs twice.
- [ ] **Step 7: Run** `bridge/.venv/bin/pytest bridge/tests/test_worker_activity.py bridge/tests/test_api.py bridge/tests/test_auth_tiers.py -q`; confirm all pass.

### Task 2: Worker panel, workflows, and Activity City

**Files:**
- Create: `src/components/situation/WorkerActivityPanel.tsx`
- Create: `src/components/situation/WorkerWorkflowGraph.tsx`
- Create: `src/components/situation/ActivityCity.tsx`
- Modify: `src/components/situation/OpsStudioPanel.tsx`
- Modify: `src/lib/api.ts`, `src/types/nexus.ts`, `src/index.css`
- Modify: `package.json`, `package-lock.json`
- Test: `src/components/situation/__tests__/worker-activity.test.tsx`

**Interfaces:**
- Produce `nexusApi.fetchWorkerActivity()` and response types matching Task 1.
- Show workflow stages only where the backend reports a real stage; use a mobile timeline when the graph would be too small.
- Activity City visualizes daily execution counts by category in 4-week and 12-week views, with date inspection and isometric/heatmap modes. It never calls execution time human focus time.

- [ ] **Step 1: Write failing tests** for running/idle/deferred/stale states, unknown progress, workflow node inspection, 4/12-week city selection, empty data, keyboard access, and reduced-motion behavior.
- [ ] **Step 2: Run** `npx vitest run src/components/situation/__tests__/worker-activity.test.tsx`; confirm expected missing UI behavior.
- [ ] **Step 3: Read** `impeccable/reference/craft-floor.md` immediately before the first UI code edit.
- [ ] **Step 4: Add** `@xyflow/react`; implement the compact worker panel, hand-positioned read-only workflow graph, and responsive SVG city with existing tokens.
- [ ] **Step 5: Run** the focused test, `npx tsc --noEmit`, and `npm run build`; confirm the graph is lazy-loaded and keyboard/mobile states work.

### Task 3: Full worker feature verification

- [ ] **Step 1: Run** `bridge/.venv/bin/pytest bridge/tests/ -q`.
- [ ] **Step 2: Run** `npx tsc --noEmit`, `npx vitest run --maxWorkers=2 --reporter=dot`, and `npm run build`.
- [ ] **Step 3: Capture and inspect** desktop and mobile screenshots at 390px, 768px, and 1440px using the installed browser with its normal sandbox; save under `/tmp/aoi-worker-review/`.
- [ ] **Step 4: Fix** observed overflow, contrast, focus, and reduced-motion issues using TDD; rerun affected checks.
