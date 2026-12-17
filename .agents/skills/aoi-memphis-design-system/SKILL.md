---
name: aoi-memphis-design-system
description: Authoritative AOI Memphis Design System specification for all AOI Web UI changes. Enforces bold 1980s Memphis geometry reinterpreted as a modern, high-density personal intelligence OS across Bright Memphis and Dark Memphis themes.
---

# AOI Memphis Design System Skill

Use this skill whenever creating, modifying, or auditing any UI surface in AOI Web (`d:\dev\aoi\aoi\src\`).

## 1. Art Direction — Modern Memphis Personal OS
- **Identity:** 1980s Memphis design language (bold geometry, crisp outlines, hard offset shadows, candy accents, tactile press physics, lightweight geometric patterns) disciplined into a serious, information-dense personal intelligence operating system.
- **Anti-Patterns (Forbidden):**
  - Never revert to generic glassmorphic dark SaaS dashboards, soft diffuse drop shadows, or washed-out 1px gray boxes.
  - Never turn AOI into an unreadable pixel-art game menu (no pixel fonts for body text or tables).
  - Never assign random rainbow accents to every card; follow the semantic color hierarchy.
  - Never copy or redistribute assets from paid/commercial UI kits. Use only original CSS/SVG or verified MIT/Apache-2.0/SIL OFL resources.

## 2. Color System (Bright Memphis & Dark Memphis)
- **Bright Memphis (`data-theme="light"`):**
  - Canvas: Warm Cream `#FBF6EC` (`--bg-base`) with subtle dot pattern option
  - Panels: Crisp White `#FFFFFF` (`--surface-1`) and Soft Cream `#F3ECDD` (`--surface-2`)
  - Outlines & Hard Shadows: Deep Ink `#17161F` (`--memphis-ink`, `--memphis-shadow`)
  - Accents: Cobalt `#2F5BFF` (`--accent-signal`), Electric Teal `#00A88F` (`--memphis-teal`), Coral `#FF5A5F` (`--memphis-coral`), Mustard `#F6C324` (`--memphis-mustard`), Lavender `#8B5CF6` (`--memphis-lavender`)
- **Dark Memphis (`data-theme="dark"`):**
  - Canvas: Deep Navy `#0E1322` (`--bg-base`)
  - Panels: Graphite Navy `#161D31` (`--surface-1`) and Elevated Slate `#1E2742` (`--surface-2`)
  - Outlines: Crisp Light-Slate `#4A5B87` (`--memphis-ink-border`) and Hard Deep-Ink Shadow `#05070E` (`--memphis-shadow`)
  - Accents: Luminous Cobalt `#5C85FF`, Electric Teal `#2CE5C0`, Coral `#FF6B70`, Mustard `#FFD147`, Lavender `#B18CFF`

## 3. Typography Rules
- **Display & Major Headings:** `Kanit` (`--font-memphis`, weight 700–800, tight tracking `-0.02em`)
- **UI Structure & Section Titles:** `Space Grotesk` (`--font-display`)
- **Body & Dense Content:** `Inter` (`--font-sans`, minimum 13px body, never pixel fonts)
- **Telemetry, IPs, Timestamps, Numbers:** `IBM Plex Mono` (`--font-mono` + `.font-mono-tabular`)
- **Micro Registration Stamps / Tags Only:** `Silkscreen` (`--font-pixel`, `9px–10px` uppercase only, never paragraphs)

## 4. Geometry, Borders & Hard-Shadow Interaction Physics
- **Panels:** `2px solid var(--memphis-ink-border)` + `box-shadow: var(--shadow-memphis-md)` (`4px 4px 0 var(--memphis-shadow)`).
- **Buttons:** `2px solid var(--memphis-ink-border)` + `box-shadow: var(--shadow-memphis-sm)` (`3px 3px 0`). On `:hover` translate `(-1px, -1px)` with `4px 4px 0` shadow. On `:active` translate `(2px, 2px)` with `0 0 0` shadow.
- **Data Tables:** Keep professional density! Use a single `2px` framed container with `--shadow-memphis-md`, tinted bold header bar, `1px` crisp horizontal row dividers, right-aligned tabular numerals, and zero shadows on individual rows.
- **Patterns:** Use CSS utilities `.memphis-dots`, `.memphis-grid`, `.memphis-stripes`, and SVG `<MemphisDivider />` sparingly on headers, empty states, or shell chrome — never behind dense body text.

## 5. Shared Primitives (`src/components/memphis/` & `src/components/ui/`)
- Prefer `MemphisPanel`, `MemphisSectionMarker`, `MemphisDivider`, `EditorialPageHeader`, `EditorialSection`, `KeyValueStrip`, `DataTable`, `AnimatedTabs`, `Button`, `Badge`.
- Always respect `prefers-reduced-motion: reduce`, maintain WCAG 2.2 AA contrast in both Bright & Dark Memphis, and verify zero horizontal overflow across `1440px`, `1024px`, `768px`, and `390px`.
