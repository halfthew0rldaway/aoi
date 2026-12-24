# MiniSkydive Integration — Architecture, Security, Upgrade & Rollback

## 1. Upstream Pin & Attribution

- **Repository:** https://github.com/MiG-NJU/MiniSkydive
- **Version:** `0.2.1`
- **Pinned Commit SHA:** `5af59114a045eaf00a5e9eb833d0c68c8e67af04` (`Merge pull request #84 from MiG-NJU/fix/local-server-guard-and-vad-fallback`)
- **License:** Apache-2.0 (compatible with AOI/Friday; preserve upstream `LICENSE` notice when redistributing)
- **Local patches to upstream:** None (`[]`)
- **Packaging decision:** Upstream is **not** vendored into git (avoids 248 unrelated macOS/Android/MuJoCo/arena files). It runs as an optional managed loopback sidecar (`127.0.0.1:8790`) when explicitly installed and enabled via feature flags.

## 2. Capability Reuse Matrix

| Capability | MiniSkydive (`5af5911`) | Existing Friday / AOI | Integration Decision |
|---|---|---|---|
| Wake-word | **Missing** (pure continuous VAD) | Local phrase matching (`matchWakePhrase`) + PTT | **Improve locally** (`adapter/wakeword.py` + `LocalWakeWordGate`, local-only, cooldown-gated) |
| Audio capture | `sounddevice` / `ffmpeg` mic stream | Adaptive WebAudio DSP (`audioPipeline.ts`) | **Reuse Friday** (avoid dual mic contention) |
| Streaming ASR | CPU `SenseVoice-Small int8` (`zh/en/ja/ko/yue` — **no Indonesian**) | Cloud-first Deepgram/Groq/Gemini + local `faster-whisper` (`local_stt.rs`) | **Reuse Friday** for ID+EN; upstream SenseVoice optional only for EN/ZH |
| VAD | CPU `SileroVAD` ONNX | Local WebAudio RMS/ZCR VAD | **Optional reuse** via upstream sidecar |
| Full-duplex | OpenAI Realtime / Gemini Live WS (`realtime_bridge.py`) | Streaming turn controller + barge-in | **Optional reuse** via sidecar (disabled by default) |
| Barge-in | `Esc` monitor + `/v1/control/stop` | `VoiceController.interrupt()` + `DoubleEscDetector` | **Reuse Friday** + propagate stop to sidecar |
| TTS | **Missing** (captions / Realtime audio only) | Edge-TTS / Windows Speech / browser TTS | **Reuse Friday** |
| Screen observation | Win32 GDI `BitBlt` / `mss` + Per-Monitor DPI v2 | Basic screenshot (`local_take_screenshot`) | **Reuse MiniSkydive** behind policy gate |
| GUI execution | Win32 `SendInput` Unicode/CJK/mouse/drag/hotkey (`windows_executor.py`) | App/volume/media/lock native Rust (`local_actions.rs`) | **Reuse MiniSkydive** only for complex GUI steps |
| Fast action routing | `match_instant_partial_prep` (partial open_app/url) | `capabilityRouter.ts` + `voiceDecisionGate.ts` | **Reuse & adapt** (`speculative.py` + `miniskydiveAdapter.ts`) |
| Deep planning | Dual-mode HTTP VLM + `PostActionReflector` | Canonical AOI (`friday_chat.py` / Ariaseta) | **AOI authoritative**; MiniSkydive executes scoped GUI sub-goals |
| MCP integration | `skydive-agent-mcp` stdio server | AOI tool registry + OpenClaw MCP bridge | **Deferred / optional** (do not duplicate existing tools) |
| Action verification | Post-action annotated screenshot reflector | `ActionStreamGuard` + `ToolResultLedger` | **Combine** (AOI owns authority; sidecar returns evidence) |
| Permission handling | Loopback-only `LocalOriginGuard` (**no HTTP login!**) | AOI auth tiers + confirmation tokens + `ActionStreamGuard` | **Wrap with Friday/AOI policy** (`permissions/policy.py`) |
| NOCA | Not present in this repo | Not present in this repo | **Coordinator slot reserved** (`FRIDAY_NOCA_EXECUTION_ENABLED=false`) |

## 3. Architecture & Data Flow

```mermaid
flowchart LR
    U["User Voice / Esc"] --> WW["Local Wake-Word Gate"]
    WW --> VC["Friday VoiceController (15-state)"]
    VC --> SPEC["Speculative Fast Path (ID + EN)"]
    VC --> VDG["VoiceDecisionGate"]
    SPEC --> COORD["GuiExecutionCoordinator (single lock)"]
    VDG --> NATIVE["Friday Native Rust Actions"]
    VDG --> AOI["AOI Canonical Brain (Memory + Auth)"]
    AOI --> POL["Permission Policy & Prompt-Injection Guard"]
    POL --> COORD
    COORD --> NATIVE
    COORD --> MS["MiniSkydive Sidecar (127.0.0.1:8790)"]
    COORD -.-> NOCA["Optional NOCA Backend (reserved)"]
    VC --> NOTCH["Friday Island Notch UI"]
```

```mermaid
sequenceDiagram
    participant U as User
    participant N as Friday Notch / VoiceController
    participant S as SpeculativeTurnCoordinator
    participant C as GuiExecutionCoordinator
    participant A as Friday Native / MiniSkydive
    U->>N: "Friday, open Chrome" (partial)
    N->>S: handleUtterance(partial)
    S->>C: acquire(friday_native, gen=1)
    C-->>A: open Chrome immediately (zero LLM wait)
    U->>N: "Wait, not Chrome. Open VS Code."
    N->>S: handleUtterance(correction)
    S->>C: supersede(gen=1 -> gen=2)
    C-->>A: cancel prior, open VS Code
    N-->>U: Notch shows interrupted -> executing -> completed
```

## 4. Folder Structure

```text
integrations/miniskydive/
├── UPSTREAM.json            # Pinned repo, SHA, Apache-2.0 license, dep audit
├── README.md
├── configuration/flags.py   # All flags default False; strict loopback validation
├── permissions/policy.py    # 6 risk tiers, prompt-injection & redaction guards
├── lifecycle/coordinator.py # Single GUI execution lock, timeout, audit ledger
├── lifecycle/supervisor.py  # Lazy Win32 CREATE_NO_WINDOW sidecar supervisor
├── adapter/speculative.py   # ID+EN partial matcher & correction parser
├── adapter/wakeword.py      # Local-only phrase wake-word gate (cooldown + mic off)
├── adapter/client.py        # Loopback-only HTTP client wrapped in policy + lock
├── health/probe.py          # Honest secret-free readiness & dep probe
└── bridge/__init__.py       # Reserved AOI router hook

friday-desktop/src/lib/miniskydiveAdapter.ts
friday-desktop/src/__tests__/miniskydiveAdapter.test.ts
tests/integrations/miniskydive/test_miniskydive_integration.py
docs/integrations/miniskydive/ARCHITECTURE.md
```

## 5. Feature Flags (Default OFF)

```env
FRIDAY_MINISKYDIVE_ENABLED=false
FRIDAY_MINISKYDIVE_VOICE_ENABLED=false
FRIDAY_MINISKYDIVE_WAKEWORD_ENABLED=false
FRIDAY_MINISKYDIVE_COMPUTER_USE_ENABLED=false
FRIDAY_MINISKYDIVE_NOTCH_ENABLED=false
FRIDAY_NOCA_EXECUTION_ENABLED=false
FRIDAY_MINISKYDIVE_HOST=127.0.0.1
FRIDAY_MINISKYDIVE_PORT=8790
FRIDAY_MINISKYDIVE_ACTION_TIMEOUT_S=15
FRIDAY_MINISKYDIVE_CONFIRM_RISKY=true
```

Non-loopback `FRIDAY_MINISKYDIVE_HOST` values raise `ValueError` immediately.

## 6. Security & Resource Profile

- **Security:** MiniSkydive's HTTP API has **no authentication token** (only `LocalOriginGuard`). Keep it strictly on `127.0.0.1`, never expose via Caddy/Tailscale, and route all calls through `permissions/policy.py` + `GuiExecutionCoordinator`. Observed screen/webpage text is always tagged `trust_level="untrusted_external_desktop"` and can never authorize mutations.
- **Hardware budget (Ryzen 5 2600 / RTX 2060 6GB / 16GB RAM):** Silero VAD ONNX runs on CPU with zero GPU VRAM. `SenseVoice-Small int8` (~200+ MB on disk) is optional and English/CJK-only. Keep RTX 2060 free for gaming/Blender by using existing Friday cloud-first STT (`Deepgram`/`Groq`/`Gemini`) for Indonesian+English.
- **No telemetry found** anywhere in upstream `src/`.

## 7. Upgrade, Rollback & Complete Removal

- **Upgrade upstream:**
  1. Clone target SHA into a scratch folder; inspect `LICENSE`, `pyproject.toml`, and `api/security.py`.
  2. Re-run upstream `tests/test_security_guard.py` and `tests/test_windows_and_android.py`.
  3. Update `UPSTREAM.json` commit SHA and run `pytest tests/integrations/miniskydive/`.
- **Instant rollback (zero code change):** Set `FRIDAY_MINISKYDIVE_ENABLED=false` (or unset all `FRIDAY_MINISKYDIVE_*` vars) and restart. Zero sidecar processes spawn.
- **Complete removal:** Switch back to `main` (or delete `integrations/miniskydive/`, `tests/integrations/miniskydive/`, `docs/integrations/miniskydive/`, `friday-desktop/src/lib/miniskydiveAdapter.ts`, and `friday-desktop/src/__tests__/miniskydiveAdapter.test.ts`). No core AOI database, Notch setting, or existing voice configuration is modified.
