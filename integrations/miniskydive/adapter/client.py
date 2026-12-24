"""Thin loopback-only HTTP adapter for an optional local MiniSkydive daemon.

Wraps every call with:
- Feature-flag gating (never hits network when disabled)
- Strict loopback URL validation
- Action risk classification & AOI permission gating
- Single GUI Execution Coordinator mutual exclusion
- Graceful failure without crashing Friday / AOI
"""
from __future__ import annotations

from typing import Any, Literal

import httpx

from ..configuration.flags import MiniSkydiveFlags, validate_loopback_url
from ..lifecycle.coordinator import GuiExecutionCoordinator
from ..permissions.policy import evaluate_action_permission, redact_sensitive_text
from .speculative import match_speculative_command


class MiniSkydiveClient:
    def __init__(
        self,
        flags: MiniSkydiveFlags,
        coordinator: GuiExecutionCoordinator | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.flags = flags
        self.base_url = validate_loopback_url(flags.base_url)
        self.coordinator = coordinator or GuiExecutionCoordinator()
        self._transport = transport

    def _client(self, timeout_s: float = 4.0) -> httpx.Client:
        return httpx.Client(timeout=timeout_s, transport=self._transport)

    def health(self) -> dict[str, Any]:
        if not self.flags.enabled:
            return {"ok": False, "reason": "feature_flag_disabled"}
        try:
            with self._client(timeout_s=2.0) as c:
                r = c.get(f"{self.base_url}/health")
                return {"ok": r.status_code == 200, "status_code": r.status_code}
        except Exception as exc:
            return {"ok": False, "reason": f"unreachable:{type(exc).__name__}"}

    def send_goal(
        self,
        goal: str,
        *,
        turn_id: str,
        source: Literal["user_direct", "untrusted_screen", "untrusted_web", "agent_plan"] = "user_direct",
        has_confirmation_token: bool = False,
    ) -> dict[str, Any]:
        if not self.flags.enabled or not self.flags.computer_use_enabled:
            return {"ok": False, "reason": "computer_use_disabled"}

        spec = match_speculative_command(goal)
        decision = evaluate_action_permission(
            spec.verb if spec is not None else "agent_goal",
            spec.target if spec is not None else goal,
            source=source,
            has_confirmation_token=has_confirmation_token,
            confirm_risky=self.flags.confirm_risky_actions,
        )
        if not decision.allowed:
            return {
                "ok": False,
                "reason": decision.reason,
                "risk_tier": decision.risk_tier,
                "requires_confirmation": decision.requires_confirmation,
            }

        lease, lease_reason = self.coordinator.acquire(
            "miniskydive",
            turn_id,
            decision.risk_tier,
            timeout_ms=int(self.flags.action_timeout_s * 1000),
            supersede_same_turn=True,
        )
        if lease is None:
            return {"ok": False, "reason": lease_reason}

        try:
            with self._client(timeout_s=self.flags.action_timeout_s) as c:
                r = c.post(
                    f"{self.base_url}/v1/input/text",
                    json={"text": goal, "session_id": f"aoi_{turn_id}"},
                )
                ok = 200 <= r.status_code < 300
                self.coordinator.release(lease.lease_id, status="completed" if ok else "failed", summary=f"http {r.status_code}")
                return {"ok": ok, "status_code": r.status_code, "risk_tier": decision.risk_tier}
        except Exception as exc:
            err = redact_sensitive_text(f"{type(exc).__name__}: {exc}")
            self.coordinator.release(lease.lease_id, status="failed", summary=err)
            return {"ok": False, "reason": f"daemon_error:{type(exc).__name__}"}

    def stop(self) -> dict[str, Any]:
        self.coordinator.cancel_active("user_interrupt")
        if not self.flags.enabled:
            return {"ok": True, "remote_stopped": False, "reason": "feature_flag_disabled"}
        try:
            with self._client(timeout_s=2.0) as c:
                r = c.post(f"{self.base_url}/v1/control/stop")
                return {"ok": r.status_code == 200, "remote_stopped": r.status_code == 200}
        except Exception as exc:
            return {"ok": False, "remote_stopped": False, "reason": f"unreachable:{type(exc).__name__}"}
