"""Audio-frame liveness tracking and controlled automatic self-recovery state machine.

Design invariants:
- Legitimate silence (low RMS while frames keep arriving and being processed) is ALWAYS healthy
  and NEVER triggers microphone or detector recovery.
- Separates capture stalls (no frames arriving from PortAudio/WASAPI) from inference/detector stalls
  (frames arriving cleanly, but wake detector consumer or ONNX inference stopped advancing).
- Recovers ONLY the affected subsystem (reinitializes capture only when capture/device failed;
  restarts wake detector only when detector/inference failed while capture is healthy).
- Verifies actual frame delivery AND detector inference progress (`VERIFY_FRAME_FLOW`) before
  returning to `HEALTHY`.
- Uses bounded retries and exponential backoff (`RECOVERY_FAILED -> BACKOFF_RETRY`) so repeated
  hardware failures never cause a restart loop.
"""
from __future__ import annotations

import collections
import threading
import time
from dataclasses import dataclass, field
from typing import Any


class RecoveryState:
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    STALLED_DETECTED = "STALLED_DETECTED"
    RECOVERY_DIAGNOSIS = "RECOVERY_DIAGNOSIS"
    REINITIALIZE_CAPTURE = "REINITIALIZE_CAPTURE"
    RESTART_DETECTOR = "RESTART_DETECTOR"
    VERIFY_FRAME_FLOW = "VERIFY_FRAME_FLOW"
    RECOVERY_FAILED = "RECOVERY_FAILED"
    BACKOFF_RETRY = "BACKOFF_RETRY"


class AudioCondition:
    OPERATIONAL = "operational"
    LEGITIMATE_SILENCE = "legitimate_silence"
    PAUSED_BY_POLICY = "paused_by_policy"
    MICROPHONE_DISCONNECTED = "microphone_disconnected"
    AUDIO_DEVICE_SUSPENDED = "audio_device_suspended"
    CAPTURE_THREAD_STALLED = "capture_thread_stalled"
    WAKE_DETECTOR_STALLED = "wake_detector_stalled"
    AUDIO_BUFFER_STALLED = "audio_buffer_stalled"
    INFERENCE_STOPPED = "inference_stopped"


@dataclass
class LivenessSnapshot:
    need_mic_open: bool
    wake_expected: bool
    stream_open: bool
    capture_thread_alive: bool
    inference_thread_alive: bool
    capture_thread_state: str
    inference_thread_state: str
    device_state: str
    kws_loaded: bool
    kws_error: str | None
    frame_seq: int
    processed_seq: int
    inference_seq: int
    last_frame_received_mono: float
    last_frame_received_ts_ms: int
    last_frame_processed_mono: float
    last_frame_processed_ts_ms: int
    last_inference_mono: float
    last_inference_ts_ms: int
    clap_seq: int
    last_clap_mono: float
    clap_error: str | None
    time_without_frames_ms: float | None
    time_without_processed_ms: float | None
    time_without_inference_ms: float | None
    buffer_occupancy: int
    buffer_capacity: int
    dropped_frames: int
    buffer_overruns: int
    stream_errors: int
    processing_latency_ms: float
    rms_db: float
    last_stream_error: str | None
    condition: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "need_mic_open": self.need_mic_open,
            "wake_expected": self.wake_expected,
            "stream_open": self.stream_open,
            "capture_thread_alive": self.capture_thread_alive,
            "inference_thread_alive": self.inference_thread_alive,
            "capture_thread_state": self.capture_thread_state,
            "inference_thread_state": self.inference_thread_state,
            "device_state": self.device_state,
            "kws_loaded": self.kws_loaded,
            "kws_error": self.kws_error,
            "frame_seq": self.frame_seq,
            "processed_seq": self.processed_seq,
            "inference_seq": self.inference_seq,
            "last_frame_received_ts_ms": self.last_frame_received_ts_ms,
            "last_frame_processed_ts_ms": self.last_frame_processed_ts_ms,
            "last_inference_ts_ms": self.last_inference_ts_ms,
            "clap_seq": self.clap_seq,
            "clap_error": self.clap_error,
            "time_without_frames_ms": self.time_without_frames_ms,
            "time_without_processed_ms": self.time_without_processed_ms,
            "time_without_inference_ms": self.time_without_inference_ms,
            "buffer_occupancy": self.buffer_occupancy,
            "buffer_capacity": self.buffer_capacity,
            "dropped_frames": self.dropped_frames,
            "buffer_overruns": self.buffer_overruns,
            "stream_errors": self.stream_errors,
            "processing_latency_ms": round(self.processing_latency_ms, 2),
            "rms_db": self.rms_db,
            "last_stream_error": self.last_stream_error,
            "condition": self.condition,
        }


class AudioLivenessTracker:
    """Lock-light frame delivery, buffer occupancy, and inference progress monitor."""

    def __init__(self, *, buffer_capacity: int = 64) -> None:
        self._lock = threading.Lock()
        self.buffer_capacity = max(8, int(buffer_capacity))
        self.frame_seq = 0
        self.processed_seq = 0
        self.inference_seq = 0
        self.last_frame_received_mono = 0.0
        self.last_frame_received_ts_ms = 0
        self.last_frame_processed_mono = 0.0
        self.last_frame_processed_ts_ms = 0
        self.last_inference_mono = 0.0
        self.last_inference_ts_ms = 0
        self.clap_seq = 0
        self.last_clap_mono = 0.0
        self.clap_error: str | None = None
        self.stream_opened_mono = 0.0
        self.capture_thread_state = "stopped"
        self.inference_thread_state = "stopped"
        self.device_state = "unknown"
        self.buffer_occupancy = 0
        self.dropped_frames = 0
        self.buffer_overruns = 0
        self.stream_errors = 0
        self.processing_latency_ms = 0.0
        self.last_stream_error: str | None = None

    def mark_stream_opened(self, now_mono: float | None = None) -> None:
        t = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            self.stream_opened_mono = t
            self.capture_thread_state = "running"
            self.device_state = "ready"
            self.last_stream_error = None

    def mark_stream_closed(self, *, device_state: str = "released", capture_state: str = "stopped") -> None:
        with self._lock:
            self.capture_thread_state = capture_state
            self.device_state = device_state
            self.buffer_occupancy = 0

    def mark_stream_error(self, error: str, *, device_state: str = "disconnected") -> None:
        with self._lock:
            self.stream_errors += 1
            self.last_stream_error = error[:180]
            self.device_state = device_state
            self.capture_thread_state = "unavailable"

    def record_frame_received(
        self,
        *,
        overflowed: bool = False,
        dropped: bool = False,
        occupancy: int = 0,
        now_mono: float | None = None,
        now_ts_ms: int | None = None,
    ) -> int:
        t = time.monotonic() if now_mono is None else now_mono
        ts = int(time.time() * 1000) if now_ts_ms is None else now_ts_ms
        with self._lock:
            self.frame_seq += 1
            self.last_frame_received_mono = t
            self.last_frame_received_ts_ms = ts
            self.buffer_occupancy = max(0, int(occupancy))
            if overflowed:
                self.buffer_overruns += 1
            if dropped:
                self.dropped_frames += 1
            if self.capture_thread_state in ("starting", "stalled", "recovering"):
                self.capture_thread_state = "running"
            return self.frame_seq

    def record_frame_processed(
        self,
        *,
        proc_ms: float,
        occupancy: int = 0,
        now_mono: float | None = None,
        now_ts_ms: int | None = None,
    ) -> int:
        t = time.monotonic() if now_mono is None else now_mono
        ts = int(time.time() * 1000) if now_ts_ms is None else now_ts_ms
        with self._lock:
            self.processed_seq += 1
            self.last_frame_processed_mono = t
            self.last_frame_processed_ts_ms = ts
            self.buffer_occupancy = max(0, int(occupancy))
            if self.processing_latency_ms <= 0.0:
                self.processing_latency_ms = float(proc_ms)
            else:
                self.processing_latency_ms = 0.85 * self.processing_latency_ms + 0.15 * float(proc_ms)
            if self.inference_thread_state in ("stopped", "stalled", "recovering"):
                self.inference_thread_state = "running"
            return self.processed_seq

    def record_inference_progress(
        self,
        *,
        now_mono: float | None = None,
        now_ts_ms: int | None = None,
    ) -> int:
        t = time.monotonic() if now_mono is None else now_mono
        ts = int(time.time() * 1000) if now_ts_ms is None else now_ts_ms
        with self._lock:
            self.inference_seq += 1
            self.last_inference_mono = t
            self.last_inference_ts_ms = ts
            return self.inference_seq

    def record_clap_progress(self, *, now_mono: float | None = None) -> int:
        t = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            self.clap_seq += 1
            self.last_clap_mono = t
            self.clap_error = None
            return self.clap_seq

    def mark_clap_error(self, error: str) -> None:
        with self._lock:
            self.clap_error = (error or "clap_detector_error")[:160]

    def clear_clap_error(self) -> None:
        with self._lock:
            self.clap_error = None

    def set_states(
        self,
        *,
        capture_thread_state: str | None = None,
        inference_thread_state: str | None = None,
        device_state: str | None = None,
    ) -> None:
        with self._lock:
            if capture_thread_state is not None:
                self.capture_thread_state = capture_thread_state
            if inference_thread_state is not None:
                self.inference_thread_state = inference_thread_state
            if device_state is not None:
                self.device_state = device_state

    def snapshot(
        self,
        *,
        now_mono: float | None = None,
        need_mic_open: bool,
        wake_expected: bool,
        stream_open: bool,
        capture_thread_alive: bool,
        inference_thread_alive: bool,
        kws_loaded: bool,
        kws_error: str | None,
        rms_db: float,
        capture_stall_ms: float = 3500.0,
        processing_stall_ms: float = 2500.0,
        inference_stall_ms: float = 35000.0,
    ) -> LivenessSnapshot:
        t = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            ref_open = self.stream_opened_mono if self.stream_opened_mono > 0 else t
            if self.last_frame_received_mono > 0:
                no_frame_ms: float | None = round(max(0.0, (t - self.last_frame_received_mono) * 1000.0), 1)
            elif stream_open:
                no_frame_ms = round(max(0.0, (t - ref_open) * 1000.0), 1)
            else:
                no_frame_ms = None

            if self.last_frame_processed_mono > 0:
                no_proc_ms: float | None = round(max(0.0, (t - self.last_frame_processed_mono) * 1000.0), 1)
            elif stream_open:
                no_proc_ms = round(max(0.0, (t - ref_open) * 1000.0), 1)
            else:
                no_proc_ms = None

            if self.last_inference_mono > 0:
                no_inf_ms: float | None = round(max(0.0, (t - self.last_inference_mono) * 1000.0), 1)
            else:
                no_inf_ms = None

            cond = classify_audio_condition(
                need_mic_open=need_mic_open,
                wake_expected=wake_expected,
                stream_open=stream_open,
                capture_thread_alive=capture_thread_alive,
                inference_thread_alive=inference_thread_alive,
                device_state=self.device_state,
                kws_loaded=kws_loaded,
                kws_error=kws_error,
                frame_seq=self.frame_seq,
                processed_seq=self.processed_seq,
                buffer_occupancy=self.buffer_occupancy,
                time_without_frames_ms=no_frame_ms,
                time_without_processed_ms=no_proc_ms,
                time_without_inference_ms=no_inf_ms,
                rms_db=rms_db,
                capture_stall_ms=capture_stall_ms,
                processing_stall_ms=processing_stall_ms,
                inference_stall_ms=inference_stall_ms,
            )

            return LivenessSnapshot(
                need_mic_open=need_mic_open,
                wake_expected=wake_expected,
                stream_open=stream_open,
                capture_thread_alive=capture_thread_alive,
                inference_thread_alive=inference_thread_alive,
                capture_thread_state=self.capture_thread_state,
                inference_thread_state=self.inference_thread_state,
                device_state=self.device_state,
                kws_loaded=kws_loaded,
                kws_error=kws_error,
                frame_seq=self.frame_seq,
                processed_seq=self.processed_seq,
                inference_seq=self.inference_seq,
                last_frame_received_mono=self.last_frame_received_mono,
                last_frame_received_ts_ms=self.last_frame_received_ts_ms,
                last_frame_processed_mono=self.last_frame_processed_mono,
                last_frame_processed_ts_ms=self.last_frame_processed_ts_ms,
                last_inference_mono=self.last_inference_mono,
                last_inference_ts_ms=self.last_inference_ts_ms,
                clap_seq=self.clap_seq,
                last_clap_mono=self.last_clap_mono,
                clap_error=self.clap_error,
                time_without_frames_ms=no_frame_ms,
                time_without_processed_ms=no_proc_ms,
                time_without_inference_ms=no_inf_ms,
                buffer_occupancy=self.buffer_occupancy,
                buffer_capacity=self.buffer_capacity,
                dropped_frames=self.dropped_frames,
                buffer_overruns=self.buffer_overruns,
                stream_errors=self.stream_errors,
                processing_latency_ms=self.processing_latency_ms,
                rms_db=rms_db,
                last_stream_error=self.last_stream_error,
                condition=cond,
            )


def classify_audio_condition(
    *,
    need_mic_open: bool,
    wake_expected: bool,
    stream_open: bool,
    capture_thread_alive: bool,
    inference_thread_alive: bool,
    device_state: str,
    kws_loaded: bool,
    kws_error: str | None,
    frame_seq: int,
    processed_seq: int,
    buffer_occupancy: int,
    time_without_frames_ms: float | None,
    time_without_processed_ms: float | None,
    time_without_inference_ms: float | None,
    rms_db: float,
    capture_stall_ms: float = 3500.0,
    processing_stall_ms: float = 2500.0,
    inference_stall_ms: float = 35000.0,
) -> str:
    """Distinguish legitimate silence from capture, device, buffer, and wake-detector stalls."""
    if not need_mic_open:
        return AudioCondition.PAUSED_BY_POLICY
    if device_state == "suspended":
        return AudioCondition.AUDIO_DEVICE_SUSPENDED
    if not stream_open or device_state in ("disconnected", "unavailable"):
        return AudioCondition.MICROPHONE_DISCONNECTED
    if not capture_thread_alive or (
        time_without_frames_ms is not None and time_without_frames_ms >= capture_stall_ms
    ):
        return AudioCondition.CAPTURE_THREAD_STALLED

    # Capture is actively delivering frames! Now inspect buffer & detector consumer progress.
    if not inference_thread_alive:
        return AudioCondition.WAKE_DETECTOR_STALLED
    if (
        frame_seq > processed_seq
        and buffer_occupancy >= 8
        and time_without_processed_ms is not None
        and time_without_processed_ms >= processing_stall_ms
    ):
        return AudioCondition.AUDIO_BUFFER_STALLED
    if time_without_processed_ms is not None and time_without_processed_ms >= processing_stall_ms:
        return AudioCondition.INFERENCE_STOPPED
    if wake_expected:
        if kws_error or not kws_loaded:
            return AudioCondition.WAKE_DETECTOR_STALLED
        if time_without_inference_ms is not None and time_without_inference_ms >= inference_stall_ms:
            return AudioCondition.INFERENCE_STOPPED

    # Frames are flowing AND processing AND wake inference is verified.
    # Low RMS is legitimate silence — NEVER a microphone failure!
    if rms_db <= -55.0:
        return AudioCondition.LEGITIMATE_SILENCE
    return AudioCondition.OPERATIONAL


@dataclass
class RecoveryDirective:
    action: str  # "none" | "reinitialize_capture" | "restart_detector"
    state: str
    prev_state: str
    changed: bool
    target_subsystem: str | None
    diagnosis: str
    attempts: int
    next_retry_in_ms: int | None
    verified_recovery: bool = False


class SelfRecoveryStateMachine:
    """Controlled, bounded, subsystem-targeted self-recovery state machine.

    State graph:
      HEALTHY -> DEGRADED -> STALLED_DETECTED -> RECOVERY_DIAGNOSIS
        -> REINITIALIZE_CAPTURE | RESTART_DETECTOR
        -> VERIFY_FRAME_FLOW
        -> HEALTHY | RECOVERY_FAILED -> BACKOFF_RETRY
    """

    def __init__(
        self,
        *,
        degraded_ms: float = 1500.0,
        capture_stall_ms: float = 3500.0,
        processing_stall_ms: float = 2500.0,
        inference_stall_ms: float = 35000.0,
        verify_timeout_s: float = 8.0,
        boot_grace_s: float = 15.0,
        max_consecutive_attempts: int = 5,
        base_backoff_s: float = 2.0,
        max_backoff_s: float = 30.0,
        exhausted_probe_s: float = 60.0,
    ) -> None:
        self.degraded_ms = degraded_ms
        self.capture_stall_ms = capture_stall_ms
        self.processing_stall_ms = processing_stall_ms
        self.inference_stall_ms = inference_stall_ms
        self.verify_timeout_s = verify_timeout_s
        self.boot_grace_s = max(0.0, float(boot_grace_s))
        self.max_consecutive_attempts = max(1, int(max_consecutive_attempts))
        self.base_backoff_s = base_backoff_s
        self.max_backoff_s = max_backoff_s
        self.exhausted_probe_s = exhausted_probe_s

        self._lock = threading.Lock()
        self.state: str = RecoveryState.HEALTHY
        self.target_subsystem: str | None = None
        self.diagnosis: str = "healthy"
        self.attempts: int = 0
        self.total_recoveries: int = 0
        self.boot_mono: float = time.monotonic()
        self.state_entered_mono: float = self.boot_mono
        self.verify_started_mono: float = 0.0
        self.verify_base_frame_seq: int = 0
        self.verify_base_processed_seq: int = 0
        self.verify_base_inference_seq: int = 0
        self.next_retry_mono: float = 0.0
        self.last_verified_recovery_ts_ms: int | None = None
        self.transitions: collections.deque[dict[str, Any]] = collections.deque(maxlen=24)

    def _set_state(self, next_state: str, now_mono: float, diagnosis: str) -> None:
        if next_state != self.state:
            self.transitions.append(
                {
                    "ts_ms": int(time.time() * 1000),
                    "from": self.state,
                    "to": next_state,
                    "subsystem": self.target_subsystem,
                    "diagnosis": diagnosis[:140],
                    "attempt": self.attempts,
                }
            )
            self.state = next_state
            self.state_entered_mono = now_mono
        self.diagnosis = diagnosis

    def reset_for_policy_pause(self, now_mono: float | None = None) -> None:
        t = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            self.attempts = 0
            self.target_subsystem = None
            self.next_retry_mono = 0.0
            self._set_state(RecoveryState.HEALTHY, t, "paused_by_policy")

    def mark_recovery_action_finished(
        self,
        *,
        frame_seq: int | None = None,
        processed_seq: int | None = None,
        inference_seq: int | None = None,
        now_mono: float | None = None,
    ) -> None:
        """Reset verification clock AFTER a synchronous recovery action (e.g. ONNX load) finishes."""
        t = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            if self.state in (
                RecoveryState.REINITIALIZE_CAPTURE,
                RecoveryState.RESTART_DETECTOR,
                RecoveryState.VERIFY_FRAME_FLOW,
            ):
                self.verify_started_mono = t
                if frame_seq is not None:
                    self.verify_base_frame_seq = frame_seq
                if processed_seq is not None:
                    self.verify_base_processed_seq = processed_seq
                if inference_seq is not None:
                    self.verify_base_inference_seq = max(0, inference_seq - 1)

    def mark_manual_or_device_trigger(self, trigger: str, now_mono: float | None = None) -> None:
        """Reset backoff immediately when Windows notifies us a device reappeared or system resumed."""
        t = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            if self.state in (RecoveryState.RECOVERY_FAILED, RecoveryState.BACKOFF_RETRY):
                self.next_retry_mono = t
                self.attempts = min(self.attempts, self.max_consecutive_attempts - 1)
                self._set_state(RecoveryState.STALLED_DETECTED, t, f"event:{trigger}")

    def _is_fully_healthy(self, snap: LivenessSnapshot) -> bool:
        if not snap.need_mic_open:
            return True
        if snap.condition not in (AudioCondition.OPERATIONAL, AudioCondition.LEGITIMATE_SILENCE):
            return False
        if not snap.stream_open or not snap.capture_thread_alive or not snap.inference_thread_alive:
            return False
        if snap.time_without_frames_ms is None or snap.time_without_frames_ms >= self.degraded_ms:
            return False
        if snap.time_without_processed_ms is not None and snap.time_without_processed_ms >= self.degraded_ms:
            return False
        if snap.wake_expected and (not snap.kws_loaded or snap.kws_error):
            return False
        return True

    def _diagnose_subsystem(self, snap: LivenessSnapshot, external_trigger: str | None) -> tuple[str, str]:
        if external_trigger in (
            "default_device_changed",
            "device_state_changed",
            "device_added",
            "device_removed",
            "system_resume",
            "sleep_resume",
            "stream_stalled_zeros",
            "config_reopen",
        ):
            return "capture", external_trigger
        if external_trigger == "detector_probe_failed":
            return "detector", "detector_probe_failed"

        if snap.condition in (
            AudioCondition.MICROPHONE_DISCONNECTED,
            AudioCondition.AUDIO_DEVICE_SUSPENDED,
            AudioCondition.CAPTURE_THREAD_STALLED,
        ):
            return "capture", snap.condition

        if snap.condition in (
            AudioCondition.WAKE_DETECTOR_STALLED,
            AudioCondition.AUDIO_BUFFER_STALLED,
            AudioCondition.INFERENCE_STOPPED,
        ):
            # Capture frames are still arriving -> recover detector ONLY, do NOT recreate healthy mic!
            return "detector", snap.condition

        return "capture", snap.condition or "unknown_stall"

    def _schedule_failure_backoff(self, now_mono: float, reason: str) -> None:
        self._set_state(RecoveryState.RECOVERY_FAILED, now_mono, reason)
        if self.attempts >= self.max_consecutive_attempts:
            delay = self.exhausted_probe_s
        else:
            delay = min(self.max_backoff_s, self.base_backoff_s * (2 ** max(0, self.attempts - 1)))
        self.next_retry_mono = now_mono + delay
        self._set_state(RecoveryState.BACKOFF_RETRY, now_mono, reason)

    def tick(
        self,
        snap: LivenessSnapshot,
        *,
        now_mono: float | None = None,
        external_trigger: str | None = None,
    ) -> RecoveryDirective:
        t = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            prev = self.state

            # Policy pause (mute, wake disabled, genuine lock screen) -> standby cleanly, no false recovery.
            if not snap.need_mic_open:
                self.attempts = 0
                self.target_subsystem = None
                self.next_retry_mono = 0.0
                self._set_state(RecoveryState.HEALTHY, t, AudioCondition.PAUSED_BY_POLICY)
                return RecoveryDirective(
                    action="none",
                    state=self.state,
                    prev_state=prev,
                    changed=self.state != prev,
                    target_subsystem=None,
                    diagnosis=self.diagnosis,
                    attempts=0,
                    next_retry_in_ms=None,
                )

            # Boot grace window while PortAudio opens and KWS preloads (even if audio frames
            # already started flowing before the 3.3M ONNX spotter finishes loading).
            if (
                external_trigger is None
                and self.state == RecoveryState.HEALTHY
                and self.boot_grace_s > 0.0
                and 0.0 <= (t - self.boot_mono) < self.boot_grace_s
                and snap.condition
                in (
                    AudioCondition.MICROPHONE_DISCONNECTED,
                    AudioCondition.CAPTURE_THREAD_STALLED,
                    AudioCondition.WAKE_DETECTOR_STALLED,
                    AudioCondition.AUDIO_BUFFER_STALLED,
                    AudioCondition.INFERENCE_STOPPED,
                )
            ):
                self.diagnosis = "boot_initializing"
                return RecoveryDirective(
                    action="none",
                    state=self.state,
                    prev_state=prev,
                    changed=False,
                    target_subsystem=None,
                    diagnosis="boot_initializing",
                    attempts=0,
                    next_retry_in_ms=None,
                )

            # Active verification window after a recovery command was dispatched
            if self.state in (
                RecoveryState.REINITIALIZE_CAPTURE,
                RecoveryState.RESTART_DETECTOR,
                RecoveryState.VERIFY_FRAME_FLOW,
            ):
                if self.state != RecoveryState.VERIFY_FRAME_FLOW:
                    self._set_state(RecoveryState.VERIFY_FRAME_FLOW, t, self.diagnosis)

                frames_advanced = snap.frame_seq > self.verify_base_frame_seq
                processed_advanced = snap.processed_seq > self.verify_base_processed_seq
                inference_ok = (not snap.wake_expected) or (
                    snap.kws_loaded
                    and not snap.kws_error
                    and (
                        snap.inference_seq > self.verify_base_inference_seq
                        or self.target_subsystem == "capture"
                    )
                )
                if (
                    snap.stream_open
                    and frames_advanced
                    and processed_advanced
                    and inference_ok
                    and snap.condition in (AudioCondition.OPERATIONAL, AudioCondition.LEGITIMATE_SILENCE)
                ):
                    self.attempts = 0
                    self.total_recoveries += 1
                    self.next_retry_mono = 0.0
                    self.last_verified_recovery_ts_ms = int(time.time() * 1000)
                    recovered_sub = self.target_subsystem
                    self.target_subsystem = None
                    self._set_state(RecoveryState.HEALTHY, t, "verified_frame_flow")
                    return RecoveryDirective(
                        action="none",
                        state=self.state,
                        prev_state=prev,
                        changed=True,
                        target_subsystem=recovered_sub,
                        diagnosis="verified_frame_flow",
                        attempts=0,
                        next_retry_in_ms=None,
                        verified_recovery=True,
                    )

                if (t - self.verify_started_mono) >= self.verify_timeout_s:
                    fail_reason = (
                        f"verify_timeout:{self.target_subsystem or 'capture'}"
                        f"(frames={snap.frame_seq - self.verify_base_frame_seq},"
                        f"proc={snap.processed_seq - self.verify_base_processed_seq},"
                        f"cond={snap.condition})"
                    )
                    self._schedule_failure_backoff(t, fail_reason)
                retry_ms = (
                    max(0, int(round((self.next_retry_mono - t) * 1000.0)))
                    if self.state == RecoveryState.BACKOFF_RETRY
                    else None
                )
                return RecoveryDirective(
                    action="none",
                    state=self.state,
                    prev_state=prev,
                    changed=self.state != prev,
                    target_subsystem=self.target_subsystem,
                    diagnosis=self.diagnosis,
                    attempts=self.attempts,
                    next_retry_in_ms=retry_ms,
                )

            # Backoff wait state: recover automatically if hardware self-healed, otherwise wait for timer
            if self.state in (RecoveryState.RECOVERY_FAILED, RecoveryState.BACKOFF_RETRY):
                if external_trigger is None and self._is_fully_healthy(snap):
                    self.attempts = 0
                    self.next_retry_mono = 0.0
                    self.target_subsystem = None
                    self._set_state(RecoveryState.HEALTHY, t, "self_healed")
                    return RecoveryDirective(
                        action="none",
                        state=self.state,
                        prev_state=prev,
                        changed=True,
                        target_subsystem=None,
                        diagnosis="self_healed",
                        attempts=0,
                        next_retry_in_ms=None,
                        verified_recovery=True,
                    )
                if external_trigger is None and t < self.next_retry_mono:
                    retry_ms = max(0, int(round((self.next_retry_mono - t) * 1000.0)))
                    return RecoveryDirective(
                        action="none",
                        state=self.state,
                        prev_state=prev,
                        changed=False,
                        target_subsystem=self.target_subsystem,
                        diagnosis=self.diagnosis,
                        attempts=self.attempts,
                        next_retry_in_ms=retry_ms,
                    )
                # Backoff expired (or external device/resume event arrived) -> run diagnosis & targeted recovery!

            # Normal healthy path
            if external_trigger is None and self._is_fully_healthy(snap):
                if self.state != RecoveryState.HEALTHY:
                    self.attempts = 0
                    self.target_subsystem = None
                    self._set_state(RecoveryState.HEALTHY, t, snap.condition)
                else:
                    self.diagnosis = snap.condition
                return RecoveryDirective(
                    action="none",
                    state=self.state,
                    prev_state=prev,
                    changed=self.state != prev,
                    target_subsystem=None,
                    diagnosis=self.diagnosis,
                    attempts=self.attempts,
                    next_retry_in_ms=None,
                )

            # Early degradation window before triggering recovery (avoids false recovery on brief jitter)
            is_stalled = external_trigger is not None or snap.condition not in (
                AudioCondition.OPERATIONAL,
                AudioCondition.LEGITIMATE_SILENCE,
            )
            if not is_stalled:
                # Frames slowed beyond degraded_ms but not yet stalled
                self._set_state(RecoveryState.DEGRADED, t, "frame_delivery_delayed")
                return RecoveryDirective(
                    action="none",
                    state=self.state,
                    prev_state=prev,
                    changed=self.state != prev,
                    target_subsystem=self.target_subsystem,
                    diagnosis=self.diagnosis,
                    attempts=self.attempts,
                    next_retry_in_ms=None,
                )

            # Stall confirmed -> STALLED_DETECTED -> RECOVERY_DIAGNOSIS -> targeted action!
            subsystem, diag = self._diagnose_subsystem(snap, external_trigger)
            self.target_subsystem = subsystem
            self._set_state(RecoveryState.STALLED_DETECTED, t, diag)
            self._set_state(RecoveryState.RECOVERY_DIAGNOSIS, t, diag)

            self.attempts += 1
            self.verify_started_mono = t
            self.verify_base_frame_seq = snap.frame_seq
            self.verify_base_processed_seq = snap.processed_seq
            self.verify_base_inference_seq = snap.inference_seq

            if subsystem == "detector":
                self._set_state(RecoveryState.RESTART_DETECTOR, t, diag)
                action = "restart_detector"
            else:
                self._set_state(RecoveryState.REINITIALIZE_CAPTURE, t, diag)
                action = "reinitialize_capture"

            return RecoveryDirective(
                action=action,
                state=self.state,
                prev_state=prev,
                changed=True,
                target_subsystem=subsystem,
                diagnosis=diag,
                attempts=self.attempts,
                next_retry_in_ms=None,
            )

    def status_dict(self, now_mono: float | None = None) -> dict[str, Any]:
        t = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            retry_ms = (
                max(0, int(round((self.next_retry_mono - t) * 1000.0)))
                if self.state == RecoveryState.BACKOFF_RETRY and self.next_retry_mono > t
                else None
            )
            return {
                "recovery_state": self.state,
                "target_subsystem": self.target_subsystem,
                "failure_diagnosis": self.diagnosis,
                "recovery_attempts": self.attempts,
                "max_consecutive_attempts": self.max_consecutive_attempts,
                "total_recoveries": self.total_recoveries,
                "next_retry_in_ms": retry_ms,
                "last_verified_recovery_ts_ms": self.last_verified_recovery_ts_ms,
                "transitions": list(self.transitions),
            }
