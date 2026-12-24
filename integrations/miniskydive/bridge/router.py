"""AOI FastAPI router implementation for the modular, default-off MiniSkydive integration."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..adapter.client import MiniSkydiveClient
from ..adapter.speculative import detect_correction, match_speculative_command
from ..adapter.wakeword import build_wakeword_provider
from ..configuration.flags import MiniSkydiveFlags, load_flags
from ..health.probe import probe_health
from ..lifecycle.coordinator import GuiExecutionCoordinator
from ..lifecycle.supervisor import SidecarSupervisor


class GoalRequest(BaseModel):
    goal: str = Field(..., min_length=1, max_length=600)
    turn_id: str = Field(..., min_length=1, max_length=80)
    wait: bool = False
    context: dict[str, Any] | None = None
    source: Literal["user_direct", "untrusted_screen", "untrusted_web", "agent_plan"] = "user_direct"
    has_confirmation_token: bool = False


class SpeculativeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=400)
    is_partial: bool = True
    check_wakeword: bool = False
    mic_enabled: bool = True


class StopRequest(BaseModel):
    session_id: str | None = None


class MiniSkydiveRuntime:
    """Single-owner runtime container attached to FastAPI app.state for clean shutdown."""

    def __init__(self, flags: MiniSkydiveFlags | None = None) -> None:
        self.flags = flags if flags is not None else load_flags()
        self.coordinator = GuiExecutionCoordinator()
        self.supervisor = SidecarSupervisor(self.flags)
        self.client = MiniSkydiveClient(self.flags, coordinator=self.coordinator)
        self.wakeword = build_wakeword_provider(self.flags, mic_enabled=True)

    def refresh_flags(self) -> None:
        self.flags = load_flags()
        self.supervisor.flags = self.flags
        self.client.flags = self.flags
        self.wakeword = build_wakeword_provider(self.flags, mic_enabled=True)

    def shutdown(self) -> None:
        self.coordinator.emergency_stop()
        self.client.close()
        self.supervisor.stop()


def build_miniskydive_router(
    *,
    require_auth: Any,
    require_privileged: Any,
    runtime: MiniSkydiveRuntime | None = None,
) -> tuple[APIRouter, MiniSkydiveRuntime]:
    rt = runtime if runtime is not None else MiniSkydiveRuntime()
    router = APIRouter(prefix="/api/integrations/miniskydive", tags=["miniskydive"])

    @router.get("/health", dependencies=[Depends(require_auth)])
    async def get_health(check_daemon: bool = Query(default=False)) -> dict[str, Any]:
        return probe_health(
            rt.flags,
            coordinator=rt.coordinator,
            supervisor=rt.supervisor,
            check_daemon=check_daemon,
        )

    @router.post("/start", dependencies=[Depends(require_privileged)])
    async def post_start(wait_ready_s: float = Query(default=10.0, ge=0.0, le=30.0)) -> dict[str, Any]:
        if not rt.flags.enabled:
            raise HTTPException(status_code=503, detail="miniskydive_disabled")
        ok, reason = rt.supervisor.start(wait_ready_s=wait_ready_s)
        return {"ok": ok, "reason": reason, "supervisor": rt.supervisor.status()}

    @router.post("/stop", dependencies=[Depends(require_privileged)])
    async def post_stop() -> dict[str, Any]:
        rt.coordinator.cancel_active("api_stop")
        stopped = rt.supervisor.stop()
        return {"ok": True, "stopped": stopped, "supervisor": rt.supervisor.status()}

    @router.post("/restart", dependencies=[Depends(require_privileged)])
    async def post_restart(wait_ready_s: float = Query(default=10.0, ge=0.0, le=30.0)) -> dict[str, Any]:
        if not rt.flags.enabled:
            raise HTTPException(status_code=503, detail="miniskydive_disabled")
        ok, reason = rt.supervisor.restart(wait_ready_s=wait_ready_s)
        return {"ok": ok, "reason": reason, "supervisor": rt.supervisor.status()}

    @router.post("/emergency-stop", dependencies=[Depends(require_auth)])
    async def post_emergency_stop() -> dict[str, Any]:
        # LLM-independent immediate stop across coordinator, remote sidecar, and process.
        had_lease = rt.coordinator.emergency_stop()
        remote = rt.client.stop() if rt.flags.enabled else {"ok": True, "remote_stopped": False}
        stopped_proc = rt.supervisor.stop()
        return {
            "ok": True,
            "emergency_stopped": True,
            "had_active_lease": had_lease,
            "remote": remote,
            "stopped_process": stopped_proc,
        }

    @router.post("/emergency-stop/reset", dependencies=[Depends(require_privileged)])
    async def post_emergency_reset() -> dict[str, Any]:
        rt.coordinator.reset_emergency_stop()
        return {"ok": True, "emergency_stopped": False}

    @router.post("/goal", dependencies=[Depends(require_privileged)])
    async def post_goal(req: GoalRequest) -> dict[str, Any]:
        if not rt.flags.enabled or not rt.flags.computer_use_enabled:
            raise HTTPException(status_code=503, detail="miniskydive_computer_use_disabled")
        res = rt.client.send_goal(
            req.goal,
            turn_id=req.turn_id,
            wait=req.wait,
            context=req.context,
            source=req.source,
            has_confirmation_token=req.has_confirmation_token,
        )
        if not res.get("ok") and res.get("requires_confirmation"):
            raise HTTPException(status_code=403, detail=res)
        return res

    @router.post("/control/stop", dependencies=[Depends(require_auth)])
    async def post_control_stop(req: StopRequest | None = None) -> dict[str, Any]:
        return rt.client.stop(session_id=req.session_id if req else None)

    @router.post("/speculative", dependencies=[Depends(require_auth)])
    async def post_speculative(req: SpeculativeRequest) -> dict[str, Any]:
        if not rt.flags.enabled:
            return {"enabled": False, "action": "ignore", "reason": "feature_flag_disabled"}
        text = req.text
        wake = None
        if req.check_wakeword:
            provider = build_wakeword_provider(rt.flags, mic_enabled=req.mic_enabled)
            hit = provider.evaluate_text_hint(text)
            wake = asdict(hit)
            if hit.matched and hit.remainder:
                text = hit.remainder
        corr = detect_correction(text)
        if corr.is_correction:
            return {
                "enabled": True,
                "action": "supersede",
                "wake": wake,
                "cancelled_target": corr.cancelled_target,
                "replacement": asdict(corr.replacement) if corr.replacement else None,
            }
        cmd = match_speculative_command(text)
        return {
            "enabled": True,
            "action": "execute" if cmd is not None else "ignore",
            "wake": wake,
            "command": asdict(cmd) if cmd is not None else None,
            "is_partial": req.is_partial,
        }

    @router.get("/audit", dependencies=[Depends(require_auth)])
    async def get_audit(limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
        items = [asdict(r) for r in rt.coordinator.recent_audit(limit=limit)]
        return {
            "ok": True,
            "active_owner": rt.coordinator.active_owner(),
            "emergency_stopped": rt.coordinator.is_emergency_stopped(),
            "items": items,
        }

    return router, rt
