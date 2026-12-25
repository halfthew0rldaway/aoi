"""Single-owner local loopback Voice & Acoustic Wake-Word Daemon (127.0.0.1:18792).

Security & privacy:
- Strictly loopback-bound (`127.0.0.1`).
- Bearer token auth on every endpoint except non-sensitive `/health`.
- CSPRNG token persisted to `.runtime/voice_token` (never logged or committed).
- Holds at most ONE microphone InputStream; releases hardware completely when disabled or idle without wake.
- Zero raw audio persisted to disk (PCM chunks exist only in memory).
"""
from __future__ import annotations

import asyncio
import collections
from contextlib import asynccontextmanager
import hmac
import io
import json
import logging
import os
import re
import secrets
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator

import numpy as np
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from ..adapter.speculative import (
    CorrectionResult,
    SpeculativeCommand,
    classify_execution_class,
    detect_cancellation,
    detect_correction,
    detect_session_goodbye,
    match_speculative_command,
)
from .asr_engine import SherpaOnnxStreamingEnglishASR
from .kws_engine import DEFAULT_KWS_MODEL_DIR, SAMPLE_RATE, SherpaOnnxWakeWordEngine, default_wake_phrases
from .tts_engine import LocalEnglishTTSEngine

_LOG = logging.getLogger("friday.miniskydive.voice_daemon")
_RUNTIME_DIR = Path(__file__).resolve().parents[1] / ".runtime"
TOKEN_FILE = _RUNTIME_DIR / "voice_token"
DEFAULT_PORT = 18792
FRAME_SAMPLES = 512  # 32ms @ 16kHz


def load_or_create_token() -> str:
    env_tok = os.environ.get("FRIDAY_VOICE_LOCAL_TOKEN", "").strip()
    if env_tok:
        return env_tok
    _RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    if TOKEN_FILE.is_file():
        existing = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if len(existing) >= 24:
            return existing
    tok = secrets.token_urlsafe(32)
    TOKEN_FILE.write_text(tok, encoding="utf-8")
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass
    return tok


def resample_to_16k_mono(pcm16: bytes, src_rate: int, channels: int = 1) -> np.ndarray:
    arr = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        arr = arr.reshape(-1, channels).mean(axis=1)
    if src_rate == SAMPLE_RATE or arr.size == 0:
        return arr
    new_len = max(1, int(round(arr.size * SAMPLE_RATE / src_rate)))
    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
    return np.interp(x_new, x_old, arr).astype(np.float32)


def wav_bytes_to_16k_float32(wav_bytes: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValueError(f"Unsupported WAV sample width: {sw}")
    return resample_to_16k_mono(raw, sr, ch)


@dataclass
class VoiceDaemonConfig:
    wake_enabled: bool = True
    mic_enabled: bool = True
    wake_phrase: str = "hey friday"
    sensitivity: float = 0.65
    cooldown_ms: int = 2500
    mic_device: str | int | None = None
    barge_in_enabled: bool = True
    silence_timeout_s: float = 6.5
    listen_timeout_s: float = 24.0
    voice_id: str = "gemini:Aoede"
    voice_rate: float = 1.0
    kws_model_dir: str = str(DEFAULT_KWS_MODEL_DIR)


@dataclass
class DaemonMetrics:
    started_at: float = field(default_factory=time.time)
    wake_hits: int = 0
    partial_events: int = 0
    final_events: int = 0
    barge_ins: int = 0
    echo_suppressed: int = 0
    mic_reconnects: int = 0
    dropped_frames: int = 0
    sessions_completed: int = 0
    last_wake_latency_ms: float | None = None
    last_first_partial_ms: float | None = None
    last_final_ms: float | None = None
    last_rms_db: float = -96.0


class VoiceDaemonCore:
    """Thread-safe single-owner coordinator for mic capture, KWS, streaming ASR, barge-in & SSE."""

    def __init__(self, cfg: VoiceDaemonConfig | None = None) -> None:
        self.cfg = cfg or VoiceDaemonConfig()
        self.metrics = DaemonMetrics()
        self.kws = SherpaOnnxWakeWordEngine(
            model_dir=self.cfg.kws_model_dir,
            phrases=default_wake_phrases(self.cfg.wake_phrase),
            sensitivity=self.cfg.sensitivity,
            cooldown_ms=self.cfg.cooldown_ms,
            enabled=self.cfg.wake_enabled,
            mic_enabled=self.cfg.mic_enabled,
        )
        self.asr = SherpaOnnxStreamingEnglishASR()
        self.tts = LocalEnglishTTSEngine(default_voice=self.cfg.voice_id)

        self._lock = threading.Lock()
        self._state = "idle"  # idle | wake_listening | wake_detected | listening | speaking | interrupted | mic_unavailable | game_mode_paused | globally_muted
        self._speaking = False
        self._speaking_mode = "normal"  # "normal" | "wake_ack" | "short_ack"
        self._speaking_text = ""
        self._recent_spoken_text = ""
        self._recent_spoken_until = 0.0
        self._speaking_started_at = 0.0
        self._kws_suppress_until = 0.0
        self._executing = False
        self._mic_muted = False
        self._privacy_paused = False
        self._privacy_pause_reason = ""
        self._ptt_active = False
        self._session_id: str | None = None
        self._listen_started_at = 0.0
        self._last_voice_activity_at = 0.0
        self._first_partial_recorded = False
        self._active_turn_id = 0
        self._noise_floor_rms = 0.004
        self._barge_in_streak = 0
        self._kws_energy_tail = 0
        self._last_emitted_mic_level_at = 0.0
        self._last_mic_error: str | None = None
        self._device_name = ""
        self._capture_rate = SAMPLE_RATE
        self._device_reopen_requested = False
        self._stream_open = False
        self._stop_event = threading.Event()
        self._mic_thread: threading.Thread | None = None
        self._pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=16)  # ~512ms RAM-only

        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._event_seq = 0

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def _emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        self._event_seq += 1
        evt = {
            "seq": self._event_seq,
            "type": event_type,
            "ts_ms": int(time.time() * 1000),
            "state": self._state,
            "turn_id": self._active_turn_id,
            "session_id": self._session_id,
            **(payload or {}),
        }
        loop = self._loop
        if loop is None or loop.is_closed():
            return

        def _push() -> None:
            for q in list(self._subscribers):
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    q.put_nowait(evt)
                except asyncio.QueueFull:
                    pass

        try:
            loop.call_soon_threadsafe(_push)
        except RuntimeError:
            pass

    def _resolve_mic_device(self) -> int | str | None:
        dev = self.cfg.mic_device
        if dev is None or dev == "" or str(dev).lower() in ("default", "auto"):
            return None
        if isinstance(dev, int):
            return dev
        dev_str = str(dev).strip()
        if dev_str.isdigit():
            return int(dev_str)
        # Match by case-insensitive substring against PortAudio input devices (supports WebView2 labels)
        try:
            import sounddevice as sd  # type: ignore[import-not-found]

            needle = dev_str.lower()
            for idx, d in enumerate(sd.query_devices()):
                if int(d.get("max_input_channels", 0)) > 0 and needle in str(d.get("name", "")).lower():
                    return idx
        except Exception:
            pass
        return None

    def _standby_state_unlocked(self) -> str:
        if not self.cfg.mic_enabled or self._mic_muted:
            return "globally_muted"
        if self._privacy_paused:
            return "game_mode_paused"
        if self.cfg.wake_enabled:
            return "wake_listening"
        return "idle"

    def list_input_devices(self) -> list[dict[str, Any]]:
        try:
            import sounddevice as sd  # type: ignore[import-not-found]

            default_in = sd.default.device[0]
            out: list[dict[str, Any]] = []
            for idx, d in enumerate(sd.query_devices()):
                if int(d.get("max_input_channels", 0)) > 0:
                    out.append(
                        {
                            "index": idx,
                            "name": str(d.get("name", "")),
                            "channels": int(d.get("max_input_channels", 0)),
                            "sample_rate": float(d.get("default_samplerate", 16000.0)),
                            "is_default": idx == default_in,
                        }
                    )
            return out
        except Exception as exc:
            return [{"index": -1, "name": f"Unavailable: {exc}", "channels": 0, "sample_rate": 0, "is_default": False}]

    def start_mic_loop(self) -> None:
        if self._mic_thread and self._mic_thread.is_alive():
            return
        self._stop_event.clear()
        self._mic_thread = threading.Thread(target=self._mic_worker, name="friday-mic-loop", daemon=True)
        self._mic_thread.start()

    def stop_mic_loop(self) -> None:
        self._stop_event.set()
        if self._mic_thread and self._mic_thread.is_alive():
            self._mic_thread.join(timeout=2.0)
        self._mic_thread = None
        self._stream_open = False

    def _need_mic_open(self) -> bool:
        if not self.cfg.mic_enabled or self._mic_muted:
            return False
        if self._privacy_paused and not self._ptt_active:
            return False
        return bool(self.cfg.wake_enabled or self._state == "listening" or self._speaking or self._ptt_active)

    def _mic_worker(self) -> None:
        import sounddevice as sd  # type: ignore[import-not-found]

        backoff_s = 1.0
        while not self._stop_event.is_set():
            if not self._need_mic_open():
                if self._stream_open:
                    self._stream_open = False
                    reason = (
                        "globally_muted"
                        if self._mic_muted or not self.cfg.mic_enabled
                        else (f"privacy_paused:{self._privacy_pause_reason}" if self._privacy_paused else "idle_or_disabled")
                    )
                    self._emit("mic_released", {"reason": reason})
                time.sleep(0.12)
                continue

            self._device_reopen_requested = False
            device = self._resolve_mic_device()
            capture_rate = SAMPLE_RATE
            try:
                dev_info = sd.query_devices(device, "input")
                self._device_name = str(dev_info.get("name", ""))
                capture_rate = int(float(dev_info.get("default_samplerate", SAMPLE_RATE))) or SAMPLE_RATE
                # Prefer 16kHz mono directly if accepted; otherwise capture native rate and resample in memory.
                try:
                    sd.check_input_settings(device=device, samplerate=SAMPLE_RATE, channels=1, dtype="int16")
                    capture_rate = SAMPLE_RATE
                except Exception:
                    pass
                self._capture_rate = capture_rate
                blocksize = max(256, int(round(capture_rate * 0.032)))
                with sd.RawInputStream(
                    samplerate=capture_rate,
                    blocksize=blocksize,
                    device=device,
                    channels=1,
                    dtype="int16",
                ) as stream:
                    self._stream_open = True
                    if self._state in ("idle", "mic_unavailable") and self.cfg.wake_enabled and not self._privacy_paused:
                        self._state = "wake_listening"
                    if self._last_mic_error is not None:
                        self._last_mic_error = None
                        self.metrics.mic_reconnects += 1
                        self._emit("mic_recovered", {"sample_rate": capture_rate, "device": self._device_name})
                    else:
                        self._emit("mic_ready", {"sample_rate": capture_rate, "device": self._device_name})
                    backoff_s = 1.0

                    while not self._stop_event.is_set() and self._need_mic_open() and not self._device_reopen_requested:
                        raw, overflowed = stream.read(blocksize)
                        if overflowed:
                            self.metrics.dropped_frames += 1
                            continue
                        samples = resample_to_16k_mono(bytes(raw), capture_rate, 1)
                        self.process_audio_frame(samples)
            except Exception as exc:
                self._stream_open = False
                err_msg = f"{type(exc).__name__}: {exc}"
                if err_msg != self._last_mic_error:
                    self._last_mic_error = err_msg
                    self._state = "mic_unavailable"
                    self._emit("mic_unavailable", {"error": err_msg})
                # Bounded reconnect backoff
                waited = 0.0
                while waited < backoff_s and not self._stop_event.is_set() and not self._device_reopen_requested:
                    time.sleep(0.15)
                    waited += 0.15
                backoff_s = min(8.0, backoff_s * 2.0)

        self._stream_open = False

    def process_audio_frame(self, samples: np.ndarray, *, now_ms: int | None = None) -> list[dict[str, Any]]:
        """Process one 16kHz float32 mono frame (shared by live mic loop and real-WAV eval)."""
        events: list[dict[str, Any]] = []
        if samples.size == 0:
            return events

        rms = float(np.sqrt(np.mean(samples * samples)))
        rms_db = round(20.0 * np.log10(max(rms, 1e-5)), 1)
        self.metrics.last_rms_db = rms_db

        # Adaptive noise floor only when idle/standby & not speaking
        if self._state in ("idle", "wake_listening") and not self._speaking and rms < max(0.03, self._noise_floor_rms * 3.0):
            self._noise_floor_rms = 0.985 * self._noise_floor_rms + 0.015 * max(0.001, rms)

        now_s = time.monotonic()
        now_perf = time.perf_counter()
        if (now_s - self._last_emitted_mic_level_at) >= 0.12 and (self._state == "listening" or self._speaking):
            self._last_emitted_mic_level_at = now_s
            self._emit("mic_level", {"level": round(min(1.0, rms * 10.0), 3), "rms_db": rms_db})

        # Keep tiny RAM pre-roll so first syllable right after "Hey Friday" or barge-in isn't clipped
        self._pre_roll.append(samples.copy())

        # 1) Full-duplex barge-in & concurrent listening while Friday is speaking
        if self._speaking and self.cfg.barge_in_enabled and self.cfg.mic_enabled and not self._mic_muted:
            self._last_voice_activity_at = now_perf
            elapsed_speak = now_perf - self._speaking_started_at
            # During brief wake or short task acknowledgements ("Hmm? Yeah?", "Sure!", "On it."),
            # keep ASR continuously hot after a 120ms onset settle while filtering self-echo text
            # and suppressing KWS so Friday's Aoede voice never retriggers itself or blocks the user!
            if self._speaking_mode in ("wake_ack", "short_ack") and elapsed_speak >= 0.12:
                asr_ev = self.asr.feed_float32(samples, sample_rate=SAMPLE_RATE)
                if asr_ev is not None and asr_ev.text.strip():
                    if self._is_self_echo_transcript(asr_ev.text, now_perf):
                        self.metrics.echo_suppressed += 1
                        if asr_ev.is_final:
                            self.asr.reset_stream()
                        return events
                    # Genuine incoming user speech while acknowledgement is playing:
                    # preserve the user's transcript and cancel/duck the ack cleanly!
                    self._speaking = False
                    self._speaking_mode = "normal"
                    self._recent_spoken_text = self._speaking_text
                    self._recent_spoken_until = now_perf + 1.4
                    self._speaking_text = ""
                    self._kws_suppress_until = now_perf + 0.4
                    self.tts.cancel()
                    self._state = "listening"
                    if asr_ev.is_final:
                        keep = (not self._ptt_active or not self._privacy_paused) and not detect_session_goodbye(asr_ev.text)
                        self._handle_final_asr(asr_ev, events, keep_session=keep)
                    else:
                        payload = {
                            "text": asr_ev.text,
                            "raw_text": asr_ev.raw_text,
                            "elapsed_ms": asr_ev.elapsed_ms,
                            "execution_class": classify_execution_class(asr_ev.text),
                            "speculative": self._classify_intent_dict(asr_ev.text),
                            "during_ack": True,
                        }
                        self._emit("partial_transcription", payload)
                        events.append({"type": "partial_transcription", **payload})
                    return events
            if elapsed_speak >= 0.26:
                barge_thresh = max(0.045, self._noise_floor_rms * 5.8)
                # Suppress wake-word spotting during Friday's own voice to prevent Aoede self-retriggering!
                kws_barge = False
                if self.cfg.wake_enabled and rms >= 0.035 and now_perf >= self._kws_suppress_until:
                    hit = self.kws.process_float32(samples, sample_rate=SAMPLE_RATE, now_ms=now_ms)
                    kws_barge = bool(hit and hit.matched)
                if rms >= barge_thresh:
                    self._barge_in_streak += 1
                else:
                    self._barge_in_streak = max(0, self._barge_in_streak - 1)
                if kws_barge or self._barge_in_streak >= 4:  # ~128ms sustained user speech
                    self._barge_in_streak = 0
                    self.metrics.barge_ins += 1
                    self._speaking = False
                    self._speaking_mode = "normal"
                    self._recent_spoken_text = self._speaking_text
                    self._recent_spoken_until = now_perf + 1.4
                    self._speaking_text = ""
                    self._kws_suppress_until = now_perf + 0.4
                    self.tts.cancel()
                    self._state = "interrupted"
                    self._emit("barge_in", {"rms_db": rms_db, "via": "wake_word" if kws_barge else "speech_energy"})
                    events.append({"type": "barge_in", "rms_db": rms_db})
                    self._begin_listening_unlocked(reason="barge_in", include_pre_roll=not kws_barge)
                    return events
            return events

        # 2) Active streaming ASR listening with silence-based conversational session timeout
        if self._state == "listening":
            speech_gate = max(0.011, self._noise_floor_rms * 2.5)
            if rms >= speech_gate or self._executing or self._speaking:
                self._last_voice_activity_at = now_perf

            silent_for = now_perf - self._last_voice_activity_at
            hard_elapsed = now_perf - self._listen_started_at
            if (not self._executing and not self._speaking and silent_for >= self.cfg.silence_timeout_s) or (
                hard_elapsed >= self.cfg.listen_timeout_s and not self._executing
            ):
                fin = self.asr.finalize()
                if fin and fin.text:
                    self._handle_final_asr(fin, events, keep_session=False)
                self._end_session_unlocked(reason="silence_timeout", events=events)
                return events

            asr_ev = self.asr.feed_float32(samples, sample_rate=SAMPLE_RATE)
            if asr_ev is not None:
                if self._is_self_echo_transcript(asr_ev.text, now_perf):
                    self.metrics.echo_suppressed += 1
                    if asr_ev.is_final:
                        self.asr.reset_stream()
                    return events
                self._last_voice_activity_at = now_perf
                if asr_ev.is_final:
                    keep = (not self._ptt_active or not self._privacy_paused) and not detect_session_goodbye(asr_ev.text)
                    self._handle_final_asr(asr_ev, events, keep_session=keep)
                    if not keep:
                        reason = "user_goodbye" if detect_session_goodbye(asr_ev.text) else "ptt_complete"
                        self._end_session_unlocked(reason=reason, events=events)
                else:
                    self.metrics.partial_events += 1
                    if not self._first_partial_recorded:
                        self._first_partial_recorded = True
                        self.metrics.last_first_partial_ms = asr_ev.elapsed_ms
                    payload = {
                        "text": asr_ev.text,
                        "raw_text": asr_ev.raw_text,
                        "elapsed_ms": asr_ev.elapsed_ms,
                        "execution_class": classify_execution_class(asr_ev.text),
                        "speculative": self._classify_intent_dict(asr_ev.text),
                    }
                    self._emit("partial_transcription", payload)
                    events.append({"type": "partial_transcription", **payload})
            return events

        # 3) Local-only acoustic wake-word spotting when idle/standby (energy-gated + post-TTS self-echo guard)
        if (
            self._state in ("idle", "wake_listening")
            and self.cfg.wake_enabled
            and self.cfg.mic_enabled
            and not self._mic_muted
            and not self._privacy_paused
            and now_perf >= self._kws_suppress_until
        ):
            if rms >= 0.0025:
                self._kws_energy_tail = 12  # ~384ms hangover so quiet trailing syllables still reach KWS
            elif self._kws_energy_tail > 0:
                self._kws_energy_tail -= 1
            else:
                return events

            t0 = time.perf_counter()
            hit = self.kws.process_float32(samples, sample_rate=SAMPLE_RATE, now_ms=now_ms)
            if hit and hit.matched:
                det_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                self.metrics.wake_hits += 1
                self.metrics.last_wake_latency_ms = det_ms
                self._active_turn_id += 1
                self._session_id = f"sess-{self._active_turn_id}-{int(time.time())}"
                self._ptt_active = False
                self._state = "wake_detected"
                payload = {
                    "phrase": hit.phrase,
                    "confidence": hit.confidence,
                    "detect_ms": det_ms,
                    "is_local_only": True,
                    "session_id": self._session_id,
                }
                self._emit("wake_detected", payload)
                events.append({"type": "wake_detected", **payload})
                self._emit("session_started", {"reason": "wake_word", "silence_timeout_s": self.cfg.silence_timeout_s})
                self._begin_listening_unlocked(reason="wake_word", include_pre_roll=False)
        return events

    def _classify_intent_dict(self, text: str) -> dict[str, Any] | None:
        if detect_cancellation(text):
            return {"kind": "cancellation", "verb": "cancel", "target": "active", "canonical_key": "cancel:active"}
        corr: CorrectionResult = detect_correction(text)
        if corr.is_correction:
            return {
                "kind": "correction",
                "cancelled_target": corr.cancelled_target,
                "replacement": (
                    {"verb": corr.replacement.verb, "target": corr.replacement.target, "canonical_key": corr.replacement.canonical_key}
                    if corr.replacement
                    else None
                ),
            }
        spec: SpeculativeCommand | None = match_speculative_command(text)
        if spec:
            return {"kind": "command", "verb": spec.verb, "target": spec.target, "canonical_key": spec.canonical_key}
        return None

    def _handle_final_asr(self, fin: Any, events: list[dict[str, Any]], *, keep_session: bool = True) -> None:
        self.metrics.final_events += 1
        self.metrics.last_final_ms = fin.elapsed_ms
        self._last_voice_activity_at = time.perf_counter()
        if not keep_session:
            self._state = self._standby_state_unlocked()
        else:
            self._listen_started_at = time.perf_counter()
            self._first_partial_recorded = False
            self.asr.reset_stream()
        payload = {
            "text": fin.text,
            "raw_text": fin.raw_text,
            "elapsed_ms": fin.elapsed_ms,
            "execution_class": classify_execution_class(fin.text),
            "is_cancellation": detect_cancellation(fin.text),
            "is_goodbye": detect_session_goodbye(fin.text),
            "session_active": keep_session,
            "intent": self._classify_intent_dict(fin.text),
        }
        self._emit("final_transcription", payload)
        events.append({"type": "final_transcription", **payload})

    def _end_session_unlocked(self, *, reason: str, events: list[dict[str, Any]] | None = None) -> None:
        prev_sess = self._session_id
        self._session_id = None
        self._ptt_active = False
        self._executing = False
        self.asr.reset_stream()
        self.kws.reset()
        self._state = self._standby_state_unlocked()
        self.metrics.sessions_completed += 1
        payload = {"reason": reason, "ended_session_id": prev_sess, "next_state": self._state}
        self._emit("session_ended", payload)
        if events is not None:
            events.append({"type": "session_ended", **payload})

    def _begin_listening_unlocked(self, *, reason: str, include_pre_roll: bool) -> None:
        self._state = "listening"
        now_perf = time.perf_counter()
        self._listen_started_at = now_perf
        self._last_voice_activity_at = now_perf
        self._first_partial_recorded = False
        self.asr.reset_stream()
        if include_pre_roll:
            for chunk in list(self._pre_roll):
                self.asr.feed_float32(chunk, sample_rate=SAMPLE_RATE)
        self._emit("listening", {"reason": reason, "silence_timeout_s": self.cfg.silence_timeout_s})

    def start_listening(self, reason: str = "push_to_talk") -> dict[str, Any]:
        with self._lock:
            if not self.cfg.mic_enabled or self._mic_muted:
                return {"ok": False, "reason": "mic_muted" if self._mic_muted else "mic_disabled"}
            self._speaking = False
            self.tts.cancel()
            self._active_turn_id += 1
            self._ptt_active = reason == "push_to_talk"
            if not self._session_id:
                self._session_id = f"sess-{self._active_turn_id}-{int(time.time())}"
                self._emit("session_started", {"reason": reason, "silence_timeout_s": self.cfg.silence_timeout_s})
            self._begin_listening_unlocked(reason=reason, include_pre_roll=False)
            return {"ok": True, "state": self._state, "turn_id": self._active_turn_id, "session_id": self._session_id}

    def stop_listening(self) -> dict[str, Any]:
        with self._lock:
            fin = self.asr.finalize() if self._state == "listening" else None
            events: list[dict[str, Any]] = []
            if fin and fin.text:
                self._handle_final_asr(fin, events, keep_session=False)
            self._end_session_unlocked(reason="stopped", events=events)
            return {"ok": True, "final": fin.text if fin else "", "state": self._state}

    @staticmethod
    def _norm_echo_words(text: str) -> list[str]:
        return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w]

    def _is_self_echo_transcript(self, text: str, now_perf: float) -> bool:
        """Detect speaker-to-mic acoustic echo of Friday's own Aoede output without suppressing genuine user commands."""
        ref = self._speaking_text if self._speaking else (
            self._recent_spoken_text if now_perf <= self._recent_spoken_until else ""
        )
        if not ref:
            return False
        cand_words = self._norm_echo_words(text)
        ref_words = self._norm_echo_words(ref)
        if not cand_words or not ref_words:
            return False
        if len(cand_words) > len(ref_words) + 1:
            return False
        ref_set = set(ref_words)
        overlap = sum(1 for w in cand_words if w in ref_set) / len(cand_words)
        # Require high lexical overlap (>= 0.70) so genuine commands like "Open Spotify" are NEVER discarded!
        return overlap >= 0.70

    def _full_duplex_mode(self) -> str:
        if self.cfg.barge_in_enabled and self.cfg.mic_enabled and not self._mic_muted:
            return "full_duplex"
        return "degraded_half_duplex"

    def set_speaking(self, speaking: bool, mode: str = "normal", spoken_text: str = "") -> dict[str, Any]:
        with self._lock:
            self._speaking = bool(speaking)
            norm_mode = mode if (speaking and mode in ("wake_ack", "short_ack")) else "normal"
            self._speaking_mode = norm_mode
            self._barge_in_streak = 0
            now_perf = time.perf_counter()
            self._last_voice_activity_at = now_perf
            if self._speaking:
                self._speaking_started_at = now_perf
                self._speaking_text = (spoken_text or "").strip()
                self._kws_suppress_until = now_perf + 8.0
                if self._speaking_mode in ("wake_ack", "short_ack"):
                    # Keep mic & streaming ASR hot throughout brief wake/task acknowledgements!
                    self._state = "listening"
                else:
                    self._state = "speaking"
                self._emit(
                    "speaking",
                    {
                        "mode": self._speaking_mode,
                        "full_duplex_mode": self._full_duplex_mode(),
                        "listening_active": self._speaking_mode in ("wake_ack", "short_ack"),
                    },
                )
            else:
                if self._speaking_text:
                    self._recent_spoken_text = self._speaking_text
                    self._recent_spoken_until = now_perf + 1.4
                self._speaking_text = ""
                self._kws_suppress_until = now_perf + 0.4  # 400ms acoustic tail self-echo cooldown
                self.kws.reset()
                if self._state == "speaking":
                    if self._session_id and not self._mic_muted and not (self._privacy_paused and not self._ptt_active):
                        self._begin_listening_unlocked(reason="post_tts_followup", include_pre_roll=False)
                    else:
                        self._state = self._standby_state_unlocked()
                        self._emit("idle", {"reason": "speaking_done"})
            return {
                "ok": True,
                "speaking": self._speaking,
                "mode": self._speaking_mode,
                "state": self._state,
                "full_duplex_mode": self._full_duplex_mode(),
            }

    def set_executing(self, executing: bool) -> dict[str, Any]:
        with self._lock:
            self._executing = bool(executing)
            if self._executing:
                self._last_voice_activity_at = time.perf_counter()
            return {"ok": True, "executing": self._executing, "state": self._state}

    def set_privacy_pause(self, paused: bool, reason: str = "") -> dict[str, Any]:
        with self._lock:
            new_paused = bool(paused)
            new_reason = (reason or "").strip() if new_paused else ""
            changed = (new_paused != self._privacy_paused) or (new_reason != self._privacy_pause_reason)
            self._privacy_paused = new_paused
            self._privacy_pause_reason = new_reason
            if new_paused and not self._ptt_active:
                self._speaking = False
                self._executing = False
                self.tts.cancel()
                self.asr.reset_stream()
                self.kws.reset()
                self._pre_roll.clear()
                self._session_id = None
                self._state = "globally_muted" if self._mic_muted else "game_mode_paused"
                if changed:
                    self._emit("privacy_paused", {"reason": new_reason or "gaming"})
            elif not new_paused and self._state == "game_mode_paused":
                self._state = self._standby_state_unlocked()
                if changed:
                    self._emit("privacy_resumed", {"next_state": self._state})
            return {
                "ok": True,
                "privacy_paused": self._privacy_paused,
                "privacy_pause_reason": self._privacy_pause_reason,
                "state": self._state,
            }

    def set_muted(self, muted: bool) -> dict[str, Any]:
        with self._lock:
            new_muted = bool(muted)
            changed = new_muted != self._mic_muted
            self._mic_muted = new_muted
            self.kws.mic_enabled = self.cfg.mic_enabled and not self._mic_muted
            if new_muted:
                self._speaking = False
                self._executing = False
                self._ptt_active = False
                self._session_id = None
                self.tts.cancel()
                self.asr.reset_stream()
                self.kws.reset()
                self._pre_roll.clear()
                self._state = "globally_muted"
                if changed:
                    self._emit("globally_muted", {"muted": True})
            else:
                if self._state == "globally_muted":
                    self._state = self._standby_state_unlocked()
                if changed:
                    self._emit("globally_muted", {"muted": False, "next_state": self._state})
            return {"ok": True, "mic_muted": self._mic_muted, "state": self._state}

    def emergency_stop(self) -> dict[str, Any]:
        with self._lock:
            self._speaking = False
            self._executing = False
            self._ptt_active = False
            self._session_id = None
            self.tts.cancel()
            self.asr.reset_stream()
            self.kws.reset()
            self._pre_roll.clear()
            self._state = "interrupted"
            self._emit("interrupted", {"reason": "emergency_stop"})
            self._state = self._standby_state_unlocked()
            return {"ok": True, "state": self._state}

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "wake_enabled" in patch:
                self.cfg.wake_enabled = bool(patch["wake_enabled"])
            if "mic_enabled" in patch:
                self.cfg.mic_enabled = bool(patch["mic_enabled"])
                if not self.cfg.mic_enabled:
                    self._pre_roll.clear()
                    self._session_id = None
                    if self._state == "listening":
                        self._state = self._standby_state_unlocked()
            if "mic_muted" in patch:
                self._mic_muted = bool(patch["mic_muted"])
            if "wake_phrase" in patch and str(patch["wake_phrase"]).strip():
                self.cfg.wake_phrase = str(patch["wake_phrase"]).strip()
            if "sensitivity" in patch:
                self.cfg.sensitivity = max(0.1, min(1.0, float(patch["sensitivity"])))
            if "cooldown_ms" in patch:
                self.cfg.cooldown_ms = max(500, int(patch["cooldown_ms"]))
            if "silence_timeout_s" in patch:
                self.cfg.silence_timeout_s = max(3.0, min(20.0, float(patch["silence_timeout_s"])))
            if "mic_device" in patch:
                new_dev = patch["mic_device"]
                if new_dev != self.cfg.mic_device:
                    self.cfg.mic_device = new_dev
                    self._device_reopen_requested = True
            if "barge_in_enabled" in patch:
                self.cfg.barge_in_enabled = bool(patch["barge_in_enabled"])
            if "voice_id" in patch and str(patch["voice_id"]).strip():
                self.cfg.voice_id = str(patch["voice_id"]).strip()
                self.tts.default_voice = self.cfg.voice_id
            if "voice_rate" in patch:
                self.cfg.voice_rate = max(0.75, min(1.5, float(patch["voice_rate"])))

            self.kws.reconfigure(
                phrases=default_wake_phrases(self.cfg.wake_phrase),
                sensitivity=self.cfg.sensitivity,
                cooldown_ms=self.cfg.cooldown_ms,
                enabled=self.cfg.wake_enabled,
                mic_enabled=self.cfg.mic_enabled and not self._mic_muted,
            )
            if self._state in ("idle", "wake_listening", "globally_muted"):
                self._state = self._standby_state_unlocked()
            return self.health_dict()

    def evaluate_wav(
        self,
        wav_bytes: bytes,
        *,
        mode: str = "wake_and_asr",
        chunk_ms: int = 32,
    ) -> dict[str, Any]:
        """Run real WAV audio through the actual ONNX KWS / Streaming ASR pipeline (in-memory only)."""
        samples = wav_bytes_to_16k_float32(wav_bytes)
        step = max(256, int(SAMPLE_RATE * chunk_ms / 1000))
        prev_state = self._state
        wake_hit: dict[str, Any] | None = None
        partials: list[dict[str, Any]] = []
        finals: list[dict[str, Any]] = []
        t0 = time.perf_counter()

        if mode == "asr_only":
            self.asr.reset_stream()
            for i in range(0, samples.size, step):
                ev = self.asr.feed_float32(samples[i : i + step], sample_rate=SAMPLE_RATE)
                if ev:
                    if ev.is_final:
                        finals.append(ev.to_dict())
                    else:
                        partials.append(ev.to_dict())
            fin = self.asr.finalize()
            if fin:
                finals.append(fin.to_dict())
            return {
                "ok": True,
                "mode": mode,
                "duration_ms": round(samples.size * 1000.0 / SAMPLE_RATE, 1),
                "total_proc_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "partials": partials,
                "finals": finals,
                "intent": self._classify_intent_dict(finals[-1]["text"]) if finals else None,
            }

        # KWS (+ optional ASR on remainder)
        self.kws.reset()
        self.kws.clear_cooldown()
        base_ms = int(time.time() * 1000)
        for idx, i in enumerate(range(0, samples.size, step)):
            chunk = samples[i : i + step]
            hit = self.kws.process_float32(chunk, sample_rate=SAMPLE_RATE, now_ms=base_ms + idx * chunk_ms)
            if hit and hit.matched:
                wake_hit = {
                    "phrase": hit.phrase,
                    "confidence": hit.confidence,
                    "audio_offset_ms": round((i + chunk.size) * 1000.0 / SAMPLE_RATE, 1),
                    "proc_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                }
                if mode == "wake_only":
                    break
                # Feed remainder through streaming ASR
                self.asr.reset_stream()
                rem_start = i + chunk.size
                for j in range(rem_start, samples.size, step):
                    ev = self.asr.feed_float32(samples[j : j + step], sample_rate=SAMPLE_RATE)
                    if ev:
                        if ev.is_final:
                            finals.append(ev.to_dict())
                        else:
                            partials.append(ev.to_dict())
                fin = self.asr.finalize()
                if fin:
                    finals.append(fin.to_dict())
                break
        if wake_hit is None:
            flush_hit = self.kws.flush_and_detect(now_ms=base_ms + int(samples.size * 1000 / SAMPLE_RATE) + 500)
            if flush_hit and flush_hit.matched:
                wake_hit = {
                    "phrase": flush_hit.phrase,
                    "confidence": flush_hit.confidence,
                    "audio_offset_ms": round(samples.size * 1000.0 / SAMPLE_RATE, 1),
                    "proc_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                }

        self._state = prev_state
        return {
            "ok": True,
            "mode": mode,
            "duration_ms": round(samples.size * 1000.0 / SAMPLE_RATE, 1),
            "total_proc_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "wake_hit": wake_hit,
            "partials": partials,
            "finals": finals,
            "intent": self._classify_intent_dict(finals[-1]["text"]) if finals else None,
        }

    def health_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "state": self._state,
            "speaking": self._speaking,
            "speaking_mode": self._speaking_mode,
            "full_duplex_mode": self._full_duplex_mode(),
            "executing": self._executing,
            "mic_open": self._stream_open,
            "mic_muted": self._mic_muted,
            "privacy_paused": self._privacy_paused,
            "privacy_pause_reason": self._privacy_pause_reason,
            "session_id": self._session_id,
            "device_name": self._device_name,
            "sample_rate": self._capture_rate,
            "mic_error": self._last_mic_error,
            "config": {
                "wake_enabled": self.cfg.wake_enabled,
                "mic_enabled": self.cfg.mic_enabled,
                "wake_phrase": self.cfg.wake_phrase,
                "sensitivity": self.cfg.sensitivity,
                "cooldown_ms": self.cfg.cooldown_ms,
                "silence_timeout_s": self.cfg.silence_timeout_s,
                "mic_device": self.cfg.mic_device,
                "barge_in_enabled": self.cfg.barge_in_enabled,
                "voice_id": self.cfg.voice_id,
                "voice_rate": self.cfg.voice_rate,
            },
            "kws": self.kws.status().to_dict(),
            "asr": self.asr.status(),
            "tts": self.tts.status(),
            "metrics": {
                "uptime_s": round(time.time() - self.metrics.started_at, 1),
                "wake_hits": self.metrics.wake_hits,
                "partial_events": self.metrics.partial_events,
                "final_events": self.metrics.final_events,
                "barge_ins": self.metrics.barge_ins,
                "echo_suppressed": self.metrics.echo_suppressed,
                "mic_reconnects": self.metrics.mic_reconnects,
                "dropped_frames": self.metrics.dropped_frames,
                "sessions_completed": self.metrics.sessions_completed,
                "last_wake_latency_ms": self.metrics.last_wake_latency_ms,
                "last_first_partial_ms": self.metrics.last_first_partial_ms,
                "last_final_ms": self.metrics.last_final_ms,
                "last_rms_db": self.metrics.last_rms_db,
            },
        }


def build_voice_daemon_app(
    core: VoiceDaemonCore | None = None,
    *,
    auth_token: str | None = None,
) -> Starlette:
    daemon = core or VoiceDaemonCore()
    token = auth_token or load_or_create_token()

    def _authorized(req: Request) -> bool:
        hdr = req.headers.get("authorization", "")
        if not hdr.lower().startswith("bearer "):
            return False
        supplied = hdr[7:].strip()
        return hmac.compare_digest(supplied, token)

    def _unauth() -> JSONResponse:
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)

    async def health(_req: Request) -> JSONResponse:
        # Non-sensitive operational health only (zero paths/audio/tokens leaked)
        h = daemon.health_dict()
        return JSONResponse(
            {
                "ok": True,
                "state": h["state"],
                "mic_open": h["mic_open"],
                "mic_muted": h["mic_muted"],
                "privacy_paused": h["privacy_paused"],
                "privacy_pause_reason": h["privacy_pause_reason"],
                "kws_ready": h["kws"]["model_ready"],
                "asr_ready": h["asr"]["model_ready"],
                "tts_primary": h["tts"]["primary"],
                "wake_enabled": h["config"]["wake_enabled"],
                "mic_enabled": h["config"]["mic_enabled"],
                "device_name": h["device_name"],
                "sample_rate": h["sample_rate"],
                "full_duplex_mode": h["full_duplex_mode"],
            }
        )

    async def status(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        return JSONResponse(daemon.health_dict())

    async def devices(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        return JSONResponse({"ok": True, "devices": daemon.list_input_devices()})

    async def config_update(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        return JSONResponse(daemon.update_config(body if isinstance(body, dict) else {}))

    async def start_listen(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json() if req.headers.get("content-length") not in (None, "0") else {}
        reason = str(body.get("reason", "push_to_talk")) if isinstance(body, dict) else "push_to_talk"
        return JSONResponse(daemon.start_listening(reason=reason))

    async def stop_listen(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        return JSONResponse(daemon.stop_listening())

    async def speaking(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        return JSONResponse(
            daemon.set_speaking(
                bool(body.get("speaking", False)),
                str(body.get("mode", "normal")),
                str(body.get("spoken_text", "")),
            )
        )

    async def executing(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        return JSONResponse(daemon.set_executing(bool(body.get("executing", False))))

    async def privacy_pause(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        return JSONResponse(
            daemon.set_privacy_pause(
                bool(body.get("paused", False)),
                str(body.get("reason", "")),
            )
        )

    async def mute_toggle(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        return JSONResponse(daemon.set_muted(bool(body.get("muted", False))))

    async def emergency_stop(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        return JSONResponse(daemon.emergency_stop())

    async def tts_synth(req: Request) -> Response:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        text = str(body.get("text", "")).strip()
        voice_id = str(body.get("voice_id") or daemon.cfg.voice_id)
        rate = float(body.get("rate", daemon.cfg.voice_rate))
        res = await daemon.tts.synthesize(text, voice_id=voice_id, rate=rate)
        if not res.audio_bytes:
            return JSONResponse(
                {
                    "ok": False,
                    "engine": res.engine,
                    "provider": "gemini",
                    "voice_id": "gemini:Aoede",
                    "fallback_used": False,
                    "error": res.error or "Gemini Aoede voice service unavailable.",
                },
                status_code=503,
            )
        return Response(
            content=res.audio_bytes,
            media_type=res.media_type,
            headers={
                "X-TTS-Engine": res.engine,
                "X-Friday-Voice-Provider": "gemini",
                "X-Friday-Voice-Id": "gemini:Aoede",
                "X-Friday-Voice-Fallback": "none",
                "X-TTS-Elapsed-Ms": str(res.elapsed_ms),
                "X-TTS-Cached": "1" if res.cached else "0",
            },
        )

    async def eval_wav(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        mode = req.query_params.get("mode", "wake_and_asr")
        wav_bytes = await req.body()
        try:
            out = await asyncio.to_thread(daemon.evaluate_wav, wav_bytes, mode=mode)
            return JSONResponse(out)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def events_sse(req: Request) -> Response:
        if not _authorized(req):
            return _unauth()
        q = daemon.subscribe()

        async def gen() -> AsyncIterator[str]:
            try:
                init = json.dumps({"type": "connected", "state": daemon.health_dict()["state"]})
                yield f"data: {init}\n\n"
                while True:
                    if await req.is_disconnected():
                        break
                    try:
                        evt = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield f"data: {json.dumps(evt)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                daemon.unsubscribe(q)

        return StreamingResponse(gen(), media_type="text/event-stream")

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        daemon.attach_loop(asyncio.get_running_loop())
        if os.environ.get("FRIDAY_VOICE_DAEMON_NO_MIC", "").lower() not in ("1", "true", "yes"):
            # Preload KWS + ASR in background so first wake utterance has minimal latency
            def _preload() -> None:
                if daemon.cfg.wake_enabled:
                    daemon.kws.load()
                daemon.asr.load()

            threading.Thread(target=_preload, daemon=True).start()
            daemon.start_mic_loop()
        try:
            yield
        finally:
            daemon.stop_mic_loop()
            daemon.tts.cancel()
            daemon.kws.close()
            daemon.asr.close()

    return Starlette(
        debug=False,
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/status", status, methods=["GET"]),
            Route("/devices", devices, methods=["GET"]),
            Route("/config", config_update, methods=["POST"]),
            Route("/control/start-listening", start_listen, methods=["POST"]),
            Route("/control/stop-listening", stop_listen, methods=["POST"]),
            Route("/control/speaking", speaking, methods=["POST"]),
            Route("/control/executing", executing, methods=["POST"]),
            Route("/control/privacy-pause", privacy_pause, methods=["POST"]),
            Route("/control/mute", mute_toggle, methods=["POST"]),
            Route("/control/emergency-stop", emergency_stop, methods=["POST"]),
            Route("/tts", tts_synth, methods=["POST"]),
            Route("/eval/wav", eval_wav, methods=["POST"]),
            Route("/events", events_sse, methods=["GET"]),
        ],
        lifespan=lifespan,
    )


def main() -> None:
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(description="Friday x MiniSkydive Local Voice Daemon")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-mic", action="store_true")
    parser.add_argument("--wake-phrase", nargs="+", default=["Hey", "Friday"])
    parser.add_argument("--sensitivity", type=float, default=0.65)
    parser.add_argument("--silence-timeout-s", type=float, default=6.5)
    parser.add_argument("--wake-disabled", action="store_true")
    args = parser.parse_args()
    wake_phrase = " ".join(args.wake_phrase).strip() or "Hey Friday"

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Refusing to bind voice daemon to non-loopback host.")
    if args.no_mic:
        os.environ["FRIDAY_VOICE_DAEMON_NO_MIC"] = "1"

    # Single-instance exclusive socket check on Windows (prevents duplicate voice daemon processes)
    if os.name == "nt":
        import socket

        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if excl is not None:
                probe.setsockopt(socket.SOL_SOCKET, excl, 1)
            probe.bind((args.host, args.port))
        except OSError as exc:
            probe.close()
            print(f"[friday-voice] Port {args.host}:{args.port} already in use ({exc}); exiting duplicate.", flush=True)
            return
        probe.close()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = VoiceDaemonConfig(
        wake_enabled=not args.wake_disabled,
        wake_phrase=wake_phrase,
        sensitivity=args.sensitivity,
        silence_timeout_s=args.silence_timeout_s,
    )
    core = VoiceDaemonCore(cfg)
    app = build_voice_daemon_app(core)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
