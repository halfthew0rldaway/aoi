"""
Phase 2 — Personal Voice Recording & Language-Stratified ASR Benchmark Harness.

Usage:
  1) List microphones:
       python personal_benchmark.py --list-mics
  2) Record your own real voice clips into stt-worker/personal_benchmark/:
       python personal_benchmark.py --record [--device <idx>]
  3) Evaluate your personal recordings (WER/CER by language & condition):
       python personal_benchmark.py --eval
  4) Evaluate the realistic native ID / EN / code-switching multi-condition suite:
       python personal_benchmark.py --bilingual-eval
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request
import wave
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import benchmark_stt as bm  # noqa: E402
import friday_stt_server as stt  # noqa: E402

PERSONAL_DIR = pathlib.Path(__file__).resolve().parent / "personal_benchmark"
MANIFEST_PATH = PERSONAL_DIR / "manifest.json"

DEFAULT_PROMPTS: list[dict[str, Any]] = [
    {"id": "id_casual_1", "lang": "id", "condition": "casual", "text": "Friday, bukain Antigravity dong.", "terms": ["friday", "antigravity"], "voice": "id-ID-ArdiNeural"},
    {"id": "id_casual_2", "lang": "id", "condition": "casual", "text": "Friday, bikin reminder buat besok jam delapan.", "terms": ["friday"], "voice": "id-ID-GadisNeural"},
    {"id": "id_fast_1", "lang": "id", "condition": "fast", "text": "Tolong matikan suara terus kunci layar komputer.", "terms": [], "voice": "id-ID-ArdiNeural", "rate": 1.25},
    {"id": "cs_1", "lang": "mixed", "condition": "code_switch", "text": "Coba check CPU usage sekarang.", "terms": ["cpu", "usage"], "voice": "id-ID-ArdiNeural"},
    {"id": "cs_2", "lang": "mixed", "condition": "code_switch", "text": "Open Spotify terus play playlist gue.", "terms": ["spotify", "playlist"], "voice": "id-ID-ArdiNeural"},
    {"id": "cs_3", "lang": "mixed", "condition": "code_switch", "text": "Tolong focus window Chrome yang tadi.", "terms": ["chrome", "window"], "voice": "id-ID-GadisNeural"},
    {"id": "cs_4", "lang": "mixed", "condition": "code_switch", "text": "Coba restart service AOI kalau memang aman.", "terms": ["aoi", "service"], "voice": "id-ID-GadisNeural"},
    {"id": "cs_tech_1", "lang": "mixed", "condition": "tech_vocab", "text": "Cek error FastAPI sama Qdrant di server VPS.", "terms": ["fastapi", "qdrant", "vps"], "voice": "id-ID-ArdiNeural"},
    {"id": "en_1", "lang": "en", "condition": "english", "text": "Can you check VPS memory usage?", "terms": ["vps", "memory"], "voice": "en-US-EmmaMultilingualNeural"},
    {"id": "en_2", "lang": "en", "condition": "english", "text": "Set volume to 30 percent and open Blender.", "terms": ["blender"], "voice": "en-US-EmmaMultilingualNeural"},
]

CONTEXT_PROMPT = (
    "Friday, AOI, Antigravity, Spotify, Chrome, Blender, OpenClaw, PocketDock, "
    "FastAPI, Qdrant, Vite, Laravel, VPS, CPU usage, RAM, GPU."
)


def query_gpu_vram_mb() -> dict[str, Any]:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
            text=True,
            timeout=4,
        ).strip()
        parts = [p.strip() for p in out.split(",")]
        return {
            "gpu": parts[0],
            "vram_used_mb": int(parts[1]),
            "vram_total_mb": int(parts[2]),
            "gpu_util_pct": int(parts[3]),
        }
    except Exception:
        return {"gpu": "unavailable"}


def synthesize_clip(text: str, voice: str, rate: float, base_url: str, token: str) -> bytes:
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/voice/tts",
        data=json.dumps({"text": text, "lang": "auto", "voice_id": voice, "rate": rate}).encode("utf-8"),
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read()
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", "pipe:0", "-ar", "16000", "-ac", "1", "-f", "wav", "pipe:1"],
        input=raw,
        capture_output=True,
        timeout=12,
    )
    return proc.stdout


def list_mics() -> None:
    import sounddevice as sd

    for idx, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] > 0:
            print(f"[{idx}] {dev['name']} (sr={int(dev['default_samplerate'])}Hz, ch={dev['max_input_channels']})")


def record_personal_suite(device: int | None) -> None:
    import numpy as np
    import sounddevice as sd

    PERSONAL_DIR.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, Any]] = (
        json.loads(MANIFEST_PATH.read_text(encoding="utf-8")) if MANIFEST_PATH.is_file() else []
    )
    by_id = {m["id"]: m for m in manifest}

    print(f"Recording personal benchmark into {PERSONAL_DIR} (16kHz mono PCM16). Press Ctrl+C to stop anytime.")
    for item in DEFAULT_PROMPTS:
        print(f"\n[{item['id']}] ({item['lang']} / {item['condition']}) Say:\n  \"{item['text']}\"")
        resp = input("Press Enter to record (or 's' to skip): ").strip().lower()
        if resp == "s":
            continue
        frames: list[Any] = []

        def cb(indata: Any, _frames: int, _t: Any, _status: Any) -> None:
            frames.append(indata.copy())

        with sd.InputStream(samplerate=16000, channels=1, dtype="int16", device=device, callback=cb):
            input("Recording... Press Enter when done speaking.")

        audio = np.concatenate(frames, axis=0)
        wav_path = PERSONAL_DIR / f"{item['id']}.wav"
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(audio.tobytes())

        ref_override = input(f"Confirm transcript (Enter = keep \"{item['text']}\"): ").strip()
        by_id[item["id"]] = {
            "id": item["id"],
            "lang": item["lang"],
            "condition": item["condition"],
            "text": ref_override or item["text"],
            "terms": item["terms"],
            "file": wav_path.name,
        }
        MANIFEST_PATH.write_text(json.dumps(list(by_id.values()), indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Saved {wav_path.name}")


def evaluate_clips(entries: list[dict[str, Any]], clips: dict[str, bytes], profile: str = "balanced") -> dict[str, Any]:
    t_cold = time.perf_counter()
    engine = stt.LocalSttEngine(initial_profile=profile)
    engine.load(profile)
    cold_start_ms = int((time.perf_counter() - t_cold) * 1000)

    # Warm-up 1 pass
    first_wav = next(iter(clips.values()))
    _ = engine.transcribe(first_wav, lang="auto", prompt=CONTEXT_PROMPT)

    rows: list[dict[str, Any]] = []
    by_lang: dict[str, list[dict[str, Any]]] = {}
    fallback_triggers = 0
    rescues = 0
    terms_total = 0
    terms_hit = 0

    for item in entries:
        wav = clips[item["id"]]
        p_res = engine.transcribe(wav, lang="auto", prompt=CONTEXT_PROMPT, is_partial=True)
        f_res = engine.transcribe(wav, lang="auto", prompt=CONTEXT_PROMPT, is_partial=False)

        hyp = f_res.get("text", "")
        wer = bm.compute_wer(item["text"], hyp)
        cer = bm.compute_cer(item["text"], hyp)
        norm_hyp = bm.normalize_for_wer(hyp)

        for term in item.get("terms", []):
            terms_total += 1
            if term.lower() in norm_hyp:
                terms_hit += 1

        if f_res.get("confidence", 0.0) < 0.50:
            fallback_triggers += 1
        if f_res.get("rescued_with_id"):
            rescues += 1

        row = {
            "id": item["id"],
            "lang": item["lang"],
            "condition": item.get("condition", "clean"),
            "ref": item["text"],
            "hyp": hyp,
            "wer": wer,
            "cer": cer,
            "conf": f_res.get("confidence", 0.0),
            "whisper_lang": f_res.get("whisper_language"),
            "rescued_with_id": bool(f_res.get("rescued_with_id")),
            "partial_ms": p_res.get("latency_ms", 0),
            "final_ms": f_res.get("latency_ms", 0),
        }
        rows.append(row)
        by_lang.setdefault(item["lang"], []).append(row)

    lang_breakdown = {}
    for lg, items in by_lang.items():
        lang_breakdown[lg] = {
            "count": len(items),
            "avg_wer": round(sum(x["wer"] for x in items) / len(items), 3),
            "avg_cer": round(sum(x["cer"] for x in items) / len(items), 3),
            "avg_final_ms": round(sum(x["final_ms"] for x in items) / len(items)),
        }

    return {
        "engine": engine.health(),
        "gpu": query_gpu_vram_mb(),
        "cold_start_ms": cold_start_ms,
        "overall_wer": round(sum(r["wer"] for r in rows) / max(1, len(rows)), 3),
        "overall_cer": round(sum(r["cer"] for r in rows) / max(1, len(rows)), 3),
        "tech_term_accuracy": round(terms_hit / max(1, terms_total), 3),
        "avg_partial_ms": round(sum(r["partial_ms"] for r in rows) / max(1, len(rows))),
        "avg_final_ms": round(sum(r["final_ms"] for r in rows) / max(1, len(rows))),
        "id_rescue_count": rescues,
        "cloud_fallback_rate": round(fallback_triggers / max(1, len(rows)), 3),
        "by_language": lang_breakdown,
        "cases": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Friday Personal & Bilingual ASR Benchmark")
    parser.add_argument("--list-mics", action="store_true")
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--device", type=int, default=None)
    parser.add_argument("--eval", action="store_true")
    parser.add_argument("--bilingual-eval", action="store_true")
    parser.add_argument("--profile", default="balanced")
    args = parser.parse_args()

    if args.list_mics:
        list_mics()
        return

    if args.record:
        record_personal_suite(args.device)
        return

    if args.eval:
        if not MANIFEST_PATH.is_file():
            print(f"No personal recordings yet at {MANIFEST_PATH}. Run with --record first.")
            sys.exit(1)
        entries = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        clips = {e["id"]: (PERSONAL_DIR / e["file"]).read_bytes() for e in entries}
        report = evaluate_clips(entries, clips, profile=args.profile)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    # Default or --bilingual-eval: native ID + EN + code-switching + quiet + fan noise
    cfg_path = pathlib.Path(os.environ.get("APPDATA", ".")) / "friday-desktop" / "settings.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    base_url = cfg.get("aoiBaseUrl", "http://127.0.0.1:8787")
    token = cfg.get("aoiBearerToken", "")

    entries = list(DEFAULT_PROMPTS)
    clips: dict[str, bytes] = {}
    for item in DEFAULT_PROMPTS:
        clips[item["id"]] = synthesize_clip(item["text"], item["voice"], item.get("rate", 1.0), base_url, token)

    # Add quiet speech & PC fan noise robustness conditions
    entries.append({**DEFAULT_PROMPTS[0], "id": "quiet_id_1", "condition": "quiet_-16dB"})
    clips["quiet_id_1"] = bm.perturb_wav(clips["id_casual_1"], gain=0.16)
    entries.append({**DEFAULT_PROMPTS[3], "id": "fan_noise_cs_1", "condition": "fan_noise"})
    clips["fan_noise_cs_1"] = bm.perturb_wav(clips["cs_1"], gain=0.85, fan_noise_amp=0.06)

    report = evaluate_clips(entries, clips, profile=args.profile)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
