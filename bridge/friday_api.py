from __future__ import annotations

import copy
import hmac
import json
import math
import os
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from cli_runner import (
    ALLOWED_PROTOCOLS,
    DEFAULT_NODES,
    run_cli_json,
    run_council,
    run_graph_link,
    run_graph_predict,
    run_learn_forget,
    run_node_action,
    run_protocol,
    run_sentinel,
    run_sim,
    run_verify_arbitrage,
    validate_node_action,
)
from friday_chat import get_chat_status, stream_friday_chat
from snapshot_store import SnapshotStore


class ProtocolRequest(BaseModel):
    mode: str
    hours: float | None = Field(default=None, gt=0, le=8760)

    @field_validator("hours")
    @classmethod
    def validate_hours_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("hours must be a finite number")
        return value


class NodeActionRequest(BaseModel):
    action: str
    target: str | None = None


class ForgetRequest(BaseModel):
    query: str = Field(min_length=1)


class LinkEdgeRequest(BaseModel):
    cause: str = Field(min_length=1)
    relation: str = Field(min_length=1)
    effect: str = Field(min_length=1)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class SimRequest(BaseModel):
    scenario: str = Field(min_length=1)


class CouncilRequest(BaseModel):
    topic: str = Field(min_length=1)
    include_campus: bool = False
    include_graph: bool = False
    include_health: bool = False


class PocketDockPushRequest(BaseModel):
    tasks: list[dict[str, Any]]


class ChatMessageItem(BaseModel):
    role: str
    content: str = Field(min_length=1, max_length=24000)

    @field_validator("role")
    @classmethod
    def validate_role(cls, value: str) -> str:
        if value not in {"user", "assistant"}:
            raise ValueError("role must be 'user' or 'assistant'")
        return value


class ChatStreamRequest(BaseModel):
    messages: list[ChatMessageItem] = Field(min_length=1, max_length=40)
    include_memory: bool = True
    include_pulse: bool = True
    include_graph: bool = True
    include_tasks: bool = True
    voice_mode: bool = False
    session_id: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=120)


def _sse_event(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def _sanitize_json_value(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, list):
        return [_sanitize_json_value(item) for item in value]
    if isinstance(value, dict):
        return {k: _sanitize_json_value(v) for k, v in value.items()}
    return value


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def create_app(
    workspace_dir: Path | str | None = None,
    live_mode: bool | None = None,
    pocketdock_url: str | None = None,
    pocketdock_key: str | None = None,
    api_token: str | None = None,
    dist_dir: Path | str | None = None,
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
    resolved_live = live_mode if live_mode is not None else _env_bool("FRIDAY_LIVE_MODE", False)
    resolved_pd_url = (
        pocketdock_url
        if pocketdock_url is not None
        else os.getenv("POCKETDOCK_URL", "http://127.0.0.1:18880")
    ).rstrip("/")
    resolved_pd_key = (
        pocketdock_key if pocketdock_key is not None else os.getenv("POCKETDOCK_API_KEY", "")
    )
    resolved_token = api_token if api_token is not None else os.getenv("FRIDAY_API_TOKEN", "")
    resolved_dist_raw = (
        dist_dir if dist_dir is not None else os.getenv("FRIDAY_DIST_DIR", "../dist")
    )
    if resolved_dist_raw:
        dist_candidate = Path(resolved_dist_raw)
        if not dist_candidate.is_absolute():
            cwd_candidate = (Path.cwd() / dist_candidate).resolve()
            file_candidate = (Path(__file__).resolve().parent / dist_candidate).resolve()
            resolved_dist: Path | None = (
                cwd_candidate if (cwd_candidate / "index.html").is_file() else file_candidate
            )
        else:
            resolved_dist = dist_candidate.resolve()
    else:
        resolved_dist = None

    store = SnapshotStore(workspace_dir=resolved_workspace, live_mode=resolved_live)

    app = FastAPI(title="FRIDAY // NEXUS Bridge", version="0.1.0")

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": _sanitize_json_value(jsonable_encoder(exc.errors()))},
        )

    def require_auth(authorization: str | None = Header(default=None)) -> None:
        if not resolved_token:
            return
        expected = f"Bearer {resolved_token}"
        if not authorization or not hmac.compare_digest(
            authorization.encode("utf-8"),
            expected.encode("utf-8"),
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")

    def _pd_headers() -> dict[str, str]:
        return {"X-API-Key": resolved_pd_key} if resolved_pd_key else {}

    async def _check_pocketdock_reachable() -> bool:
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                resp = await client.get(f"{resolved_pd_url}/api/v1/health", headers=_pd_headers())
                return resp.status_code == 200
        except httpx.RequestError:
            return False

    @app.get("/api/chat/status")
    async def get_friday_chat_status(
        x_friday_provider_url: str | None = Header(default=None),
        x_friday_provider_key: str | None = Header(default=None),
        x_friday_model: str | None = Header(default=None),
    ) -> dict[str, Any]:
        return await get_chat_status(
            store=store,
            override_url=x_friday_provider_url,
            override_key=x_friday_provider_key,
            override_model=x_friday_model,
        )

    @app.post("/api/chat/stream", dependencies=[Depends(require_auth)])
    async def post_friday_chat_stream(
        body: ChatStreamRequest,
        x_friday_provider_url: str | None = Header(default=None),
        x_friday_provider_key: str | None = Header(default=None),
        x_friday_model: str | None = Header(default=None),
    ) -> StreamingResponse:
        serialized = [{"role": m.role, "content": m.content} for m in body.messages]

        async def _event_gen() -> AsyncIterator[str]:
            async for event_name, payload in stream_friday_chat(
                store=store,
                messages=serialized,
                include_memory=body.include_memory,
                include_pulse=body.include_pulse,
                include_graph=body.include_graph,
                include_tasks=body.include_tasks,
                voice_mode=body.voice_mode,
                session_id=body.session_id,
                override_url=x_friday_provider_url,
                override_key=x_friday_provider_key,
                override_model=body.model or x_friday_model,
            ):
                yield _sse_event(event_name, payload)

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/health")
    async def get_health() -> dict[str, Any]:
        return {
            "ok": True,
            "mode": "live" if resolved_live else "snapshot",
            "workspace": str(resolved_workspace),
            "db_ok": store.check_db_ok(),
            "pocketdock_reachable": await _check_pocketdock_reachable(),
            "auth_required": bool(resolved_token),
        }

    @app.get("/api/pulse")
    async def get_pulse() -> dict[str, Any]:
        return {
            "mood": store.get_mood(),
            "protocol": store.get_protocol(),
            "profile": store.get_profile(),
            "campus": store.get_campus(),
            "gaming": store.get_gaming(),
            "github": store.get_github(),
            "journey": store.get_journey(),
        }

    @app.post("/api/protocol", dependencies=[Depends(require_auth)])
    async def post_protocol(body: ProtocolRequest) -> dict[str, Any]:
        if body.mode not in ALLOWED_PROTOCOLS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid protocol mode '{body.mode}'. Allowed: {sorted(ALLOWED_PROTOCOLS)}",
            )
        if not resolved_live:
            proto = store.set_protocol_overlay(body.mode, hours=body.hours)
            return {"ok": True, "protocol": proto}

        rc, stdout, stderr = await run_protocol(body.mode, hours=body.hours)
        if rc != 0:
            detail = stderr or stdout or f"friday-protocol failed with exit code {rc}"
            raise HTTPException(status_code=502, detail=detail)

        cli_proto: dict[str, Any] | None = None
        if stdout:
            try:
                parsed = json.loads(stdout)
                if isinstance(parsed, dict) and parsed.get("mode"):
                    cli_proto = parsed
            except json.JSONDecodeError:
                pass
        if cli_proto is None:
            queried = await run_cli_json(["friday-protocol", "--json"])
            if isinstance(queried, dict) and queried.get("mode"):
                cli_proto = queried

        proto = cli_proto if cli_proto is not None else store.get_protocol()
        return {"ok": True, "protocol": proto}

    @app.get("/api/nodes")
    async def get_nodes() -> dict[str, Any]:
        nodes = copy.deepcopy(DEFAULT_NODES)
        sentinel: dict[str, Any] = {
            "ssh_failed_count": 0,
            "listening_ports": [18789, 18880, 18890],
            "alerts": [],
            "source": "snapshot",
        }
        if resolved_live:
            live_sentinel = await run_sentinel()
            if isinstance(live_sentinel, dict):
                if isinstance(live_sentinel.get("nodes"), list):
                    nodes = live_sentinel["nodes"]
                sentinel = {
                    "ssh_failed_count": int(live_sentinel.get("ssh_failed_count", 0)),
                    "listening_ports": list(live_sentinel.get("listening_ports", [])),
                    "alerts": list(live_sentinel.get("alerts", [])),
                    "source": "live",
                }
        return {"nodes": nodes, "sentinel": sentinel}

    @app.post("/api/nodes/{name}/action", dependencies=[Depends(require_auth)])
    async def post_node_action(name: str, body: NodeActionRequest) -> dict[str, Any]:
        try:
            validate_node_action(name, body.action, body.target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not resolved_live:
            return {
                "ok": True,
                "node": name,
                "action": body.action,
                "output": {
                    "preview": True,
                    "target": body.target,
                    "status": f"Simulated {body.action} on {name} (snapshot mode)",
                },
            }

        output = await run_node_action(name, body.action, body.target)
        ok = True
        if isinstance(output, dict) and "returncode" in output:
            ok = output["returncode"] == 0
        return {"ok": ok, "node": name, "action": body.action, "output": output}

    @app.get("/api/memory/graph")
    async def get_memory_graph(q: str = Query(default="")) -> dict[str, Any]:
        return store.get_memory_graph(q=q)

    @app.post("/api/memory/forget", dependencies=[Depends(require_auth)])
    async def post_memory_forget(body: ForgetRequest) -> dict[str, Any]:
        if not resolved_live:
            removed = store.forget_overlay(body.query)
            return {"ok": True, "removed": removed}
        removed = await run_learn_forget(body.query)
        return {"ok": True, "removed": removed}

    @app.post("/api/memory/link", dependencies=[Depends(require_auth)])
    async def post_memory_link(body: LinkEdgeRequest) -> dict[str, Any]:
        if not resolved_live:
            edge = store.link_overlay(
                cause=body.cause,
                relation=body.relation,
                effect=body.effect,
                confidence=body.confidence,
            )
            return {"ok": True, "edge": edge}

        edge = await run_graph_link(body.cause, body.relation, body.effect, body.confidence)
        if edge is None:
            raise HTTPException(
                status_code=502,
                detail="friday-graph link failed in live mode",
            )
        return {"ok": True, "edge": edge}

    @app.post("/api/sim", dependencies=[Depends(require_auth)])
    async def post_sim(body: SimRequest) -> StreamingResponse:
        async def event_stream() -> AsyncIterator[str]:
            if resolved_live:
                chains = await run_graph_predict(body.scenario)
                if not chains:
                    chains = store.predict_chain(body.scenario)
            else:
                chains = store.predict_chain(body.scenario)

            matched_count = sum(len(c.get("chain", [])) for c in chains)
            model_name = "friday-sim-live" if resolved_live else "local-bfs-preview"

            yield _sse_event(
                "telemetry",
                {
                    "scenario": body.scenario,
                    "matched_count": matched_count,
                    "model": model_name,
                },
            )
            yield _sse_event("cascade", {"chains": chains})

            if resolved_live:
                sim_out = await run_sim(body.scenario)
                if sim_out is not None:
                    yield _sse_event(
                        "response",
                        {
                            "scenario": body.scenario,
                            "model": str(sim_out.get("model", model_name)),
                            "friday_response": str(sim_out.get("friday_response", "")),
                            "preview": False,
                        },
                    )
                    return

            if chains:
                summary_lines = [
                    f"- {step['from']} --[{step['relation']}]--> {step['to']} (conf {step['confidence']})"
                    for item in chains
                    for step in item["chain"]
                ]
                preview_text = (
                    f"[LOCAL PREVIEW] Domino trace for '{body.scenario}' across "
                    f"{matched_count} causal link(s):\n" + "\n".join(summary_lines)
                )
            else:
                preview_text = (
                    f"[LOCAL PREVIEW] No direct causal edges matched '{body.scenario}' in local snapshot."
                )

            yield _sse_event(
                "response",
                {
                    "scenario": body.scenario,
                    "model": model_name,
                    "friday_response": preview_text,
                    "preview": True,
                },
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.post("/api/council", dependencies=[Depends(require_auth)])
    async def post_council(body: CouncilRequest) -> StreamingResponse:
        context_parts: list[str] = []
        if body.include_campus:
            campus = store.get_campus()
            context_parts.append(
                f"Campus: {json.dumps(campus)}" if campus else "Campus: no cached campus data"
            )
        if body.include_graph:
            graph = store.get_memory_graph(q=body.topic)
            context_parts.append(
                f"Graph: {len(graph['rules'])} rules, {len(graph['edges'])} edges"
            )
        if body.include_health:
            profile = store.get_profile()
            metrics = (profile or {}).get("user", {}).get("metrics", {})
            context_parts.append(f"Health/Profile: {json.dumps(metrics)}")

        full_topic = body.topic if not context_parts else f"{body.topic}\n\nContext:\n" + "\n".join(context_parts)

        async def event_stream() -> AsyncIterator[str]:
            if resolved_live:
                models = await run_verify_arbitrage()
                if not models:
                    models = [
                        {"id": "architect-live", "status": "ready", "latency_ms": 120},
                        {"id": "skeptic-live", "status": "ready", "latency_ms": 145},
                        {"id": "friday-prime", "status": "ready", "latency_ms": 110},
                    ]
                yield _sse_event("models", {"models": models})

                council_out = await run_council(full_topic)
                if isinstance(council_out, dict):
                    for key, ev in (
                        ("architect", "architect"),
                        ("red_team", "red_team"),
                        ("friday_prime_verdict", "verdict"),
                    ):
                        part = council_out.get(key, {})
                        yield _sse_event(
                            ev,
                            {
                                "model": str(part.get("model", ev)),
                                "latency_ms": int(part.get("latency_ms", 0)),
                                "response": str(part.get("response", "")),
                                "preview": False,
                            },
                        )
                    return

            yield _sse_event(
                "models",
                {
                    "models": [
                        {"id": "snapshot-architect", "status": "preview", "latency_ms": 12},
                        {"id": "snapshot-skeptic", "status": "preview", "latency_ms": 14},
                        {"id": "snapshot-friday-prime", "status": "preview", "latency_ms": 10},
                    ]
                },
            )
            ctx_note = f" (context: {', '.join(context_parts)})" if context_parts else ""
            yield _sse_event(
                "architect",
                {
                    "model": "snapshot-architect",
                    "latency_ms": 12,
                    "response": f"[LOCAL PREVIEW] Structural plan for '{body.topic}'{ctx_note}:\n- Define measurable success criteria\n- Isolate irreversible changes behind dry-run checks",
                    "preview": True,
                },
            )
            yield _sse_event(
                "red_team",
                {
                    "model": "snapshot-skeptic",
                    "latency_ms": 14,
                    "response": f"[LOCAL PREVIEW] Failure modes for '{body.topic}':\n- Watch for silent stale cache assumptions\n- Verify rollback path before execution",
                    "preview": True,
                },
            )
            yield _sse_event(
                "verdict",
                {
                    "model": "snapshot-friday-prime",
                    "latency_ms": 10,
                    "response": f"[LOCAL PREVIEW] Consensus verdict on '{body.topic}':\n1. Run preflight validation on target state\n2. Execute primary milestone with telemetry check",
                    "preview": True,
                },
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.get("/api/pocketdock/tasks")
    async def get_pocketdock_tasks() -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{resolved_pd_url}/api/v1/tasks", headers=_pd_headers())
                resp.raise_for_status()
                data = resp.json()
                tasks = data.get("tasks", data) if isinstance(data, dict) else data
                return {
                    "ok": True,
                    "reachable": True,
                    "tasks": tasks if isinstance(tasks, list) else [],
                }
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError):
            return {
                "ok": True,
                "reachable": False,
                "tasks": store.list_ephemeral_tasks(),
            }

    @app.post("/api/pocketdock/push", dependencies=[Depends(require_auth)])
    async def post_pocketdock_push(body: PocketDockPushRequest) -> dict[str, Any]:
        try:
            normalized_tasks = store.normalize_ephemeral_tasks(body.tasks)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                push_resp = await client.post(
                    f"{resolved_pd_url}/api/v1/sync/push",
                    headers=_pd_headers(),
                    json={"tasks": normalized_tasks},
                )
                push_resp.raise_for_status()
                list_resp = await client.get(
                    f"{resolved_pd_url}/api/v1/tasks",
                    headers=_pd_headers(),
                )
                list_resp.raise_for_status()
                list_data = list_resp.json()
                tasks = list_data.get("tasks", list_data) if isinstance(list_data, dict) else list_data
                return {
                    "ok": True,
                    "reachable": True,
                    "applied": len(normalized_tasks),
                    "tasks": tasks if isinstance(tasks, list) else [],
                }
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError):
            try:
                applied, tasks = store.upsert_ephemeral_tasks(normalized_tasks)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return {
                "ok": True,
                "reachable": False,
                "applied": applied,
                "tasks": tasks,
            }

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
                headers={"Cache-Control": "no-store"},
            )

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    bind_host = os.getenv("FRIDAY_BIND_HOST", "127.0.0.1")
    port = int(os.getenv("FRIDAY_PORT", "18890"))
    uvicorn.run(app, host=bind_host, port=port)
