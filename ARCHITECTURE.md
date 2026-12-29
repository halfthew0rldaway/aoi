# AOI & Friday — System Architecture (`ARCHITECTURE.md`)

Authoritative structural reference for the **AOI Personal OS** and **Friday Desktop / Web Assistant** monorepo.

---

## 1. Authoritative Ownership Boundaries

Every subsystem owns a single responsibility. Never add parallel orchestrators, duplicate task engines, or shadow databases.

| Authority | Location | Owns |
|---|---|---|
| **AOI Intelligence & Personal OS** | `bridge/learning_engine.py`, `bridge/personal_os.py`, `bridge/unified_pos.py`, `bridge/reminder_service.py`, `bridge/brain_notes.py` | Long-term memory, personal facts, episodes, reminders, projects/goals, Second Brain, semantic recall |
| **Authoritative Conversation & Task Coordinator** | `bridge/conversation_coordinator.py` (+ `conversation_models.py`, `conversation_planning.py`) | Single conversation state, intent interpretation, multi-step task plans, device-affinity routing, cross-surface event stream (`/api/conversation/events`) |
| **Friday LLM & Tool Orchestration** | `bridge/friday_chat.py` (+ `chat_attachments.py`, `chat_execution.py`, `friday_tools.py`, `tools/`) | SSE streaming responses, Ariaseta/OpenClaw/Ollama tier ladder, selective tool discovery, attachment OCR/vision/audio/video pipeline |
| **Voice & Speech Subsystem** | `bridge/voice_resource_manager.py`, `bridge/speech_composer.py`, `bridge/deepgram_voice.py`, `bridge/voice_engine.py`, `integrations/miniskydive/voice/daemon.py` | Wake-word/clap/VAD capture daemon, streaming STT (Deepgram Nova-3 / local faster-whisper), speech composition, TTS quota/cache/playback coordination |
| **Hybrid Computer Use & Desktop Execution** | `bridge/desktop_execution.py`, `bridge/hybrid_computer_use.py`, `bridge/device_routing.py`, `bridge/capability_registry.py` | Device-aware execution routing (originating Windows PC vs explicit remote Fedora), Observe/Assist/Direct-Control safety, OCR/UIA/Playwright grounding |
| **Friday Desktop Native Runtime** | `friday-desktop/src-tauri/src/` (Rust / Tauri v2) | Win32 Notch & Mascot windows, `DesktopVisionService` capture, UIA/window automation, GSMTC media control, network/system health, pooled AOI/SSE HTTP client |
| **Friday Desktop UI** | `friday-desktop/src/` (React + TypeScript) | Dynamic Island Notch (`IslandSurface.tsx`), Voice Stage (`VoiceNotchStage.tsx` + `voiceStageViewModel.ts`), `FridayVoiceController` (`voiceController.ts`), Live Desktop Workspace, Mascot, Settings |
| **AOI Web Application** | `src/` (React + TypeScript + Vite) | Full-screen command console (`FridayChatView`), Situation Room / Personal OS, Intel Feed, Neural Lab (2D/3D graph), Vault, Beam, Control Center |
| **Bug Bounty Research Engine (Isolated)** | `bugbounty/` + `bridge/api/routes_bugbounty.py` | Isolated evidence & workflow engine (`AOI_BUGBOUNTY_ENABLED`), strictly separated from personal AOI memory |
| **Mesh & Campus Workers** | `worker/aoi_worker.py`, `worker/kulon_worker.py`, `bridge/compute_mesh.py` | Revocable device leases for cross-device Compute Mesh jobs and KULON Moodle sync |

---

## 2. Repository Directory Layout

```text
.
├── ARCHITECTURE.md          # This structural guide
├── AGENTS.md                # Agent operating rules, security boundaries, and domain conventions
├── src/                     # AOI Web SPA (React 19 + TS + Vite)
│   ├── components/          # Feature-grouped views: chat/, situation/, intel/, neural/, vault/, beam/, control/, character/, filters/, media/, shell/, ui/
│   ├── hooks/               # Shared React hooks (useConversationSync, useReminderSync, useFridayVoice, ...)
│   ├── lib/                 # Shared transport (api/http.ts, api.ts, livingApi.ts), env.ts, graph/cache/utility helpers
│   └── types/               # Shared Web TypeScript contracts
├── bridge/                  # AOI Python 3.11+ FastAPI Backend
│   ├── friday_api.py        # Thin app factory (<260 LOC), lifespan, middleware, router mounting
│   ├── api/                 # Transport layer ONLY: context.py, schemas.py, and 21 routes_*.py routers
│   ├── artifacts/           # Document/chart/QR generation & private signed delivery
│   ├── intel/               # Intel feed catalog & curation helpers
│   ├── tools/               # Dynamic tool schemas & mid-turn discovery
│   ├── web_intel/           # SSRF guard, extraction, routing, Playwright browser, weather/location resolution
│   ├── tests/               # Pytest suite (including test_architecture_boundaries.py)
│   └── *.py                 # Domain engines (must NEVER import friday_api or api.*)
├── friday-desktop/          # Native Windows Companion (Tauri v2 + React + Rust)
│   ├── src/                 # Surfaces (IslandSurface, SettingsSurface, MascotSurface, DesktopWorkspaceSurface), components/, lib/, types.ts
│   └── src-tauri/src/       # Rust native modules (lib.rs entrypoint + 23 cohesive domain modules)
├── integrations/miniskydive/# Local Windows voice daemon (wake-word, clap, VAD, Deepgram/faster-whisper streaming)
├── bugbounty/               # Isolated Bug Bounty research engine & docs
├── worker/                  # Compute Mesh & KULON campus workers
├── scripts/                 # Local dev, build, smoke, and evaluation scripts
├── docs/                    # Architecture baselines, design references, and operations guides
└── memory/                  # Local runtime SQLite stores (untracked; ignored by git)
```

---

## 3. Backend Transport Layer (`bridge/api/` — 21 Routers)

All routers follow `build_router(ctx: AppContext) -> APIRouter` and are mounted in `bridge/friday_api.py`:

| Router | Endpoint Prefix / Domain |
|---|---|
| `routes_core.py` | `/api/health`, `/api/pulse`, telemetry, radar, nodes, memory, brain, vector, OCR, voice STT/TTS |
| `routes_chat.py` | `/api/chat/*` (status, SSE streaming, threads, usage, references) |
| `routes_conversation.py` | `/api/conversation/*` (authoritative coordinator turns, tasks, approvals, SSE event stream) |
| `routes_miniskydive.py` | `/api/voice/miniskydive/*` & `/api/desktop/commands/*` (voice daemon + desktop execution relay) |
| `routes_reminders.py` | `/api/reminders/*` (canonical CRUD, SSE sync stream, undo, missed summary, presentation) |
| `routes_personal_os.py` | `/api/os/*` (world state, projects, goals, inbox, search, sessions, dossiers, capabilities) |
| `routes_living_os.py` | `/api/living/*` (focus sessions, activity city, momentum, forecast, connections, prompts, weekly receipts) |
| `routes_learning.py` | `/api/learning/*` & `/api/cognitive/*` (facts, episodes, contradictions, identity) |
| `routes_intel.py` | `/api/intel/*` (crawling, lifecycle, archive/restore, AI landscape, markets) |
| `routes_web.py` | `/api/web/*` (search, fetch, browse, cache stats, research sessions) |
| `routes_ops.py` | `/api/ops/*` (drops, Kulon, commute, Telegram, alerts, ICS calendar, clipboard, macros) |
| `routes_telegram_intel.py` | `/api/ops/telegram/*` (Telegram interactive intelligence & ingestion) |
| `routes_google.py` | `/api/google/*` (OAuth 2.0 + PKCE, Drive Explorer, Docs, Gmail, Calendar, selective FTS5) |
| `routes_artifacts.py` | `/api/artifacts/*` (generation, capabilities, authenticated private downloads) |
| `routes_vault.py` | `/api/vault/*` (encrypted credentials vault & audit log) |
| `routes_beam.py` | `/api/beam/*` (cross-device file & snippet beam) |
| `routes_hub.py` | `/api/hub/*` (automation hub & watchers) |
| `routes_control.py` | `/api/control/*` (token ledger, freeze/resume controls, core ops overview) |
| `routes_awareness.py` | `/api/awareness/*` (system self-awareness & changelog) |
| `routes_mesh.py` | `/api/mesh/*` (Compute Mesh leases, heartbeats, emergency stop) |
| `routes_bugbounty.py` | `/api/bugbounty/*` (isolated Bug Bounty workflow engine) |

### Architectural Invariants (Enforced by `bridge/tests/test_architecture_boundaries.py`)
1. `bridge/friday_api.py` stays thin (`< 260` lines) — routing logic belongs in `bridge/api/routes_*.py`.
2. Domain engines in `bridge/*.py` MUST NEVER import `friday_api` or `api.*`.
3. `UnifiedPersonalOS` accepts a shared `reminder_service` via dependency injection (`AppContext.reminder_service`) rather than spawning per-request schedulers.
4. `conversation_models.py`, `conversation_planning.py`, `speech_composer.py`, and `chat_attachments.py` separate pure data/planning/media-prep logic from stateful singletons (`ConversationCoordinator`, `VoiceResourceManager`, `friday_chat`).

---

## 4. SQLite Persistence Map (`memory/`)

SQLite is the authoritative local source of truth; Qdrant is strictly a derived vector index.

| Database | Owner Module | Primary Data |
|---|---|---|
| `aoi_learning.db` | `bridge/learning_engine.py` | Personal facts, episodes (+ FTS5), reflexions, contradictions, identity revisions |
| `personal_os.db` | `bridge/personal_os.py` | World state, projects, goals, intentions, open loops, outcomes, dossiers, inbox |
| `reminders.db` | `bridge/reminder_service.py` | Canonical reminders, recurrences, conditional rules, delivery logs, monotonic SSE sequence |
| `aoi_ops.db` | `bridge/ops_engine.py` | Alerts, Kulon snapshots, Telegram state, commute, clipboard, drops |
| `intel_brain.db` | `bridge/intel_engine.py` | Intel articles, canonical nodes, verification records, tombstones |
| `second_brain.db` | `bridge/brain_notes.py` | FTS5 personal notes & knowledge snippets |
| `vector_sync.db` | `bridge/vector_engine.py` | Qdrant synchronization cursor & retry queue |
| `google_workspace.db` | `bridge/google_workspace.py` | Sealed OAuth tokens, Drive FTS5 excerpts, Gmail/Drive checkpoints |
| `token_usage.db` | `bridge/token_ledger.py` | LLM token usage ledger across chat, tools, and background workers |
| `voice_usage.db` | `bridge/voice_usage_ledger.py` | Voice STT/TTS provider usage, latency, and quota accounting |
| `ai_leaderboards.db` | `bridge/ai_leaderboard.py` | Cached AI model/agent benchmark & pricing records |

---

## 5. Desktop Native Architecture (`friday-desktop/`)

- **Rust Backend (`src-tauri/src/`):**
  - `lib.rs`: Tauri app builder, `AppState`, thin `#[tauri::command]` registration, and background supervisor loops.
  - Pooled `OnceLock<reqwest::Client>` instances in `aoi_client.rs`, `weather.rs`, and `lyrics.rs` (separate request-timeout client vs long-lived SSE stream client).
  - Canonical `%APPDATA%\friday-desktop` path helper in `settings::friday_app_data_dir()`.
  - `Cargo.toml` release profile uses `panic = "unwind"` so `std::panic::catch_unwind` crash guards around Win32/UIA/DWM calls function in release builds.
  - Cohesive feature modules: `desktop_vision.rs`, `desktop_automation.rs`, `window_manager.rs`, `win_native.rs`, `local_actions.rs`, `voice_daemon.rs`, `local_stt.rs`, `activity_tracker.rs`, `workspace_monitor.rs`, `network_health.rs`, `device_monitor.rs`, `overlay_controller.rs`, `clipboard.rs`, `shelf_preview.rs`, `weather.rs`, `lyrics.rs`, `quick_capture.rs`, `quick_controls.rs`, `gpu_resource_manager.rs`, `canonical_state.rs`, `app_identity.rs`, `activity_classifier.rs`.
- **Desktop Frontend (`src/`):**
  - `lib/voiceSnapshot.ts` (pure snapshot types & phase derivation) + `lib/voiceTextHelpers.ts` (pure transcript/wake/reply helpers) + `lib/voiceController.ts` (stateful controller).
  - `lib/voiceStageViewModel.ts` (pure stream/task view-model derivation) + `components/VoiceNotchStage.tsx` (JSX presentation).
  - `lib/quickCalc.ts` (pure deterministic calculator/unit converter) + `lib/capabilityRouter.ts` (4-tier local intent router).
  - Shared terminal-task status set exported from `lib/conversationClient.ts` (`TERMINAL_TASK_STATUSES`).

---

## 6. Where New Code Belongs

- **New HTTP endpoint:** Add to the matching `bridge/api/routes_<domain>.py` and schema to `bridge/api/schemas.py`. Keep business logic in the domain engine.
- **New Friday tool:** Register schema in `bridge/tools/schemas.py` / discovery metadata in `bridge/tools/discovery.py` and implementation in `bridge/friday_tools.py` (or dedicated domain engine).
- **New Desktop native capability:** Implement in a focused Rust module under `friday-desktop/src-tauri/src/` and register a thin `#[tauri::command]` wrapper in `lib.rs` + typed wrapper in `friday-desktop/src/lib/bridge.ts`.
- **New Web API call:** Use `requestJson` / `buildHeaders` from `src/lib/api/http.ts` — never write ad-hoc `fetch` + `localStorage` token readers.
- **New tests:** Place Python tests in `bridge/tests/test_<feature>.py`, Web tests in `src/components/<feature>/__tests__/<name>.test.ts(x)`, Desktop tests in `friday-desktop/src/lib/__tests__/<name>.test.ts`, and Rust unit tests inside `#[cfg(test)] mod tests` of the owning `.rs` file.

---

## 7. Local Verification Commands

```powershell
# Backend Python tests (architecture boundaries, voice, desktop, POS, media)
.\.venv\Scripts\python.exe -m pytest bridge/tests/test_architecture_boundaries.py -q

# Desktop Rust unit tests
Set-Location friday-desktop\src-tauri; cargo test --lib

# Desktop Frontend typecheck + Vitest
Set-Location friday-desktop; npx tsc --noEmit; npx vitest run

# Web Frontend typecheck + Vitest + production bundle
npx tsc --noEmit; npx vitest run --maxWorkers=2 --reporter=dot; npm run build
```
