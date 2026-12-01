# Reliable Weather and Tool Execution — Acceptance Report

**Production revision:** `799385f` on `main`

**CI:** [run 46660367333](https://github.com/halfthew0rldaway/aoi/actions/runs/46660367333) succeeded; deploy restarted `aoi.service`.

**Health:** `aoi.service` active; `/api/health` returned `ok: true`.

## Live weather and cache behavior

- Cikarang resolved to Waluya, Cikarang Utara, Kabupaten Bekasi, as a representative area. Open-Meteo returned model-derived current conditions of 27.1°C, 90% humidity, and overcast, retrieved at 20:26:53 WIB, valid at 20:15 WIB, cache age 0 seconds. BMKG separately returned its 20:00 WIB forecast of 26°C and clear conditions; the validity times did not support treating these as directly comparable observations.
- Pekayon resolved to Pekayon Jaya, Bekasi Selatan, Kota Bekasi, as a representative area. Its Open-Meteo data was retrieved at 20:26:54 WIB with a fresh cache entry. Route forecasts retain separate provider validity and source metadata; live traffic remains unavailable.
- Cache-only “last update” returned BMKG CAP Nowcast at 20:27:02 WIB and Open-Meteo/BMKG forecast retrievals at 20:26:55 WIB, with ages 0 and 7 seconds. The metadata query made no provider request.
- Weather cache TTLs are 15 minutes for Open-Meteo, 3 hours for BMKG forecasts, and 5 minutes for CAP warnings. Stale fallback remains bounded and labeled.
- The live BMKG warning lookup was incomplete at acceptance time. Friday reported that it could not confirm an all-clear and did not invent an active warning.

Geographic mappings cover Indonesian names through coordinate geocoding and BMKG ADM4 where available. Verified local mappings include Waluya/Cikarang Utara and Pekayon/Bekasi Selatan; ambiguous Lemahabang names return candidates rather than an arbitrary location.

## Tool execution and time safety

- The mixed weather, schedule, and device-health request invoked all three requested reads. It completed in 5.0 seconds with 2 model requests, 3 tool calls, and 1 tool round; all three reads were marked complete. Schedule and device contents were omitted from the test report.
- An unavailable device-health read is now covered by a regression: Friday marks that read incomplete, preserves the other completed reads, and does not claim all devices are healthy.
- A 17:00 forecast queried after 20:00 is now refused as an elapsed window. A model-selected next-day window is refused unless the user explicitly says “besok/tomorrow” or “lusa.” Neither case is treated as a current observation or actionable future forecast.
- Requested-read results now survive provider synthesis retries; a rejected required read cannot silently fall back to an unsupported freeform answer. Usage reports separate model requests, tool calls, tool rounds, and requested/attempted/completed/incomplete reads.

## Verification and operations

- Local full backend suite after the forecast-window guard: **412 passed**, with 1 existing Starlette deprecation warning. After adding the unavailable-device regression, the relevant backend suites passed **86 tests**. Final CI backend tests passed with the added regression; final frontend typecheck, unit tests, and production build also passed.
- Local regression coverage includes provider failure, bounded stale-cache fallback, ambiguous locations, CAP failure, past-window refusal, overnight windows, and unavailable device health.
- Post-acceptance VPS snapshot: service `MemoryCurrent` 834,060,288 bytes, `MemoryPeak` 853,303,296 bytes, 10 tasks; system memory available 1,326,036 kB. This is a point-in-time snapshot, not an isolated per-request measurement.
- The first deploy attempt checked out code but Vite could not remove root-owned `/opt/aoi/dist/assets`. The deployment workflow now normalizes ownership only inside `/opt/aoi/dist` before building as `openclaw`; subsequent CI deployments succeeded.

## Remaining limits

Open-Meteo current conditions are model-derived rather than station observations. BMKG warning status may be unavailable, in which case no all-clear is inferred. Historical weather observations and live traffic/ETA data are not available through this path. Ambiguous places require the user to choose a candidate.
