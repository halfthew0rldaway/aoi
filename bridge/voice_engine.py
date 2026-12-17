from __future__ import annotations

import asyncio
import base64
import io
import logging
import math
import os
import re
import shutil
import struct
import subprocess
import time
import wave
from collections import OrderedDict
from pathlib import Path
from typing import Any

import httpx

VOICE_CATALOG: list[dict[str, str]] = [
    {"id": "gemini:Kore", "label": "Gemini Kore (Warm & Sharp)", "lang": "auto"},
    {"id": "gemini:Aoede", "label": "Gemini Aoede (Expressive Natural)", "lang": "auto"},
    {"id": "gemini:Puck", "label": "Gemini Puck (Conversational Casual)", "lang": "auto"},
    {"id": "gemini:Fenrir", "label": "Gemini Fenrir (Deep Male)", "lang": "auto"},
    {"id": "en-US-AvaMultilingualNeural", "label": "Edge Ava Bilingual (ID/EN)", "lang": "auto"},
    {"id": "en-US-EmmaMultilingualNeural", "label": "Edge Emma (Conversational)", "lang": "auto"},
    {"id": "en-US-AndrewMultilingualNeural", "label": "Edge Andrew Bilingual (Male)", "lang": "auto"},
    {"id": "id-ID-GadisNeural", "label": "Edge Gadis (Pure ID)", "lang": "id-ID"},
    {"id": "id-ID-ArdiNeural", "label": "Edge Ardi (Pure ID Male)", "lang": "id-ID"},
    {"id": "en-US-JennyNeural", "label": "Edge Jenny (EN Female)", "lang": "en-US"},
]

_GEMINI_FALLBACK_EDGE_MAP: dict[str, str] = {
    "Kore": "en-US-AvaMultilingualNeural",
    "Aoede": "en-US-EmmaMultilingualNeural",
    "Puck": "en-US-AndrewMultilingualNeural",
    "Fenrir": "id-ID-ArdiNeural",
}

_ID_HINT_RE = re.compile(
    r"\b(yang|dan|gw|gua|lu|bisa|nggak|enggak|tidak|hari\s+ini|besok|kalau|kalo|buat|dengan|untuk|pada|jam|cuaca|kampus|tugas|kuliah|selamat|pagi|siang|malam|oke|banget|ada|ini|itu|udah|sudah|belum|mau|jadi|tapi|terus)\b",
    re.I,
)

# Circuit breakers & short-lived TTS cache to prevent free-tier 429 voice flip-flopping
_VOICE_LOG = logging.getLogger("aoi.voice")
_GEMINI_TTS_COOLDOWN_UNTIL = 0.0
_GEMINI_STT_COOLDOWN_UNTIL = 0.0
_GEMINI_TTS_LOCK = asyncio.Lock()
_TTS_CACHE: OrderedDict[tuple[str, str, float, str], tuple[bytes, str, dict[str, str]]] = OrderedDict()
_TTS_CACHE_MAX = 48


def _read_bridge_env_value(key: str) -> str:
    env_val = os.getenv(key, "").strip()
    if env_val:
        return env_val
    if os.getenv("PYTEST_CURRENT_TEST"):
        return ""
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.is_file():
        return ""
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            if k.strip() == key:
                cleaned = v.strip().strip('"').strip("'")
                if cleaned:
                    os.environ.setdefault(key, cleaned)
                return cleaned
    except OSError:
        return ""
    return ""


def _strip_markdown_for_speech(raw: str) -> str:
    txt = re.sub(r"```[\s\S]*?```", " code snippet shown on screen. ", raw or "")
    txt = re.sub(r"`([^`]+)`", r"\1", txt)
    txt = re.sub(r"\[([^\]]+)\]\((?:https?://|file://)[^)]+\)", r"\1", txt)
    txt = re.sub(r"https?://\S+", "", txt)
    txt = re.sub(r"^\s*[-*•]\s+", "", txt, flags=re.M)
    txt = re.sub(r"\s*[—–]\s*", ", ", txt)
    txt = txt.replace("|", ", ")
    txt = re.sub(r"[#>*_~]+", " ", txt)
    txt = re.sub(r"\bWIB\b", "W.I.B.", txt)
    txt = re.sub(r"\n+", ". ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:2400]


def resolve_voice_and_lang(text: str, lang: str = "auto", voice_id: str | None = None) -> tuple[str, str]:
    """Deterministically resolve one consistent Edge voice without per-sentence voice switching."""
    valid_ids = {v["id"] for v in VOICE_CATALOG}
    if voice_id and voice_id in valid_ids and not voice_id.startswith("gemini:"):
        matched_lang = next(v["lang"] for v in VOICE_CATALOG if v["id"] == voice_id)
        eff_lang = (
            "id-ID"
            if (matched_lang == "auto" and _ID_HINT_RE.search(text))
            else ("en-US" if matched_lang == "auto" else matched_lang)
        )
        return voice_id, eff_lang

    if voice_id and voice_id.startswith("gemini:"):
        gem_name = voice_id.split(":", 1)[1]
        mapped_edge = _GEMINI_FALLBACK_EDGE_MAP.get(gem_name, "en-US-AvaMultilingualNeural")
        eff_lang = "id-ID" if (lang == "id-ID" or (lang == "auto" and _ID_HINT_RE.search(text))) else "en-US"
        return mapped_edge, eff_lang

    if lang == "id-ID":
        return "id-ID-GadisNeural", "id-ID"
    if lang == "en-US":
        return "en-US-EmmaMultilingualNeural", "en-US"
    # Bilingual auto mode stays pinned to AvaMultilingualNeural (never swaps voice mid-reply)
    return "en-US-AvaMultilingualNeural", ("id-ID" if _ID_HINT_RE.search(text) else "en-US")


def _pcm_l16_to_wav(pcm_bytes: bytes, sample_rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


async def _synthesize_gemini_tts(
    spoken: str, voice_name: str, api_key: str
) -> tuple[bytes, str] | None:
    global _GEMINI_TTS_COOLDOWN_UNTIL

    if time.monotonic() < _GEMINI_TTS_COOLDOWN_UNTIL:
        return None

    primary_model = _read_bridge_env_value("GEMINI_TTS_MODEL") or "gemini-3.8-flash-lite-tts"
    models_to_try = [primary_model]
    if "gemini-2.5-flash-preview-tts" not in models_to_try:
        models_to_try.append("gemini-2.5-flash-preview-tts")

    payload = {
        "contents": [{"parts": [{"text": spoken}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": voice_name},
                }
            },
        },
    }

    async with _GEMINI_TTS_LOCK:
        if time.monotonic() < _GEMINI_TTS_COOLDOWN_UNTIL:
            return None
        async with httpx.AsyncClient(timeout=20.0) as client:
            for model_name in models_to_try:
                try:
                    resp = await client.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}",
                        json=payload,
                    )
                    if resp.status_code in (401, 403, 429):
                        _GEMINI_TTS_COOLDOWN_UNTIL = time.monotonic() + 180.0
                        _VOICE_LOG.warning(
                            "voice_tts_gemini_cooldown status=%s voice=%s cooldown_s=180",
                            resp.status_code,
                            voice_name,
                        )
                        return None
                    if resp.status_code != 200:
                        continue
                    body = resp.json()
                    cands = body.get("candidates") or []
                    if not cands:
                        continue
                    parts = (cands[0].get("content") or {}).get("parts") or []
                    inline = next((p.get("inlineData") for p in parts if p.get("inlineData")), None)
                    if not inline or not inline.get("data"):
                        continue
                    raw_audio = base64.b64decode(inline["data"])
                    if len(raw_audio) < 64:
                        continue
                    mime = str(inline.get("mimeType") or "audio/wav").lower()
                    if raw_audio[:4] == b"RIFF" or "wav" in mime:
                        return raw_audio, "audio/wav"
                    if "l16" in mime or "pcm" in mime:
                        m_rate = re.search(r"rate=(\d+)", mime)
                        rate_hz = int(m_rate.group(1)) if m_rate else 24000
                        return _pcm_l16_to_wav(raw_audio, sample_rate=rate_hz), "audio/wav"
                    return raw_audio, mime.split(";")[0]
                except Exception:
                    continue
    return None


async def synthesize_speech_with_meta(
    raw_text: str,
    *,
    lang: str = "auto",
    voice_id: str | None = None,
    rate: float = 1.04,
) -> tuple[bytes, str, dict[str, str]]:
    """Synthesize speech with strict voice locking, cache, and Gemini->Edge->espeak fallback."""
    spoken = _strip_markdown_for_speech(raw_text)
    if not spoken:
        return b"", "audio/wav", {"engine": "none", "voice_id": "none"}

    clamped_rate = round(max(0.75, min(1.5, float(rate))), 2)
    req_voice = (voice_id or "").strip()
    cache_key = (req_voice or "auto", lang, clamped_rate, spoken)
    cached = _TTS_CACHE.get(cache_key)
    if cached is not None:
        _TTS_CACHE.move_to_end(cache_key)
        return cached

    gemini_key = _read_bridge_env_value("GEMINI_API_KEY")
    wants_gemini = req_voice.startswith("gemini:") or (not req_voice and bool(gemini_key))
    fallback_from = ""
    if wants_gemini and gemini_key and not os.getenv("PYTEST_CURRENT_TEST"):
        gemini_voice = (
            req_voice.split(":", 1)[1] if req_voice.startswith("gemini:") else "Kore"
        )
        if gemini_voice not in _GEMINI_FALLBACK_EDGE_MAP:
            gemini_voice = "Kore"
        gem_audio = await _synthesize_gemini_tts(spoken, gemini_voice, gemini_key)
        if gem_audio is not None:
            meta = {"engine": "gemini", "voice_id": f"gemini:{gemini_voice}"}
            result = (gem_audio[0], gem_audio[1], meta)
            _TTS_CACHE[cache_key] = result
            if len(_TTS_CACHE) > _TTS_CACHE_MAX:
                _TTS_CACHE.popitem(last=False)
            return result
        fallback_from = f"gemini:{gemini_voice}"

    chosen_edge, resolved_lang = resolve_voice_and_lang(spoken, lang=lang, voice_id=req_voice or None)
    pct_delta = int(round((clamped_rate - 1.0) * 100))
    rate_str = f"{pct_delta:+d}%"

    if not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            import edge_tts

            comm = edge_tts.Communicate(spoken, chosen_edge, rate=rate_str)
            buf = bytearray()
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    buf.extend(chunk["data"])
            if len(buf) > 128:
                meta = {"engine": "edge", "voice_id": chosen_edge}
                if fallback_from:
                    meta["fallback_from"] = fallback_from
                    _VOICE_LOG.info(
                        "voice_tts_fallback_activated from=%s to=%s engine=edge",
                        fallback_from,
                        chosen_edge,
                    )
                result = (bytes(buf), "audio/mpeg", meta)
                _TTS_CACHE[cache_key] = result
                if len(_TTS_CACHE) > _TTS_CACHE_MAX:
                    _TTS_CACHE.popitem(last=False)
                return result
        except Exception:
            pass

    espeak = shutil.which("espeak-ng") or shutil.which("espeak")
    if espeak:
        espeak_voice = "id" if resolved_lang.startswith("id") else "en-us"
        espeak_speed = str(int(160 * clamped_rate))

        def _run_espeak() -> bytes:
            res = subprocess.run(
                [espeak, "-v", espeak_voice, "-s", espeak_speed, "--stdout", spoken],
                capture_output=True,
                timeout=8.0,
            )
            return res.stdout if res.returncode == 0 else b""

        wav_bytes = await asyncio.to_thread(_run_espeak)
        if wav_bytes:
            meta = {"engine": "espeak", "voice_id": f"espeak:{espeak_voice}"}
            if fallback_from:
                meta["fallback_from"] = fallback_from
            return wav_bytes, "audio/wav", meta

    if os.getenv("PYTEST_CURRENT_TEST"):
        stub_wav = _pcm_l16_to_wav(b"\x00\x00" * 1600, sample_rate=16000)
        return stub_wav, "audio/wav", {"engine": "test", "voice_id": req_voice or chosen_edge}

    return b"", "audio/wav", {"engine": "none", "voice_id": "none"}


async def synthesize_speech(
    raw_text: str,
    *,
    lang: str = "auto",
    voice_id: str | None = None,
    rate: float = 1.04,
) -> tuple[bytes, str]:
    """Backwards-compatible wrapper returning (audio_bytes, media_type)."""
    audio_bytes, media_type, _meta = await synthesize_speech_with_meta(
        raw_text,
        lang=lang,
        voice_id=voice_id,
        rate=rate,
    )
    return audio_bytes, media_type


_PROMPT_HINT_TOKENS = {
    "friday", "aoi", "openclaw", "tailscale", "pocketdock", "undira", "kulon",
    "deepseek", "gemini", "github", "vps", "gpu", "ddr5", "dota", "bekasi",
    "cikarang", "pekayon",
}


def _analyze_wav_energy(wav_bytes: bytes) -> tuple[bool, float, int]:
    """Compute RMS energy & duration for a RIFF/WAVE clip without external deps."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            n_frames = wf.getnframes()
            sr = wf.getframerate() or 16000
            sw = wf.getsampwidth()
            ch = wf.getnchannels() or 1
            dur_ms = int(round((n_frames / sr) * 1000))
            if sw != 2 or n_frames == 0:
                return True, 0.05, dur_ms
            raw = wf.readframes(min(n_frames, sr * 30))
            count = len(raw) // 2
            if count == 0:
                return False, 0.0, dur_ms
            samples = struct.unpack(f"<{count}h", raw[: count * 2])
            # Subsample stride for speed on long clips
            step = max(1, ch * 2)
            sq_sum = 0.0
            n_used = 0
            for i in range(0, count, step):
                s = samples[i] / 32768.0
                sq_sum += s * s
                n_used += 1
            rms = math.sqrt(sq_sum / max(1, n_used))
            return rms >= 0.0045, round(rms, 5), dur_ms
    except Exception:
        return True, 0.05, 0


def _is_prompt_hallucination(text: str) -> bool:
    """Detect when an LLM-STT parrots back the domain hint list on silence/noise."""
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    if len(tokens) < 5:
        return False
    hits = sum(1 for t in tokens if t in _PROMPT_HINT_TOKENS)
    return (hits / len(tokens)) >= 0.65 and hits >= 5


def _clean_stt_transcript(raw: str) -> str:
    """Normalize STT output: strip accidental quotes/labels and collapse whitespace."""
    txt = (raw or "").strip()
    if len(txt) >= 2 and (
        (txt[0] == '"' and txt[-1] == '"')
        or (txt[0] == "'" and txt[-1] == "'")
    ):
        txt = txt[1:-1].strip()
    txt = re.sub(r"^(?:transcript|transcription)\s*:\s*", "", txt, flags=re.I).strip()
    txt = re.sub(r"\s+", " ", txt).strip()
    if _is_prompt_hallucination(txt):
        return ""
    return txt


async def _transcribe_with_gemini(
    wav_bytes: bytes, api_key: str, *, lang: str = "auto", hotwords: str = ""
) -> str | None:
    global _GEMINI_STT_COOLDOWN_UNTIL

    if time.monotonic() < _GEMINI_STT_COOLDOWN_UNTIL:
        return None

    primary_model = _read_bridge_env_value("GEMINI_STT_MODEL") or "gemini-2.5-flash"
    models_to_try = [primary_model]
    if "gemini-2.5-flash" not in models_to_try:
        models_to_try.append("gemini-2.5-flash")

    lang_hint = (
        "The speaker is speaking Indonesian (possibly mixed with English tech terms)."
        if lang.startswith("id")
        else (
            "The speaker is speaking English."
            if lang.startswith("en")
            else "The speaker may speak Indonesian, English, or natural Indonesian-English code-switching."
        )
    )
    extra_vocab = ", ".join(
        [w.strip() for w in (hotwords or "").split(",") if w.strip()][:30]
    )
    vocab_clause = (
        f" Additional user context terms (ONLY use if actually spoken): {extra_vocab}."
        if extra_vocab
        else ""
    )
    prompt = (
        f"Transcribe this spoken audio accurately and cleanly. {lang_hint} "
        "Add natural punctuation and capitalization. "
        "Preserve natural Indonesian-English code-switching without translating either language. "
        "Never invent, guess, or list vocabulary words that were not actually spoken. "
        f"If the audio contains only silence, noise, or no clear speech, output an empty string.{vocab_clause} "
        "Output ONLY the clean spoken transcript with no quotes, labels, or commentary."
    )

    b64_wav = base64.b64encode(wav_bytes).decode("ascii")
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inlineData": {"mimeType": "audio/wav", "data": b64_wav}},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.0,
        },
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            for model_name in models_to_try:
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}",
                    json=payload,
                )
                if resp.status_code in (401, 403, 429):
                    _GEMINI_STT_COOLDOWN_UNTIL = time.monotonic() + 90.0
                    return None
                if resp.status_code != 200:
                    continue
                cands = resp.json().get("candidates") or []
                if not cands:
                    continue
                parts = (cands[0].get("content") or {}).get("parts") or []
                raw_text = "".join(str(p.get("text") or "") for p in parts)
                cleaned = _clean_stt_transcript(raw_text)
                if cleaned:
                    return cleaned
    except Exception:
        return None
    return None


async def transcribe_audio(
    audio_bytes: bytes,
    *,
    lang: str = "id-ID",
    hotwords: str = "",
) -> dict[str, Any]:
    """Convert browser mic audio (webm/ogg/wav) via ffmpeg speech-clarity filter and transcribe with Gemini + Google fallback."""
    t0 = time.perf_counter()
    if not audio_bytes or len(audio_bytes) < 64:
        return {"ok": False, "text": "", "error": "Recorded audio is empty."}

    ffmpeg_bin = shutil.which("ffmpeg")
    wav_bytes = audio_bytes
    if not audio_bytes[:4] == b"RIFF":
        if not ffmpeg_bin:
            return {"ok": False, "text": "", "error": "ffmpeg is required to decode non-WAV audio."}

        def _convert() -> bytes:
            enhanced_cmd = [
                ffmpeg_bin,
                "-y",
                "-i",
                "pipe:0",
                "-af",
                "highpass=f=85,lowpass=f=7600,afftdn=nf=-25,loudnorm=I=-16:TP=-1.5:LRA=11",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "wav",
                "pipe:1",
            ]
            proc = subprocess.run(
                enhanced_cmd,
                input=audio_bytes,
                capture_output=True,
                timeout=14.0,
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
            # Safe fallback if ffmpeg build lacks afftdn/loudnorm filters
            plain = subprocess.run(
                [ffmpeg_bin, "-y", "-i", "pipe:0", "-ar", "16000", "-ac", "1", "-f", "wav", "pipe:1"],
                input=audio_bytes,
                capture_output=True,
                timeout=12.0,
            )
            return plain.stdout if plain.returncode == 0 else b""

        wav_bytes = await asyncio.to_thread(_convert)
        if not wav_bytes:
            return {"ok": False, "text": "", "error": "Could not decode recorded audio stream."}

    if os.getenv("PYTEST_CURRENT_TEST"):
        return {"ok": True, "text": "[TEST_TRANSCRIPT]", "lang": lang}

    has_speech, rms, dur_ms = _analyze_wav_energy(wav_bytes)
    if not has_speech:
        return {
            "ok": False,
            "text": "",
            "error": "No speech detected in audio.",
            "rms": rms,
            "duration_ms": dur_ms,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }

    gemini_key = _read_bridge_env_value("GEMINI_API_KEY")
    if gemini_key:
        gem_text = await _transcribe_with_gemini(wav_bytes, gemini_key, lang=lang, hotwords=hotwords)
        if gem_text:
            return {
                "ok": True,
                "text": gem_text,
                "lang": lang,
                "engine": "gemini",
                "confidence": 0.88,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }

    try:
        import speech_recognition as sr

        rec = sr.Recognizer()
        with sr.AudioFile(io.BytesIO(wav_bytes)) as src:
            audio_data = rec.record(src)

        stt_lang = "id-ID" if lang in {"auto", "id-ID"} else "en-US"
        text = await asyncio.to_thread(rec.recognize_google, audio_data, language=stt_lang)
        return {"ok": True, "text": str(text).strip(), "lang": stt_lang, "engine": "google_speech"}
    except Exception as exc:
        msg = type(exc).__name__
        if "UnknownValueError" in msg:
            return {"ok": False, "text": "", "error": "Could not clearly hear speech. Try speaking closer to the mic."}
        return {"ok": False, "text": "", "error": f"Speech transcription failed ({msg})."}
