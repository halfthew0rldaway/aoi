"""Shared dependency container, authentication dependencies, and transport helpers for AOI Bridge.

Authentication model
--------------------
Three distinct responsibilities are kept apart on purpose:

1. **Reader** — may talk to the API at all. Granted to a verified owner session, an
   operator bearer token, or (when explicitly enabled) a loopback peer.
2. **Owner** — a cryptographically established identity: either an operator bearer
   token, or a signed session issued to the owner after an ingress relay proved the
   caller's Tailscale identity.
3. **Privileged** — consequential, externally visible side effects (sending over
   Telegram, changing engine configuration, bulk deletion). Requires the operator
   bearer token regardless of session, so a stolen browser session cannot exfiltrate.

Trust boundary
--------------
An identity header is **not** proof of identity. ``Tailscale-User-Login`` is only
meaningful when it was written by a component that verified it. Tailscale Serve strips
client-supplied copies of these headers (KB 1312), so Serve is a trustworthy writer —
but any other ingress in front of the same process is not, and neither is a direct
connection to the listening socket.

Therefore the app trusts an identity header only when it arrives behind a shared
secret that only the trusted ingress knows (``AOI_INGRESS_ASSERTION_SECRET``). The
ingress overwrites the assertion header on every request, so a client-supplied copy is
either replaced or, when the secret is absent, ignored. Recognition then mints an
HttpOnly session cookie so the browser stops needing any credential at all, which is
what makes artifact downloads work without exposing the bridge token to JavaScript.

Everything else — a bare header, a forged ``X-Forwarded-For``, a direct socket hit — is
anonymous. ``AOI_TRUST_TAILSCALE_IDENTITY=off`` disables recognition entirely.
"""

from __future__ import annotations


import asyncio
import hmac
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx
from fastapi import Header, HTTPException, Request
from fastapi.responses import FileResponse

from artifacts.renderers import ArtifactRenderError, ArtifactRendererUnavailable
from artifacts.service import ArtifactConversionError, ArtifactService
from artifacts.store import ArtifactQuotaExceeded, ArtifactStore, ArtifactStoreError
from artifacts.validation import ArtifactValidationError
from brain_notes import SecondBrainStore
from api.session import (
    SESSION_COOKIE,
    issue_session,
    sessions_enabled,
    session_ttl_seconds,
    verify_session,
)
from compute_mesh import ComputeMeshStore
from intel_engine import IntelEngine
from learning_engine import SelfLearningEngine
from live_telemetry import LiveTelemetryService
from ai_leaderboard import AiLeaderboardEngine
from automation_hub import AutomationHubEngine
from beam_engine import BeamTransferEngine
from control_center import ControlCenterEngine
from google_workspace import GoogleWorkspaceEngine
from openclaw_bridge import OpenClawBridge
from ops_engine import OpsEngine
from personal_os import PersonalOSEngine
from proactive_engine import ProactiveEngine
from reminder_service import ReminderService
from event_fabric import AOIEventFabric
from conversation_coordinator import ConversationCoordinator
from runtime_resources import ResourceAdmissionDenied, ResourceCoordinator
from snapshot_store import SnapshotStore
from system_awareness import SystemAwarenessEngine
from device_auth import DeviceTokenStore
from token_ledger import TokenUsageLedger
from vault_engine import CredentialsVaultEngine
from vector_engine import VectorRecallEngine
from web_intelligence import WebIntelligenceEngine
from web_intel.weather import WeatherIntelligence
from hybrid_intelligence import HybridIntelligenceOrchestrator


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
    ingress_login: str | None,
    trusted_logins: frozenset[str],
    peer_host: str | None,
) -> str:
    """Classify one request as ``operator``, ``session_source``, ``discovery`` or ``none``.

    ``ingress_login`` is the login asserted by a *verified* ingress, not a raw request
    header — header trust is decided by the caller before reaching here. Precedence is
    deliberate: a proven operator is an operator regardless of arrival path, because
    the bearer token is itself the proof.

    A presented-but-wrong bearer is rejected outright rather than downgraded, so brute
    forcing the token cannot win even loopback-level read access.
    """
    if api_token:
        exact = f"Bearer {api_token}"
        if authorization and hmac.compare_digest(
            authorization.encode("utf-8"), exact.encode("utf-8")
        ):
            return "operator"
        if authorization:
            return "none"
    if ingress_login and ingress_login.strip().lower() in trusted_logins:
        # Verified owner identity: permitted to mint a session, and to read directly.
        return "session_source"
    if not api_token:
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
    openclaw_bridge: OpenClawBridge | None = None
    token_ledger: TokenUsageLedger | None = None
    ai_leaderboard: AiLeaderboardEngine | None = None
    google_workspace: GoogleWorkspaceEngine | None = None
    vault_engine: CredentialsVaultEngine | None = None
    beam_engine: BeamTransferEngine | None = None
    automation_hub: AutomationHubEngine | None = None
    control_center: ControlCenterEngine | None = None
    system_awareness: SystemAwarenessEngine | None = None
    hybrid_intelligence: HybridIntelligenceOrchestrator | None = None
    reminder_service: ReminderService | None = None
    conversation_coordinator: ConversationCoordinator | None = None
    device_tokens: DeviceTokenStore | None = None
    resource_coordinator: ResourceCoordinator = field(default_factory=ResourceCoordinator)
    artifact_service: ArtifactService | None = None
    _app_state: Any = field(default=None, repr=False)
    _trusted_logins: frozenset[str] | None = field(default=None, repr=False)
    trust_tailscale_identity: bool = True
    #: When set, the web engine may reclaim idle ONNX models before launching Chromium.
    wire_vector_into_web: bool = False

    def __post_init__(self) -> None:
        if self.token_ledger is None:
            self.token_ledger = TokenUsageLedger(self.workspace_dir, auto_init=False)
        if self.ai_leaderboard is None:
            self.ai_leaderboard = AiLeaderboardEngine(self.workspace_dir, auto_init=False)
        if self.vault_engine is None:
            self.vault_engine = CredentialsVaultEngine(self.workspace_dir, auto_init=False)
        if self.beam_engine is None:
            self.beam_engine = BeamTransferEngine(self.workspace_dir, auto_init=False)
        if self.automation_hub is None:
            self.automation_hub = AutomationHubEngine(self.workspace_dir, auto_init=False)
        if self.control_center is None:
            self.control_center = ControlCenterEngine(self.workspace_dir, auto_init=False)
        if self.system_awareness is None:
            self.system_awareness = SystemAwarenessEngine(
                self.workspace_dir / "memory" / "system_awareness.db",
                workspace_dir=self.workspace_dir,
                auto_init=False,
            )
        if self.google_workspace is None:
            self.google_workspace = GoogleWorkspaceEngine(
                self.workspace_dir,
                auto_init=False,
                resource_coordinator=self.resource_coordinator,
            )
        else:
            self.google_workspace.attach_resource_coordinator(self.resource_coordinator)
        if self.openclaw_bridge is None:
            self.openclaw_bridge = OpenClawBridge(
                self.workspace_dir,
                resource_coordinator=self.resource_coordinator,
            )
        else:
            self.openclaw_bridge.attach_resource_coordinator(self.resource_coordinator)
        if hasattr(self.openclaw_bridge, "attach_token_ledger"):
            self.openclaw_bridge.attach_token_ledger(self.token_ledger)
        if hasattr(self.intel_engine, "attach_resource_coordinator"):
            self.intel_engine.attach_resource_coordinator(self.resource_coordinator)
        if hasattr(self.intel_engine, "attach_ops_engine"):
            self.intel_engine.attach_ops_engine(self.ops_engine)
        self.resource_coordinator.register_external_busy_check(
            self.openclaw_bridge.active_heavy_workload_reason
        )
        self.ops_engine.attach_weather_intelligence(WeatherIntelligence(self.web_intel))
        if self.hybrid_intelligence is None:
            self.hybrid_intelligence = HybridIntelligenceOrchestrator(
                web_intel=self.web_intel,
                second_brain=self.second_brain,
                vector_engine=self.vector_engine,
                intel_engine=self.intel_engine,
                system_awareness=self.system_awareness,
                openclaw_bridge=self.openclaw_bridge,
                ops_engine=self.ops_engine,
                personal_os=self.personal_os,
            )
        if self.reminder_service is None:
            self.reminder_service = ReminderService(
                connect_fn=self.personal_os._connect,
                lock=self.personal_os._lock,
                auto_init=False,
            )
        if self.conversation_coordinator is None:
            self.conversation_coordinator = ConversationCoordinator(
                connect_fn=self.personal_os._connect,
                db_lock=self.personal_os._lock,
                event_fabric=AOIEventFabric(
                    connect_fn=self.personal_os._connect,
                    lock=self.personal_os._lock,
                    auto_init=False,
                ),
                web_intel=self.web_intel,
                second_brain=self.second_brain,
                reminder_service=self.reminder_service,
                personal_os=self.personal_os,
            )
            self._wire_conversation_aoi_executors()
        if self.device_tokens is None:
            self.device_tokens = DeviceTokenStore(
                connect_fn=self.ops_engine._connect,
                lock=self.ops_engine._lock,
                auto_init=False,
            )
        if self.wire_vector_into_web:
            self.web_intel.attach_vector_engine(self.vector_engine)

    def _wire_conversation_aoi_executors(self) -> None:
        """Connect Friday 3.0 Coordinator's general AOI steps to real Personal OS & Friday Chat."""
        coord = self.conversation_coordinator
        if coord is None:
            return

        async def _execute_aoi_conversation(task: Any, step: Any) -> dict[str, Any]:
            prompt = str(step.args.get("prompt") or step.args.get("detail") or task.goal).strip()
            if not prompt:
                return {"ok": False, "error": "empty_prompt"}

            # Live AOI conversational reasoning via canonical stream_friday_chat (with immediate history!)
            if os.getenv("PYTEST_CURRENT_TEST"):
                return {
                    "ok": True,
                    "summary": f"AOI processed: {prompt[:160]}",
                    "evidence": {"provider": "aoi_test_stub", "prompt": prompt},
                }

            try:
                from chat_execution import TurnLimits
                from friday_chat import stream_friday_chat

                st = coord.get_or_create_state(task.conversation_id)
                history_msgs: list[dict[str, Any]] = []
                for t in st.turns[-8:]:
                    content = t.raw_transcript if t.role == "user" else t.display_text
                    if content:
                        history_msgs.append({"role": t.role, "content": content[:1200]})
                if not history_msgs or history_msgs[-1].get("content") != prompt:
                    history_msgs.append({"role": "user", "content": prompt})

                full_text = ""
                async for ev_name, payload in stream_friday_chat(
                    store=self.store,
                    messages=history_msgs,
                    include_memory=True,
                    include_pulse=True,
                    include_graph=False,
                    include_tasks=True,
                    voice_mode=True,
                    response_mode="simple",
                    execution_limits=TurnLimits(max_model_calls=3, max_output_tokens=1200, max_seconds=35),
                    vector_engine=self.vector_engine,
                    resource_coordinator=self.resource_coordinator,
                    web_intel=self.web_intel,
                    openclaw_bridge=self.openclaw_bridge,
                    vault_engine=self.vault_engine,
                    beam_engine=self.beam_engine,
                    control_center=self.control_center,
                    token_ledger=self.token_ledger,
                    automation_hub=self.automation_hub,
                    intel_engine=self.intel_engine,
                    system_awareness=self.system_awareness,
                    reminder_service=self.reminder_service,
                    conversation_id=task.conversation_id,
                    turn_id=step.execution_id or step.step_id,
                ):
                    if ev_name == "done" and isinstance(payload, dict) and payload.get("full_text"):
                        full_text = str(payload["full_text"]).strip()
                    elif ev_name == "token" and isinstance(payload, dict) and payload.get("token"):
                        full_text += str(payload["token"])
                if full_text:
                    # Extract numbered/bulleted comparison options into immediate state for ordinal follow-ups
                    import re as _re

                    opts = _re.findall(r"(?:^|\n)\s*(?:\d+[.)]|[-*])\s+\*{0,2}([^:\n*]{3,60})", full_text)
                    if len(opts) >= 2:
                        st.recent_options = [o.strip() for o in opts[:4]]
                    # Mirror completed voice/coordinator turns into canonical chat thread when it already exists
                    try:
                        if task.conversation_id and hasattr(self.ops_engine, "append_chat_turn"):
                            existing_thr = await asyncio.to_thread(self.ops_engine.get_chat_thread, task.conversation_id)
                            if existing_thr is not None:
                                await asyncio.to_thread(
                                    self.ops_engine.append_chat_turn,
                                    task.conversation_id,
                                    "user",
                                    prompt,
                                )
                                await asyncio.to_thread(
                                    self.ops_engine.append_chat_turn,
                                    task.conversation_id,
                                    "assistant",
                                    full_text,
                                )
                    except Exception:
                        pass
                    return {
                        "ok": True,
                        "summary": full_text[:1800],
                        "evidence": {"provider": "friday_chat", "chars": len(full_text)},
                    }
            except Exception as exc:
                return {"ok": False, "error": f"aoi_chat_unavailable: {str(exc)[:140]}"}

            return {"ok": False, "error": "aoi_empty_response"}

        coord.register_executor("bridge.aoi.respond", _execute_aoi_conversation)
        coord.register_executor("bridge.aoi.subcheck", _execute_aoi_conversation)

    # -- trusted identity configuration -------------------------------------

    @property
    def trusted_logins(self) -> frozenset[str]:
        """Tailscale logins allowed to open the panel without pasting a bearer token.

        Configured through ``AOI_TRUSTED_TAILSCALE_LOGINS`` (comma separated). Empty
        means no ingress recognition, which leaves bearer auth as the only way in.
        """
        if self._trusted_logins is not None:
            return self._trusted_logins
        raw = os.getenv("AOI_TRUSTED_TAILSCALE_LOGINS", "")
        logins = frozenset(
            part.strip().lower() for part in raw.split(",") if part.strip()
        )
        self._trusted_logins = logins
        return logins

    @property
    def ingress_assertion_secret(self) -> str:
        """Shared secret proving an identity header came from the trusted ingress.

        Without it, an identity header is just a string any caller can print, so it is
        ignored. With it, only a component that knows the secret can assert a login.
        """
        return os.getenv("AOI_INGRESS_ASSERTION_SECRET", "").strip()

    @property
    def ingress_owner_login(self) -> str:
        """The login to grant when the ingress reports a *successfully authenticated* user.

        Only meaningful for basic auth, where Caddy proves possession of a shared
        password and reports *which* account it accepted. Anyone holding that password is
        already the owner, so a correct username is upgraded to this configured identity
        rather than being compared as-is (the local account name is not an email).
        """
        return os.getenv("AOI_INGRESS_OWNER_ACCOUNT", "").strip().lower()

    def _assertion_is_trusted(self, request: Request, asserted_secret: str | None) -> bool:
        expected = self.ingress_assertion_secret
        if not expected or not asserted_secret:
            return False
        if not hmac.compare_digest(asserted_secret, expected):
            return False
        return self.trust_tailscale_identity

    def _verified_ingress_login(self, request: Request, asserted_secret: str | None) -> str | None:
        """Resolve the owner login from a request the trusted ingress vouched for.

        Two shapes are accepted, both requiring the ingress secret:

        * ``Tailscale-User-Login`` — an identity the ingress *verified upstream* (e.g.
          Tailscale Serve). Used verbatim, subject to the trusted-login allowlist.
        * ``X-AOI-Basic-User`` — the account the ingress authenticated itself with basic
          auth. Mapped to the configured owner identity.

        A bare header therefore never authenticates anything: the secret is the proof,
        and it is held only by the ingress process.
        """
        if not self._assertion_is_trusted(request, asserted_secret):
            return None
        tailscale_login = (request.headers.get("Tailscale-User-Login") or "").strip().lower()
        if tailscale_login and tailscale_login in self.trusted_logins:
            return tailscale_login
        basic_user = (request.headers.get("X-AOI-Basic-User") or "").strip().lower()
        owner_account = self.ingress_owner_login
        if basic_user and owner_account and hmac.compare_digest(basic_user, owner_account):
            return next(iter(self.trusted_logins), basic_user)
        return None

    def _ingress_asserted_login(self, request: Request, asserted_secret: str | None) -> str | None:
        """Backwards-compatible alias for the verified-ingress login."""
        return self._verified_ingress_login(request, asserted_secret)

    def request_principal(
        self,
        request: Request,
        authorization: str | None,
        asserted_secret: str | None,
    ) -> str:
        """Resolve the authenticated principal for this request.

        Returns ``operator``, ``owner`` (valid session), ``discovery``, or ``none``.
        """
        peer = getattr(getattr(request, "client", None), "host", None)
        if authorization:
            if self.api_token:
                exact = f"Bearer {self.api_token}"
                if hmac.compare_digest(authorization.encode("utf-8"), exact.encode("utf-8")):
                    return "operator"
            if self.device_tokens is not None and authorization.startswith("Bearer aoi_dev_"):
                if self.device_tokens.verify_bearer(authorization) is not None:
                    return "owner"
            if self.api_token or authorization.startswith("Bearer aoi_dev_"):
                # A presented-but-wrong credential is an explicit claim; reject outright.
                return "none"
        if not self.api_token and not sessions_enabled() and _peer_is_loopback(peer):
            return "discovery"

        # A valid owner session is durable proof, independent of how it arrived.
        claims = verify_session(request.cookies.get(SESSION_COOKIE))
        if claims is not None:
            return "owner"

        login = self._ingress_asserted_login(request, asserted_secret)
        if login is not None and login.lower() in self.trusted_logins:
            return "owner_ingress"
        return "none"

    # -- request classification ---------------------------------------------

    async def access_level(
        self,
        request: Request,
        authorization: str | None,
        asserted_secret: str | None,
    ) -> str:
        return self.request_principal(request, authorization, asserted_secret)

    async def require_access(
        self,
        request: Request,
        authorization: str | None = Header(default=None),
        ingress_assertion: str | None = Header(default=None, alias="X-AOI-Ingress"),
    ) -> None:
        """Allow any recognized reader: operator, owner session, or verified ingress."""
        if not self.api_token and not sessions_enabled():
            return
        level = self.request_principal(request, authorization, ingress_assertion)
        if level == "none":
            raise HTTPException(status_code=401, detail="Unauthorized")
        if level == "owner_ingress":
            self._attach_session_cookie(request)

    async def require_auth(
        self,
        request: Request,
        authorization: str | None = Header(default=None),
        ingress_assertion: str | None = Header(default=None, alias="X-AOI-Ingress"),
    ) -> None:
        """Require a proven owner (session or operator token), not bare discovery."""
        if not self.api_token and not sessions_enabled():
            return
        level = self.request_principal(request, authorization, ingress_assertion)
        if level in ("none", "discovery"):
            raise HTTPException(status_code=401, detail="Unauthorized")
        if level == "owner_ingress":
            self._attach_session_cookie(request)

    async def require_private_artifact_auth(
        self,
        request: Request,
        authorization: str | None = Header(default=None),
        ingress_assertion: str | None = Header(default=None, alias="X-AOI-Ingress"),
    ) -> None:
        """Private artifact bytes: needs a proven owner, and fails closed unconfigured."""
        if not self.api_token and not sessions_enabled():
            raise HTTPException(
                status_code=503,
                detail="FRIDAY_API_TOKEN must be configured for private artifact delivery routes",
            )
        await self.require_auth(request, authorization, ingress_assertion)

    async def require_privileged(
        self,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> None:
        """Consequential side effects that a stolen session must not be able to trigger.

        Sending over Telegram, rotating engine credentials, or bulk deletion can leak
        data off-device or destroy it, so they stay behind the operator token even when
        the request carries a perfectly valid owner session.

        Fails closed when no token is configured: without one there is no operator to
        authorize a privileged action, and allowing the call would silently open it.
        """
        if not self.api_token:
            raise HTTPException(
                status_code=503,
                detail="FRIDAY_API_TOKEN must be configured for privileged operations",
            )
        exact = f"Bearer {self.api_token}"
        if not authorization or not hmac.compare_digest(
            authorization.encode("utf-8"), exact.encode("utf-8")
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")
        _ = request

    def _attach_session_cookie(self, request: Request) -> None:
        """Mint a session for a just-verified ingress request.

        Done as a side effect of the first verified request so the browser can present
        a durable credential afterwards. ``Secure`` is only set behind TLS, so a plain
        loopback request during testing is not silently rejected.
        """
        login = self.trusted_login_for(request)
        if login is None:
            return
        token = issue_session(login)
        state = getattr(request, "state", None)
        if token and state is not None:
            state.aoi_session_cookie = token

    def trusted_login_for(self, request: Request) -> str | None:
        """The verified login for this request, if any (ingress or session)."""
        claims = verify_session(request.cookies.get(SESSION_COOKIE))
        if claims is not None:
            return claims.login
        return self._verified_ingress_login(request, request.headers.get("X-AOI-Ingress"))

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
