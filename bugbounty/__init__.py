"""Isolated Bug Bounty Research Engine — Friday/AOI modular subsystem.

Does NOT depend on Friday HTTP transport (`friday_api` / `api.*`) and keeps its
database, policy enforcement, findings, and evidence isolated from AOI memory.
"""

from __future__ import annotations

import os
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parent


def is_module_enabled() -> bool:
    raw = os.getenv("AOI_BUGBOUNTY_ENABLED", "true").strip().lower()
    return raw in {"1", "true", "yes", "on"}


__all__ = ["MODULE_ROOT", "is_module_enabled"]
