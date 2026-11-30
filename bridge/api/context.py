"""Shared dependency container, authentication dependencies, and transport helpers for AOI Bridge.

Authentication model
--------------------
Three distinct responsibilities are kept apart on purpose:

1. **Discovery** — requests that arrive over a transport the service itself trusts
   (loopback, or a Tailscale Serve relay forwarding a Tailscale-verified identity).
   Discovery never authorizes a state change; it only decides whether an ordinary
   reader may talk to the API at all.
2. **Operator** — the owner proving who they are. With a token configured, that proof
   is a bearer credential; without one the service has no identity to verify, so it
   stays closed to everything except loopback/relay discovery.
3. **Mutating** — state changes. Always requires ``operator``; being readable is not
   the same as being allowed to write.

A forged ``Tailscale-User-*`` header must never grant anything (see ``resolve_access``):
precedence is *any authenticated caller* > *token-only* > *discovery*. Discovery can
be turned off entirely with ``AOI_TRUST_TAILSCALE_IDENTITY=off``, which forces pure
token semantics.
"""

from __future__ import annotations


import hmac
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from fastapi import Header, HTTPException, Request
from fastapi.responses import FileResponse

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


#: Loopback peers are the only unconditional discovery source. ``testclient`` is what
#: Starlette's TestClient reports, so unit tests exercise the same local semantics.
_LOOPBACK_CLIENT_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def _peer_is_loopback(peer: str | None) -> bool:
    return (peer or "") in _LOOPBACK_CLIENT_HOSTS


def resolve_access(
    *,
    authorization: str | None,
    api_token: str,
    tailscale_login: str | None,
    trusted_logins: frozenset[str],
    peer_host: str | None,
) -> str:
    """Classify one request as ``operator``, ``token``, ``discovery`` or ``none``.

    Precedence is deliberate and security-critical: a caller who proves they are the
    operator is an operator regardless of how they arrived, so a panel open on
    another tailnet device still retains full privileges. Recognition by the relay is
    only ever *discovery* — it grants reading, never writing — so a forged
    ``Tailscale-User-Login`` header can at worst act like an anonymous local reader,
    and cannot escalate. That is why this ordering is safe even when the header
    originates from a plaintext hop the service does not fully control.
    """
    if api_token:
        exact = f"Bearer {api_token}"
        if authorization and hmac.compare_digest(
            authorization.encode("utf-8"), exact.encode("utf-8")
        ):
            return "operator"
        if authorization:
            # A presented-but-wrong credential is an explicit claim of identity.
            # Downgrading it to discovery would reward a brute-force attempt.
            return "none"
    if tailscale_login and tailscale_login.strip().lower() in trusted_logins:
        return "discovery"
    if not api_token:
        # No token and no verified identity: fall back to transport-level trust only.
        if _peer_is_loopback(peer_host):
            return "discovery"
        return "none"
    return "none"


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
    _trusted_logins: frozenset[str] | None = field(default=None, repr=False)
    trust_tailscale_identity: bool = True

    # -- trusted identity configuration -------------------------------------

    @property
    def trusted_logins(self) -> frozenset[str]:
        """Tailscale logins allowed to open the panel without pasting a bearer token.

        Configured through ``AOI_TRUSTED_TAILSCALE_LOGINS`` (comma separated). Empty
        means "no relay recognition", which leaves bearer auth as the only way in.
        """
        if self._trusted_logins is not None:
            return self._trusted_logins
        raw = os.getenv("AOI_TRUSTED_TAILSCALE_LOGINS", "")
        logins = frozenset(
            part.strip().lower() for part in raw.split(",") if part.strip()
        )
        self._trusted_logins = logins
        return logins

    # -- request classification ---------------------------------------------

    async def access_level(
        self,
        request: Request,
        authorization: str | None,
        tailscale_login: str | None,
    ) -> str:
        peer = getattr(getattr(request, "client", None), "host", None)
        login = tailscale_login if self.trust_tailscale_identity else None
        return resolve_access(
            authorization=authorization,
            api_token=self.api_token,
            tailscale_login=login,
            trusted_logins=self.trusted_logins,
            peer_host=peer,
        )

    async def require_access(
        self,
        request: Request,
        authorization: str | None = Header(default=None),
        tailscale_user_login: str | None = Header(
            default=None, alias="Tailscale-User-Login"
        ),
    ) -> None:
        """Allow any recognized reader (operator, token, or relay-verified owner)."""
        if not self.api_token:
            return
        level = await self.access_level(request, authorization, tailscale_user_login)
        if level == "none":
            raise HTTPException(status_code=401, detail="Unauthorized")

    async def require_auth(
        self,
        request: Request,
        authorization: str | None = Header(default=None),
        tailscale_user_login: str | None = Header(
            default=None, alias="Tailscale-User-Login"
        ),
    ) -> None:
        """Require an operator or a bearer token; relay recognition is not enough."""
        if not self.api_token:
            return
        level = await self.access_level(request, authorization, tailscale_user_login)
        if level in ("none", "discovery"):
            raise HTTPException(status_code=401, detail="Unauthorized")

    async def require_private_artifact_auth(
        self,
        request: Request,
        authorization: str | None = Header(default=None),
        tailscale_user_login: str | None = Header(
            default=None, alias="Tailscale-User-Login"
        ),
    ) -> None:
        if not self.api_token:
            raise HTTPException(
                status_code=503,
                detail="FRIDAY_API_TOKEN must be configured for private artifact delivery routes",
            )
        await self.require_auth(request, authorization, tailscale_user_login)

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

    def artifact_service_factory(self) -> Callable[[], ArtifactService]:
        """Deferred accessor handed to chat/tools so artifacts work without a bearer token.

        Chat may be reached over a discovery-level transport, but *generating* a file is
        local and harmless; only delivery and download stay operator-gated on the
        artifact routes themselves. Passing this callable instead of the service
        object keeps that split explicit rather than implying the chat turn is
        privileged.
        """
        return self.get_artifact_service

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
