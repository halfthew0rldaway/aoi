# Native artifact generation: verification and profile

Date: 2026-11-29
Scope: current checkout and host only; no VPS files were changed.

## End-to-end result

The exact request, “Buatkan PDF resi pengiriman dummy yang rapi dan realistis, siap cetak,” was sent through the configured live DeepSeek provider and the authenticated local AOI chat API. The provider selected `deepseek-v4.1-flash:fast` and returned through the `remote_llm` route without fallback. The saved download was a valid one-page PDF, 54,048 bytes, with a 100 × 150 mm MediaBox, a dummy reference and a visible shipping disclaimer. The live route completed in 11,169 ms.

The provider initially selected generic A5 output and later invented COD, shop, phone, and carrier details in its response and filename. The server now canonicalizes this recognized dummy-label request to a neutral filename and the 100 × 150 mm shipping-label renderer, then forms the confirmation from metadata recorded by that renderer. The final live response matched the generated sender, recipient, service, weight, contents and tracking reference; the invented details were absent. The regression test deliberately gives the provider incomplete tool arguments, a false carrier filename, and false closing prose, then verifies the actual saved file and emitted response.

The inspected live raster is [dummy-label.png](2026-11-29-artifact-profile-dummy-label.png). It shows readable text, clear margins, no clipping or overlap, a visible dummy warning, and a barcode with a quiet zone. The barcode payload matches the printed reference in validation. `zbarimg` was unavailable, so an independent scanner decode was not performed.

## Verification

| Check | Result |
| --- | --- |
| Full bridge suite | 140 passed; 181 FastAPI/Starlette deprecation warnings. A follow-up PPTX layout change passed its three focused renderer tests. |
| Frontend tests | 14 files, 93 passed and 4 failed. Failures were in App/surface/Intel integration tests under host load; the artifact chat tests passed, including the conversion warning and preview paths. |
| Frontend production build | Passed; Vite reported the large-chunk advisory |
| OpenClaw plugin tests, TypeScript build, package build, and validation | 10 tests passed; all three build/validation commands passed |
| Live configured provider | Passed through `remote_llm`; exact model and output details above |
| Telegram credential probe | Not configured: no bot token and no recipient; no send was attempted |
| Python dependency audit | `pip-audit` is not installed in the bridge environment; Python dependencies are not reported as audit-clean |
| Root npm audit | 0 advisories |
| `openclaw-plugin/aoi-artifacts` npm audit | 24 advisories: 18 moderate, 4 high, 2 critical. `openclaw@2026.11.4` is a pinned peer/development SDK dependency and `vitest@3.2.4` is a development dependency. The proposed automatic fix downgrades the OpenClaw SDK to 2026.4.29, so it was not applied without a compatibility review. |

The OpenClaw advisory count is limited to the plugin lockfile's SDK/test dependency tree; the plugin's direct runtime dependency is pinned `typebox`. The findings remain unresolved and should be reviewed separately.

## Current-host profile

Host: Fedora Linux 42, kernel `6.14.0-63.fc42.x86_64`, Intel Core i5-8350U at 1.70 GHz, 8 logical CPUs, 11 GiB RAM, Python 3.13.9. Measurements use GNU `time` and temporary ArtifactService staging monitors; they describe these sample workloads on this host, not production capacity or VPS performance.

| Workload | Elapsed | CPU user / system | Process max RSS | Output bytes | Peak artifact staging | Staging after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| One 100 × 150 mm PDF label | 1.32 s | 0.85 / 0.18 s | 57,876 KiB | 54,716 | 54,716 B | 0 B |
| Twenty-label PDF | 1.75 s | 1.29 / 0.20 s | 64,928 KiB | 282,955 | 282,955 B | 0 B |
| DOCX brief | 1.11 s | 0.71 / 0.15 s | 59,740 KiB | 36,444 | 36,444 B | 0 B |
| DOCX → PDF via LibreOffice | 6.70 s | 3.62 / 1.82 s | 216,636 KiB | 59,470 combined; PDF 23,026 | 72,888 B | 0 B |
| XLSX, 150 rows, 150 typed formulas, one chart | 3.12 s | 3.07 / 0.44 s | 73,856 KiB | 11,476 | 11,476 B | 0 B |
| PPTX → PDF → first-page PNG via LibreOffice and Poppler | 4.54 s | 3.10 / 1.30 s | 217,152 KiB | 82,812 combined; PNG 26,891 | 34,739 B | 0 B |
| Headless Chrome PDF screenshot | 0.97 s | 1.17 / 0.39 s | 225,036 KiB | 6,359 screenshot | Not an ArtifactService operation | — |
| Four concurrent ArtifactService label generations | 1.67 s | 1.15 / 0.27 s | 63,228 KiB | 210,286 combined | 264,914 B | 0 B |
| Same four generations while recording 20 learning facts | 2.99 s | 2.16 / 0.62 s | 63,748 KiB | 221,089 combined | 330,572 B | 0 B |
| Four concurrent mocked-provider chat artifact generations | 2.37 s | 1.77 / 0.43 s | 64,828 KiB | 214,072 combined | 322,388 B | 0 B |
| Same four chats while recording 20 learning facts | 1.57 s | 1.14 / 0.24 s | 65,560 KiB | 208,422 combined | 366,653 B | 0 B |

The DOCX-to-PDF and PPTX preview measurements include local LibreOffice/Poppler work outside the bridge's native conversion and preview paths. They do not establish native DOCX/PPTX conversion support. The formula XLSX stores formulas, requests recalculation on open, and exposes `cached_result_unverified`; it does not claim that Friday calculated the displayed results.

The visible cgroup-v2 scope (`session-2.scope`) was shared with other processes in the session. Its sampled `memory.peak` was 8,612,188,160 bytes, current usage was 5,471,506,432 bytes, and `memory.max` was unlimited. Those values cannot be attributed to the bridge process. Per-process maximum RSS is shown in the table instead.

## Limits and follow-up

- No VPS deployment, production-equivalent load run, or production filesystem change was performed.
- Telegram document delivery could not be tested live because both required credential categories were missing.
- Python dependency advisories remain unscanned because `pip-audit` is unavailable.
- Review the 24 OpenClaw plugin SDK/test dependency advisories before a separate dependency update; no automatic downgrade was made.
