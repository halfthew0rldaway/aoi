---
name: skill-crystallizer
description: Detect repeated multi-step workflows across AOI chat threads, draft a clean SKILL.md, vet it for safety, and stage it for 1-click approval into OpenClaw skills.
---

# Skill Crystallizer

Convert recurring multi-step user workflows into durable, reusable skills — with strict human-in-the-loop approval.

## Detection & Drafting

1. Scan synced AOI chat history (`aoi_ops.db`) for workflows repeated **3+ times** (same tooling sequence, formatting constraints, or domain playbook).
2. Draft a concise, actionable `SKILL.md` with valid YAML frontmatter (`name`, `description`), clear trigger criteria, step-by-step instructions, and explicit fallback behavior.

## Mandatory Safety Vetting (`skill-vetter` Gate)

Every drafted skill MUST pass automated checks before entering the AOI Approval Queue:
- Valid `name` (lowercase slug) and `description` frontmatter.
- Zero hardcoded secrets, tokens, or destructive shell patterns (`rm -rf /`, `curl | sh`, `chmod 777`).
- Zero persona-override or prompt-injection directives.
- **Human-in-the-loop only:** Never auto-install a drafted skill into `/home/openclaw/.openclaw/workspace/skills/` without explicit approval in AOI.
