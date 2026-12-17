---
name: aoi-design-system
description: >-
  AOI visual identity, color hierarchy, typography roles, surface rules,
  motion choreography, and anti-AI-slop guardrails for all AOI Web surfaces.
  Use whenever designing, styling, or reviewing any AOI frontend component or page.
---

# AOI Design System — Obsidian Editorial Instrument

AOI combines **Swiss/editorial typography** with **precision instrument-panel clarity**. It is a personal AI operating system, never a generic SaaS admin template.

## 1. Surface & Ink Hierarchy

Always use semantic CSS variables from `src/index.css` instead of raw hex codes:

| Token | Role | Dark Value | Bright Value |
| --- | --- | --- | --- |
| `--bg-base` | Primary viewport canvas | `#0c0d10` | `#f5f2eb` (warm porcelain) |
| `--surface-inset` | Recessed wells, inputs, code blocks | `#090a0d` | `#ebe7dd` |
| `--surface-1` | Primary architectural panels & sidebar | `#121318` | `#fbfaf6` (paper white) |
| `--surface-2` | Elevated interactive controls & popovers | `#181a21` | `#f1ede4` |
| `--surface-3` | Active selection & pressed states | `#20232c` | `#e6e1d6` |
| `--text-primary` | High-contrast primary ink | `#f2f1ed` | `#18181b` |
| `--text-secondary` | Supporting body & descriptions | `#a6a5a0` | `#474642` |
| `--text-muted` | Eyebrows, captions, tabular metadata (WCAG AA) | `#8e8d87` | `#62605a` |
| `--accent-signal` | Primary interactive signal | `#5b8def` | `#2563eb` |
| `--accent-soft` | Active icon/text highlight | `#8cb2f8` | `#1d4ed8` |
| `--editorial-warm` | Archival brass/bronze editorial accent | `#d4a373` | `#96602e` |

Theme switching is managed exclusively via `ThemeProvider` (`src/contexts/ThemeContext.tsx`) using `aoi.theme.v1` in `localStorage` (`"dark" | "light" | "system"`) and a pre-paint inline script in `index.html` for zero-FOUC startup. Never hardcode `#0e0e12`, `#141419`, `#09090b`, `text-[#ededec]`, `hover:text-white`, or `border-white/[...]` in UI components.

### Strict Color Discipline
- Never use rainbow gradients, neon glows, or arbitrary multi-hue badges.
- Reserve `--status-success`, `--status-warning`, and `--status-danger` strictly for real operational state (online/degraded/offline, alerts, budget caps).
- Maintain WCAG AA contrast (≥ 4.5:1 for normal text, ≥ 3:1 for large text/controls).

## 2. Typography Roles

| Utility / Token | Font Family | Use For |
| --- | --- | --- |
| `.font-editorial` | `Instrument Serif` | Page mastheads, daily briefings, Intel lead headlines, Friday welcome |
| `.font-display` | `Space Grotesk` | Section titles, architectural headers, KPI figures |
| `.font-sans` | `Inter` | UI controls, conversation prose, descriptions |
| `.font-mono-tabular` | `IBM Plex Mono` (`tabular-nums`) | Timestamps, token counts, latencies, keyboard shortcuts, eyebrows |
| `.font-hand` | `Caveat` | Sparingly for personal margin notes and time-aware greetings |

Use fluid `clamp()` sizing (`.heading-masthead`, `.heading-page`, `.heading-kpi`) so typography scales gracefully from 390px mobile to 1920px+ ultrawide displays.

## 3. Shared Primitives

Prefer AOI's shared primitives over ad-hoc markup:
- `EditorialPageHeader` (`src/components/ui/editorial-header.tsx`) — consistent masthead with eyebrow, display title, optional subtitle, and right-aligned actions.
- `AnimatedTabs` (`src/components/ui/animated-tabs.tsx`) — spring `layoutId` segmented/underline tabs respecting `prefers-reduced-motion`.
- `MetricReadout` (`src/components/ui/metric-readout.tsx`) — tabular hairline-divided KPI strips instead of boxed card grids.
- `Button` (`src/components/ui/button.tsx`) and `Badge` (`src/components/ui/badge.tsx`).

## 4. Anti-AI-Slop Checklist

Before shipping any UI change, verify:
1. No repetitive identical SaaS KPI card grids where a hairline metric strip or purposeful visualization fits better.
2. No decorative glassmorphism (`backdrop-blur`) over dark solid surfaces unless floating over a live canvas/map.
3. No fake/placeholder telemetry or invented status metrics — degraded/offline states must be honest.
4. Every interactive element has visible `:focus-visible` outlines and ≥ 44px touch targets on mobile.
5. All animations honor `prefers-reduced-motion`.
