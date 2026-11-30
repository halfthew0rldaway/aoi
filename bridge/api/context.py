"""Shared dependency container, authentication dependencies, and transport helpers for AOI Bridge."""

from __future__ import annotations

import hmac
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import Header, HTTPException
from fastapi.responses import FileResponse

from artifacts.renderers import ArtifactRenderError, ArtifactRendererUnavailable
from artifacts.service import ArtifactConversionError, ArtifactService
from artifacts.store import ArtifactQuotaExceeded, ArtifactStore, ArtifactStoreError
from artifacts.validation import ArtifactValidationError
from brain_notes import SecondBrainStore
from compute_mesh import ComputeMeshStore
from intel_engine import IntelEngine
from learning_engine import SelfLearningEngine
from live_telemetry import LiveTelemetryService
from ops_engine import OpsEngine
from personal_os import PersonalOSEngine
from proactive_engine import ProactiveEngine
from runtime_resources import ResourceAdmissionDenied, ResourceCoordinator
from snapshot_store import SnapshotStore
from vector_engine import VectorRecallEngine
from web_intelligence import WebIntelligenceEngine


def sse_event(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def sanitize_json_value(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, list):
        return [sanitize_json_value(item) for item in value]
    if isinstance(value, dict):
        return {k: sanitize_json_value(v) for k, v in value.items()}
    return value


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class AppContext:
    """Single-owner shared application services and auth helpers for one FastAPI app instance."""

    workspace_dir: Path
    live_mode: bool
    pocketdock_url: str
    pocketdock_key: str
    api_token: str
    dist_dir: Path | None

    store: SnapshotStore
    telemetry_service: LiveTelemetryService
    intel_engine: IntelEngine
    second_brain: SecondBrainStore
    ops_engine: OpsEngine
    proactive_engine: ProactiveEngine
    learning_engine: SelfLearningEngine
    vector_engine: VectorRecallEngine
    compute_mesh: ComputeMeshStore
    personal_os: PersonalOSEngine
    web_intel: WebIntelligenceEngine
    resource_coordinator: ResourceCoordinator = field(default_factory=ResourceCoordinator)
    artifact_service: ArtifactService | None = None
    _app_state: Any = field(default=None, repr=False)

    async def require_auth(self, authorization: str | None = Header(default=None)) -> None:
        if not self.api_token:
            return
        expected = f"Bearer {self.api_token}"
        if not authorization or not hmac.compare_digest(
            authorization.encode("utf-8"),
            expected.encode("utf-8"),
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")

    async def require_private_artifact_auth(
        self, authorization: str | None = Header(default=None)
    ) -> None:
        if not self.api_token:
            raise HTTPException(
                status_code=503,
                detail="FRIDAY_API_TOKEN must be configured for private artifact and Telegram delivery routes",
            )
        await self.require_auth(authorization)

    def pd_headers(self) -> dict[str, str]:
        return {"X-API-Key": self.pocketdock_key} if self.pocketdock_key else {}

    async def check_pocketdock_reachable(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                resp = await client.get(
                    f"{self.pocketdock_url}/api/v1/health",
                    headers=self.pd_headers(),
                )
                return resp.status_code == 200
        except httpx.RequestError:
            return False

    def get_artifact_service(self) -> ArtifactService:
        current = (
            getattr(self._app_state, "artifact_service", None)
            if self._app_state is not None
            else self.artifact_service
        )
        if current is None:
            try:
                current = ArtifactService(ArtifactStore.from_environment())
            except (OSError, ValueError, ArtifactStoreError) as exc:
                raise HTTPException(status_code=503, detail="Artifact storage is unavailable") from exc
            self.artifact_service = current
            if self._app_state is not None:
                self._app_state.artifact_service = current
        current.resource_coordinator = self.resource_coordinator
        return current

    @staticmethod
    def artifact_error(exc: Exception) -> HTTPException:
        if isinstance(exc, ResourceAdmissionDenied):
            return HTTPException(status_code=503, detail=exc.as_dict())
        if isinstance(exc, KeyError):
            return HTTPException(status_code=404, detail="Artifact not found")
        if isinstance(exc, ArtifactRendererUnavailable):
            return HTTPException(status_code=503, detail=str(exc))
        if isinstance(exc, ArtifactQuotaExceeded):
            return HTTPException(status_code=507, detail=str(exc))
        if isinstance(
            exc,
            (ArtifactValidationError, ArtifactRenderError, ArtifactConversionError, ValueError),
        ):
            return HTTPException(status_code=422, detail=str(exc))
        if isinstance(exc, ArtifactStoreError):
            return HTTPException(status_code=507, detail="Artifact storage could not save this file")
        return HTTPException(status_code=503, detail="Artifact service failed")

    def artifact_file(self, record: Any, *, disposition: str) -> FileResponse:
        service = self.get_artifact_service()
        path = service.store.resolve_path(record.id)
        if path is None:
            raise HTTPException(status_code=404, detail="Artifact bytes are unavailable")
        headers = {
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
        }
        if disposition == "inline":
            headers["Content-Security-Policy"] = (
                "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
            )
        return FileResponse(
            path,
            media_type=record.mime_type,
            filename=record.filename,
            content_disposition_type=disposition,
            headers=headers,
        )
