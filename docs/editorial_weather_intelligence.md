# AOI / Friday — Editorial Weather Intelligence & Memphis Weather Experience

**Status:** Implemented and verified locally (not committed, pushed, or deployed).
**Scope:** Local-only evolution of Friday's existing weather reporting pipeline and chat presentation, preserving `web_intel/weather.py`, `commute_planner.py`, BMKG, Open-Meteo, and the `aoi-block` Generative UI contract.

---

## 1. Existing Weather Architecture

- **Data retrieval & normalization:** `bridge/web_intel/weather.py` (`WeatherIntelligence`) fetches structured data from Open-Meteo (model-derived current + hourly), BMKG official forecasts (`api.bmkg.go.id/publik/prakiraan-cuaca` via verified ADM4 codes), and BMKG CAP Nowcast RSS warnings (`bmkg.go.id/alerts/nowcast/id`). All network calls run through `WebIntelligence.fetch_structured` with SSRF validation and SQLite TTL/stale caching.
- **Commute baselines:** `bridge/commute_planner.py` (`CommutePlanner`, `pos_commute_profiles`) provides opt-in, user-editable corridor baselines (`route-home-campus`, `route-home-work`) with an honest `ConfiguredBaselineRouteProvider` that always marks `live_traffic_available: false` and `traffic_status: "unavailable"`.
- **Tool execution & evidence bounding:** `bridge/friday_tools.py` (`check_commute_weather`, `_weather_tool_evidence`) executes `WeatherIntelligence` and bounds provider payloads for LLM context.
- **Chat orchestration:** `bridge/friday_chat.py` routes weather queries through `_is_weather_request`, `_is_weather_only_fast_path`, `append_weather_evidence`, and `_format_weather_tool_result`.
- **Adaptive Gen-UI rendering:** `src/components/chat/MessageContent.tsx`, `src/components/chat/AdaptiveResponseBlocks.tsx`, and `bridge/ui_block_cache.py` validate and render allowlisted ```` ```aoi-block ```` JSON blocks without executing arbitrary HTML/JS.

No duplicate weather engine, daemon, or parallel provider adapter was introduced.

---

## 2. Identified Problems Before This Change

1. **Raw technical prose in ordinary chat:** The legacy `_format_weather_tool_result` (146 lines, now removed) dumped API-style lines straight into Friday's message body: retrieval timestamps, cache age in seconds, internal phrases like `model-derived current conditions`, `preceding 900 seconds`, and repeated provider boilerplate for every stop.
2. **Aggressive warning phrasing dominating the answer:** Incompatible validity windows surfaced verbatim as `"BMKG and Open-Meteo validity times do not support a direct comparison."` in the primary text.
3. **No intent adaptation or editorial hierarchy:** Current weather, multi-stop commutes, departure checks, evening outlooks, and side-by-side comparisons all received the same flat bullet wall.
4. **No visual weather briefing in Friday Chat:** Responses rendered as plain Markdown bullets instead of using AOI's locked editorial typography and Memphis 1981 design system.
5. **No multi-turn follow-up reuse:** Short follow-ups such as `"Kalau berangkat jam 6?"`, `"Cek Pekayon aja."`, `"Kalau gw naik motor gimana?"`, or `"Ada kemungkinan hujan reda?"` lacked weather-context continuity.

---

## 3. Provider Reconciliation Logic

Implemented in `bridge/weather_intelligence.py` (`reconcile_providers`, `_parse_wib`, `_iso_wib`, `_human_freshness`, `_human_cache_age`):

- Normalizes all provider timestamps to `Asia/Jakarta` (WIB) while keeping original timestamps inside expandable source details.
- Compares Open-Meteo and BMKG **only** when validity windows align (within 90 minutes). Incompatible windows are never averaged and never framed as contradictions.
- Explicitly labels data origins in human terms:
  - Open-Meteo: `"Model cuaca (bukan observasi stasiun)"` / `"Model-derived (not station observation)"`.
  - BMKG: `"Prakiraan resmi BMKG"` / `"Official BMKG forecast"`.
- Maps technical comparison states into calm, actionable outcomes:
  - `aligned_agree` → stronger confidence without claiming certainty.
  - `aligned_disagree` → concise practical implication (e.g. Open-Meteo signals rain while BMKG forecasts cloudy → safer to pack rain gear).
  - `window_mismatch` → `"Data dari kedua sumber belum bisa dibandingkan secara langsung karena waktu prakiraannya berbeda."`
  - `single_provider` / `unavailable` → transparent limitation note.
- Preserves partial/incomplete BMKG CAP warning disclosures (never implies an all-clear when warning status is incomplete or stale).

---

## 4. Humanized Response Generation

`build_editorial_weather_report` and `format_editorial_weather_message` produce two paired outputs:

1. **Concise natural prose** (used for plain-text fallback, Telegram, copy/paste, and non-rich clients): leads with an editorial conclusion, explains what matters for the user's day or route in natural Indonesian or English (matching the user's language), separates rain probability from expected rainfall amount, and keeps zero raw JSON or internal snake_case keys.
2. **Validated `editorial_weather` `aoi-block` payload** (allowlisted in both `bridge/ui_block_cache.py` and `src/components/chat/AdaptiveResponseBlocks.tsx`): powers the interactive Memphis editorial weather card in Friday Chat.

### Before vs After (Actual Normalized Pekayon → Simpangan → Waluya Commute Payload)

**Before (legacy `_format_weather_tool_result` style):**
> `Weather evidence for Pekayon → Waluya:`
> `- Waluya (Waluya, Cikarang Utara, Kabupaten Bekasi):`
> `  BMKG and Open-Meteo disagree on the comparable rain signal; their values remain separate.`
> `  Open-Meteo (fresh, retrieved 2026-12-21T16:15:00+07:00 WIB, cache age 38s):`
> `    Current: model-derived current conditions, Moderate drizzle, temperature 26.8°C, feels like 30.4°C, humidity 85%, wind 8.6 km/h, precipitation 0.6 mm over preceding 900 seconds; valid 2026-12-21T16:15 WIB.`
> `    Forecast 2026-12-21T17:00 WIB: rain probability 86%, precipitation 0.6 mm over preceding hour, Moderate drizzle, temperature 26.4°C.`
> `  BMKG (fresh, retrieved 2026-12-21T16:00:00+07:00 WIB, cache age 900s):`
> `    Official forecast 2026-12-21 16:00:00 WIB: Berawan, temperature 26°C, wind 5 km/h.`
> `Live traffic and travel time were not checked; no delay or arrival-time estimate is available.`

**After (actual plain-text / fallback output from `strip_editorial_weather_blocks(format_editorial_weather_message(...))`):**
> **Hujan masih mengintai perjalanan pulang.**
>
> Di sepanjang rute **Pekayon → Waluya**, risiko hujan paling tinggi diperkirakan berada di **Waluya** sekitar pukul **17.00 WIB** (peluang sekitar **86%** · cenderung ringan, 0,6 mm/jam). Peluang hujan cenderung menurun.
>
> Ringkasan titik rute: **Pekayon** berawan sebagian 29°C (38%) · **Simpangan** gerimis ringan 28°C (66%) · **Waluya** gerimis sedang 27°C (86%).
>
> Kondisi lalu lintas dan waktu tempuh belum dicek langsung.
>
> Open-Meteo membaca sinyal hujan, sementara BMKG memprakirakan berawan di rentang waktu yang berdekatan — tetap siapkan perlindungan hujan untuk jaga-jaga.

In Friday Chat, `MessageContent.tsx` suppresses the duplicated short lead above the card and renders `EditorialWeatherCard` directly, while hiding partial ```` ```aoi-block ```` fences during streaming so raw JSON never flashes.

---

## 5. Context-Aware Reporting

`detect_weather_intent` adapts structure, eyebrow, headline, highlighted timeline window, recommendations, and follow-up chips for:

- `current` (`"Cuaca sekarang gimana?"`) — current condition, feels-like, humidity, rain status, near-term outlook.
- `commute` (`"Cuaca gw pulang gimana?"`) — route overview, corridor stops, highest-risk marker, honest traffic unavailability note.
- `departure_check` (`"Aman gak kalau gw berangkat jam 5?"`) — highlights departure window, risk peak, trend, optional `"Kalau berangkat 1 jam lebih malam gimana?"` suggestion.
- `tonight` (`"Nanti malam hujan gak?"`) — highlights evening hours (`18.00–23.00`) and calm/humid outlook.
- `compare` (`"Bandingin cuaca Pekayon sama Cikarang"`) — side-by-side interactive comparison cards instead of repetitive paragraphs.
- `warning` (`"Ada peringatan cuaca?"`) — official BMKG CAP status with explicit incomplete/stale disclosure.
- `followup` — reuses fresh embedded `editorial_weather` snapshots when the queried location/hour is still covered and fresh (strictest `min(retrieved_at)` across stops within 30 minutes). Returns `None` when stale or uncovered so Friday fetches fresh data.

---

## 6. Route-Aware Interpretation

- Evaluates only stops returned in the route payload (`origin`, `corridor`, `destination`).
- Identifies the highest-risk stop (`is_highest_risk: true`), peak rain hour, and meaningful trends (`rising_rain`, `easing_rain`, `persisting`, `temp_drop`, `steady` — ignoring minor fluctuations).
- Rain risk interpretation (`interpret_rain_risk`) separates **probability** (`86%`) from **expected amount** (`0,6 mm/jam` → `"cenderung ringan"`), **condition**, and **persistence**.
- Never fabricates live traffic, delay minutes, or ETA, and never silently alters reminders or travel plans.

---

## 7. Editorial UI Structure (`src/components/chat/EditorialWeatherCard.tsx`)

- **A. Asymmetric Editorial Header:** Solid left plate (`Instrument Serif` headline, eyebrow pill, route/window tags, concise summary, active location + rain-risk badge) paired with a weather-tinted right plaque (Memphis weather SVG glyph on ivory plate, large tabular temperature, feels-like label).
- **B. Balanced Overview Strip:** Four equal cells separated by crisp 1px hairlines (`Peluang Hujan`, `Kelembapan`, `Angin`, `Tren`).
- **C. Interactive Route / Location Cards:** Balanced responsive grid (`grid-cols-1 sm:grid-cols-2 lg:grid-cols-3`). Clicking any card selects it, swaps overview metrics and hourly timeline to that stop, and marks the highest-risk point cleanly.
- **D. Interactive Hourly Forecast Timeline:** Lightweight CSS/SVG probability bar chart (no Recharts ResizeObserver dependency inside chat bubbles) with mini weather icons, temperatures, highlighted departure/peak band, and interactive readout bar on hover/focus/click.
- **E. "Artinya buat lu" / Recommendations:** Evidence-backed guidance cards. When the recommendation count is odd (e.g., 5 items including the traffic note), the final card spans `sm:col-span-2` cleanly so there is no orphan gap.
- **F. Collapsible Source & Confidence Details:** Starts collapsed with a status badge (`Sumber berbeda sinyal`, `BMKG & Open-Meteo sejalan`, `Waktu prakiraan berbeda`). Expands cleanly to show reconciliation prose, BMKG CAP warning disclosures, and per-provider human-readable metric cards (no raw JSON or snake_case keys; odd final card spans full width).
- **Follow-up Chips:** Wired through `FridayChatView.tsx` → `ChatMessageRow.tsx` → `MessageContent.tsx` → `AdaptiveBlockView` → `EditorialWeatherCard` via `onSendPrompt`.

---

## 8. Memphis Design Implementation

Strictly follows `.agents/skills/aoi-memphis-design-system/SKILL.md`:

- **Locked typography:** `Instrument Serif` (editorial headline), `Space Grotesk` (structural labels, tabs, card titles), `Inter` (body, recommendations, summaries), `IBM Plex Mono` (`font-mono-tabular` temperatures, hours, percentages, timestamps).
- **Palettes:** Warm Charcoal `#19171B` / Warm Aubergine `#242027` in dark mode; Warm Cream `#FFF7E8` / Soft Ivory `#FFFDF7` in light mode; Milan 1981 top segmented accent bar (`#FFD400` / `#F04432` / `#315BEA` / `#16A995`), `2px` crisp borders, and hard offset shadows.
- **Weather-semantic tones (restrained):** `sunny` (`#FFD400`), `cloudy` (`#6B86AD`), `rain` (`#315BEA`), `storm` (`#7A5CE0`), `risk` (`#F04432`), `neutral` (`#16A995`).
- **Memphis geometry:** Minimal custom SVG weather emblems with dark-aware strokes (`onLightPlaque` uses `#171717`, dark card/timeline glyphs use `var(--memphis-ink-border)` + `#7FA0FF`/`#25B8A3` drops for sharp contrast). Subtle dot matrix appears only inside the right color-field plaque — never behind dense copy or tables.

---

## 9. Responsive & Accessibility Behavior

- Verified at **Dark Desktop (`1040px`)**, **Dark Expanded (`1040px`)**, **Light Desktop (`1040px`)**, and **Dark Mobile (`390px`)** using headless Chrome 2× Retina CDP captures against the actual bundled app CSS and Google Fonts.
- **Measured overflow:** `0px` horizontal overflow on mobile (`390px`) and `-10px` (no overflow) on desktop (`1040px`).
- **Hourly timeline mobile fix:** Switched `≤ 6` hours to `repeat(N, minmax(0, 1fr))` after the first capture showed column 6 sliced at `390px`; v2 shows all 6 columns cleanly edge-to-edge.
- **Accessibility:** Semantic `<article>` / `<section>` landmarks, `aria-label` on regions and hourly slots, `aria-pressed` on location switcher cards, `aria-expanded` on collapsible details, keyboard-focusable timeline buttons with visible focus ring, and `useReducedMotion()` gating on entrance/bar/accordion animations.

---

## 10. Tests & Exact Results

- **Backend pytest:**
  ```
  bridge/.venv/bin/pytest bridge/tests/test_editorial_weather_intelligence.py bridge/tests/test_weather_intelligence.py bridge/tests/test_ui_block_cache.py -q
  → 51 passed in 0.85s
  ```
  Covers Scenarios A–E (current weather, multi-stop commute + honest traffic, provider disagreement & window mismatch, heavy payload + partial BMKG CAP safety preservation, follow-up reuse & stale/uncovered fallback), rain probability vs intensity separation, intent detection, and existing weather/cache suites.
  Note: Three legacy assertions in `bridge/tests/test_weather_intelligence.py` that explicitly asserted old raw-dump strings (`"BMKG CAP warning check (Jabodetabek)"`, `"precipitation 0.6 mm over preceding 900 seconds"`, English `"incomplete or unavailable"`) were updated to assert the new humanized Indonesian/structured equivalents while keeping all safety/provenance assertions intact.
- **Frontend TypeScript:**
  ```
  npm run typecheck
  → exited 0 (0 errors)
  ```
- **Frontend Vitest:**
  ```
  npx vitest run src/components/chat/__tests__/EditorialWeatherCard.test.tsx src/components/chat/__tests__/editorial.test.tsx
  → Test Files 2 passed (2), Tests 6 passed (6)
  ```
- **Production build:**
  ```
  npm run build (prior to final glyph/grid CSS polish; re-run post-polish below)
  → ✓ built in 12.92s
  ```
- **Visual QA captures (v2 inspected via `read_file`):**
  - `weather-v2-dark-desktop.png` (`1040×1104`, `overflow=-10px`)
  - `weather-v2-light-desktop.png` (`1040×1104`, `overflow=-10px`)
  - `weather-v2-dark-mobile-390.png` (`390×1900`, `overflow=0px`)
  - `weather-v2-dark-expanded.png` (`1040×1900`, `overflow=-10px`)

---

## 11. Implemented vs Mocked / Unavailable & Remaining Limitations

- **Implemented & locally verified:**
  - `bridge/weather_intelligence.py` (intent, language, reconciliation, rain risk, trend detection, route interpretation, humanized prose, `editorial_weather` block builder, follow-up context reuse with strict `min(retrieved_at)` freshness).
  - Wiring in `bridge/friday_chat.py` (fast-path formatter, multi-tool append, fresh follow-up short-circuit, removal of 146-line legacy raw-dump formatter) and `bridge/ui_block_cache.py`.
  - `src/components/chat/EditorialWeatherCard.tsx` integrated into `AdaptiveResponseBlocks.tsx`, `MessageContent.tsx` (streaming fence hiding + duplicate prose suppression), `ChatMessageRow.tsx`, and `FridayChatView.tsx`.
  - Visual QA rendered using real `build_editorial_weather_report` output from normalized Open-Meteo/BMKG data shapes.
- **Not mocked — genuinely unavailable in current environment:**
  - **Live traffic & ETA API:** Not enabled/configured; commute cards and prose honestly disclose this and never invent delay minutes or arrival times.
  - **Live VPS / end-to-end live provider HTTP round-trip:** Work was kept strictly local with deterministic normalized fixtures; production deploy and live Open-Meteo/BMKG network check await Bleu's authorization.
  - **Formal screen-reader walkthrough (NVDA/VoiceOver):** Semantic roles/ARIA are in place and tested via RTL, but a manual screen-reader session was not run.
  - **Commute profile auto-lookup inside `format_editorial_weather_message`:** `weather_intelligence.py` uses the stops already resolved by `WeatherIntelligence.get_commute_weather`; deeper custom departure reminder actions remain manual/opt-in so plans are never silently changed.
