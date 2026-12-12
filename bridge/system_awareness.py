"""AOI / FRIDAY Persistent Operational Self-Awareness & Continuous System Intelligence Engine.

Pure domain engine: NEVER imports `friday_api` or `api.*`.
Persists versioned System Manifests, Infrastructure Manifests, Capability Operational States,
Architecture Relationships, and a deduplicated Chronological Changelog in `memory/system_awareness.db` (WAL, 0600).

Design principles:
- Evidence-grounded: every key fact tracks source, verified_at, verification_method, and confidence.
- Zero-leak: NEVER stores or exposes secrets, tokens, passwords, private keys, or cookies.
- Deterministic & lightweight: zero LLM calls on sync; bounded snapshot history; preserves last valid
  manifest if a sync fails and flags stale warnings honestly.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))
_MAX_SNAPSHOTS = 30
_MAX_CHANGELOG = 200
_MAX_SYNC_RUNS = 80

CAPABILITY_STATES: tuple[str, ...] = (
    "installed",
    "registered",
    "configured",
    "authorized",
    "enabled",
    "healthy",
    "degraded",
    "unavailable",
    "disabled",
    "awaiting_approval",
)

CHANGE_CATEGORIES: tuple[str, ...] = (
    "new_feature",
    "updated_feature",
    "removed_feature",
    "new_integration",
    "integration_config_change",
    "infrastructure_change",
    "dependency_update",
    "security_permission_change",
    "performance_resource_change",
    "bug_fix",
    "breaking_change",
    "temporary_degradation",
)

ARCHITECTURE_RELATIONSHIPS: list[dict[str, Any]] = [
    {
        "id": "chat_pipeline",
        "title": "Friday Chat & Tool Orchestration Pipeline",
        "flow": [
            "Web UI (FridayChatView) / Telegram",
            "Caddy + Tailscale Serve Auth Ingress",
            "FastAPI routes_chat.py",
            "friday_chat.py (Style Mirroring + Simple/Auto/Thinking Mode + Selective Tool Discovery)",
            "Ariaseta LLM Router -> OpenClaw Gateway -> Ollama -> Offline Brain",
            "friday_tools.py (60+ Native & OpenClaw Tools)",
            "SSE Stream + Grounded Citations",
        ],
    },
    {
        "id": "google_workspace_pipeline",
        "title": "Google Workspace & Drive Knowledge Pipeline",
        "flow": [
            "GoogleDriveView (Frontend)",
            "routes_google.py (OAuth 2.0 + PKCE)",
            "google_workspace.py (Sealed Tokens + Drive/Docs/Gmail/Calendar API)",
            "Document Extraction & Selective FTS5 Index",
            "Friday Retrieval + Signed Reference Offers",
        ],
    },
    {
        "id": "vault_security_pipeline",
        "title": "Encrypted Credentials Vault & Renewal Radar",
        "flow": [
            "VaultView / Friday Chat (manage_vault)",
            "vault_engine.py (Fernet PBKDF2-HMAC-SHA256 at rest, 0600)",
            "Zero-Leak Metadata List + Guarded Owner-Only Reveal + Audit Log",
            "automation_hub.py (Renewal & Rotation Radar)",
        ],
    },
    {
        "id": "beam_transfer_pipeline",
        "title": "AOI Beam 2-Way AirDrop (AOI <-> Telegram)",
        "flow": [
            "BeamView (Drop/Paste/Audio) / Friday Chat Attachments",
            "beam_engine.py (4 MB Resumable Chunks + SHA-256 + Quota/TTL)",
            "<=45 MB Direct Telegram Bot API / >45 MB Signed HTTPS Download Link",
            "OpenClaw Inbound Media Sync (Telegram -> AOI)",
        ],
    },
    {
        "id": "control_ops_pipeline",
        "title": "Token Telemetry & Active-Hours Core Ops Control",
        "flow": [
            "ControlCenterView / Friday Chat (manage_aoi_control_and_hub)",
            "token_ledger.py (token_usage.db) + control_center.py (control_center.db)",
            "WIB Active-Hours Window + Daily Token Cap + Freeze-All Kill-Switch",
            "Real Runtime Gating (Personal OS Loop, Intel Scheduler, Playwright Browser)",
        ],
    },
    {
        "id": "memory_vector_pipeline",
        "title": "Cognitive Memory, Intel & Hybrid Semantic Recall",
        "flow": [
            "learning_engine.py (aoi_learning.db) + brain_notes.py (second_brain.db) + intel_engine.py (intel_brain.db)",
            "vector_engine.py (FastEmbed ONNX + Qdrant 127.0.0.1:6333)",
            "cognitive_continuity.py (Salience, Contradictions, Intentions, Open Loops)",
            "Context-Bounded Prompt Rehydration",
        ],
    },
    {
        "id": "self_awareness_pipeline",
        "title": "Operational Self-Awareness & Post-Deploy Sync",
        "flow": [
            "App Startup (lifespan) / Periodic Personal OS Cycle / Manual Refresh",
            "system_awareness.py (Host/OS/Hardware + Git + Tools + Capabilities + OpenClaw)",
            "Snapshot Diff & Deduplicated Changelog (system_awareness.db)",
            "inspect_system_awareness Tool + Targeted Reasoning Context + SystemAwarenessView",
        ],
    },
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fact(
    value: Any,
    *,
    source: str,
    method: str,
    confidence: str = "directly_observed",
    verified_at: str | None = None,
) -> dict[str, Any]:
    return {
        "value": value,
        "source": source,
        "verified_at": verified_at or _now_iso(),
        "verification_method": method,
        "confidence": confidence,
    }


def _safe_cmd(cmd: list[str], *, cwd: Path | None = None, timeout: float = 2.5) -> str:
    try:
        out = subprocess.check_output(
            cmd,
            cwd=str(cwd) if cwd else None,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
        )
        return out.strip()
    except Exception:
        return ""


def _detect_hosting_provider() -> tuple[str, str]:
    """Safely detect cloud/hosting provider from Linux DMI metadata without calling external endpoints."""
    dmi_paths = [
        "/sys/class/dmi/id/sys_vendor",
        "/sys/class/dmi/id/chassis_asset_tag",
        "/sys/class/dmi/id/product_name",
        "/sys/class/dmi/id/board_vendor",
    ]
    joined = []
    for p in dmi_paths:
        try:
            txt = Path(p).read_text(encoding="utf-8", errors="ignore").strip()
            if txt:
                joined.append(txt)
        except Exception:
            continue
    blob = " ".join(joined).lower()
    if "oracle" in blob or "oraclecloud" in blob:
        return "Oracle Cloud Infrastructure (OCI)", "directly_observed"
    if "tencent" in blob or "cvm" in blob:
        return "Tencent Cloud", "directly_observed"
    if "amazon" in blob or "aws" in blob or "ec2" in blob:
        return "Amazon Web Services (AWS)", "directly_observed"
    if "google" in blob or "gce" in blob:
        return "Google Cloud Platform (GCP)", "directly_observed"
    if "digitalocean" in blob:
        return "DigitalOcean", "directly_observed"
    if "hetzner" in blob:
        return "Hetzner Cloud", "directly_observed"
    if "qemu" in blob or "kvm" in blob:
        return "KVM / Cloud Virtual Machine", "directly_observed"
    if joined:
        return joined[0][:80], "directly_observed"
    return "Unknown / Undetected Host", "unknown"


def _read_os_distro() -> str:
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except Exception:
        pass
    return f"{platform.system()} {platform.release()}"


def _read_meminfo() -> dict[str, float]:
    out = {
        "ram_total_gb": 0.0,
        "ram_available_gb": 0.0,
        "ram_used_pct": 0.0,
        "swap_total_gb": 0.0,
        "swap_used_gb": 0.0,
    }
    try:
        vals: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                num = parts[1].strip().split()[0]
                if num.isdigit():
                    vals[parts[0].strip()] = int(num)
        total = vals.get("MemTotal", 0)
        avail = vals.get("MemAvailable", vals.get("MemFree", 0))
        stotal = vals.get("SwapTotal", 0)
        sfree = vals.get("SwapFree", 0)
        if total > 0:
            out["ram_total_gb"] = round(total / (1024 * 1024), 2)
            out["ram_available_gb"] = round(avail / (1024 * 1024), 2)
            out["ram_used_pct"] = round(((total - avail) / total) * 100.0, 1)
        if stotal > 0:
            out["swap_total_gb"] = round(stotal / (1024 * 1024), 2)
            out["swap_used_gb"] = round(max(0, stotal - sfree) / (1024 * 1024), 2)
    except Exception:
        pass
    return out


def _read_cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.lower().startswith(("model name", "hardware")):
                val = line.split(":", 1)[1].strip()
                if val:
                    return val[:80]
    except Exception:
        pass
    return platform.processor() or platform.machine()


def _classify_commit_type(subject: str) -> str:
    s = (subject or "").strip().lower()
    if s.startswith("feat"):
        return "new_feature"
    if s.startswith("fix"):
        return "bug_fix"
    if s.startswith("perf"):
        return "performance_resource_change"
    if s.startswith("sec") or "security" in s or "auth" in s:
        return "security_permission_change"
    if "break" in s or "!:" in s:
        return "breaking_change"
    if "dep" in s or "bump" in s or "upgrade" in s:
        return "dependency_update"
    if "infra" in s or "deploy" in s or "docker" in s or "caddy" in s:
        return "infrastructure_change"
    return "updated_feature"


class SystemAwarenessEngine:
    """Persistent operational self-model, change detector, and changelog engine for AOI / Friday."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        repo_root: Path | str | None = None,
        workspace_dir: Path | str | None = None,
        auto_init: bool = True,
    ) -> None:
        self.db_path = Path(db_path)
        self.repo_root = Path(repo_root) if repo_root else Path(__file__).resolve().parent.parent
        self.workspace_dir = (
            Path(workspace_dir)
            if workspace_dir
            else Path(os.getenv("FRIDAY_WORKSPACE", str(self.db_path.parent.parent)))
        )
        self._lock = threading.RLock()
        self._cached_node_version: str | None = None
        self._schema_ready = False
        if auto_init:
            self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _ensure_schema(self) -> None:
        if self._schema_ready and self.db_path.is_file():
            return
        with self._lock:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS manifest_snapshots (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        git_commit TEXT NOT NULL DEFAULT '',
                        git_branch TEXT NOT NULL DEFAULT '',
                        app_version TEXT NOT NULL DEFAULT '',
                        fingerprint TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'valid',
                        manifest_json TEXT NOT NULL,
                        is_current INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE INDEX IF NOT EXISTS idx_manifest_current ON manifest_snapshots(is_current, id DESC);

                    CREATE TABLE IF NOT EXISTS system_changelog (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        change_id TEXT NOT NULL UNIQUE,
                        dedup_key TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL,
                        source TEXT NOT NULL,
                        change_type TEXT NOT NULL,
                        git_commit TEXT NOT NULL DEFAULT '',
                        summary TEXT NOT NULL,
                        why TEXT NOT NULL DEFAULT '',
                        affected_components_json TEXT NOT NULL DEFAULT '[]',
                        added_capabilities_json TEXT NOT NULL DEFAULT '[]',
                        removed_capabilities_json TEXT NOT NULL DEFAULT '[]',
                        config_changes_json TEXT NOT NULL DEFAULT '[]',
                        verification_status TEXT NOT NULL DEFAULT 'verified',
                        deployment_status TEXT NOT NULL DEFAULT 'active',
                        known_issues TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_changelog_created ON system_changelog(id DESC);

                    CREATE TABLE IF NOT EXISTS sync_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        started_at TEXT NOT NULL,
                        finished_at TEXT NOT NULL,
                        trigger_source TEXT NOT NULL,
                        ok INTEGER NOT NULL DEFAULT 1,
                        duration_ms INTEGER NOT NULL DEFAULT 0,
                        changes_detected INTEGER NOT NULL DEFAULT 0,
                        error TEXT NOT NULL DEFAULT ''
                    );
                    """
                )
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
            self._schema_ready = True

    def _collect_git_metadata(self) -> dict[str, Any]:
        if not (self.repo_root / ".git").exists():
            return {"available": False, "commit": "", "branch": "", "recent_commits": []}
        commit = _safe_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=self.repo_root)
        branch = _safe_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=self.repo_root)
        subject = _safe_cmd(["git", "log", "-1", "--pretty=%s"], cwd=self.repo_root)
        commit_date = _safe_cmd(["git", "log", "-1", "--pretty=%cI"], cwd=self.repo_root)
        raw_log = _safe_cmd(
            ["git", "log", "-n", "8", "--pretty=%h\t%cI\t%s"],
            cwd=self.repo_root,
        )
        recent: list[dict[str, str]] = []
        for line in raw_log.splitlines():
            parts = line.split("\t", 2)
            if len(parts) == 3:
                recent.append({"commit": parts[0], "date": parts[1], "subject": parts[2][:180]})
        return {
            "available": bool(commit),
            "commit": commit,
            "branch": branch,
            "subject": subject[:180],
            "commit_date": commit_date,
            "recent_commits": recent,
        }

    def _collect_app_version(self) -> str:
        pkg = self.repo_root / "package.json"
        if pkg.exists():
            try:
                return str(json.loads(pkg.read_text(encoding="utf-8")).get("version") or "0.1.0")
            except Exception:
                pass
        return "0.1.0"

    def collect_infrastructure_manifest(self) -> dict[str, Any]:
        """Collect live, evidence-grounded hosting, hardware, runtime, and safe network topology."""
        now = _now_iso()
        provider, prov_conf = _detect_hosting_provider()
        mem = _read_meminfo()
        du_total = du_free = du_used_pct = 0.0
        try:
            du = shutil.disk_usage("/")
            du_total = round(du.total / (1024**3), 2)
            du_free = round(du.free / (1024**3), 2)
            du_used_pct = round(((du.total - du.free) / max(1, du.total)) * 100.0, 1)
        except Exception:
            pass

        load_avg = [0.0, 0.0, 0.0]
        try:
            load_avg = [round(x, 2) for x in os.getloadavg()]
        except Exception:
            pass

        ram_pct = mem["ram_used_pct"]
        mem_pressure = "high" if ram_pct >= 85 else "elevated" if ram_pct >= 70 else "nominal"

        if self._cached_node_version is None:
            self._cached_node_version = _safe_cmd(["node", "-v"]) if shutil.which("node") else ""

        services: dict[str, str] = {}
        if shutil.which("systemctl"):
            for svc in ("aoi", "openclaw-gateway", "caddy", "tailscaled", "beszel-agent", "docker"):
                st = _safe_cmd(["systemctl", "is-active", svc], timeout=1.5)
                if st:
                    services[svc] = st

        docker_containers: list[str] = []
        if shutil.which("docker"):
            raw_ps = _safe_cmd(["docker", "ps", "--format", "{{.Names}} ({{.Status}})"], timeout=2.0)
            if raw_ps:
                docker_containers = [line.strip() for line in raw_ps.splitlines() if line.strip()][:12]

        hostname = socket.gethostname()
        arch = platform.machine()
        vcpus = os.cpu_count() or 1
        distro = _read_os_distro()
        kernel = platform.release()

        return {
            "verified_at": now,
            "freshness_policy_seconds": 60,
            "hosting_provider": _fact(provider, source="linux_dmi", method="sysfs_dmi_read", confidence=prov_conf, verified_at=now),
            "hostname": _fact(hostname, source="os", method="socket.gethostname", verified_at=now),
            "os_distro": _fact(distro, source="/etc/os-release", method="file_read", verified_at=now),
            "kernel": _fact(kernel, source="os", method="platform.release", verified_at=now),
            "architecture": _fact(arch, source="os", method="platform.machine", verified_at=now),
            "cpu": {
                "allocated_vcpus": _fact(vcpus, source="os", method="os.cpu_count", verified_at=now),
                "model": _fact(_read_cpu_model(), source="/proc/cpuinfo", method="file_read", verified_at=now),
                "load_avg_1m_5m_15m": _fact(load_avg, source="os", method="os.getloadavg", verified_at=now),
            },
            "memory": {
                "allocated_ram_gb": _fact(mem["ram_total_gb"], source="/proc/meminfo", method="file_read", verified_at=now),
                "available_ram_gb": _fact(mem["ram_available_gb"], source="/proc/meminfo", method="file_read", verified_at=now),
                "used_pct": _fact(ram_pct, source="/proc/meminfo", method="file_read", verified_at=now),
                "pressure": _fact(mem_pressure, source="derived_from_meminfo", method="threshold_check", verified_at=now),
                "swap_total_gb": _fact(mem["swap_total_gb"], source="/proc/meminfo", method="file_read", verified_at=now),
                "swap_used_gb": _fact(mem["swap_used_gb"], source="/proc/meminfo", method="file_read", verified_at=now),
            },
            "storage": {
                "total_gb": _fact(du_total, source="filesystem_root", method="shutil.disk_usage", verified_at=now),
                "free_gb": _fact(du_free, source="filesystem_root", method="shutil.disk_usage", verified_at=now),
                "used_pct": _fact(du_used_pct, source="filesystem_root", method="shutil.disk_usage", verified_at=now),
            },
            "runtimes": {
                "python": platform.python_version(),
                "node": self._cached_node_version or "not_detected",
                "sqlite": sqlite3.sqlite_version,
                "service_manager": "systemd" if shutil.which("systemctl") else "unknown",
            },
            "services": _fact(services, source="systemd", method="systemctl_is_active", verified_at=now),
            "containers": _fact(docker_containers, source="docker", method="docker_ps", verified_at=now),
            "deployment_paths": {
                "repo_root": str(self.repo_root),
                "workspace_dir": str(self.workspace_dir),
            },
            "network_topology": {
                "bridge_bind": f"{os.getenv('FRIDAY_BIND_HOST', '127.0.0.1')}:{os.getenv('FRIDAY_PORT', '18895')}",
                "tailscale_present": bool(shutil.which("tailscale")),
                "caddy_present": bool(shutil.which("caddy")),
                "qdrant_loopback": "127.0.0.1:6333",
                "openclaw_gateway": os.getenv("OPENCLAW_GATEWAY_URL", "http://127.0.0.1:18789"),
            },
            "summary": (
                f"{provider} · {hostname} ({arch}, {vcpus} vCPU, "
                f"{mem['ram_total_gb']} GB RAM [{mem['ram_available_gb']} GB avail, {mem_pressure}], "
                f"{du_total} GB Disk [{du_free} GB free])"
            ),
        }

    def collect_installed_components(self) -> dict[str, Any]:
        """Distinguish installed packages/CLIs from actively used runtime components."""
        now = _now_iso()
        key_python_pkgs = (
            "fastapi", "uvicorn", "pydantic", "httpx", "cryptography",
            "playwright", "qdrant-client", "fastembed", "pypdf", "python-docx",
            "openpyxl", "pillow", "ddgs", "google-genai",
        )
        python_packages: list[dict[str, Any]] = []
        for pkg in key_python_pkgs:
            try:
                ver = importlib.metadata.version(pkg)
                python_packages.append({"name": pkg, "version": ver, "installed": True})
            except importlib.metadata.PackageNotFoundError:
                python_packages.append({"name": pkg, "version": None, "installed": False})

        cli_tools = {
            cmd: bool(shutil.which(cmd))
            for cmd in ("git", "node", "npm", "docker", "caddy", "tailscale", "ffmpeg", "tesseract", "chromium")
        }

        mem_dir = self.workspace_dir / "memory"
        db_files: list[dict[str, Any]] = []
        if mem_dir.exists():
            for p in sorted(mem_dir.glob("*.db")):
                try:
                    db_files.append({"name": p.name, "size_kb": round(p.stat().st_size / 1024.0, 1)})
                except OSError:
                    continue

        frontend_deps_count = 0
        pkg_json = self.repo_root / "package.json"
        if pkg_json.exists():
            try:
                pdata = json.loads(pkg_json.read_text(encoding="utf-8"))
                frontend_deps_count = len(pdata.get("dependencies") or {})
            except Exception:
                pass

        return {
            "verified_at": now,
            "python_packages": python_packages,
            "cli_utilities": cli_tools,
            "active_sqlite_databases": db_files,
            "frontend_dependencies_count": frontend_deps_count,
            "note": "Installed packages/CLIs indicate presence only — operational availability is verified separately in capability_registry.",
        }

    def collect_identity_manifest(self) -> dict[str, Any]:
        """Structured architectural identity without exposing any secrets."""
        llm_url = os.getenv("FRIDAY_LLM_BASE_URL", "https://router.ariaseta.com/v1")
        llm_host = llm_url.split("://")[-1].split("/")[0]
        return {
            "name": "F.R.I.D.A.Y.",
            "platform": "AOI (Personal Tactical OS)",
            "role": "Primary tactical AI orchestration layer with persistent memory, grounded tools, and operational self-awareness.",
            "system_boundaries": {
                "AOI": "Full-stack personal OS (React/Vite frontend + FastAPI modular monolith backend + SQLite/Qdrant stores).",
                "Friday": "Conversational & autonomous reasoning agent operating inside AOI with selective tool discovery.",
                "OpenClaw": "Optional paired local gateway (WebSocket RPC + Telegram channel + authorized external plugins/skills).",
                "External_Services": "Ariaseta LLM Router, Gemini Voice (STT/TTS), Google Workspace OAuth2, Beszel Hub, UNDIRA Kulon.",
            },
            "llm_configuration": {
                "primary_router_host": llm_host,
                "default_model": os.getenv("FRIDAY_LLM_MODEL", "auto"),
                "llm_api_configured": bool(os.getenv("FRIDAY_LLM_API_KEY", "").strip()),
                "gemini_voice_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
                "response_modes": ["simple", "auto", "thinking"],
                "style_mirroring": "deterministic (EN / ID / Mix Indo-Eng)",
            },
            "auth_model": "4-tier owner trust boundary (operator Bearer token, signed HttpOnly aoi_session cookie, Caddy/Tailscale verified ingress, loopback discovery).",
        }

    def collect_capability_registry(
        self,
        *,
        route_paths: list[str] | None = None,
        control_center: Any | None = None,
        openclaw_bridge: Any | None = None,
        vault_engine: Any | None = None,
        beam_engine: Any | None = None,
        automation_hub: Any | None = None,
        google_workspace: Any | None = None,
        vector_engine: Any | None = None,
        intel_engine: Any | None = None,
        compute_mesh: Any | None = None,
        learning_engine: Any | None = None,
    ) -> list[dict[str, Any]]:
        """Build operational capability inventory with explicit 10-state classification."""
        from cognitive_continuity import ARCHITECTURAL_INTENT_CATALOG
        from tools.discovery import TOOL_DOMAIN_MAP
        from tools.schemas import FRIDAY_TOOL_SCHEMAS

        now = _now_iso()
        registered_tools = {
            str((s.get("function") or {}).get("name") or "")
            for s in FRIDAY_TOOL_SCHEMAS
            if (s.get("function") or {}).get("name")
        }

        control_map: dict[str, dict[str, Any]] = {}
        if control_center is not None:
            try:
                for f in control_center.list_features():
                    control_map[str(f.get("feature_id") or "")] = f
            except Exception:
                pass

        browser_env = os.getenv("AOI_BROWSER_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}
        vector_env = os.getenv("AOI_VECTOR_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}

        # Live checks for key integrations
        google_connected = 0
        if google_workspace is not None and hasattr(google_workspace, "get_status"):
            try:
                gst = google_workspace.get_status()
                google_connected = sum(1 for a in (gst.get("accounts") or []) if a.get("connected"))
            except Exception:
                pass

        openclaw_connected = False
        openclaw_plugins = 0
        if openclaw_bridge is not None and hasattr(openclaw_bridge, "get_status"):
            try:
                ost = openclaw_bridge.get_status()
                openclaw_connected = bool(ost.get("connected") or ost.get("gateway_reachable"))
                openclaw_plugins = int(ost.get("authorized_plugins_count") or 0)
            except Exception:
                pass

        items: list[dict[str, Any]] = []
        for entry in ARCHITECTURAL_INTENT_CATALOG:
            cid = str(entry["id"])
            assoc_tools = [t for t in (entry.get("associated_tools") or []) if t in registered_tools]

            # Honest operational state determination (NEVER assume registered == healthy)
            state = "registered"
            state_reason = "Registered in AOI capability catalog."
            verification = "config_derived"

            if cid == "friday_chat":
                if os.getenv("FRIDAY_LLM_API_KEY", "").strip():
                    state, state_reason, verification = "healthy", "Primary LLM router configured and chat pipeline active.", "directly_observed"
                else:
                    state, state_reason, verification = "degraded", "Primary LLM API key not configured; fallback ladder active.", "config_derived"
            elif cid == "credentials_vault":
                if vault_engine is not None:
                    state, state_reason, verification = "healthy", "Encrypted Fernet Vault engine initialized and reachable.", "directly_observed"
                else:
                    state, state_reason = "unavailable", "Vault engine not initialized."
            elif cid == "aoi_beam":
                if beam_engine is not None:
                    has_tg = bool(os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
                    state = "healthy" if has_tg else "degraded"
                    state_reason = (
                        "Beam storage + Telegram 2-way delivery configured."
                        if has_tg
                        else "Beam local drop active, but TELEGRAM_BOT_TOKEN not configured."
                    )
                    verification = "directly_observed"
                else:
                    state, state_reason = "unavailable", "Beam engine not initialized."
            elif cid == "token_ops_control":
                if control_center is not None:
                    state, state_reason, verification = "healthy", "Control Center engine gating live schedules and token caps.", "directly_observed"
                else:
                    state, state_reason = "unavailable", "Control Center not initialized."
            elif cid == "automation_hub":
                if automation_hub is not None:
                    state, state_reason, verification = "healthy", "Automation Hub initialized (Fleet, Renewals, Watchers, Kulon 24/7).", "directly_observed"
                else:
                    state, state_reason = "unavailable", "Automation Hub not initialized."
            elif cid == "web_intelligence":
                if not browser_env:
                    state, state_reason, verification = "degraded", "HTTP web search/fetch enabled; Playwright headless browser paused.", "directly_observed"
                else:
                    state, state_reason, verification = "enabled", "Web search/fetch + on-demand Playwright browser enabled.", "config_derived"
            elif cid == "google_workspace":
                if google_connected > 0:
                    state, state_reason, verification = "authorized", f"{google_connected} Google account(s) OAuth-connected.", "directly_observed"
                elif os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip():
                    state, state_reason, verification = "awaiting_approval", "OAuth client configured, awaiting user sign-in/authorization.", "config_derived"
                else:
                    state, state_reason, verification = "configured", "Google Workspace module installed; OAuth client not configured.", "config_derived"
            elif cid == "intel_watchtower":
                ic = control_map.get("intel_crawler")
                if ic and not ic.get("enabled", True):
                    state, state_reason, verification = "disabled", "Intel crawler paused in Token & Ops Control.", "directly_observed"
                elif intel_engine is not None:
                    state, state_reason, verification = "healthy", "Intel Engine active with watchlists & lifecycle DB.", "directly_observed"
            elif cid == "cognitive_memory":
                if learning_engine is not None:
                    state, state_reason, verification = "healthy", "SQLite episodic/semantic memory + vector sync active." if vector_env else "SQLite memory active; vector sync disabled.", "directly_observed"
            elif cid == "compute_mesh":
                online = 0
                if compute_mesh is not None and hasattr(compute_mesh, "list_workers"):
                    try:
                        online = sum(1 for w in compute_mesh.list_workers() if w.get("online"))
                    except Exception:
                        pass
                state = "healthy" if online > 0 else "degraded"
                state_reason = f"{online} local Compute Mesh worker(s) online (opportunistic)."
                verification = "directly_observed"
            elif cid == "openclaw_bridge":
                state = "healthy" if openclaw_connected else "unavailable"
                state_reason = f"OpenClaw Gateway {'connected' if openclaw_connected else 'unreachable'} ({openclaw_plugins} authorized plugins)."
                verification = "directly_observed"
            else:
                state = "enabled" if assoc_tools else "installed"
                state_reason = f"{len(assoc_tools)} tool(s) registered in active schema."

            items.append(
                {
                    "id": cid,
                    "label": entry["label"],
                    "category": entry["category"],
                    "purpose": entry["purpose"],
                    "authoritative_owner": entry["authoritative_owner"],
                    "execution_environment": entry["execution_environment"],
                    "operational_state": state,
                    "state_reason": state_reason,
                    "verification_method": verification,
                    "verified_at": now,
                    "associated_tools": assoc_tools,
                    "constraints": entry.get("constraints") or [],
                    "fallback": entry.get("fallback") or "",
                }
            )

        # Also surface any newly registered tool not explicitly listed in AOI_CAPABILITY_CATALOG
        cataloged_tools = {t for item in items for t in item["associated_tools"]}
        uncataloged = sorted(registered_tools - cataloged_tools)
        if uncataloged:
            items.append(
                {
                    "id": "auto_discovered_tools",
                    "label": f"Auto-Discovered Native Tools ({len(uncataloged)})",
                    "category": "auto_discovered",
                    "purpose": "Tools registered in FRIDAY_TOOL_SCHEMAS automatically detected by self-scan.",
                    "authoritative_owner": "bridge/tools/schemas.py",
                    "execution_environment": "vps_immediate",
                    "operational_state": "registered",
                    "state_reason": f"Automatically detected {len(uncataloged)} additional registered native tool(s).",
                    "verification_method": "directly_observed",
                    "verified_at": now,
                    "associated_tools": uncataloged,
                    "constraints": [],
                    "fallback": "",
                }
            )

        # Attach route count summary on self-awareness entry
        items.append(
            {
                "id": "system_self_awareness",
                "label": "Operational Self-Awareness & Continuous System Intelligence",
                "category": "operations",
                "purpose": "Persistent versioned self-model, live host/capability introspection, automatic diff changelog, and reasoning integration.",
                "authoritative_owner": "bridge/system_awareness.py",
                "execution_environment": "vps_immediate",
                "operational_state": "healthy",
                "state_reason": f"Active with {len(registered_tools)} native tools and {len(route_paths or [])} API routes indexed.",
                "verification_method": "directly_observed",
                "verified_at": now,
                "associated_tools": [t for t in ("inspect_system_awareness", "inspect_aoi_capabilities") if t in registered_tools],
                "constraints": ["Read-only self-inspection; never auto-grants permissions or exposes secrets."],
                "fallback": "Preserves last valid manifest snapshot if synchronization fails.",
            }
        )
        return items

    def get_current_manifest(self) -> dict[str, Any] | None:
        self._ensure_schema()
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM manifest_snapshots WHERE is_current = 1 ORDER BY id DESC LIMIT 1"
                ).fetchone()
                if not row:
                    return None
                data = json.loads(row["manifest_json"])
                data["_snapshot_id"] = row["id"]
                data["_snapshot_created_at"] = row["created_at"]
                return data

    def reconcile(
        self,
        *,
        trigger: str = "manual",
        route_paths: list[str] | None = None,
        control_center: Any | None = None,
        openclaw_bridge: Any | None = None,
        vault_engine: Any | None = None,
        beam_engine: Any | None = None,
        automation_hub: Any | None = None,
        google_workspace: Any | None = None,
        vector_engine: Any | None = None,
        intel_engine: Any | None = None,
        compute_mesh: Any | None = None,
        learning_engine: Any | None = None,
    ) -> dict[str, Any]:
        """Run deterministic introspection, diff against previous manifest, record changelog, and persist."""
        self._ensure_schema()
        started_at = _now_iso()
        t0 = time.monotonic()
        try:
            git_meta = self._collect_git_metadata()
            app_version = self._collect_app_version()
            identity = self.collect_identity_manifest()
            infra = self.collect_infrastructure_manifest()
            installed = self.collect_installed_components()
            capabilities = self.collect_capability_registry(
                route_paths=route_paths,
                control_center=control_center,
                openclaw_bridge=openclaw_bridge,
                vault_engine=vault_engine,
                beam_engine=beam_engine,
                automation_hub=automation_hub,
                google_workspace=google_workspace,
                vector_engine=vector_engine,
                intel_engine=intel_engine,
                compute_mesh=compute_mesh,
                learning_engine=learning_engine,
            )

            from tools.schemas import FRIDAY_TOOL_SCHEMAS

            tool_names = sorted(
                str((s.get("function") or {}).get("name") or "")
                for s in FRIDAY_TOOL_SCHEMAS
                if (s.get("function") or {}).get("name")
            )

            manifest: dict[str, Any] = {
                "generated_at": _now_iso(),
                "trigger": trigger,
                "app_version": app_version,
                "git": git_meta,
                "identity": identity,
                "infrastructure": infra,
                "installed_components": installed,
                "capabilities": capabilities,
                "registered_tools": tool_names,
                "api_routes_count": len(route_paths or []),
                "architecture_relationships": ARCHITECTURE_RELATIONSHIPS,
                "known_limitations": [
                    "Local Compute Mesh workers (Fedora/Windows) are opportunistic and may be offline.",
                    "Playwright headless browser is on-demand only and never kept permanently resident.",
                    "Self-awareness tools are strictly read-only and never auto-mutate code, permissions, or deployments.",
                ],
            }

            # Stable structural fingerprint (excludes volatile CPU load / free RAM % so normal load fluctuations don't spam changelog)
            structural_sig = {
                "commit": git_meta.get("commit", ""),
                "version": app_version,
                "host": infra["hostname"]["value"],
                "arch": infra["architecture"]["value"],
                "ram_total": infra["memory"]["allocated_ram_gb"]["value"],
                "vcpus": infra["cpu"]["allocated_vcpus"]["value"],
                "tools": tool_names,
                "cap_states": {c["id"]: c["operational_state"] for c in capabilities},
            }
            fingerprint = hashlib.sha256(json.dumps(structural_sig, sort_keys=True).encode("utf-8")).hexdigest()[:24]

            prev = self.get_current_manifest()
            changes_recorded = self._diff_and_record_changes(prev, manifest, trigger=trigger)

            with self._lock:
                with self._connect() as conn:
                    conn.execute("UPDATE manifest_snapshots SET is_current = 0 WHERE is_current = 1")
                    conn.execute(
                        """
                        INSERT INTO manifest_snapshots
                            (created_at, git_commit, git_branch, app_version, fingerprint, status, manifest_json, is_current)
                        VALUES (?, ?, ?, ?, ?, 'valid', ?, 1)
                        """,
                        (
                            manifest["generated_at"],
                            git_meta.get("commit", ""),
                            git_meta.get("branch", ""),
                            app_version,
                            fingerprint,
                            json.dumps(manifest, ensure_ascii=False),
                        ),
                    )
                    # Prune old snapshots beyond retention limit
                    conn.execute(
                        f"DELETE FROM manifest_snapshots WHERE id NOT IN (SELECT id FROM manifest_snapshots ORDER BY id DESC LIMIT {_MAX_SNAPSHOTS})"
                    )
                    dur_ms = int((time.monotonic() - t0) * 1000)
                    conn.execute(
                        """
                        INSERT INTO sync_runs (started_at, finished_at, trigger_source, ok, duration_ms, changes_detected, error)
                        VALUES (?, ?, ?, 1, ?, ?, '')
                        """,
                        (started_at, _now_iso(), trigger, dur_ms, changes_recorded),
                    )
                    conn.execute(
                        f"DELETE FROM sync_runs WHERE id NOT IN (SELECT id FROM sync_runs ORDER BY id DESC LIMIT {_MAX_SYNC_RUNS})"
                    )

            return {
                "ok": True,
                "trigger": trigger,
                "fingerprint": fingerprint,
                "changes_detected": changes_recorded,
                "manifest": manifest,
            }
        except Exception as exc:
            # Safeguard: preserve last known valid manifest and record failed sync honestly
            dur_ms = int((time.monotonic() - t0) * 1000)
            with self._lock:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO sync_runs (started_at, finished_at, trigger_source, ok, duration_ms, changes_detected, error)
                        VALUES (?, ?, ?, 0, ?, 0, ?)
                        """,
                        (started_at, _now_iso(), trigger, dur_ms, str(exc)[:300]),
                    )
            return {
                "ok": False,
                "trigger": trigger,
                "error": str(exc),
                "preserved_last_valid_manifest": self.get_current_manifest() is not None,
            }

    def _insert_changelog_dedup(
        self,
        *,
        dedup_key: str,
        source: str,
        change_type: str,
        git_commit: str,
        summary: str,
        why: str = "",
        affected: list[str] | None = None,
        added: list[str] | None = None,
        removed: list[str] | None = None,
        config_changes: list[str] | None = None,
        verification_status: str = "verified",
        deployment_status: str = "active",
        known_issues: str = "",
    ) -> bool:
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO system_changelog
                        (change_id, dedup_key, created_at, source, change_type, git_commit, summary, why,
                         affected_components_json, added_capabilities_json, removed_capabilities_json,
                         config_changes_json, verification_status, deployment_status, known_issues)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"chg_{uuid.uuid4().hex[:10]}",
                        dedup_key,
                        _now_iso(),
                        source,
                        change_type if change_type in CHANGE_CATEGORIES else "updated_feature",
                        git_commit,
                        summary[:300],
                        why[:300],
                        json.dumps(affected or [], ensure_ascii=False),
                        json.dumps(added or [], ensure_ascii=False),
                        json.dumps(removed or [], ensure_ascii=False),
                        json.dumps(config_changes or [], ensure_ascii=False),
                        verification_status,
                        deployment_status,
                        known_issues[:240],
                    ),
                )
                conn.execute(
                    f"DELETE FROM system_changelog WHERE id NOT IN (SELECT id FROM system_changelog ORDER BY id DESC LIMIT {_MAX_CHANGELOG})"
                )
                return cur.rowcount > 0

    def _diff_and_record_changes(
        self,
        prev: dict[str, Any] | None,
        curr: dict[str, Any],
        *,
        trigger: str,
    ) -> int:
        recorded = 0
        git_curr = curr.get("git") or {}
        commit_curr = str(git_curr.get("commit") or "")

        # On first initialization, seed recent git commits as historical deployment entries (deduplicated)
        if prev is None:
            if self._insert_changelog_dedup(
                dedup_key=f"init:{commit_curr}:{curr['infrastructure']['hostname']['value']}",
                source=trigger,
                change_type="new_feature",
                git_commit=commit_curr,
                summary=f"Initialized Operational Self-Awareness on {curr['infrastructure']['summary']}",
                why="Baseline system manifest captured on startup/sync.",
                affected=["system_awareness", "capability_registry", "infrastructure"],
                added=[c["id"] for c in curr.get("capabilities") or []],
            ):
                recorded += 1
            for rc in (git_curr.get("recent_commits") or [])[:5]:
                c_sha = str(rc.get("commit") or "")
                c_subj = str(rc.get("subject") or "")
                if c_sha and c_subj:
                    if self._insert_changelog_dedup(
                        dedup_key=f"git_commit:{c_sha}",
                        source="git_history",
                        change_type=_classify_commit_type(c_subj),
                        git_commit=c_sha,
                        summary=c_subj,
                        why=f"Committed at {rc.get('date', '')}",
                        affected=["aoi_repo"],
                    ):
                        recorded += 1
            return recorded

        # 1. Deployment / Git commit change
        prev_commit = str((prev.get("git") or {}).get("commit") or "")
        if commit_curr and commit_curr != prev_commit:
            subj = str(git_curr.get("subject") or f"Deployed commit {commit_curr}")
            if self._insert_changelog_dedup(
                dedup_key=f"deploy:{prev_commit}->{commit_curr}",
                source=trigger,
                change_type=_classify_commit_type(subj),
                git_commit=commit_curr,
                summary=f"Deployment updated ({prev_commit or 'none'} -> {commit_curr}): {subj}",
                why="Detected new git HEAD on reconciliation.",
                affected=["deployment", "aoi_repo"],
            ):
                recorded += 1

        # 2. Capability additions, removals, or state changes
        prev_caps = {c["id"]: c for c in (prev.get("capabilities") or [])}
        curr_caps = {c["id"]: c for c in (curr.get("capabilities") or [])}
        added_caps = sorted(set(curr_caps) - set(prev_caps))
        removed_caps = sorted(set(prev_caps) - set(curr_caps))
        if added_caps:
            if self._insert_changelog_dedup(
                dedup_key=f"caps_add:{commit_curr}:{','.join(added_caps)}",
                source=trigger,
                change_type="new_feature",
                git_commit=commit_curr,
                summary=f"Discovered {len(added_caps)} new capability(ies): {', '.join(added_caps)}",
                affected=added_caps,
                added=added_caps,
            ):
                recorded += 1
        if removed_caps:
            if self._insert_changelog_dedup(
                dedup_key=f"caps_rem:{commit_curr}:{','.join(removed_caps)}",
                source=trigger,
                change_type="removed_feature",
                git_commit=commit_curr,
                summary=f"Removed {len(removed_caps)} capability(ies): {', '.join(removed_caps)}",
                affected=removed_caps,
                removed=removed_caps,
            ):
                recorded += 1

        state_changes = [
            f"{cid}: {prev_caps[cid]['operational_state']} -> {curr_caps[cid]['operational_state']}"
            for cid in sorted(set(prev_caps) & set(curr_caps))
            if prev_caps[cid].get("operational_state") != curr_caps[cid].get("operational_state")
        ]
        if state_changes:
            degraded = any("-> degraded" in s or "-> unavailable" in s for s in state_changes)
            if self._insert_changelog_dedup(
                dedup_key=f"cap_state:{commit_curr}:{hashlib.sha1('|'.join(state_changes).encode()).hexdigest()[:12]}",
                source=trigger,
                change_type="temporary_degradation" if degraded else "integration_config_change",
                git_commit=commit_curr,
                summary=f"Capability operational state changed: {'; '.join(state_changes[:4])}",
                affected=[s.split(":")[0] for s in state_changes],
                config_changes=state_changes,
            ):
                recorded += 1

        # 3. Registered tool changes
        prev_tools = set(prev.get("registered_tools") or [])
        curr_tools = set(curr.get("registered_tools") or [])
        added_tools = sorted(curr_tools - prev_tools)
        removed_tools = sorted(prev_tools - curr_tools)
        if added_tools or removed_tools:
            if self._insert_changelog_dedup(
                dedup_key=f"tools:{commit_curr}:{','.join(added_tools)}:{','.join(removed_tools)}",
                source=trigger,
                change_type="new_integration" if added_tools else "removed_feature",
                git_commit=commit_curr,
                summary=(
                    f"Tool registry updated (+{len(added_tools)} / -{len(removed_tools)}): "
                    f"{', '.join(added_tools[:5] or removed_tools[:5])}"
                ),
                affected=["friday_tools"],
                added=added_tools,
                removed=removed_tools,
            ):
                recorded += 1

        # 4. Infrastructure allocation changes (host, arch, RAM, vCPU)
        p_inf = prev.get("infrastructure") or {}
        c_inf = curr.get("infrastructure") or {}
        p_hw = (
            (p_inf.get("hostname") or {}).get("value"),
            (p_inf.get("architecture") or {}).get("value"),
            ((p_inf.get("memory") or {}).get("allocated_ram_gb") or {}).get("value"),
            ((p_inf.get("cpu") or {}).get("allocated_vcpus") or {}).get("value"),
        )
        c_hw = (
            (c_inf.get("hostname") or {}).get("value"),
            (c_inf.get("architecture") or {}).get("value"),
            ((c_inf.get("memory") or {}).get("allocated_ram_gb") or {}).get("value"),
            ((c_inf.get("cpu") or {}).get("allocated_vcpus") or {}).get("value"),
        )
        if p_hw != c_hw:
            if self._insert_changelog_dedup(
                dedup_key=f"infra:{p_hw}->{c_hw}",
                source=trigger,
                change_type="infrastructure_change",
                git_commit=commit_curr,
                summary=f"Hosting environment changed to {c_inf.get('summary', '')}",
                why="Hardware or host migration detected.",
                affected=["infrastructure", "host"],
            ):
                recorded += 1

        return recorded

    def list_changelog(self, *, limit: int = 30, change_type: str = "") -> list[dict[str, Any]]:
        self._ensure_schema()
        lim = max(1, min(100, int(limit or 30)))
        with self._lock:
            with self._connect() as conn:
                if change_type:
                    rows = conn.execute(
                        "SELECT * FROM system_changelog WHERE change_type = ? ORDER BY id DESC LIMIT ?",
                        (change_type, lim),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM system_changelog ORDER BY id DESC LIMIT ?",
                        (lim,),
                    ).fetchall()
                out: list[dict[str, Any]] = []
                for r in rows:
                    out.append(
                        {
                            "id": r["id"],
                            "change_id": r["change_id"],
                            "created_at": r["created_at"],
                            "source": r["source"],
                            "change_type": r["change_type"],
                            "git_commit": r["git_commit"],
                            "summary": r["summary"],
                            "why": r["why"],
                            "affected_components": json.loads(r["affected_components_json"] or "[]"),
                            "added_capabilities": json.loads(r["added_capabilities_json"] or "[]"),
                            "removed_capabilities": json.loads(r["removed_capabilities_json"] or "[]"),
                            "config_changes": json.loads(r["config_changes_json"] or "[]"),
                            "verification_status": r["verification_status"],
                            "deployment_status": r["deployment_status"],
                            "known_issues": r["known_issues"],
                        }
                    )
                return out

    def get_awareness_health(self) -> dict[str, Any]:
        self._ensure_schema()
        with self._lock:
            with self._connect() as conn:
                last_ok = conn.execute(
                    "SELECT * FROM sync_runs WHERE ok = 1 ORDER BY id DESC LIMIT 1"
                ).fetchone()
                last_fail = conn.execute(
                    "SELECT * FROM sync_runs WHERE ok = 0 ORDER BY id DESC LIMIT 1"
                ).fetchone()
                failed_24h = conn.execute(
                    "SELECT COUNT(*) FROM sync_runs WHERE ok = 0 AND started_at >= ?",
                    ((datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds"),),
                ).fetchone()[0]
                snap_count = conn.execute("SELECT COUNT(*) FROM manifest_snapshots").fetchone()[0]
                chg_count = conn.execute("SELECT COUNT(*) FROM system_changelog").fetchone()[0]

        last_refresh = last_ok["finished_at"] if last_ok else None
        stale_warning = False
        stale_reason = ""
        if not last_refresh:
            stale_warning = True
            stale_reason = "No successful synchronization recorded yet."
        else:
            try:
                dt = datetime.fromisoformat(last_refresh)
                age_min = (datetime.now(timezone.utc) - dt).total_seconds() / 60.0
                if age_min > 120:
                    stale_warning = True
                    stale_reason = f"Manifest last refreshed {int(age_min)} minutes ago."
            except Exception:
                pass
        if last_fail and (not last_ok or last_fail["id"] > last_ok["id"]):
            stale_warning = True
            stale_reason = f"Most recent sync failed ({last_fail['error'][:120]}); serving last known valid manifest."

        return {
            "last_manifest_refresh": last_refresh,
            "last_sync_duration_ms": last_ok["duration_ms"] if last_ok else 0,
            "last_sync_trigger": last_ok["trigger_source"] if last_ok else "",
            "failed_syncs_24h": int(failed_24h or 0),
            "last_error": last_fail["error"] if last_fail else "",
            "snapshots_retained": int(snap_count or 0),
            "changelog_entries": int(chg_count or 0),
            "stale_warning": stale_warning,
            "stale_reason": stale_reason,
        }

    def get_overview(self) -> dict[str, Any]:
        manifest = self.get_current_manifest()
        if manifest is None:
            res = self.reconcile(trigger="lazy_init")
            manifest = res.get("manifest") or {}
        return {
            "ok": True,
            "manifest": manifest,
            "awareness_health": self.get_awareness_health(),
            "recent_changelog": self.list_changelog(limit=25),
        }

    def build_targeted_prompt_summary(self) -> str:
        """Compact 5-line verified self-model summary for targeted injection into Friday's reasoning."""
        manifest = self.get_current_manifest()
        if not manifest:
            return ""
        infra = manifest.get("infrastructure") or {}
        git = manifest.get("git") or {}
        caps = manifest.get("capabilities") or []
        healthy_cnt = sum(1 for c in caps if c.get("operational_state") in {"healthy", "enabled", "authorized"})
        degraded = [f"{c['id']}({c['operational_state']})" for c in caps if c.get("operational_state") in {"degraded", "unavailable", "awaiting_approval", "disabled"}]
        recent = self.list_changelog(limit=3)
        recent_str = " | ".join(f"{r['git_commit'] or r['change_type']}: {r['summary'][:70]}" for r in recent)
        return (
            "\n\n[VERIFIED OPERATIONAL SELF-MODEL]\n"
            f"- Host: {infra.get('summary', 'unknown')} | App v{manifest.get('app_version', '?')} (commit {git.get('commit', '?')})\n"
            f"- Capabilities: {healthy_cnt}/{len(caps)} operational ({len(manifest.get('registered_tools') or [])} native tools)"
            + (f" | Non-healthy: {', '.join(degraded[:5])}" if degraded else "")
            + "\n"
            + (f"- Recent verified changes: {recent_str}\n" if recent_str else "")
            + "- Use `inspect_system_awareness` for deeper host, dependency, capability state, or full changelog details."
        )
