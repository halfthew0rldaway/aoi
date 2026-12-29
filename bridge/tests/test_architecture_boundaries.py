"""Architecture boundary, non-breaking route-contract, and lifecycle guard tests for AOI Bridge."""

from __future__ import annotations

import ast
from pathlib import Path

from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]

DOMAIN_ENGINES = [
    "ai_leaderboard.py",
    "app_context.py",
    "automation_hub.py",
    "beam_engine.py",
    "brain_notes.py",
    "campus_engine.py",
    "chat_attachments.py",
    "compute_mesh.py",
    "control_center.py",
    "conversation_coordinator.py",
    "conversation_models.py",
    "conversation_planning.py",
    "desktop_execution.py",
    "system_awareness.py",
    "google_workspace.py",
    "intel_engine.py",
    "learning_engine.py",
    "openclaw_bridge.py",
    "ops_engine.py",
    "personal_os.py",
    "proactive_engine.py",
    "reminder_service.py",
    "speech_composer.py",
    "token_ledger.py",
    "unified_pos.py",
    "vault_engine.py",
    "vector_engine.py",
    "web_intelligence.py",
]

# Non-breaking contract baseline: detects accidental removal or HTTP method drift
# while permitting intentional future route additions.
REQUIRED_API_CONTRACTS: set[tuple[str, str]] = {
    ("/api/health", "GET"),
    ("/api/pulse", "GET"),
    ("/api/chat/status", "GET"),
    ("/api/chat/stream", "POST"),
    ("/api/chat/threads", "GET"),
    ("/api/artifacts", "POST"),
    ("/api/artifacts/capabilities", "GET"),
    ("/api/artifacts/{artifact_id}/download", "GET"),
    ("/api/ops/telegram/send-document", "POST"),
    ("/api/intel/status", "GET"),
    ("/api/intel/nodes", "GET"),
    ("/api/intel/articles", "GET"),
    ("/api/ops/alerts", "GET"),
    ("/api/ops/kulon", "GET"),
    ("/api/ops/calendar/feed.ics", "GET"),
    ("/api/ops/clipboard", "GET"),
    ("/api/ops/clipboard", "POST"),
    ("/api/learning/status", "GET"),
    ("/api/learning/episodes", "GET"),
    ("/api/learning/facts/archived", "GET"),
    ("/api/learning/facts/{fact_id}/restore", "POST"),
    ("/api/cognitive/identity", "GET"),
    ("/api/mesh/status", "GET"),
    ("/api/web/capabilities", "GET"),
    ("/api/web/cache/stats", "GET"),
    ("/api/web/search", "POST"),
    ("/api/web/fetch", "POST"),
    ("/api/web/research", "POST"),
    ("/api/os/world-state", "GET"),
    ("/api/os/health", "GET"),
    ("/api/openclaw/capabilities", "GET"),
    ("/api/openclaw/refresh", "POST"),
    ("/api/openclaw/invoke", "POST"),
    ("/api/capabilities/registry", "GET"),
    ("/api/openclaw/plugins/{plugin_id}/authorization", "POST"),
    ("/api/openclaw/plugins/{plugin_id}/enabled", "POST"),
    ("/api/capabilities/disable", "POST"),
    ("/api/capabilities/verify", "POST"),
    ("/api/chat/usage", "GET"),
    ("/api/intel/ai-landscape", "GET"),
    ("/api/google/accounts", "GET"),
    ("/api/vault/status", "GET"),
    ("/api/vault/items", "GET"),
    ("/api/vault/items", "POST"),
    ("/api/vault/items/{item_id}/reveal", "POST"),
    ("/api/vault/audit", "GET"),
    ("/api/beam/status", "GET"),
    ("/api/beam/items", "GET"),
    ("/api/beam/uploads/init", "POST"),
    ("/api/beam/snippet", "POST"),
    ("/api/hub/overview", "GET"),
    ("/api/hub/watchers", "GET"),
    ("/api/control/overview", "GET"),
    ("/api/awareness/overview", "GET"),
    ("/api/awareness/changelog", "GET"),
    ("/api/awareness/refresh", "POST"),
    ("/api/control/freeze-all", "POST"),
    ("/api/control/resume-all", "POST"),
}


def test_friday_api_entrypoint_is_thin_and_modular() -> None:
    lines = (BRIDGE_DIR / "friday_api.py").read_text(encoding="utf-8").splitlines()
    assert len(lines) < 260, f"friday_api.py grew back to {len(lines)} lines (expected thin entrypoint <260)"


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


def test_api_route_contracts_and_repeated_lifespan_cycles(tmp_path: Path) -> None:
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
    missing = REQUIRED_API_CONTRACTS - routes
    assert not missing, f"Missing required API contracts: {sorted(missing)}"
    assert len(routes) >= 212, f"Unexpected route drop: found {len(routes)} routes (baseline 212)"

    # Verify single-owner AppContext attached to app.state
    ctx = app.state.ctx
    assert ctx.workspace_dir == tmp_path / "ws"
    assert ctx.intel_engine is not None and ctx.web_intel is not None

    # Repeated lifespan startup/shutdown cycles must stay clean with zero leaked schedulers
    for idx in range(3):
        cycle_app = create_app(workspace_dir=tmp_path / f"ws_cycle_{idx}", live_mode=False)
        with TestClient(cycle_app) as client:
            resp = client.get("/api/health")
            assert resp.status_code == 200 and resp.json()["ok"] is True
