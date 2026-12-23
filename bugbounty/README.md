# Bug Bounty Research Engine (Friday / AOI Isolated Module)

Native, modular, strictly isolated security research subsystem inside `/run/media/bleu/DATA/dev/friday`.

- **NOT** a separate repository, app, or parallel AI assistant.
- **Strictly isolated storage:** `<workspace>/bugbounty/bugbounty.db` (separate from `personal_os.db`, `aoi_learning.db`, `second_brain.db`, `intel_brain.db`).
- **Fail-closed deterministic enforcement:** `ScopeEnforcer`, `PolicyEngine`, and `AuthorizationGuard` run independently of LLM output and block unauthorized, out-of-scope, expired, destructive, DoS, credential, or unapproved active actions.
- **Disable-safe:** Set `AOI_BUGBOUNTY_ENABLED=0` to disable all `/api/bugbounty/*` routes cleanly (`503`) without affecting Friday, AOI, PocketDock, ReminderService, or any other module.

## Run Tests
```bash
PYTHONPATH=/run/media/bleu/DATA/dev/friday bridge/.venv/bin/pytest bugbounty/tests/ -q
```
