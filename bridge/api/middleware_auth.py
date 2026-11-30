"""ASGI middleware for owner-session cookies.

Kept out of the app factory so ``friday_api.py`` stays a thin, readable entrypoint: the
cookie logic is an authentication concern and belongs with the other auth helpers.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from api.session import SESSION_COOKIE, session_ttl_seconds


class SessionCookieMiddleware(BaseHTTPMiddleware):
    """Attach a session minted during request handling onto the outgoing response.

    Dependencies run after routing and several return plain ``None``, so the cookie is
    only reachable here, where every response passes through. Re-issuing on each verified
    request slides the session forward, so an active browser never re-authenticates.
    """

    async def dispatch(self, request: Request, call_next) -> Response:  # noqa: ANN001
        response = await call_next(request)
        token = getattr(request.state, "aoi_session_cookie", None)
        if token:
            response.set_cookie(
                SESSION_COOKIE,
                token,
                max_age=session_ttl_seconds(),
                httponly=True,
                samesite="lax",
                # Only mark Secure behind TLS so a loopback test client still stores it.
                secure=request.url.scheme == "https",
                path="/",
            )
        return response
