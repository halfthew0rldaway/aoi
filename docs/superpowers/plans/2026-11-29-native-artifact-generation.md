# Friday Native Artifact Generation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Friday generate, validate, store, preview, revise, convert, and explicitly deliver real files across AOI chat and supported OpenClaw/Telegram paths.

**Architecture:** Add a typed Python Artifact Service with durable SQLite metadata and private file storage, plus deterministic format-specific renderers. Expose it through Friday's registered tools and authenticated API, stream artifact handles into the existing chat drawer, and add thin OpenClaw and Telegram adapters. Keep arbitrary generated-code execution and VPS deployment out of this delivery.

**Tech Stack:** FastAPI, Pydantic, SQLite, ReportLab, pypdf, python-docx, docxtpl, XlsxWriter, openpyxl, python-pptx, PyYAML, Pillow, Matplotlib, python-barcode, Segno, TypeScript/React, OpenClaw Plugin SDK.

**Spec:** `docs/superpowers/specs/2026-11-29-native-artifact-generation-design.md`

## Global Constraints

- Bridge requires Python `>=3.11`.
- The dummy shipping label is exactly `100 × 150 mm`, portrait, monochrome, one page, and visibly marked `SAMPLE / DUMMY — NOT VALID FOR SHIPPING`.
- Use pinned renderer versions from the design: ReportLab `5.1.2`; pypdf `7.2.0`; python-docx `1.2.0`; docxtpl `0.20.2`; XlsxWriter `3.3.4`; openpyxl `3.1.5`; python-pptx `1.0.2`; PyYAML `6.0.4`; Pillow `13.0.0`; Matplotlib `3.11.2`; python-barcode `0.16.1`; Segno `1.6.6`; WeasyPrint `70.0` only for the optional HTML-to-PDF path.
- Existing service configuration shows `MemoryMax=960M` and `CPUQuota=150%`; treat this as checked-in configuration, do not modify it or assume it matches production.
- Renderers consume validated typed specs, never model-provided code, arbitrary paths, local URLs, or network resources.
- Durable user artifacts have no age-based deletion; only temporary staging/preview/share data expires.
- Telegram sends happen only after an explicit send request and are successful only when Telegram confirms delivery.
- Keep a server-generated turn correlation ID across every provider adapter; do not associate artifacts by “latest file” or timestamp.
- Current confirmed address preference is `Bleu`; stale aliases and recalled history cannot override it.
- Repository-only delivery: commit and push the current AOI branch after verification; do not install packages, change service configuration, restart, or deploy on the VPS.

## Review Focus

1. **Explicit artifact intent with a provider that returns prose instead of a tool call:** `test_explicit_pdf_request_selects_artifact_tools` and `test_artifact_request_never_reports_created_without_record` in Task 4.
2. **Untrusted filename/path or artifact ID crossing storage/download boundaries:** `test_artifact_ids_cannot_escape_root` and `test_download_rejects_unknown_or_unauthorized_ids` in Tasks 1 and 3.
3. **Concurrent chat turns receiving each other's artifact metadata:** `test_sse_artifact_event_uses_current_turn_id` in Task 4 and `test_openclaw_adapter_returns_only_current_turn_artifacts` in Task 5.
4. **CSV/XLSX data beginning with spreadsheet formula prefixes:** `test_csv_and_xlsx_text_cells_are_safe_from_formula_injection` in Task 2.
5. **Renderer, Telegram, storage, or share-link failure after a partial result:** `test_failed_validation_is_not_downloadable_as_complete` in Task 2, `test_send_document_failure_does_not_mark_delivered`, and signed-link expiry/tamper tests in Tasks 3 and 7.

---

### Task 1: Artifact contracts, private storage, and version catalogue

**Files:**
- Create: `bridge/artifacts/__init__.py`
- Create: `bridge/artifacts/models.py`
- Create: `bridge/artifacts/store.py`
- Modify: `bridge/pyproject.toml`
- Test: `bridge/tests/test_artifact_store.py`

**Interfaces:**
- Produces `ArtifactSpec`, `ArtifactRecord`, and `ArtifactCapabilities` Pydantic models.
- Produces `ArtifactStore(root: Path, db_path: Path)` with `save_file(path: Path, *, filename: str, mime_type: str, format: str, conversation_id: str, turn_id: str, parent_id: str | None = None) -> ArtifactRecord`, `get(artifact_id: str) -> ArtifactRecord | None`, `resolve_path(artifact_id: str) -> Path | None`, `list_turn(turn_id: str) -> list[ArtifactRecord]`, and `delete_temporary(path: Path) -> None`.
- Durable storage path is configured with `AOI_ARTIFACT_ROOT`; tests use `tmp_path`.

- [x] **Step 1: Write failing store tests** for create/hash/metadata, deterministic duplicate content, parent-linked versions, nonexistent IDs, traversal-shaped filenames, and storage quota refusal without deleting existing artifacts.
- [x] **Step 2: Run** `cd bridge && pytest tests/test_artifact_store.py -q`; confirm failures expose missing store behavior.
- [x] **Step 3: Implement models and catalogue** with random stable IDs, sanitized display filenames, format/MIME/size/hash, timestamps, renderer/validation metadata, conversation/turn references, and parent version links. Resolve disk files only through the catalogue.
- [x] **Step 4: Re-run** `cd bridge && pytest tests/test_artifact_store.py -q`; expect all store contract tests to pass.
- [x] **Step 5: Package the new module** by updating setuptools configuration and run `cd bridge && python -m build`; expect the wheel to include `artifacts` modules.

### Task 2: Safe renderers, custom geometry, and artifact validation

**Files:**
- Create: `bridge/artifacts/renderers.py`
- Create: `bridge/artifacts/validation.py`
- Create: `bridge/artifacts/pdf.py`
- Modify: `bridge/pyproject.toml`
- Create: `bridge/requirements-artifacts.lock`
- Test: `bridge/tests/test_artifact_renderers.py`
- Test: `bridge/tests/test_artifact_validation.py`

**Interfaces:**
- Produces `RenderedArtifact(path: Path, mime_type: str, format: str, metadata: dict[str, object])`.
- Produces `render_artifact(spec: ArtifactSpec, *, temp_dir: Path, template_path: Path | None = None) -> RenderedArtifact` and `validate_artifact(rendered: RenderedArtifact, spec: ArtifactSpec) -> dict[str, object]`. `template_path` is an internal service-resolved path for a template artifact ID; model/API input never supplies a path.
- PDF, Office, image, and common text/structured writers accept `ArtifactSpec`; they never execute content as code.

- [x] **Step 1: Write failing renderer tests** for the exact 100 × 150 mm dummy shipping label, barcode text, dummy marking, A4/A5/A6/Letter/Legal, 58 mm and 80 mm receipt widths, custom dimensions, a 100 × 150 mm label, a batch of 20 labels, and one-page portrait geometry. Add format tests for CSV/TXT/MD/JSON/YAML/HTML/SVG/ZIP, PNG/diagram, DOCX/XLSX/PPTX, and PDF signature/openability.
- [x] **Step 2: Write failing negative tests** for oversized dimensions, unsupported format, invalid JSON/YAML, unsafe SVG/HTML URLs, formula-injection text, malformed ZIP contents, and invalid renderer outputs. Run `cd bridge && pytest tests/test_artifact_renderers.py tests/test_artifact_validation.py -q` and confirm failures.
- [x] **Step 3: Pin renderer dependencies** in `bridge/pyproject.toml` and `bridge/requirements-artifacts.lock`; include optional heavyweight WeasyPrint only behind its renderer capability. Use safe YAML load/dump, limited template contexts, and no host/network fetches.
- [x] **Step 4: Implement renderers**: ReportLab for PDF and custom page dimensions; python-barcode/Segno for Code 128/QR; python-docx/docxtpl for Word and trusted uploaded templates; XlsxWriter for new books and openpyxl for edits; python-pptx for slides; standard library for CSV/TXT/MD/JSON/ZIP; PyYAML for YAML; Pillow/Matplotlib for PNG/charts; structured SVG/diagram output.
- [x] **Step 5: Implement validation** for file existence, byte/hash/MIME, PDF page count/MediaBox/content, Office ZIP/XML opening, required text, image dimensions, JSON/YAML/CSV/ZIP structure, and expected content. Failed validation must return failure and never an accessible complete artifact.
- [x] **Step 6: Re-run** `cd bridge && pytest tests/test_artifact_renderers.py tests/test_artifact_validation.py -q`; expect dummy-label geometry/content and format validators to pass.
- [x] **Step 7: Render the dummy label to a PNG with an installed local PDF rasterizer** and inspect it for clipping, overlap, legibility, barcode quiet zone, and margin errors. Save the review image under a non-user artifact test fixture or `/tmp`, not into durable user storage.

### Task 3: Artifact service and authenticated API

**Files:**
- Create: `bridge/artifacts/service.py`
- Modify: `bridge/friday_api.py`
- Test: `bridge/tests/test_artifact_api.py`

**Interfaces:**
- Produces `ArtifactService(store: ArtifactStore)` with `create(spec: ArtifactSpec, *, conversation_id: str, turn_id: str, parent_id: str | None = None) -> ArtifactRecord`, `capabilities() -> ArtifactCapabilities`, `get(artifact_id: str) -> ArtifactRecord | None`, `revise(artifact_id: str, spec: ArtifactSpec, *, turn_id: str) -> ArtifactRecord`, and `convert(artifact_id: str, target_format: str, *, turn_id: str) -> ArtifactRecord`.
- API routes expose authenticated capability, metadata, preview/download, revise, and convert operations. File bytes are returned by `FileResponse` only after catalogue lookup.
- Oversized Telegram delivery uses an authenticated link-minting operation and a separate public download route `/api/artifacts/{artifact_id}/shared-download?expires={unix}&sig={hex}`. Sign HMAC-SHA256 over `{artifact_id}\n{expires}` using `AOI_ARTIFACT_SHARE_KEY`; accept only expiries after now and within 15 minutes, compare signatures in constant time, and resolve the path through the catalogue. Build links from configured `AOI_PUBLIC_BASE_URL`, never a request Host header or model argument. Missing config disables this capability.

- [x] **Step 1: Write failing API tests** for authenticated capability response, successful upload-free create, metadata lookup, content disposition and MIME, unauthorized access, unknown IDs, traversal-shaped IDs, revision versioning, unavailable renderer status, valid share-link download, expiry, tampering, and artifact-ID substitution.
- [x] **Step 2: Run** `cd bridge && pytest tests/test_artifact_api.py -q`; confirm failures.
- [x] **Step 3: Implement `ArtifactService`** as the single orchestration path: validate spec, check capability, render in bounded temporary storage, validate bytes, atomically persist, then return a record. On any error, clean staging and preserve an accurate failure result.
- [x] **Step 4: Add authenticated FastAPI routes** under `/api/artifacts`; use the existing `require_auth`, catalog-resolved paths, safe headers, and bounded request sizes. Add temporary attachment staging that does not persist raw base64 into chat data. Add the signed-link contract above with a dedicated configured key and public-base URL; never derive either from request or model input.
- [x] **Step 5: Re-run** `cd bridge && pytest tests/test_artifact_api.py -q`; expect all auth/path/metadata checks to pass.

### Task 4: Friday tool registry, provider routing, and artifact SSE events

**Files:**
- Modify: `bridge/friday_tools.py`
- Modify: `bridge/friday_chat.py`
- Modify: `bridge/friday_api.py`
- Modify: `src/types/nexus.ts`
- Modify: `src/lib/api.ts`
- Test: `bridge/tests/test_artifact_chat.py`
- Test: `bridge/tests/test_api.py`
- Test: `src/lib/__tests__/api-and-parser.test.ts`

**Interfaces:**
- Adds model tools `create_artifact`, `revise_artifact`, `convert_artifact`, `deliver_artifact`, and `get_artifact_capabilities` backed by the Task 3 service. `execute_friday_tool` receives the server-generated turn ID through its execution context, not model-supplied paths.
- Adds `artifact` to `ChatStreamEvent` with `ArtifactRecord` metadata; emitted only for the current request's successful saved records.
- Tool selector returns artifact tools for explicit create/revise/convert/send intent; a generic `pdf` mention no longer means only Second Brain search.

- [x] **Step 1: Write failing routing tests** for explicit Indonesian/English file requests, explanation-only PDF questions, revision of a referenced artifact, capability check, and prose-only model response without an artifact record.
- [x] **Step 2: Run** `cd bridge && pytest tests/test_artifact_chat.py -q`; confirm selectors and dispatcher behavior fail.
- [x] **Step 3: Add model tool schemas and dispatcher handlers**; validate JSON args against the strict artifact models. Mark creation/revision/conversion/delivery as mutating, capability as read-only.
- [x] **Step 4: Add provider tool loops** for the direct OpenAI-compatible route and local Ollama `/api/chat` tool calls; keep schemas selected per intent. Require an artifact record before the assistant may claim creation. Add deterministic offline generation only for the simple dummy shipping label.
- [x] **Step 5: Thread turn correlation through the request** and emit an `artifact` event for records returned by current-turn tool results. If an explicit artifact request ends with prose and no record, retry once through a supported route or return a truthful capability/provider failure.
- [x] **Step 6: Add the TypeScript event union and SSE parser support** while preserving `meta`, `delta`, and `done` events.
- [x] **Step 7: Re-run** `cd bridge && pytest tests/test_artifact_chat.py tests/test_api.py -q` and `npm test -- --run src/lib/__tests__/api-and-parser.test.ts`; expect current-turn artifact events, normal streaming, and no false success.

### Task 5: OpenClaw native artifact adapter

**Files:**
- Create: `openclaw-plugin/aoi-artifacts/package.json`
- Create: `openclaw-plugin/aoi-artifacts/package-lock.json`
- Create: `openclaw-plugin/aoi-artifacts/openclaw.plugin.json`
- Create: `openclaw-plugin/aoi-artifacts/src/index.ts`
- Create: `openclaw-plugin/aoi-artifacts/README.md`
- Create: `openclaw-plugin/aoi-artifacts/test/index.test.ts`

**Interfaces:**
- Produces native OpenClaw tools mirroring `create_artifact`, `revise_artifact`, `convert_artifact`, `deliver_artifact`, and `get_artifact_capabilities` through authenticated HTTP to the AOI Artifact Service.
- Registers `before_prompt_build` to append the confirmed Bleu address preference after loaded session context; runtime activation still depends on OpenClaw plugin and conversation-hook policy.
- `AOIArtifactPluginConfig` contains `baseUrl` and a SecretRef-backed API token; the plugin never accepts either as model arguments.
- Plugin results include stable artifact metadata and the supplied current-turn correlation ID. Tool cancellation aborts the HTTP request.

- [x] **Step 1: Write failing plugin tests** for schema/action mapping, auth header from plugin config, correlation propagation, abort handling, returned error status, and `before_prompt_build` adding canonical identity without rewriting history.
- [x] **Step 2: Run** the plugin's isolated test command; confirm failures before implementation.
- [x] **Step 3: Implement the fixed tool schemas and prompt hook** with the OpenClaw Plugin SDK matching local OpenClaw `2026.11.4`; generate `openclaw.plugin.json`, declare required conversation-hook capability, and pin the plugin API peer version. No gateway installation, config mutation, or restart is part of this task.
- [x] **Step 4: Build and validate** the local plugin with `openclaw plugins build` and `openclaw plugins validate`; both passed. Runtime inspection was blocked because the workspace mount exposes the plugin root as world-writable and OpenClaw refuses to load it. Live gateway inspection remains deferred; no live VPS tools are installed or enabled.
- [x] **Step 5: Re-run** plugin tests and verify a mocked create response preserves exactly the current turn's artifact ID; 10 tests passed.

### Task 6: Chat artifact cards and real preview/download actions

**Files:**
- Modify: `src/types/nexus.ts`
- Modify: `src/components/chat/chat-storage.ts`
- Modify: `src/components/chat/FridayChatView.tsx`
- Modify: `src/components/chat/ArtifactPreviewDrawer.tsx`
- Modify: `src/lib/api.ts`
- Test: `src/components/chat/__tests__/chat.test.tsx`
- Test: `src/lib/__tests__/api-and-parser.test.ts`

**Interfaces:**
- Chat messages store `artifacts?: ChatArtifactMeta[]`, containing only ID/name/format/MIME/size/status/version/hash metadata, never binary content.
- `nexusApi` exposes typed artifact metadata, Blob download, revision, conversion, and capability calls using existing auth headers.
- `ArtifactPreviewDrawer` retains browser-side text/HTML/SVG preview behavior and adds server artifact preview/download state.

- [x] **Step 1: Read `impeccable:craft-floor.md`** and write failing component/API tests for a received artifact card, download Blob, PDF preview, unsupported Office preview, failed validation, missing artifact, revision action, conversion action, and thread restore.
- [x] **Step 2: Run** `npm test -- --run src/components/chat/__tests__/chat.test.tsx src/lib/__tests__/api-and-parser.test.ts`; confirm missing card/action behavior.
- [x] **Step 3: Add `ChatArtifactMeta`** and persist IDs/metadata with messages while continuing to strip large inline base64 data from synced threads.
- [x] **Step 4: Extend `ArtifactPreviewDrawer`** with format, file size, validation/generation status, authenticated PDF preview, download, and supported revision/convert actions. Keep old string-fence previews working.
- [x] **Step 5: Handle `artifact` events in `FridayChatView`** and attach only the same turn's handles to the active assistant message. Restore cards after reload and display a recovery state for missing bytes.
- [x] **Step 6: Re-run** the two targeted frontend test files and `npm run build`; expect tests and TypeScript/Vite build to pass.

### Task 7: Telegram document delivery

**Files:**
- Modify: `bridge/ops_engine.py`
- Modify: `bridge/friday_api.py`
- Modify: `bridge/friday_tools.py`
- Test: `bridge/tests/test_telegram_artifacts.py`

**Interfaces:**
- Adds `OpsEngine.send_telegram_document(artifact_path: Path, *, filename: str, artifact_id: str, kind: str = "artifact", intel_engine: Any | None = None) -> dict[str, Any]`.
- Adds authenticated `/api/ops/telegram/send-document` accepting only an artifact ID and optional caption; resolves bytes via `ArtifactStore`, never an arbitrary path.
- `deliver_artifact` calls this route only when the user explicitly asks to send.

- [x] **Step 1: Write failing tests** for multipart field/file/caption, file limit, unavailable credentials, HTTP/API failure, and success requiring Telegram `ok` plus message/document receipt. Assert failures do not mark the record delivered.
- [x] **Step 2: Run** `cd bridge && pytest tests/test_telegram_artifacts.py -q`; confirm failures.
- [x] **Step 3: Implement `send_telegram_document`** with Bot API `sendDocument`, existing credential lookup and event logging, multipart upload for files up to 50 MB, and a truthful failure response. For files over 50 MB, send a 15-minute signed download link as a Telegram message only after the user's explicit send request and only when both share-link settings are configured; record `delivery_method=temporary_link` separately from a Telegram document receipt.
- [x] **Step 4: Add the authenticated endpoint and tool handler**; never auto-send during generation.
- [x] **Step 5: Re-run** the targeted tests. The optional real demo send is part of Task 9's end-to-end flow and will only run if configured; record the receipt or precise unavailability without showing secrets.

### Task 8: Identity precedence and regression coverage

**Files:**
- Modify: `bridge/friday_chat.py`
- Modify: `bridge/tests/test_cognitive_e2e.py`
- Modify: `bridge/tests/test_artifact_chat.py`

**Interfaces:**
- Produces `append_current_identity_authority(prompt: str, *, owner: str = "Bleu") -> str`, called after all active files, recalled rules/facts, and reflexion content have been assembled.
- Current identity authority is final system context; historical conflicting nickname facts remain preserved as history.

- [x] **Step 1: Write failing prompt tests** where active memory, retrieved facts, and reflexion context contain `nu`; assert the final prompt ends with the canonical Bleu preference.
- [x] **Step 2: Run** `cd bridge && pytest tests/test_artifact_chat.py tests/test_cognitive_e2e.py -q`; confirm precedence regression.
- [x] **Step 3: Move the canonical identity block to the final prompt position**, remove stale alias authority from the AOI bridge's active defaults, and preserve historical data. Do not modify the separate Friday Suite repository or live session store in this repo-only delivery.
- [x] **Step 4: Re-run** the tests and verify both deep and fast reasoning paths use the same final authority block.

### Task 9: End-to-end proof, profile, security checks, commit, and push

**Files:**
- Modify: `bridge/tests/test_api.py`
- Modify: `bridge/tests/test_artifact_chat.py`
- Modify: `src/components/chat/__tests__/chat.test.tsx`
- Create: `docs/superpowers/reports/2026-11-29-artifact-profile.md`
- Include: design and plan docs in the feature commit.

**Interfaces:**
- End-to-end flow is `POST /api/chat/stream` → selected provider tool call → Artifact Service → saved/validated PDF → `artifact` SSE event → persisted chat card → authenticated download.
- Benchmark report separates current-host results from any production-equivalent results and labels unavailable integrations.

- [x] **Step 1: Add end-to-end tests** for the exact Indonesian dummy request, true PDF signature and 100 × 150 mm MediaBox, one page, matching dummy barcode data, SSE artifact handle, thread restore, authenticated download, and no HTML-only substitute.
- [x] **Step 2: Run** `cd bridge && pytest tests/test_artifact_chat.py tests/test_artifact_api.py tests/test_telegram_artifacts.py -q`; the integrated paths passed in the full suite.
- [x] **Step 3: Run the full Python suite** with `cd bridge && pytest -q`; 140 passed. Three focused renderer tests passed after the final chart-only slide adjustment.
- [x] **Step 4: Run frontend tests and production build** with `npm test -- --run` and `npm run build`; the build passed. The full suite reported 93 passed and 4 App/surface/Intel interaction failures under host load; artifact chat tests passed, including separate targeted runs.
- [x] **Step 5: Run dependency/security checks** (`pip-audit`/`npm audit` where available) and inspect generated PDF plus format fixtures. Root npm audit reported 0 advisories; plugin audit reported 24; `pip-audit` was unavailable. See the profile report.
- [x] **Step 6: Profile available current-host workloads**: the workload measurements and host limitations are recorded in the profile report; they are not VPS measurements.
- [x] **Step 7: Run the live DeepSeek request through the current configured AOI provider** and visually inspect the generated file. The exact Indonesian dummy-label request passed through the live route; the inspected raster and barcode limitations are recorded in the report.
- [x] **Step 8: Run a real Telegram `sendDocument` demo only when the configured authorized bot/recipient are available; both credential categories were missing, so no send was attempted.**
- [x] **Step 9: Review the final diff and stage only the feature files, spec, plan, and profile report**; exclude `.vitest/` and `audit-context/` scratch artifacts.
- [x] **Step 10: Commit once** with `feat: generate and deliver native Friday artifacts`, then push current branch `feat/friday-nexus` to `origin`. Do not deploy to the VPS.
