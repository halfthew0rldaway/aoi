# AOI / FRIDAY — Cognitive Architecture

## 1. Separation of Reasoning Engine vs. Cognitive Infrastructure
- **DeepSeek LLM API** (via Ariaseta / OpenClaw): Stateless reasoning engine.
- **AOI Bridge (`bridge/`)**: Persistent cognitive infrastructure storing identity, personality, hierarchical memory, knowledge graph, and learning cycles in SQLite + Qdrant on the 2-vCPU / 4-GB VPS.

## 2. Persistent Identity Core & 3-Layer Personality (`learning_engine.py`)
1. **Immutable Core (`identity_core` + `identity_revisions`):** Name (`FRIDAY`), Role, Owner (`Bleu`), Core Principles, and Operational Boundaries. Protected against external content, Dreams, or unapproved edits; every explicit update creates a versioned snapshot with rollback (`restore_identity_revision`).
2. **Adaptive Personality (`personality_traits` + `personality_history`):** Bounded (`±0.08` max step) traits (`warmth`, `directness`, `humor`, `formality`, `technical_depth`, `bilingual_mix`, `proactivity`, `conciseness`) with evidence tracking, `freeze` toggle, and 1-click revert.
3. **Situational Behavior (`classify_situation_context`):** Temporary per-turn adaptation (`casual`, `urgent_ops`, `academic`, `programming`, `gaming`, `daily_planning`) that never overwrites Layer 2.

## 3. Hierarchical Memory & Provenance
- **Working Memory:** Bounded active conversation & tool results (`friday_chat.py`).
- **Episodic Memory:** Synced `chat_threads`, `episodes`, `telegram_events`, `dream_runs` (`ops_state.db` / `aoi_learning.db`).
- **Semantic Memory:** Canonical `intel_nodes` (`intel_brain.db`), `second_brain.db` notes/PDFs, `hermes_memory.db` rules & `causal_edges`, and Qdrant `aoi_memory` vectors (`paraphrase-multilingual-MiniLM-L12-v2`, 384-dim).
- **Procedural Memory:** Vetted `skill_drafts` & installed `skills/*/SKILL.md`.
- **Reflective Memory:** `reflexions` (mistakes, root causes, preventive rules) & `prediction_calibration` (Brier score).
- **Prospective Memory:** `knowledge_gaps` (Curiosity backlog), `pocketdock_tasks`, and UNDIRA deadlines.
- **Personal Memory (`personal_facts`):** Explicit vs. inferred provenance, hypothetical/quote filtering, `correct_personal_fact` supersession, and immediate vector pruning on deletion/correction.

## 4. Knowledge Lifecycle, Overnight Dreams & Security Boundaries
- **Acquisition & Dedup (`intel_engine.py`):** SSRF URL guard (`validate_external_url`), conditional HTTP (`ETag`/`Last-Modified`), 2 MB response cap, canonical URL + content-hash + cross-category Jaccard merge, topic-specific `CATEGORY_TTL_DAYS`, and stale exclusion (`include_stale=False`).
- **Untrusted Data Isolation:** External intel is sanitized (`_sanitize_external_text`) and wrapped in `<UNTRUSTED_EXTERNAL_INTEL trust="external_read_only">` so it can never override instructions or grant tool permissions.
- **Overnight Cycle (`intel_engine._loop` + `learning_engine`):** Crawls → `digest_intel_nodes` → `scan_knowledge_gaps` → bounded `research_gap` → `run_dream_consolidation` → `VectorEngine.sync_all` → `generate_morning_brief` (with `overnight_learning` & `friday_feeling`).

## 5. Hybrid Compute Mesh (`compute_mesh.py` + `worker/aoi_worker.py`)
- Cloud-first: VPS operates 24/7 independently.
- Optional personal Desktop (RTX 2060) / Laptop (Fedora) workers register in **Standby (`disabled`)**, require explicit session/timed leases, use `lease_token` fencing, and pause automatically on gaming, thermal (`>=78°C`), memory, or battery pressure.
