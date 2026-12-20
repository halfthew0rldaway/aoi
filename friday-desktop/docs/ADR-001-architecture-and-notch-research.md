# ADR-001: Friday Desktop Architecture, Notch Engine Audit & 2D Mascot Strategy

- **Date:** 2026-12-14
- **Status:** Accepted
- **Workspace:** `d:\dev\aoi\friday-desktop`
- **Target Platform:** Windows 10/11 (primary), modular platform adapters for future Linux/macOS support

---

## 1. Existing AOI Asset & Infrastructure Audit

- **Mascot Source of Truth:** `aoi/public/character/friday_v2.glb` + `manifest.json` (`Friday Mk-II`, v2.0.0) — *Aero-Capsule Robotic Companion*: satin ceramic shell, dark obsidian visor, dual ice-cobalt capsule optical eyes, right-angled antenna, articulated floating magnetic hands, 6 animation clips (`Idle`, `Greeting`, `Thinking`, `Speaking`, `Celebrating`, `Facepalm`), and 8 contract channels (`eyes`, `eyelids`, `eyebrows`, `mouth`, `cheeks`, `head`, `antenna`, `hands`).
- **Audio Assets:** 15 original Friday Mk-II SFX pairs (`.ogg` + `.mp3`) in `aoi/public/character/sfx/` (`greeting_chime`, `thinking_pulse`, `happy_sparkle`, `surprise_pop`, `annoyed_grumble`, `bored_sigh`, `sleepy_yawn_soft`, `servo_gesture`, `confirm_soft`, `error_gentle`, etc.).
- **Backend Intelligence:** Existing AOI VPS (`https://aoi-batam.taila787fd.ts.net/`):
  - `POST /api/chat/stream` (SSE streaming chat with tool status, citations & hybrid intelligence)
  - `GET /api/weather/inspect` (Global & Indonesia Weather Intelligence)
  - `GET /api/pulse` & `GET /api/health` (VPS telemetry & health)
  - `POST /api/intelligence/orchestrate` (Universal Hybrid Intelligence)
  - `GET /api/pocketdock/tasks` & `POST /api/pocketdock/push` (AOI tasks)

---

## 2. Notch Engine & Candidate Repository Evaluation

| Candidate | Stack | License | Pros | Risks / Constraints | Verdict |
|---|---|---|---|---|---|
| **Ada Notch** (`Yemresalcan/ada-notch`) | Native Rust | Apache-2.0 | Lightweight Windows Dynamic Island, hover expansion | Small custom UI layer; harder to embed rich AOI Chat, Shelf, Calendar, and 2D Friday mascot without rebuilding a full UI toolkit | Architectural reference for hover timing & hit-area ergonomics |
| **DynamicWinNotch** (`Sala-Lander/DynamicWinNotch`) | Rust + Win32 layered window + `tiny-skia` | MIT | Proven Win32 layered transparent window, spring physics, tiny RAM footprint | Pure 2D software canvas (`tiny-skia`) makes streaming markdown chat, interactive mini-apps, and accessible forms high-effort to maintain | Reuse Win32 window-management & spring patterns |
| **Crest** (`andrealo20/crest`) | Tauri + React + TypeScript + Rust | **GPL-3.0** | Modular Dynamic Island + widget architecture closest to our multi-mini-app goal | **GPL-3.0 copyleft license** prohibits copying code into a non-GPL/private AOI desktop client | Architectural inspiration only; **zero code reused** |
| **Windows Dynamic Notch** (`nabildzr/windows-dynamic-notch`) | Rust + `winit` + DirectComposition + `wgpu`/`vello` | MIT | Ultra-lightweight GPU vector rendering, zero WebView | Early-stage custom GPU UI (`vello`); lacks mature text input, IME, accessibility, and rapid React mini-app iteration | Reference for DirectComposition / low-idle-CPU discipline |

### Reuse Decision: **Option B — Tauri 2 + Native Rust Win32 Core (Clean-Room Implementation)**

- **Why:** Combines Tauri 2's single-process WebView2 + React/TypeScript UI velocity (reusing AOI's exact design language, streaming chat UX, and modular mini-apps) with a native Rust Win32 core (`windows` crate) for:
  - True per-pixel transparent frameless windows (`island` + on-demand `mascot`).
  - Native Windows **GSMTC** (`GlobalSystemMediaTransportControlsSessionManager`) for real media metadata & transport controls without browser scraping.
  - Native Windows **fullscreen/game detection** (`SHQueryUserNotificationState`) so the Island auto-hides during exclusive fullscreen apps/games unless pinned.
  - Native **multi-monitor & DPI-aware** top-center placement and detached mascot boundary clamping.
  - Native **Rust HTTP/SSE proxy** to the AOI VPS (keeping API tokens out of browser localStorage/CORS and supporting clean offline/reconnecting states).
  - Clean **MIT/Apache-2.0** dependency tree with zero GPL copyleft contamination.

---

## 3. Friday Mk-II 2D Adaptation Strategy

- **Chosen Renderer:** Layered, hardware-accelerated **SVG + Spring 2D Rig** (`src/components/Friday2DRig.tsx`) faithfully matching Friday Mk-II's Aero-Capsule silhouette, ceramic shell shading, obsidian visor, dual ice-cobalt capsule eyes, antenna, floating magnetic hands, and full `manifest.json` expression/viseme contract.
- **Why over Rive for Phase 1–2:** Zero external `.riv` binary lock-in, crisp vector rendering at every Windows DPI (100%–250%), zero WASM runtime overhead, idle animation suspension (`0%` CPU when hidden/collapsed), and direct programmatic binding to AOI's expression & behavior states. Rive remains an optional future drop-in behind the same `FridayRigProps` interface.
