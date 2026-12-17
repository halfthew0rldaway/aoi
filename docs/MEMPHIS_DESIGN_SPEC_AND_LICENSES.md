# AOI — Memphis Design System Specification & Open-Source License Inventory

## 1. Reference Analysis: Antahonist Memphis UI Kit

- **Reference URL:** https://antahonist.itch.io/memphis-ui-kit (commercial pixel-art game UI kit by Antahonist).
- **Licensing Boundary:** Paid/commercial itch.io asset pack **NOT owned** by this repository. **Zero** raster assets, fonts, slices, or code from the kit are copied, scraped, or redistributed.
- **Visual DNA Adapted into Original CSS/SVG/React:**
  - Bold geometric silhouettes (squares, circles, triangles, stair-steps, zigzags, diagonal hatching).
  - Candy-colored semantic accents paired with high-contrast dark ink outlines (`1.5px`–`2px`).
  - Hard offset shadows (`2px`, `4px`, `6px` with zero blur) and tactile physical button depression (`translate(2px, 2px)` + shadow collapse on `:active`).
  - Four-theme contrast spirit adapted into two cohesive production modes:
    - **Bright Memphis:** Warm Cream (`#FBF6EC`) + Crisp White Panels (`#FFFFFF`) + Deep Ink (`#17161F`) outlines & hard shadows + Electric Teal (`#00B894`), Coral (`#FF5A5F`), Mustard (`#F6C324`), Cobalt (`#2F5BFF`), Lavender (`#8B5CF6`).
    - **Dark Memphis:** Deep Navy (`#0E1322`) + Graphite Panels (`#161D31`) + Crisp Light-Ink / Electric Outlines (`#38456A` / `#E9ECF5`) + Hard Deep-Ink Offset Shadows (`#05070E`) + Luminous Teal (`#2CE5C0`), Coral (`#FF6B70`), Mustard (`#FFD147`), Cobalt (`#5C85FF`), Lavender (`#B18CFF`).

---

## 2. Open-Source Component, Icon & Typography License Inventory

All resources used or adapted in AOI are verified permissive open-source licenses suitable for commercial and personal use:

| Source | Category | License | Usage in AOI |
|---|---|---|---|
| **Neobrutalism Components** (`ekmas/neobrutalism-components`) | Tactile hard-shadow button/card/table patterns | MIT | Architectural reference for hard-shadow press physics and outline tokens; implemented natively in AOI Tailwind v4 CSS & `src/components/memphis/`. |
| **8bitcn/ui** (`TheOrcDev/8bitcn-ui`) | Retro/geometric status & progress patterns | MIT | Architectural reference for segmented progress bars and geometric plaques; adapted for serious operational telemetry. |
| **Radix UI** (`@radix-ui/react-*`) | Accessible Dialog, Dropdown, ScrollArea, Tooltip | MIT | Already installed in `package.json`; restyled with Memphis outlines & shadows. |
| **Lucide React** (`lucide-react`) | Crisp vector iconography | ISC | Already installed in `package.json`; paired with `strokeWidth={2}` for Memphis visual weight. |
| **Motion** (`motion/react`) | Spring & reduced-motion transitions | MIT | Already installed in `package.json`; drives snappy geometric tab & panel entrances. |
| **Google Fonts** (`Kanit`, `Space Grotesk`, `Inter`, `IBM Plex Mono`, `Silkscreen`) | Typography | SIL Open Font License 1.1 (OFL) | Loaded via `index.html`: `Kanit` for bold Memphis display headings, `Space Grotesk` for UI structure, `Inter` for dense body copy, `IBM Plex Mono` for tabular telemetry, `Silkscreen` strictly for tiny decorative badges/stamps. |
| **Original AOI CSS/SVG Patterns** | Dot matrix, Swiss grid, diagonal stripes, zigzag divider | Original (Project-owned) | Implemented as lightweight inline SVG data URIs & CSS gradients in `src/index.css` (zero heavy raster assets). |

---

## 3. AOI Memphis Design Tokens & Rules

### Color Hierarchy
- **Primary Signal (Cobalt):** Interactive focus, active navigation, links, primary actions.
- **Playful Signature (Electric Teal + Coral + Mustard + Lavender):** Used purposefully for section markers, status chips, active indicators, and accent strips — **never** random rainbow colors on every card.
- **Semantic Status:**
  - Healthy / Operational → Electric Teal / Mint Green
  - Warning / Caution / Pending → Mustard Yellow
  - Error / Critical Alert → Coral Red
  - Intelligence / AI / Research → Lavender / Cobalt

### Borders & Hard Shadows
- **Standard Panel (`.surface-card`, `MemphisPanel`):** `2px solid var(--memphis-ink-border)`, `box-shadow: var(--shadow-memphis-md)` (`4px 4px 0 var(--memphis-shadow)`).
- **Inset Panel (`MemphisInsetPanel`):** `1.5px solid var(--border-default)`, no drop shadow, subtle dot or grid background.
- **Interactive Buttons (`MemphisButton`, `.aoi-btn-primary`, `.aoi-btn-secondary`):** `2px solid`, `box-shadow: var(--shadow-memphis-sm)` (`3px 3px 0`), hover lift (`-1px, -1px`), active press (`translate(2px, 2px)`, shadow `0 0 0`).
- **Tables (`DataTable`):** Crisp `2px` outer frame + hard offset shadow on the container only, clean `1px` horizontal row hairlines inside (zero heavy shadows on individual rows).
