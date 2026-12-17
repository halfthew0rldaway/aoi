---
name: aoi-visual-qa
description: >-
  Repeatable visual, responsive, accessibility, and build QA procedure for
  AOI Web. Use before completing any frontend redesign, layout change, or
  design-system update.
---

# AOI Visual & Responsive QA Checklist

Run this workflow after completing frontend changes and before reporting completion.

## 1. Automated Verification Gates

Run from `d:\dev\aoi\aoi`:
```powershell
npx tsc --noEmit
npx vitest run --maxWorkers=2 --reporter=dot
npm run build
```
All three must pass with zero errors.

## 2. Live Browser Responsive Audit

Start Vite dev server (`npm run dev -- --port 5173`) and inspect rendered pages across three viewports:
1. **Desktop**: `1440×900`
2. **Tablet**: `834×1194`
3. **Mobile**: `390×844`

Verify on each primary surface (`Friday`, `Situation`, `Intel Feed`, `Neural Graph`, `Token & Ops`):
- Zero horizontal scroll (`document.documentElement.scrollWidth <= window.innerWidth`).
- No clipped text, overlapping controls, or broken sticky headers.
- Clear visual hierarchy: one obvious focal point per view, clean spacing rhythm, readable contrast.
- Mobile bottom bar does not obscure composers, pagination, or primary CTAs.
- Sidebar collapse (`Ctrl+B`), Command Palette (`Ctrl+K`), and Mobile Sheet open/close cleanly.

## 3. Accessibility & Motion Checks

- All icon-only buttons have explicit `aria-label`.
- Active navigation item has `aria-current="page"`.
- Tab strips use `role="tablist"` / `role="tab"` / `aria-selected`.
- Dialogs use `role="dialog"` / `aria-modal="true"` and close on `Escape`.
- `prefers-reduced-motion: reduce` disables non-essential transitions and ambient animations.
