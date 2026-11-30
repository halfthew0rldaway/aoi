# Phase 4.1 Identity Preference Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Bleu’s name optional in current instructions and stop historical aliases from overriding the confirmed preference.

**Architecture:** Keep identity authority in the final direct-provider prompt section, use the same optional preference in the OpenClaw handoff, and leave historical chat records untouched. After all application tests and the production resource-safety gate pass, reconcile only the four approved production workspace files with backups.

**Tech Stack:** Python 3.11+, FastAPI chat stream, pytest, OpenClaw workspace instructions, Telegram owner-chat evaluation.

**Spec:** `docs/superpowers/specs/2026-11-30-phase-4-1-design.md`

## Global Constraints

- Preserve saved messages as-is; do not erase or rewrite chat history, personal facts, or reflective lessons.
- Bleu is the confirmed owner name; use a name only when it sounds natural or avoids ambiguity; otherwise omit it.
- Reconcile only the addressing directives in production `IDENTITY.md`, `USER.md`, `SOUL.md`, and `AGENTS.md`.
- Create timestamped same-directory backups before touching those production files.
- Evaluate Telegram only through the verified owner chat already in the allowlist; do not contact groups or other recipients.

## Review Focus

- A resumed thread contains an old assistant “nu” reply; old text remains history and cannot override current preference. Pin in Task 1’s provider-payload test.
- Repeated authority insertion must remain idempotent and must not require “Bleu” in each answer. Pin in Task 1’s helper and stream tests.
- OpenClaw and offline fallback paths must not reintroduce a mandatory name. Pin in Task 1’s adapter/fallback tests.
- Production files may have drifted; only exact known address directives may change. Pin in Task 2’s backup, targeted-edit, and diff checks.
- The user’s past messages, personal facts, and research records must remain byte-for-byte unchanged. Pin in Task 2’s before/after record check.

---

### Task 1: Make current identity preference optional in every chat path

**Files:**
- Modify: `bridge/friday_chat.py` (`append_current_identity_authority`, OpenClaw handoff text, offline fallback wording)
- Modify: `bridge/tests/test_cognitive_e2e.py`
- Modify: `bridge/tests/test_artifact_chat.py`

**Interfaces:**
- Consumes: existing `_build_system_prompt(...)` and `stream_friday_chat(...)` APIs.
- Produces: `append_current_identity_authority(prompt: str, *, owner: str = "Bleu") -> str` whose final section states that Bleu is the confirmed owner name, a name is optional, and historical assistant wording is not an active preference.

- [ ] **Step 1: Update the identity authority test first**

Change `test_current_identity_authority_is_the_final_idempotent_prompt_section` to assert one final marker, optional-address wording, and no “Always address” instruction. Add `test_resumed_history_alias_is_historical_in_provider_payload`, `test_new_casual_and_voice_prompts_keep_address_optional`, and `test_openclaw_handoff_and_offline_fallback_keep_address_optional`; assert the outbound authority is current and optional, while an old assistant “nu” message remains unchanged.

- [ ] **Step 2: Run focused tests and confirm the old authority fails**

Run: `bridge/.venv/bin/pytest bridge/tests/test_cognitive_e2e.py::test_current_identity_authority_is_the_final_idempotent_prompt_section bridge/tests/test_artifact_chat.py::test_resumed_history_alias_is_historical_in_provider_payload bridge/tests/test_artifact_chat.py::test_new_casual_and_voice_prompts_keep_address_optional bridge/tests/test_artifact_chat.py::test_openclaw_handoff_and_offline_fallback_keep_address_optional -q`

Expected: the updated authority assertion fails against the current mandatory-name instruction; the new path tests also fail until their behavior is implemented.

- [ ] **Step 3: Update all current chat-path instructions**

Change the final prompt authority block to say “Bleu” is the confirmed owner name, use it only when natural or needed for clarity, otherwise omit it, and treat prior assistant wording and nickname records as history. Apply the same preference in the OpenClaw handoff and remove mandatory-name phrasing from offline fallback templates without changing unrelated response behavior.

- [ ] **Step 4: Verify identity coverage**

Run: `bridge/.venv/bin/pytest bridge/tests/test_cognitive_e2e.py::test_current_identity_authority_is_the_final_idempotent_prompt_section bridge/tests/test_artifact_chat.py::test_resumed_history_alias_is_historical_in_provider_payload bridge/tests/test_artifact_chat.py::test_new_casual_and_voice_prompts_keep_address_optional bridge/tests/test_artifact_chat.py::test_openclaw_handoff_and_offline_fallback_keep_address_optional -q`

Expected: PASS; the authority is final and idempotent, new/casual/voice prompts allow omitting the name, resumed assistant text is preserved, and OpenClaw/offline paths contain no mandatory-name directive.

- [ ] **Step 5: Commit the identity code and tests**

```bash
git add bridge/friday_chat.py bridge/tests/test_cognitive_e2e.py bridge/tests/test_artifact_chat.py
git commit -m "fix: make current address preference optional"
```

### Task 2: Reconcile production workspace files after release safety gates

**Files:**
- Modify on the VPS only: `/home/openclaw/.openclaw/workspace/IDENTITY.md`
- Modify on the VPS only: `/home/openclaw/.openclaw/workspace/USER.md`
- Modify on the VPS only: `/home/openclaw/.openclaw/workspace/SOUL.md`
- Modify on the VPS only: `/home/openclaw/.openclaw/workspace/AGENTS.md`

**Interfaces:**
- Consumes: the approved preference and the passing full release checks plus fresh cgroup sample from `2026-11-30-phase-4-1-resource-admission.md`.
- Produces: four backed-up workspace files with no conflicting current alias directives; all unrelated bytes remain unchanged.

- [ ] **Step 1: Read and verify the four target files and history stores**

Record each file’s current hash and the exact conflicting address lines. Record counts/hashes for chat history, personal facts, and reflexion records without printing private contents. If a file is missing or materially different from the inspected version, stop this task and report the mismatch before writing.

- [ ] **Step 2: Create timestamped same-directory backups**

Copy all four files with one UTC timestamp in each backup name. Verify each backup hash matches its original before editing.

- [ ] **Step 3: Apply targeted replacements only**

Replace only the previously recorded address directives with the approved optional preference. Do not rewrite whole files, touch other profile content, or modify databases and saved conversations.

- [ ] **Step 4: Verify the exact diff and untouched history**

Diff each changed file against its backup. Expected: only address directives differ, all four backups remain present, new wording matches the approved preference, and history/fact/reflexion counts and hashes are unchanged.

- [ ] **Step 5: Evaluate production chat paths safely**

Use one bounded casual prompt and one resumed-history prompt through the deployed chat path; confirm neither requires a name and the old alias is treated as historical. Verify the destination is the existing allowlisted owner Telegram chat without printing its ID, then send only the approved test to that owner chat. Record the result; do not send to groups or any other recipient. If the owner destination cannot be verified, skip the send and record it as unverified.

- [ ] **Step 6: Preserve rollback instructions**

Record all four backup paths and the exact restore procedure with the release report. Do not restore or edit other workspace data.
