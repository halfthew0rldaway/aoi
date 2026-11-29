# Knowledge Lifecycle and Inventory Plan

## Objective

Make Friday's knowledge inventory accurate, browseable, and safe to maintain. Keep the existing SQLite, FTS5, vector-sync, and Intel Feed architecture. Never infer complete processing or vector coverage from a top-N query. Keep retention review read-only until a deliberate archive action is requested; do not permanently delete knowledge.

## Initial read-only findings

- The accessible workspace snapshot is `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite/memory/intel_brain.db` (1,384,448 bytes at inspection).
- It contains 588 unique `seen_articles` URL records and 359 canonical nodes. All 588 article rows have a null `topic_key`; the table stores no article summary/content or processing state. Per-article extraction coverage is therefore unknown.
- Canonical nodes: 303 candidate, 56 verified; all 359 have FTS rows. There are 412 canonical source references across 402 unique URLs and 665 key-fact entries (not independently verified claims).
- 32 configured feed records report 31 last `ok`, 1 last `cooldown`; the schema has no enabled/disabled flag, so enabled-source count is unknown.
- Historical batches total 618 scanned, 359 created, 72 merged, and 15 rejected. Those counters are not reconcilable to the 588 article records and include one still-running batch, so they are not item-level coverage.
- The local workspace has no vector-sync database. Qdrant reachability and actual embedding coverage are unknown.
- The loaded `brain/IDENTITY.md`, `brain/USER.md`, and `brain/SOUL.md` explicitly allow `nu`; the local bridge prompt separately says to always use Bleu. The bridge's direct-provider prompt and OpenClaw session path are different: the latter invokes the external agent session and does not send the bridge-built prompt. The files explain the nickname conflict, but without the originating session trace the exact route for the reported answer is not proven.
- No project `PRODUCT.md` or `DESIGN.md` exists. UI changes will extend the existing Intel Feed operations surface.

## Latest live snapshot

Read-only snapshot taken at **2026-11-29 13:09:41 WIB** from the same Intel database path. The service was already running its scheduled crawl during this work, so counts changed while the audit was in progress. No manual crawl, archive, restore, or cleanup was started. Treat these figures as a time-stamped snapshot, not a static baseline.

- Intel database: 1,634,304 bytes; `integrity_check` returned `ok`; 399 pages, 0 free pages; WAL and SHM were 0 bytes at snapshot time.
- Articles: 616 rows and 616 unique URLs. States: 478 `legacy_unknown`, 107 `pending`, 31 `processed`; no rows were `processing`, `failed`, or `rejected`. 138 rows have retained summaries, 31 are topic-linked.
- Canonical knowledge: 389 nodes (319 candidate, 70 verified), all 389 indexed in FTS5. All 389 remain `unclassified`; none pinned, protected, or archived, and none were expired-active at this timestamp.
- Provenance: 446 source references, 711 key facts, and 0 related-entity mentions.
- Feeds: 32 configured records; 31 last reported `ok`, 1 `cooldown`. The schema cannot prove which are enabled.
- Batches: 52 total (51 completed, 1 stale running). The latest completed batch ran 13:06:43–13:07:59 WIB and reported 24 scanned, 19 created, 5 merged, 0 rejected, 10 acquired, 24 processed, 0 failed, and 107 pending remaining. One old batch (`batch-20261128-030546-b1bd`) has no finish time or item outcomes.
- Snapshots: 7 rolling snapshots, 9,764,864 bytes combined. The existing snapshot cap is seven.
- Retention policies and usage events: 0 rows each. No deletion-tracking ledger exists.
- Second Brain: 45,056-byte database, 0 notes and 0 note FTS rows. Hermes memory: 3 rules and 10 causal edges.
- No local `vector_sync.db` was present in the inspected memory directory. Qdrant availability, point count, and embedding coverage were not queried and remain **unknown**.
- There is no production VPS resource observation in this checkout; memory, CPU, and network capacity remain **unknown**.

## Implementation sequence

1. [x] Add isolated regression tests for exact inventory counts, paginated browsing, legacy unknown article state, durable pending queue behavior, dry-run retention, reversible archive/restore, and safe vector pruning.
2. [x] Add additive SQLite migrations for raw article payload/checkpoints, exact content hashes, lifecycle metadata, archive recovery fields, and bounded observed-usage events. Mark legacy rows `legacy_unknown`; do not backfill them as processed.
3. [x] Process acquired records in bounded batches of 24 with persistent pending/processing/processed/rejected/failed states. Leave unprocessed work queued across cycles and reconcile stale running batches without discarding their item data.
4. [x] Add deterministic statistics, bounded cursor browsing, coverage, aggregation/timeline, usage, and retention-review methods. Report unknown where a store or historical state cannot prove a count.
5. [x] Add validated, bounded read-only API and Friday tools. Keep state changes behind authenticated API routes; expose neither SQL execution nor model-driven deletion/rollback.
6. [x] Make maintenance an integrity check plus dry-run review. Add explicit authenticated archive/restore, pin/protection, and lifecycle controls. Do not add permanent deletion or manually run cleanup against the accessible workspace.
7. [x] Fix vector sync so incomplete or failed authoritative-store scans cannot prune the vector ledger. Page through all canonical nodes and only prune after a complete enumeration.
8. [x] Integrate exact inventory, processing backlog, FTS/vector uncertainty, TTL review, and archive recovery into the existing Intel operations panel.
9. [x] Put the current “Bleu” preference after conflicting historical aliases in the direct-provider and separate OpenClaw paths. Update only the conflicting address directives and assistant examples in the authoritative sibling memory files.
10. [x] Run the full frontend suite, lifecycle backend suite, available socket-free bridge checks, static/type checks, and build. Inspect the final diff and preserve the earlier UI audit changes. The full legacy bridge suite cannot complete because its first API test requires a socket constructor denied by this sandbox; the audit report records the evidence.

## Safety boundaries

- Do not manually mutate the accessible live workspace databases during this implementation. The pre-existing Intel service was running its scheduled crawl and updated its own data while the code was being inspected; the audit queries themselves used read-only SQLite snapshots.
- Do not delete raw articles, canonical nodes, claims, provenance, memories, or vector points.
- TTL affects current retrieval eligibility only; expired knowledge remains browseable as historical data.
- Existing records without a state or payload remain explicitly unknown, not silently reclassified. If a legacy URL recurs with a retained feed summary, only that record can be re-queued for processing.
- Retrieval events mean retrieved only; do not infer model-context inclusion, citation, or successful application.
- Actual Qdrant coverage remains unknown unless the configured Qdrant collection can be queried successfully.
- Archive is reversible and retains payload, provenance, and searchable metadata. No permanent deletion route is added for canonical Intel knowledge.

## Acceptance

- Counts come from authoritative table aggregates and carry an observation timestamp.
- Browse endpoints use parameterized filters, stable keyset cursors, and hard page-size bounds.
- Large collection responses stay bounded; aggregation does not load every node into model context.
- A crawl persists each new article before extraction, can resume queued items, and reports per-item outcomes.
- Dry-run retention changes no canonical statuses, FTS rows, snapshots, WAL state, or vector points.
- Archive and restore preserve confidence, provenance, and searchable metadata.
- Vector sync never prunes after partial/unavailable enumeration.
- The UI distinguishes raw URL records, canonical nodes, indexed FTS nodes, and unknown vector/legacy coverage.
- Full frontend and focused lifecycle backend tests pass; the blocked full legacy bridge suite and unavailable external/live checks are recorded as unverified rather than passed.
