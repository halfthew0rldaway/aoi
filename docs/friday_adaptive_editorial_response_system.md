# Friday — Adaptive Editorial Response Experience

**Status:** Implemented and verified locally (**not committed, pushed, or deployed**).
**Reference Benchmark:** `EditorialWeatherCard` (`src/components/chat/EditorialWeatherCard.tsx`).
**Design Identity:** Memphis Group 1981 + Editorial (`Instrument Serif` + `Space Grotesk` + `Inter` + `IBM Plex Mono`; Warm Cream `#FFF7E8` light / Warm Aubergine `#242027` dark).

---

## 1. Existing Architecture Audit

- **Message pipeline:** `FridayChatView.tsx` → `ChatMessageRow.tsx` → `MessageContent.tsx` → `AdaptiveResponseBlocks.tsx`.
- **Cache & allowlist:** `bridge/ui_block_cache.py` (`ALLOWLISTED_BLOCK_TYPES`, `extract_aoi_blocks`).
- **Prompt & tool routing:** `bridge/friday_chat.py` (includes `weather_only_fast_path` delegating to `bridge/weather_intelligence.py`, plus `ADAPTIVE EDITORIAL UI (\`aoi-block\`)` system guidance).
- **Existing issues found:**
  1. Legacy `AdaptiveResponseBlocks.tsx` blocks (`editorial_spread`, `curated_cards`, `code_diff`, `scenario_calculator`, `news_digest`) used hardcoded dark colors (`bg-[#0d0d11]`, `bg-[#0e0e13]`, `bg-[#0a0b0f]`, `bg-[#0c0d12]`, `border-white/[0.11]`), breaking Warm Cream light mode and Memphis outline cohesion.
  2. No unified intent classifier covering the 11 response categories (News, Weather, Tech Comparison, System Health, Project Progress, Academic, Finance, Travel, Troubleshooting, Daily Briefing, General).
  3. No deterministic real-data builders for `system_health_brief` (from `probe_device_ecosystem()`) or `news_editorial` (from sourced Intel/web items).
  4. No code-split registry or React ErrorBoundary fallback isolating category renderers from the main chat bundle.

No parallel chat interface, redundant daemon, or duplicate backend service was introduced.

---

## 2. New Response-Rendering Architecture

Clear separation of concerns across backend and frontend:

| Layer | File | Responsibility |
| --- | --- | --- |
| Intent classifier & real-data builders | `bridge/adaptive_response.py` | Pure domain module (zero API imports, zero LLM calls). Classifies into 11 categories + complexity tiers; builds validated blocks strictly from real probe/article payloads. |
| Block allowlist & cache | `bridge/ui_block_cache.py` | Allowlists all 10 rich editorial types + 11 legacy types (`21` total). |
| LLM prompt guidance | `bridge/friday_chat.py` | Guides Friday to emit at most one compact `aoi-block` using verified facts only, keeping casual questions plain prose. |
| Typed contracts | `src/components/chat/editorial/types.ts` | Strict TypeScript unions for all 9 new categories + shared source/metric types. |
| Runtime validator & URL sanitizer | `src/components/chat/editorial/validate.ts` | Rejects malformed/incomplete payloads (`null` fallback to prose) and strips non-`https?://` URLs. |
| Shared Memphis primitives | `src/components/chat/editorial/primitives.tsx` | `RichResponseShell`, `EditorialHero`, `MemphisSectionHeader`, `MetricStrip`, `StatusBadge`, `TactileCard`, `AnimatedBar`, `SourceAttributionBar`, `ExpandableDetails`, `FollowUpChips`, `RichResponseFallback` (ErrorBoundary). |
| Lazy declarative registry | `src/components/chat/editorial/registry.tsx` | `React.lazy` code-split dispatch wrapped in `Suspense` skeleton + `RichResponseFallback`. |
| Chat integration | `src/components/chat/AdaptiveResponseBlocks.tsx` & `MessageContent.tsx` | Dispatches new categories to `EditorialBlockRegistry`, keeps `editorial_weather` unchanged, upgrades legacy blocks to Warm Cream / Warm Aubergine tokens, and hides partial `aoi-block` JSON while streaming. |

---

## 3. Intent Classification & Presentation Selection

`classify_response_intent(user_message, tools_invoked=None)` maps prompts to `{category, preferred_block, complexity, should_render_rich, language, reason}`:

1. **News & current events** → `news_editorial` (`time_sensitive`)
2. **Weather & commute** → `editorial_weather` (`time_sensitive`, handled by `weather_intelligence.py`)
3. **Hardware & product comparison** → `tech_comparison` (`comparison`)
4. **System health & infrastructure** → `system_health_brief` (`data_rich`)
5. **Project & dev progress** → `project_brief` (`action_oriented`)
6. **Academic & learning** → `academic_lesson` (`explained`)
7. **Personal finance & expenses** → `finance_brief` (`data_rich`)
8. **Travel & itinerary** → `travel_itinerary` (`interactive`)
9. **Technical troubleshooting** → `diagnostic_report` (`action_oriented`)
10. **Daily personal briefing** → `daily_briefing` (`time_sensitive`)
11. **General / casual / short definitions** → `plain_prose` (`simple`, `should_render_rich: False`)

Guards prevent false triggers:
- Greetings (`"halo"`, `"hi"`, `"ok makasih"`) and short definitions (`"apa itu HTTP?"`, `"what is DNS?"`) always stay plain prose.
- Single-device complaints (`"kenapa laptop gw lemot banget"`) route to `diagnostic_report` rather than `tech_comparison`.

---

## 4. Category-Specific Visual Implementations

Each renderer uses a **distinct composition** rather than one repeated card grid:

- **News Editorial (`NewsEditorialCard.tsx`):** Digital newsroom masthead + asymmetric 7/5 hero lead story & numbered supporting wire column + explicit evidence badges (`Confirmed`, `Analysis`, `Allegation`, `Speculation`) + horizontal/responsive developing timeline + clickable source bar.
- **Weather & Commute (`EditorialWeatherCard.tsx`):** Reference benchmark preserved intact (asymmetric hero plaque, overview strip, interactive stop switcher, hourly timeline, recommendations, collapsible BMKG/Open-Meteo reconciliation).
- **Hardware & Tech Comparison (`TechComparisonCard.tsx`):** Side-by-side product plaques + `layoutId` spring tabs (`Overview` / `Benchmarks` / `Specs`) + zero-rooted horizontal benchmark bars explicitly tagged `Mfr Spec` / `Benchmark` / `Estimate` + compatibility warnings & verdict strip.
- **System Health (`SystemHealthCard.tsx`):** Status hero banner + hairline CPU/RAM/Disk/RTT strip + interactive node ledger (orphan-free spans) beside an inline SVG hub-and-spoke topology map + expandable incidents/unavailable integrations drawer.
- **Project Progress (`ProjectBriefCard.tsx`):** Completion hero bar (computed honestly from actual tasks) + test/deploy status row + horizontal/grid milestone track + 3-lane compact Kanban strictly separating `Completed`, `In Progress`, and `Planned / Blocked`.
- **Academic Lesson (`AcademicLessonCard.tsx`):** Magazine concept opener + `Lesson` / `Flashcards` / `Quiz` spring tabs + flip-to-reveal flashcards + interactive self-check quiz with instant rationale.
- **Finance Brief (`FinanceBriefCard.tsx`):** Restrained ledger hero with explicit `Connected Data` vs `User-Provided` provenance badge + proportional category bars + recurring bills table + cash-flow trend strip.
- **Travel Itinerary (`TravelItineraryCard.tsx`):** Destination hero + ordered schematic corridor strip (explicitly labeled non-GPS) + spring day-selector tabs + vertical itinerary timeline with honest budget/traffic notes.
- **Diagnostic Report (`DiagnosticReportCard.tsx`):** Severity hero + observed evidence strip + ranked causes explicitly distinguishing `Confirmed` / `Likely` / `Hypothesis` + risk-tagged repair steps + interactive verification checklist.
- **Daily Briefing (`DailyBriefingCard.tsx`):** Asymmetric Today Bento uniting weather snippet, focus slot, priority agenda, reminders (PocketDock/ReminderService ownership preserved), active projects, and next actions.

---

## 5. Memphis + Editorial Design System

- **Typography locked:** `Instrument Serif` headlines, `Space Grotesk` structural titles/tabs, `Inter` body copy, `IBM Plex Mono` (`font-mono-tabular`) metrics/timestamps.
- **Dual palette cohesion:** All components consume semantic Warm Cream (`#FFF7E8`) / Warm Aubergine (`#242027`) variables (`--surface-1`, `--surface-2`, `--memphis-ink-border`, `--memphis-shadow`, `--status-*`). Legacy hardcoded dark hexes in `AdaptiveResponseBlocks.tsx` were migrated to semantic tokens.
- **Controlled color blocking:** Category-specific 4-segment Milan 1981 top strip + single right hero plaque with subtle dot matrix — patterns never sit behind dense body text or table rows.

---

## 6. Layout Composition Strategy

- Full wide-to-edge alignment inside Friday Chat matching the composer (`px-2.5 sm:px-4 lg:px-5`).
- Asymmetric splits (`7/5` Newsroom, `8/4` & `9/3` EditorialHero, `7/5` System Health ledger + topology map, `4/5/3` Today Bento), tabbed multi-view spreads (`TechComparison`, `AcademicLesson`, `TravelItinerary`), Kanban lanes (`ProjectBrief`), and dynamic grids (`<= 4` milestones/timeline items expand evenly across full width instead of leaving dead horizontal space).

---

## 7. Motion & Interaction Implementation

- Reuses installed `motion/react` (`useReducedMotion()` gated across every component — zero new dependencies added).
- Entrance fade/slide (`y: 8 → 0`, `240ms`), `layoutId` spring tab indicators, zero-rooted animated magnitude bars, subtle `TactileCard` hover lift (`y: -2`), smooth `AnimatePresence` accordions, flashcard flips, quiz grading, and interactive node topology selection.
- Streaming responses hide partial ```` ```aoi-block ```` fences until complete so raw JSON never flashes mid-stream.

---

## 8. Responsive Behavior & Accessibility

- Validated across `1440px` desktop (dark & light) and `390px` mobile portrait with `0px` horizontal overflow.
- Semantic `<article>`, `<section>`, `role="tablist"` / `role="tab"` / `aria-selected`, `aria-pressed`, `aria-expanded`, keyboard focus rings, and zero hover-only actions.

---

## 9. Performance Considerations (Code-Split Lazy Chunks)

Every new category renderer compiles into its own tiny lazy chunk via `React.lazy`:

| Chunk | Raw | Gzip |
| --- | --- | --- |
| `DailyBriefingCard` | `6.26 kB` | `1.76 kB` |
| `FinanceBriefCard` | `5.51 kB` | `1.91 kB` |
| `DiagnosticReportCard` | `5.50 kB` | `1.97 kB` |
| `ProjectBriefCard` | `7.86 kB` | `2.07 kB` |
| `TravelItineraryCard` | `6.32 kB` | `2.09 kB` |
| `NewsEditorialCard` | `8.94 kB` | `2.49 kB` |
| `AcademicLessonCard` | `7.53 kB` | `2.54 kB` |
| `SystemHealthCard` | `8.10 kB` | `2.71 kB` |
| `TechComparisonCard` | `9.69 kB` | `2.99 kB` |

No overlapping libraries were added; `recharts` was avoided inside chat cards to keep chat bubbles free of heavy ResizeObserver churn.

---

## 10. Before & After Examples

- **System Health (`probe_device_ecosystem`):**
  - *Before:* Flat prose list of Tailscale node dicts and latency numbers.
  - *After:* `build_system_health_block()` emits `system_health_brief` with a severity-colored hero plaque, hairline CPU/RAM/Disk strip, clickable node ledger, live SVG hub-and-spoke topology map, and expandable incidents drawer — strictly from real probe readings (`build_system_health_block({})` returns `None`).
- **News (`query_intel_nodes` / sourced web items):**
  - *Before:* Generic `news_digest` dark card with no evidence-kind labeling or developing timeline.
  - *After:* `build_news_editorial_block()` emits `news_editorial` with URL sanitization, deduplication, asymmetric 7/5 hero + numbered wire column, `Confirmed`/`Analysis`/`Speculation` badges, and responsive developing timeline.
- **Tech Comparison / Academic / Finance / Travel / Diagnostics / Project / Daily Briefing:**
  - *Before:* Forced into generic Markdown tables or dark-only `editorial_spread`/`curated_cards`.
  - *After:* Dedicated Memphis + Editorial compositions tailored to each task (tabs, zero-rooted benchmark bars, Kanban lanes, flip flashcards, graded quizzes, ordered route schematic, ranked causes, Today bento).

---

## 11. Tests & Visual QA Results

- **Backend pytest:** `59 passed in 0.76s` (`test_adaptive_response.py`, `test_editorial_weather_intelligence.py`, `test_weather_intelligence.py`, `test_ui_block_cache.py`).
- **Frontend typecheck:** `npm run typecheck` exited `0` (0 errors).
- **Frontend Vitest:** `13 passed, 0 failed` across 3 files (`AdaptiveEditorialSuite.test.tsx`, `EditorialWeatherCard.test.tsx`, `editorial.test.tsx`).
- **Production build:** `npm run build` exited `0` (re-verified after final v2 visual polish edits; `dist/assets/*Card-*.js` sizes above measured directly from the build output with gzip level 9).
- **Visual QA (2× Retina headless Chrome CDP):**
  - Inspected `ed-tech-light-1440.png` (`overflow=0px`), `ed-news-mobile-390.png` (`overflow=0px`), `ed-health-dark-1440.png` (caught hub label overflow & odd node gap → fixed in `SystemHealthCard.tsx`), and `ed-project-dark-1440.png` (caught dead right gap on 4 milestones → fixed in `ProjectBriefCard.tsx` and `NewsEditorialCard.tsx`).
  - v2 recaptures (`ed2-health-dark-1440.png`, `ed2-project-dark-1440.png`) confirm the System Health and Project Brief fixes. `ed2-news-light-1440.png` (`17.6 KB`) captured before the lazy chunk finished painting and was unreadable in image inspection; `NewsEditorialCard` rendering was verified via `ed-news-mobile-390.png` (`overflow=0px`).

---

## 12. Remaining Limitations & Honesty Disclosure

- **Implemented & locally verified:** Intent classifier (`11` categories), deterministic builders for `system_health_brief` & `news_editorial`, `9` lazy-loaded category renderers + preserved `EditorialWeatherCard`, modernized legacy `AdaptiveResponseBlocks`, `ui_block_cache` allowlist, strict runtime validator & ErrorBoundary fallback, tests, and local multi-viewport visual QA.
- **Not mocked / still unavailable:**
  - **Automatic deterministic tool wiring for Finance, Travel GPS maps, and Project boards inside `friday_chat.py`:** Those categories render structured `aoi-block` output when the LLM formats connected/user-provided data; no fake bank connector, GPS map API, or unconfigured telemetry source was invented.
  - **Auto-attaching `system_health_brief` on every `check_all_devices_health` turn:** The deterministic builder (`build_system_health_block` / `compose_adaptive_tool_block`) is implemented and unit-tested, while keeping `friday_chat.py`'s existing live turn flow untouched until Bleu authorizes wiring/deploying it.
  - **Live VPS deployment:** Kept strictly local per Phase 11 instructions (no commit, push, or deploy).
  - **Manual screen-reader walkthrough (NVDA/VoiceOver):** ARIA semantics are implemented and tested via RTL, not audited manually with assistive speech.

---

## 13. Critical Addendum — Universal Context, Data Adaptability & Location-Agnostic Rich Responses

### Verified Root Causes of `"Cek Waluya aja"` → `"I retrieved the requested data, but couldn't write a complete summary."`
1. **Unbound `usage_report()` crash in fresh follow-up reuse (`bridge/friday_chat.py`):** The `weather_context_followup` fast path called `usage_report()` before `def usage_report()` was defined, raising `UnboundLocalError` that was silently swallowed by `except Exception: pass` — causing fresh follow-ups to fall through instead of serving the cached single-location card. Fixed to call `execution_budget.usage_report()` and log failures.
2. **Dropped retrieved weather data on contextual follow-ups (`bridge/friday_chat.py`):** Prompts like `"Cek Waluya aja"` omit `"cuaca"`/`"weather"`, so `_is_weather_request` returned `False`, `"check_commute_weather"` was absent from `required_read_tools`/`attempted_read_tools`, `append_weather_evidence()` silently skipped attaching `weather_tool_result`, and empty model synthesis emitted the generic `"I retrieved the requested data, but couldn't write a complete summary."` string. Fixed by adding `_is_contextual_weather_followup()`, narrowing contextual weather follow-ups to the weather fast path, removing the `attempted_read_tools` gate from `append_weather_evidence()`, and replacing both empty-synthesis fallbacks (direct router and Ollama) with `_format_weather_tool_result()`.
3. **Plain-text follow-up downgrade (`bridge/weather_intelligence.py`):** Previously, `answer_weather_followup_from_context()` returned a single bare prose sentence instead of a complete single-location `editorial_weather` card. It now emits a full `editorial_weather` block (`route_label: null`, `role: "point"`, zero route cards), plus subset comparison (`"Bandingin yang kedua sama yang pertama"`) and anaphoric (`"lokasi yang tadi"`) support.
4. **Real-world geocoding & regional gaps (`bridge/web_intel/weather.py`, `bridge/weather_intelligence.py`):**
   - Open-Meteo `language=id` returns Indonesian capitals prefixed as `"Kota Bandung"`, `"Kota Surabaya"`, `"Kota Denpasar"` alongside minor namesake villages; `_resolve_location()` now strips administrative prefixes on both query and candidate names and uses population + `PPLC`/`PPLA` dominance only when unambiguous (keeping peers like `Springfield` and `Lemahabang` honestly `ambiguous`).
   - Removed Indonesia-only rejection and hardcoded `Asia/Jakarta` / `WIB` assumptions: Open-Meteo requests `timezone=auto`, preserves `country_code`/`admin1`/`admin2`/`timezone`/`timezone_abbreviation`/`utc_offset_seconds` through `_weather_location_evidence()`, renders `WIB`/`WITA`/`WIT`/`JST`/`GMT`/etc., and supports `metric` and `imperial` units.
   - Fixed empty-collection crash (`max() arg is an empty sequence` when `locations`/`stops` is empty) and raised multi-location capacity from `6` to `12`.

### Cross-Category Generalization
- **Universal entity continuity (`bridge/adaptive_response.py`):** Added `resolve_entity_reference()` resolving names, ordinals (`"yang pertama"`, `"yang kedua"`, `"yang terakhir"`), and anaphoric references across `editorial_weather`, `tech_comparison`, `news_editorial`, `system_health_brief`, `project_brief`, `travel_itinerary`, and `finance_brief`.
- **Variable-cardinality schemas & renderers (`src/components/chat/editorial/validate.ts`, `EditorialWeatherCard.tsx`, renderers):**
  - `EditorialWeatherCard`: omits empty metric cells, supports `°F`/`mph` and dynamic timezones, handles 1 to 12 stops, dynamic warning labels.
  - `TechComparisonCard`: supports 1-product spotlight (`products.length >= 1`, hides comparison table/spec tab when singular).
  - `ProjectBriefCard`: supports taskless milestone/summary overviews (shows `—` instead of fake `0%`, hides empty 3-lane Kanban).
  - `FinanceBriefCard`: accepts bills-only, cashflow-only, or metrics-only briefs; locale/currency-aware formatting (`Rp`/`IDR`, `$`, `€`, `£`, `¥`).
  - `SystemHealthCard`: supports single-node hub and `>6`-node overflow indicator (`+N more in ledger`).
  - `NewsEditorialCard`: explicitly labels single-source reports (`Single verified source` / `1 sumber terverifikasi`).
  - `DiagnosticReportCard` & `TravelItineraryCard`: handle empty `causes` or empty `days` cleanly when other sections exist.
- **Verification (kept local — uncommitted, unpushed, undeployed):**
  - Backend pytest: `71 passed in 1.59s` across `test_universal_adaptability.py` (incl. end-to-end `stream_friday_chat` regression for `"Cek Waluya aja"` fresh + stale empty-synthesis), `test_editorial_weather_intelligence.py`, `test_weather_intelligence.py`, `test_adaptive_response.py`, `test_ui_block_cache.py`.
  - Backend pytest: `103 passed in 2.93s` across `test_universal_adaptability.py`, `test_weather_intelligence.py`, `test_editorial_weather_intelligence.py`, `test_adaptive_response.py`, `test_ui_block_cache.py`, and `test_budget_and_pairing.py` (earlier 3 stale assertions in `test_budget_and_pairing.py` were resolved in `574a90e`).
  - Live public provider checks re-verified (2026-12-21): `Waluya` (`26.5°C`, `GMT+7`), `Bandung` (`24.3°C`, `GMT+7`), `Surabaya` (`26.6°C`, `GMT+7`), `Denpasar` (`26°C`, `GMT+8`), `Jayapura` (`25.9°C`, `GMT+9`), `Tokyo` (`1.6°C`, `GMT+9`), `London` (`7.6°C`, `GMT`), `Springfield` (`ambiguous`), and `ZzzNoSuchCity999` (`unavailable`).
  - Post-pull hardening (`bridge/friday_chat.py`): upgraded `requested_read_fallback_text()` so a completed `check_all_devices_health` probe emits a grounded `system_health_brief` visual report instead of the generic `"couldn't produce a grounded summary"` apology when synthesis text is empty.

---

## 14. Post-Pull Audit, Theme Cohesion Fixes & Interactive Polish Pass

Following the fast-forward pull at `574a90e`, a full audit inspected every chat renderer, legacy block, schema validator, and rendered 2× Retina screenshot across desktop and mobile viewports:

### Fixed Defects
1. **Eliminated remaining Bright-Mode dark leaks in chat & legacy blocks:**
   - `src/components/chat/MessageContent.tsx`: migrated `CodeBlock` (`bg-[#090b10]`, `text-[#e4e4e7]`, `text-[#4ade80]`), `MediaEmbedCard` (`bg-[#0e0f14]`, `bg-[#07080c]`, `bg-white/[0.02]`, `border-white/15`), and `blockquote` (`bg-white/[0.025]`) to semantic Warm Cream / Warm Aubergine tokens (`--code-bg`, `--surface-1`, `--surface-2`, `--surface-inset`, `--memphis-ink-border`, `--status-success`).
   - `src/components/chat/AdaptiveResponseBlocks.tsx`: migrated all remaining dark-only classes (`bg-[#141218]`, `bg-[#1c1822]`, `bg-[#111116]`, `bg-white/[0.02]`, `bg-white/12`, `border-white/10`, `border-white/[0.11]`, `divide-white/[0.07]`, `divide-white/[0.08]`, `divide-white/[0.06]`, `bg-red-950/35`, `bg-emerald-950/35`) across `code_diff`, `news_digest`, `curated_cards`, `editorial_summary`, and `comparison` to theme-aware tokens.
2. **Mobile studio header clipping (`390px`):**
   - `src/components/chat/FridayChatView.tsx`: allowed `.floating-studio-dock` and its right action cluster to wrap cleanly below `lg` (`flex-wrap lg:flex-nowrap`) so `Chat / Pinboard / Deck / Studio / Usage / Engine / Voice` never clip on narrow portrait viewports while preserving the single-row desktop pill and unclipped popovers.
3. **Flaky lazy-chunk test timeouts:**
   - `src/components/chat/__tests__/AdaptiveEditorialSuite.test.tsx`: added explicit `{ timeout: 5000 }` on `React.lazy` `waitFor` assertions to eliminate spurious 1000ms timeouts under parallel jsdom load (fixed `academic-lesson-card` and `daily-briefing-card` baseline failures).

### Interactive, Accessibility & Resilience Upgrades
- **`NewsEditorialCard.tsx`:** Added `onError` graceful fallback hiding broken remote hero images instead of rendering a broken image icon, and connected supporting wire rows to `fridayCharacterController` hover events (`article.hover_enter` / `article.hover_leave`).
- **`SystemHealthCard.tsx`:** Made SVG `NodeTopologyMap` hub and spoke nodes keyboard-accessible (`role="button"`, `tabIndex={0}`, `aria-label`, `aria-pressed`, `Enter`/`Space` activation).
- **`AcademicLessonCard.tsx`:** Added flashcard keyboard arrow navigation (`ArrowLeft`/`ArrowRight`), subtle card flip transition, live quiz score counter (`Skor: X/Y benar` / `Score: X/Y correct`), and one-click `Reset Quiz` / `Ulang Kuis`.
- **`DiagnosticReportCard.tsx`:** Added one-click Copy button with checkmark confirmation on `step.command` blocks, plus live checklist completion progress (`done/total`) with animated teal progress bar.
- **`TechComparisonCard.tsx`:** Highlighted the leading value per benchmark metric (`Lead` / `Unggul`) honoring `higherIsBetter` (only when values differ across `>= 2` products), with safe clamping for `0` / negative values.

### Verification (Local Only — Uncommitted, Unpushed, Undeployed)
- **TypeScript (`npx tsc --noEmit`):** 0 errors.
- **Vitest (`AdaptiveEditorialSuite`, `EditorialWeatherCard`, `UniversalEditorialAdaptability`, `chat`):** All tests passed (including new assertions for broken-image fallback, keyboard node selection, quiz score/reset, checklist progress, and benchmark leader pill).
- **Backend pytest (`test_adaptive_response.py`, `test_universal_adaptability.py`, `test_editorial_weather_intelligence.py`, `test_ui_block_cache.py`):** 29/29 passed in `3.20s`.
- **Production build (`npm run build`):** Passed cleanly; all 9 category renderers remain code-split (`5.90–10.64 kB` raw / `1.75–3.24 kB` gzip).
- **Playwright 2× Retina Visual QA:** Verified `0px` horizontal overflow across `1440×900` Bright, `1440×900` Dark (Warm Aubergine), and `390×844` Mobile Portrait, including full inspection of `NewsEditorialCard`, `TechComparisonCard`, `SystemHealthCard`, `DiagnosticReportCard`, and theme-aware `code_diff`.

## 15. News Editorial Flat-Response Fix (Local Only — Awaiting Approval)

- **Root Cause:** `bridge/friday_chat.py` never wired `classify_response_intent()`, `extract_news_items_from_tool()`, or a deterministic `append_news_evidence()` safety net; the model wrote strong analytical numbered prose (`Sumber:`, `Kenapa penting:`, `Dampak:`, `Status:`) without an `aoi-block` fence, `validate.ts` capped `stories` at `7` (truncating 10-story briefings), and `MessageContent.tsx` only deduplicated prose for `editorial_weather`.
- **Backend Pipeline Fix (`bridge/adaptive_response.py`, `bridge/friday_chat.py`):**
  - Added `NEWS_EDITORIAL_PROMPT_DIRECTIVE` (full `news_editorial` JSON schema) injected when `not voice_mode` and `classify_response_intent(last_user_message)["category"] == "news"`.
  - Added `extract_news_items_from_tool()` for `web_search`, `query_intel_nodes`, `list_intel_nodes`, `list_acquired_articles`, `hybrid_research`, `research_grounded`, `run_deep_research`, `fetch_webpage`, and `browse_page`, honestly distinguishing `snippet` vs `full_article`.
  - Upgraded `build_news_editorial_block()` (up to `12` stories, `editionLabel`, `generatedAt` WIB, `topics[]`, `accessNote`, `articleTitle`, `impact`, `statusText`, `extraSources[]`, and up to `16` rich `sources[]`).
  - Added `build_news_editorial_from_turn()` and `append_news_evidence()` across all 4 exit paths in `stream_friday_chat` (skipped in `voice_mode` and no-op when a valid `news_editorial` block already exists). Unattributed numbered lists are never elevated into news cards.
- **Frontend Renderer Rebuild (`NewsEditorialCard.tsx`, `types.ts`, `validate.ts`, `MessageContent.tsx`, `ChatMessageRow.tsx`):**
  - Rebuilt `NewsEditorialCard` into a Milan 1981 Memphis × Digital Technology Magazine with `NewsMasthead`, `NewsAccessBanner`, `NewsHeroStory` (image w/ `onError` fallback OR typography-led `#F04432` coral `01` cover poster), `NewsImpactPanel` (`Kenapa Penting` coral rail + `Dampak` cobalt panel + `Status`), varied `NewsSupportingStories` (1-story hero-only, 2–3 story asymmetric 2-col, 4–5 story `#02` wide horizontal spread + `#03–#05` expandable 3-col strip, 6–12 story pair + strip + compact `Arsip Kilat Tambahan` wire ledger), clickable `NewsTimeline` (responsive 5-col grid for 5 milestones), and `NewsSourceList` (`SNIPPET` / `ARTIKEL PENUH` ledger).
  - Updated `MessageContent.tsx` to strip duplicate numbered news prose before `news_editorial` blocks while preserving unrelated multi-tool headings (`### Rangkuman berita` / `### News`).
  - Fixed remaining dark-mode leak (`bg-[#0c0d12]/80` → `bg-[var(--surface-2)]/75`) on `ChatMessageRow.tsx`'s source references bar.
- **Verification (Local Only — Not Committed/Deployed):**
  - `npx tsc --noEmit`: 0 errors.
  - `pytest`: **108/108 passed** (`2.63s`), including 5 new tests for news extraction, Bleu's exact 5-story Indonesian prose upgrade, 10-story non-truncation, unattributed-list guard, and casual-chat guard.
  - `vitest`: **35/35 passed** across 4 test files (`AdaptiveEditorialSuite.test.tsx`: `9/9`, including 1/3/5/10-story layouts, snippet banner, expand toggle, timeline click, and deduplication).
  - `npm run build`: clean production build (`NewsEditorialCard-DbAZNMv_.js` `25.16 kB` / `6.19 kB` gzipped).
  - **Playwright 2× Retina Visual QA:** `0` console errors, `0px` horizontal overflow at `1440×900` Dark/Bright, `1920×1080` Ultrawide, and `390×844` Mobile; verified full spread width (`1341px` at `1440px`, `1821px` at `1920px`), Warm Cream Bright Mode (`rgb(255, 247, 232)` / `rgb(255, 253, 247)`), casual chat staying plain prose, and 1/3/5/10-story layout variety. Fixed 4 visual polish issues caught during QA (masthead pill/chip overlap, `items-start` grid alignment on expand, balanced `01` coral poster, and 5-column ultrawide timeline).
