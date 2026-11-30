"""Bounded model-call, output-token, and time accounting for one chat turn."""

from __future__ import annotations

import math
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TurnLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_model_calls: int = Field(default=5, ge=1, le=5)
    max_output_tokens: int = Field(default=8192, ge=256, le=8192)
    max_seconds: int = Field(default=180, ge=15, le=180)


class ExecutionBudget:
    """Reserve shared turn resources and aggregate only provider-reported usage."""

    def __init__(self, limits: TurnLimits, started_at: float | None = None) -> None:
        self.limits = limits
        self.started_at = time.monotonic() if started_at is None else float(started_at)
        self._calls_reserved = 0
        self._output_tokens_used = 0
        self._output_tokens_reserved = 0
        self._pending_output_by_model: dict[str, list[int]] = {}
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

    def reserve_call(self, phase: Literal["tool", "synthesis"]) -> bool:
        if phase not in {"tool", "synthesis"}:
            raise ValueError("phase must be 'tool' or 'synthesis'")
        if (
            self.remaining_seconds() <= 0
            or self.remaining_output_tokens() <= 0
            or self._consecutive_errors >= 2
            or self._resource_denied
        ):
            return False
        calls_left = self.limits.max_model_calls - self._calls_reserved
        if calls_left <= 0 or (phase == "tool" and calls_left <= 1):
            return False
        self._calls_reserved += 1
        return True

    def remaining_output_tokens(self) -> int:
        return max(
            0,
            self.limits.max_output_tokens - self._output_tokens_used - self._output_tokens_reserved,
        )

    def reserve_output_tokens(self, model: str, preferred_limit: int | None = None) -> int:
        """Allocate a per-call slice so unreported usage cannot multiply the turn ceiling."""
        remaining = self.remaining_output_tokens()
        calls_left_including_current = max(1, self.limits.max_model_calls - self._calls_reserved + 1)
        allowance = math.ceil(remaining / calls_left_including_current) if remaining else 0
        if preferred_limit is not None:
            allowance = min(allowance, max(0, int(preferred_limit)))
        if allowance <= 0:
            return 0
        clean_model = str(model or "unknown")
        self._pending_output_by_model.setdefault(clean_model, []).append(allowance)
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

    def observe_usage(self, model: str, usage: dict[str, Any]) -> None:
        if not isinstance(usage, dict):
            return
        numeric: dict[str, int] = {}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens", "uncached_prompt_tokens"):
            value = usage.get(key)
            try:
                parsed = int(value) if value is not None else None
            except (TypeError, ValueError, OverflowError):
                parsed = None
            if parsed is not None and parsed >= 0:
                numeric[key] = parsed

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
            self._release_output_reservation(str(model or "unknown"))
        if not numeric:
            return

        row: dict[str, Any] = {"model": str(model or "unknown")}
        for key in ("phase", "status", "call_kind", "provider"):
            value = usage.get(key)
            if isinstance(value, str) and value:
                row[key] = value[:80]
        row.update(numeric)
        self._usage_rows.append(row)

    def _release_output_reservation(self, model: str) -> None:
        pending = self._pending_output_by_model.get(model)
        if not pending:
            return
        self._output_tokens_reserved = max(0, self._output_tokens_reserved - pending.pop(0))
        if not pending:
            self._pending_output_by_model.pop(model, None)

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
            **self._composition_counters,
        }
        for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens", "uncached_prompt_tokens"):
            values = [row[key] for row in self._usage_rows if key in row]
            if values:
                report[key] = sum(values)
        if self._usage_rows:
            report["output_tokens_used"] = sum(
                row["completion_tokens"] for row in self._usage_rows if "completion_tokens" in row
            )
        return report
