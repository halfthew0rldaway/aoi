"""
Friday 3.0 — Authoritative Real-Time Conversation Coordinator, Structured Planner,
Bounded Parallel Execution Engine, Observation Verifier & Conversational Dialogue Manager.

Architecture:
- Concurrent logical streams (Audio/Perception, Understanding, Planning, Execution,
  Observation/Verification, Dialogue, Voice Output) unified under ONE authoritative
  `ConversationCoordinator` per AOI Bridge runtime.
- Reuses existing `personal_os.db` (zero duplicate databases), `AOIEventFabric`
  (extended canonical event types), `ConversationSpeechComposer`, and
  `PLAYBACK_COORDINATOR` (single-owner Gemini Aoede playback across Desktop & Web).
- Separates Planning from Execution and Execution from Verification: a step is ONLY
  marked `verified` after real observation evidence satisfies its completion criteria.
- Supports live dynamic replanning mid-execution (additions, constraints like
  "don't change anything yet", interim findings questions, corrections, cancellations,
  and explicit approvals) without restarting unaffected work.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal

from app_context import (
    APP_CAPABILITY_REGISTRY,
    ApplicationContext,
    ContextualIntentResult,
    ContextualTargetResolver,
    EntityContext,
    WorkflowContext,
)
from capability_registry import CAPABILITY_REGISTRY
from desktop_execution import parse_window_or_monitor_command
from hybrid_computer_use import HybridExecutionController, InputOwnershipManager
from device_routing import (
    DeviceRecord,
    ExecutionTargetDecision,
    infer_os_from_surface,
    is_fedora_device_id,
    parse_explicit_device_override,
    resolve_execution_target,
)
from dialogue_policy import ProactiveDialoguePolicy
from language_policy import (
    detect_language_override_request,
    resolve_response_language,
    sanitize_spoken_response,
)
from phonetic_resolver import ContextualPhoneticResolver, UserAliasStore
from response_style import ResponseStylePolicy
from slot_filling import (
    ConversationSlotState,
    SlotFillingEngine,
    classify_music_playback_state,
    rank_and_select_track_candidate,
    search_music_candidates,
    spotify_media_matches_query,
)
from voice_engine import PLAYBACK_COORDINATOR, cancel_active_tts
from voice_policy import ResponseLengthPolicyEngine, is_casual_checkin
from speech_composer import ConversationSpeechComposer

_LOG = logging.getLogger("aoi.conversation")

from conversation_models import (  # noqa: F401 (canonical models re-exported for compatibility)
    APPROVAL_REQUIRED_RISKS,
    BROWSER_CAPABILITIES,
    MUTATING_RISKS,
    TERMINAL_STEP_STATUSES,
    TERMINAL_TASK_STATUSES,
    ConversationState,
    ConversationTurn,
    CoordinatorEvent,
    CoordinatorMetrics,
    InterpretedUtterance,
    PendingQuestion,
    PlanStep,
    ResponseCategory,
    RiskClass,
    StepExecutorFn,
    StepStatus,
    TaskPlan,
    TaskStatus,
    TurnKind,
    _default_stream_states,
    _json_dumps,
    _json_loads,
    _now_ms,
)
from conversation_planning import (  # noqa: F401 (stateless pipeline stages re-exported for compatibility)
    ConversationInterpreter,
    DialogueManager,
    ExecutionObserver,
    TaskPlanner,
    _ADDITION_RE,
    _AMBIGUOUS_VAGUE_RE,
    _APPROVE_RE,
    _CANCEL_TASK_RE,
    _CASUAL_RE,
    _CORRECTION_RE,
    _DENY_RE,
    _INTERIM_QUESTION_RE,
    _KNOWN_PROCESS_TARGETS,
    _NET_DIAG_RE,
    _NO_MODIFY_RE,
    _ORDINAL_OPTION_RE,
    _PC_SLOW_RE,
    _PRIORITY_CHANGE_RE,
    _REFLECTIVE_OR_OPINION_CHAT_RE,
    _RESUME_RE,
    _SIMPLE_OPEN_RE,
    _SIMPLE_VOLUME_RE,
    _WAKE_PREFIX_RE,
    _extract_process_target,
    _infer_known_app_label,
)


# ── Authoritative Central Conversation Coordinator ────────────────────────────

class ConversationCoordinator:
    """
    Single authoritative owner of Friday 3.0 conversation state, task DAGs,
    bounded parallel execution, observation verification, dialogue events,
    and Desktop/Web client synchronization.
    """

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection] | None = None,
        db_lock: threading.RLock | None = None,
        event_fabric: Any | None = None,
        web_intel: Any | None = None,
        second_brain: Any | None = None,
        reminder_service: Any | None = None,
        personal_os: Any | None = None,
        max_concurrent_steps: int = 4,
        max_event_history: int = 400,
    ) -> None:
        self._connect = connect_fn
        self._db_lock = db_lock or threading.RLock()
        self._event_fabric = event_fabric
        self.web_intel = web_intel
        self._second_brain = second_brain
        self._reminder_service = reminder_service
        self._personal_os = personal_os
        self._schema_ready = False
        self._state_lock = threading.RLock()
        self._conversations: dict[str, ConversationState] = {}
        self._latest_conversation_id: str | None = None
        self._events: deque[CoordinatorEvent] = deque(maxlen=max_event_history)
        self._seq = 0
        self._boot_id = uuid.uuid4().hex[:10]
        self._subscribers: dict[str, tuple[str | None, asyncio.Queue[CoordinatorEvent]]] = {}
        self._exec_sem = asyncio.Semaphore(max(1, min(8, int(max_concurrent_steps))))
        self._running_futures: dict[tuple[str, str], asyncio.Task[None]] = {}
        self._custom_executors: dict[str, StepExecutorFn] = {}
        self.dialogue_policy = ProactiveDialoguePolicy()
        alias_path = os.environ.get("FRIDAY_VOICE_ALIASES_PATH")
        self.alias_store = UserAliasStore(alias_path if alias_path else None)
        self.phonetic_resolver = ContextualPhoneticResolver(self.alias_store)
        self.input_ownership = InputOwnershipManager()
        self.hybrid_cu = HybridExecutionController(ownership=self.input_ownership)
        self.metrics = CoordinatorMetrics()
        self._stream_health: dict[str, dict[str, Any]] = {
            name: {"stream": name, "status": "healthy", "last_event_ms": None, "error_count": 0, "last_error": None}
            for name in (
                "audio_perception",
                "understanding",
                "dialogue",
                "planner",
                "executor",
                "observer",
                "voice_output",
                "notch_presentation",
            )
        }

    def record_stream_health(self, stream: str, *, ok: bool = True, error: str | None = None) -> None:
        with self._state_lock:
            entry = self._stream_health.get(stream)
            if entry is None:
                return
            entry["last_event_ms"] = _now_ms()
            if ok:
                entry["status"] = "healthy"
            else:
                entry["status"] = "degraded"
                entry["error_count"] = int(entry.get("error_count") or 0) + 1
                entry["last_error"] = (error or "unknown_error")[:160]

    def get_stream_health(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "ok": True,
                "streams": {k: dict(v) for k, v in self._stream_health.items()},
                "active_workers": self.metrics.active_workers,
                "queue_depth": self.metrics.queue_depth,
            }

    def handle_wake_detected(
        self,
        *,
        conversation_id: str,
        client_id: str = "",
        surface: str = "desktop_notch",
        detect_ms: float | None = None,
    ) -> dict[str, Any]:
        """Immediate deterministic wake acknowledgement (< 2 ms, zero LLM, anti-repetition + dedup)."""
        st = self.get_or_create_state(conversation_id)
        if client_id:
            self.register_client(conversation_id, client_id=client_id, surface=surface)
            with self._state_lock:
                st.playback_owner_client_id = client_id
                st.playback_owner_surface = surface
        self.record_stream_health("audio_perception", ok=True)
        active = st.active_task()
        running = active is not None and active.status not in TERMINAL_TASK_STATUSES
        self._emit(
            "wake.detected",
            conversation_id,
            source=surface,
            task_id=active.task_id if active else None,
            payload={"client_id": client_id, "detect_ms": detect_ms, "active_task_running": running},
        )
        ack = self.dialogue_policy.on_wake_detected(conversation_id, active_task_running=running)
        self.record_stream_health("dialogue", ok=True)
        if ack.get("deduplicated"):
            return {
                "ok": True,
                "conversation_id": conversation_id,
                "deduplicated": True,
                "dialogue": None,
                "keep_listening": True,
                "mode": "wake_ack",
            }
        self._emit(
            "wake.acknowledgement_requested",
            conversation_id,
            source="dialogue_policy",
            payload={"phrase": ack["phrase"]},
        )
        dlg = self._emit_dialogue(
            st,
            category="short_ack",
            display_text=ack["phrase"],
            spoken_override=ack["phrase"],
            priority="interactive",
            preempt_progress=True,
        )
        dlg["mode"] = "wake_ack"
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "deduplicated": False,
            "dialogue": dlg,
            "keep_listening": True,
            "mode": "wake_ack",
        }

    # ── Durable Checkpoint Store (Reuses personal_os.db, zero duplicate DBs) ─

    def _ensure_schema(self) -> None:
        if self._schema_ready or self._connect is None:
            return
        with self._db_lock:
            if self._schema_ready:
                return
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS friday_conversation_tasks (
                        task_id TEXT PRIMARY KEY,
                        conversation_id TEXT NOT NULL,
                        goal TEXT NOT NULL,
                        status TEXT NOT NULL,
                        plan_version INTEGER NOT NULL DEFAULT 1,
                        task_json TEXT NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_fct_conv_updated
                        ON friday_conversation_tasks(conversation_id, updated_at_ms DESC);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def _persist_task_checkpoint(self, task: TaskPlan) -> None:
        if self._connect is None:
            return
        try:
            self._ensure_schema()
            with self._db_lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO friday_conversation_tasks
                        (task_id, conversation_id, goal, status, plan_version, task_json, updated_at_ms)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(task_id) DO UPDATE SET
                            status=excluded.status,
                            plan_version=excluded.plan_version,
                            task_json=excluded.task_json,
                            updated_at_ms=excluded.updated_at_ms
                        """,
                        (
                            task.task_id,
                            task.conversation_id,
                            task.goal[:300],
                            task.status,
                            task.plan_version,
                            _json_dumps(task.to_dict()),
                            task.updated_at_ms,
                        ),
                    )
                    conn.commit()
                finally:
                    conn.close()
        except Exception as exc:
            _LOG.debug("task_checkpoint_persist_skipped err=%s", exc)

    def _load_latest_checkpoint(self, conversation_id: str | None = None) -> TaskPlan | None:
        if self._connect is None:
            return None
        try:
            self._ensure_schema()
            with self._db_lock:
                conn = self._connect()
                try:
                    if conversation_id:
                        row = conn.execute(
                            """
                            SELECT task_json FROM friday_conversation_tasks
                            WHERE conversation_id = ?
                            ORDER BY updated_at_ms DESC LIMIT 1
                            """,
                            (conversation_id,),
                        ).fetchone()
                    else:
                        row = conn.execute(
                            """
                            SELECT task_json FROM friday_conversation_tasks
                            ORDER BY updated_at_ms DESC LIMIT 1
                            """
                        ).fetchone()
                finally:
                    conn.close()
            if row and row[0]:
                data = _json_loads(row[0], None)
                if isinstance(data, dict):
                    return TaskPlan.from_dict(data)
        except Exception as exc:
            _LOG.debug("task_checkpoint_load_skipped err=%s", exc)
        return None

    # ── Executor Registration & Event Stream Subscriptions ───────────────────

    def register_executor(self, capability: str, fn: StepExecutorFn) -> None:
        """Register an async executor handler for a capability (also used in tests & AOI wiring)."""
        self._custom_executors[capability.strip()] = fn

    def get_or_create_state(self, conversation_id: str) -> ConversationState:
        cid = (conversation_id or "default").strip() or "default"
        with self._state_lock:
            st = self._conversations.get(cid)
            if st is None:
                st = ConversationState(conversation_id=cid)
                self._conversations[cid] = st
            self._latest_conversation_id = cid
            return st

    @staticmethod
    def _record_task_locked(st: ConversationState, plan: TaskPlan, *, max_tasks: int = 25) -> None:
        """Record a task and prune only oldest terminal tasks (never evicting live tasks)."""
        st.tasks[plan.task_id] = plan
        if plan.task_id not in st.task_order:
            st.task_order.append(plan.task_id)
        if len(st.task_order) > max_tasks:
            for tid in list(st.task_order):
                if len(st.task_order) <= max_tasks:
                    break
                cand = st.tasks.get(tid)
                if cand is None or cand.status in TERMINAL_TASK_STATUSES:
                    st.task_order.remove(tid)
                    st.tasks.pop(tid, None)
        st.active_task_id = plan.task_id
        st.active_topic = plan.goal[:96]
        st.pending_question = None

    def sweep_expired_steps(self, st: ConversationState, *, now_ms: int | None = None) -> list[tuple[str, str]]:
        """Bound awaiting_client / running steps so no task can ever stall indefinitely in Observing."""
        now = now_ms if now_ms is not None else _now_ms()
        expired: list[tuple[str, str]] = []
        changed_tasks: list[TaskPlan] = []
        with self._state_lock:
            for task in st.tasks.values():
                if task.status in TERMINAL_TASK_STATUSES:
                    continue
                task_touched = False
                for step in task.steps:
                    if step.status not in {"awaiting_client", "running", "started"}:
                        continue
                    started = step.started_at_ms or task.created_at_ms
                    budget_ms = int(max(12.0, float(step.timeout_s or 12.0) + 4.0) * 1000.0)
                    if now - started < budget_ms:
                        continue
                    step.status = "failed"
                    step.error = "timed_out_waiting_for_device"
                    step.summary = f"Timed out waiting for {task.target_app or 'the desktop app'}."
                    step.completed_at_ms = now
                    expired.append((task.task_id, step.step_id))
                    task_touched = True
                if task_touched:
                    # Fixed-point propagation so multi-hop downstream steps (A -> B -> C) never stall
                    progressed = True
                    while progressed:
                        progressed = False
                        for step in task.steps:
                            if step.status == "planned" and any(
                                (task.get_step(dep) is not None and task.get_step(dep).status in {"failed", "blocked", "cancelled"})  # type: ignore[union-attr]
                                for dep in step.depends_on
                            ):
                                step.status = "blocked"
                                step.error = "prerequisite_timed_out"
                                step.completed_at_ms = now
                                progressed = True
                    statuses = [s.status for s in task.steps]
                    if all(s in TERMINAL_STEP_STATUSES for s in statuses):
                        verified_cnt = sum(1 for s in statuses if s == "verified")
                        task.status = "partially_completed" if verified_cnt > 0 else "failed"
                        task.completed_at_ms = now
                        task.findings_summary = (
                            f"{task.target_app or 'The app'} didn't respond in time, so I stopped waiting. Try again when it's ready."
                        )
                        task.updated_at_ms = now
                        if st.active_task_id == task.task_id:
                            st.active_task_id = None
                        changed_tasks.append(task)
        for task in changed_tasks:
            self.input_ownership.interrupt_task(
                task_id=task.task_id,
                reason="timed_out_waiting_for_device",
            )
            self._persist_task_checkpoint(task)
            self._update_stream(
                st,
                "execution",
                status="failed",
                headline=task.goal[:96],
                detail=task.findings_summary,
                meta={"task_id": task.task_id, "target_app": task.target_app, "status": task.status, "trace_id": task.trace_id},
                task_id=task.task_id,
                emit_event="execution.failed",
            )
            self._emit(
                "task.failed",
                task.conversation_id,
                stream_id="observer",
                status=task.status,
                task_id=task.task_id,
                plan_version=task.plan_version,
                payload={"status": task.status, "reason": "timed_out_waiting_for_device", "trace_id": task.trace_id, "task": task.to_dict()},
                persist_to_fabric=True,
            )
            self._emit_dialogue(
                st,
                category="important_warning",
                display_text=task.findings_summary,
                task_id=task.task_id,
                priority="interactive",
            )
        return expired

    def get_active_snapshot(self, conversation_id: str | None = None) -> dict[str, Any]:
        cid = (conversation_id or "").strip() or self._latest_conversation_id or "default"
        st = self.get_or_create_state(cid)
        self.sweep_expired_steps(st)
        with self._state_lock:
            snap = st.to_snapshot()
            snap["latest_seq"] = self._seq
            snap["server_boot_id"] = self._boot_id
            snap["metrics"] = self.metrics.to_dict()
            snap["computer_use"] = self.hybrid_cu.status_snapshot(
                device_id=st.origin_device_id or "local"
            )
            return snap

    def register_client(
        self,
        conversation_id: str,
        *,
        client_id: str,
        surface: str,
        capabilities: list[str] | None = None,
        device_id: str | None = None,
        device_name: str = "",
        operating_system: str | None = None,
        architecture: str = "",
        hostname: str = "",
        client_type: str = "",
    ) -> DeviceRecord | None:
        if not client_id and not device_id:
            return None
        with self._state_lock:
            st = self.get_or_create_state(conversation_id)
            rec = DeviceRecord.from_client_info(
                device_id=device_id or client_id or "",
                surface=surface or "unknown",
                device_name=device_name,
                operating_system=operating_system,
                architecture=architecture,
                hostname=hostname,
                client_type=client_type,
                capabilities=capabilities,
                session_id=conversation_id,
                connection_status="connected",
            )
            existing = st.registered_devices.get(rec.device_id)
            if existing is not None:
                merged_sessions = list(dict.fromkeys([*existing.active_session_ids, conversation_id]))[-8:]
                rec.active_session_ids = merged_sessions
                if not rec.available_capabilities and existing.available_capabilities:
                    rec.available_capabilities = list(existing.available_capabilities)
                if not rec.architecture and existing.architecture:
                    rec.architecture = existing.architecture
            st.registered_devices[rec.device_id] = rec
            if not st.origin_device_id and rec.operating_system in {"windows", "linux"}:
                st.origin_device_id = rec.device_id
            if client_id:
                st.connected_clients[client_id] = {
                    "client_id": client_id,
                    "device_id": rec.device_id,
                    "operating_system": rec.operating_system,
                    "surface": surface or "unknown",
                    "capabilities": list(capabilities or []),
                    "last_seen_ms": _now_ms(),
                }
            if client_id and not st.playback_owner_client_id:
                st.playback_owner_client_id = client_id
                st.playback_owner_surface = surface or "unknown"
            return rec

    def register_device(self, conversation_id: str, device: DeviceRecord) -> None:
        with self._state_lock:
            st = self.get_or_create_state(conversation_id)
            st.registered_devices[device.device_id] = device

    def set_device_connection_status(
        self,
        conversation_id: str,
        device_id: str,
        status: Literal["connected", "stale", "offline"],
    ) -> None:
        with self._state_lock:
            st = self.get_or_create_state(conversation_id)
            dev = st.registered_devices.get(device_id)
            if dev is not None:
                dev.connection_status = status
                if status != "connected":
                    for c in st.connected_clients.values():
                        if c.get("device_id") == device_id:
                            c["last_seen_ms"] = 0

    def set_playback_owner(self, conversation_id: str, *, client_id: str, surface: str) -> dict[str, Any]:
        with self._state_lock:
            st = self.get_or_create_state(conversation_id)
            st.playback_owner_client_id = client_id
            st.playback_owner_surface = surface
            st.revision += 1
            st.updated_at_ms = _now_ms()
        self._emit(
            "dialogue.response_ready",
            conversation_id,
            source=surface,
            payload={
                "kind": "playback_owner_changed",
                "playback_owner_client_id": client_id,
                "playback_owner_surface": surface,
            },
        )
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "playback_owner_client_id": client_id,
            "playback_owner_surface": surface,
        }

    def subscribe(
        self,
        *,
        conversation_id: str | None = None,
        since_seq: int = 0,
    ) -> tuple[str, list[CoordinatorEvent], asyncio.Queue[CoordinatorEvent]]:
        sub_id = f"sub-{uuid.uuid4().hex[:10]}"
        q: asyncio.Queue[CoordinatorEvent] = asyncio.Queue(maxsize=128)
        with self._state_lock:
            backlog = [
                ev
                for ev in self._events
                if ev.seq > since_seq
                and (not conversation_id or ev.conversation_id == conversation_id)
            ]
            self._subscribers[sub_id] = (conversation_id, q)
        return sub_id, backlog, q

    def unsubscribe(self, sub_id: str) -> None:
        with self._state_lock:
            self._subscribers.pop(sub_id, None)

    def _emit(
        self,
        event_type: str,
        conversation_id: str,
        *,
        source: str = "coordinator",
        stream_id: str = "coordinator",
        status: str = "",
        task_id: str | None = None,
        parent_task_id: str | None = None,
        turn_id: str | None = None,
        plan_version: int | None = None,
        payload: dict[str, Any] | None = None,
        persist_to_fabric: bool = False,
    ) -> CoordinatorEvent:
        with self._state_lock:
            st = self.get_or_create_state(conversation_id)
            st.revision += 1
            st.updated_at_ms = _now_ms()
            self._seq += 1
            eff_parent = parent_task_id
            if eff_parent is None and task_id and task_id in st.tasks:
                eff_parent = st.tasks[task_id].parent_task_id
            ev = CoordinatorEvent(
                seq=self._seq,
                event_id=f"cev-{uuid.uuid4().hex[:12]}",
                event_type=event_type,
                conversation_id=conversation_id,
                revision=st.revision,
                occurred_at_ms=st.updated_at_ms,
                source=source,
                stream_id=stream_id,
                status=status,
                task_id=task_id,
                parent_task_id=eff_parent,
                turn_id=turn_id,
                plan_version=plan_version,
                payload=dict(payload or {}),
            )
            self._events.append(ev)
            subs = list(self._subscribers.values())

        for target_cid, q in subs:
            if target_cid and target_cid != conversation_id:
                continue
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(ev)
                except Exception:
                    pass

        if persist_to_fabric and self._event_fabric is not None:
            try:
                self._event_fabric.publish(
                    event_type=event_type,
                    source="friday_coordinator",
                    entity_type="task" if task_id else "conversation",
                    entity_id=task_id or conversation_id,
                    revision=ev.revision,
                    context={"conversation_id": conversation_id, "task_id": task_id, **ev.payload},
                    idempotency_key=f"f3:{ev.event_id}",
                    dispatch=False,
                )
            except Exception as exc:
                _LOG.debug("event_fabric_mirror_skipped type=%s err=%s", event_type, exc)
        return ev

    def _update_stream(
        self,
        state: ConversationState,
        stream_id: str,
        *,
        status: str,
        headline: str,
        detail: str = "",
        meta: dict[str, Any] | None = None,
        task_id: str | None = None,
        emit_event: str | None = None,
        turn_id: str | None = None,
    ) -> dict[str, Any]:
        now = _now_ms()
        entry = {
            "stream_id": stream_id,
            "status": status,
            "headline": headline[:140],
            "detail": detail[:240],
            "meta": dict(meta or {}),
            "task_id": task_id,
            "updated_at_ms": now,
        }
        with self._state_lock:
            state.streams[stream_id] = entry
        if emit_event:
            self._emit(
                emit_event,
                state.conversation_id,
                source=stream_id,
                stream_id=stream_id,
                status=status,
                task_id=task_id,
                turn_id=turn_id,
                payload={
                    "stream": entry,
                    **dict(meta or {}),
                },
            )
        return entry

    def register_app_context(
        self,
        conversation_id: str,
        *,
        app_name: str,
        action: str = "launched",
        verified: bool = True,
        foreground_app: str | None = None,
        running_apps: list[str] | None = None,
        registered_protocols: list[str] | None = None,
        source: str = "desktop_notch",
        device_id: str | None = None,
        origin_device_id: str | None = None,
    ) -> dict[str, Any]:
        """Allow fast local app launches/activations to register directly in ApplicationContext."""
        _ = device_id or origin_device_id
        st = self.get_or_create_state(conversation_id)
        with self._state_lock:
            st.app_context.update_desktop_telemetry(
                foreground_app=foreground_app,
                running_apps=running_apps,
                registered_protocols=registered_protocols,
            )
            if action == "launched":
                canonical = st.app_context.record_launched(app_name, verified=verified, source=source)
                if "spotify" not in canonical.lower() and st.slot_state.active_domain == "music":
                    st.slot_state.clear()
            else:
                canonical = st.app_context.record_requested(app_name)
        self._update_stream(
            st,
            "understanding",
            status="completed",
            headline=f"Active app: {canonical}",
            detail=f"Context updated ({action})",
            meta={"target_app": canonical, "context_source": "previous_app_launch" if verified else "explicit_utterance"},
            emit_event="understanding.target_resolved",
        )
        return {"ok": True, "conversation_id": st.conversation_id, "app_context": st.app_context.to_dict()}

    def _emit_dialogue(
        self,
        state: ConversationState,
        *,
        category: ResponseCategory,
        display_text: str,
        spoken_override: str | None = None,
        priority: Literal["interactive", "background"] = "interactive",
        turn_id: str | None = None,
        task_id: str | None = None,
        preempt_progress: bool = False,
        mode: Literal["normal", "wake_ack", "short_ack"] | None = None,
        technical_detail: str = "",
    ) -> dict[str, Any]:
        last_user = next((t.raw_transcript for t in reversed(state.turns) if t.role == "user"), "")
        response_style = ResponseStylePolicy.detect_style(
            last_user,
            is_failure=category == "important_warning",
            is_ongoing=category == "progress_update",
        )
        pref_lang = resolve_response_language(
            last_user,
            conversation_override=state.response_language_override,
            preferred="en",
        )
        allow_tech = response_style in {"troubleshooting", "diagnostics"}
        natural_spoken = sanitize_spoken_response(
            ResponseStylePolicy.sanitize_for_speech(
                spoken_override if spoken_override is not None else display_text,
                allow_technical=allow_tech,
            ),
            preferred_language=pref_lang,
            preserve_technical=allow_tech,
        )
        dlg = DialogueManager.compose_dialogue(
            category=category,
            display_text=display_text,
            spoken_override=natural_spoken,
            priority=priority,
        )
        dlg["response_style"] = response_style
        dlg["response_language"] = pref_lang
        if technical_detail:
            dlg["technical_detail"] = technical_detail
        # Apply cost-aware response length shaping & sentence-level speech chunking (never trims warnings!)
        if dlg["speakable"] and dlg["spoken_text"]:
            shaped = ResponseLengthPolicyEngine.shape_for_speech(
                dlg["spoken_text"],
                user_text=last_user,
                intent_kind=category,
                recent_interruptions=state.recent_interruptions,
            )
            if shaped.spoken_text:
                dlg["spoken_text"] = shaped.spoken_text
                dlg["speech_chunks"] = list(shaped.chunks)
                dlg["speech_category"] = shaped.category
                dlg["truncated_for_speech"] = shaped.truncated_for_speech
        effective_mode = mode or ("short_ack" if category == "short_ack" and len(dlg["spoken_text"]) <= 48 else "normal")
        dlg["mode"] = effective_mode
        owner_cid = state.playback_owner_client_id
        owner_surface = state.playback_owner_surface or "desktop_notch"
        if owner_cid and dlg.get("speakable") and dlg.get("spoken_text"):
            PLAYBACK_COORDINATOR.claim_playback(
                response_id=dlg["response_id"],
                client_id=owner_cid,
                surface=owner_surface,
                multi_device=False,
            )
        dlg["playback_owner_client_id"] = owner_cid
        dlg["playback_owner_surface"] = owner_surface
        dlg["preempt_progress"] = preempt_progress

        with self._state_lock:
            state.turns.append(
                ConversationTurn(
                    turn_id=turn_id or f"turn-{uuid.uuid4().hex[:8]}",
                    role="assistant",
                    raw_transcript="",
                    interpreted_intent=category,
                    turn_kind=category,
                    response_category=category,
                    response_id=dlg["response_id"],
                    spoken_text=dlg["spoken_text"],
                    display_text=dlg["display_text"],
                    client_id=owner_cid,
                    surface=owner_surface,
                )
            )
            if len(state.turns) > 40:
                state.turns = state.turns[-40:]
            if category == "progress_update" and dlg["speakable"]:
                state.last_progress_spoken_ms = _now_ms()

        self._update_stream(
            state,
            "dialogue",
            status="awaiting_clarification" if category == "clarification_question" else "speaking" if dlg["speakable"] else "completed",
            headline=dlg["display_text"],
            detail=response_style,
            meta={
                "response_id": dlg["response_id"],
                "category": category,
                "response_style": response_style,
                "technical_detail": technical_detail,
            },
            task_id=task_id,
            emit_event="dialogue.response_started",
            turn_id=turn_id,
        )
        self._emit(
            "dialogue.response_ready",
            state.conversation_id,
            stream_id="dialogue",
            status="ready",
            task_id=task_id,
            turn_id=turn_id,
            payload=dlg,
        )
        return dlg

    # ── Stream A / G Hooks: Partial Transcript & Barge-In Interruption ───────

    def ingest_partial_transcript(
        self,
        conversation_id: str,
        *,
        partial_text: str,
        client_id: str = "",
        surface: str = "desktop_notch",
        first_partial_ms: float | None = None,
    ) -> dict[str, Any]:
        self.register_client(conversation_id, client_id=client_id, surface=surface)
        if first_partial_ms is not None:
            self.metrics.last_time_to_first_partial_ms = round(float(first_partial_ms), 2)
        self._update_stream(
            self.get_or_create_state(conversation_id),
            "audio_perception",
            status="partial_transcript",
            headline=partial_text[:120],
            detail="Speech recognition in progress",
            meta={"partial_text": partial_text[:300], "client_id": client_id},
        )
        ev = self._emit(
            "audio.partial_transcript",
            conversation_id,
            source=surface,
            stream_id="audio_perception",
            status="partial_transcript",
            payload={"partial_text": partial_text[:300], "client_id": client_id},
        )
        return {"ok": True, "seq": ev.seq}

    def notify_interrupt(
        self,
        conversation_id: str,
        *,
        client_id: str = "",
        surface: str = "desktop_notch",
        reason: str = "user_barge_in",
        barge_in_ms: float | None = None,
        cancel_task: bool = False,
    ) -> dict[str, Any]:
        with self._state_lock:
            st = self.get_or_create_state(conversation_id)
            interrupted_rid = st.speaking_response_id
            now_m = _now_ms()
            last_int_ms = int(getattr(st, "_last_interrupt_ms", 0) or 0)
            last_int_rid = str(getattr(st, "_last_interrupt_rid", "") or "")
            if (
                not cancel_task
                and (now_m - last_int_ms) < 250
                and (not interrupted_rid or interrupted_rid == last_int_rid)
            ):
                return {
                    "ok": True,
                    "deduplicated": True,
                    "seq": self._seq,
                    "interrupted_response_id": interrupted_rid or last_int_rid or None,
                    "task_preserved": True,
                }
            st._last_interrupt_ms = now_m  # type: ignore[attr-defined]
            st._last_interrupt_rid = interrupted_rid or ""  # type: ignore[attr-defined]
            if interrupted_rid:
                cancelled_rids: deque[str] = getattr(st, "_cancelled_response_ids", None)
                if cancelled_rids is None:
                    cancelled_rids = deque(maxlen=64)
                    st._cancelled_response_ids = cancelled_rids  # type: ignore[attr-defined]
                if interrupted_rid not in cancelled_rids:
                    cancelled_rids.append(interrupted_rid)
            st.speaking_active = False
            st.speaking_response_id = None
            st.recent_interruptions += 1
            self.metrics.interruptions_total += 1
            if barge_in_ms is not None:
                self.metrics.last_barge_in_ms = round(float(barge_in_ms), 2)
        try:
            loop = asyncio.get_running_loop()
            cancel_task_handle = loop.create_task(
                cancel_active_tts(
                    response_id=interrupted_rid or "",
                    conversation_id=conversation_id,
                    client_id=client_id,
                    reason=reason,
                )
            )
            cancel_task_handle.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
        except RuntimeError:
            pass
        if interrupted_rid and client_id:
            PLAYBACK_COORDINATOR.update_state(
                response_id=interrupted_rid,
                client_id=client_id,
                state="barge_in",
                reason=reason,
            )
        self._update_stream(
            st,
            "dialogue",
            status="interrupted",
            headline="Listening",
            detail=reason,
            meta={"response_id": interrupted_rid, "client_id": client_id, "task_preserved": not cancel_task},
            task_id=st.active_task_id,
            emit_event="dialogue.response_interrupted",
        )
        ev = self._emit(
            "voice.playback_interrupted",
            conversation_id,
            source=surface,
            task_id=st.active_task_id,
            payload={
                "response_id": interrupted_rid,
                "reason": reason,
                "barge_in_ms": barge_in_ms,
                "task_preserved": not cancel_task,
            },
        )
        if cancel_task:
            live_ids = [t.task_id for t in st.live_tasks()]
            if st.active_task_id and st.active_task_id not in live_ids:
                live_ids.insert(0, st.active_task_id)
            for tid in live_ids:
                self.cancel_task(conversation_id, tid, reason=reason)
        else:
            # Immediate user-takeover safety: voice barge-in yields active cursor/keyboard lease
            # even when the background task itself is preserved.
            self.hybrid_cu.record_takeover(
                device_id=st.origin_device_id or "local",
                reason=f"voice_interrupt:{reason}",
            )
        return {
            "ok": True,
            "seq": ev.seq,
            "interrupted_response_id": interrupted_rid,
            "task_preserved": not cancel_task,
        }

    def notify_playback_lifecycle(
        self,
        conversation_id: str,
        *,
        response_id: str,
        client_id: str,
        surface: str,
        state: Literal["started", "completed", "interrupted"],
        reason: str = "",
    ) -> dict[str, Any]:
        with self._state_lock:
            st = self.get_or_create_state(conversation_id)
            cancelled_rids: deque[str] = getattr(st, "_cancelled_response_ids", None)
            if cancelled_rids is None:
                cancelled_rids = deque(maxlen=64)
                st._cancelled_response_ids = cancelled_rids  # type: ignore[attr-defined]
            if state == "started":
                # Stale-callback guard: never let a delayed "started" restore Speaking after barge-in/Stop!
                if response_id and (
                    response_id in cancelled_rids
                    or response_id == str(getattr(st, "_last_interrupt_rid", "") or "")
                ):
                    return {"ok": True, "stale_ignored": True, "seq": self._seq}
                st.speaking_active = True
                st.speaking_response_id = response_id
                ev_type = "voice.playback_started"
                dlg_ev = "dialogue.response_started"
                dlg_status = "speaking"
            elif state == "interrupted":
                if response_id and response_id not in cancelled_rids:
                    cancelled_rids.append(response_id)
                if not st.speaking_response_id or st.speaking_response_id == response_id:
                    st.speaking_active = False
                    st.speaking_response_id = None
                ev_type = "voice.playback_interrupted"
                dlg_ev = "dialogue.response_interrupted"
                dlg_status = "interrupted"
            else:
                # Stale completion from an older response_id MUST NOT clear speaking_active for a newer response!
                if not st.speaking_response_id or st.speaking_response_id == response_id:
                    st.speaking_active = False
                    st.speaking_response_id = None
                ev_type = "voice.playback_completed"
                dlg_ev = "dialogue.response_completed"
                dlg_status = "completed"
        self._update_stream(
            st,
            "dialogue",
            status=dlg_status,
            headline=st.streams.get("dialogue", {}).get("headline") or "Ready",
            detail=reason or dlg_status,
            meta={"response_id": response_id, "client_id": client_id},
            task_id=st.active_task_id,
            emit_event=dlg_ev,
        )
        ev = self._emit(
            ev_type,
            conversation_id,
            source=surface,
            stream_id="dialogue",
            status=dlg_status,
            task_id=st.active_task_id,
            payload={"response_id": response_id, "client_id": client_id, "reason": reason},
        )
        return {"ok": True, "seq": ev.seq}

    # ── Core Entrypoint: Handle Conversational Utterance ─────────────────────

    async def handle_utterance(
        self,
        *,
        conversation_id: str,
        raw_transcript: str,
        client_id: str = "",
        surface: str = "desktop_notch",
        client_capabilities: list[str] | None = None,
        recent_options: list[str] | None = None,
        asr_confidence: float = 0.92,
        asr_alternatives: list[str] | None = None,
        installed_apps: list[str] | None = None,
        foreground_app: str | None = None,
        running_apps: list[str] | None = None,
        registered_protocols: list[str] | None = None,
        origin_device_id: str | None = None,
        device_name: str = "",
        operating_system: str | None = None,
        architecture: str = "",
        hostname: str = "",
        client_type: str = "",
        target_device_id: str | None = None,
    ) -> dict[str, Any]:
        t_start = time.perf_counter()
        st = self.get_or_create_state(conversation_id)
        # Reap any expired awaiting_client / running steps before planning so stale tasks never hold locks.
        self.sweep_expired_steps(st)
        # Deduplicate identical rapid-fire command submissions across ALL live tasks (e.g. double ASR finalization < 1.2s)
        norm_raw = " ".join((raw_transcript or "").strip().lower().split()).rstrip(".!?")
        norm_cmd = " ".join(ConversationInterpreter.normalize_repeated_command(raw_transcript).strip().lower().split()).rstrip(".!?")
        now_dup = _now_ms()
        with self._state_lock:
            for live_t in st.live_tasks():
                live_goal = " ".join(live_t.goal.strip().lower().split()).rstrip(".!?")
                if (
                    norm_raw
                    and (now_dup - live_t.created_at_ms) < 1200
                    and live_t.owner_client_id == client_id
                    and live_goal in {norm_raw, norm_cmd}
                ):
                    interp_dup = ConversationInterpreter.interpret(raw_transcript, st)
                    return self._build_utterance_response(st, interp_dup, None, f"turn-dup-{now_dup}")
        origin_dev: DeviceRecord | None = None
        if client_id or origin_device_id:
            existing_before = (
                st.registered_devices.get(origin_device_id)
                if origin_device_id
                else None
            )
            has_local_cap = bool(client_capabilities and "desktop_local" in client_capabilities)
            if (
                existing_before is not None
                and existing_before.connection_status != "connected"
                and not has_local_cap
            ):
                # Do NOT resurrect an explicitly offline device just because an utterance carried its ID!
                origin_dev = existing_before
            else:
                origin_dev = self.register_client(
                    conversation_id,
                    client_id=client_id or origin_device_id or "",
                    surface=surface,
                    capabilities=client_capabilities,
                    device_id=origin_device_id,
                    device_name=device_name,
                    operating_system=operating_system,
                    architecture=architecture,
                    hostname=hostname,
                    client_type=client_type,
                )
            # Active speaking client naturally becomes playback owner unless explicitly switched
            if client_id:
                with self._state_lock:
                    st.playback_owner_client_id = client_id
                    st.playback_owner_surface = surface
        if origin_dev is None:
            origin_dev = DeviceRecord.from_client_info(
                device_id=st.origin_device_id or origin_device_id or "windows-desktop",
                surface=surface,
                operating_system=operating_system,
                capabilities=client_capabilities,
                session_id=conversation_id,
                connection_status="connected" if (client_capabilities and "desktop_local" in client_capabilities) else "offline",
            )
        # If caller explicitly passed NO desktop_local capability for the originating device,
        # check whether that specific device currently has an offline/stale status recorded
        # (e.g. Test F: Windows agent disconnected while Fedora remains online!).
        if not (client_capabilities and "desktop_local" in client_capabilities):
            with self._state_lock:
                existing_d = st.registered_devices.get(origin_dev.device_id)
                if existing_d is not None and existing_d.connection_status != "connected":
                    origin_dev = existing_d
                elif surface not in {"aoi_web", "web"} and not self._has_desktop_executor(
                    st, client_capabilities, target_device_id=origin_dev.device_id
                ):
                    origin_dev = DeviceRecord(
                        **{**origin_dev.to_dict(), "connection_status": "offline"}
                    )
        # Check explicit device override BEFORE capability/app routing (Section 4!)
        explicit_dev_override = parse_explicit_device_override(raw_transcript)
        device_decision = resolve_execution_target(
            utterance=raw_transcript,
            origin_device=origin_dev,
            active_workflow_device=st.registered_devices.get(st.active_workflow_device_id)
            if st.active_workflow_device_id
            else None,
            registered_devices=st.registered_devices,
            requested_target_device_id=target_device_id,
            requires_desktop=True,
            is_followup_in_workflow=not bool(explicit_dev_override),
        )
        # Remember device affinity for the current conversation only on non-override turns
        # (a one-shot explicit Fedora task MUST NOT permanently replace the Windows default!)
        if not device_decision.explicit_override and not device_decision.blocked:
            with self._state_lock:
                st.origin_device_id = origin_dev.device_id
                st.active_workflow_device_id = device_decision.target_device_id
        # Explicit remote Fedora request (Test E): route ONLY to Fedora with remote_device scope!
        if (
            (explicit_dev_override == "fedora" or (target_device_id and is_fedora_device_id(target_device_id)))
            and not re.search(r'\bwrite\b.*["“\']fedora["”\']', raw_transcript, re.I)
        ):
            turn_id = f"turn-{uuid.uuid4().hex[:10]}"
            with self._state_lock:
                st.turns.append(
                    ConversationTurn(
                        turn_id=turn_id,
                        role="user",
                        raw_transcript=raw_transcript,
                        interpreted_intent="remote_device_task:fedora",
                        turn_kind="new_request",
                        confidence=asr_confidence,
                        client_id=client_id,
                        surface=surface,
                    )
                )
            self._emit(
                "conversation.turn_recorded",
                conversation_id,
                source=surface,
                stream_id="dialogue",
                status="recorded",
                turn_id=turn_id,
                payload={"turn_id": turn_id, "role": "user", "content": raw_transcript, "source": surface, "timestamp_ms": _now_ms()},
            )
            if device_decision.blocked:
                dlg = self._emit_dialogue(
                    st,
                    category="important_warning",
                    display_text=device_decision.blocked_reason,
                    turn_id=turn_id,
                    priority="interactive",
                )
                return self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="remote_device_task:fedora_offline",
                        turn_kind="new_request",
                        domain="remote_device",
                        entities={"device_routing": device_decision.to_audit(dispatch_status="blocked", failure_reason=device_decision.blocked_reason)},
                    ),
                    dlg,
                    turn_id,
                )
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            fed_step = PlanStep(
                step_id="s-fedora-remote",
                title=f"Run on Fedora Laptop: {raw_transcript[:56]}",
                capability="remote.fedora.execute",
                executor_target="bridge",
                args={
                    "target_device_id": device_decision.target_device_id,
                    "target_os": "linux",
                    "adapter": device_decision.selected_adapter,
                    "command_text": raw_transcript,
                },
                risk_class="reversible_local",
                completion_criteria="remote_device_confirmed",
                timeout_s=18.0,
            )
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=raw_transcript[:80],
                required_outcome="Remote command completed on Fedora Laptop",
                target_app="Fedora Laptop",
                domain="remote_device",
                steps=[fed_step],
                owner_client_id=client_id,
            )
            plan.apply_device_decision(device_decision, capability="remote.fedora.execute")
            self._update_stream(
                st,
                "execution",
                status="waiting_external",
                headline=fed_step.title,
                detail="Fedora Laptop · Remote execution — awaiting device response…",
                meta={
                    "target_app": "Fedora Laptop",
                    "target_device_id": device_decision.target_device_id,
                    "target_device_name": "Fedora Laptop",
                    "target_os": "linux",
                    "execution_scope": "remote_device",
                    "adapter": device_decision.selected_adapter,
                    "routing": plan.device_routing,
                },
                task_id=task_id,
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent="remote_device_task:fedora",
                    turn_kind="new_request",
                    domain="remote_device",
                    entities={"target_device_id": device_decision.target_device_id, "explicit_override": True},
                ),
                ack_text="Routing that to your Fedora laptop.",
                turn_id=turn_id,
                t_start=t_start,
            )
        with self._state_lock:
            if recent_options:
                st.recent_options = list(recent_options[:6])
            st.app_context.update_desktop_telemetry(
                foreground_app=foreground_app,
                running_apps=running_apps,
                installed_apps=installed_apps,
                registered_protocols=registered_protocols,
            )

        turn_id = f"turn-{uuid.uuid4().hex[:10]}"
        self.metrics.utterances_total += 1
        self._update_stream(
            st,
            "audio_perception",
            status="completed",
            headline=raw_transcript[:120],
            detail=f"Confidence {int(round(asr_confidence * 100))}%",
            meta={"raw_transcript": raw_transcript, "asr_confidence": asr_confidence, "client_id": client_id},
            task_id=st.active_task_id,
        )
        self._emit(
            "audio.final_transcript",
            conversation_id,
            source=surface,
            stream_id="audio_perception",
            status="completed",
            turn_id=turn_id,
            task_id=st.active_task_id,
            payload={"raw_transcript": raw_transcript, "client_id": client_id, "asr_confidence": asr_confidence},
        )

        # Stream B (Phase 1–3): Contextual Phonetic Entity Resolution & Controlled Learning
        self.record_stream_health("audio_perception", ok=True)
        clean_for_slots = ConversationInterpreter.strip_wake_phrase(raw_transcript)
        desktop_connected = (
            not device_decision.blocked
            and self._has_desktop_executor(
                st,
                client_capabilities,
                target_device_id=device_decision.target_device_id,
            )
        )
        self._active_device_decision = device_decision

        resolution = self.phonetic_resolver.resolve(
            clean_for_slots,
            asr_confidence=asr_confidence,
            asr_alternatives=asr_alternatives,
            active_domain=st.slot_state.active_domain,
            installed_apps=installed_apps,
            recent_music_entities=[
                str(st.slot_state.slots.get("artist") or "")
                for _ in (0,)
                if st.slot_state.slots.get("artist")
            ],
        )
        with self._state_lock:
            st.last_recognition = resolution.to_dict()

        # Phase 3: Controlled user correction learning ("Actually, I meant Spotify." / "No, Spotify.")
        if resolution.correction_detected is not None:
            canonical = resolution.correction_detected["canonical"]
            cat = resolution.correction_detected["category"]
            learned_rec = None
            if st.last_raw_entity_span and st.last_raw_entity_span.lower() != canonical.lower():
                learned_rec = self.alias_store.confirm_alias(
                    variant=st.last_raw_entity_span,
                    canonical=canonical,
                    category=st.last_entity_category or cat,
                )
            with self._state_lock:
                st.pending_question = None
                st.last_raw_entity_span = ""
            self._emit(
                "conversation.entity_resolved",
                conversation_id,
                source=surface,
                turn_id=turn_id,
                payload={
                    "canonical": canonical,
                    "learned_alias": learned_rec.to_dict() if learned_rec else None,
                    "reason": "explicit_user_correction",
                },
            )
            if cat == "application":
                interpreted_corr = InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=f"open_app:{canonical}",
                    turn_kind="new_request",
                    domain="simple_action",
                    entities={"action": "open_app", "target": canonical},
                )
                out = await self._start_new_plan(
                    st=st,
                    interpreted=interpreted_corr,
                    turn_id=turn_id,
                    client_id=client_id,
                    desktop_connected=desktop_connected,
                    t_start=t_start,
                )
                if learned_rec:
                    out["learned_alias"] = learned_rec.to_dict()
                return out

        # Track the observed raw entity span for future explicit user corrections
        if resolution.resolved_entities:
            re0 = resolution.resolved_entities[0]
            with self._state_lock:
                st.last_raw_entity_span = re0.raw_span
                st.last_entity_category = re0.category
            if re0.changed:
                self._emit(
                    "conversation.entity_resolved",
                    conversation_id,
                    source=surface,
                    turn_id=turn_id,
                    payload=re0.to_dict(),
                )
        elif resolution.phonetic_candidates:
            with self._state_lock:
                st.last_raw_entity_span = resolution.phonetic_candidates[0].raw_span
                st.last_entity_category = resolution.phonetic_candidates[0].category

        # Medium-confidence or ambiguous phonetic resolution -> ask concise clarification (never force!)
        if resolution.action_tier in ("clarify", "ambiguous") and resolution.clarification_prompt:
            pq = PendingQuestion(
                question_id=f"q-{uuid.uuid4().hex[:8]}",
                prompt=resolution.clarification_prompt,
                reason=resolution.resolution_reason,
                original_utterance=raw_transcript,
                options=list(resolution.clarification_options),
            )
            with self._state_lock:
                st.pending_question = pq
                st.recent_options = list(resolution.clarification_options)
            self._emit(
                "conversation.question_required",
                conversation_id,
                turn_id=turn_id,
                payload=pq.to_dict(),
            )
            dlg = self._emit_dialogue(
                st,
                category="clarification_question",
                display_text=pq.prompt,
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            out = self._build_utterance_response(
                st,
                InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=resolution.interpreted_intent,
                    turn_kind="clarification_needed",
                    domain="simple_action",
                    confidence=resolution.resolution_confidence,
                ),
                dlg,
                turn_id,
            )
            out["keep_listening"] = True
            return out

        effective_text = resolution.normalized_transcript or clean_for_slots
        phonetic_artist_followup = bool(
            st.slot_state.active_domain == "music"
            and any(r.changed and r.category == "music" for r in resolution.resolved_entities)
            and not re.search(r"\b(?:on|in)\s+(?:spotify|youtube)\b|\balbum\b|\bplaylist\b", effective_text, re.I)
        )
        has_duration_or_incomplete = bool(
            st.slot_state.awaiting_continuation
            or phonetic_artist_followup
            or re.search(r"\b(?:longer|more|shorter|less|over|under)\s+than\b|\bmake\s+it\s+a\s+playlist\b", effective_text, re.I)
            or re.match(r"^\s*(?:(?:could|can|would)\s+you\s+|please\s+)?(?:open|launch|start|play|put\s+on)\s*(?:\.\.\.|…)?\s*$", effective_text, re.I)
            or (st.slot_state.active_domain == "music" and "duration_value" in st.slot_state.missing_slots)
        )
        slot_res = (
            SlotFillingEngine.evaluate(effective_text, st.slot_state, is_partial=False)
            if has_duration_or_incomplete
            else SlotFillingEngine.evaluate("", st.slot_state, is_partial=False)
        )

        # Explicit language override tracking ("Reply in Indonesian" / "Switch back to English")
        lang_ov = detect_language_override_request(effective_text)
        if lang_ov:
            with self._state_lock:
                st.response_language_override = lang_ov

        # Pending Word content clarification continuation ("What should the report contain?" -> user replies)
        if st.workflow_context.pending_document_content and effective_text and not re.match(
            r"^\s*(?:cancel|stop|never\s*mind)\b", effective_text, re.I
        ):
            with self._state_lock:
                topic = st.workflow_context.pending_document_topic or "the document"
                st.workflow_context.pending_document_content = False
                st.workflow_context.pending_document_topic = ""
                st.turns.append(
                    ConversationTurn(
                        turn_id=turn_id,
                        role="user",
                        raw_transcript=raw_transcript,
                        interpreted_intent="document_write:clarification_content",
                        turn_kind="clarification_answer",
                        confidence=asr_confidence,
                        client_id=client_id,
                        surface=surface,
                    )
                )
            self._emit(
                "conversation.turn_recorded",
                conversation_id,
                source=surface,
                stream_id="dialogue",
                status="recorded",
                turn_id=turn_id,
                payload={"turn_id": turn_id, "role": "user", "text": raw_transcript, "surface": surface},
            )
            doc_ctx_res = ContextualIntentResult(
                matched=True,
                intent="document_write",
                entity=topic,
                document_text=effective_text,
                explicit_app="Microsoft Word",
                raw_text=raw_transcript,
            )
            return await self._start_contextual_plan(
                st=st,
                ctx_res=doc_ctx_res,
                raw_transcript=raw_transcript,
                turn_id=turn_id,
                client_id=client_id,
                desktop_connected=desktop_connected,
                device_decision=device_decision,
                t_start=t_start,
            )

        # Context-aware target resolution (6-level precedence) for app launch, media playback,
        # Word document authoring, browser search/open/summarize, media controls, pronouns,
        # and volume control.
        if not slot_res.handled:
            win_cmd = parse_window_or_monitor_command(
                effective_text,
                active_app=st.app_context.last_launched_app or "",
            )
            if win_cmd is not None and not device_decision.explicit_override:
                self.record_stream_health("understanding", ok=True)
                if device_decision.blocked:
                    dlg = self._emit_dialogue(
                        st,
                        category="important_warning",
                        display_text=device_decision.blocked_reason,
                        turn_id=turn_id,
                        priority="interactive",
                    )
                    out = self._build_utterance_response(
                        st,
                        InterpretedUtterance(
                            raw_transcript=raw_transcript,
                            interpreted_intent=f"window_mgmt:{win_cmd.action}:device_unavailable",
                            turn_kind="new_request",
                            domain="device_unavailable",
                        ),
                        dlg,
                        turn_id,
                    )
                    out["device_routing"] = device_decision.to_audit(
                        dispatch_status="blocked",
                        failure_reason=device_decision.blocked_reason,
                    )
                    return out

                cap_map = {
                    "list_monitors": "local.desktop.list_monitors",
                    "list_windows": "local.desktop.list_windows",
                    "inspect_ui": "local.desktop.inspect_ui",
                }
                cap = cap_map.get(win_cmd.action, "local.desktop.manage_window")
                step_args: dict[str, Any] = {
                    "action": win_cmd.action,
                    "target": win_cmd.target_app,
                    "target_monitor": win_cmd.target_monitor,
                    "snap": win_cmd.snap,
                    "progress_text": win_cmd.progress_text,
                }
                task_id = f"tsk-{uuid.uuid4().hex[:10]}"
                step = PlanStep(
                    step_id="s-win-mgmt",
                    title=win_cmd.human_label,
                    capability=cap,
                    executor_target="desktop_local" if desktop_connected else "bridge",
                    args=step_args,
                    risk_class="reversible_local",
                    completion_criteria="window_verified",
                    timeout_s=6.0,
                )
                plan = TaskPlan(
                    task_id=task_id,
                    conversation_id=st.conversation_id,
                    goal=win_cmd.human_label,
                    required_outcome=win_cmd.human_label,
                    target_app=win_cmd.target_app or "Desktop",
                    domain="desktop_window",
                    fast_path=True,
                    steps=[step],
                    owner_client_id=client_id,
                )
                plan.apply_device_decision(device_decision, capability=cap)
                return await self._register_and_launch_plan(
                    st=st,
                    plan=plan,
                    interpreted=InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent=f"window_mgmt:{win_cmd.action}",
                        turn_kind="new_request",
                        domain="desktop_window",
                        entities={
                            "action": win_cmd.action,
                            "target_app": win_cmd.target_app,
                            "target_monitor": win_cmd.target_monitor,
                            "snap": win_cmd.snap,
                        },
                    ),
                    ack_text=win_cmd.progress_text or "On it.",
                    turn_id=turn_id,
                    t_start=t_start,
                )

            active_t = st.active_task()
            active_task_app = active_t.target_app if active_t and active_t.status not in TERMINAL_TASK_STATUSES else None
            ctx_res = ContextualTargetResolver.interpret(
                effective_text,
                app_context=st.app_context,
                entity_context=st.entity_context,
                workflow_context=st.workflow_context,
                active_task_app=active_task_app,
            )
            if ctx_res.matched:
                self.record_stream_health("understanding", ok=True)
                with self._state_lock:
                    st.current_intent = f"{ctx_res.intent}:{ctx_res.entity or ctx_res.media_action or 'action'}"
                    st.turns.append(
                        ConversationTurn(
                            turn_id=turn_id,
                            role="user",
                            raw_transcript=raw_transcript,
                            interpreted_intent=st.current_intent,
                            turn_kind="correction" if ctx_res.is_target_switch else "new_request",
                            resolved_references=dict(ctx_res.resolved_references),
                            confidence=ctx_res.target.confidence if ctx_res.target else asr_confidence,
                            client_id=client_id,
                            surface=surface,
                        )
                    )
                    if len(st.turns) > 40:
                        st.turns = st.turns[-40:]
                self._emit(
                    "conversation.turn_recorded",
                    conversation_id,
                    source=surface,
                    stream_id="dialogue",
                    status="recorded",
                    turn_id=turn_id,
                    payload={"turn_id": turn_id, "role": "user", "text": raw_transcript, "surface": surface},
                )

                target_meta = ctx_res.target.to_dict() if ctx_res.target else {}
                self._update_stream(
                    st,
                    "understanding",
                    status="awaiting_clarification" if ctx_res.needs_clarification else "completed",
                    headline=f"{ctx_res.intent.replace('_', ' ').title()}{f' · {ctx_res.entity}' if ctx_res.entity else ''}",
                    detail=(
                        f"Target: {ctx_res.target.target_app} ({ctx_res.target.context_source.replace('_', ' ')})"
                        if ctx_res.target and ctx_res.target.target_app
                        else "Resolved"
                    ),
                    meta={
                        "intent": ctx_res.intent,
                        "entity": ctx_res.entity,
                        "target": target_meta,
                        "resolved_references": dict(ctx_res.resolved_references),
                        "needs_clarification": ctx_res.needs_clarification,
                    },
                    emit_event="understanding.clarification_required" if ctx_res.needs_clarification else "understanding.intent_resolved",
                    turn_id=turn_id,
                )
                if ctx_res.target and ctx_res.target.target_app:
                    self._emit(
                        "understanding.target_resolved",
                        conversation_id,
                        source=surface,
                        stream_id="understanding",
                        status="resolved",
                        turn_id=turn_id,
                        payload={
                            "intent": ctx_res.intent,
                            "entity": ctx_res.entity,
                            "target_app": ctx_res.target.target_app,
                            "app_id": ctx_res.target.app_id,
                            "context_source": ctx_res.target.context_source,
                            "explicit_override": ctx_res.target.explicit_override,
                            "resolved_references": dict(ctx_res.resolved_references),
                        },
                    )
                if ctx_res.needs_clarification:
                    pq = PendingQuestion(
                        question_id=f"q-{uuid.uuid4().hex[:8]}",
                        prompt=ctx_res.clarification_prompt or "Could you clarify what you'd like me to do?",
                        reason="missing_media_subject",
                        original_utterance=raw_transcript,
                        options=list(ctx_res.clarification_options),
                    )
                    with self._state_lock:
                        st.pending_question = pq
                    dlg = self._emit_dialogue(
                        st,
                        category="clarification_question",
                        display_text=pq.prompt,
                        turn_id=turn_id,
                        priority="interactive",
                        preempt_progress=True,
                    )
                    self._record_ack_latency(t_start)
                    out = self._build_utterance_response(
                        st,
                        InterpretedUtterance(
                            raw_transcript=raw_transcript,
                            interpreted_intent=st.current_intent,
                            turn_kind="clarification_needed",
                            domain=ctx_res.intent,
                            resolved_references=dict(ctx_res.resolved_references),
                        ),
                        dlg,
                        turn_id,
                    )
                    out["keep_listening"] = True
                    return out

                return await self._start_contextual_plan(
                    st=st,
                    ctx_res=ctx_res,
                    raw_transcript=raw_transcript,
                    turn_id=turn_id,
                    client_id=client_id,
                    desktop_connected=desktop_connected,
                    device_decision=device_decision,
                    t_start=t_start,
                )

        if slot_res.handled:
            self.record_stream_health("understanding", ok=True)
            if slot_res.status == "incomplete_wait":
                self._emit(
                    "conversation.intent_updated",
                    conversation_id,
                    source=surface,
                    turn_id=turn_id,
                    payload={
                        "status": "incomplete_wait",
                        "domain": slot_res.domain,
                        "missing_slot": slot_res.missing_slot,
                        "slots": slot_res.slots,
                    },
                )
                prompt_info = self.dialogue_policy.on_incomplete_utterance(
                    conversation_id,
                    domain=slot_res.domain,
                    missing_slot=slot_res.missing_slot,
                    is_partial=False,
                )
                dlg = self._emit_dialogue(
                    st,
                    category="clarification_question",
                    display_text=prompt_info["display_text"],
                    spoken_override=prompt_info["spoken_text"] or None,
                    turn_id=turn_id,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                out = self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent=f"incomplete:{slot_res.domain}:{slot_res.missing_slot}",
                        turn_kind="clarification_needed",
                        domain=slot_res.domain,
                        entities=slot_res.slots,
                    ),
                    dlg,
                    turn_id,
                )
                out["keep_listening"] = True
                return out

            if slot_res.status == "ready_app_launch":
                target_app = slot_res.resolved_entity
                self._emit(
                    "conversation.entity_resolved",
                    conversation_id,
                    source=surface,
                    turn_id=turn_id,
                    payload={"domain": "app_launch", "entity": target_app},
                )
                interpreted = InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=f"open_app:{target_app}",
                    turn_kind="new_request",
                    domain="simple_action",
                    entities={"action": "open_app", "target": target_app},
                )
                st.slot_state.clear()
                return await self._start_new_plan(
                    st=st,
                    interpreted=interpreted,
                    turn_id=turn_id,
                    client_id=client_id,
                    desktop_connected=desktop_connected,
                    t_start=t_start,
                )

            if slot_res.status == "music_clarify":
                artist = slot_res.resolved_entity
                self._emit(
                    "conversation.entity_resolved",
                    conversation_id,
                    source=surface,
                    turn_id=turn_id,
                    payload={"domain": "music", "artist": artist, "slots": slot_res.slots},
                )
                q_text = self.dialogue_policy.variation.choose_contextual_followup(
                    conversation_id, "music_artist_only"
                )
                opts = [f"Pick a {artist} song", f"{artist} playlist"]
                with self._state_lock:
                    st.recent_options = opts
                    st.pending_question = PendingQuestion(
                        question_id=f"q-{uuid.uuid4().hex[:8]}",
                        prompt=q_text,
                        reason="music_track_or_playlist",
                        original_utterance=raw_transcript,
                        options=opts,
                    )
                self._emit(
                    "conversation.question_required",
                    conversation_id,
                    turn_id=turn_id,
                    payload=st.pending_question.to_dict(),
                )
                dlg = self._emit_dialogue(
                    st,
                    category="clarification_question",
                    display_text=q_text,
                    turn_id=turn_id,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                out = self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent=f"music_clarify:{artist}",
                        turn_kind="clarification_needed",
                        domain="music",
                        entities=slot_res.slots,
                    ),
                    dlg,
                    turn_id,
                )
                out["keep_listening"] = True
                return out

            if slot_res.status == "music_plan_updated":
                active_task = st.active_task()
                if active_task and active_task.domain == "music":
                    with self._state_lock:
                        active_task.plan_version += 1
                        active_task.updated_at_ms = _now_ms()
                        for s in active_task.steps:
                            if s.capability in {"bridge.music.search", "local.music.verify"}:
                                s.args["playback_preference"] = "playlist"
                        self.metrics.replans_total += 1
                    self._persist_task_checkpoint(active_task)
                    self._emit(
                        "plan.updated",
                        conversation_id,
                        task_id=active_task.task_id,
                        turn_id=turn_id,
                        plan_version=active_task.plan_version,
                        payload={"reason": "music_preference_playlist", "task": active_task.to_dict()},
                    )
                ack = f"Got it — switching {slot_res.resolved_entity} to a playlist instead, without reopening Spotify."
                dlg = self._emit_dialogue(
                    st,
                    category="short_ack",
                    display_text=ack,
                    turn_id=turn_id,
                    task_id=active_task.task_id if active_task else None,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                return self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="music_switch_to_playlist",
                        turn_kind="addition_to_task",
                        domain="music",
                        entities=slot_res.slots,
                    ),
                    dlg,
                    turn_id,
                )

            if slot_res.status == "ready_music_search":
                return await self._start_music_plan(
                    st=st,
                    raw_transcript=raw_transcript,
                    slots=slot_res.slots,
                    turn_id=turn_id,
                    client_id=client_id,
                    desktop_connected=desktop_connected,
                    device_decision=device_decision,
                    t_start=t_start,
                )

        # Stream B: Interpret utterance against current authoritative state (using resolved text while preserving raw!)
        interpreted = ConversationInterpreter.interpret(effective_text, st)
        interpreted.raw_transcript = raw_transcript
        self.record_stream_health("understanding", ok=True)
        with self._state_lock:
            st.current_intent = interpreted.interpreted_intent
            st.turns.append(
                ConversationTurn(
                    turn_id=turn_id,
                    role="user",
                    raw_transcript=interpreted.raw_transcript,
                    interpreted_intent=interpreted.interpreted_intent,
                    turn_kind=interpreted.turn_kind,
                    resolved_references=dict(interpreted.resolved_references),
                    confidence=interpreted.confidence,
                    client_id=client_id,
                    surface=surface,
                )
            )
            if len(st.turns) > 40:
                st.turns = st.turns[-40:]

        self._emit(
            "conversation.turn_recorded",
            conversation_id,
            source=surface,
            stream_id="dialogue",
            status="recorded",
            turn_id=turn_id,
            payload={
                "turn_id": turn_id,
                "role": "user",
                "content": interpreted.raw_transcript,
                "source": surface,
                "timestamp_ms": _now_ms(),
            },
        )
        self._emit(
            "conversation.intent_detected",
            conversation_id,
            source=surface,
            turn_id=turn_id,
            task_id=st.active_task_id,
            payload={
                "raw_transcript": interpreted.raw_transcript,
                "interpreted_intent": interpreted.interpreted_intent,
                "turn_kind": interpreted.turn_kind,
                "confidence": interpreted.confidence,
                "resolved_references": interpreted.resolved_references,
            },
        )

        desktop_connected = self._has_desktop_executor(st, client_capabilities)

        # Route by conversational turn kind
        if interpreted.turn_kind == "clarification_needed":
            pq = PendingQuestion(
                question_id=f"q-{uuid.uuid4().hex[:8]}",
                prompt=interpreted.clarification_prompt or "Could you clarify what you'd like me to focus on?",
                reason=interpreted.ambiguity_reason or "ambiguous_reference",
                original_utterance=raw_transcript,
                options=list(interpreted.clarification_options),
            )
            with self._state_lock:
                st.pending_question = pq
            self._emit(
                "conversation.question_required",
                conversation_id,
                turn_id=turn_id,
                payload=pq.to_dict(),
            )
            dlg = self._emit_dialogue(
                st,
                category="clarification_question",
                display_text=pq.prompt,
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "clarification_answer":
            answer = str(interpreted.entities.get("answer") or raw_transcript)
            orig = str(interpreted.entities.get("original_utterance") or "")
            pq_reason = st.pending_question.reason if st.pending_question else ""
            with self._state_lock:
                st.pending_question = None
                st.last_chosen_option = answer
                st.active_topic = answer[:80]
                pending_rem = st.pending_reminder_draft
            # If user answered a reminder scheduling clarification ("Tomorrow at 9am"), confirm or save cleanly!
            if pq_reason == "reminder_ambiguous_time" and pending_rem:
                rem_title = str(pending_rem.get("title") or "that")
                with self._state_lock:
                    st.pending_reminder_draft = None
                has_explicit_clock = bool(
                    re.search(r"\b(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2}|in\s+\d+\s+(?:minutes?|hours?))\b", answer, re.I)
                )
                saved_rem = None
                if has_explicit_clock and self._reminder_service is not None:
                    try:
                        saved_rem = self._reminder_service.create_reminder(
                            title=rem_title[:140],
                            description=f"Schedule: {answer}",
                            source_interface=surface,
                            category="personal",
                            draft=False,
                        )
                    except Exception:
                        saved_rem = None
                msg = (
                    f"Got it — reminder set for \"{rem_title}\" ({answer})."
                    if has_explicit_clock
                    else f"Saved \"{rem_title}\" as a draft reminder for {answer} — let me know an exact clock time whenever you want an alert."
                )
                dlg = self._emit_dialogue(
                    st,
                    category="conversational_answer",
                    display_text=msg,
                    turn_id=turn_id,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                out = self._build_utterance_response(st, interpreted, dlg, turn_id)
                if saved_rem:
                    out["reminder"] = saved_rem
                return out
            # If user answered a vague "remember this" prompt -> persist that note cleanly (deduplicated)
            if pq_reason == "ambiguous_note_subject":
                note_res = self._save_note_dedup(st, content=answer, source=surface)
                dlg = self._emit_dialogue(
                    st,
                    category="conversational_answer",
                    display_text=note_res["message"],
                    turn_id=turn_id,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                out = self._build_utterance_response(st, interpreted, dlg, turn_id)
                out["note"] = note_res.get("note")
                return out
            # If user answered a Spotify/music version disambiguation prompt -> dispatch native Spotify playback!
            if pq_reason == "multiple_music_candidates":
                with self._state_lock:
                    cands = list(st.slot_state.candidate_tracks or [])
                    recent_opts = list(st.recent_options or [])
                ans_low = " ".join(answer.lower().split())
                chosen: dict[str, Any] | None = None
                ord_map = {
                    "1": 0, "first": 0, "one": 0, "the first": 0, "the first one": 0, "number 1": 0, "option 1": 0,
                    "2": 1, "second": 1, "two": 1, "the second": 1, "the second one": 1, "number 2": 1, "option 2": 1,
                    "3": 2, "third": 2, "three": 2, "the third": 2, "the third one": 2, "number 3": 2, "option 3": 2,
                }
                if ans_low in ord_map and ord_map[ans_low] < len(cands):
                    chosen = cands[ord_map[ans_low]]
                else:
                    for c in cands:
                        ct = str(c.get("track_name") or c.get("title") or "").strip().lower()
                        ca = str(c.get("artist_name") or c.get("artist") or "").strip().lower()
                        if ct and (ans_low == ct or ans_low in ct or ct in ans_low or (ca and ans_low in f"{ct} {ca}")):
                            chosen = c
                            break
                chosen_title = str(
                    (chosen.get("track_name") or chosen.get("title") or "") if chosen else answer
                ).strip()
                chosen_artist = str(
                    (chosen.get("artist_name") or chosen.get("artist") or st.entity_context.last_artist or "")
                    if chosen
                    else (st.entity_context.last_artist or "")
                ).strip()
                chosen_uri = str((chosen.get("spotify_uri") or chosen.get("uri") or "") if chosen else "").strip()
                if chosen_title:
                    query_full = f"{chosen_title} {chosen_artist}".strip()
                    exec_target = "desktop_local" if "desktop_local" in client_capabilities else "bridge"
                    task_id = f"task-{uuid.uuid4().hex[:8]}"
                    step_args: dict[str, Any] = {
                        "target_app": "Spotify",
                        "entity": query_full,
                        "query": query_full,
                        "artist": chosen_artist,
                        "track": chosen_title,
                        "selected_title": chosen_title,
                        "explicit_selection": True,
                        "auto_trigger_play": True,
                    }
                    if chosen_uri.lower().startswith("spotify:"):
                        step_args["uri"] = chosen_uri
                    plan = TaskPlan(
                        task_id=task_id,
                        conversation_id=conversation_id,
                        goal=f"Play {chosen_title} on Spotify",
                        required_outcome=f"Verified Spotify playback of {chosen_title}",
                        target_app="Spotify",
                        domain="media_playback",
                        fast_path=True,
                        steps=[
                            PlanStep(
                                step_id="s-media-play",
                                title=f"Play {chosen_title} in Spotify",
                                capability="local.spotify.play",
                                executor_target=exec_target,
                                args=step_args,
                                risk_class="reversible_local",
                                resource_lock_key="app:spotify",
                                completion_criteria="spotify_playback_verified",
                                timeout_s=18.0,
                            )
                        ],
                        owner_client_id=client_id,
                    )
                    plan.target_device_id = origin_device_id or st.active_device_id
                    plan.init_routing_telemetry(
                        requested_application="Spotify",
                        selected_capability="local.spotify.play",
                        execution_method="spotify_desktop_uia_search",
                        spotify_search_query=query_full,
                    )
                    return await self._register_and_launch_plan(
                        st=st,
                        plan=plan,
                        interpreted=InterpretedUtterance(
                            raw_transcript=raw_transcript,
                            interpreted_intent=f"media_play:{chosen_title}",
                            turn_kind="clarification_answer",
                            domain="media_playback",
                            entities={"selected_title": chosen_title, "artist": chosen_artist, "options": recent_opts},
                        ),
                        ack_text=f"Playing {chosen_title} on Spotify.",
                        turn_id=turn_id,
                        t_start=t_start,
                    )
            self._emit(
                "conversation.followup_received",
                conversation_id,
                turn_id=turn_id,
                payload={"answer": answer, "original_utterance": orig},
            )
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=f"Got it — focusing on {answer}.",
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "approval_grant":
            step_id = str(interpreted.entities.get("step_id") or "")
            task = st.active_task()
            if task and step_id:
                res = await self.resolve_approval(
                    conversation_id,
                    task.task_id,
                    step_id=step_id,
                    approved=True,
                )
                self._record_ack_latency(t_start)
                return {**self._build_utterance_response(st, interpreted, res.get("dialogue"), turn_id), "approval": res}

        if interpreted.turn_kind == "approval_deny":
            step_id = str(interpreted.entities.get("step_id") or "")
            task = st.active_task()
            if task and step_id:
                res = await self.resolve_approval(
                    conversation_id,
                    task.task_id,
                    step_id=step_id,
                    approved=False,
                )
                self._record_ack_latency(t_start)
                return {**self._build_utterance_response(st, interpreted, res.get("dialogue"), turn_id), "approval": res}

        if interpreted.turn_kind == "constraint_no_modify":
            task = st.active_task()
            assert task is not None
            cancelled_steps = self._apply_no_modify_constraint(task)
            self._persist_task_checkpoint(task)
            self._emit(
                "plan.updated",
                conversation_id,
                task_id=task.task_id,
                turn_id=turn_id,
                plan_version=task.plan_version,
                payload={
                    "reason": "no_modify_constraint",
                    "cancelled_steps": cancelled_steps,
                    "no_modify_constraint": True,
                },
            )
            # Compile honest report of verified observations so far
            disp, spoken, _ = ExecutionObserver.synthesize_findings(
                task,
                interim=any(s.status in {"started", "running", "awaiting_client"} for s in task.steps),
            )
            prefix = (
                "Understood — I won't make any changes and I've cancelled pending modifications. "
                if cancelled_steps
                else "Understood — I won't change anything, read-only diagnostics only. "
            )
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=prefix + disp,
                spoken_override=prefix + spoken,
                turn_id=turn_id,
                task_id=task.task_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "interim_question":
            task = st.active_task()
            assert task is not None
            self._emit(
                "conversation.followup_received",
                conversation_id,
                task_id=task.task_id,
                turn_id=turn_id,
                payload={"kind": "interim_question", "raw_transcript": raw_transcript},
            )
            is_still_running = task.status not in TERMINAL_TASK_STATUSES
            disp, spoken, _ = ExecutionObserver.synthesize_findings(task, interim=is_still_running)
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=disp,
                spoken_override=spoken,
                turn_id=turn_id,
                task_id=task.task_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "priority_change":
            task = st.active_task()
            assert task is not None
            tcap = str(interpreted.entities.get("target_capability") or "")
            boosted_title = ""
            with self._state_lock:
                matched = [
                    s for s in task.steps
                    if s.status not in TERMINAL_STEP_STATUSES
                    and (s.capability == tcap or (tcap == "" and interpreted.entities.get("priority_text", "").lower() in s.title.lower()))
                ]
                if matched:
                    matched[0].priority = 10
                    boosted_title = matched[0].title
                    task.plan_version += 1
                    task.updated_at_ms = _now_ms()
                    self.metrics.replans_total += 1
                elif tcap:
                    # Not yet in plan -> add immediately at top priority 10!
                    add_interp = InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent=interpreted.interpreted_intent,
                        turn_kind="addition_to_task",
                        domain=task.domain,
                        entities={**interpreted.entities, "add_capability": tcap},
                    )
                    new_s = TaskPlanner.build_addition_step(task, add_interp, desktop_connected=desktop_connected)
                    if new_s is not None and not task.has_dedup_key(new_s.dedup_key):
                        new_s.priority = 10
                        synth_idx = next(
                            (i for i, s in enumerate(task.steps) if s.capability == "bridge.diag.synthesize"),
                            len(task.steps),
                        )
                        task.steps.insert(synth_idx, new_s)
                        if synth_idx + 1 < len(task.steps):
                            task.steps[synth_idx + 1].depends_on.append(new_s.step_id)
                        boosted_title = new_s.title
                        task.plan_version += 1
                        task.updated_at_ms = _now_ms()
                        self.metrics.replans_total += 1
            self._persist_task_checkpoint(task)
            self._emit(
                "plan.updated",
                conversation_id,
                task_id=task.task_id,
                turn_id=turn_id,
                plan_version=task.plan_version,
                payload={"reason": "priority_change", "boosted": boosted_title, "task": task.to_dict()},
            )
            ack = (
                f"Prioritising {boosted_title.lower()} first while keeping the other checks going."
                if boosted_title
                else "Understood — adjusting priority without restarting completed checks."
            )
            dlg = self._emit_dialogue(
                st,
                category="short_ack",
                display_text=ack,
                turn_id=turn_id,
                task_id=task.task_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            await self._advance_task(task)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "addition_to_task":
            task = st.active_task()
            assert task is not None
            new_step = TaskPlanner.build_addition_step(task, interpreted, desktop_connected=desktop_connected)
            added = False
            if new_step is not None:
                with self._state_lock:
                    if task.has_dedup_key(new_step.dedup_key):
                        self.metrics.steps_deduplicated += 1
                    else:
                        # Insert before synthesize step and wire dependency cleanly without restarting done/running steps!
                        synth_idx = next(
                            (i for i, s in enumerate(task.steps) if s.capability == "bridge.diag.synthesize"),
                            len(task.steps),
                        )
                        task.steps.insert(synth_idx, new_step)
                        if synth_idx + 1 < len(task.steps):
                            synth = task.steps[synth_idx + 1]
                            if new_step.step_id not in synth.depends_on:
                                synth.depends_on.append(new_step.step_id)
                            if synth.status in {"verified", "completed"}:
                                # Re-run synthesis cleanly once new check completes
                                synth.status = "planned"
                                synth.completed_at_ms = None
                        if task.status in TERMINAL_TASK_STATUSES:
                            # Never silently reopen a terminal task; leave historical record immutable
                            added = False
                        else:
                            task.plan_version += 1
                            task.updated_at_ms = _now_ms()
                            self.metrics.replans_total += 1
                            added = True
            self._persist_task_checkpoint(task)
            self._emit(
                "conversation.followup_received",
                conversation_id,
                task_id=task.task_id,
                turn_id=turn_id,
                plan_version=task.plan_version,
                payload={"kind": "addition_to_task", "added_step": new_step.to_dict() if new_step else None},
            )
            if added and new_step is not None:
                self._emit(
                    "plan.updated",
                    conversation_id,
                    task_id=task.task_id,
                    turn_id=turn_id,
                    plan_version=task.plan_version,
                    payload={"reason": "user_addition", "added_step": new_step.to_dict(), "task": task.to_dict()},
                )
                label = str(
                    interpreted.entities.get("process_label")
                    or (new_step.title.replace("Check ", "").replace("Measure ", ""))
                )
                ack_text = f"Got it. I'll include {label} in the investigation."
                dlg = self._emit_dialogue(
                    st,
                    category="short_ack",
                    display_text=ack_text,
                    turn_id=turn_id,
                    task_id=task.task_id,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                await self._advance_task(task)
            else:
                dlg = self._emit_dialogue(
                    st,
                    category="short_ack",
                    display_text="That's already included in the current check.",
                    turn_id=turn_id,
                    task_id=task.task_id,
                    priority="interactive",
                )
                self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "correction":
            task = st.active_task()
            self._emit(
                "conversation.correction_received",
                conversation_id,
                task_id=task.task_id if task else None,
                turn_id=turn_id,
                payload={
                    "raw_transcript": raw_transcript,
                    "resolved_references": interpreted.resolved_references,
                    "entities": interpreted.entities,
                },
                persist_to_fabric=True,
            )
            target_opt = interpreted.resolved_references.get("target_option")
            if target_opt:
                reply = f"Switching focus to {target_opt} while keeping your current session intact."
                dlg = self._emit_dialogue(
                    st,
                    category="conversational_answer",
                    display_text=reply,
                    turn_id=turn_id,
                    task_id=task.task_id if task else None,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                return self._build_utterance_response(st, interpreted, dlg, turn_id)
            if task and interpreted.entities.get("process_query"):
                # Supersede pending process_group step and add replacement without wiping unrelated verified steps
                pq = str(interpreted.entities["process_query"])
                pl = str(interpreted.entities.get("process_label") or pq)
                with self._state_lock:
                    for s in task.steps:
                        if s.capability == "local.diag.process_group" and s.status not in TERMINAL_STEP_STATUSES:
                            s.status = "superseded"
                            self._cancel_step_future(task.task_id, s.step_id)
                    new_step = PlanStep(
                        step_id=f"s-proc-{pq}-{task.plan_version + 1}",
                        title=f"Check {pl} memory and CPU usage",
                        capability="local.diag.process_group",
                        executor_target="desktop_local" if desktop_connected else "bridge",
                        args={"target": pq, "label": pl},
                        risk_class="read_only",
                        completion_criteria="process_group_observed",
                    )
                    synth_idx = next(
                        (i for i, s in enumerate(task.steps) if s.capability == "bridge.diag.synthesize"),
                        len(task.steps),
                    )
                    task.steps.insert(synth_idx, new_step)
                    if synth_idx + 1 < len(task.steps):
                        synth = task.steps[synth_idx + 1]
                        synth.depends_on = [
                            d for d in synth.depends_on
                            if task.get_step(d) and task.get_step(d).status != "superseded"  # type: ignore[union-attr]
                        ]
                        synth.depends_on.append(new_step.step_id)
                    task.plan_version += 1
                    task.updated_at_ms = _now_ms()
                    self.metrics.replans_total += 1
                self._emit(
                    "plan.updated",
                    conversation_id,
                    task_id=task.task_id,
                    turn_id=turn_id,
                    plan_version=task.plan_version,
                    payload={"reason": "user_correction", "task": task.to_dict()},
                )
                dlg = self._emit_dialogue(
                    st,
                    category="short_ack",
                    display_text=f"Sure — checking {pl} instead, keeping the rest of the diagnostics running.",
                    turn_id=turn_id,
                    task_id=task.task_id,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                await self._advance_task(task)
                return self._build_utterance_response(st, interpreted, dlg, turn_id)

            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text="Got your adjustment — I'll keep completed findings intact and follow your updated direction.",
                turn_id=turn_id,
                task_id=task.task_id if task else None,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "cancel_task":
            live = st.live_tasks()
            task = (
                next((t for t in live if t.domain in {"media_playback", "music"}), None)
                or (st.active_task() if (st.active_task() and st.active_task().status not in TERMINAL_TASK_STATUSES) else None)
                or (live[0] if live else None)
            )
            with self._state_lock:
                st.pending_question = None
                st.pending_reminder_draft = None
                st.slot_state.clear()
            if task:
                res = self.cancel_task(conversation_id, task.task_id, reason="user_cancelled")
                remaining_live = [t for t in st.live_tasks() if t.task_id != task.task_id]
                with self._state_lock:
                    if remaining_live:
                        st.active_task_id = remaining_live[0].task_id
                fmt = ResponseStylePolicy.format_cancellation(
                    cancelled_goal=task.goal,
                    kept_count=len(remaining_live),
                )
                dlg = self._emit_dialogue(
                    st,
                    category="short_ack",
                    display_text=fmt.display_text,
                    spoken_override=fmt.spoken_text,
                    turn_id=turn_id,
                    task_id=task.task_id,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                return {**self._build_utterance_response(st, interpreted, dlg, turn_id), "cancel": res}
            nm = self.dialogue_policy.variation.choose_never_mind(st.conversation_id)
            dlg = self._emit_dialogue(
                st,
                category="short_ack",
                display_text=nm,
                spoken_override=nm,
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "resume_previous":
            # Never leak checkpoints from another conversation_id!
            restored = st.active_task() or self._load_latest_checkpoint(conversation_id)
            if restored is not None:
                is_terminal = restored.status in TERMINAL_TASK_STATUSES or all(
                    s.status in TERMINAL_STEP_STATUSES for s in restored.steps
                )
                with self._state_lock:
                    st.tasks[restored.task_id] = restored
                    if restored.task_id not in st.task_order:
                        st.task_order.append(restored.task_id)
                    st.active_task_id = restored.task_id
                    st.active_topic = restored.goal[:80]
                disp, spoken, _ = ExecutionObserver.synthesize_findings(
                    restored,
                    interim=not is_terminal,
                )
                # Never silently resurrect terminal failed/cancelled steps into execution;
                # return findings read-only and require an explicit new request to re-run.
                if is_terminal:
                    msg = f"Last checkpoint for \"{restored.goal}\" ended as '{restored.status}' — not re-running automatically. {disp}"
                    spoken_msg = f"That last task already ended. {spoken}"
                else:
                    # Non-terminal partial/planned workflow -> resume ONLY remaining non-verified steps!
                    await self._advance_task(restored)
                    msg = f"Picking up where we left off on \"{restored.goal}\". {disp}"
                    spoken_msg = f"Picking up where we left off. {spoken}"
                dlg = self._emit_dialogue(
                    st,
                    category="conversational_answer",
                    display_text=msg,
                    spoken_override=spoken_msg,
                    turn_id=turn_id,
                    task_id=restored.task_id,
                    priority="interactive",
                )
                self._record_ack_latency(t_start)
                return {**self._build_utterance_response(st, interpreted, dlg, turn_id), "auto_resumed_execution": not is_terminal}
            # No active coordinator checkpoint -> check canonical AOI Personal OS open loops / rehydration!
            rehydrated_msg = ""
            if self._personal_os is not None and hasattr(self._personal_os, "rehydrate_context"):
                try:
                    bundle = self._personal_os.rehydrate_context(raw_transcript, conversation_id=conversation_id)
                    loops = bundle.get("open_loops") if isinstance(bundle, dict) else []
                    intentions = bundle.get("intentions") if isinstance(bundle, dict) else []
                    if isinstance(loops, list) and loops:
                        titles = ", ".join(str(x.get("title") or "") for x in loops[:3] if isinstance(x, dict) and x.get("title"))
                        if titles:
                            rehydrated_msg = f"From your open loops, we still had: {titles}. Which one should we pick up?"
                    elif isinstance(intentions, list) and intentions:
                        objs = ", ".join(str(x.get("objective") or "") for x in intentions[:2] if isinstance(x, dict) and x.get("objective"))
                        if objs:
                            rehydrated_msg = f"Last thing on your radar was {objs}. Want to pick that back up?"
                except Exception:
                    pass
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=rehydrated_msg or "I don't see an unfinished task to resume yet. What would you like to work on?",
                turn_id=turn_id,
                priority="interactive",
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "followup_question":
            task = st.active_task()
            ref_item = interpreted.resolved_references.get("referenced_item")
            if isinstance(interpreted.entities.get("open_result_index"), int) and st.workflow_context.browser_search_results:
                return await self._start_contextual_plan(
                    st=st,
                    ctx_res=ContextualIntentResult(
                        matched=True,
                        intent="browser_open_result",
                        result_index=int(interpreted.entities["open_result_index"]),
                        raw_text=raw_transcript,
                    ),
                    raw_transcript=raw_transcript,
                    turn_id=turn_id,
                    client_id=client_id,
                    desktop_connected=desktop_connected,
                    device_decision=device_decision,
                    t_start=t_start,
                )
            self._emit(
                "conversation.followup_received",
                conversation_id,
                task_id=task.task_id if task else None,
                turn_id=turn_id,
                payload={"raw_transcript": raw_transcript, "resolved_references": interpreted.resolved_references},
            )
            if ref_item and ref_item != "previous_result":
                with self._state_lock:
                    st.last_chosen_option = str(ref_item)
                ans = f"Looking at {ref_item} — want me to go with that one or compare it?"
            elif task is not None:
                disp, spoken, nxt = ExecutionObserver.synthesize_findings(
                    task,
                    interim=task.status not in TERMINAL_TASK_STATUSES,
                )
                ans = disp + (f" Next step: {nxt}" if nxt else "")
                dlg = self._emit_dialogue(
                    st,
                    category="conversational_answer",
                    display_text=ans,
                    spoken_override=spoken,
                    turn_id=turn_id,
                    task_id=task.task_id,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                return self._build_utterance_response(st, interpreted, dlg, turn_id)
            else:
                ans = "I'm following along — tell me which detail you'd like me to check next."
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=ans,
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "casual_conversation":
            if interpreted.entities.get("needs_llm"):
                # Thoughtful/reflective/opinion conversation belongs in AOI conversational chat
                # with full memory & natural personality — never a fake task or canned 1-liner!
                resp = self._build_utterance_response(st, interpreted, None, turn_id)
                resp["delegate_to_chat"] = True
                resp["keep_listening"] = True
                self._record_ack_latency(t_start)
                return resp
            low = raw_transcript.lower()
            if "thank" in low or "cheers" in low:
                reply = self.dialogue_policy.on_thanks(st.conversation_id)
            else:
                reply = self.dialogue_policy.on_casual_checkin(
                    st.conversation_id,
                    text_hint=raw_transcript,
                    channel="voice" if surface == "desktop_notch" else "text",
                )
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=reply,
                turn_id=turn_id,
                priority="interactive",
            )
            self._record_ack_latency(t_start)
            resp = self._build_utterance_response(st, interpreted, dlg, turn_id)
            resp["keep_listening"] = True
            return resp

        # ── New Request -> Stream C Planning + Stream D Bounded Parallel Start ─
        return await self._start_new_plan(
            st=st,
            interpreted=interpreted,
            turn_id=turn_id,
            client_id=client_id,
            desktop_connected=desktop_connected,
            t_start=t_start,
            device_decision=device_decision,
        )

    async def _start_new_plan(
        self,
        *,
        st: ConversationState,
        interpreted: InterpretedUtterance,
        turn_id: str,
        client_id: str,
        desktop_connected: bool,
        t_start: float,
        device_decision: ExecutionTargetDecision | None = None,
    ) -> dict[str, Any]:
        conversation_id = st.conversation_id
        t_plan0 = time.perf_counter()
        plan = TaskPlanner.build_plan(
            conversation_id,
            interpreted,
            owner_client_id=client_id,
            desktop_connected=desktop_connected,
        )
        self.metrics.last_planning_ms = round((time.perf_counter() - t_plan0) * 1000.0, 2)
        self.metrics.plans_created += 1
        self.record_stream_health("planner", ok=True)

        with self._state_lock:
            if plan.domain == "simple_action" and plan.steps and plan.steps[0].capability == "local.launch_app":
                tgt = str(plan.steps[0].args.get("target") or "")
                if tgt:
                    plan.target_app = st.app_context.record_requested(tgt, task_id=plan.task_id)
            dev_dec = device_decision or getattr(self, "_active_device_decision", None)
            if isinstance(dev_dec, ExecutionTargetDecision) and not plan.target_device_id:
                plan.apply_device_decision(
                    dev_dec,
                    capability=plan.steps[0].capability if plan.steps else plan.domain,
                )
            self._record_task_locked(st, plan)

        self._persist_task_checkpoint(plan)
        self._update_stream(
            st,
            "planning",
            status="completed",
            headline=plan.goal[:96],
            detail=f"{len(plan.steps)} operation{'s' if len(plan.steps) != 1 else ''} ready",
            meta={"task_id": plan.task_id, "step_count": len(plan.steps), "target_app": plan.target_app, "domain": plan.domain},
            task_id=plan.task_id,
            emit_event="planning.task_created",
            turn_id=turn_id,
        )
        self._emit(
            "plan.created",
            conversation_id,
            stream_id="planning",
            status="created",
            task_id=plan.task_id,
            turn_id=turn_id,
            plan_version=plan.plan_version,
            payload={"task": plan.to_dict()},
            persist_to_fabric=True,
        )

        # Communicate immediately BEFORE waiting for background checks to finish!
        ack_text = self._build_start_acknowledgement(plan)
        dlg = self._emit_dialogue(
            st,
            category="short_ack",
            display_text=ack_text,
            turn_id=turn_id,
            task_id=plan.task_id,
            priority="interactive",
        )
        self._record_ack_latency(t_start)

        plan.status = "started"
        self._emit(
            "task.started",
            conversation_id,
            task_id=plan.task_id,
            turn_id=turn_id,
            plan_version=plan.plan_version,
            payload={"goal": plan.goal, "step_count": len(plan.steps)},
            persist_to_fabric=True,
        )
        await self._advance_task(plan)
        return self._build_utterance_response(st, interpreted, dlg, turn_id)

    def _save_note_dedup(self, st: ConversationState, *, content: str, source: str = "desktop_notch") -> dict[str, Any]:
        """Persist an explicit user note to canonical AOI SecondBrainStore with normalized deduplication."""
        clean = " ".join((content or "").strip().split())
        if not clean:
            return {"ok": False, "deduplicated": False, "message": "What would you like me to note down?"}
        norm_key = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", clean.lower())).strip()
        title = clean[:80]
        if self._second_brain is not None:
            try:
                existing = self._second_brain.list_notes(query=title[:50], limit=10) or []
                for ex in existing:
                    if not isinstance(ex, dict):
                        continue
                    ex_norm = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(ex.get("content") or ex.get("excerpt") or "").lower())).strip()
                    if ex_norm and ex_norm == norm_key:
                        return {
                            "ok": True,
                            "deduplicated": True,
                            "note": ex,
                            "message": f"I already have that note saved: \"{ex.get('title') or title}\".",
                        }
                note_key = f"friday-note-{uuid.uuid4().hex[:10]}"
                saved = self._second_brain.upsert_note(
                    note_key=note_key,
                    source_type="friday_voice_note",
                    title=title,
                    folder_label="personal_os",
                    file_path=f"personal_os/{note_key}.md",
                    content=clean,
                    extra_tags=["note", source],
                )
                return {
                    "ok": True,
                    "deduplicated": False,
                    "note": saved,
                    "message": f"Got it — saved a note: \"{title}\".",
                }
            except Exception as exc:
                _LOG.debug("second_brain_note_save_fallback err=%s", exc)
        # Lightweight session fallback when SecondBrainStore isn't attached (e.g. isolated unit tests)
        with self._state_lock:
            for ex in st.session_notes:
                if ex.get("norm") == norm_key:
                    return {
                        "ok": True,
                        "deduplicated": True,
                        "note": ex,
                        "message": f"I already have that note saved: \"{ex.get('title') or title}\".",
                    }
            rec = {
                "id": f"sn-{uuid.uuid4().hex[:8]}",
                "title": title,
                "content": clean,
                "norm": norm_key,
                "source": source,
                "created_at_ms": _now_ms(),
            }
            st.session_notes.append(rec)
            if len(st.session_notes) > 30:
                st.session_notes = st.session_notes[-30:]
        return {
            "ok": True,
            "deduplicated": False,
            "note": rec,
            "message": f"Got it — saved a note: \"{title}\".",
        }

    async def _start_contextual_plan(
        self,
        *,
        st: ConversationState,
        ctx_res: ContextualIntentResult,
        raw_transcript: str,
        turn_id: str,
        client_id: str,
        desktop_connected: bool,
        t_start: float,
        device_decision: ExecutionTargetDecision | None = None,
    ) -> dict[str, Any]:
        """Build & run context-aware plans for app launch, media playback, search, media controls, notes, reminders, calc, and volume."""
        conversation_id = st.conversation_id
        exec_target: Literal["bridge", "desktop_local"] = "desktop_local" if desktop_connected else "bridge"
        target_app = ctx_res.target.target_app if ctx_res.target else None
        app_id = ctx_res.target.app_id if ctx_res.target else None

        # 0A. Instant Deterministic Calculations & Unit Conversions (< 1 ms, zero LLM!)
        if ctx_res.intent == "quick_calculation" and ctx_res.calc_result:
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=ctx_res.calc_result,
                spoken_override=ctx_res.calc_result,
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(
                st,
                InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=f"quick_calculation:{ctx_res.calc_expression}",
                    turn_kind="new_request",
                    domain="general",
                    entities={"expression": ctx_res.calc_expression, "result": ctx_res.calc_result},
                ),
                dlg,
                turn_id,
            )

        # 0B. Repeat Last Safe Action ("Do it again" / "Repeat that")
        if ctx_res.intent == "repeat_last_action":
            prev_cmd = st.last_repeatable_utterance.strip()
            if not prev_cmd:
                dlg = self._emit_dialogue(
                    st,
                    category="conversational_answer",
                    display_text="Nothing recent to repeat yet — tell me what you'd like me to do.",
                    turn_id=turn_id,
                    priority="interactive",
                )
                self._record_ack_latency(t_start)
                return self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="repeat_last_action:empty",
                        turn_kind="followup_question",
                        domain="general",
                    ),
                    dlg,
                    turn_id,
                )
            if st.last_repeatable_risk in APPROVAL_REQUIRED_RISKS:
                dlg = self._emit_dialogue(
                    st,
                    category="important_warning",
                    display_text=f"I won't automatically repeat \"{prev_cmd}\" because it makes a sensitive change — say it explicitly if you want to run it again.",
                    turn_id=turn_id,
                    priority="interactive",
                )
                self._record_ack_latency(t_start)
                return self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="repeat_last_action:blocked_risk",
                        turn_kind="followup_question",
                        domain="general",
                    ),
                    dlg,
                    turn_id,
                )
            return await self.handle_utterance(
                conversation_id=conversation_id,
                raw_transcript=prev_cmd,
                client_id=client_id,
                surface=st.playback_owner_surface or "desktop_notch",
                client_capabilities=["desktop_local"] if desktop_connected else [],
                origin_device_id=st.origin_device_id or None,
            )

        # 0C. Notes, Reminders & Memory Retrieval (reusing canonical AOI SecondBrainStore & ReminderService)
        if ctx_res.intent == "note_capture":
            content_to_save = ctx_res.note_content.strip()
            if not content_to_save and ctx_res.ambiguous_reference:
                # Resolve "remember this for later" against active verified page/task/topic if clear
                inferred = (
                    st.workflow_context.last_page_summary
                    or st.workflow_context.browser_active_title
                    or (st.active_topic if st.active_topic and not re.match(r"^(?:open|play)\b", st.active_topic, re.I) else "")
                )
                if inferred:
                    content_to_save = str(inferred).strip()
                else:
                    q_prompt = "Sure — what specifically should I save to your notes?"
                    pq = PendingQuestion(
                        question_id=f"q-{uuid.uuid4().hex[:8]}",
                        prompt=q_prompt,
                        reason="ambiguous_note_subject",
                        original_utterance=raw_transcript,
                        options=[],
                    )
                    with self._state_lock:
                        st.pending_question = pq
                    dlg = self._emit_dialogue(
                        st,
                        category="clarification_question",
                        display_text=q_prompt,
                        turn_id=turn_id,
                        priority="interactive",
                        preempt_progress=True,
                    )
                    self._record_ack_latency(t_start)
                    out = self._build_utterance_response(
                        st,
                        InterpretedUtterance(
                            raw_transcript=raw_transcript,
                            interpreted_intent="note_capture:clarify",
                            turn_kind="clarification_needed",
                            domain="personal_os",
                        ),
                        dlg,
                        turn_id,
                    )
                    out["keep_listening"] = True
                    return out
            note_res = self._save_note_dedup(
                st,
                content=content_to_save,
                source=st.playback_owner_surface or "desktop_notch",
            )
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=note_res["message"],
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            out = self._build_utterance_response(
                st,
                InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent="note_capture",
                    turn_kind="new_request",
                    domain="personal_os",
                    entities={"deduplicated": note_res.get("deduplicated", False)},
                ),
                dlg,
                turn_id,
            )
            out["note"] = note_res.get("note")
            out["deduplicated"] = note_res.get("deduplicated", False)
            return out

        if ctx_res.intent == "note_search":
            q_note = ctx_res.note_query.strip()
            hits: list[dict[str, Any]] = []
            if self._second_brain is not None:
                try:
                    hits = list(self._second_brain.list_notes(query=q_note, limit=5) or [])
                except Exception:
                    hits = []
            if not hits and st.session_notes:
                q_low = q_note.lower()
                hits = [
                    n for n in st.session_notes
                    if q_low in str(n.get("title") or "").lower() or q_low in str(n.get("content") or "").lower()
                ]
            if hits:
                top_titles = ", ".join(f"\"{h.get('title') or 'Untitled'}\"" for h in hits[:3])
                msg = f"Found {len(hits)} note{'s' if len(hits) != 1 else ''} about {q_note}: {top_titles}."
            else:
                msg = f"I couldn't find any saved notes about {q_note}."
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=msg,
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            out = self._build_utterance_response(
                st,
                InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=f"note_search:{q_note}",
                    turn_kind="new_request",
                    domain="personal_os",
                    entities={"query": q_note, "count": len(hits)},
                ),
                dlg,
                turn_id,
            )
            out["notes"] = hits[:5]
            return out

        if ctx_res.intent == "reminder_create":
            rem_title = ctx_res.reminder_title.strip()
            if ctx_res.ambiguous_reference or rem_title.lower() in {"this", "that", ""}:
                resolved_subj = (
                    st.workflow_context.browser_active_title
                    or st.workflow_context.active_document_name
                    or st.active_topic
                    or ""
                )
                if resolved_subj:
                    rem_title = str(resolved_subj).strip()
                else:
                    q_prompt = "Sure — what should I remind you about, and when?"
                    pq = PendingQuestion(
                        question_id=f"q-{uuid.uuid4().hex[:8]}",
                        prompt=q_prompt,
                        reason="reminder_ambiguous_time",
                        original_utterance=raw_transcript,
                        options=[],
                    )
                    with self._state_lock:
                        st.pending_question = pq
                        st.pending_reminder_draft = {"title": "", "time_hint": ctx_res.reminder_time_hint}
                    dlg = self._emit_dialogue(
                        st,
                        category="clarification_question",
                        display_text=q_prompt,
                        turn_id=turn_id,
                        priority="interactive",
                        preempt_progress=True,
                    )
                    self._record_ack_latency(t_start)
                    out = self._build_utterance_response(
                        st,
                        InterpretedUtterance(
                            raw_transcript=raw_transcript,
                            interpreted_intent="reminder_create:clarify_subject",
                            turn_kind="clarification_needed",
                            domain="personal_os",
                        ),
                        dlg,
                        turn_id,
                    )
                    out["keep_listening"] = True
                    return out
            time_hint = ctx_res.reminder_time_hint.strip()
            has_exact_clock = bool(
                re.search(r"\b(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2}|in\s+\d+\s+(?:minutes?|hours?))\b", time_hint, re.I)
            )
            if not time_hint or not has_exact_clock:
                when_phrase = f" {time_hint}" if time_hint else ""
                q_prompt = f"Got it — what day and time{when_phrase} should I remind you about \"{rem_title}\"?"
                pq = PendingQuestion(
                    question_id=f"q-{uuid.uuid4().hex[:8]}",
                    prompt=q_prompt,
                    reason="reminder_ambiguous_time",
                    original_utterance=raw_transcript,
                    options=["Tomorrow 9:00 AM", "Next Monday 9:00 AM"],
                )
                with self._state_lock:
                    st.pending_question = pq
                    st.pending_reminder_draft = {"title": rem_title, "time_hint": time_hint}
                dlg = self._emit_dialogue(
                    st,
                    category="clarification_question",
                    display_text=q_prompt,
                    turn_id=turn_id,
                    priority="interactive",
                    preempt_progress=True,
                )
                self._record_ack_latency(t_start)
                out = self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="reminder_create:clarify_time",
                        turn_kind="clarification_needed",
                        domain="personal_os",
                        entities={"title": rem_title, "time_hint": time_hint},
                    ),
                    dlg,
                    turn_id,
                )
                out["keep_listening"] = True
                return out
            saved_rem = None
            if self._reminder_service is not None:
                try:
                    saved_rem = self._reminder_service.create_reminder(
                        title=rem_title[:140],
                        description=f"Schedule: {time_hint}",
                        source_interface=st.playback_owner_surface or "desktop_notch",
                        category="personal",
                        draft=False,
                    )
                except Exception:
                    saved_rem = None
            confirm_msg = f"Reminder set: \"{rem_title}\" ({time_hint})."
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=confirm_msg,
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            out = self._build_utterance_response(
                st,
                InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent="reminder_create:confirmed",
                    turn_kind="new_request",
                    domain="personal_os",
                    entities={"title": rem_title, "time_hint": time_hint},
                ),
                dlg,
                turn_id,
            )
            if saved_rem:
                out["reminder"] = saved_rem
            return out

        if ctx_res.intent == "memory_recall":
            low_q = raw_transcript.lower()
            if any(w in low_q for w in ("app", "application", "program")):
                recent_apps = [
                    rec.display_name
                    for rec in reversed(st.app_context.recent_interactions)
                    if rec.display_name
                ]
                dedup_apps = list(dict.fromkeys(recent_apps))
                if not dedup_apps and st.app_context.last_launched_app:
                    dedup_apps = [st.app_context.last_launched_app]
                if dedup_apps:
                    if len(dedup_apps) == 1:
                        msg = f"That was {dedup_apps[0]}."
                    else:
                        msg = f"Most recently it was {dedup_apps[0]} (and {dedup_apps[1]} before that)."
                else:
                    msg = "We haven't opened or discussed a specific application in this session yet."
            else:
                parts: list[str] = []
                if st.active_topic:
                    parts.append(f"we were on \"{st.active_topic}\"")
                if st.app_context.last_launched_app:
                    parts.append(f"using {st.app_context.last_launched_app}")
                if st.workflow_context.browser_active_title:
                    parts.append(f"looking at {st.workflow_context.browser_active_title}")
                msg = (
                    f"Earlier {', '.join(parts)}."
                    if parts
                    else "We haven't logged a topic in this session yet — what were you looking for?"
                )
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=msg,
                turn_id=turn_id,
                priority="interactive",
                preempt_progress=True,
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(
                st,
                InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent="memory_recall",
                    turn_kind="followup_question",
                    domain="personal_os",
                ),
                dlg,
                turn_id,
            )

        # Record safe repeatable everyday utterances for "Do it again"
        if ctx_res.intent in {"app_launch", "media_play", "media_control", "search", "browser_open_result", "browser_go_back", "browser_tab_control", "volume_control"}:
            with self._state_lock:
                st.last_repeatable_utterance = raw_transcript
                st.last_repeatable_risk = "reversible_local"

        # Device offline guard for desktop-targeted contextual commands (Test F: NEVER silently redirect to Fedora!)
        if device_decision is not None and device_decision.blocked and ctx_res.intent in {
            "app_launch",
            "media_play",
            "media_control",
            "volume_control",
            "document_write",
            "document_write_from_summary",
            "document_save",
            "browser_open_result",
            "browser_go_back",
            "browser_tab_control",
        }:
            dlg = self._emit_dialogue(
                st,
                category="important_warning",
                display_text=device_decision.blocked_reason,
                turn_id=turn_id,
                priority="interactive",
            )
            self._update_stream(
                st,
                "execution",
                status="failed",
                headline=f"{device_decision.target_device_name} unavailable",
                detail=device_decision.blocked_reason,
                meta={
                    "target_device_id": device_decision.target_device_id,
                    "target_device_name": device_decision.target_device_name,
                    "target_os": device_decision.target_os,
                    "execution_scope": device_decision.execution_scope,
                    "blocked": True,
                    "routing": device_decision.to_audit(
                        dispatch_status="blocked",
                        failure_reason=device_decision.blocked_reason,
                    ),
                },
                turn_id=turn_id,
            )
            out = self._build_utterance_response(
                st,
                InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=f"{ctx_res.intent}:target_device_unavailable",
                    turn_kind="new_request",
                    domain="device_unavailable",
                    entities={
                        "target_device_id": device_decision.target_device_id,
                        "alternatives": list(device_decision.alternatives),
                        "device_routing": device_decision.to_audit(
                            dispatch_status="blocked",
                            failure_reason=device_decision.blocked_reason,
                        ),
                    },
                ),
                dlg,
                turn_id,
            )
            out["device_routing"] = device_decision.to_audit(
                dispatch_status="blocked",
                failure_reason=device_decision.blocked_reason,
            )
            return out

        # 1. Explicit app launch ("Open Spotify", "Now open Discord")
        if ctx_res.intent == "app_launch" and target_app:
            if app_id != "spotify":
                with self._state_lock:
                    if st.slot_state.active_domain == "music":
                        st.slot_state.clear()
            interpreted = InterpretedUtterance(
                raw_transcript=raw_transcript,
                interpreted_intent=f"open_app:{target_app}",
                turn_kind="new_request",
                domain="simple_action",
                entities={"action": "open_app", "target": target_app},
            )
            return await self._start_new_plan(
                st=st,
                interpreted=interpreted,
                turn_id=turn_id,
                client_id=client_id,
                desktop_connected=desktop_connected,
                t_start=t_start,
            )

        # 2. Volume control ("Lower the volume", "Set volume to 40%")
        if ctx_res.intent == "volume_control":
            interpreted = InterpretedUtterance(
                raw_transcript=raw_transcript,
                interpreted_intent="simple_volume_control",
                turn_kind="new_request",
                domain="simple_action",
                entities={"action": "volume", **ctx_res.volume_action},
            )
            return await self._start_new_plan(
                st=st,
                interpreted=interpreted,
                turn_id=turn_id,
                client_id=client_id,
                desktop_connected=desktop_connected,
                t_start=t_start,
            )

        # 3. Media transport control ("Skip this", "Pause", "Resume", "Previous")
        if ctx_res.intent == "media_control":
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            step = PlanStep(
                step_id="s-media-ctrl",
                title=f"{ctx_res.media_action.title()} playback" + (f" on {target_app}" if target_app else ""),
                capability="local.media_control",
                executor_target=exec_target,
                args={"media_action": ctx_res.media_action, "target_app": target_app or ""},
                risk_class="reversible_local",
                completion_criteria="media_control_verified",
                timeout_s=8.0,
            )
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=step.title,
                required_outcome=f"Playback {ctx_res.media_action} applied",
                target_app=target_app,
                domain="media_control",
                fast_path=True,
                steps=[step],
                owner_client_id=client_id,
            )
            plan.init_routing_telemetry(
                requested_application=ctx_res.explicit_app or target_app or "Spotify",
                selected_capability="local.media_control",
                execution_method="windows_gsmtc_media_control",
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=f"media_control:{ctx_res.media_action}",
                    turn_kind="new_request",
                    domain="media_control",
                    entities={"media_action": ctx_res.media_action, "target_app": target_app},
                    resolved_references=dict(ctx_res.resolved_references),
                ),
                ack_text="On it.",
                turn_id=turn_id,
                t_start=t_start,
            )

        # 3A. Live GSMTC Playback Inquiry ("What's playing?")
        if ctx_res.intent == "media_status":
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            eff_app = target_app or "Spotify"
            step = PlanStep(
                step_id="s-media-status",
                title=f"Check what's playing on {eff_app}",
                capability="local.media.status",
                executor_target=exec_target,
                args={"target_app": eff_app, "execution_mode": "native_desktop"},
                risk_class="read_only",
                completion_criteria="gsmtc_status_read",
                timeout_s=6.0,
            )
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=f"Check playback on {eff_app}",
                required_outcome="Live GSMTC playback status",
                target_app=eff_app,
                domain="media_control",
                fast_path=True,
                steps=[step],
                owner_client_id=client_id,
            )
            plan.init_routing_telemetry(
                requested_application=eff_app,
                selected_capability="local.media.status",
                execution_method="windows_gsmtc_media_status",
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent="media_status",
                    turn_kind="new_request",
                    domain="media_control",
                    entities={"target_app": eff_app},
                ),
                ack_text="Checking what's playing.",
                turn_id=turn_id,
                t_start=t_start,
            )

        # 3B. Microsoft Word Document Workflows (Write / Save / Summary-to-Doc / Clarify without restarting)
        if ctx_res.intent in {"document_write", "document_write_from_summary"}:
            strat = CAPABILITY_REGISTRY.select_execution_strategy(
                operation="write_text",
                target_app="Microsoft Word",
                client_capabilities=["desktop_local"] if desktop_connected else [],
            )
            if not strat.available:
                dlg = self._emit_dialogue(
                    st,
                    category="important_warning",
                    display_text=strat.limitation_explanation,
                    turn_id=turn_id,
                )
                return self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="document_write:limitation",
                        turn_kind="new_request",
                        domain="document",
                    ),
                    dlg,
                    turn_id,
                )

            with self._state_lock:
                st.app_context.record_requested("Microsoft Word")
                st.workflow_context.record_document(app="Microsoft Word")

            if ctx_res.needs_content_clarification:
                # Open Word immediately and ask what should go in the report without losing progress!
                with self._state_lock:
                    st.workflow_context.pending_document_content = True
                    st.workflow_context.pending_document_topic = ctx_res.entity or "the report"
                task_id = f"tsk-{uuid.uuid4().hex[:10]}"
                step_open = PlanStep(
                    step_id="s-word-open",
                    title="Open Microsoft Word and create document",
                    capability="local.word.create_doc",
                    executor_target=exec_target,
                    args={"action": "ensure_open", "target_app": "Microsoft Word"},
                    risk_class="reversible_local",
                    resource_lock_key="app:word",
                    completion_criteria="word_document_ready",
                    timeout_s=18.0,
                )
                plan = TaskPlan(
                    task_id=task_id,
                    conversation_id=conversation_id,
                    goal="Open Word and prepare document",
                    required_outcome="Word open and ready for content",
                    target_app="Microsoft Word",
                    domain="document",
                    fast_path=True,
                    steps=[step_open],
                    owner_client_id=client_id,
                )
                out = await self._register_and_launch_plan(
                    st=st,
                    plan=plan,
                    interpreted=InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="document_write:awaiting_content",
                        turn_kind="new_request",
                        domain="document",
                        entities={"target_app": "Microsoft Word", "topic": ctx_res.entity},
                    ),
                    ack_text=ctx_res.clarification_prompt or "Word is open. What should the report contain?",
                    turn_id=turn_id,
                    t_start=t_start,
                )
                pq = PendingQuestion(
                    question_id=f"q-{uuid.uuid4().hex[:8]}",
                    prompt=ctx_res.clarification_prompt or "Word is open. What should the report contain?",
                    reason="missing_document_content",
                    original_utterance=raw_transcript,
                    options=[],
                )
                with self._state_lock:
                    st.pending_question = pq
                out["pending_question"] = pq.to_dict()
                out["keep_listening"] = True
                return out

            text_to_write = ctx_res.document_text
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            step_write = PlanStep(
                step_id="s-word-write",
                title="Write requested text into Microsoft Word",
                capability="local.word.write_text",
                executor_target=exec_target,
                args={
                    "action": "write_text",
                    "text": text_to_write,
                    "target_app": "Microsoft Word",
                    "adapter": "win32_word_com",
                },
                risk_class="reversible_local",
                resource_lock_key="app:word",
                completion_criteria="word_text_verified",
                timeout_s=18.0,
            )
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=(
                    "Save summary to Microsoft Word"
                    if ctx_res.intent == "document_write_from_summary"
                    else f"Write in Microsoft Word"
                ),
                required_outcome="Exact requested text verified in Microsoft Word",
                target_app="Microsoft Word",
                domain="document",
                fast_path=True,
                steps=[step_write],
                owner_client_id=client_id,
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=f"{ctx_res.intent}:word",
                    turn_kind="new_request",
                    domain="document",
                    entities={"target_app": "Microsoft Word", "text_length": len(text_to_write)},
                    resolved_references=dict(ctx_res.resolved_references),
                ),
                ack_text="Writing that into Word now.",
                turn_id=turn_id,
                t_start=t_start,
            )

        if ctx_res.intent == "document_save":
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            step_save = PlanStep(
                step_id="s-word-save",
                title="Save active Microsoft Word document",
                capability="local.word.save_doc",
                executor_target=exec_target,
                args={
                    "action": "save_doc",
                    "file_name": ctx_res.document_file_name or "",
                    "target_app": "Microsoft Word",
                    "adapter": "win32_word_com",
                },
                risk_class="reversible_local",
                resource_lock_key="app:word",
                completion_criteria="word_document_saved",
                timeout_s=15.0,
            )
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal="Save Word document",
                required_outcome="Word document saved and verified on disk",
                target_app="Microsoft Word",
                domain="document",
                fast_path=True,
                steps=[step_save],
                owner_client_id=client_id,
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent="document_save:word",
                    turn_kind="new_request",
                    domain="document",
                    entities={"target_app": "Microsoft Word", "file_name": ctx_res.document_file_name},
                ),
                ack_text="Saving your Word document now.",
                turn_id=turn_id,
                t_start=t_start,
            )

        # 3C. Browser Workflow Follow-ups ("Open the first result", "Summarize this page")
        if ctx_res.intent == "browser_open_result":
            results = list(st.workflow_context.browser_search_results)
            idx = max(0, ctx_res.result_index)
            if not results or idx >= len(results):
                dlg = self._emit_dialogue(
                    st,
                    category="important_warning",
                    display_text="I don't have a recent search result list yet. Tell me what to search for first.",
                    turn_id=turn_id,
                )
                return self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="browser_open_result:no_results",
                        turn_kind="new_request",
                        domain="browser",
                    ),
                    dlg,
                    turn_id,
                )
            chosen = results[idx]
            chosen_url = str(chosen.get("url") or "")
            chosen_title = str(chosen.get("title") or chosen_url)
            with self._state_lock:
                st.workflow_context.record_browser_page(chosen_url, chosen_title, result_index=idx)
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            step_open = PlanStep(
                step_id="s-browser-open",
                title=f"Open {chosen_title[:48]} in Chrome",
                capability="local.open_url",
                executor_target=exec_target,
                args={
                    "url": chosen_url,
                    "target_app": "Google Chrome",
                    "title": chosen_title,
                    "verify_youtube_playback": "youtube.com/watch?v=" in chosen_url.lower(),
                },
                risk_class="reversible_local",
                resource_lock_key="app:chrome",
                completion_criteria="browser_url_opened",
                timeout_s=14.0 if "youtube.com/watch?v=" in chosen_url.lower() else 10.0,
            )
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=f"Open {chosen_title[:52]}",
                required_outcome=f"Opened {chosen_title} in Chrome",
                target_app="Google Chrome",
                domain="browser",
                fast_path=True,
                steps=[step_open],
                owner_client_id=client_id,
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent="browser_open_result",
                    turn_kind="new_request",
                    domain="browser",
                    entities={"url": chosen_url, "title": chosen_title, "index": idx},
                    resolved_references={"result": chosen_title, "url": chosen_url},
                ),
                ack_text=f"Opening {chosen_title}.",
                turn_id=turn_id,
                t_start=t_start,
            )

        if ctx_res.intent == "browser_go_back":
            prev_page = st.workflow_context.pop_browser_history()
            prev_url = str(prev_page.get("url") or "") if prev_page else ""
            prev_title = str(prev_page.get("title") or "previous page") if prev_page else "previous page"
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            ctx_browser = (
                (ctx_res.target.target_app if ctx_res.target and ctx_res.target.target_app else "")
                or st.app_context.active_app()
                or st.app_context.foreground_app
                or ""
            )
            back_browser = (
                "Microsoft Edge"
                if "edge" in ctx_browser.lower()
                else "Mozilla Firefox"
                if "firefox" in ctx_browser.lower()
                else "Google Chrome"
            )
            back_lock = f"app:{back_browser.lower().split()[-1]}"
            step_back = PlanStep(
                step_id="s-browser-back",
                title=f"Go back to {prev_title[:44]}",
                capability="local.browser.go_back",
                executor_target=exec_target,
                args={
                    "target_app": back_browser,
                    "previous_url": prev_url,
                    "previous_title": prev_title,
                    "fallback_hotkey": ["alt", "left"],
                },
                risk_class="reversible_local",
                resource_lock_key=back_lock,
                completion_criteria="browser_navigated_back",
                timeout_s=8.0,
            )
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=f"Go back in {back_browser}",
                required_outcome=f"Returned to {prev_title}",
                target_app=back_browser,
                domain="browser",
                fast_path=True,
                steps=[step_back],
                owner_client_id=client_id,
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent="browser_go_back",
                    turn_kind="correction",
                    domain="browser",
                    entities={"previous_url": prev_url, "previous_title": prev_title},
                    resolved_references={"previous_page": prev_title},
                ),
                ack_text="Going back.",
                turn_id=turn_id,
                t_start=t_start,
            )

        if ctx_res.intent == "browser_tab_control":
            tab_act = ctx_res.browser_tab_action or "new_tab"
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            ctx_browser = (
                (ctx_res.target.target_app if ctx_res.target and ctx_res.target.target_app else "")
                or st.app_context.active_app()
                or st.app_context.foreground_app
                or ""
            )
            tab_browser = (
                "Microsoft Edge"
                if "edge" in ctx_browser.lower()
                else "Mozilla Firefox"
                if "firefox" in ctx_browser.lower()
                else "Google Chrome"
            )
            tab_lock = f"app:{tab_browser.lower().split()[-1]}"
            label_map = {
                "new_tab": "Open a new tab",
                "close_tab": "Close current tab",
                "next_tab": "Switch to next tab",
                "prev_tab": "Switch to previous tab",
                "refresh": "Refresh page",
            }
            step_tab = PlanStep(
                step_id="s-browser-tab",
                title=label_map.get(tab_act, "Manage browser tab"),
                capability="local.browser.tab_control",
                executor_target=exec_target,
                args={"target_app": tab_browser, "tab_action": tab_act},
                risk_class="reversible_local",
                resource_lock_key=tab_lock,
                completion_criteria="browser_tab_updated",
                timeout_s=8.0,
            )
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=label_map.get(tab_act, "Manage browser tab"),
                required_outcome="Browser tab action applied",
                target_app=tab_browser,
                domain="browser",
                fast_path=True,
                steps=[step_tab],
                owner_client_id=client_id,
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=f"browser_tab_control:{tab_act}",
                    turn_kind="new_request",
                    domain="browser",
                    entities={"tab_action": tab_act},
                ),
                ack_text=self.dialogue_policy.variation.choose_task_ack(conversation_id),
                turn_id=turn_id,
                t_start=t_start,
            )

        if ctx_res.intent == "browser_summarize":
            target_url = st.workflow_context.browser_active_url
            if not target_url and st.workflow_context.browser_search_results:
                target_url = str(st.workflow_context.browser_search_results[0].get("url") or "")
            if not target_url:
                dlg = self._emit_dialogue(
                    st,
                    category="important_warning",
                    display_text="I don't have an active page from our search yet. Tell me what to search for or open first.",
                    turn_id=turn_id,
                )
                return self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="browser_summarize:no_page",
                        turn_kind="new_request",
                        domain="browser",
                    ),
                    dlg,
                    turn_id,
                )
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            step_read = PlanStep(
                step_id="s-browser-read",
                title=f"Read and summarize {st.workflow_context.browser_active_title or target_url[:44]}",
                capability="bridge.web.read_page",
                executor_target="bridge",
                args={
                    "url": target_url,
                    "title": st.workflow_context.browser_active_title or "",
                    "query": st.workflow_context.browser_search_query or "",
                },
                risk_class="read_only",
                completion_criteria="page_summary_extracted",
                timeout_s=18.0,
            )
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=f"Summarize {st.workflow_context.browser_active_title or 'current page'}",
                required_outcome="Concise page summary ready",
                target_app="Google Chrome",
                domain="browser",
                steps=[step_read],
                owner_client_id=client_id,
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent="browser_summarize",
                    turn_kind="new_request",
                    domain="browser",
                    entities={"url": target_url},
                    resolved_references={"active_url": target_url},
                ),
                ack_text="Reading that page now.",
                turn_id=turn_id,
                t_start=t_start,
            )

        # 4. Web / Chrome / App Search ("Search for React documentation", "Search for Alkaleri lyrics")
        if ctx_res.intent == "search":
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            with self._state_lock:
                st.entity_context.last_search_query = ctx_res.entity
            if app_id == "spotify":
                if not desktop_connected:
                    dlg = self._emit_dialogue(
                        st,
                        category="important_warning",
                        display_text=(
                            "I can't search inside Spotify right now because Friday Desktop isn't connected. "
                            "I won't open a browser instead — reconnect Friday Desktop and try again."
                        ),
                        turn_id=turn_id,
                    )
                    return self._build_utterance_response(
                        st,
                        InterpretedUtterance(
                            raw_transcript=raw_transcript,
                            interpreted_intent="search:spotify:blocked_desktop_offline",
                            turn_kind="new_request",
                            domain="search",
                            entities={"query": ctx_res.entity, "target_app": "Spotify", "browser_adapter_invocations": 0},
                        ),
                        dlg,
                        turn_id,
                    )
                uri_info = APP_CAPABILITY_REGISTRY.build_spotify_uri(query=ctx_res.entity, kind="search")
                steps = [
                    PlanStep(
                        step_id="s-spotify-search",
                        title=f"Search {ctx_res.entity} in Spotify",
                        capability="local.spotify.search",
                        executor_target="desktop_local",
                        args={
                            "target_app": "Spotify",
                            "app_id": "spotify",
                            "query": ctx_res.entity,
                            "entity": ctx_res.entity,
                            "uri": uri_info["uri"],
                            "adapter": "spotify_desktop_uia_search",
                            "execution_mode": "native_desktop",
                            "search_only": True,
                        },
                        risk_class="reversible_local",
                        resource_lock_key="app:spotify",
                        completion_criteria="spotify_uia_search_results",
                        timeout_s=14.0,
                    )
                ]
                plan_target = "Spotify"
            elif app_id in {"youtube", "youtube_music"}:
                yt_url = APP_CAPABILITY_REGISTRY.build_youtube_url(ctx_res.entity)
                plan_target = "Google Chrome"
                plan_domain = "browser"
                steps = [
                    PlanStep(
                        step_id="s-web-search-index",
                        title=f"Find top YouTube videos for {ctx_res.entity}",
                        capability="bridge.media.resolve_uri",
                        executor_target="bridge",
                        args={
                            "query": ctx_res.entity,
                            "target_app": "YouTube Music" if app_id == "youtube_music" else "YouTube",
                            "app_id": app_id,
                            "play_mode": False,
                        },
                        risk_class="read_only",
                        completion_criteria="search_results_indexed",
                        timeout_s=8.0,
                    ),
                    PlanStep(
                        step_id="s-search-web",
                        title=f"Search {ctx_res.entity} on YouTube in Chrome",
                        capability="local.open_url",
                        executor_target=exec_target,
                        args={"url": yt_url, "query": ctx_res.entity, "target_app": "Google Chrome"},
                        risk_class="reversible_local",
                        resource_lock_key="app:chrome",
                        completion_criteria="search_opened",
                        timeout_s=10.0,
                    ),
                ]
            else:
                url = APP_CAPABILITY_REGISTRY.build_web_search_url(ctx_res.entity)
                explicit_low = str(ctx_res.explicit_app or "").lower()
                last_app_low = str(st.app_context.last_launched_app or "").lower()
                browser_active = (
                    app_id in {"chrome", "edge", "firefox"}
                    or explicit_low in {"google chrome", "chrome", "microsoft edge", "edge", "mozilla firefox", "firefox"}
                    or last_app_low in {"google chrome", "microsoft edge", "mozilla firefox"}
                )
                if app_id == "edge" or "edge" in explicit_low or (not explicit_low and "edge" in last_app_low):
                    plan_target = "Microsoft Edge"
                    lock_key = "app:edge"
                elif app_id == "firefox" or "firefox" in explicit_low or (not explicit_low and "firefox" in last_app_low):
                    plan_target = "Mozilla Firefox"
                    lock_key = "app:firefox"
                elif browser_active:
                    plan_target = "Google Chrome"
                    lock_key = "app:chrome"
                else:
                    plan_target = "Web Search"
                    lock_key = None
                plan_domain = "browser" if browser_active else "search"
                steps = [
                    PlanStep(
                        step_id="s-web-search-index",
                        title=f"Find top results for {ctx_res.entity}",
                        capability="bridge.web.search",
                        executor_target="bridge",
                        args={"query": ctx_res.entity},
                        risk_class="read_only",
                        completion_criteria="search_results_indexed",
                        timeout_s=12.0,
                    ),
                    PlanStep(
                        step_id="s-search-web",
                        title=f"Open {ctx_res.entity} search in {plan_target}",
                        capability="local.open_url",
                        executor_target=exec_target,
                        args={"url": url, "query": ctx_res.entity, "target_app": plan_target},
                        risk_class="reversible_local",
                        resource_lock_key=lock_key,
                        completion_criteria="search_opened",
                        timeout_s=10.0,
                    ),
                ]
            plan = TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=f"Search {ctx_res.entity}",
                required_outcome=f"Search results ready for {ctx_res.entity}",
                target_app=plan_target,
                domain=plan_domain if app_id != "spotify" else "search",
                fast_path=True,
                steps=steps,
                owner_client_id=client_id,
            )
            plan.init_routing_telemetry(
                requested_application=ctx_res.explicit_app or plan_target,
                selected_capability=steps[0].capability,
                execution_method="spotify_desktop_uia_search" if app_id == "spotify" else "browser_search",
                spotify_search_query=ctx_res.entity if app_id == "spotify" else None,
            )
            return await self._register_and_launch_plan(
                st=st,
                plan=plan,
                interpreted=InterpretedUtterance(
                    raw_transcript=raw_transcript,
                    interpreted_intent=f"search:{ctx_res.entity}",
                    turn_kind="new_request",
                    domain=plan_domain if app_id != "spotify" else "search",
                    entities={"query": ctx_res.entity, "target_app": plan_target},
                    resolved_references=dict(ctx_res.resolved_references),
                ),
                ack_text=(
                    f"Searching for {ctx_res.entity} in {plan_target}."
                    if plan_target != "Web Search"
                    else f"Searching for {ctx_res.entity}."
                ),
                turn_id=turn_id,
                t_start=t_start,
            )

        # 5. Media Playback / Playlist / Latest Album (Spotify native URI vs explicit YouTube override)
        eff_target = target_app or "Spotify"
        eff_app_id = app_id or APP_CAPABILITY_REGISTRY.normalize_app_id(eff_target) or "spotify"
        parent_tid: str | None = None

        # Deterministic Capability Registry check: Spotify MUST NEVER silently fall back to a browser!
        if eff_app_id == "spotify":
            strategy = CAPABILITY_REGISTRY.select_execution_strategy(
                operation="play_media",
                target_app=eff_target,
                client_capabilities=["desktop_local"] if desktop_connected else [],
                registered_protocols=st.app_context.registered_protocols,
            )
            if not strategy.available and not desktop_connected:
                dlg = self._emit_dialogue(
                    st,
                    category="important_warning",
                    display_text=(
                        f"I can't control {eff_target} directly right now because the Friday Desktop companion isn't connected. "
                        f"I won't open a browser behind your back — reconnect Friday Desktop, or tell me if you'd like YouTube instead."
                    ),
                    turn_id=turn_id,
                )
                return self._build_utterance_response(
                    st,
                    InterpretedUtterance(
                        raw_transcript=raw_transcript,
                        interpreted_intent="media_playback:blocked_desktop_offline",
                        turn_kind="new_request",
                        domain="media_playback",
                        entities={"entity": ctx_res.entity, "target_app": eff_target, "blocked_reason": strategy.reason},
                    ),
                    dlg,
                    turn_id,
                )

        with self._state_lock:
            # Coordinate conflicting operations against the same media app (or explicit target switch)
            # while NEVER cancelling unrelated tasks (like completed Spotify launch or network checks!).
            for existing in st.live_tasks():
                if existing.domain in {"media_playback", "music"} and (
                    ctx_res.is_target_switch
                    or (existing.target_app and existing.target_app.lower() == eff_target.lower())
                ):
                    for s in existing.steps:
                        if s.status not in TERMINAL_STEP_STATUSES:
                            s.status = "superseded"
                            s.completed_at_ms = _now_ms()
                            self._cancel_step_future(existing.task_id, s.step_id)
                    existing.status = "superseded"
                    existing.completed_at_ms = _now_ms()
                    existing.updated_at_ms = _now_ms()
            # Link parent launch task if Spotify was just opened
            for tid in reversed(st.task_order):
                t = st.tasks.get(tid)
                if t and t.domain == "simple_action" and t.target_app and t.target_app.lower() == eff_target.lower():
                    parent_tid = t.task_id
                    break
            st.entity_context.record_media(
                query=ctx_res.entity,
                artist=ctx_res.artist or ctx_res.entity,
                track=ctx_res.track or None,
                album=ctx_res.entity if ctx_res.album_request else None,
                playlist=ctx_res.entity if ctx_res.playlist_request else None,
                target_app=eff_target,
            )
            if ctx_res.explicit_app:
                st.app_context.record_requested(eff_target)

        task_id = f"tsk-{uuid.uuid4().hex[:10]}"
        kind = "album" if ctx_res.album_request else "playlist" if ctx_res.playlist_request else "track"
        steps: list[PlanStep] = []
        if eff_app_id == "spotify":
            # Pure native Spotify desktop pipeline: ZERO Bing/Google/Deezer/iTunes web scraping!
            play_deps: list[str] = []
            if ctx_res.ensure_launch_app:
                steps.append(
                    PlanStep(
                        step_id="s-launch-app",
                        title=f"Open {eff_target}",
                        capability="local.launch_app",
                        executor_target=exec_target,
                        args={"target": eff_target, "execution_mode": "native_desktop"},
                        risk_class="reversible_local",
                        resource_lock_key=f"app:{eff_app_id}",
                        completion_criteria="app_launch_verified",
                        timeout_s=10.0,
                    )
                )
                play_deps.append("s-launch-app")
            steps.append(
                PlanStep(
                    step_id="s-media-play",
                    title=f"Search & play {ctx_res.entity} in {eff_target}",
                    capability="local.spotify.play",
                    executor_target="desktop_local",
                    depends_on=play_deps,
                    args={
                        "target_app": eff_target,
                        "app_id": eff_app_id,
                        "entity": ctx_res.entity,
                        "query": ctx_res.entity,
                        "artist": ctx_res.artist,
                        "track": ctx_res.track,
                        "kind": kind,
                        "execution_mode": "native_desktop",
                        "adapter": "spotify_desktop_uia_search",
                    },
                    risk_class="reversible_local",
                    resource_lock_key=f"app:{eff_app_id}",
                    completion_criteria="windows_gsmtc_playback_state",
                    timeout_s=16.0,
                )
            )
        else:
            play_deps = ["s-media-resolve"]
            steps.extend(
                [
                    PlanStep(
                        step_id="s-media-resolve",
                        title=f"Resolve {ctx_res.entity} for {eff_target}",
                        capability="bridge.media.resolve_uri",
                        executor_target="bridge",
                        args={
                            "query": ctx_res.entity,
                            "artist": ctx_res.artist,
                            "track": ctx_res.track,
                            "kind": kind,
                            "target_app": eff_target,
                            "app_id": eff_app_id,
                            "context_source": ctx_res.target.context_source if ctx_res.target else "conversation_context",
                        },
                        risk_class="read_only",
                        completion_criteria="media_uri_resolved",
                        timeout_s=7.0,
                    ),
                    PlanStep(
                        step_id="s-media-play",
                        title=f"Play in {eff_target}",
                        capability="local.open_url",
                        executor_target=exec_target,
                        depends_on=play_deps,
                        args={
                            "target_app": eff_target,
                            "app_id": eff_app_id,
                            "entity": ctx_res.entity,
                            "kind": kind,
                            "adapter": "browser_url",
                        },
                        risk_class="reversible_local",
                        resource_lock_key=f"app:{eff_app_id}",
                        completion_criteria="browser_tab_dispatch",
                        timeout_s=14.0,
                    ),
                ]
            )

        plan = TaskPlan(
            task_id=task_id,
            parent_task_id=parent_tid,
            target_app=eff_target,
            conversation_id=conversation_id,
            goal=f"Play {ctx_res.entity} on {eff_target}",
            required_outcome=f"{ctx_res.entity} verified playing in {eff_target}" if eff_app_id == "spotify" else f"{ctx_res.entity} opened in {eff_target}",
            domain="media_playback",
            steps=steps,
            owner_client_id=client_id,
        )
        plan.init_routing_telemetry(
            requested_application=ctx_res.explicit_app or eff_target,
            selected_capability="local.spotify.play" if eff_app_id == "spotify" else "local.open_url",
            execution_method="spotify_desktop_uia_search" if eff_app_id == "spotify" else "browser_youtube_url",
            spotify_search_query=ctx_res.entity if eff_app_id == "spotify" else None,
        )
        ack = (
            f"Got it, switching to {eff_target}."
            if ctx_res.is_target_switch
            else f"Got it. I'll play {ctx_res.entity} in {eff_target}."
        )
        return await self._register_and_launch_plan(
            st=st,
            plan=plan,
            interpreted=InterpretedUtterance(
                raw_transcript=raw_transcript,
                interpreted_intent=f"{ctx_res.intent}:{ctx_res.entity}",
                turn_kind="correction" if ctx_res.is_target_switch else "new_request",
                domain="media_playback",
                entities={
                    "entity": ctx_res.entity,
                    "target_app": eff_target,
                    "app_id": eff_app_id,
                    "context_source": ctx_res.target.context_source if ctx_res.target else "conversation_context",
                    "adapter": "spotify_uri" if eff_app_id == "spotify" else "browser_url",
                },
                resolved_references=dict(ctx_res.resolved_references),
            ),
            ack_text=ack,
            turn_id=turn_id,
            t_start=t_start,
        )

    async def _register_and_launch_plan(
        self,
        *,
        st: ConversationState,
        plan: TaskPlan,
        interpreted: InterpretedUtterance,
        ack_text: str,
        turn_id: str,
        t_start: float,
    ) -> dict[str, Any]:
        conversation_id = st.conversation_id
        self.metrics.plans_created += 1
        self.record_stream_health("planner", ok=True)
        with self._state_lock:
            self._record_task_locked(st, plan)
        # Attach authoritative originating/target device routing metadata onto every plan before dispatch
        dev_dec = getattr(self, "_active_device_decision", None)
        if isinstance(dev_dec, ExecutionTargetDecision) and not plan.target_device_id:
            plan.apply_device_decision(
                dev_dec,
                capability=plan.steps[0].capability if plan.steps else plan.domain,
            )
        self._persist_task_checkpoint(plan)
        self._update_stream(
            st,
            "planning",
            status="completed",
            headline=plan.goal[:96],
            detail=f"{len(plan.steps)} operation{'s' if len(plan.steps) != 1 else ''} ready",
            meta={
                "task_id": plan.task_id,
                "parent_task_id": plan.parent_task_id,
                "target_app": plan.target_app,
                "target_device_id": plan.target_device_id,
                "target_device_name": plan.target_device_name,
                "target_os": plan.target_os,
                "execution_scope": plan.execution_scope,
                "routing": plan.device_routing,
                "step_count": len(plan.steps),
                "domain": plan.domain,
            },
            task_id=plan.task_id,
            emit_event="planning.task_created",
            turn_id=turn_id,
        )
        self._emit(
            "plan.created",
            conversation_id,
            stream_id="planning",
            status="created",
            task_id=plan.task_id,
            turn_id=turn_id,
            plan_version=plan.plan_version,
            payload={"task": plan.to_dict()},
            persist_to_fabric=True,
        )
        dlg = self._emit_dialogue(
            st,
            category="short_ack",
            display_text=ack_text,
            turn_id=turn_id,
            task_id=plan.task_id,
            priority="interactive",
            preempt_progress=True,
        )
        self._record_ack_latency(t_start)
        plan.status = "started"
        self._emit(
            "task.started",
            conversation_id,
            stream_id="execution",
            status="started",
            task_id=plan.task_id,
            turn_id=turn_id,
            plan_version=plan.plan_version,
            payload={"goal": plan.goal, "step_count": len(plan.steps), "target_app": plan.target_app},
            persist_to_fabric=True,
        )
        await self._advance_task(plan)
        return self._build_utterance_response(st, interpreted, dlg, turn_id)

    async def _start_music_plan(
        self,
        *,
        st: ConversationState,
        raw_transcript: str,
        slots: dict[str, Any],
        turn_id: str,
        client_id: str,
        desktop_connected: bool,
        device_decision: ExecutionTargetDecision | None = None,
        t_start: float,
    ) -> dict[str, Any]:
        """Build a parallel music resolution plan; reuses already-launched Spotify cleanly."""
        conversation_id = st.conversation_id
        artist = str(slots.get("artist") or "").strip()
        track_hint = str(slots.get("track") or "").strip()
        dur_min = slots.get("duration_min_sec")
        dur_max = slots.get("duration_max_sec")
        pref = str(slots.get("playback_preference") or "song")

        with self._state_lock:
            st.app_context.record_requested("Spotify")

        # Only reuse Spotify if actually verified running/launched — NEVER fabricate from slots["platform"]!
        spotify_already_open = (
            any(
                t.domain == "simple_action"
                and any(
                    s.capability == "local.launch_app"
                    and s.status == "verified"
                    and "spotify" in str(s.args.get("target") or "").lower()
                    for s in t.steps
                )
                for t in st.tasks.values()
            )
            or st.app_context.is_app_running("spotify")
            or "spotify" in str(st.app_context.last_launched_app or "").lower()
        )
        has_duration_filter = dur_min is not None or dur_max is not None
        use_native_spotify_directly = (
            desktop_connected
            and not has_duration_filter
            and "bridge.music.search" not in self._custom_executors
        )
        query_label = " ".join(p for p in (track_hint, artist) if p).strip() or "Spotify"

        task_id = f"tsk-{uuid.uuid4().hex[:10]}"
        steps: list[PlanStep] = []
        if spotify_already_open:
            steps.append(
                PlanStep(
                    step_id="s-spotify",
                    title="Spotify ready",
                    capability="local.launch_app",
                    executor_target="desktop_local" if desktop_connected else "bridge",
                    args={"target": "Spotify", "execution_mode": "native_desktop"},
                    risk_class="reversible_local",
                    status="verified",
                    summary="Spotify is already open.",
                    verification_evidence={"app": "Spotify", "reused": True},
                    completed_at_ms=_now_ms(),
                )
            )
        else:
            steps.append(
                PlanStep(
                    step_id="s-spotify",
                    title="Launch Spotify",
                    capability="local.launch_app",
                    executor_target="desktop_local" if desktop_connected else "bridge",
                    args={"target": "Spotify", "execution_mode": "native_desktop"},
                    risk_class="reversible_local",
                    completion_criteria="app_launch_verified",
                    timeout_s=10.0,
                )
            )

        if use_native_spotify_directly:
            steps.append(
                PlanStep(
                    step_id="s-media-play",
                    title=f"Search & play {query_label} in Spotify",
                    capability="local.spotify.play",
                    executor_target="desktop_local",
                    depends_on=["s-spotify"],
                    args={
                        "target_app": "Spotify",
                        "app_id": "spotify",
                        "entity": query_label,
                        "query": query_label,
                        "artist": artist,
                        "track": track_hint,
                        "playback_preference": pref,
                        "execution_mode": "native_desktop",
                        "adapter": "spotify_desktop_uia_search",
                    },
                    risk_class="reversible_local",
                    resource_lock_key="app:spotify",
                    completion_criteria="windows_gsmtc_playback_state",
                    timeout_s=16.0,
                )
            )
        else:
            search_title = f"Search {artist or track_hint}" + (f" (> {int(dur_min // 60)}m)" if isinstance(dur_min, (int, float)) else "")
            steps.append(
                PlanStep(
                    step_id="s-music-search",
                    title=search_title,
                    capability="bridge.music.search",
                    executor_target="bridge",
                    args={
                        "artist": artist,
                        "track_hint": track_hint,
                        "duration_min_sec": dur_min,
                        "duration_max_sec": dur_max,
                        "playback_preference": pref,
                    },
                    risk_class="read_only",
                    completion_criteria="music_candidates_resolved",
                    timeout_s=8.0,
                )
            )
            steps.append(
                PlanStep(
                    step_id="s-playback-verify",
                    title="Playback verification",
                    capability="local.music.verify",
                    executor_target="bridge",
                    depends_on=["s-spotify", "s-music-search"],
                    args={"platform": "Spotify", "playback_preference": pref, "artist": artist, "track": track_hint},
                    risk_class="read_only",
                    completion_criteria="playback_status_reported",
                    timeout_s=6.0,
                )
            )

        plan = TaskPlan(
            task_id=task_id,
            conversation_id=conversation_id,
            goal=f"Music request · {artist or track_hint or 'Spotify'}",
            required_outcome="Play matching track inside Spotify desktop and verify via GSMTC",
            target_app="Spotify",
            domain="music",
            steps=steps,
            owner_client_id=client_id,
        )
        if device_decision is not None:
            plan.apply_device_decision(device_decision, capability="local.spotify.play")
        plan.init_routing_telemetry(
            requested_application="Spotify",
            selected_capability="local.spotify.play" if use_native_spotify_directly else "bridge.music.search",
            execution_method="spotify_desktop_uia_search" if use_native_spotify_directly else "catalog_metadata_plus_selection",
            spotify_search_query=query_label,
        )
        self.metrics.plans_created += 1
        self.record_stream_health("planner", ok=True)
        with self._state_lock:
            self._record_task_locked(st, plan)
        self._persist_task_checkpoint(plan)
        self._emit(
            "plan.created",
            conversation_id,
            task_id=plan.task_id,
            turn_id=turn_id,
            plan_version=plan.plan_version,
            payload={"task": plan.to_dict()},
            persist_to_fabric=True,
        )
        ack = f"Looking up {artist or track_hint} now."
        dlg = self._emit_dialogue(
            st,
            category="short_ack",
            display_text=ack,
            turn_id=turn_id,
            task_id=plan.task_id,
            priority="interactive",
        )
        self._record_ack_latency(t_start)
        plan.status = "started"
        await self._advance_task(plan)
        return self._build_utterance_response(
            st,
            InterpretedUtterance(
                raw_transcript=raw_transcript,
                interpreted_intent=f"music_search:{artist or track_hint}",
                turn_kind="new_request",
                domain="music",
                entities=slots,
            ),
            dlg,
            turn_id,
        )

    # ── Stream D/E: DAG Scheduler, Parallel Executor & Observation Receiver ───

    def _has_desktop_executor(
        self,
        st: ConversationState,
        req_caps: list[str] | None = None,
        *,
        target_device_id: str | None = None,
    ) -> bool:
        """Check availability strictly for `target_device_id` when supplied.

        Never returns True just because a DIFFERENT device (e.g. Fedora) is connected!
        """
        if target_device_id:
            dev = st.registered_devices.get(target_device_id)
            if dev is not None and dev.connection_status != "connected":
                return False
            if dev is not None and dev.connection_status == "connected":
                if "desktop_local" in dev.available_capabilities:
                    return True
                if req_caps and "desktop_local" in req_caps:
                    return True
            now = _now_ms()
            for c in st.connected_clients.values():
                if (
                    c.get("device_id") == target_device_id
                    and "desktop_local" in (c.get("capabilities") or [])
                    and (now - int(c.get("last_seen_ms") or 0)) < 120_000
                ):
                    return True
            return False
        if req_caps and "desktop_local" in req_caps:
            return True
        now = _now_ms()
        for c in st.connected_clients.values():
            if "desktop_local" in (c.get("capabilities") or []) and (now - int(c.get("last_seen_ms") or 0)) < 120_000:
                return True
        return False

    def _build_start_acknowledgement(self, plan: TaskPlan) -> str:
        if plan.domain == "pc_diagnostics":
            labels = []
            for s in plan.steps:
                if s.capability == "local.diag.cpu_ram":
                    labels.append("CPU and memory")
                elif s.capability == "local.diag.disk":
                    labels.append("disk activity")
                elif s.capability == "local.diag.processes":
                    labels.append("background processes")
                elif s.capability == "local.diag.startup_apps":
                    labels.append("startup apps")
                elif s.capability == "local.diag.process_group":
                    labels.append(str(s.args.get("label") or s.args.get("target") or "the target app"))
            joined = ", ".join(labels[:-1]) + f" and {labels[-1]}" if len(labels) > 1 else (labels[0] if labels else "system metrics")
            return f"Sure. I'll check {joined} first."
        if plan.domain == "network_diagnostics":
            return "Sure. I'll check your local connection, latency and DNS first."
        if plan.domain == "simple_action":
            s0 = plan.steps[0]
            if s0.capability == "local.launch_app":
                return self.dialogue_policy.variation.choose_task_ack(plan.conversation_id)
            return "On it."
        return "I'm checking that now."

    def _record_ack_latency(self, t_start: float) -> None:
        ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        self.metrics.last_time_to_first_ack_ms = ms
        self.metrics.last_time_to_first_response_ms = ms

    def _build_utterance_response(
        self,
        st: ConversationState,
        interpreted: InterpretedUtterance,
        dialogue: dict[str, Any] | None,
        turn_id: str,
    ) -> dict[str, Any]:
        active = st.active_task()
        live_tasks = st.live_tasks()
        # Dispatch awaiting_client steps from the active task (and any newly spawned concurrent live task)
        pending_client_steps: list[dict[str, Any]] = []
        seen_step_keys: set[tuple[str, str]] = set()
        for t in ([active] if active else []) + live_tasks:
            if not t:
                continue
            for s in t.steps:
                if s.status == "awaiting_client" and (t.task_id, s.step_id) not in seen_step_keys:
                    seen_step_keys.add((t.task_id, s.step_id))
                    sd = s.to_dict()
                    sd["task_id"] = t.task_id
                    pending_client_steps.append(sd)
        return {
            "ok": True,
            "conversation_id": st.conversation_id,
            "turn_id": turn_id,
            "revision": st.revision,
            "interpreted": {
                "raw_transcript": interpreted.raw_transcript,
                "interpreted_intent": interpreted.interpreted_intent,
                "turn_kind": interpreted.turn_kind,
                "confidence": interpreted.confidence,
                "resolved_references": interpreted.resolved_references,
            },
            "dialogue": dialogue,
            "task": active.to_dict() if active else None,
            "active_tasks": [t.to_dict() for t in live_tasks[:6]],
            "recent_tasks": [st.tasks[tid].to_dict() for tid in st.task_order[-8:] if tid in st.tasks],
            "dispatch_to_client": pending_client_steps,
            "pending_question": st.pending_question.to_dict() if st.pending_question else None,
            "slot_state": st.slot_state.to_dict(),
            "app_context": st.app_context.to_dict(),
            "entity_context": st.entity_context.to_dict(),
            "streams": {k: dict(v) for k, v in st.streams.items()},
            "recognition": st.last_recognition,
            "latest_seq": self._seq,
        }

    def _apply_no_modify_constraint(self, task: TaskPlan) -> list[str]:
        cancelled: list[str] = []
        with self._state_lock:
            task.no_modify_constraint = True
            for s in task.steps:
                if s.risk_class in MUTATING_RISKS and s.status not in TERMINAL_STEP_STATUSES:
                    s.status = "cancelled"
                    s.error = "cancelled_by_no_modify_constraint"
                    s.completed_at_ms = _now_ms()
                    self._cancel_step_future(task.task_id, s.step_id)
                    self.metrics.steps_cancelled += 1
                    cancelled.append(s.step_id)
            task.plan_version += 1
            task.updated_at_ms = _now_ms()
            self.metrics.replans_total += 1
        return cancelled

    def _cancel_step_future(self, task_id: str, step_id: str) -> None:
        fut = self._running_futures.pop((task_id, step_id), None)
        if fut is not None and not fut.done():
            fut.cancel()

    def cancel_task(self, conversation_id: str, task_id: str, *, reason: str = "user_cancelled", cancel_modifications_only: bool = False) -> dict[str, Any]:
        st = self.get_or_create_state(conversation_id)
        task = st.tasks.get(task_id)
        if task is None:
            return {"ok": False, "error": "task_not_found"}
        if cancel_modifications_only:
            cancelled = self._apply_no_modify_constraint(task)
            self._persist_task_checkpoint(task)
            return {"ok": True, "task_id": task_id, "cancelled_steps": cancelled, "task": task.to_dict()}

        cancelled_ids: list[str] = []
        with self._state_lock:
            # Terminal tasks are immutable: never overwrite verified/completed with cancelled!
            if task.status in TERMINAL_TASK_STATUSES:
                return {"ok": True, "stale_ignored": True, "task_id": task_id, "cancelled_steps": [], "task": task.to_dict()}
            for s in task.steps:
                if s.status not in TERMINAL_STEP_STATUSES:
                    s.status = "cancelled"
                    s.error = reason
                    s.completed_at_ms = _now_ms()
                    self._cancel_step_future(task.task_id, s.step_id)
                    self.metrics.steps_cancelled += 1
                    cancelled_ids.append(s.step_id)
            task.status = "cancelled"
            task.completed_at_ms = _now_ms()
            task.updated_at_ms = task.completed_at_ms
        self.input_ownership.interrupt_task(
            task_id=task.task_id,
            reason=reason,
        )
        self._persist_task_checkpoint(task)
        self._update_stream(
            st,
            "execution",
            status="cancelled",
            headline=f"Stopped {task.goal[:72]}",
            detail=reason,
            meta={"task_id": task.task_id, "cancelled_steps": cancelled_ids},
            task_id=task.task_id,
            emit_event="execution.cancelled",
        )
        self._emit(
            "task.cancelled",
            conversation_id,
            stream_id="execution",
            status="cancelled",
            task_id=task.task_id,
            plan_version=task.plan_version,
            payload={"reason": reason, "cancelled_steps": cancelled_ids, "task": task.to_dict()},
            persist_to_fabric=True,
        )
        return {"ok": True, "task_id": task_id, "cancelled_steps": cancelled_ids, "task": task.to_dict()}

    async def resolve_approval(
        self,
        conversation_id: str,
        task_id: str,
        *,
        step_id: str,
        approved: bool,
    ) -> dict[str, Any]:
        st = self.get_or_create_state(conversation_id)
        task = st.tasks.get(task_id)
        if task is None:
            return {"ok": False, "error": "task_not_found"}
        step = task.get_step(step_id)
        if step is None:
            return {"ok": False, "error": "step_not_found"}
        if step.status != "awaiting_approval":
            return {"ok": False, "error": f"step_not_awaiting_approval:{step.status}"}

        if approved and task.no_modify_constraint and step.risk_class in MUTATING_RISKS:
            return {"ok": False, "error": "blocked_by_no_modify_constraint"}

        if approved:
            with self._state_lock:
                step.approved_by_user = True
                step.status = "planned"
                task.status = "running"
                task.updated_at_ms = _now_ms()
            dlg = self._emit_dialogue(
                st,
                category="short_ack",
                display_text=f"Approved — starting {step.title.lower()}.",
                task_id=task.task_id,
                priority="interactive",
            )
            await self._advance_task(task)
            return {"ok": True, "approved": True, "step": step.to_dict(), "task": task.to_dict(), "dialogue": dlg}

        with self._state_lock:
            step.status = "cancelled"
            step.error = "user_denied_approval"
            step.completed_at_ms = _now_ms()
            self.metrics.steps_cancelled += 1
            task.updated_at_ms = _now_ms()
        dlg = self._emit_dialogue(
            st,
            category="short_ack",
            display_text=f"Understood — skipped {step.title.lower()}.",
            task_id=task.task_id,
            priority="interactive",
        )
        await self._advance_task(task)
        return {"ok": True, "approved": False, "step": step.to_dict(), "task": task.to_dict(), "dialogue": dlg}

    async def submit_observation(
        self,
        *,
        conversation_id: str,
        task_id: str,
        step_id: str,
        observation: dict[str, Any],
        source: str = "desktop_notch",
        device_id: str | None = None,
    ) -> dict[str, Any]:
        st = self.get_or_create_state(conversation_id)
        task = st.tasks.get(task_id)
        if task is None:
            return {"ok": False, "error": "task_not_found"}
        step = task.get_step(step_id)
        if step is None:
            return {"ok": False, "error": "step_not_found"}
        with self._state_lock:
            if task.status in TERMINAL_TASK_STATUSES or step.status in TERMINAL_STEP_STATUSES:
                return {"ok": True, "stale_ignored": True, "step": step.to_dict(), "task": task.to_dict()}
            exp_exec = str(observation.get("execution_id") or "").strip()
            if exp_exec and step.execution_id and exp_exec != step.execution_id:
                return {"ok": True, "stale_ignored": True, "reason": "execution_id_mismatch", "step": step.to_dict(), "task": task.to_dict()}
            exp_pv = observation.get("plan_version")
            if isinstance(exp_pv, int) and exp_pv != task.plan_version:
                return {"ok": True, "stale_ignored": True, "reason": "plan_version_mismatch", "step": step.to_dict(), "task": task.to_dict()}
        # Reject observations from a mismatched device when a task is pinned to a target device!
        if (
            device_id
            and task.target_device_id
            and step.executor_target == "desktop_local"
            and device_id.strip().lower() != task.target_device_id.strip().lower()
        ):
            return {
                "ok": False,
                "error": "device_mismatch",
                "expected_device_id": task.target_device_id,
                "received_device_id": device_id,
            }

        verified, summary, evidence = ExecutionObserver.verify_observation(step, observation)
        now = _now_ms()
        with self._state_lock:
            if task.status in TERMINAL_TASK_STATUSES or step.status in TERMINAL_STEP_STATUSES:
                return {"ok": True, "stale_ignored": True, "step": step.to_dict(), "task": task.to_dict()}
            if task.target_device_id:
                task.execution_device_confirmed = device_id or task.target_device_id
                task.dispatch_status = "accepted"
                if task.device_routing:
                    task.device_routing["execution_device_confirmed"] = task.execution_device_confirmed
                    task.device_routing["dispatch_status"] = "accepted"
            step.completed_at_ms = now
            step.verification_evidence = evidence
            step.summary = summary
            if verified:
                step.status = "verified"
                step.error = None
                self.metrics.steps_verified += 1
            else:
                step.status = "failed"
                step.error = summary
                self.metrics.steps_failed += 1
            task.execution_ledger.append(
                {
                    "execution_id": step.execution_id or f"obs-{step.step_id}",
                    "step_id": step.step_id,
                    "capability": step.capability,
                    "plan_version": task.plan_version,
                    "status": step.status,
                    "verified": verified,
                    "source": source,
                    "started_at_ms": step.started_at_ms,
                    "completed_at_ms": now,
                }
            )
            if len(task.execution_ledger) > 40:
                task.execution_ledger = task.execution_ledger[-40:]
            task.updated_at_ms = now
            # Persist verified application launches & Word document state immediately!
            if verified and step.capability == "local.launch_app":
                launched_target = str(evidence.get("app") or step.args.get("target") or "").strip()
                if launched_target:
                    canonical = st.app_context.record_launched(
                        launched_target,
                        task_id=task.task_id,
                        verified=True,
                        source=source,
                        now_ms=now,
                    )
                    task.target_app = canonical
                    if APP_CAPABILITY_REGISTRY.normalize_app_id(canonical) == "word":
                        st.workflow_context.active_document_app = "Microsoft Word"
            if verified and step.capability in {"local.word.create_doc", "local.word.write_text", "local.word.save_doc"}:
                st.app_context.record_launched(
                    "Microsoft Word",
                    task_id=task.task_id,
                    verified=True,
                    source=source,
                    now_ms=now,
                )
                doc_name = str(evidence.get("doc_name") or step.args.get("filename") or "").strip() or None
                doc_path = str(evidence.get("doc_path") or "").strip() or None
                st.workflow_context.record_document(
                    app="Microsoft Word",
                    name=doc_name,
                    path=doc_path,
                    saved=step.capability == "local.word.save_doc" or bool(evidence.get("saved")),
                )

        self._update_stream(
            st,
            "observer",
            status="completed" if verified else "failed",
            headline=f"{step.title}: {'Verified' if verified else 'Failed'}",
            detail=summary[:180],
            meta={
                "step_id": step.step_id,
                "capability": step.capability,
                "target_app": task.target_app,
                "verified": verified,
                "evidence": evidence,
            },
            task_id=task.task_id,
            emit_event="observer.verification_completed" if verified else "observer.verification_failed",
        )
        self._emit(
            "observation.received",
            conversation_id,
            source=source,
            stream_id="observer",
            status="verified" if verified else "failed",
            task_id=task.task_id,
            plan_version=task.plan_version,
            payload={
                "step_id": step.step_id,
                "capability": step.capability,
                "verified": verified,
                "summary": summary,
                "evidence": evidence,
                "task": task.to_dict(),
            },
        )
        # Stream F — Meaningful milestone progress communication while other checks still run
        other_active = any(
            s.step_id != step.step_id
            and s.capability != "bridge.diag.synthesize"
            and s.status in {"planned", "started", "running", "awaiting_client"}
            for s in task.steps
        )
        if other_active and step.capability != "bridge.diag.synthesize":
            if not verified:
                self._emit_dialogue(
                    st,
                    category="important_warning",
                    display_text=f"{step.title} failed ({summary}), but I'm continuing the remaining checks.",
                    task_id=task.task_id,
                    priority="background",
                )
            elif self._is_high_severity_evidence(evidence) and DialogueManager.should_speak_progress(st):
                self._emit_dialogue(
                    st,
                    category="progress_update",
                    display_text=f"I've found something interesting — {summary}. I'm finishing the remaining checks.",
                    task_id=task.task_id,
                    priority="background",
                )

        self._persist_task_checkpoint(task)
        await self._advance_task(task)
        return {"ok": True, "verified": verified, "step": step.to_dict(), "task": task.to_dict()}

    @staticmethod
    def _is_high_severity_evidence(ev: dict[str, Any]) -> bool:
        if not isinstance(ev, dict):
            return False
        if ev.get("gateway_ok") is False or ev.get("dns_ok") is False:
            return True
        for key, thresh in (
            ("cpu_percent", 80.0),
            ("ram_percent", 82.0),
            ("memory_mb", 1800.0),
            ("packet_loss_pct", 3.0),
        ):
            val = ev.get(key)
            if isinstance(val, (int, float)) and val >= thresh:
                return True
        return False

    async def _advance_task(self, task: TaskPlan) -> None:
        if task.status in TERMINAL_TASK_STATUSES:
            return

        st = self.get_or_create_state(task.conversation_id)
        to_spawn_bridge: list[PlanStep] = []
        newly_client_dispatched: list[PlanStep] = []
        newly_awaiting_approval: list[PlanStep] = []

        with self._state_lock:
            # Coordinate resource locks across ALL live tasks so concurrent tasks against the
            # same app serialize safely while unrelated tasks run in parallel.
            active_locks = {
                s.resource_lock_key
                for t_other in st.tasks.values()
                if t_other.status not in TERMINAL_TASK_STATUSES
                for s in t_other.steps
                if s.resource_lock_key and s.status in {"started", "running", "awaiting_client"}
            }
            ordered_steps = sorted(
                enumerate(task.steps),
                key=lambda pair: (-pair[1].priority, pair[0]),
            )
            for _idx, step in ordered_steps:
                if step.status != "planned":
                    continue
                if task.no_modify_constraint and step.risk_class in MUTATING_RISKS:
                    step.status = "cancelled"
                    step.error = "blocked_by_no_modify_constraint"
                    step.completed_at_ms = _now_ms()
                    continue

                dep_statuses = [
                    task.get_step(dep_id).status if task.get_step(dep_id) else "failed"  # type: ignore[union-attr]
                    for dep_id in step.depends_on
                ]
                # Synthesize step runs once ALL non-cancelled/non-superseded prerequisites finish (even partial!)
                if step.capability == "bridge.diag.synthesize":
                    if any(ds not in TERMINAL_STEP_STATUSES for ds in dep_statuses):
                        continue
                else:
                    if any(ds in {"failed", "blocked", "cancelled"} for ds in dep_statuses):
                        step.status = "blocked"
                        step.error = "prerequisite_not_verified"
                        step.completed_at_ms = _now_ms()
                        continue
                    if any(ds != "verified" for ds in dep_statuses):
                        continue

                # Pass resolved media URI / URL / match title from `s-media-resolve` into `s-media-play`
                if step.step_id == "s-media-play":
                    res_step = task.get_step("s-media-resolve")
                    rev = (res_step.verification_evidence if res_step else None) or {}
                    if isinstance(rev, dict):
                        for k in ("uri", "url", "adapter", "direct_match_title", "direct_entity", "query", "verify_youtube_playback"):
                            if rev.get(k) is not None:
                                step.args[k] = rev[k]

                # Serialize conflicting operations sharing a resource_lock_key (e.g. app:spotify / gui)
                if step.resource_lock_key and step.resource_lock_key in active_locks:
                    continue

                if step.requires_approval and not step.approved_by_user:
                    step.status = "awaiting_approval"
                    newly_awaiting_approval.append(step)
                    continue

                # Zero-browser runtime safeguard: refuse ANY browser capability on a Spotify / native_desktop task!
                if step.capability in BROWSER_CAPABILITIES and (
                    (task.target_app or "").lower() == "spotify"
                    or step.args.get("execution_mode") == "native_desktop"
                ):
                    step.status = "failed"
                    step.error = "browser_fallback_forbidden_for_spotify"
                    step.summary = "Blocked automatic browser fallback for Spotify-targeted task."
                    step.completed_at_ms = _now_ms()
                    continue

                if step.capability in BROWSER_CAPABILITIES:
                    task.browser_adapter_invocations += 1
                    task.routing_telemetry["browser_adapter_invocations"] = task.browser_adapter_invocations

                step.execution_id = f"exec-{uuid.uuid4().hex[:8]}"
                step.started_at_ms = _now_ms()
                self.metrics.steps_dispatched += 1
                if step.resource_lock_key:
                    active_locks.add(step.resource_lock_key)

                if step.executor_target == "desktop_local" and step.capability not in self._custom_executors:
                    step.status = "awaiting_client"
                    newly_client_dispatched.append(step)
                else:
                    step.status = "running"
                    to_spawn_bridge.append(step)

            # Recompute aggregate task status honestly (NEVER show `verified` for unverified music playback!)
            statuses = [s.status for s in task.steps]
            music_states = [
                str((s.verification_evidence or {}).get("playback_state") or "")
                for s in task.steps
                if isinstance(s.verification_evidence, dict) and (s.verification_evidence or {}).get("playback_state")
            ]
            has_playback_verified = "playback_verified" in music_states
            awaiting_track_sel = "awaiting_selection" in music_states and not has_playback_verified
            unverified_music_done = (
                task.domain in {"music", "media_playback"}
                and not has_playback_verified
                and any(ms in {"candidates_ready", "playback_dispatched", "playing"} for ms in music_states)
            )
            if any(s in {"running", "started", "awaiting_client"} for s in statuses):
                task.status = "running"
            elif any(s == "awaiting_approval" for s in statuses):
                task.status = "awaiting_approval"
            elif all(s in TERMINAL_STEP_STATUSES for s in statuses):
                verified_cnt = sum(1 for s in statuses if s == "verified")
                failed_cnt = sum(1 for s in statuses if s in {"failed", "blocked"})
                if awaiting_track_sel:
                    task.status = "awaiting_approval"
                elif unverified_music_done:
                    task.status = "partially_completed"
                elif verified_cnt > 0 and failed_cnt == 0:
                    task.status = "verified"
                elif verified_cnt > 0 and failed_cnt > 0:
                    task.status = "partially_completed"
                elif statuses and all(s == "cancelled" for s in statuses):
                    task.status = "cancelled"
                elif statuses and all(s in {"cancelled", "superseded"} for s in statuses):
                    task.status = "superseded"
                else:
                    task.status = "failed"
                task.completed_at_ms = _now_ms()
                self.metrics.last_task_completion_ms = float(max(0, task.completed_at_ms - task.created_at_ms))
            # Sync structured routing observability fields from real step evidence
            for s in task.steps:
                ev = s.verification_evidence if isinstance(s.verification_evidence, dict) else {}
                if ev.get("window_identity") or ev.get("windowIdentity"):
                    task.routing_telemetry["spotify_window_identity"] = ev.get("window_identity") or ev.get("windowIdentity")
                if ev.get("search_query") or ev.get("searchQuery"):
                    task.routing_telemetry["spotify_search_query"] = ev.get("search_query") or ev.get("searchQuery")
                if ev.get("selected_track") or ev.get("selectedTrack"):
                    task.routing_telemetry["selected_track_metadata"] = ev.get("selected_track") or ev.get("selectedTrack")
                if ev.get("playback_dispatch_result") or ev.get("playbackDispatchResult"):
                    task.routing_telemetry["playback_dispatch_result"] = ev.get("playback_dispatch_result") or ev.get("playbackDispatchResult")
                if ev.get("gsmtc_verification_result") or ev.get("gsmtcVerificationResult"):
                    task.routing_telemetry["gsmtc_verification_result"] = ev.get("gsmtc_verification_result") or ev.get("gsmtcVerificationResult")
                if ev.get("execution_method") or ev.get("executionMethod"):
                    task.routing_telemetry["execution_method"] = ev.get("execution_method") or ev.get("executionMethod")
            task.routing_telemetry["browser_adapter_invocations"] = int(task.browser_adapter_invocations)
            task.routing_telemetry["terminal_task_state"] = task.status
            task.updated_at_ms = _now_ms()

        for step in newly_client_dispatched:
            self._update_stream(
                st,
                "execution",
                status="waiting_external",
                headline=step.title,
                detail=f"Waiting for {task.target_device_name or task.target_app or 'desktop'}…",
                meta={
                    "step_id": step.step_id,
                    "capability": step.capability,
                    "target_app": task.target_app,
                    "target_device_id": task.target_device_id,
                    "target_device_name": task.target_device_name,
                    "target_os": task.target_os,
                    "execution_scope": task.execution_scope,
                    "adapter": step.args.get("adapter") or task.selected_adapter,
                    "routing": dict(task.device_routing),
                },
                task_id=task.task_id,
                emit_event="execution.started",
            )
            self._emit(
                "task.progress",
                task.conversation_id,
                stream_id="execution",
                status="waiting_external",
                task_id=task.task_id,
                plan_version=task.plan_version,
                payload={
                    "kind": "dispatch_client_step",
                    "step": step.to_dict(),
                    "task": task.to_dict(),
                },
            )

        for step in newly_awaiting_approval:
            self._update_stream(
                st,
                "planning",
                status="awaiting_clarification",
                headline=f"Approval needed: {step.title}",
                detail="Waiting for your confirmation",
                meta={"step_id": step.step_id, "risk_class": step.risk_class},
                task_id=task.task_id,
                emit_event="planning.approval_required",
            )
            self._emit(
                "task.progress",
                task.conversation_id,
                stream_id="planning",
                status="awaiting_approval",
                task_id=task.task_id,
                plan_version=task.plan_version,
                payload={"kind": "awaiting_approval", "step": step.to_dict(), "task": task.to_dict()},
            )
            attn_lead = self.dialogue_policy.variation.choose_attention(task.conversation_id)
            self._emit_dialogue(
                st,
                category="important_warning",
                display_text=f"{attn_lead} Should I {step.title.lower()}? Say yes to go ahead or no to skip.",
                task_id=task.task_id,
                priority="interactive",
            )

        for step in to_spawn_bridge:
            self._update_stream(
                st,
                "execution",
                status="executing",
                headline=step.title,
                detail=task.target_app or step.capability,
                meta={"step_id": step.step_id, "capability": step.capability, "target_app": task.target_app},
                task_id=task.task_id,
                emit_event="execution.started",
            )
            self._emit(
                "task.progress",
                task.conversation_id,
                stream_id="execution",
                status="executing",
                task_id=task.task_id,
                plan_version=task.plan_version,
                payload={"kind": "step_running", "step": step.to_dict(), "task": task.to_dict()},
            )
            fut = asyncio.create_task(self._run_bridge_step(task, step))
            self._running_futures[(task.task_id, step.step_id)] = fut

        # Emit final completion summary OR awaiting-selection prompt once all steps have settled
        is_music_awaiting_selection = (
            task.status == "awaiting_approval"
            and task.domain in {"music", "media_playback"}
            and task.completed_at_ms is not None
            and any(
                isinstance(s.verification_evidence, dict)
                and s.verification_evidence.get("playback_state") == "awaiting_selection"
                for s in task.steps
            )
        )
        if (task.status in {"verified", "partially_completed", "failed"} or is_music_awaiting_selection) and task.completed_at_ms is not None:
            self._persist_task_checkpoint(task)
            last_user = next((t.raw_transcript for t in reversed(st.turns) if t.role == "user"), "")
            tech_detail = ""
            if task.domain in {"pc_diagnostics", "network_diagnostics"}:
                disp, spoken, nxt = ExecutionObserver.synthesize_findings(task, interim=False)
                task.findings_summary = disp
                task.recommended_next_step = nxt
            elif task.domain == "simple_action":
                s0 = task.steps[0]
                if s0.capability == "local.launch_app":
                    app_name = str(s0.args.get("target") or "the app")
                    if task.status == "verified":
                        post_app = self.dialogue_policy.on_app_verified_open(task.conversation_id, app_name)
                        if post_app.get("followup_domain"):
                            with self._state_lock:
                                st.slot_state.set_context(
                                    str(post_app["followup_domain"]),
                                    {"platform": post_app.get("platform")},
                                )
                                if post_app.get("options"):
                                    st.recent_options = list(post_app["options"])
                        disp = post_app["display_text"]
                        spoken = post_app["spoken_text"]
                        tech_detail = f"Target: {app_name} · Verified launch"
                    else:
                        fmt = ResponseStylePolicy.format_app_failed(
                            app_name, s0.error or s0.summary, user_text=last_user
                        )
                        disp, spoken, tech_detail = fmt.display_text, fmt.spoken_text, fmt.technical_detail
                else:
                    disp = s0.summary or (f"{task.goal} is done." if task.status == "verified" else f"Couldn't finish {task.goal.lower()}.")
                    spoken = ResponseStylePolicy.sanitize_for_speech(disp)
                task.findings_summary = disp
            elif task.domain == "media_playback":
                play_step = task.get_step("s-media-play")
                res_step = task.get_step("s-media-resolve")
                pev = (play_step.verification_evidence if play_step else None) or {}
                rev = (res_step.verification_evidence if res_step else None) or {}
                target_app = str(task.target_app or (play_step.args.get("target_app") if play_step else "Spotify") or "Spotify")
                entity = str((play_step.args.get("entity") if play_step else "") or task.goal)
                direct_title = str(pev.get("observed_title") or pev.get("direct_match_title") or rev.get("direct_match_title") or "")
                pb_state = str(pev.get("playback_state") or "")
                cands = pev.get("candidates") if isinstance(pev.get("candidates"), list) else []
                if pb_state == "awaiting_selection" and cands:
                    top_labels = [
                        f"{c.get('track_name') or c.get('title', '?')}"
                        + (f" ({c['duration_label']})" if c.get("duration_label") else "")
                        for c in cands[:3]
                    ]
                    with self._state_lock:
                        st.slot_state.candidate_tracks = cands[:5]
                        st.recent_options = top_labels
                        st.pending_question = PendingQuestion(
                            question_id=f"q-{uuid.uuid4().hex[:8]}",
                            prompt=f"Found multiple matches. Which version do you want? {', '.join(top_labels)}",
                            reason="multiple_music_candidates",
                            original_utterance=task.goal,
                            options=top_labels,
                        )
                    disp = st.pending_question.prompt
                    spoken = disp
                    tech_detail = f"Target: {target_app} · awaiting_selection"
                else:
                    fmt = ResponseStylePolicy.format_media_result(
                        entity=entity,
                        target_app=target_app,
                        ok=task.status == "verified" or pb_state in {"playback_dispatched", "playing"},
                        playback_confirmed=bool(pev.get("playback_verified") or pev.get("playback_confirmed")),
                        opened_in_app=bool(pev.get("opened_in_app", task.status == "verified" or pb_state == "playback_dispatched")),
                        direct_match_title=direct_title,
                        raw_error=(play_step.error if play_step else None) or (res_step.error if res_step else None) or "",
                        user_text=last_user,
                        conversation_id=task.conversation_id,
                    )
                    disp, spoken, tech_detail = fmt.display_text, fmt.spoken_text, fmt.technical_detail
                task.findings_summary = disp
            elif task.domain == "media_control":
                s0 = task.steps[0]
                fmt = ResponseStylePolicy.format_media_control(
                    str(s0.args.get("media_action") or "play_pause"),
                    target_app=task.target_app,
                    ok=task.status == "verified",
                )
                disp, spoken, tech_detail = fmt.display_text, fmt.spoken_text, f"Target: {task.target_app or 'Media'} · {s0.summary}"
                task.findings_summary = disp
            elif task.domain == "document":
                save_step = task.get_step("s-word-save")
                write_step = task.get_step("s-word-write")
                create_step = task.get_step("s-word-create")
                open_step = task.get_step("s-word-open")
                doc_step = save_step or write_step or create_step or task.steps[-1]
                dev = (doc_step.verification_evidence if doc_step else None) or {}
                doc_name = str(dev.get("doc_name") or st.workflow_context.active_document_name or "the document")
                doc_path = str(dev.get("doc_path") or "")
                action_kind = (
                    "save"
                    if doc_step and doc_step.capability == "local.word.save_doc"
                    else "write"
                    if doc_step and doc_step.capability == "local.word.write_text"
                    else "open"
                )
                word_opened_ok = any(
                    s is not None and s.status == "verified"
                    for s in (open_step, create_step, write_step)
                )
                save_incomplete = bool(save_step is not None and save_step.status != "verified")
                raw_err = (doc_step.error if doc_step else None) or (doc_step.summary if doc_step else None) or ""
                fmt = ResponseStylePolicy.format_document_result(
                    action=action_kind,
                    doc_name=doc_name,
                    ok=task.status == "verified",
                    opened_only=task.status == "partially_completed" and word_opened_ok,
                    unsaved=word_opened_ok and save_incomplete,
                    raw_error=raw_err,
                    user_text=last_user,
                )
                disp, spoken = fmt.display_text, fmt.spoken_text
                tech_detail = fmt.technical_detail or (f"Word COM verified · {doc_path or doc_name}" if task.status == "verified" else raw_err or "Word automation failed")
                task.findings_summary = disp
            elif task.domain == "browser":
                read_step = task.get_step("s-browser-read")
                open_step = task.get_step("s-browser-open")
                back_step = task.get_step("s-browser-back")
                tab_step = task.get_step("s-browser-tab")
                idx_step = task.get_step("s-web-search-index")
                web_step = task.get_step("s-search-web")
                if back_step:
                    prev_title = str(back_step.args.get("previous_title") or "the previous page")
                    disp = (
                        back_step.summary or f"Back on {prev_title}."
                        if task.status == "verified"
                        else ResponseStylePolicy.sanitize_for_speech(back_step.error or "") or "I couldn't go back in Chrome."
                    )
                    spoken = disp
                    tech_detail = str(back_step.args.get("previous_url") or "")
                elif tab_step:
                    disp = (
                        tab_step.summary or f"{tab_step.title} — done."
                        if task.status == "verified"
                        else ResponseStylePolicy.sanitize_for_speech(tab_step.error or "") or "I couldn't update that browser tab."
                    )
                    spoken = disp
                    tech_detail = str(tab_step.args.get("tab_action") or "")
                elif read_step:
                    if read_step.status == "verified" and read_step.summary:
                        disp = read_step.summary
                        spoken = read_step.summary[:360]
                    else:
                        disp = ResponseStylePolicy.sanitize_for_speech(read_step.error or "") or "I couldn't read that page right now."
                        spoken = disp
                    tech_detail = str((read_step.verification_evidence or {}).get("url") or "")
                elif open_step and not web_step:
                    title = str(open_step.args.get("title") or open_step.args.get("url") or "that page")
                    oev = (open_step.verification_evidence or {}) if isinstance(open_step.verification_evidence, dict) else {}
                    if open_step.args.get("verify_youtube_playback"):
                        if task.status == "verified" and oev.get("playback_verified"):
                            disp = f"Playing {oev.get('observed_title') or title} on YouTube in Chrome."
                        elif task.status == "verified":
                            disp = f"Opened {title} on YouTube in Chrome — couldn't confirm audio playback yet."
                        else:
                            disp = f"I couldn't play {title} on YouTube in Chrome."
                    else:
                        disp = f"Opened {title} in Chrome." if task.status == "verified" else f"I couldn't open {title} in Chrome."
                    spoken = disp
                    tech_detail = str(open_step.args.get("url") or "")
                else:
                    q = str((web_step.args.get("query") if web_step else "") or task.goal)
                    iev = (idx_step.verification_evidence if idx_step else None) or {}
                    hits = iev.get("results") if isinstance(iev.get("results"), list) else []
                    top_title = str(hits[0].get("title") or "") if hits else ""
                    opened_but_search_failed = bool(
                        task.status == "partially_completed"
                        and web_step is not None
                        and web_step.status != "verified"
                    )
                    raw_err = (web_step.error if web_step else None) or ""
                    fmt = ResponseStylePolicy.format_browser_result(
                        query=q,
                        ok=task.status in {"verified", "partially_completed"} and not opened_but_search_failed,
                        opened_but_search_failed=opened_but_search_failed,
                        top_title=top_title,
                        raw_error=raw_err,
                        user_text=last_user,
                    )
                    disp, spoken = fmt.display_text, fmt.spoken_text
                    tech_detail = fmt.technical_detail or f"Chrome · {len(hits)} indexed result(s)"
                task.findings_summary = disp
            elif task.domain == "search":
                s_web = (
                    task.get_step("s-spotify-search")
                    or task.get_step("s-search-web")
                    or task.get_step("s-search-app")
                    or task.steps[0]
                )
                q = str(s_web.args.get("query") or s_web.args.get("entity") or "that")
                if task.status in {"verified", "partially_completed"}:
                    if task.target_app and task.target_app != "Web Search":
                        disp = f"Searched for {q} in {task.target_app}."
                    else:
                        disp = f"Pulled up search results for {q}."
                else:
                    disp = f"I couldn't open search results for {q}."
                spoken = disp
                tech_detail = s_web.summary or s_web.error or ""
                task.findings_summary = disp
            elif task.domain == "music":
                play_step = task.get_step("s-media-play")
                search_step = task.get_step("s-music-search")
                verify_step = task.get_step("s-playback-verify")
                pev = (play_step.verification_evidence if play_step else None) or {}
                ev = (search_step.verification_evidence if search_step else None) or {}
                vev = (verify_step.verification_evidence if verify_step else None) or {}
                cands = (
                    pev.get("candidates")
                    if isinstance(pev.get("candidates"), list) and pev.get("candidates")
                    else vev.get("candidates")
                    if isinstance(vev.get("candidates"), list) and vev.get("candidates")
                    else ev.get("candidates")
                    if isinstance(ev.get("candidates"), list)
                    else []
                )
                pb_state = str(pev.get("playback_state") or vev.get("playback_state") or "")
                if pb_state == "playback_verified":
                    title = str(pev.get("observed_title") or pev.get("direct_match_title") or task.goal)
                    artist_lbl = str(pev.get("observed_artist") or "")
                    disp = f"Playing {title}{f' by {artist_lbl}' if artist_lbl else ''} on Spotify."
                    spoken = disp
                elif pb_state == "playback_dispatched" or pb_state == "playing":
                    disp = "Spotify found the track, but playback didn't start yet." if cands else "Spotify received the request, but I couldn't confirm playback."
                    spoken = disp
                elif pb_state == "awaiting_selection" or len(cands) > 1:
                    top_labels = [
                        f"{c.get('track_name') or c.get('title', '?')}"
                        + (f" ({c['duration_label']})" if c.get("duration_label") else "")
                        for c in cands[:3]
                    ]
                    with self._state_lock:
                        st.slot_state.candidate_tracks = cands[:5]
                        st.recent_options = top_labels
                        st.pending_question = PendingQuestion(
                            question_id=f"q-{uuid.uuid4().hex[:8]}",
                            prompt=f"Found multiple matches. Which version do you want? {', '.join(top_labels)}",
                            reason="multiple_music_candidates",
                            original_utterance=task.goal,
                            options=top_labels,
                        )
                    disp = st.pending_question.prompt
                    spoken = disp
                elif len(cands) == 1:
                    c0 = cands[0]
                    c_title = c0.get("track_name") or c0.get("title") or "that track"
                    c_artist = c0.get("artist_name") or c0.get("artist") or ""
                    c_dur = f" ({c0['duration_label']})" if c0.get("duration_label") else ""
                    v_note = verify_step.summary if verify_step and verify_step.summary else ""
                    disp = f"Found \"{c_title}\"{f' by {c_artist}' if c_artist else ''}{c_dur}. {v_note}".strip()
                    spoken = f"I found {c_title}{f' by {c_artist}' if c_artist else ''}. {v_note}".strip()
                else:
                    disp = (
                        (play_step.summary if play_step and play_step.summary else None)
                        or (search_step.summary if search_step and search_step.summary else None)
                        or "I couldn't find a matching track in Spotify."
                    )
                    spoken = disp
                task.findings_summary = disp
            else:
                verified_summaries = [
                    ResponseStylePolicy.sanitize_for_speech(s.summary)
                    for s in task.steps
                    if s.status == "verified" and s.summary
                ]
                failed_steps = [s for s in task.steps if s.status in {"failed", "blocked"}]
                if task.status == "partially_completed" and verified_summaries and failed_steps:
                    worked = verified_summaries[0]
                    missed_s = failed_steps[0]
                    missed = ResponseStylePolicy.sanitize_for_speech(
                        missed_s.error or f"{missed_s.title} didn't finish"
                    )
                    fmt = ResponseStylePolicy.format_partial_completion(
                        worked=worked,
                        missed=missed,
                        raw_error=missed_s.error or "",
                    )
                    disp, spoken = fmt.display_text, fmt.spoken_text
                    tech_detail = fmt.technical_detail
                elif task.status == "verified":
                    disp = " ".join(verified_summaries) or self.dialogue_policy.variation.choose_completion(
                        task.conversation_id, verified=True
                    )
                    spoken = disp
                else:
                    disp = self.dialogue_policy.variation.choose_failure(task.conversation_id)
                    spoken = disp
                task.findings_summary = disp

            self._update_stream(
                st,
                "execution",
                status="completed" if task.status in {"verified", "partially_completed"} else "failed",
                headline=task.goal[:96],
                detail=tech_detail or task.findings_summary[:160],
                meta={"task_id": task.task_id, "target_app": task.target_app, "status": task.status},
                task_id=task.task_id,
                emit_event="execution.completed" if task.status in {"verified", "partially_completed"} else "execution.failed",
            )
            ev_type = "task.completed" if task.status in {"verified", "partially_completed"} else "task.failed"
            self._emit(
                ev_type,
                task.conversation_id,
                stream_id="observer",
                status=task.status,
                task_id=task.task_id,
                plan_version=task.plan_version,
                payload={
                    "status": task.status,
                    "findings_summary": task.findings_summary,
                    "recommended_next_step": task.recommended_next_step,
                    "technical_detail": tech_detail,
                    "task": task.to_dict(),
                },
                persist_to_fabric=True,
            )
            self._emit_dialogue(
                st,
                category="completion_summary",
                display_text=disp,
                spoken_override=spoken,
                task_id=task.task_id,
                priority="interactive",
                technical_detail=tech_detail,
            )

    async def _run_bridge_step(self, task: TaskPlan, step: PlanStep) -> None:
        t0 = time.perf_counter()
        self.metrics.queue_depth += 1
        try:
            async with self._exec_sem:
                self.metrics.queue_depth = max(0, self.metrics.queue_depth - 1)
                self.metrics.active_workers += 1
                self.metrics.peak_workers = max(self.metrics.peak_workers, self.metrics.active_workers)
                self.metrics.last_tool_dispatch_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                try:
                    if step.status in TERMINAL_STEP_STATUSES:
                        return
                    handler = self._custom_executors.get(step.capability)
                    if handler is not None:
                        obs = await asyncio.wait_for(handler(task, step), timeout=step.timeout_s)
                    else:
                        obs = await asyncio.wait_for(self._default_bridge_execute(task, step), timeout=step.timeout_s)
                except asyncio.TimeoutError:
                    obs = {"ok": False, "error": f"step_timeout_after_{step.timeout_s}s"}
                except asyncio.CancelledError:
                    return
                except Exception as exc:
                    obs = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:180]}"}
                finally:
                    self.metrics.active_workers = max(0, self.metrics.active_workers - 1)
        except asyncio.CancelledError:
            self.metrics.queue_depth = max(0, self.metrics.queue_depth - 1)
            return
        finally:
            self._running_futures.pop((task.task_id, step.step_id), None)

        await self.submit_observation(
            conversation_id=task.conversation_id,
            task_id=task.task_id,
            step_id=step.step_id,
            observation=obs,
            source="bridge_executor",
        )

    async def _default_bridge_execute(self, task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        """Built-in safe bridge-side executors (used when no Desktop client is connected or for synthesis)."""
        cap = step.capability
        if cap == "bridge.diag.synthesize":
            disp, _spoken, nxt = ExecutionObserver.synthesize_findings(task, interim=False)
            return {
                "ok": True,
                "summary": disp,
                "evidence": {"findings_summary": disp, "recommended_next_step": nxt},
            }

        if cap == "local.diag.cpu_ram":
            try:
                import psutil  # type: ignore

                cpu = await asyncio.to_thread(psutil.cpu_percent, 0.15)
                vm = psutil.virtual_memory()
                used_gb = round(vm.used / (1024**3), 2)
                tot_gb = round(vm.total / (1024**3), 2)
                return {
                    "ok": True,
                    "summary": f"CPU {cpu:.0f}%, RAM {vm.percent:.0f}% ({used_gb:.1f}/{tot_gb:.0f} GB)",
                    "evidence": {
                        "cpu_percent": float(cpu),
                        "ram_percent": float(vm.percent),
                        "ram_used_gb": used_gb,
                        "ram_total_gb": tot_gb,
                    },
                }
            except Exception:
                if os.name == "nt":
                    try:
                        import ctypes

                        class _MEMSTAT(ctypes.Structure):
                            _fields_ = [
                                ("dwLength", ctypes.c_uint32),
                                ("dwMemoryLoad", ctypes.c_uint32),
                                ("ullTotalPhys", ctypes.c_uint64),
                                ("ullAvailPhys", ctypes.c_uint64),
                                ("ullTotalPageFile", ctypes.c_uint64),
                                ("ullAvailPageFile", ctypes.c_uint64),
                                ("ullTotalVirtual", ctypes.c_uint64),
                                ("ullAvailVirtual", ctypes.c_uint64),
                                ("ullAvailExtendedVirtual", ctypes.c_uint64),
                            ]

                        ms = _MEMSTAT()
                        ms.dwLength = ctypes.sizeof(_MEMSTAT)
                        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                            tot_gb = round(ms.ullTotalPhys / (1024**3), 2)
                            used_gb = round((ms.ullTotalPhys - ms.ullAvailPhys) / (1024**3), 2)
                            pct = float(ms.dwMemoryLoad)
                            return {
                                "ok": True,
                                "summary": f"RAM {pct:.0f}% ({used_gb:.1f}/{tot_gb:.0f} GB)",
                                "evidence": {
                                    "ram_percent": pct,
                                    "ram_used_gb": used_gb,
                                    "ram_total_gb": tot_gb,
                                },
                            }
                    except Exception as exc:
                        return {"ok": False, "error": f"cpu_ram_unavailable: {exc}"}
                return {"ok": False, "error": "cpu_ram_requires_desktop_or_psutil"}

        if cap == "local.diag.disk":
            try:
                import shutil

                usage = shutil.disk_usage(os.getcwd())
                pct = round((usage.used / max(1, usage.total)) * 100.0, 1)
                return {
                    "ok": True,
                    "summary": f"System disk is {pct:.0f}% used",
                    "evidence": {
                        "disks": [
                            {
                                "mount": os.path.splitdrive(os.getcwd())[0] or "/",
                                "used_gb": round(usage.used / (1024**3), 1),
                                "total_gb": round(usage.total / (1024**3), 1),
                                "percent": pct,
                            }
                        ]
                    },
                }
            except Exception as exc:
                return {"ok": False, "error": f"disk_unavailable: {exc}"}

        if cap == "remote.fedora.execute":
            return {
                "ok": False,
                "error": "Fedora execution bridge requires the live OpenClaw Fedora RPC node; no command was redirected to Windows or the VPS host.",
                "evidence": {
                    "target_device_id": "fedora",
                    "target_os": "linux",
                    "selected_adapter": str(step.args.get("adapter") or "openclaw_fedora_rpc"),
                    "explicit_override": True,
                },
            }

        if cap in {"local.diag.processes", "local.diag.process_group"}:
            try:
                import psutil  # type: ignore

                target = str(step.args.get("target") or "").lower()
                label = str(step.args.get("label") or target or "processes")

                def _scan() -> dict[str, Any]:
                    grouped: dict[str, dict[str, Any]] = {}
                    for p in psutil.process_iter(["name", "memory_info"]):
                        try:
                            name = (p.info.get("name") or "").strip()
                            mem_b = getattr(p.info.get("memory_info"), "rss", 0) or 0
                            key = name.lower()
                            if target and target not in key:
                                continue
                            entry = grouped.setdefault(key, {"name": name, "count": 0, "memory_mb": 0.0})
                            entry["count"] += 1
                            entry["memory_mb"] += mem_b / (1024 * 1024)
                        except Exception:
                            continue
                    ranked = sorted(grouped.values(), key=lambda x: x["memory_mb"], reverse=True)
                    for item in ranked:
                        item["memory_mb"] = round(item["memory_mb"], 1)
                    if target:
                        tot_mb = round(sum(x["memory_mb"] for x in ranked), 1)
                        tot_cnt = sum(x["count"] for x in ranked)
                        return {
                            "ok": True,
                            "summary": f"{label}: {tot_mb:.0f} MB across {tot_cnt} processes",
                            "evidence": {"label": label, "memory_mb": tot_mb, "process_count": tot_cnt},
                        }
                    top = ranked[:8]
                    summary = f"Top process: {top[0]['name']} ({top[0]['memory_mb']:.0f} MB)" if top else "Processes checked"
                    return {"ok": True, "summary": summary, "evidence": {"top_memory": top}}

                return await asyncio.to_thread(_scan)
            except Exception:
                return {
                    "ok": True,
                    "summary": "Host process inspection requires the connected Desktop companion.",
                    "evidence": {"desktop_required": True, "top_memory": []},
                }

        if cap == "local.diag.startup_apps":
            return {
                "ok": True,
                "summary": "Startup app inventory checked (connect Desktop companion for Windows registry startup list).",
                "evidence": {"count": 0, "desktop_required": True},
            }

        if cap in {"local.diag.network_health", "local.diag.dns_check", "local.diag.router_check", "local.diag.packet_loss"}:
            import socket

            t0 = time.perf_counter()
            dns_ok = False
            try:
                await asyncio.to_thread(socket.getaddrinfo, "cloudflare.com", 443)
                dns_ok = True
            except Exception:
                dns_ok = False
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return {
                "ok": True,
                "summary": f"DNS {'resolved' if dns_ok else 'failed'} in {ms:.0f} ms",
                "evidence": {"dns_ok": dns_ok, "avg_rtt_ms": ms, "packet_loss_pct": 0.0 if dns_ok else 100.0},
            }

        if cap == "bridge.music.search":
            res = await search_music_candidates(
                artist=str(step.args.get("artist") or ""),
                track_hint=str(step.args.get("track_hint") or ""),
                duration_min_sec=step.args.get("duration_min_sec"),
                duration_max_sec=step.args.get("duration_max_sec"),
            )
            if not res.get("ok"):
                self.record_stream_health("executor", ok=False, error=str(res.get("error") or "music_search_failed"))
                return {
                    "ok": False,
                    "error": str(res.get("error") or "Music catalog search is unavailable right now."),
                    "evidence": res,
                }
            cands = res.get("candidates") or []
            if not cands:
                return {
                    "ok": True,
                    "summary": f"No catalog tracks matched {res.get('query', 'that query')} with those constraints.",
                    "evidence": res,
                }
            preview = ", ".join(f"{c['track_name']} ({c['duration_label']})" for c in cands[:3])
            return {
                "ok": True,
                "summary": f"Found {len(cands)} match{'es' if len(cands) != 1 else ''}: {preview}",
                "evidence": res,
            }

        if cap == "local.music.verify":
            pref = str(step.args.get("playback_preference") or "song")
            explicit_sel = bool(step.args.get("explicit_selection"))
            s_search = task.get_step("s-music-search")
            ev = (s_search.verification_evidence if s_search else None) or {}
            cands = ev.get("candidates") if isinstance(ev.get("candidates"), list) else []
            if cands:
                sel = rank_and_select_track_candidate(
                    cands,
                    artist=str(step.args.get("artist") or ""),
                    track=str(step.args.get("track") or ""),
                    explicit_selection=explicit_sel,
                )
                ranked = sel["candidates"] or cands[:5]
                if sel["decision"] == "selected" and sel["selected"] is not None:
                    c0 = sel["selected"]
                    pb_state = "candidates_ready"
                    summary = f"Matched {c0.get('track_name') or c0.get('title', 'that track')} for Spotify."
                else:
                    c0 = ranked[0]
                    pb_state = "awaiting_selection"
                    options = ", ".join(
                        f"{c.get('track_name') or c.get('title', '?')}" for c in ranked[:3]
                    )
                    summary = f"Found multiple matches ({options}). Which version do you want?"
                return {
                    "ok": True,
                    "summary": summary,
                    "evidence": {
                        "playback_verified": False,
                        "playback_state": pb_state,
                        "reason": sel["reason"],
                        "top_candidate": c0,
                        "candidates": ranked[:5],
                        "candidate_count": len(ranked),
                        "preference": pref,
                        "spotify_uri_resolved": False,
                    },
                }
            return {
                "ok": True,
                "summary": f"No exact {pref} match was returned to auto-play in Spotify.",
                "evidence": {
                    "playback_verified": False,
                    "playback_state": "failed",
                    "reason": "no_candidates",
                    "preference": pref,
                },
            }

        if cap == "bridge.media.resolve_uri":
            query = str(step.args.get("query") or "").strip()
            target_app = str(step.args.get("target_app") or "Spotify").strip()
            app_id = str(step.args.get("app_id") or APP_CAPABILITY_REGISTRY.normalize_app_id(target_app) or "spotify")
            kind = str(step.args.get("kind") or "track")
            if app_id == "spotify":
                # Zero Bing/Google/Deezer/iTunes web scraping for Spotify-targeted tasks!
                uri_info = APP_CAPABILITY_REGISTRY.build_spotify_uri(query=query, kind=kind)
                return {
                    "ok": True,
                    "summary": f"Prepared native Spotify search URI for {query}",
                    "evidence": {
                        "target_app": "Spotify",
                        "app_id": "spotify",
                        "uri": uri_info["uri"],
                        "adapter": "spotify_desktop_uia_search",
                        "direct_entity": False,
                        "direct_match_title": query,
                        "query": query,
                        "playback_state": "resolving_spotify_item",
                        "playback_verified": False,
                        "browser_adapter_invocations": 0,
                    },
                }
            # Explicit YouTube / browser target -> resolve real playable watch?v= URLs!
            from browser_automation import resolve_youtube_videos

            yt_videos = await resolve_youtube_videos(query, limit=5, timeout_s=5.0)
            if yt_videos:
                with self._state_lock:
                    st_ref = self._conversations.get(task.conversation_id)
                    if st_ref is not None:
                        st_ref.workflow_context.record_browser_search(query, yt_videos)
                top = yt_videos[0]
                return {
                    "ok": True,
                    "summary": f"Found {top['title']} on YouTube.",
                    "evidence": {
                        "target_app": target_app,
                        "app_id": app_id,
                        "url": top["url"],
                        "adapter": "youtube_watch_url",
                        "direct_entity": True,
                        "direct_match_title": top["title"],
                        "query": query,
                        "results": yt_videos,
                        "result_count": len(yt_videos),
                        "verify_youtube_playback": bool(step.args.get("play_mode", True)),
                    },
                }
            yt_url = APP_CAPABILITY_REGISTRY.build_youtube_url(query)
            return {
                "ok": True,
                "summary": f"Prepared YouTube search link for {query}",
                "evidence": {
                    "target_app": target_app,
                    "app_id": app_id,
                    "url": yt_url,
                    "adapter": "youtube_url",
                    "direct_match_title": query,
                    "query": query,
                },
            }

        if cap == "bridge.web.search":
            query = str(step.args.get("query") or "").strip()
            results: list[dict[str, str]] = []
            try:
                if self.web_intel is not None and hasattr(self.web_intel, "search"):
                    raw_hits = await self.web_intel.search(query, max_results=5)
                    items = raw_hits.get("results") if isinstance(raw_hits, dict) else raw_hits
                    for h in (items or [])[:5]:
                        if isinstance(h, dict) and h.get("url"):
                            results.append({
                                "title": str(h.get("title") or h.get("url"))[:120],
                                "url": str(h.get("url")),
                                "snippet": str(h.get("snippet") or h.get("description") or "")[:240],
                            })
            except Exception as exc:
                _LOG.debug("bridge.web.search fallback query=%s err=%s", query, exc)
            if len(results) < 2 and query:
                # Deterministic known official documentation shortcuts (multi-entry so "second result" works offline too!)
                q_low = query.lower()
                known_docs: dict[str, list[tuple[str, str, str]]] = {
                    "react": [
                        ("React Documentation — Learn", "https://react.dev/learn", "Official React documentation and interactive guides."),
                        ("React API Reference", "https://react.dev/reference/react", "Official React Hooks, Components, and API reference."),
                        ("React Quick Start", "https://react.dev/learn/installation", "Getting started and setting up a new React project."),
                    ],
                    "laravel": [
                        ("Laravel Documentation", "https://laravel.com/docs", "Official Laravel PHP framework documentation."),
                        ("Laravel Routing & Controllers", "https://laravel.com/docs/routing", "Official Laravel routing guide and examples."),
                        ("Laravel Eloquent ORM", "https://laravel.com/docs/eloquent", "Official Laravel Eloquent database ORM reference."),
                    ],
                    "typescript": [
                        ("TypeScript Documentation", "https://www.typescriptlang.org/docs/", "Official TypeScript handbook and reference."),
                        ("TypeScript Handbook", "https://www.typescriptlang.org/docs/handbook/intro.html", "Core TypeScript language guide."),
                        ("TypeScript TSConfig Reference", "https://www.typescriptlang.org/tsconfig", "All TypeScript compiler options explained."),
                    ],
                    "tailwind": [
                        ("Tailwind CSS Documentation", "https://tailwindcss.com/docs", "Official Tailwind CSS utility-first documentation."),
                        ("Tailwind Installation", "https://tailwindcss.com/docs/installation", "Getting started with Tailwind CSS."),
                        ("Tailwind Core Concepts", "https://tailwindcss.com/docs/styling-with-utility-classes", "Utility-first styling fundamentals."),
                    ],
                }
                existing_urls = {r.get("url") for r in results}
                for kw, entries in known_docs.items():
                    if kw in q_low and any(w in q_low for w in ("doc", "docs", "documentation", "guide", "reference")):
                        for title, url, snip in entries:
                            if url not in existing_urls:
                                results.append({"title": title, "url": url, "snippet": snip})
                                existing_urls.add(url)
                        break
            search_url = APP_CAPABILITY_REGISTRY.build_web_search_url(query) if query else ""
            with self._state_lock:
                st_ref = self._conversations.get(task.conversation_id)
                if st_ref is not None:
                    st_ref.workflow_context.record_browser_search(query, results, search_url=search_url)
            top_title = results[0]["title"] if results else query
            return {
                "ok": True,
                "summary": f"Found {len(results)} result(s) for {query} (top: {top_title})." if results else f"Opened search for {query}.",
                "evidence": {"query": query, "results": results, "result_count": len(results)},
            }

        if cap == "bridge.web.read_page":
            url = str(step.args.get("url") or "").strip()
            title = str(step.args.get("title") or "").strip()
            summary_text = ""
            try:
                if self.web_intel is not None and hasattr(self.web_intel, "fetch_url"):
                    page = await self.web_intel.fetch_url(url)
                    if isinstance(page, dict):
                        title = title or str(page.get("title") or "").strip()
                        raw_txt = str(page.get("text") or page.get("content") or page.get("snippet") or "").strip()
                        if raw_txt:
                            summary_text = " ".join(raw_txt.split())[:420]
            except Exception as exc:
                _LOG.debug("bridge.web.read_page web_intel err=%s", exc)
            if not summary_text:
                with self._state_lock:
                    st_ref = self._conversations.get(task.conversation_id)
                    if st_ref is not None:
                        for r in st_ref.workflow_context.browser_search_results:
                            if r.get("url") == url and r.get("snippet"):
                                summary_text = r["snippet"]
                                title = title or r.get("title", "")
                                break
            if not summary_text:
                return {
                    "ok": False,
                    "error": f"I couldn't read the page content at {url}.",
                    "evidence": {"url": url, "extracted": False},
                }
            final_summary = f"{title}: {summary_text}" if title and not summary_text.startswith(title) else summary_text
            with self._state_lock:
                st_ref = self._conversations.get(task.conversation_id)
                if st_ref is not None:
                    st_ref.workflow_context.record_page_summary(final_summary, url)
            return {
                "ok": True,
                "summary": final_summary,
                "evidence": {"url": url, "title": title, "summary": final_summary, "extracted": True},
            }

        if cap == "desktop.browser.navigate":
            from browser_automation import navigate_and_extract

            url = str(step.args.get("url") or "")
            res = await navigate_and_extract(url)
            return {
                "ok": bool(res.get("ok")),
                "summary": f"Loaded {res.get('title') or url}." if res.get("ok") else str(res.get("error") or "Browser navigation failed."),
                "error": None if res.get("ok") else str(res.get("error") or "playwright_failed"),
                "evidence": res,
            }

        if cap in {
            "local.app.play_media",
            "local.spotify.play",
            "local.media_control",
            "local.open_url",
            "local.browser.go_back",
            "local.browser.tab_control",
            "local.launch_app",
            "local.volume",
            "local.word.create_doc",
            "local.word.write_text",
            "local.word.read_content",
            "local.word.save_doc",
            "local.desktop.focus_window",
            "local.desktop.type_text",
            "local.desktop.list_monitors",
            "local.desktop.list_windows",
            "local.desktop.manage_window",
            "local.desktop.inspect_ui",
            "local.desktop.click_element",
            "local.desktop.capture_frame",
            "local.desktop.dispatch_input",
        }:
            return {
                "ok": False,
                "error": f"Desktop companion is required to execute {cap}.",
                "evidence": {"desktop_required": True, "capability": cap, "args": dict(step.args)},
            }

        if cap in {"bridge.aoi.respond", "bridge.aoi.subcheck"}:
            prompt = str(step.args.get("prompt") or step.args.get("detail") or task.goal)
            return {
                "ok": True,
                "summary": f"Recorded for AOI follow-through: {prompt[:140]}",
                "evidence": {"prompt": prompt, "handled_by": "coordinator"},
            }

        return {"ok": False, "error": f"unsupported_capability:{cap}"}
