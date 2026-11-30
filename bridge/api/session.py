"""Short-lived signed owner sessions.

A browser that has been recognized by a verified ingress receives an HttpOnly cookie
instead of a bearer token. Keeping the bridge token out of JavaScript is a security
requirement, so the cookie must carry its own verifiable proof rather than a lookup
the browser could reuse elsewhere.

The format is deliberately boring: ``base64url(payload).base64url(hmac_sha256)`` with
a timestamped payload. That makes it stateless (no session table to corrupt, expire, or
lose on restart), self-contained, and cheap to verify. Rotation of the signing key
invalidates every outstanding session at once, which is the behaviour we want for a
single-owner panel.

Security properties, each covered by a test:

* The signature is compared in constant time.
* The payload is bound to the signing key, so a modified timestamp or identity breaks
  the signature rather than silently extending the session.
* Expiry is enforced server-side; the cookie's own ``Max-Age`` is convenience only.
* The cookie is ``HttpOnly``, ``SameSite=Lax``, and ``Secure`` when the request arrived
  over TLS, so it cannot be read by scripts or sent cross-site on writes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass

SESSION_COOKIE = "aoi_session"
#: Sessions are short enough that a leaked cookie ages out quickly, and long enough that
#: a working day does not need re-authentication. The ingress re-mints it on every
#: verified request, so an active session slides forward without user action.
DEFAULT_SESSION_TTL_SECONDS = 12 * 60 * 60


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


@dataclass(frozen=True)
class SessionClaims:
    login: str
    issued_at: int
    expires_at: int


def session_ttl_seconds() -> int:
    try:
        value = int(os.getenv("AOI_SESSION_TTL_SECONDS", str(DEFAULT_SESSION_TTL_SECONDS)))
    except ValueError:
        return DEFAULT_SESSION_TTL_SECONDS
    return value if value > 0 else DEFAULT_SESSION_TTL_SECONDS


def _signing_keys() -> list[str]:
    """Return acceptable session signing keys, newest first.

    ``AOI_SESSION_SIGNING_KEY`` is the active key. ``AOI_SESSION_PREVIOUS_KEY`` may be
    set briefly during a rotation so live sessions are not all dropped at once.
    """
    keys = []
    for name in ("AOI_SESSION_SIGNING_KEY", "AOI_SESSION_PREVIOUS_KEY"):
        value = os.getenv(name, "").strip()
        if value:
            keys.append(value)
    return keys


def sessions_enabled() -> bool:
    return bool(_signing_keys())


def _sign(payload: bytes, key: str) -> str:
    return _b64e(hmac.new(key.encode("utf-8"), payload, hashlib.sha256).digest())


def issue_session(login: str, *, now: float | None = None) -> str | None:
    """Mint a signed session string for a verified login, or None if unconfigured."""
    keys = _signing_keys()
    normalized = (login or "").strip().lower()
    if not keys or not normalized:
        return None
    issued = int(now if now is not None else time.time())
    payload = json.dumps(
        {"sub": normalized, "iat": issued, "exp": issued + session_ttl_seconds()},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return f"{_b64e(payload)}.{_sign(payload, keys[0])}"


def verify_session(token: str | None, *, now: float | None = None) -> SessionClaims | None:
    """Validate a session string and return its claims, or None if unusable.

    Every failure mode — malformed, unsigned, expired, wrong key — returns None. The
    caller must not be able to distinguish them, so no detail is propagated.
    """
    keys = _signing_keys()
    if not keys or not token:
        return None
    try:
        payload_b64, signature = token.split(".", 1)
    except ValueError:
        return None
    try:
        payload = _b64d(payload_b64)
    except Exception:
        return None

    matched = False
    for key in keys:
        # Constant-time check against every acceptable key: the newest key signs, but a
        # previous key must keep recently minted sessions alive through a rotation.
        if hmac.compare_digest(signature, _sign(payload, key)):
            matched = True
            break
    if not matched:
        return None

    try:
        data = json.loads(payload)
        claims = SessionClaims(
            login=str(data["sub"]),
            issued_at=int(data["iat"]),
            expires_at=int(data["exp"]),
        )
    except (ValueError, KeyError, TypeError):
        return None

    current = now if now is not None else time.time()
    if claims.expires_at <= current:
        return None
    if claims.issued_at > current + 300:
        # A timestamp far in the future means the clock or the payload is wrong.
        return None
    return claims
