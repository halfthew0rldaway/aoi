from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlparse

import httpx

from snapshot_store import SnapshotStore

DEFAULT_MODEL_CHAIN: list[str] = [
    "gemini-3.5-flash",
    "qwen3.8-flash",
    "claude-sonnet-4.6",
    "gpt-4o-mini",
]

_OLLAMA_CACHE: dict[str, Any] = {"ts": 0.0, "ok": False, "models": []}
_OPENCLAW_CACHE: dict[str, Any] = {
    "ts": 0.0,
    "ok": False,
    "url": "",
    "bin": None,
}

_CASUAL_GREETINGS = frozenset(
    {
        "hi",
        "hey",
        "hello",
        "yo",
        "sup",
        "halo",
        "hai",
        "p",
        "test",
        "ping",
        "hows it going",
        "how is it going",
        "how are you",
        "whats up",
        "what is up",
        "apa kabar",
        "good morning",
        "good evening",
        "good night",
        "morning",
        "evening",
    }
)


def _strip_emojis(text: str) -> str:
    return re.sub(
        r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]",
        "",
        text,
    ).strip()


def _safe_read_text(path: Path, max_chars: int) -> str:
    if not path.is_file():
        return ""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if len(raw) <= max_chars:
        return raw
    return raw[:max_chars].rstrip() + "\n...[truncated]"


def _is_valid_http_url(raw: str | None) -> bool:
    if not raw:
        return False
    try:
        parsed = urlparse(raw.strip())
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _sanitize_session_id(raw: str | None) -> str:
    if not raw:
        return "friday-nexus-web"
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", raw.strip()).strip("-")
    if not cleaned:
        return "friday-nexus-web"
    return cleaned[:64]


def _find_openclaw_bin() -> str | None:
    if os.getenv("FRIDAY_DISABLE_OPENCLAW_CHAT", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }:
        return None
    direct = shutil.which("openclaw")
    if direct:
        return direct
    home = Path.home()
    candidates = [
        home / ".local/share/fnm/aliases/default/bin/openclaw",
        *sorted(
            home.glob(".local/share/fnm/node-versions/*/installation/bin/openclaw"),
            reverse=True,
        ),
        Path("/usr/local/bin/openclaw"),
        Path("/usr/bin/openclaw"),
    ]
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def _read_openclaw_gateway_url() -> str | None:
    candidates = [
        Path.home() / ".openclaw" / "openclaw.json",
        Path("/home/openclaw/.openclaw/openclaw.json"),
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        gw = cfg.get("gateway")
        if not isinstance(gw, dict):
            continue
        remote = gw.get("remote")
        if isinstance(remote, dict) and remote.get("url"):
            raw = str(remote["url"]).strip()
            http_url = raw.replace("wss://", "https://").replace("ws://", "http://").rstrip("/")
            if _is_valid_http_url(http_url):
                return http_url
    return None


async def probe_openclaw_gateway(force: bool = False) -> tuple[bool, str, str | None]:
    """Check if the paired OpenClaw Friday gateway and CLI are reachable."""
    now = time.monotonic()
    if not force and (now - float(_OPENCLAW_CACHE["ts"])) < 20.0:
        return (
            bool(_OPENCLAW_CACHE["ok"]),
            str(_OPENCLAW_CACHE["url"]),
            _OPENCLAW_CACHE["bin"],
        )

    oc_bin = _find_openclaw_bin()
    gw_url = _read_openclaw_gateway_url()
    if not oc_bin or not gw_url:
        _OPENCLAW_CACHE.update({"ts": now, "ok": False, "url": gw_url or "", "bin": oc_bin})
        return False, gw_url or "", oc_bin

    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(f"{gw_url}/health")
            ok = resp.status_code == 200
            _OPENCLAW_CACHE.update({"ts": now, "ok": ok, "url": gw_url, "bin": oc_bin})
            return ok, gw_url, oc_bin
    except httpx.RequestError:
        _OPENCLAW_CACHE.update({"ts": now, "ok": False, "url": gw_url, "bin": oc_bin})
        return False, gw_url, oc_bin


async def run_openclaw_agent_turn(
    oc_bin: str,
    message: str,
    session_id: str,
    model: str | None = None,
    timeout: float = 55.0,
) -> tuple[bool, dict[str, Any] | str]:
    """Run a real Friday LLM turn through the paired OpenClaw gateway."""
    args = [
        oc_bin,
        "agent",
        "--message",
        message,
        "--session-id",
        _sanitize_session_id(session_id),
        "--json",
    ]
    if model and model.strip():
        args.extend(["--model", model.strip()])

    # Ensure node (sibling of openclaw bin) is on PATH even under minimal systemd envs
    env = os.environ.copy()
    bin_dir = str(Path(oc_bin).parent)
    if bin_dir not in env.get("PATH", ""):
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except OSError as exc:
        return False, f"OpenClaw spawn failed: {exc}"

    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return False, f"OpenClaw gateway timed out after {int(timeout)}s"

    stdout_s = stdout_b.decode("utf-8", errors="replace").strip()
    stderr_s = stderr_b.decode("utf-8", errors="replace").strip()

    if proc.returncode != 0 or not stdout_s:
        err_detail = stderr_s.splitlines()[-1] if stderr_s else f"exit code {proc.returncode}"
        return False, f"OpenClaw gateway error: {err_detail}"

    # Extract JSON payload (guard against any leading diagnostic line)
    json_start = stdout_s.find("{")
    if json_start == -1:
        return False, "OpenClaw returned non-JSON output"
    try:
        parsed = json.loads(stdout_s[json_start:])
    except json.JSONDecodeError as exc:
        return False, f"Invalid OpenClaw JSON: {exc}"

    result = parsed.get("result") if isinstance(parsed, dict) else None
    if not isinstance(result, dict):
        return False, "OpenClaw returned empty result"

    payloads = result.get("payloads") or []
    text_parts = [
        str(p.get("text") or "").strip()
        for p in payloads
        if isinstance(p, dict) and p.get("text")
    ]
    meta = result.get("meta") or {}
    text = "\n\n".join(text_parts).strip() or str(meta.get("finalAssistantVisibleText") or "").strip()
    if not text:
        return False, "OpenClaw returned empty reply text"

    agent_meta = meta.get("agentMeta") or {}
    provider_name = str(agent_meta.get("provider") or "openclaw")
    model_name = str(agent_meta.get("model") or "friday-prime")
    full_model = f"{provider_name}/{model_name}" if "/" not in model_name else model_name
    duration_ms = int(meta.get("durationMs") or 0)

    return True, {
        "text": text,
        "model": full_model,
        "provider": provider_name,
        "duration_ms": duration_ms,
    }


def load_friday_persona(store: SnapshotStore) -> dict[str, Any]:
    """Load Friday's authentic brain files (SOUL, IDENTITY, USER, MEMORY) from workspace."""
    root = store.workspace_dir
    files = {
        "soul": _safe_read_text(root / "brain" / "SOUL.md", 3200),
        "identity": _safe_read_text(root / "brain" / "IDENTITY.md", 900),
        "user": _safe_read_text(root / "brain" / "USER.md", 2200),
        "memory": _safe_read_text(root / "brain" / "MEMORY.md", 2600),
    }
    loaded_names = [name for name, content in files.items() if content]
    mood = store.get_mood() or {}
    protocol = store.get_protocol() or {}
    graph = store.get_memory_graph()

    return {
        "files": files,
        "loaded_files": loaded_names,
        "mood_name": _strip_emojis(str(mood.get("mood_name") or "Standby")),
        "vibe": _strip_emojis(str(mood.get("vibe") or "")),
        "intelligence_index": _strip_emojis(str(mood.get("intelligence_index") or "")),
        "protocol_mode": str(protocol.get("mode") or "normal"),
        "rules_count": len(graph.get("rules") or []),
        "edges_count": len(graph.get("edges") or []),
        "skills_count": len(graph.get("skills") or []),
    }


def _discover_openclaw_provider() -> tuple[str, str, list[str]] | None:
    candidates = [
        Path("/home/openclaw/.openclaw/openclaw.json"),
        Path.home() / ".openclaw" / "openclaw.json",
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        providers = cfg.get("models", {}).get("providers", {})
        if not isinstance(providers, dict):
            continue
        for pdata in providers.values():
            if not isinstance(pdata, dict):
                continue
            base_url = str(pdata.get("baseUrl") or "").strip()
            api_key = str(pdata.get("apiKey") or "").strip()
            if _is_valid_http_url(base_url) and api_key:
                raw_models = pdata.get("models") or []
                models: list[str] = []
                for m in raw_models:
                    if isinstance(m, dict) and m.get("id"):
                        models.append(str(m["id"]))
                    elif isinstance(m, str) and m.strip():
                        models.append(m.strip())
                return base_url.rstrip("/"), api_key, models or list(DEFAULT_MODEL_CHAIN)
    return None


def resolve_provider_config(
    override_url: str | None = None,
    override_key: str | None = None,
    override_model: str | None = None,
) -> dict[str, Any]:
    """Resolve Tier 1 OpenAI-compatible provider without leaking credentials."""
    clean_url = override_url.strip().rstrip("/") if override_url else ""
    clean_key = override_key.strip() if override_key else ""
    clean_model = override_model.strip() if override_model else ""

    if _is_valid_http_url(clean_url) and clean_key:
        chain = (
            [clean_model] + [m for m in DEFAULT_MODEL_CHAIN if m != clean_model]
            if clean_model
            else list(DEFAULT_MODEL_CHAIN)
        )
        return {
            "configured": True,
            "source": "client_override",
            "base_url": clean_url,
            "api_key": clean_key,
            "models": chain,
        }

    env_url = (
        os.getenv("FRIDAY_LLM_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://clariohub.id/v1"
    ).strip().rstrip("/")
    env_key = (
        os.getenv("FRIDAY_LLM_API_KEY")
        or os.getenv("CLARIO_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or ""
    ).strip()
    env_model = (os.getenv("FRIDAY_LLM_MODEL") or "").strip()

    if _is_valid_http_url(env_url) and env_key:
        preferred = clean_model or env_model
        chain = (
            [preferred] + [m for m in DEFAULT_MODEL_CHAIN if m != preferred]
            if preferred
            else list(DEFAULT_MODEL_CHAIN)
        )
        return {
            "configured": True,
            "source": "environment",
            "base_url": env_url,
            "api_key": env_key,
            "models": chain,
        }

    oc = _discover_openclaw_provider()
    if oc is not None:
        base_url, api_key, models = oc
        if clean_model:
            models = [clean_model] + [m for m in models if m != clean_model]
        return {
            "configured": True,
            "source": "openclaw_config",
            "base_url": base_url,
            "api_key": api_key,
            "models": models,
        }

    return {
        "configured": False,
        "source": "none",
        "base_url": env_url,
        "api_key": "",
        "models": [clean_model] if clean_model else list(DEFAULT_MODEL_CHAIN),
    }


async def probe_ollama(force: bool = False) -> tuple[bool, list[str]]:
    now = time.monotonic()
    if not force and (now - float(_OLLAMA_CACHE["ts"])) < 15.0:
        return bool(_OLLAMA_CACHE["ok"]), list(_OLLAMA_CACHE["models"])

    base = os.getenv("FRIDAY_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    if not _is_valid_http_url(base):
        _OLLAMA_CACHE.update({"ts": now, "ok": False, "models": []})
        return False, []
    try:
        async with httpx.AsyncClient(timeout=0.45) as client:
            resp = await client.get(f"{base}/api/tags")
            if resp.status_code != 200:
                _OLLAMA_CACHE.update({"ts": now, "ok": False, "models": []})
                return False, []
            data = resp.json()
            models = [
                str(item.get("name"))
                for item in (data.get("models") or [])
                if isinstance(item, dict) and item.get("name")
            ]
            ok = len(models) > 0
            _OLLAMA_CACHE.update({"ts": now, "ok": ok, "models": models})
            return ok, models
    except (httpx.RequestError, ValueError):
        _OLLAMA_CACHE.update({"ts": now, "ok": False, "models": []})
        return False, []


async def get_chat_status(
    store: SnapshotStore,
    override_url: str | None = None,
    override_key: str | None = None,
    override_model: str | None = None,
) -> dict[str, Any]:
    persona = load_friday_persona(store)
    provider = resolve_provider_config(override_url, override_key, override_model)
    gw_ok, gw_url, _ = await probe_openclaw_gateway()
    ollama_ok, ollama_models = await probe_ollama()

    if provider["configured"]:
        active_engine = "remote_llm"
    elif gw_ok:
        active_engine = "openclaw_gateway"
    elif ollama_ok:
        active_engine = "ollama"
    else:
        active_engine = "local_brain"

    return {
        "ok": True,
        "active_engine": active_engine,
        "engines": {
            "remote_llm": {
                "available": bool(provider["configured"]),
                "source": provider["source"],
                "base_url": provider["base_url"],
                "models": provider["models"][:6],
            },
            "openclaw_gateway": {
                "available": gw_ok,
                "url": gw_url,
            },
            "ollama": {
                "available": ollama_ok,
                "models": ollama_models[:6],
            },
            "local_brain": {
                "available": True,
                "loaded_files": persona["loaded_files"],
                "rules_count": persona["rules_count"],
                "edges_count": persona["edges_count"],
                "skills_count": persona["skills_count"],
            },
        },
        "persona": {
            "name": "Friday",
            "mood_name": persona["mood_name"],
            "vibe": persona["vibe"],
            "intelligence_index": persona["intelligence_index"],
            "protocol_mode": persona["protocol_mode"],
            "loaded_files": persona["loaded_files"],
        },
    }


def _build_system_prompt(
    store: SnapshotStore,
    last_user_message: str,
    include_memory: bool,
    include_pulse: bool,
    include_graph: bool,
    include_tasks: bool,
    voice_mode: bool,
) -> tuple[str, dict[str, Any]]:
    persona = load_friday_persona(store)
    files = persona["files"]

    sections: list[str] = [
        "You are FRIDAY, Bleu's personal tactical AI assistant running inside FRIDAY // NEXUS.",
        "Speak naturally, warmly, and sharply — like a real human collaborator who knows Bleu well. Never dump raw database tables unless Bleu specifically asks for them. Zero emojis.",
        "When Bleu asks for an interactive UI, diagram, widget, table, or previewable page, output a clean self-contained ```html fenced block (dark matte #09090b aesthetic, inline CSS/JS) so FRIDAY // NEXUS renders it directly in the Live Preview Canvas.",
        "When referencing URLs, always format them as clean clickable Markdown links [Label](https://...).",
    ]
    if voice_mode:
        sections.append(
            "VOICE MODE ACTIVE: Keep replies natural, conversational, and spoken-word friendly (2-4 concise sentences unless Bleu explicitly asks for code or a detailed breakdown)."
        )

    if files["identity"]:
        sections.append(f"## IDENTITY\n{files['identity']}")
    if files["soul"]:
        sections.append(f"## SOUL\n{files['soul']}")
    if files["user"]:
        sections.append(f"## USER PROFILE\n{files['user']}")
    if files["memory"]:
        sections.append(f"## ACTIVE MEMORY\n{files['memory']}")

    recalled_rules: list[dict[str, Any]] = []
    recalled_edges: list[dict[str, Any]] = []

    if include_memory and last_user_message.strip():
        graph_match = store.get_memory_graph(q=last_user_message)
        matched_ids = set(graph_match.get("matched_rule_ids") or [])
        all_rules = graph_match.get("rules") or []
        # Only count rules that genuinely matched the user's message (no noisy dumps on "hey")
        if matched_ids:
            recalled_rules = [r for r in all_rules if r.get("id") in matched_ids][:5]
            lines = [
                f"- [{r.get('category', 'rule')}] {r.get('lesson', '')}"
                for r in recalled_rules
            ]
            sections.append("## RECALLED FTS5 RULES\n" + "\n".join(lines))

    if include_graph and last_user_message.strip():
        normalized = re.sub(r"[^a-z0-9\s]", "", last_user_message.lower()).strip()
        if normalized not in _CASUAL_GREETINGS and len(normalized) > 4:
            cascades = store.predict_chain(last_user_message)
            seen_steps: set[tuple[str, str, str]] = set()
            for item in cascades[:2]:
                for step in item.get("chain") or []:
                    key = (
                        str(step.get("from")),
                        str(step.get("relation")),
                        str(step.get("to")),
                    )
                    if key in seen_steps:
                        continue
                    seen_steps.add(key)
                    recalled_edges.append(step)
            if recalled_edges:
                lines = [
                    f"- {s.get('from')} --[{s.get('relation')}]--> {s.get('to')} (conf {s.get('confidence')})"
                    for s in recalled_edges[:5]
                ]
                sections.append("## MATCHED CAUSAL CHAINS\n" + "\n".join(lines))

    if include_pulse:
        profile = store.get_profile()
        sections.append(
            "## LIVE TELEMETRY\n"
            + f"Mood: {persona['mood_name']} ({persona['intelligence_index']})\n"
            + f"Protocol: {persona['protocol_mode']}\n"
            + f"Profile present: {bool(profile)}"
        )

    if include_tasks:
        tasks = store.list_ephemeral_tasks()
        open_tasks = [t for t in tasks if t.get("statusName") != "DONE"][:6]
        if open_tasks:
            lines = [f"- [P{t.get('priorityWeight', 2)}] {t.get('title')}" for t in open_tasks]
            sections.append("## OPEN POCKETDOCK TASKS\n" + "\n".join(lines))

    meta = {
        "recalled_rules": recalled_rules,
        "recalled_edges": recalled_edges,
        "recall_count": len(recalled_rules) + len(recalled_edges),
        "mood_name": persona["mood_name"],
        "protocol_mode": persona["protocol_mode"],
    }
    return "\n\n".join(sections), meta


def _build_local_brain_reply(
    store: SnapshotStore,
    user_message: str,
    meta: dict[str, Any],
    voice_mode: bool,
    provider_error: str | None = None,
) -> str:
    """Human, natural in-character Friday fallback ONLY when every live LLM tier is unreachable."""
    raw_clean = user_message.strip()
    lower = raw_clean.lower()
    normalized = re.sub(r"[^a-z0-9\s]", "", lower).strip()
    profile_data = store.get_profile() or {}
    graph = store.get_memory_graph(q=raw_clean)
    persona = load_friday_persona(store)
    recalled_rules = meta.get("recalled_rules") or []
    recalled_edges = meta.get("recalled_edges") or []

    # 1. Interactive HTML / Preview request -> live-previewable HTML artifact
    if any(
        kw in lower
        for kw in [
            "html",
            "preview",
            "widget",
            "mockup",
            "landing",
            "demo",
            "ui card",
            "interactive",
            "dashboard card",
        ]
    ):
        return (
            "Here's a quick interactive HTML telemetry card wired to your live Friday stats. "
            "Hit **Preview Live** below to open it in the canvas.\n\n"
            "```html\n"
            "<!doctype html>\n"
            "<html lang=\"en\">\n"
            "<head>\n"
            "  <meta charset=\"utf-8\" />\n"
            "  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />\n"
            "  <title>Friday Telemetry Card</title>\n"
            "  <style>\n"
            "    :root { color-scheme: dark; }\n"
            "    * { box-sizing: border-box; }\n"
            "    body {\n"
            "      margin: 0; min-height: 100vh; display: grid; place-items: center;\n"
            "      background: #09090b; color: #f4f4f5;\n"
            "      font-family: Inter, system-ui, sans-serif; padding: 24px;\n"
            "    }\n"
            "    .card {\n"
            "      width: 100%; max-width: 460px; background: #0e0e12;\n"
            "      border: 1px solid rgba(255,255,255,0.1); border-radius: 14px;\n"
            "      padding: 20px; display: flex; flex-direction: column; gap: 16px;\n"
            "    }\n"
            "    .row { display: flex; justify-content: space-between; align-items: center; gap: 12px; }\n"
            "    .label { font-size: 12px; color: #a1a1aa; }\n"
            "    .mono { font-family: ui-monospace, monospace; font-variant-numeric: tabular-nums; }\n"
            "    .pill {\n"
            "      font-size: 11px; padding: 3px 8px; border-radius: 999px;\n"
            "      border: 1px solid rgba(59,130,246,0.35); background: rgba(59,130,246,0.14); color: #93c5fd;\n"
            "    }\n"
            "    .grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }\n"
            "    .stat { background: #14141a; border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; padding: 12px; }\n"
            "    .stat strong { display: block; font-size: 18px; margin-top: 4px; }\n"
            "    button {\n"
            "      background: #1b1b23; color: #f4f4f5; border: 1px solid rgba(255,255,255,0.14);\n"
            "      border-radius: 8px; padding: 8px 12px; font-size: 13px; cursor: pointer;\n"
            "    }\n"
            "    button:hover { border-color: #3b82f6; }\n"
            "  </style>\n"
            "</head>\n"
            "<body>\n"
            "  <div class=\"card\">\n"
            "    <div class=\"row\">\n"
            "      <div>\n"
            "        <div class=\"label\">FRIDAY // NEXUS LIVE ARTIFACT</div>\n"
            f"        <div style=\"font-weight:600;margin-top:2px\">{persona['mood_name']}</div>\n"
            "      </div>\n"
            f"      <span class=\"pill mono\">{persona['protocol_mode'].upper()}</span>\n"
            "    </div>\n"
            "    <div class=\"grid\">\n"
            f"      <div class=\"stat\"><span class=\"label\">Rules</span><strong class=\"mono\">{persona['rules_count']}</strong></div>\n"
            f"      <div class=\"stat\"><span class=\"label\">Causal</span><strong class=\"mono\">{persona['edges_count']}</strong></div>\n"
            f"      <div class=\"stat\"><span class=\"label\">Skills</span><strong class=\"mono\">{persona['skills_count']}</strong></div>\n"
            "    </div>\n"
            "    <div class=\"row\">\n"
            "      <span id=\"status\" class=\"label mono\">Standing by for command...</span>\n"
            "      <button onclick=\"ping()\">Pulse Check</button>\n"
            "    </div>\n"
            "  </div>\n"
            "  <script>\n"
            "    let count = 0;\n"
            "    function ping() {\n"
            "      count += 1;\n"
            "      document.getElementById('status').textContent = 'Pulse #' + count + ' verified at ' + new Date().toLocaleTimeString();\n"
            "    }\n"
            "  </script>\n"
            "</body>\n"
            "</html>\n"
            "```\n"
        )

    # 2. Casual greeting / small talk -> natural human Friday tone (NEVER dump SQL tables!)
    if normalized in _CASUAL_GREETINGS or len(normalized) <= 14 and any(
        g in normalized for g in ("hey", "hi", "hello", "yo", "sup", "going", "halo", "kabar")
    ):
        err_hint = (
            f" My live LLM link hit `{provider_error}`, so I'm answering from my local offline core for a moment."
            if provider_error
            else " I'm running on my local offline core right now — connect a live model in **Engine Settings** whenever you're ready."
        )
        return (
            f"Doing sharp, Bleu — running steady on `{persona['protocol_mode']}` protocol with your memory and skills loaded."
            + ("" if voice_mode else err_hint)
            + "\n\nWhat are we tackling right now?"
        )

    # 3. Situation / brief / status
    if any(kw in lower for kw in ["brief", "status", "situation", "mood", "schedule", "commute", "today", "pulse"]):
        profile = profile_data.get("user") or {}
        metrics = profile.get("metrics") or {}
        if voice_mode:
            return (
                f"Everything's steady, Bleu. I'm in {persona['mood_name']} under {persona['protocol_mode']} protocol, "
                f"with {persona['rules_count']} rules and {persona['skills_count']} skills ready."
            )
        lines = [
            "### Friday Situation Brief",
            "",
            f"- **Mood:** {persona['mood_name']} (`{persona['intelligence_index'] or 'Active'}`)",
            f"- **Protocol:** `{persona['protocol_mode']}`",
            f"- **Memory Core:** `{persona['rules_count']}` rules · `{persona['edges_count']}` causal links · `{persona['skills_count']}` skills",
        ]
        if metrics:
            lines.append(
                f"- **Health Baseline:** {metrics.get('height_cm', '—')} cm · {metrics.get('weight_kg', '—')} kg"
            )
        return "\n".join(lines)

    # 4. Explicit memory / causal / skill query (with proper blank lines for GFM tables)
    explicit_memory_ask = any(
        kw in lower
        for kw in ["skill", "rule", "memory", "graph", "risk", "dota", "kulon", "hujan", "tidur", "causal", "domino"]
    )
    if explicit_memory_ask and (recalled_edges or recalled_rules or "skill" in lower):
        if voice_mode:
            if recalled_edges:
                top = recalled_edges[0]
                return f"From your causal map: {top.get('from')} {top.get('relation')} {top.get('to')}."
            if recalled_rules:
                return f"From {recalled_rules[0].get('category')}: {recalled_rules[0].get('lesson')}."
            return f"I have {persona['skills_count']} procedural skills and {persona['rules_count']} memory rules indexed locally."

        blocks: list[str] = [f"Here's what I pulled from your local memory for **\"{raw_clean}\"**:"]
        if recalled_edges:
            table_lines = [
                "| Cause | Relation | Effect | Confidence |",
                "| --- | --- | --- | --- |",
            ]
            for step in recalled_edges[:5]:
                table_lines.append(
                    f"| {step.get('from')} | `{step.get('relation')}` | {step.get('to')} | `{step.get('confidence')}` |"
                )
            blocks.append("\n".join(table_lines))
        if recalled_rules:
            rule_lines = ["**Relevant Rules**"]
            for r in recalled_rules[:4]:
                rule_lines.append(f"- **{r.get('category')}:** {r.get('lesson')}")
            blocks.append("\n".join(rule_lines))
        skills = graph.get("skills") or []
        if "skill" in lower and skills:
            skill_lines = ["**Active Procedural Skills**"]
            for s in skills[:6]:
                skill_lines.append(f"- `{s.get('slug')}` — {s.get('description') or s.get('name')}")
            blocks.append("\n".join(skill_lines))
        return "\n\n".join(blocks)

    # 5. Clean conversational fallback
    if voice_mode:
        return (
            "Got it, Bleu. My live LLM gateway didn't respond on that turn, so I'm on offline fallback right now. "
            "Check Engine Settings or try again in a second."
        )
    reason = (
        f"The live model link hit `{provider_error}`, so I fell back to my offline brain."
        if provider_error
        else "No live LLM backend is reachable right now, so I'm replying from my offline brain."
    )
    return (
        f"Heard you, Bleu. {reason}\n\n"
        "You can hit **Regenerate** to retry the live gateway, or open **Engine** in the header to point me at another provider."
    )


async def stream_friday_chat(
    store: SnapshotStore,
    messages: list[dict[str, str]],
    include_memory: bool = True,
    include_pulse: bool = True,
    include_graph: bool = True,
    include_tasks: bool = True,
    voice_mode: bool = False,
    session_id: str | None = None,
    override_url: str | None = None,
    override_key: str | None = None,
    override_model: str | None = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Yields (event_name, payload) SSE tuples with 4-tier failover:
    1. Explicit/env OpenAI-compatible router (true token streaming)
    2. Live paired OpenClaw Friday Gateway (`openclaw agent`) -> real VPS LLMs + SOUL + tools
    3. Local Ollama (`127.0.0.1:11434`)
    4. Humanized Local Friday Brain (always works offline)
    """
    t0 = time.monotonic()
    last_user_msg = ""
    for msg in reversed(messages):
        if msg.get("role") == "user" and msg.get("content"):
            last_user_msg = str(msg["content"])
            break

    system_prompt, recall_meta = _build_system_prompt(
        store=store,
        last_user_message=last_user_msg,
        include_memory=include_memory,
        include_pulse=include_pulse,
        include_graph=include_graph,
        include_tasks=include_tasks,
        voice_mode=voice_mode,
    )

    chat_messages = [{"role": "system", "content": system_prompt}]
    for msg in messages[-16:]:
        role = msg.get("role")
        content = str(msg.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            chat_messages.append({"role": role, "content": content})

    provider = resolve_provider_config(override_url, override_key, override_model)
    last_error: str | None = None

    # Tier 1: Direct OpenAI-compatible router (when user or env configured a key)
    if provider["configured"]:
        url = f"{provider['base_url']}/chat/completions"
        headers = {
            "Authorization": f"Bearer {provider['api_key']}",
            "Content-Type": "application/json",
        }
        for model_id in provider["models"][:3]:
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(35.0, connect=8.0)) as client:
                    async with client.stream(
                        "POST",
                        url,
                        headers=headers,
                        json={
                            "model": model_id,
                            "messages": chat_messages,
                            "stream": True,
                            "temperature": 0.6,
                        },
                    ) as resp:
                        if resp.status_code != 200:
                            last_error = f"HTTP {resp.status_code} ({model_id})"
                            continue

                        yield (
                            "meta",
                            {
                                "engine": "remote_llm",
                                "model": model_id,
                                "fallback": False,
                                "recall_count": recall_meta["recall_count"],
                                "recalled_rules": recall_meta["recalled_rules"],
                                "recalled_edges": recall_meta["recalled_edges"],
                                "latency_ms": int((time.monotonic() - t0) * 1000),
                            },
                        )

                        full_parts: list[str] = []
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            choices = chunk.get("choices") or []
                            if not choices:
                                continue
                            delta_obj = choices[0].get("delta") or {}
                            token = delta_obj.get("content")
                            if isinstance(token, str) and token:
                                full_parts.append(token)
                                yield ("delta", {"text": token})

                        full_text = "".join(full_parts)
                        yield (
                            "done",
                            {
                                "full_text": full_text,
                                "engine": "remote_llm",
                                "model": model_id,
                                "fallback": False,
                                "latency_ms": int((time.monotonic() - t0) * 1000),
                            },
                        )
                        return
            except (httpx.RequestError, ValueError) as exc:
                last_error = f"{type(exc).__name__} ({model_id})"
                continue

    # Tier 2: Live paired OpenClaw Friday Gateway (real VPS LLMs + Friday SOUL + tools!)
    gw_ok, _, oc_bin = await probe_openclaw_gateway()
    if gw_ok and oc_bin and last_user_msg.strip():
        turn_message = last_user_msg.strip()
        if voice_mode:
            turn_message = (
                f"{turn_message}\n\n"
                "[Voice Mode: reply concisely in 2-4 natural spoken sentences, no emojis, no raw markdown tables unless asked.]"
            )
        ok, payload_or_err = await run_openclaw_agent_turn(
            oc_bin=oc_bin,
            message=turn_message,
            session_id=session_id or "friday-nexus-web",
            model=override_model,
        )
        if ok and isinstance(payload_or_err, dict):
            # Strip emojis server-side so display, copy, PocketDock and TTS all stay clean
            reply_text = re.sub(r"[ \t]{2,}", " ", _strip_emojis(str(payload_or_err["text"])))
            model_used = str(payload_or_err["model"])
            elapsed_ms = int(payload_or_err.get("duration_ms") or (time.monotonic() - t0) * 1000)

            yield (
                "meta",
                {
                    "engine": "openclaw_gateway",
                    "model": model_used,
                    "fallback": False,
                    "recall_count": recall_meta["recall_count"],
                    "recalled_rules": recall_meta["recalled_rules"],
                    "recalled_edges": recall_meta["recalled_edges"],
                    "latency_ms": elapsed_ms,
                },
            )

            # Smooth fast word-chunk stream for fluid UI rendering
            tokens = re.findall(r"\S+\s*", reply_text)
            chunk_size = 5
            for idx in range(0, len(tokens), chunk_size):
                yield ("delta", {"text": "".join(tokens[idx : idx + chunk_size])})
                await asyncio.sleep(0.008)

            yield (
                "done",
                {
                    "full_text": reply_text,
                    "engine": "openclaw_gateway",
                    "model": model_used,
                    "fallback": False,
                    "latency_ms": elapsed_ms,
                },
            )
            return
        last_error = str(payload_or_err)

    # Tier 3: Local Ollama auto-detect
    ollama_ok, ollama_models = await probe_ollama()
    if ollama_ok and ollama_models:
        ollama_base = os.getenv("FRIDAY_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        chosen_model = override_model if override_model in ollama_models else ollama_models[0]
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=5.0)) as client:
                async with client.stream(
                    "POST",
                    f"{ollama_base}/v1/chat/completions",
                    json={
                        "model": chosen_model,
                        "messages": chat_messages,
                        "stream": True,
                    },
                ) as resp:
                    if resp.status_code == 200:
                        yield (
                            "meta",
                            {
                                "engine": "ollama",
                                "model": chosen_model,
                                "fallback": True,
                                "recall_count": recall_meta["recall_count"],
                                "recalled_rules": recall_meta["recalled_rules"],
                                "recalled_edges": recall_meta["recalled_edges"],
                                "latency_ms": int((time.monotonic() - t0) * 1000),
                            },
                        )
                        full_parts = []
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            choices = chunk.get("choices") or []
                            if not choices:
                                continue
                            token = (choices[0].get("delta") or {}).get("content")
                            if isinstance(token, str) and token:
                                full_parts.append(token)
                                yield ("delta", {"text": token})
                        yield (
                            "done",
                            {
                                "full_text": "".join(full_parts),
                                "engine": "ollama",
                                "model": chosen_model,
                                "fallback": True,
                                "latency_ms": int((time.monotonic() - t0) * 1000),
                            },
                        )
                        return
        except (httpx.RequestError, ValueError) as exc:
            last_error = f"Ollama {type(exc).__name__}"

    # Tier 4: Humanized Local Friday Brain (always succeeds offline)
    reply_text = _build_local_brain_reply(
        store=store,
        user_message=last_user_msg,
        meta=recall_meta,
        voice_mode=voice_mode,
        provider_error=last_error,
    )
    yield (
        "meta",
        {
            "engine": "local_brain",
            "model": "friday-local-brain",
            "fallback": True,
            "provider_error": last_error,
            "recall_count": recall_meta["recall_count"],
            "recalled_rules": recall_meta["recalled_rules"],
            "recalled_edges": recall_meta["recalled_edges"],
            "latency_ms": int((time.monotonic() - t0) * 1000),
        },
    )

    tokens = re.findall(r"\S+\s*", reply_text)
    chunk_size = 5
    for idx in range(0, len(tokens), chunk_size):
        yield ("delta", {"text": "".join(tokens[idx : idx + chunk_size])})
        await asyncio.sleep(0.01)

    yield (
        "done",
        {
            "full_text": reply_text,
            "engine": "local_brain",
            "model": "friday-local-brain",
            "fallback": True,
            "latency_ms": int((time.monotonic() - t0) * 1000),
        },
    )
