"""Unit tests for Friday x MiniSkydive local acoustic wake-word, English streaming ASR & voice daemon."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from starlette.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from integrations.miniskydive.adapter.speculative import detect_correction, match_speculative_command
from integrations.miniskydive.voice.asr_engine import format_english_transcript
from integrations.miniskydive.voice.daemon import VoiceDaemonConfig, VoiceDaemonCore, build_voice_daemon_app
from integrations.miniskydive.voice.kws_engine import DEFAULT_KWS_MODEL_DIR, encode_wake_phrase_tokens


def test_format_english_transcript_normalizes_commands_and_questions() -> None:
    assert format_english_transcript("OPEN CRONE", is_final=True) == "Open Chrome."
    assert format_english_transcript("WAIT OPEN V S COAT INSTEAD", is_final=True) == "Wait open VS Code instead."
    assert format_english_transcript("OPEN SPOTTIFY", is_final=True) == "Open Spotify."
    assert format_english_transcript("WHAT IS THE CAPITAL OF FRANCE", is_final=True) == "What is the capital of France?"
    assert format_english_transcript("SWITCHED TO V S CODE", is_final=True) == "Switch to VS Code."


def test_speculative_english_commands_and_instead_correction() -> None:
    up = match_speculative_command("Increase the volume.")
    assert up is not None and up.verb == "volume_up"
    dn = match_speculative_command("Decrease the volume.")
    assert dn is not None and dn.verb == "volume_down"
    mute = match_speculative_command("Mute the audio")
    assert mute is not None and mute.verb == "set_mute" and mute.target == "true"
    assert match_speculative_command("Delete all files") is None
    assert match_speculative_command("Don't open Chrome") is None

    corr = detect_correction("Wait, open VS Code instead.")
    assert corr.is_correction is True
    assert corr.replacement is not None and corr.replacement.target == "Visual Studio Code"


def test_wake_phrase_token_encoding_uses_underscore_label() -> None:
    bpe = DEFAULT_KWS_MODEL_DIR / "bpe.model"
    tok = DEFAULT_KWS_MODEL_DIR / "tokens.txt"
    if not (bpe.is_file() and tok.is_file()):
        return
    line = encode_wake_phrase_tokens("HEY FRIDAY", bpe_model_path=bpe, tokens_path=tok)
    assert line.endswith("@HEY_FRIDAY")
    assert " " in line.split("@")[0]


def test_voice_daemon_auth_and_emergency_stop() -> None:
    os.environ["FRIDAY_VOICE_DAEMON_NO_MIC"] = "1"
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=False))
    app = build_voice_daemon_app(core, auth_token="test-secret-token-1234567890")
    with TestClient(app) as client:
        # /health is non-sensitive
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["ok"] is True

        # Privileged endpoints reject missing or bad token
        assert client.get("/status").status_code == 401
        assert client.get("/devices", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.post("/control/emergency-stop").status_code == 401

        hdr = {"Authorization": "Bearer test-secret-token-1234567890"}
        st = client.get("/status", headers=hdr)
        assert st.status_code == 200
        assert "config" in st.json()

        cfg = client.post("/config", headers=hdr, json={"wake_phrase": "friday", "sensitivity": 0.7})
        assert cfg.status_code == 200
        assert cfg.json()["config"]["sensitivity"] == 0.7

        es = client.post("/control/emergency-stop", headers=hdr)
        assert es.status_code == 200
        assert es.json()["ok"] is True
