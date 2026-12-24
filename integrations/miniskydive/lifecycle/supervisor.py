"""Lazy process supervisor for an optional local MiniSkydive sidecar daemon.

Never spawns anything when FRIDAY_MINISKYDIVE_ENABLED is False.
Cleanly terminates any spawned child process when disabled or stopped so zero orphan processes remain.
"""
from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from ..configuration.flags import MiniSkydiveFlags, is_loopback_host


class SidecarSupervisor:
    def __init__(
        self,
        flags: MiniSkydiveFlags,
        *,
        popen_factory: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> None:
        self.flags = flags
        self._popen_factory = popen_factory
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None

    def _resolve_upstream_python_cmd(self) -> list[str] | None:
        if not self.flags.upstream_dir:
            return None
        root = Path(self.flags.upstream_dir).expanduser()
        if not (root / "src" / "skydive_agent" / "cli.py").is_file():
            return None
        return [
            sys.executable,
            "-m",
            "skydive_agent.cli",
            "serve",
            "--host",
            self.flags.host if is_loopback_host(self.flags.host) else "127.0.0.1",
            "--port",
            str(self.flags.port),
        ]

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def start(self) -> tuple[bool, str]:
        if not self.flags.enabled:
            return False, "feature_flag_disabled"
        if not is_loopback_host(self.flags.host):
            return False, "refused_non_loopback_host"
        cmd = self._resolve_upstream_python_cmd()
        if cmd is None:
            return False, "upstream_not_installed"
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True, "already_running"
            creationflags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
            try:
                self._proc = self._popen_factory(
                    cmd,
                    cwd=self.flags.upstream_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
            except Exception as exc:
                self._proc = None
                return False, f"spawn_failed:{type(exc).__name__}"
        return True, "started"

    def stop(self, *, timeout_s: float = 3.0) -> bool:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is None:
            return False
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=timeout_s)
            except Exception:
                proc.kill()
        return True
