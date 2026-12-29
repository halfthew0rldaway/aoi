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
import queue
import re
import secrets
import signal
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import numpy as np
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from ..adapter.speculative import (
    CorrectionResult,
    SpeculativeCommand,
    classify_execution_class,
    classify_interruption_intent,
    detect_cancellation,
    detect_correction,
    detect_session_goodbye,
    match_speculative_command,
)
from .asr_engine import SherpaOnnxStreamingEnglishASR
from .deepgram_asr import DeepgramNova3DaemonASR
from .kws_engine import DEFAULT_KWS_MODEL_DIR, SAMPLE_RATE, SherpaOnnxWakeWordEngine, default_wake_phrases
from .recovery import (
    AudioCondition,
    AudioLivenessTracker,
    RecoveryState,
    SelfRecoveryStateMachine,
)
from .tts_engine import LocalEnglishTTSEngine
from .vad_engine import SileroVadGate

_LOG = logging.getLogger("friday.miniskydive.voice_daemon")
_RUNTIME_DIR = Path(__file__).resolve().parents[1] / ".runtime"
TOKEN_FILE = _RUNTIME_DIR / "voice_token"
DEFAULT_PORT = 18792
FRAME_SAMPLES = 512  # 32ms @ 16kHz
DAEMON_PROTOCOL_VERSION = "2.4.0"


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
    samples, _ = downmix_active_channels(pcm16, src_rate, channels)
    return samples


def downmix_active_channels(pcm16: bytes, src_rate: int, channels: int = 1) -> tuple[np.ndarray, list[int]]:
    """Convert PCM16 (1..8 channels) to 16kHz float32 mono using active non-silent channels.

    On virtual mixers like Voicemeeter (often 8ch WASAPI where ch 0-1 carry speech and ch 2-7 are silent),
    averaging all 8 channels dilutes speech amplitude by 4x. Selecting active channels preserves full SNR.
    """
    arr = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
    if arr.size == 0:
        return arr, []
    active_channels: list[int] = [0]
    if channels > 1:
        usable = (arr.size // channels) * channels
        if usable == 0:
            return np.zeros(0, dtype=np.float32), []
        mat = arr[:usable].reshape(-1, channels)
        ch_rms = np.sqrt(np.mean(mat * mat, axis=0))
        max_rms = float(ch_rms.max()) if ch_rms.size else 0.0
        if max_rms >= 1e-4:
            thresh = max(1e-4, max_rms * 0.25)
            active_channels = [int(i) for i, val in enumerate(ch_rms) if float(val) >= thresh]
            if not active_channels:
                active_channels = [int(np.argmax(ch_rms))]
            arr = mat[:, active_channels].mean(axis=1)
        else:
            active_channels = []
            arr = mat.mean(axis=1)
    else:
        rms_1 = float(np.sqrt(np.mean(arr * arr)))
        active_channels = [0] if rms_1 >= 1e-5 else []

    if src_rate == SAMPLE_RATE or arr.size == 0:
        return arr.astype(np.float32), active_channels
    new_len = max(1, int(round(arr.size * SAMPLE_RATE / src_rate)))
    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
    return np.interp(x_new, x_old, arr).astype(np.float32), active_channels


def select_capture_format(sd_mod: Any, device: int | str | None) -> tuple[int, int, str, int | None]:
    """Negotiate a reliable (samplerate, channels, device_name, resolved_index) tuple.

    Tries 16kHz mono -> native mono -> stereo -> native multi-channel (up to 8ch for WASAPI Voicemeeter).
    """
    dev_info = sd_mod.query_devices(device, "input")
    dev_name = str(dev_info.get("name", ""))
    dev_idx = dev_info.get("index")
    resolved_idx = int(dev_idx) if isinstance(dev_idx, int) else (device if isinstance(device, int) else None)
    max_ch = max(1, min(8, int(dev_info.get("max_input_channels", 1) or 1)))
    native_sr = int(float(dev_info.get("default_samplerate", SAMPLE_RATE) or SAMPLE_RATE)) or SAMPLE_RATE

    candidates: list[tuple[int, int]] = []
    for pair in (
        (SAMPLE_RATE, 1),
        (native_sr, 1),
        (native_sr, min(2, max_ch)),
        (native_sr, max_ch),
        (48000, min(2, max_ch)),
        (44100, min(2, max_ch)),
    ):
        if pair[1] <= max_ch and pair not in candidates:
            candidates.append(pair)

    for sr, ch in candidates:
        try:
            sd_mod.check_input_settings(device=device, samplerate=sr, channels=ch, dtype="int16")
            return sr, ch, dev_name, resolved_idx
        except Exception:
            continue
    return native_sr, max_ch, dev_name, resolved_idx


def get_windows_default_wavein_name() -> str | None:
    """Fast, lock-free Win32 query for the live default Windows capture device name (<0.1ms).

    Does not touch PortAudio so it can safely detect Windows default-mic switches while streaming.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes

        class WAVEINCAPSW(ctypes.Structure):
            _fields_ = [
                ("wMid", ctypes.c_ushort),
                ("wPid", ctypes.c_ushort),
                ("vDriverVersion", ctypes.c_uint),
                ("szPname", ctypes.c_wchar * 32),
                ("dwFormats", ctypes.c_uint),
                ("wChannels", ctypes.c_ushort),
                ("wReserved1", ctypes.c_ushort),
            ]

        caps = WAVEINCAPSW()
        res = ctypes.windll.winmm.waveInGetDevCapsW(0, ctypes.byref(caps), ctypes.sizeof(caps))
        if res == 0:
            name = caps.szPname.strip()
            return name or None
    except Exception:
        pass
    return None


def _refresh_portaudio(sd_mod: Any) -> None:
    """Refresh PortAudio device enumeration ONLY when no streams are open."""
    try:
        term = getattr(sd_mod, "_terminate", None)
        init = getattr(sd_mod, "_initialize", None)
        if callable(term) and callable(init):
            term()
            init()
    except Exception:
        pass


def _rms_to_db(val: float) -> float:
    return round(20.0 * float(np.log10(max(val, 1e-5))), 1)


def compute_speech_band_ratio(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    """Return fraction of frame power in the human vocal band (300–3400 Hz).

    Runs in <0.12 ms on a 512-sample frame with pure NumPy; distinguishes real voice
    onsets from low-frequency desk thumps/AC rumble (<250 Hz) and ultrasonic hiss.
    """
    if samples.size < 64:
        return 0.0
    x = samples.astype(np.float32, copy=False)
    x = x - float(np.mean(x))
    spec = np.fft.rfft(x)
    pwr = (spec.real * spec.real) + (spec.imag * spec.imag)
    total = float(np.sum(pwr[1:])) + 1e-12
    freqs = np.fft.rfftfreq(x.size, d=1.0 / float(sample_rate))
    voice_mask = (freqs >= 300.0) & (freqs <= 3400.0)
    return float(np.sum(pwr[voice_mask]) / total)


def preprocess_frame_for_kws(samples: np.ndarray, *, noise_floor_rms: float = 0.004) -> np.ndarray:
    """Envelope-preserving standby conditioning: DC removal + quiet-speech lift + soft limiter.

    Gently lifts distant/quiet speech above ambient floor into Zipformer KWS's optimal dynamic range
    without amplifying steady fan/room hum or distorting phoneme amplitude contrast.
    """
    if samples.size == 0:
        return samples
    work = samples.astype(np.float32, copy=False)
    ac = work - float(np.mean(work))
    ac_rms = float(np.sqrt(np.mean(ac * ac)))
    if ac_rms >= 1e-4:
        work = ac
    peak = float(np.max(np.abs(work)))
    # Gentle bounded boost ONLY for genuine quiet speech above noise floor (never amplifies silence/hum)
    if 0.008 <= peak < 0.32 and ac_rms > max(0.004, noise_floor_rms * 1.45):
        gain = min(2.4, 0.38 / max(peak, 0.008))
        if gain > 1.05:
            work = work * gain
            peak = float(np.max(np.abs(work)))
    if peak >= 0.90:
        work = (np.tanh(work * 1.15) / np.tanh(1.15)).astype(np.float32)
    return work


def wav_bytes_to_16k_float32(wav_bytes: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValueError(f"Unsupported WAV sample width: {sw}")
    return resample_to_16k_mono(raw, sr, ch)


def detect_double_clap(
    *,
    rms: float,
    peak: float,
    now_mono: float,
    last_clap_mono: float,
    last_fire_mono: float,
    peak_threshold: float = 0.48,
    crest_threshold: float = 3.4,
    refractory_s: float = 0.12,
    min_gap_s: float = 0.15,
    max_gap_s: float = 0.65,
    cooldown_s: float = 2.5,
) -> tuple[bool, float, float]:
    """Pure-NumPy impulse detector for deliberate double-clap wake (0% GPU).

    Returns (fired, next_last_clap_mono, next_last_fire_mono).
    Single claps, sustained music, and quiet typing never trigger.
    """
    if (last_fire_mono > 0.0 and (now_mono - last_fire_mono) < cooldown_s):
        return False, 0.0, last_fire_mono
    if last_clap_mono > 0.0 and (now_mono - last_clap_mono) > max_gap_s:
        last_clap_mono = 0.0
    crest = peak / max(rms, 0.005)
    is_clap = peak >= peak_threshold and crest >= crest_threshold
    if not is_clap:
        return False, last_clap_mono, last_fire_mono
    if last_clap_mono > 0.0:
        dt = now_mono - last_clap_mono
        if dt < refractory_s:
            return False, last_clap_mono, last_fire_mono
        if min_gap_s <= dt <= max_gap_s:
            return True, 0.0, now_mono
    return False, now_mono, last_fire_mono


@dataclass
class ClapDetectionEvent:
    fired: bool
    mode: str  # "single" | "double"
    confidence: float
    peak: float
    crest: float
    hi_band_ratio: float
    spectral_flatness: float
    snr: float


class AcousticClapDetector:
    """Lightweight pure-NumPy spectral + envelope clap detector (0% GPU, <0.15ms/frame).

    Distinguishes real hand claps (broadband 1–6.5 kHz impulsive transients with sharp attack
    and high spectral flatness) from low-frequency desk thumps, tonal notifications, keyboard
    clicks, loud speech vowels, and sustained music. Supports `double`, `single`, and `either`.
    """

    def __init__(
        self,
        *,
        mode: str = "double",
        sensitivity: float = 0.65,
        sample_rate: int = SAMPLE_RATE,
        refractory_s: float = 0.11,
        min_gap_s: float = 0.14,
        max_gap_s: float = 0.70,
        cooldown_s: float = 2.2,
    ) -> None:
        self.mode = mode if mode in ("double", "single", "either") else "double"
        self.sensitivity = max(0.1, min(1.0, float(sensitivity)))
        self.sample_rate = int(sample_rate)
        self.refractory_s = refractory_s
        self.min_gap_s = min_gap_s
        self.max_gap_s = max_gap_s
        self.cooldown_s = cooldown_s
        self._last_clap_mono = 0.0
        self._last_fire_mono = 0.0
        self._prev_rms = 0.004
        self._hann_cache: dict[int, np.ndarray] = {}
        self._freq_cache: dict[int, np.ndarray] = {}

    def configure(self, *, mode: str | None = None, sensitivity: float | None = None) -> None:
        if mode is not None and mode in ("double", "single", "either"):
            self.mode = mode
        if sensitivity is not None:
            self.sensitivity = max(0.1, min(1.0, float(sensitivity)))

    def reset(self, *, clear_cooldown: bool = False) -> None:
        self._last_clap_mono = 0.0
        self._prev_rms = 0.004
        if clear_cooldown:
            self._last_fire_mono = 0.0

    def _spectral_features(self, samples: np.ndarray) -> tuple[float, float, float, float]:
        n = int(samples.size)
        if n < 32:
            return 0.0, 1.0, 0.0, 0.0
        freqs = self._freq_cache.get(n)
        if freqs is None:
            freqs = np.fft.rfftfreq(n, d=1.0 / float(self.sample_rate))
            self._freq_cache[n] = freqs
        ac = samples - float(np.mean(samples))
        # Unwindowed (rectangular) FFT prevents attenuating claps that arrive near 32ms frame edges
        mag = np.abs(np.fft.rfft(ac))
        pwr = mag * mag
        total_mask = (freqs >= 80.0) & (freqs <= 7500.0)
        total_e = float(np.sum(pwr[total_mask])) + 1e-12
        hi_mask = (freqs >= 1000.0) & (freqs <= 6500.0)
        lo_mask = (freqs >= 80.0) & (freqs <= 450.0)
        hi_ratio = float(np.sum(pwr[hi_mask])) / total_e
        lo_ratio = float(np.sum(pwr[lo_mask])) / total_e
        hi_pwr = pwr[hi_mask] + 1e-12
        # Wiener spectral flatness on power spectrum cleanly rejects tonal chimes/notifications
        # (power flatness ~0.01-0.08) while passing broadband claps (~0.35-0.75) even near frame edges.
        flatness = float(np.exp(np.mean(np.log(hi_pwr))) / (float(np.mean(hi_pwr)) + 1e-12))
        # Zero-crossing rate (normalized 0..1)
        zcr = float(np.mean(ac[:-1] * ac[1:] < 0.0))
        return hi_ratio, lo_ratio, flatness, zcr

    def process_frame(
        self,
        samples: np.ndarray,
        *,
        rms: float,
        peak: float,
        noise_floor_rms: float,
        now_mono: float,
        during_tts: bool = False,
    ) -> ClapDetectionEvent | None:
        prev_rms = self._prev_rms
        self._prev_rms = rms

        if self._last_fire_mono > 0.0 and (now_mono - self._last_fire_mono) < self.cooldown_s:
            self._last_clap_mono = 0.0
            return None
        if self._last_clap_mono > 0.0 and (now_mono - self._last_clap_mono) > self.max_gap_s:
            self._last_clap_mono = 0.0

        s = self.sensitivity
        # Calibrated envelope thresholds (scaled gently by sensitivity; stricter during TTS)
        base_peak = (0.54 - s * 0.28) + (0.10 if during_tts else 0.0)  # 0.36 at 0.65 standby
        base_crest = max(2.8, 3.6 - s * 0.6)  # 3.21 at 0.65
        base_snr = (3.4 if not during_tts else 4.8) - (s - 0.65) * 1.2
        crest = peak / max(rms, 0.004)
        snr = rms / max(noise_floor_rms, 0.003)

        # Fast-reject frames that cannot be impulsive claps (saves FFT cost on 99% of frames!)
        if peak < base_peak or crest < base_crest or snr < max(2.2, base_snr):
            return None

        # Reject sustained loud audio (music chorus / continuous speech) by requiring onset jump
        if prev_rms > max(0.055, rms * 0.62):
            return None

        hi_ratio, lo_ratio, flatness, zcr = self._spectral_features(samples)
        # Claps are broadband mid/high transients (1-6.5 kHz); reject desk thumps (high lo_ratio / low zcr)
        # and tonal alerts/speech vowels (low flatness). Crisp claps can exceed 0.60 ZCR so keep ZCR open-ended.
        is_clap = (
            hi_ratio >= 0.36
            and lo_ratio <= 0.42
            and flatness >= 0.24
            and zcr >= 0.06
        )
        if not is_clap:
            return None

        # Strong single-clap qualification (stricter amplitude, crest, broadband spread & onset)
        is_strong_single = (
            peak >= (base_peak + 0.09)
            and crest >= (base_crest + 0.45)
            and hi_ratio >= 0.42
            and flatness >= 0.28
            and snr >= max(4.2, base_snr + 1.2)
            and prev_rms <= max(0.035, rms * 0.45)
        )
        conf = round(min(0.99, 0.55 + 0.22 * min(1.0, hi_ratio / 0.65) + 0.22 * min(1.0, flatness / 0.55)), 2)

        if self.mode == "single":
            if is_strong_single:
                self._last_clap_mono = 0.0
                self._last_fire_mono = now_mono
                return ClapDetectionEvent(True, "single", conf, peak, crest, hi_ratio, flatness, snr)
            return None

        if self.mode == "either" and is_strong_single and self._last_clap_mono == 0.0:
            self._last_clap_mono = 0.0
            self._last_fire_mono = now_mono
            return ClapDetectionEvent(True, "single", conf, peak, crest, hi_ratio, flatness, snr)

        if self._last_clap_mono > 0.0:
            dt = now_mono - self._last_clap_mono
            if dt < self.refractory_s:
                return None
            if self.min_gap_s <= dt <= self.max_gap_s:
                self._last_clap_mono = 0.0
                self._last_fire_mono = now_mono
                return ClapDetectionEvent(True, "double", conf, peak, crest, hi_ratio, flatness, snr)
        self._last_clap_mono = now_mono
        return None


@dataclass
class VoiceDaemonConfig:
    wake_enabled: bool = True
    clap_enabled: bool = True
    clap_mode: str = "double"  # "double" | "single" | "either"
    clap_sensitivity: float = 0.65
    mic_enabled: bool = True
    wake_phrase: str = "hey friday"
    sensitivity: float = 0.65
    cooldown_ms: int = 1200
    mic_device: str | int | None = None
    barge_in_enabled: bool = True
    silence_timeout_s: float = 6.5
    listen_timeout_s: float = 12.0
    voice_id: str = "deepgram:jess"
    voice_rate: float = 1.0
    endpointing_ms: int = 350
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
        self.deepgram_asr = DeepgramNova3DaemonASR(
            on_event=self._on_deepgram_asr_event,
            endpointing_ms=self.cfg.endpointing_ms,
        )
        self._using_deepgram_session = False
        self._dg_fallback_active = False
        self.tts = LocalEnglishTTSEngine(default_voice=self.cfg.voice_id)

        self._lock = threading.Lock()
        self._state = "idle"  # idle | wake_listening | wake_detected | listening | speaking | interrupted | mic_unavailable | game_mode_paused | globally_muted
        self._speaking = False
        self._speaking_mode = "normal"  # "normal" | "wake_ack" | "short_ack"
        self._speaking_text = ""
        self._speaking_response_id = ""
        self._tts_audio_active = False
        self._tts_echo_rms = 0.0
        self._tts_echo_samples = 0
        self._barge_in_onset_mono = 0.0
        self._barge_in_prev_rms = 0.0
        self._last_barge_in_mono = 0.0
        self._recent_spoken_text = ""
        self._recent_spoken_until = 0.0
        self._speaking_started_at = 0.0
        self._kws_suppress_until = 0.0
        self._executing = False
        self._executing_started_at = 0.0
        self._mic_muted = False
        self._privacy_paused = False
        self._privacy_pause_reason = ""
        self._ptt_active = False
        self._session_id: str | None = None
        self._session_started_at = 0.0
        self._listen_started_at = 0.0
        self._last_voice_activity_at = 0.0
        self._last_local_speech_mono = 0.0
        self._first_partial_recorded = False
        self._active_turn_id = 0
        self._client_control_seq = 0
        self._last_wake_rearm_ms: float | None = None
        self._provider_status_cache: tuple[float, dict[str, Any]] | None = None
        self._noise_floor_rms = 0.004
        self._steady_above_floor_frames = 0
        self._speech_energy_streak = 0
        self._barge_in_streak = 0
        self._kws_energy_tail = 0
        self._kws_was_gated = True
        self._kws_idle_since = time.monotonic()
        self._kws_needs_reset = False
        self._kws_frames_decoded = 0
        self._kws_frames_skipped = 0
        self._last_clap_mono = 0.0
        self._last_clap_fire_mono = 0.0
        self.clap_detector = AcousticClapDetector(
            mode=self.cfg.clap_mode,
            sensitivity=self.cfg.clap_sensitivity,
        )
        self.vad = SileroVadGate()
        self._last_emitted_mic_level_at = 0.0
        self._last_mic_error: str | None = None
        self._last_failure_reason: str | None = None
        self._device_name = ""
        self._capture_rate = SAMPLE_RATE
        self._capture_channels = 1
        self._active_channels: list[int] = []
        self._last_peak_db = -96.0
        self._clipping_count = 0
        self._frames_received = 0
        self._last_frame_mono = 0.0
        self._runtime_initialized = False
        self._last_wake_event: dict[str, Any] | None = None
        self._recovery_events: collections.deque[dict[str, Any]] = collections.deque(maxlen=12)
        self._recovery_seq = 0
        self._diag_samples: collections.deque[tuple[float, float]] = collections.deque(maxlen=160)
        self._shutdown_requested = False
        self._shutdown_cb: Callable[[], None] | None = None
        self._device_reopen_requested = False
        self._stream_open = False
        self._stop_event = threading.Event()
        self._mic_thread: threading.Thread | None = None
        self._inference_thread: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None
        self._capture_wakeup = threading.Event()
        self._reinit_capture_flag = threading.Event()
        self._frame_queue: queue.Queue[tuple[int, float, bytes, int, int] | None] = queue.Queue(maxsize=64)
        self.liveness = AudioLivenessTracker(buffer_capacity=64)
        self.recovery = SelfRecoveryStateMachine()
        self._pending_system_trigger: str | None = None
        self._trigger_lock = threading.Lock()
        self._last_kws_probe_mono = 0.0
        self._preferred_device_missing = False
        self._system_suspended = False
        self._saw_nonzero_on_stream = False
        self._zero_since_mono: float | None = None
        self._last_zero_stall_reopen_mono = 0.0
        self._pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=16)  # ~512ms RAM-only

        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._event_seq = 0
        self._boot_id = secrets.token_hex(6)
        self._generation_id = 0
        self._last_clap_err_emit_mono = 0.0
        self._preferred_missing_streak = 0
        self._using_fallback_mic = False
        self._state_entered_mono = time.perf_counter()

    def _set_state_unlocked(self, next_state: str) -> None:
        if next_state != self._state:
            self._state = next_state
            self._state_entered_mono = time.perf_counter()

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
            "daemon_boot_id": self._boot_id,
            "generation_id": self._generation_id,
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

    def _resolve_mic_device(self) -> tuple[int | str | None, bool, str]:
        """Resolve configured mic preference WITHOUT silently switching to an unrelated mic.

        Returns `(resolved_device, explicit_preference_missing, preference_label)`.
        """
        dev = self.cfg.mic_device
        if dev is None or dev == "" or str(dev).lower() in ("default", "auto"):
            return None, False, "default"
        if isinstance(dev, int):
            try:
                import sounddevice as sd  # type: ignore[import-not-found]

                info = sd.query_devices(dev, "input")
                if int(info.get("max_input_channels", 0)) > 0:
                    return dev, False, str(info.get("name", dev))
            except Exception:
                return None, True, f"device #{dev}"
            return None, True, f"device #{dev}"
        dev_str = str(dev).strip()
        if dev_str.isdigit():
            idx_num = int(dev_str)
            try:
                import sounddevice as sd  # type: ignore[import-not-found]

                info = sd.query_devices(idx_num, "input")
                if int(info.get("max_input_channels", 0)) > 0:
                    return idx_num, False, str(info.get("name", dev_str))
            except Exception:
                return None, True, dev_str
            return None, True, dev_str
        # Match by case-insensitive substring against PortAudio input devices (supports WebView2 labels)
        try:
            import sounddevice as sd  # type: ignore[import-not-found]

            needle = dev_str.lower()
            for idx, d in enumerate(sd.query_devices()):
                if int(d.get("max_input_channels", 0)) > 0 and needle in str(d.get("name", "")).lower():
                    return idx, False, str(d.get("name", dev_str))
        except Exception:
            pass
        return None, True, dev_str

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

    def _policy_reason_unlocked(self) -> str:
        if not self.cfg.mic_enabled:
            return "mic_disabled"
        if self._mic_muted:
            return "globally_muted"
        if self._privacy_paused:
            return f"paused:{self._privacy_pause_reason or 'privacy'}"
        if not self.cfg.wake_enabled:
            return "wake_disabled"
        return "active"

    def record_recovery_event(
        self,
        trigger: str,
        outcome: str,
        detail: str = "",
        recovery_ms: float | None = None,
    ) -> dict[str, Any]:
        self._recovery_seq += 1
        rec: dict[str, Any] = {
            "id": f"rec-{self._recovery_seq}",
            "ts_ms": int(time.time() * 1000),
            "trigger": trigger,
            "outcome": outcome,
            "detail": detail[:180],
            "recovery_ms": round(recovery_ms, 1) if recovery_ms is not None else None,
        }
        self._recovery_events.append(rec)
        if outcome == "failed" and detail:
            self._last_failure_reason = f"{trigger}: {detail[:140]}"
        elif outcome == "recovered":
            self._last_failure_reason = None
        return rec

    def request_shutdown(self) -> dict[str, Any]:
        _LOG.info("daemon_shutdown_requested boot=%s state=%s session=%s", self._boot_id, self._state, self._session_id)
        self._shutdown_requested = True
        self._stop_event.set()
        cb = self._shutdown_cb
        if cb is not None:
            threading.Timer(0.12, cb).start()
        return {
            "ok": True,
            "stopping": True,
            "daemon_version": DAEMON_PROTOCOL_VERSION,
        }

    def start_mic_loop(self) -> None:
        self._runtime_initialized = True
        self._stop_event.clear()
        if not (self._inference_thread and self._inference_thread.is_alive()):
            self._inference_thread = threading.Thread(
                target=self._inference_worker,
                name="friday-wake-inference",
                daemon=True,
            )
            self._inference_thread.start()
        if not (self._mic_thread and self._mic_thread.is_alive()):
            self._mic_thread = threading.Thread(
                target=self._mic_worker,
                name="friday-mic-capture",
                daemon=True,
            )
            self._mic_thread.start()
        if not (self._watchdog_thread and self._watchdog_thread.is_alive()):
            self._watchdog_thread = threading.Thread(
                target=self._watchdog_worker,
                name="friday-voice-watchdog",
                daemon=True,
            )
            self._watchdog_thread.start()

    def stop_mic_loop(self) -> None:
        self._stop_event.set()
        self._capture_wakeup.set()
        try:
            self._frame_queue.put_nowait(None)
        except queue.Full:
            try:
                self._frame_queue.get_nowait()
                self._frame_queue.put_nowait(None)
            except Exception:
                pass
        for t in (self._watchdog_thread, self._mic_thread, self._inference_thread):
            if t and t.is_alive() and t is not threading.current_thread():
                t.join(timeout=2.0)
        self._watchdog_thread = None
        self._mic_thread = None
        self._inference_thread = None
        self._stream_open = False
        self.liveness.mark_stream_closed(device_state="released", capture_state="stopped")

    def _need_mic_open(self) -> bool:
        if not self.cfg.mic_enabled or self._mic_muted or self._system_suspended:
            return False
        if self._privacy_paused and not self._ptt_active:
            return False
        return bool(
            self.cfg.wake_enabled
            or self.cfg.clap_enabled
            or self._state == "listening"
            or self._speaking
            or self._ptt_active
        )

    def _queue_system_trigger(self, trigger: str) -> None:
        with self._trigger_lock:
            self._pending_system_trigger = trigger

    def _pop_system_trigger(self) -> str | None:
        with self._trigger_lock:
            trig = self._pending_system_trigger
            self._pending_system_trigger = None
            return trig

    @staticmethod
    def _safe_close_stream(stream: Any) -> None:
        """Close/abort a PortAudio stream on a helper thread so a hung driver can never deadlock recovery."""
        def _close() -> None:
            try:
                stream.abort()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

        closer = threading.Thread(target=_close, name="friday-pa-close", daemon=True)
        closer.start()
        closer.join(timeout=1.5)

    def handle_system_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Handle Windows power/resume and CoreAudio IMMNotificationClient lifecycle events."""
        etype = str(payload.get("event_type") or "").strip().lower()
        dev_name = str(payload.get("device_name") or "").strip()
        dev_id = str(payload.get("device_id") or "").strip()
        pref = str(self.cfg.mic_device or "").strip()
        using_default = (not pref) or pref.lower() in ("default", "auto")

        if etype == "system_suspend":
            self._system_suspended = True
            self.liveness.set_states(device_state="suspended", capture_thread_state="stopped")
            self.record_recovery_event("system_suspend", "reopening", "OS entering sleep; releasing stream cleanly")
            self._capture_wakeup.set()
            self._emit("system_suspended", {"event_type": etype})
            return {"ok": True, "handled": True, "action": "suspended"}

        if etype in ("system_resume", "sleep_resume"):
            self._system_suspended = False
            self.liveness.set_states(device_state="changed")
            self.recovery.mark_manual_or_device_trigger("system_resume")
            # Signal watchdog once via queue (avoid setting _reinit_capture_flag directly AND queuing
            # which caused a double-reopen storm on healthy newly-opened streams!)
            self._queue_system_trigger("system_resume")
            self.record_recovery_event("system_resume", "reopening", "OS resumed; scheduling capture reinit")
            return {"ok": True, "handled": True, "action": "reinitialize_capture"}

        if etype == "display_off":
            # Display power off is NOT a workstation lock — keep wake-word capture running!
            return {"ok": True, "handled": True, "action": "kept_active"}

        if etype == "display_on":
            # If frames stalled during monitor power transition, trigger immediate check without waiting for backoff
            if self._need_mic_open() and self.recovery.state != RecoveryState.HEALTHY:
                self.recovery.mark_manual_or_device_trigger("display_on")
                self._capture_wakeup.set()
            return {"ok": True, "handled": True, "action": "verified"}

        if etype in ("default_device_changed", "device_state_changed", "device_added", "device_removed", "device_format_changed"):
            # Preserve user-selected device preference: do NOT disturb a healthy explicit mic when an unrelated device changes!
            if not using_default:
                needle = pref.lower()
                matches_pref = (
                    (dev_name and needle in dev_name.lower())
                    or (dev_name and dev_name.lower() in needle)
                    or (self._device_name and dev_name and dev_name.lower() == self._device_name.lower())
                )
                if not matches_pref and not self._preferred_device_missing:
                    # Unrelated endpoint changed while explicit preferred mic is active and healthy
                    if self.recovery.state == RecoveryState.HEALTHY and self._stream_open:
                        return {
                            "ok": True,
                            "handled": False,
                            "ignored": True,
                            "reason": "unrelated_device_explicit_preference_preserved",
                        }
                # Preferred device changed/restarted/reappeared -> reclaim it once via watchdog
                self.recovery.mark_manual_or_device_trigger(etype)
                self._queue_system_trigger(etype)
                self.record_recovery_event(
                    etype,
                    "reopening",
                    f"preferred device event ({dev_name or dev_id or pref})",
                )
                return {"ok": True, "handled": True, "action": "reinitialize_capture"}

            # Using system default microphone -> follow default endpoint or active device changes cleanly
            if etype == "default_device_changed" or not self._stream_open or self.recovery.state != RecoveryState.HEALTHY or (
                dev_name and self._device_name and dev_name.lower()[:20] in self._device_name.lower()
            ):
                self.recovery.mark_manual_or_device_trigger(etype)
                self._queue_system_trigger(etype)
                self.record_recovery_event(
                    etype,
                    "reopening",
                    f"{dev_name or dev_id or 'default capture endpoint'}",
                )
                return {"ok": True, "handled": True, "action": "reinitialize_capture"}
            return {"ok": True, "handled": False, "ignored": True, "reason": "healthy_default_unchanged"}

        return {"ok": True, "handled": False, "reason": f"unknown_event:{etype}"}

    def trigger_recovery(self, target: str = "auto", reason: str = "manual_trigger") -> dict[str, Any]:
        """Controlled targeted recovery entrypoint (for diagnostics and automated testing)."""
        norm = (target or "auto").strip().lower()
        if norm == "detector":
            self.liveness.set_states(inference_thread_state="recovering")
            self._emit("detector_recovering", {"reason": reason})
            t0 = time.perf_counter()
            ok = self.kws.restart() and (self.kws.health_probe() is not False)
            rec_ms = (time.perf_counter() - t0) * 1000.0
            if ok:
                self.liveness.record_inference_progress()
                self.liveness.set_states(inference_thread_state="running")
                self.record_recovery_event("restart_detector", "recovered", reason, recovery_ms=rec_ms)
                self._emit("recovery_verified", {"subsystem": "detector", "recovery_ms": round(rec_ms, 1)})
            else:
                self.liveness.set_states(inference_thread_state="unavailable")
                self.record_recovery_event("restart_detector", "failed", reason, recovery_ms=rec_ms)
                self._emit("wake_detector_unavailable", {"error": self.kws.status().error or reason})
            return {"ok": ok, "target": "detector", "recovery_ms": round(rec_ms, 1)}

        # Capture or auto — queue once through watchdog recovery state machine (avoids double reopen!)
        self.recovery.mark_manual_or_device_trigger(reason)
        self._queue_system_trigger(reason if reason != "manual_trigger" else "config_reopen")
        return {"ok": True, "target": "capture", "queued": True}

    def _mic_worker(self) -> None:
        """Non-blocking callback-driven PortAudio capture supervisor.

        Never blocks indefinitely in `stream.read()`: audio frames arrive on PortAudio's C callback
        into a bounded queue while this supervisor monitors wakeup flags, policy, and stream errors.
        """
        import sounddevice as sd  # type: ignore[import-not-found]

        backoff_s = 1.0
        needs_pa_refresh = False
        pending_recovery_trigger: str | None = None
        pending_recovery_started: float | None = None

        while not self._stop_event.is_set():
            if not self._need_mic_open():
                if self._stream_open:
                    self._stream_open = False
                    reason = (
                        "system_suspended"
                        if self._system_suspended
                        else (
                            "globally_muted"
                            if self._mic_muted or not self.cfg.mic_enabled
                            else (
                                f"privacy_paused:{self._privacy_pause_reason}"
                                if self._privacy_paused
                                else "idle_or_disabled"
                            )
                        )
                    )
                    self.liveness.mark_stream_closed(
                        device_state="suspended" if self._system_suspended else "released",
                        capture_state="stopped",
                    )
                    self._emit("mic_released", {"reason": reason})
                self._capture_wakeup.wait(timeout=0.25)
                self._capture_wakeup.clear()
                continue

            if needs_pa_refresh:
                _refresh_portaudio(sd)
                needs_pa_refresh = False

            self._device_reopen_requested = False
            self._reinit_capture_flag.clear()
            self.liveness.set_states(capture_thread_state="starting")

            device, pref_missing, pref_label = self._resolve_mic_device()
            fallback_notice: str | None = None
            if pref_missing:
                self._preferred_device_missing = True
                self._preferred_missing_streak += 1
                needs_pa_refresh = True
                err_msg = f"Preferred microphone '{pref_label}' unavailable (preference preserved)"
                # After 2 retries, fall back to a working default input device if available while
                # preserving `cfg.mic_device` so we auto-reclaim the preferred mic when reconnected!
                fallback_available = False
                if self._preferred_missing_streak >= 2:
                    try:
                        def_info = sd.query_devices(None, "input")
                        if int(def_info.get("max_input_channels", 0) or 0) > 0:
                            fallback_available = True
                            device = None
                            fallback_notice = (
                                f"Preferred microphone '{pref_label}' disconnected — temporarily using "
                                f"'{def_info.get('name', 'Default Microphone')}' (preference preserved)."
                            )
                    except Exception:
                        fallback_available = False
                if not fallback_available:
                    self._stream_open = False
                    self._using_fallback_mic = False
                    if err_msg != self._last_mic_error:
                        self._last_mic_error = err_msg
                        self._last_failure_reason = err_msg
                        self.liveness.mark_stream_error(err_msg, device_state="disconnected")
                        self.record_recovery_event("preferred_device_missing", "failed", err_msg)
                        self._set_state_unlocked("mic_unavailable")
                        self._emit(
                            "mic_unavailable",
                            {"error": err_msg, "preferred_device_missing": True, "preferred_device": pref_label},
                        )
                    self._capture_wakeup.wait(timeout=backoff_s)
                    self._capture_wakeup.clear()
                    backoff_s = min(15.0, max(1.5, backoff_s * 2.0))
                    continue
                self._using_fallback_mic = True
                self._last_failure_reason = fallback_notice
            else:
                self._preferred_device_missing = False
                self._preferred_missing_streak = 0
                self._using_fallback_mic = False

            using_default_device = device is None
            stream = None
            try:
                capture_rate, capture_channels, dev_name, _resolved_idx = select_capture_format(sd, device)
                self._device_name = dev_name
                self._capture_rate = capture_rate
                self._capture_channels = capture_channels
                blocksize = max(256, int(round(capture_rate * 0.032)))
                default_wavein_baseline = get_windows_default_wavein_name() if using_default_device else None
                self._saw_nonzero_on_stream = False
                self._zero_since_mono = None
                cb_error_holder: list[str] = []

                def _audio_callback(indata: Any, _frames: int, _time_info: Any, status: Any) -> None:
                    if self._stop_event.is_set():
                        return
                    now_m = time.monotonic()
                    overflowed = bool(getattr(status, "input_overflow", False)) if status else False
                    if status and not overflowed:
                        st_txt = str(status).strip()
                        if st_txt and len(cb_error_holder) < 6:
                            cb_error_holder.append(st_txt)
                    raw_bytes = bytes(indata)
                    dropped = False
                    if self._frame_queue.full():
                        try:
                            self._frame_queue.get_nowait()
                            dropped = True
                            self.metrics.dropped_frames += 1
                        except queue.Empty:
                            pass
                    seq = self.liveness.record_frame_received(
                        overflowed=overflowed,
                        dropped=dropped,
                        occupancy=self._frame_queue.qsize() + 1,
                        now_mono=now_m,
                    )
                    if overflowed:
                        self.metrics.dropped_frames += 1
                    try:
                        self._frame_queue.put_nowait((seq, now_m, raw_bytes, capture_rate, capture_channels))
                    except queue.Full:
                        self.metrics.dropped_frames += 1

                # Open PortAudio stream on a bounded helper thread (5s timeout) so a hung WASAPI driver
                # never deadlocks capture recovery, retrying safe fallback formats on sample-rate/channel mismatch.
                open_holder: dict[str, Any] = {}
                fmt_candidates: list[tuple[int, int]] = [(capture_rate, capture_channels)]
                for cand in ((SAMPLE_RATE, 1), (48000, 1), (44100, 1), (48000, 2)):
                    if cand not in fmt_candidates:
                        fmt_candidates.append(cand)

                def _open_stream() -> None:
                    last_err: Exception | None = None
                    for sr_c, ch_c in fmt_candidates:
                        bs_c = max(256, int(round(sr_c * 0.032)))
                        cand_stream = None
                        try:
                            cand_stream = sd.RawInputStream(
                                samplerate=sr_c,
                                blocksize=bs_c,
                                device=device,
                                channels=ch_c,
                                dtype="int16",
                                callback=_audio_callback,
                            )
                            cand_stream.start()
                            open_holder["stream"] = cand_stream
                            open_holder["rate"] = sr_c
                            open_holder["channels"] = ch_c
                            return
                        except Exception as open_exc:
                            last_err = open_exc
                            if cand_stream is not None:
                                self._safe_close_stream(cand_stream)
                    open_holder["error"] = last_err or RuntimeError("audio_stream_open_failed")

                opener = threading.Thread(target=_open_stream, name="friday-pa-open", daemon=True)
                opener.start()
                opener.join(timeout=5.0)
                if opener.is_alive():
                    raise TimeoutError(f"Microphone initialization timed out on '{dev_name}'")
                if "error" in open_holder:
                    raise open_holder["error"]
                stream = open_holder["stream"]
                capture_rate = int(open_holder.get("rate", capture_rate))
                capture_channels = int(open_holder.get("channels", capture_channels))
                self._capture_rate = capture_rate
                self._capture_channels = capture_channels
                self._stream_open = True
                self.liveness.mark_stream_opened()
                if self._state in ("idle", "mic_unavailable", "globally_muted") and self.cfg.wake_enabled and not self._mic_muted and not self._privacy_paused:
                    self._set_state_unlocked("wake_listening")
                if fallback_notice:
                    self._emit(
                        "mic_fallback_active",
                        {
                            "device": self._device_name,
                            "preferred_device": pref_label,
                            "message": fallback_notice,
                        },
                    )

                if self._last_mic_error is not None or pending_recovery_trigger is not None:
                    rec_ms = (
                        (time.perf_counter() - pending_recovery_started) * 1000.0
                        if pending_recovery_started is not None
                        else None
                    )
                    trig = pending_recovery_trigger or "stream_error"
                    self._last_mic_error = None
                    self._last_failure_reason = None
                    self.metrics.mic_reconnects += 1
                    self.record_recovery_event(
                        trig,
                        "recovered",
                        detail=f"{self._device_name} ({capture_channels}ch @ {capture_rate}Hz)",
                        recovery_ms=rec_ms,
                    )
                    pending_recovery_trigger = None
                    pending_recovery_started = None
                    self._emit(
                        "mic_recovered",
                        {
                            "sample_rate": capture_rate,
                            "channels": capture_channels,
                            "device": self._device_name,
                            "recovery_ms": round(rec_ms, 1) if rec_ms is not None else None,
                        },
                    )
                else:
                    self._emit(
                        "mic_ready",
                        {
                            "sample_rate": capture_rate,
                            "channels": capture_channels,
                            "device": self._device_name,
                        },
                    )
                backoff_s = 1.0

                prev_wall = time.time()
                prev_mono = time.monotonic()
                last_dev_poll_mono = prev_mono

                while (
                    not self._stop_event.is_set()
                    and self._need_mic_open()
                    and not self._device_reopen_requested
                    and not self._reinit_capture_flag.is_set()
                ):
                    self._capture_wakeup.wait(timeout=0.5)
                    self._capture_wakeup.clear()
                    if (
                        self._stop_event.is_set()
                        or not self._need_mic_open()
                        or self._device_reopen_requested
                        or self._reinit_capture_flag.is_set()
                    ):
                        break

                    now_wall = time.time()
                    now_mono = time.monotonic()

                    # 1) Safety-net sleep/resume detection via wall-vs-monotonic drift (>8s)
                    drift_s = (now_wall - prev_wall) - (now_mono - prev_mono)
                    prev_wall = now_wall
                    prev_mono = now_mono
                    if abs(drift_s) > 8.0:
                        pending_recovery_trigger = "sleep_resume"
                        pending_recovery_started = time.perf_counter()
                        self.record_recovery_event("sleep_resume", "reopening", f"clock drift {drift_s:+.1f}s")
                        needs_pa_refresh = True
                        backoff_s = 0.5
                        break

                    # 2) Detect PortAudio stream unexpectedly becoming inactive or sustained callback errors
                    if len(cb_error_holder) >= 4:
                        err_summary = cb_error_holder[-1]
                        cb_error_holder.clear()
                        pending_recovery_trigger = "callback_error"
                        pending_recovery_started = time.perf_counter()
                        self.record_recovery_event("callback_error", "reopening", err_summary)
                        needs_pa_refresh = True
                        backoff_s = 0.5
                        break
                    try:
                        if not stream.active:
                            pending_recovery_trigger = "stream_inactive"
                            pending_recovery_started = time.perf_counter()
                            self.record_recovery_event("stream_inactive", "reopening", f"PortAudio stream inactive on {self._device_name}")
                            needs_pa_refresh = True
                            backoff_s = 0.5
                            break
                    except Exception:
                        pending_recovery_trigger = "stream_query_failed"
                        pending_recovery_started = time.perf_counter()
                        needs_pa_refresh = True
                        backoff_s = 0.5
                        break

                    # 3) Safety-net default device check every 4s (complements Windows IMMNotificationClient)
                    if (
                        using_default_device
                        and self._state in ("idle", "wake_listening")
                        and not self._speaking
                        and (now_mono - last_dev_poll_mono) >= 4.0
                    ):
                        last_dev_poll_mono = now_mono
                        cur_wavein = get_windows_default_wavein_name()
                        if default_wavein_baseline and cur_wavein and cur_wavein != default_wavein_baseline:
                            pending_recovery_trigger = "default_device_changed"
                            pending_recovery_started = time.perf_counter()
                            self.record_recovery_event(
                                "default_device_changed",
                                "reopening",
                                f"{default_wavein_baseline} -> {cur_wavein}",
                            )
                            needs_pa_refresh = True
                            backoff_s = 0.4
                            break

                self._stream_open = False
                if stream is not None:
                    self._safe_close_stream(stream)
                    stream = None

                if (self._device_reopen_requested or self._reinit_capture_flag.is_set()) and pending_recovery_trigger is None:
                    pending_recovery_trigger = "capture_reinit" if self._reinit_capture_flag.is_set() else "config_reopen"
                    pending_recovery_started = time.perf_counter()
                    needs_pa_refresh = True
                    backoff_s = 0.25
            except Exception as exc:
                self._stream_open = False
                if stream is not None:
                    self._safe_close_stream(stream)
                    stream = None
                needs_pa_refresh = True
                err_msg = f"{type(exc).__name__}: {exc}"
                self.liveness.mark_stream_error(err_msg, device_state="disconnected")
                # Cleanly tear down any in-flight listening session so reconnecting never leaves a dangling turn
                with self._lock:
                    if self._using_deepgram_session or self._session_id or self._state == "listening":
                        self._generation_id += 1
                        self._using_deepgram_session = False
                        self._dg_fallback_active = False
                        self._session_id = None
                        self._ptt_active = False
                        self.deepgram_asr.close_session(reason="mic_disconnected", cancel=True, wait=False)
                        self.asr.reset_stream()
                if err_msg != self._last_mic_error:
                    self._last_mic_error = err_msg
                    self._last_failure_reason = err_msg
                    if pending_recovery_trigger is None:
                        pending_recovery_trigger = "stream_error"
                        pending_recovery_started = time.perf_counter()
                    self.record_recovery_event(pending_recovery_trigger, "failed", err_msg)
                    self._set_state_unlocked("mic_unavailable")
                    self._emit("mic_unavailable", {"error": err_msg})
                # Bounded reconnect backoff (1s -> 2s -> 4s -> 8s -> 15s)
                self._capture_wakeup.wait(timeout=backoff_s)
                self._capture_wakeup.clear()
                backoff_s = min(15.0, max(1.0, backoff_s * 2.0))

        self._stream_open = False
        self.liveness.mark_stream_closed(device_state="released", capture_state="stopped")

    def _inference_worker(self) -> None:
        """Dedicated audio consumer & wake-detector inference worker decoupled from PortAudio callbacks."""
        self.liveness.set_states(inference_thread_state="running")
        while not self._stop_event.is_set():
            try:
                item = self._frame_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None:
                break
            _seq, _recv_mono, raw_bytes, capture_rate, capture_channels = item
            t0 = time.perf_counter()
            try:
                samples, active_ch = downmix_active_channels(raw_bytes, capture_rate, capture_channels)
                self._active_channels = active_ch
                self.process_audio_frame(samples, from_capture_queue=True)
                proc_ms = (time.perf_counter() - t0) * 1000.0
                self.liveness.record_frame_processed(
                    proc_ms=proc_ms,
                    occupancy=self._frame_queue.qsize(),
                )
            except Exception as exc:
                _LOG.warning("inference_worker_frame_error err=%s", exc)
                self._last_failure_reason = f"inference_error:{exc}"
        self.liveness.set_states(inference_thread_state="stopped")

    def _watchdog_worker(self) -> None:
        """Lightweight 1Hz self-recovery watchdog & wake-detector health monitor (independent of UI)."""
        while not self._stop_event.wait(timeout=1.0):
            try:
                now_mono = time.monotonic()
                now_perf = time.perf_counter()

                # 1) Safety TTL against stuck _speaking state if frontend crashed/dropped TTS-end callback
                if (self._speaking or self._state == "speaking") and (now_perf - self._speaking_started_at) >= 35.0:
                    with self._lock:
                        if (self._speaking or self._state == "speaking") and (time.perf_counter() - self._speaking_started_at) >= 35.0:
                            self._speaking = False
                            self._speaking_mode = "normal"
                            self._speaking_text = ""
                            self._speaking_response_id = ""
                            self._tts_audio_active = False
                            self._tts_echo_rms = 0.0
                            self._kws_suppress_until = 0.0
                            self.tts.cancel()
                            self.kws.reset()
                            if self._state in ("speaking", "listening"):
                                self._end_session_unlocked(reason="speaking_state_ttl")
                            else:
                                self._set_state_unlocked(self._standby_state_unlocked())
                                self._emit("idle", {"reason": "speaking_state_ttl"})
                            self.record_recovery_event(
                                "speaking_state_ttl",
                                "recovered",
                                "cleared stale speaking lock after 35s without refresh",
                            )

                # 1b) Safety TTL against stuck _executing lock if a client drops its completion ack
                if self._executing and (now_perf - self._executing_started_at) >= 20.0:
                    with self._lock:
                        if self._executing and (time.perf_counter() - self._executing_started_at) >= 20.0:
                            self._executing = False
                            self._executing_started_at = 0.0
                            self._last_voice_activity_at = time.perf_counter()
                            self.record_recovery_event(
                                "executing_state_ttl",
                                "recovered",
                                "cleared stale executing lock after 20s without refresh",
                            )

                # 1c) Respawn dead worker threads automatically if either died from an unexpected fault
                if not self._stop_event.is_set() and self._runtime_initialized:
                    if not (self._inference_thread and self._inference_thread.is_alive()):
                        self.record_recovery_event("inference_thread_died", "reopening", "respawning inference worker")
                        self._inference_thread = threading.Thread(
                            target=self._inference_worker,
                            name="friday-wake-inference",
                            daemon=True,
                        )
                        self._inference_thread.start()
                    if not (self._mic_thread and self._mic_thread.is_alive()):
                        self.record_recovery_event("capture_thread_died", "reopening", "respawning capture worker")
                        self._mic_thread = threading.Thread(
                            target=self._mic_worker,
                            name="friday-mic-capture",
                            daemon=True,
                        )
                        self._mic_thread.start()

                # 1d) Unstick transient daemon states that should never linger indefinitely
                if self._state in ("wake_detected", "interrupted") and (now_perf - self._state_entered_mono) >= 3.5:
                    with self._lock:
                        if self._state in ("wake_detected", "interrupted") and (time.perf_counter() - self._state_entered_mono) >= 3.5:
                            stuck_st = self._state
                            self._generation_id += 1
                            self._session_id = None
                            self._ptt_active = False
                            self._set_state_unlocked(self._standby_state_unlocked())
                            self.record_recovery_event(f"stuck_{stuck_st}", "recovered", f"auto-recovered from {stuck_st}")
                            self._emit("idle", {"reason": f"watchdog_{stuck_st}"})
                elif (
                    self._state == "listening"
                    and not self._speaking
                    and (
                        (now_perf - self._listen_started_at) >= max(self.cfg.listen_timeout_s + 8.0, 20.0)
                        or (
                            not self._executing
                            and self._session_started_at > 0.0
                            and (now_perf - self._session_started_at) >= max(self.cfg.listen_timeout_s * 2.5, 30.0)
                        )
                    )
                ):
                    with self._lock:
                        if self._state == "listening" and not self._speaking:
                            self._generation_id += 1
                            self._end_session_unlocked(reason="listen_watchdog_ttl")
                            self.record_recovery_event("listening_state_ttl", "recovered", "ended stalled listening session")

                need_mic = self._need_mic_open()
                # Only expect active standby KWS inference while in standby — during active listening
                # or assistant speaking (>35s conversations), do NOT false-flag INFERENCE_STOPPED!
                wake_expected = bool(
                    need_mic
                    and self.cfg.wake_enabled
                    and not self._privacy_paused
                    and self._state in ("idle", "wake_listening")
                    and not self._speaking
                )

                # 2) Periodic lightweight ONNX KWS inference health probe (only after 20s quiet standby)
                # Proves wake detector inference is actually alive during long silence without
                # falsely triggering a 7s ONNX reload when the inference thread simply holds `_lock`.
                probe_trigger: str | None = None
                if (
                    wake_expected
                    and self._stream_open
                    and self._state in ("idle", "wake_listening")
                    and not self._speaking
                    and (now_mono - self.liveness.last_inference_mono) >= 20.0
                    and (now_mono - self._last_kws_probe_mono) >= 20.0
                ):
                    self._last_kws_probe_mono = now_mono
                    probe_ok = self.kws.health_probe()
                    if probe_ok is True:
                        self.liveness.record_inference_progress(now_mono=now_mono)
                    elif probe_ok is False:
                        probe_trigger = "detector_probe_failed"

                # 3) Evaluate audio-frame liveness & tick controlled recovery state machine
                kws_st = self.kws.status()
                snap = self.liveness.snapshot(
                    now_mono=now_mono,
                    need_mic_open=need_mic,
                    wake_expected=wake_expected,
                    stream_open=self._stream_open,
                    capture_thread_alive=bool(self._mic_thread and self._mic_thread.is_alive()),
                    inference_thread_alive=bool(self._inference_thread and self._inference_thread.is_alive()),
                    kws_loaded=bool(kws_st.loaded and kws_st.model_ready),
                    kws_error=kws_st.error,
                    rms_db=self.metrics.last_rms_db,
                )

                ext_trig = self._pop_system_trigger() or probe_trigger
                directive = self.recovery.tick(snap, now_mono=now_mono, external_trigger=ext_trig)

                if directive.action == "reinitialize_capture":
                    self.liveness.set_states(capture_thread_state="recovering")
                    self.record_recovery_event(
                        directive.diagnosis,
                        "reopening",
                        f"attempt {directive.attempts}: reinitializing capture stream",
                    )
                    self._emit(
                        "capture_recovering",
                        {
                            "recovery_state": directive.state,
                            "diagnosis": directive.diagnosis,
                            "attempt": directive.attempts,
                            "target_subsystem": "capture",
                        },
                    )
                    self._emit(
                        "recovery_state_changed",
                        {
                            "recovery_state": directive.state,
                            "diagnosis": directive.diagnosis,
                            "attempt": directive.attempts,
                            "target_subsystem": "capture",
                        },
                    )
                    self._reinit_capture_flag.set()
                    self._capture_wakeup.set()
                elif directive.action == "restart_detector":
                    # Never discard or block on an in-progress cold ONNX load!
                    if self.kws.is_loading():
                        self.record_recovery_event(
                            "restart_detector",
                            "deferred",
                            "kws model load already in progress",
                        )
                        continue
                    # Recover wake detector ONLY — NEVER disturb a healthy microphone stream!
                    self.liveness.set_states(inference_thread_state="recovering")
                    self._emit(
                        "detector_recovering",
                        {
                            "recovery_state": directive.state,
                            "diagnosis": directive.diagnosis,
                            "attempt": directive.attempts,
                            "target_subsystem": "detector",
                        },
                    )
                    self._emit(
                        "recovery_state_changed",
                        {
                            "recovery_state": directive.state,
                            "diagnosis": directive.diagnosis,
                            "attempt": directive.attempts,
                            "target_subsystem": "detector",
                        },
                    )
                    t_det = time.perf_counter()
                    # Try lightweight stream reset first (<1ms) before falling back to full ONNX reload
                    restarted = self.kws.restart(force_reload=False) and (self.kws.health_probe() is not False)
                    if not restarted:
                        restarted = self.kws.restart(force_reload=True) and (self.kws.health_probe() is not False)
                    det_ms = (time.perf_counter() - t_det) * 1000.0
                    if restarted:
                        self.liveness.record_inference_progress()
                        self.liveness.set_states(inference_thread_state="running")
                        self.recovery.mark_recovery_action_finished(
                            frame_seq=self.liveness.frame_seq,
                            processed_seq=self.liveness.processed_seq,
                            inference_seq=self.liveness.inference_seq,
                        )
                        self.record_recovery_event(
                            "restart_detector",
                            "recovered",
                            f"{directive.diagnosis} (capture untouched)",
                            recovery_ms=det_ms,
                        )
                    else:
                        self.liveness.set_states(inference_thread_state="unavailable")
                        self.record_recovery_event(
                            "restart_detector",
                            "failed",
                            self.kws.status().error or directive.diagnosis,
                            recovery_ms=det_ms,
                        )
                elif directive.verified_recovery:
                    self._last_failure_reason = None
                    if self._state == "mic_unavailable" and self._stream_open:
                        self._state = self._standby_state_unlocked()
                    self._emit(
                        "recovery_verified",
                        {
                            "recovery_state": RecoveryState.HEALTHY,
                            "subsystem": directive.target_subsystem,
                            "diagnosis": directive.diagnosis,
                        },
                    )
                    self._emit(
                        "recovery_state_changed",
                        {
                            "recovery_state": RecoveryState.HEALTHY,
                            "diagnosis": directive.diagnosis,
                            "target_subsystem": directive.target_subsystem,
                            "attempt": 0,
                        },
                    )
                elif directive.changed:
                    if directive.state in (RecoveryState.RECOVERY_FAILED, RecoveryState.BACKOFF_RETRY):
                        self._last_failure_reason = directive.diagnosis
                        if directive.target_subsystem == "detector":
                            self._emit(
                                "wake_detector_unavailable",
                                {
                                    "error": directive.diagnosis,
                                    "attempts": directive.attempts,
                                    "next_retry_in_ms": directive.next_retry_in_ms,
                                },
                            )
                        else:
                            self._emit(
                                "mic_unavailable",
                                {
                                    "error": self._last_mic_error or directive.diagnosis,
                                    "attempts": directive.attempts,
                                    "next_retry_in_ms": directive.next_retry_in_ms,
                                    "preferred_device_missing": self._preferred_device_missing,
                                },
                            )
                    self._emit(
                        "recovery_state_changed",
                        {
                            "recovery_state": directive.state,
                            "diagnosis": directive.diagnosis,
                            "target_subsystem": directive.target_subsystem,
                            "attempt": directive.attempts,
                            "next_retry_in_ms": directive.next_retry_in_ms,
                        },
                    )
            except Exception as exc:
                _LOG.warning("watchdog_tick_error err=%s", exc)

    def process_audio_frame(
        self,
        samples: np.ndarray,
        *,
        now_ms: int | None = None,
        from_capture_queue: bool = False,
    ) -> list[dict[str, Any]]:
        """Process one 16kHz float32 mono frame (shared by live mic loop and real-WAV eval)."""
        events: list[dict[str, Any]] = []
        if samples.size == 0:
            return events

        now_s = time.monotonic()
        now_perf = time.perf_counter()
        self._frames_received += 1
        self._last_frame_mono = now_s
        if not from_capture_queue:
            self.liveness.record_frame_received(now_mono=now_s)
            self.liveness.record_frame_processed(proc_ms=0.1, now_mono=now_s)

        rms = float(np.sqrt(np.mean(samples * samples)))
        peak = float(np.max(np.abs(samples)))
        rms_db = _rms_to_db(rms)
        peak_db = _rms_to_db(peak)
        self.metrics.last_rms_db = rms_db
        self._last_peak_db = peak_db
        if peak >= 0.985:
            self._clipping_count += 1
        self._diag_samples.append((rms_db, peak_db))

        # Asymmetric adaptive standby noise floor: adapts smoothly to both quiet mics (-43 dB)
        # AND constant-floor virtual mixers like Voicemeeter (-26 dB) while capping ceiling (<= 0.055)
        # so prolonged desktop noise/music can NEVER blind subsequent "Hey Friday" speech!
        if self._state in ("idle", "wake_listening") and not self._speaking:
            if rms < self._noise_floor_rms:
                self._noise_floor_rms = 0.88 * self._noise_floor_rms + 0.12 * max(0.0005, rms)
                self._steady_above_floor_frames = 0
            elif rms < max(0.012, self._noise_floor_rms * 2.2):
                self._noise_floor_rms = min(0.055, 0.975 * self._noise_floor_rms + 0.025 * rms)
                self._steady_above_floor_frames = 0
            else:
                self._steady_above_floor_frames += 1
                # If a steady signal bed (e.g., Voicemeeter -26 dB baseline) persists > 2.4s (75 frames),
                # let the noise floor catch up (bounded <= 0.055) so standby KWS stays low-CPU!
                if self._steady_above_floor_frames >= 75:
                    self._noise_floor_rms = min(0.055, 0.94 * self._noise_floor_rms + 0.06 * rms)

        if (now_s - self._last_emitted_mic_level_at) >= 0.12 and (self._state == "listening" or self._speaking):
            self._last_emitted_mic_level_at = now_s
            self._emit("mic_level", {"level": round(min(1.0, rms * 10.0), 3), "rms_db": rms_db})

        # Keep tiny RAM pre-roll so first syllable right after "Hey Friday" or barge-in isn't clipped
        self._pre_roll.append(samples.copy())

        # 1) Full-duplex barge-in & concurrent listening while Friday is speaking
        if self._speaking and self.cfg.barge_in_enabled and self.cfg.mic_enabled and not self._mic_muted:
            self._last_voice_activity_at = now_perf
            elapsed_speak = now_perf - self._speaking_started_at
            # During brief wake or short task acknowledgements, keep ASR continuously hot
            # with zero onset blind drop so the user's very first syllable is captured cleanly!
            if self._speaking_mode in ("wake_ack", "short_ack"):
                if self._using_deepgram_session and self.deepgram_asr.is_session_active():
                    self.deepgram_asr.feed_float32(samples, sample_rate=SAMPLE_RATE)
                    return events
                if elapsed_speak < 0.12:
                    return events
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
            if elapsed_speak >= 0.10:
                # Adaptive playback-reference echo floor: learns speaker bleed during TTS while
                # clamping transient room pops (<= 0.038) and decaying smoothly downward so a single
                # desk thump or loud spike can NEVER blind subsequent user barge-in!
                if self._tts_audio_active:
                    clamped_rms = min(rms, 0.038)
                    if self._tts_echo_samples < 6:
                        self._tts_echo_samples += 1
                        self._tts_echo_rms = (
                            clamped_rms
                            if self._tts_echo_samples == 1
                            else (0.7 * self._tts_echo_rms + 0.3 * clamped_rms)
                        )
                    elif rms < self._tts_echo_rms:
                        self._tts_echo_rms = 0.85 * self._tts_echo_rms + 0.15 * rms
                    elif rms < max(0.025, self._tts_echo_rms * 1.35):
                        self._tts_echo_rms = min(0.042, 0.92 * self._tts_echo_rms + 0.08 * clamped_rms)
                else:
                    # Speakers are silent while TTS is still generating -> track ambient floor only
                    self._tts_echo_rms = min(self._tts_echo_rms * 0.8, self._noise_floor_rms)

                echo_bed = max(self._noise_floor_rms, self._tts_echo_rms)
                if self._tts_echo_rms >= 0.015:
                    # Speakers bleeding into mic -> require clear vocal rise above playback echo
                    barge_thresh = min(0.075, max(0.025, echo_bed * 1.75))
                    required_streak = 2 if rms >= echo_bed * 2.1 else 3
                    min_voice_ratio = 0.46
                else:
                    # Headset / low-bleed / TTS_GENERATING -> responsive at normal conversational volume
                    barge_thresh = min(0.055, max(0.018, self._noise_floor_rms * 3.0))
                    required_streak = 2
                    min_voice_ratio = 0.40

                # Always allow clap-to-wake AND KWS ("Hey Friday" / "Friday") barge-in during TTS!
                # Only suppress KWS when Friday's spoken text literally contains her own name.
                clap_barge = None
                if self.cfg.clap_enabled:
                    try:
                        clap_barge = self.clap_detector.process_frame(
                            samples,
                            rms=rms,
                            peak=peak,
                            noise_floor_rms=max(self._noise_floor_rms, 0.015),
                            now_mono=now_s,
                            during_tts=True,
                        )
                        self.liveness.record_clap_progress(now_mono=now_s)
                    except Exception as clap_exc:
                        self.liveness.mark_clap_error(f"{type(clap_exc).__name__}: {clap_exc}")
                        self.clap_detector.reset()
                        if (now_s - self._last_clap_err_emit_mono) >= 10.0:
                            self._last_clap_err_emit_mono = now_s
                            self._emit("clap_detector_degraded", {"error": str(clap_exc)[:140]})
                kws_barge = False
                kws_barge_floor = (
                    max(0.020, self._noise_floor_rms * 2.2)
                    if self._tts_audio_active
                    else max(0.008, self._noise_floor_rms * 1.8)
                )
                if (
                    not clap_barge
                    and self.cfg.wake_enabled
                    and self.kws.is_loaded()
                    and rms >= kws_barge_floor
                    and now_perf >= self._kws_suppress_until
                ):
                    try:
                        cond_barge = preprocess_frame_for_kws(samples, noise_floor_rms=self._noise_floor_rms)
                        hit = self.kws.process_float32(cond_barge, sample_rate=SAMPLE_RATE, now_ms=now_ms)
                        self.liveness.record_inference_progress(now_mono=now_s)
                        kws_barge = bool(hit and hit.matched)
                    except Exception as kws_exc:
                        _LOG.warning("kws_barge_error err=%s", kws_exc)
                        self._queue_system_trigger("detector_probe_failed")

                # Require brief 280ms acoustic settle for energy-based speech_vad so Friday's own opening
                # speaker syllable doesn't trigger self-barge-in while KWS & clap stay responsive at 100ms.
                # When Silero ONNX VAD is loaded, also require neural speech detection so desk clacks/pops never barge in.
                vad_speech = self.vad.process_frame(samples) if elapsed_speak >= 0.28 else None
                speech_band_ok = False
                if elapsed_speak >= 0.28 and rms >= barge_thresh:
                    voice_ratio = compute_speech_band_ratio(samples, sample_rate=SAMPLE_RATE)
                    # Require vocal-band dominance so low-frequency desk thumps/rumble never false-trigger
                    speech_band_ok = voice_ratio >= min_voice_ratio and (vad_speech is not False)
                if speech_band_ok:
                    if self._barge_in_streak == 0:
                        self._barge_in_onset_mono = now_perf
                    self._barge_in_streak += 1
                else:
                    self._barge_in_streak = max(0, self._barge_in_streak - 1)
                    if self._barge_in_streak == 0:
                        self._barge_in_onset_mono = 0.0
                self._barge_in_prev_rms = rms

                can_fire_barge = (now_perf - self._last_barge_in_mono) >= 0.30
                if can_fire_barge and (clap_barge or kws_barge or self._barge_in_streak >= required_streak):
                    vad_detected_mono = time.perf_counter()
                    onset_mono = self._barge_in_onset_mono if self._barge_in_onset_mono > 0.0 else (vad_detected_mono - 0.032)
                    with self._lock:
                        interrupted_resp_id = self._speaking_response_id
                        self._barge_in_streak = 0
                        self._barge_in_onset_mono = 0.0
                        self._last_barge_in_mono = vad_detected_mono
                        self.metrics.barge_ins += 1
                        self._speaking = False
                        self._speaking_mode = "normal"
                        self._executing = False
                        self._executing_started_at = 0.0
                        pre_reset_echo_rms = self._tts_echo_rms
                        self._tts_audio_active = False
                        self._tts_echo_rms = 0.0
                        self._tts_echo_samples = 0
                        self.vad.reset()
                        self._recent_spoken_text = self._speaking_text
                        self._recent_spoken_until = vad_detected_mono + 1.5
                        self._speaking_text = ""
                        self._speaking_response_id = ""
                        self._kws_suppress_until = vad_detected_mono + 0.30
                        self.tts.cancel()
                        tts_cancelled_mono = time.perf_counter()
                        self._set_state_unlocked("interrupted")
                        via = "clap" if clap_barge else ("wake_word" if kws_barge else "speech_vad")
                        self._active_turn_id += 1
                        utterance_id = f"utt-{self._active_turn_id}-{int(time.time() * 1000)}"
                        if not self._session_id:
                            self._session_id = f"sess-{self._active_turn_id}-{int(time.time())}"
                            self._session_started_at = vad_detected_mono
                        barge_emit_mono = time.perf_counter()
                        barge_payload = {
                            "rms_db": rms_db,
                            "via": via,
                            "utterance_id": utterance_id,
                            "response_id": interrupted_resp_id,
                            "session_id": self._session_id,
                            "speech_onset_to_vad_ms": round(max(0.0, (vad_detected_mono - onset_mono) * 1000.0), 2),
                            "vad_to_cancel_ms": round(max(0.0, (tts_cancelled_mono - vad_detected_mono) * 1000.0), 2),
                            "speech_onset_to_cancel_ms": round(max(0.0, (barge_emit_mono - onset_mono) * 1000.0), 2),
                            "speech_onset_to_listening_ms": round(max(0.0, (barge_emit_mono - onset_mono) * 1000.0), 2),
                        }
                        self._emit("barge_in", barge_payload)
                        _LOG.info(
                            "barge_in boot=%s via=%s rms_db=%.1f echo_rms=%.4f thresh=%.4f vad=%s session=%s",
                            self._boot_id,
                            via,
                            rms_db,
                            pre_reset_echo_rms,
                            barge_thresh,
                            "silero_onnx" if self.vad.is_available() else "energy_fallback",
                            self._session_id,
                        )
                        self._begin_listening_unlocked(
                            reason=f"barge_in_{via}",
                            include_pre_roll=True,
                            pre_roll_frames=5 if (kws_barge or clap_barge) else 12,
                        )
                    listening_ready_mono = time.perf_counter()
                    full_listen_ms = round(max(0.0, (listening_ready_mono - onset_mono) * 1000.0), 2)
                    events.append(
                        {
                            "type": "barge_in",
                            **barge_payload,
                            "speech_onset_to_listening_ms": full_listen_ms,
                        }
                    )
                    return events
            return events

        # 2) Active streaming ASR listening with silence-based conversational session timeout
        if self._state == "listening":
            # Require real above-ambient speech (sustained >= 2 frames) so room hiss / fan hum
            # (-37 to -46 dB on Realtek mics) cannot keep Deepgram open for 30-50 seconds!
            speech_gate = min(0.08, max(0.022, self._noise_floor_rms * 3.2))
            vad_speech = self.vad.process_frame(samples)
            if rms >= speech_gate and (vad_speech is not False):
                self._speech_energy_streak += 1
            else:
                self._speech_energy_streak = 0
                if rms < self._noise_floor_rms:
                    self._noise_floor_rms = 0.96 * self._noise_floor_rms + 0.04 * max(0.0005, rms)
            if self._speech_energy_streak >= 2 or self._executing or self._speaking:
                self._last_voice_activity_at = now_perf
            if self._speech_energy_streak >= 1:
                self._last_local_speech_mono = now_perf

            silent_for = now_perf - self._last_voice_activity_at
            hard_elapsed = now_perf - self._listen_started_at
            session_elapsed = (now_perf - self._session_started_at) if self._session_started_at > 0.0 else hard_elapsed
            if (
                (not self._executing and not self._speaking and silent_for >= self.cfg.silence_timeout_s)
                or (hard_elapsed >= self.cfg.listen_timeout_s and not self._executing)
                or (session_elapsed >= max(self.cfg.listen_timeout_s * 2.5, 30.0) and not self._executing and not self._speaking)
            ):
                with self._lock:
                    if self._state == "listening":
                        self._speech_energy_streak = 0
                        if self._using_deepgram_session and self.deepgram_asr.is_session_active():
                            self.deepgram_asr.close_session(reason="silence_timeout", cancel=False, wait=False)
                        else:
                            fin = self.asr.finalize()
                            if fin and fin.text:
                                self._handle_final_asr(fin, events, keep_session=False)
                        self._end_session_unlocked(reason="silence_timeout", events=events)
                return events

            if self._using_deepgram_session:
                if self.deepgram_asr.is_session_active():
                    self.deepgram_asr.feed_float32(samples, sample_rate=SAMPLE_RATE)
                    return events
                # Deepgram session ended while we were still marked listening:
                # never accidentally cold-load 250MB local Sherpa ASR unless fallback was explicitly enabled.
                if not self._dg_fallback_active:
                    self._using_deepgram_session = False
                    self._end_session_unlocked(reason="provider_session_closed", events=events)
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
                    keep = (not self._ptt_active) and (not self._privacy_paused) and (not detect_session_goodbye(asr_ev.text))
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

        # 3) Local-only acoustic wake-word spotting + double-clap wake when idle/standby
        if (
            self._state in ("idle", "wake_listening")
            and self.cfg.mic_enabled
            and not self._mic_muted
            and not self._privacy_paused
            and now_perf >= self._kws_suppress_until
        ):
            # Pure-NumPy spectral clap trigger works immediately even while KWS model finishes preloading.
            # Strictly fault-isolated: a clap error NEVER breaks wake-word detection or mic capture!
            if self.cfg.clap_enabled:
                clap_ev = None
                try:
                    clap_ev = self.clap_detector.process_frame(
                        samples,
                        rms=rms,
                        peak=peak,
                        noise_floor_rms=self._noise_floor_rms,
                        now_mono=now_s,
                        during_tts=False,
                    )
                    self.liveness.record_clap_progress(now_mono=now_s)
                except Exception as clap_exc:
                    self.liveness.mark_clap_error(f"{type(clap_exc).__name__}: {clap_exc}")
                    self.clap_detector.reset()
                    if (now_s - self._last_clap_err_emit_mono) >= 10.0:
                        self._last_clap_err_emit_mono = now_s
                        self._emit("clap_detector_degraded", {"error": str(clap_exc)[:140]})
                if clap_ev and clap_ev.fired:
                    with self._lock:
                        self.metrics.wake_hits += 1
                        self.metrics.last_wake_latency_ms = 0.1
                        self._active_turn_id += 1
                        self._session_id = f"sess-{self._active_turn_id}-{int(time.time())}"
                        self._session_started_at = time.perf_counter()
                        self._executing = False
                        self._executing_started_at = 0.0
                        self._ptt_active = False
                        self._set_state_unlocked("wake_detected")
                        phrase_lbl = "single clap" if clap_ev.mode == "single" else "double clap"
                        payload = {
                            "phrase": phrase_lbl,
                            "trigger": "clap",
                            "clap_mode": clap_ev.mode,
                            "confidence": clap_ev.confidence,
                            "detect_ms": 0.1,
                            "is_local_only": True,
                            "session_id": self._session_id,
                            "ts_ms": int(time.time() * 1000),
                        }
                        self._last_wake_event = dict(payload)
                        self._emit("wake_detected", payload)
                        events.append({"type": "wake_detected", **payload})
                        self._emit("session_started", {"reason": f"clap_{clap_ev.mode}", "silence_timeout_s": self.cfg.silence_timeout_s})
                        self._begin_listening_unlocked(reason=f"clap_{clap_ev.mode}", include_pre_roll=True, pre_roll_frames=4)
                    return events

            if not self.cfg.wake_enabled:
                return events
            # Skip standby KWS while the 3.3M ONNX model is still preloading so _inference_worker
            # never blocks on kws._lock, overflows frame_queue, or triggers a double-load storm!
            if not self.kws.is_loaded():
                return events
            # Continuous low-latency streaming into sherpa-onnx KWS (~0.74ms/frame):
            # only skip true digital-zero silence so quiet "h-" onsets and distant "Friday"
            # calls are never chopped off by an aggressive RMS gate or periodic KWS resets.
            # Stamp inference liveness on healthy digital-silence skips so quiet rooms never false-trip INFERENCE_STOPPED!
            if rms < 0.00025:
                self._kws_frames_skipped += 1
                self.liveness.record_inference_progress(now_mono=now_s)
                return events
            self._kws_idle_since = now_s
            t0 = time.perf_counter()
            hit = None
            try:
                if self._kws_was_gated:
                    self._kws_was_gated = False
                    # Prime up to 3 pre-roll frames (~96ms) preceding current frame so onset of "Hey" is intact
                    pre_frames = list(self._pre_roll)[:-1][-3:]
                    for pf in pre_frames:
                        cond_pf = preprocess_frame_for_kws(pf, noise_floor_rms=self._noise_floor_rms)
                        self._kws_frames_decoded += 1
                        hit = self.kws.process_float32(cond_pf, sample_rate=SAMPLE_RATE, now_ms=now_ms)
                        self.liveness.record_inference_progress(now_mono=now_s)
                        if hit and hit.matched:
                            break
                if not (hit and hit.matched):
                    cond_samples = preprocess_frame_for_kws(samples, noise_floor_rms=self._noise_floor_rms)
                    self._kws_frames_decoded += 1
                    hit = self.kws.process_float32(cond_samples, sample_rate=SAMPLE_RATE, now_ms=now_ms)
                    self.liveness.record_inference_progress(now_mono=now_s)
            except Exception as kws_exc:
                _LOG.warning("kws_standby_error err=%s", kws_exc)
                self._queue_system_trigger("detector_probe_failed")
                return events
            self._kws_needs_reset = True

            if hit and hit.matched:
                det_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                with self._lock:
                    self.metrics.wake_hits += 1
                    self.metrics.last_wake_latency_ms = det_ms
                    self._active_turn_id += 1
                    self._session_id = f"sess-{self._active_turn_id}-{int(time.time())}"
                    self._session_started_at = time.perf_counter()
                    self._executing = False
                    self._executing_started_at = 0.0
                    self._ptt_active = False
                    self._set_state_unlocked("wake_detected")
                    payload = {
                        "phrase": hit.phrase,
                        "trigger": "wake_word",
                        "confidence": hit.confidence,
                        "detect_ms": det_ms,
                        "is_local_only": True,
                        "session_id": self._session_id,
                        "ts_ms": int(time.time() * 1000),
                    }
                    self._last_wake_event = dict(payload)
                    self._emit("wake_detected", payload)
                    events.append({"type": "wake_detected", **payload})
                    self._emit("session_started", {"reason": "wake_word", "silence_timeout_s": self.cfg.silence_timeout_s})
                    # Preserve last 5 frames (~160ms) so continuous "Hey Friday, open Spotify" never drops the first syllable!
                    self._begin_listening_unlocked(reason="wake_word", include_pre_roll=True, pre_roll_frames=5)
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
        interruption_kind = classify_interruption_intent(fin.text)
        payload = {
            "text": fin.text,
            "raw_text": fin.raw_text,
            "elapsed_ms": fin.elapsed_ms,
            "execution_class": classify_execution_class(fin.text),
            "is_cancellation": interruption_kind == "task_cancel",
            "interruption_kind": interruption_kind,
            "is_goodbye": detect_session_goodbye(fin.text),
            "session_active": keep_session,
            "intent": self._classify_intent_dict(fin.text),
        }
        self._emit("final_transcription", payload)
        events.append({"type": "final_transcription", **payload})

    def _on_deepgram_asr_event(self, evt: dict[str, Any]) -> None:
        """Handle real-time callbacks from Deepgram Nova-3 streaming WS session."""
        etype = str(evt.get("type") or "")
        ev_sid = str(evt.get("session_id") or "")
        now_perf = time.perf_counter()

        # Drop stale events from closed or superseded Deepgram sessions before they can corrupt UI state!
        if ev_sid and (not self._session_id or ev_sid != self._session_id):
            return

        if etype == "connecting_provider":
            if self._state != "listening":
                return
            self._emit("connecting_provider", evt)
            return

        if etype == "provider_connected":
            if self._state != "listening":
                return
            self._emit("provider_connected", evt)
            return

        if etype == "vad_speech_started":
            if self._state != "listening":
                return
            # Ignore phantom Deepgram VAD triggers from quiet room hum so silence_timeout cleanly rearms wake!
            local_recent = self._speech_energy_streak >= 1 or (
                self._last_local_speech_mono > 0.0 and (now_perf - self._last_local_speech_mono) <= 1.2
            )
            if not (self._first_partial_recorded or local_recent):
                return
            self._last_voice_activity_at = now_perf
            self._emit("speech_started", {"provider": "deepgram_nova3", "session_id": ev_sid or self._session_id})
            return

        if etype == "provider_disconnected":
            with self._lock:
                if ev_sid and (not self._session_id or ev_sid != self._session_id):
                    return
                self._emit("provider_disconnected", evt)
                fb = str(evt.get("fallback_policy") or "none").lower()
                self._using_deepgram_session = False
                if fb == "local_sherpa" and self._state == "listening":
                    self._dg_fallback_active = True
                    self.asr.reset_stream()
                    self._emit("stt_fallback_activated", {"fallback": "local_sherpa", "reason": evt.get("error")})
                elif self._state == "listening":
                    # Phase 8: Deepgram errors/disconnects NEVER disable local wake detection or mic capture!
                    self._session_id = None
                    self._ptt_active = False
                    self._executing = False
                    self._speaking = False
                    self._speaking_mode = "normal"
                    self.kws.reset()
                    self._set_state_unlocked(self._standby_state_unlocked())
                    self._emit("session_ended", {"reason": "provider_disconnected", "next_state": self._state})
            return

        text = str(evt.get("text") or "").strip()
        if not text:
            return

        if self._is_self_echo_transcript(text, now_perf):
            self.metrics.echo_suppressed += 1
            if etype == "deepgram_final":
                self.deepgram_asr.reset_utterance()
            return
        text = self._strip_self_echo_prefix(text, now_perf)
        if not text:
            return

        if self._speaking and self._speaking_mode in ("wake_ack", "short_ack"):
            self._speaking = False
            self._speaking_mode = "normal"
            self._recent_spoken_text = self._speaking_text
            self._recent_spoken_until = now_perf + 1.4
            self._speaking_text = ""
            self._kws_suppress_until = now_perf + 0.4
            self.tts.cancel()
            self._state = "listening"

        self._last_voice_activity_at = now_perf

        if etype == "deepgram_partial":
            self.metrics.partial_events += 1
            if not self._first_partial_recorded:
                self._first_partial_recorded = True
                self.metrics.last_first_partial_ms = evt.get("elapsed_ms")
            payload = {
                "text": text,
                "raw_text": evt.get("raw_text", text),
                "interim_text": evt.get("interim_text", ""),
                "finalized_segments": evt.get("finalized_segments", []),
                "is_final_segment": bool(evt.get("is_final_segment", False)),
                "speech_final": False,
                "confidence": evt.get("confidence"),
                "words": evt.get("words", []),
                "provider": "deepgram_nova3",
                "model": "nova-3",
                "provider_metadata": evt.get("provider_metadata", {}),
                "elapsed_ms": evt.get("elapsed_ms", 0.0),
                "execution_class": classify_execution_class(text),
                "speculative": self._classify_intent_dict(text),
            }
            self._emit("partial_transcription", payload)
            return

        if etype == "deepgram_final":
            with self._lock:
                # Drop stale finals from an already-closed or replaced Deepgram session
                ev_sid = evt.get("session_id")
                if ev_sid and (not self._session_id or ev_sid != self._session_id):
                    return
                self.metrics.final_events += 1
                self.metrics.last_final_ms = evt.get("elapsed_ms")
                is_goodbye = detect_session_goodbye(text)
                keep = (not self._ptt_active) and (not self._privacy_paused) and (not is_goodbye)
                if not keep:
                    self._state = self._standby_state_unlocked()
                else:
                    self._listen_started_at = now_perf
                    self._first_partial_recorded = False
                sess_id = self._session_id
                interruption_kind = classify_interruption_intent(text)
                payload = {
                    "text": text,
                    "raw_text": evt.get("raw_text", text),
                    "finalized_segments": evt.get("finalized_segments", [text]),
                    "speech_final": True,
                    "confidence": evt.get("confidence"),
                    "words": evt.get("words", []),
                    "provider": "deepgram_nova3",
                    "model": "nova-3",
                    "provider_metadata": evt.get("provider_metadata", {}),
                    "elapsed_ms": evt.get("elapsed_ms", 0.0),
                    "execution_class": classify_execution_class(text),
                    "is_cancellation": interruption_kind == "task_cancel",
                    "interruption_kind": interruption_kind,
                    "is_goodbye": is_goodbye,
                    "session_active": keep,
                    "session_id": ev_sid or sess_id,
                    "intent": self._classify_intent_dict(text),
                }
            self._emit("final_transcription", payload)
            if not keep:
                with self._lock:
                    self._end_session_unlocked(reason="user_goodbye" if is_goodbye else "ptt_complete")

    def _end_session_unlocked(
        self,
        *,
        reason: str,
        events: list[dict[str, Any]] | None = None,
        clear_cooldown: bool = True,
    ) -> float:
        t_rearm = time.perf_counter()
        prev_sess = self._session_id
        self._session_id = None
        self._session_started_at = 0.0
        self._ptt_active = False
        self._executing = False
        self._executing_started_at = 0.0
        # Transition out of listening before clearing Deepgram flags so lock-free audio frames
        # can never slip into local Sherpa ASR during session teardown.
        self._set_state_unlocked(self._standby_state_unlocked())
        self._using_deepgram_session = False
        self._dg_fallback_active = False
        self.deepgram_asr.close_session(reason=reason, cancel=(reason in {"emergency_stop", "globally_muted"}), wait=False)
        self.asr.reset_stream()
        if clear_cooldown:
            self.kws.clear_cooldown()
        self.kws.reset()
        self._kws_was_gated = True
        # Refresh inference liveness upon returning to standby so long active turns never false-trip INFERENCE_STOPPED!
        if self.kws.is_loaded():
            self.liveness.record_inference_progress()
        self.metrics.sessions_completed += 1
        rearm_ms = round((time.perf_counter() - t_rearm) * 1000.0, 2)
        self._last_wake_rearm_ms = rearm_ms
        wake_ready = bool(
            self._state == "wake_listening"
            and self.cfg.wake_enabled
            and self.cfg.mic_enabled
            and not self._mic_muted
            and not self._privacy_paused
            and self.kws.is_loaded()
            and (not self._runtime_initialized or self._stream_open)
        )
        payload = {
            "reason": reason,
            "ended_session_id": prev_sess,
            "next_state": self._state,
            "rearm_ms": rearm_ms,
            "wake_ready": wake_ready,
            "mic_open": self._stream_open,
        }
        self._emit("session_ended", payload)
        _LOG.info(
            "session_ended boot=%s reason=%s ended=%s next=%s rearm_ms=%.2f wake_ready=%s",
            self._boot_id,
            reason,
            prev_sess,
            self._state,
            rearm_ms,
            wake_ready,
        )
        if wake_ready:
            self._emit("wake_ready", payload)
        if events is not None:
            events.append({"type": "session_ended", **payload})
        return rearm_ms

    def _begin_listening_unlocked(
        self,
        *,
        reason: str,
        include_pre_roll: bool,
        pre_roll_frames: int = 0,
    ) -> None:
        self._set_state_unlocked("listening")
        self._speech_energy_streak = 0
        now_perf = time.perf_counter()
        self._listen_started_at = now_perf
        if self._session_started_at <= 0.0:
            self._session_started_at = now_perf
        self._last_voice_activity_at = now_perf
        self._last_local_speech_mono = 0.0
        self._first_partial_recorded = False
        self._dg_fallback_active = False
        roll_chunks = (
            (list(self._pre_roll)[-pre_roll_frames:] if pre_roll_frames > 0 else list(self._pre_roll))
            if include_pre_roll
            else []
        )

        if self.deepgram_asr.is_enabled_and_configured():
            sid = self._session_id or f"sess-{self._active_turn_id}-{int(time.time())}"
            # Only reuse an active Deepgram WS if its session_id matches our current turn!
            if not (self.deepgram_asr.is_session_active() and self.deepgram_asr.active_session_id() == sid):
                opened = self.deepgram_asr.open_session(session_id=sid, reason=reason)
                self._using_deepgram_session = opened
            else:
                self._using_deepgram_session = True
            if self._using_deepgram_session:
                for chunk in roll_chunks:
                    self.deepgram_asr.feed_float32(chunk, sample_rate=SAMPLE_RATE)
                self._emit(
                    "listening",
                    {
                        "reason": reason,
                        "provider": "deepgram_nova3",
                        "model": "nova-3",
                        "endpointing_ms": self.cfg.endpointing_ms,
                        "silence_timeout_s": self.cfg.silence_timeout_s,
                    },
                )
                return

        self._using_deepgram_session = False
        self.asr.reset_stream()
        if roll_chunks:
            for chunk in roll_chunks:
                self.asr.feed_float32(chunk, sample_rate=SAMPLE_RATE)
        self._emit("listening", {"reason": reason, "provider": "local_sherpa", "silence_timeout_s": self.cfg.silence_timeout_s})

    def start_listening(self, reason: str = "push_to_talk") -> dict[str, Any]:
        with self._lock:
            if not self.cfg.mic_enabled or self._mic_muted:
                return {"ok": False, "reason": "mic_muted" if self._mic_muted else "mic_disabled"}
            is_ptt = reason == "push_to_talk"
            if is_ptt and not self._stream_open and self._runtime_initialized:
                # Allow explicit Push-to-Talk to wake the mic worker even when wake_enabled=False or privacy_paused!
                self._ptt_active = True
                self._capture_wakeup.set()
            elif self._runtime_initialized and not self._stream_open:
                return {"ok": False, "reason": "mic_unavailable"}
            self._generation_id += 1
            self._speaking = False
            self._speaking_mode = "normal"
            self._executing = False
            self._executing_started_at = 0.0
            self._kws_suppress_until = 0.0
            self.tts.cancel()
            self._active_turn_id += 1
            self._ptt_active = is_ptt
            if not self._session_id:
                self._session_id = f"sess-{self._active_turn_id}-{int(time.time())}"
                self._session_started_at = time.perf_counter()
                self._emit("session_started", {"reason": reason, "silence_timeout_s": self.cfg.silence_timeout_s})
            self._begin_listening_unlocked(reason=reason, include_pre_roll=False)
            return {
                "ok": True,
                "state": self._state,
                "turn_id": self._active_turn_id,
                "generation_id": self._generation_id,
                "session_id": self._session_id,
            }

    def stop_listening(self) -> dict[str, Any]:
        with self._lock:
            was_dg = self._using_deepgram_session
            closed_turn = self._active_turn_id
            fin = None
            if was_dg:
                # Exit listening & clear Deepgram flags atomically BEFORE releasing _lock
                # so lock-free audio frames cannot emit provider_session_closed or cold-load local ASR.
                self._set_state_unlocked(self._standby_state_unlocked())
                self._using_deepgram_session = False
                self._dg_fallback_active = False
            elif self._state == "listening":
                fin = self.asr.finalize()
        if was_dg:
            # Close Deepgram WS outside self._lock so audio/health/mute never stall during CloseStream join
            self.deepgram_asr.close_session(reason="stopped", cancel=False, wait=True)
        with self._lock:
            if self._active_turn_id != closed_turn:
                return {"ok": True, "final": "", "state": self._state}
            events: list[dict[str, Any]] = []
            if fin and fin.text:
                self._handle_final_asr(fin, events, keep_session=False)
            if was_dg or self._session_id is not None or self._state == "listening":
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
        # Never swallow short 1–2 word user commands like "Play" or "Open Spotify" as self-echo!
        if len(cand_words) < 3:
            return False
        if len(cand_words) > len(ref_words) + 1:
            return False
        ref_set = set(ref_words)
        overlap = sum(1 for w in cand_words if w in ref_set) / len(cand_words)
        return overlap >= 0.75

    def _strip_self_echo_prefix(self, text: str, now_perf: float) -> str:
        """Strip a leaked leading echo tail of Friday's interrupted TTS from a genuine user barge-in utterance."""
        ref = self._speaking_text if self._speaking else (
            self._recent_spoken_text if now_perf <= self._recent_spoken_until else ""
        )
        if not ref or not text:
            return text
        ref_words = self._norm_echo_words(ref)
        if len(ref_words) < 3:
            return text
        raw_tokens = re.findall(r"\S+", text.strip())
        if len(raw_tokens) <= 3:
            return text
        norm_tokens = [re.sub(r"[^a-z0-9]", "", tok.lower()) for tok in raw_tokens]
        # Check if the first 3..N tokens match any contiguous slice of Friday's recently spoken words
        max_prefix = min(len(norm_tokens) - 1, len(ref_words))
        matched_len = 0
        for plen in range(max_prefix, 2, -1):
            head = norm_tokens[:plen]
            if not all(head):
                continue
            for start_i in range(0, len(ref_words) - plen + 1):
                if ref_words[start_i : start_i + plen] == head:
                    matched_len = plen
                    break
            if matched_len:
                break
        if matched_len >= 3:
            remainder = " ".join(raw_tokens[matched_len:]).lstrip(",.:;—–- ").strip()
            if remainder:
                return remainder
        return text

    def _full_duplex_mode(self) -> str:
        if self.cfg.barge_in_enabled and self.cfg.mic_enabled and not self._mic_muted:
            return "full_duplex"
        return "degraded_half_duplex"

    def set_speaking(
        self,
        speaking: bool,
        mode: str = "normal",
        spoken_text: str = "",
        keep_listening: bool | None = None,
        response_id: str = "",
        audio_active: bool | None = None,
        client_seq: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            now_perf = time.perf_counter()
            if client_seq is not None:
                if bool(speaking) and client_seq < self._client_control_seq:
                    # Drop stale out-of-order speaking=True that arrived after a newer speaking=False/rearm/stop!
                    return {
                        "ok": True,
                        "ignored_stale": True,
                        "speaking": self._speaking,
                        "mode": self._speaking_mode,
                        "state": self._state,
                        "session_id": self._session_id,
                        "full_duplex_mode": self._full_duplex_mode(),
                    }
                if client_seq > self._client_control_seq:
                    self._client_control_seq = client_seq
            was_speaking = self._speaking
            self._speaking = bool(speaking)
            norm_mode = mode if (speaking and mode in ("wake_ack", "short_ack")) else "normal"
            self._speaking_mode = norm_mode
            self._barge_in_streak = 0
            self._barge_in_onset_mono = 0.0
            self._last_voice_activity_at = now_perf
            if self._speaking:
                self._speaking_started_at = now_perf
                self._speaking_text = (spoken_text or "").strip()
                if response_id:
                    self._speaking_response_id = response_id.strip()
                if audio_active is not None:
                    self._tts_audio_active = bool(audio_active)
                else:
                    self._tts_audio_active = True
                self._tts_echo_rms = 0.0
                self._tts_echo_samples = 0
                self.vad.reset()
                # Keep KWS barge-in alive throughout TTS unless Friday's spoken text contains her own name!
                if "friday" in self._speaking_text.lower():
                    est_s = max(1.2, min(4.5, len(self._speaking_text) / 14.0 + 0.6))
                    self._kws_suppress_until = now_perf + est_s
                else:
                    self._kws_suppress_until = now_perf + 0.22
                if self._speaking_mode in ("wake_ack", "short_ack"):
                    if self._session_id:
                        self._listen_started_at = now_perf
                        self._set_state_unlocked("listening")
                    else:
                        self._set_state_unlocked("speaking")
                else:
                    # Close leftover Deepgram WS during normal TTS so idle provider timeouts never disrupt speech!
                    if self._using_deepgram_session:
                        self._using_deepgram_session = False
                        self._dg_fallback_active = False
                        self.deepgram_asr.close_session(reason="speaking_started", cancel=False, wait=False)
                    self._set_state_unlocked("speaking")
                self._emit(
                    "speaking",
                    {
                        "mode": self._speaking_mode,
                        "full_duplex_mode": self._full_duplex_mode(),
                        "listening_active": self._speaking_mode in ("wake_ack", "short_ack"),
                    },
                )
                _LOG.info(
                    "set_speaking boot=%s speaking=True mode=%s audio_active=%s state=%s session=%s",
                    self._boot_id,
                    self._speaking_mode,
                    self._tts_audio_active,
                    self._state,
                    self._session_id,
                )
            else:
                if self._speaking_text:
                    self._recent_spoken_text = self._speaking_text
                    self._recent_spoken_until = now_perf + 1.4
                self._speaking_text = ""
                self._speaking_response_id = ""
                self._tts_audio_active = False
                # Preserve an already-active barge-in/wake listening session if a delayed speaking=False arrives!
                if self._state == "listening" and not was_speaking and self._session_id:
                    return {
                        "ok": True,
                        "preserved_listening": True,
                        "speaking": False,
                        "mode": self._speaking_mode,
                        "state": self._state,
                        "session_id": self._session_id,
                        "rearm_ms": self._last_wake_rearm_ms,
                        "full_duplex_mode": self._full_duplex_mode(),
                    }
                self._kws_suppress_until = now_perf + 0.18  # brief 180ms speaker tail decay (was 400ms)
                # Explicit keep_listening=True required for follow-up; default None -> immediate standby wake readiness!
                wants_followup = keep_listening is True
                can_listen = (
                    self.cfg.mic_enabled
                    and not self._mic_muted
                    and not (self._privacy_paused and not self._ptt_active)
                    and (not self._runtime_initialized or self._stream_open)
                )
                if wants_followup and can_listen:
                    self.kws.reset()
                    self._ptt_active = False
                    if not self._session_id:
                        self._active_turn_id += 1
                        self._session_id = f"sess-{self._active_turn_id}-{int(time.time())}"
                        self._session_started_at = now_perf
                        self._emit(
                            "session_started",
                            {"reason": "post_tts_followup", "silence_timeout_s": self.cfg.silence_timeout_s},
                        )
                    self._begin_listening_unlocked(reason="post_tts_followup", include_pre_roll=False)
                else:
                    rearm_ms = self._end_session_unlocked(reason="speaking_done", clear_cooldown=True)
                    self._emit("idle", {"reason": "speaking_done", "rearm_ms": rearm_ms})
                _LOG.info(
                    "set_speaking boot=%s speaking=False keep_listening=%s state=%s session=%s",
                    self._boot_id,
                    wants_followup,
                    self._state,
                    self._session_id,
                )
            return {
                "ok": True,
                "speaking": self._speaking,
                "mode": self._speaking_mode,
                "state": self._state,
                "session_id": self._session_id,
                "rearm_ms": self._last_wake_rearm_ms,
                "full_duplex_mode": self._full_duplex_mode(),
            }

    def rearm_standby(self, reason: str = "task_handoff", client_seq: int | None = None) -> dict[str, Any]:
        """Idempotently restore immediate wake-listening readiness without reopening a healthy mic or reloading KWS."""
        with self._lock:
            if client_seq is not None and client_seq > self._client_control_seq:
                self._client_control_seq = client_seq
            self._speaking = False
            self._speaking_mode = "normal"
            self._speaking_text = ""
            self._speaking_response_id = ""
            self._tts_audio_active = False
            self._tts_echo_rms = 0.0
            self._tts_echo_samples = 0
            self._barge_in_streak = 0
            self._barge_in_onset_mono = 0.0
            self._kws_suppress_until = 0.0
            self._executing = False
            self._executing_started_at = 0.0
            self.tts.cancel()
            rearm_ms = self._end_session_unlocked(reason=reason or "task_handoff", clear_cooldown=True)
            if self._need_mic_open() and not self._stream_open:
                self._capture_wakeup.set()
            now_mono = time.monotonic()
            frame_age_ms = round((now_mono - self._last_frame_mono) * 1000.0, 1) if self._last_frame_mono > 0 else None
            frames_arriving = bool(self._stream_open and frame_age_ms is not None and frame_age_ms < 2500.0)
            wake_ready = bool(
                self._state == "wake_listening"
                and self.cfg.wake_enabled
                and self.cfg.mic_enabled
                and not self._mic_muted
                and not self._privacy_paused
                and self.kws.is_loaded()
                and (not self._runtime_initialized or (self._stream_open and frames_arriving))
            )
            return {
                "ok": True,
                "state": self._state,
                "wake_ready": wake_ready,
                "mic_open": self._stream_open,
                "frames_arriving": frames_arriving,
                "kws_loaded": self.kws.is_loaded(),
                "session_id": self._session_id,
                "generation_id": self._generation_id,
                "rearm_ms": rearm_ms,
            }

    def set_executing(self, executing: bool, client_seq: int | None = None) -> dict[str, Any]:
        with self._lock:
            if client_seq is not None:
                if bool(executing) and client_seq < self._client_control_seq:
                    return {"ok": True, "ignored_stale": True, "executing": self._executing, "state": self._state}
                if client_seq > self._client_control_seq:
                    self._client_control_seq = client_seq
            self._executing = bool(executing)
            if self._executing:
                now_perf = time.perf_counter()
                self._executing_started_at = now_perf
                self._last_voice_activity_at = now_perf
            else:
                self._executing_started_at = 0.0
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
                self.deepgram_asr.close_session(reason="privacy_pause", cancel=True, wait=False)
                self._using_deepgram_session = False
                self.asr.reset_stream()
                self.kws.reset()
                self._pre_roll.clear()
                self._session_id = None
                self._state = "globally_muted" if self._mic_muted else "game_mode_paused"
                self.recovery.reset_for_policy_pause()
                self._capture_wakeup.set()
                if changed:
                    self._emit("privacy_paused", {"reason": new_reason or "gaming"})
            elif not new_paused and self._state in ("game_mode_paused", "mic_unavailable", "idle"):
                self._set_state_unlocked(self._standby_state_unlocked())
                self._capture_wakeup.set()
                if changed:
                    self._emit("privacy_resumed", {"next_state": self._state})
            return {
                "ok": True,
                "privacy_paused": self._privacy_paused,
                "privacy_pause_reason": self._privacy_pause_reason,
                "state": self._state,
            }

    def _drain_frame_queue(self) -> None:
        while True:
            try:
                self._frame_queue.get_nowait()
            except queue.Empty:
                break

    def set_muted(self, muted: bool) -> dict[str, Any]:
        with self._lock:
            new_muted = bool(muted)
            changed = new_muted != self._mic_muted
            self._mic_muted = new_muted
            self.kws.mic_enabled = self.cfg.mic_enabled and not self._mic_muted
            self._drain_frame_queue()
            if new_muted:
                self._speaking = False
                self._executing = False
                self._ptt_active = False
                self._session_id = None
                self.tts.cancel()
                self.deepgram_asr.close_session(reason="globally_muted", cancel=True, wait=False)
                self._using_deepgram_session = False
                self.asr.reset_stream()
                self.kws.reset()
                self._pre_roll.clear()
                self._state = "globally_muted"
                self.recovery.reset_for_policy_pause()
                self._capture_wakeup.set()
                if changed:
                    self._emit("globally_muted", {"muted": True})
            else:
                # Full clean resume on unmute: clear stale errors/cooldowns & reset recovery state
                self._last_mic_error = None
                self._last_failure_reason = None
                self.kws.clear_cooldown()
                self.kws.reset()
                self.asr.reset_stream()
                self._pre_roll.clear()
                self.recovery.reset_for_policy_pause()
                if self._state in ("globally_muted", "mic_unavailable", "idle"):
                    self._state = self._standby_state_unlocked()
                self._capture_wakeup.set()
                if changed:
                    self._emit("globally_muted", {"muted": False, "next_state": self._state})
            return {"ok": True, "mic_muted": self._mic_muted, "state": self._state, "mic_open": self._stream_open}

    def emergency_stop(self) -> dict[str, Any]:
        with self._lock:
            self._generation_id += 1
            self._client_control_seq += 1
            self._active_turn_id += 1
            self._speaking = False
            self._speaking_mode = "normal"
            self._speaking_text = ""
            self._speaking_response_id = ""
            self._tts_audio_active = False
            self._tts_echo_rms = 0.0
            self._tts_echo_samples = 0
            self._barge_in_streak = 0
            self._barge_in_onset_mono = 0.0
            self._recent_spoken_text = ""
            self._recent_spoken_until = 0.0
            self._kws_suppress_until = 0.0
            self._executing = False
            self._executing_started_at = 0.0
            self._ptt_active = False
            self._session_id = None
            self._session_started_at = 0.0
            self.tts.cancel()
            self.deepgram_asr.close_session(reason="emergency_stop", cancel=True, wait=False)
            self._using_deepgram_session = False
            self._dg_fallback_active = False
            self.asr.reset_stream()
            # Immediately restore wake-word & clap readiness after Stop (zero cooldown trap!)
            self.kws.clear_cooldown()
            self.kws.reset()
            self._kws_was_gated = True
            if self.kws.is_loaded():
                self.liveness.record_inference_progress()
            self.clap_detector.reset(clear_cooldown=True)
            self._pre_roll.clear()
            self._drain_frame_queue()
            self._set_state_unlocked(self._standby_state_unlocked())
            if self._need_mic_open() and not self._stream_open:
                self._capture_wakeup.set()
            wake_ready = bool(
                self.cfg.wake_enabled
                and self.cfg.mic_enabled
                and not self._mic_muted
                and not self._privacy_paused
                and self.kws.is_loaded()
            )
            self._emit(
                "stopped",
                {
                    "reason": "emergency_stop",
                    "next_state": self._state,
                    "mic_open": self._stream_open,
                    "wake_ready": wake_ready,
                },
            )
            return {
                "ok": True,
                "state": self._state,
                "generation_id": self._generation_id,
                "mic_open": self._stream_open,
                "wake_ready": wake_ready,
            }

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "wake_enabled" in patch:
                self.cfg.wake_enabled = bool(patch["wake_enabled"])
            if "clap_enabled" in patch:
                self.cfg.clap_enabled = bool(patch["clap_enabled"])
            if "clap_mode" in patch and str(patch["clap_mode"]).strip().lower() in ("double", "single", "either"):
                self.cfg.clap_mode = str(patch["clap_mode"]).strip().lower()
                self.clap_detector.configure(mode=self.cfg.clap_mode)
            if "clap_sensitivity" in patch and patch["clap_sensitivity"] is not None:
                self.cfg.clap_sensitivity = max(0.1, min(1.0, float(patch["clap_sensitivity"])))
                self.clap_detector.configure(sensitivity=self.cfg.clap_sensitivity)
            if "mic_enabled" in patch:
                self.cfg.mic_enabled = bool(patch["mic_enabled"])
                if not self.cfg.mic_enabled:
                    self._pre_roll.clear()
                    self.deepgram_asr.close_session(reason="mic_disabled", cancel=True, wait=False)
                    self._using_deepgram_session = False
                    self._session_id = None
                    if self._state == "listening":
                        self._set_state_unlocked(self._standby_state_unlocked())
            if "mic_muted" in patch:
                new_muted_cfg = bool(patch["mic_muted"])
                self._mic_muted = new_muted_cfg
                if new_muted_cfg:
                    self.deepgram_asr.close_session(reason="globally_muted", cancel=True, wait=False)
                    self._using_deepgram_session = False
                    self._session_id = None
                    self._speaking = False
                    self._set_state_unlocked("globally_muted")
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
                    self._preferred_device_missing = False
                    self._device_reopen_requested = True
                    self._capture_wakeup.set()
            if "barge_in_enabled" in patch:
                self.cfg.barge_in_enabled = bool(patch["barge_in_enabled"])
            if "voice_id" in patch and str(patch["voice_id"]).strip():
                self.cfg.voice_id = str(patch["voice_id"]).strip()
                self.tts.default_voice = self.cfg.voice_id
            if "voice_rate" in patch:
                self.cfg.voice_rate = max(0.75, min(1.5, float(patch["voice_rate"])))
            if "endpointing_ms" in patch and patch["endpointing_ms"] is not None:
                self.cfg.endpointing_ms = max(150, min(2000, int(patch["endpointing_ms"])))
                self.deepgram_asr.configure(endpointing_ms=self.cfg.endpointing_ms)
            if any(k in patch for k in ("keyterms", "app_names", "aliases", "aoi_base_url", "aoi_token")):
                self.deepgram_asr.configure(
                    keyterms=patch.get("keyterms") if isinstance(patch.get("keyterms"), list) else None,
                    app_names=patch.get("app_names") if isinstance(patch.get("app_names"), list) else None,
                    aliases=patch.get("aliases") if isinstance(patch.get("aliases"), list) else None,
                    aoi_base_url=str(patch["aoi_base_url"]) if "aoi_base_url" in patch else None,
                    aoi_token=str(patch["aoi_token"]) if "aoi_token" in patch else None,
                )
            if "aoi_base_url" in patch or "aoi_token" in patch:
                self.tts.configure_aoi(
                    base_url=str(patch["aoi_base_url"]) if "aoi_base_url" in patch else None,
                    token=str(patch["aoi_token"]) if "aoi_token" in patch else None,
                )
            if "deepgram_voice" in patch or "voice_provider" in patch:
                try:
                    from deepgram_voice import set_runtime_voice_provider

                    st = set_runtime_voice_provider(
                        voice_provider=str(patch["voice_provider"]) if patch.get("voice_provider") else None,
                        deepgram_voice=str(patch["deepgram_voice"]) if patch.get("deepgram_voice") else None,
                        endpointing_ms=self.cfg.endpointing_ms,
                    )
                    if st["voice_provider"] == "deepgram":
                        self.cfg.voice_id = st["deepgram_tts_voice_id"]
                        self.tts.default_voice = self.cfg.voice_id
                except Exception:
                    pass

            self.kws.reconfigure(
                phrases=default_wake_phrases(self.cfg.wake_phrase),
                sensitivity=self.cfg.sensitivity,
                cooldown_ms=self.cfg.cooldown_ms,
                enabled=self.cfg.wake_enabled,
                mic_enabled=self.cfg.mic_enabled and not self._mic_muted,
            )
            if self._state in ("idle", "wake_listening", "globally_muted"):
                self._state = self._standby_state_unlocked()
            self._capture_wakeup.set()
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

        # KWS (+ optional ASR on remainder) using an isolated stream so live mic frames never collide!
        hit, hit_offset_ms = self.kws.evaluate_clip_isolated(samples, sample_rate=SAMPLE_RATE, chunk_samples=step)
        if hit and hit.matched:
            wake_hit = {
                "phrase": hit.phrase,
                "confidence": hit.confidence,
                "audio_offset_ms": hit_offset_ms,
                "proc_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
            if mode != "wake_only":
                self.asr.reset_stream()
                rem_start = int(round((hit_offset_ms or 0.0) * SAMPLE_RATE / 1000.0))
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

    def run_local_wake_diagnostic_test(self, duration_s: float = 2.5) -> dict[str, Any]:
        """User-triggered, RAM-only local wake runtime test observing live mic frames without disk retention."""
        dur = max(0.3, min(5.0, float(duration_s)))
        start_frames = self._frames_received
        start_wakes = self.metrics.wake_hits
        start_clips = self._clipping_count
        start_diag_len = len(self._diag_samples)
        t0 = time.perf_counter()
        while (time.perf_counter() - t0) < dur and not self._stop_event.is_set():
            time.sleep(0.05)

        elapsed_s = round(time.perf_counter() - t0, 2)
        frames_observed = max(0, self._frames_received - start_frames)
        wakes_observed = max(0, self.metrics.wake_hits - start_wakes)
        clipping_delta = max(0, self._clipping_count - start_clips)
        recent = list(self._diag_samples)
        if frames_observed > 0 and recent:
            tail = recent[-min(len(recent), max(1, frames_observed)) :]
            avg_rms_db = round(sum(x[0] for x in tail) / len(tail), 1)
            peak_db = round(max(x[1] for x in tail), 1)
        elif start_diag_len > 0 and recent:
            avg_rms_db = recent[-1][0]
            peak_db = recent[-1][1]
        else:
            avg_rms_db = -96.0
            peak_db = -96.0

        h = self.health_dict()
        if not h["mic_connected"]:
            verdict = "mic_disconnected"
            guidance = "Microphone stream is closed. Check policy pause, mute, or selected device."
        elif frames_observed == 0:
            verdict = "no_audio_frames"
            guidance = "Stream is open but zero audio frames arrived. Check Windows mic privacy or virtual mixer."
        elif not h["wake_model_initialized"]:
            verdict = "kws_model_missing"
            guidance = "Sherpa-ONNX KWS model is not loaded."
        elif wakes_observed > 0:
            verdict = "wake_triggered"
            guidance = f"Heard '{self.cfg.wake_phrase}' clearly and triggered wake activation."
        elif peak_db < -48.0:
            verdict = "signal_too_quiet"
            guidance = "Frames arrived, but signal stayed very quiet (<-48 dB). Check mic gain or input routing."
        else:
            verdict = "operational_no_wake_spoken"
            guidance = "Audio frames and wake model are healthy; say 'Hey Friday' during the test window to verify spotting."

        return {
            "ok": True,
            "duration_s": elapsed_s,
            "runtime_initialized": h["runtime_initialized"],
            "mic_connected": h["mic_connected"],
            "audio_frames_arriving": frames_observed > 0 or h["audio_frames_arriving"],
            "frames_observed": frames_observed,
            "wake_model_initialized": h["wake_model_initialized"],
            "wake_detection_operational": h["wake_detection_operational"],
            "wake_detected_during_test": wakes_observed > 0,
            "wake_phrase": self.cfg.wake_phrase,
            "device_name": self._device_name,
            "sample_rate": self._capture_rate,
            "capture_channels": self._capture_channels,
            "active_channels": list(self._active_channels),
            "avg_rms_db": avg_rms_db,
            "peak_db": peak_db,
            "clipping_delta": clipping_delta,
            "verdict": verdict,
            "guidance": guidance,
            "audio_retained": False,
        }

    def health_dict(self) -> dict[str, Any]:
        kws_st = self.kws.status().to_dict()
        asr_st = self.asr.status()
        dg_st = self.deepgram_asr.status()
        tts_st = self.tts.status()
        now_mono = time.monotonic()
        cached_pstat = self._provider_status_cache
        if cached_pstat is not None and (now_mono - cached_pstat[0]) < 5.0:
            pstat = cached_pstat[1]
        else:
            try:
                from deepgram_voice import get_voice_provider_status

                pstat = get_voice_provider_status()
            except Exception:
                pstat = {
                    "voice_provider": "deepgram",
                    "stt_provider": "deepgram_nova3",
                    "tts_provider": "deepgram_jess",
                    "gemini_voice_status": "disabled_temporarily",
                }
            self._provider_status_cache = (now_mono, pstat)
        frame_age_ms = round((now_mono - self._last_frame_mono) * 1000.0, 1) if self._last_frame_mono > 0 else None
        need_mic = self._need_mic_open()
        wake_expected = bool(
            need_mic
            and self.cfg.wake_enabled
            and not self._privacy_paused
            and self._state in ("idle", "wake_listening")
            and not self._speaking
        )
        live_threads_running = bool(
            (self._mic_thread and self._mic_thread.is_alive())
            or (self._inference_thread and self._inference_thread.is_alive())
        )
        live_snap = self.liveness.snapshot(
            now_mono=now_mono,
            need_mic_open=need_mic,
            wake_expected=wake_expected,
            stream_open=self._stream_open,
            capture_thread_alive=bool(self._mic_thread and self._mic_thread.is_alive()) if live_threads_running else self._stream_open,
            inference_thread_alive=bool(self._inference_thread and self._inference_thread.is_alive()) if live_threads_running else self._stream_open,
            kws_loaded=bool(kws_st.get("loaded")),
            kws_error=kws_st.get("error"),
            rms_db=self.metrics.last_rms_db,
        )
        rec_st = self.recovery.status_dict(now_mono=now_mono)
        frames_arriving = bool(
            self._stream_open
            and (self._frames_received > 0 or live_snap.frame_seq > 0)
            and frame_age_ms is not None
            and frame_age_ms < 2500.0
        )
        wake_model_init = bool(kws_st.get("loaded") and kws_st.get("model_ready"))
        wake_inference_active = bool(
            wake_model_init
            and not kws_st.get("error")
            and frames_arriving
            and rec_st["recovery_state"] == RecoveryState.HEALTHY
            and (
                live_snap.time_without_inference_ms is None
                or live_snap.time_without_inference_ms < 35000.0
            )
        )
        policy_reason = self._policy_reason_unlocked()
        wake_operational = bool(
            self._runtime_initialized
            and self._stream_open
            and frames_arriving
            and wake_model_init
            and wake_inference_active
            and rec_st["recovery_state"] == RecoveryState.HEALTHY
            and self.cfg.wake_enabled
            and self.cfg.mic_enabled
            and not self._mic_muted
            and not self._privacy_paused
            and self._state in ("wake_listening", "listening", "wake_detected", "speaking")
        )
        return {
            "ok": True,
            "daemon_version": DAEMON_PROTOCOL_VERSION,
            "daemon_boot_id": self._boot_id,
            "generation_id": self._generation_id,
            "voice_provider": pstat["voice_provider"],
            "stt_provider": pstat["stt_provider"],
            "tts_provider": pstat["tts_provider"],
            "gemini_voice_status": pstat["gemini_voice_status"],
            "deepgram_connected": bool(dg_st.get("connected")),
            "deepgram_connecting": bool(dg_st.get("connecting")),
            "state": self._state,
            "runtime_initialized": self._runtime_initialized,
            "mic_connected": self._stream_open,
            "audio_frames_arriving": frames_arriving,
            "frames_received": self._frames_received,
            "last_frame_age_ms": frame_age_ms,
            "last_processed_age_ms": live_snap.time_without_processed_ms,
            "last_inference_age_ms": live_snap.time_without_inference_ms,
            "frame_seq": live_snap.frame_seq,
            "processed_seq": live_snap.processed_seq,
            "inference_seq": live_snap.inference_seq,
            "capture_thread_state": live_snap.capture_thread_state,
            "inference_thread_state": live_snap.inference_thread_state,
            "device_state": live_snap.device_state,
            "audio_condition": live_snap.condition,
            "buffer_occupancy": live_snap.buffer_occupancy,
            "buffer_capacity": live_snap.buffer_capacity,
            "dropped_frames": live_snap.dropped_frames,
            "buffer_overruns": live_snap.buffer_overruns,
            "stream_errors": live_snap.stream_errors,
            "processing_latency_ms": round(live_snap.processing_latency_ms, 2),
            "preferred_device_missing": self._preferred_device_missing,
            "last_wake_rearm_ms": self._last_wake_rearm_ms,
            "wake_ready_verified": bool(
                wake_operational and self._state == "wake_listening" and not self._session_id
            ),
            "recovery_state": rec_st["recovery_state"],
            "target_subsystem": rec_st["target_subsystem"],
            "failure_diagnosis": rec_st["failure_diagnosis"],
            "recovery_attempts": rec_st["recovery_attempts"],
            "next_retry_in_ms": rec_st["next_retry_in_ms"],
            "wake_model_initialized": wake_model_init,
            "wake_inference_active": wake_inference_active,
            "wake_detection_operational": wake_operational,
            "policy_reason": policy_reason,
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
            "capture_channels": self._capture_channels,
            "active_channels": list(self._active_channels),
            "rms_db": self.metrics.last_rms_db,
            "peak_db": self._last_peak_db,
            "noise_floor_db": _rms_to_db(self._noise_floor_rms),
            "clipping_count": self._clipping_count,
            "mic_error": self._last_mic_error,
            "last_failure_reason": self._last_failure_reason or self._last_mic_error,
            "last_wake_event": self._last_wake_event,
            "recovery_events": list(self._recovery_events),
            "liveness": live_snap.to_dict(),
            "recovery": rec_st,
            "config": {
                "wake_enabled": self.cfg.wake_enabled,
                "clap_enabled": self.cfg.clap_enabled,
                "clap_mode": self.cfg.clap_mode,
                "clap_sensitivity": self.cfg.clap_sensitivity,
                "mic_enabled": self.cfg.mic_enabled,
                "wake_phrase": self.cfg.wake_phrase,
                "sensitivity": self.cfg.sensitivity,
                "cooldown_ms": self.cfg.cooldown_ms,
                "silence_timeout_s": self.cfg.silence_timeout_s,
                "mic_device": self.cfg.mic_device,
                "barge_in_enabled": self.cfg.barge_in_enabled,
                "voice_id": self.cfg.voice_id,
                "voice_rate": self.cfg.voice_rate,
                "endpointing_ms": self.cfg.endpointing_ms,
            },
            "kws": kws_st,
            "vad": self.vad.status(),
            "asr": asr_st,
            "deepgram_asr": dg_st,
            "tts": tts_st,
            "provider_status": pstat,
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
                "kws_frames_decoded": self._kws_frames_decoded,
                "kws_frames_skipped": self._kws_frames_skipped,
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
                "daemon_version": h["daemon_version"],
                "daemon_boot_id": h["daemon_boot_id"],
                "generation_id": h["generation_id"],
                "voice_provider": h["voice_provider"],
                "stt_provider": h["stt_provider"],
                "tts_provider": h["tts_provider"],
                "gemini_voice_status": h["gemini_voice_status"],
                "deepgram_connected": h["deepgram_connected"],
                "state": h["state"],
                "runtime_initialized": h["runtime_initialized"],
                "mic_connected": h["mic_connected"],
                "audio_frames_arriving": h["audio_frames_arriving"],
                "wake_model_initialized": h["wake_model_initialized"],
                "wake_inference_active": h["wake_inference_active"],
                "wake_detection_operational": h["wake_detection_operational"],
                "recovery_state": h["recovery_state"],
                "target_subsystem": h["target_subsystem"],
                "failure_diagnosis": h["failure_diagnosis"],
                "recovery_attempts": h["recovery_attempts"],
                "next_retry_in_ms": h["next_retry_in_ms"],
                "audio_condition": h["audio_condition"],
                "capture_thread_state": h["capture_thread_state"],
                "inference_thread_state": h["inference_thread_state"],
                "device_state": h["device_state"],
                "frame_seq": h["frame_seq"],
                "processed_seq": h["processed_seq"],
                "inference_seq": h["inference_seq"],
                "last_frame_age_ms": h["last_frame_age_ms"],
                "last_processed_age_ms": h["last_processed_age_ms"],
                "last_inference_age_ms": h["last_inference_age_ms"],
                "buffer_occupancy": h["buffer_occupancy"],
                "dropped_frames": h["dropped_frames"],
                "buffer_overruns": h["buffer_overruns"],
                "processing_latency_ms": h["processing_latency_ms"],
                "preferred_device_missing": h["preferred_device_missing"],
                "policy_reason": h["policy_reason"],
                "mic_open": h["mic_open"],
                "mic_muted": h["mic_muted"],
                "privacy_paused": h["privacy_paused"],
                "privacy_pause_reason": h["privacy_pause_reason"],
                "kws_ready": h["kws"]["model_ready"],
                "asr_ready": bool(h["deepgram_asr"]["configured"] or h["asr"]["model_ready"]),
                "tts_primary": h["tts"]["primary"],
                "wake_enabled": h["config"]["wake_enabled"],
                "mic_enabled": h["config"]["mic_enabled"],
                "device_name": h["device_name"],
                "sample_rate": h["sample_rate"],
                "capture_channels": h["capture_channels"],
                "active_channels": h["active_channels"],
                "rms_db": h["rms_db"],
                "peak_db": h["peak_db"],
                "clipping_count": h["clipping_count"],
                "full_duplex_mode": h["full_duplex_mode"],
                "last_failure_reason": h["last_failure_reason"],
            }
        )

    async def status(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        return JSONResponse(daemon.health_dict())

    async def devices(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        devs = await asyncio.to_thread(daemon.list_input_devices)
        return JSONResponse({"ok": True, "devices": devs})

    async def config_update(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        out = await asyncio.to_thread(daemon.update_config, body if isinstance(body, dict) else {})
        return JSONResponse(out)

    async def start_listen(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json() if req.headers.get("content-length") not in (None, "0") else {}
        reason = str(body.get("reason", "push_to_talk")) if isinstance(body, dict) else "push_to_talk"
        out = await asyncio.to_thread(daemon.start_listening, reason=reason)
        return JSONResponse(out)

    async def stop_listen(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        out = await asyncio.to_thread(daemon.stop_listening)
        return JSONResponse(out)

    async def rearm(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json() if req.headers.get("content-length") not in (None, "0") else {}
        reason = str(body.get("reason", "task_handoff")) if isinstance(body, dict) else "task_handoff"
        raw_seq = body.get("client_seq") if isinstance(body, dict) else None
        client_seq = int(raw_seq) if isinstance(raw_seq, (int, float)) else None
        out = await asyncio.to_thread(daemon.rearm_standby, reason=reason, client_seq=client_seq)
        return JSONResponse(out)

    async def speaking(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        raw_keep = body.get("keep_listening", None)
        keep_listening = None if raw_keep is None else bool(raw_keep)
        raw_audio = body.get("audio_active", None)
        audio_active = None if raw_audio is None else bool(raw_audio)
        raw_seq = body.get("client_seq", None)
        client_seq = int(raw_seq) if isinstance(raw_seq, (int, float)) else None
        out = await asyncio.to_thread(
            daemon.set_speaking,
            bool(body.get("speaking", False)),
            str(body.get("mode", "normal")),
            str(body.get("spoken_text", "")),
            keep_listening,
            str(body.get("response_id", "")),
            audio_active,
            client_seq,
        )
        return JSONResponse(out)

    async def executing(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        raw_seq = body.get("client_seq", None)
        client_seq = int(raw_seq) if isinstance(raw_seq, (int, float)) else None
        out = await asyncio.to_thread(daemon.set_executing, bool(body.get("executing", False)), client_seq)
        return JSONResponse(out)

    async def privacy_pause(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        out = await asyncio.to_thread(
            daemon.set_privacy_pause,
            bool(body.get("paused", False)),
            str(body.get("reason", "")),
        )
        return JSONResponse(out)

    async def mute_toggle(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        out = await asyncio.to_thread(daemon.set_muted, bool(body.get("muted", False)))
        return JSONResponse(out)

    async def emergency_stop(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        out = await asyncio.to_thread(daemon.emergency_stop)
        return JSONResponse(out)

    async def diagnostic_test(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json() if req.headers.get("content-length") not in (None, "0") else {}
        dur = float(body.get("duration_s", 2.5)) if isinstance(body, dict) else 2.5
        out = await asyncio.to_thread(daemon.run_local_wake_diagnostic_test, dur)
        return JSONResponse(out)

    async def control_shutdown(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        return JSONResponse(daemon.request_shutdown())

    async def system_event(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json() if req.headers.get("content-length") not in (None, "0") else {}
        return JSONResponse(daemon.handle_system_event(body if isinstance(body, dict) else {}))

    async def control_recover(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json() if req.headers.get("content-length") not in (None, "0") else {}
        target = str(body.get("target", "auto")) if isinstance(body, dict) else "auto"
        reason = str(body.get("reason", "manual_trigger")) if isinstance(body, dict) else "manual_trigger"
        out = await asyncio.to_thread(daemon.trigger_recovery, target, reason)
        return JSONResponse(out)

    async def tts_synth(req: Request) -> Response:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        text = str(body.get("text", "")).strip()
        voice_id = str(body.get("voice_id") or daemon.cfg.voice_id)
        rate = float(body.get("rate", daemon.cfg.voice_rate))
        response_id = str(body.get("response_id") or "")
        res = await daemon.tts.synthesize(text, voice_id=voice_id, rate=rate, response_id=response_id)
        if not res.audio_bytes:
            return JSONResponse(
                {
                    "ok": False,
                    "engine": res.engine,
                    "provider": res.provider,
                    "voice_id": res.voice_id,
                    "model": res.model,
                    "fallback_used": False,
                    "error": res.error or f"{res.provider} voice service unavailable.",
                },
                status_code=503,
            )
        return Response(
            content=res.audio_bytes,
            media_type=res.media_type,
            headers={
                "X-TTS-Engine": res.engine,
                "X-Friday-Voice-Provider": res.provider,
                "X-Friday-Voice-Id": res.voice_id,
                "X-Friday-Voice-Model": res.model,
                "X-Friday-Voice-Request-Id": res.request_id,
                "X-Friday-Voice-Fallback": "none",
                "X-TTS-Elapsed-Ms": str(res.elapsed_ms),
                "X-TTS-Cached": "1" if res.cached else "0",
            },
        )

    async def tts_stream(req: Request) -> Response:
        if not _authorized(req):
            return _unauth()
        body = await req.json()
        text = str(body.get("text", "")).strip()
        voice_id = str(body.get("voice_id") or daemon.cfg.voice_id)
        response_id = str(body.get("response_id") or "")
        conversation_id = str(body.get("conversation_id") or "")
        client_id = str(body.get("client_id") or "desktop_daemon")
        intent_kind = str(body.get("intent_kind") or "answer")
        try:
            pcm_stream, meta = await daemon.tts.stream_pcm(
                text,
                voice_id=voice_id,
                response_id=response_id,
                conversation_id=conversation_id,
                client_id=client_id,
                intent_kind=intent_kind,
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=503)

        sr = meta.get("sample_rate", "24000")
        req_id = meta.get("request_id", "")

        async def _gen() -> AsyncIterator[bytes]:
            try:
                async for ch in pcm_stream:
                    if await req.is_disconnected():
                        await daemon.tts.cancel_async(request_id=req_id, response_id=response_id, reason="client_disconnected")
                        break
                    yield ch
            except asyncio.CancelledError:
                await daemon.tts.cancel_async(request_id=req_id, response_id=response_id, reason="stream_cancelled")
                raise

        return StreamingResponse(
            _gen(),
            media_type=f"audio/L16; rate={sr}; channels=1",
            headers={
                "Cache-Control": "no-store",
                "X-Friday-Voice-Provider": meta.get("provider", "deepgram"),
                "X-Friday-Voice-Engine": meta.get("engine", "deepgram_jess"),
                "X-Friday-Voice-Id": meta.get("voice_id", "deepgram:jess"),
                "X-Friday-Voice-Name": meta.get("voice_name", "Jess"),
                "X-Friday-Voice-Model": meta.get("model", "flux-jess-en"),
                "X-Friday-Voice-Sample-Rate": sr,
                "X-Friday-Voice-Cached": meta.get("cached", "0"),
                "X-Friday-Voice-Request-Id": req_id,
                "X-Friday-Voice-TTFA-Ms": meta.get("ttfa_ms", "0"),
                "X-Friday-Voice-Fallback": "none",
            },
        )

    async def cancel_tts(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        body = await req.json() if req.headers.get("content-length") not in (None, "0") else {}
        res = await daemon.tts.cancel_async(
            request_id=str(body.get("request_id") or "") if isinstance(body, dict) else "",
            response_id=str(body.get("response_id") or "") if isinstance(body, dict) else "",
            reason=str(body.get("reason") or "user_stopped") if isinstance(body, dict) else "user_stopped",
            played_audio_duration_ms=body.get("played_audio_duration_ms") if isinstance(body, dict) else None,
        )
        return JSONResponse(res)

    async def usage_summary(req: Request) -> JSONResponse:
        if not _authorized(req):
            return _unauth()
        from voice_engine import get_voice_diagnostics

        return JSONResponse(get_voice_diagnostics())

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
                h = daemon.health_dict()
                init = json.dumps(
                    {
                        "type": "connected",
                        "daemon_boot_id": h["daemon_boot_id"],
                        "generation_id": h["generation_id"],
                        "state": h["state"],
                        "session_id": h["session_id"],
                        "mic_open": h["mic_open"],
                        "audio_frames_arriving": h["audio_frames_arriving"],
                        "wake_detection_operational": h["wake_detection_operational"],
                        "recovery_state": h["recovery_state"],
                        "device": h["device_name"],
                        "mic_muted": h["mic_muted"],
                        "privacy_paused": h["privacy_paused"],
                    }
                )
                yield f"data: {init}\n\n"
                while True:
                    if await req.is_disconnected():
                        break
                    try:
                        evt = await asyncio.wait_for(q.get(), timeout=12.0)
                        yield f"data: {json.dumps(evt)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                daemon.unsubscribe(q)

        return StreamingResponse(gen(), media_type="text/event-stream")

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        _LOG.info(
            "daemon_lifespan_start pid=%d boot=%s version=%s",
            os.getpid(),
            daemon._boot_id,
            DAEMON_PROTOCOL_VERSION,
        )
        daemon.attach_loop(asyncio.get_running_loop())
        daemon._runtime_initialized = True
        if os.environ.get("FRIDAY_VOICE_DAEMON_NO_MIC", "").lower() not in ("1", "true", "yes"):
            # Phase 10: Preload lightweight 3.3M KWS model immediately; keep heavy local Zipformer ASR
            # lazy-loaded (on-demand fallback only) when Deepgram Nova-3 is the configured primary STT!
            def _preload() -> None:
                if daemon.cfg.wake_enabled:
                    daemon.kws.load()
                daemon.vad.load()
                if not daemon.deepgram_asr.is_enabled_and_configured():
                    daemon.asr.load()

            threading.Thread(target=_preload, daemon=True).start()
            daemon.start_mic_loop()
        try:
            yield
        finally:
            _LOG.info(
                "daemon_lifespan_stop pid=%d boot=%s shutdown_requested=%s",
                os.getpid(),
                daemon._boot_id,
                daemon._shutdown_requested,
            )
            daemon.stop_mic_loop()
            daemon.deepgram_asr.close_session(reason="shutdown", cancel=True, wait=False)
            daemon.tts.cancel()
            daemon.kws.close()
            daemon.asr.close()

    return Starlette(
        debug=False,
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/status", status, methods=["GET"]),
            Route("/usage", usage_summary, methods=["GET"]),
            Route("/devices", devices, methods=["GET"]),
            Route("/config", config_update, methods=["POST"]),
            Route("/control/start-listening", start_listen, methods=["POST"]),
            Route("/control/stop-listening", stop_listen, methods=["POST"]),
            Route("/control/rearm", rearm, methods=["POST"]),
            Route("/control/speaking", speaking, methods=["POST"]),
            Route("/control/executing", executing, methods=["POST"]),
            Route("/control/privacy-pause", privacy_pause, methods=["POST"]),
            Route("/control/mute", mute_toggle, methods=["POST"]),
            Route("/control/emergency-stop", emergency_stop, methods=["POST"]),
            Route("/control/cancel-tts", cancel_tts, methods=["POST"]),
            Route("/control/diagnostic-test", diagnostic_test, methods=["POST"]),
            Route("/control/system-event", system_event, methods=["POST"]),
            Route("/control/recover", control_recover, methods=["POST"]),
            Route("/control/shutdown", control_shutdown, methods=["POST"]),
            Route("/tts", tts_synth, methods=["POST"]),
            Route("/tts/stream", tts_stream, methods=["POST"]),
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
    import atexit
    import faulthandler
    import sys as _sys

    try:
        # Capture exact C/Python thread stacks on native segfaults/aborts directly in voice_daemon.log
        faulthandler.enable(file=_sys.stderr, all_threads=True)
    except Exception:
        pass
    atexit.register(lambda: _LOG.info("daemon_atexit pid=%d", os.getpid()))
    _prev_excepthook = _sys.excepthook

    def _log_unhandled(exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        _LOG.error("daemon_unhandled_exception type=%s val=%s", exc_type, exc_val, exc_info=(exc_type, exc_val, exc_tb))
        _prev_excepthook(exc_type, exc_val, exc_tb)

    _sys.excepthook = _log_unhandled
    threading.excepthook = lambda args: _LOG.error(
        "daemon_thread_exception thread=%s type=%s val=%s",
        getattr(args.thread, "name", "?"),
        args.exc_type,
        args.exc_value,
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )
    cfg = VoiceDaemonConfig(
        wake_enabled=not args.wake_disabled,
        wake_phrase=wake_phrase,
        sensitivity=args.sensitivity,
        silence_timeout_s=args.silence_timeout_s,
    )
    core = VoiceDaemonCore(cfg)
    core._shutdown_cb = lambda: os.kill(os.getpid(), signal.SIGTERM)
    app = build_voice_daemon_app(core)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
