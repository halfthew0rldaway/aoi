"""AOI Bridge — Thin FastAPI application factory, lifecycle manager & domain router registry."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from api import (
    routes_artifacts, routes_awareness, routes_beam, routes_bugbounty, routes_chat, routes_control, routes_conversation, routes_core, routes_google,
    routes_hub, routes_intel, routes_learning, routes_living_os, routes_mesh, routes_miniskydive, routes_ops,
    routes_personal_os, routes_reminders, routes_telegram_intel, routes_vault, routes_web,
)
from api.context import AppContext, env_bool, sanitize_json_value
from api.middleware_auth import SessionCookieMiddleware
from api.schemas import ArtifactRequestSizeLimitMiddleware
from artifacts.service import ArtifactService
from brain_notes import SecondBrainStore
from compute_mesh import ComputeMeshStore
from friday_chat import stream_friday_chat  # noqa: F401 (re-exported for monkeypatch compatibility)
from intel_engine import IntelEngine
from learning_engine import SelfLearningEngine
from live_telemetry import LiveTelemetryService
from ops_engine import OpsEngine
from personal_os import PersonalOSEngine
from personal_os_runtime import run_autonomous_personal_os_cycle
from proactive_engine import ProactiveEngine
from runtime_resources import ResourceCoordinator
from snapshot_store import SnapshotStore
from vector_engine import VectorRecallEngine
from web_intelligence import WebIntelligenceEngine


def _resolve_dist_dir(dist_dir: Path | str | None) -> Path | None:
    raw = dist_dir if dist_dir is not None else os.getenv("FRIDAY_DIST_DIR", "../dist")
    if not raw:
        return None
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate.resolve()
    cwd_candidate = (Path.cwd() / candidate).resolve()
    if (cwd_candidate / "index.html").is_file():
        return cwd_candidate
    return (Path(__file__).resolve().parent / candidate).resolve()


def create_app(
    workspace_dir: Path | str | None = None,
    live_mode: bool | None = None,
    pocketdock_url: str | None = None,
    pocketdock_key: str | None = None,
    api_token: str | None = None,
    dist_dir: Path | str | None = None,
    artifact_service: ArtifactService | None = None,
    trust_tailscale_identity: bool | None = None,
) -> FastAPI:
    resolved_workspace = Path(
        workspace_dir
        if workspace_dir is not None
        else (
            os.getenv("FRIDAY_WORKSPACE")
            or os.getenv("FRIDAY_WORKSPACE_DIR")
            or "/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite"
        )
    )
    resolved_live = live_mode if live_mode is not None else env_bool("FRIDAY_LIVE_MODE", False)
    resolved_pd_url = (
        pocketdock_url
        if pocketdock_url is not None
        else os.getenv("POCKETDOCK_URL", "http://127.0.0.1:18880")
    ).rstrip("/")
    resolved_pd_key = (
        pocketdock_key if pocketdock_key is not None else os.getenv("POCKETDOCK_API_KEY", "")
    )
    resolved_token = api_token if api_token is not None else os.getenv("FRIDAY_API_TOKEN", "")
    resolved_dist = _resolve_dist_dir(dist_dir)
    resolved_trust_identity = (
        trust_tailscale_identity
        if trust_tailscale_identity is not None
        else env_bool("AOI_TRUST_TAILSCALE_IDENTITY", True)
    )
    resource_coordinator = ResourceCoordinator()
    compute_mesh = ComputeMeshStore(workspace_dir=resolved_workspace, auto_init=False)

    ctx = AppContext(
        workspace_dir=resolved_workspace,
        live_mode=resolved_live,
        pocketdock_url=resolved_pd_url,
        pocketdock_key=resolved_pd_key,
        api_token=resolved_token,
        dist_dir=resolved_dist,
        store=SnapshotStore(workspace_dir=resolved_workspace, live_mode=resolved_live, campus_mesh=compute_mesh),
        telemetry_service=LiveTelemetryService(workspace_dir=resolved_workspace),
        intel_engine=IntelEngine(workspace_dir=resolved_workspace, auto_init=False),
        second_brain=SecondBrainStore(
            workspace_dir=resolved_workspace,
            auto_init=False,
            resource_coordinator=resource_coordinator,
        ),
        ops_engine=OpsEngine(
            workspace_dir=resolved_workspace,
            auto_init=False,
            resource_coordinator=resource_coordinator,
        ),
        proactive_engine=ProactiveEngine(workspace_dir=resolved_workspace, auto_init=False),
        learning_engine=SelfLearningEngine(workspace_dir=resolved_workspace, auto_init=False),
        vector_engine=VectorRecallEngine(
            workspace_dir=resolved_workspace,
            resource_coordinator=resource_coordinator,
            auto_init=False,
        ),
        compute_mesh=compute_mesh,
        personal_os=PersonalOSEngine(workspace_dir=resolved_workspace, auto_init=False),
        web_intel=WebIntelligenceEngine(
            workspace_dir=resolved_workspace,
            resource_coordinator=resource_coordinator,
            auto_init=False,
        ),
        resource_coordinator=resource_coordinator,
        # Browsing and vector recall both want the box's memory. Letting the browser
        # reclaim idle ONNX models is cheaper than refusing to render a page.
        wire_vector_into_web=True,
        artifact_service=artifact_service,
        trust_tailscale_identity=resolved_trust_identity,
    )

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        bg_tasks: list[asyncio.Task[None]] = []
        if not os.getenv("PYTEST_CURRENT_TEST") and env_bool("FRIDAY_INTEL_AUTO", True):
            ctx.intel_engine.toggle_auto_scheduler(True)
        if ctx.live_mode and not os.getenv("PYTEST_CURRENT_TEST"):
            async def _warm_vectors() -> None:
                await asyncio.sleep(10)
                try:
                    await asyncio.to_thread(
                        ctx.vector_engine.sync_all,
                        learning_engine=ctx.learning_engine,
                        second_brain=ctx.second_brain,
                        intel_engine=ctx.intel_engine,
                        store=ctx.store,
                        force=False,
                    )
                    ctx.vector_engine.release_models()
                except Exception:
                    pass

            async def _autonomous_personal_os_loop() -> None:
                await asyncio.sleep(45)
                while True:
                    try:
                        assert ctx.control_center is not None and ctx.token_ledger is not None
                        allowed, _ = ctx.control_center.should_run_now("personal_os_cycle", today_tokens_by_source=ctx.token_ledger.get_today_tokens_by_source())
                        if allowed:
                            t0 = ctx.control_center.mark_run_started("personal_os_cycle")
                            await run_autonomous_personal_os_cycle(ops_engine=ctx.ops_engine, personal_os=ctx.personal_os, proactive_engine=ctx.proactive_engine, learning_engine=ctx.learning_engine, store=ctx.store, compute_mesh=ctx.compute_mesh, intel_engine=ctx.intel_engine, second_brain=ctx.second_brain, vector_engine=ctx.vector_engine, google_workspace=ctx.google_workspace, reminder_service=ctx.reminder_service)
                            ctx.control_center.mark_run_finished("personal_os_cycle", t0, ok=True, note="scheduled cycle")
                    except Exception:
                        pass
                    await asyncio.sleep(ctx.control_center.get_interval_seconds("personal_os_cycle", 900))

            if env_bool("FRIDAY_WARM_VECTORS_ON_STARTUP", False):
                bg_tasks.append(asyncio.create_task(_warm_vectors()))
            bg_tasks.append(asyncio.create_task(asyncio.to_thread(routes_awareness.reconcile_ctx, ctx, trigger="startup_deploy")))
            bg_tasks.append(asyncio.create_task(_autonomous_personal_os_loop()))
            bg_tasks.append(asyncio.create_task(routes_telegram_intel.run_persistent_scheduler_loop(ctx)))
            if getattr(ctx, "bugbounty_worker", None) is not None and env_bool("AOI_BUGBOUNTY_ENABLED", True):
                ctx.bugbounty_worker.start()
        try:
            yield
        finally:
            ms_rt = getattr(ctx._app_state, "miniskydive_runtime", None) if getattr(ctx, "_app_state", None) is not None else None
            if ms_rt is not None:
                ms_rt.shutdown()
            if getattr(ctx, "bugbounty_worker", None) is not None:
                await ctx.bugbounty_worker.stop()
            for t in bg_tasks:
                t.cancel()
            ctx.intel_engine.toggle_auto_scheduler(False)
            ctx.vector_engine.close()
            try:
                from slot_filling import close_music_http_client

                await close_music_http_client()
            except Exception:
                pass

    app = FastAPI(title="AOI Bridge", version="0.1.0", lifespan=_lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(ArtifactRequestSizeLimitMiddleware)
    app.add_middleware(SessionCookieMiddleware)

    @app.middleware("http")
    async def _static_cache_headers(request: Request, call_next):
        resp = await call_next(request)
        p = request.url.path
        if p.startswith("/assets/"):
            resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        elif p.startswith("/backdrops/") or p.startswith("/character/") or p.endswith((".svg", ".webp", ".png", ".jpg", ".woff2", ".glb")):
            resp.headers.setdefault("Cache-Control", "public, max-age=604800, stale-while-revalidate=86400")
        return resp
    app.state.artifact_service = artifact_service
    app.state.ctx = ctx
    ctx._app_state = app.state

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": sanitize_json_value(jsonable_encoder(exc.errors()))},
        )

    for module in (
        routes_artifacts, routes_awareness, routes_beam, routes_bugbounty, routes_chat, routes_control, routes_conversation, routes_core, routes_google,
        routes_hub, routes_intel, routes_ops, routes_learning, routes_living_os, routes_mesh, routes_miniskydive,
        routes_reminders, routes_telegram_intel, routes_vault, routes_web, routes_personal_os,
    ):
        app.include_router(module.build_router(ctx))

    if resolved_dist is not None and (resolved_dist / "index.html").is_file():
        assets_dir = resolved_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")
            if full_path:
                candidate = (resolved_dist / full_path).resolve()
                if candidate.is_relative_to(resolved_dist) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(
                resolved_dist / "index.html",
                headers={
                    "Cache-Control": "no-store",
                    "Referrer-Policy": "strict-origin-when-cross-origin",
                },
            )

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    bind_host = os.getenv("FRIDAY_BIND_HOST", "127.0.0.1")
    port = int(os.getenv("FRIDAY_PORT", "18890"))
    uvicorn.run(app, host=bind_host, port=port)
