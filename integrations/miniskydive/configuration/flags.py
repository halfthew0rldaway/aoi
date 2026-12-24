"""Feature flags & strict loopback configuration for MiniSkydive integration.

All flags default to False so existing Friday / AOI behavior is unchanged until explicitly enabled.
"""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urlparse

_ALLOWED_VAD_BACKENDS = frozenset({"auto", "silero", "energy"})
_ALLOWED_ASR_MODES = frozenset({"local", "auto", "ws", "http", "mock"})


def _env_bool(env: Mapping[str, str], name: str, default: bool = False) -> bool:
    raw = env.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(env: Mapping[str, str], name: str, default: int, *, min_val: int, max_val: int) -> int:
    raw = env.get(name)
    if raw is None:
        return default
    try:
        val = int(raw.strip())
    except ValueError:
        return default
    return max(min_val, min(max_val, val))


def is_loopback_host(host: str) -> bool:
    clean = (host or "").strip().lower().strip("[]")
    if clean == "localhost":
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


def validate_loopback_url(url: str) -> str:
    """Reject any non-loopback endpoint so unauthenticated MiniSkydive API can never bind/proxy remotely."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "ws"):
        raise ValueError(f"MiniSkydive base URL must use http:// or ws:// on loopback, got scheme={parsed.scheme!r}")
    if not parsed.hostname or not is_loopback_host(parsed.hostname):
        raise ValueError(f"MiniSkydive endpoint must be loopback-only (127.0.0.1/::1/localhost), got {parsed.hostname!r}")
    return url.rstrip("/")


@dataclass(frozen=True)
class MiniSkydiveFlags:
    enabled: bool = False
    voice_runtime_enabled: bool = True
    voice_enabled: bool = False
    wakeword_enabled: bool = False
    wakeword_local_only: bool = True
    wakeword_phrase: str = "Hey Friday"
    voice_streaming_enabled: bool = False
    voice_early_execution_enabled: bool = False
    voice_game_mode_auto_pause: bool = True
    voice_push_to_talk_enabled: bool = True
    voice_silence_timeout_s: float = 6.5
    computer_use_enabled: bool = False
    notch_enabled: bool = False
    noca_execution_enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 8790
    action_timeout_s: float = 15.0
    confirm_risky_actions: bool = True
    dry_run: bool = True
    vad_backend: str = "energy"
    asr_mode: str = "local"
    upstream_dir: str = ""
    python_exe: str = ""
    runtime_dir: str = ""

    @property
    def base_url(self) -> str:
        host = self.host if is_loopback_host(self.host) else "127.0.0.1"
        return f"http://{host}:{self.port}"

    def active_subsystems(self) -> list[str]:
        if not self.enabled:
            return []
        out: list[str] = []
        if self.voice_enabled:
            out.append("voice")
        if self.wakeword_enabled:
            out.append("wakeword")
        if self.computer_use_enabled:
            out.append("computer_use")
        if self.notch_enabled:
            out.append("notch")
        if self.noca_execution_enabled:
            out.append("noca")
        return out


def load_flags(env: Mapping[str, str] | None = None) -> MiniSkydiveFlags:
    src = env if env is not None else os.environ
    master = _env_bool(src, "FRIDAY_MINISKYDIVE_ENABLED", False)
    raw_host = src.get("FRIDAY_MINISKYDIVE_HOST", "127.0.0.1").strip()
    if not is_loopback_host(raw_host):
        raise ValueError(f"Refusing non-loopback FRIDAY_MINISKYDIVE_HOST={raw_host!r}")
    port = _env_int(src, "FRIDAY_MINISKYDIVE_PORT", 8790, min_val=1024, max_val=65535)
    timeout_s = float(_env_int(src, "FRIDAY_MINISKYDIVE_ACTION_TIMEOUT_S", 15, min_val=1, max_val=120))
    raw_vad = src.get("FRIDAY_MINISKYDIVE_VAD_BACKEND", "energy").strip().lower()
    raw_asr = src.get("FRIDAY_MINISKYDIVE_ASR_MODE", "local").strip().lower()
    wake_flag = _env_bool(src, "FRIDAY_WAKEWORD_ENABLED", False) or (
        master and _env_bool(src, "FRIDAY_MINISKYDIVE_WAKEWORD_ENABLED", False)
    )
    wake_phrase = src.get("FRIDAY_WAKEWORD_PHRASE", "Hey Friday").strip() or "Hey Friday"
    silence_timeout = float(_env_int(src, "FRIDAY_VOICE_SILENCE_TIMEOUT_S", 7, min_val=3, max_val=20))
    return MiniSkydiveFlags(
        enabled=master,
        voice_runtime_enabled=_env_bool(src, "FRIDAY_VOICE_RUNTIME_ENABLED", True),
        voice_enabled=master and _env_bool(src, "FRIDAY_MINISKYDIVE_VOICE_ENABLED", False),
        wakeword_enabled=wake_flag,
        wakeword_local_only=_env_bool(src, "FRIDAY_WAKEWORD_LOCAL_ONLY", True),
        wakeword_phrase=wake_phrase,
        voice_streaming_enabled=_env_bool(src, "FRIDAY_VOICE_STREAMING_ENABLED", False),
        voice_early_execution_enabled=_env_bool(src, "FRIDAY_VOICE_EARLY_EXECUTION_ENABLED", False),
        voice_game_mode_auto_pause=_env_bool(src, "FRIDAY_VOICE_GAME_MODE_AUTO_PAUSE", True),
        voice_push_to_talk_enabled=_env_bool(src, "FRIDAY_VOICE_PUSH_TO_TALK_ENABLED", True),
        voice_silence_timeout_s=silence_timeout,
        computer_use_enabled=master and _env_bool(src, "FRIDAY_MINISKYDIVE_COMPUTER_USE_ENABLED", False),
        notch_enabled=master and _env_bool(src, "FRIDAY_MINISKYDIVE_NOTCH_ENABLED", False),
        noca_execution_enabled=master and _env_bool(src, "FRIDAY_NOCA_EXECUTION_ENABLED", False),
        host=raw_host,
        port=port,
        action_timeout_s=timeout_s,
        confirm_risky_actions=_env_bool(src, "FRIDAY_MINISKYDIVE_CONFIRM_RISKY", True),
        dry_run=_env_bool(src, "FRIDAY_MINISKYDIVE_DRY_RUN", True),
        vad_backend=raw_vad if raw_vad in _ALLOWED_VAD_BACKENDS else "energy",
        asr_mode=raw_asr if raw_asr in _ALLOWED_ASR_MODES else "local",
        upstream_dir=src.get("FRIDAY_MINISKYDIVE_UPSTREAM_DIR", "").strip(),
        python_exe=src.get("FRIDAY_MINISKYDIVE_PYTHON", "").strip(),
        runtime_dir=src.get("FRIDAY_MINISKYDIVE_RUNTIME_DIR", "").strip(),
    )
