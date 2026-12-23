# Bug Bounty Research Engine — Architecture & Isolation Contract

## 1. Strict Isolation Boundaries
1. **Transport isolation:** `bugbounty/` never imports `friday_api` or `api.*`.
2. **Data isolation:** All records live inside `<workspace>/bugbounty/bugbounty.db` with dedicated tables:
   - `programs`, `policy_snapshots`, `authorizations`, `assets`
   - `research_sessions`, `scan_runs`, `research_jobs`
   - `findings`, `finding_status_history`, `evidence`, `reports`
   - `learning_progress`, `bb_llm_usage`, `bb_notifications`, `audit_log`
3. **Memory isolation:** `build_friday_summary()` returns only redacted, bounded metadata — raw private evidence and secrets never enter general AOI memory.
4. **Policy authority:** `AuthorizationGuard.evaluate()` runs deterministically before every controlled check. `llm_override_requested=True` is unconditionally denied and audited.
5. **Human-in-the-loop:** Active testing requires explicit `active_testing_approved=True`; `active_test_request` jobs always pause at `needs_review`; `submitted` status requires `manual_confirmation=True`. Autonomous report submission is permanently forbidden.
6. **Secret redaction:** `core/redaction.py` strips Bearer tokens, Basic auth, API keys, cookies, JWTs, and common key prefixes before writing audit logs, evidence, reports, or LLM prompts.

## 2. AOI / Friday Integration Points (Minimal Surface)
- **API Router:** `bridge/api/routes_bugbounty.py` mounted from `bridge/friday_api.py` (stays under the 260-line boundary guard).
  - Auth: `ctx.require_access` for reads; `ctx.require_auth` for all mutations.
  - Feature flag: `AOI_BUGBOUNTY_ENABLED=0` cleanly disables all `/api/bugbounty/*` routes (`503`) and skips starting the worker.
- **LLM Routing:** `routes_bugbounty._resolve_aoi_llm_config()` delegates to `friday_chat.resolve_provider_config()` — reuses AOI's configured endpoint/model with zero hardcoded DeepSeek client. Usage is logged to `bb_llm_usage` AND AOI's `token_ledger`.
- **Lifecycle:** `BugBountyWorker` starts inside `friday_api._lifespan` (only in live non-pytest mode when enabled) and shuts down gracefully on exit.
- **Frontend UI:** `src/components/bugbounty/BugBountyView.tsx` (lazy chunk), registered in `src/types/nexus.ts`, `src/components/shell/LeftRail.tsx`, `src/components/shell/TopBar.tsx`, and `src/App.tsx`.

## 3. Evidence Manager & Quality Gates
- **Text HTTP artifacts:** `POST /api/bugbounty/evidence` — automatically redacted + SHA-256 hashed.
- **Binary media uploads:** `POST /api/bugbounty/evidence/upload` — zero-dependency JSON base64 upload; magic-byte validation (`PNG/JPG/WebP` ≤5 MB, `MP4/WebM` ≤25 MB); UUID filename storage prevents path traversal; served with `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- **Integrity & retention:** `POST /api/bugbounty/evidence/{id}/verify` (live SHA-256 check); `DELETE /api/bugbounty/evidence/{id}` (auditable soft delete via `deleted_at`).
- **Deterministic quality gates:**
  - UI issues (`xss`, `csrf`, `clickjacking`) require screenshot/video + repro steps + proven impact + scope auth.
  - API/server issues (`api_authorization`, `sqli`, `ssrf`, `security_misconfig`) require sanitized HTTP artifact + repro steps + proven impact + scope auth.
  - Auth/AuthZ issues (`idor_bola`, `broken_access_control`, `auth_weakness`) require HTTP trace or screenshot + repro steps + proven impact + scope auth.

## 4. Autonomous Worker & Notification Rules
- **Startup recovery:** expired `running` leases are reclaimed to `queued` (or `needs_review` if `attempts >= max_attempts`).
- **Hourly idempotent scheduling:** `policy_monitor`, `evidence_integrity`, `report_readiness`, `surface_classify` (keyed by `sched:{program_id}:{job_type}:{YYYYMMDDHH}`).
- **Actionable-only notifications (`bb_notifications`):** deduplicated by `dedup_key`. Silent on routine successes; notifies only for approval required, expired authorization, evidence hash mismatch, report-ready findings, or exhausted failures.
