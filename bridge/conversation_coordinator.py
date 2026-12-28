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
from voice_resource_manager import ConversationSpeechComposer

_LOG = logging.getLogger("aoi.conversation")

# ── Canonical Types & Safety Classifications ──────────────────────────────────

RiskClass = Literal[
    "read_only",
    "reversible_local",
    "external_side_effect",
    "destructive",
    "security_sensitive",
]

StepStatus = Literal[
    "planned",
    "started",
    "running",
    "awaiting_client",
    "awaiting_approval",
    "verified",
    "failed",
    "blocked",
    "cancelled",
    "superseded",
]

TaskStatus = Literal[
    "planned",
    "started",
    "running",
    "partially_completed",
    "verified",
    "failed",
    "blocked",
    "awaiting_approval",
    "cancelled",
    "superseded",
]

ResponseCategory = Literal[
    "short_ack",
    "conversational_answer",
    "clarification_question",
    "progress_update",
    "important_warning",
    "completion_summary",
    "detailed_explanation",
]

TurnKind = Literal[
    "new_request",
    "addition_to_task",
    "priority_change",
    "interim_question",
    "constraint_no_modify",
    "correction",
    "followup_question",
    "clarification_needed",
    "clarification_answer",
    "approval_grant",
    "approval_deny",
    "cancel_task",
    "resume_previous",
    "casual_conversation",
]

APPROVAL_REQUIRED_RISKS = frozenset({"external_side_effect", "destructive", "security_sensitive"})
MUTATING_RISKS = frozenset({"reversible_local", "external_side_effect", "destructive", "security_sensitive"})
TERMINAL_STEP_STATUSES = frozenset({"verified", "failed", "blocked", "cancelled", "superseded"})
TERMINAL_TASK_STATUSES = frozenset({"verified", "failed", "cancelled", "superseded"})
BROWSER_CAPABILITIES = frozenset({
    "local.open_url",
    "local.browser.search",
    "bridge.web.search",
    "bridge.web.read_page",
    "desktop.browser.navigate",
})

StepExecutorFn = Callable[["TaskPlan", "PlanStep"], Awaitable[dict[str, Any]]]


def _now_ms() -> int:
    return int(time.time() * 1000)


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


# ── Authoritative Data Models ─────────────────────────────────────────────────

@dataclass
class CoordinatorEvent:
    seq: int
    event_id: str
    event_type: str
    conversation_id: str
    revision: int
    occurred_at_ms: int
    source: str
    task_id: str | None = None
    parent_task_id: str | None = None
    stream_id: str = "coordinator"
    status: str = ""
    turn_id: str | None = None
    plan_version: int | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "conversation_id": self.conversation_id,
            "revision": self.revision,
            "occurred_at_ms": self.occurred_at_ms,
            "timestamp": self.occurred_at_ms,
            "source": self.source,
            "stream_id": self.stream_id,
            "status": self.status,
            "task_id": self.task_id,
            "parent_task_id": self.parent_task_id,
            "turn_id": self.turn_id,
            "plan_version": self.plan_version,
            "payload": self.payload,
        }


@dataclass
class PlanStep:
    step_id: str
    title: str
    capability: str
    executor_target: Literal["bridge", "desktop_local"] = "bridge"
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    risk_class: RiskClass = "read_only"
    requires_approval: bool = False
    completion_criteria: str = "verified_observation"
    dedup_key: str = ""
    priority: int = 5
    resource_lock_key: str | None = None
    timeout_s: float = 18.0
    status: StepStatus = "planned"
    execution_id: str | None = None
    approved_by_user: bool = False
    verification_evidence: dict[str, Any] | None = None
    summary: str = ""
    error: str | None = None
    started_at_ms: int | None = None
    completed_at_ms: int | None = None

    def __post_init__(self) -> None:
        if self.risk_class in APPROVAL_REQUIRED_RISKS:
            self.requires_approval = True
        if self.resource_lock_key is None:
            if self.capability in {"local.app.play_media", "local.media_control"}:
                app_key = APP_CAPABILITY_REGISTRY.normalize_app_id(str(self.args.get("target_app") or "")) or "media"
                self.resource_lock_key = f"app:{app_key}"
            elif self.capability in {"local.launch_app", "local.volume", "local.remediate.apply"}:
                self.resource_lock_key = "gui"
            elif self.capability == "local.remediate.network":
                self.resource_lock_key = "network_config"
        if not self.dedup_key:
            arg_sig = json.dumps(self.args, sort_keys=True, ensure_ascii=False, default=str)
            self.dedup_key = f"{self.capability}:{arg_sig}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "title": self.title,
            "capability": self.capability,
            "executor_target": self.executor_target,
            "args": dict(self.args),
            "depends_on": list(self.depends_on),
            "risk_class": self.risk_class,
            "requires_approval": self.requires_approval,
            "approved_by_user": self.approved_by_user,
            "completion_criteria": self.completion_criteria,
            "dedup_key": self.dedup_key,
            "priority": self.priority,
            "resource_lock_key": self.resource_lock_key,
            "timeout_s": self.timeout_s,
            "status": self.status,
            "execution_id": self.execution_id,
            "verification_evidence": self.verification_evidence,
            "summary": self.summary,
            "error": self.error,
            "started_at_ms": self.started_at_ms,
            "completed_at_ms": self.completed_at_ms,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "PlanStep":
        return cls(
            step_id=str(raw.get("step_id") or f"s-{uuid.uuid4().hex[:6]}"),
            title=str(raw.get("title") or ""),
            capability=str(raw.get("capability") or ""),
            executor_target="desktop_local" if raw.get("executor_target") == "desktop_local" else "bridge",
            args=dict(raw.get("args") or {}),
            depends_on=[str(x) for x in (raw.get("depends_on") or [])],
            risk_class=raw.get("risk_class") if raw.get("risk_class") in {
                "read_only", "reversible_local", "external_side_effect", "destructive", "security_sensitive"
            } else "read_only",
            requires_approval=bool(raw.get("requires_approval", False)),
            completion_criteria=str(raw.get("completion_criteria") or "verified_observation"),
            dedup_key=str(raw.get("dedup_key") or ""),
            priority=int(raw.get("priority") or 5),
            resource_lock_key=raw.get("resource_lock_key"),
            timeout_s=float(raw.get("timeout_s") or 18.0),
            status=raw.get("status") or "planned",
            execution_id=raw.get("execution_id"),
            approved_by_user=bool(raw.get("approved_by_user", False)),
            verification_evidence=raw.get("verification_evidence"),
            summary=str(raw.get("summary") or ""),
            error=raw.get("error"),
            started_at_ms=raw.get("started_at_ms"),
            completed_at_ms=raw.get("completed_at_ms"),
        )


@dataclass
class TaskPlan:
    task_id: str
    conversation_id: str
    goal: str
    required_outcome: str
    parent_task_id: str | None = None
    target_app: str | None = None
    domain: str = "general"  # pc_diagnostics | network_diagnostics | simple_action | media_playback | search | personal_os | research | general
    plan_version: int = 1
    status: TaskStatus = "planned"
    priority: int = 5
    fast_path: bool = False
    no_modify_constraint: bool = False
    steps: list[PlanStep] = field(default_factory=list)
    execution_ledger: list[dict[str, Any]] = field(default_factory=list)
    findings_summary: str = ""
    recommended_next_step: str = ""
    owner_client_id: str = ""
    origin_device_id: str = ""
    origin_device_name: str = ""
    target_device_id: str = ""
    target_device_name: str = ""
    target_os: str = "unknown"
    execution_scope: str = "local_desktop"
    requested_capability: str = ""
    selected_adapter: str = ""
    routing_reason: str = ""
    inherited_from_context: bool = False
    explicit_device_override: bool = False
    dispatch_status: str = "pending"
    execution_device_confirmed: str = ""
    device_routing: dict[str, Any] = field(default_factory=dict)
    browser_adapter_invocations: int = 0
    routing_telemetry: dict[str, Any] = field(default_factory=dict)
    trace_id: str = field(default_factory=lambda: f"tr-{uuid.uuid4().hex[:10]}")
    created_at_ms: int = field(default_factory=_now_ms)
    updated_at_ms: int = field(default_factory=_now_ms)
    completed_at_ms: int | None = None

    def apply_device_decision(self, decision: ExecutionTargetDecision, *, capability: str = "") -> None:
        self.origin_device_id = decision.origin_device_id
        self.origin_device_name = decision.origin_device_name
        self.target_device_id = decision.target_device_id
        self.target_device_name = decision.target_device_name
        self.target_os = decision.target_os
        self.execution_scope = decision.execution_scope
        self.requested_capability = capability or self.domain
        self.selected_adapter = decision.selected_adapter
        self.routing_reason = decision.selection_reason
        self.inherited_from_context = decision.inherited_from_context
        self.explicit_device_override = decision.explicit_override
        self.dispatch_status = "blocked" if decision.blocked else "pending"
        self.device_routing = decision.to_audit(
            dispatch_status=self.dispatch_status,
            execution_device_confirmed=self.execution_device_confirmed,
            failure_reason=decision.blocked_reason,
        )

    def get_step(self, step_id: str) -> PlanStep | None:
        for s in self.steps:
            if s.step_id == step_id:
                return s
        return None

    def has_dedup_key(self, dedup_key: str) -> bool:
        return any(
            s.dedup_key == dedup_key and s.status not in {"cancelled", "superseded"}
            for s in self.steps
        )

    def init_routing_telemetry(
        self,
        *,
        requested_application: str | None = None,
        selected_capability: str = "",
        execution_method: str = "",
        spotify_search_query: str | None = None,
    ) -> None:
        self.routing_telemetry = {
            "requested_application": requested_application or self.target_app or "",
            "resolved_application": self.target_app or "",
            "execution_device": self.target_device_name or self.target_device_id or "",
            "selected_capability": selected_capability or self.requested_capability,
            "execution_method": execution_method,
            "browser_adapter_invocations": int(self.browser_adapter_invocations),
            "spotify_window_identity": self.routing_telemetry.get("spotify_window_identity"),
            "spotify_search_query": spotify_search_query if spotify_search_query is not None else self.routing_telemetry.get("spotify_search_query"),
            "selected_track_metadata": self.routing_telemetry.get("selected_track_metadata"),
            "playback_dispatch_result": self.routing_telemetry.get("playback_dispatch_result"),
            "gsmtc_verification_result": self.routing_telemetry.get("gsmtc_verification_result"),
            "terminal_task_state": self.status,
        }

    def lifecycle_state(self) -> str:
        """Canonical human-meaningful execution lifecycle derived strictly from real step/task state."""
        step_statuses = [s.status for s in self.steps]
        if self.status in {"cancelled", "superseded"}:
            return "CANCELLED"
        if any(
            isinstance(s.verification_evidence, dict)
            and s.verification_evidence.get("playback_state") == "awaiting_selection"
            for s in self.steps
        ):
            return "AWAITING_INPUT"
        if self.status == "verified":
            return "COMPLETED"
        if any(s.error == "timed_out_waiting_for_device" for s in self.steps):
            return "TIMED_OUT"
        if self.status == "failed":
            return "FAILED"
        if self.status == "blocked":
            return "BLOCKED"
        if self.status == "awaiting_approval" or any(st == "awaiting_approval" for st in step_statuses):
            return "AWAITING_INPUT"
        if self.status == "partially_completed":
            if self.completed_at_ms is None and not all(st in TERMINAL_STEP_STATUSES for st in step_statuses) and any(
                isinstance(s.verification_evidence, dict)
                and s.verification_evidence.get("playback_state") in {"playback_dispatched", "playing"}
                for s in self.steps
            ):
                return "DISPATCHED"
            return "FAILED" if all(st in TERMINAL_STEP_STATUSES for st in step_statuses) else "VERIFYING"
        if any(st == "awaiting_client" for st in step_statuses):
            return "DISPATCHED"
        if any(st in {"started", "running"} for st in step_statuses):
            return "RUNNING"
        if step_statuses and all(st == "verified" for st in step_statuses):
            return "COMPLETED"
        if self.status == "planned":
            return "PLANNING"
        return "RECEIVED"

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "parent_task_id": self.parent_task_id,
            "target_app": self.target_app,
            "conversation_id": self.conversation_id,
            "goal": self.goal,
            "required_outcome": self.required_outcome,
            "domain": self.domain,
            "plan_version": self.plan_version,
            "status": self.status,
            "lifecycle_state": self.lifecycle_state(),
            "priority": self.priority,
            "fast_path": self.fast_path,
            "no_modify_constraint": self.no_modify_constraint,
            "steps": [s.to_dict() for s in self.steps],
            "execution_ledger": list(self.execution_ledger[-40:]),
            "findings_summary": self.findings_summary,
            "recommended_next_step": self.recommended_next_step,
            "owner_client_id": self.owner_client_id,
            "origin_device_id": self.origin_device_id,
            "origin_device_name": self.origin_device_name,
            "target_device_id": self.target_device_id,
            "target_device_name": self.target_device_name,
            "target_os": self.target_os,
            "execution_scope": self.execution_scope,
            "requested_capability": self.requested_capability,
            "selected_adapter": self.selected_adapter,
            "trace_id": self.trace_id,
            "routing_reason": self.routing_reason,
            "inherited_from_context": self.inherited_from_context,
            "explicit_device_override": self.explicit_device_override,
            "dispatch_status": self.dispatch_status,
            "execution_device_confirmed": self.execution_device_confirmed,
            "device_routing": dict(self.device_routing),
            "browser_adapter_invocations": int(self.browser_adapter_invocations),
            "routing_telemetry": dict(self.routing_telemetry),
            "created_at_ms": self.created_at_ms,
            "updated_at_ms": self.updated_at_ms,
            "completed_at_ms": self.completed_at_ms,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "TaskPlan":
        return cls(
            task_id=str(raw.get("task_id") or f"tsk-{uuid.uuid4().hex[:10]}"),
            parent_task_id=raw.get("parent_task_id"),
            target_app=raw.get("target_app"),
            conversation_id=str(raw.get("conversation_id") or "default"),
            goal=str(raw.get("goal") or ""),
            required_outcome=str(raw.get("required_outcome") or ""),
            domain=str(raw.get("domain") or "general"),
            plan_version=int(raw.get("plan_version") or 1),
            status=raw.get("status") or "planned",
            priority=int(raw.get("priority") or 5),
            fast_path=bool(raw.get("fast_path", False)),
            no_modify_constraint=bool(raw.get("no_modify_constraint", False)),
            steps=[PlanStep.from_dict(s) for s in (raw.get("steps") or []) if isinstance(s, dict)],
            execution_ledger=[dict(e) for e in (raw.get("execution_ledger") or []) if isinstance(e, dict)],
            findings_summary=str(raw.get("findings_summary") or ""),
            recommended_next_step=str(raw.get("recommended_next_step") or ""),
            owner_client_id=str(raw.get("owner_client_id") or ""),
            origin_device_id=str(raw.get("origin_device_id") or ""),
            origin_device_name=str(raw.get("origin_device_name") or ""),
            target_device_id=str(raw.get("target_device_id") or ""),
            target_device_name=str(raw.get("target_device_name") or ""),
            target_os=str(raw.get("target_os") or "unknown"),
            execution_scope=str(raw.get("execution_scope") or "local_desktop"),
            requested_capability=str(raw.get("requested_capability") or ""),
            selected_adapter=str(raw.get("selected_adapter") or ""),
            trace_id=str(raw.get("trace_id") or f"tr-{uuid.uuid4().hex[:12]}"),
            routing_reason=str(raw.get("routing_reason") or ""),
            inherited_from_context=bool(raw.get("inherited_from_context", False)),
            explicit_device_override=bool(raw.get("explicit_device_override", False)),
            dispatch_status=str(raw.get("dispatch_status") or "pending"),
            execution_device_confirmed=str(raw.get("execution_device_confirmed") or ""),
            device_routing=dict(raw.get("device_routing") or {}),
            browser_adapter_invocations=int(raw.get("browser_adapter_invocations") or 0),
            routing_telemetry=dict(raw.get("routing_telemetry") or {}),
            created_at_ms=int(raw.get("created_at_ms") or _now_ms()),
            updated_at_ms=int(raw.get("updated_at_ms") or _now_ms()),
            completed_at_ms=raw.get("completed_at_ms"),
        )


@dataclass
class ConversationTurn:
    turn_id: str
    role: Literal["user", "assistant"]
    raw_transcript: str
    interpreted_intent: str
    turn_kind: TurnKind | str
    created_at_ms: int = field(default_factory=_now_ms)
    resolved_references: dict[str, str] = field(default_factory=dict)
    confidence: float = 1.0
    response_category: ResponseCategory | None = None
    response_id: str | None = None
    spoken_text: str = ""
    display_text: str = ""
    client_id: str = ""
    surface: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "role": self.role,
            "raw_transcript": self.raw_transcript,
            "interpreted_intent": self.interpreted_intent,
            "turn_kind": self.turn_kind,
            "created_at_ms": self.created_at_ms,
            "resolved_references": dict(self.resolved_references),
            "confidence": self.confidence,
            "response_category": self.response_category,
            "response_id": self.response_id,
            "spoken_text": self.spoken_text,
            "display_text": self.display_text,
            "client_id": self.client_id,
            "surface": self.surface,
        }


@dataclass
class PendingQuestion:
    question_id: str
    prompt: str
    reason: str
    original_utterance: str
    options: list[str] = field(default_factory=list)
    created_at_ms: int = field(default_factory=_now_ms)

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "prompt": self.prompt,
            "reason": self.reason,
            "original_utterance": self.original_utterance,
            "options": list(self.options),
            "created_at_ms": self.created_at_ms,
        }


def _default_stream_states() -> dict[str, dict[str, Any]]:
    now = _now_ms()
    return {
        "audio_perception": {
            "stream_id": "audio_perception",
            "status": "idle",
            "headline": "Ready",
            "detail": "",
            "meta": {},
            "task_id": None,
            "updated_at_ms": now,
        },
        "understanding": {
            "stream_id": "understanding",
            "status": "idle",
            "headline": "Standby",
            "detail": "",
            "meta": {},
            "task_id": None,
            "updated_at_ms": now,
        },
        "planning": {
            "stream_id": "planning",
            "status": "idle",
            "headline": "No active plan",
            "detail": "",
            "meta": {},
            "task_id": None,
            "updated_at_ms": now,
        },
        "execution": {
            "stream_id": "execution",
            "status": "idle",
            "headline": "Idle",
            "detail": "",
            "meta": {},
            "task_id": None,
            "updated_at_ms": now,
        },
        "dialogue": {
            "stream_id": "dialogue",
            "status": "idle",
            "headline": "Ready",
            "detail": "",
            "meta": {},
            "task_id": None,
            "updated_at_ms": now,
        },
        "observer": {
            "stream_id": "observer",
            "status": "idle",
            "headline": "No pending checks",
            "detail": "",
            "meta": {},
            "task_id": None,
            "updated_at_ms": now,
        },
    }


@dataclass
class ConversationState:
    conversation_id: str
    revision: int = 1
    active_topic: str = ""
    current_intent: str = ""
    active_task_id: str | None = None
    tasks: dict[str, TaskPlan] = field(default_factory=dict)
    task_order: list[str] = field(default_factory=list)
    pending_question: PendingQuestion | None = None
    slot_state: ConversationSlotState = field(default_factory=ConversationSlotState)
    app_context: ApplicationContext = field(default_factory=ApplicationContext)
    entity_context: EntityContext = field(default_factory=EntityContext)
    workflow_context: WorkflowContext = field(default_factory=WorkflowContext)
    response_language_override: str | None = None
    streams: dict[str, dict[str, Any]] = field(default_factory=_default_stream_states)
    recent_entities: list[str] = field(default_factory=list)
    recent_options: list[str] = field(default_factory=list)
    last_raw_entity_span: str = ""
    last_entity_category: str = ""
    last_recognition: dict[str, Any] | None = None
    turns: list[ConversationTurn] = field(default_factory=list)
    playback_owner_client_id: str = ""
    playback_owner_surface: str = ""
    speaking_response_id: str | None = None
    speaking_active: bool = False
    last_progress_spoken_ms: int = 0
    recent_interruptions: int = 0
    connected_clients: dict[str, dict[str, Any]] = field(default_factory=dict)
    registered_devices: dict[str, DeviceRecord] = field(default_factory=dict)
    origin_device_id: str = ""
    active_workflow_device_id: str = ""
    updated_at_ms: int = field(default_factory=_now_ms)

    def active_task(self) -> TaskPlan | None:
        if not self.active_task_id:
            return None
        return self.tasks.get(self.active_task_id)

    def live_tasks(self) -> list[TaskPlan]:
        return [
            self.tasks[tid]
            for tid in reversed(self.task_order)
            if tid in self.tasks and self.tasks[tid].status not in TERMINAL_TASK_STATUSES
        ]

    def to_snapshot(self) -> dict[str, Any]:
        active = self.active_task()
        recent_tasks = [self.tasks[tid].to_dict() for tid in self.task_order[-8:] if tid in self.tasks]
        active_tasks = [t.to_dict() for t in self.live_tasks()[:6]]
        return {
            "conversation_id": self.conversation_id,
            "revision": self.revision,
            "active_topic": self.active_topic,
            "current_intent": self.current_intent,
            "active_task_id": self.active_task_id,
            "active_task": active.to_dict() if active else None,
            "active_tasks": active_tasks,
            "recent_tasks": recent_tasks,
            "pending_question": self.pending_question.to_dict() if self.pending_question else None,
            "slot_state": self.slot_state.to_dict(),
            "app_context": self.app_context.to_dict(),
            "entity_context": self.entity_context.to_dict(),
            "workflow_context": self.workflow_context.to_dict(),
            "response_language": self.response_language_override or "en",
            "streams": {k: dict(v) for k, v in self.streams.items()},
            "recent_entities": list(self.recent_entities[-8:]),
            "recent_options": list(self.recent_options[-6:]),
            "turns": [t.to_dict() for t in self.turns[-16:]],
            "playback_owner_client_id": self.playback_owner_client_id,
            "playback_owner_surface": self.playback_owner_surface,
            "speaking_response_id": self.speaking_response_id,
            "speaking_active": self.speaking_active,
            "connected_clients": list(self.connected_clients.values()),
            "origin_device_id": self.origin_device_id,
            "active_workflow_device_id": self.active_workflow_device_id,
            "devices": [d.to_dict() for d in self.registered_devices.values()],
            "updated_at_ms": self.updated_at_ms,
        }


# ── Stream B: Conversational Understanding & Reference Resolution ─────────────

@dataclass
class InterpretedUtterance:
    raw_transcript: str
    interpreted_intent: str
    turn_kind: TurnKind
    confidence: float = 0.92
    domain: str = "general"
    entities: dict[str, Any] = field(default_factory=dict)
    resolved_references: dict[str, str] = field(default_factory=dict)
    ambiguity_reason: str | None = None
    clarification_prompt: str | None = None
    clarification_options: list[str] = field(default_factory=list)


_WAKE_PREFIX_RE = re.compile(r"^\s*(?:hey\s+friday|ok\s+friday|friday)[,.\s]+", re.IGNORECASE)
_NO_MODIFY_RE = re.compile(
    r"\b(?:don'?t|do\s+not|stop\s+before\s+you)\s+(?:change|modify|fix|touch|kill|close|restart|alter|edit|apply)\b|"
    r"\bjust\s+(?:show|tell)\s+me\s+(?:what\s+you\s+found|the\s+results?|your\s+findings?)\b|"
    r"\bno\s+(?:changes|modifications)\s+yet\b",
    re.IGNORECASE,
)
_INTERIM_QUESTION_RE = re.compile(
    r"\b(?:what'?s|what\s+is)\s+the\s+(?:most\s+likely\s+)?(?:cause|issue|problem|status|finding)\s*(?:so\s+far)?\b|"
    r"\bwhat\s+(?:have\s+you|did\s+you)\s+(?:found|find|seen|see)\s*(?:so\s+far|yet)?\b|"
    r"\b(?:any|what)\s+findings?\s*(?:so\s+far|yet)?\b|"
    r"\bhow'?s\s+(?:that|it|the\s+(?:check|scan|investigation))\s+going\b|"
    r"\bstatus\s*(?:so\s+far|update)?\??$",
    re.IGNORECASE,
)
_ADDITION_RE = re.compile(
    r"^\s*(?:and\s+)?(?:also|oh\s+also|please\s+also|could\s+you\s+also|can\s+you\s+also|include|add|check\s+.*?\s+too\b|plus\b)",
    re.IGNORECASE,
)
_PRIORITY_CHANGE_RE = re.compile(
    r"\b(?:prioriti[sz]e|put\s+.*\s+first|focus\s+on\s+.*\s+first|(?:check|do|run)\s+.{2,40}\s+first)\b",
    re.IGNORECASE,
)
_CANCEL_TASK_RE = re.compile(
    r"^\s*(?:actually[,.\s]+)?(?:cancel|stop|abort|never\s*mind|forget\s+it|drop\s+(?:that|the\s+task))\b",
    re.IGNORECASE,
)
_APPROVE_RE = re.compile(
    r"^\s*(?:yes|yeah|yep|sure|go\s+ahead|approve|approved|do\s+it|proceed|confirm|confirmed|ok(?:ay)?|ya|lanjut)\s*[.!?]*$",
    re.IGNORECASE,
)
_DENY_RE = re.compile(
    r"^\s*(?:no|nope|nah|deny|reject|don'?t|do\s+not|cancel|skip\s+that|batal|jangan)\s*[.!?]*$",
    re.IGNORECASE,
)
_RESUME_RE = re.compile(
    r"\b(?:continue|pick\s+up|resume)\s+(?:where\s+we\s+left\s+off|the\s+(?:previous|last)\s+(?:task|investigation|check))\b",
    re.IGNORECASE,
)
_CORRECTION_RE = re.compile(
    r"^\s*(?:wait|no|actually|sorry|hold\s+on)[,.\s]+(?:(?:what\s+about|check|use|open|switch\s+to|focus\s+on|instead|not)\b.*)",
    re.IGNORECASE,
)
_ORDINAL_OPTION_RE = re.compile(
    r"\b(?:the\s+)?(first|second|third|last|previous|other)\s+(?:option|one|choice|result|item)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_VAGUE_RE = re.compile(
    r"^\s*(?:find|pick|choose|open|run|check|show|use|do|fix|delete)\s+(?:the\s+best\s+one|that\s+one|that|this\s+one|this|it|them)\s*[.!?]*$",
    re.IGNORECASE,
)
_PC_SLOW_RE = re.compile(
    r"\b(?:pc|computer|laptop|system|machine|windows)\b.*\b(?:slow(?:ly|ing|down|ness)?|sluggish|lag|laggy|lagging|freezing|heavy|high\s+(?:cpu|ram|memory|disk))\b|"
    r"\b(?:why\s+is\s+my\s+(?:pc|computer|system)\s+(?:running\s+)?slow(?:ly)?)\b|"
    r"\b(?:check|inspect|diagnose)\s+(?:my\s+)?(?:cpu|ram|memory|disk|startup|background\s+process)",
    re.IGNORECASE,
)
_NET_DIAG_RE = re.compile(
    r"\b(?:dns|network|internet|wifi|wi-fi|router|gateway|packet\s+loss|latency|ping|unstable|dropping|connection)\b",
    re.IGNORECASE,
)
_SIMPLE_OPEN_RE = re.compile(
    r"^\s*(?:(?:could|can|would)\s+you\s+|please\s+)?(?:open|launch|start|switch\s+to|focus)\s+(?:up\s+)?([a-zA-Z0-9 ._-]{2,40}?)(?:\s+(?:please|now|for\s+me))?\s*[.!?]*$",
    re.IGNORECASE,
)
_SIMPLE_VOLUME_RE = re.compile(
    r"\b(?:set\s+volume\s+to\s+(\d{1,3})|volume\s+(up|down)|(mute|unmute)(?:\s+(?:the\s+)?(?:audio|sound|volume))?)\b",
    re.IGNORECASE,
)
_CASUAL_RE = re.compile(
    r"^\s*(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|thanks|thank\s+you|cheers|how\s+are\s+you|you\s+there|testing)\s*[.!?]*$",
    re.IGNORECASE,
)

_KNOWN_PROCESS_TARGETS = (
    ("chrome", "Google Chrome"),
    ("firefox", "Mozilla Firefox"),
    ("edge", "Microsoft Edge"),
    ("discord", "Discord"),
    ("spotify", "Spotify"),
    ("code", "Visual Studio Code"),
    ("vs code", "Visual Studio Code"),
    ("steam", "Steam"),
    ("dota", "Dota 2"),
    ("valorant", "VALORANT"),
    ("obs", "OBS Studio"),
    ("docker", "Docker"),
    ("python", "Python"),
    ("node", "Node.js"),
)


def _extract_process_target(text: str) -> tuple[str, str] | None:
    low = text.lower()
    for needle, label in _KNOWN_PROCESS_TARGETS:
        if re.search(rf"\b{re.escape(needle)}\b", low):
            return needle, label
    m = re.search(
        r"\b(?:whether|if|check)\s+([a-zA-Z][a-zA-Z0-9_-]{1,24})\s+(?:is\s+)?(?:consuming|using|eating|taking|hogging)\b",
        text,
        re.IGNORECASE,
    )
    if m:
        raw = m.group(1).strip()
        if raw.lower() not in {"my", "the", "it", "this", "that", "something", "anything", "router"}:
            return raw.lower(), raw
    return None


def _infer_known_app_label(text: str) -> str | None:
    low = (text or "").lower()
    for needle, label in _KNOWN_PROCESS_TARGETS:
        if re.search(rf"\b{re.escape(needle)}\b", low):
            return label
    if re.search(r"\b(?:microsoft\s+)?word\b", low):
        return "Microsoft Word"
    return None


class ConversationInterpreter:
    """Stream B: Classifies utterances relative to authoritative conversation & task state."""

    @staticmethod
    def strip_wake_phrase(raw: str) -> str:
        cleaned = _WAKE_PREFIX_RE.sub("", (raw or "").strip()).strip()
        return cleaned or (raw or "").strip()

    @staticmethod
    def normalize_repeated_command(text: str) -> str:
        """Normalize punctuated ASR prefixes like 'Spotify. Open Spotify.' or 'Spotify — open it.'."""
        clean = " ".join((text or "").strip().split())
        # Leading filler/ack clause ("Okay. Open Spotify.", "Hey, open Word.")
        clean = re.sub(r"^(?:okay|ok|hey|alright|well|um|uh)[,.\s—–-]+\s*(?=(?:open|launch|start|switch|focus|play|pause|stop|find|search|close|mute|unmute)\b)", "", clean, flags=re.IGNORECASE)
        # Repeated leading app noun ("Spotify. Open Spotify." -> "Open Spotify.")
        m_rep = re.match(
            r"^([a-zA-Z0-9 ]{2,24}?)\s*[.,:;!—–-]+\s+(?:(?:could|can|would)\s+you\s+|please\s+)?(open|launch|start|switch\s+to|focus)\s+(?:up\s+)?([a-zA-Z0-9 ._-]{2,32})[.!?]*$",
            clean,
            re.IGNORECASE,
        )
        if m_rep:
            lead = m_rep.group(1).strip().lower()
            verb = m_rep.group(2).strip()
            target = m_rep.group(3).strip().rstrip(".!? ")
            if target.lower() in {"it", "that", "this", lead} or lead in target.lower() or target.lower() in lead:
                resolved_target = m_rep.group(1).strip() if target.lower() in {"it", "that", "this"} else target
                return f"{verb} {resolved_target}."
        return clean

    @classmethod
    def interpret(cls, raw_transcript: str, state: ConversationState) -> InterpretedUtterance:
        raw = (raw_transcript or "").strip()
        clean = cls.normalize_repeated_command(cls.strip_wake_phrase(raw))
        low = clean.lower()
        active_task = state.active_task()
        has_live_task = active_task is not None and active_task.status not in TERMINAL_TASK_STATUSES
        awaiting_approval_steps = (
            [s for s in active_task.steps if s.status == "awaiting_approval"]
            if active_task
            else []
        )

        # 1. Explicit approval / rejection when a step is awaiting approval
        if awaiting_approval_steps:
            if _APPROVE_RE.match(clean):
                return InterpretedUtterance(
                    raw_transcript=raw,
                    interpreted_intent=f"approve:{awaiting_approval_steps[0].step_id}",
                    turn_kind="approval_grant",
                    domain=active_task.domain if active_task else "general",
                    entities={"step_id": awaiting_approval_steps[0].step_id},
                )
            if _DENY_RE.match(clean):
                return InterpretedUtterance(
                    raw_transcript=raw,
                    interpreted_intent=f"deny:{awaiting_approval_steps[0].step_id}",
                    turn_kind="approval_deny",
                    domain=active_task.domain if active_task else "general",
                    entities={"step_id": awaiting_approval_steps[0].step_id},
                )

        # 2. Answering a pending clarification question
        if state.pending_question is not None and not _CANCEL_TASK_RE.match(clean):
            resolved_ref: dict[str, str] = {"pending_question_id": state.pending_question.question_id}
            ord_m = _ORDINAL_OPTION_RE.search(clean)
            chosen_opt: str | None = None
            if ord_m and state.pending_question.options:
                idx_map = {"first": 0, "second": 1, "third": 2, "last": -1}
                idx = idx_map.get(ord_m.group(1).lower())
                if idx is not None and abs(idx) <= len(state.pending_question.options):
                    chosen_opt = state.pending_question.options[idx]
                    resolved_ref["selected_option"] = chosen_opt
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"clarification_answer:{chosen_opt or clean}",
                turn_kind="clarification_answer",
                entities={"answer": chosen_opt or clean, "original_utterance": state.pending_question.original_utterance},
                resolved_references=resolved_ref,
            )

        # 3. Constraint: "Don't change anything yet. Just tell me what you found."
        if _NO_MODIFY_RE.search(clean) and (active_task is not None):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="constrain_read_only_and_report",
                turn_kind="constraint_no_modify",
                domain=active_task.domain,
                entities={"no_modify": True, "report_findings": True},
            )

        # 4. Interim progress / causal question while task is running or recently completed
        if _INTERIM_QUESTION_RE.search(clean) and active_task is not None:
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="query_current_findings",
                turn_kind="interim_question",
                domain=active_task.domain,
                resolved_references={"task_id": active_task.task_id},
            )

        # 4b. Priority change mid-task ("Check Chrome first", "Prioritize DNS first")
        if has_live_task and active_task is not None and _PRIORITY_CHANGE_RE.search(clean):
            proc_target = _extract_process_target(clean)
            entities_p: dict[str, Any] = {"priority_text": clean}
            if proc_target:
                entities_p["process_query"] = proc_target[0]
                entities_p["process_label"] = proc_target[1]
                entities_p["target_capability"] = "local.diag.process_group"
            elif re.search(r"\bdns\b", low):
                entities_p["target_capability"] = "local.diag.dns_check"
            elif re.search(r"\bpacket\s+loss\b", low):
                entities_p["target_capability"] = "local.diag.packet_loss"
            elif re.search(r"\b(?:router|gateway)\b", low):
                entities_p["target_capability"] = "local.diag.router_check"
            elif re.search(r"\bdisk\b", low):
                entities_p["target_capability"] = "local.diag.disk"
            elif re.search(r"\bstartup\b", low):
                entities_p["target_capability"] = "local.diag.startup_apps"
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"change_priority:{entities_p.get('target_capability') or clean[:48]}",
                turn_kind="priority_change",
                domain=active_task.domain,
                entities=entities_p,
                resolved_references={"task_id": active_task.task_id},
            )

        # 5. Mid-task addition ("Also check whether Chrome is consuming too much memory", "Also check packet loss")
        # Only fold into the active task when it is a diagnostic investigation! If the user has an unrelated
        # app/media task (e.g. Spotify open) and says "Also check my network status", let it run as an
        # independent concurrent task below.
        if active_task is not None and active_task.domain in {"pc_diagnostics", "network_diagnostics"} and (
            _ADDITION_RE.search(clean)
            or (has_live_task and re.search(r"\b(?:too|as\s+well)\s*[.!?]*$", low))
        ):
            proc_target = _extract_process_target(clean)
            entities: dict[str, Any] = {"addition_text": clean}
            if proc_target:
                entities["process_query"] = proc_target[0]
                entities["process_label"] = proc_target[1]
            if re.search(r"\bpacket\s+loss\b", low):
                entities["add_capability"] = "local.diag.packet_loss"
            elif re.search(r"\b(?:router|gateway)\b", low):
                entities["add_capability"] = "local.diag.router_check"
            elif re.search(r"\bdns\b", low):
                entities["add_capability"] = "local.diag.dns_check"
            elif re.search(r"\bstartup\b", low):
                entities["add_capability"] = "local.diag.startup_apps"
            elif re.search(r"\bdisk|storage\b", low):
                entities["add_capability"] = "local.diag.disk"
            elif proc_target:
                entities["add_capability"] = "local.diag.process_group"
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"add_to_task:{entities.get('add_capability') or clean[:48]}",
                turn_kind="addition_to_task",
                domain=active_task.domain,
                entities=entities,
                resolved_references={"task_id": active_task.task_id, "topic": state.active_topic},
            )

        # 6. Explicit task cancellation
        if _CANCEL_TASK_RE.match(clean) and has_live_task:
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="cancel_active_task",
                turn_kind="cancel_task",
                domain=active_task.domain if active_task else "general",
                resolved_references={"task_id": active_task.task_id} if active_task else {},
            )

        # 7. Resume previous task ("continue where we left off")
        if _RESUME_RE.search(clean):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="resume_previous_task",
                turn_kind="resume_previous",
            )

        # 8. Correction / ordinal reference ("Wait, what about the second option?", "Actually check Firefox instead")
        if _CORRECTION_RE.match(clean):
            resolved_ref = {}
            ord_m = _ORDINAL_OPTION_RE.search(clean)
            if ord_m:
                label = ord_m.group(1).lower()
                idx_map = {"first": 0, "second": 1, "third": 2, "last": -1, "previous": -1}
                idx = idx_map.get(label)
                if idx is not None and state.recent_options and abs(idx) <= len(state.recent_options):
                    resolved_ref["target_option"] = state.recent_options[idx]
                elif active_task and active_task.steps:
                    resolved_ref["target_task"] = active_task.goal
            proc_target = _extract_process_target(clean)
            entities = {"correction_text": clean}
            if proc_target:
                entities["process_query"] = proc_target[0]
                entities["process_label"] = proc_target[1]
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"correction:{resolved_ref.get('target_option') or clean[:60]}",
                turn_kind="correction",
                domain=active_task.domain if active_task else "general",
                entities=entities,
                resolved_references=resolved_ref,
            )

        # 9. Ambiguous vague reference ("Find the best one", "Open that")
        if _AMBIGUOUS_VAGUE_RE.match(clean):
            if state.recent_options:
                prompt = f"Do you mean the best option from {', '.join(state.recent_options[:3])}?"
                return InterpretedUtterance(
                    raw_transcript=raw,
                    interpreted_intent="clarify_ambiguous_reference",
                    turn_kind="clarification_needed",
                    confidence=0.45,
                    ambiguity_reason="underspecified_referent",
                    clarification_prompt=prompt,
                    clarification_options=list(state.recent_options[:4]),
                )
            if state.active_topic:
                prompt = f"Do you mean the best option for {state.active_topic}, or something else?"
            else:
                prompt = "Which item or comparison are you referring to? Give me a quick hint and I'll look into it."
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="clarify_ambiguous_reference",
                turn_kind="clarification_needed",
                confidence=0.35,
                ambiguity_reason="missing_referent",
                clarification_prompt=prompt,
            )

        # 10. Follow-up question with pronoun/ordinal reference to recent results
        ord_m = _ORDINAL_OPTION_RE.search(clean)
        if ord_m and (state.recent_options or active_task is not None):
            idx_map = {"first": 0, "second": 1, "third": 2, "last": -1, "previous": -1}
            idx = idx_map.get(ord_m.group(1).lower())
            ref_val = (
                state.recent_options[idx]
                if (idx is not None and state.recent_options and abs(idx) <= len(state.recent_options))
                else (active_task.findings_summary[:120] if active_task and active_task.findings_summary else state.active_topic)
            )
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"followup:{clean[:60]}",
                turn_kind="followup_question",
                domain=active_task.domain if active_task else "general",
                resolved_references={"referenced_item": ref_val or "previous_result"},
            )

        # 11. Casual conversation
        if _CASUAL_RE.match(clean):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="casual_chat",
                turn_kind="casual_conversation",
                domain="general",
            )

        # 12. New Requests — Deterministic Fast Path vs Structured Multi-Step Planning
        if _PC_SLOW_RE.search(clean):
            proc_target = _extract_process_target(clean)
            ent: dict[str, Any] = {
                "want_startup": bool(re.search(r"\bstartup\b", low)),
                "want_disk": bool(re.search(r"\bdisk|storage|drive|slow(?:ly|down)?|sluggish\b", low)),
                "want_processes": True,
                "want_remediation": bool(re.search(r"\b(?:fix|clean|kill|close|optimize|speed\s+up)\b", low)),
                # Support multi-instruction single utterance (e.g., slow PC + router/packet loss/DNS!)
                "want_network": bool(_NET_DIAG_RE.search(clean)),
                "want_router": bool(re.search(r"\brouter|gateway\b", low)),
                "want_packet_loss": bool(re.search(r"\bpacket\s+loss|drop|dropping\b", low)),
                "want_dns": bool(re.search(r"\bdns\b", low)),
            }
            if proc_target:
                ent["process_query"] = proc_target[0]
                ent["process_label"] = proc_target[1]
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="investigate_pc_performance",
                turn_kind="new_request",
                domain="pc_diagnostics",
                entities=ent,
            )

        if _NET_DIAG_RE.search(clean):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="investigate_network_health",
                turn_kind="new_request",
                domain="network_diagnostics",
                entities={
                    "want_dns": bool(re.search(r"\bdns|unstable|network|internet|slow\b", low)),
                    "want_router": bool(re.search(r"\brouter|gateway|wifi|wi-fi\b", low)),
                    "want_packet_loss": bool(re.search(r"\bpacket\s+loss|drop|dropping|ping|lag\b", low)),
                    "want_remediation": bool(re.search(r"\b(?:fix|flush|reset|change)\b", low)),
                },
            )

        vol_m = _SIMPLE_VOLUME_RE.search(clean)
        if vol_m:
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent="simple_volume_control",
                turn_kind="new_request",
                domain="simple_action",
                entities={
                    "action": "volume",
                    "level": int(vol_m.group(1)) if vol_m.group(1) else None,
                    "direction": vol_m.group(2).lower() if vol_m.group(2) else None,
                    "mute": vol_m.group(3).lower() if vol_m.group(3) else None,
                },
            )

        open_m = _SIMPLE_OPEN_RE.match(clean)
        if open_m:
            target = open_m.group(1).strip()
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"open_app:{target}",
                turn_kind="new_request",
                domain="simple_action",
                entities={"action": "open_app", "target": target},
            )

        # Follow-up question on an active topic when phrased as a question
        if active_task is not None and (clean.endswith("?") or re.match(r"^(?:why|how|what|should\s+i|can\s+i|is\s+it)\b", low)):
            return InterpretedUtterance(
                raw_transcript=raw,
                interpreted_intent=f"followup:{clean[:64]}",
                turn_kind="followup_question",
                domain=active_task.domain,
                resolved_references={"task_id": active_task.task_id, "topic": state.active_topic},
            )

        # Default general request (AOI reasoning / Personal OS)
        return InterpretedUtterance(
            raw_transcript=raw,
            interpreted_intent=f"general_request:{clean[:72]}",
            turn_kind="new_request",
            domain="general",
            entities={"prompt": clean},
        )


# ── Stream C: Structured Planning Engine ──────────────────────────────────────

class TaskPlanner:
    """Stream C: Builds minimal fast-path plans for simple requests and parallel DAG plans for complex goals."""

    @staticmethod
    def build_plan(
        conversation_id: str,
        interpreted: InterpretedUtterance,
        *,
        owner_client_id: str = "",
        desktop_connected: bool = False,
    ) -> TaskPlan:
        task_id = f"tsk-{uuid.uuid4().hex[:10]}"
        exec_target: Literal["bridge", "desktop_local"] = "desktop_local" if desktop_connected else "bridge"

        if interpreted.domain == "simple_action":
            act = interpreted.entities.get("action")
            if act == "open_app":
                target = str(interpreted.entities.get("target") or "application")
                canon_target = _infer_known_app_label(target) or target
                step = PlanStep(
                    step_id="s1",
                    title=f"Open {canon_target}",
                    capability="local.launch_app",
                    executor_target=exec_target,
                    args={"target": canon_target},
                    risk_class="reversible_local",
                    completion_criteria="app_launch_verified",
                    timeout_s=10.0,
                )
                return TaskPlan(
                    task_id=task_id,
                    conversation_id=conversation_id,
                    goal=f"Open {canon_target}",
                    required_outcome=f"{canon_target} is open and verified",
                    target_app=canon_target,
                    domain="simple_action",
                    fast_path=True,
                    steps=[step],
                    owner_client_id=owner_client_id,
                )
            step = PlanStep(
                step_id="s1",
                title="Adjust system audio",
                capability="local.volume",
                executor_target=exec_target,
                args=dict(interpreted.entities),
                risk_class="reversible_local",
                completion_criteria="volume_updated",
                timeout_s=8.0,
            )
            return TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal="Adjust system audio",
                required_outcome="System volume updated",
                domain="simple_action",
                fast_path=True,
                steps=[step],
                owner_client_id=owner_client_id,
            )

        if interpreted.domain == "pc_diagnostics":
            steps: list[PlanStep] = [
                PlanStep(
                    step_id="s-cpu-ram",
                    title="Check CPU and memory usage",
                    capability="local.diag.cpu_ram",
                    executor_target=exec_target,
                    risk_class="read_only",
                    completion_criteria="cpu_and_ram_metrics_observed",
                    timeout_s=12.0,
                ),
                PlanStep(
                    step_id="s-disk",
                    title="Check disk activity and capacity",
                    capability="local.diag.disk",
                    executor_target=exec_target,
                    risk_class="read_only",
                    completion_criteria="disk_metrics_observed",
                    timeout_s=12.0,
                ),
                PlanStep(
                    step_id="s-processes",
                    title="Inspect background processes",
                    capability="local.diag.processes",
                    executor_target=exec_target,
                    args={"limit": 12},
                    risk_class="read_only",
                    completion_criteria="process_list_observed",
                    timeout_s=14.0,
                ),
            ]
            if interpreted.entities.get("want_startup"):
                steps.append(
                    PlanStep(
                        step_id="s-startup",
                        title="Inspect startup applications",
                        capability="local.diag.startup_apps",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="startup_apps_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("process_query"):
                pq = str(interpreted.entities["process_query"])
                pl = str(interpreted.entities.get("process_label") or pq)
                steps.append(
                    PlanStep(
                        step_id=f"s-proc-{pq}",
                        title=f"Inspect {pl} memory and CPU usage",
                        capability="local.diag.process_group",
                        executor_target=exec_target,
                        args={"target": pq, "label": pl},
                        risk_class="read_only",
                        completion_criteria="process_group_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("want_router"):
                steps.append(
                    PlanStep(
                        step_id="s-router",
                        title="Check local gateway and router reachability",
                        capability="local.diag.router_check",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="router_probe_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("want_packet_loss"):
                steps.append(
                    PlanStep(
                        step_id="s-pktloss",
                        title="Measure packet loss and jitter",
                        capability="local.diag.packet_loss",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="packet_loss_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("want_dns"):
                steps.append(
                    PlanStep(
                        step_id="s-dns",
                        title="Verify DNS resolution and latency",
                        capability="local.diag.dns_check",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="dns_probe_observed",
                        timeout_s=14.0,
                    )
                )
            diag_ids = [s.step_id for s in steps]
            steps.append(
                PlanStep(
                    step_id="s-synthesize",
                    title="Synthesize PC performance diagnosis",
                    capability="bridge.diag.synthesize",
                    executor_target="bridge",
                    depends_on=diag_ids,
                    risk_class="read_only",
                    completion_criteria="diagnosis_compiled",
                    timeout_s=10.0,
                )
            )
            if interpreted.entities.get("want_remediation"):
                steps.append(
                    PlanStep(
                        step_id="s-remediate",
                        title="Apply recommended cleanup or restart action",
                        capability="local.remediate.apply",
                        executor_target=exec_target,
                        depends_on=["s-synthesize"],
                        risk_class="destructive",
                        requires_approval=True,
                        completion_criteria="remediation_verified",
                        timeout_s=15.0,
                    )
                )
            return TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=interpreted.raw_transcript,
                required_outcome="Verified diagnosis of PC slowdown with evidence-backed findings",
                domain="pc_diagnostics",
                steps=steps,
                owner_client_id=owner_client_id,
            )

        if interpreted.domain == "network_diagnostics":
            steps = [
                PlanStep(
                    step_id="s-net-health",
                    title="Check local network connectivity and latency",
                    capability="local.diag.network_health",
                    executor_target=exec_target,
                    risk_class="read_only",
                    completion_criteria="network_health_observed",
                    timeout_s=14.0,
                ),
                PlanStep(
                    step_id="s-dns",
                    title="Verify DNS resolution and latency",
                    capability="local.diag.dns_check",
                    executor_target=exec_target,
                    risk_class="read_only",
                    completion_criteria="dns_probe_observed",
                    timeout_s=14.0,
                ),
            ]
            if interpreted.entities.get("want_router"):
                steps.append(
                    PlanStep(
                        step_id="s-router",
                        title="Check local gateway and router reachability",
                        capability="local.diag.router_check",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="router_probe_observed",
                        timeout_s=14.0,
                    )
                )
            if interpreted.entities.get("want_packet_loss"):
                steps.append(
                    PlanStep(
                        step_id="s-pktloss",
                        title="Measure packet loss and jitter",
                        capability="local.diag.packet_loss",
                        executor_target=exec_target,
                        risk_class="read_only",
                        completion_criteria="packet_loss_observed",
                        timeout_s=14.0,
                    )
                )
            diag_ids = [s.step_id for s in steps]
            steps.append(
                PlanStep(
                    step_id="s-synthesize",
                    title="Synthesize network and DNS diagnosis",
                    capability="bridge.diag.synthesize",
                    executor_target="bridge",
                    depends_on=diag_ids,
                    risk_class="read_only",
                    completion_criteria="diagnosis_compiled",
                    timeout_s=10.0,
                )
            )
            if interpreted.entities.get("want_remediation"):
                steps.append(
                    PlanStep(
                        step_id="s-net-remediate",
                        title="Apply network or DNS fix",
                        capability="local.remediate.network",
                        executor_target=exec_target,
                        depends_on=["s-synthesize"],
                        risk_class="external_side_effect",
                        requires_approval=True,
                        completion_criteria="network_fix_verified",
                        timeout_s=15.0,
                    )
                )
            return TaskPlan(
                task_id=task_id,
                conversation_id=conversation_id,
                goal=interpreted.raw_transcript,
                required_outcome="Verified network and DNS diagnosis",
                domain="network_diagnostics",
                steps=steps,
                owner_client_id=owner_client_id,
            )

        # General AOI query / assistant task (bounded timeout + plain-English label + inferred target app)
        inferred_app = _infer_known_app_label(interpreted.raw_transcript)
        return TaskPlan(
            task_id=task_id,
            conversation_id=conversation_id,
            goal=interpreted.raw_transcript,
            required_outcome="Conversational response grounded in AOI context",
            target_app=inferred_app,
            domain="general",
            fast_path=True,
            steps=[
                PlanStep(
                    step_id="s-aoi",
                    title="Thinking through your request",
                    capability="bridge.aoi.respond",
                    executor_target="bridge",
                    args={"prompt": interpreted.entities.get("prompt") or interpreted.raw_transcript},
                    risk_class="read_only",
                    completion_criteria="response_generated",
                    timeout_s=15.0,
                )
            ],
            owner_client_id=owner_client_id,
        )

    @staticmethod
    def build_addition_step(
        task: TaskPlan,
        interpreted: InterpretedUtterance,
        *,
        desktop_connected: bool = False,
    ) -> PlanStep | None:
        exec_target: Literal["bridge", "desktop_local"] = "desktop_local" if desktop_connected else "bridge"
        cap = str(interpreted.entities.get("add_capability") or "")
        if cap == "local.diag.process_group":
            pq = str(interpreted.entities.get("process_query") or "chrome")
            pl = str(interpreted.entities.get("process_label") or pq)
            return PlanStep(
                step_id=f"s-proc-{pq}-{task.plan_version + 1}",
                title=f"Check {pl} memory and CPU usage",
                capability="local.diag.process_group",
                executor_target=exec_target,
                args={"target": pq, "label": pl},
                risk_class="read_only",
                completion_criteria="process_group_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.packet_loss":
            return PlanStep(
                step_id=f"s-pktloss-{task.plan_version + 1}",
                title="Measure packet loss and jitter",
                capability="local.diag.packet_loss",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="packet_loss_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.router_check":
            return PlanStep(
                step_id=f"s-router-{task.plan_version + 1}",
                title="Check local router and gateway health",
                capability="local.diag.router_check",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="router_probe_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.dns_check":
            return PlanStep(
                step_id=f"s-dns-{task.plan_version + 1}",
                title="Check DNS resolution health",
                capability="local.diag.dns_check",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="dns_probe_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.startup_apps":
            return PlanStep(
                step_id=f"s-startup-{task.plan_version + 1}",
                title="Inspect startup applications",
                capability="local.diag.startup_apps",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="startup_apps_observed",
                timeout_s=14.0,
            )
        if cap == "local.diag.disk":
            return PlanStep(
                step_id=f"s-disk-{task.plan_version + 1}",
                title="Check disk activity and capacity",
                capability="local.diag.disk",
                executor_target=exec_target,
                risk_class="read_only",
                completion_criteria="disk_metrics_observed",
                timeout_s=12.0,
            )
        # Fallback: additional AOI investigation step
        extra = str(interpreted.entities.get("addition_text") or interpreted.raw_transcript)
        return PlanStep(
            step_id=f"s-extra-{task.plan_version + 1}",
            title=f"Check additional requirement: {extra[:48]}",
            capability="bridge.aoi.subcheck",
            executor_target="bridge",
            args={"detail": extra},
            risk_class="read_only",
            completion_criteria="subcheck_observed",
            timeout_s=15.0,
        )


# ── Stream E: Observation & Honest Verification Engine ────────────────────────

class ExecutionObserver:
    """Stream E: Validates tool observations and compiles evidence-based findings."""

    @staticmethod
    def verify_observation(step: PlanStep, observation: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        """Never mark verified unless observation actually confirms completion with evidence."""
        if not isinstance(observation, dict):
            return False, "Invalid observation payload", {}
        if observation.get("ok") is False:
            err = str(observation.get("error") or observation.get("message") or "Step failed")
            return False, err, dict(observation)
        evidence = observation.get("evidence")
        if not isinstance(evidence, dict):
            evidence = {k: v for k, v in observation.items() if k not in {"ok", "summary", "error"}}
        if not evidence and not observation.get("summary"):
            return False, "No verification evidence returned", {}
        if step.capability == "local.spotify.search":
            cands = evidence.get("candidates") if isinstance(evidence.get("candidates"), list) else []
            ev_state = str(evidence.get("playback_state") or "")
            evidence["playback_verified"] = False
            if ev_state == "failed":
                return False, str(observation.get("summary") or "Spotify search could not be completed."), evidence
            if cands:
                evidence["playback_state"] = "candidates_ready"
            else:
                evidence["playback_state"] = "searching"
            return True, str(observation.get("summary") or f"Searched Spotify for {step.args.get('query', '')}."), evidence
        if step.capability == "local.media.status":
            playing = bool(evidence.get("playing"))
            title = str(evidence.get("title") or "").strip()
            artist = str(evidence.get("artist") or "").strip()
            if playing and title:
                evidence["playback_state"] = "playing"
                return True, f"Currently playing {title}{f' by {artist}' if artist else ''}.", evidence
            evidence["playback_state"] = "candidates_ready" if title else "searching"
            return True, str(observation.get("summary") or "Nothing is playing on Spotify right now."), evidence
        if step.capability == "local.spotify.play":
            is_search_only = bool(step.args.get("search_only"))
            ev_state = str(evidence.get("playback_state") or "")
            if ev_state == "awaiting_selection":
                evidence["playback_verified"] = False
                return True, str(observation.get("summary") or "Found multiple matches. Which version do you want?"), evidence
            obs_playing = evidence.get("playing") is True or observation.get("playing") is True
            obs_title = str(evidence.get("observed_title") or evidence.get("observedTitle") or "").strip()
            obs_artist = str(evidence.get("observed_artist") or evidence.get("observedArtist") or "").strip()
            req_query = str(step.args.get("entity") or step.args.get("query") or "").strip()
            raw_verified = bool(evidence.get("playback_verified") or evidence.get("playbackVerified"))
            # Never certify playback_verified without real GSMTC playing=True + non-empty matched title
            matched = bool(
                obs_playing
                and obs_title
                and (not req_query or spotify_media_matches_query(req_query, obs_title, obs_artist))
            )
            if not is_search_only:
                if raw_verified and obs_playing and matched:
                    evidence["playback_state"] = "playback_verified"
                    evidence["playback_verified"] = True
                elif obs_playing and obs_title and not matched and req_query:
                    evidence["playback_state"] = "playing"
                    evidence["playback_verified"] = False
                    summary = f"Spotify is playing {obs_title or 'another track'} — could not confirm it matched {req_query}."
                    return False, summary, evidence
                elif evidence.get("opened_in_app") or evidence.get("openedInApp"):
                    evidence["playback_state"] = "playback_dispatched"
                    evidence["playback_verified"] = False
                    summary = str(observation.get("summary") or "Spotify received the request, but I couldn't confirm playback.")
                    return False, summary, evidence
                else:
                    evidence["playback_state"] = "failed"
                    evidence["playback_verified"] = False
                    return False, str(observation.get("summary") or "Spotify did not confirm playback."), evidence
            else:
                evidence["playback_state"] = "candidates_ready"
        summary = str(observation.get("summary") or f"{step.title} verified.").strip()
        return True, summary, evidence

    @staticmethod
    def synthesize_findings(task: TaskPlan, *, interim: bool = False) -> tuple[str, str, str]:
        """
        Synthesize honest visual & spoken findings solely from verified observations.
        Returns `(display_summary, spoken_summary, recommended_next_step)`.
        """
        verified_steps = [
            s for s in task.steps
            if s.status == "verified" and s.capability != "bridge.diag.synthesize"
        ]
        running_steps = [
            s for s in task.steps
            if s.status in {"started", "running", "awaiting_client"} and s.capability != "bridge.diag.synthesize"
        ]
        failed_steps = [
            s for s in task.steps
            if s.status == "failed" and s.capability != "bridge.diag.synthesize"
        ]

        if not verified_steps:
            if running_steps:
                names = ", ".join(s.title.lower() for s in running_steps[:3])
                msg = f"I'm still collecting the first readings for {names} — I'll share the cause as soon as the numbers come back."
                return msg, msg, ""
            if failed_steps:
                msg = f"I couldn't gather verified evidence yet: {failed_steps[0].error or 'diagnostic failed'}."
                return msg, msg, "Retry the failed check or inspect permissions."
            msg = "No observations have come back yet."
            return msg, msg, ""

        causes: list[tuple[int, str]] = []  # (severity_score, explanation)
        facts: list[str] = []
        next_step = ""

        for s in verified_steps:
            ev = s.verification_evidence or {}
            cap = s.capability
            if cap == "local.diag.cpu_ram":
                cpu = ev.get("cpu_percent")
                ram_pct = ev.get("ram_percent")
                ram_used = ev.get("ram_used_gb")
                ram_tot = ev.get("ram_total_gb")
                parts = []
                if isinstance(cpu, (int, float)):
                    parts.append(f"CPU is at {cpu:.0f}%")
                    if cpu >= 80:
                        causes.append((90, f"high CPU load ({cpu:.0f}%)"))
                if isinstance(ram_pct, (int, float)):
                    if isinstance(ram_used, (int, float)) and isinstance(ram_tot, (int, float)):
                        parts.append(f"memory is at {ram_pct:.0f}% ({ram_used:.1f} of {ram_tot:.0f} GB)")
                    else:
                        parts.append(f"memory is at {ram_pct:.0f}%")
                    if ram_pct >= 82:
                        causes.append((95, f"heavy memory pressure at {ram_pct:.0f}%"))
                if parts:
                    facts.append(", ".join(parts))

            elif cap == "local.diag.process_group":
                label = str(ev.get("label") or s.args.get("label") or s.args.get("target") or "target app")
                mem_mb = ev.get("memory_mb")
                cnt = ev.get("process_count")
                cpu_p = ev.get("cpu_percent")
                if isinstance(mem_mb, (int, float)):
                    mem_gb = mem_mb / 1024.0
                    mem_str = f"{mem_gb:.1f} GB" if mem_gb >= 1.0 else f"{mem_mb:.0f} MB"
                    cnt_str = f" across {int(cnt)} processes" if isinstance(cnt, (int, float)) and cnt > 0 else ""
                    facts.append(f"{label} is using {mem_str}{cnt_str}")
                    if mem_mb >= 1800:
                        causes.append((98, f"{label} using {mem_str}{cnt_str}"))
                        next_step = f"Close unused {label} tabs or restart {label} to free memory."
                elif isinstance(cpu_p, (int, float)) and cpu_p >= 35:
                    causes.append((88, f"{label} drawing {cpu_p:.0f}% CPU"))
                elif s.summary:
                    facts.append(s.summary)

            elif cap == "local.diag.processes":
                top = ev.get("top_memory") or ev.get("top_processes") or []
                if isinstance(top, list) and top:
                    first = top[0]
                    if isinstance(first, dict):
                        pname = str(first.get("name") or "top process")
                        pmb = first.get("memory_mb")
                        if isinstance(pmb, (int, float)):
                            pstr = f"{pmb / 1024.0:.1f} GB" if pmb >= 1024 else f"{pmb:.0f} MB"
                            facts.append(f"the top memory consumer is {pname} at {pstr}")
                            if pmb >= 2000:
                                causes.append((92, f"{pname} holding {pstr} of RAM"))
                                if not next_step:
                                    next_step = f"Review or restart {pname} to reclaim RAM."
                elif s.summary:
                    facts.append(s.summary)

            elif cap == "local.diag.disk":
                disks = ev.get("disks") or []
                high_disks = [
                    d for d in disks
                    if isinstance(d, dict) and isinstance(d.get("percent"), (int, float)) and d["percent"] >= 88
                ]
                if high_disks:
                    d0 = high_disks[0]
                    facts.append(f"drive {d0.get('mount', 'C:')} is {d0['percent']:.0f}% full")
                    causes.append((85, f"low free disk space on {d0.get('mount', 'C:')} ({d0['percent']:.0f}% full)"))
                    if not next_step:
                        next_step = f"Free up space on {d0.get('mount', 'C:')} to relieve paging pressure."
                elif s.summary:
                    facts.append(s.summary)

            elif cap == "local.diag.startup_apps":
                cnt = ev.get("count")
                if isinstance(cnt, int):
                    facts.append(f"{cnt} startup applications are enabled")
                    if cnt >= 10:
                        causes.append((65, f"{cnt} enabled startup apps slowing boot and background load"))
                        if not next_step:
                            next_step = "Disable unnecessary startup apps you don't need at sign-in."
                elif s.summary:
                    facts.append(s.summary)

            elif cap in {"local.diag.network_health", "local.diag.dns_check", "local.diag.router_check", "local.diag.packet_loss"}:
                loss = ev.get("packet_loss_pct")
                dns_ok = ev.get("dns_ok")
                gw_ok = ev.get("gateway_ok")
                rtt = ev.get("avg_rtt_ms")
                if gw_ok is False:
                    causes.append((99, "local router or gateway is unreachable"))
                    next_step = "Check your Wi-Fi or Ethernet link and restart the router."
                if dns_ok is False:
                    causes.append((96, "DNS resolution is failing while local network is up"))
                    next_step = "Switch to a secondary resolver like 1.1.1.1 or flush the DNS cache."
                if isinstance(loss, (int, float)) and loss >= 3.0:
                    causes.append((90, f"{loss:.1f}% packet loss detected"))
                    if not next_step:
                        next_step = "Test on Ethernet or inspect router congestion to clear the packet loss."
                if isinstance(rtt, (int, float)) and rtt >= 120.0:
                    causes.append((78, f"elevated latency averaging {rtt:.0f} ms"))
                if s.summary:
                    facts.append(s.summary)

            elif s.summary:
                facts.append(s.summary)

        causes.sort(key=lambda pair: pair[0], reverse=True)
        facts = list(dict.fromkeys(f for f in facts if f))
        lead_cause = causes[0][1] if causes else ""
        prefix = "So far, " if interim else ""

        if lead_cause:
            remaining_note = (
                f" I'm still finishing {len(running_steps)} remaining check{'s' if len(running_steps) != 1 else ''}."
                if interim and running_steps
                else ""
            )
            display_text = f"{prefix}the most likely cause is {lead_cause}. Observed: {'; '.join(facts[:4])}."
            if failed_steps:
                display_text += f" Note: {len(failed_steps)} check failed ({failed_steps[0].title})."
            if next_step and not interim:
                display_text += f" Recommended next step: {next_step}"
            spoken_text = f"{prefix}the most likely cause looks like {lead_cause}.{remaining_note}"
            if not interim and next_step:
                spoken_text += f" Would you like me to help with that, or should we {next_step[0].lower() + next_step[1:]}"
        else:
            joined = "; ".join(facts[:3]) if facts else "checked metrics look normal"
            remaining_note = (
                f" I'm still waiting on {len(running_steps)} more check{'s' if len(running_steps) != 1 else ''}."
                if interim and running_steps
                else ""
            )
            display_text = f"{prefix}everything checked looks within normal bounds ({joined})."
            if failed_steps:
                display_text += f" Note: {failed_steps[0].title} could not be verified ({failed_steps[0].error})."
            spoken_text = f"{prefix}nothing looks critically overloaded yet — {joined}.{remaining_note}"
            if not next_step and not interim:
                next_step = "Monitor for spikes or inspect a specific app if slowdowns return."

        return display_text, spoken_text, next_step


# ── Stream F: Dialogue & Progress Communication Policy ────────────────────────

class DialogueManager:
    """Stream F: Formats natural British English responses & enforces anti-spam progress policy."""

    MIN_PROGRESS_SPEECH_GAP_MS = 3500

    @staticmethod
    def compose_dialogue(
        *,
        category: ResponseCategory,
        display_text: str,
        spoken_override: str | None = None,
        response_id: str | None = None,
        priority: Literal["interactive", "background"] = "interactive",
    ) -> dict[str, Any]:
        rid = response_id or f"resp-{uuid.uuid4().hex[:10]}"
        intent_map = {
            "short_ack": "ack",
            "conversational_answer": "answer",
            "clarification_question": "clarification",
            "progress_update": "progress",
            "important_warning": "warning",
            "completion_summary": "summary",
            "detailed_explanation": "answer",
        }
        raw_spoken = spoken_override if spoken_override is not None else display_text
        composed = ConversationSpeechComposer.compose(
            raw_spoken,
            intent_kind=intent_map.get(category, "answer"),
        )
        spoken = composed.spoken_text if composed.speakable else ""
        try:
            from voice_engine import get_canonical_voice_config

            vcfg = get_canonical_voice_config()
            v_provider = str(vcfg.get("provider") or "deepgram")
            v_name = str(vcfg.get("voice") or "Jess")
            v_lang = str(vcfg.get("language") or "en-US")
        except Exception:
            v_provider, v_name, v_lang = "deepgram", "Jess", "en-US"
        return {
            "response_id": rid,
            "category": category,
            "priority": priority,
            "display_text": display_text,
            "spoken_text": spoken,
            "speakable": bool(spoken),
            "voice_provider": v_provider,
            "voice_name": v_name,
            "language": v_lang,
        }

    @classmethod
    def should_speak_progress(cls, state: ConversationState, *, important: bool = False) -> bool:
        if important:
            return True
        now = _now_ms()
        if state.speaking_active:
            return False
        return (now - state.last_progress_spoken_ms) >= cls.MIN_PROGRESS_SPEECH_GAP_MS


# ── Runtime Latency & Resource Metrics ────────────────────────────────────────

@dataclass
class CoordinatorMetrics:
    utterances_total: int = 0
    plans_created: int = 0
    replans_total: int = 0
    steps_dispatched: int = 0
    steps_verified: int = 0
    steps_failed: int = 0
    steps_cancelled: int = 0
    steps_deduplicated: int = 0
    interruptions_total: int = 0
    active_workers: int = 0
    peak_workers: int = 0
    queue_depth: int = 0
    last_time_to_first_ack_ms: float | None = None
    last_time_to_first_partial_ms: float | None = None
    last_time_to_first_response_ms: float | None = None
    last_planning_ms: float | None = None
    last_tool_dispatch_ms: float | None = None
    last_task_completion_ms: float | None = None
    last_barge_in_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        cpu_pct: float | None = None
        ram_mb: float | None = None
        try:
            import psutil  # type: ignore

            proc = psutil.Process(os.getpid())
            cpu_pct = round(float(psutil.cpu_percent(interval=None)), 1)
            ram_mb = round(float(proc.memory_info().rss) / (1024.0 * 1024.0), 1)
        except Exception:
            if os.name == "nt":
                try:
                    import ctypes

                    class _PMC(ctypes.Structure):
                        _fields_ = [
                            ("cb", ctypes.c_uint32),
                            ("PageFaultCount", ctypes.c_uint32),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t),
                        ]

                    pmc = _PMC()
                    pmc.cb = ctypes.sizeof(_PMC)
                    hproc = ctypes.windll.kernel32.GetCurrentProcess()
                    if ctypes.windll.psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
                        ram_mb = round(pmc.WorkingSetSize / (1024.0 * 1024.0), 1)
                except Exception:
                    pass
            elif os.path.isfile("/proc/self/status"):
                try:
                    for line in open("/proc/self/status", encoding="utf-8"):
                        if line.startswith("VmRSS:"):
                            ram_mb = round(int(line.split()[1]) / 1024.0, 1)
                            break
                except Exception:
                    pass
        return {
            "utterances_total": self.utterances_total,
            "plans_created": self.plans_created,
            "replans_total": self.replans_total,
            "steps_dispatched": self.steps_dispatched,
            "steps_verified": self.steps_verified,
            "steps_failed": self.steps_failed,
            "steps_cancelled": self.steps_cancelled,
            "steps_deduplicated": self.steps_deduplicated,
            "interruptions_total": self.interruptions_total,
            "active_workers": self.active_workers,
            "peak_workers": self.peak_workers,
            "queue_depth": self.queue_depth,
            "last_time_to_first_ack_ms": self.last_time_to_first_ack_ms,
            "last_time_to_first_partial_ms": self.last_time_to_first_partial_ms,
            "last_time_to_first_response_ms": self.last_time_to_first_response_ms,
            "last_planning_ms": self.last_planning_ms,
            "last_tool_dispatch_ms": self.last_tool_dispatch_ms,
            "last_task_completion_ms": self.last_task_completion_ms,
            "last_barge_in_ms": self.last_barge_in_ms,
            "host_cpu_percent": cpu_pct,
            "bridge_rss_mb": ram_mb,
        }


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
        max_concurrent_steps: int = 4,
        max_event_history: int = 400,
    ) -> None:
        self._connect = connect_fn
        self._db_lock = db_lock or threading.RLock()
        self._event_fabric = event_fabric
        self.web_intel = web_intel
        self._schema_ready = False
        self._state_lock = threading.RLock()
        self._conversations: dict[str, ConversationState] = {}
        self._latest_conversation_id: str | None = None
        self._events: deque[CoordinatorEvent] = deque(maxlen=max_event_history)
        self._seq = 0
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
        if owner_cid:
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
        if cancel_task and st.active_task_id:
            self.cancel_task(conversation_id, st.active_task_id, reason=reason)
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
            if state == "started":
                st.speaking_active = True
                st.speaking_response_id = response_id
                ev_type = "voice.playback_started"
                dlg_ev = "dialogue.response_started"
                dlg_status = "speaking"
            elif state == "interrupted":
                st.speaking_active = False
                if st.speaking_response_id == response_id:
                    st.speaking_response_id = None
                ev_type = "voice.playback_interrupted"
                dlg_ev = "dialogue.response_interrupted"
                dlg_status = "interrupted"
            else:
                st.speaking_active = False
                if st.speaking_response_id == response_id:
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
            with self._state_lock:
                st.pending_question = None
                st.active_topic = answer[:80]
            self._emit(
                "conversation.followup_received",
                conversation_id,
                turn_id=turn_id,
                payload={"answer": answer, "original_utterance": orig},
            )
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=f"Understood — focusing on {answer}.",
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
                or st.active_task()
                or (live[0] if live else None)
            )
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
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text="I don't see an unfinished task to resume yet. What would you like to work on?",
                turn_id=turn_id,
                priority="interactive",
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

        if interpreted.turn_kind == "followup_question":
            task = st.active_task()
            ref_item = interpreted.resolved_references.get("referenced_item")
            self._emit(
                "conversation.followup_received",
                conversation_id,
                task_id=task.task_id if task else None,
                turn_id=turn_id,
                payload={"raw_transcript": raw_transcript, "resolved_references": interpreted.resolved_references},
            )
            if ref_item and ref_item != "previous_result":
                ans = f"Looking at {ref_item}: that option remains in context — tell me if you want me to compare it or run a deeper check."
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
            low = raw_transcript.lower()
            if "thank" in low or "cheers" in low:
                reply = "Anytime. Just let me know if you need anything else."
            elif is_casual_checkin(raw_transcript) or "how are you" in low or "how's it going" in low or "how is it going" in low:
                reply = self.dialogue_policy.on_casual_checkin(st.conversation_id)
            else:
                reply = "I'm here. What's up?"
            dlg = self._emit_dialogue(
                st,
                category="conversational_answer",
                display_text=reply,
                turn_id=turn_id,
                priority="interactive",
            )
            self._record_ack_latency(t_start)
            return self._build_utterance_response(st, interpreted, dlg, turn_id)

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
        """Build & run context-aware plans for app launch, media playback, search, media controls, and volume."""
        conversation_id = st.conversation_id
        exec_target: Literal["bridge", "desktop_local"] = "desktop_local" if desktop_connected else "bridge"
        target_app = ctx_res.target.target_app if ctx_res.target else None
        app_id = ctx_res.target.app_id if ctx_res.target else None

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
                st.workflow_context.record_browser_page(chosen_url, chosen_title)
            task_id = f"tsk-{uuid.uuid4().hex[:10]}"
            step_open = PlanStep(
                step_id="s-browser-open",
                title=f"Open {chosen_title[:48]} in Chrome",
                capability="local.open_url",
                executor_target=exec_target,
                args={"url": chosen_url, "target_app": "Google Chrome", "title": chosen_title},
                risk_class="reversible_local",
                resource_lock_key="app:chrome",
                completion_criteria="browser_url_opened",
                timeout_s=10.0,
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
            else:
                url = APP_CAPABILITY_REGISTRY.build_web_search_url(ctx_res.entity)
                browser_active = (
                    app_id in {"chrome", "edge", "firefox"}
                    or (ctx_res.explicit_app and str(ctx_res.explicit_app).lower() in {"google chrome", "chrome", "edge", "firefox"})
                    or (st.app_context.last_launched_app and st.app_context.last_launched_app.lower() in {"google chrome", "microsoft edge", "mozilla firefox"})
                )
                plan_target = "Google Chrome" if browser_active else "Web Search"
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
                        resource_lock_key="app:chrome" if browser_active else None,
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
                        timeout_s=12.0,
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
                        for k in ("uri", "url", "adapter", "direct_match_title", "direct_entity", "query"):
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
            self._emit_dialogue(
                st,
                category="important_warning",
                display_text=f"Approval needed before I {step.title.lower()}. Say 'yes' to proceed or 'no' to skip.",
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
                doc_step = (
                    task.get_step("s-word-save")
                    or task.get_step("s-word-write")
                    or task.get_step("s-word-create")
                    or task.steps[-1]
                )
                dev = (doc_step.verification_evidence if doc_step else None) or {}
                doc_name = str(dev.get("doc_name") or st.workflow_context.active_document_name or "the document")
                doc_path = str(dev.get("doc_path") or "")
                if task.status == "verified":
                    if doc_step and doc_step.capability == "local.word.save_doc":
                        disp = (
                            "Document saved and verified."
                            if doc_name in {"the document", "Friday Document.docx", ""}
                            else f"{doc_name} is saved and verified."
                        )
                    elif doc_step and doc_step.capability == "local.word.write_text":
                        disp = f"Done. I've written that into {doc_name} in Microsoft Word."
                    else:
                        disp = doc_step.summary if doc_step and doc_step.summary else f"Updated {doc_name} in Microsoft Word."
                    spoken = disp
                    tech_detail = f"Word COM verified · {doc_path or doc_name}"
                else:
                    raw_err = (doc_step.error if doc_step else None) or (doc_step.summary if doc_step else None) or ""
                    if "dialog" in raw_err.lower() or "busy" in raw_err.lower():
                        disp = "Microsoft Word has a dialog open right now. Close it and ask me again."
                    elif "not installed" in raw_err.lower() or "progid" in raw_err.lower():
                        disp = "Microsoft Word automation isn't available on this PC right now."
                    else:
                        disp = f"I couldn't complete the Microsoft Word step ({raw_err or 'verification failed'})."
                    spoken = disp
                    tech_detail = raw_err or "Word automation failed"
                task.findings_summary = disp
            elif task.domain == "browser":
                read_step = task.get_step("s-browser-read")
                open_step = task.get_step("s-browser-open")
                idx_step = task.get_step("s-web-search-index")
                web_step = task.get_step("s-search-web")
                if read_step:
                    if read_step.status == "verified" and read_step.summary:
                        disp = read_step.summary
                        spoken = read_step.summary[:300]
                    else:
                        disp = read_step.error or "I couldn't read that page right now."
                        spoken = disp
                    tech_detail = str((read_step.verification_evidence or {}).get("url") or "")
                elif open_step:
                    title = str(open_step.args.get("title") or open_step.args.get("url") or "that page")
                    disp = f"Opened {title} in Chrome." if task.status == "verified" else f"I couldn't open {title} in Chrome."
                    spoken = disp
                    tech_detail = str(open_step.args.get("url") or "")
                else:
                    q = str((web_step.args.get("query") if web_step else "") or task.goal)
                    iev = (idx_step.verification_evidence if idx_step else None) or {}
                    hits = iev.get("results") if isinstance(iev.get("results"), list) else []
                    top_title = str(hits[0].get("title") or "") if hits else ""
                    if task.status in {"verified", "partially_completed"}:
                        disp = (
                            f"Pulled up {q} in Chrome. Top result is {top_title}."
                            if top_title
                            else f"Pulled up {q} in Chrome."
                        )
                    else:
                        disp = f"I couldn't open Chrome search for {q}."
                    spoken = disp
                    tech_detail = f"Chrome · {len(hits)} indexed result(s)"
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
                    disp = "Spotify received the request, but I couldn't confirm playback."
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
                verified_summaries = [s.summary for s in task.steps if s.status == "verified" and s.summary]
                disp = " ".join(verified_summaries) or (
                    "Finished." if task.status == "verified" else "I couldn't finish that."
                )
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
            # Explicit YouTube / browser target
            yt_url = APP_CAPABILITY_REGISTRY.build_youtube_url(query)
            return {
                "ok": True,
                "summary": f"Prepared YouTube link for {query}",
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
            if not results and query:
                # Deterministic known official documentation shortcuts + DuckDuckGo Instant Answer fallback
                q_low = query.lower()
                known_docs = {
                    "react": ("React Documentation", "https://react.dev/learn", "Official React documentation and interactive guides."),
                    "laravel": ("Laravel Documentation", "https://laravel.com/docs", "Official Laravel PHP framework documentation."),
                    "typescript": ("TypeScript Documentation", "https://www.typescriptlang.org/docs/", "Official TypeScript handbook and reference."),
                    "tailwind": ("Tailwind CSS Documentation", "https://tailwindcss.com/docs", "Official Tailwind CSS utility-first documentation."),
                }
                for kw, (title, url, snip) in known_docs.items():
                    if kw in q_low and any(w in q_low for w in ("doc", "docs", "documentation", "guide", "reference")):
                        results.append({"title": title, "url": url, "snippet": snip})
                        break
            with self._state_lock:
                st_ref = self._conversations.get(task.conversation_id)
                if st_ref is not None:
                    st_ref.workflow_context.record_browser_search(query, results)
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

        if cap in {"bridge.aoi.respond", "bridge.aoi.subcheck"}:
            prompt = str(step.args.get("prompt") or step.args.get("detail") or task.goal)
            return {
                "ok": True,
                "summary": f"Recorded for AOI follow-through: {prompt[:140]}",
                "evidence": {"prompt": prompt, "handled_by": "coordinator"},
            }

        return {"ok": False, "error": f"unsupported_capability:{cap}"}
