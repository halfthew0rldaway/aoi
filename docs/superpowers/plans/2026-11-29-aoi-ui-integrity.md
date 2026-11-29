# AOI UI Integrity and Performance Plan

> **For agentic workers:** Execute inline in the current checkout. Keep the work incremental and verify each behavior before moving on.

**Goal:** Refine the current AOI application around Friday while fixing verified loading, accessibility, and initial-load performance issues.

**Architecture:** Keep the existing React/Vite shell, APIs, and backend behavior. Defer secondary surfaces until selected, remove the manual vendor grouping that caused them to preload at startup, give the Proactive Hub an honest recoverable partial-load state, and preserve the existing chat-first experience.

**Tech Stack:** React 19, TypeScript, Vite 8, Tailwind CSS 4, Vitest, FastAPI bridge.

**Spec:** User-provided AOI / FRIDAY comprehensive UI/UX audit brief (attached to this task).

## Global Constraints

- Preserve existing backend routes, authorization, user data, and operational behavior.
- Add no dependencies and do not publish or deploy.
- Do not touch pre-existing untracked `.vitest/` data.
- Report browser, deployed-app, and real-backend checks only when directly verified.

## Review Focus

- Partial Proactive Hub reads must not look like valid empty data; users need a safe retry.
- Slow secondary bundles must not block Friday Chat or leave users without loading feedback.
- Mobile Proactive controls must remain labeled, readable, and operable at narrow widths.
- Existing chat, navigation, authentication, and backend operations must remain intact.

---

### Task 1: Defer secondary surfaces

**Files:** `src/App.tsx`, `src/__tests__/App.surface-loading.test.tsx`

- [x] Add a test that simulates a secondary surface suspending and expects a readable loading status while the primary chat remains available.
- [x] Run the focused test and confirm it fails because the shell has no suspension fallback.
- [x] Lazy-load Situation, Intel, Neural Graph, and Council behind a labeled `Suspense` fallback.
- [x] Run the focused test, existing navigation coverage, typecheck, and production build; confirm Three.js is deferred from the startup module preload.

### Task 2: Make Proactive Hub failures recoverable

**Files:** `src/components/situation/ProactiveHubTab.tsx`, `src/components/situation/__tests__/proactive-hub.test.tsx`

- [x] Add a test for partial initial API failure and successful retry.
- [x] Run it and confirm it fails because initial errors are swallowed.
- [x] Show a non-sensitive degraded-state message with a retry control; label fields and make compact controls usable on mobile.
- [x] Verify the focused test and full frontend suite.

### Task 3: Record audit evidence

**Files:** `docs/ui-audit-2026-11-29.md`

- [x] Record the inspected surfaces, verified findings, checks, and explicit gaps for rendered-browser, deployment, and live backend verification in `docs/ui-audit-2026-11-29.md`.
- [x] Run typecheck, frontend tests, build, and isolated backend checks. The full bridge suite remains blocked by sandbox socket restrictions; see the audit report.
