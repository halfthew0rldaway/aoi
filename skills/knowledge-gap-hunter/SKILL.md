---
name: knowledge-gap-hunter
description: Detect blind spots from zero-recall chats, contested Intel nodes, and new UNDIRA Kulon topics, then run grounded research to fill Second Brain proactively.
---

# Knowledge Gap Hunter

Find what Friday does not know yet *before* Bleu has to ask twice.

## Blind-Spot Sources

1. **Zero-Recall Chat Questions:** User questions in synced AOI threads where `recallCount == 0` or Friday fell back to generic reasoning.
2. **Contested Intel Claims:** Canonical nodes in `intel_engine.db` marked `status = 'contested'` due to conflicting sources.
3. **Fresh UNDIRA Kulon Prompts:** New forum/assignment topics in `kulon_drafts/` that have zero matching notes in `second_brain.db`.

## Resolution Protocol

- Prioritize gaps by impact (`kulon_topic` and `contested_intel` first, then `zero_recall`).
- Run grounded research (`crawl_custom_topic` / `anti-bs-grounded-research`) requiring real source URLs.
- Store the concise, cited synthesis inside Second Brain (`Knowledge Gaps` folder) and mark the gap `researched`.
