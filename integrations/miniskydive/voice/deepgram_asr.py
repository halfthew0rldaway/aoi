"""Deepgram Nova-3 Streaming ASR Adapter for the Friday Local Voice Daemon.

Lifecycle & cost invariants:
- NEVER opens a paid Deepgram WebSocket during idle wake-word standby.
- Opens a WebSocket ONLY when `open_session()` is called (after local "Hey Friday" wake,
  explicit Push-to-Talk, or barge-in) and closes cleanly on `close_session()` (`silence_timeout`,
  `user_goodbye`, `stopped`, `emergency_stop`, or `privacy_pause`).
- Reuses canonical `bridge/deepgram_voice.py` (`DeepgramNova3TranscriptAccumulator`,
  `build_deepgram_keyterms`, `build_deepgram_listen_params`) — zero duplicate logic.
- Reconstructs complete utterances across `is_final` segments until `speech_final` / `UtteranceEnd`.
- Never treats interim transcripts as final commands and preserves raw transcript, interim text,
  finalized segments, word timing, confidence, and provider metadata.
- Reports separated STT session usage (connection_duration_ms, audio_duration_ms, latency,
  errors, cancellations) to local metrics and AOI `/api/voice/stt/usage`.
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import queue
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

_BRIDGE_DIR = Path(__file__).resolve().parents[3] / "bridge"
if str(_BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_BRIDGE_DIR))

from deepgram_voice import (  # noqa: E402
    DEEPGRAM_LISTEN_WS_URL,
    DeepgramNova3TranscriptAccumulator,
    DeepgramTranscriptUpdate,
    build_deepgram_keyterms,
    build_deepgram_listen_params,
    get_deepgram_api_key,
    get_deepgram_endpointing_ms,
    get_deepgram_project_id,
    get_deepgram_stt_fallback_policy,
    get_voice_provider_status,
    is_deepgram_voice_active,
)
from voice_usage_ledger import VOICE_USAGE_LEDGER  # noqa: E402

_LOG = logging.getLogger("friday.miniskydive.deepgram_asr")
SAMPLE_RATE = 16000


@dataclass
class DeepgramSttSessionStats:
    sessions_opened: int = 0
    sessions_closed: int = 0
    sessions_cancelled: int = 0
    sessions_errored: int = 0
    total_connection_ms: float = 0.0
    total_audio_ms: int = 0
    last_connect_ms: float | None = None
    last_first_partial_ms: float | None = None
    last_error: str | None = None
    last_provider_request_id: str = ""
    recent_sessions: collections.deque[dict[str, Any]] = field(
        default_factory=lambda: collections.deque(maxlen=20)
    )


class DeepgramNova3DaemonASR:
    """Thread-safe streaming Deepgram Nova-3 session manager for `VoiceDaemonCore`.

    The mic capture thread calls `feed_float32()` synchronously (non-blocking PCM queue push)
    and receives Deepgram callbacks (`on_event`) on a dedicated background asyncio thread ONLY
    while a session is open.
    """

    name = "deepgram_nova3_streaming"

    def __init__(
        self,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        endpointing_ms: int | None = None,
        language: str | None = None,
    ) -> None:
        self._on_event = on_event
        self._endpointing_ms = endpointing_ms or get_deepgram_endpointing_ms()
        self._language = language or get_voice_provider_status().get("deepgram_stt_language") or "multi"
        self._keyterms: list[str] = build_deepgram_keyterms()
        self._aoi_base_url: str = ""
        self._aoi_token: str = ""

        self._lock = threading.Lock()
        self._active = False
        self._connected = False
        self._connecting = False
        self._session_id = ""
        self._conn_gen = 0
        self._pcm_q: queue.Queue[bytes | None] = queue.Queue(maxsize=240)
        self._stop_flag = threading.Event()
        self._cancel_flag = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._last_error: str | None = None
        self._audio_bytes_sent = 0
        self._session_opened_at = 0.0
        self._first_partial_ms: float | None = None
        self._acc = DeepgramNova3TranscriptAccumulator()
        self.stats = DeepgramSttSessionStats()

    def configure(
        self,
        *,
        keyterms: list[str] | None = None,
        app_names: list[str] | None = None,
        aliases: list[str] | None = None,
        endpointing_ms: int | None = None,
        language: str | None = None,
        aoi_base_url: str | None = None,
        aoi_token: str | None = None,
    ) -> None:
        with self._lock:
            if keyterms is not None or app_names is not None or aliases is not None:
                self._keyterms = build_deepgram_keyterms(
                    app_names=app_names,
                    aliases=aliases,
                    extra_terms=keyterms,
                )
            if endpointing_ms is not None:
                self._endpointing_ms = max(150, min(2000, int(endpointing_ms)))
            if language and language.strip():
                self._language = language.strip()
            if aoi_base_url is not None:
                self._aoi_base_url = aoi_base_url.strip().rstrip("/")
            if aoi_token is not None:
                self._aoi_token = aoi_token.strip()

    def is_enabled_and_configured(self) -> bool:
        return bool(is_deepgram_voice_active() and get_deepgram_api_key())

    def is_session_active(self) -> bool:
        with self._lock:
            return self._active

    def active_session_id(self) -> str:
        with self._lock:
            return self._session_id

    def is_connected(self) -> bool:
        with self._lock:
            return self._connected

    def is_connecting(self) -> bool:
        with self._lock:
            return self._connecting

    def _dispatch(self, evt: dict[str, Any]) -> None:
        cb = self._on_event
        if cb is not None:
            try:
                cb(evt)
            except Exception as exc:
                _LOG.warning("deepgram_asr_callback_error err=%s", exc)

    def open_session(self, *, session_id: str, reason: str = "wake_word") -> bool:
        """Open a live Deepgram Nova-3 WebSocket session (ONLY on active listening — NEVER idle)."""
        if not self.is_enabled_and_configured():
            self._last_error = "deepgram_not_configured"
            return False

        # Close any stale prior session cleanly before opening a new one
        self.close_session(reason="reopen", wait=False)

        with self._lock:
            self._pcm_q = queue.Queue(maxsize=240)
            self._stop_flag = threading.Event()
            self._cancel_flag = threading.Event()
            self._acc = DeepgramNova3TranscriptAccumulator()
            self._conn_gen += 1
            conn_gen = self._conn_gen
            self._active = True
            self._connecting = True
            self._connected = False
            self._session_id = session_id
            self._audio_bytes_sent = 0
            self._session_opened_at = time.perf_counter()
            self._first_partial_ms = None
            self._last_error = None
            self.stats.sessions_opened += 1

            t = threading.Thread(
                target=self._run_session_thread,
                args=(session_id, conn_gen, reason, self._pcm_q, self._stop_flag, self._cancel_flag),
                name=f"friday-dg-stt-{session_id[-6:]}-{conn_gen}",
                daemon=True,
            )
            self._worker_thread = t
            t.start()
        return True

    def feed_float32(self, samples: np.ndarray, *, sample_rate: int = SAMPLE_RATE) -> bool:
        """Non-blocking push of 16 kHz mono float32 audio converted to linear16 PCM bytes."""
        _ = sample_rate
        if samples.size == 0:
            return False
        with self._lock:
            if not self._active:
                return False
            q = self._pcm_q
        pcm16 = np.clip(samples * 32767.0, -32768.0, 32767.0).astype(np.int16).tobytes()
        try:
            q.put_nowait(pcm16)
            return True
        except queue.Full:
            try:
                q.get_nowait()
                q.put_nowait(pcm16)
            except Exception:
                pass
            return True

    def reset_utterance(self) -> None:
        with self._lock:
            self._acc.reset_utterance()

    def close_session(self, *, reason: str = "session_ended", cancel: bool = False, wait: bool = False) -> None:
        """Close active Deepgram WebSocket cleanly so zero paid connections stay open in standby."""
        with self._lock:
            if not self._active and self._worker_thread is None:
                return
            self._active = False
            self._connecting = False
            self._connected = False
            if cancel:
                self._cancel_flag.set()
            self._stop_flag.set()
            q = self._pcm_q
            t = self._worker_thread
            self._worker_thread = None

        try:
            q.put_nowait(None)
        except Exception:
            pass
        if wait and t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.6)

    def _run_session_thread(
        self,
        session_id: str,
        conn_gen: int,
        reason: str,
        pcm_q: queue.Queue[bytes | None],
        stop_flag: threading.Event,
        cancel_flag: threading.Event,
    ) -> None:
        try:
            asyncio.run(self._async_session(session_id, conn_gen, reason, pcm_q, stop_flag, cancel_flag))
        except Exception as exc:
            _LOG.warning("deepgram_stt_thread_error err=%s", exc)

    async def _async_session(
        self,
        session_id: str,
        conn_gen: int,
        reason: str,
        pcm_q: queue.Queue[bytes | None],
        stop_flag: threading.Event,
        cancel_flag: threading.Event,
    ) -> None:
        import websockets  # type: ignore

        api_key = get_deepgram_api_key()
        with self._lock:
            ep_ms = self._endpointing_ms
            lang = self._language or get_voice_provider_status().get("deepgram_stt_language") or "multi"
            terms = list(self._keyterms)
            acc = self._acc

        params = build_deepgram_listen_params(
            language=lang,
            endpointing_ms=ep_ms,
            streaming=True,
            keyterms=terms,
        )
        ws_url = f"{DEEPGRAM_LISTEN_WS_URL}?{urllib.parse.urlencode(params)}"
        t_start = time.perf_counter()
        self._dispatch(
            {
                "type": "connecting_provider",
                "provider": "deepgram_nova3",
                "model": "nova-3",
                "endpointing_ms": ep_ms,
                "keyterms_count": len(terms),
                "reason": reason,
                "session_id": session_id,
            }
        )

        audio_bytes_sent = 0
        final_chars = 0
        dg_req_id = ""
        provider_dur_ms = 0
        first_partial_ms: float | None = None
        status = "completed"
        err_code: str | None = None

        try:
            async with websockets.connect(
                ws_url,
                additional_headers={"Authorization": f"Token {api_key}"},
                open_timeout=3.5,
                ping_interval=10.0,
                close_timeout=2.0,
            ) as ws:
                conn_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
                should_abort_early = False
                with self._lock:
                    if stop_flag.is_set() or self._conn_gen != conn_gen:
                        should_abort_early = True
                    else:
                        self._connecting = False
                        self._connected = True
                        self.stats.last_connect_ms = conn_ms
                if should_abort_early:
                    # NEVER await network ws.close() while holding self._lock!
                    await ws.close()
                    return

                self._dispatch(
                    {
                        "type": "provider_connected",
                        "provider": "deepgram_nova3",
                        "model": "nova-3",
                        "connect_ms": conn_ms,
                        "endpointing_ms": ep_ms,
                        "session_id": session_id,
                    }
                )

                async def _sender() -> None:
                    nonlocal audio_bytes_sent
                    last_send = time.monotonic()
                    while not stop_flag.is_set():
                        try:
                            chunk = await asyncio.to_thread(pcm_q.get, True, 0.08)
                        except queue.Empty:
                            # Send KeepAlive every 4s only while an active conversation session is open
                            if (time.monotonic() - last_send) >= 4.0:
                                try:
                                    await ws.send(json.dumps({"type": "KeepAlive"}))
                                    last_send = time.monotonic()
                                except Exception:
                                    break
                            continue
                        if chunk is None:
                            break
                        try:
                            await ws.send(chunk)
                            audio_bytes_sent += len(chunk)
                            last_send = time.monotonic()
                        except Exception:
                            break
                    # On explicit cancel/Stop/mute, do NOT send CloseStream (which triggers
                    # Deepgram to flush a stale final transcript after the user stopped!).
                    if not cancel_flag.is_set():
                        try:
                            await ws.send(json.dumps({"type": "CloseStream"}))
                        except Exception:
                            pass

                async def _receiver() -> None:
                    nonlocal dg_req_id, provider_dur_ms, first_partial_ms, final_chars
                    async for raw in ws:
                        if stop_flag.is_set() or cancel_flag.is_set() or self._conn_gen != conn_gen:
                            break
                        if isinstance(raw, bytes):
                            continue
                        try:
                            obj = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        upd: DeepgramTranscriptUpdate | None = acc.feed_message(obj)
                        if upd is None:
                            continue
                        if upd.event_kind == "metadata":
                            dg_req_id = str(upd.provider_metadata.get("request_id") or dg_req_id)
                            dur_s = upd.provider_metadata.get("duration_sec")
                            if isinstance(dur_s, (int, float)) and dur_s > 0:
                                provider_dur_ms = int(round(dur_s * 1000.0))
                            continue
                        if upd.event_kind == "vad_speech_started":
                            self._dispatch(
                                {
                                    "type": "vad_speech_started",
                                    "provider": "deepgram_nova3",
                                    "session_id": session_id,
                                }
                            )
                            continue

                        if first_partial_ms is None and upd.raw_transcript:
                            first_partial_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
                            self.stats.last_first_partial_ms = first_partial_ms

                        elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
                        if upd.event_kind == "utterance_final":
                            final_chars += len(upd.full_utterance)
                            self._dispatch(
                                {
                                    "type": "deepgram_final",
                                    "provider": "deepgram_nova3",
                                    "model": "nova-3",
                                    "text": upd.full_utterance,
                                    "raw_text": upd.raw_transcript,
                                    "interim_text": "",
                                    "finalized_segments": upd.finalized_segments,
                                    "speech_final": True,
                                    "confidence": upd.confidence,
                                    "words": upd.words,
                                    "provider_metadata": upd.provider_metadata,
                                    "elapsed_ms": elapsed_ms,
                                    "session_id": session_id,
                                }
                            )
                        else:
                            self._dispatch(
                                {
                                    "type": "deepgram_partial",
                                    "provider": "deepgram_nova3",
                                    "model": "nova-3",
                                    "text": upd.raw_transcript,
                                    "raw_text": upd.raw_transcript,
                                    "interim_text": upd.interim_transcript,
                                    "finalized_segments": upd.finalized_segments,
                                    "is_final_segment": upd.is_final,
                                    "speech_final": False,
                                    "confidence": upd.confidence,
                                    "words": upd.words,
                                    "provider_metadata": upd.provider_metadata,
                                    "elapsed_ms": elapsed_ms,
                                    "session_id": session_id,
                                }
                            )

                t_send = asyncio.create_task(_sender())
                t_recv = asyncio.create_task(_receiver())
                done, pending = await asyncio.wait(
                    {t_send, t_recv},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if t_send in done and t_recv in pending:
                    # Wait briefly for Deepgram's final Results/close after CloseStream;
                    # NEVER hang indefinitely if the remote socket stalls on shutdown.
                    try:
                        await asyncio.wait_for(asyncio.shield(t_recv), timeout=0.8)
                    except (asyncio.TimeoutError, Exception):
                        t_recv.cancel()
                        try:
                            await t_recv
                        except (asyncio.CancelledError, Exception):
                            pass
                elif t_recv in done and t_send in pending:
                    t_send.cancel()
                    try:
                        await t_send
                    except (asyncio.CancelledError, Exception):
                        pass
                    # Remote WS closed cleanly without raising while session was still active:
                    # notify daemon immediately so it never stays silently stuck in listening!
                    if not stop_flag.is_set() and not cancel_flag.is_set() and self._conn_gen == conn_gen:
                        flushed = acc.flush_pending()
                        if flushed and flushed.full_utterance:
                            final_chars += len(flushed.full_utterance)
                            self._dispatch(
                                {
                                    "type": "deepgram_final",
                                    "provider": "deepgram_nova3",
                                    "model": "nova-3",
                                    "text": flushed.full_utterance,
                                    "raw_text": flushed.raw_transcript,
                                    "interim_text": "",
                                    "finalized_segments": flushed.finalized_segments,
                                    "speech_final": True,
                                    "confidence": flushed.confidence,
                                    "words": flushed.words,
                                    "provider_metadata": flushed.provider_metadata,
                                    "elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
                                    "session_id": session_id,
                                }
                            )
                        status = "error"
                        err_code = "unexpected_ws_close"
                        self._last_error = "deepgram_stream_closed_unexpectedly"
                        self.stats.last_error = self._last_error
                        self._dispatch(
                            {
                                "type": "provider_disconnected",
                                "provider": "deepgram_nova3",
                                "error": self._last_error,
                                "fallback_policy": get_deepgram_stt_fallback_policy(),
                                "session_id": session_id,
                            }
                        )
                        return

                if not cancel_flag.is_set() and not stop_flag.is_set() and self._conn_gen == conn_gen:
                    flushed = acc.flush_pending()
                    if flushed and flushed.full_utterance:
                        final_chars += len(flushed.full_utterance)
                        self._dispatch(
                            {
                                "type": "deepgram_final",
                                "provider": "deepgram_nova3",
                                "model": "nova-3",
                                "text": flushed.full_utterance,
                                "raw_text": flushed.raw_transcript,
                                "interim_text": "",
                                "finalized_segments": flushed.finalized_segments,
                                "speech_final": True,
                                "confidence": flushed.confidence,
                                "words": flushed.words,
                                "provider_metadata": flushed.provider_metadata,
                                "elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
                                "session_id": session_id,
                            }
                        )
                else:
                    status = "cancelled"
        except Exception as exc:
            status = "error"
            err_code = type(exc).__name__
            self._last_error = f"{type(exc).__name__}: {str(exc)[:120]}"
            self.stats.last_error = self._last_error
            self.stats.sessions_errored += 1
            if not stop_flag.is_set() and self._conn_gen == conn_gen:
                self._dispatch(
                    {
                        "type": "provider_disconnected",
                        "provider": "deepgram_nova3",
                        "error": self._last_error,
                        "fallback_policy": get_deepgram_stt_fallback_policy(),
                        "session_id": session_id,
                    }
                )
        finally:
            total_conn_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
            calc_audio_ms = int(round((audio_bytes_sent / 32000.0) * 1000.0))
            eff_audio_ms = provider_dur_ms or calc_audio_ms
            with self._lock:
                # Only clear shared connection flags if this worker still owns the current generation;
                # prevents an older closing WS with the same session_id from killing a fresh follow-up session!
                if self._conn_gen == conn_gen:
                    self._connected = False
                    self._connecting = False
                    self._active = False
                self.stats.sessions_closed += 1
                if status == "cancelled":
                    self.stats.sessions_cancelled += 1
                self.stats.total_connection_ms = round(self.stats.total_connection_ms + total_conn_ms, 1)
                self.stats.total_audio_ms += eff_audio_ms
                if dg_req_id:
                    self.stats.last_provider_request_id = dg_req_id
                rec = {
                    "session_id": session_id,
                    "provider": "deepgram_nova3",
                    "model": "nova-3",
                    "project_id": get_deepgram_project_id(),
                    "connection_duration_ms": total_conn_ms,
                    "audio_duration_ms": eff_audio_ms,
                    "transcript_chars": final_chars,
                    "first_partial_ms": first_partial_ms,
                    "status": status,
                    "error_code": err_code,
                    "provider_request_id": dg_req_id,
                    "ts_ms": int(time.time() * 1000),
                }
                self.stats.recent_sessions.append(rec)

            # Persist usage & report to AOI off-thread so close_session never stalls wake rearming!
            def _bg_persist_usage(rec_copy: dict[str, Any], lang_val: str) -> None:
                try:
                    VOICE_USAGE_LEDGER.record_stt_session(
                        provider="deepgram_nova3",
                        model_id="nova-3",
                        project_id=str(rec_copy.get("project_id") or ""),
                        language=lang_val,
                        streaming=True,
                        connection_duration_ms=float(rec_copy.get("connection_duration_ms") or 0.0),
                        audio_duration_ms=int(rec_copy.get("audio_duration_ms") or 0),
                        transcript_chars=int(rec_copy.get("transcript_chars") or 0),
                        first_partial_ms=rec_copy.get("first_partial_ms"),
                        latency_ms=float(rec_copy.get("connection_duration_ms") or 0.0),
                        status=str(rec_copy.get("status") or "completed"),
                        error_code=rec_copy.get("error_code"),
                        provider_request_id=str(rec_copy.get("provider_request_id") or ""),
                        session_id=str(rec_copy.get("session_id") or ""),
                        surface="desktop_daemon",
                    )
                except Exception:
                    pass
                base = self._aoi_base_url
                if not base:
                    return
                try:
                    import httpx

                    headers: dict[str, str] = {"Content-Type": "application/json"}
                    if self._aoi_token:
                        headers["Authorization"] = f"Bearer {self._aoi_token}"
                    with httpx.Client(timeout=3.0) as client:
                        client.post(
                            f"{base}/api/voice/stt/usage",
                            headers=headers,
                            json={
                                "provider": "deepgram_nova3",
                                "model_id": "nova-3",
                                "project_id": rec_copy.get("project_id") or "",
                                "language": lang_val,
                                "streaming": True,
                                "connection_duration_ms": rec_copy.get("connection_duration_ms") or 0.0,
                                "audio_duration_ms": rec_copy.get("audio_duration_ms") or 0,
                                "transcript_chars": rec_copy.get("transcript_chars") or 0,
                                "first_partial_ms": rec_copy.get("first_partial_ms"),
                                "latency_ms": rec_copy.get("connection_duration_ms"),
                                "status": rec_copy.get("status") or "completed",
                                "error_code": rec_copy.get("error_code"),
                                "provider_request_id": rec_copy.get("provider_request_id") or "",
                                "session_id": rec_copy.get("session_id") or "",
                                "surface": "desktop_daemon",
                            },
                        )
                except Exception:
                    pass

            threading.Thread(
                target=_bg_persist_usage,
                args=(dict(rec), lang),
                name="friday-dg-usage",
                daemon=True,
            ).start()

    async def _report_usage_to_aoi(self, rec: dict[str, Any], lang: str) -> None:
        base = self._aoi_base_url
        if not base:
            return
        try:
            import httpx

            headers: dict[str, str] = {"Content-Type": "application/json"}
            if self._aoi_token:
                headers["Authorization"] = f"Bearer {self._aoi_token}"
            async with httpx.AsyncClient(timeout=4.0) as client:
                await client.post(
                    f"{base}/api/voice/stt/usage",
                    headers=headers,
                    json={
                        "provider": "deepgram_nova3",
                        "model_id": "nova-3",
                        "project_id": rec.get("project_id") or "",
                        "language": lang,
                        "streaming": True,
                        "connection_duration_ms": rec.get("connection_duration_ms") or 0.0,
                        "audio_duration_ms": rec.get("audio_duration_ms") or 0,
                        "transcript_chars": rec.get("transcript_chars") or 0,
                        "first_partial_ms": rec.get("first_partial_ms"),
                        "latency_ms": rec.get("connection_duration_ms"),
                        "status": rec.get("status") or "completed",
                        "error_code": rec.get("error_code"),
                        "provider_request_id": rec.get("provider_request_id") or "",
                        "session_id": rec.get("session_id") or "",
                        "surface": "desktop_daemon",
                    },
                )
        except Exception:
            pass

    def status(self) -> dict[str, Any]:
        pstat = get_voice_provider_status()
        with self._lock:
            return {
                "provider": "deepgram_nova3",
                "model": "nova-3",
                "language": self._language,
                "endpointing_ms": self._endpointing_ms,
                "keyterms_count": len(self._keyterms),
                "configured": bool(get_deepgram_api_key()),
                "active": self._active,
                "connecting": self._connecting,
                "connected": self._connected,
                "fallback_policy": pstat["stt_fallback_policy"],
                "project_id": pstat["deepgram_project_id"],
                "sessions_opened": self.stats.sessions_opened,
                "sessions_closed": self.stats.sessions_closed,
                "sessions_cancelled": self.stats.sessions_cancelled,
                "sessions_errored": self.stats.sessions_errored,
                "total_connection_ms": self.stats.total_connection_ms,
                "total_audio_ms": self.stats.total_audio_ms,
                "last_connect_ms": self.stats.last_connect_ms,
                "last_first_partial_ms": self.stats.last_first_partial_ms,
                "last_error": self.stats.last_error,
                "recent_sessions": list(self.stats.recent_sessions)[-8:],
            }
