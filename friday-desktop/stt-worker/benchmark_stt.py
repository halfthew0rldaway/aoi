"""
Phase 9 — Reproducible Speech Recognition Benchmark Suite for Friday Desktop.

Evaluates:
- Bahasa Indonesia, English, and Indonesian-English code-switching
- Technical vocabulary & application names (Antigravity, Spotify, Chrome, VPS, AOI, CPU)
- Acoustic conditions: clean, quiet (-16 dB), simulated PC fan noise, and pure silence (hallucination check)
- Compares Baseline (AOI Cloud /api/voice/stt) vs New Local faster-whisper (RTX 2060 CUDA / CPU INT8)
- Reports WER, CER, Proper-Noun Accuracy, Latency (ms), and False-Activation rate.
"""

from __future__ import annotations

import io
import json
import math
import os
import pathlib
import random
import re
import struct
import subprocess
import sys
import time
import urllib.request
import wave
from typing import Any

# Ensure friday_stt_server can be imported
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import friday_stt_server as stt  # noqa: E402


TEST_CASES: list[dict[str, Any]] = [
    {"id": "cs_1", "lang": "mixed", "text": "Friday, bukain Antigravity.", "nouns": ["friday", "antigravity"]},
    {"id": "cs_2", "lang": "mixed", "text": "Coba check CPU usage sekarang.", "nouns": ["cpu"]},
    {"id": "cs_3", "lang": "mixed", "text": "Open Spotify terus play playlist gue.", "nouns": ["spotify"]},
    {"id": "cs_4", "lang": "mixed", "text": "Tolong focus window Chrome yang tadi.", "nouns": ["chrome"]},
    {"id": "en_1", "lang": "en", "text": "Can you check VPS memory usage?", "nouns": ["vps"]},
    {"id": "id_1", "lang": "id", "text": "Friday, bikin reminder buat besok jam delapan.", "nouns": ["friday"]},
    {"id": "cs_5", "lang": "mixed", "text": "Coba restart service AOI kalau memang aman.", "nouns": ["aoi"]},
    {"id": "en_2", "lang": "en", "text": "Set volume to 30 percent and open Blender.", "nouns": ["blender"]},
]

HOTWORDS = "Friday, AOI, Antigravity, Spotify, Chrome, Blender, VPS, CPU, OpenClaw, PocketDock, FastAPI, Qdrant"


def normalize_for_wer(s: str) -> str:
    s = re.sub(r"[^\w\s]", " ", (s or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def edit_distance(a: list[str], b: list[str]) -> int:
    dp = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev = dp[0]
        dp[0] = i
        for j, y in enumerate(b, 1):
            cur = dp[j]
            dp[j] = prev if x == y else 1 + min(prev, dp[j], dp[j - 1])
            prev = cur
    return dp[-1]


def compute_wer(ref: str, hyp: str) -> float:
    r = normalize_for_wer(ref).split()
    h = normalize_for_wer(hyp).split()
    if not r:
        return 0.0 if not h else 1.0
    return round(edit_distance(r, h) / len(r), 3)


def compute_cer(ref: str, hyp: str) -> float:
    r = list(normalize_for_wer(ref).replace(" ", ""))
    h = list(normalize_for_wer(hyp).replace(" ", ""))
    if not r:
        return 0.0 if not h else 1.0
    return round(edit_distance(r, h) / len(r), 3)


def make_silence_wav(duration_sec: float = 1.2, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * int(sr * duration_sec))
    return buf.getvalue()


def perturb_wav(wav_bytes: bytes, *, gain: float = 1.0, fan_noise_amp: float = 0.0) -> bytes:
    """Create quiet-speech or PC-fan-noise acoustic variants from a clean 16kHz PCM16 WAV."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    samples = list(struct.unpack(f"<{len(raw)//2}h", raw))
    rng = random.Random(42)
    out = []
    lp = 0.0
    for i, s in enumerate(samples):
        v = (s / 32768.0) * gain
        if fan_noise_amp > 0:
            # Low-pass filtered noise + 120Hz hum simulates PC fan
            white = rng.uniform(-1.0, 1.0)
            lp = lp * 0.92 + white * 0.08
            hum = 0.35 * math.sin(2 * math.pi * 120 * i / sr)
            v += (lp + hum) * fan_noise_amp
        v = max(-1.0, min(1.0, v))
        out.append(int(v * 32767))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(out)}h", *out))
    return buf.getvalue()


def synthesize_tts_wav(text: str, base_url: str, token: str) -> bytes:
    """Generate a reproducible spoken 16kHz mono WAV clip via AOI TTS + ffmpeg."""
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/voice/tts",
        data=json.dumps({"text": text, "lang": "auto", "voice_id": "en-US-AvaMultilingualNeural", "rate": 1.0}).encode("utf-8"),
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw_audio = resp.read()
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", "pipe:0", "-ar", "16000", "-ac", "1", "-f", "wav", "pipe:1"],
        input=raw_audio,
        capture_output=True,
        timeout=12,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"ffmpeg decode failed: {proc.stderr.decode('utf-8', 'replace')[:120]}")
    return proc.stdout


def call_remote_stt(wav_bytes: bytes, base_url: str, token: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/voice/stt?lang=auto",
        data=wav_bytes,
        headers={"Content-Type": "audio/wav", **({"Authorization": f"Bearer {token}"} if token else {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
            data["latency_ms"] = int((time.perf_counter() - t0) * 1000)
            return data
    except Exception as exc:
        return {"ok": False, "text": "", "error": str(exc), "latency_ms": int((time.perf_counter() - t0) * 1000)}


def main() -> None:
    cfg_path = pathlib.Path(os.environ.get("APPDATA", ".")) / "friday-desktop" / "settings.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    base_url = cfg.get("aoiBaseUrl", "http://127.0.0.1:8787")
    token = cfg.get("aoiBearerToken", "")

    profile = sys.argv[1] if len(sys.argv) > 1 else "balanced"
    print(f"[benchmark] Loading local faster-whisper (profile={profile})...")
    engine = stt.LocalSttEngine(initial_profile=profile)
    engine.load(profile)
    health = engine.health()
    print(f"[benchmark] Engine health: {json.dumps(health)}")

    clips: dict[str, bytes] = {}
    for tc in TEST_CASES:
        clips[tc["id"]] = synthesize_tts_wav(tc["text"], base_url, token)

    # Warm-up 1 pass (CUDA kernels compile on first inference)
    _ = engine.transcribe(clips["cs_1"], lang="auto", hotwords=HOTWORDS)

    results: list[dict[str, Any]] = []
    for tc in TEST_CASES:
        wav = clips[tc["id"]]
        loc_partial = engine.transcribe(wav, lang="auto", hotwords=HOTWORDS, is_partial=True)
        loc_final = engine.transcribe(wav, lang="auto", hotwords=HOTWORDS, is_partial=False)
        rem = call_remote_stt(wav, base_url, token)

        loc_wer = compute_wer(tc["text"], loc_final.get("text", ""))
        loc_cer = compute_cer(tc["text"], loc_final.get("text", ""))
        rem_wer = compute_wer(tc["text"], rem.get("text", ""))
        rem_cer = compute_cer(tc["text"], rem.get("text", ""))

        loc_nouns_ok = all(n in normalize_for_wer(loc_final.get("text", "")) for n in tc["nouns"])
        rem_nouns_ok = all(n in normalize_for_wer(rem.get("text", "")) for n in tc["nouns"])

        results.append(
            {
                "id": tc["id"],
                "lang": tc["lang"],
                "ref": tc["text"],
                "local_text": loc_final.get("text", ""),
                "local_wer": loc_wer,
                "local_cer": loc_cer,
                "local_nouns_ok": loc_nouns_ok,
                "local_conf": loc_final.get("confidence", 0.0),
                "local_partial_ms": loc_partial.get("latency_ms", 0),
                "local_final_ms": loc_final.get("latency_ms", 0),
                "remote_text": rem.get("text", ""),
                "remote_wer": rem_wer,
                "remote_cer": rem_cer,
                "remote_nouns_ok": rem_nouns_ok,
                "remote_ms": rem.get("latency_ms", 0),
            }
        )

    # Acoustic robustness checks (Quiet speech + Fan noise + Pure silence)
    quiet_wav = perturb_wav(clips["cs_1"], gain=0.16)
    noisy_wav = perturb_wav(clips["cs_2"], gain=0.85, fan_noise_amp=0.06)
    silence_wav = make_silence_wav(1.2)

    quiet_res = engine.transcribe(quiet_wav, lang="auto", hotwords=HOTWORDS)
    noisy_res = engine.transcribe(noisy_wav, lang="auto", hotwords=HOTWORDS)
    silence_local = engine.transcribe(silence_wav, lang="auto", hotwords=HOTWORDS)
    silence_remote = call_remote_stt(silence_wav, base_url, token)

    avg = lambda key: round(sum(r[key] for r in results) / len(results), 3)
    summary = {
        "engine": health,
        "local_avg_wer": avg("local_wer"),
        "local_avg_cer": avg("local_cer"),
        "local_noun_acc": round(sum(1 for r in results if r["local_nouns_ok"]) / len(results), 3),
        "local_avg_partial_ms": round(avg("local_partial_ms")),
        "local_avg_final_ms": round(avg("local_final_ms")),
        "remote_avg_wer": avg("remote_wer"),
        "remote_avg_cer": avg("remote_cer"),
        "remote_noun_acc": round(sum(1 for r in results if r["remote_nouns_ok"]) / len(results), 3),
        "remote_avg_ms": round(avg("remote_ms")),
        "quiet_speech": {"text": quiet_res.get("text"), "wer": compute_wer(TEST_CASES[0]["text"], quiet_res.get("text", "")), "ms": quiet_res.get("latency_ms")},
        "fan_noise": {"text": noisy_res.get("text"), "wer": compute_wer(TEST_CASES[1]["text"], noisy_res.get("text", "")), "ms": noisy_res.get("latency_ms")},
        "silence_local_hallucinated": bool(silence_local.get("text")),
        "silence_remote_hallucinated": bool(silence_remote.get("text")),
        "silence_remote_text": silence_remote.get("text", ""),
        "cases": results,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
