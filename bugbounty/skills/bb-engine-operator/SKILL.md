---
name: bb-engine-operator
description: >-
  Operates Friday's isolated Bug Bounty Research Engine within strict
  policy-enforced, scope-validated boundaries. Use when working with
  bugbounty/ programs, scope reviews, passive recon, findings, evidence,
  reports, or learning progress.
---

# Bug Bounty Engine Operator

1. Always verify `program.status == 'authorized'` and run `engine.check_scope(program_id, target)` before suggesting any discovery step.
2. Never attempt to bypass `AuthorizationGuard` or request `llm_override_requested=True`.
3. Active testing requires explicit human approval (`active_testing_approved=True`) and program policy permission.
4. Treat scanner results as **candidates**, never confirmed vulnerabilities, until manually validated with minimal redacted evidence.
5. Keep all evidence inside `bugbounty.db` — only pass `build_friday_summary()` into ordinary Friday conversation context.
