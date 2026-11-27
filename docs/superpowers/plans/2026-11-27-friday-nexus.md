# FRIDAY // NEXUS Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build **FRIDAY // NEXUS**, a monochrome, gallery-grade React + Three.js + FastAPI command surface integrating 21st.dev `TreeNav` and `ThinkingOrb` across Situation HUD, 3D Neural Memory & `friday-sim` Domino Lab, and `friday-council` War Room.

**Architecture:** A single-origin Python FastAPI bridge (`bridge/friday_api.py`, bound to Tailscale/localhost on `:18890`) serves both the built Vite React SPA (`dist/`) and `/api/*` REST/SSE routes over `friday-suite` SQLite/JSON/CLIs and PocketDock (`:18880`), while automatically falling back to read-only Local Snapshot Mode against `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite` with an ephemeral in-memory mutation overlay when run locally offline. The frontend uses Vite + React + TypeScript + Tailwind CSS v4 + `shadcn` component layout + `motion` + `@react-three/fiber` in a strict matte-obsidian monochrome aesthetic (`#09090b`, `1px` hairlines, zero neon glow).

**Tech Stack:** Python 3.13, FastAPI, Uvicorn, SQLite3 (FTS5), pytest, httpx; Vite, React 19, TypeScript, Tailwind CSS v4, `motion/react`, `lucide-react`, `three`, `@react-three/fiber`, `@react-three/drei`, Vitest, Testing Library.

**Spec:** `docs/superpowers/specs/2026-11-27-friday-nexus-design.md`

## Global Constraints

- Aesthetics: matte obsidian (`#09090b`), secondary (`#0e0e12`), `1px` hairlines (`rgba(255, 255, 255, 0.08)`), bone-white ink (`#ededec`), restrained `#2b7fff` accent only; zero neon glow, zero purple-to-blue gradients, zero glassmorphism blur stacks, zero decorative status dots.
- Typography: `Inter` / UI sans + `IBM Plex Mono` (`tabular-nums`) for telemetry/IPs/weights; fixed `rem` scale, no `clamp()` display headers.
- Motion: `motion/react` critically damped springs (`visualDuration: 0.22, bounce: 0`); honor `prefers-reduced-motion` everywhere via `usePrefersReducedMotion`.
- Layout & CSS floor: `overflow-x: clip` on `html`/`body`; never `transition: all`; visible `:focus-visible`; all colors/fonts through `:root` CSS tokens.
- Security: `bridge/friday_api.py` binds to `127.0.0.1` or `100.111.24.88` (never `0.0.0.0` by default); zero secrets in `VITE_*` client code; strict enum/allowlist on all remote node commands.
- Local Snapshot Mode: never mutate `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite` on disk; mutations apply to an ephemeral in-memory overlay only.
- Exact 21st.dev components (`TreeNav` and `ThinkingOrb`) live in `src/components/ui/` with `@/*` TypeScript path alias.

## Review Focus

- Missing runtime caches (`campus_cache.json`, `gaming_cache.json`, `github_trending_cache.json`) in Local Snapshot Mode → bridge returns empty defaults (`[]` / `null`) with `200 OK` instead of `500` errors.
- FTS5 query strings with hyphens/dots/colons (e.g. `"Dota-2"`, `"100.111"`) → sanitize/quote tokens before `rules_fts MATCH ?` so SQLite never throws a syntax error.
- Disallowed `DESKTOP-8M96RAT` action or unallowlisted `pc_kill` process name → rejected with HTTP `400`/`422` before any subprocess call.
- PocketDock `:18880` unreachable or `POCKETDOCK_API_KEY` unset → `/api/pocketdock/tasks` degrades gracefully (`source: "ephemeral"`, `reachable: false`) without hanging `/api/pulse`.
- Canvas/WebGL unmount & `prefers-reduced-motion` → `ThinkingOrb` cancels `requestAnimationFrame` cleanly on unmount and renders a crisp static frame when `reducedMotion` is true.

---

### Task 1: Backend Bridge (`bridge/`) — Snapshot Store, Allowlisted CLI Runner, & FastAPI Server

**Files:**
- Create: `bridge/pyproject.toml`
- Create: `bridge/.env.example`
- Create: `bridge/friday-nexus.service`
- Create: `bridge/snapshot_store.py`
- Create: `bridge/cli_runner.py`
- Create: `bridge/friday_api.py`
- Create: `bridge/tests/test_api.py`

**Interfaces:**
- Produces HTTP endpoints on `:18890`:
  - `GET /api/health` → `{ ok, mode: "live"|"snapshot", workspace, db_ok, pocketdock_reachable, auth_required }`
  - `GET /api/pulse` → `{ mood, protocol, profile, campus, gaming, github, journey }`
  - `POST /api/protocol` → `{ mode, hours? }` → updated protocol state
  - `GET /api/nodes` → `{ nodes: NodeInfo[], sentinel: SentinelReport }`
  - `POST /api/nodes/{name}/action` → `{ action, target? }` → `{ ok, node, action, output }`
  - `GET /api/memory/graph?q=` → `{ rules, edges, skills, dreams, matched_rule_ids }`
  - `POST /api/memory/forget` → `{ query }` → `{ ok, removed }`
  - `POST /api/memory/link` → `{ cause, relation, effect, confidence }` → `{ ok, edge }`
  - `POST /api/sim` (SSE) → events `telemetry`, `cascade`, `response`
  - `POST /api/council` (SSE) → events `models`, `architect`, `red_team`, `verdict`
  - `GET /api/pocketdock/tasks` → `{ ok, reachable, tasks }`
  - `POST /api/pocketdock/push` → `{ tasks: TaskInput[] }` → `{ ok, applied, tasks }`

- [ ] **Step 1: Write `bridge/pyproject.toml`, `bridge/.env.example`, and `bridge/tests/test_api.py` covering all 5 Review Focus failure modes**

Write `bridge/tests/test_api.py` with tests:
- `test_health_and_pulse_handle_missing_runtime_caches`: points `SnapshotStore` at a temp copy lacking `campus_cache.json`/`gaming_cache.json`/`github_trending_cache.json` and asserts `/api/health` and `/api/pulse` return `200` with clean empty structures.
- `test_memory_graph_fts5_sanitizes_punctuation`: queries `/api/memory/graph?q=Dota-2:7.42` against a temp `hermes_memory.db` and asserts `200` (no FTS5 syntax exception).
- `test_snapshot_mutations_do_not_modify_disk`: calls `POST /api/memory/forget` and `POST /api/memory/link` in `snapshot` mode, verifies response updates session state while SQLite rows on disk remain untouched.
- `test_node_action_rejects_unallowlisted_process`: sends `POST /api/nodes/DESKTOP-8M96RAT/action` with `{"action": "pc_kill", "target": "explorer; rm -rf"}` and asserts HTTP `400` or `422`.
- `test_auth_token_required_when_configured`: sets `FRIDAY_API_TOKEN=secret123`, verifies `POST /api/protocol` without bearer header returns `401` and with `Authorization: Bearer secret123` returns `200`.
- `test_sim_and_council_sse_streams`: posts to `/api/sim` and `/api/council` in snapshot mode and asserts staged SSE events (`telemetry`, `cascade`, `response`; `models`, `architect`, `red_team`, `verdict`).
- `test_pocketdock_offline_graceful_fallback`: points `POCKETDOCK_URL` at an unused local port and verifies `GET /api/pocketdock/tasks` returns `200` with `reachable: false` and `POST /api/pocketdock/push` stores tasks in the ephemeral overlay.

- [ ] **Step 2: Run pytest to verify tests fail before implementation**

Run: `cd /run/media/bleu/DATA/dev/coba3dsite/bridge && uv venv .venv && uv pip install --python .venv/bin/python fastapi uvicorn httpx pytest websockets && .venv/bin/pytest tests/test_api.py -v`
Expected: FAIL with `ModuleNotFoundError` for `friday_api` / `snapshot_store`.

- [ ] **Step 3: Implement `bridge/snapshot_store.py`**

Implement `SnapshotStore(workspace_dir: Path, live_mode: bool)`:
- Read-only SQLite connection helper (`file:<path>?mode=ro`, `uri=True`) for `hermes_memory.db`.
- `_sanitize_fts_query(q: str) -> str` splitting alphanumeric/underscore tokens and joining as quoted FTS5 terms (`"tok1" "tok2"`).
- Readers for `brain/friday_mood.json` (or `<workspace>/friday_mood.json`), `friday_protocol.json`, `config/profile.json`, `memory/learning-journey.jsonl`, `brain/DREAMS.md`, `skills/*/SKILL.md` YAML frontmatter, and optional `campus_cache.json` / `gaming_cache.json` / `github_trending_cache.json`.
- Ephemeral in-memory overlay (`forgotten_queries`, `added_edges`, `protocol_override`, `ephemeral_tasks`) used only when `live_mode=False`, plus local BFS `predict_chain(scenario)` over `causal_edges`.

- [ ] **Step 4: Implement `bridge/cli_runner.py` & `bridge/friday_api.py` & `bridge/friday-nexus.service`**

Implement `cli_runner.py`:
- Strict constants: `ALLOWED_PROTOCOLS = {"normal", "workshop", "afterhours", "barndoor", "ghost"}`, `PC_LAUNCH_APPS = {"steam", "discord", "spotify", "code"}`, `PC_KILL_PROCESSES = {"steam", "VALORANT", "LeagueClient", "cs2", "GenshinImpact", "RobloxPlayerBeta", "chrome", "discord", "spotify", "code"}`.
- Subprocess helpers with 20s timeouts calling `friday-protocol`, `friday-sentinel --json`, `friday-doctor --heal --json`, `friday-verify --arbitrage --json`, `friday-graph`, `friday-learn forget`, `friday-sim --json`, `friday-council --json`, and `openclaw` node execution for `DESKTOP-8M96RAT`/`fedora` when `live_mode=True`.

Implement `friday_api.py`:
- `create_app(workspace_dir=..., live_mode=..., pocketdock_url=..., pocketdock_key=..., api_token=..., dist_dir=...) -> FastAPI`.
- Mounts all `/api/*` endpoints from Interfaces above, checks `Authorization: Bearer <api_token>` on `POST` routes when `api_token` is non-empty, proxies PocketDock `:18880` (`X-API-Key`) with clean fallback on `httpx.RequestError`, and mounts static `dist/` SPA fallback (`StaticFiles` / `index.html`) when `dist_dir` exists.

- [ ] **Step 5: Run pytest to verify all backend tests pass**

Run: `cd /run/media/bleu/DATA/dev/coba3dsite/bridge && .venv/bin/pytest tests/test_api.py -v`
Expected: PASS (all 7 tests green).

- [ ] **Step 6: Initialize git repo and commit `bridge/`**

Run: `cd /run/media/bleu/DATA/dev/coba3dsite && git init && git add bridge docs && git commit -m "feat: add Friday Nexus FastAPI bridge and snapshot store"`

---

### Task 2: Frontend Foundation, `shadcn` Setup, Design Tokens, & Typed API Client

**Files:**
- Create: `.gitignore`
- Create: `package.json`
- Create: `tsconfig.json`
- Create: `tsconfig.app.json`
- Create: `vite.config.ts`
- Create: `vitest.config.ts`
- Create: `components.json`
- Create: `index.html`
- Create: `src/index.css`
- Create: `src/lib/utils.ts`
- Create: `src/types/nexus.ts`
- Create: `src/lib/api.ts`
- Create: `src/lib/verdict-parser.ts`
- Create: `src/test/setup.ts`
- Test: `src/lib/__tests__/api-and-parser.test.ts`

**Interfaces:**
- Produces:
  - `cn(...inputs: ClassValue[]): string` in `src/lib/utils.ts`
  - All TypeScript types in `src/types/nexus.ts` (`PulseData`, `NodeInfo`, `SentinelReport`, `MemoryGraphData`, `MemoryRule`, `CausalEdge`, `SkillSummary`, `DreamEntry`, `SimStreamEvent`, `CouncilStreamEvent`, `PocketDockTask`, `HealthStatus`)
  - `nexusApi` methods in `src/lib/api.ts` (`getAuthToken`, `setAuthToken`, `fetchHealth`, `fetchPulse`, `setProtocol`, `fetchNodes`, `runNodeAction`, `fetchMemoryGraph`, `forgetRule`, `linkEdge`, `streamSim`, `streamCouncil`, `fetchPocketDockTasks`, `pushPocketDockTasks`, `ApiAuthError`)
  - `extractVerdictTasks(verdictMarkdown: string): Array<{ title: string; notes: string; priorityWeight: number }>` in `src/lib/verdict-parser.ts`

- [ ] **Step 1: Initialize `package.json`, TypeScript, Vite (`@/` alias + `/api` proxy to `127.0.0.1:18890`), Tailwind v4 (`@tailwindcss/vite`), `components.json`, `index.html`, and `src/index.css`**

Install dependencies:
`npm install react react-dom motion lucide-react three @react-three/fiber @react-three/drei clsx tailwind-merge`
`npm install -D vite @vitejs/plugin-react @tailwindcss/vite tailwindcss typescript @types/react @types/react-dom @types/three vitest jsdom @testing-library/react @testing-library/jest-dom @testing-library/user-event`

Configure `src/index.css` with `:root` tokens (`--bg-canvas: #09090b`, `--bg-surface: #0e0e12`, `--bg-elevated: #141419`, `--border-hairline: rgba(255,255,255,0.08)`, `--ink-primary: #ededec`, `--ink-secondary: #8e8e93`, `--signal-accent: #2b7fff`), `overflow-x: clip` on `html, body`, `prefers-reduced-motion` media guard, and `.font-mono-tabular` utility.

- [ ] **Step 2: Write failing unit tests in `src/lib/__tests__/api-and-parser.test.ts`**

Test:
- `extractVerdictTasks` extracts numbered/bulleted action items from `friday_prime_verdict` prose, strips markdown bold markers, and caps titles cleanly.
- `nexusApi.setProtocol` sends `Authorization: Bearer <token>` from `localStorage` and throws `ApiAuthError` on HTTP `401`.
- `parseSseStream` parses multi-event SSE chunks (`event: architect\ndata: {...}\n\n`) split across chunk boundaries.

- [ ] **Step 3: Run Vitest to verify tests fail**

Run: `npx vitest run src/lib/__tests__/api-and-parser.test.ts`
Expected: FAIL with missing module errors.

- [ ] **Step 4: Implement `src/lib/utils.ts`, `src/types/nexus.ts`, `src/lib/api.ts`, and `src/lib/verdict-parser.ts`**

- [ ] **Step 5: Run Vitest and `tsc --noEmit` to verify pass**

Run: `npx tsc --noEmit && npx vitest run src/lib/__tests__/api-and-parser.test.ts`
Expected: PASS.

- [ ] **Step 6: Commit frontend foundation**

Run: `git add .gitignore package.json package-lock.json tsconfig.json tsconfig.app.json vite.config.ts vitest.config.ts components.json index.html src/ && git commit -m "feat: scaffold Vite React Tailwind shadcn foundation and Nexus API client"`

---

### Task 3: 21st.dev `TreeNav` & `ThinkingOrb` (With All 9 Monochrome Canvas Point-Cloud Engines)

**Files:**
- Create: `src/components/ui/tree-nav-utils/use-typewriter.ts`
- Create: `src/components/ui/tree-nav.tsx`
- Create: `src/components/ui/thinking-orb-utils/types.ts`
- Create: `src/components/ui/thinking-orb-utils/base-orb.tsx`
- Create: `src/components/ui/thinking-orb-utils/orb-working.tsx`
- Create: `src/components/ui/thinking-orb-utils/orb-searching.tsx`
- Create: `src/components/ui/thinking-orb-utils/orb-solving.tsx`
- Create: `src/components/ui/thinking-orb-utils/orb-listening.tsx`
- Create: `src/components/ui/thinking-orb-utils/orb-connecting.tsx`
- Create: `src/components/ui/thinking-orb-utils/orb-weaving.tsx`
- Create: `src/components/ui/thinking-orb-utils/orb-composing.tsx`
- Create: `src/components/ui/thinking-orb-utils/orb-breathing.tsx`
- Create: `src/components/ui/thinking-orb-utils/orb-shaping.tsx`
- Create: `src/components/ui/thinking-orb.tsx`
- Test: `src/components/ui/__tests__/components.test.tsx`

**Interfaces:**
- Consumes: `cn` from `@/lib/utils`.
- Produces:
  - `TreeNav`, `TreeNavItem`, `TreeNavProps` (verbatim pasted API in `src/components/ui/tree-nav.tsx`)
  - `usePrefersReducedMotion(): boolean` in `src/components/ui/tree-nav-utils/use-typewriter.ts`
  - `ThinkingOrb`, `THINKING_ORBS`, `VARIANT_TO_MODE_MAP`, `OrbWorking`, `OrbSearching`, `OrbSolving`, `OrbListening`, `OrbConnecting`, `OrbWeaving`, `OrbComposing`, `OrbBreathing`, `OrbShaping`, `ThinkingOrbProps`, `ThinkingOrbSurface`, `ThinkingOrbMode`, `ThinkingOrbVariant`, `ThinkingOrbDescriptor`

- [ ] **Step 1: Write failing tests in `src/components/ui/__tests__/components.test.tsx`**

Test:
- `TreeNav` renders all items with badges, marks `activeHref` with `aria-current="page"`, and invokes `onSelect` when clicked.
- `ThinkingOrb` renders `<canvas>` for all 9 `variant` values (`working`, `searching`, `solving`, `listening`, `connecting`, `weaving`, `composing`, `breathing`, `shaping`), exposes `aria-label` from `caption`, and cancels `cancelAnimationFrame` on unmount.
- `OrbConnecting` respects `playback="pause"` and `prefers-reduced-motion: reduce` (renders a single static frame without looping `requestAnimationFrame`).

- [ ] **Step 2: Run Vitest to verify tests fail**

Run: `npx vitest run src/components/ui/__tests__/components.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `tree-nav-utils/use-typewriter.ts`, copy verbatim `tree-nav.tsx` and `thinking-orb.tsx`, and implement `thinking-orb-utils/*`**

Implement `base-orb.tsx` as a shared high-DPI `<canvas>` particle engine (`devicePixelRatio` aware, monochrome `#ededec`/`#8e8e93` particles on dark surface or `#18181b` on light surface, `requestAnimationFrame` loop obeying `playback === "play"` and `!reducedMotion`, clean teardown on unmount) parameterized by a `renderFrame(ctx, w, h, t, scale, inkRgb)` callback so the 9 `orb-*.tsx` wrappers stay tiny, distinct, and DRY:
- `orbits`: tilted 3D elliptical particle rings around a subtle ghosted sphere.
- `globe`: Fibonacci-sphere point cloud swept by a rotating meridional scan band.
- `rubik`: Fibonacci sphere grouped into 3 orthogonal slabs performing smooth quarter-turn slice permutations.
- `wave`: stacked latitude rings breathing radially via two detuned sine waves.
- `web`: drifting 2D/3D nodes connected by proximity hairline segments with traveling pulse dots.
- `braid`: three phase-shifted helical strands braiding around a ghosted sphere.
- `ribbon`: multi-lane sinusoidal ribbon wrapped over a sphere surface.
- `ring`: face-on concentric particle ring pulsing with a slow radial ripple.
- `morph`: dotted contour smoothly interpolating between circle, equilateral triangle, and square.

- [ ] **Step 4: Run Vitest + `tsc --noEmit` to verify pass**

Run: `npx tsc --noEmit && npx vitest run src/components/ui/__tests__/components.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit 21st.dev components**

Run: `git add src/components/ui/ && git commit -m "feat: integrate 21st.dev TreeNav and ThinkingOrb with 9 point-cloud engines"`

---

### Task 4: Persistent Application Shell (`TopBar`, `LeftRail`, `CommandPalette`, `TokenPromptModal`)

**Files:**
- Create: `src/components/shell/TopBar.tsx`
- Create: `src/components/shell/LeftRail.tsx`
- Create: `src/components/shell/CommandPalette.tsx`
- Create: `src/components/shell/TokenPromptModal.tsx`
- Test: `src/components/shell/__tests__/shell.test.tsx`

**Interfaces:**
- Consumes: `TreeNav`, `TreeNavItem` from `@/components/ui/tree-nav`; `PulseData`, `NodeInfo`, `HealthStatus` from `@/types/nexus`.
- Produces:
  - `ActiveSurface = "situation" | "graph" | "sim" | "council"`
  - `KnowledgeFilter = "all" | "rules" | "edges" | "skills" | "dreams"`
  - `TopBar({ health, mood, protocol, activeSurface, onSelectSurface, onSelectProtocol, onOpenCommandPalette, onOpenMobileNav })`
  - `LeftRail({ activeSurface, activeNodeName, knowledgeFilter, nodes, counts, onSelectSurface, onSelectNode, onSelectKnowledge, mobileOpen, onCloseMobile })`
  - `CommandPalette({ open, onClose, nodes, rules, onSelectSurface, onSelectNode, onRunSim, onRunDoctorHeal })`
  - `TokenPromptModal({ open, onSubmit, onClose })`

- [ ] **Step 1: Write failing tests in `src/components/shell/__tests__/shell.test.tsx`**

Test:
- `LeftRail` renders 3 `TreeNav` sections (Surfaces, Tailnet Nodes, Brain & Skills) with live node badges and switches surface/node on click.
- `TopBar` shows `LOCAL SNAPSHOT` vs `LIVE VPS` badge and allows switching `friday-protocol` (`normal`, `workshop`, `afterhours`, `barndoor`, `ghost`).
- `CommandPalette` opens on `Meta+k` / `Ctrl+k`, filters nodes/rules, and triggers `onRunSim` when entering a custom query.

- [ ] **Step 2: Run Vitest to verify tests fail**

Run: `npx vitest run src/components/shell/__tests__/shell.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `TopBar.tsx`, `LeftRail.tsx`, `CommandPalette.tsx`, and `TokenPromptModal.tsx`**

- [ ] **Step 4: Run Vitest + `tsc --noEmit` to verify pass**

Run: `npx tsc --noEmit && npx vitest run src/components/shell/__tests__/shell.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit shell components**

Run: `git add src/components/shell/ && git commit -m "feat: add persistent shell with TreeNav rail, protocol bar, and command palette"`

---

### Task 5: Surface 1 — Situation HUD, `ThinkingOrb` Telemetry Strip, Node Inspector, & PocketDock

**Files:**
- Create: `src/components/situation/TelemetryStrip.tsx`
- Create: `src/components/situation/NodeInspectorDrawer.tsx`
- Create: `src/components/situation/CampusCommutePanel.tsx`
- Create: `src/components/situation/PocketDockPanel.tsx`
- Create: `src/components/situation/SituationView.tsx`
- Test: `src/components/situation/__tests__/situation.test.tsx`

**Interfaces:**
- Consumes: `OrbWorking`, `OrbConnecting`, `OrbSearching`, `OrbListening` from `@/components/ui/thinking-orb`; `nexusApi` from `@/lib/api`; `PulseData`, `NodeInfo`, `SentinelReport`, `PocketDockTask` from `@/types/nexus`.
- Produces:
  - `SituationView({ pulse, nodes, sentinel, tasks, selectedNodeName, onSelectNode, onCloseNode, onRefreshAll, onAuthRequired })`
  - `NodeInspectorDrawer({ node, sentinel, onClose, onActionResult, onAuthRequired })`

- [ ] **Step 1: Write failing tests in `src/components/situation/__tests__/situation.test.tsx`**

Test:
- `TelemetryStrip` renders all 4 `ThinkingOrb` instruments (`OrbWorking`, `OrbConnecting`, `OrbSearching`, `OrbListening`) with live `mood_name`, node ratio, and `intelligence_index`.
- `CampusCommutePanel` renders a clean fallback message when `campus` cache is `null` in Snapshot Mode (never crashes).
- `NodeInspectorDrawer` renders `DESKTOP-8M96RAT` allowlisted actions (`steam`, `discord`, `spotify`, `code`, `pc_stats`, `pc_lock`, `pc_sleep`) and `vps` `Run friday-doctor --heal`.
- `PocketDockPanel` toggles a task from `TODO` to `DONE` and pushes a new task via `nexusApi.pushPocketDockTasks`.

- [ ] **Step 2: Run Vitest to verify tests fail**

Run: `npx vitest run src/components/situation/__tests__/situation.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `TelemetryStrip.tsx`, `NodeInspectorDrawer.tsx`, `CampusCommutePanel.tsx`, `PocketDockPanel.tsx`, and `SituationView.tsx`**

- [ ] **Step 4: Run Vitest + `tsc --noEmit` to verify pass**

Run: `npx tsc --noEmit && npx vitest run src/components/situation/__tests__/situation.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit Situation HUD**

Run: `git add src/components/situation/ && git commit -m "feat: add Situation HUD with ThinkingOrb telemetry, node inspector, and PocketDock"`

---

### Task 6: Surface 2 — 3D Neural Memory Constellation & `friday-sim` Domino Lab

**Files:**
- Create: `src/components/graph/graph-layout.ts`
- Create: `src/components/graph/NeuralConstellation.tsx`
- Create: `src/components/graph/MemoryInspector.tsx`
- Create: `src/components/graph/SimBar.tsx`
- Create: `src/components/graph/NeuralLabView.tsx`
- Test: `src/components/graph/__tests__/graph.test.tsx`

**Interfaces:**
- Consumes: `OrbShaping` from `@/components/ui/thinking-orb`; `MemoryGraphData`, `CausalEdge`, `MemoryRule`, `SimStreamEvent` from `@/types/nexus`; `nexusApi` from `@/lib/api`.
- Produces:
  - `buildConstellationLayout(data: MemoryGraphData): { nodes: GraphNode3D[]; edges: GraphEdge3D[] }` in `src/components/graph/graph-layout.ts`
  - `NeuralLabView({ graphData, knowledgeFilter, initialSimQuery, onRefreshGraph, onAuthRequired })`

- [ ] **Step 1: Write failing tests in `src/components/graph/__tests__/graph.test.tsx`**

Test:
- `buildConstellationLayout` deterministically maps `rules`, `causal_edges`, `skills`, and `dreams` into 3D positions and connects `cause -> effect` edges without NaN coordinates.
- `NeuralLabView` filters visible items on search query, opens `MemoryInspector` on node/item selection, invokes `Forget Rule` and `Link Edge`, and streams `POST /api/sim` cascade steps + Friday response into the Domino drawer.
- Graceful WebGL fallback: when WebGL context is unavailable (e.g., jsdom or software-less browser), `NeuralConstellation` renders an accessible 2D SVG/list constellation fallback instead of throwing.

- [ ] **Step 2: Run Vitest to verify tests fail**

Run: `npx vitest run src/components/graph/__tests__/graph.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `graph-layout.ts`, `NeuralConstellation.tsx`, `MemoryInspector.tsx`, `SimBar.tsx`, and `NeuralLabView.tsx`**

Style `NeuralConstellation.tsx` strictly in monochrome bone-white (`#ededec`) / slate points and `rgba(255,255,255,0.16)` hairline `Line` segments (`@react-three/drei`), highlighting active cascade nodes/edges in crisp `#2b7fff` / `#ededec` with zero bloom or neon shaders.

- [ ] **Step 4: Run Vitest + `tsc --noEmit` to verify pass**

Run: `npx tsc --noEmit && npx vitest run src/components/graph/__tests__/graph.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit 3D Neural Lab**

Run: `git add src/components/graph/ && git commit -m "feat: add 3D monochrome neural constellation and friday-sim domino lab"`

---

### Task 7: Surface 3 — Council War Room (`friday-council` + `friday-verify` + Push Verdict → PocketDock)

**Files:**
- Create: `src/components/council/CouncilArena.tsx`
- Create: `src/components/council/VerdictPushDrawer.tsx`
- Create: `src/components/council/CouncilView.tsx`
- Test: `src/components/council/__tests__/council.test.tsx`

**Interfaces:**
- Consumes: `OrbWeaving`, `OrbSolving`, `OrbComposing` from `@/components/ui/thinking-orb`; `extractVerdictTasks` from `@/lib/verdict-parser`; `nexusApi` from `@/lib/api`.
- Produces:
  - `CouncilView({ onTasksPushed, onAuthRequired })`

- [ ] **Step 1: Write failing tests in `src/components/council/__tests__/council.test.tsx`**

Test:
- `CouncilView` submits a topic with context chips (`Include Campus`, `Include Causal Graph`, `Include Health Profile`), transitions the 3 columns (`Architect`, `Red-Team Skeptic`, `Friday Prime Judge`) through SSE events (`models` → `architect` → `red_team` → `verdict`), and displays model/latency metadata.
- Clicking `"Push Verdict → PocketDock"` opens `VerdictPushDrawer` with editable extracted checklist items and pushes checked tasks to `nexusApi.pushPocketDockTasks`.

- [ ] **Step 2: Run Vitest to verify tests fail**

Run: `npx vitest run src/components/council/__tests__/council.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `CouncilArena.tsx`, `VerdictPushDrawer.tsx`, and `CouncilView.tsx`**

- [ ] **Step 4: Run Vitest + `tsc --noEmit` to verify pass**

Run: `npx tsc --noEmit && npx vitest run src/components/council/__tests__/council.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit Council War Room**

Run: `git add src/components/council/ && git commit -m "feat: add 3-brain Council War Room and editable PocketDock verdict push"`

---

### Task 8: Unified `App.tsx`, Production Build, Live Bridge Verification, & Craft Audit

**Files:**
- Create: `src/App.tsx`
- Create: `src/main.tsx`
- Test: `src/__tests__/App.test.tsx`

**Interfaces:**
- Consumes: `TopBar`, `LeftRail`, `CommandPalette`, `TokenPromptModal`, `SituationView`, `NeuralLabView`, `CouncilView`, `nexusApi`.

- [ ] **Step 1: Write failing integration test in `src/__tests__/App.test.tsx`**

Test full mode switching (`Situation` → `Neural Graph` → `What-If Sim` → `Council`), `401` token modal recovery, and error-free initial render from mocked `/api/health`, `/api/pulse`, `/api/nodes`, `/api/memory/graph`, `/api/pocketdock/tasks`.

- [ ] **Step 2: Run Vitest to verify it fails**

Run: `npx vitest run src/__tests__/App.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `src/App.tsx` and `src/main.tsx`**

- [ ] **Step 4: Run full frontend + backend test suites and production build**

Run:
`cd /run/media/bleu/DATA/dev/coba3dsite && npx tsc --noEmit && npx vitest run && npm run build`
`cd /run/media/bleu/DATA/dev/coba3dsite/bridge && .venv/bin/pytest tests/test_api.py -v`
Expected: All TypeScript checks, Vitest suites, Vite production build (`dist/`), and pytest suite pass with 0 errors.

- [ ] **Step 5: Verify live server + Playwright/Impeccable visual & craft inspection**

Start `bridge/friday_api.py` pointing at `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite` serving `dist/`, inspect rendered desktop (`1440x900`) & mobile (`390x844`) views across all 3 modes (via Playwright/impeccable checks if available, verifying zero console errors, zero overflow, crisp monochrome contrast, working `TreeNav` & `ThinkingOrb` canvases), fix any visual defects in one batch, and re-verify.

- [ ] **Step 6: Final commit**

Run: `git add src/ && git commit -m "feat: assemble FRIDAY // NEXUS AIO workspace and verify build"`
