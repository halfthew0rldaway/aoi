from __future__ import annotations

import asyncio
import json
import os
import re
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
        chain = [clean_model] + [m for m in DEFAULT_MODEL_CHAIN if m != clean_model] if clean_model else list(DEFAULT_MODEL_CHAIN)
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
        chain = [preferred] + [m for m in DEFAULT_MODEL_CHAIN if m != preferred] if preferred else list(DEFAULT_MODEL_CHAIN)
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


_OLLAMA_CACHE: dict[str, Any] = {"ts": 0.0, "ok": False, "models": []}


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
    ollama_ok, ollama_models = await probe_ollama()

    active_engine = (
        "remote_llm"
        if provider["configured"]
        else ("ollama" if ollama_ok else "local_brain")
    )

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
        "Speak directly, clearly, and naturally in character — sharp, calm, loyal, zero fluff, zero emojis.",
        "When the user asks for an interactive UI, diagram, widget, table, or previewable page, output a clean self-contained ```html fenced block (dark matte #09090b aesthetic, inline CSS/JS) so FRIDAY // NEXUS renders it directly in the Live Preview Canvas.",
        "When referencing URLs, always format them as clean clickable Markdown links [Label](https://...).",
    ]
    if voice_mode:
        sections.append(
            "VOICE MODE ACTIVE: Keep replies crisp, conversational, and spoken-word friendly (2-4 concise sentences unless the user explicitly asks for code or a detailed table)."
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
        if matched_ids:
            recalled_rules = [r for r in all_rules if r.get("id") in matched_ids][:5]
        else:
            recalled_rules = all_rules[:3]
        if recalled_rules:
            lines = [f"- [{r.get('category', 'rule')}] {r.get('lesson', '')}" for r in recalled_rules]
            sections.append("## RECALLED FTS5 RULES\n" + "\n".join(lines))

    if include_graph and last_user_message.strip():
        cascades = store.predict_chain(last_user_message)
        for item in cascades[:3]:
            for step in item.get("chain") or []:
                recalled_edges.append(step)
        if recalled_edges:
            lines = [
                f"- {s.get('from')} --[{s.get('relation')}]--> {s.get('to')} (conf {s.get('confidence')})"
                for s in recalled_edges[:6]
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
    """Deterministic, genuinely helpful in-character Friday fallback when no remote LLM is reachable."""
    lower = user_message.lower().strip()
    profile_data = store.get_profile() or {}
    graph = store.get_memory_graph(q=user_message)
    persona = load_friday_persona(store)
    recalled_rules = meta.get("recalled_rules") or []
    recalled_edges = meta.get("recalled_edges") or []

    # 1. Interactive HTML / Preview request -> return a real live-previewable HTML artifact!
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
            "Here is a live-previewable HTML status card built from your current Friday telemetry. "
            "Click **Preview Live** on the code block below to inspect it interactively.\n\n"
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

    # 2. Situation / brief / status / mood / schedule
    if any(kw in lower for kw in ["brief", "status", "situation", "mood", "schedule", "commute", "today", "pulse"]):
        profile = profile_data.get("user") or {}
        metrics = profile.get("metrics") or {}
        if voice_mode:
            return (
                f"Friday online. Current posture is {persona['mood_name']} under {persona['protocol_mode']} protocol, "
                f"with {persona['rules_count']} learned rules, {persona['edges_count']} causal chains, and {persona['skills_count']} procedural skills loaded. "
                "Local brain fallback is active until a remote LLM key is connected in Engine Settings."
            )
        lines = [
            f"### Friday Situation Brief",
            f"- **Core Mood:** {persona['mood_name']} (`{persona['intelligence_index'] or 'Active'}`)",
            f"- **Protocol:** `{persona['protocol_mode']}`",
            f"- **Brain Index:** `{persona['rules_count']}` FTS5 rules · `{persona['edges_count']}` causal edges · `{persona['skills_count']}` procedural skills",
        ]
        if metrics:
            lines.append(
                f"- **Health Baseline:** {metrics.get('height_cm', '—')} cm · {metrics.get('weight_kg', '—')} kg"
            )
        if recalled_edges:
            lines.append("\n**Active Causal Watchlist:**")
            for step in recalled_edges[:3]:
                lines.append(f"- `{step.get('from')}` → `{step.get('to')}` (*{step.get('relation')}*, conf `{step.get('confidence')}`)")
        return "\n".join(lines)

    # 3. Causal / domino / risk / memory / skills recall
    if recalled_edges or recalled_rules or any(kw in lower for kw in ["skill", "rule", "memory", "graph", "risk", "dota", "kulon", "hujan", "tidur"]):
        parts: list[str] = []
        if voice_mode:
            summary_bits: list[str] = []
            if recalled_edges:
                top = recalled_edges[0]
                summary_bits.append(f"Causal trace shows {top.get('from')} {top.get('relation')} {top.get('to')}.")
            if recalled_rules:
                summary_bits.append(f"Recalled rule from {recalled_rules[0].get('category')}: {recalled_rules[0].get('lesson')}.")
            if not summary_bits:
                summary_bits.append(f"I have {persona['skills_count']} skills and {persona['rules_count']} memory rules indexed.")
            return " ".join(summary_bits)

        parts.append(f"Searched my local Hermes FTS5 memory and causal graph for **\"{user_message.strip()}\"**:")
        if recalled_edges:
            parts.append("\n| Cause | Relation | Effect | Confidence |\n| --- | --- | --- | --- |")
            for step in recalled_edges[:5]:
                parts.append(
                    f"| {step.get('from')} | `{step.get('relation')}` | {step.get('to')} | `{step.get('confidence')}` |"
                )
        if recalled_rules:
            parts.append("\n**Recalled Rules:**")
            for r in recalled_rules[:4]:
                parts.append(f"- **{r.get('category')}**: {r.get('lesson')}")
        skills = graph.get("skills") or []
        if "skill" in lower and skills:
            parts.append("\n**Loaded Procedural Skills:**")
            for s in skills[:6]:
                parts.append(f"- `{s.get('slug')}` — {s.get('description') or s.get('name')}")
        return "\n".join(parts)

    # 4. General conversational fallback
    if voice_mode:
        return (
            f"I hear you, Bleu. I'm currently running on my local Friday brain fallback because no remote LLM key is active yet. "
            f"Ask me for your situation brief, causal risks, memory recall, or open Engine Settings to connect your live model router."
        )

    note = (
        f"\n\n> **Engine Fallback Notice:** Remote provider returned `{provider_error}` — dropped cleanly to **Local Friday Brain**."
        if provider_error
        else "\n\n> **Local Brain Mode:** No live LLM API key is configured on this workstation yet. Open **Engine** in the top-right of the Main Room to plug in your `clariohub.id` / OpenAI / Ollama endpoint."
    )
    return (
        f"Copy that, Bleu — **{persona['mood_name']}** standing by under `{persona['protocol_mode']}` protocol.\n\n"
        "Even offline, I can immediately help you with:\n"
        "- **Situation Brief** — ask *\"brief my situation\"* for live mood, health baseline, and active watchlist\n"
        "- **Memory & Causal Recall** — ask about *Kulon*, *Dota*, *commute*, *sleep*, or your *skills*\n"
        "- **Live HTML Preview** — ask *\"build an interactive HTML status widget\"* to launch the sandboxed Preview Canvas\n"
        "- **Voice Mode** — tap **Voice** in the composer to talk hands-free with live speech synthesis"
        + note
    )


async def stream_friday_chat(
    store: SnapshotStore,
    messages: list[dict[str, str]],
    include_memory: bool = True,
    include_pulse: bool = True,
    include_graph: bool = True,
    include_tasks: bool = True,
    voice_mode: bool = False,
    override_url: str | None = None,
    override_key: str | None = None,
    override_model: str | None = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Yields (event_name, payload) SSE tuples with 4-tier failover."""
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

    # Tier 1: Direct OpenAI-compatible router with model failover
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

    # Tier 4: Deterministic Local Friday Brain (always succeeds offline)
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

    # Stream in smooth natural chunks so the composer & voice UX feel alive
    tokens = re.findall(r"\S+\s*", reply_text)
    chunk_size = 4
    for idx in range(0, len(tokens), chunk_size):
        piece = "".join(tokens[idx : idx + chunk_size])
        yield ("delta", {"text": piece})
        await asyncio.sleep(0.012)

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
