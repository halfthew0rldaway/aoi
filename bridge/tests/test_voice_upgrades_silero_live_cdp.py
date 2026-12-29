"""Regression & unit tests for Silero VAD gate, daemon echo_rms fix, Gemini Live opt-in adapter, and CDP attach."""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np

_REPO = Path(__file__).resolve().parents[2]
_BRIDGE = _REPO / "bridge"
if str(_BRIDGE) not in sys.path:
    sys.path.insert(0, str(_BRIDGE))
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


def test_silero_vad_gate_loads_silero_and_falls_back_gracefully(tmp_path: Path) -> None:
    from integrations.miniskydive.voice.vad_engine import DEFAULT_SILERO_VAD_MODEL, SileroVadGate

    # Missing model degrades safely without crashing
    missing = SileroVadGate(model_path=tmp_path / "does_not_exist.onnx")
    assert missing.load() is False
    assert missing.is_available() is False
    assert missing.process_frame(np.zeros(512, dtype=np.float32)) is None
    assert missing.status()["backend"] == "energy_fallback"

    # Real downloaded Silero ONNX model on D: loads and rejects pure silence
    if DEFAULT_SILERO_VAD_MODEL.is_file():
        real = SileroVadGate(model_path=DEFAULT_SILERO_VAD_MODEL)
        assert real.load() is True
        assert real.is_available() is True
        assert real.process_frame(np.zeros(512, dtype=np.float32)) is False
        assert real.status()["backend"] == "silero_onnx"
        real.reset()
        assert real.status()["last_is_speech"] is False


def test_daemon_health_exposes_vad_and_barge_in_logs_pre_reset_echo() -> None:
    src = (_REPO / "integrations" / "miniskydive" / "voice" / "daemon.py").read_text(encoding="utf-8")
    assert "pre_reset_echo_rms = self._tts_echo_rms" in src
    assert '"vad": self.vad.status()' in src
    assert "vad_speech = self.vad.process_frame(samples)" in src


def test_gemini_live_adapter_strict_governance_and_protocol() -> None:
    import gemini_live_session as gl

    fake_secret = "AIzaFAKE_TEST_KEY_SHOULD_NEVER_APPEAR_1234"
    # Disabled temporarily overrides opt-in
    st_dis = gl.get_gemini_live_status(
        {
            "FRIDAY_GEMINI_VOICE_STATUS": "disabled_temporarily",
            "FRIDAY_VOICE_LIVE_MODE": "gemini_live",
            "FRIDAY_VOICE_GEMINI_KEY_A": fake_secret,
        }
    )
    assert st_dis["ready"] is False
    assert st_dis["reason"] == "gemini_voice_disabled_temporarily"
    assert fake_secret not in json.dumps(st_dis)

    # Not opted in even when Gemini voice allowed
    st_no_opt = gl.get_gemini_live_status(
        {
            "FRIDAY_GEMINI_VOICE_STATUS": "enabled",
            "FRIDAY_VOICE_LIVE_MODE": "deepgram",
            "FRIDAY_VOICE_GEMINI_KEY_A": fake_secret,
        }
    )
    assert st_no_opt["ready"] is False
    assert st_no_opt["reason"] == "not_opted_in"

    # Never uses secondary keys B/C to bypass primary_only policy
    st_only_b = gl.get_gemini_live_status(
        {
            "FRIDAY_GEMINI_VOICE_STATUS": "enabled",
            "FRIDAY_VOICE_LIVE_MODE": "gemini_live",
            "FRIDAY_VOICE_GEMINI_KEY_B": fake_secret,
        }
    )
    assert st_only_b["ready"] is False
    assert st_only_b["reason"] == "primary_voice_credential_missing"

    # Ready strictly with primary key + explicit opt-in + allowed flag
    st_ok = gl.get_gemini_live_status(
        {
            "FRIDAY_GEMINI_VOICE_STATUS": "enabled",
            "FRIDAY_VOICE_LIVE_MODE": "gemini_live",
            "FRIDAY_VOICE_GEMINI_KEY_A": fake_secret,
        }
    )
    assert st_ok["ready"] is True
    assert st_ok["credential_policy"] == "primary_only"
    assert fake_secret not in json.dumps(st_ok)

    # Setup, PCM encoding, server event parsing (audio + barge-in + tool call), and tool response
    setup = gl.build_setup_message()
    assert setup["setup"]["generationConfig"]["responseModalities"] == ["AUDIO"]
    tool_names = {t["name"] for t in setup["setup"]["tools"][0]["functionDeclarations"]}
    assert {"open_app", "spotify_play", "youtube_play", "media_control", "manage_window", "inspect_desktop"} <= tool_names

    enc = gl.encode_pcm16_input(b"\x00\x01\x02\x03")
    assert enc["realtimeInput"]["mediaChunks"][0]["mimeType"] == "audio/pcm;rate=16000"

    raw_srv = json.dumps(
        {
            "serverContent": {
                "interrupted": True,
                "inputTranscription": {"text": "play alkateri"},
                "modelTurn": {
                    "parts": [
                        {
                            "inlineData": {
                                "mimeType": "audio/pcm;rate=24000",
                                "data": base64.b64encode(b"\x00\x00").decode("ascii"),
                            }
                        }
                    ]
                },
            },
            "toolCall": {
                "functionCalls": [{"id": "c1", "name": "spotify_play", "args": {"query": "Alkateri"}}]
            },
        }
    )
    parsed = gl.parse_server_message(raw_srv)
    assert parsed["interrupted"] is True
    assert parsed["input_transcript"] == "play alkateri"
    assert len(parsed["audio_chunks"]) == 1
    assert parsed["tool_calls"][0]["name"] == "spotify_play"

    resp_msg = gl.build_tool_response_message([{"id": "c1", "name": "spotify_play", "response": {"ok": True}}])
    assert resp_msg["toolResponse"]["functionResponses"][0]["id"] == "c1"


def test_browser_automation_loopback_cdp_probe_and_strategy() -> None:
    import browser_automation as ba

    with patch.object(ba, "probe_local_cdp_endpoint", return_value="http://127.0.0.1:9222"):
        with patch.dict("os.environ", {"PLAYWRIGHT_CDP_URL": ""}, clear=False):
            assert ba.effective_cdp_url() == "http://127.0.0.1:9222"
            st = ba.probe_playwright_status()
            assert st["local_cdp_live"] is True
            assert st["strategy"] == "cdp_attach"
