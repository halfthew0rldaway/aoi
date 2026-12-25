"""Unit tests for Friday Voice 2.0 / MiniSkydive local acoustic wake-word, English streaming ASR & daemon."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from starlette.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from integrations.miniskydive.adapter.speculative import (
    classify_execution_class,
    detect_cancellation,
    detect_correction,
    detect_session_goodbye,
    match_speculative_command,
)
from integrations.miniskydive.voice.asr_engine import format_english_transcript
from integrations.miniskydive.voice.daemon import VoiceDaemonConfig, VoiceDaemonCore, build_voice_daemon_app
from integrations.miniskydive.voice.kws_engine import (
    DEFAULT_KWS_MODEL_DIR,
    default_wake_phrases,
    encode_wake_phrase_tokens,
)


def test_format_english_transcript_normalizes_commands_and_questions() -> None:
    assert format_english_transcript("OPEN CRONE", is_final=True) == "Open Chrome."
    assert format_english_transcript("WAIT OPEN V S COAT INSTEAD", is_final=True) == "Wait open VS Code instead."
    assert format_english_transcript("OPEN SPOTTIFY", is_final=True) == "Open Spotify."
    assert format_english_transcript("WHAT IS THE CAPITAL OF FRANCE", is_final=True) == "What is the capital of France?"
    assert format_english_transcript("SWITCHED TO V S CODE", is_final=True) == "Switch to VS Code."
    assert format_english_transcript("USE FIRE FOX INSTEAD", is_final=True) == "Use Firefox instead."


def test_default_wake_phrases_strict_hey_friday() -> None:
    phrases = default_wake_phrases("Hey Friday")
    assert phrases == ("hey friday", "hei friday", "hay friday")
    assert "friday" not in phrases
    assert default_wake_phrases("friday") == ("friday",)


def test_speculative_english_commands_corrections_and_classes() -> None:
    up = match_speculative_command("Increase the volume.")
    assert up is not None and up.verb == "volume_up"
    dn = match_speculative_command("Decrease the volume.")
    assert dn is not None and dn.verb == "volume_down"
    mute = match_speculative_command("Mute the audio")
    assert mute is not None and mute.verb == "set_mute" and mute.target == "true"
    assert match_speculative_command("Delete all files") is None
    assert match_speculative_command("Don't open Chrome") is None

    assert classify_execution_class("Open Chrome") == "A_safe_reversible"
    assert classify_execution_class("Open that") == "B_ambiguous"
    assert classify_execution_class("Delete all files") == "C_consequential"

    assert detect_cancellation("Wait, don't do that.") is True
    assert detect_cancellation("Cancel that.") is True
    assert detect_session_goodbye("Goodbye Friday.") is True

    corr = detect_correction("Wait, open VS Code instead.")
    assert corr.is_correction is True
    assert corr.replacement is not None and corr.replacement.target == "Visual Studio Code"

    corr2 = detect_correction("Actually, wait. Use Firefox instead.")
    assert corr2.is_correction is True
    assert corr2.replacement is not None and corr2.replacement.target == "Mozilla Firefox"


def test_wake_phrase_token_encoding_uses_underscore_label() -> None:
    bpe = DEFAULT_KWS_MODEL_DIR / "bpe.model"
    tok = DEFAULT_KWS_MODEL_DIR / "tokens.txt"
    if not (bpe.is_file() and tok.is_file()):
        return
    line = encode_wake_phrase_tokens("HEY FRIDAY", bpe_model_path=bpe, tokens_path=tok)
    assert line.endswith("@HEY_FRIDAY")
    assert " " in line.split("@")[0]


def test_voice_daemon_auth_privacy_mute_and_session_lifecycle() -> None:
    os.environ["FRIDAY_VOICE_DAEMON_NO_MIC"] = "1"
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, silence_timeout_s=6.5))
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
        assert st.json()["config"]["wake_phrase"] == "hey friday"

        cfg = client.post(
            "/config",
            headers=hdr,
            json={"wake_phrase": "Hey Friday", "sensitivity": 0.7, "silence_timeout_s": 6.0},
        )
        assert cfg.status_code == 200
        assert cfg.json()["config"]["sensitivity"] == 0.7
        assert cfg.json()["config"]["silence_timeout_s"] == 6.0

        # Game Mode / Discord privacy pause releases mic while allowing PTT override
        pp = client.post("/control/privacy-pause", headers=hdr, json={"paused": True, "reason": "discord_voice"})
        assert pp.status_code == 200
        assert pp.json()["privacy_paused"] is True
        assert pp.json()["state"] == "game_mode_paused"
        assert core._need_mic_open() is False

        # Push-to-talk still works during privacy pause
        ptt = client.post("/control/start-listening", headers=hdr, json={"reason": "push_to_talk"})
        assert ptt.status_code == 200
        assert ptt.json()["ok"] is True

        # Unified Voice Identity: MiniSkydive daemon locks strictly to Gemini Aoede (en-GB), zero SAPI/Edge fallback
        tts_status = core.tts.status()
        assert tts_status["primary"] == "gemini"
        assert tts_status["voice_name"] == "Aoede"
        assert tts_status["default_voice"] == "gemini:Aoede"
        assert tts_status["language"] == "en-GB"
        assert tts_status["fallback_voice"] == "none"
        assert tts_status["edge_tts_installed"] is False
        assert tts_status["sapi5_installed"] is False
        assert core._need_mic_open() is True

        # Resume after Discord voice ends
        res = client.post("/control/privacy-pause", headers=hdr, json={"paused": False, "reason": ""})
        assert res.status_code == 200
        assert res.json()["privacy_paused"] is False

        # Global mute closes physical capture completely and blocks PTT
        m = client.post("/control/mute", headers=hdr, json={"muted": True})
        assert m.status_code == 200
        assert m.json()["state"] == "globally_muted"
        assert core._need_mic_open() is False
        ptt_blocked = client.post("/control/start-listening", headers=hdr, json={"reason": "push_to_talk"})
        assert ptt_blocked.json()["ok"] is False

        client.post("/control/mute", headers=hdr, json={"muted": False})
        es = client.post("/control/emergency-stop", headers=hdr)
        assert es.status_code == 200
        assert es.json()["ok"] is True
