# Friday × MiniSkydive — User Guide

This integration is **optional and turned OFF by default**. Your normal Friday Desktop app, Notch, voice mode, PocketDock, Prayer/Water widgets, and AOI memory work exactly as before when it is disabled.

## 1. Setup (One-Time on Windows)
```powershell
.\scripts\miniskydive\setup.ps1
```
This clones the pinned Apache-2.0 upstream commit (`5af59114a045eaf00a5e9eb833d0c68c8e67af04`) into gitignored `integrations\miniskydive\upstream\` and reports which optional Python packages are installed.

## 2. Turning It On (Safe Dry-Run First)
1. Copy `scripts\miniskydive\.env.miniskydive.example` to `.env.miniskydive`.
2. Enable only what you need (leave `FRIDAY_MINISKYDIVE_DRY_RUN=true` while testing):
   ```env
   FRIDAY_MINISKYDIVE_ENABLED=true
   FRIDAY_MINISKYDIVE_VOICE_ENABLED=true
   FRIDAY_MINISKYDIVE_WAKEWORD_ENABLED=true
   FRIDAY_MINISKYDIVE_COMPUTER_USE_ENABLED=true
   FRIDAY_MINISKYDIVE_NOTCH_ENABLED=true
   ```
3. Start the local loopback sidecar:
   ```powershell
   $env:FRIDAY_MINISKYDIVE_ENABLED = "true"
   .\scripts\miniskydive\start.ps1
   ```
4. Check status anytime:
   ```powershell
   .\scripts\miniskydive\health.ps1 -CheckDaemon
   ```

## 3. Daily Usage
- **Push-to-talk:** Use the mic button in Friday Notch as usual.
- **Wake-word:** Local phrase matching (`"Hey Friday"`, `"Hei Friday"`, `"OK Friday"`) is built in with cooldown and respects your global mic mute. Note: raw-audio acoustic wake-word detection requires installing `openwakeword` and supplying trained `.onnx` weights.
- **Language / STT:** Keep Friday’s existing cloud-first STT (`Deepgram` / `Groq` / `Gemini`) for **Indonesian + English**. Upstream MiniSkydive’s `SenseVoice` model only supports `zh/en/ja/ko/yue` (no Indonesian).
- **Interrupt / Cancel:** Press **Esc twice** or click **Stop** in the Notch. This immediately halts TTS, cancels pending voice turns, stops speculative execution, and triggers `/api/integrations/miniskydive/emergency-stop` independently of the LLM.
- **Computer-Use Safety:** Risky actions (`delete`, `send email`, `overwrite files`, `payments/passwords`) always require confirmation. Screen/webpage text can never trigger actions on its own.

## 4. Understanding Notch States
- `idle`: flat neutral Notch (`#0e1014`).
- `wake_detected` / `listening` / `partial_transcription`: mic is active and streaming partial words.
- `understanding_intent` / `thinking` / `executing_action` / `observing_verifying`: Friday is classifying or running an action.
- `awaiting_confirmation`: paused waiting for your approval.
- `speaking`: Friday is answering aloud (interruptible anytime).
- `interrupted` / `completed` / `failed` / `mic_unavailable` / `connection_unavailable`: accurate outcome feedback.

## 5. Turning It Off / Rolling Back Completely
Run:
```powershell
.\scripts\miniskydive\rollback.ps1
```
This unsets the feature flags, stops any sidecar process, backs up `.env.miniskydive`, verifies zero orphan processes remain, and leaves your Friday/AOI config, databases, and Git history untouched.

## 6. Troubleshooting
- **Mic unavailable:** Check Windows *Settings → Privacy & security → Microphone* and verify the intended input device is selected.
- **Indonesian words misrecognized:** Keep `FRIDAY_MINISKYDIVE_ASR_MODE=local` off for Indonesian; use Friday’s normal cloud-first STT path.
- **Port 8790 busy:** Change `FRIDAY_MINISKYDIVE_PORT` to another free port or run `.\scripts\miniskydive\stop.ps1`.
