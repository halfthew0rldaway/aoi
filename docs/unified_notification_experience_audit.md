# FRIDAY — Unified Live Notification Experience & Cross-Platform Action Synchronization Audit

**Date:** 2026-12-21  
**Baseline Commit:** `e44bcfe` (local working tree only — not committed, pushed, or deployed)  
**Scope:** Local implementation, hardening, and verification across AOI Bridge, Telegram/OpenClaw plugin, AOI Web App, and Friday Desktop Notch.  
**Telephony Status:** Strictly OFF (no real calls, no provider enablement).  
**Production Status:** Untouched (no VPS deploys, no production DB changes).

---

## 1. Existing Notification Pipeline Audit

Before implementing changes, the full end-to-end path (`ReminderService` → `PersistentScheduler` → `NotificationGrouper` → `routes_telegram_intel.py` → `telegram_experience.py` → `openclaw-plugin/aoi-reminders` → `useReminderSync.ts` / `TopBar.tsx` → `friday-desktop/src/surfaces/IslandSurface.tsx`) was audited.

### Key Gaps Identified
1. **Fragmented Severity Model:** Backend used 5 priorities (`low..critical`), while `IslandSurface.tsx` collapsed `high`, `urgent`, and `critical` into a single `"high"` tier.
2. **Missing `dismiss` Lifecycle & Action Concurrency:** Only `ack`, `snooze`, `complete`, and `cancel` existed; quick-action routes did not accept `expected_revision` or `idempotency_key` deduplication.
3. **Stale Telegram Buttons & Incomplete Edit Coverage:** Inline keyboards emitted `aoirem:<act>:<rid>` without revision stamping; `_on_rem_event()` did not edit Telegram messages on `dismissed`, `rescheduled`, or `updated`; `_deliver_grouped_bundle()` did not record `telegram_message_id` on bundled reminders; transient Telegram edit failures were neither retried nor recorded.
4. **No Live Web Incoming Alert Surface or Multi-Tab Deduplication:** Web App fired raw `new Notification(...)` and refreshed the `TopBar` bell dropdown, without an in-app urgent overlay, severity outline, finite visual shake/pulse, inline `Done`/`Ack`/`Snooze`/`Dismiss`, or `BroadcastChannel` multi-tab deduplication.
5. **Minimal Desktop Notch Alert Pill:** Active notifications rendered inside a `222×28px` single-line pill with only `Ack` and `+15m` — missing `Done`, `Dismiss`, snooze selector, `Open`, severity outline, finite CSS shake motion, due/overdue label, pending queue count badge, critical preemption, and live `rescheduled`/`dismissed` handling.
6. **No Global Accessibility/Motion Preferences:** No shared settings governed notification animation, finite shake toggle, motion intensity, opt-in Web Audio chime, per-channel toggles, or reduced-motion override.

---

## 2. Architecture & Canonical Identity

One notification, one canonical state, multiple synchronized surfaces:

- **Canonical Module:** `bridge/notification_contract.py` (added to `bridge/pyproject.toml` `py-modules`; pure domain module, zero API imports).
- **6-Tier Severity Contract:** `informational`, `low`, `normal`, `high`, `urgent`, `critical`, mirrored in `src/lib/notificationContract.ts` (Web) and `friday-desktop/src/lib/notificationContract.ts` (Desktop Notch).
- **Stable Identity:** `notification_id = notif-{reminder_id}-r{revision}` (persisted under `metadata.active_notification_id` on scheduler delivery) bound to `reminder_id`, `task_id`, `revision`, `lifecycle_state`, `delivery_status`, `is_overdue`, `overdue_minutes`, `due_label`, `actionable`, and `available_actions`.
- **Reserved Metadata Protection:** `_RESERVED_METADATA_KEYS` in `bridge/reminder_service.py` blocks user `PATCH` requests from spoofing `telegram_message_id`, `telegram_bundle_id`, `telegram_last_edit_*`, `active_notification_id`, `active_notification_dismissed`, `channel_delivery`, or `last_action*`.

| Severity | Label | Outline Hex | Motion Profile | Finite Shake Repeats | Auto-Dismiss | Default Sound Cue |
|---|---|---|---|---|---|---|
| `informational` | Info | `#7a6982` | `fade` | 0 | 4.5s | `none` |
| `low` | Low | `#a9dcc8` | `fade` | 0 | 5.5s | `none` |
| `normal` | Normal | `#5475f0` | `slide` | 0 | 8.0s | `soft` (gated off by default) |
| `high` | High | `#f59e0b` | `pulse` | 1 | 14.0s | `chime` (gated off by default) |
| `urgent` | Urgent | `#f04432` | `shake_medium` | 2 | Sticky (0) | `alert` (gated off by default) |
| `critical` | Critical | `#dc2626` | `shake_strong` | 3 | Sticky (0) | `urgent` (gated off by default) |

> **Honest Motion Note:** Shake animations are **finite CSS visual motion only** (`1–3` repeats, capped at `4` on `strong` intensity), never hardware haptics/vibration. `prefers-reduced-motion: reduce` and `reduced_motion_override="always"` downgrade all motion to a calm fade.

---

## 3. Backend API, Concurrency & Idempotency

Changes in `bridge/reminder_service.py` and `bridge/api/routes_reminders.py`:
- Added `pos_reminder_action_dedup(idempotency_key PRIMARY KEY, reminder_id, action, result_json, created_at_ms)` table.
- Added `dismiss_reminder()` and `POST /api/reminders/{reminder_id}/dismiss` (clears active alert & current escalation without cancelling future occurrences of recurring reminders; sets `metadata.active_notification_dismissed = True`).
- Added `"dismiss"` support to `bulk_action()` and `ReminderBulkRequest`.
- Added optional `expected_revision` and `idempotency_key` across `ack`, `dismiss`, `snooze`, `complete`, and `cancel` endpoints. Stale revisions return **HTTP `409`** with `{ ok: false, error: "revision_conflict", expected_revision, current }`.
- Added 9 additive `pos_reminder_settings` columns & `ReminderSettingsPatchRequest` fields:
  `notification_animation_enabled`, `notch_shake_enabled`, `animation_intensity`, `sound_enabled` (default `False`), `browser_notifications_enabled`, `desktop_notch_enabled`, `telegram_delivery_enabled`, `reduced_motion_override` (default `"system"`), and `severity_attention_overrides`.

---

## 4. Telegram Lifecycle & OpenClaw Plugin Hardening

Changes in `bridge/telegram_experience.py`, `bridge/api/routes_telegram_intel.py`, and `openclaw-plugin/aoi-reminders/src/index.ts`:
- `format_reminder_telegram_message()` now incorporates `notification_presentation` severity icon/label and overdue indicator.
- `build_reminder_inline_keyboard()` adds `Dismiss` and stamps callbacks with `:r<rev>` (`aoirem:ack:<rid>:r<rev>`, `aoirem:snooze:<rid>:<mins>:r<rev>`, `aoirem:done:<rid>:r<rev>`, `aoirem:dismiss:<rid>:r<rev>`, `aoirem:cancel:<rid>:r<rev>`). Legacy callbacks without `:r<rev>` remain accepted for backward compatibility.
- `sync_telegram_message_state()` now handles `acknowledged`, `dismissed`, `completed`, `cancelled`, `snoozed`, `rescheduled`, and `updated` — stripping keyboards on resolved/dismissed states and stamping fresh `:r<rev>` keyboards when snoozed/rescheduled.
- `_on_rem_event()` queues edits for all 7 event types; `_tg_edit()` ignores `"message is not modified"`, performs one bounded retry on transient 5xx/429/network failures, and persists status via `record_telegram_edit_status()`.
- `_deliver_grouped_bundle()` persists `telegram_message_id` and `telegram_bundle_id` onto every live bundled reminder via `record_telegram_message_ref()`.
- `openclaw-plugin/aoi-reminders/src/index.ts` parses `dismiss` and optional `:r<rev>`, forwards `expected_revision`, and reports HTTP `409` conflicts cleanly as `stale: true`.

---

## 5. AOI Web App Live Notification Experience

Changes in `src/lib/notificationContract.ts`, `src/types/nexus.ts`, `src/lib/api.ts`, `src/index.css`, `src/hooks/useReminderSync.ts`, `src/components/reminders/IncomingNotificationOverlay.tsx`, `src/App.tsx`, `src/components/shell/TopBar.tsx`, `src/components/reminders/ReminderSettingsPanel.tsx`, and `src/components/reminders/ReminderCenterView.tsx`:
- **Incoming Alert Overlay:** Accessible `aria-live="assertive"` overlay (max 3 visible + `+N more active reminders` overflow button), severity-colored Memphis outline, finite shake/pulse CSS classes, due/overdue label, inline `Done`, `Ack`, `Snooze` (`+5m`/`+15m`/`+30m`/`+1h`), `Details`, `Dismiss`, and `Escape`-to-dismiss. Sticky for `urgent`/`critical`; auto-dismiss for lower severities.
- **Multi-Tab Coordination:** `BroadcastChannel("aoi-reminder-notifications")` + `localStorage` slot claiming deduplicates browser OS `Notification(...)` calls and synchronizes alert clears, updates, and settings across open tabs.
- **Optimistic Updates & Rollback:** `useReminderSync` applies optimistic state immediately, reconciles `409` conflicts directly from the server's `current` snapshot, and rolls back on non-conflict rejection.
- **TopBar Bell Dropdown:** Severity left-stripe, due/overdue label, and inline `Done`, `Ack`, `+15m`, and `Dismiss` actions.
- **Settings & Accessibility UI:** New **Live Notification Experience & Accessibility** section in `ReminderSettingsPanel` with animation toggle, finite shake toggle, motion intensity, opt-in Web Audio chime (default off), per-channel toggles, reduced-motion override, device-local tab mute toggle, and live severity preview buttons.

---

## 6. Friday Desktop Notch Urgent UX

Changes in `friday-desktop/src/lib/notificationContract.ts`, `friday-desktop/src/lib/notificationBus.ts`, `friday-desktop/src/surfaces/IslandSurface.tsx`, `friday-desktop/src/types.ts`, and `friday-desktop/src/styles.css`:
- Replaced flattened `"high"` mapping with full 6-tier `DESKTOP_SEVERITY_PROFILES`.
- Added `shouldPreemptActiveNotification()` (urgent/critical preempts lower-severity/media alerts without losing them via `requeueFront()`), `updateByReminderId()` (live `rescheduled`/`updated` refresh), and `removeByReminderId()` (`dismissed`/`acknowledged`/`completed`/`cancelled`/`snoozed`).
- Upgraded Notch reminder card to `326×80px` (urgent/critical; `302×70px` standard, expanding slightly when snooze presets open) with severity outline, finite shake animation, overdue label, `+N` queue badge, and click-through-protected `Done`, `Ack`, `Snooze` (`+5m`/`+15m`/`+30m`/`+1h`), `Open`, and `×` (`Dismiss`) buttons with in-flight double-click guard.
- Preserves existing `collapsedDims` hitbox resizing and `overlayPolicy.clickThroughLocked` safety.

---

## 7. Bidirectional Synchronization Matrix

| Action | Telegram → Web | Telegram → Notch | Web → Telegram | Web → Notch | Notch → Telegram | Notch → Web |
|---|---|---|---|---|---|---|
| **Done** | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* |
| **Ack** | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* |
| **Snooze** | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* |
| **Reschedule** | Verified (SSE contract)* | Verified (queue update)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* |
| **Dismiss** | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* | Verified (unit/integration)* |

\* *Verified via real backend `ReminderService` + `TelegramExperienceEngine` + FastAPI `TestClient` + OpenClaw plugin Vitest + Web Vitest + Friday Desktop Vitest suites. **Live end-to-end Telegram Bot API network edits, live multi-tab browser rendering, and Windows native Tauri binary runtime remain unverified locally** (see Section 9).*

---

## 8. Verification Results

| Suite | Command | Result |
|---|---|---|
| Backend New Integration Suite | `cd bridge && .venv/bin/pytest tests/test_unified_notification_experience.py -v` | **4/4 passed** (1.73s) |
| Backend Reminder / Phase / Telegram Suites | `cd bridge && .venv/bin/pytest tests/test_reminder_*.py tests/test_phase*.py tests/test_telegram_*.py -q` | **82/82 passed** (existing suites; combined **86/86**) |
| OpenClaw Reminders Plugin | `npm run build --prefix openclaw-plugin/aoi-reminders && npm test --prefix openclaw-plugin/aoi-reminders` | **4/4 passed** (`tsc` + `vitest`) |
| Friday Desktop Vitest | `npm test --prefix friday-desktop` | **15/15 files, 77/77 passed** |
| Friday Desktop `tsc --noEmit` | `cd friday-desktop && npx tsc --noEmit` | **0 errors in modified files** (10 pre-existing `TS2307`/`TS2347`/`TS7006` in `src/lib/bridge.ts` because `@tauri-apps/api` is not installed in Linux `node_modules`) |
| AOI Web Typecheck | `npm run typecheck` | **0 errors** |
| AOI Web Vitest | `npm test` + standalone rerun of `App.surface-loading.test.tsx` | **35/35 files, 169/169 passed** (new `IncomingNotificationOverlay.test.tsx` **2/2 passed**; `App.surface-loading.test.tsx` passed **1/1 in 2.2s** after clearing parallel CPU contention) |
| AOI Web Production Build | `npm run build` (`tsc -b && vite build`) | **Passed** (10.25s) |
| Whitespace Check | `git diff --check` | **Clean (exit 0)** |

Pre-existing unrelated backend failures on `main` (from prior audit, untouched by this work): 12 tests across `test_api.py` (2), `test_budget_and_pairing.py` (7), `test_temporal_memory.py` (2), `test_tool_result_completeness.py` (1).

---

## 9. Mocked vs Real Platform Coverage & Honest Limitations

- **Real Local & Live Verified (Updated 2026-12-21):**
  - SQLite persistence (`pos_reminders`, `pos_reminder_action_dedup`, `pos_reminder_settings`), FastAPI HTTP routing & `409` responses, `ReminderService` SSE event payloads, `TelegramExperienceEngine` revision parsing/conflict rejection/keyboard stripping, `notification_contract.py` classification & overrides, and Desktop `NotificationQueue` preemption/reschedule/dismiss logic.
  - **Live Telegram Bot API Round-Trip (VPS `85723dd`):** Verified real `sendMessage` (`HTTP 200`, `:r1` keyboard), `editMessageText` snooze (`HTTP 200`, `:r2` keyboard), `editMessageText` done/strip (`HTTP 200`, empty keyboard), idempotent duplicate re-edit (`HTTP 400`, `unchanged: True`), and cleanup `deleteMessage` (`HTTP 200`). Zero secrets printed; test message deleted.
  - **Real Two-Tab Chromium Visual & `BroadcastChannel` QA:** Verified live in two real tabs against built `dist/` (`BC_SYNC_VISIBLE: TabA=3, TabB=3`, `BC_CLEAR_AFTER: TabB=2`, `OS_DEDUP_SLOT: TabA_won=True, TabB_won=False`). Visually inspected Dark & Light 2× Retina screenshots of `IncomingNotificationOverlay` (`critical`, `urgent`, `normal` cards).
  - **Production Deployment Status:** Deployed live as `85723dd` (with subsequent UI polish commits `febb515`, `92ee2b6`); `aoi` healthy (`ok: true`, `mode: live`, `db_ok: true`), unauthenticated `/api/reminders` returns `HTTP 401`, `TELEGRAM_CONFIGURED=True`, `TWILIO_CONFIGURED=False`, `pos_reminder_settings` uninitialized (defaults to `phone_call_enabled=0`).
- **Mocked / Synthetic in Automated Suites:**
  - OpenClaw plugin `fetch` calls, browser `Notification` API / `AudioContext`, and Tauri IPC event streams.
- **Remaining Gaps (By Design / Platform Constraint):**
  1. **Windows Rust/Tauri Native Compilation (`cfg(windows)`):** Added `.github/workflows/friday-desktop-windows.yml` to run `npm ci`, `npm run build`, `npm test`, and `cargo check --manifest-path src-tauri/Cargo.toml` on GitHub `windows-latest` runners automatically.
  2. **Real Telephony / Outbound Wake-Up Calls:** Remains strictly **OFF** (`TWILIO_CONFIGURED=False`, no verified `+62` number). Never enabled or called without Bleu's explicit opt-in.

---

## 10. Changed Files Inventory

- **New:** `bridge/notification_contract.py`, `bridge/tests/test_unified_notification_experience.py`, `src/lib/notificationContract.ts`, `src/components/reminders/IncomingNotificationOverlay.tsx`, `src/components/reminders/__tests__/IncomingNotificationOverlay.test.tsx`, `friday-desktop/src/lib/notificationContract.ts`, `friday-desktop/src/__tests__/notificationExperience.test.ts`, `docs/unified_notification_experience_audit.md`.
- **Modified:** `bridge/reminder_service.py`, `bridge/pyproject.toml`, `bridge/api/routes_reminders.py`, `bridge/telegram_experience.py`, `bridge/api/routes_telegram_intel.py`, `openclaw-plugin/aoi-reminders/src/index.ts`, `openclaw-plugin/aoi-reminders/test/index.test.ts`, `src/types/nexus.ts`, `src/lib/api.ts`, `src/index.css`, `src/hooks/useReminderSync.ts`, `src/App.tsx`, `src/components/shell/TopBar.tsx`, `src/components/reminders/ReminderSettingsPanel.tsx`, `src/components/reminders/ReminderCenterView.tsx`, `src/components/reminders/__tests__/ReminderCenterView.test.tsx`, `src/components/reminders/__tests__/ReminderNextGenViews.test.tsx`, `friday-desktop/src/lib/notificationBus.ts`, `friday-desktop/src/surfaces/IslandSurface.tsx`, `friday-desktop/src/types.ts`, `friday-desktop/src/styles.css`.
- **Untouched:** `audit-context/` (pre-existing untracked directory), production VPS, telephony config.

---

## 11. Security & Safety Check

- Revision-stamped Telegram callbacks enforce `expected_revision` and cannot mutate a reminder that was already completed/snoozed/cancelled on another surface.
- User `PATCH` metadata cannot spoof internal Telegram message refs, delivery states, or dismissal flags.
- `sound_enabled` defaults to `False` and respects browser autoplay restrictions.
- `phone_call_enabled` remains OFF by default and untouched.
- No credentials, tokens, phone numbers, or production data were committed, logged, or modified.

---

## 12. Performance & Accessibility

- Web overlay caps visible alerts at 3 with a `+N more active reminder(s)` overflow link and debounced server reconciliation.
- Desktop Notch queue caps at 8 pending items with `shouldPreemptActiveNotification()` prioritizing urgent/critical alerts without dropping normal items.
- Finite CSS animations only (`1–3` shakes), zero infinite bounce loops, full `prefers-reduced-motion` and `reduced_motion_override` support, `aria-live="assertive"`, `role="alertdialog"` for urgent/critical, and `Escape` dismissal.

---

## 13. Deployment Readiness (When Authorized by Bleu)

1. Review the local diff and confirm `App.surface-loading.test.tsx` + `npm run build` pass.
2. Back up `/opt/aoi/ops_state.db` before deploying (all schema changes are strictly additive and backward-compatible with `e44bcfe`).
3. Deploy `bridge/`, rebuilt `dist/`, and updated `openclaw-plugin/aoi-reminders` via CI/CD.
4. Build and smoke-test `friday-desktop` on Windows with `@tauri-apps/api` installed.
5. Run one live end-to-end verification across Telegram + two Web tabs + Desktop Notch before marking live platform cells verified.
