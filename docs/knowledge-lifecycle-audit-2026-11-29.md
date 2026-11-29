# Friday knowledge lifecycle and inventory audit — 2026-11-29

## Scope

Implemented the supplied AOI / Friday knowledge lifecycle brief in this checkout. This adds exact, bounded inventory and browse paths, durable article processing state, conservative retention review, reversible archive/restore, safer vector sync, and an Intel operations UI for reviewing those states. It keeps the existing SQLite, FTS5, vector, and Intel Feed architecture.

The live database snapshot was read-only. The Intel service was already running its scheduled ingestion loop and its records changed during the audit; no manual crawl, cleanup, archive, or restore was started. The report records the exact observation time so those live counts are not mistaken for checkout fixtures or timeless values.

## Live inventory snapshot

Observed at **2026-11-29 13:09:41 WIB** from `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite/memory/intel_brain.db`:

| Area | Observed state |
| --- | --- |
| Intel SQLite | 1,634,304-byte main DB; 399 pages, 0 free pages; WAL and SHM 0 bytes; integrity check `ok` |
| Acquired URLs | 616 records, 616 unique; 478 `legacy_unknown`, 107 `pending`, 31 `processed`; no `processing`, `failed`, or `rejected` rows |
| Retained article data | 138 article rows with summaries; 31 topic-linked |
| Canonical nodes | 389 total: 319 candidate and 70 verified; 389 FTS rows |
| Lifecycle review | All 389 nodes `unclassified`; 0 pinned, protected, or archived; 0 expired active nodes at the observation time |
| Provenance and facts | 446 source references, 711 key facts, 0 related entity mentions |
| Feeds | 32 configured rows; last status 31 `ok`, 1 `cooldown`; enabled count is not represented in the schema |
| Batches | 52 total: 51 completed, 1 stale running. Latest completed batch: 24 scanned, 19 created, 5 merged, 0 rejected, 10 acquired, 24 processed, 0 failed, 107 pending afterward |
| Stale batch | `batch-20261128-030546-b1bd` has no finish time or item-level outcome; new code marks batches older than 24 hours interrupted at the next crawl and retains item/queue data |
| Snapshots | 7 rolling snapshots, 9,764,864 bytes total; the existing cap is 7 |
| Retention and usage | 0 configured category policies and 0 observed-usage events; no deletion ledger |
| Second Brain | 45,056-byte database, 0 notes and 0 note FTS rows |
| Hermes memory | 3 rules and 10 causal edges |
| Vector coverage | No local `vector_sync.db` in the inspected memory directory. Qdrant health, point count, and coverage were not queried; all are unknown |
| Host resources | No production VPS resource sample was available; CPU, memory, and network headroom are unknown |

Earlier in this task, the same live service had 588 URL records and 359 canonical nodes. A later snapshot showed 606 and 370, and this latest snapshot showed 616 and 389. That progression is consistent with the already-running scheduled crawler. The latest batch demonstrates bounded queue work, but it does not prove complete extraction: 107 rows remain pending and 478 are still legacy-unknown.

## Changes in this checkout

- Additive Intel schema fields track retained raw/summary payloads, processing state, content hashes, leases/retries, canonical lifecycle/pin/protection state, reversible archive metadata, and observed retrieval events. Historical records without evidence remain `legacy_unknown`.
- Crawling persists records before extraction and processes at most 24 items per cycle. Unfinished work stays queued. Stale item leases can be retried with a cap; stale batch headers are reconciled after 24 hours without discarding item rows.
- Inventory uses exact SQLite counts with observation timestamps. Browse and collection methods use bounded cursor pagination; aggregate, timeline, coverage, dependency, and usage queries do not require loading the full corpus into model context.
- TTL is an eligibility/review signal. Only expired `temporary_intel` may become an archive candidate, subject to pin/protection. Durable, personal, historical, reflective, or uncertain knowledge remains retrievable even after its nominal expiry. No permanent delete operation is available for canonical Intel knowledge.
- Archive/restore preserves the canonical record, source references, facts, FTS entry, and recovery metadata. Maintenance reports integrity and dry-run candidates; it does not checkpoint WAL, create snapshots, archive, or delete data.
- Vector sync reads the source in bounded pages and upserts in chunks of 24. It will not prune after a failed or incomplete authoritative scan and does not treat missing Qdrant access as zero points.
- Authenticated API controls cover archive, restore, pin, protection, and lifecycle policy. Friday-facing knowledge tools are read-only and no longer route model requests to forget or batch rollback.
- Intel Operations now shows raw versus canonical counts, processing backlog and unknown legacy state, FTS/vector uncertainty, storage, policy controls, dry-run TTL reasons, acquired-item pagination, reversible archive review, and restore/pin/protect actions.
- The direct provider system prompt and separate OpenClaw message path now put the current “Bleu” preference after older alias guidance. The authoritative memory file update is documented separately below.

## Identity preference alignment

The current preference is now applied in the three authoritative files at `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite/brain/`:

- `IDENTITY.md` names Bleu as the only form of address.
- `USER.md` no longer lists the historical nicknames as allowed; both address directives specify Bleu only.
- `SOUL.md` sets the same strict rule and updates assistant-voice example phrases that used the old vocative.

No other user profile or personality content was changed. The exact route behind the earlier reported “nu” answer remains unknown because the originating session trace was not present. The bridge path that constructs a direct-provider system prompt and the separate OpenClaw message path both now carry the explicit current preference.

## Data safety and rollback

The Intel schema changes are additive. No inverse migration or deletion was run. Archive keeps the data and offers restore; TTL review by itself changes nothing. There is no permanent-deletion control for canonical Intel records. The live crawler was already active; only its normal scheduled ingestion and schema handling could write to the live database during this audit.

To roll back the application code, restore the previously deployed bridge/frontend files and restart through the normal deployment process after taking a backup of the Intel database. The earlier binary will ignore additive columns, but it will not understand the new pending queue or lifecycle controls; queued work may therefore pause until the new bridge is restored. Do not drop columns or reverse-migrate the database. No commit or deployment was created from this checkout.

## Verification status and limitations

## Verification

- `npm test -- --reporter=dot` — passed, 13 files and 78 tests. Recharts reports zero-size chart containers in JSDOM; this is expected in the DOM-only test environment and does not verify a real browser chart layout.
- `npm run typecheck` — passed.
- `npm run build` — passed. Vite still warns that the selected Neural Graph chunk is 1,028.43 kB raw / 275.19 kB gzip; it remains a selection-time route chunk and is not part of the startup preload.
- `bridge/.venv/bin/python -m pytest -vv tests/test_intel_lifecycle.py` — passed, 12 tests.
- Socket-free bridge checks — passed: the Personal OS A–M scenario and two existing bridge unit checks (doctor-heal behavior and chat provider defaults), 3 tests total.
- `python -m py_compile` over the seven changed bridge modules — passed.
- `git diff --check` — passed.
- Full legacy bridge suite — not completed. The first API test was run directly and fails before the app starts because `_unused_local_port()` calls `socket.socket`, which this sandbox rejects with `PermissionError: [Errno 1] Operation not permitted`. The focused lifecycle API test uses in-process ASGI transport and passes. This sandbox limitation is not evidence that the legacy API behavior passes or fails outside this test environment.

The full live crawler, Qdrant coverage, production VPS capacity, rendered browser states, and the origin trace for the reported “nu” response were not available from this checkout. The exact route for that past response remains unproven even though both current bridge invocation paths and the authoritative memory rules now carry the “Bleu” preference.
