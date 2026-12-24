"""Honest real-audio E2E benchmark for Friday x MiniSkydive local English voice engine.

Uses REAL neural English speech (edge-tts en-US-GuyNeural, falling back to Windows SAPI5),
mixed background noise, 60s silence, and live Windows microphone open/read/close probe.
Never fabricates measurements; clearly labels WAV-injected vs live human-speech tests.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from integrations.miniskydive.voice.daemon import SAMPLE_RATE, VoiceDaemonConfig, VoiceDaemonCore


def _get_proc_ram_mb() -> float:
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
            return round(pmc.WorkingSetSize / (1024 * 1024), 1)
    except Exception:
        pass
    return -1.0


def _get_gpu_vram_mb() -> dict[str, object]:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
            text=True,
            timeout=3,
        ).strip()
        name, used, total, util = [x.strip() for x in out.split(",")]
        return {"name": name, "used_mb": int(used), "total_mb": int(total), "util_pct": int(util)}
    except Exception:
        return {"available": False}


def _float32_to_wav_bytes(samples: np.ndarray, sr: int = SAMPLE_RATE) -> bytes:
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


async def synth_speech(text: str, *, voice: str = "en-US-GuyNeural", rate: str = "+0%") -> tuple[str, np.ndarray]:
    try:
        import edge_tts

        comm = edge_tts.Communicate(text, voice, rate=rate)
        mp3 = bytearray()
        async for ch in comm.stream():
            if ch.get("type") == "audio":
                mp3.extend(ch["data"])
        if len(mp3) > 200:
            proc = subprocess.run(
                ["ffmpeg", "-y", "-i", "pipe:0", "-ar", str(SAMPLE_RATE), "-ac", "1", "-f", "wav", "pipe:1"],
                input=bytes(mp3),
                capture_output=True,
                check=True,
            )
            with wave.open(io.BytesIO(proc.stdout), "rb") as wf:
                raw = wf.readframes(wf.getnframes())
            return f"edge:{voice}", np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        pass
    import pyttsx3

    fd, p = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    eng = pyttsx3.init()
    eng.setProperty("rate", 165)
    eng.save_to_file(text, p)
    eng.runAndWait()
    eng.stop()
    raw_wav = Path(p).read_bytes()
    Path(p).unlink(missing_ok=True)
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", "pipe:0", "-ar", str(SAMPLE_RATE), "-ac", "1", "-f", "wav", "pipe:1"],
        input=raw_wav,
        capture_output=True,
        check=True,
    )
    with wave.open(io.BytesIO(proc.stdout), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    return "sapi5", np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def mix_noise(samples: np.ndarray, snr_db: float, seed: int = 42) -> np.ndarray:
    rng = np.random.default_rng(seed)
    sig_rms = float(np.sqrt(np.mean(samples * samples))) + 1e-6
    noise = rng.standard_normal(samples.size).astype(np.float32)
    # Softly low-pass noise to resemble music/room ambience rather than harsh white hiss
    kernel = np.ones(7, dtype=np.float32) / 7.0
    noise = np.convolve(noise, kernel, mode="same")
    noise_rms = float(np.sqrt(np.mean(noise * noise))) + 1e-6
    target_noise_rms = sig_rms / (10.0 ** (snr_db / 20.0))
    return np.clip(samples + noise * (target_noise_rms / noise_rms), -0.99, 0.99).astype(np.float32)


def probe_live_mic() -> dict[str, object]:
    """Safely open default Windows mic for 0.6s, measure ambient RMS only (no audio saved), and close."""
    try:
        import sounddevice as sd

        default_in = sd.default.device[0]
        dev_info = sd.query_devices(default_in, "input")
        sr = int(float(dev_info.get("default_samplerate", SAMPLE_RATE))) or SAMPLE_RATE
        frames: list[float] = []

        def cb(indata, _n, _t, _s):
            arr = indata[:, 0].astype(np.float32)
            frames.append(float(np.sqrt(np.mean(arr * arr))))

        t0 = time.perf_counter()
        with sd.InputStream(device=default_in, samplerate=sr, channels=1, dtype="float32", callback=cb):
            time.sleep(0.6)
        mean_rms = sum(frames) / max(1, len(frames))
        return {
            "ok": True,
            "device_index": int(default_in),
            "device_name": str(dev_info.get("name", "")),
            "sample_rate": sr,
            "open_and_capture_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "chunks_read": len(frames),
            "ambient_rms_db": round(20.0 * np.log10(max(mean_rms, 1e-5)), 1),
            "audio_persisted": False,
        }
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


async def main() -> None:
    report: dict[str, object] = {
        "note": "Real ONNX KWS + Streaming Zipformer EN + neural/SAPI5 speech WAVs + live mic device open/close probe. Physical human speech into mic still requires manual confirmation.",
        "gpu_before": _get_gpu_vram_mb(),
        "ram_before_mb": _get_proc_ram_mb(),
    }

    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, wake_phrase="friday", sensitivity=0.65))
    t0 = time.perf_counter()
    kws_ok = core.kws.load()
    kws_load_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    t0 = time.perf_counter()
    asr_ok = core.asr.load()
    asr_load_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    report["load"] = {"kws_ok": kws_ok, "kws_load_ms": kws_load_ms, "asr_ok": asr_ok, "asr_load_ms": asr_load_ms}
    report["ram_after_models_mb"] = _get_proc_ram_mb()
    report["gpu_after_models"] = _get_gpu_vram_mb()

    # 1. Wake-word positive/negative/noise/speed tests
    wake_cases = []
    wake_attempts = 0
    wake_hits = 0
    for label, txt, rate, snr in [
        ("quiet_friday", "Friday.", "+0%", None),
        ("quiet_hey_friday", "Hey Friday.", "+0%", None),
        ("friday_fast", "Friday.", "+25%", None),
        ("friday_slow", "Friday.", "-20%", None),
        ("friday_noise_10db", "Friday.", "+0%", 10.0),
        ("friday_noise_5db", "Friday.", "+0%", 5.0),
    ]:
        src, wav = await synth_speech(txt, rate=rate)
        if snr is not None:
            wav = mix_noise(wav, snr)
        res = core.evaluate_wav(_float32_to_wav_bytes(wav), mode="wake_only")
        hit = res["wake_hit"]
        wake_attempts += 1
        if hit:
            wake_hits += 1
        wake_cases.append({"case": label, "voice_src": src, "detected": bool(hit), "wake_hit": hit})

    # Repeat wake-word 5x with cooldown check
    _, rep_wav = await synth_speech("Friday.")
    pad = np.zeros(int(SAMPLE_RATE * 1.2), dtype=np.float32)
    rep_hits = 0
    core.kws.reset()
    core.kws.clear_cooldown()
    now_ms = 1_000_000
    for i in range(5):
        combo = np.concatenate([rep_wav, pad])
        step = 512
        for j in range(0, combo.size, step):
            h = core.kws.process_float32(combo[j : j + step], now_ms=now_ms + (i * 4000) + int(j * 1000 / SAMPLE_RATE))
            if h and h.matched:
                rep_hits += 1

    # Negative: non-wake speech + 60s ambient noise
    _, non_wake = await synth_speech("Hello, how are you doing today? The weather looks nice outside.")
    neg_res = core.evaluate_wav(_float32_to_wav_bytes(non_wake), mode="wake_only")
    rng = np.random.default_rng(7)
    silence_60s = (rng.standard_normal(SAMPLE_RATE * 60) * 0.008).astype(np.float32)
    core.kws.reset()
    core.kws.clear_cooldown()
    false_60s = 0
    for idx in range(0, silence_60s.size, 512):
        h = core.kws.process_float32(silence_60s[idx : idx + 512], now_ms=5_000_000 + int(idx * 1000 / SAMPLE_RATE))
        if h and h.matched:
            false_60s += 1

    report["wake_tests"] = {
        "cases": wake_cases,
        "positive_hit_rate": round(wake_hits / wake_attempts, 3),
        "missed_activation_rate": round((wake_attempts - wake_hits) / wake_attempts, 3),
        "repeat_5x_hits": rep_hits,
        "non_wake_speech_false_trigger": bool(neg_res["wake_hit"]),
        "silence_60s_false_triggers": false_60s,
    }

    # 2. Streaming EN ASR + deterministic intent + correction tests
    cmd_cases = []
    for label, txt, mode in [
        ("open_chrome", "Friday, open Chrome.", "wake_and_asr"),
        ("increase_volume", "Friday, increase the volume.", "wake_and_asr"),
        ("open_spotify", "Friday, open Spotify.", "wake_and_asr"),
        ("switch_vscode", "Friday, switch to VS Code.", "wake_and_asr"),
        ("correction_instead", "Wait, open VS Code instead.", "asr_only"),
        ("natural_question", "What is the capital of France and why is it famous?", "asr_only"),
    ]:
        src, wav = await synth_speech(txt)
        res = core.evaluate_wav(_float32_to_wav_bytes(wav), mode=mode)
        partials = res.get("partials", [])
        finals = res.get("finals", [])
        cmd_cases.append(
            {
                "case": label,
                "voice_src": src,
                "expected": txt,
                "wake_hit": res.get("wake_hit"),
                "partial_count": len(partials),
                "first_partial_ms": partials[0]["elapsed_ms"] if partials else None,
                "final_text": finals[-1]["text"] if finals else None,
                "final_ms": finals[-1]["elapsed_ms"] if finals else None,
                "intent": res.get("intent"),
                "total_proc_ms": res["total_proc_ms"],
            }
        )
    report["command_and_asr_tests"] = cmd_cases

    # 3. Full-duplex barge-in detection latency (during simulated speaking state)
    core.set_speaking(True)
    _, barge_wav = await synth_speech("Wait, stop.")
    barge_t0 = time.perf_counter()
    barge_event = None
    for j in range(0, barge_wav.size, 512):
        evs = core.process_audio_frame(barge_wav[j : j + 512])
        if evs and evs[0]["type"] == "barge_in":
            barge_event = {
                "triggered": True,
                "audio_offset_ms": round((j + 512) * 1000.0 / SAMPLE_RATE, 1),
                "proc_ms": round((time.perf_counter() - barge_t0) * 1000.0, 2),
                "rms_db": evs[0]["rms_db"],
            }
            break
    core.emergency_stop()
    report["barge_in_test"] = barge_event or {"triggered": False}

    # 4. TTS latency (cold + cached + cancel)
    tts_cold = await core.tts.synthesize("Opening Chrome now.")
    tts_cached = await core.tts.synthesize("Opening Chrome now.")
    report["tts_test"] = {
        "cold_engine": tts_cold.engine,
        "cold_voice": tts_cold.voice_id,
        "cold_bytes": len(tts_cold.audio_bytes),
        "cold_ms": tts_cold.elapsed_ms,
        "cached_hit": tts_cached.cached,
        "cached_ms": tts_cached.elapsed_ms,
    }

    # 5. Live Windows mic hardware open/read/close probe (no raw audio stored)
    report["live_mic_probe"] = probe_live_mic()
    report["ram_final_mb"] = _get_proc_ram_mb()
    report["gpu_final"] = _get_gpu_vram_mb()

    core.kws.close()
    core.asr.close()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
