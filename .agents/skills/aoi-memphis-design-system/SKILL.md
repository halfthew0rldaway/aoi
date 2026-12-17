---
name: aoi-memphis-design-system
description: Authoritative AOI Memphis Group 1981 Design System specification. Locks AOI's editorial typography (Instrument Serif + Space Grotesk + Inter + IBM Plex Mono) while enforcing Milan 1981 color fields, Bacterio squiggles, hard offset shadows, and Warm Cream / Warm Aubergine Dark palettes.
---

# AOI Memphis Group 1981 Design System Skill

Use this skill whenever creating, modifying, or auditing any UI surface in AOI Web (`d:\dev\aoi\aoi\src\`).

## 1. Locked Editorial Typography — NEVER Replace
- **Editorial Display & Page Headings:** `Instrument Serif` (`--font-editorial`, `.heading-masthead`, `.heading-page`)
- **UI Structure & Controls:** `Space Grotesk` (`--font-display`)
- **Body & Dense Content:** `Inter` (`--font-sans`)
- **Telemetry, Timestamps, Numbers, Badges:** `IBM Plex Mono` (`--font-mono`, `.font-mono-tabular`)
- **Forbidden:** NEVER replace these with pixel fonts (`Silkscreen`), arcade fonts, or cartoon typography. Memphis comes from **composition, color fields, Bacterio squiggles, geometry, outlines, and tactile press physics**, NOT from changing the editorial typography.

## 2. Milan 1981 Color System (Bright & Dark Memphis)
- **Bright Memphis (`data-theme="light"`):**
  - Canvas: Warm Cream `#FFF7E8` (`--bg-base`) with subtle coral dot matrix
  - Panels: Soft Ivory `#FFFDF7` (`--surface-1`) and Warm Neutral `#EADFCF` / `#F6EDE0`
  - Outlines & Hard Shadows: Deep Ink `#171717` (`--memphis-ink-border`, `--memphis-shadow`)
  - Color Fields: Strong Yellow `#FFD400`, Coral Red `#F04432`, Cobalt Blue `#315BEA`, Memphis Teal `#16A995`, Mint `#A9DCC8`, Lavender `#B59AE8`
- **Dark Memphis (`data-theme="dark"` — Warm Charcoal & Deep Aubergine, NEVER Cold Navy!):**
  - Canvas: Warm Charcoal `#19171B` (`--bg-base`)
  - Panels: Warm Aubergine `#242027` (`--surface-1`), Dark Plum `#302832` (`--surface-2`), Warm Inset `#211E22`
  - Outlines & Shadows: `#5A4C61` outlines + `#0D0B0E` hard offset shadows
  - Ink: Warm Cream `#FFF7E8` primary, `#D3C6C6` secondary
  - Accents: `#FFD400` Yellow, `#F04432` Coral, `#5475F0` Cobalt, `#25B8A3` Teal, `#A9DCC8` Mint, `#B59AE8` Lavender

## 3. Geometry, Patterns & Composition Rules
- **Bacterio Laminate (`.memphis-bacterio`) & Checkered Grid Strip (`.memphis-grid-strip`):** Use deliberately in split page headers, hero plaques, and empty states. **NEVER** place patterns directly behind dense body text or table rows — always mount text on solid ivory/aubergine plates.
- **Asymmetric Split Headers:** Pair solid editorial typography plates (left 8 cols) with expressive Memphis color-field + Bacterio + coral semicircle action zones (right 4 cols).
- **Tables (`DataTable`):** Crisp `2px` framed container with hard offset shadow, tinted header row, clean horizontal dividers, right-aligned tabular numerals, and zero shadows on individual rows.
