# FRIDAY // NEXUS — Phase 1 UI/UX Audit

**Date:** 2026-11-27  
**Audited Target:** `http://127.0.0.1:18891` (Situation HUD, Neural Graph, What-If Sim, Council War Room)  
**Detected Stack (preserved):** Vite 8 + React 19 + TypeScript + Tailwind CSS v4 + `shadcn/ui` structure (`components.json`, `@/components/ui`, `@/lib/utils`) + `motion/react` + `lucide-react` + Three.js (`@react-three/fiber`, `@react-three/drei`) + Python FastAPI bridge (`bridge/`). Backend and data layer untouched.

> **Audit Capture Note:** Chrome DevTools remote debugging (`DevToolsActivePort`) and headless Chromium binaries are not installed/active in this environment. Findings below combine direct inspection of the live desktop screenshot (`1440x900`-class viewport) supplied by the user plus full source/layout analysis across all desktop (`1280x720`, `1440x900`, `1920x1080`), tablet (`768x1024`), mobile (`390x844`), and zoom (`50%–200%`) breakpoints.

---

## Severity Findings (Before Redesign)

### Critical

1. **Overloaded Top Bar & Two-Line Tab Wrapping** (`src/components/shell/TopBar.tsx:57-171`)
   - Crammed 6 independent clusters into a single `48px` row (`FRIDAY // NEXUS` brand, 4 surface tabs, full `mood_name` + `intelligence_index` telemetry text, 5 protocol mode pills, `LOCAL SNAPSHOT · EPHEMERAL` badge, and `Command ⌘K` button).
   - At `1280x720`, `1440x900`, and `150%–200%` zoom, `"Neural Graph"` and `"What-If Sim"` wrap onto two lines (`"Neural / Graph"`, `"What- / If Sim"`), while `"Tactical & Hyper-Sharp (Executive Engineer)"` and `"Lv.206 (20 Procedural Skills, 3 FTS5 Learned Rules)"` collide and wrap vertically inside a `48px` header.

2. **Duplicated Navigation & Simultaneous Active States** (`src/components/shell/TopBar.tsx:76-99`, `src/components/shell/LeftRail.tsx:151-196`, `src/App.tsx:448-461`)
   - Surface links exist in **both** the top bar and the sidebar (`Surfaces`).
   - Selecting a `Brain & Skills` item leaves `knowledgeFilter !== "all"` active even after returning to `Situation`, producing **two active navigation diamonds simultaneously** (`Situation` AND `Causal Matrix` both highlighted in the screenshot).

3. **Unmanaged Full-Page Vertical Scroll & Uneven Card Heights** (`src/App.tsx:435-463`, `src/components/situation/SituationView.tsx:53-85`, `src/components/situation/CampusCommutePanel.tsx:79-265`)
   - Root container uses `min-h-screen` instead of `h-[100dvh] overflow-hidden`, so the sidebar, top bar, and page all scroll together when `Learning Journey` expands.
   - `UNDIRA & Commute` leaves ~60% empty void below a one-line fallback; `PocketDock` renders a tall empty rectangle; `Learning Journey` overflows past the bottom of the viewport with no internal `ScrollArea` or pagination.

### High

4. **Raw Emojis & Unhumanized Technical Strings Exposed as Primary UI** (`src/components/situation/TelemetryStrip.tsx:30-75`, `src/components/situation/CampusCommutePanel.tsx:94-126, 207-295`, `src/components/shell/TopBar.tsx:108-158`)
   - Raw `⚡` emoji from `friday_mood.json` renders inside `Core Mood` and `TopBar`.
   - Raw technical tokens shown verbatim to the user: `profile fallback`, `gameradar · ghradar`, `skill_created`, `rule_learned`, `LOCAL SNAPSHOT · EPHEMERAL`, and `height_cm: 166 · weight_kg: 98 · target: weight_loss_and_health`.

5. **Typography Inconsistency & Low-Contrast / Tiny Copy** (`src/index.css:3-18`, `TelemetryStrip.tsx:69-75`, `CampusCommutePanel.tsx:118-123`)
   - Body copy and secondary labels drop to `10px–11px` (`text-[10px]`, `text-[11px]`) in `#52525b` (~2.6:1 contrast on `#0e0e12`, failing WCAG AA 4.5:1).
   - Monospace and sans-serif are mixed arbitrarily across prose descriptions and status labels.
   - `"Index Lv.206 (20 Procedural Skills, 3 FTS5 Learned Rules)"` wraps into 3–4 cramped lines inside the KPI tile.

6. **Decorative Particle Orbs in KPI Cards Without Quantitative Signal** (`src/components/situation/TelemetryStrip.tsx:60-145`)
   - Four `72px` animated particle canvases consume ~35% of each KPI card's horizontal space without conveying metric progress, node availability ratio, or readiness level.

7. **Inconsistent Status Color Semantics** (`src/components/shell/LeftRail.tsx:84`, `src/components/ui/tree-nav.tsx:207`)
   - `ONLINE` and `OFFLINE` node badges both render in the exact same blue pill (`#2b7fff/14`), giving zero semantic distinction between online, offline, warning, or error states.

8. **Under-Designed Empty States** (`src/components/situation/CampusCommutePanel.tsx:148-150, 224-239`, `src/components/situation/PocketDockPanel.tsx:167-169`)
   - `"Live campus cache available when VPS bridge runs."`, `"No gaming deals cached."`, `"No GitHub trending repos cached."`, and `"No PocketDock tasks synced yet."` appear as flat gray single lines with no icon, explanation hierarchy, or primary recovery action.

### Medium

9. **Non-Collapsible Fixed Desktop Sidebar & Missing `Cmd/Ctrl+B` Shortcut** (`src/components/shell/LeftRail.tsx:266-289`)
   - Fixed `248px` rail cannot collapse to icon-only mode (`64px`), reducing usable canvas width at `1280x720`, `1024px`, and `150%–200%` browser zoom.

10. **Viewport & Zoom Fragility (`768px`, `390x844`, `150%–200%` Zoom, `1920px+`)**
    - `SituationView` caps at `max-w-7xl` (`1280px`) instead of a balanced `1600px` ultra-wide container; lacks `@container` queries on cards so narrow cards crush text; mobile touch targets (`h-7` = `28px`) fall below the `44px` minimum; `NeuralLabView` hardcodes `h-[calc(100vh-3rem)]` instead of flex-filling the `100dvh` shell cleanly.
    - Translucent desktop compositor bleed-through risk: reinforce opaque `#09090b` surface layering with crisp `surface-1 / surface-2 / surface-3` elevation steps (`#0c0c0f`, `#111116`, `#17171e`) and `1px` borders.

11. **Council & Sibling Surfaces Polish** (`src/components/council/CouncilArena.tsx:33-53, 122-159`)
    - Uses decorative `01 // STRUCTURE` eyebrows and `52px` looping orbs in headers; benefits from clean Lucide role icons, readable `>= 13px` prose, and internal `ScrollArea` inside `100dvh`.

---

## Redesign Plan (Phases 2–6)

1. **Phase 2 (Design System):** WCAG AA CSS token scale (`--bg-base`, `--surface-1/2/3`, `--border-subtle/default/strong`, `--text-primary/secondary/muted`, single `#3b82f6` accent + `success`/`warning`/`danger`/`info`), `Inter` + `IBM Plex Mono` (`12/13/14/16/20/28` scale, `clamp()` headings, min `13px` body), `src/lib/humanize.ts` (zero emojis anywhere, human-readable labels, parsed `Lv.206` metrics), plus Radix-backed `shadcn` UI primitives (`Tooltip`, `ScrollArea`, `DropdownMenu`, `Sheet`, `Badge`, `Skeleton`, `EmptyState`) and `recharts` shared theme.
2. **Phase 3 (Layout & Single Navigation):** Collapsible `256px` / `64px` icon sidebar (`Cmd/Ctrl+B`, persisted in `localStorage`, mobile `Sheet` with `44px` targets), single active indicator across Surfaces / Tailnet Nodes / Brain & Skills, slim `56px` TopBar (sidebar trigger, page title/breadcrumb, single protocol dropdown/segmented selector with Lucide icons, `⌘K` Command button, Snapshot/Live tooltip badge), and `h-[100dvh] overflow-hidden` shell where only `<main>` scrolls and cards own internal `ScrollArea`s.
3. **Phase 4 & 5 (Components, Charts, Motion, Responsive):**
   - **Situation HUD:** 12-col grid with `@container` cards. Row 1: 4 equal KPI cards with Lucide icons + Recharts/SVG radial gauges & sparklines (replacing noisy particle orbs). Row 2: equal-height balanced cards with sticky headers, Baseline Health stat block with visual progress bar, tabbed Radar + paginated expandable Learning Journey (`5` items/page), and PocketDock with designed empty state & quick actions.
   - **Sibling Surfaces:** Preserve our monochrome Obsidian force-directed graph in `NeuralLabView` (fitting cleanly inside `100dvh` without `calc(100vh-3rem)` overflow) and refine `CouncilView` / `CouncilArena` with the unified design tokens, Lucide icons, and zero emojis.
4. **Phase 6 (Verification):** Update tests, run `tsc --noEmit`, `vitest run`, `bridge/pytest`, `npm run build`, update live `:18891` server, and record before/after verification results below.

---

## Phase 6: Before / After Verification

**Verified:** 2026-11-27 on branch `feat/friday-nexus`

| Audit Finding | Status | Verification Evidence |
| --- | --- | --- |
| 1. Overloaded Top Bar & 2-line tab wrapping | **Resolved** | `TopBar.tsx` slimmed to `56px` (`h-14`) with sidebar toggle, single-line breadcrumb, single Radix protocol dropdown, Snapshot/Live `<Badge>` with tooltip, and `⌘K` button. Zero surface tabs or wrapped mood text in header. |
| 2. Duplicated navigation & dual active states | **Resolved** | Single collapsible sidebar (`LeftRail.tsx`, `256px` / `64px` icon mode, `Cmd/Ctrl+B`, persisted in `localStorage`, mobile `Sheet`). Strictly ONE active item enforced across Surfaces, Tailnet Nodes, and Brain & Skills (`shell.test.tsx`). |
| 3. Unmanaged full-page scroll & uneven cards | **Resolved** | App shell locked to `h-[100dvh] overflow-hidden` (`App.tsx`). Only `<main>` scrolls; `SituationView` Row 2 cards (`UNDIRA & Commute`, `Radar & Journey`, `PocketDock`) share matched `lg:h-[460px]` heights with sticky headers and Radix `<ScrollArea>`. |
| 4. Raw emojis & unhumanized strings | **Resolved** | `stripEmojis`, `parseMoodDisplay`, `humanizeSlug`, `humanizeJourneyType`, `extractHealthBaseline` (`src/lib/humanize.ts`) strip `⚡` and humanize `skill_created`, `rule_learned`, `weight_loss_and_health`, `profile fallback`, and `gameradar · ghradar`. Verified via repo-wide grep + `humanize.test.ts`. |
| 5. Typography & WCAG AA contrast | **Resolved** | CSS token scale (`--bg-base`, `--surface-1/2/3`, `--text-primary` `#f4f4f5`, `--text-secondary` `#a1a1aa`, `--text-muted` `#7a7a85`) in `src/index.css`. `Inter` for UI + `IBM Plex Mono` (`tabular-nums`) for metrics/IDs/timestamps only. Body `>= 13px`, fluid `clamp()` headings. |
| 6. Decorative particle orbs in KPI cards | **Resolved** | Replaced all 4 particle canvases in `TelemetryStrip.tsx` with Recharts radial gauges (`PieChart`), a 5-step protocol posture bar, Lucide icons (`strokeWidth={1.5}`), and tooltips. Preserved monochrome `ObsidianForceGraph` on `Neural Graph`. |
| 7. Inconsistent status color semantics | **Resolved** | Semantic `<Badge>` variants (`success` green for `Online`/`Live`, `neutral` muted for `Offline`/`Snapshot`, `warning` amber for alerts/`[LOCAL PREVIEW]`, `danger` red for errors, single `#3b82f6` accent for active controls). |
| 8. Under-designed empty states | **Resolved** | Shared `EmptyState` primitive (`src/components/ui/empty-state.tsx`) with Lucide icon, clear title/description, and primary recovery actions across Campus Schedule, Gaming Deals, GitHub Trending, and PocketDock. |
| 9. Non-collapsible desktop sidebar | **Resolved** | `LeftRail.tsx` collapses to `64px` icon-only rail with Radix `<Tooltip>` labels and `Cmd/Ctrl+B` keyboard toggle; `<768px` uses Radix `<Sheet>` with `44px` touch targets. |
| 10. Responsive / zoom / container queries | **Resolved** | Added `@container/kpi` and `@container/card` queries, `max-w-[1600px]` ultra-wide centering, `viewport-fit=cover` + `env(safe-area-inset-*)`, `min-w-0` flex safety, and `prefers-reduced-motion` compliance. |
| 11. Sibling surfaces (`Council`, `Neural Graph`) | **Resolved** | Removed `01 // STRUCTURE` eyebrows & decorative orbs from `CouncilArena` and `SimBar`; unified tokens, Lucide icons, `<ScrollArea>`, and `>= 13px` prose across `CouncilView`, `VerdictPushDrawer`, `NeuralLabView`, `MemoryInspector`, `CommandPalette`, and `TokenPromptModal`. |

### Automated Checks Executed
- `npx tsc --noEmit`: **0 errors**
- `npx vitest run`: **8 test files, 52/52 tests passed**
- `bridge/.venv/bin/pytest bridge/tests/test_api.py -v`: **13/13 tests passed**
- `npm run build` (`tsc -b && vite build`): **Built cleanly** (`dist/index.html`, `dist/assets/index-*.css`, `dist/assets/index-*.js`)
- **Browser / Lighthouse Note:** Automated headless Chromium screenshots and Lighthouse audits could not be captured because neither Chrome remote debugging (`DevToolsActivePort`) nor a local Chromium binary is installed in this environment. Live HTTP serving at `http://127.0.0.1:18891` was verified directly against the built `dist/` bundle.
