"""Loopback-only HTTP adapter matching MiG-NJU/MiniSkydive v0.2.1 (5af5911) routes.

Wraps every call with:
- Feature-flag gating (never hits network when disabled)
- Strict loopback URL validation
- Action risk classification & AOI permission gating
- Single GUI Execution Coordinator mutual exclusion
- Scoped context construction (never forwards credentials or full AOI memory)
- Graceful failure & redaction without crashing Friday / AOI
"""
from __future__ import annotations

from typing import Any, Literal

import httpx

from ..configuration.flags import MiniSkydiveFlags, validate_loopback_url
from ..lifecycle.coordinator import GuiExecutionCoordinator
from ..permissions.policy import evaluate_action_permission, redact_sensitive_text
from .speculative import match_speculative_command

_ALLOWED_CONTEXT_KEYS = frozenset({"active_app", "mode", "turn_id", "locale", "trust_level"})


def build_scoped_context_payload(context: dict[str, Any] | None) -> dict[str, Any]:
    """Pass only relevant, redacted context fields to MiniSkydive (AOI retains memory ownership)."""
    if not context:
        return {"authority": "aoi", "trust_level": "user_turn"}
    out: dict[str, Any] = {"authority": "aoi"}
    for key in _ALLOWED_CONTEXT_KEYS:
        val = context.get(key)
        if val is None:
            continue
        out[key] = redact_sensitive_text(str(val), max_len=120) if isinstance(val, str) else val
    return out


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
        self._http: httpx.Client | None = None

    def _client(self, timeout_s: float = 4.0) -> httpx.Client:
        if self._http is None or self._http.is_closed:
            self._http = httpx.Client(timeout=timeout_s, transport=self._transport)
        return self._http

    def close(self) -> None:
        if self._http is not None and not self._http.is_closed:
            try:
                self._http.close()
            except Exception:
                pass
        self._http = None

    def health(self) -> dict[str, Any]:
        if not self.flags.enabled:
            return {"ok": False, "reason": "feature_flag_disabled"}
        try:
            r = self._client(timeout_s=2.0).get(f"{self.base_url}/health")
            data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            return {
                "ok": r.status_code == 200,
                "status_code": r.status_code,
                "active_sessions": data.get("active_sessions"),
                "state": data.get("state") or data.get("status"),
            }
        except Exception as exc:
            return {"ok": False, "reason": f"unreachable:{type(exc).__name__}"}

    def list_sessions(self) -> dict[str, Any]:
        if not self.flags.enabled:
            return {"ok": False, "reason": "feature_flag_disabled", "sessions": []}
        try:
            r = self._client(timeout_s=2.0).get(f"{self.base_url}/v1/sessions")
            if r.status_code != 200:
                return {"ok": False, "status_code": r.status_code, "sessions": []}
            data = r.json()
            return {
                "ok": True,
                "count": data.get("count", 0),
                "sessions": data.get("sessions", []),
            }
        except Exception as exc:
            return {"ok": False, "reason": f"unreachable:{type(exc).__name__}", "sessions": []}

    def delete_session(self, session_id: str) -> dict[str, Any]:
        if not self.flags.enabled:
            return {"ok": False, "reason": "feature_flag_disabled"}
        clean = (session_id or "").strip()
        if not clean:
            return {"ok": False, "reason": "invalid_session_id"}
        try:
            r = self._client(timeout_s=2.0).delete(f"{self.base_url}/v1/sessions/{clean}")
            return {"ok": r.status_code == 200, "status_code": r.status_code}
        except Exception as exc:
            return {"ok": False, "reason": f"unreachable:{type(exc).__name__}"}

    def send_goal(
        self,
        goal: str,
        *,
        turn_id: str,
        wait: bool = True,
        context: dict[str, Any] | None = None,
        source: Literal["user_direct", "untrusted_screen", "untrusted_web", "agent_plan"] = "user_direct",
        has_confirmation_token: bool = False,
    ) -> dict[str, Any]:
        if not self.flags.enabled or not self.flags.computer_use_enabled:
            return {"ok": False, "reason": "computer_use_disabled"}
        clean_goal = (goal or "").strip()
        if not clean_goal:
            return {"ok": False, "reason": "empty_goal"}

        spec = match_speculative_command(clean_goal)
        decision = evaluate_action_permission(
            spec.verb if spec is not None else "agent_goal",
            spec.target if spec is not None else clean_goal,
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

        session_id = f"aoi_{turn_id}"
        scoped = build_scoped_context_payload(context)
        try:
            r = self._client(timeout_s=self.flags.action_timeout_s).post(
                f"{self.base_url}/v1/input/text",
                json={"text": clean_goal, "session_id": session_id, "wait": wait},
                timeout=self.flags.action_timeout_s,
            )
            ok = 200 <= r.status_code < 300
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            self.coordinator.release(
                lease.lease_id,
                status="completed" if ok else "failed",
                summary=f"http {r.status_code} ctx={scoped.get('active_app', '')}",
            )
            return {
                "ok": ok,
                "status_code": r.status_code,
                "session_id": body.get("session_id", session_id),
                "risk_tier": decision.risk_tier,
                "authority": "aoi",
                "result": body,
            }
        except Exception as exc:
            err = redact_sensitive_text(f"{type(exc).__name__}: {exc}")
            self.coordinator.release(lease.lease_id, status="failed", summary=err)
            return {"ok": False, "reason": f"daemon_error:{type(exc).__name__}"}

    def stop(self, session_id: str | None = None) -> dict[str, Any]:
        self.coordinator.cancel_active("user_interrupt")
        if not self.flags.enabled:
            return {"ok": True, "remote_stopped": False, "reason": "feature_flag_disabled"}
        payload = {"session_id": session_id} if session_id else {}
        try:
            r = self._client(timeout_s=2.0).post(
                f"{self.base_url}/v1/control/stop", json=payload, timeout=2.0
            )
            return {"ok": r.status_code == 200, "remote_stopped": r.status_code == 200}
        except Exception as exc:
            return {"ok": False, "remote_stopped": False, "reason": f"unreachable:{type(exc).__name__}"}
