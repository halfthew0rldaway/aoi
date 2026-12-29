"""Authoritative data models, lifecycle enums, and telemetry metrics for Friday ConversationCoordinator.

Extracted from `conversation_coordinator.py` so data contracts can be imported and tested
without pulling in execution, playback, or SQLite orchestration dependencies.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal

from app_context import (
    APP_CAPABILITY_REGISTRY,
    ApplicationContext,
    EntityContext,
    WorkflowContext,
)
from device_routing import DeviceRecord, ExecutionTargetDecision
from slot_filling import ConversationSlotState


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

ExecutionState = Literal[
    "REQUESTED",
    "ACCEPTED",
    "DISPATCHED",
    "RUNNING",
    "VERIFYING",
    "VERIFIED",
    "UNCONFIRMED",
    "FAILED",
    "CANCELLED",
    "TIMED_OUT",
]


def step_status_to_execution_state(
    status: str,
    evidence: dict[str, Any] | None = None,
    error: str | None = None,
) -> ExecutionState:
    """Map internal coordinator step status + evidence onto the standardized 10-state execution model."""
    ev = evidence or {}
    explicit = str(ev.get("execution_state") or "").upper()
    if explicit in {
        "REQUESTED",
        "ACCEPTED",
        "DISPATCHED",
        "RUNNING",
        "VERIFYING",
        "VERIFIED",
        "UNCONFIRMED",
        "FAILED",
        "CANCELLED",
        "TIMED_OUT",
    }:
        return explicit  # type: ignore[return-value]
    if status == "planned":
        return "ACCEPTED"
    if status == "awaiting_client":
        return "DISPATCHED"
    if status in {"started", "running"}:
        return "RUNNING"
    if status == "awaiting_approval":
        return "REQUESTED"
    if status == "verified":
        return "VERIFIED"
    if status in {"cancelled", "superseded"}:
        return "CANCELLED"
    if error and "timed out" in error.lower():
        return "TIMED_OUT"
    if str(ev.get("playback_state") or "") in {"playback_dispatched", "playing"} and not ev.get("playback_verified"):
        return "UNCONFIRMED"
    return "FAILED"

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

    def task_lifecycle(self) -> dict[str, Any]:
        """Rich, truthful task lifecycle summary separating user input, app wait, confirmation, and resumability."""
        step_statuses = [s.status for s in self.steps]
        verified_cnt = sum(1 for st in step_statuses if st == "verified")
        unfinished_cnt = sum(1 for st in step_statuses if st not in {"verified", "superseded"})
        awaiting_sel = any(
            isinstance(s.verification_evidence, dict)
            and s.verification_evidence.get("playback_state") == "awaiting_selection"
            for s in self.steps
        )
        timed_out = any(s.error == "timed_out_waiting_for_device" for s in self.steps)
        has_approval = self.status == "awaiting_approval" or any(st == "awaiting_approval" for st in step_statuses)
        has_client_wait = any(st == "awaiting_client" for st in step_statuses)
        resumable = bool(
            (self.status in {"partially_completed", "cancelled", "failed", "blocked"} and unfinished_cnt > 0 and self.domain != "general")
            or timed_out
        )
        if self.status == "verified":
            state, reason = "COMPLETED", ""
        elif awaiting_sel:
            state, reason = "WAITING_FOR_USER", "Waiting for you to pick one of the matches."
        elif has_approval:
            state, reason = "WAITING_FOR_CONFIRMATION", "Waiting for your confirmation before continuing."
        elif timed_out:
            state, reason = "EXPIRED", f"{self.target_app or 'The app'} didn't respond in time — say continue to retry."
        elif self.status == "partially_completed":
            state, reason = ("RESUMABLE" if resumable else "PARTIALLY_COMPLETED"), f"{verified_cnt} of {len(self.steps)} step(s) finished."
        elif self.status == "cancelled":
            state, reason = ("RESUMABLE" if (resumable and verified_cnt > 0) else "CANCELLED"), "Stopped before finishing."
        elif self.status == "failed":
            state, reason = "NEEDS_ATTENTION", self.findings_summary or "Step failed."
        elif self.status == "blocked":
            state, reason = "NEEDS_ATTENTION", "Blocked on a prerequisite or unavailable device."
        elif has_client_wait:
            state, reason = "WAITING_FOR_APPLICATION", f"Waiting on {self.target_app or 'the desktop app'}."
        elif any(st in {"started", "running"} for st in step_statuses):
            state, reason = "RUNNING", ""
        else:
            state, reason = "QUEUED", ""
        return {
            "state": state,
            "resumable": resumable,
            "waiting_reason": reason,
            "verified_steps": verified_cnt,
            "total_steps": len(self.steps),
        }

    def to_dict(self) -> dict[str, Any]:
        lc_detail = self.task_lifecycle()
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
            "task_lifecycle": lc_detail["state"],
            "resumable": lc_detail["resumable"],
            "waiting_reason": lc_detail["waiting_reason"],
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
    last_chosen_option: str = ""
    last_repeatable_utterance: str = ""
    last_repeatable_risk: str = "read_only"
    pending_reminder_draft: dict[str, Any] | None = None
    session_notes: list[dict[str, Any]] = field(default_factory=list)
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


