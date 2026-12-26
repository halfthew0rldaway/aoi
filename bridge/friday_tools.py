from __future__ import annotations

import asyncio
import base64
import html as html_lib
import ipaddress
import json
import os
import re
import shutil
import socket
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from runtime_resources import ResourceAdmissionDenied

import httpx

from cli_runner import ALLOWED_PROTOCOLS, DEFAULT_NODES, PC_KILL_PROCESSES, PC_LAUNCH_APPS
from friday_chat import _find_openclaw_bin, resolve_provider_config
from live_telemetry import (
    GLASS_MUTLAK_URL,
    LiveTelemetryService,
    _is_test_or_disabled,
    _run_cli_path,
    collect_host_metrics,
    probe_device_ecosystem,
    probe_tailscale_nodes,
)
from pocketdock_repository import PocketDockRepository
from snapshot_store import SnapshotStore

WIB = timezone(timedelta(hours=7))


from tools.schemas import (  # noqa: F401
    FEDORA_ALLOWLISTED_COMMANDS,
    FRIDAY_TOOL_SCHEMAS,
    MUTATING_TOOLS,
)

_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
}


def _is_safe_public_url(raw_url: str) -> tuple[bool, str]:
    try:
        parsed = urllib.parse.urlparse(raw_url.strip())
    except ValueError:
        return False, "Invalid URL"
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False, "Only http/https URLs with hostname are allowed"
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False, "Private/loopback hosts are blocked for web_fetch"
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip_str = info[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
            ):
                return False, f"Non-public address blocked ({ip_str})"
    except OSError:
        return False, f"DNS resolution failed for {host}"
    return True, raw_url.strip()


def _decode_bing_url(href: str) -> str:
    unescaped = html_lib.unescape(href)
    if "bing.com/ck/a" not in unescaped:
        return unescaped
    try:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(unescaped).query)
        u_param = (qs.get("u") or [""])[0]
        if u_param.startswith("a1"):
            b64 = u_param[2:]
            b64 += "=" * ((4 - len(b64) % 4) % 4)
            return base64.urlsafe_b64decode(b64).decode("utf-8", errors="ignore") or unescaped
    except Exception:
        pass
    return unescaped


_RADAR_MEM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_RADAR_CACHE_TTL_SEC = 240.0


def _workspace_write_requested(user_message: str, verbs: str) -> bool:
    direct = user_message.strip().casefold()
    if re.search(r"\b(?:do not|don't|never|jangan|tidak usah|nggak usah|gak usah|what if|bagaimana kalau)\b", direct):
        return False
    return bool(re.search(r"\b(?:" + verbs + r")\b", direct))


async def _get_fast_radar(store: SnapshotStore, force: bool = False) -> dict[str, Any]:
    import time as _t

    ws_key = str(store.workspace_dir)
    now = _t.monotonic()
    cached = _RADAR_MEM_CACHE.get(ws_key)
    if not force and cached is not None and (now - cached[0]) < _RADAR_CACHE_TTL_SEC:
        return cached[1]
    svc = LiveTelemetryService(store.workspace_dir)
    radar = await svc.sync_radar(force=bool(force))
    _RADAR_MEM_CACHE[ws_key] = (now, radar)
    return radar


async def _web_search_live(query: str, focus: str = "general") -> dict[str, Any]:
    """Query Google News RSS + Bing Web + HackerNews in parallel without blocked domains."""
    q_enc = urllib.parse.quote_plus(query)
    is_id = any(w in query.lower() for w in ("hari ini", "cuaca", "jogja", "jakarta", "indonesia", "harga", "terbaru", "jadwal"))
    gnews_url = (
        f"https://news.google.com/rss/search?q={q_enc}&hl=id&gl=ID&ceid=ID:id"
        if is_id
        else f"https://news.google.com/rss/search?q={q_enc}&hl=en-US&gl=US&ceid=US:en"
    )
    bing_url = f"https://www.bing.com/search?q={q_enc}"
    hn_url = f"https://hn.algolia.com/api/v1/search?query={q_enc}&hitsPerPage=4"

    web_results: list[dict[str, str]] = []
    news_results: list[dict[str, str]] = []
    tech_discussions: list[dict[str, str]] = []

    async with httpx.AsyncClient(timeout=7.0, follow_redirects=True, headers=_BROWSER_HEADERS) as client:
        async def _do_bing() -> None:
            try:
                r = await client.get(bing_url)
                if r.status_code == 200:
                    matches = re.findall(
                        r'<li class="b_algo"[^>]*>.*?<h2[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a></h2>.*?<p[^>]*>(.*?)</p>',
                        r.text,
                        flags=re.S,
                    )
                    for raw_u, raw_t, raw_s in matches[:6]:
                        title = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_t)).strip()
                        snippet = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_s)).strip()
                        url = _decode_bing_url(raw_u)
                        if title and url:
                            web_results.append({"title": title, "url": url, "snippet": snippet[:260]})
            except httpx.RequestError:
                pass

        async def _do_gnews() -> None:
            try:
                r = await client.get(gnews_url)
                if r.status_code == 200:
                    root = ET.fromstring(r.text)
                    for item in root.findall(".//item")[:6]:
                        title = (item.findtext("title") or "").strip()
                        link = (item.findtext("link") or "").strip()
                        pub = (item.findtext("pubDate") or "").strip()
                        if title and link:
                            news_results.append({"title": title, "url": link, "published_at": pub})
                    if news_results:
                        try:
                            from web_intelligence import resolve_google_news_url

                            resolved_urls = await asyncio.wait_for(
                                asyncio.gather(
                                    *(resolve_google_news_url(item["url"], client=client, timeout_s=3.0) for item in news_results),
                                    return_exceptions=True,
                                ),
                                timeout=3.5,
                            )
                            for item, resolved in zip(news_results, resolved_urls):
                                if isinstance(resolved, str) and resolved.startswith(("http://", "https://")):
                                    item["url"] = resolved
                        except Exception:
                            pass
            except (httpx.RequestError, ET.ParseError):
                pass

        async def _do_hn() -> None:
            if focus == "news" and is_id:
                return
            try:
                r = await client.get(hn_url)
                if r.status_code == 200:
                    for hit in (r.json() or {}).get("hits", [])[:4]:
                        t = str(hit.get("title") or "").strip()
                        u = str(hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}").strip()
                        if t:
                            tech_discussions.append({"title": t, "url": u, "points": str(hit.get("points") or 0)})
            except (httpx.RequestError, ValueError):
                pass

        await asyncio.gather(_do_bing(), _do_gnews(), _do_hn())

    return {
        "query": query,
        "web_results": web_results,
        "news_results": news_results,
        "tech_discussions": tech_discussions,
    }


def _llm_subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    cfg = resolve_provider_config()
    if cfg.get("base_url"):
        env["FRIDAY_LLM_BASE_URL"] = str(cfg["base_url"])
    if cfg.get("api_key"):
        env["FRIDAY_LLM_API_KEY"] = str(cfg["api_key"])
    models = cfg.get("models") or []
    if models:
        env["FRIDAY_LLM_MODEL"] = str(models[0])
    return env


async def _exec_allowlisted_cli(
    workspace_dir: Path,
    bin_name: str,
    args: list[str],
    timeout: float = 20.0,
) -> tuple[int, str, str]:
    local_bin = workspace_dir / "bin" / bin_name
    exe = str(local_bin) if local_bin.is_file() else (shutil.which(bin_name) or bin_name)
    try:
        proc = await asyncio.create_subprocess_exec(
            exe,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_llm_subprocess_env(),
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return (
            int(proc.returncode or 0),
            out_b.decode("utf-8", errors="replace").strip(),
            err_b.decode("utf-8", errors="replace").strip(),
        )
    except (FileNotFoundError, asyncio.TimeoutError) as exc:
        return 1, "", str(exc)


_TEXT_BLOCK_ALIASES = {
    "text": "paragraph",
    "p": "paragraph",
    "body": "paragraph",
    "para": "paragraph",
    "title": "heading",
    "h1": "heading",
    "h2": "heading",
    "h3": "heading",
    "header": "heading",
    "list": "bullet",
    "list_item": "bullet",
    "li": "bullet",
    "bullets": "bullet",
    "note": "caption",
    "footnote": "caption",
    "subtitle": "caption",
}
_TEXT_BLOCK_FIELDS = ("text", "content", "value", "body", "title")


def _normalize_block(block: Any) -> Any:
    """Coerce the natural block shapes LLMs emit into the strict TextBlock/TableBlock contract.

    Models routinely write {"type": "text"} for paragraphs, attach a `level` to headings,
    or supply {"rows": [{"Item": "x"}]} record-style tables. Rejecting those costs a whole
    retry round and ends in a "no artifact was saved" failure, so normalize instead.
    """
    if not isinstance(block, dict):
        return block
    raw_type = str(block.get("type") or block.get("kind") or "").strip().lower()
    block_type = _TEXT_BLOCK_ALIASES.get(raw_type, raw_type) or "paragraph"

    if block_type in {"heading", "paragraph", "bullet", "caption"}:
        text = ""
        for key in _TEXT_BLOCK_FIELDS:
            candidate = block.get(key)
            if isinstance(candidate, str) and candidate.strip():
                text = candidate
                break
        if not text and isinstance(block.get("items"), list):
            items = [str(item).strip() for item in block["items"] if str(item).strip()]
            if items:
                return [{"type": "bullet", "text": item} for item in items]
        return {"type": block_type, "text": text or "(empty)"}

    if block_type == "table":
        columns = block.get("columns") or block.get("headers")
        rows = block.get("rows")
        if rows is None:
            rows = block.get("records")
        if isinstance(rows, list) and rows and all(isinstance(row, dict) for row in rows):
            if not isinstance(columns, list) or not columns:
                columns = list(dict.fromkeys(key for row in rows for key in row))
            rows = [[row.get(col) for col in columns] for row in rows]
        if not isinstance(columns, list) or not columns:
            columns = ["Value"]
        return {
            "type": "table",
            "columns": [str(col) for col in columns][:50],
            "rows": [list(row) if isinstance(row, (list, tuple)) else [row] for row in (rows or [])],
        }

    return block


def _normalize_artifact_spec(spec: Any) -> Any:
    """Normalize an LLM-authored spec into the strict ArtifactSpec contract before validation."""
    if not isinstance(spec, dict):
        return spec
    normalized = dict(spec)
    content = normalized.get("content")
    if isinstance(content, str):
        normalized["content"] = [
            {"type": "paragraph", "text": line} for line in content.splitlines() if line.strip()
        ]
    elif isinstance(content, list):
        blocks: list[Any] = []
        for block in content:
            coerced = _normalize_block(block)
            if isinstance(coerced, list):
                blocks.extend(coerced)
            else:
                blocks.append(coerced)
        normalized["content"] = blocks
    if normalized.get("kind") is None:
        normalized["kind"] = "document"
    return normalized


def _artifact_spec_error_text(exc: Exception) -> str:
    """Turn a strict validation failure into an instruction the model can act on."""
    detail = str(exc)
    if "Extra inputs are not permitted" in detail:
        return (
            "Artifact spec rejected extra fields. Text blocks accept only "
            '{"type": "heading"|"paragraph"|"bullet"|"caption", "text": "..."} and tables accept '
            '{"type": "table", "columns": [...], "rows": [[...]]}. Retry with only those keys.'
        )
    if "does not match any of the expected tags" in detail:
        return (
            'Artifact content block "type" must be one of heading, paragraph, bullet, caption, '
            "table, image, chart, diagram. Retry with a supported type."
        )
    return f"Artifact spec was rejected: {detail[:400]}"


def _weather_provider_evidence(
    name: str,
    provider: dict[str, Any],
    *,
    max_hours: int = 8,
    max_forecasts: int = 4,
) -> dict[str, Any]:
    fields = (
        "source", "source_url", "source_status", "retrieved_at", "validated_at", "cache_age_seconds",
        "freshness", "data_kind", "trust_level", "attribution", "error", "location", "ok", "usable",
        "timezone", "timezone_abbreviation", "utc_offset_seconds",
    )
    result = {field: provider[field] for field in fields if field in provider}
    if name == "open_meteo":
        current = provider.get("current")
        if isinstance(current, dict):
            fields = (
                "data_kind", "valid_at", "temperature_c", "apparent_temperature_c", "humidity_pct",
                "precipitation_mm", "precipitation_validity", "precipitation_interval_seconds",
                "rain_mm", "rain_validity", "showers_mm", "wind_speed_kmh", "wind_direction_deg",
                "weather_code", "condition", "observation_note",
            )
            result["current"] = {
                field: current[field] for field in fields if field in current and current[field] is not None
            }
        hourly = provider.get("hourly")
        if isinstance(hourly, list):
            fields = (
                "valid_at", "precipitation_interval_start", "precipitation_interval_end", "data_kind",
                "temperature_c", "apparent_temperature_c", "humidity_pct", "precipitation_probability_pct",
                "precipitation_mm", "rain_mm", "showers_mm", "precipitation_validity", "wind_speed_kmh",
                "wind_direction_deg", "weather_code", "condition", "condition_validity",
            )
            result["hourly"] = [
                {field: hour[field] for field in fields if field in hour and hour[field] is not None}
                for hour in hourly[:max_hours]
            ]
            if len(hourly) > max_hours:
                result["hourly_truncated_from"] = len(hourly)
    elif name == "bmkg":
        forecasts = provider.get("forecast")
        if isinstance(forecasts, list):
            fields = (
                "analysis_at", "valid_at_local", "valid_at_utc", "temperature_c", "humidity_pct", "condition",
                "condition_en", "wind_speed_kmh", "wind_direction", "visibility_text", "cloud_cover_pct", "data_kind",
            )
            result["forecast"] = [
                {field: row[field] for field in fields if field in row and row[field] is not None}
                for row in forecasts[:max_forecasts]
            ]
            if len(forecasts) > max_forecasts:
                result["forecast_truncated_from"] = len(forecasts)
    return result


def _weather_location_evidence(result: dict[str, Any], *, max_hours: int = 24) -> dict[str, Any]:
    location = result.get("location") or {}
    payload: dict[str, Any] = {
        "ok": result.get("ok"),
        "status": result.get("status"),
        "result_state": result.get("result_state"),
        "location": {
            field: location[field]
            for field in (
                "requested", "resolved", "name", "precision", "bmkg_adm4",
                "country_code", "country", "admin1", "admin2",
                "hierarchy", "broader_fallback", "resolution_source",
                "resolution_confidence", "resolution_explanation", "verified_at",
                "timezone", "timezone_abbreviation", "utc_offset_seconds",
            )
            if field in location
        },
        "window": result.get("window"),
        "trust_level": result.get("trust_level"),
    }
    providers = result.get("providers")
    if isinstance(providers, dict):
        payload["providers"] = {
            name: _weather_provider_evidence(name, provider, max_hours=max_hours)
            for name, provider in providers.items()
            if isinstance(provider, dict)
        }
    for field in ("provider_comparison", "provider_disagreement", "fallback_used", "diagnostics", "error", "candidates"):
        if field in result:
            payload[field] = result[field]
    return payload


def _weather_tool_evidence(result: dict[str, Any]) -> dict[str, Any]:
    """Keep all decision-relevant weather evidence within the model context bound."""
    payload: dict[str, Any] = {
        "ok": result.get("ok"),
        "status": result.get("status"),
        "result_state": result.get("result_state"),
        "trust_level": result.get("trust_level", "untrusted_external_web"),
    }
    if isinstance(result.get("diagnostics"), dict):
        payload["diagnostics"] = result["diagnostics"]
    if isinstance(result.get("providers"), dict) and isinstance(result.get("location"), dict):
        payload.update(_weather_location_evidence(result))
    if isinstance(result.get("locations"), list):
        locations = result["locations"]
        if isinstance(result.get("coverage"), dict):
            payload["coverage"] = result["coverage"]
        payload["locations"] = [
            _weather_location_evidence(item, max_hours=3)
            if isinstance(item, dict) and isinstance(item.get("location"), dict)
            else {"ok": False, "status": "unavailable", "error": str(item.get("error") or "unavailable")}
            for item in locations[:12]
        ]
        if len(locations) > 12:
            payload["locations_truncated_from"] = len(locations)
    if isinstance(result.get("route"), dict):
        payload["route"] = result["route"]
        window = result.get("window") if isinstance(result.get("window"), dict) else {}
        payload["window"] = window
        requested_hour_count = len(window.get("hourly_valid_times") or [])
        row_limit = min(max(3, requested_hour_count), 12)
        payload["weather_risk"] = result.get("weather_risk")
        payload["traffic_status"] = result.get("traffic_status", "unavailable")
        stops = result.get("stops") or []
        compact_stops = []
        for stop in stops[:12]:
            if not isinstance(stop, dict):
                continue
            location = stop.get("location") or {}
            providers = stop.get("providers") or {}
            compact_stops.append(
                {
                    "requested_location": stop.get("requested_location"),
                    "ok": stop.get("ok"),
                    "status": stop.get("status"),
                    "location": {
                        field: location[field]
                        for field in (
                            "resolved", "name", "precision", "bmkg_adm4",
                            "country_code", "country", "admin1", "admin2",
                            "timezone", "timezone_abbreviation", "utc_offset_seconds",
                        )
                        if field in location
                    },
                    "providers": {
                        name: _weather_provider_evidence(name, provider, max_hours=row_limit, max_forecasts=row_limit)
                        for name, provider in providers.items()
                        if isinstance(provider, dict)
                    },
                    "error": stop.get("error"),
                    **{
                        field: stop[field]
                        for field in ("provider_comparison", "provider_disagreement", "candidates")
                        if field in stop
                    },
                }
            )
        payload["stops"] = compact_stops
        if len(stops) > 12:
            payload["stops_truncated_from"] = len(stops)
    warning_data = result.get("warnings") if isinstance(result.get("warnings"), dict) else None
    if warning_data is None and (
        "warning_count" in result
        or ("provider" in result and "provinces" in result and "warnings" in result)
    ):
        warning_data = result
    if isinstance(warning_data, dict):
        warnings = warning_data
        provider = warnings.get("provider") or {}
        rows = warnings.get("warnings")
        payload["warnings"] = {
            "ok": warnings.get("ok"),
            "status": warnings.get("status"),
            "provinces": warnings.get("provinces"),
            "warning_count": warnings.get("warning_count"),
            "warnings": None if rows is None else [
                {
                    field: warning.get(field)
                    for field in (
                        "event", "headline", "severity", "urgency", "effective", "expires", "areas", "source",
                        "source_url", "retrieved_at", "validated_at", "cache_age_seconds", "freshness",
                    )
                }
                for warning in rows[:4]
            ],
            "warnings_truncated_from": len(rows) if isinstance(rows, list) and len(rows) > 4 else None,
            "provider": {
                field: provider[field]
                for field in ("source", "source_url", "source_status", "retrieved_at", "validated_at", "cache_age_seconds", "freshness")
                if field in provider
            },
            "failed_cap_count": len(warnings.get("failed_cap_urls") or []),
            "error": warnings.get("error"),
        }
    for field in ("error", "candidates"):
        if field in result:
            payload[field] = result[field]
    if isinstance(result.get("sources"), list):
        payload["sources"] = result["sources"][:16]
        payload["newest_retrieved_at"] = result.get("newest_retrieved_at")
        payload["network_requested"] = result.get("network_requested") is True
    return payload


async def execute_friday_tool(
    name: str,
    raw_arguments: str | dict[str, Any] | None,
    store: SnapshotStore,
    *,
    artifact_service: Any | None = None,
    conversation_id: str | None = None,
    turn_id: str | None = None,
    research_session_id: str | None = None,
    execution_budget: Any | None = None,
    resource_coordinator: Any | None = None,
    vector_engine: Any | None = None,
    web_intel: Any | None = None,
    openclaw_bridge: Any | None = None,
    vault_engine: Any | None = None,
    beam_engine: Any | None = None,
    control_center: Any | None = None,
    token_ledger: Any | None = None,
    automation_hub: Any | None = None,
    intel_engine: Any | None = None,
    system_awareness: Any | None = None,
    reminder_service: Any | None = None,
    attachments: list[dict[str, Any]] | None = None,
    correlation_id: str | None = None,
    delegation_depth: int = 0,
    user_message: str = "",
    source_message_id: str = "",
    source_timestamp: Any = None,
    source_platform: str = "",
    origin_device_id: str | None = None,
    origin_os: str | None = None,
    client_surface: str = "",
    target_device_id: str | None = None,
) -> str:
    """Execute one allowlisted tool cleanly, enforce disable policy, and record telemetry."""
    if openclaw_bridge is not None and not name.startswith("openclaw__"):
        try:
            if openclaw_bridge.is_tool_disabled(name):
                return json.dumps(
                    {
                        "ok": False,
                        "error": "tool_disabled_by_user",
                        "detail": f"Capability '{name}' is currently disabled in AOI Capabilities Manager.",
                        "tool": name,
                    },
                    ensure_ascii=False,
                )
        except Exception:
            pass

    t0 = time.monotonic()
    result_str = await _execute_friday_tool_body(
        name,
        raw_arguments,
        store,
        artifact_service=artifact_service,
        conversation_id=conversation_id,
        turn_id=turn_id,
        research_session_id=research_session_id,
        execution_budget=execution_budget,
        resource_coordinator=resource_coordinator,
        vector_engine=vector_engine,
        web_intel=web_intel,
        openclaw_bridge=openclaw_bridge,
        vault_engine=vault_engine,
        beam_engine=beam_engine,
        control_center=control_center,
        token_ledger=token_ledger,
        automation_hub=automation_hub,
        intel_engine=intel_engine,
        system_awareness=system_awareness,
        reminder_service=reminder_service,
        attachments=attachments,
        correlation_id=correlation_id,
        delegation_depth=delegation_depth,
        user_message=user_message,
        source_message_id=source_message_id,
        source_timestamp=source_timestamp,
        source_platform=source_platform,
        origin_device_id=origin_device_id,
        origin_os=origin_os,
        client_surface=client_surface,
        target_device_id=target_device_id,
    )
    if openclaw_bridge is not None and not name.startswith("openclaw__") and name not in {"read_openclaw_skill", "delegate_openclaw_agent"}:
        try:
            lat_ms = int((time.monotonic() - t0) * 1000)
            ok = True
            err_msg = None
            try:
                parsed_res = json.loads(result_str)
                if isinstance(parsed_res, dict):
                    if parsed_res.get("ok") is False or (parsed_res.get("error") and parsed_res.get("ok") is not True):
                        ok = False
                        err_msg = str(parsed_res.get("error") or "")[:160]
            except Exception:
                pass
            openclaw_bridge.record_execution(name, ok=ok, latency_ms=lat_ms, error=err_msg, verified=ok)
        except Exception:
            pass
    return result_str


async def _execute_friday_tool_body(
    name: str,
    raw_arguments: str | dict[str, Any] | None,
    store: SnapshotStore,
    *,
    artifact_service: Any | None = None,
    conversation_id: str | None = None,
    turn_id: str | None = None,
    research_session_id: str | None = None,
    execution_budget: Any | None = None,
    resource_coordinator: Any | None = None,
    vector_engine: Any | None = None,
    web_intel: Any | None = None,
    openclaw_bridge: Any | None = None,
    vault_engine: Any | None = None,
    beam_engine: Any | None = None,
    control_center: Any | None = None,
    token_ledger: Any | None = None,
    automation_hub: Any | None = None,
    intel_engine: Any | None = None,
    system_awareness: Any | None = None,
    reminder_service: Any | None = None,
    attachments: list[dict[str, Any]] | None = None,
    correlation_id: str | None = None,
    delegation_depth: int = 0,
    user_message: str = "",
    source_message_id: str = "",
    source_timestamp: Any = None,
    source_platform: str = "",
    origin_device_id: str | None = None,
    origin_os: str | None = None,
    client_surface: str = "",
    target_device_id: str | None = None,
) -> str:
    """Execute one allowlisted tool cleanly and return compact JSON string."""
    args: dict[str, Any] = {}
    if isinstance(raw_arguments, dict):
        args = raw_arguments
    elif isinstance(raw_arguments, str) and raw_arguments.strip():
        try:
            parsed = json.loads(raw_arguments)
            if isinstance(parsed, dict):
                args = parsed
        except json.JSONDecodeError:
            args = {}

    research_session_id = str(research_session_id or turn_id or "").strip() or None

    def _web_engine() -> Any:
        if web_intel is not None:
            return web_intel
        from web_intelligence import WebIntelligenceEngine

        return WebIntelligenceEngine(
            store.workspace_dir,
            auto_init=False,
            resource_coordinator=resource_coordinator,
        )

    def _vector_recall_engine() -> Any:
        if vector_engine is not None:
            return vector_engine
        from vector_engine import VectorRecallEngine

        return VectorRecallEngine(
            store.workspace_dir,
            auto_init=False,
            resource_coordinator=resource_coordinator,
        )

    try:
        if name in {
            "create_artifact",
            "revise_artifact",
            "convert_artifact",
            "deliver_artifact",
            "get_artifact_capabilities",
        }:
            service = artifact_service() if callable(artifact_service) else artifact_service
            if service is None:
                return json.dumps({"ok": False, "error": "Artifact service is unavailable."})
            if name == "get_artifact_capabilities":
                return json.dumps(
                    {"ok": True, "capabilities": service.capabilities().model_dump(mode="json")},
                    ensure_ascii=False,
                )
            if name == "deliver_artifact":
                artifact_id = str(args.get("artifact_id") or "")
                record = service.get(artifact_id)
                if record is None:
                    return json.dumps({"ok": False, "error": "Artifact not found."})
                if record.status.value != "complete":
                    return json.dumps({"ok": False, "error": "Artifact is not ready for delivery."})
                artifact_path = service.store.resolve_path(record.id)
                if artifact_path is None:
                    return json.dumps({"ok": False, "error": "Artifact file is unavailable."})
                if store is None:
                    return json.dumps({"ok": False, "error": "Friday operations storage is unavailable."})
                from ops_engine import OpsEngine

                telegram = OpsEngine(store.workspace_dir, auto_init=False)
                result = await telegram.send_telegram_document(
                    artifact_path,
                    filename=record.filename,
                    artifact_id=record.id,
                    caption=str(args.get("caption") or "").strip() or None,
                )
                return json.dumps(result, ensure_ascii=False)
            if not turn_id or not conversation_id and name == "create_artifact":
                return json.dumps({"ok": False, "error": "Server turn context is missing; no artifact was created."})
            if name == "create_artifact":
                from artifacts.models import ArtifactSpec

                try:
                    spec = ArtifactSpec.model_validate(
                        _normalize_artifact_spec(args.get("spec"))
                    )
                except Exception as exc:
                    return json.dumps(
                        {"ok": False, "error": _artifact_spec_error_text(exc)},
                        ensure_ascii=False,
                    )
                record = await asyncio.to_thread(
                    service.create,
                    spec,
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                )
            elif name == "revise_artifact":
                from artifacts.models import ArtifactSpec

                try:
                    spec = ArtifactSpec.model_validate(
                        _normalize_artifact_spec(args.get("spec"))
                    )
                except Exception as exc:
                    return json.dumps(
                        {"ok": False, "error": _artifact_spec_error_text(exc)},
                        ensure_ascii=False,
                    )
                record = await asyncio.to_thread(
                    service.revise,
                    str(args.get("artifact_id") or ""),
                    spec,
                    turn_id=turn_id,
                )
            else:
                record = await asyncio.to_thread(
                    service.convert,
                    str(args.get("artifact_id") or ""),
                    str(args.get("target_format") or ""),
                    turn_id=turn_id,
                )
            return json.dumps({"ok": True, "artifact": record.model_dump(mode="json")}, ensure_ascii=False)

        if name == "rollback_learning_batch":
            return json.dumps(
                {"ok": False, "error": "Batch rollback requires an explicit authenticated API action."},
                ensure_ascii=False,
            )

        if name == "check_all_devices_health":
            return json.dumps(await probe_device_ecosystem(DEFAULT_NODES), ensure_ascii=False)

        if name == "control_fedora":
            from device_routing import authorize_device_tool, is_running_on_fedora_host

            action = str(args.get("action") or "").strip()
            allowed, block_msg, routing_meta = authorize_device_tool(
                "control_fedora",
                origin_device_id=origin_device_id,
                origin_os=origin_os,
                client_surface=client_surface or source_platform,
                user_message=user_message,
                target_device_id=target_device_id,
            )
            if not allowed:
                return json.dumps(
                    {
                        "ok": False,
                        "error": "cross_device_blocked",
                        "message": block_msg,
                        **routing_meta,
                    },
                    ensure_ascii=False,
                )

            if _is_test_or_disabled():
                return json.dumps(
                    {
                        "ok": True,
                        "action": action,
                        "target_device_id": "fedora",
                        "target_os": "linux",
                        "selected_adapter": "fedora_allowlisted_cli",
                        "simulated": True,
                        "glass_url": GLASS_MUTLAK_URL,
                        **routing_meta,
                    }
                )

            # Separate Fedora host execution vs remote VPS->Fedora RPC so non-Fedora hosts NEVER throw FileNotFoundError!
            on_fedora_host = is_running_on_fedora_host()
            if action == "battery_status":
                if not on_fedora_host:
                    return json.dumps(
                        {
                            "ok": False,
                            "error": "remote_adapter_unavailable",
                            "target_device_id": "fedora",
                            "target_os": "linux",
                            "selected_adapter": "openclaw_fedora_rpc",
                            "message": "Battery status must be read on the Fedora laptop itself, not on this backend host.",
                            **routing_meta,
                        },
                        ensure_ascii=False,
                    )
                bats = []
                power_dir = Path("/sys/class/power_supply")
                if power_dir.is_dir():
                    for b in sorted(power_dir.glob("BAT*")):
                        try:
                            bats.append(
                                {
                                    "name": b.name,
                                    "capacity_pct": int((b / "capacity").read_text().strip()),
                                    "status": (b / "status").read_text().strip(),
                                }
                            )
                        except OSError:
                            pass
                return json.dumps(
                    {
                        "ok": True,
                        "target_device_id": "fedora",
                        "target_os": "linux",
                        "selected_adapter": "fedora_local_sysfs",
                        "batteries": bats,
                        "host": collect_host_metrics(),
                        **routing_meta,
                    }
                )

            cmd = FEDORA_ALLOWLISTED_COMMANDS.get(action)
            if not cmd:
                return json.dumps(
                    {
                        "ok": False,
                        "error": f"Action '{action}' is not allowlisted for fedora",
                        "target_device_id": "fedora",
                        "target_os": "linux",
                        **routing_meta,
                    }
                )

            if not on_fedora_host:
                nodes = await probe_tailscale_nodes(DEFAULT_NODES)
                fed = next((n for n in nodes if n.get("name") == "fedora"), None)
                if not fed or not fed.get("online"):
                    return json.dumps(
                        {
                            "ok": False,
                            "online": False,
                            "target_device_id": "fedora",
                            "target_os": "linux",
                            "selected_adapter": "openclaw_fedora_rpc",
                            "last_seen": fed.get("last_seen") if fed else None,
                            "error": "Fedora laptop is currently offline on Tailscale.",
                            **routing_meta,
                        },
                        ensure_ascii=False,
                    )
                oc_bin = _find_openclaw_bin()
                if not oc_bin:
                    return json.dumps(
                        {
                            "ok": False,
                            "error": "remote_adapter_unavailable",
                            "error_class": "missing_binary",
                            "target_device_id": "fedora",
                            "target_os": "linux",
                            "selected_adapter": "openclaw_fedora_rpc",
                            "message": "Remote Fedora dispatch isn't available from this host (openclaw binary not found).",
                            **routing_meta,
                        },
                        ensure_ascii=False,
                    )
                cmd = [oc_bin, "nodes", "run", "--node", "fedora", action]
                adapter_name = "openclaw_fedora_rpc"
            else:
                adapter_name = "fedora_allowlisted_cli"

            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=10.0)
            except FileNotFoundError as exc:
                return json.dumps(
                    {
                        "ok": False,
                        "error": "missing_binary",
                        "error_class": "missing_binary",
                        "binary": cmd[0],
                        "target_device_id": "fedora",
                        "target_os": "linux",
                        "selected_adapter": adapter_name,
                        "message": f"Required command '{cmd[0]}' is not installed on the target Fedora environment ({exc}).",
                        **routing_meta,
                    },
                    ensure_ascii=False,
                )
            except asyncio.TimeoutError:
                return json.dumps(
                    {
                        "ok": False,
                        "error": "timeout",
                        "target_device_id": "fedora",
                        "target_os": "linux",
                        "selected_adapter": adapter_name,
                        "message": f"Timed out waiting for Fedora action '{action}'.",
                        **routing_meta,
                    },
                    ensure_ascii=False,
                )

            stdout = out_b.decode("utf-8", errors="replace").strip()
            stderr = err_b.decode("utf-8", errors="replace").strip()
            if action == "top_processes":
                stdout = "\n".join(stdout.splitlines()[:12])

            res: dict[str, Any] = {
                "ok": proc.returncode == 0,
                "action": action,
                "target_device_id": "fedora",
                "target_os": "linux",
                "selected_adapter": adapter_name,
                "stdout": stdout[:1800],
                "stderr": stderr[:400],
                **routing_meta,
            }
            if action.startswith("glass_"):
                res["glass_url"] = GLASS_MUTLAK_URL
            return json.dumps(res, ensure_ascii=False)

        if name == "control_desktop_pc":
            from device_routing import authorize_device_tool

            action = str(args.get("action") or "").strip()
            target = str(args.get("target") or "").strip() or None
            allowed, block_msg, routing_meta = authorize_device_tool(
                "control_desktop_pc",
                origin_device_id=origin_device_id,
                origin_os=origin_os,
                client_surface=client_surface or source_platform,
                user_message=user_message,
                target_device_id=target_device_id,
            )
            if not allowed:
                return json.dumps(
                    {"ok": False, "error": "cross_device_blocked", "message": block_msg, **routing_meta},
                    ensure_ascii=False,
                )
            allowed_pc = {"pc_stats", "pc_launch", "pc_kill", "pc_lock", "pc_sleep"}
            if action not in allowed_pc:
                return json.dumps({"ok": False, "error": f"Disallowed PC action '{action}'"})
            if action == "pc_launch" and (not target or target not in PC_LAUNCH_APPS):
                return json.dumps({"ok": False, "error": f"Allowed launch apps: {sorted(PC_LAUNCH_APPS)}"})
            if action == "pc_kill" and (not target or target not in PC_KILL_PROCESSES):
                return json.dumps({"ok": False, "error": f"Allowed kill processes: {sorted(PC_KILL_PROCESSES)}"})

            win_node = (
                origin_device_id
                if origin_device_id and (origin_os or "").lower() == "windows"
                else "DESKTOP-8M96RAT"
            )
            if _is_test_or_disabled():
                return json.dumps(
                    {
                        "ok": True,
                        "node": win_node,
                        "target_device_id": win_node,
                        "target_os": "windows",
                        "selected_adapter": "openclaw_windows_rpc",
                        "action": action,
                        "target": target,
                        "simulated": True,
                        **routing_meta,
                    }
                )

            nodes = await probe_tailscale_nodes(DEFAULT_NODES)
            pc = next((n for n in nodes if n.get("name") in {win_node, "DESKTOP-8M96RAT"}), None)
            if not pc or not pc.get("online"):
                return json.dumps(
                    {
                        "ok": False,
                        "online": False,
                        "target_device_id": win_node,
                        "target_os": "windows",
                        "selected_adapter": "openclaw_windows_rpc",
                        "last_seen": pc.get("last_seen") if pc else None,
                        "error": f"{win_node} is currently offline on Tailscale. The task has not been redirected to another device.",
                        **routing_meta,
                    },
                    ensure_ascii=False,
                )
            oc_bin = _find_openclaw_bin()
            if not oc_bin:
                return json.dumps(
                    {
                        "ok": False,
                        "error": "missing_binary",
                        "target_device_id": win_node,
                        "target_os": "windows",
                        "selected_adapter": "openclaw_windows_rpc",
                        "message": "openclaw binary unavailable for Windows RPC.",
                        **routing_meta,
                    }
                )
            cmd = [oc_bin, "nodes", "run", "--node", str(pc["name"]), action]
            if target:
                cmd.append(target)
            try:
                proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            except FileNotFoundError as exc:
                return json.dumps(
                    {
                        "ok": False,
                        "error": "missing_binary",
                        "target_device_id": win_node,
                        "target_os": "windows",
                        "selected_adapter": "openclaw_windows_rpc",
                        "message": f"openclaw RPC binary missing ({exc}).",
                        **routing_meta,
                    }
                )
            return json.dumps(
                {
                    "ok": proc.returncode == 0,
                    "target_device_id": str(pc["name"]),
                    "target_os": "windows",
                    "selected_adapter": "openclaw_windows_rpc",
                    "stdout": out_b.decode("utf-8", errors="replace").strip()[:1600],
                    "stderr": err_b.decode("utf-8", errors="replace").strip()[:400],
                    **routing_meta,
                }
            )

        if name == "set_tactical_protocol":
            mode = str(args.get("mode") or "normal").strip().lower()
            if mode not in ALLOWED_PROTOCOLS:
                return json.dumps({"ok": False, "error": f"Invalid protocol '{mode}'"})
            hours_raw = args.get("hours")
            hours = float(hours_raw) if hours_raw is not None else None
            proto = store.set_protocol_overlay(mode, hours=hours)
            return json.dumps({"ok": True, "protocol": proto}, ensure_ascii=False)

        if name == "run_friday_doctor":
            svc = LiveTelemetryService(store.workspace_dir)
            if bool(args.get("heal")):
                res = await svc.heal_doctor()
            else:
                radar = await svc.sync_radar(force=True)
                res = radar.get("doctor") or {"error": radar.get("errors", {}).get("doctor", "unavailable")}
            return json.dumps(res, ensure_ascii=False)

        if name == "run_sentinel_scan":
            if _is_test_or_disabled():
                return json.dumps({"ok": True, "simulated": True, "nodes_checked": len(DEFAULT_NODES)})
            local_ss_proc = await asyncio.create_subprocess_exec(
                "ss", "-tulpnH", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            vps_auth_proc = await asyncio.create_subprocess_exec(
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", "-o", "StrictHostKeyChecking=no",
                "ubuntu@100.103.133.90",
                "ss -tulpnH | head -n 20; echo '---AUTH---'; journalctl -u ssh -n 80 --no-pager 2>/dev/null | grep -iE 'Failed|Invalid' | wc -l || true",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            (ss_out, _), (vps_out, _), nodes = await asyncio.gather(
                asyncio.wait_for(local_ss_proc.communicate(), timeout=3.0),
                asyncio.wait_for(vps_auth_proc.communicate(), timeout=5.0),
                probe_tailscale_nodes(DEFAULT_NODES),
            )
            return json.dumps(
                {
                    "tailnet_nodes": [{"name": n["name"], "ip": n["ip"], "online": n["online"]} for n in nodes],
                    "fedora_listening_sample": ss_out.decode("utf-8", errors="replace").splitlines()[:15],
                    "vps_perimeter_probe": vps_out.decode("utf-8", errors="replace").strip(),
                },
                ensure_ascii=False,
            )

        if name == "web_search":
            query = str(args.get("query") or "").strip()
            focus = str(args.get("focus") or "general").strip()
            if not query:
                return json.dumps({"error": "query is required"})
            if _is_test_or_disabled():
                return json.dumps({"query": query, "web_results": [], "news_results": [], "simulated": True})
            we = _web_engine()
            cat_map = {"general": "general", "news": "news", "tech": "docs"}
            res = await we.search(query, category=cat_map.get(focus, "general"), limit=8)
            return json.dumps(res, ensure_ascii=False)

        if name == "fetch_webpage":
            raw_url = str(args.get("url") or "").strip()
            from web_intelligence import WebIntelligenceEngine, validate_public_url

            ok_url, info = validate_public_url(raw_url)
            if not ok_url:
                return json.dumps({"ok": False, "error": info, "blocked": True})
            if _is_test_or_disabled():
                return json.dumps({"ok": True, "url": info, "simulated": True})
            we = _web_engine()
            res = await we.fetch_url(
                info,
                force_refresh=bool(args.get("force_refresh")),
                allow_browser_escalation=True,
                max_chars=7500,
                research_session_id=research_session_id,
            )
            return json.dumps(res, ensure_ascii=False)

        if name == "get_research_session":
            if not research_session_id:
                return json.dumps({"ok": False, "error": "research_session_unavailable"})
            we = _web_engine()
            session = we.get_research_session(research_session_id)
            if session is None:
                return json.dumps(
                    {"ok": False, "error": "research_session_not_found", "session_id": research_session_id},
                    ensure_ascii=False,
                )
            return json.dumps({"ok": True, "session": session}, ensure_ascii=False)

        if name == "browse_page":
            raw_url = str(args.get("url") or "").strip()
            we = _web_engine()
            res = await we.browse_page(
                raw_url,
                max_chars=7500,
                take_screenshot=bool(args.get("screenshot")),
                full_page=bool(args.get("full_page")),
                screenshot_selector=str(args.get("screenshot_selector") or "").strip(),
                actions=args.get("actions") if isinstance(args.get("actions"), list) else None,
                selectors=args.get("selectors") if isinstance(args.get("selectors"), list) else None,
                capture_json=bool(args.get("capture_json")),
                network_url_filter=str(args.get("network_url_filter") or "").strip(),
                include_a11y=bool(args.get("include_a11y")),
                allow_downloads=bool(args.get("allow_downloads")),
                prefer_static=bool(args.get("prefer_static")),
            )
            if res.pop("screenshot_bytes", None):
                res["screenshot_captured"] = True
            return json.dumps(res, ensure_ascii=False)

        if name == "crawl_website":
            raw_url = str(args.get("url") or "").strip()
            we = _web_engine()
            res = await we.crawl_website(
                raw_url,
                max_pages=int(args.get("max_pages") or 5),
                max_depth=int(args.get("max_depth") or 2),
                render_js=bool(args.get("render_js")),
                discover_sitemap=bool(args.get("discover_sitemap")),
                allowed_domains=args.get("allowed_domains") if isinstance(args.get("allowed_domains"), list) else None,
                selectors=args.get("selectors") if isinstance(args.get("selectors"), list) else None,
                background=bool(args.get("background")),
            )
            return json.dumps(res, ensure_ascii=False)

        if name == "get_crawl_status":
            job_id = str(args.get("job_id") or "").strip()
            we = _web_engine()
            if bool(args.get("resume")):
                res = await we.resume_crawl(job_id)
            else:
                res = we.get_crawl_status(
                    job_id,
                    export_format=str(args.get("export_format") or "").strip(),
                )
            return json.dumps(res, ensure_ascii=False)

        if name == "get_web_cache_stats":
            we = _web_engine()
            return json.dumps(
                {"capabilities": we.get_capabilities(), "cache": we.get_cache_stats()},
                ensure_ascii=False,
            )

        if name == "load_research_source":
            source_id = str(args.get("source_id") or "").strip()
            if not source_id:
                return json.dumps({"ok": False, "error": "source_id_required"})
            if not research_session_id:
                return json.dumps({"ok": False, "error": "research_session_unavailable"})
            we = _web_engine()
            source = we.load_research_source(research_session_id, source_id)
            if source is None:
                return json.dumps({"ok": False, "error": "source_not_found", "source_id": source_id})
            if source.get("text_status") != "stored":
                return json.dumps(
                    {
                        "ok": False,
                        "error": source.get("error") or "source_text_unavailable",
                        "source_id": source_id,
                        "title": source.get("title"),
                        "url": source.get("canonical_url"),
                        "text_status": source.get("text_status"),
                    },
                    ensure_ascii=False,
                )
            return json.dumps({"ok": True, **source}, ensure_ascii=False)

        if name == "research_grounded":
            query = str(args.get("query") or "").strip()
            if not query:
                return json.dumps({"error": "query is required"})
            if _is_test_or_disabled():
                return json.dumps({"query": query, "simulated": True})
            rc, out, err = await _exec_allowlisted_cli(store.workspace_dir, "friday-research", [query, "--json"], timeout=16.0)
            if rc == 0 and out:
                return out[:6000]
            return json.dumps({"error": err or f"friday-research exited {rc}"})

        if name == "check_commute_weather":
            raw_loc = str(args.get("location") or "").strip()
            metadata_only = bool(args.get("metadata_only"))
            if _is_test_or_disabled() and not metadata_only:
                return json.dumps({"ok": False, "status": "unavailable", "location": raw_loc or None, "error": "Live weather is disabled in test/offline mode."})
            from web_intel.weather import WeatherIntelligence

            extra_aliases: dict[str, str] = {}
            try:
                from commute_planner import CommutePlanner
                from ops_engine import OpsEngine

                _ops = OpsEngine(store.workspace_dir, auto_init=False)
                _cp = CommutePlanner(connect_fn=_ops._connect, lock=_ops._lock, auto_init=True)
                for prof in _cp.list_profiles(include_disabled=False):
                    dest_target = str(prof.get("destination_key") or prof.get("destination_label") or "").strip()
                    orig_target = str(prof.get("origin_key") or prof.get("origin_label") or "").strip()
                    if dest_target:
                        for al in prof.get("destination_aliases") or []:
                            if str(al).strip():
                                extra_aliases[str(al).strip().casefold()] = dest_target
                    if orig_target and str(prof.get("id") or "") == "route-home-campus":
                        extra_aliases.setdefault("rumah", orig_target)
                        extra_aliases.setdefault("home", orig_target)
            except Exception:
                extra_aliases = {}

            weather = WeatherIntelligence(_web_engine(), extra_aliases=extra_aliases)
            if metadata_only:
                return json.dumps(_weather_tool_evidence(weather.get_latest_cached_update()), ensure_ascii=False)
            refresh = bool(args.get("refresh"))
            include_warnings = bool(args.get("include_warnings"))
            historical_mode = bool(args.get("historical_mode"))
            temporal_meta = args.get("_temporal_meta") if isinstance(args.get("_temporal_meta"), dict) else None
            origin = str(args.get("origin") or "").strip()
            destination = str(args.get("destination") or "").strip()
            raw_locations_list = [
                str(x).strip()
                for x in (args.get("locations") or [])
                if isinstance(args.get("locations"), list) and str(x).strip()
            ][:12]
            unit_system = str(args.get("unit_system") or "").strip().lower()
            departure_time = str(args.get("departure_time") or "").strip() or None
            arrival_time = str(args.get("arrival_time") or "").strip() or None
            lat_arg = args.get("latitude")
            lon_arg = args.get("longitude")

            if include_warnings:
                provinces = args.get("provinces")
                if not isinstance(provinces, list) or not provinces:
                    provinces = ["Jabodetabek"]
                warnings = await weather.get_warnings(provinces, refresh=refresh)
                if not origin and not destination and not raw_locations_list and raw_loc.casefold() in {"indonesia", "nasional"}:
                    return json.dumps(_weather_tool_evidence(warnings), ensure_ascii=False)
            else:
                warnings = None

            if isinstance(lat_arg, (int, float)) and isinstance(lon_arg, (int, float)):
                result = await weather.get_weather_by_coords(
                    float(lat_arg),
                    float(lon_arg),
                    label=raw_loc or f"{lat_arg:.4f}, {lon_arg:.4f}",
                    include_history=True,
                    refresh=refresh,
                )
            elif raw_locations_list:
                result = await weather.get_multi_weather(
                    raw_locations_list,
                    window_start=str(args.get("window_start") or "").strip() or None,
                    window_end=str(args.get("window_end") or "").strip() or None,
                    refresh=refresh,
                )
            elif historical_mode and raw_loc:
                # Resolve coordinates first so we can fetch Open-Meteo past_days historical observations
                point = await weather._resolve_location(raw_loc)
                if point.get("status") == "resolved" and point.get("latitude") is not None and point.get("longitude") is not None:
                    result = await weather.get_weather_by_coords(
                        float(point["latitude"]),
                        float(point["longitude"]),
                        label=str(point.get("display") or raw_loc),
                        include_history=True,
                        refresh=refresh,
                    )
                else:
                    result = await weather.get_weather(
                        raw_loc,
                        window_start=str(args.get("window_start") or "").strip() or None,
                        window_end=str(args.get("window_end") or "").strip() or None,
                        refresh=refresh,
                    )
            elif origin or destination or not raw_loc:
                result = await weather.get_commute_weather(
                    origin or "Pekayon",
                    destination or "Cikarang Utara",
                    departure_time=departure_time,
                    arrival_time=arrival_time,
                    refresh=refresh,
                )
            elif raw_loc.casefold() in {"jabodetabek", "sekitar", "semua", "all"}:
                window_start = str(args.get("window_start") or "").strip() or None
                window_end = str(args.get("window_end") or "").strip() or None
                locations = await asyncio.gather(
                    *(
                        weather.get_weather(name, window_start=window_start, window_end=window_end, refresh=refresh)
                        for name in (
                            "Pekayon", "Waluya", "Gambir", "Pancoran Mas", "Paledang", "Sukarasa",
                            "Bekasi Kota", "Wanasari",
                        )
                    ),
                    return_exceptions=True,
                )
                location_results = [
                    item if isinstance(item, dict) else {"ok": False, "status": "unavailable", "error": str(item)}
                    for item in locations
                ]
                usable_count = sum(item.get("ok") is True for item in location_results)
                result = {
                    "ok": usable_count > 0,
                    "status": "ok" if usable_count == len(location_results) else "partial" if usable_count else "unavailable",
                    "coverage": {"requested": len(location_results), "usable": usable_count},
                    "locations": location_results,
                    "trust_level": "untrusted_external_web",
                }
            else:
                result = await weather.get_weather(
                    raw_loc,
                    window_start=str(args.get("window_start") or "").strip() or None,
                    window_end=str(args.get("window_end") or "").strip() or None,
                    refresh=refresh,
                )
            if warnings is not None:
                result["warnings"] = warnings
            if unit_system in {"metric", "imperial"}:
                result["unit_system"] = unit_system
            result["data_kind"] = "historical_observation" if historical_mode else "forecast"
            if temporal_meta is not None:
                result["temporal_resolution"] = temporal_meta
            return json.dumps(_weather_tool_evidence(result), ensure_ascii=False)

        if name == "get_gaming_deals":
            hero = str(args.get("dota_hero") or "").strip()
            radar = await _get_fast_radar(store, force=bool(args.get("refresh")))
            out: dict[str, Any] = {
                "deals": ((radar.get("gaming") or {}).get("deals") or [])[:10],
                "error": radar.get("errors", {}).get("gaming"),
            }
            if hero and not _is_test_or_disabled():
                rc, dota_out, _ = await _exec_allowlisted_cli(
                    store.workspace_dir, "gameradar", ["dota", "--hero", hero, "--json"], timeout=10.0
                )
                if rc == 0 and dota_out:
                    out["dota_guide"] = dota_out[:2500]
            return json.dumps(out, ensure_ascii=False)

        if name == "get_github_trending":
            lang = str(args.get("language") or "").strip()
            if lang and not _is_test_or_disabled():
                rc, out, err = await _exec_allowlisted_cli(
                    store.workspace_dir, "ghradar", ["trending", "--lang", lang, "--json"], timeout=14.0
                )
                if rc == 0 and out:
                    return out[:5000]
                return json.dumps({"error": err or f"ghradar exited {rc}"})
            radar = await _get_fast_radar(store, force=bool(args.get("refresh")))
            gh = radar.get("github") or {"error": radar.get("errors", {}).get("github", "unavailable")}
            if isinstance(gh, dict) and isinstance(gh.get("repos"), list):
                gh = {**gh, "repos": gh["repos"][:8]}
            return json.dumps(gh, ensure_ascii=False)

        if name == "get_campus_schedule":
            from campus_engine import build_campus_briefing
            from compute_mesh import CAMPUS_JOB

            date_query = str(args.get("date_query") or "").strip()
            force_refresh = bool(args.get("refresh"))
            campus_raw = store.get_campus()
            campus_mesh = store.campus_mesh
            mesh_configured = campus_mesh is not None and await asyncio.to_thread(campus_mesh.campus_is_configured)
            explicit_sync = re.fullmatch(
                r"(?i)(?:friday[, ]+)?(?:(?:please|coba|tolong)s+)?(?:sync|sinkronkan|sinkronisasi)s+kulon"
                r"(?:s+(?:via|lewat|pakai|using)s+(pc|desktop|windows|laptop|fedora)(?:s+(?:gw|saya|aja))?)?[.! ]*",
                user_message.strip(),
            )
            sync_job = None
            if explicit_sync and campus_mesh is not None and not _is_test_or_disabled():
                device = (explicit_sync.group(1) or "").lower()
                platform = {"pc": "win32", "desktop": "win32", "windows": "win32", "laptop": "linux", "fedora": "linux"}.get(device, "")
                try:
                    queued = await asyncio.to_thread(campus_mesh.enqueue_job, job_type=CAMPUS_JOB, payload={"platform": platform})
                    sync_job = {"job_id": queued["job"]["job_id"], "deduped": queued["deduped"],
                                "status": queued["job"]["status"], "requested_platform": platform}
                except ValueError:
                    sync_job = {"status": "unavailable", "reason": "compute_queue_full"}

            cache_mtime = store.campus_sync_timestamp(campus_raw) or None

            # Auto-refresh if cache is missing or older than 90 minutes (live VPS only)
            cache_stale = not campus_raw
            if cache_mtime is not None and not cache_stale:
                cache_stale = (time.time() - cache_mtime) > 5400

            sync_attempted = False
            sync_ok = False
            sync_error: str | None = None
            sync_attempted_at = None
            if (force_refresh or cache_stale) and not mesh_configured and not explicit_sync and not _is_test_or_disabled():
                sync_attempted = True
                sync_attempted_at = datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S WIB")
                rc, out, err = await _exec_allowlisted_cli(
                    store.workspace_dir, "kulon", ["json"], timeout=25.0
                )
                if rc == 0 and out.strip():
                    try:
                        parsed = json.loads(out)
                        if isinstance(parsed, dict) and parsed.get("courses"):
                            if store.campus_sync_timestamp(parsed) > (cache_mtime or 0):
                                campus_raw = parsed
                                cache_mtime = store.campus_sync_timestamp(parsed)
                                sync_ok = True
                            else:
                                sync_error = "Legacy CLI returned its existing snapshot"
                        else:
                            sync_error = "Kulon returned no courses"
                    except json.JSONDecodeError:
                        sync_error = "Kulon returned malformed JSON"
                else:
                    sync_error = (err or f"kulon exited with code {rc}").strip()[:200]

            if not campus_raw:
                radar = await _get_fast_radar(store, force=force_refresh)
                campus_raw = store.get_campus() or radar.get("campus")
                cache_mtime = store.campus_sync_timestamp(campus_raw) or None

            if not isinstance(campus_raw, dict):
                return json.dumps(
                    {
                        "ok": False,
                        "synced": False,
                        "freshness": "unavailable",
                        "sync_attempted": sync_attempted,
                        "sync_attempted_at": sync_attempted_at,
                        "sync_error": sync_error,
                        "sync_job": sync_job,
                        "error": "Kulon schedule not synced locally yet. Run kulon sync.",
                    },
                    ensure_ascii=False,
                )

            briefing = build_campus_briefing(campus_raw, query=date_query)

            # Authoritative freshness: last successful Kulon sync recorded in the cache,
            # never the service start time and never an attempt that failed.
            last_synced = str(campus_raw.get("last_synced") or "").strip()
            age_seconds: int | None = None
            if cache_mtime is not None:
                age_seconds = max(0, int(time.time() - cache_mtime))
            if not last_synced:
                freshness = "unknown"
            elif age_seconds is None:
                freshness = "unknown"
            elif age_seconds > 5400:
                freshness = "stale"
            else:
                freshness = "fresh"

            briefing["freshness"] = {
                "status": freshness,
                "last_successful_sync": last_synced or "unknown",
                "cache_age_seconds": age_seconds,
                "sync_attempted": sync_attempted,
                "sync_attempted_at": sync_attempted_at,
                "sync_succeeded": sync_ok if sync_attempted else None,
                "sync_error": sync_error,
                "timezone": "Asia/Jakarta",
                "source": "kulon",
                "source_worker_id": campus_raw.get("source_worker_id"),
            }
            if sync_job:
                briefing["sync_job"] = sync_job
            return json.dumps(briefing, ensure_ascii=False)

        if name == "search_media":
            from media_engine import search_media

            q = str(args.get("query") or "").strip()
            plat = str(args.get("platform") or "all").strip().lower()
            rec = str(args.get("recency") or "any").strip().lower()
            srt = str(args.get("sort_by") or "relevance").strip().lower()
            lim = int(args.get("limit") or 5)
            out = await search_media(q, platform=plat, limit=lim, recency=rec, sort_by=srt)
            return json.dumps(out, ensure_ascii=False)

        if name == "analyze_media":
            from media_engine import analyze_media

            target_url = str(args.get("url") or "").strip()
            question = str(args.get("question") or "Explain what this video or audio is about in detail.").strip()
            out = await analyze_media(target_url, question=question, web_intel=_web_engine())
            return json.dumps(out, ensure_ascii=False)

        if name == "run_domino_sim":
            scenario = str(args.get("scenario") or "").strip()
            if not scenario:
                return json.dumps({"error": "scenario is required"})
            chains = store.predict_chain(scenario)
            if _is_test_or_disabled():
                return json.dumps({"scenario": scenario, "chains": chains, "simulated": True}, ensure_ascii=False)
            rc, out, _ = await _exec_allowlisted_cli(store.workspace_dir, "friday-sim", [scenario, "--json"], timeout=22.0)
            if rc == 0 and out:
                return out[:5000]
            return json.dumps({"scenario": scenario, "chains": chains}, ensure_ascii=False)

        if name == "run_adversarial_council":
            topic = str(args.get("topic") or "").strip()
            if not topic:
                return json.dumps({"error": "topic is required"})
            if _is_test_or_disabled():
                return json.dumps({"topic": topic, "simulated": True})
            rc, out, err = await _exec_allowlisted_cli(store.workspace_dir, "friday-council", [topic, "--json"], timeout=30.0)
            if rc == 0 and out:
                return out[:6000]
            return json.dumps({"error": err or f"friday-council exited {rc}"})

        if name == "manage_friday_memory":
            action = str(args.get("action") or "search").lower()
            from learning_engine import (
                SelfLearningEngine,
                _CURRENT_STATE_UPDATE_RE,
                _FIRST_PERSON_RE,
                _PLANNED_STATE_UPDATE_RE,
                _SENSITIVE_PERSONAL_RE,
            )

            learner = SelfLearningEngine(store.workspace_dir, auto_init=False)
            current_text = str(user_message or "").strip()
            current_lower = current_text.lower()
            hypothetical_intent = bool(re.search(
                r"\b(what if|hypothetically|suppose|imagine|pretend|for example|misalnya|seandainya|"
                r"should i|should we|if i|if we|mungkin|maybe)\b",
                current_lower,
            ))
            negated_memory_action = bool(re.search(
                r"\b(don't|do not|never|jangan|tidak|nggak|gak|ga)\s+(?:ever\s+)?"
                r"(?:remember|ingat|save|simpan|store|catat|keep|forget|lupakan|archive|arsipkan|remove|hapus)\b",
                current_lower,
            ))
            fact_id = args.get("fact_id")
            action_prefix = r"^\s*(?:(?:please|kindly)\s+|(?:can|could|would|will)\s+you\s+|i want you to\s+|i'd like you to\s+)?"
            explicit_save = bool(re.search(
                action_prefix + r"(?:remember|ingat|save|simpan|store|catat|keep in mind)\s+"
                r"(?:that|this|these|the|my|me|i|bahwa|ya|ini|memori|memory|fact|preference)\b",
                current_lower,
            )) and not (hypothetical_intent or negated_memory_action)
            explicit_correction = bool(re.search(
                r"\b(actually|correction|correct|koreksi|wrong|incorrect|salah|keliru|not true|wasn't|was not|never owned)\b",
                current_lower,
            )) and bool(_FIRST_PERSON_RE.search(current_text)) and not hypothetical_intent and (
                not current_text.endswith("?")
                or bool(re.search(action_prefix + r"(?:correct|fix|koreksi|perbaiki)\b", current_lower))
            )
            explicit_state_change = bool(
                _FIRST_PERSON_RE.search(current_text)
                and _CURRENT_STATE_UPDATE_RE.search(current_text)
                and not _PLANNED_STATE_UPDATE_RE.search(current_text)
            ) and not hypothetical_intent
            explicit_memory_edit = bool(re.search(
                action_prefix + r"(?:update|updated|change|replace|edit|perbarui|ubah|ganti|correct|fix|koreksi)\b.{0,80}"
                r"\b(?:memory|fact|gpu|monitor|laptop|phone|preferensi|memori|fakta)\b",
                current_lower,
            )) and not hypothetical_intent
            explicit_archive = bool(re.search(
                action_prefix + r"(?:forget|lupakan|archive|arsipkan|remove|hapus|delete)\b",
                current_lower,
            )) and not (hypothetical_intent or negated_memory_action)
            explicit_restore = bool(re.search(
                action_prefix + r"(?:restore|pulihkan|unarchive|kembalikan)\b",
                current_lower,
            )) and not hypothetical_intent

            if action == "search":
                q = str(args.get("query") or "").strip()
                graph = store.get_memory_graph(q=q)
                matched_ids = set(graph.get("matched_rule_ids") or [])
                rules = [r for r in (graph.get("rules") or []) if not matched_ids or r.get("id") in matched_ids]
                return json.dumps(
                    {
                        "query": q,
                        "rules": rules[:6],
                        "causal_cascades": store.predict_chain(q) if q else [],
                        "skills_count": len(graph.get("skills") or []),
                    },
                    ensure_ascii=False,
                )
            if action in {"history", "recall_when"}:
                q = str(args.get("query") or current_text).strip()
                thist = learner.recall_temporal_history(q, limit=6)
                safe_facts = [f for f in thist.get("facts", []) if f.get("sensitivity") != "sensitive"]
                return json.dumps({"ok": True, "query": q, "facts": safe_facts, "episodes": thist.get("episodes", [])}, ensure_ascii=False)
            if action == "consolidate":
                res = learner.consolidate_related_memories(limit=80)
                return json.dumps(res, ensure_ascii=False)
            if action == "prospective_list":
                from personal_os import PersonalOSEngine

                pos = PersonalOSEngine(store.workspace_dir, auto_init=False)
                pos.ensure_schema()
                return json.dumps({"ok": True, "commitments": pos.list_open_loops(status="open", limit=20)}, ensure_ascii=False)
            if action == "search_facts":
                q = str(args.get("query") or current_text).strip()
                facts = learner.recall_personal_facts(q, limit=5)
                safe_facts = [
                    {k: f.get(k) for k in ("id", "category", "fact", "status", "tier", "confidence", "first_mentioned_at", "source_platform", "conversation_id", "superseded_by", "discussed_when")}
                    for f in facts
                ]
                return json.dumps({"query": q, "facts": safe_facts}, ensure_ascii=False)
            if action == "read_fact":
                if not isinstance(fact_id, int) or isinstance(fact_id, bool):
                    return json.dumps({"ok": False, "error": "A stable fact_id is required."})
                fact = learner.get_personal_fact(fact_id)
                return json.dumps({"fact": fact}, ensure_ascii=False) if fact else json.dumps({"ok": False, "error": "Fact not found."})
            if action == "create_fact":
                fact_text = str(args.get("fact") or "").strip()
                if not explicit_save:
                    return json.dumps({"ok": False, "error": "Creating durable memory requires a direct save/remember request in the current user message."})
                if _SENSITIVE_PERSONAL_RE.search(fact_text):
                    return json.dumps({"ok": False, "error": "Sensitive Tier 1 information cannot be created through autonomous memory tools."})
                try:
                    fact = learner.add_personal_fact(
                        fact=fact_text,
                        category=str(args.get("category") or "context"),
                        evidence=current_text[:180],
                        confidence=0.86,
                        source_platform=source_platform or "web",
                        conversation_id=conversation_id or "",
                        message_id=source_message_id,
                        source_timestamp=source_timestamp,
                    )
                except ValueError as exc:
                    return json.dumps({"ok": False, "error": str(exc)})
                if vector_engine is not None and fact.get("id"):
                    await asyncio.to_thread(
                        vector_engine.upsert_document,
                        doc_key=f"personal_fact:{fact['id']}",
                        kind="personal_fact",
                        title=f"Personal ({fact.get('category', 'context')})",
                        text=str(fact.get("fact") or ""),
                        meta={"id": fact["id"], "category": fact.get("category", "context"), "revision": 1},
                    )
                return json.dumps({"ok": True, "fact": fact}, ensure_ascii=False)
            if action in {"correct_fact", "supersede_fact"}:
                authorized_change = (
                    explicit_correction or explicit_memory_edit
                    if action == "correct_fact"
                    else explicit_state_change or explicit_memory_edit
                )
                if not authorized_change:
                    return json.dumps({"ok": False, "error": "A correction or current-state change must be supported by the current user message."})
                if not isinstance(fact_id, int) or isinstance(fact_id, bool):
                    return json.dumps({"ok": False, "error": "A stable fact_id is required."})
                old_fact = learner.get_personal_fact(fact_id)
                if not old_fact:
                    return json.dumps({"ok": False, "error": "Fact not found."})
                if int(old_fact.get("tier") or 2) != 2 or old_fact.get("sensitivity") == "sensitive":
                    return json.dumps({"ok": False, "error": "Tier 1 or protected memories require the authenticated memory controls."})
                try:
                    updated = learner.correct_personal_fact(
                        fact_id,
                        str(args.get("fact") or ""),
                        category=str(args.get("category") or old_fact.get("category") or "context"),
                        reason=str(args.get("reason") or current_text[:120] or "user_update"),
                        change_kind="supersession" if action == "supersede_fact" else "correction",
                        source_platform=source_platform or "web",
                        conversation_id=conversation_id or "",
                        message_id=source_message_id,
                        source_timestamp=source_timestamp,
                        vector_engine=vector_engine,
                    )
                except (ValueError, PermissionError) as exc:
                    return json.dumps({"ok": False, "error": str(exc)})
                return json.dumps({"ok": True, "fact": updated}, ensure_ascii=False)
            if action == "archive_fact":
                if not explicit_archive:
                    return json.dumps({"ok": False, "error": "Archiving requires an explicit current user request to forget or remove this memory."})
                if not isinstance(fact_id, int) or isinstance(fact_id, bool):
                    return json.dumps({"ok": False, "error": "A stable fact_id is required."})
                old_fact = learner.get_personal_fact(fact_id)
                if not old_fact:
                    return json.dumps({"ok": False, "error": "Fact not found."})
                if int(old_fact.get("tier") or 2) != 2 or old_fact.get("sensitivity") == "sensitive":
                    return json.dumps({"ok": False, "error": "Tier 1 or protected memories require the authenticated memory controls."})
                archived = learner.archive_personal_fact(fact_id, vector_engine=vector_engine)
                return json.dumps({"ok": archived, "status": "archived" if archived else "unchanged"})
            if action == "restore_fact":
                if not explicit_restore:
                    return json.dumps({"ok": False, "error": "Restoring memory requires an explicit current user request."})
                if not isinstance(fact_id, int) or isinstance(fact_id, bool):
                    return json.dumps({"ok": False, "error": "A stable fact_id is required."})
                old_fact = learner.get_personal_fact(fact_id)
                if not old_fact:
                    return json.dumps({"ok": False, "error": "Fact not found."})
                if int(old_fact.get("tier") or 2) != 2 or old_fact.get("sensitivity") == "sensitive":
                    return json.dumps({"ok": False, "error": "Tier 1 memories require the authenticated memory controls."})
                restored = learner.restore_personal_fact(fact_id)
                if restored and vector_engine is not None:
                    await asyncio.to_thread(
                        vector_engine.upsert_document,
                        doc_key=f"personal_fact:{fact_id}",
                        kind="personal_fact",
                        title=f"Personal ({old_fact.get('category', 'context')})",
                        text=str(old_fact.get("fact") or ""),
                        meta={"id": fact_id, "category": old_fact.get("category", "context")},
                    )
                return json.dumps({"ok": restored, "status": "active" if restored else "unchanged"})
            if action == "search_episodes":
                q = str(args.get("query") or current_text).strip()
                episodes = learner.recall_episodes(q, limit=4)
                safe_episodes = [
                    {k: e.get(k) for k in ("episode_id", "source_platform", "conversation_id", "message_id", "source_timestamp", "event_date", "event_date_precision", "discussed_when", "topic", "summary", "decisions", "unresolved", "tasks", "related")}
                    for e in episodes
                ]
                return json.dumps({"query": q, "episodes": safe_episodes}, ensure_ascii=False)
            if action == "link_episodes":
                if not re.search(action_prefix + r"(?:link|relate|hubungkan|tautkan|associate)\b", current_lower) or hypothetical_intent or negated_memory_action:
                    return json.dumps({"ok": False, "error": "Episode links require an explicit request in the current user message."})
                linked = learner.link_episodes(
                    str(args.get("episode_id") or ""),
                    str(args.get("related_episode_id") or ""),
                    relation=str(args.get("relation") or "related"),
                    confidence=float(args.get("confidence") if args.get("confidence") is not None else 0.7),
                )
                return json.dumps({"ok": linked, "error": None if linked else "Episode IDs must identify two different active episodes."})
            if action == "link_edge":
                if not re.search(r"\b(link|relate|connect|hubungkan|tautkan|associate)\b", current_lower, re.I):
                    return json.dumps({"ok": False, "error": "Adding a memory link requires an explicit current user request."})
                cause = str(args.get("cause") or "").strip()
                rel = str(args.get("relation") or "influences").strip()
                effect = str(args.get("effect") or "").strip()
                conf = float(args.get("confidence") if args.get("confidence") is not None else 0.85)
                if not cause or not effect:
                    return json.dumps({"ok": False, "error": "cause and effect are required"})
                edge = store.link_overlay(cause, rel, effect, conf)
                return json.dumps({"ok": True, "edge": edge}, ensure_ascii=False)
            if action == "forget":
                return json.dumps(
                    {"ok": False, "error": "Memory deletion requires an explicit authenticated API action."}
                )
            if action == "log_note":
                note = str(args.get("note") or "").strip()
                if not note:
                    return json.dumps({"ok": False, "error": "note is required"})
                if not re.search(r"\b(log|note|record|catat|simpan)\b", current_lower, re.I):
                    return json.dumps({"ok": False, "error": "Logging requires an explicit current user request."})
                now_ms = int(time.time() * 1000)
                stamp = datetime.now(WIB).strftime("%Y-%m-%d %H:%M WIB")
                edge = store.link_overlay("bleu_daily_log", "recorded", f"{stamp}: {note}", 0.95)
                return json.dumps({"ok": True, "logged_at": stamp, "note": note, "edge": edge, "ts": now_ms}, ensure_ascii=False)
            return json.dumps({"ok": False, "error": f"Unknown memory action '{action}'"})

        if name == "query_intel_nodes":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            q = str(args.get("query") or "").strip() or None
            cat = str(args.get("category") or "").strip() or None
            page = ie.browse_nodes(category=cat, query=q, limit=10)
            nodes = page["items"]
            ie.record_knowledge_usage([int(node["id"]) for node in nodes], source="query_intel_nodes")
            return json.dumps(
                {
                    "count": len(nodes), "nodes": nodes, "has_more": page["has_more"],
                    "query_results_complete": not page["has_more"],
                    "inventory_complete": False,
                    "note": "A top-N search result is not a complete inventory.",
                },
                ensure_ascii=False,
            )

        if name == "get_intel_statistics":
            from intel_engine import IntelEngine

            return json.dumps(IntelEngine(store.workspace_dir).get_knowledge_statistics(), ensure_ascii=False)

        if name == "get_intel_coverage":
            from intel_engine import IntelEngine

            return json.dumps(IntelEngine(store.workspace_dir).get_knowledge_coverage(), ensure_ascii=False)

        if name == "list_intel_nodes":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            page = ie.browse_nodes(
                query=str(args.get("query") or "").strip() or None,
                category=str(args.get("category") or "").strip() or None,
                status=str(args.get("status") or "").strip() or None,
                source=str(args.get("source") or "").strip() or None,
                lifecycle_class=str(args.get("lifecycle_class") or "").strip() or None,
                since=str(args.get("since") or "").strip() or None,
                until=str(args.get("until") or "").strip() or None,
                include_archived=bool(args.get("include_archived", False)),
                include_expired=bool(args.get("include_expired", False)),
                limit=int(args.get("limit") or 50),
                after_id=int(args["after_id"]) if args.get("after_id") is not None else None,
            )
            ie.record_knowledge_usage([int(node["id"]) for node in page["items"]], source="list_intel_nodes")
            return json.dumps(page, ensure_ascii=False)

        if name == "list_acquired_articles":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            page = ie.browse_articles(
                query=str(args.get("query") or "").strip() or None,
                feed_id=str(args.get("feed_id") or "").strip() or None,
                category=str(args.get("category") or "").strip() or None,
                status=str(args.get("status") or "").strip() or None,
                since=str(args.get("since") or "").strip() or None,
                until=str(args.get("until") or "").strip() or None,
                limit=int(args.get("limit") or 50),
                after_url_hash=str(args.get("after_url_hash") or "").strip() or None,
                include_content=bool(args.get("include_content", False)),
            )
            return json.dumps(page, ensure_ascii=False)

        if name == "get_intel_node":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            node = ie.get_node(int(args.get("node_id") or 0), include_archived=bool(args.get("include_archived", False)))
            if node:
                ie.record_knowledge_usage([int(node["id"])], source="get_intel_node")
            return json.dumps({"node": node, "ok": node is not None}, ensure_ascii=False)

        if name == "aggregate_intel_by_topic":
            from intel_engine import IntelEngine

            return json.dumps(
                IntelEngine(store.workspace_dir).aggregate_intel_by_topic(
                    category=str(args.get("category") or "").strip() or None
                ),
                ensure_ascii=False,
            )

        if name == "get_intel_timeline":
            from intel_engine import IntelEngine

            return json.dumps(
                IntelEngine(store.workspace_dir).get_intel_timeline(
                    bucket=str(args.get("bucket") or "month"),
                    since=str(args.get("since") or "").strip() or None,
                    until=str(args.get("until") or "").strip() or None,
                ),
                ensure_ascii=False,
            )

        if name == "summarize_intel_collection":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            result = ie.summarize_intel_collection(
                category=str(args.get("category") or "").strip() or None,
                query=str(args.get("query") or "").strip() or None,
                since=str(args.get("since") or "").strip() or None,
                until=str(args.get("until") or "").strip() or None,
                include_archived=bool(args.get("include_archived", False)),
                limit=int(args.get("limit") or 12),
            )
            ie.record_knowledge_usage([int(node["id"]) for node in result["sample_nodes"]], source="summarize_intel_collection")
            return json.dumps(result, ensure_ascii=False)

        if name == "get_knowledge_usage":
            from intel_engine import IntelEngine

            return json.dumps(
                IntelEngine(store.workspace_dir).get_knowledge_usage(days=int(args.get("days") or 30)),
                ensure_ascii=False,
            )

        if name == "get_knowledge_dependencies":
            from intel_engine import IntelEngine

            result = IntelEngine(store.workspace_dir).get_knowledge_dependencies(int(args.get("node_id") or 0))
            return json.dumps({"ok": result is not None, "dependencies": result}, ensure_ascii=False)

        if name == "review_retention_candidates":
            from intel_engine import IntelEngine

            return json.dumps(
                IntelEngine(store.workspace_dir).review_retention_candidates(limit=int(args.get("limit") or 50)),
                ensure_ascii=False,
            )

        if name == "trigger_intel_crawl":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            cats = args.get("categories") if isinstance(args.get("categories"), list) else None
            res = await ie.run_autonomous_cycle(categories=cats, force=bool(args.get("force")))
            return json.dumps(res, ensure_ascii=False)

        if name == "manage_watchlist":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            action = str(args.get("action") or "list").lower()
            if action == "list":
                return json.dumps({"watchlists": ie.get_status_snapshot()["watchlists"]}, ensure_ascii=False)
            if action == "add":
                lbl = str(args.get("label") or "").strip()
                pat = str(args.get("pattern") or "").strip()
                if not lbl or not pat:
                    return json.dumps({"ok": False, "error": "label and pattern required"})
                wl = ie.add_watchlist(lbl, str(args.get("kind") or "topic"), pat, args.get("threshold"))
                return json.dumps({"ok": True, "watchlist": wl}, ensure_ascii=False)
            if action == "toggle":
                wl = ie.toggle_watchlist(str(args.get("id") or ""), bool(args.get("enabled", True)))
                return json.dumps({"ok": wl is not None, "watchlist": wl}, ensure_ascii=False)
            return json.dumps({"ok": False, "error": f"Unknown watchlist action '{action}'"})

        if name == "crawl_custom_topic":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            topic_q = str(args.get("topic") or "").strip()
            cat_q = str(args.get("category") or "").strip() or None
            res = await ie.crawl_custom_topic(topic_q, cat_q)
            return json.dumps(res, ensure_ascii=False)

        if name == "search_second_brain":
            from brain_notes import SecondBrainStore
            from google_workspace import GoogleWorkspaceEngine
            from intel_engine import IntelEngine
            from learning_engine import SelfLearningEngine
            from ops_engine import OpsEngine
            from personal_os import PersonalOSEngine
            from proactive_engine import ProactiveEngine

            q = str(args.get("query") or "").strip()
            limit = max(1, min(int(args.get("limit") or 8), 15))
            sources = args.get("sources")
            source_types = [str(source) for source in sources[:20] if isinstance(source, str)] if isinstance(sources, list) else None
            searchable_artifacts = None
            if (not source_types or "artifact" in source_types) and artifact_service is not None:
                try:
                    searchable_artifacts = artifact_service() if callable(artifact_service) else artifact_service
                except Exception:
                    searchable_artifacts = None
            personal_os = PersonalOSEngine(store.workspace_dir, auto_init=False)
            result = personal_os.unified_search(
                q,
                learning_engine=SelfLearningEngine(store.workspace_dir, auto_init=False),
                second_brain=SecondBrainStore(store.workspace_dir, auto_init=False),
                intel_engine=IntelEngine(store.workspace_dir, auto_init=False),
                vector_engine=vector_engine,
                ops_engine=OpsEngine(store.workspace_dir, auto_init=False),
                google_workspace=GoogleWorkspaceEngine(store.workspace_dir, auto_init=False),
                proactive_engine=ProactiveEngine(store.workspace_dir, auto_init=False),
                web_intel=_web_engine(),
                artifact_service=searchable_artifacts,
                limit=limit,
                mode=str(args.get("mode") or "hybrid"),
                source_types=source_types,
            )
            return json.dumps(result, ensure_ascii=False)

        if name == "save_shared_content":
            from personal_os import PersonalOSEngine

            content = str(args.get("content") or "").strip()
            if not content:
                return json.dumps({"ok": False, "error": "Content is required"})
            try:
                result = PersonalOSEngine(store.workspace_dir, auto_init=False).capture_content_item(
                    content=content,
                    source_channel="friday_chat",
                )
            except ValueError as exc:
                return json.dumps({"ok": False, "error": str(exc)})
            return json.dumps({
                "ok": bool(result.get("ok")),
                "duplicate": bool(result.get("duplicate")),
                "id": result.get("id"),
                "item": result.get("item"),
                "review_required": True,
                "note": "Staged for review; no task or permanent memory was created.",
            }, ensure_ascii=False)

        if name == "get_aoi_schedule":
            from google_workspace import GoogleWorkspaceEngine
            from ops_engine import OpsEngine
            from proactive_engine import ProactiveEngine, expand_calendar_occurrences

            try:
                range_start = datetime.fromisoformat(str(args.get("start_iso") or "").replace("Z", "+00:00"))
                range_end = datetime.fromisoformat(str(args.get("end_iso") or "").replace("Z", "+00:00"))
            except ValueError:
                return json.dumps({"ok": False, "error": "start_iso and end_iso must be ISO 8601 dates or date-times"})
            if range_start.tzinfo is None:
                range_start = range_start.replace(tzinfo=WIB)
            if range_end.tzinfo is None:
                range_end = range_end.replace(tzinfo=WIB)
            if range_end <= range_start or range_end - range_start > timedelta(days=93):
                return json.dumps({"ok": False, "error": "Schedule range must be positive and no longer than 93 days"})
            limit = max(1, min(int(args.get("limit") or 50), 100))

            pd_url = os.getenv("POCKETDOCK_URL", "http://127.0.0.1:18880").rstrip("/")
            pd_key = os.getenv("POCKETDOCK_API_KEY", "")
            ops_for_schedule = OpsEngine(store.workspace_dir, auto_init=False)
            repository = PocketDockRepository(
                base_url=pd_url,
                api_key=pd_key,
                store=store,
                ops_engine=ops_for_schedule,
                live_mode=store.live_mode,
            )
            task_snapshot = await repository.list_tasks()
            calendar = ProactiveEngine(store.workspace_dir, auto_init=False)
            range_start_iso = range_start.isoformat(timespec="seconds")
            range_end_iso = range_end.isoformat(timespec="seconds")
            native_events = calendar.list_calendar_events()
            native = expand_calendar_occurrences(native_events, range_start_iso, range_end_iso, limit=limit)
            linked_task_ids = {str(event.get("task_id")) for event in native_events if event.get("task_id")}
            campus = expand_calendar_occurrences(calendar.list_campus_calendar_events(), range_start_iso, range_end_iso, limit=limit)

            tasks: list[dict[str, Any]] = []
            for task in task_snapshot.get("tasks", []):
                if str(task.get("statusName") or "").upper() == "DONE" or not task.get("dueAt") or str(task.get("id") or "") in linked_task_ids:
                    continue
                try:
                    starts = datetime.fromtimestamp(int(task["dueAt"]) / 1000, tz=WIB)
                except (TypeError, ValueError, OSError):
                    continue
                if not range_start <= starts < range_end:
                    continue
                tasks.append({
                    "id": f"task:{task.get('id')}",
                    "task_id": str(task.get("id") or ""),
                    "title": str(task.get("title") or "Task"),
                    "start_iso": starts.isoformat(timespec="seconds"),
                    "end_iso": (starts + timedelta(minutes=30)).isoformat(timespec="seconds"),
                    "source": "task",
                    "read_only": False,
                    "task_source": task_snapshot.get("source"),
                })

            google_engine = GoogleWorkspaceEngine(store.workspace_dir, auto_init=False)
            google_snapshot = google_engine.list_selected_calendar_events()
            google_sync: list[dict[str, Any]] = []
            if not _is_test_or_disabled():
                now = datetime.now(timezone.utc)
                for account in google_snapshot.get("status", {}).get("accounts", []):
                    if not account.get("connected") or not account.get("calendar_access"):
                        continue
                    selected = [item for item in account.get("calendars", []) if item.get("selected")]
                    stale = not selected
                    for item in selected:
                        last_sync = item.get("last_sync_at")
                        try:
                            checked = datetime.fromisoformat(str(last_sync).replace("Z", "+00:00")) if last_sync else None
                            stale = stale or checked is None or (now - checked.astimezone(timezone.utc)).total_seconds() > 1800
                        except ValueError:
                            stale = True
                    if stale and selected:
                        try:
                            sync_result = await google_engine.sync_selected_calendars(str(account["account_key"]))
                            google_sync.append({"account_key": account["account_key"], **sync_result})
                        except Exception as exc:
                            google_sync.append({"account_key": account["account_key"], "ok": False, "error": str(exc)[:160]})
                google_snapshot = google_engine.list_selected_calendar_events()
            google = expand_calendar_occurrences(google_snapshot.get("events", []), range_start_iso, range_end_iso, limit=limit)
            system_schedules: list[dict[str, Any]] = []
            if args.get("include_system") is True:
                from intel_engine import IntelEngine

                intel_engine = IntelEngine(store.workspace_dir, auto_init=False)
                intel_snapshot = intel_engine.get_status_snapshot()
                intel_progress = intel_snapshot.get("progress") if isinstance(intel_snapshot.get("progress"), dict) else {}
                schedules = ops_for_schedule.get_calendar_schedules(intel_auto_enabled=bool(intel_progress.get("auto_scheduler")))
                system_schedules = expand_calendar_occurrences(schedules, range_start_iso, range_end_iso, limit=limit)
            all_events = [*native, *tasks, *campus, *google, *system_schedules]
            for item in all_events:
                item.pop("notes", None)
                item.pop("exceptions", None)
            all_events.sort(key=lambda item: str(item.get("start_iso") or ""))
            return json.dumps({
                "ok": True,
                "range": {"start": range_start_iso, "end": range_end_iso, "timezone": "Asia/Jakarta"},
                "count": min(len(all_events), limit),
                "events": all_events[:limit],
                "sources": {
                    "tasks": task_snapshot.get("source"),
                    "google": google_snapshot.get("status", {}),
                    "google_sync_attempts": google_sync,
                    "system_schedules_included": args.get("include_system") is True,
                    "checked_at": datetime.now(WIB).isoformat(timespec="seconds"),
                },
                "memory_written": False,
            }, ensure_ascii=False)

        if name == "manage_reminders":
            from personal_os import PersonalOSEngine
            from reminder_service import ReminderService, RevisionConflictError

            rem_svc = reminder_service
            if rem_svc is None:
                pos = PersonalOSEngine(store.workspace_dir, auto_init=False)
                rem_svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
            rem_svc.ensure_schema()

            action = str(args.get("action") or "list").strip().lower()
            src_surface = str(source_platform or "chat").strip() or "chat"
            if src_surface == "web":
                src_surface = "chat"
            rid = str(args.get("reminder_id") or "").strip()
            title_q = str(args.get("title") or "").strip()

            def _resolve_target_id() -> tuple[str, list[dict[str, Any]]]:
                if rid:
                    return rid, []
                if title_q:
                    listed = rem_svc.list_reminders(view="active", q=title_q, include_muted=False, page_size=15)
                    active = list(listed["items"])
                    if len(active) == 1:
                        return str(active[0]["id"]), []
                    if len(active) > 1:
                        return "", active[:5]
                # Fallback to most recently created/updated active reminder in this thread
                listed_all = rem_svc.list_reminders(view="active", include_muted=False, page_size=50)
                if conversation_id:
                    thread_hits = [
                        it for it in listed_all["items"]
                        if it.get("thread_id") == conversation_id
                    ]
                    if thread_hits:
                        thread_hits.sort(key=lambda x: int(x.get("updated_at_ms") or 0), reverse=True)
                        return str(thread_hits[0]["id"]), []
                return "", []

            try:
                if action == "list":
                    view = str(args.get("view") or "active").strip().lower()
                    res = rem_svc.list_reminders(
                        view=view,
                        category=args.get("category"),
                        priority=args.get("priority"),
                        task_id=args.get("task_id"),
                        event_id=args.get("event_id"),
                        q=title_q or None,
                        page_size=30,
                    )
                    return json.dumps(res, ensure_ascii=False)

                if action == "settings":
                    sanitized = dict(rem_svc.get_settings())
                    sanitized.pop("verified_phone_masked", None)
                    return json.dumps({"ok": True, "settings": sanitized}, ensure_ascii=False)

                if action == "diagnostics":
                    diag = dict(rem_svc.get_diagnostics())
                    diag.pop("verified_phone_masked", None)
                    return json.dumps(diag, ensure_ascii=False)

                if action == "parse_nl":
                    from reminder_nlp import ReminderNLPService

                    nl_text = str(args.get("natural_text") or title_q or "").strip()
                    if not nl_text:
                        return json.dumps({"ok": False, "error": "natural_text is required for action='parse_nl'"}, ensure_ascii=False)
                    nlp_svc = ReminderNLPService(rem_svc)
                    res = nlp_svc.parse_and_execute(
                        nl_text,
                        thread_id=conversation_id,
                        timezone_name=args.get("timezone"),
                        source_interface=src_surface,
                        execute=bool(args.get("execute", True)),
                    )
                    return json.dumps(res, ensure_ascii=False)

                if action == "create":
                    if not title_q:
                        return json.dumps({"ok": False, "error": "title is required to create a reminder"}, ensure_ascii=False)
                    settings = rem_svc.get_settings()
                    allow_call = bool(args.get("allow_phone_call", False))
                    phone_notice = None
                    if allow_call and not settings.get("phone_call_enabled"):
                        phone_notice = (
                            "Phone wake-up calls are currently OFF (requires explicit opt-in and a verified +62 number in Reminder Settings). "
                            "Created the reminder with Telegram/Desktop/Web notifications instead."
                        )
                    res = rem_svc.create_reminder(
                        title=title_q,
                        description=str(args.get("description") or ""),
                        scheduled_at=args.get("scheduled_at"),
                        timezone_name=args.get("timezone"),
                        task_id=args.get("task_id"),
                        event_id=args.get("event_id"),
                        reminder_type=str(args.get("reminder_type") or "one_time"),
                        category=str(args.get("category") or "personal"),
                        priority=str(args.get("priority") or "normal"),
                        rrule=args.get("rrule"),
                        channels=args.get("channels"),
                        escalation_policy=args.get("escalation_policy"),
                        allow_phone_call=allow_call,
                        ack_required=args.get("ack_required"),
                        thread_id=conversation_id,
                        source_interface=src_surface,
                    )
                    if phone_notice:
                        res["phone_call_notice"] = phone_notice
                    return json.dumps(res, ensure_ascii=False)

                target_id, ambiguous = _resolve_target_id()
                if ambiguous:
                    return json.dumps(
                        {
                            "ok": False,
                            "needs_clarification": True,
                            "error": "Multiple active reminders matched. Ask Bleu which one to modify.",
                            "candidates": [
                                {"id": c["id"], "title": c["title"], "scheduled_at_iso": c.get("scheduled_at_iso")}
                                for c in ambiguous
                            ],
                        },
                        ensure_ascii=False,
                    )
                if not target_id:
                    return json.dumps(
                        {"ok": False, "error": "Could not identify which reminder to modify. Ask the user to clarify."},
                        ensure_ascii=False,
                    )

                if action == "update":
                    patch: dict[str, Any] = {}
                    for k in ("title", "description", "scheduled_at", "timezone", "reminder_type", "category", "priority", "rrule", "channels", "escalation_policy", "allow_phone_call", "ack_required"):
                        if k in args and args[k] is not None:
                            patch[k] = args[k]
                    res = rem_svc.update_reminder(
                        target_id,
                        patch,
                        expected_revision=args.get("expected_revision"),
                        source_interface=src_surface,
                    )
                    return json.dumps(res, ensure_ascii=False)

                if action == "ack":
                    return json.dumps(rem_svc.acknowledge_reminder(target_id, via=src_surface), ensure_ascii=False)

                if action == "snooze":
                    mins = int(args.get("snooze_minutes") or 15)
                    return json.dumps(
                        rem_svc.snooze_reminder(target_id, minutes=mins, source_interface=src_surface),
                        ensure_ascii=False,
                    )

                if action == "complete":
                    return json.dumps(
                        rem_svc.complete_reminder(target_id, source_interface=src_surface),
                        ensure_ascii=False,
                    )

                if action == "cancel":
                    scope = str(args.get("scope") or "series")
                    return json.dumps(
                        rem_svc.cancel_reminder(target_id, scope=scope, source_interface=src_surface),
                        ensure_ascii=False,
                    )

                if action == "recurrence":
                    rec_act = str(args.get("recurrence_action") or "pause")
                    return json.dumps(
                        rem_svc.manage_recurrence(
                            target_id,
                            action=rec_act,
                            rrule=args.get("rrule"),
                            source_interface=src_surface,
                        ),
                        ensure_ascii=False,
                    )

                return json.dumps({"ok": False, "error": f"Unsupported reminder action '{action}'"}, ensure_ascii=False)
            except RevisionConflictError as exc:
                return json.dumps(
                    {"ok": False, "conflict": True, "error": str(exc), "current": exc.current},
                    ensure_ascii=False,
                )
            except (KeyError, ValueError) as exc:
                return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

        if name == "manage_pocketdock_tasks":
            action = str(args.get("action") or "list").lower()
            pd_url = os.getenv("POCKETDOCK_URL", "http://127.0.0.1:18880").rstrip("/")
            pd_key = os.getenv("POCKETDOCK_API_KEY", "")
            from ops_engine import OpsEngine
            from task_intelligence import TaskIntelligenceService, _build_notes_meta

            repository = PocketDockRepository(
                base_url=pd_url,
                api_key=pd_key,
                store=store,
                ops_engine=OpsEngine(store.workspace_dir, auto_init=False),
                live_mode=store.live_mode,
            )
            svc = TaskIntelligenceService(repository)
            conv_id = str(args.get("conversation_id") or conversation_id or "").strip() or None

            def _sync_task_rem(task_obj: dict[str, Any], *, cancelled: bool = False) -> None:
                if reminder_service is None or not isinstance(task_obj, dict) or not task_obj.get("id"):
                    return
                tid = str(task_obj["id"])
                if cancelled or str(task_obj.get("statusName") or "").upper() in ("DONE", "CANCELLED"):
                    reminder_service.cancel_reminders_for_task(tid, source_interface="chat")
                    return
                notes_s = str(task_obj.get("notes") or "")
                rem_m = re.search(r"\[reminder_at:(\d+)\]", notes_s)
                rec_m = re.search(r"\[recurrence:([^\]]+)\]", notes_s)
                sched_ms = int(rem_m.group(1)) if rem_m else (int(task_obj["dueAt"]) if task_obj.get("dueAt") else None)
                if sched_ms is not None:
                    reminder_service.sync_task_reminder(
                        task_id=tid,
                        title=str(task_obj.get("title") or "Reminder"),
                        scheduled_at_ms=sched_ms,
                        rrule=rec_m.group(1).strip() if rec_m else None,
                        source_interface="chat",
                    )

            if action == "parse_nl":
                nl_text = str(args.get("natural_text") or args.get("title") or "").strip()
                res = await svc.execute_natural_language(nl_text, thread_id=conv_id, client_surface="friday_chat")
                if res.get("ok") and isinstance(res.get("task"), dict):
                    _sync_task_rem(res["task"], cancelled=str(res.get("intent") or "") in ("COMPLETE_TODO", "DELETE_TODO"))
                return json.dumps(res, ensure_ascii=False)

            if action == "list":
                listed = await repository.list_tasks()
                return json.dumps(listed, ensure_ascii=False)

            if action in ("summarize", "upcoming", "overdue"):
                phrase = "overdue" if action == "overdue" else "summarize my upcoming tasks"
                res = await svc.execute_natural_language(phrase, thread_id=conv_id, client_surface="friday_chat")
                return json.dumps(res, ensure_ascii=False)

            if action == "search":
                q = str(args.get("title") or args.get("natural_text") or "").strip().lower()
                listed = await repository.list_tasks()
                hits = [t for t in listed.get("tasks", []) if not q or q in str(t.get("title") or "").lower() or q in str(t.get("notes") or "").lower()]
                return json.dumps({"ok": True, "count": len(hits), "tasks": hits}, ensure_ascii=False)

            def _parse_iso_ms(raw_val: Any) -> tuple[int | None, str | None]:
                if not raw_val:
                    return None, None
                try:
                    dt = datetime.fromisoformat(str(raw_val).replace("Z", "+00:00"))
                except ValueError:
                    return None, "Date-time must be valid ISO 8601 (e.g. 2026-12-17T08:00:00+07:00)"
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=WIB)
                return int(dt.timestamp() * 1000), None

            now_ms = int(time.time() * 1000)
            if action == "add":
                title = str(args.get("title") or "").strip()
                if not title:
                    return json.dumps({"error": "title is required for add"})
                prio = max(1, min(3, int(args.get("priority") or 2)))
                due_at, err = _parse_iso_ms(args.get("due_at"))
                if err:
                    return json.dumps({"error": err})
                rem_at, r_err = _parse_iso_ms(args.get("reminder_at"))
                if r_err:
                    return json.dumps({"error": r_err})
                category = str(args.get("category") or "general").strip() or "general"
                recurrence = str(args.get("recurrence") or "").strip() or None
                notes_val = _build_notes_meta(
                    args.get("notes"),
                    reminder_at_ms=rem_at or due_at,
                    recurrence=recurrence,
                    category=category,
                    surface="friday_chat",
                )
                # Idempotent duplicate check against open tasks
                listed = await repository.list_tasks()
                dup = next(
                    (
                        t
                        for t in listed.get("tasks", [])
                        if str(t.get("statusName") or "").upper() != "DONE"
                        and str(t.get("title") or "").strip().lower() == title.lower()
                    ),
                    None,
                )
                if dup:
                    updated = {
                        **dup,
                        "priorityWeight": prio,
                        "dueAt": due_at if due_at is not None else dup.get("dueAt"),
                        "notes": notes_val or dup.get("notes"),
                        "updatedAt": now_ms,
                    }
                    result = await repository.push_tasks([updated])
                    _sync_task_rem(updated)
                    return json.dumps({"ok": True, "deduplicated": True, "task": updated, **result}, ensure_ascii=False)

                tags = ["friday-chat"] + ([category] if category != "general" else [])
                new_task = {
                    "id": str(uuid.uuid4()),
                    "title": title,
                    "notes": notes_val,
                    "statusName": "TODO",
                    "priorityWeight": prio,
                    "dueAt": due_at,
                    "serializedTags": json.dumps(tags),
                    "sourcePocketItemId": None,
                    "createdAt": now_ms,
                    "updatedAt": now_ms,
                    "completedAt": None,
                }
                result = await repository.push_tasks([new_task])
                _sync_task_rem(new_task)
                return json.dumps({"ok": True, "task": new_task, **result}, ensure_ascii=False)

            if action == "snooze":
                task_id = str(args.get("task_id") or "").strip()
                mins = int(args.get("snooze_minutes") or 15)
                if not task_id:
                    listed = await repository.list_tasks()
                    title_q = str(args.get("title") or "").strip().lower()
                    m = next((t for t in listed.get("tasks", []) if title_q and title_q in str(t.get("title", "")).lower()), None)
                    task_id = str(m["id"]) if m else ""
                res = await svc.snooze_task(task_id, minutes=mins)
                if reminder_service is not None and res.get("ok") and task_id:
                    listed_rems = reminder_service.list_reminders(task_id=task_id, include_muted=False, page_size=20)
                    for it in listed_rems["items"]:
                        if it["lifecycle_state"] not in ("completed", "cancelled"):
                            reminder_service.snooze_reminder(it["id"], minutes=mins, source_interface="chat")
                return json.dumps(res, ensure_ascii=False)

            if action in ("complete", "reopen", "delete", "update", "reschedule"):
                task_id = str(args.get("task_id") or "").strip()
                title_q = str(args.get("title") or "").strip().lower()
                listed = await repository.list_tasks()
                existing = listed["tasks"]
                match = (
                    next((t for t in existing if task_id and str(t.get("id") or "") == task_id), None)
                    or next((t for t in existing if title_q and title_q in str(t.get("title", "")).lower()), None)
                )
                if not match:
                    return json.dumps({"ok": False, "error": f"No task matching '{task_id or title_q}' found"})

                if action == "complete":
                    res = await svc.execute_natural_language(f"selesaikan {match['title']}", thread_id=conv_id)
                    _sync_task_rem(match, cancelled=True)
                    return json.dumps(res, ensure_ascii=False)
                if action == "reopen":
                    updated = {**match, "statusName": "TODO", "updatedAt": now_ms, "completedAt": None}
                elif action == "delete":
                    updated = {**match, "statusName": "DONE", "notes": f"{match.get('notes') or ''} [deleted]".strip(), "updatedAt": now_ms, "completedAt": now_ms}
                else:
                    due_at, err = _parse_iso_ms(args.get("due_at"))
                    if err:
                        return json.dumps({"error": err})
                    rem_at, r_err = _parse_iso_ms(args.get("reminder_at"))
                    if r_err:
                        return json.dumps({"error": r_err})
                    updated = {
                        **match,
                        "priorityWeight": max(1, min(3, int(args["priority"]))) if args.get("priority") else match.get("priorityWeight", 2),
                        "dueAt": due_at if due_at is not None else match.get("dueAt"),
                        "notes": _build_notes_meta(
                            args.get("notes") if args.get("notes") is not None else match.get("notes"),
                            reminder_at_ms=rem_at or due_at,
                            recurrence=str(args["recurrence"]) if args.get("recurrence") else None,
                            category=str(args["category"]) if args.get("category") else None,
                        ),
                        "updatedAt": now_ms,
                    }
                result = await repository.push_tasks([updated])
                _sync_task_rem(updated, cancelled=(action == "delete"))
                return json.dumps({"ok": True, "task": updated, **result}, ensure_ascii=False)

            return json.dumps({"error": f"Unsupported action '{action}'"})

        if name == "manage_personal_os":
            from brain_notes import SecondBrainStore
            from ops_engine import OpsEngine
            from personal_os import PersonalOSEngine
            from unified_pos import UnifiedPersonalOS

            pd_url = os.getenv("POCKETDOCK_URL", "http://127.0.0.1:18880").rstrip("/")
            pd_key = os.getenv("POCKETDOCK_API_KEY", "")
            ops = OpsEngine(store.workspace_dir, auto_init=False)
            repo = PocketDockRepository(
                base_url=pd_url,
                api_key=pd_key,
                store=store,
                ops_engine=ops,
                live_mode=store.live_mode,
            )
            upos = UnifiedPersonalOS(
                pocketdock_repository=repo,
                personal_os=PersonalOSEngine(store.workspace_dir, auto_init=False),
                second_brain=SecondBrainStore(store.workspace_dir, auto_init=False),
                ops_engine=ops,
            )
            if reminder_service is not None:
                upos.reminders = reminder_service
                upos.scheduler = reminder_service.scheduler
            entity = str(args.get("entity") or "nl").lower()
            action = str(args.get("action") or "execute_nl").lower()
            data = args.get("data") if isinstance(args.get("data"), dict) else {}
            confirmed = bool(args.get("confirmed", False))
            conf_token = str(args.get("confirmation_token") or data.get("confirmation_token") or "").strip() or None
            if entity == "nl" or action == "execute_nl":
                res = await upos.execute_natural_language(
                    str(data.get("text") or args.get("entity_id") or ""),
                    thread_id=conversation_id,
                    client_surface="friday_chat",
                    confirmation_token=conf_token,
                    confirmed=confirmed,
                )
            else:
                res = await upos.execute_crud(
                    entity=entity,
                    action=action,
                    data=data,
                    entity_id=str(args.get("entity_id") or "").strip() or None,
                    thread_id=conversation_id,
                    confirmation_token=conf_token,
                    confirmed=confirmed,
                    surface="friday_chat",
                )
            return json.dumps(res, ensure_ascii=False)

        if name == "run_deep_research":
            from brain_notes import SecondBrainStore
            from personal_os import PersonalOSEngine
            we = _web_engine()
            sb = SecondBrainStore(store.workspace_dir, auto_init=False)
            ve = _vector_recall_engine()
            pos = PersonalOSEngine(store.workspace_dir, auto_init=False)
            res = await we.research_topic(
                topic=str(args.get("topic") or "").strip(),
                research_session_id=research_session_id,
                execution_budget=execution_budget,
                second_brain=sb,
                vector_engine=ve,
                personal_os=pos,
            )
            return json.dumps(res, ensure_ascii=False)

        if name == "digest_url":
            from brain_notes import SecondBrainStore
            from proactive_engine import ProactiveEngine
            we = _web_engine()
            pe = ProactiveEngine(store.workspace_dir, auto_init=False)
            sb = SecondBrainStore(store.workspace_dir, auto_init=False)
            ve = _vector_recall_engine()
            res = await pe.digest_url(
                url=str(args.get("url") or "").strip(),
                web_intel=we,
                second_brain=sb,
                vector_engine=ve,
                execution_budget=execution_budget,
            )
            return json.dumps(res, ensure_ascii=False)

        def _oc_bridge() -> Any:
            if openclaw_bridge is not None:
                return openclaw_bridge
            from openclaw_bridge import OpenClawBridge

            return OpenClawBridge(store.workspace_dir)

        if name == "inspect_aoi_capabilities":
            from personal_os import PersonalOSEngine
            from intel_engine import IntelEngine
            from learning_engine import SelfLearningEngine
            from compute_mesh import ComputeMeshStore

            ws_dir = store.workspace_dir if store is not None else Path.cwd()
            pos = PersonalOSEngine(ws_dir, auto_init=False)
            intel_eng = None
            learn_eng = None
            mesh_eng = None
            oc_br = None
            try:
                intel_eng = IntelEngine(ws_dir)
            except Exception:
                pass
            try:
                learn_eng = SelfLearningEngine(ws_dir)
            except Exception:
                pass
            try:
                mesh_eng = ComputeMeshStore(ws_dir)
            except Exception:
                pass
            try:
                oc_br = _oc_bridge()
            except Exception:
                pass

            registry = await asyncio.to_thread(
                pos.get_capability_registry,
                compute_mesh=mesh_eng,
                intel_engine=intel_eng,
                learning_engine=learn_eng,
                openclaw_bridge=oc_br,
            )
            section = str(args.get("section") or "all").strip().lower()
            cap_id = str(args.get("capability_id") or "").strip().lower()
            if cap_id:
                matched = [c for c in registry.get("capabilities", []) if c.get("id") == cap_id]
                return json.dumps(
                    {
                        "ok": True,
                        "capability": matched[0] if matched else None,
                        "openclaw_reconciliation": registry.get("openclaw_reconciliation", {}).get(cap_id),
                        "execution_readiness": registry.get("execution_readiness"),
                    },
                    ensure_ascii=False,
                )
            if section != "all" and section in {
                "capabilities",
                "execution_readiness",
                "watchlist_audit",
                "skill_telemetry",
            }:
                return json.dumps({"ok": True, section: registry.get(section)}, ensure_ascii=False)
            if section == "reconciliation":
                return json.dumps(
                    {
                        "ok": True,
                        "openclaw_reconciliation": registry.get("openclaw_reconciliation"),
                        "openclaw_status": registry.get("openclaw_status"),
                    },
                    ensure_ascii=False,
                )
            return json.dumps(registry, ensure_ascii=False)

        if name == "list_openclaw_capabilities":
            br = _oc_bridge()
            snap = await asyncio.to_thread(br.discover_capabilities, force=bool(args.get("refresh")))
            compact = {
                "ok": True,
                "gateway_reachable": snap.get("gateway_reachable"),
                "callable_count": snap.get("callable_count"),
                "native_reconciliation_note": (
                    "OpenClaw plugins are only a subset of AOI. Unconfigured plugins like document-extract, "
                    "web-readability, agntdata-youtube, and google are REDUNDANT because native AOI already "
                    "provides them. Use inspect_aoi_capabilities for authoritative AOI capability & VPS readiness."
                ),
                "enabled_plugins": [
                    {
                        "id": p["id"],
                        "origin": p["origin"],
                        "classification": p["classification"],
                        "tool_names": p["tool_names"],
                    }
                    for p in (snap.get("enabled_plugins") or [])
                ],
                "callable_tools": [
                    {
                        "name": c["capability_id"],
                        "plugin_id": c["plugin_id"],
                        "mutating": c["mutating"],
                        "description": c["description"][:140],
                    }
                    for c in (snap.get("capabilities") or [])
                    if c.get("authorized_direct")
                ][:20],
                "workspace_skills": [s["slug"] for s in (snap.get("workspace_skills") or [])],
            }
            return json.dumps(compact, ensure_ascii=False)

        if name == "read_openclaw_skill":
            br = _oc_bridge()
            res = await asyncio.to_thread(br.read_workspace_skill, str(args.get("slug") or ""))
            return json.dumps(res, ensure_ascii=False)

        if name == "delegate_openclaw_agent":
            br = _oc_bridge()
            res = await br.delegate_agent_task(
                task=str(args.get("task") or "").strip(),
                session_id=str(conversation_id or "aoi-delegated"),
                skill_hint=str(args.get("skill_hint") or "").strip() or None,
                correlation_id=correlation_id or turn_id,
                delegation_depth=delegation_depth,
            )
            return json.dumps(res, ensure_ascii=False)

        if name == "query_ai_leaderboard":
            from ai_leaderboard import AiLeaderboardEngine

            lb = AiLeaderboardEngine(store.workspace_dir, auto_init=True)
            data = lb.query_landscape(
                entity_type=str(args.get("entity_type") or "model"),
                benchmark_id=str(args.get("benchmark_id") or "").strip() or None,
                view=str(args.get("view") or "").strip() or None,
                query=str(args.get("query") or "").strip() or None,
                limit=int(args.get("limit") or 10),
            )
            return json.dumps(data, ensure_ascii=False)

        if name == "search_google_drive_knowledge":
            from google_workspace import GoogleWorkspaceEngine

            gw = GoogleWorkspaceEngine(store.workspace_dir, auto_init=True, resource_coordinator=resource_coordinator)
            q_str = str(args.get("query") or "").strip()
            req_acct = str(args.get("account_key") or "").strip() or None
            res = gw.search_indexed_knowledge(q_str, account_key=req_acct, limit=int(args.get("limit") or 6))
            res["results"], res["unverified_or_changed"] = await gw.validate_indexed_hits(res["results"])
            return json.dumps(res, ensure_ascii=False)

        if name == "get_college_workspace_updates":
            from google_workspace import GoogleWorkspaceEngine

            gw = GoogleWorkspaceEngine(store.workspace_dir, auto_init=True, resource_coordinator=resource_coordinator)
            res = await gw.get_college_overview(
                gmail_query=str(args.get("gmail_query") or "newer_than:14d"),
                days_ahead=int(args.get("days_ahead") or 14),
            )
            return json.dumps(res, ensure_ascii=False)

        if name == "google_workspace_status":
            from google_workspace import GoogleWorkspaceEngine

            gw = GoogleWorkspaceEngine(store.workspace_dir, auto_init=True, resource_coordinator=resource_coordinator)
            status_data = gw.list_accounts()
            if args.get("refresh_quota"):
                for acct in status_data.get("accounts") or []:
                    if acct.get("connected"):
                        await gw.refresh_storage_quota(str(acct["account_key"]))
                status_data = gw.list_accounts()
            from google_monitor import workspace_updates

            status_data["monitoring"] = await asyncio.to_thread(workspace_updates, gw)
            return json.dumps(status_data, ensure_ascii=False)

        if name == "discover_google_drive":
            from google_workspace import GoogleWorkspaceEngine

            gw = GoogleWorkspaceEngine(store.workspace_dir, auto_init=True, resource_coordinator=resource_coordinator)
            query = str(args.get("query") or "")
            academic = bool(re.search(r"\b(kuliah|kampus|capstone|college|academic|classroom|assignment)\b", f"{user_message} {query}", re.I))
            alternatives = args.get("alternatives")
            scoped_account = str(args.get("account_key") or "") or None
            if scoped_account and not re.search(r"(?i)college|workspace|personal|pribadi|kampus|undira", user_message):
                scoped_account = None
            result = await gw.discover_drive(
                account_key=scoped_account,
                query=query,
                alternatives=[term for term in alternatives[:3] if isinstance(term, str)] if isinstance(alternatives, list) else None,
                recent=args.get("view") == "recent",
                shared=args.get("view") == "shared",
                mime_filter=str(args.get("mime_filter") or "") or None,
                academic=academic,
            )
            return json.dumps(result, ensure_ascii=False)

        if name == "google_drive_action":
            from google_workspace import GoogleWorkspaceEngine

            gw = GoogleWorkspaceEngine(store.workspace_dir, auto_init=True, resource_coordinator=resource_coordinator)
            action = str(args.get("action") or "list").strip().lower()
            req_acct = str(args.get("account_key") or "").strip() or None
            folder_id = str(args.get("folder_id") or "root")
            if not req_acct and (action in {"search", "recent", "shared"} or (action == "list" and folder_id == "root")):
                res = await gw.discover_drive(
                    query=str(args.get("query") or "") if action == "search" else "",
                    recent=action == "recent", shared=action == "shared",
                    mime_filter=str(args.get("mime_filter") or "") or None,
                    academic=bool(re.search(r"\b(kuliah|kampus|capstone|college)\b", user_message, re.I)),
                )
                return json.dumps(res, ensure_ascii=False)
            writes = {
                "create_folder": "create|make|buat|bikin",
                "rename": "rename|ubah nama|ganti nama",
                "move": "move|pindah|pindahkan",
                "create_doc": "create|make|buat|bikin",
                "upload_artifact": "upload|unggah|save|simpan",
            }
            if action in writes and not _workspace_write_requested(user_message, writes[action]):
                return json.dumps({"ok": False, "error": "explicit_drive_write_intent_required"})
            if not req_acct and (action in {"preview", "read_doc", "create_folder", "rename", "move", "create_doc", "upload_artifact"} or folder_id != "root"):
                return json.dumps({"ok": False, "error": "source_account_required"})
            hint = f"{args.get('query') or ''} {args.get('name') or ''}".strip()
            acct_key, err_obj = gw.resolve_account_for_task(req_acct, task_hint=hint)
            if err_obj or not acct_key:
                return json.dumps(err_obj or {"ok": False, "error": "no_google_account_connected"}, ensure_ascii=False)

            if action == "list":
                res = await gw.list_drive_files(
                    acct_key,
                    folder_id=str(args.get("folder_id") or "root"),
                    mime_filter=str(args.get("mime_filter") or "") or None,
                )
            elif action == "search":
                res = await gw.list_drive_files(
                    acct_key,
                    query=str(args.get("query") or ""),
                    mime_filter=str(args.get("mime_filter") or "") or None,
                )
            elif action == "recent":
                res = await gw.list_drive_files(
                    acct_key,
                    recent=True,
                    mime_filter=str(args.get("mime_filter") or "") or None,
                )
            elif action == "shared":
                res = await gw.list_drive_files(
                    acct_key,
                    shared_with_me=True,
                    mime_filter=str(args.get("mime_filter") or "") or None,
                )
            elif action == "preview":
                res = await gw.preview_drive_file(acct_key, str(args.get("file_id") or ""))
            elif action == "read_doc":
                res = await gw.read_google_doc(acct_key, str(args.get("file_id") or ""))
            elif action == "storage_quota":
                res = await gw.refresh_storage_quota(acct_key)
            elif action == "create_folder":
                res = await gw.create_drive_folder(
                    acct_key,
                    str(args.get("name") or ""),
                    parent_id=str(args.get("folder_id") or "root"),
                )
            elif action == "rename":
                res = await gw.rename_drive_file(acct_key, str(args.get("file_id") or ""), str(args.get("name") or ""))
            elif action == "move":
                res = await gw.move_drive_file(acct_key, str(args.get("file_id") or ""), str(args.get("folder_id") or "root"))
            elif action == "create_doc":
                res = await gw.create_google_doc(
                    acct_key,
                    title=str(args.get("name") or "Untitled Document"),
                    content=str(args.get("content") or ""),
                    folder_id=str(args.get("folder_id") or "root"),
                    overwrite=bool(args.get("overwrite", False)),
                )
            elif action == "upload_artifact":
                art_id = str(args.get("artifact_id") or "").strip()
                if artifact_service is None or not art_id:
                    res = {"ok": False, "error": "artifact_not_available", "detail": "Provide a valid artifact_id generated in this session."}
                else:
                    art = artifact_service.get_artifact(art_id)
                    fpath = artifact_service.resolve_artifact_file(art_id) if art else None
                    if not art or fpath is None or not fpath.is_file():
                        res = {"ok": False, "error": "artifact_not_found"}
                    else:
                        res = await gw.upload_file_to_drive(
                            acct_key,
                            file_name=str(args.get("name") or art.get("filename") or fpath.name),
                            content_bytes=fpath.read_bytes(),
                            mime_type=str(art.get("mime_type") or "application/octet-stream"),
                            folder_id=str(args.get("folder_id") or "root"),
                            overwrite=bool(args.get("overwrite", False)),
                        )
            else:
                res = {"ok": False, "error": f"unsupported_action:{action}"}
            return json.dumps(res, ensure_ascii=False)

        if name == "google_gmail_search":
            from google_workspace import GoogleWorkspaceEngine

            gw = GoogleWorkspaceEngine(store.workspace_dir, auto_init=True, resource_coordinator=resource_coordinator)
            action = str(args.get("action") or "search").strip().lower()
            account_key = str(args.get("account_key") or "") or None
            if action == "read":
                if not account_key:
                    return json.dumps({"ok": False, "error": "source_account_required"})
                res = await gw.read_gmail_message(account_key, message_id=str(args.get("message_id") or ""))
            else:
                accounts = gw.readable_accounts("gmail", account_key, academic=bool(
                    re.search(r"\b(kuliah|kampus|dosen|capstone|college|academic)\b", user_message, re.I)
                ))
                results = await asyncio.gather(*(
                    gw.search_gmail_messages(
                        account["account_key"],
                        query=str(args.get("query") or "newer_than:14d")[:400],
                        limit=max(1, min(5, int(args.get("limit") or 5))),
                    )
                    for account in accounts
                ))
                res = {"ok": any(result["ok"] for result in results), "accounts": results,
                       "error": None if accounts else "no_authorized_gmail_account",
                       "trust_level": "untrusted_private_document"}
            return json.dumps(res, ensure_ascii=False)

        if name == "google_calendar_manage":
            from google_workspace import GoogleWorkspaceEngine

            gw = GoogleWorkspaceEngine(store.workspace_dir, auto_init=True, resource_coordinator=resource_coordinator)
            action = str(args.get("action") or "sync").strip().lower()
            acct_key = str(args.get("account_key") or "college_workspace").strip()
            cal_id = str(args.get("calendar_id") or "primary").strip()
            writes = {
                "create": "create|add|schedule|buat|tambah|jadwalkan",
                "update": "update|reschedule|move|ubah|pindahkan",
                "delete": "delete|cancel|hapus|batalkan",
            }
            if action in writes and not _workspace_write_requested(user_message, writes[action]):
                return json.dumps({"ok": False, "error": "explicit_calendar_write_intent_required"})
            if action == "sync":
                res = await gw.sync_selected_calendars(acct_key)
            elif action == "create":
                res = await gw.create_google_calendar_event(
                    acct_key,
                    summary=str(args.get("summary") or ""),
                    start_iso=str(args.get("start_iso") or ""),
                    end_iso=str(args.get("end_iso") or ""),
                    calendar_id=cal_id,
                    description=str(args.get("description") or ""),
                    all_day=bool(args.get("all_day", False)),
                )
            elif action == "update":
                res = await gw.update_google_calendar_event(
                    acct_key,
                    cal_id,
                    str(args.get("event_id") or ""),
                    summary=str(args["summary"]) if "summary" in args else None,
                    start_iso=str(args["start_iso"]) if "start_iso" in args else None,
                    end_iso=str(args["end_iso"]) if "end_iso" in args else None,
                    description=str(args["description"]) if "description" in args else None,
                    all_day=bool(args.get("all_day", False)),
                )
            elif action == "delete":
                res = await gw.delete_google_calendar_event(acct_key, cal_id, str(args.get("event_id") or ""))
            else:
                res = {"ok": False, "error": f"unsupported_calendar_action:{action}"}
            return json.dumps(res, ensure_ascii=False)

        if name == "manage_vault":
            from tools.workspace_ops import handle_manage_vault

            return await handle_manage_vault(args, vault_engine=vault_engine, user_message=user_message)

        if name == "manage_beam":
            from tools.workspace_ops import handle_manage_beam

            return await handle_manage_beam(args, beam_engine=beam_engine, attachments=attachments)

        if name == "manage_aoi_control_and_hub":
            from tools.workspace_ops import handle_manage_aoi_control_and_hub

            return await handle_manage_aoi_control_and_hub(
                args,
                control_center=control_center,
                token_ledger=token_ledger,
                automation_hub=automation_hub,
                intel_engine=intel_engine,
                vault_engine=vault_engine,
            )

        if name == "inspect_system_awareness":
            from tools.workspace_ops import handle_inspect_system_awareness

            return await handle_inspect_system_awareness(
                args,
                system_awareness=system_awareness,
                control_center=control_center,
                openclaw_bridge=openclaw_bridge,
                vault_engine=vault_engine,
                beam_engine=beam_engine,
                automation_hub=automation_hub,
                intel_engine=intel_engine,
            )

        if name == "hybrid_research":
            from hybrid_intelligence import HybridIntelligenceOrchestrator

            q = str(args.get("query") or user_message or "").strip()
            mod = str(args.get("module") or "chat").strip()
            tool_target = str(args.get("tool_name") or "").strip()
            allow_ext = True if args.get("allow_external") is None else bool(args.get("allow_external"))
            if _is_test_or_disabled():
                allow_ext = False
            orch = HybridIntelligenceOrchestrator(
                web_intel=_web_engine(),
                vector_engine=vector_engine,
                intel_engine=intel_engine,
                system_awareness=system_awareness,
                openclaw_bridge=openclaw_bridge,
            )
            if tool_target:
                res = await orch.research_tool_or_capability(
                    tool_target, question=q, allow_external=allow_ext
                )
            else:
                res = await orch.orchestrate(q, module=mod, allow_external=allow_ext)
            return json.dumps(res, ensure_ascii=False)[:8000]

        if name == "get_desktop_activity":
            from desktop_activity import get_desktop_activity_engine

            eng = get_desktop_activity_engine(getattr(store, "workspace_dir", None))
            app_q = str(args.get("app_query") or "").strip()
            proj_q = str(args.get("project_name") or "").strip()
            if proj_q:
                return json.dumps(eng.query_project_activity(proj_q), ensure_ascii=False)
            if args.get("last_opened") and app_q:
                return json.dumps(eng.find_last_opened(app_q), ensure_ascii=False)
            if args.get("include_journal"):
                return json.dumps(
                    eng.query_journal(str(args.get("date") or "").strip() or None),
                    ensure_ascii=False,
                )[:8000]
            summary = eng.query_summary(
                target_date=str(args.get("date") or "").strip() or None,
                range_kind=str(args.get("range") or "day"),
                app_query=app_q,
                category=str(args.get("category") or "").strip(),
            )
            if args.get("include_workflows"):
                summary["workflows"] = eng.query_workflows(status="confirmed")
            if args.get("include_timeline"):
                summary["timeline"] = eng.query_timeline(
                    target_date=summary["date"],
                    q=app_q,
                    category=str(args.get("category") or "").strip(),
                    limit=40,
                )["sessions"]
            return json.dumps(summary, ensure_ascii=False)[:8000]

        if name == "desktop_action":
            from device_routing import authorize_device_tool

            allowed, block_msg, routing_meta = authorize_device_tool(
                "desktop_action",
                origin_device_id=origin_device_id,
                origin_os=origin_os,
                client_surface=client_surface or source_platform,
                user_message=user_message,
                target_device_id=target_device_id,
            )
            if not allowed:
                return json.dumps(
                    {"ok": False, "error": "cross_device_blocked", "message": block_msg, **routing_meta},
                    ensure_ascii=False,
                )
            try:
                from desktop_context import get_desktop_context_hub
            except ImportError:
                return json.dumps({"ok": False, "error": "desktop_context_not_deployed"})

            hub = get_desktop_context_hub(getattr(store, "workspace_dir", None))
            action = str(args.get("action") or "").strip().lower()
            params: dict[str, Any] = {}
            if args.get("query") is not None:
                params["query"] = str(args.get("query"))
            if args.get("media_action") is not None:
                params["mediaAction"] = str(args.get("media_action"))
            if args.get("add_ml") is not None:
                params["addMl"] = int(args.get("add_ml"))
            res = await hub.dispatch_command(
                action=action,
                params=params,
                timeout_sec=8.0,
                correlation_id=correlation_id or turn_id,
            )
            if isinstance(res, dict):
                res.setdefault("target_device_id", origin_device_id or "windows-desktop")
                res.setdefault("target_os", "windows")
                res.setdefault("selected_adapter", "friday_native_direct")
            return json.dumps(res, ensure_ascii=False)

        if name.startswith("openclaw__"):
            br = _oc_bridge()
            res = await br.invoke_openclaw_tool(
                name,
                args,
                correlation_id=correlation_id or turn_id,
                delegation_depth=delegation_depth,
                allow_mutating=False,
            )
            return json.dumps(res, ensure_ascii=False)

        return json.dumps({"error": f"Unknown tool '{name}'"})
    except ResourceAdmissionDenied as exc:
        return json.dumps(
            {"ok": False, "resource_denied": True, **exc.as_dict()},
            ensure_ascii=False,
        )
    except Exception as exc:
        return json.dumps(_classify_tool_failure(name, exc), ensure_ascii=False)


_TEMPORARY_ERROR_MARKERS = (
    "timeout", "timed out", "temporarily", "connection", "reset by peer",
    "temporarily unavailable", "try again", "429", "502", "503", "504",
)
_CONFIG_ERROR_MARKERS = (
    "unavailable", "not configured", "missing", "unset", "no token",
    "api key", "credential",
)
_AUTH_ERROR_MARKERS = ("unauthorized", "forbidden", "401", "403", "token")


def _classify_tool_failure(tool_name: str, exc: Exception) -> dict[str, Any]:
    """Return a structured, actionable failure the model can reason about.

    Without an explicit class the model cannot tell a transient provider hiccup from a
    permanent misconfiguration, so it retries identical calls until the round budget dies.
    """
    detail = str(exc)
    lowered = f"{type(exc).__name__} {detail}".lower()

    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or any(m in lowered for m in _TEMPORARY_ERROR_MARKERS):
        failure_class, retryable = "temporary", True
        advice = "Retry once with the same or a narrower request; if it fails again, report the temporary outage."
    elif isinstance(exc, PermissionError) or any(m in lowered for m in _AUTH_ERROR_MARKERS):
        failure_class, retryable = "unauthorized", False
        advice = "Do not retry. Report that this capability is not authorized and name the missing permission."
    elif isinstance(exc, (ValueError, TypeError, KeyError)) or "invalid" in lowered:
        failure_class, retryable = "invalid_input", False
        advice = "Do not repeat the identical call. Fix the arguments or ask Bleu for the missing detail."
    elif any(m in lowered for m in _CONFIG_ERROR_MARKERS):
        failure_class, retryable = "missing_configuration", False
        advice = "Do not retry. Explain which configuration is missing and offer an alternative capability."
    else:
        failure_class, retryable = "unexpected", True
        advice = "Retry at most once, then report the specific error instead of repeating it."

    return {
        "ok": False,
        "tool": tool_name,
        "error_class": failure_class,
        "retryable": retryable,
        "recovery": advice,
        "error": f"{type(exc).__name__}: {detail[:400]}",
    }
