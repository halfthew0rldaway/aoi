# Friday Desktop — Native Windows Companion, Dynamic Island & Floating Friday Mk-II

Native Windows 10/11 desktop companion for the **AOI / Friday** Personal Intelligence ecosystem.

## Architecture (see [ADR-001](docs/ADR-001-architecture-and-notch-research.md))

- **Runtime:** Tauri 2 + Native Rust Win32 Core (`src-tauri/src/`) + React 19 + TypeScript + Vite (`src/`)
- **Two Transparent Frameless Windows (Single Process):**
  1. **Friday Island (`island`)**: Subtle `236×42` black pill at the top center of the selected monitor. Hover expands smoothly (`560×316`) with pin-open, Escape-to-collapse, and automatic fullscreen/game hiding via `SHQueryUserNotificationState`.
  2. **Detached Friday Companion (`mascot`)**: Press & drag **Friday Mk-II** physically out of the notch to float freely over the desktop (`160×168`), drag across monitors with persisted coordinates, and click to open **Compact AOI Chat** streaming directly from `https://aoi-batam.taila787fd.ts.net/api/chat/stream`.
- **Friday Mk-II 2D Rig (`src/components/Friday2DRig.tsx`)**: Faithful 2D vector adaptation of AOI's Aero-Capsule robotic companion (satin ceramic shell, dark obsidian visor, dual ice-cobalt capsule eyes, right-tilted antenna, floating magnetic hands, full expression & gaze channels, original `.ogg` SFX in `public/sfx/`).
- **Modular Mini-Apps (`src/components/MiniApps.tsx`)**: AOI Intelligence & Telemetry, Media (**Windows GSMTC** native playback controls), Todo, Focus Pomodoro, Weather (AOI Weather Intelligence), Calendar, Water, Prayer (WIB), File Shelf, and Settings & Permissions.

## Development & Build

```powershell
# 1. Install frontend dependencies
npm install

# 2. Run unit tests & verify production bundle
npm test
npm run build

# 3. Launch native Windows desktop app (requires crates.io TLS access for first Cargo build)
npm run tauri dev

# 4. Build Windows installer (.msi / .exe)
npm run tauri build
```
