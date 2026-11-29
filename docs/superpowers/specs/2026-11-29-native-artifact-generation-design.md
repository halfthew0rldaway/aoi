# Friday Native Artifact Generation — Design Specification

**Date:** 2026-11-29
**Workspace:** `/run/media/bleu/DATA/dev/coba3dsite`
**Starting commit:** `fe78b0c3b543de3115e8285a37fd080e72743d17`
**Status:** Approved for repository implementation on 2026-11-29. Deliver by pushing the current AOI branch; do not deploy or restart the VPS in this iteration.

## 1. Intent

Friday should create valid, downloadable files when Bleu asks for files, rather than returning source text and suggesting manual conversion. The result must travel through the chat and Telegram paths Bleu uses, carry trustworthy status, remain available for later revision, and preserve chat responsiveness on the 2-vCPU / 4-GB VPS.

The first concrete case is a print-ready, fictional Indonesian shipping label. The broader service should support common documents, tables, presentations, data exports, graphics, diagrams, and archives, and it should use existing AOI research and project context when asked.

## 2. What the Repository Does Today

The reported failure is consistent with the checked-out code; it is not proof of a missing OS binary alone:

- `bridge/friday_tools.py` has no registered file-generation or document tool. In `bridge/friday_chat.py`, a `pdf` keyword currently selects Second Brain search. Direct-provider calls only expose selected Friday schemas and dispatch them through `execute_friday_tool`.
- The OpenClaw fallback runs `openclaw agent` and surfaces assistant text; it does not pass the bridge's tool schemas. OpenClaw's actual plugin, tool-policy, and sandbox configuration on the production gateway has not been inspected.
- Ollama and the offline fallback do not receive the Friday tool registry. The offline path can return an HTML preview fence, not a saved file.
- `PreviewArtifact` is a browser-side string for HTML, SVG, JSON, CSV, Markdown, or URL. `ArtifactPreviewDrawer` downloads a text Blob. It has no record or binary download contract for PDF/Office files.
- Telegram uses Bot API `sendMessage`; it has no `sendDocument` operation.
- `bridge/pyproject.toml` declares no document renderer. Some candidate packages and binaries exist on the developer host; that is not evidence they exist on the VPS.
- The checked-in `bridge/aoi.service` sets `MemoryMax=960M`, `CPUQuota=150%`, and filesystem write boundaries. This is not proof of the deployed unit or its current headroom.
- A stale OpenClaw instruction file at `/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite/brain/AGENTS.md` still lists `nu` among owner aliases even though the bridge's current preference says to address the user as Bleu. The direct-provider preference is currently added before several recalled-memory sections, so later conflicting context can still compete with it. The sibling OpenClaw workspace and live session state remain deployment inputs to inspect.

The completed recon dossier is `audit-context/DOSSIER.md`. Its open questions remain open: production package inventory and service profile, remote OpenClaw tool policy, and Telegram credential/recipient availability.

## 3. Goals, Non-Goals, and Anti-Goals

### Goals

- Create actual PDF, DOCX, XLSX, PPTX, CSV, TXT, Markdown, JSON, YAML, HTML, SVG, PNG, ZIP, and selected technical diagram files.
- Understand explicit requests to create, revise, convert, bundle, preview, or send a file without asking the user to name a tool.
- Use data from the current request, user-approved project context, existing artifacts, uploads, and Unified Web Intelligence when appropriate.
- Validate the saved bytes and metadata before reporting success; distinguish generated, validated, and delivered states.
- Reuse the existing chat artifact drawer and thread model, extending it to point at server artifacts instead of replacing it with an unrelated UI.
- Store durable artifact files and versions. Expire only staging/preview/share temporaries, not user documents.
- Deliver files using Telegram `sendDocument` when requested and configured; report failures honestly.
- Keep current confirmed identity and artifact preferences above stale aliases and historical retrieved text.
- Profile actual runtime cost on the target service before enabling expensive renderers or concurrency.

### Non-Goals

- Building an arbitrary shell, Python, or JavaScript execution tool for Friday.
- Replacing Unified Web Intelligence, chat storage, OpenClaw, or existing Telegram configuration.
- Auto-sending every generated artifact to Telegram.
- Automatically ingesting every generated document into long-term personal knowledge.
- Automatically deleting saved user artifacts based on age or access frequency.
- Treating an ordinary text draft, fenced code block, or HTML preview as a generated binary file.

### Anti-Goals

- No unrestricted model-generated code running in the bridge process or on the host.
- No file access based on model-supplied paths, remote URL fetching from a renderer, or exposing an unauthenticated public file directory.
- No fake “generated” status when the output is absent, malformed, unsupported, not validated, or not delivered.
- No fake courier branding, live tracking identifier, or use of Bleu's actual personal information in dummy paperwork.
- No always-running LibreOffice, Chromium, or chart-rendering process just to support occasional requests.

## 4. Approaches Considered

1. **Patch only the direct-provider tool list.** This is the smallest repair and could make one provider create files. It leaves OpenClaw, Ollama, file storage, the chat drawer, and Telegram disconnected, and would still let the model claim success without a file. Rejected as incomplete.
2. **Send every document through HTML, Chromium, and office conversion.** This offers flexible page layouts, but makes a heavy renderer the universal dependency, does not provide native editing semantics for spreadsheets/presentations, and increases the exposure of HTML/CSS rendering to untrusted content. Rejected as a poor fit for a 4-GB host and structured Office formats.
3. **Selected: a typed Artifact Service with format-specific writers, durable records, and thin adapters for Friday's existing execution routes.** Deterministic renderers produce routine formats; optional, short-lived rendering/conversion handles use cases that need it. A native OpenClaw tool plugin forwards into the same authenticated AOI service. This follows the brief's preference for structured specifications and makes the Direct Provider, OpenClaw, browser, and Telegram surfaces share one artifact record and validation result.

## 5. Proposed Architecture

```text
User request
   ├─ Direct OpenAI-compatible provider ─┐
   ├─ OpenClaw native tool plugin ───────┼─ Artifact Service
   ├─ Tool-capable local Ollama ─────────┘      ├─ validate request / inspect capability
   └─ bounded offline templates                  ├─ typed ArtifactSpec + safe source references
                                                  ├─ per-format renderer in short-lived job
                                                  ├─ structural / content validation
                                                  ├─ durable file + SQLite metadata/version
                                                  └─ artifact handle
                                                           ├─ SSE metadata → chat card/drawer
                                                           ├─ authenticated download/preview
                                                           └─ explicit Telegram sendDocument
```

### 5.1 Artifact Service and specification

Implement a Python service/module inside the existing bridge package. It accepts a validated `ArtifactSpec` rather than a code string. The spec identifies the requested format, document kind, title, page or canvas geometry, content blocks, table/chart/diagram data, template reference, approved input artifact IDs, citation/source references, and explicit user preferences. Each renderer supports only a documented set of blocks and bounded field sizes.

Natural language stays with Friday's existing model. For clear, simple requests Friday supplies a structured spec; for a known dummy label the service can apply a deterministic default. The service validates the spec independently and never trusts model-provided output paths, MIME values, IDs, or renderer options. Existing research and memory tools remain responsible for evidence gathering; the artifact layer consumes their returned data and source references rather than duplicating search or retrieval.

Every chat turn receives a server-generated correlation ID. Direct provider dispatch carries it out-of-band; the OpenClaw adapter must associate plugin-created artifact IDs with that same turn (using trusted runtime context where supported, otherwise a validated opaque correlation field included in the turn instructions). The bridge emits only IDs created by the current turn as `artifact` SSE events. The correlation ID is not an authorization token and cannot grant access to stored files.

Keep the model-facing tools focused:

- `create_artifact` — create a new file from a request/spec.
- `revise_artifact` — create a new version from an existing artifact reference.
- `convert_artifact` — convert an existing artifact where a supported conversion path exists.
- `deliver_artifact` — deliver an existing artifact to the authorized Telegram destination when the user asks.
- `get_artifact_capabilities` — expose the actual runtime availability and limitations.

Validation and preview generation are service operations, not extra model-facing tools. Tool errors return a stable status and actionable explanation. A successful call returns the artifact ID and actual metadata, not binary bytes embedded in an LLM transcript.

### 5.2 Format and renderer selection

| Output | Default implementation | Notes |
|---|---|---|
| PDF | ReportLab for exact page/label geometry and vector text/barcodes | Use WeasyPrint for supported, sanitized paginated HTML layouts; use Playwright/Chromium only for layout features that require browser fidelity and after runtime profiling. |
| DOCX | `python-docx` for create/read/update; docxtpl for populating uploaded `.docx` templates | Restrict template context to plain JSON-like values and sandbox the Jinja environment; do not expose helper methods or return DOCX source/Markdown in its place. |
| XLSX | XlsxWriter for new workbooks; openpyxl for editing uploaded/existing workbooks and templates | XlsxWriter cannot read or update existing books. Validate formulas and cached results honestly; use LibreOffice headless only if its measured behavior is required. |
| PPTX | `python-pptx` for native slide creation and editing existing presentation templates | Render slides to preview images through an on-demand compatible office/browser renderer when available; do not silently substitute a PDF or image deck. |
| PDF forms | pypdf for supported AcroForm filling; ReportLab for new documents | Do not promise to populate scanned or flattened PDFs as editable forms; offer a newly recreated file when appropriate. |
| CSV, TXT, Markdown, JSON, ZIP | Python standard library | Use correct encoding, CSV quoting, JSON/YAML syntax validation, bounded archive contents, and formula-injection protection for untrusted spreadsheet/CSV text. |
| YAML | PyYAML 6.0.4 (MIT) | Safe load/dump APIs only; do not instantiate arbitrary Python objects from YAML. |
| HTML and SVG | Escaped structured blocks and controlled SVG elements | Preview in the existing sandboxed preview surface. No host/network URL fetches during generation or preview. |
| PNG and charts | Pillow for image processing; Matplotlib for data charts where its quality is justified | Keep Matplotlib optional/on-demand; report chart dimensions and inputs. |
| Barcode / QR | python-barcode for Code 128 and Segno for QR | SVG is the preferred vector embed path; rasterize only when an output renderer requires it. |
| PDF inspection | pypdf for metadata/page geometry/content checks; installed PDF raster tools or browser for visual QA | Do not add PyMuPDF without a separate license decision: its open-source option is AGPL with a commercial license alternative. |
| Diagrams | Store source form (for example DOT or Mermaid) plus rendered SVG/PNG only for supported formats | Use a renderer that is actually present and sandboxed; report source-only capability when conversion is unavailable. |

Do not install every listed candidate by default. Start with the minimum set needed for the supported formats, pin exact versions and hashes in the project's dependency lock, and split optional heavy renderers from the core bridge dependencies where packaging permits.

### 5.3 Friday routing and capability truth

- Add artifact tools to `FRIDAY_TOOL_SCHEMAS`, the explicit dispatcher, mutation/read-only classification, and selection logic. An explicit “make/export/save/convert/send as PDF/DOCX/XLSX…” request must expose the right tools; a `pdf` mention alone must not route only to Second Brain.
- Use the current provider tool-call format for direct OpenAI-compatible calls. DeepSeek documents function tools and `tool_choice`, but named/required tool choice has mode-specific restrictions; verify the configured router/model in the real end-to-end profile rather than assuming endpoint compatibility.
- Add a native OpenClaw plugin adapter calling the same authenticated Artifact Service. Pin the plugin API to the deployed OpenClaw runtime; inspect plugin registration and the live tool list, including `plugins.allow`, agent tool allow/deny, and sandbox policy. The plugin also adds the canonical Bleu preference with `before_prompt_build` after long-lived session context is loaded. OpenClaw documents native tool registration and this prompt hook, but plugin APIs are experimental and loaded tools/hooks may still be blocked by policy.
- Add artifact function calling to Ollama only for a local model/runtime that advertises compatible tool calling. If unsupported, keep its status `unavailable` for that route; do not invent capabilities. Maintain an offline deterministic path for a small set of safe defaults, including a clearly dummy shipping label.
- `get_artifact_capabilities` reports formats/operations as available, unavailable, disabled, missing dependency, unauthorized, or temporarily resource-limited based on real imports, binaries, storage writability, queue status, and route registration.
- On an explicit file request, require a completed artifact handle before the assistant may describe the file as created. If the selected provider returns a text answer without calling the tool, retry or return the precise capability/provider failure; never claim it saved a file.
- If current information is required, route through existing Unified Web Intelligence, attach citations/source metadata, and pass validated evidence into the artifact spec. Do not generate citations from memory alone.

### 5.4 Storage and version lifecycle

- Store file bytes under a configurable private artifact root outside the code checkout. In live service mode, default under a persistent writable service data directory (not a deploy/temporary directory); honor the service's filesystem policy and update its allowed path only as needed.
- Store metadata in a small SQLite catalogue: stable random ID, owner/scope, conversation/project references, filename, validated MIME, format, byte size, SHA-256, creation time, renderer/version, validation result, and parent/version links.
- Resolve downloads by artifact ID through the catalogue, never by a user path. Sanitize display filenames; authenticate access with the existing AOI mechanism and set safe content disposition/nosniff headers.
- A revision creates a new version and keeps the previous bytes. Deduplicate identical bytes using hash metadata without collapsing distinct version history or changing user-visible names.
- Durable artifacts and chosen reusable templates have no age-based deletion. Clean only request staging, renderer temporary files, previews, and expired share links. Add a configurable storage quota; when reached, stop safely and report it rather than deleting user artifacts.
- Store artifact metadata/IDs in thread messages; do not duplicate binary content or base64 into chat sync. Saving/attaching an artifact to a project or indexing its contents into Second Brain is explicit, separate behavior. Generated personal documents are not silently treated as disposable web cache or automatically ingested knowledge.
- Associate explicit artifact-format/page-size preferences with the existing personal preference system. Do not learn sensitive document content as a preference.

### 5.5 Chat card and API contract

- Extend `/api/chat/stream` with a typed `artifact` SSE event carrying only metadata and a stable artifact ID. Keep text `delta` and `done` events compatible.
- Carry an opaque turn correlation ID across direct-provider dispatch and the OpenClaw plugin boundary so the browser can receive the artifact handle from the current assistant turn. Do not infer ownership by “latest artifact” timestamps, parse a model-written filename, or join artifacts by conversation alone; concurrent turns must not attach each other's files.
- Add authenticated artifact metadata, download, preview, revision, conversion, capability, and Telegram delivery routes. Download by ID; never inline the binary into SSE.
- Extend the existing `PreviewArtifact` representation to support a server artifact reference and real status, while preserving existing HTML/SVG/text preview behavior. `ArtifactPreviewDrawer` gains format-aware preview/download, filename/size, validated/generation state, revision and supported conversion actions. The PDF preview can use an authenticated fetched Blob; unsupported Office preview gets a clear format/download state rather than a fake preview.
- On thread restore, render the metadata card and retrieve preview/download on demand. Missing/expired metadata or bytes must show a recovery state instead of a broken link.
- Keep binary payloads and private extracted data out of chat text, model tool-result logs, and synced conversation JSON.

### 5.6 Telegram delivery

- Add a distinct `send_telegram_document` operation using Bot API `sendDocument` multipart upload, reusing existing credential lookup, authorized chat ID, event logging, API authentication, and failure reporting.
- Keep sending explicit: only send when the user asks (including the requested demo). Return `delivered=true` only when Telegram returns `ok` and a message/document receipt; persist delivery time and remote message ID if returned.
- Check Bot API size limits against the official current API (multipart currently supports files up to 50 MB; URL-based `sendDocument` is limited to PDF/ZIP and 20 MB). Send files up to 50 MB as multipart documents. For larger files, only after an explicit send request, send a short-lived signed download link in the authorized Telegram chat; links expire after 15 minutes and use HMAC-SHA256 over the artifact ID and expiry with a dedicated `AOI_ARTIFACT_SHARE_KEY`. The public-base URL is configured by the service, never model input. If either setting is absent, report link delivery as unavailable. Do not create a permanent public link.
- If credentials or recipient are unavailable, leave the artifact in chat and explain that Telegram delivery was not performed. Do not treat AOI alert fallback as successful document delivery.

## 6. Defaults and First Demonstration

For the exact request **“Buatkan PDF resi pengiriman dummy yang rapi dan realistis, siap cetak.”**, Friday should proceed without a clarification prompt and create:

- A single portrait, monochrome PDF page sized exactly 100 × 150 mm with thermal-friendly margins and readable hierarchy.
- A fictional logistics name that is not styled to imitate an actual courier.
- Clearly fictional sender/recipient names and addresses; no personal workspace data.
- A visibly fictional `DUMMY-…` tracking/reference ID and matching non-operational Code 128 barcode.
- Indonesian shipment date, service, weight, contents, and reference defaults. No actual shipping integration or tracking claim.
- Prominent “SAMPLE / DUMMY — NOT VALID FOR SHIPPING” marking.

The tool result must report actual file name, MIME, size, page size, page count, content hash, and validation state. The chat card must offer a real download and preview. Friday then says which defaults it chose. Telegram is sent only through the explicit demo delivery step; an unavailable bot is reported as unavailable, not as a successful send.

For a batch of 20 dummy labels, use bounded work and produce one multi-page PDF by default; make separate files plus ZIP an explicit requested variant. For real labels, invoices, or potentially consequential records, use supplied data faithfully and ask only when the missing information materially changes the output or could mislead someone.

## 7. Safety and Failure Boundaries

- Structured renderers are the default. Never `eval`, import, or shell-execute model-produced Python/JS/HTML. Standard generated files are produced by trusted code and fixed library APIs.
- If later profiling or a required advanced layout proves arbitrary code necessary, treat it as a separate, disabled capability. Before enabling, verify the target host supports an unprivileged sandbox with isolated filesystem, no network, no host/secret/device mounts, cgroup or equivalent CPU/memory/process limits, time/output limits, cancellation, and cleanup. Bubblewrap's own guidance warns that the exact arguments and mounted sockets define the boundary. If VPS isolation cannot be verified, leave that capability unavailable and keep structured renderers working.
- Use a deny-by-default URL fetcher for any HTML-to-PDF engine, escape user text, disallow `file:` and network fetches, bound SVG/image/data payload size, and never render a user-supplied file URL. WeasyPrint's documentation warns that untrusted HTML/CSS can access local files and network; use its latest security-fixed release and the custom fetcher even though normal artifacts are structured.
- Stage uploaded content in an isolated per-request temp directory. Validate extension/MIME/signature and parser limits, reject archive traversal/zip bombs, never trust filenames or embedded paths, and delete staging after completion or cancellation.
- Bound page count, geometry, rows/cells, image pixels, archive entries and decompressed size, source text length, output bytes, process count and wall time. Use idempotency keys to avoid duplicate generation on SSE retries.
- Make cancellation terminate the renderer process group and clean temp files. If validation fails, keep a failed job record if safe for diagnosis but expose no download as “complete”.
- Prevent spreadsheet formula injection when untrusted text becomes CSV/XLSX cell data. For formulas the user explicitly requests, document formula support and verify results independently when a calculation engine is available.
- Barcode/QR must encode only the fictional or user-supplied ID. A barcode is not represented as carrier-authorized or functional unless a real authorized carrier integration confirms it.

## 8. Resource Policy and Measurement

The 2-vCPU estimate is not the limiting assumption; measured memory headroom is. The checked-in service's current `MemoryMax=960M` is a material constraint for a child renderer that shares its cgroup. Do not raise or move it based on the 4-GB host estimate alone.

- Profile before selecting concurrency or enabling LibreOffice/Chromium/Matplotlib in production. Record per-job wall time, process and cgroup peak memory, CPU time/peak utilization, temporary disk, output size, validation cost, and chat latency.
- Keep simple ReportLab/Office-library jobs on demand. Run one memory-heavy render/conversion at a time initially, with a bounded queue and cancellation. Tune only after concurrent and learning-service profiles show headroom.
- Use short-lived renderer subprocesses for heavyweight libraries, always with timeout, process-tree cleanup, output bounds, and OS/cgroup limits. A child shares service memory limits unless separately moved to a controlled worker unit; do not assume subprocess alone isolates memory.
- Allow CPU bursts that materially improve output, but retain fair scheduling for AOI/chat and inference services. Prefer service/job priority such as systemd `CPUWeight`/`IOWeight` over an arbitrary low CPU ceiling; preserve and retune the present quota only from profile evidence.
- Do not keep Chromium, LibreOffice, Matplotlib, OCR, or office conversion daemons resident unless measurements show a meaningful response-time need that justifies memory. Always retain the direct local writer path when Compute Mesh or personal devices are offline.
- Use Compute Mesh only as an explicit authorized optional executor with a verified device/capability and a secure artifact return path. It is never a dependency for essential output.
- Measure the requested cases: one and 20 labels; academic DOCX; DOCX-to-PDF; formula/chart XLSX; PPTX plus slide previews; optional browser PDF rendering; concurrent chat + generation; generation during cognitive learning. Record actual local/dev and production-equivalent results separately.

## 9. Identity and Personalization Correction

The identity fix is an input-trust and precedence issue, not just a repeated prompt sentence:

1. Inspect relevant preference records for the address preference only; preserve historical records but label stale alias statements as history, not current instruction.
2. In the direct provider path, assemble recalled memory first and append one final, highest-precedence canonical preference block after retrieval, reflexion, and system context assembly. Avoid injecting stale matched aliases as action directives.
3. The OpenClaw plugin appends the same canonical identity after long-lived session context is loaded. Ensure stale historical records cannot be auto-promoted above explicit confirmation.
4. Add regression cases for prompt assembly and turns that include retrieved stale nickname context. Store artifact defaults only after the user explicitly confirms a reusable preference.

The stale `brain/AGENTS.md` is in the separate Friday Suite checkout, outside this AOI repository. This repository-only delivery will not modify or deploy that checkout. The AOI direct-provider change and OpenClaw prompt hook will be source changes only; live OpenClaw behavior is not considered repaired until the plugin is later installed and its effective policy is verified.

## 10. Technology Research Snapshot

Research snapshot dated **2026-11-29**. These are candidates and decisions, not a dependency lock; the lock must pin exact compatible releases and transitive hashes when implementation begins.

| Candidate | Finding and design decision |
|---|---|
| ReportLab | 5.1.2 was published Nov 25, 2026, BSD licensed, supports explicit page dimensions; selected for precise PDF labels and vector output. [PyPI](https://pypi.org/project/reportlab/) · [User Guide](https://www.reportlab.com/docs/reportlab-userguide.pdf) |
| fpdf2 | 2.9.0 (Oct 29, 2026), Python 3.11+, LGPL-3.0-only and a modern supported API. Viable PDF alternative, but ReportLab is selected to keep the precision PDF path on a permissive license already suited to this service. [PyPI](https://pypi.org/project/fpdf2/) |
| WeasyPrint | 70.0 (Sep 8, 2026), BSD. Useful for paginated HTML/CSS; 70.0 includes a security update and docs warn that untrusted HTML/CSS can read local files or access the network. Use only with fixed templates, a deny-by-default fetcher, and current security patches. [PyPI](https://pypi.org/project/weasyprint/) · [Security guidance](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html) · [Changelog](https://doc.courtbouillon.org/weasyprint/stable/changelog.html) |
| Chromium via Playwright | Official API supports PDF page sizing and CSS page sizing. Keep it an on-demand fallback for complex browser layout; it is Chromium-only and should be profiled before production enablement. [Playwright `page.pdf`](https://playwright.dev/python/docs/api/class-page) |
| python-docx / docxtpl | python-docx 1.2.0 (Jun 16, 2025), MIT; selected for native DOCX create/edit. docxtpl 0.20.2 (Nov 13, 2025), LGPL-2.1-only and classified Beta; selected for uploaded `.docx` templates because template filling is an explicit goal. Pin and test it, use a sandboxed Jinja environment with plain values only, and avoid exposing arbitrary functions. [python-docx](https://pypi.org/project/python-docx/) · [docxtpl](https://pypi.org/project/docxtpl/) |
| XlsxWriter / openpyxl | XlsxWriter 3.3.4 (Nov 22, 2026), BSD-2-Clause; selected for new workbooks, charts, formatting, and memory-conscious output. openpyxl 3.1.5 (Jun 28, 2024), MIT; selected only for editing/reading existing workbooks, where XlsxWriter cannot operate. [XlsxWriter](https://pypi.org/project/XlsxWriter/) · [openpyxl](https://pypi.org/project/openpyxl/) |
| python-pptx / PptxGenJS | python-pptx 1.0.2 (Aug 7, 2024), MIT, Python-native; selected initially to keep generation in the bridge. PptxGenJS 4.0.1 (2025), MIT, is a viable alternative if measured layout/rendering quality is better, but brings a separate Node generator path. [python-pptx](https://pypi.org/project/python-pptx/) · [PptxGenJS releases](https://github.com/gitbrent/PptxGenJS/releases) |
| LibreOffice / Pandoc | LibreOffice is suitable for optional Office conversions and independent rendering, but is a heavy system process and not known to be installed on the VPS. Pandoc is not present on the inspected dev host. Neither is a core dependency; verify production package inventory and measure before enabling. [LibreOffice CLI](https://help.libreoffice.org/latest/en-US/text/shared/guide/start_parameters.html) · [Pandoc releases](https://github.com/jgm/pandoc/releases) |
| pypdf / PyMuPDF | pypdf 7.2.0 (Nov 26, 2026), BSD-3-Clause, is selected for safe structural PDF inspection. PyMuPDF is technically capable but its open-source distribution is AGPL with a separate commercial option, so it is excluded without an explicit license decision. [pypdf](https://pypi.org/project/pypdf/) · [PyMuPDF license](https://pypi.org/project/PyMuPDF/) |
| Pillow / Matplotlib | Pillow 13.0.0 (Oct 16, 2026), MIT-CMU, supports image formats and transforms. Matplotlib 3.11.2 (Sep 11, 2026), PSF, offers higher-quality data charts but should stay optional/on-demand because of dependency and memory cost. [Pillow](https://pypi.org/project/pillow/) · [Matplotlib](https://pypi.org/project/matplotlib/) |
| python-barcode / Segno | python-barcode 0.16.1 (Aug 27, 2025), MIT; Segno 1.6.6 (Mar 12, 2025), BSD, pure Python QR/Micro QR output. Selected for Code 128 and QR generation, with SVG/vector embed preferred. [python-barcode](https://pypi.org/project/python-barcode/) · [Segno](https://pypi.org/project/segno/) |
| Bubblewrap | Could sandbox a future arbitrary-code worker using namespaces, but host/kernel support and exact mount policy determine safety; local binary availability is not VPS proof. Not needed for the structured renderers in the first implementation. [Upstream README](https://github.com/containers/bubblewrap) · [man page](https://github.com/containers/bubblewrap/blob/main/bwrap.xml) |
| OpenClaw tools and prompt hook | Official docs support native plugin tools and `before_prompt_build` context; APIs are experimental and plugin/tool policies can still block tools or hooks. Build against the locally installed SDK, then require runtime verification before claiming production availability. [Tool SDK](https://docs.openclaw.ai/plugins/sdk-overview/tools-and-commands) · [Tool plugins](https://docs.openclaw.ai/plugins/tool-plugins) · [Prompt hooks](https://docs.openclaw.ai/plugins/hooks/prompt-and-session) · [Tool policy](https://github.com/openclaw/openclaw/blob/main/docs/gateway/sandbox-vs-tool-policy-vs-elevated.md) |
| DeepSeek function calls | Official Chat Completions docs support function tools and tool choice, but the configured model/router must be tested; `required` and named tool choice have restrictions in thinking mode. [Tool calls](https://api-docs.deepseek.com/guides/tool_calls/) · [Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/) |
| Telegram documents | Current Bot API documents multipart `sendDocument` files up to 50 MB; URL delivery is limited to PDF/ZIP up to 20 MB. Larger files can only be offered through an explicit 15-minute HMAC-signed link sent in the authorized chat. Verify the actual configured bot response at delivery time. [Bot API](https://core.telegram.org/bots/api) · [FAQ](https://core.telegram.org/bots/faq) |
| systemd resource controls | `CPUWeight` provides relative CPU shares and `CPUQuota` is a hard ceiling. Prefer priority/fairness and measured memory limits over a guessed low CPU quota. [systemd resource control](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control) |

## 11. Acceptance and Verification

The implementation is complete only when all these are demonstrated in the actual supported route, not just unit-tested in a renderer:

1. Direct-provider DeepSeek chat accepts the exact Indonesian dummy-label request, invokes the registered generator, streams an artifact card, and does not return HTML as a substitute.
2. The PDF has exact 100 × 150 mm dimensions, one portrait page, embedded/usable fonts, visible dummy marking, readable addresses, and a Code 128 value matching the visible fictional reference. Inspect a rasterized page for clipping, overlap, barcode quiet zone, and thermal readability; archive the preview used for review.
3. Validate PDF signature, parser-openability, page count/geometry, expected required text, MIME, byte size, SHA-256, and storage path. Where a decoder is available, verify that the sample barcode reads back to the fictional reference.
4. Open DOCX/XLSX/PPTX outputs with the selected parser, verify content and geometry, and render/check layout when a compatible renderer is installed. Check JSON/YAML/CSV/ZIP syntax and archive boundaries; check raster dimensions and SVG validity.
5. Verify revision/convert outputs create new linked versions, dedupe is safe, authenticated downloads work, unauthenticated/unknown IDs fail, and traversal/host path inputs cannot reach files.
6. Refresh/reopen the chat thread and verify the card survives metadata sync without binary/base64 bloat. Verify preview, download, revision, and supported conversion states.
7. Verify Telegram with an actual `sendDocument` request only if configured; check returned message/document receipt and the user-visible file. An unavailable integration is a reported limitation, not a pass.
8. Audit direct, OpenClaw, Ollama, and offline tool capabilities against their actual runtime adapters. Build/inspect the OpenClaw plugin against the local SDK; live gateway allowlist/sandbox verification is deferred because this delivery is repository-only. At least the configured DeepSeek direct route must pass the mandatory demo.
9. Test identity context against stale aliases in active files and retrieved historical memory; the final system context and live answer use Bleu.
10. Run the full project test suite, frontend build, static/security/dependency checks, and profile the requested workload set on the available host: one PDF; 20 labels; DOCX; DOCX-to-PDF when LibreOffice exists; formula/chart XLSX; PPTX and previews when a renderer exists; optional Chromium fallback when installed; concurrent chat/generation; and generation during cognitive learning. Record environment, service/cgroup peak memory when exposed, CPU, latency, output size, and temp-disk measurements. Mark production-equivalent measurements as deferred rather than presenting local results as production results.
11. Commit and push the verified implementation and its design/plan documents to the current AOI branch. Do not deploy, install dependencies, change service configuration, or restart services on the VPS in this iteration; production deployment/profile remains a later operation.

## 12. Runtime Facts Deferred by Repository-Only Delivery

- Whether SSH/service management for the VPS is available from this working session and whether the deployed unit matches `bridge/aoi.service`.
- Installed Python/system renderer versions, fonts, `pdftoppm`/LibreOffice/Chromium availability, kernel/cgroup/user-namespace capabilities, and actual storage headroom.
- OpenClaw version, plugin API compatibility, active agent config, plugin/tool allowlists, sandbox policy, and whether a local authenticated Artifact Service URL can be reached from the plugin.
- Whether Telegram Bot API credentials and an authorized recipient are configured and the actual `sendDocument` result.
- How current user-preference facts and long-lived OpenClaw session summaries are stored on the live VPS; the local checkout alone cannot settle this.

The user chose repository delivery instead of VPS deployment for this iteration, so these facts are deferred and are not blockers for source-level implementation. If a renderer or adapter is missing on the current host, Friday must expose that specific capability as unavailable and preserve the other supported formats. Do not claim live VPS behavior or resource results until the later deployment/profile step.
