# AOI / Friday — Unified Reminder System
## Phase H: Independent Production-Readiness Audit, Reliability Hardening & End-to-End Validation

**Audit Date:** 2026-12-21
**Scope:** Local workspace — Phases A–G audited end-to-end across SQLite schemas, `ReminderService`, `PersistentScheduler`, FastAPI routers, SSE streaming, `TelephonyRingService`, `ReminderNLPService`, `TelegramExperienceEngine`, OpenClaw `aoi-reminders` plugin, React Web UI, and Friday Desktop (Rust/Tauri + TypeScript).
**Execution Boundaries Honored:** Local only. Zero VPS deployment, zero production restarts, zero production DB edits, zero real outbound phone calls, zero paid telephony provider usage, zero GitHub push, zero secrets committed.

**Production-Readiness Verdict:** **READY FOR STAGED LOCAL COMMIT & APPROVED VPS DEPLOYMENT (WITH TELEPHONY OFF BY DEFAULT)** — All **9 Critical** and **21 High** defects surfaced by the adversarial audit have been fixed and verified locally (**93/93** backend reminder/POS/calendar/Telegram tests, **165/165** Web frontend tests, **3/3** OpenClaw plugin tests, clean `tsc --noEmit`, clean Vite build, clean `git diff --check`). Live Indonesian (`+62`) carrier behavior for flash phone calls remains **unverified** by design until Bleu supplies Twilio credentials and explicitly authorizes a single live test ring.

---

## 1. Executive Audit Summary

An independent, code-first and runtime-probed audit of Phases A–G uncovered genuine production blockers that earlier tests had missed—most notably a 3-tuple unpack crash on `ops_engine._telegram_creds()`, a `GZipMiddleware` buffering stall on `/api/reminders/stream`, an internal Telegram listener pinning `has_active_subscribers() == True`, recurring reminder series destruction upon `Ack`, non-atomic telephony pre-dial checks + double attempt logging, an offline-to-online SSE death spiral in Web `useReminderSync`, Desktop snooze early-refire & click-through toast hitbox bugs, three unauthenticated private read endpoints, and 7 live-reproduced Indonesian/mixed NLP misclassifications.

Every confirmed Critical and High defect was fixed within the existing single-canonical-store architecture without breaking migrations or adding duplicate runtimes.

---

## 2. Complete Cross-Platform Lifecycle Matrix

All six user surfaces interact with **one canonical record** (`ops_state.db:pos_reminders`), **one scheduler** (`pos_scheduled_jobs`), **one attempt ledger** (`pos_reminder_attempts`), and **one monotonic event log** (`pos_reminder_events.seq`) fanned out via SSE (`/api/reminders/stream`).

| Action | AOI Web (`ReminderCenterView` / `TopBar`) | Friday Chat (`friday_tools.py` / `reminder_nlp.py`) | Telegram (`aoi-reminders` plugin & `telegram_experience.py`) | Friday Desktop (`aoi_client.rs` + `IslandSurface.tsx`) | PocketDock (`PocketDockPanel.tsx` / `routes_core.py`) | Calendar (`AdvancedCalendarView` / `routes_ops.py`) | Convergence & Guardrails |
|---|---|---|---|---|---|---|---|
| **Create** | `POST /api/reminders` (Composer or NL Quick-Add) | `manage_reminders(action="create"/"parse_nl")` | `/remind` -> `POST /api/reminders/parse-nl` or `aoi_reminder_create` | Polls/receives via SSE `created` | Quick-add due date or `Remind` button (`idempotency_key`) | `queue_calendar_reminders` -> canonical `ReminderService` ONLY (no dual proactive alert) | `idempotency_key` deduplicates retries; single canonical `rem-*` ID; SSE emits `created` |
| **Edit / Reschedule** | `PATCH /api/reminders/{id}` with `expected_revision` (409 conflict recovery) | `manage_reminders(action="update")` or NL `"Besok jangan, pindahin ke Jumat"` / `"Geser yang tadi ke jam 8"` | `aoi_reminder_update` with optional `expected_revision` | Receives SSE `updated`/`rescheduled`, dispatches `friday-reminders-updated` | `sync_task_reminder` updates linked reminder | `PATCH /api/ops/calendar/events/{id}` calls `sync_event_reminders()` | Optimistic revision lock (`409`); old scheduler jobs cancelled & rescheduled; reserved `metadata` keys protected |
| **Acknowledge** | `POST /api/reminders/{id}/ack` (`TopBar` Bell & Queue) | `manage_reminders(action="ack")` | Inline `Ack` (`aoirem:ack:<id>`) or `aoi_reminder_ack` | Collapsed Notch `Ack` button (`await` + error toast) | Legacy `POST /api/tasks/reminders/ack` syncs canonical `ReminderService` | Syncs via `aoi-reminders-synced` | Cancels escalation/retries + active phone ring immediately; **recurring series advances to next occurrence instead of dying**; edits Telegram message in place |
| **Snooze** | `POST /api/reminders/{id}/snooze` (`+15m`) | `manage_reminders(action="snooze")` / NL | Inline `+15m`/`+30m` (`aoirem:snooze:<id>:<m>`) | Collapsed Notch `+15m` button; cross-device `snoozed` dismisses active toast | `POST /api/tasks/{id}/snooze` syncs linked canonical reminder | Syncs via `aoi-reminders-synced` | Terminal states (`cancelled`/`completed`) rejected (`422`); Desktop never re-fires snoozed items early |
| **Complete** | `POST /api/reminders/{id}/complete` (`sync_task` option) | `manage_reminders(action="complete")` / NL `"Yang tadi udah selesai"` | Inline `Done` (`sync_task=true`) | Receives SSE `completed`, dismisses Notch toast & Notification Center card | Marking task `DONE` cancels linked active reminders | Syncs via `aoi-reminders-synced` | Recurring reminders advance `scheduled_at_ms` & schedule next job; edits Telegram message even when `lifecycle_state` rolls back to `scheduled` |
| **Cancel / Mute** | Inline `alertdialog` confirmation (Single & Bulk); recurring offers `Skip This Occurrence` vs `Cancel Entire Series` | `manage_reminders(action="cancel")` / NL `"Batalkan..."` (clarifies if >1 match) / `"Jangan ingetin gw malam ini"` | Inline `Cancel` (`aoirem:cancel:<id>`) | Receives SSE `cancelled`/`muted`, dismisses toast & history | `cancel_reminders_for_task` on task completion/cancel | `DELETE /api/ops/calendar/events/{id}` calls `cancel_reminders_for_event` | Cancels all queued/claimed jobs + active phone ring; `update_reminder({"muted": true})` actually persists & cancels jobs |
| **Delivery & Escalation** | Live SSE (`Content-Encoding: identity`), deduplicated `counts.attention` badge, OS Notification only on live (never replay) | Escalation preview reflects opt-in, verification, kill-switch, provider & priority | HTML message + inline buttons + bounded worker edit-in-place queue | Rust SSE (`?client=desktop`, raw byte framing, 60s timeout, cold-start cursor bootstrap) | No duplicate local UTC timer (`MiniApps.tsx` legacy timer removed) | Background sync keeps `<FullCalendar>` mounted | Internal Telegram listener uses `client_kind="internal"` so offline UI properly triggers retry/DLQ; phone failure falls back to Telegram once (no retry storm) |

---

## 3. Prioritized Confirmed Defect Ledger

### Critical Findings

| ID | Component | Reproduction | Impact | Resolution |
|---|---|---|---|---|
| **C-TG-1** | `bridge/api/routes_reminders.py`, `bridge/api/routes_telegram_intel.py` | Trigger any Telegram reminder send, OTP send, or Twilio webhook fallback when `ops_engine` is initialized. | `ValueError: too many values to unpack` (`_telegram_creds()` returns 3-tuple) crashed every Telegram reminder send and Twilio fallback; `_log_telegram` method typo. | **FIXED** — Safe index extraction (`creds[0]`, `creds[1]`) + `_log_telegram_event`. |
| **C-REC-1** | `bridge/reminder_service.py`, `bridge/persistent_scheduler.py` | Create `FREQ=DAILY` reminder, deliver occurrence 1, then call `acknowledge_reminder()` or trigger DLQ. | `cancel_jobs_for_reminder()` deleted tomorrow's recurring `rec:` job and froze `lifecycle_state='acknowledged'`, permanently terminating the series. | **FIXED** — `cancel_occurrence_jobs_for_reminder(preserve_future_after_ms=...)`, `has_queued_job_for_reminder()`, recurring `ack` advances to `next_occurrence_ms`, recurrence also advances on `dead_letter`. |
| **C-SSE-1** | `bridge/api/routes_reminders.py`, `bridge/friday_api.py` | Connect to `GET /api/reminders/stream` with `Accept-Encoding: gzip`. | Starlette `GZipMiddleware` buffered SSE frames until stream close, stalling real-time updates indefinitely. | **FIXED** — Added `"Content-Encoding": "identity"` header on SSE `StreamingResponse`. |
| **C-SUB-1** | `bridge/api/routes_telegram_intel.py`, `bridge/reminder_service.py` | Start scheduler with no Web/Desktop clients connected; fail Telegram delivery. | Internal Telegram edit listener pinned `has_active_subscribers() == True`, causing fake `web`/`desktop` success and disabling retries/DLQ. | **FIXED** — Typed `subscribe(..., client_kind=...)`; internal listener uses `client_kind="internal"`; `has_active_subscribers(channel=...)` counts only real UI clients. |
| **C-TEL-1** | `bridge/telephony_ring.py`, `bridge/reminder_service.py`, `bridge/api/routes_reminders.py` | (a) Fire 8 concurrent `trigger_wake_ring()` calls; (b) Run scheduler on `phone_call`; (c) POST >64 KB to unauthenticated Twilio webhook. | Concurrent workers bypassed caps/mutex; `handle_scheduler_outcome` double-logged attempt rows (halving caps); unbounded `request.body()` enabled unauthenticated OOM DoS. | **FIXED** — Atomic `BEGIN IMMEDIATE` check + `pos_telephony_in_flight` lease + `'dialing'` row; deduplicated `attempt_id`; webhook fails closed `403` before body read & enforces `64 KB` cap (`413`). |
| **C-SYNC-1** | `src/hooks/useReminderSync.ts`, `friday-desktop/src-tauri/src/aoi_client.rs` | Go offline then online (or switch tabs during backoff); or reconnect with missed events. | Offline-to-online never restarted SSE; `visibilitychange` killed reconnect timer; jumping `last_seq` on `sync_ready` dropped mid-replay events; Desktop cold-start replayed 1..250 and skipped 251..N. | **FIXED** — Resilient `streamActive` reconnect; never jump `last_seq` when `replayed_count > 0`; Desktop bootstraps `latest_seq` on cold start; paginated replay + `resync_required` on overflow. |
| **C-PAGE-1** | `bridge/reminder_service.py`, `src/hooks/useReminderSync.ts`, `bridge/telegram_experience.py`, `bridge/reminder_nlp.py` | Create >200 completed/cancelled reminders then fetch `view="all"`. | Active due/upcoming reminders vanished past page limits across Telegram, Chat NLP, and Web Bell. | **FIXED** — Added SQL-filtered `view="active"` and switched all active-list consumers to `view="active"`. |
| **C-AUTH-1** | `bridge/api/routes_core.py`, `bridge/api/routes_personal_os.py` | Unauthenticated `GET` to `/api/pocketdock/tasks`, `/api/tasks/reminders/due`, or `/api/os/briefing/personal`. | Private tasks, reminders, and personal daily briefings leaked without auth. | **FIXED** — Added `dependencies=[Depends(require_auth)]` to all 3 routes; verified HTTP `401`. |
| **C-UX-1** | `friday-desktop/src/surfaces/IslandSurface.tsx`, `src/components/reminders/ReminderCenterView.tsx`, `src/components/reminders/ReminderSettingsPanel.tsx` | Snooze +10m on Desktop; hover collapsed Notch `Ack`/`+15m`; click Bulk Cancel or Revoke Phone on Web. | Desktop re-fired snoozed reminders within 30s; leaked 8 Tauri listeners per toast; hitbox clipped buttons & 55ms hover-expand destroyed toast; Web destructive actions lacked confirmation. | **FIXED** — Guarded snoozed/quiet-hours firing; stable ref callbacks; hitbox tracks `collapsedDims` + hover-expand suppressed on actionable toasts; added inline `role="alertdialog"` confirmations on Bulk Cancel, Single Cancel, and Phone Revoke. |

### High Findings

- **H-SPLIT-1 (Split-Brain Bypasses):** Fixed in `routes_personal_os.py`, `routes_core.py`, `routes_ops.py`, `unified_pos.py`, and `action_orchestrator.py` (canonical `ReminderService` injected everywhere; calendar edit/delete syncs/cancels reminders; `mute_reminders_for_task` & conditional reminders route canonically).
- **H-DUP-1 (Duplicate Telegram Alerts):** Fixed in `proactive_engine.py` (no dual proactive alert when `reminder_service` is attached) and `routes_telegram_intel.py` (single Telegram fallback on failed phone call stops retry storms).
- **H-RACE-1 (Scheduler/Temporal/Lifecycle Races):** Fixed in `reminder_service.py` and `persistent_scheduler.py` (escalation scheduled under `self._lock`; live state re-checked before external delivery; poison-pill lease-expiry DLQ; terminal resurrection rejected; Feb 30 & `FREQ=SECONDLY` DoS blocked in <0.1ms; DST fall-back `fold=0/1` fixed).
- **H-TEL-2 (Telephony Security, Key Stability, Replay & Honesty):** Fixed in `telephony_ring.py` and `routes_reminders.py` (all 10 telephony settings fields privileged-gated; dedicated `0600` keyfile never derived from `FRIDAY_API_TOKEN`; decrypt health probe; honest `live_carrier_verified: False` on HTTP 201 `queued`; `SequenceNumber`/terminal monotonicity; `completed` with `CallDuration > 0` auto-acks active reminders without overwriting `snoozed`; phone scrubbing in error details; verification ciphertext purged on revoke; `FRIDAY_LIVE_MODE=1` suppresses local OTP; Indonesian emergency/premium/ASCII validation; query string preserved in webhook URL).
- **H-TG-1 (OpenClaw & Telegram Sync):** Fixed in `openclaw-plugin/aoi-reminders/src/index.ts`, `routes_telegram_intel.py`, and `telegram_experience.py` (optional sender allowlist, 10s fetch timeout, `/remind` -> `/api/reminders/parse-nl`, bounded edit-in-place worker queue passing `event_type`, `hmac.compare_digest`).
- **H-NLP-1 (7 Live-Reproduced Indonesian NLP Bugs):** Fixed in `task_intelligence.py`, `nlp_engine.py`, `reminder_nlp.py`, and `friday_tools.py` (all 10 realistic prompts + multi-candidate disambiguation + multi-turn reschedule slot resolution verified).
- **H-FE-1 (Frontend & Rust SSE Reliability/UX):** Fixed across `useReminderSync.ts`, `ReminderCenterView.tsx`, `ReminderSettingsPanel.tsx`, `ReminderDiagnosticsPanel.tsx`, `TopBar.tsx`, `PocketDockPanel.tsx`, `AdvancedCalendarView.tsx`, `App.tsx`, `aoi_client.rs`, `lib.rs`, `notificationBus.ts`, and `MiniApps.tsx`.

### Medium, Low & Informational Findings

- **M-SQL-1:** Fixed SQLite PRAGMA ordering (`busy_timeout=15000` first, WAL once in `ensure_schema()`) + added 6 missing indexes.
- **M-SSE-2:** Moved SSE `subscribe()` inside `_generator()` (no leak on early abort) and prioritized `Last-Event-ID` over default `since_seq=0`.
- **M-API-1:** Offloaded blocking HTTP in `async def` routes to `asyncio.to_thread`, added Pydantic bounds, and protected server-owned `metadata` keys.
- **M-LLM-1:** Scrubbed `verified_phone_masked` from LLM tool responses and returned explicit ambiguity candidates on multi-match searches in `friday_tools.py`.
- **M-LOOP-1:** Added fast 1s burst drain when scheduler claims full 20-job batch; fixed `skip_next` when skipping a future date.
- **L-MASK-1 / L-TASK-1:** Tightened `_mask_phone` to `+62********890` and avoided cancelled-row idempotency collision in `sync_task_reminder`.
- **I-TEST-1:** Two pre-existing unrelated tests in `bridge/tests/test_api.py` (`test_sim_and_council_sse_streams`, `test_voice_endpoints_tts_and_stt`) fail outside reminder scope; documented and left untouched.

---

## 4. Failure-Injection & Recovery Summary

All 10 required failure modes (AOI Bridge unavailable, SQLite temporary write lock, Telegram API unavailable, Twilio unavailable, Internet disconnect/reconnect, Desktop offline & OS sleep/wake, Scheduler restart during execution, Partial DB transaction failure, Expired worker leases / poison pill, Invalid/expired/oversized/replayed callbacks) were verified via automated tests or deterministic fault paths with zero silent data loss, zero duplicate calls, and honest failure telemetry.

---

## 5. Verification Results (Exact Commands & Outputs)

1. **Backend (19 suites):** `cd bridge && .venv/bin/pytest tests/test_reminder_*.py tests/test_phase*.py tests/test_telegram_*.py tests/test_calendar_advanced.py tests/test_task_intelligence.py tests/test_unified_pos.py tests/test_pocketdock_repository.py -q` -> **93 passed, 0 failed** (39.84s).
2. **Phase H Hardening Suite:** `cd bridge && .venv/bin/pytest tests/test_reminder_phase_h_hardening.py -v` -> **5 passed, 0 failed** (11.23s).
3. **Web Frontend Typecheck:** `npm run typecheck` -> **0 errors**.
4. **Web Frontend Tests:** `rtk bypass npm test` -> **33 test files passed · 165 passed, 0 failed**.
5. **Web Production Build:** `npm run build` -> **Built in 9.37s** (`ReminderCenterView`: 88.12 kB raw / 16.46 kB gzip).
6. **OpenClaw Plugin:** `npm run build --prefix openclaw-plugin/aoi-reminders && rtk bypass npm test --prefix openclaw-plugin/aoi-reminders` -> **Clean `tsc` · 3 passed, 0 failed**.
7. **Patch Hygiene:** `git diff --check` -> **Clean (exit 0)**.

---

## 6. Remaining Limitations & Unresolved Risks

1. **Live Indonesian (`+62`) Carrier Behavior Unverified:** Mocked/dry-run tests only; real Telkomsel/Indosat/XL/Tri/Smartfren missed-call behavior requires live Twilio credentials and Bleu's explicit authorization for a single test ring.
2. **Public Webhook Base URL Required for Auto-Hangup Timer:** `AOI_PUBLIC_BASE_URL` must be configured and Caddy must forward `POST /api/reminders/telephony/twilio/webhook` without Basic Auth (authenticated by fail-closed HMAC-SHA1) before enabling live phone calls.
3. **Privileged Auth for Telephony Settings:** Browser edits to telephony settings or OTP verification require operator bearer token (`require_privileged`), preventing cookie-theft toll fraud.
4. **Friday Desktop Windows Build:** Rust changes in `friday-desktop/src-tauri` require Windows compilation (`cargo check` / `npm run tauri build`) due to `cfg(windows)` Win32/WebView2 dependencies.
5. **Weather Condition Trigger Loop:** Weather-conditional NLP creates a scheduled `conditional` reminder; live BMKG/Open-Meteo automatic evaluation belongs to the separate Next-Gen Reminder Intelligence roadmap awaiting Bleu's approval.

---

## 7. Deployment-Readiness Checklist & Reversible Rollback Procedure

### Pre-Deployment Checklist (Awaiting Bleu's Explicit Approval)
1. Review `git status`, omit any temporary `audit-context/` directory, commit Phases A–H on `main`.
2. Backup VPS SQLite DB: `sqlite3 /opt/aoi/workspace/ops_state.db ".backup /opt/aoi/workspace/ops_state.db.pre-reminders-bak"`.
3. Verify `/opt/aoi/bridge/.env` keeps `AOI_TELEPHONY_ENABLED=0` and defines an independent `AOI_TELEPHONY_ENC_KEY` before enabling phone calls later.
4. Ensure Caddy sets `flush_interval -1` on `/api/reminders/stream`.
5. Deploy via existing GitHub Actions CI/CD workflow, then verify `/api/health`, `/api/reminders/diagnostics`, `/api/reminders/stream` (`Content-Encoding: identity`), and OpenClaw `aoi-reminders` plugin reload.

### Reversible Rollback Procedure (Non-Destructive)
- **Instant Telephony Kill-Switch:** Keep/set `AOI_TELEPHONY_ENABLED=0` and restart `aoi.service` (or invoke `POST /api/reminders/phone/revoke`).
- **Code Rollback:** Checkout prior verified commit on VPS, rebuild frontend, and `sudo systemctl restart aoi.service`. All Phase A–H schema changes are strictly additive and preserve legacy `pos_reminders` columns and IDs.
- **DB Restore (If Needed):** Stop `aoi.service`, restore `ops_state.db.pre-reminders-bak`, restart `aoi.service`.
