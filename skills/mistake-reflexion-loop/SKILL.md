---
name: mistake-reflexion-loop
description: Capture structured postmortems whenever Bleu corrects Friday or a tool/CLI run fails, and recall matching guardrails before replying so mistakes never repeat.
---

# Mistake Reflexion Loop

Turn every correction or execution failure into a permanent, searchable preventive guardrail.

## Trigger Conditions

- User corrects an assumption, command, styling choice, or fact (`salah`, `bukan gitu`, `jangan`, `wrong`, `fix it`, `harusnya`).
- A tool, CLI binary, or API call fails due to a preventable assumption (wrong flag, wrong path, missing permission, schema mismatch).

## Reflexion Schema

1. **Trigger Keywords:** 3–8 concrete technical or domain tokens that should recall this lesson later.
2. **Symptom:** What went wrong in 1 crisp sentence.
3. **Root Cause:** Why it happened (missing check, stale assumption, wrong API shape).
4. **Preventive Rule:** Concrete imperative action to take *before* acting next time.

## Recall Discipline

- Before executing or answering on a topic with matching Reflexion guardrails, read the recalled `[REFLEXION GUARDRAILS]` block and explicitly obey each preventive rule.
- Never dump raw reflexion tables to the user unless asked; silently apply the lesson.
