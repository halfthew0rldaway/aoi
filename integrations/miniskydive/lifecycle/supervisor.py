"""Managed process supervisor for the optional local MiniSkydive loopback sidecar.

Guarantees:
- Never spawns anything when FRIDAY_MINISKYDIVE_ENABLED is False.
- Refuses non-loopback hosts.
- Sets PYTHONPATH=<upstream>/src so fresh git clones run without pip-installing upstream.
- Uses a PID lockfile + loopback health check to prevent duplicate instances.
- Performs graceful HTTP /v1/shutdown -> terminate() -> kill() cleanup so zero orphan processes remain.
- Tracks crash count and supports bounded restart().
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import httpx

from ..configuration.flags import MiniSkydiveFlags, is_loopback_host


def _default_upstream_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "upstream"


def _default_runtime_dir() -> Path:
    return Path(__file__).resolve().parents[1] / ".runtime"


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                stderr=subprocess.DEVNULL,
                text=True,
                creationflags=0x08000000,
            )
            return str(pid) in out and "INFO:" not in out
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def is_tcp_port_open(host: str, port: int, timeout_s: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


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
        self._started_at_ms: int = 0
        self._crash_count: int = 0
        self._last_error: str | None = None

    def resolved_upstream_dir(self) -> Path:
        if self.flags.upstream_dir:
            return Path(self.flags.upstream_dir).expanduser().resolve()
        return _default_upstream_dir().resolve()

    def resolved_runtime_dir(self) -> Path:
        if self.flags.runtime_dir:
            return Path(self.flags.runtime_dir).expanduser().resolve()
        return _default_runtime_dir().resolve()

    def pid_file_path(self) -> Path:
        return self.resolved_runtime_dir() / f"sidecar-{self.flags.port}.pid"

    def _resolve_python_exe(self) -> str:
        if self.flags.python_exe:
            cand = Path(self.flags.python_exe).expanduser()
            if cand.is_file():
                return str(cand)
        repo_root = Path(__file__).resolve().parents[3]
        for rel in (".venv/Scripts/python.exe", ".venv/bin/python"):
            cand = repo_root / rel
            if cand.is_file():
                return str(cand)
        return sys.executable

    def _resolve_upstream_python_cmd(self) -> tuple[list[str], Path] | None:
        root = self.resolved_upstream_dir()
        if not (root / "src" / "skydive_agent" / "cli.py").is_file():
            return None
        py_exe = self._resolve_python_exe()
        cmd = [
            py_exe,
            "-m",
            "skydive_agent.cli",
            "serve",
            "--host",
            self.flags.host if is_loopback_host(self.flags.host) else "127.0.0.1",
            "--port",
            str(self.flags.port),
            "--vad-backend",
            self.flags.vad_backend,
            "--asr-mode",
            self.flags.asr_mode,
        ]
        cmd.append("--dry-run" if self.flags.dry_run else "--live")
        return cmd, root

    def _read_pid_file(self) -> int | None:
        pf = self.pid_file_path()
        if not pf.is_file():
            return None
        try:
            pid = int(pf.read_text(encoding="utf-8").strip())
            return pid if pid > 0 else None
        except Exception:
            return None

    def _write_pid_file(self, pid: int) -> None:
        pf = self.pid_file_path()
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(str(pid), encoding="utf-8")

    def _clear_pid_file(self) -> None:
        pf = self.pid_file_path()
        try:
            if pf.is_file():
                pf.unlink()
        except OSError:
            pass

    def _record_crash_if_exited_locked(self) -> None:
        if self._proc is not None and self._proc.poll() is not None:
            code = self._proc.returncode
            if code not in (0, None):
                self._crash_count += 1
                self._last_error = f"exited_with_code:{code}"
            self._proc = None
            self._clear_pid_file()

    def is_running(self) -> bool:
        with self._lock:
            self._record_crash_if_exited_locked()
            if self._proc is not None and self._proc.poll() is None:
                return True
        pid = self._read_pid_file()
        if pid is not None and _is_pid_alive(pid):
            return True
        if pid is not None:
            self._clear_pid_file()
        return False

    def status(self) -> dict[str, object]:
        running = self.is_running()
        with self._lock:
            pid = self._proc.pid if self._proc is not None else self._read_pid_file()
            return {
                "running": running,
                "pid": pid if running else None,
                "port": self.flags.port,
                "port_open": is_tcp_port_open(self.flags.host, self.flags.port),
                "started_at_ms": self._started_at_ms if running else 0,
                "crash_count": self._crash_count,
                "last_error": self._last_error,
                "upstream_present": (self.resolved_upstream_dir() / "src" / "skydive_agent" / "cli.py").is_file(),
                "dry_run": self.flags.dry_run,
            }

    def start(self, *, wait_ready_s: float = 0.0) -> tuple[bool, str]:
        if not self.flags.enabled:
            return False, "feature_flag_disabled"
        if not is_loopback_host(self.flags.host):
            return False, "refused_non_loopback_host"
        resolved = self._resolve_upstream_python_cmd()
        if resolved is None:
            self._last_error = "upstream_not_installed"
            return False, "upstream_not_installed"
        cmd, root = resolved

        with self._lock:
            self._record_crash_if_exited_locked()
            if self._proc is not None and self._proc.poll() is None:
                return True, "already_running"
            existing_pid = self._read_pid_file()
            if existing_pid is not None and _is_pid_alive(existing_pid):
                return True, "already_running_pidfile"
            if existing_pid is not None:
                self._clear_pid_file()
            if is_tcp_port_open(self.flags.host, self.flags.port):
                self._last_error = "port_already_in_use"
                return False, "port_already_in_use"

            child_env = dict(os.environ)
            src_dir = str(root / "src")
            prev_pp = child_env.get("PYTHONPATH", "")
            child_env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{prev_pp}" if prev_pp else src_dir
            child_env["PYTHONUTF8"] = "1"
            creationflags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
            try:
                proc = self._popen_factory(
                    cmd,
                    cwd=str(root),
                    env=child_env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
                self._proc = proc
                self._started_at_ms = int(time.time() * 1000)
                self._last_error = None
                if isinstance(getattr(proc, "pid", None), int) and proc.pid > 0:
                    self._write_pid_file(proc.pid)
            except Exception as exc:
                self._proc = None
                self._last_error = f"spawn_failed:{type(exc).__name__}"
                return False, self._last_error

        if wait_ready_s > 0:
            ok = self.wait_until_healthy(timeout_s=wait_ready_s)
            if not ok:
                self.stop()
                return False, "health_check_timeout"
        return True, "started"

    def wait_until_healthy(self, *, timeout_s: float = 12.0) -> bool:
        deadline = time.monotonic() + max(0.5, timeout_s)
        url = f"{self.flags.base_url}/health"
        while time.monotonic() < deadline:
            if not self.is_running():
                return False
            try:
                with httpx.Client(timeout=0.8) as c:
                    r = c.get(url)
                    if r.status_code == 200:
                        return True
            except Exception:
                pass
            time.sleep(0.15)
        return False

    def stop(self, *, timeout_s: float = 3.0) -> bool:
        had_process = False
        # 1. Request graceful upstream shutdown if loopback port is open
        if is_tcp_port_open(self.flags.host, self.flags.port):
            try:
                with httpx.Client(timeout=1.0) as c:
                    c.post(f"{self.flags.base_url}/v1/shutdown", json={"force": True})
            except Exception:
                pass

        with self._lock:
            proc = self._proc
            self._proc = None

        if proc is not None:
            had_process = True
            if proc.poll() is None:
                try:
                    proc.wait(timeout=min(1.5, timeout_s))
                except Exception:
                    proc.terminate()
                    try:
                        proc.wait(timeout=timeout_s)
                    except Exception:
                        proc.kill()
                        try:
                            proc.wait(timeout=1.0)
                        except Exception:
                            pass

        # 2. Clean up any external PID tracked in our lockfile
        file_pid = self._read_pid_file()
        if file_pid is not None and _is_pid_alive(file_pid):
            had_process = True
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/PID", str(file_pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=0x08000000,
                )
            else:
                try:
                    os.kill(file_pid, 15)
                except OSError:
                    pass
        self._clear_pid_file()
        return had_process

    def restart(self, *, wait_ready_s: float = 12.0) -> tuple[bool, str]:
        self.stop()
        time.sleep(0.15)
        return self.start(wait_ready_s=wait_ready_s)
