"""Architecture boundary, route-parity, and dependency-direction guard tests for AOI Bridge."""

from __future__ import annotations

import ast
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]

DOMAIN_ENGINES = [
    "brain_notes.py",
    "campus_engine.py",
    "compute_mesh.py",
    "intel_engine.py",
    "learning_engine.py",
    "ops_engine.py",
    "personal_os.py",
    "proactive_engine.py",
    "vector_engine.py",
    "web_intelligence.py",
]


def test_friday_api_entrypoint_is_thin_and_modular() -> None:
    lines = (BRIDGE_DIR / "friday_api.py").read_text(encoding="utf-8").splitlines()
    assert len(lines) < 250, f"friday_api.py grew back to {len(lines)} lines (expected thin entrypoint <250)"


def test_domain_engines_do_not_import_http_transport_layer() -> None:
    forbidden = {"friday_api", "api"}
    for fname in DOMAIN_ENGINES:
        path = BRIDGE_DIR / fname
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    assert top not in forbidden, f"Domain module {fname} imports transport module '{alias.name}'"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                assert top not in forbidden, f"Domain module {fname} imports from transport module '{node.module}'"


def test_full_api_route_parity_and_single_app_context(tmp_path: Path) -> None:
    from friday_api import create_app

    app = create_app(workspace_dir=tmp_path / "ws", live_mode=False)
    schema = app.openapi()
    routes = {
        (path, method.upper())
        for path, ops in schema.get("paths", {}).items()
        if path.startswith("/api")
        for method in ops.keys()
        if method.lower() in {"get", "post", "put", "delete", "patch"}
    }
    # Baseline had exactly 212 API (path, method) endpoints across all 9 domain routers
    assert len(routes) == 212, f"Expected 212 API routes, found {len(routes)}"

    # Spot-check critical routes across every domain router
    paths = {p for p, _ in routes}
    for required in (
        "/api/health",
        "/api/chat/stream",
        "/api/artifacts",
        "/api/ops/telegram/send-document",
        "/api/intel/status",
        "/api/ops/alerts",
        "/api/learning/status",
        "/api/cognitive/identity",
        "/api/mesh/status",
        "/api/web/search",
        "/api/web/research",
        "/api/os/world-state",
    ):
        assert required in paths, f"Missing required route: {required}"

    # Verify single-owner AppContext attached to app.state
    ctx = app.state.ctx
    assert ctx.workspace_dir == tmp_path / "ws"
    assert ctx.intel_engine is not None and ctx.web_intel is not None
