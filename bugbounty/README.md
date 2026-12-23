# Bug Bounty Research Engine (Friday / AOI Isolated Module)

Native, modular, strictly isolated security research subsystem inside Friday/AOI (`bugbounty/`).

- **NOT** a separate repository, app, or parallel AI assistant.
- **Strictly isolated storage:** `<workspace>/bugbounty/bugbounty.db` (separate from `personal_os.db`, `aoi_learning.db`, `second_brain.db`, `intel_brain.db`).
- **Fail-closed deterministic enforcement:** `ScopeEnforcer`, `PolicyEngine`, and `AuthorizationGuard` run independently of LLM output and block unauthorized, out-of-scope, obfuscated-IP, IDN-homograph, redirect-escape, expired, destructive, DoS, credential, or unapproved active actions.
- **Autonomous background operations:** Persistent `BugBountyWorker` + incremental hourly scheduler running inside AOI's FastAPI lifespan (lease recovery, exponential backoff, idempotent deduplication, quiet on routine successes).
- **Controlled AOI LLM routing:** `ControlledLLMAdapter` reuses `friday_chat.resolve_provider_config()` directly (zero hardcoded DeepSeek client), with daily/monthly token budgets, SHA-256 request caching, secret redaction, `<untrusted_data>` prompt-injection boundaries, and `token_ledger` reporting.
- **Disable-safe:** Set `AOI_BUGBOUNTY_ENABLED=0` to disable all `/api/bugbounty/*` routes cleanly (`503`) without affecting Friday, AOI, PocketDock, ReminderService, or any other module.

## Module Layout

| Path | Responsibility |
| :--- | :--- |
| `config/` | `settings.yaml` and fail-closed `policy_defaults.yaml` (HackerOne, Bugcrowd, Intigriti, YesWeHack). |
| `core/models.py` | Typed dataclasses (`Program`, `PolicySnapshot`, `AuthorizationRecord`, `Asset`, `Finding`, `EvidenceItem`). |
| `core/store.py` | Thread-safe isolated SQLite store with idempotent additive migrations, online `backup_to()` / `restore_from()`, `finding_status_history`, `research_jobs`, `bb_llm_usage`, `bb_notifications`, and `audit_log`. |
| `core/redaction.py` | Secret/token/cookie/JWT/API-key redactor applied to logs, evidence, reports, prompts, and Friday summaries. |
| `core/scope_enforcer/` | Hardened fail-closed scope & redirect-chain validator (IPv4/IPv6/decimal/hex/octal/IDNA/userinfo/backslash/third-party SaaS). |
| `core/policy_engine/` | Policy text parser, ambiguity detector, rate-limit/header extractor, SHA-256 versioning & change detection. |
| `core/authorization/` | Authoritative guard immune to LLM overrides; enforces expiry, methods, rate caps, forbidden ops, and active-testing approval. |
| `core/llm_adapter/` | Controlled AOI-reusing LLM adapter (`resolve_provider_config`), budgets, caching, redaction, injection boundaries. |
| `core/worker/` | Persistent single-worker executor, stale-lease crash recovery, hourly idempotent scheduler, actionable-only notifications. |
| `core/orchestrator/` | `BugBountyEngine` facade, capability registry, sessions, persistent jobs, and redacted `build_friday_summary()`. |
| `engines/` | `program_intelligence`, `passive_recon`, `attack_surface`, `vulnerability_analysis` (12 classes), `controlled_scanning` (safe plan-only), `validation` (Evidence Manager + quality gates + lifecycle), `reporting` (redacted editable drafts). |
| `knowledge/` | Structured learning curriculum linked to findings + progress tracking. |
| `labs/` | `docker-compose.yml` for local-only `127.0.0.1:3000` OWASP Juice Shop. |
| `skills/bb-engine-operator/` | Narrowly scoped workspace skill documenting deterministic policy boundaries. |
| `docs/` | `ARCHITECTURE.md`, `END_TO_END_VALIDATION.md`, `OPERATIONS_AND_DEPLOYMENT.md`. |
| `tests/` | Unit, adversarial, Evidence Manager, quality gate, lifecycle, worker, LLM adapter, and disable-safety tests. |

## Verification Commands

```bash
# Backend Bug Bounty + AOI architecture boundary suite
PYTHONPATH=.:bridge bridge/.venv/bin/python -m pytest bugbounty/tests/ bridge/tests/test_architecture_boundaries.py -q

# Frontend typecheck, BugBountyView tests, and production build
npx tsc --noEmit
npx vitest run src/components/bugbounty/__tests__/BugBountyView.test.tsx --reporter=dot
npm run build
```

## Quick Setup on Another PC

1. Pull latest `main` (`git pull`).
2. Ensure `AOI_BUGBOUNTY_ENABLED=1` is set in `bridge/.env` (optional: `AOI_BB_LLM_DAILY_TOKEN_BUDGET`, `AOI_BB_LLM_MONTHLY_TOKEN_BUDGET`).
3. Start the local practice lab when hunting/practicing: `cd bugbounty/labs && docker compose up -d` (`http://127.0.0.1:3000`).
4. Open Friday/AOI → **Operations & System → Bug Bounty**.
