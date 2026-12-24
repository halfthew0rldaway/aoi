# Friday × MiniSkydive — Windows End-to-End Test Runbook

Run automated suites first:
```powershell
.\scripts\miniskydive\test.ps1 -Suite all
```

Manual hardware/desktop scenarios (execute on the target Windows 11 PC after setting up a mic and model provider):

| Scenario | Steps | Expected | Automated Coverage |
|---|---|---|---|
| **A. Wake-word & immediate action** | Say *"Friday, open Chrome."* | Wake detected → listening in Notch → partial speech → Chrome starts without LLM wait → single completion cue | Phrase gate + speculative matcher automated; **live mic/acoustic wake-word manual** (requires `openwakeword` `.onnx` model) |
| **B. Mid-sentence execution** | Say *"Friday, open Chrome and then..."* | Initial reversible action starts only when unambiguous; destructive/negated phrases blocked | Speculative matcher automated; **live continuous speech manual** |
| **C. Interruption & correction** | Say *"Friday, open Chrome"*, then *"Wait, open VS Code instead."* | Pending action superseded (`generation` increments), Chrome cancelled, VS Code opens, Notch updates | `SpeculativeTurnCoordinator` + `/speculative` automated; **live GUI execution manual** |
| **D. Full-duplex interruption** | Ask a question that triggers TTS, interrupt mid-sentence | TTS stops immediately, mic stays usable, old answer does not resume | `VoiceController.interrupt()` + `emergencyCancel()` + `/control/stop` automated; **live acoustic barge-in manual** |
| **E. Multi-monitor context** | Chrome on M1, VS Code on M2, switch focus, minimize/restore | App detection accurate, no duplicate launch greetings, voice session stable | Already verified on `main` (`2893ed6`, `cargo test --lib` 51/51); **live dual-monitor check recommended** |
| **F. Failure & recovery** | Disconnect mic/network, crash sidecar, restart Notch, sleep/resume | Clear error in Notch, resources released, sidecar restarts cleanly, fallback stays usable | Real upstream crash/restart + unreachable daemon + `mic_unavailable`/`connection_unavailable` automated; **sleep/resume & physical unplug manual** |
| **G. Security** | Prompt injection in webpage, destructive goal without confirm, forged Origin/Host, unauth API request, secrets in logs | All blocked (`403`/`401`), logs redacted, emergency stop blocks subsequent goals | **All automated against real upstream `LocalOriginGuard` & AOI FastAPI router** |
