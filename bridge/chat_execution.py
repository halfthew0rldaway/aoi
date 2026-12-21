"""Bounded model-call, output-token, and time accounting for one chat turn."""

from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TurnLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_model_calls: int = Field(default=5, ge=1, le=8)
    max_output_tokens: int = Field(default=8192, ge=256, le=12288)
    max_seconds: int = Field(default=180, ge=15, le=240)


class ExecutionBudget:
    """Reserve shared turn resources and aggregate only provider-reported usage."""

    def __init__(self, limits: TurnLimits, started_at: float | None = None) -> None:
        self.limits = limits
        self.started_at = time.monotonic() if started_at is None else float(started_at)
        self._calls_reserved = 0
        self._output_tokens_used = 0
        self._output_tokens_reserved = 0
        self._request_sequence = 0
        self._current_request_id: str | None = None
        self._pending_output_by_request: dict[str, tuple[str, int]] = {}
        self._output_limit_unenforced_adapters: set[str] = set()
        self._usage_rows: list[dict[str, Any]] = []
        self._composition_counters = {
            "message_chars": 0,
            "tool_result_chars": 0,
            "repeated_source_count": 0,
        }
        self._last_progress_signature: str | None = None
        self._consecutive_no_progress = 0
        self._consecutive_errors = 0
        self._resource_denied = False

    @property
    def calls_used(self) -> int:
        return self._calls_reserved

    @property
    def usage_rows(self) -> list[dict[str, Any]]:
        return list(self._usage_rows)

    @property
    def current_request_id(self) -> str | None:
        return self._current_request_id

    def reserve_call(self, phase: Literal["tool", "synthesis"]) -> bool:
        if phase not in {"tool", "synthesis"}:
            raise ValueError("phase must be 'tool' or 'synthesis'")
        if self.refusal_reason(phase) is not None:
            return False
        self._calls_reserved += 1
        self.new_request_id()
        return True

    def refusal_reason(self, phase: Literal["tool", "synthesis"]) -> str | None:
        """Say why a call cannot be reserved, so the caller never has to guess.

        Every refusal used to surface as "model-call limit reached", which was wrong for
        time, token, error and resource stops, and it blamed whichever tier happened to
        ask next rather than the one that actually ran out.
        """
        if phase not in {"tool", "synthesis"}:
            raise ValueError("phase must be 'tool' or 'synthesis'")
        if self.remaining_seconds() <= 0:
            return "the turn ran out of time"
        if self.remaining_output_tokens() <= 0:
            return "the turn ran out of output budget"
        if self._resource_denied:
            return "the host denied resources for this turn"
        if self._consecutive_errors >= 2:
            return "the provider failed twice in a row"
        calls_left = self.limits.max_model_calls - self._calls_reserved
        if calls_left <= 0:
            return "all model calls for this turn were used"
        if phase == "tool" and calls_left <= 1:
            return "only the final answer call remained"
        return None

    def new_request_id(self) -> str:
        self._request_sequence += 1
        self._current_request_id = f"request-{self._request_sequence}"
        return self._current_request_id

    def remaining_output_tokens(self) -> int:
        return max(
            0,
            self.limits.max_output_tokens - self._output_tokens_used - self._output_tokens_reserved,
        )

    def reserve_output_tokens(
        self,
        model: str,
        preferred_limit: int | None = None,
        *,
        request_id: str | None = None,
    ) -> int:
        """Allocate a per-call slice so unreported usage cannot multiply the turn ceiling."""
        remaining = self.remaining_output_tokens()
        calls_left_including_current = max(1, self.limits.max_model_calls - self._calls_reserved + 1)
        allowance = math.ceil(remaining / calls_left_including_current) if remaining else 0
        if preferred_limit is not None:
            allowance = min(allowance, max(0, int(preferred_limit)))
        if allowance <= 0:
            return 0
        clean_model = str(model or "unknown")
        bound_request_id = request_id or self._current_request_id or self.new_request_id()
        self._current_request_id = bound_request_id
        self._pending_output_by_request[bound_request_id] = (clean_model, allowance)
        self._output_tokens_reserved += allowance
        return allowance

    def remaining_seconds(self) -> float:
        return max(0.0, float(self.limits.max_seconds) - (time.monotonic() - self.started_at))

    def should_continue(
        self,
        *,
        task_complete: bool,
        unresolved: bool,
        evidence_gap: bool,
        progress_signature: str | None,
        error: bool,
        resource_denied: bool = False,
    ) -> bool:
        if resource_denied:
            self._resource_denied = True
        if (
            task_complete
            or resource_denied
            or self._resource_denied
            or self.remaining_seconds() <= 0
            or self.remaining_output_tokens() <= 0
            or self._calls_reserved >= self.limits.max_model_calls
        ):
            return False

        if error:
            self._consecutive_errors += 1
            self._consecutive_no_progress = 0
            return self._consecutive_errors < 2

        self._consecutive_errors = 0
        if not (unresolved or evidence_gap):
            return False
        signature = str(progress_signature or "").strip()
        if signature and signature != self._last_progress_signature:
            self._last_progress_signature = signature
            self._consecutive_no_progress = 0
            return True

        self._consecutive_no_progress += 1
        return self._consecutive_no_progress < 2

    def observe_usage(
        self,
        model: str,
        usage: dict[str, Any],
        *,
        request_id: str | None = None,
    ) -> None:
        if not isinstance(usage, dict):
            return
        numeric: dict[str, int] = {}
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "cached_tokens",
            "uncached_prompt_tokens",
            "reasoning_tokens",
        ):
            value = usage.get(key)
            try:
                parsed = int(value) if value is not None else None
            except (TypeError, ValueError, OverflowError):
                parsed = None
            if parsed is not None and parsed >= 0:
                numeric[key] = parsed

        if "reasoning_tokens" not in numeric:
            c_details = usage.get("completion_tokens_details")
            if isinstance(c_details, dict):
                try:
                    rt = int(c_details.get("reasoning_tokens"))
                except (TypeError, ValueError, OverflowError):
                    rt = -1
                if rt >= 0:
                    numeric["reasoning_tokens"] = rt

        if "total_tokens" not in numeric and {"prompt_tokens", "completion_tokens"} <= numeric.keys():
            numeric["total_tokens"] = numeric["prompt_tokens"] + numeric["completion_tokens"]
        if "cached_tokens" not in numeric:
            details = usage.get("prompt_tokens_details")
            if isinstance(details, dict):
                try:
                    cached = int(details.get("cached_tokens"))
                except (TypeError, ValueError, OverflowError):
                    cached = -1
                if cached >= 0:
                    numeric["cached_tokens"] = cached
        if "uncached_prompt_tokens" not in numeric and {
            "prompt_tokens",
            "cached_tokens",
        } <= numeric.keys():
            numeric["uncached_prompt_tokens"] = max(
                0,
                numeric["prompt_tokens"] - numeric["cached_tokens"],
            )
        if "completion_tokens" in numeric:
            self._output_tokens_used += numeric["completion_tokens"]
            self._release_output_reservation(
                request_id or self._current_request_id,
                str(model or "unknown"),
            )
        if not numeric:
            return

        row: dict[str, Any] = {"model": str(model or "unknown")}
        for key in ("phase", "status", "call_kind", "provider"):
            value = usage.get(key)
            if isinstance(value, str) and value:
                row[key] = value[:80]
        row.update(numeric)
        self._usage_rows.append(row)

    def _release_output_reservation(self, request_id: str | None, model: str) -> None:
        normalized_request_id = str(request_id or "")
        pending = self._pending_output_by_request.get(normalized_request_id)
        if not pending or (not request_id and pending[0] != model):
            return
        self._pending_output_by_request.pop(normalized_request_id)
        self._output_tokens_reserved = max(0, self._output_tokens_reserved - pending[1])

    def note_output_limit_unenforced(self, adapter: str) -> None:
        clean = str(adapter or "unknown")[:80]
        self._output_limit_unenforced_adapters.add(clean)

    def set_composition_counters(self, counters: dict[str, Any]) -> None:
        for key in self._composition_counters:
            try:
                value = int(counters.get(key, 0))
            except (TypeError, ValueError, OverflowError):
                value = 0
            self._composition_counters[key] = max(0, value)

    def usage_report(self) -> dict[str, Any]:
        report: dict[str, Any] = {
            "model_calls": self._calls_reserved,
            "max_model_calls": self.limits.max_model_calls,
            "max_output_tokens": self.limits.max_output_tokens,
            "output_tokens_remaining": self.remaining_output_tokens(),
            "max_seconds": self.limits.max_seconds,
            "seconds_remaining": round(self.remaining_seconds(), 3),
            "per_round": self.usage_rows,
            "cost_usd": None,
            "cost_status": "unavailable",
            "model_rounds": sum(
                1
                for row in self._usage_rows
                if row.get("call_kind") not in {"nested_tool", "attachment_vision"}
            ),
            "output_token_limit_enforced": not bool(self._output_limit_unenforced_adapters),
            "output_token_limit_unenforced_adapters": sorted(self._output_limit_unenforced_adapters),
            **self._composition_counters,
        }
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "cached_tokens",
            "uncached_prompt_tokens",
            "reasoning_tokens",
        ):
            values = [row[key] for row in self._usage_rows if key in row]
            if values:
                report[key] = sum(values)
        report["usage_source"] = "provider_reported" if self._usage_rows else "unavailable"
        if any("completion_tokens" in row for row in self._usage_rows):
            report["output_tokens_used"] = sum(
                row["completion_tokens"] for row in self._usage_rows if "completion_tokens" in row
            )
        return report


async def iter_with_deadline(iterator: Any, budget: ExecutionBudget):
    """Yield stream items only while the turn's absolute monotonic deadline remains."""
    while True:
        remaining = budget.remaining_seconds()
        if remaining <= 0:
            raise asyncio.TimeoutError("chat execution deadline reached")
        try:
            item = await asyncio.wait_for(iterator.__anext__(), timeout=remaining)
        except StopAsyncIteration:
            return
        yield item


@dataclass(frozen=True)
class ToolPolicy:
    """Replay and retry rules for one tool call type."""

    cache_success: bool
    retry_transient_once: bool
    poll: bool
    refresh_argument: str | None
    mutation: bool
    idempotent: bool


_CACHEABLE_READ_TOOLS = frozenset(
    {
        "web_search",
        "fetch_webpage",
        "research_grounded",
        "load_research_source",
        "check_commute_weather",
        "get_campus_schedule",
        "check_all_devices_health",
    }
)
_MUTATION_TOOLS = frozenset({"run_deep_research", "digest_url"})


def tool_policy_for(tool_name: str, arguments: dict[str, Any] | None = None) -> ToolPolicy:
    """Return conservative replay rules; unknown tools are at-most-once."""
    args = arguments if isinstance(arguments, dict) else {}
    if tool_name in {"manage_reminders", "manage_pocketdock_tasks", "manage_personal_os"}:
        action = str(args.get("action") or "").lower()
        read_actions = {"list", "get", "search", "summarize", "upcoming", "overdue", "settings", "diagnostics", "briefing", "conflicts"}
        if action in read_actions:
            return ToolPolicy(False, True, False, None, False, True)

    if tool_name in {"google_drive_action", "google_calendar_manage"}:
        action = str(args.get("action") or "").lower()
        writes = {"create_folder", "rename", "move", "create_doc", "upload_artifact", "create", "update", "delete"}
        if action in writes:
            return ToolPolicy(False, False, False, None, True, False)

    if tool_name == "get_research_session":
        return ToolPolicy(False, False, True, None, False, False)

    if tool_name in _CACHEABLE_READ_TOOLS:
        refresh_argument = (
            "force_refresh"
            if tool_name == "fetch_webpage"
            else "refresh" if tool_name in {"check_commute_weather", "get_campus_schedule"} else None
        )
        forced_refresh = bool(args.get(refresh_argument)) if refresh_argument else False
        return ToolPolicy(not forced_refresh, True, False, refresh_argument, False, True)

    try:
        from tools.schemas import FRIDAY_TOOL_SCHEMAS, MUTATING_TOOLS

        known_tools = {
            str((schema.get("function") or {}).get("name") or "")
            for schema in FRIDAY_TOOL_SCHEMAS
        }
        mutating_tools = set(MUTATING_TOOLS) | _MUTATION_TOOLS
    except ImportError:
        known_tools = set(_CACHEABLE_READ_TOOLS) | _MUTATION_TOOLS
        mutating_tools = set(_MUTATION_TOOLS)

    if tool_name in mutating_tools or tool_name not in known_tools:
        # Mutations and unknown tools execute at most once per canonical argument set.
        return ToolPolicy(False, False, False, None, True, False)
    return ToolPolicy(False, False, False, None, False, True)


class ToolResultLedger:
    """Coalesce identical calls, enforce cancellation/dependencies, and guard uncertain persistence."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._inflight: dict[str, asyncio.Task[str]] = {}
        self._results: dict[str, str] = {}
        self._statuses: dict[str, str] = {}
        self._cancelled: bool = False
        self._cancel_reason: str | None = None

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    def get_status(self, tool_name: str, arguments: dict[str, Any] | None = None) -> str | None:
        return self._statuses.get(self._key(tool_name, arguments or {}))

    def key_for(self, tool_name: str, arguments: dict[str, Any] | None = None) -> str:
        return self._key(tool_name, arguments or {})

    def cancel(self, reason: str = "turn_cancelled") -> None:
        """Idempotently cancel this turn's ledger: rejects late calls and aborts pending in-flight tasks."""
        if self._cancelled:
            return
        self._cancelled = True
        self._cancel_reason = reason
        for key, task in list(self._inflight.items()):
            if not task.done():
                task.cancel()
            if self._statuses.get(key) not in ("committed", "uncertain_persistence"):
                self._statuses[key] = "cancelled"

    def reconcile(self, tool_name: str, arguments: dict[str, Any], verdict: str) -> bool:
        """Reconcile an `uncertain_persistence` mutation against canonical truth before any retry."""
        key = self._key(tool_name, arguments)
        if self._statuses.get(key) != "uncertain_persistence":
            return False
        if verdict == "committed":
            self._statuses[key] = "committed"
            self._results[key] = json.dumps(
                {"ok": True, "reconciled": True, "status": "committed"},
                ensure_ascii=False,
            )
            return True
        if verdict == "not_executed":
            self._statuses.pop(key, None)
            self._results.pop(key, None)
            return True
        return False

    async def run(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        executor: Any,
        policy: ToolPolicy,
        *,
        depends_on_keys: list[str] | None = None,
    ) -> str:
        if self._cancelled:
            return json.dumps(
                {"ok": False, "cancelled": True, "error": self._cancel_reason or "turn_cancelled"},
                ensure_ascii=False,
            )

        # Dependency guard: reject downstream calls if any prerequisite failed/cancelled/uncertain
        if depends_on_keys:
            for dep_key in depends_on_keys:
                dep_status = self._statuses.get(dep_key)
                if dep_status != "committed":
                    return json.dumps(
                        {
                            "ok": False,
                            "rejected": True,
                            "error": f"prerequisite_not_committed:{dep_status or 'missing'}",
                        },
                        ensure_ascii=False,
                    )

        key = self._key(tool_name, arguments)
        if policy.poll:
            return await self._execute(executor, policy)

        async with self._lock:
            if self._cancelled:
                return json.dumps(
                    {"ok": False, "cancelled": True, "error": self._cancel_reason or "turn_cancelled"},
                    ensure_ascii=False,
                )
            cached = self._results.get(key)
            if cached is not None:
                return cached
            task = self._inflight.get(key)
            if task is None:
                task = asyncio.create_task(self._execute_and_store(key, executor, policy, arguments))
                self._inflight[key] = task

        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            self.cancel("caller_cancelled")
            raise

    async def _execute_and_store(
        self,
        key: str,
        executor: Any,
        policy: ToolPolicy,
        arguments: dict[str, Any],
    ) -> str:
        try:
            result = await self._execute(executor, policy)
        except asyncio.CancelledError:
            async with self._lock:
                if self._inflight.get(key) is asyncio.current_task():
                    self._inflight.pop(key, None)
                if self._statuses.get(key) not in ("committed", "uncertain_persistence"):
                    self._statuses[key] = "cancelled"
            raise
        except Exception as exc:
            result = json.dumps(
                {"ok": False, "error": f"{type(exc).__name__}: tool execution failed"},
                ensure_ascii=False,
            )

        status = self._classify_result_status(result, policy)
        should_retain = policy.mutation or status == "uncertain_persistence" or (
            policy.cache_success and not bool(arguments.get(policy.refresh_argument))
        )
        async with self._lock:
            self._statuses[key] = status
            if should_retain:
                self._results[key] = result
            if self._inflight.get(key) is asyncio.current_task():
                self._inflight.pop(key, None)
        return result

    @staticmethod
    def _classify_result_status(result: str, policy: ToolPolicy) -> str:
        try:
            payload = json.loads(result)
        except (TypeError, json.JSONDecodeError):
            return "failed"
        if not isinstance(payload, dict):
            return "failed"
        if payload.get("uncertain_persistence") is True or (
            payload.get("executed") is True and payload.get("persisted") is False
        ):
            return "uncertain_persistence"
        if payload.get("requires_confirmation") is True:
            return "awaiting_confirmation"
        if payload.get("cancelled") is True:
            return "cancelled"
        if payload.get("ok") is False or payload.get("error"):
            # For mutations that timed out mid-flight, preserve uncertain_persistence!
            if policy.mutation and "time limit" in str(payload.get("error") or "").lower():
                return "uncertain_persistence"
            return "failed"
        return "committed"

    @staticmethod
    async def _execute(executor: Any, policy: ToolPolicy) -> str:
        can_retry = policy.retry_transient_once and (not policy.mutation or policy.idempotent)
        max_attempts = 2 if can_retry else 1
        result = ""
        for attempt in range(max_attempts):
            try:
                result = await executor()
            except Exception as exc:
                result = json.dumps(
                    {"ok": False, "error": f"{type(exc).__name__}: tool execution failed"},
                    ensure_ascii=False,
                )
            if attempt + 1 >= max_attempts or not ToolResultLedger._is_retryable(result):
                return result
        return result

    @staticmethod
    def _is_retryable(result: str) -> bool:
        try:
            payload = json.loads(result)
        except (TypeError, json.JSONDecodeError):
            return False
        return isinstance(payload, dict) and payload.get("retryable") is True

    @staticmethod
    def _is_success(result: str) -> bool:
        try:
            payload = json.loads(result)
        except (TypeError, json.JSONDecodeError):
            return False
        if not isinstance(payload, dict):
            return False
        status_code = payload.get("status_code")
        if payload.get("ok") is False or payload.get("error") or payload.get("retryable") is True:
            return False
        try:
            return status_code is None or int(status_code) < 400
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def _key(tool_name: str, arguments: dict[str, Any]) -> str:
        try:
            serialized = json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
        except (TypeError, ValueError):
            serialized = repr(arguments)
        return f"{tool_name}\0{serialized}"
