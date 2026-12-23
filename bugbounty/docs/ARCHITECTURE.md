# Bug Bounty Research Engine — Architecture & Isolation Contract

## Boundaries
1. **Transport isolation:** `bugbounty/` never imports `friday_api` or `api.*`.
2. **Data isolation:** All records live in `<workspace>/bugbounty/bugbounty.db` with dedicated tables: `programs`, `policy_snapshots`, `authorizations`, `assets`, `research_sessions`, `scan_runs`, `findings`, `evidence`, `reports`, `learning_progress`, `audit_log`.
3. **Memory isolation:** `build_friday_summary()` returns only redacted, bounded metadata — raw private evidence and secrets never enter general AOI memory.
4. **Policy authority:** `AuthorizationGuard.evaluate()` always runs deterministically before any controlled check. `llm_override_requested=True` is unconditionally denied and audited.
5. **Human-in-the-loop:** Active testing requires explicit `active_testing_approved=True`; autonomous report submission is permanently forbidden.
6. **Secret redaction:** `core/redaction.py` strips Bearer tokens, Basic auth, API keys, cookies, JWTs, and common key prefixes before writing audit logs, evidence, or reports.
