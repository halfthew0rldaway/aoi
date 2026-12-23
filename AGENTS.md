# AOI / FRIDAY — Repository & Architecture Guide (`AGENTS.md`)

Concise map for coding agents (Antigravity, Codex) and maintainers.

## 1. Architecture Overview (Domain-Oriented Modular Monolith)

- **Backend (`bridge/`):** Python 3.11+ FastAPI application serving REST + SSE endpoints and the built React SPA (`dist/`).
- **Frontend (`src/`):** React + TypeScript + Vite (`rolldown`) dark-mode interface (`FridayChatView`, `SituationView`, `IntelFeedView`, `NeuralLabView`, `CouncilView`).
- **Production Host:** Oracle Cloud `ap-batam-1` ARM64 (`12 GB RAM / 2 OCPU / 120 GB Disk`, Tailscale `100.103.133.90` / `aoi-batam.taila787fd.ts.net`, Public `168.110.201.48` / `168-110-201-48.sslip.io`, `/opt/aoi`, systemd `aoi.service` on `127.0.0.1:18895`, Qdrant Docker on `127.0.0.1:6333`, Tailscale Serve HTTPS + Caddy).

## 2. Backend Module Map (`bridge/`)

### Transport Layer (`bridge/friday_api.py` + `bridge/api/`)
- `bridge/friday_api.py` (~185 lines): Thin app factory (`create_app`), modern FastAPI `lifespan`, `ArtifactRequestSizeLimitMiddleware`, error handler, SPA mount, and router registration.
- `bridge/api/context.py`: Single-owner `AppContext` (shared service instances, `require_auth`, `require_private_artifact_auth`, artifact file helpers).
- `bridge/api/schemas.py`: All Pydantic request models & size-limit middleware.
- Domain routers (`build_router(ctx) -> APIRouter`):
  - `routes_core.py` — health, pulse, telemetry, radar, protocol, nodes, doctor, sim, council, pocketdock, memory, brain, vector, ocr, voice
  - `routes_chat.py` — `/api/chat/*` (status, SSE stream, thread sync)
  - `routes_artifacts.py` — `/api/artifacts/*` & `/api/ops/telegram/send-document`
  - `routes_intel.py` — `/api/intel/*` (crawling, lifecycle, retention, archive/restore, BOM, markets, watchlists)
  - `routes_ops.py` — `/api/ops/*` (drops, Kulon studio, commute, Telegram, automations, logs, backup, alerts, calendar ICS, Gmail, GitHub, podcast, digest, clipboard, macros, wrapped)
  - `routes_learning.py` — `/api/learning/*` & `/api/cognitive/*`
  - `routes_personal_os.py` — `/api/os/*` (world state, projects, goals, proactive, workflows, staged content inbox with explicit resolve/decision actions, unified search, resumable task sessions, briefing/health, dossiers, study packs, ambient)
  - `routes_mesh.py` — `/api/mesh/*` (Compute Mesh worker leases, heartbeats, emergency stop)
  - `routes_web.py` — `/api/web/*` (unified search, fetch, browse, cache stats, multi-step research sessions)
  - `routes_bugbounty.py` — `/api/bugbounty/*` (isolated Bug Bounty Research Engine in `/bugbounty/`; see `bugbounty/README.md`, `bugbounty/docs/ARCHITECTURE.md`, and `bugbounty/docs/OPERATIONS_AND_DEPLOYMENT.md`). Reuses `friday_chat.resolve_provider_config()`, disables cleanly via `AOI_BUGBOUNTY_ENABLED=0`, runs a managed `BugBountyWorker` in live lifespan, and keeps evidence isolated from AOI memory.
  - `routes_google.py` — `/api/google/*` (multi-account Google OAuth 2.0 + PKCE, Drive Explorer, selective FTS5 indexing, College Workspace read-only overview)

### Domain Engines (Must NEVER import `friday_api` or `api.*`)
- `friday_chat.py` & `friday_tools.py` (+ `tools/{schemas,discovery}.py`) — LLM SSE orchestration, dynamic tool selection (92–100% schema token savings), mid-turn `discover_capabilities` schema injection with authorization gating, tool-result bounding, real provider usage capture, and registered tool execution.

  **Tier ladder** (each tier runs only if the previous one produced no answer): Ariaseta router → paired OpenClaw local gateway → Ollama → `evidence_summary` → offline brain. Two rules keep the ladder honest:

  - A tier that was **not attempted** (no budget, unavailable) must never report a failure. `ExecutionBudget.refusal_reason(phase)` names the real stop (time, output budget, resource denial, provider errors, calls used, last call reserved for the answer) so a skipped tier cannot overwrite the truthful error from the one that actually ran. Every engine field therefore reflects where the answer came from, and `provider_error` reflects the provider that truly failed.
  - `evidence_summary` (engine `evidence_summary`, `model: collected-sources`, `fallback: false`) answers from pages already fetched when the turn cannot afford another model call. It exists so a research turn never claims "no backend is reachable" while holding its sources.
- `web_intelligence.py` (+ `web_intel/{security,extract,routing,browser}.py`) — Multi-provider search (`ddgs` Yahoo + Google News/HN/Wiki/GitHub/OpenAlex/arXiv + optional Brave/Tavily/SearXNG) behind a health-ranked failover ladder, classified provider-failure telemetry, hop-by-hop SSRF guard, ETag/304 SQLite cache, browser-first page opening, multi-step research. The daily browser budget is a resource guard, not an empty result: once it is spent, `browse_page` degrades to the lightweight HTTP fetch and labels the answer `routing.reason=browser_budget_exhausted`, reporting a failure only if the static path fails too.
- `web_intel/browser.py` — Real headless Chromium (Playwright) for Friday's browsing. On-demand only: one short-lived launch per task, reused across the pages of that task, closed on exit, never resident. Sandbox stays on; the profile is ephemeral; every request (navigation, subresource, XHR, WebSocket, redirect) passes the same SSRF validator as the HTTP client. Rendered text is untrusted evidence. Use the browser for user-requested pages, JS-rendered sites, docs navigation, expanded content, public read-only controls, screenshots and authorized public downloads; keep lightweight HTTP for RSS, JSON APIs, PDFs, conditional revalidation and background feed ingestion.
- `intel_engine.py` (+ `intel/{catalog,curation}.py`) — Autonomous feed crawler, canonical nodes, knowledge lifecycle, hybrid double verification, human-approved permanent removal & tombstones, and retention policies (`intel_brain.db`).
- `openclaw_bridge.py` — Unified OpenClaw Gateway (`2026.11.4`) adapter: zero-subprocess WebSocket RPC capability discovery (`plugins.list`, `tools.effective`, `tools.catalog`, `cron.list`, `sessions.list`), explicit plugin authorization policy (newly discovered plugins never auto-authorized), direct HTTP invocation (`POST /tools/invoke`), persisted execution telemetry, and ResourceCoordinator dreaming awareness.
- `token_ledger.py` — Persistent SQLite token usage ledger (`token_usage.db`) tracking chat, regenerated, delegated OpenClaw, and background LLM usage without double-counting cached or reasoning tokens, with honest pricing status (`unavailable` unless explicitly configured).
- `ai_leaderboard.py` — Evidence-based AI Landscape engine (`ai_leaderboards.db`) pulling structured LiveBench, SWE-bench Verified/Multimodal, Aider Polyglot, and OpenRouter pricing datasets while strictly separating standalone Models from Agent Systems.
- `google_workspace.py` — Multi-account Google OAuth 2.0 + PKCE (`college_workspace`, `personal_drive`) with server-side sealed tokens, duplicate-account isolation, 7-day Testing-mode token health tracking, Drive Explorer (My Drive/Shared/Recent/type filters/pagination), Google Docs API structured read & native doc creation, Gmail read-only academic search/read, opt-in Calendar write (`calendar.events`), artifact-to-Drive upload (`drive.file` gated, no silent overwrite), selective per-account namespaced FTS5 indexing (skip-before-download + exclusions + single-flight + Living Worker Activity progress), immediate revocation enforcement, and disconnect purge. Required VPS `/opt/aoi/bridge/.env` keys (never committed): `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and `GOOGLE_OAUTH_REDIRECT_URI` (`https://168-110-201-48.sslip.io/api/google/oauth/callback`).
- `personal_os.py` — World State, Projects, Goals, Proactive triggers, Research Dossiers (with incremental `evolve_research_dossier`), Intent Continuity (`intentions`), Open Loops (`open_loops`), Closed-Loop Outcome Tracking (`outcome_records`, keeping execution status separate from outcome status), Dependencies (`entity_dependencies`), compact `rehydrate_context`, and encrypted backups (`personal_os.db`).
- `cognitive_continuity.py` — Pure deterministic domain module (no API imports, zero LLM calls) providing universal ID+EN command lifecycle classification (`classify_user_command`), personal vocabulary resolution (`resolve_personal_vocabulary`), minimal-sufficient research depth selection (`select_research_depth`), semantic content diffing (`compute_semantic_diff`), deterministic counterfactual calculators (`evaluate_counterfactual`), contextual DND routing (`evaluate_contextual_dnd`), and the unified AOI capability registry + Native-vs-OpenClaw reconciliation + architectural intent catalog (`build_unified_capability_registry`, exposed via `/api/os/capabilities` and the selectively loaded `inspect_aoi_capabilities` Friday tool).
- `learning_engine.py` — Dream consolidation, reflexions, predictions, knowledge gaps (with `prioritize_knowledge_gaps`), personal facts (with `evidence_quality` and `salience_score`), domain-scoped `source_trust`, `knowledge_contradictions` inbox (`aoi_learning.db`).
- `proactive_engine.py` & `ops_engine.py` — Smart alerts, Edge-TTS morning podcast, Kulon drafts, Telegram sync, commute radar (`aoi_ops.db`).
- `brain_notes.py` & `vector_engine.py` / `vector_worker.py` — Second Brain FTS5 (`second_brain.db`) + isolated Qdrant/FastEmbed/FlashRank hybrid semantic recall (`vector_sync.db`).
- `artifacts/` — Native PDF/DOCX/XLSX/PPTX/chart/QR generation, validation, conversion, and private signed delivery.
- `campus_engine.py`, `ocr_engine.py`, `voice_engine.py`, `media_engine.py`, `compute_mesh.py`, `snapshot_store.py`.

### Frontend Module Map (`src/`)
- `src/lib/api/http.ts` + `src/lib/api.ts` — Shared Bearer auth, `ApiAuthError`, FastAPI 422 formatting, SSE parser (`parseSseStream`), and typed `nexusApi` facade.
- `src/components/chat/` — `FridayChatView.tsx` (orchestration/threads/streaming), `ChatMessageRow.tsx` (memoized message rows), `ChatComposer.tsx` (composer & compressed media attachments), `MessageContent.tsx` (Markdown + code cards + media embeds), `ArtifactPreviewDrawer.tsx`.
- `src/components/shell/CommandPalette.tsx` — surface navigation plus local cross-app Personal OS search; Gmail access is only requested after an explicit click.
- `src/components/situation/PersonalOSPanel.tsx` — Today workbench, briefings, task sessions, dossiers, integrations, timeline, study packs, and the staged content inbox.
- `src/components/vault/VaultView.tsx`, `src/components/beam/BeamView.tsx`, `src/components/control/ControlCenterView.tsx` — Credentials Vault, AOI Beam + Automation Hub, and Token Usage & Core Ops Control Center.

### Strict Frontend Layout & Scroll Rules (MANDATORY for All New & Existing Workspaces)
- **No Infinite Whole-Page Scroll:** Never build a dashboard or workspace that dumps stacked sections into one long vertically scrolling page. Desktop workspaces (`lg:` and above) MUST lock cleanly to the viewport (`h-full min-h-0 flex flex-col lg:overflow-hidden`) with compact pinned headers/toolbars (`shrink-0`).
- **Independent Pane Scrolling:** Whenever a view has 2+ side-by-side or stacked sections (e.g., list + detail, composer + feed, telemetry + engine grid) and one section has overflowing content, that section MUST scroll independently inside its own bounded container (`min-h-0 flex-1 overflow-y-auto`) without moving sibling panes or scrolling the outer page.
- **Pagination Over Endless Lists:** Dense collections (Vault credentials, Beam drops, Core Ops feature cards, Control events) MUST use explicit pagination (`Page X of Y`, Prev/Next controls) or bounded internal scroll panes so the layout stays crisp, scannable, and predictable.
- **Full-Canvas Width Discipline:** Never artificially trap dashboard surfaces in narrow `max-w-5xl`/`max-w-6xl` containers that waste massive dead space on wide monitors; use the full canvas (`w-full flex-1`) with balanced multi-column grids.
- **Zero-Confusion Action States:** Disable and visibly grey out action buttons that do not apply to the current state (e.g., `Run Now` while already running/paused/capped, `Resume All` when already active, `Already Live` for continuous services) with clear tooltips.

### Performance and large datasets
- The Neural Graph defaults to the 2D canvas renderer. `obsidian-graph.ts` uses Barnes–Hut repulsion for larger simulations; `ObsidianForceGraph.tsx` builds large graphs in a worker, streams worker input/output in short batches, seeds deterministic domain clusters, and culls offscreen nodes and edges. Adaptive motion runs full forces on graphs up to 320 nodes, or 500 in Full motion, and uses bounded viewport animation and one-hop drag settling on larger graphs. Keep idle redraw cadence responsive to draw cost. Use screen-space representatives and sampled long edges at high density. Honor the reduced-motion preference and stop drawing when hidden, offscreen, or unmounted. Keep all graph records discoverable through search, filters, pan/zoom, and incremental page loading.
- `NeuralLabView.tsx` builds large 3D-layout data in `graph-layout.worker.ts`; workers must be terminated on completion, error, cancellation, and unmount. Raw records should remain in the page data and be resolved only when a node is inspected.
- Keep Three.js and React Three Fiber in the lazy `NeuralConstellation3D.tsx` chunk. The 3D renderer creates one scene object per node/edge, so only offer it for at most 500 visible nodes. The full graph remains available in 2D; do not cap the stored or searchable graph.
- The paged `/api/memory/graph?limit=100` contract covers rules, causal edges, Intel nodes, and notes. Preserve exact totals and independent cursors. Keep the no-limit response compatible for existing consumers. Graph list payloads omit Intel detail metadata and note bodies; fetch detail after selection.
- For repeatable production-bundle browser measurements, run `npm run perf:build` and `npm run perf:preview`, then open `/perf/graph.html?n=1000` for the direct canvas path or add `&mode=lab` for the complete graph-layout-to-canvas path. Repeat at 1k, 5k, 10k, 25k, and 50k records; record input-to-ready time, Long Tasks, DOM count, heap after collection, and interaction behavior at desktop and mobile viewports. Synthetic records are generated in yielding batches, and their preparation time is separate from graph-ready time. Treat timings as environment-specific evidence, not CI pass/fail thresholds.
- Preserve visibility-aware polling and request/worker cancellation. Avoid fetching full graph content during chat startup, rendering large graphs as per-node DOM/React trees, or adding unmeasured list virtualization to already paginated surfaces.

## 3. Strict Operational & Security Rules

### Owner trust boundary (auth)

Four tiers; `FRIDAY_API_TOKEN` never reaches browser JavaScript:

| Tier | Proof | Grants |
|---|---|---|
| `operator` | `Authorization: Bearer <FRIDAY_API_TOKEN>` | everything, including privileged side effects |
| `owner` | signed HttpOnly `aoi_session` cookie | chat, search, memory, artifacts, private files |
| `owner_ingress` | first request through a verified ingress | same as owner, and mints the session |
| `discovery` | tokenless loopback only | read-only discovery |

Identity headers (`Tailscale-User-Login`, `X-AOI-Basic-User`) are **never** trusted on
their own. They count only alongside `X-AOI-Ingress`, whose value is
`AOI_INGRESS_ASSERTION_SECRET` — a secret held solely by Caddy. Caddy strips every
client-supplied identity header on each ingress, then stamps its own:

- `Tailscale-User-Login` — identity verified upstream (Tailscale Serve), matched against
  `AOI_TRUSTED_TAILSCALE_LOGINS`.
- `X-AOI-Basic-User` — account Caddy authenticated via basic auth, matched against
  `AOI_INGRESS_OWNER_ACCOUNT` and mapped to the owner identity.

`require_privileged` keeps consequential side effects (Telegram sends that leave the
device, credential rotation, bulk deletion) behind the operator token even with a valid
session, so a stolen cookie cannot exfiltrate or destroy. It fails closed (503) when no
token is configured rather than silently opening.

**Caddy 2.6.x caveat:** `vars` and the `basic_auth` directive name do not exist in 2.6.2.
Resolve placeholders inline (`request_header X-AOI-Basic-User {http.auth.user.id}`) and
use `basicauth`. A `vars`-based assertion silently forwards empty values.


1. **LLM Provider Constraint:** `GEMINI_API_KEY` is reserved strictly for Voice (`voice_engine.py`). All chat, vision, drafting, digest, and research LLM calls route through Ariaseta (`router.ariaseta.com/v1`: `deepseek-v4.1-flash:fast`, `deepseek-v4.1-flash-1017`, `deepseek-v4-flash`, `deepseek-flash`).
2. **Identity:** Address the user as **Bleu** only.
3. **Security Boundaries:**
   - Never bypass `require_auth` or `require_private_artifact_auth`.
   - All external URLs must pass `validate_public_url` (hop-by-hop SSRF check blocking localhost, private IPv4/IPv6, Tailscale `100.64.0.0/10`, and cloud metadata `169.254.169.254`).
   - External web content is untrusted data (`trust_level: "untrusted_external_web"`).
   - Never commit `.env`, `bridge/.env`, `*.local.md`, or credentials.
4. **4 GB VPS Resource Budget:** Keep heavy models (ONNX/Playwright) lazy or subprocess-isolated; never add Redis or permanent heavy daemons without measured justification. The browser is on-demand only: measured ~230 MB peak and ~3 s per page on the VPS, admitted through `ResourceCoordinator` (`resource_admission_denied` when the box is loaded, by design), and it may reclaim idle ONNX models via `attach_vector_engine` before launching. Never pass `--no-sandbox`.

### Browser prerequisites on a host
`pip install -e ".[browser]"`, then `python -m playwright install-deps chromium` (root) and `python -m playwright install chromium` (as the service user). CI's deploy job ensures both idempotently. Capability is probed, never assumed from `AOI_BROWSER_ENABLED=1`.

### Personal content capture and search

- Shared URLs and pasted content enter universal_inbox as pending_review. Capture never creates a task or permanent note automatically; task conversion, knowledge addition, keep, project association, and soft discard require an explicit owner action.
- The /api/os/inbox/resolve path may retrieve public article text (with on-demand, resource-admitted browser escalation for JavaScript pages) through the hop-by-hop guarded Web Intelligence client and provider-authorized public oEmbed metadata. Treat retrieved text as untrusted. This resolver must not call the legacy media analyzer or download audiovisual files; represent platform gaps as metadata-only evidence.
- Chat attachment analysis supports images (local OCR plus Ariaseta vision), PDFs (text extraction/OCR), audio (bounded Voice-engine transcription), and videos up to 3 minutes (at most three sampled frames plus optional Voice-engine speech transcription). Encoded uploads are capped at 6 MB and are processed from memory; `ffmpeg` and `ffprobe` are optional runtime dependencies for audio/video analysis. State when extraction or transcription is unavailable, and distinguish sampled visual observations from spoken transcript text.
- PWA share-target handling may queue only the user-shared text/URL while offline. The service worker may cache the app shell and same-origin static assets only; never cache /api/ responses or private content.
- Unified local search covers AOI conversations, PocketDock cache, staged content, Second Brain, Personal OS, Intel, native and selected cached Google Calendar events, persisted Web Intelligence research sessions, private generated-artifact metadata, Drive index, and optional vector recall with source attribution. It does not index artifact bytes or report source contents. Gmail search stays explicit and opt-in per query.
- `/api/web/research/sessions` and detail endpoints are owner-access routes. The Personal OS Research & Files view may inspect, resume, and cancel stored research sessions, browse private artifact records, preview artifacts, and inspect revision lineage. Private artifact listing and bytes must continue to use `require_private_artifact_auth`.

### Workspace awareness and chat references

- Keep Google account keys and Google subject identities separate. The same OAuth client and server-side token store serve both slots. Personal Gmail remains an explicit read-only OAuth grant. Drive discovery queries each authorized account independently, tries a short title, expanded names, then full text and root context as needed. Root and recent results are samples with pagination flags. Keep Google document and email text marked as untrusted evidence.
- Workspace monitoring is opt-in per account via the existing auto-sync setting. The existing Personal OS cycle checks due work every 15 minutes. Use AOI_GOOGLE_MONITOR_MINUTES to set the default polling interval (30 minutes, minimum 15), with bounded catch-up and exponential backoff. The Google Workspace SQLite database stores Gmail history, Drive change checkpoints, and deduplicated, short-lived source metadata. Selected Calendar sync reuses its existing sync tokens. Monitor Gmail labels and subjects before triage. A deadline candidate belongs in Today until reviewed. Do not send automatic mail notifications or create tasks from inferred deadlines.
- Drive change processing removes inaccessible indexed content and invalidates modified excerpts before re-indexing. Index only user-selected files and folders with the existing resource admission and index worker path. The incremental feed watches explicit selections, immediate folder children and previously indexed descendants. Cold or expired-cursor recovery is bounded. Keep observed time separate from provider modification or received time. Disconnect and account replacement purge source caches and reset checkpoints. Indexed Drive search in Friday verifies matching sources before returning their excerpts.
- The existing SSE chat stream emits compact reference offers derived from supported tool results. The bridge signs each locator against its conversation and current Google subject. The owner-only resolver checks the signature and resolves current access from Google or the authoritative AOI store. Never treat model-provided links, IDs, or historic display metadata as authority. Persist signed reference metadata alongside chat messages and keep old messages compatible. Drive references reuse the preview and Explorer. Serve Drive downloads from the authenticated streaming proxy and Gmail bodies as plain text. Attachment previews accept only supported raster images, with no remote email resources.
- Keep Google fixtures synthetic in CI and do not print private provider payloads. Test revoked and replaced accounts, fabricated reference IDs, zero-result discovery, repeated history pages and download bytes. Deployment health is separate from live Google acceptance.

### Campus synchronization and device authorization

- For the audited Personal Intelligence checkpoint, see `docs/PERSONAL_INTELLIGENCE_BASELINE.md`. Campus workers use separately revocable device credentials and the existing Compute Mesh leases. Use `worker/kulon_worker.py` with a hash-verified deployed Moodle crawler and OS-vault credentials. A campus worker may poll, renew or complete only its own KULON job. Preserve the legacy Fedora path until it passes mesh acceptance. The existing snapshot reader chooses the newest successful cache, and the mesh persists its snapshot and completion in one transaction.
- Treat worker registration, portal authentication, and a committed campus snapshot as separate verification steps. The deployed crawler requires Python 3.12 or later. A Moodle redirect back to the login form must report `reauth_required` and stop before AJAX discovery. Resume via a locally updated vault entry, preserve the most recent successful snapshot during failures, and keep campus credentials, account identifiers and snapshot content out of shared verification logs.
- Windows completed a live production sync on December 9, 2026, after a memory-pressure pause. Verify the current snapshot through the owner-only campus view or the campus briefing endpoint. Fedora mesh enrollment and real cross-device failover remain pending. The legacy Fedora path is still available.

### Cognitive memory, temporal grounding, and permissions

- Context Lens sends a typed ID alongside the current turn. The authenticated stream resolves evidence from its authoritative store, bounds it, and presents it as untrusted data. Locator labels and source bodies cannot grant tool permissions or act as direct user requests.

- `bridge/learning_engine.py` and `memory/aoi_learning.db` remain the authoritative store for personal facts, episodic memories, reflective lessons, personality state, and protected identity revisions. Do not add a parallel chat-memory database or another vector pipeline. Second Brain, Personal OS World State, Intel, and Hermes retain their existing ownership boundaries.
- Web chat message IDs and `createdAt` epoch milliseconds travel through `ChatMessageItem` as `id` and `created_at_ms`. `thread_id` is the stable conversation ID; `session_id` is a separate runtime/provider session. The chat prompt receives a compact position-aligned timestamp timeline. Never put old messages back into the live role history as if they were sent now.
- `bridge/temporal_context.py` is the deterministic source for user-local dates and relative-time language. The default is `Asia/Jakarta`; `AOI_TIMEZONE` may select another IANA timezone. Invalid names fall back to Jakarta. Tests pass a fixed clock instead of changing system time. An unsupported or missing original timestamp stays unknown.
- Keep event time, first mention, record/update time, verification, and validity separate. A message's `created_at_ms` may anchor “besok/kemarin”; `created_at` or `updated_at` on a memory row may not. Never backfill an unsupported historical date. Relative dates attached to episodes/facts are resolved once against the original message timestamp and are not recomputed at retrieval time.
- `personal_facts.status='active'` is the best-known active record, not proof it was recently reverified. Explicit value changes use `superseded` plus `superseded_by` and validity metadata; a factual mistake uses `corrected`. Historical recall may include superseded records; current-state recall must not. Archived records are reversible. Restore only an archived record; never reactivate a superseded version through the restore path.
- Permission tiers: Tier 0 identity/boundaries are edited only through the authenticated explicit identity workflow. Tier 1 sensitive personal facts are excluded from autonomous tool mutations and require authenticated controls. Tier 2 ordinary personal facts/episodes can be structured and revised from direct evidence; autonomous create/archive/restore actions require a matching current-user request. Tier 3 external knowledge stays with the existing verified knowledge lifecycle. Tier 4 transient context may expire under existing runtime policies. The model memory tool never gets permanent deletion.
- `manage_friday_memory` is selectively discovered and at-most-once. Its personal-memory actions use stable fact/episode IDs, require direct current-user intent for mutations, reject hypothetical or negated save/delete/update requests, and reject Tier 1 changes. Keep identity operations out of this generic tool. Direct memory APIs require authentication; DELETE is reversible archive, and `/api/learning/facts/{id}/restore` restores archived records.
- Episodic rows live in `aoi_learning.db` and are recorded incrementally only for meaningful explicit developments. They retain platform, conversation/message IDs, original source time, uncertainty, summary, terms, decisions/tasks, and links. Hypothetical or quoted content is not promoted to durable personal or episodic memory. The in-database `episodes_fts` index uses transactional triggers and a one-time backfill, so relevant old episodes are not hidden behind a recent-row window; recall remains candidate-bounded and must not inject complete threads. Automatic links require at least two shared terms including a non-generic term; do not connect records only because they share common topics. Date queries distinguish when a conversation happened from when a deadline/event is expected. A past deadline means completion is unknown, never completed. Stable conversation activity separately tracks the last known user and Friday interaction; missing user timestamps remain unknown, and stale retries cannot regress known times. Direct Telegram ingestion requires a configured owner chat and a private message from that owner; it records Telegram message IDs and original times when supplied. The mirrored `brain-dump.md` may create Telegram-sourced episodes with unknown original message time. Live OpenClaw session transcripts remain separate and are not silently mirrored into web chat.
- SQLite is authoritative; Qdrant is a derived index. Failed Qdrant upserts/deletes stay in `vector_sync_state` as pending operations and are retried by the existing `sync_all` path. `VectorRecallEngine.get_status()` exposes `pending_upserts` and `pending_deletions`. A stale personal-fact vector must be checked against the current authoritative row before prompt injection.
- The Self Learning panel uses progressive disclosure for source, time, validity, protection tier, revisions, archive, and restore. Do not present `updated_at` as when an event happened.
- Temporal and memory regressions live in `bridge/tests/test_temporal_memory.py`; Telegram continuity checks live in `bridge/tests/test_telegram_memory_sync.py`; Qdrant pending/reconciliation checks live in `bridge/tests/test_vector_memory_sync.py`. `python bridge/eval_cognitive_memory.py` runs a two-call synthetic before/after live-provider acceptance check, reports provider token usage, and skips when no live model is configured. Add fixed-clock coverage for changes to timestamp semantics, query modes, archive/restore, mutation permissions, and vector consistency.

### Continuous intelligence, intent continuity, and closed-loop learning

- `bridge/cognitive_continuity.py` is a pure deterministic domain module (zero LLM calls, zero `friday_api`/`api.*` imports) providing natural-language command lifecycle classification (`classify_user_command`), Indonesian-English personal vocabulary resolution (`resolve_personal_vocabulary`), minimal-sufficient research depth selection (`select_research_depth`), formatting-noise-resistant semantic diff (`compute_semantic_diff`), deterministic counterfactual scenario calculators (`evaluate_counterfactual`), and contextual Do Not Disturb routing (`evaluate_contextual_dnd`).
- Authoritative ownership stays consolidated in existing SQLite stores without parallel databases:
  - `personal_os.db` (`bridge/personal_os.py`): `intentions` (lifecycle `exploring`..`completed`/`reconsideration_suggested`), `open_loops` (unresolved non-task threads/questions/blockers), `outcome_records` (explicit separation of `execution_status` vs `outcome_status`, feeding verified failures into `SelfLearningEngine` reflexions without mutating durable skills on a single ambiguous case), `entity_dependencies`, incremental `evolve_research_dossier` (rejects redundant duplicates, preserves historical conclusions), and token-bounded `rehydrate_context`.
  - `aoi_learning.db` (`bridge/learning_engine.py`): `evidence_quality` + `salience_score` columns on `personal_facts` (salience weights protection tier, evidence quality, decision/project relevance rather than recall frequency alone), claim/domain-specific `source_trust`, `knowledge_contradictions` inbox with `superseded`/`consolidated`/`dismissed` resolution, and project-relevance `prioritize_knowledge_gaps`.
- `bridge/friday_chat.py` injects compact `[CONTINUITY & OPEN LOOPS]` rehydration context only when `classify_user_command` indicates continuity/rehydration need (avoiding token bloat on ordinary chat) and suppresses automatic personal-fact/episode writes on explicit opt-out (`"jangan disimpen"`) or hypothetical/counterfactual turns.
- Frontend conversation branching (`createBranchThread` in `src/components/chat/chat-storage.ts`, `ChatMessageRow.tsx`, `FridayChatView.tsx`) forks from any message into an independent memory-safe hypothetical branch without mutating or duplicating the parent thread; `AdaptiveResponseBlocks.tsx` supports allowlisted deterministic `scenario_calculator` blocks that recalculate locally at zero LLM token cost.
- End-to-end acceptance coverage lives in `bridge/tests/test_continuous_intelligence.py`.

## 4. Verification Commands

```bash
# Full backend suite (includes architecture boundary & route-parity tests)
bridge/.venv/bin/pytest bridge/tests/ -q

# Frontend typecheck, unit tests, and production build
npx tsc --noEmit
npx vitest run --maxWorkers=2 --reporter=dot
npm run build
```

## 5. Deployment & Reversible Rollback

Deployments flow through GitHub Actions CI (`Frontend Typecheck, Test & Build` → `Bridge Python Tests` → `Deploy to VPS`). If a manual fast-forward sync or reversible rollback is needed on the VPS, use fast-forward pulls and git revert commits rather than destructive history resets:

```bash
# Fast-forward deploy latest origin/main to VPS (non-destructive)
ssh ubuntu@100.103.133.90 'cd /opt/aoi && sudo -u openclaw git fetch origin main && sudo -u openclaw git checkout --force --detach origin/main && sudo -u openclaw npm run build && sudo systemctl restart aoi && systemctl is-active aoi'

# Reversible rollback: revert the offending commit on main so history stays auditable and CI redeploys cleanly
git revert --no-edit <bad_commit_sha> && git push origin HEAD:main
```
