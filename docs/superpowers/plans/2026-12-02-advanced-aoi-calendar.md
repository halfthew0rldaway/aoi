# Advanced AOI Calendar Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver one interactive calendar backed by AOI events, PocketDock tasks, campus classes, Friday schedule tools, and selected read-only Google calendars.

**Architecture:** Keep PocketDock authoritative for tasks, the existing SQLite event table authoritative for AOI events, Google authoritative for imported read-only events, and the current campus ICS file authoritative for classes. Reuse OAuth, the existing Personal OS reminder loop, and the same task repository from API and Friday.

**Tech Stack:** Python 3.11+, FastAPI, SQLite, React 19, TypeScript, FullCalendar Standard (MIT), existing Google OAuth/httpx, AOI tokens.

**Spec:** `docs/superpowers/specs/2026-12-02-living-worker-calendar-design.md` (Calendar/task authority, Google Calendar, Security, performance, accessibility sections)

## Global Constraints

- Keep mutable task/event authority in PocketDock or AOI’s existing event store; link time blocks by task ID.
- Use Asia/Jakarta for AOI event creation and preserve imported source time zones.
- Google stays read-only; obtain new scopes only with the existing OAuth consent flow.
- Daily, weekly, and monthly AOI recurrence supports whole-series edits and single-occurrence exceptions; future-only series edits are deferred.
- Private ICS exports AOI events, PocketDock tasks, campus events, and selected Google calendars; omit notes and use a revocable random token.
- Evaluate due reminders through the existing Personal OS delivery loop; add no timer or scheduler.
- Authenticate event/task mutations and Google sync; never relax auth; keep credentials server-side.
- Use FullCalendar Standard packages only; do not use paid resource timeline features.
- Preserve AOI styling, touch-sized controls, keyboard navigation, and mobile list behavior.

## Review Focus

- PocketDock unavailable during Friday or calendar task edits → both read/write the same local fallback and report its source.
- All-day or recurring event across a daylight/time-zone boundary → preserve source zone and stable occurrence identity.
- Revoked private feed token → no event data is returned.
- Google incremental sync returns a cancellation or HTTP 410 → preserve a tombstone or perform a clean full resync without duplicates.
- Google account disconnected or missing consent → native calendar remains usable and the layer reports disconnected/stale.

---

### Task 1: Shared PocketDock task repository and Friday schedule access

**Files:**
- Create: `bridge/task_repository.py`
- Modify: `bridge/api/context.py`, `bridge/api/routes_core.py`, `bridge/friday_tools.py`, `bridge/api/routes_chat.py`, `bridge/tools/schemas.py`
- Test: `bridge/tests/test_task_repository.py`, `bridge/tests/test_friday_schedule.py`

**Interfaces:**
- Produce `PocketDockTaskRepository.list_tasks()`, `upsert_tasks(tasks)`, and `update_task(task_id, changes)`; use configured PocketDock when reachable, else the existing OpsEngine fallback.
- Existing API endpoints and Friday task list/add/complete all call this repository; Friday also gains read-only bounded schedule retrieval.
- Friday event mutations are added in Task 2 and call the same AOI event repository as API writes.

- [ ] **Step 1: Write failing tests** proving Friday and API use the same remote/fallback authority and Friday sees event changes made from the calendar.
- [ ] **Step 2: Run** `bridge/.venv/bin/pytest bridge/tests/test_task_repository.py bridge/tests/test_friday_schedule.py -q`; confirm the current source mismatch fails.
- [ ] **Step 3: Implement** the repository and route/tool changes without changing PocketDock request/response shape.
- [ ] **Step 4: Run** focused tests and `bridge/.venv/bin/pytest bridge/tests/test_api.py -q`; confirm parity and fallback behavior pass.

### Task 2: Native events, recurrence, reminders, and private ICS

**Files:**
- Modify: `bridge/proactive_engine.py`, `bridge/personal_os.py`, `bridge/friday_api.py`
- Modify: `bridge/api/schemas.py`, `bridge/api/routes_ops.py`, `bridge/api/context.py`, `bridge/friday_tools.py`, `bridge/tools/schemas.py`
- Test: `bridge/tests/test_calendar.py`, `bridge/tests/test_auth_tiers.py`

**Interfaces:**
- Extend `custom_calendar_events` via idempotent migration with all-day/time-zone, linked task, RRULE, occurrence exceptions, reminder, revision, and update time.
- Produce authenticated AOI event list/create/update/delete methods and private token issue/revoke operations.
- AOI reminders are checked by the current Personal OS loop. Private ICS contains AOI events, linked PocketDock tasks, campus ICS, and selected synced Google events; it omits notes and emits reminder alarms.
- Friday can list, create, update, and delete AOI events through the same event repository. Task due reminders remain PocketDock tasks.

- [ ] **Step 1: Write failing tests** for event CRUD, auth, timezone/all-day fields, daily/weekly/monthly recurrence, occurrence exceptions, whole-series updates/deletion, and stable revisions after restart.
- [ ] **Step 2: Run** `bridge/.venv/bin/pytest bridge/tests/test_calendar.py -q`; confirm missing event behavior fails.
- [ ] **Step 3: Implement** the migration and bounded RRULE/event repository operations.
- [ ] **Step 4: Write failing tests** for due reminders via the existing Personal OS loop and Friday event mutations against the same store.
- [ ] **Step 5: Implement** reminder evaluation in the existing loop and Friday schedule mutation tools.
- [ ] **Step 6: Write failing feed security tests** for token issue/revoke, invalid token denial, no notes, alarms, tasks, campus events, and selected Google events.
- [ ] **Step 7: Implement** the private read-only ICS endpoint with constant-time token validation; protect the legacy feed route.
- [ ] **Step 8: Run** `bridge/.venv/bin/pytest bridge/tests/test_calendar.py bridge/tests/test_auth_tiers.py -q`; confirm all pass.

### Task 3: Selected Google Calendar read-only synchronization

**Files:**
- Modify: `bridge/google_workspace.py`, `bridge/api/routes_google.py`, `bridge/api/schemas.py`
- Test: `bridge/tests/test_google_calendar_sync.py`

**Interfaces:**
- Produce account-scoped calendar listing, selection, event sync, and read methods; store sync tokens, source identifiers, etags/revisions, recurring IDs, and deletion tombstones in the existing Google Workspace database.
- Full sync stores `nextSyncToken`; incremental sync handles pages, cancellations, recurrence identity, and 410 full-resync recovery.
- College Workspace reuses `calendar.readonly`; Personal Drive requests that read-only scope only through explicit existing OAuth consent. No event write scope or write method is added.

- [ ] **Step 1: Write failing tests** for calendar selection/ownership, pagination, incremental update, cancellation tombstones, recurring IDs, and 410 recovery.
- [ ] **Step 2: Run** `bridge/.venv/bin/pytest bridge/tests/test_google_calendar_sync.py -q`; confirm missing selection/sync behavior fails.
- [ ] **Step 3: Implement** list/select/full and incremental sync; clear selected events on account disconnect without touching other account namespaces.
- [ ] **Step 4: Add** authenticated routes and tests for missing consent, stale prior data, and account isolation.
- [ ] **Step 5: Run** `bridge/.venv/bin/pytest bridge/tests/test_google_calendar_sync.py bridge/tests/test_api.py -q`; confirm all pass.

### Task 4: Full interactive calendar interface

**Files:**
- Create: `src/components/situation/AoiCalendarView.tsx`
- Modify: `src/components/situation/ProactiveHubTab.tsx`, `src/components/situation/OpsStudioPanel.tsx`
- Modify: `src/lib/api.ts`, `src/types/nexus.ts`, `src/index.css`
- Modify: `package.json`, `package-lock.json`
- Test: `src/components/situation/__tests__/calendar-view.test.tsx`

**Interfaces:**
- Produce a lazy calendar with month/week/day/agenda, search and source filters, AOI event CRUD, drag/resize, linked-task due dates/time blocks, recurrence/occurrence controls, Google calendar selection/sync state, and source labels.
- Use FullCalendar Standard day-grid, time-grid, list, interaction, React, and RRule packages. Mobile defaults to an agenda/list view.

- [ ] **Step 1: Write failing component tests** for view navigation, event/task distinction, search/layers, task scheduling/completion, event drag/resize, recurrence actions, Google layer selection, and mobile list fallback.
- [ ] **Step 2: Run** `npx vitest run src/components/situation/__tests__/calendar-view.test.tsx`; confirm expected UI behavior is absent.
- [ ] **Step 3: Read** `impeccable/reference/craft-floor.md` immediately before the first calendar UI edit.
- [ ] **Step 4: Add** FullCalendar Standard packages and implement the lazy calendar using AOI tokens and responsive event editors.
- [ ] **Step 5: Run** the focused test, `npx tsc --noEmit`, and `npm run build`; confirm calendar code is lazy-loaded.

### Task 5: Full calendar verification and visual inspection

- [ ] **Step 1: Run** `bridge/.venv/bin/pytest bridge/tests/ -q`.
- [ ] **Step 2: Run** `npx tsc --noEmit`, `npx vitest run --maxWorkers=2 --reporter=dot`, and `npm run build`.
- [ ] **Step 3: Capture and inspect** desktop/mobile screenshots at 390px, 768px, and 1440px using the installed browser with its normal sandbox; save under `/tmp/aoi-calendar-review/`.
- [ ] **Step 4: Fix** observed overflow, focus, reduced-motion, and contrast issues using TDD; rerun affected checks.
