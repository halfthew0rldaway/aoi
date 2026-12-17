---
name: aoi-ux-architecture
description: >-
  AOI Information Architecture, navigation hierarchy, responsive layout rules,
  progressive disclosure, and domain-specific composition guidelines across all
  AOI surfaces. Use when adding routes, reorganizing navigation, or designing
  page layouts.
---

# AOI UX & Information Architecture Guide

## 1. Canonical Navigation Hierarchy

AOI organizes its capabilities into five coherent groups in `LeftRail` and `CommandPalette`:

1. **Workspace** — Everyday active work: `Friday` (Main Room), `Situation` (Live HUD), `Personal OS` (Today, Goals, Calendar, Tasks, Inbox), `Google Drive`, `Beam`.
2. **Intelligence & Memory** — Knowledge & synthesis: `Intel Feed`, `Weather`, `Neural Graph`, `Council`.
3. **Operations & System** — Governance & diagnostics: `Vault`, `Token & Ops`, `Self-Model`, `Capabilities`.
4. **Tailnet Nodes** (collapsible) — Live fleet peers with honest Online/Offline status; selecting a node opens its inspector in Situation.
5. **Brain & Skills** (collapsible) — Direct filtered jumps into Neural Graph (`Hermes Rules`, `Causal Matrix`, `Skills`, `Dreams`).

Strictly **one** navigation item may carry `aria-current="page"` at any time.

## 2. Domain-Specific Composition Rules

Each major surface has a distinct visual rhythm suited to its task:
- **Friday Main Room (`chat`)**: Quiet editorial reading studio (`max-w-4xl` conversation measure), focused composer instrument, collapsible thread/usage panels.
- **Situation HUD (`situation`)**: Progressive-disclosure command center organized into clean tabbed operational views (`Overview & Telemetry`, `Workers & Calendar`, `Personal OS & Tasks`, `Ops & Mesh`) so desktop users never endure an infinite stacked dashboard scroll.
- **Personal OS (`PersonalOSPanel`)**: Calm daily planning rhythm — editorial date masthead, hairline counters, clear separation between `Today`, `World State`, `Goals & Projects`, `Proactive & Rules`, `Inbox & Ambient`, and `Research & Files`.
- **Intel Feed (`intel`)**: Editorial research desk — masthead with live market/crawl status, lead dispatch + chronological structured briefing list, source/status filters, and reading typography.
- **Neural Graph (`graph`)**: Spatial exploration canvas with compact pinned filter bar and side inspector drawer.
- **Operations (`vault`, `beam`, `control`, `awareness`, `capabilities`)**: Precision technical instrument layout — viewport-locked on desktop (`lg:overflow-hidden`) with independent scrolling panes and explicit pagination.

## 3. Responsive & Mobile Discipline

- **Desktop (`>= 1024px`)**: Collapsible left rail (`256px` / `64px`), contextual top bar with group breadcrumb, full-canvas workspace width.
- **Tablet (`768px–1023px`)**: Collapsible rail or compact navigation, 2-column adaptive grids, zero horizontal overflow.
- **Mobile (`< 768px`)**: Off-canvas navigation sheet + persistent `MobileBottomNav` for one-tap switching between `Friday`, `Situation`, `Intel`, `Graph`, and `More` (drawer). All interactive controls ≥ 44px height.
- **Keyboard Navigation**: `Ctrl+K` / `Cmd+K` opens the Command Palette; `Ctrl+B` / `Cmd+B` toggles the sidebar; `Escape` closes overlays.
