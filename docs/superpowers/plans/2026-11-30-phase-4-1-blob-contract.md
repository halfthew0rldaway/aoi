# Phase 4.1 Artifact Blob Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Verify artifact preview and download using MIME type, exact bytes, and browser download behavior instead of JavaScript constructor identity.

**Architecture:** Keep the current authenticated `response.blob()` path unless the strengthened contract exposes a real defect. Test the API contract and artifact drawer separately, then retain a local Chrome cross-realm download smoke as browser evidence.

**Tech Stack:** React, TypeScript, Vitest, Testing Library, local Chrome if already available.

**Spec:** `docs/superpowers/specs/2026-11-30-phase-4-1-design.md`

## Global Constraints

- Keep auth-header, artifact route, and HTTP error checks.
- Do not change the production `response.blob()` path unless a stronger contract test exposes a real failure.
- Do not install browser packages on the VPS; local Chrome evidence is not VPS evidence.

## Review Focus

- A cross-realm valid Blob may fail `instanceof Blob`; pin MIME and exact bytes in Task 1.
- Preview and download responses must keep their expected binary data; pin each body separately in Task 1.
- The artifact drawer must pass the returned Blob to the object-URL path and use the stored filename; pin in Task 2.
- Temporary object URLs must be revoked after download; pin cleanup in Task 2.
- The real browser download must produce the expected file bytes; verify in Task 3 when the local browser harness exists.

---

### Task 1: Assert preview and download Blob contracts

**Files:**
- Modify: `src/lib/__tests__/api-and-parser.test.ts`
- Inspect only if needed: `src/lib/api.ts`

**Interfaces:**
- Consumes: `nexusApi.previewArtifact(id)` and `nexusApi.downloadArtifact(id)`, both returning `Promise<Blob>`.
- Produces: tests asserting `application/pdf` MIME and the exact response bytes without using `instanceof Blob`.

- [ ] **Step 1: Replace realm-sensitive assertions**

In `fetches metadata and binary preview/download with the existing bearer token`, replace both `toBeInstanceOf(Blob)` checks with `blob.type` assertions for `application/pdf` and exact `blob.text()` or `arrayBuffer()` content assertions for preview and download.

- [ ] **Step 2: Run the API contract test**

Run: `npx vitest run src/lib/__tests__/api-and-parser.test.ts --maxWorkers=2 --reporter=dot`

Expected: PASS with the current `response.blob()` path, while retaining the bearer-token and GET-route assertions. This is an intentional contract-strengthening test: the implementation is expected to remain unchanged.

- [ ] **Step 3: Commit the API contract test**

```bash
git add src/lib/__tests__/api-and-parser.test.ts
git commit -m "test: assert artifact blob response contract"
```

### Task 2: Verify artifact drawer download and URL cleanup

**Files:**
- Modify: `src/components/chat/__tests__/chat.test.tsx`
- Inspect only if needed: `src/components/chat/ArtifactPreviewDrawer.tsx`

**Interfaces:**
- Consumes: `nexusApi.downloadArtifact(id)` and `URL.createObjectURL(blob)` in the stored artifact drawer.
- Produces: a UI test asserting the exact Blob, filename, anchor click, and object-URL cleanup.

- [ ] **Step 1: Add the download flow test**

Add `test_stored_artifact_download_uses_blob_bytes_filename_and_revokes_url`: stub `nexusApi.downloadArtifact` with a PDF Blob containing fixed bytes, stub `URL.createObjectURL`, click the stored artifact’s Download button, and assert the exact Blob passed to object URL creation, the stored filename, anchor click, and `URL.revokeObjectURL` call.

- [ ] **Step 2: Run focused frontend tests**

Run: `npx vitest run src/lib/__tests__/api-and-parser.test.ts src/components/chat/__tests__/chat.test.tsx --maxWorkers=2 --reporter=dot`

Expected: PASS. Change production code only if a MIME/byte or download action assertion exposes a real failure.

- [ ] **Step 3: Commit the drawer download test**

```bash
git add src/components/chat/__tests__/chat.test.tsx
git commit -m "test: cover artifact drawer downloads"
```

### Task 3: Run local browser smoke and full frontend verification

**Files:**
- No additional source files; includes Tasks 1–2.
- Create if a new local browser run is performed: `docs/superpowers/reports/2026-11-30-phase-4-1-blob-browser-smoke.md`

- [ ] **Step 1: Run the local Chrome cross-realm smoke if its harness is available**

Verify a cross-frame PDF Blob has `application/pdf`, exact expected bytes, succeeds with `URL.createObjectURL`, and produces a downloaded file with those bytes. Record this as local-browser evidence only. If the existing harness is unavailable, retain the prior Chrome 147 evidence from the approved design and record that no new browser run was made.

- [ ] **Step 2: Run frontend typecheck, all unit tests, and production build**

Run: `npx tsc --noEmit`

Run: `npx vitest run --maxWorkers=2 --reporter=dot`

Run: `npm run build`

Expected: all commands exit successfully.

- [ ] **Step 3: Commit the browser-smoke record if one was created**

```bash
git add docs/superpowers/reports/2026-11-30-phase-4-1-blob-browser-smoke.md
git commit -m "docs: record local artifact download smoke"
```
