"""Inline chat attachment analyzer (images with spatial tiling, video frames+audio, audio STT, PDF/Office/text).

Extracted from `friday_chat.py` to isolate multimodal media processing behind explicit,
testable dependency-injection seams.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx

from chat_execution import ExecutionBudget
from runtime_resources import ResourceAdmissionDenied

logger = logging.getLogger(__name__)


def _encode_pil_image(img: Any, *, prefer_png: bool = False) -> tuple[str, str]:
    """Encode a PIL Image to (mime_type, base64_str) with crisp quality and bounded size."""
    buf = io.BytesIO()
    if prefer_png:
        img.save(buf, format="PNG", optimize=True)
        return "image/png", base64.b64encode(buf.getvalue()).decode("ascii")
    rgb = img.convert("RGB") if getattr(img, "mode", "") != "RGB" else img
    rgb.save(buf, format="JPEG", quality=92, optimize=True)
    return "image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii")


def _prepare_vision_image_tiles(
    raw_bytes: bytes,
    mime_type: str,
    b64_fallback: str,
    filename: str,
) -> tuple[list[tuple[str, str, str]], str]:
    """Build overview + zoomed spatial tiles for wide/tall/dense images (HUDs, screenshots, charts).

    Returns ([(mime, b64, label), ...], meta_summary). Always caps to <= 4 tiles.
    """
    default_tile = (mime_type or "image/png", b64_fallback, f"Full overview ({filename})")
    if not raw_bytes:
        return [default_tile], ""
    try:
        from PIL import Image
    except Exception:
        return [default_tile], ""

    try:
        with Image.open(io.BytesIO(raw_bytes)) as src:
            w, h = src.size
            if w <= 0 or h <= 0:
                return [default_tile], ""
            aspect = w / float(h)
            resampling = getattr(Image, "Resampling", Image).LANCZOS
            prefer_png = (mime_type or "").lower() == "image/png" and (w * h <= 900_000)

            # Overview frame (keep crisp up to 1600px longest side)
            if max(w, h) > 1600:
                scale = 1600.0 / max(w, h)
                overview_img = src.resize((max(1, int(w * scale)), max(1, int(h * scale))), resampling)
                ov_mime, ov_b64 = _encode_pil_image(overview_img, prefer_png=False)
            else:
                ov_mime, ov_b64 = mime_type or "image/png", b64_fallback

            tiles: list[tuple[str, str, str]] = [
                (ov_mime, ov_b64, f"Full overview ({w}x{h})"),
            ]

            def _add_crop(box: tuple[int, int, int, int], label: str) -> None:
                crop = src.crop(box)
                cw, ch = crop.size
                # Upscale compact HUD/icon strips so tiny icons & numbers stay legible
                if min(cw, ch) < 340 and max(cw, ch) < 1200:
                    up = min(2.2, 360.0 / max(1, min(cw, ch)))
                    crop = crop.resize((max(1, int(cw * up)), max(1, int(ch * up))), resampling)
                elif max(cw, ch) > 1280:
                    down = 1280.0 / max(cw, ch)
                    crop = crop.resize((max(1, int(cw * down)), max(1, int(ch * down))), resampling)
                c_mime, c_b64 = _encode_pil_image(crop, prefer_png=prefer_png)
                tiles.append((c_mime, c_b64, label))

            if aspect >= 2.05 and w >= 520:
                # Wide strip (e.g., game HUD, toolbar, wide chart): 3 overlapping horizontal zoom zones
                overlap = int(w * 0.08)
                third = w // 3
                _add_crop((0, 0, min(w, third + overlap), h), "Left zone (zoomed detail)")
                _add_crop((max(0, third - overlap), 0, min(w, 2 * third + overlap), h), "Center zone (zoomed detail)")
                _add_crop((max(0, 2 * third - overlap), 0, w, h), "Right zone (zoomed detail)")
            elif aspect <= 0.52 and h >= 720:
                # Tall screenshot (e.g., mobile screen, long thread, receipt): 3 overlapping vertical zones
                overlap = int(h * 0.08)
                third = h // 3
                _add_crop((0, 0, w, min(h, third + overlap)), "Top zone (zoomed detail)")
                _add_crop((0, max(0, third - overlap), w, min(h, 2 * third + overlap)), "Middle zone (zoomed detail)")
                _add_crop((0, max(0, 2 * third - overlap), w, h), "Bottom zone (zoomed detail)")
            elif w >= 1400 and h >= 900:
                # High-res desktop screenshot: add center + bottom-half detail crops
                _add_crop((w // 6, h // 6, (w * 5) // 6, (h * 5) // 6), "Center focus (zoomed detail)")
                _add_crop((0, h // 2, w, h), "Lower half (zoomed detail)")

            meta = f"{w}x{h}"
            if len(tiles) > 1:
                meta += f", {len(tiles) - 1} zoomed detail tiles"
            return tiles[:4], meta
    except Exception:
        return [default_tile], ""


async def _inspect_inline_with_router(
    mime_type: str,
    b64_data: str,
    filename: str,
    user_prompt: str,
    override_url: str | None = None,
    override_key: str | None = None,
    override_model: str | None = None,
    execution_budget: ExecutionBudget | None = None,
    additional_images: list[tuple[str, str, str]] | None = None,
) -> str:
    """Analyze uploaded image frames via Ariaseta with high-detail visual inspection; audio stays in Voice."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return ""
    provider = __import__('friday_chat').resolve_provider_config(override_url, override_key, override_model)
    if not provider.get("configured"):
        return ""
    base_url = str(provider["base_url"]).rstrip("/")
    api_key = str(provider["api_key"])
    vision_override = (os.getenv("FRIDAY_VISION_MODEL") or "").strip()
    base_models = list(provider.get("models") or ["deepseek-v4.1-flash:fast", "deepseek-v4.1-flash-1017", "deepseek-v4-flash", "deepseek-flash"])
    models = ([vision_override] + [m for m in base_models if m != vision_override]) if vision_override else base_models
    image_inputs = [(mime_type, b64_data, filename), *(additional_images or [])][:4]
    prompt_text = (
        f"Perform a thorough high-detail visual inspection of '{filename}' so Friday can answer Bleu's request accurately.\n"
        f"User question context: {user_prompt or 'Analyze everything visible in detail.'}\n"
        "Instructions:\n"
        "1. Identify the exact scene/interface type (e.g., game HUD, IDE/code, chart/diagram, spreadsheet, document, photo).\n"
        "2. Inspect visual icons, item slots, portraits, badges, bars, colors, and spatial zones left-to-right — do NOT rely only on text.\n"
        "3. Transcribe all visible numbers, stats, labels, code, error text, and formulas verbatim.\n"
        "4. If zoomed detail crops are provided, cross-check small icons/items against them and clearly note confidence if anything remains genuinely blurry."
    )
    content_parts: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
    for idx, (image_mime, image_b64, image_label) in enumerate(image_inputs, start=1):
        if len(image_inputs) > 1:
            content_parts.append({"type": "text", "text": f"[View {idx}: {image_label}]"})
        content_parts.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": f"data:{image_mime};base64,{image_b64}",
                    "detail": "high",
                },
            }
        )
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "aoi/1.0",
    }
    try:
        timeout = 24.0
        if execution_budget is not None:
            timeout = min(timeout, execution_budget.remaining_seconds())
            if timeout <= 0:
                return ""
        async with httpx.AsyncClient(timeout=timeout) as client:
            for model_id in models[:4]:
                output_limit = 1400
                if execution_budget is not None:
                    if not execution_budget.reserve_call("tool"):
                        break
                    request_id = execution_budget.current_request_id
                    output_limit = execution_budget.reserve_output_tokens(
                        model_id,
                        1400,
                        request_id=request_id,
                    )
                    if output_limit <= 0:
                        break
                payload = {
                    "model": model_id,
                    "temperature": 0.15,
                    "max_tokens": output_limit,
                    "messages": [
                        {
                            "role": "user",
                            "content": content_parts,
                        }
                    ],
                }
                try:
                    request_timeout = 22.0
                    request_kwargs: dict[str, Any] = {}
                    if execution_budget is not None:
                        request_timeout = min(22.0, execution_budget.remaining_seconds())
                        if request_timeout <= 0:
                            break
                        request_kwargs["timeout"] = request_timeout
                    resp = await client.post(
                        f"{base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                        **request_kwargs,
                    )
                    try:
                        response_payload = resp.json()
                    except ValueError:
                        response_payload = {}
                    choices = response_payload.get("choices") or [] if isinstance(response_payload, dict) else []
                    text = str((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
                    usage = response_payload.get("usage") if isinstance(response_payload, dict) else None
                    if execution_budget is not None and isinstance(usage, dict):
                        execution_budget.observe_usage(
                            model_id,
                            {
                                **usage,
                                "phase": "tool",
                                "call_kind": "attachment_vision",
                                "provider": "direct",
                                "status": "success" if resp.status_code == 200 and text else "failed_candidate",
                            },
                            request_id=request_id,
                        )
                    if resp.status_code != 200:
                        if execution_budget is not None and not execution_budget.should_continue(
                            task_complete=False,
                            unresolved=True,
                            evidence_gap=True,
                            progress_signature=None,
                            error=True,
                        ):
                            break
                        continue
                    if text:
                        if execution_budget is not None:
                            execution_budget.should_continue(
                                task_complete=False,
                                unresolved=True,
                                evidence_gap=True,
                                progress_signature=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                                error=False,
                            )
                        return text[:4500]
                    if execution_budget is not None and not execution_budget.should_continue(
                        task_complete=False,
                        unresolved=True,
                        evidence_gap=True,
                        progress_signature=None,
                        error=True,
                    ):
                        break
                except (httpx.RequestError, ValueError):
                    if execution_budget is not None and not execution_budget.should_continue(
                        task_complete=False,
                        unresolved=True,
                        evidence_gap=True,
                        progress_signature=None,
                        error=True,
                    ):
                        break
                    continue
    except Exception:
        return ""
    return ""


_MAX_CHAT_MEDIA_BYTES = 6 * 1024 * 1024
_MAX_VIDEO_DURATION_SECONDS = 180


async def _run_media_process(binary: str, arguments: list[str], raw_bytes: bytes, *, timeout: float) -> tuple[bytes, str]:
    """Run a short-lived ffmpeg tool with uploaded bytes on stdin and bounded output."""
    try:
        process = await asyncio.create_subprocess_exec(
            binary,
            *arguments,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(raw_bytes), timeout=timeout)
    except asyncio.TimeoutError:
        if "process" in locals() and process.returncode is None:
            process.kill()
            await process.wait()
        return b"", "media processing timed out"
    except OSError as exc:
        return b"", f"media processing unavailable ({type(exc).__name__})"
    if process.returncode != 0:
        return b"", (stderr.decode("utf-8", errors="replace")[-400:] or "media processing failed")
    if len(stdout) > 9 * 1024 * 1024:
        return b"", "media processing output exceeded its limit"
    return stdout, ""


async def _inspect_uploaded_video(
    raw_bytes: bytes,
    *,
    run_media_process_fn: Any | None = None,
    which_fn: Any | None = None,
) -> dict[str, Any]:
    """Extract up to three key frames and a bounded mono speech track without saving the upload."""
    _which = which_fn or shutil.which
    _run_media = run_media_process_fn or _run_media_process
    ffmpeg = _which("ffmpeg")
    ffprobe = _which("ffprobe")
    if not ffmpeg or not ffprobe:
        return {"ok": False, "error": "ffmpeg and ffprobe are required to inspect uploaded video."}
    if not raw_bytes or len(raw_bytes) > _MAX_CHAT_MEDIA_BYTES:
        return {"ok": False, "error": "Video must be non-empty and no larger than 6 MB."}

    probe_bytes, probe_error = await _run_media(
        ffprobe,
        ["-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", "-i", "pipe:0"],
        raw_bytes,
        timeout=8.0,
    )
    if probe_error:
        return {"ok": False, "error": "Could not read this video: " + probe_error}
    try:
        probe = json.loads(probe_bytes.decode("utf-8"))
        duration = float((probe.get("format") or {}).get("duration") or 0)
        streams = probe.get("streams") or []
    except (ValueError, TypeError, AttributeError):
        return {"ok": False, "error": "Could not read video duration or streams."}
    if duration <= 0:
        return {"ok": False, "error": "Video duration is unavailable."}
    if duration > _MAX_VIDEO_DURATION_SECONDS:
        return {"ok": False, "error": "Video is longer than 3 minutes; trim it and upload a shorter clip."}

    frame_times: list[float] = []
    for timestamp in (0.0, duration / 2.0, max(0.0, duration - 0.25)):
        stamp = round(timestamp, 1)
        if stamp not in frame_times:
            frame_times.append(stamp)
    frames: list[tuple[float, bytes]] = []
    for timestamp in frame_times:
        frame_bytes, _error = await _run_media(
            ffmpeg,
            [
                "-nostdin", "-v", "error", "-threads", "1", "-i", "pipe:0", "-ss", str(timestamp),
                "-frames:v", "1", "-vf", "scale='min(960,iw)':-2", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
            ],
            raw_bytes,
            timeout=8.0,
        )
        if frame_bytes:
            frames.append((timestamp, frame_bytes))

    has_audio = any(isinstance(stream, dict) and stream.get("codec_type") == "audio" for stream in streams)
    transcript = ""
    if has_audio:
        wav_bytes, _audio_error = await _run_media(
            ffmpeg,
            [
                "-nostdin", "-v", "error", "-threads", "1", "-i", "pipe:0", "-t", str(_MAX_VIDEO_DURATION_SECONDS),
                "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1",
            ],
            raw_bytes,
            timeout=14.0,
        )
        if wav_bytes:
            try:
                from voice_engine import transcribe_audio

                result = await transcribe_audio(wav_bytes, lang="auto")
                if result.get("ok"):
                    transcript = str(result.get("text") or "").strip()[:5000]
            except Exception:
                transcript = ""
    return {
        "ok": bool(frames or transcript),
        "duration_sec": duration,
        "frames": frames,
        "transcript": transcript,
        "has_audio": has_audio,
    }


async def _transcribe_uploaded_audio(
    raw_bytes: bytes,
    resource_coordinator: Any | None = None,
) -> dict[str, Any]:
    if not raw_bytes or len(raw_bytes) > _MAX_CHAT_MEDIA_BYTES:
        return {"ok": False, "error": "Audio must be non-empty and no larger than 6 MB."}
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"ok": False, "error": "ffprobe is required to check uploaded audio duration."}
    probe_bytes, probe_error = await _run_media_process(
        ffprobe,
        ["-v", "error", "-show_entries", "format=duration", "-of", "json", "-i", "pipe:0"],
        raw_bytes,
        timeout=8.0,
    )
    try:
        duration = float((json.loads(probe_bytes.decode("utf-8")).get("format") or {}).get("duration") or 0)
    except (ValueError, TypeError, AttributeError):
        duration = 0
    if probe_error or duration <= 0:
        return {"ok": False, "error": "Could not read the uploaded audio duration or format."}
    if duration > 300:
        return {"ok": False, "error": "Audio is longer than 5 minutes; trim it and upload a shorter clip."}
    try:
        from voice_engine import transcribe_audio
        from runtime_resources import resource_admission

        with resource_admission(resource_coordinator, "chat_audio_attachment"):
            return await transcribe_audio(raw_bytes, lang="auto")
    except ResourceAdmissionDenied:
        return {"ok": False, "error": "Audio transcription skipped because the system is busy."}
    except Exception as exc:
        return {"ok": False, "error": f"Audio transcription failed ({type(exc).__name__})."}


async def _analyze_uploaded_video(
    raw_bytes: bytes,
    name: str,
    user_prompt: str,
    *,
    override_url: str | None,
    override_key: str | None,
    override_model: str | None,
    execution_budget: ExecutionBudget | None,
    resource_coordinator: Any | None,
    inspect_inline_fn: Any | None = None,
    inspect_video_fn: Any | None = None,
) -> str:
    try:
        from runtime_resources import resource_admission

        with resource_admission(resource_coordinator, "chat_video_attachment"):
            extracted = await (inspect_video_fn or _inspect_uploaded_video)(raw_bytes)
    except ResourceAdmissionDenied:
        return f"### Video Attachment: {name}\n[Video analysis skipped: resource admission denied.]"
    if not extracted.get("ok"):
        return f"### Video Attachment: {name}\n[{extracted.get('error') or 'No frames or audio could be extracted.'}]"

    frames = extracted.get("frames") or []
    visual_notes = ""
    if frames:
        primary_time, primary_bytes = frames[0]
        extra = [
            ("image/jpeg", base64.b64encode(frame).decode("ascii"), f"{timestamp:.1f}s")
            for timestamp, frame in frames[1:]
        ]
        labels = ", ".join(f"{timestamp:.1f}s" for timestamp, _frame in frames)
        visual_notes = await (inspect_inline_fn or _inspect_inline_with_router)(
            "image/jpeg",
            base64.b64encode(primary_bytes).decode("ascii"),
            f"{name} (sample frames at {labels})",
            "Analyze this uploaded video using these sampled frames at " + labels + ". "
            "Describe visible actions and on-screen text only; state that these are sampled frames. " + (user_prompt or ""),
            override_url=override_url,
            override_key=override_key,
            override_model=override_model,
            execution_budget=execution_budget,
            additional_images=extra,
        )
    parts = [f"Duration: {float(extracted.get('duration_sec') or 0):.1f} seconds; inspected {len(frames)} sampled frame(s)."]
    if visual_notes:
        parts.append("**Visual observations (sampled frames):**\n" + visual_notes)
    elif frames:
        parts.append("Visual frame extraction succeeded, but the configured image model did not return an analysis.")
    transcript = str(extracted.get("transcript") or "").strip()
    if transcript:
        parts.append("**Speech transcript (Voice engine):**\n> " + transcript.replace("\n", "\n> "))
    elif extracted.get("has_audio"):
        parts.append("Speech transcription was unavailable or no speech was recognized.")
    return f"### Video Attachment: {name}\n" + "\n\n".join(parts)


async def _analyze_attachments(
    attachments: list[dict[str, Any]],
    user_prompt: str,
    override_url: str | None = None,
    override_key: str | None = None,
    override_model: str | None = None,
    execution_budget: ExecutionBudget | None = None,
    resource_coordinator: Any | None = None,
    *,
    inspect_inline_fn: Any | None = None,
    transcribe_audio_fn: Any | None = None,
    analyze_video_fn: Any | None = None,
) -> str:
    _inspect = inspect_inline_fn or _inspect_inline_with_router
    _transcribe = transcribe_audio_fn or _transcribe_uploaded_audio
    _analyze_video = analyze_video_fn or _analyze_uploaded_video
    """Extract text, images, audio, and video using the configured providers and bounded local media tools."""
    if not attachments:
        return ""
    sections: list[str] = []
    for att in attachments[:5]:
        name = str(att.get("name") or "attachment")[:120]
        mime = str(att.get("mime_type") or "").lower().strip()
        text_content = str(att.get("text_content") or "").strip()
        b64_raw = str(att.get("data_base64") or "").strip()
        if "," in b64_raw and b64_raw.startswith("data:"):
            b64_raw = b64_raw.split(",", 1)[1]

        if text_content:
            sections.append(f"### File: {name} ({mime or 'text'})\n```\n{text_content[:9000]}\n```")
            continue

        if not b64_raw:
            continue

        suffix = Path(name).suffix.lower()
        is_pdf = mime == "application/pdf" or suffix == ".pdf"
        is_image = mime.startswith("image/")
        is_video = mime.startswith("video/") or suffix in {".mp4", ".webm", ".mov", ".m4v", ".mkv"}
        is_audio = mime.startswith("audio/") or suffix in {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus"}

        try:
            raw_bytes = base64.b64decode(b64_raw, validate=False)
        except Exception:
            raw_bytes = b""

        if len(raw_bytes) > _MAX_CHAT_MEDIA_BYTES:
            sections.append(f"### File: {name}\n[File exceeds the 6 MB chat attachment processing limit.]" )
            continue

        if is_image:
            tiles, image_meta = await asyncio.to_thread(
                _prepare_vision_image_tiles,
                raw_bytes,
                mime or "image/png",
                b64_raw,
                name,
            )
            primary_mime, primary_b64, _primary_label = tiles[0]
            extra_tiles = tiles[1:]

            async def _run_local_ocr() -> tuple[str, str, bool]:
                if not raw_bytes:
                    return "", "", False
                try:
                    from ocr_engine import ocr_image_bytes

                    ocr_res = await asyncio.to_thread(
                        ocr_image_bytes,
                        raw_bytes,
                        resource_coordinator=resource_coordinator,
                    )
                    if ocr_res.get("ok") and ocr_res.get("text"):
                        return (
                            str(ocr_res["text"]).strip(),
                            f" ({ocr_res.get('engine', 'rapidocr')}, conf {ocr_res.get('avg_confidence', 0)})",
                            False,
                        )
                except ResourceAdmissionDenied:
                    return "", "", True
                except Exception:
                    return "", "", False
                return "", "", False

            (ocr_text, ocr_meta, ocr_denied), vision_notes = await asyncio.gather(
                _run_local_ocr(),
                _inspect(
                    primary_mime,
                    primary_b64,
                    name,
                    user_prompt,
                    override_url=override_url,
                    override_key=override_key,
                    override_model=override_model,
                    execution_budget=execution_budget,
                    additional_images=extra_tiles,
                ),
            )
            parts: list[str] = []
            if ocr_text:
                parts.append(f"**Verbatim Local OCR{ocr_meta}:**\n```\n{ocr_text[:6000]}\n```")
            elif ocr_denied:
                parts.append("**OCR skipped: resource admission denied.**")
            if vision_notes:
                parts.append(f"**High-Detail Visual Analysis (Ariaseta Router):**\n{vision_notes}")
            header_meta = f" ({image_meta})" if image_meta else ""
            if parts:
                sections.append(f"### Image Attachment: {name}{header_meta}\n" + "\n\n".join(parts))
            else:
                sections.append(
                    f"### Image Attached: {name} ({mime}{', ' + image_meta if image_meta else ''}) — no readable text detected via local OCR or router vision."
                )
            continue

        if is_pdf:
            from ocr_engine import extract_pdf_with_ocr

            try:
                pdf_res = await asyncio.to_thread(
                    extract_pdf_with_ocr,
                    raw_bytes,
                    resource_coordinator=resource_coordinator,
                )
            except ResourceAdmissionDenied:
                sections.append(f"### PDF Document: {name}\n[PDF extraction skipped: resource admission denied]")
                continue
            pdf_text = str(pdf_res.get("text") or "").strip()
            ocr_pages = int(pdf_res.get("pages_ocr") or 0)
            tag = f" (PyMuPDF + {ocr_pages} OCR page(s))" if ocr_pages > 0 else ""
            sections.append(
                f"### PDF Document: {name}{tag}\n{pdf_text[:9500] or '[No selectable or OCR text extracted from PDF]'}"
            )
            continue

        if is_video:
            if not raw_bytes:
                sections.append(f"### Video Attachment: {name}\n[Video data could not be decoded.]" )
                continue
            sections.append(await _analyze_video(
                raw_bytes,
                name,
                user_prompt,
                override_url=override_url,
                override_key=override_key,
                override_model=override_model,
                execution_budget=execution_budget,
                resource_coordinator=resource_coordinator,
            ))
            continue

        if is_audio:
            if not raw_bytes:
                sections.append(f"### Audio Attachment: {name}\n[Audio data could not be decoded.]" )
                continue
            transcript_result = await _transcribe(raw_bytes, resource_coordinator)
            transcript = str(transcript_result.get("text") or "").strip()
            if transcript_result.get("ok") and transcript:
                sections.append(
                    f"### Audio Attachment: {name}\n"
                    f"**Speech transcript (Voice engine; {transcript_result.get('engine', 'transcription')}):**\n"
                    + "\n".join("> " + line for line in transcript[:8000].splitlines())
                )
            else:
                error = str(transcript_result.get("error") or "No speech transcript was returned.")
                sections.append(f"### Audio Attachment: {name}\n[Transcription unavailable: {error}]")
            continue

        if raw_bytes and (mime.startswith("text/") or suffix in {".md", ".markdown", ".txt", ".csv", ".json", ".py", ".ts", ".tsx", ".js", ".jsx", ".sql", ".yaml", ".yml", ".log", ".sh", ".toml"}):
            decoded = raw_bytes.decode("utf-8", errors="replace").strip()
            sections.append(f"### File: {name} ({mime or 'text'})\n```\n{decoded[:9000]}\n```")
        elif raw_bytes:
            sections.append(f"### File: {name} ({mime or 'unknown binary'})\n[This binary file type is not supported for attachment analysis.]" )

    return "## USER ATTACHMENTS\n\n" + "\n\n".join(sections) if sections else ""


