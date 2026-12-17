# AOI — Professional Design Research & Architectural Reference

Curated design research grounding AOI's structural redesign across Dark Mode (*Obsidian Editorial Instrument*) and Bright Mode (*Editorial Porcelain & Warm Graphite*). Every reference below solves a concrete AOI layout, hierarchy, table, or density problem.

---

## 1. Editorial & Typography-Led Interfaces (5 References)

| Reference | Source / Gallery | What Makes It Effective | AOI Adaptation |
| --- | --- | --- | --- |
| **Instrument Studio / Editorial Monographs** | Fonts In Use / Awwwards | Pairs high-contrast condensed serif (`Instrument Serif`) for masthead statements with geometric grotesque (`Space Grotesk` / `Kanit`) for UI chrome; typography carries hierarchy without heavy boxes. | Use `Instrument Serif` mastheads + `Space Grotesk` section kickers + `IBM Plex Mono` tabular eyebrows across Friday, Personal OS, and Intel Feed. |
| **Read.cv** | Godly / SiteInspire | Single-column editorial spread with strict 65–75ch reading measure, hairline chronological markers, and generous negative space. | Apply disciplined reading measures (`max-w-4xl`) in Friday Main Room and chronological dispatch lists in Intel Feed instead of uniform card grids. |
| **Are.na** | SiteInspire / Godly | Neutral archival surfaces where content itself supplies color; calm border-hairline blocks with zero decorative chrome. | Strip nested rounded cards; rely on hairline `1px` rules (`--border-subtle`) and subtle tonal elevation (`--surface-1` vs `--bg-base`). |
| **The Economist / FT Digital Broadsheet** | Typewolf / Editorial | Clear lead story + secondary column hierarchy (8/4 asymmetric split) with metadata eyebrows and datelines. | Restructure Intel Feed into an 8/4 asymmetric editorial broadsheet (Lead Dispatch + Structured Briefing Index on left; Live Markets, Watchlists & Guardrails rail on right). |
| **Craft.do** | Mobbin / Land-book | Paper-like warmth in light mode (`#f5f2eb` / `#fbfaf6`), crisp typographic contrast, and tactile page rhythm. | Bright Mode uses warm archival porcelain + graphite ink (`#18181b`) instead of sterile `#ffffff` + `#000000`. |

---

## 2. Sophisticated Productivity Applications (5 References)

| Reference | Source / Gallery | What Makes It Effective | AOI Adaptation |
| --- | --- | --- | --- |
| **Linear** | Refero / Mobbin | Hairline-separated list rows, keyboard-first flow, whisper-quiet hover states (`2%` tint), zero card-in-card nesting. | Replace boxed task/capability/node cards with crisp hairline-divided `DataTable` and `EditorialList` rows. |
| **Raycast** | Mobbin / Refero | Command-palette-first discovery (`⌘K`) paired with clean segmented controls and instant keyboard navigation. | Keep `CommandPalette` fast and accessible from sidebar & top bar; reduce deep sidebar clutter. |
| **Notion** | Mobbin / Component Gallery | Modular page-level headers with inline property strips instead of separate KPI boxes. | Use horizontal hairline `MetricStrip` / `PropertyBar` directly under page mastheads. |
| **Things 3 / Fantastical** | Mobbin / Page Flows | Calm daily rhythm separating Today's commitments, upcoming deadlines, and secondary areas with clear typographic weight. | Rebuild Personal OS Today view into an asymmetric 8/4 editorial workbench (Today's Briefing + Priority Commitments on left; World State / Quick Capture / Goals rail on right). |
| **Arc / Dia** | Godly / Refero | Collapsible spatial sidebar with strict top-to-bottom zone hierarchy (Brand → Search → Primary → Scoped Systems). | Maintain strict 5-zone collapsible `LeftRail` with indexed sections (`01`–`03`) and single active indicator. |

---

## 3. Data-Heavy Dashboards & Operational Interfaces (5 References)

| Reference | Source / Gallery | What Makes It Effective | AOI Adaptation |
| --- | --- | --- | --- |
| **Vercel (Geist)** | Refero / Component Gallery | Strict 12-column grid alignment, hairline borders, crisp monochrome + single semantic status dot, zero decorative gradients. | Adopt unified 12-column `.aoi-grid-12` across Situation HUD, Self-Awareness, and Token & Ops Control. |
| **Stripe Dashboard** | SaaSFrame / Mobbin | Asymmetric primary chart + right-aligned summary column, clean left-aligned labels with right-aligned tabular numerals. | Align all numeric readouts (`tabular-nums`, right-aligned in tables) and give primary telemetry charts 7–8 columns. |
| **Datadog (DRUIDS)** | Component Gallery | Compact operational tables with status pills, monospace metrics, and progressive disclosure drawers instead of huge stacked cards. | Rebuild `SystemAwarenessView` host/service/database/capability inventories into real aligned `DataTable` views. |
| **Grafana** | Operational Design | Dedicated chart canvases with clean muted axes and generous vertical room so charts aren't cramped into tiny boxes. | Give `TelemetryChartsGrid` full 12-col / 8-4 breathing room with hairline headers. |
| **Cloudflare Dashboard** | SaaSFrame / Refero | Clear overview KPI band + tabbed operational sub-views with aligned action toolbars. | Keep Situation HUD cleanly segmented (`Telemetry & Pulse`, `Personal OS`, `Workers & Calendar`, `Ops, Mesh & Campus`) with recomposed grids inside each tab. |

---

## 4. Experimental Yet Usable Navigation & Layout (5 References)

| Reference | Source / Gallery | What Makes It Effective | AOI Adaptation |
| --- | --- | --- | --- |
| **Swiss International Grid (Müller-Brockmann)** | Awwwards / Godly | Mathematical 12-column rhythm, consistent gutter/margin discipline, intentional asymmetry (8/4, 7/5, 3/9). | Enforce shared `.aoi-page-shell` + 12-col grid so every heading, divider, and panel edge aligns to one common axis. |
| **Cosmos.so** | Godly / SiteInspire | Spatial exploration canvas with minimal floating chrome that stays out of the way of the content. | Keep Neural Graph spatial with pinned minimal instrument header and slide-over inspector. |
| **21st.dev / Motion Primitives** | 21st.dev | Spring `layoutId` tab indicators, subtle micro-interactions, accessible Radix primitives. | Use `AnimatedTabs`, `EditorialPageHeader`, `DataTable`, and `EditorialSection` consistently. |
| **Bloomberg Terminal Modern / Koyfin** | Financial UI | High-signal dense tabular strips separated by hairlines rather than rounded floating cards. | Use hairline-divided `MetricReadout` strips and structured financial/market tables. |
| **Linear / Vercel Settings** | Refero / Page Flows | Split-pane or clean horizontal-rule sections instead of nested boxed cards inside boxed cards. | Remove card-inside-card nesting across `SystemAwarenessView`, `PersonalOSPanel`, and `ControlCenterView`. |

---

## 5. Tables, Timelines & Complex Information Display (5 References)

| Reference | Source / Gallery | What Makes It Effective | AOI Adaptation |
| --- | --- | --- | --- |
| **TanStack / shadcn Data Table** | ui.shadcn.com / Component Gallery | Sticky header, left-aligned text, right-aligned tabular numbers, subtle row hover, clean pagination bar aligned to table edges. | Implement reusable `src/components/ui/data-table.tsx` (`DataTable`) with sorting, alignment, empty/loading states, and edge-aligned pagination. |
| **Linear Issue Timeline** | Refero | Consistent timestamp column on left, crisp vertical hairline rail, scannable event rows. | Use `TimelineList` primitive for changelogs, activity logs, and Personal OS timelines. |
| **Stripe Event Logs** | Mobbin | Monospace status/method badge + clean summary + right-aligned timestamp on single hairline row. | Apply to `ControlCenterView`, `SystemAwarenessView` changelog, and `CapabilitiesManagerView`. |
| **GitHub Actions / Releases** | Refero | Dense scannable inventory rows with clear primary title, muted secondary metadata, and right-aligned action buttons. | Apply to `CapabilitiesManagerView`, `VaultView`, and `PocketDockPanel`. |
| **Vercel Deployments Table** | Refero | Zero vertical borders, horizontal hairline dividers, consistent 44–48px row height, clear visual hierarchy. | Standardize all AOI operational tables to zero vertical borders + hairline horizontal dividers + `tabular-nums`. |
