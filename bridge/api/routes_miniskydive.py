"""Domain APIRouter module: routes_miniskydive (Optional, Default-OFF MiniSkydive Integration).

All business logic, policy enforcement, and sidecar lifecycle live in `/integrations/miniskydive/`.
When `FRIDAY_MINISKYDIVE_ENABLED` is unset or false, zero background processes spawn and all
existing AOI/Friday behavior remains completely unchanged.
"""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi import APIRouter

from api.context import AppContext

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from integrations.miniskydive.bridge import build_miniskydive_router  # noqa: E402


def build_router(ctx: AppContext) -> APIRouter:
    router, runtime = build_miniskydive_router(
        require_auth=ctx.require_auth,
        require_privileged=ctx.require_privileged,
    )
    app_state = getattr(ctx, "_app_state", None)
    if app_state is not None:
        app_state.miniskydive_runtime = runtime
    return router
