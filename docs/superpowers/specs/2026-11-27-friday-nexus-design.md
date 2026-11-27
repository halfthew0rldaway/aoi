# FRIDAY // NEXUS — Design Specification

**Date:** 2026-11-27  
**Workspace:** `/run/media/bleu/DATA/dev/coba3dsite`  
**Mode:** Operate (Precision Personal Command Surface)  
**Aesthetic:** Monochrome Editorial Instrument — Matte Obsidian (`#09090b`), `1px` architectural hairlines, restrained typography, kinetic point-cloud sculptures, zero neon glow.

---

## 1. Intent & Why

Bleu (`nu` / `bleu` / `wizzy`) operates a distributed personal AI stack (**Friday / OpenClaw**) across four Tailscale nodes:
- **VPS (`100.111.24.88`)**: OpenClaw gateway (`ws://100.111.24.88:18789`), PocketDock Go sync server (`:18880`), `hermes_memory.db` (SQLite FTS5 + `causal_edges`), JSON caches (`campus_cache.json`, `gaming_cache.json`, `github_trending_cache.json`, `friday_mood.json`, `friday_protocol.json`), and 15 Python CLIs (`friday-pulse`, `friday-learn`, `friday-graph`, `friday-council`, `friday-sim`, `friday-sentinel`, `friday-doctor`, `friday-verify`, `friday-protocol`, `kulon`, `gameradar`, `ghradar`, etc.).
- **Fedora Laptop (`100.88.133.115`)**: Local engineering workstation with synced snapshot at `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite`.
- **Windows Desktop (`DESKTOP-8M96RAT`, `100.109.154.23`)**: Controlled remotely via Friday's `windows-pc` skill.
- **Android Phone (`infinix-hot-60-pro`)**: Mobile Tailscale peer & PocketDock client.

All of Friday's intelligence currently lives in terminal CLIs and Telegram messages. **FRIDAY // NEXUS** unifies three functional surfaces—**Situation HUD**, **3D Neural Memory & What-If Lab**, and **Council War Room**—into one cohesive, gallery-grade React web application served over Tailscale (`http://100.111.24.88:18890`), with a local snapshot fallback so it runs immediately on the laptop even before the VPS bridge is deployed.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- Unify **Situation & Tailnet Telemetry**, **3D Knowledge Graph & `friday-sim` Domino Simulator**, and **`friday-council` Multi-Brain War Room** in one single-page workspace with zero full-page reloads.
- Integrate the user's two 21st.dev React components into `src/components/ui` (`shadcn` + Tailwind CSS + TypeScript structure):
  - `TreeNav` (`@/components/ui/tree-nav`) as the persistent left navigation & node/knowledge/skill spine.
  - `ThinkingOrb` (`@/components/ui/thinking-orb`) with all 9 monochrome geometric point-cloud/canvas variants (`orbits`, `globe`, `rubik`, `wave`, `web`, `braid`, `ribbon`, `ring`, `morph`) serving as live subsystem status and AI-brain telemetry sculptures.
- Provide a real, functional **FastAPI Tailscale bridge** (`bridge/friday_api.py`) that wraps live VPS state, serves the built Vite `dist/` SPA from the same origin (`:18890`), and streams `friday-council` and `friday-sim` events via SSE — **plus** an automatic **Local Snapshot Dev Middleware** reading `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite` so everything renders real personal data out-of-the-box.

### Non-Goals
- Rebuilding OpenClaw's Telegram chat client or interactive terminal shell.
- Multi-user authentication, public internet hosting, or SaaS billing (strictly single-owner Tailscale + localhost).
- Full UNDIRA Moodle browser replacement (`kulon` stays the CLI engine; NEXUS surfaces its cached status/tasks cleanly).

### Anti-Goals (Hard Rejections)
- **No "cringe" sci-fi / cyberpunk / AI slop**: no neon cyan/magenta glow, no purple-to-blue gradients, no heavy glassmorphism blur stacks, no fake "99.8% neural sync" metrics, no animated corner brackets, no decorative pulsing dots.
- **No static dead mockups**: every stat, rule, causal edge, skill, and node shown in the UI comes from real `friday-suite` SQLite/JSON files or live VPS bridge responses (with clearly labeled preview fallback only when live LLM endpoints are offline in Snapshot Mode).

---

## 3. Architectural Approaches Considered

1. **Approach 1 (Selected): Vite + React + TypeScript + Tailwind + `shadcn` structure + `motion` + Three.js/R3F + Single-Origin FastAPI Bridge (`bridge/friday_api.py`) with Local Snapshot Mode**
   - *Why:* OpenClaw's `:18789` is a WebSocket agent gateway, not a structured REST API for `hermes_memory.db` or JSON caches. Meanwhile, Friday's Python CLIs already support `--json` structured outputs. A single-file FastAPI server on the VPS (`100.111.24.88:18890`, Tailscale-only) serves both `/api/*` and the built Vite `dist/` bundle (eliminating CORS/mixed-content issues on phone/PC/laptop), while a Vite dev middleware reads `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite` locally when developing.
   - *Trade-off:* Requires implementing the internal `thinking-orb-utils/*` canvas engines and `tree-nav-utils/use-typewriter` hook alongside the pasted top-level 21st.dev wrappers, and deploying one FastAPI service on the VPS.
2. **Approach 2: Next.js App Router shelling out over SSH**
   - *Rejected:* Adds 150–400ms SSH overhead per widget and unnecessary SSR hydration complexity around Three.js canvases.
3. **Approach 3: Static Snapshot-Only Frontend**
   - *Rejected:* Cannot trigger live `friday-council` debates, `friday-sim`, `friday-doctor --heal`, or `DESKTOP-8M96RAT` PC controls.

---

## 4. Visual & Component Architecture

### 4.1 Design System (Monochrome Editorial Instrument)
- **Palette (`:root` CSS tokens):**
  - `--bg-canvas`: `#09090b` (matte obsidian)
  - `--bg-surface`: `#0e0e12` (secondary panel / rail)
  - `--bg-elevated`: `#141419` (active hover / drawer)
  - `--border-hairline`: `rgba(255, 255, 255, 0.08)`
  - `--border-strong`: `rgba(255, 255, 255, 0.16)`
  - `--ink-primary`: `#ededec`
  - `--ink-secondary`: `#8e8e93`
  - `--ink-muted`: `#52525b`
  - `--signal-accent`: `#2b7fff` / `#60a5fa` (restrained, matching `TreeNav` badge)
  - `--signal-warn`: `#d97706`, `--signal-danger`: `#dc2626` (semantic alerts only)
- **Typography:** `Inter` / system UI sans for navigation, labels, and prose; `IBM Plex Mono` (`font-variant-numeric: tabular-nums`) for timestamps, IPs, confidence weights, latency, and telemetry. Fixed `rem` scale (no fluid `clamp()` display headings on an Operate dashboard).
- **Motion:** Critically damped springs (`motion/react` `visualDuration: 0.22, bounce: 0`) matching `TreeNav`. Full `prefers-reduced-motion` support via `usePrefersReducedMotion`.

### 4.2 21st.dev Component Integration (`shadcn` layout)
Project uses standard `shadcn` structure (`components.json`, `src/lib/utils.ts` with `cn()`, `src/components/ui/...`, `@/*` path alias):
1. **`src/components/ui/tree-nav.tsx`** (exact user-provided component) + **`src/components/ui/tree-nav-utils/use-typewriter.ts`** (to be created, exporting `usePrefersReducedMotion()`).
   - Used in the persistent left rail (`248px` on desktop, slide-over drawer on mobile) for three groups:
     - **Surfaces:** `Situation` (`#situation`), `Neural Graph` (`#graph`), `What-If Sim` (`#sim`), `Council` (`#council`)
     - **Tailnet Nodes:** `vps` (`100.111.24.88`), `fedora` (`100.88.133.115`), `DESKTOP-8M96RAT` (`100.109.154.23`), `infinix-hot-60-pro`
     - **Brain & Skills:** `Hermes FTS5`, `Causal Matrix`, `Skills (20)`, `DREAMS.md`
2. **`src/components/ui/thinking-orb.tsx`** (exact user-provided component) + **`src/components/ui/thinking-orb-utils/`** (to be built cleanly from scratch matching the exact imports, props `{ surface, size, speed, scale, playback }`, and geometric point-cloud descriptions in `THINKING_ORBS`):
   - `types.ts`: `ThinkingOrbSurface`, `ThinkingOrbMode`, `ThinkingOrbVariant`, `ThinkingOrbProps`, `ThinkingOrbDescriptor`.
   - `base-orb.tsx`: High-DPI HTML5 `<canvas>` renderer with `requestAnimationFrame`, `prefers-reduced-motion` static fallback, monochrome particle palette adapting to `surface` (`auto` | `dark` | `light`), and subtle caption/label slot.
   - 9 geometric mode renderers:
     - `orb-working.tsx` (`orbits`) — particles tracing tilted orbital rings around a ghosted sphere.
     - `orb-searching.tsx` (`globe`) — dotted globe swept by a rotating scan band.
     - `orb-solving.tsx` (`rubik`) — point-cloud sphere permuted by quarter-turn slice rotations.
     - `orb-listening.tsx` (`wave`) — latitude rings breathing on two detuned sine waves.
     - `orb-connecting.tsx` (`web`) — drifting node graph with proximity links & traveling signals.
     - `orb-weaving.tsx` (`braid`) — three helical strands braiding around a ghosted sphere.
     - `orb-composing.tsx` (`ribbon`) — rippling multi-lane ribbon wrapped over a sphere.
     - `orb-breathing.tsx` (`ring`) — face-on ring pulsing with slow radial ripple.
     - `orb-shaping.tsx` (`morph`) — dotted outline morphing between circle, triangle, and square.
   - **Functional telemetry mapping:**
     - **Core Mood (`OrbWorking`):** Speed/caption driven by `friday_mood.json` (`mood_key`, `intelligence_index`).
     - **Tailnet Mesh (`OrbConnecting`):** Driven by online node count / latency.
     - **Campus & Repo Radar (`OrbSearching`):** Reflects `kulon` + `ghradar` cache freshness.
     - **Daemon & Protocol (`OrbListening`):** Reflects `undira-reminder` / `friday-protocol` state.
     - **Council Brains (`OrbWeaving`, `OrbSolving`, `OrbComposing`):** Architect, Red-Team Skeptic, and Friday Prime Judge live states.
     - **Domino Sim (`OrbShaping`):** `friday-sim` active/idle morphing indicator.

### 4.3 Unified 3-Surface Stage + Persistent Shell
- **Top Bar (`48px`):** Wordmark (`FRIDAY // NEXUS`), active protocol switcher (`normal` / `workshop` / `afterhours` / `barndoor` / `ghost`), data source badge (`LIVE VPS` vs `LOCAL SNAPSHOT — EPHEMERAL`), and `⌘K` Command Palette trigger.
- **Surface 1 — Situation & Tailnet HUD:**
  - Top Telemetry Strip: 4 compact `ThinkingOrb` instruments (Core Mood, Tailnet Mesh, Campus/Repo Radar, Daemon/Protocol).
  - Node Inspector Drawer: Triggered by selecting any node in `TreeNav` or the strip. Shows Tailscale IP, online/sleep status, `friday-sentinel` open ports/SSH audit, and allowlisted actions:
    - `vps`: `doctor_heal` (`friday-doctor --heal --json`, renders 8-point check table).
    - `fedora`: `kulon_sync` (`systemctl --user start kulon-sync.service`).
    - `DESKTOP-8M96RAT`: `pc_stats` (top 5 CPU/RAM processes), `pc_launch` (`steam`, `discord`, `spotify`, `code`), `pc_kill` (strict process allowlist: `steam`, `VALORANT`, `LeagueClient`, `cs2`, `GenshinImpact`, `RobloxPlayerBeta`, `chrome`, `discord`, `spotify`, `code`), `pc_lock`, `pc_sleep`.
  - Asymmetric 2-column Bento below:
    - Left: **UNDIRA (`kulon`) + Commute/Weather** (today's schedule, pending tasks, Pekayon↔Cikarang advisory) + **PocketDock Tasks** (list, toggle `TODO`/`DONE`, quick add).
    - Right: **Gaming & Viral Radar** (`gameradar` Dota 2 / Steam IDR deals + `ghradar` trending repos).
- **Surface 2 — 3D Neural Memory & Causal "What-If" Lab:**
  - **Interactive 3D Point-Cloud Constellation** (`@react-three/fiber` + `@react-three/drei` + `three`, monochrome `#ededec` particles and `rgba(255,255,255,0.14)` hairline edges — zero bloom/neon):
    - Renders `hermes_memory.db` (`rules` nodes + `causal_edges` directed links + `skills/` metadata + `DREAMS.md` + `learning-journey.jsonl` timeline).
    - **FTS5 Live Search & Filter:** Instant query highlights matching nodes and dims non-matching ones; clicking a node opens a right-hand inspector with rule/edge details, `confidence`, `evidence_count`, `Forget Rule`, and `Reinforce Edge` actions.
    - **Domino Simulator (`friday-sim`):** Bottom prompt bar. Submitting triggers `POST /api/sim` (SSE), highlighting matched `causal_edges` (BFS propagation) in sequence across the 3D graph and streaming Friday's grounded consequence analysis in a clean side drawer.
- **Surface 3 — Council War Room (`friday-council` + `friday-verify`):**
  - Prompt composer at top with optional context chips (`Include Campus`, `Include Causal Graph`, `Include Health Profile`) assembled server-side into the topic/context string passed to `friday-council`.
  - **3-Column Broadsheet Arena** separated by `1px` vertical hairlines:
    1. **Architect** (`OrbWeaving` + model & latency from `friday-council --json` / `friday-verify --arbitrage --json`)
    2. **Red-Team Skeptic** (`OrbSolving` + model & latency)
    3. **Friday Prime Judge** (`OrbComposing` + consensus verdict)
  - **Editable "Push Verdict → PocketDock" Drawer:** Parses bullet/action lines from `friday_prime_verdict.response`, lets the user check/edit titles before calling `POST /api/pocketdock/push`.

---

## 5. Exact Data Contracts & Backend Bridge (`bridge/friday_api.py`)

### 5.1 Real `friday-suite` Schemas & CLI Contracts (Verified)
- **`hermes_memory.db` (SQLite FTS5):**
  - `rules(id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT, category TEXT, lesson TEXT UNIQUE)`
  - `rules_fts` virtual FTS5 table indexing `(category, lesson)`
  - `causal_edges(id INTEGER PRIMARY KEY AUTOINCREMENT, cause TEXT NOT NULL, relation TEXT NOT NULL, effect TEXT NOT NULL, confidence REAL DEFAULT 0.8, evidence_count INTEGER DEFAULT 1, updated_at TEXT, UNIQUE(cause, effect))`
- **Brain & Config Files:**
  - `friday_mood.json`: `{ updated_at, mood_key, mood_name, vibe, loyalty_core, intelligence_index }`
  - `friday_protocol.json`: `{ mode, title, mood, started_at, expires_at, suppress_routine, suppress_gaming, suppress_non_urgent_campus }` (defaults to `normal` when absent)
  - `profile.json`: `{ $schema, version, last_updated, user: { name, metrics, career: { schedule, workplace }, automation_triggers } }`
  - `learning-journey.jsonl`: newline-delimited JSON `{ timestamp, type, title, details }`
  - `DREAMS.md`: Markdown entries parsed by heading/bullet sections for timeline display.
  - `skills/<slug>/SKILL.md`: YAML frontmatter (`name`, `description`) parsed for the Skills list.
  - Optional runtime caches (when present on VPS or cached locally, rendered gracefully with empty-state fallback when absent): `campus_cache.json` / `~/.cache/kulon/cache.json`, `gaming_cache.json`, `github_trending_cache.json`.
- **CLI `--json` & Mutation Contracts (Verified in `friday-suite/bin/*`):**
  - `friday-council "<topic>" --json` → single-shot JSON `{ topic, architect: { model, latency_ms, response }, red_team: { model, latency_ms, response }, friday_prime_verdict: { model, latency_ms, response } }` (does not take `--context`; the bridge concatenates selected context chips into `<topic>`).
  - `friday-sim "<scenario>" --json` → single-shot JSON `{ scenario, model, telemetry, friday_response }`.
  - `friday-graph list --json` → JSON list of `{ id, cause, relation, effect, confidence, evidence_count, updated_at }`.
  - `friday-graph predict "<query>" --json` → `[{ trigger, chain: [{ order, from, relation, to, confidence, evidence_count }] }]`.
  - `friday-graph link "<cause>" "<effect>" --rel <relation> --conf <float>` → creates or reinforces edge.
  - `friday-learn forget "<query>"` → deletes matching rows from `rules` + `MEMORY.md` where `query` matches `category` or `lesson` (case-insensitive substring).
  - `friday-protocol <normal|workshop|afterhours|barndoor|ghost> [--hours N]` → updates `friday_protocol.json`.
  - `friday-sentinel --json` → wraps `tailscale status --json`, SSH intrusion audit, listening ports.
  - `friday-doctor [--heal] --json` → synchronous 8-point health report JSON (no SSE needed).
  - `friday-verify --arbitrage --json` → model router health & latency rankings.

### 5.2 PocketDock (`:18880`) Sync Contract (Verified from `pocketdock/server/main.go`)
- **Auth Header:** `X-API-Key: <POCKETDOCK_API_KEY>` (or `Authorization: Bearer <POCKETDOCK_API_KEY>`), stored only on server env (`POCKETDOCK_API_KEY`), never in client bundle.
- **Task JSON Shape:** `{ id, title, notes, statusName ("TODO"|"DONE"), priorityWeight (int, default 2), dueAt (epoch ms | null), serializedTags (JSON array string, e.g. "[\"nexus\"]"), sourcePocketItemId (string | null), createdAt (epoch ms), updatedAt (epoch ms), completedAt (epoch ms | null) }`.
- **Merge Semantics:** `POST /api/v1/sync/push` accepts `{ "tasks": Task[] }` and performs an **idempotent partial upsert** (`ON CONFLICT(id) DO UPDATE ... WHERE excluded.updatedAt >= tasks.updatedAt`). Toggling a task pushes `[updatedTask]` with `updatedAt = Date.now()` and `completedAt = Date.now()` (for `"DONE"`) or `null` (for `"TODO"`). New tasks use `crypto.randomUUID()` for `id`.
- **Upstream Endpoints:** `GET /api/v1/health`, `GET /api/v1/tasks`, `GET /api/v1/sync/pull`, `POST /api/v1/sync/push`.

### 5.3 Bridge Endpoints (`bridge/friday_api.py` on `100.111.24.88:18890`)
- Serves built Vite static files (`dist/`) at `/` and API routes under `/api/*`:
  - `GET /api/health` — Mode (`live` | `snapshot`), DB integrity, PocketDock reachability.
  - `GET /api/pulse` — Aggregates `friday_mood.json`, `friday_protocol.json`, `profile.json`, `campus_cache.json`, `gaming_cache.json`, `github_trending_cache.json`, `learning-journey.jsonl`.
  - `POST /api/protocol` — Executes `friday-protocol <mode> [--hours N]`.
  - `GET /api/nodes` — Combines `friday-sentinel --json` + `tailscale status --json`.
  - `POST /api/nodes/{name}/action` — Strict allowlist dispatcher (`vps`: `doctor_heal`; `fedora`: `kulon_sync` via `openclaw` node exec or Tailscale SSH `systemctl --user start kulon-sync.service`; `DESKTOP-8M96RAT`: `pc_stats`, `pc_launch`, `pc_kill`, `pc_lock`, `pc_sleep` invoked via `openclaw` node exec / gateway `ws://100.111.24.88:18789`, returning clear offline/unavailable status if unreachable).
  - `GET /api/memory/graph?q=...` — Queries `hermes_memory.db` (`rules`, `rules_fts`, `causal_edges`), `skills/*/SKILL.md` frontmatter, and `DREAMS.md`.
  - `POST /api/memory/forget` & `POST /api/memory/link` — Wraps `friday-learn forget` & `friday-graph link`.
  - `POST /api/sim` (SSE) — Fast two-stage stream: (1) immediately emits `telemetry` + `cascade` from `friday-graph predict "<scenario>" --json` so the 3D graph animates right away, then (2) runs `friday-sim "<scenario>" --json` and emits `response`.
  - `POST /api/council` (SSE) — Multi-stage wrapper: (1) server assembles optional context chips into `<topic>`, (2) emits `models` from `friday-verify --arbitrage --json` (or cached model list), (3) runs `friday-council "<topic>" --json` and emits `architect`, `red_team`, and `verdict` events cleanly into the 3-column UI.
  - `GET /api/pocketdock/tasks` & `POST /api/pocketdock/push` — Proxies PocketDock `:18880` for listing, toggling status, adding, and pushing Council action items.

### 5.4 Component Contract Summary (For Pasted 21st.dev Files)
- `src/components/ui/tree-nav.tsx`: exact pasted `TreeNav` (`items: TreeNavItem[]` where `{ label, href, badge?, external? }`, `activeHref?`, `followHover?`, `linkComponent?`, `onSelect?`, `className?`), importing `usePrefersReducedMotion` from `@/components/ui/tree-nav-utils/use-typewriter`.
- `src/components/ui/thinking-orb.tsx`: exact pasted `ThinkingOrb`, `THINKING_ORBS`, `VARIANT_TO_MODE_MAP`, and `OrbWorking | OrbSearching | OrbSolving | OrbListening | OrbConnecting | OrbWeaving | OrbComposing | OrbBreathing | OrbShaping` accepting `{ surface?: "auto" | "dark" | "light", size?: number, speed?: number, scale?: number, playback?: "play" | "pause", className?: string }`.

### 5.5 Local Snapshot Mode Behavior (Vite Dev Server / Offline Laptop)
- Reads `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite` **read-only** on disk (never mutates migration snapshot files).
- Write actions (protocol switch, `Forget Rule`, `Reinforce Edge`, PocketDock task toggle/add) mutate an **ephemeral in-memory session overlay** on the client/dev middleware so interactions feel complete, clearly indicated by the `LOCAL SNAPSHOT — EPHEMERAL` badge.
- `POST /api/sim` traces real `causal_edges` via local BFS in-process; `POST /api/council` provides a clearly labeled `[LOCAL PREVIEW]` synthesized structural trace when no VPS bridge is connected.

---

## 6. Security & Hygiene
- `bridge/friday_api.py` binds strictly to Tailscale IP (`100.111.24.88`) or `127.0.0.1` (configurable via `FRIDAY_BIND_HOST`, never `0.0.0.0` by default).
- Optional `FRIDAY_API_TOKEN`: when unset, Tailscale network binding is the trust boundary; when set on the bridge, mutating `POST` routes require `Authorization: Bearer <token>`, and on HTTP `401` the SPA shows a minimal inline token prompt stored only in browser `localStorage` (zero secrets in `VITE_*` build env).
- All credentials (`POCKETDOCK_API_KEY`, `OPENCLAW_GATEWAY_TOKEN`, `FRIDAY_API_TOKEN`) live in server `.env` only.
- Every remote node command is validated against explicit enums/allowlists before execution.

---

## 7. Left to the Builder (Planning Phase)
- Exact Vite + `shadcn` project scaffolding (`package.json`, `components.json`, Tailwind v4 tokens, `tsconfig.json` `@/` paths).
- R3F 3D point-cloud LOD / particle count tuning and responsive mobile drawer choreography.
- `systemd` unit file & deployment script for `bridge/friday_api.py` on the VPS.
