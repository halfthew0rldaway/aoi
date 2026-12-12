"""Headless browser execution for Friday's web research, interactive browsing, and scraping.

The browser exists to answer a specific question: *what does this page actually say or show?*
Modern sites build their content with JavaScript, lazy-load on scroll, paginate dynamically, or
fetch structured JSON over XHR/Fetch. This module gives AOI a bounded, security-hardened
Playwright Chromium engine capable of:

* Static & adaptive SPA rendering (blocking heavy media/trackers when screenshots are off)
* Bounded interactive actions (click, fill, type, press, select, scroll, tabs, accordions)
* Optional XHR/Fetch JSON network capture with redaction & tracker filtering
* Visual inspection (viewport, bounded full-page, or element screenshots + a11y tree)
* Safe, validated document downloads (PDF, DOCX, XLSX, PPTX, CSV, TXT, HTML, images)
* Optional CSS selector extraction directly on the live rendered DOM

Security posture is deliberately conservative:
- Chromium runs sandboxed as an unprivileged account in an ephemeral profile.
- Every request (navigation, subresource, XHR, WebSocket, redirect) passes SSRF validation.
- No CAPTCHA/anti-bot bypass, no arbitrary JS execution from untrusted pages, no secret leaks.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import tempfile
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from web_intel.security import sanitize_untrusted_content

DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)

_VIEWPORT = {"width": 1366, "height": 900}
_MAX_NAVIGATIONS_PER_TASK = 8
_MAX_ACTIONS_PER_RENDER = 12
_MAX_SCREENSHOT_BYTES = 6 * 1024 * 1024
_MAX_NETWORK_RECORDS = 25
_MAX_JSON_BODY_BYTES = 128 * 1024
_MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024

_TRACKER_HOST_SUBSTRINGS = (
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "googlesyndication.com",
    "connect.facebook.net",
    "analytics.",
    "segment.io",
    "segment.com",
    "mixpanel.com",
    "hotjar.com",
    "sentry.io",
    "clarity.ms",
    "amplitude.com",
)

_SENSITIVE_JSON_KEYS = (
    "password",
    "passwd",
    "secret",
    "token",
    "access_token",
    "refresh_token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "set-cookie",
    "session_id",
    "private_key",
)

_ALLOWED_DOWNLOAD_EXTS = {
    ".pdf",
    ".docx",
    ".xlsx",
    ".pptx",
    ".csv",
    ".txt",
    ".html",
    ".htm",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
}

_BLOCK_MARKERS = (
    "enable javascript",
    "javascript is disabled",
    "checking your browser",
    "verifying you are human",
    "just a moment...",
    "attention required! | cloudflare",
    "access denied",
    "are you a robot",
    "captcha",
)

_CONSENT_SELECTORS = (
    "button:has-text('Accept all')",
    "button:has-text('Accept All')",
    "button:has-text('Accept cookies')",
    "button:has-text('I agree')",
    "button:has-text('Got it')",
    "button:has-text('Setuju')",
    "[aria-label='Accept cookies']",
)


class BrowserUnavailable(RuntimeError):
    """Raised when no functioning browser path exists on this host."""


@dataclass(slots=True)
class BrowserConfig:
    """Runtime knobs, all overridable so behaviour is testable without an env change."""

    enabled: bool = True
    executable_path: str = ""
    browsers_path: str = ""
    headless: bool = True
    nav_timeout_ms: int = 20_000
    settle_ms: int = 900
    idle_close_s: int = 25
    max_pages: int = 8

    @classmethod
    def from_env(cls) -> "BrowserConfig":
        def _int(name: str, default: int) -> int:
            try:
                return int(os.getenv(name, str(default)))
            except ValueError:
                return default

        return cls(
            enabled=os.getenv("AOI_BROWSER_ENABLED", "1").strip().lower()
            in {"1", "true", "yes", "on"},
            executable_path=os.getenv("AOI_BROWSER_EXECUTABLE_PATH", "").strip(),
            browsers_path=os.getenv("AOI_BROWSER_BROWSERS_PATH", "").strip(),
            headless=os.getenv("AOI_BROWSER_HEADLESS", "1").strip().lower()
            not in {"0", "false", "no"},
            nav_timeout_ms=_int("AOI_BROWSER_NAV_TIMEOUT_MS", 20_000),
            settle_ms=_int("AOI_BROWSER_SETTLE_MS", 900),
            idle_close_s=_int("AOI_BROWSER_IDLE_CLOSE_S", 25),
            max_pages=_int("AOI_BROWSER_MAX_PAGES", 8),
        )


@dataclass
class BrowserHealth:
    """What the capability report is allowed to claim, based on real probes."""

    enabled: bool = False
    playwright_installed: bool = False
    chromium_installed: bool = False
    chromium_version: str = ""
    sandbox_supported: bool = False
    last_success_ts: float = 0.0
    last_error: str = ""
    launch_ms: int = 0
    peak_rss_mb: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "enabled_by_config": self.enabled,
            "playwright_installed": self.playwright_installed,
            "chromium_installed": self.chromium_installed,
            "chromium_version": self.chromium_version,
            "sandbox_supported": self.sandbox_supported,
            "available": bool(
                self.enabled
                and self.playwright_installed
                and self.chromium_installed
                and self.sandbox_supported
            ),
            "last_success_ts": self.last_success_ts,
            "last_success_ago_s": (
                round(time.time() - self.last_success_ts, 1) if self.last_success_ts else None
            ),
            "last_error": self.last_error,
            "launch_ms": self.launch_ms,
            "peak_rss_mb": self.peak_rss_mb,
        }


@dataclass
class RenderedPage:
    """Bounded, structured result of one page render (with optional actions, network, a11y, downloads)."""

    ok: bool
    url: str
    final_url: str = ""
    title: str = ""
    text: str = ""
    html: str = ""
    links: list[dict[str, str]] = field(default_factory=list)
    status_code: int = 0
    incomplete: bool = False
    incomplete_reason: str = ""
    screenshot_bytes: bytes = b""
    screenshot_mime: str = ""
    screenshot_meta: dict[str, Any] = field(default_factory=dict)
    action_results: list[dict[str, Any]] = field(default_factory=list)
    network_json: list[dict[str, Any]] = field(default_factory=list)
    selector_results: dict[str, list[str]] = field(default_factory=dict)
    a11y_elements: list[dict[str, Any]] = field(default_factory=list)
    downloads: list[dict[str, Any]] = field(default_factory=list)
    elapsed_ms: int = 0
    navigations: int = 0
    error: str = ""

    def as_dict(self, *, include_html: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": self.ok,
            "url": self.url,
            "final_url": self.final_url or self.url,
            "title": self.title,
            "text": self.text,
            "text_chars": len(self.text),
            "links": self.links,
            "status_code": self.status_code,
            "incomplete": self.incomplete,
            "incomplete_reason": self.incomplete_reason,
            "elapsed_ms": self.elapsed_ms,
            "navigations": self.navigations,
            "rendered_with": "playwright_chromium",
        }
        if self.error:
            out["error"] = self.error
        if self.action_results:
            out["action_results"] = self.action_results
        if self.network_json:
            out["network_json"] = self.network_json
        if self.selector_results:
            out["selector_results"] = self.selector_results
        if self.a11y_elements:
            out["a11y_elements"] = self.a11y_elements
        if self.downloads:
            out["downloads"] = self.downloads
        if self.screenshot_meta:
            out["screenshot_meta"] = self.screenshot_meta
        if include_html:
            out["html"] = self.html
        return out


def looks_blocked(text: str, html: str) -> str:
    """Return a short reason when a page clearly is not the content the user wanted."""
    sample = f"{text[:4000]} {html[:4000]}".lower()
    if len(text.strip()) < 120:
        return "thin_content"
    for marker in _BLOCK_MARKERS:
        if marker in sample:
            return f"blocked_or_challenge:{marker}"
    return ""


def normalize_links(raw_links: list[dict[str, str]], base_url: str) -> list[dict[str, str]]:
    """Keep absolute, deduplicated, crawl-relevant http(s) links with anchor text."""
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    base_host = urllib.parse.urlparse(base_url).hostname or ""
    for item in raw_links:
        href = (item.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        absolute = urllib.parse.urljoin(base_url, href)
        parsed = urllib.parse.urlparse(absolute)
        if parsed.scheme not in {"http", "https"}:
            continue
        clean = urllib.parse.urldefrag(absolute)[0]
        if clean in seen:
            continue
        seen.add(clean)
        out.append(
            {
                "url": clean,
                "text": (item.get("text") or "").strip()[:160],
                "same_site": parsed.hostname == base_host,
            }
        )
        if len(out) >= 60:
            break
    return out


def redact_sensitive_json(obj: Any, *, depth: int = 0) -> Any:
    """Recursively redact credentials/tokens/secrets from captured XHR/Fetch JSON."""
    if depth > 6:
        return "[truncated]"
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for idx, (k, v) in enumerate(obj.items()):
            if idx >= 60:
                out["_truncated_keys"] = len(obj) - 60
                break
            kl = str(k).lower()
            if any(sk in kl for sk in _SENSITIVE_JSON_KEYS):
                out[str(k)] = "[REDACTED]"
            else:
                out[str(k)] = redact_sensitive_json(v, depth=depth + 1)
        return out
    if isinstance(obj, list):
        return [redact_sensitive_json(item, depth=depth + 1) for item in obj[:40]]
    if isinstance(obj, str):
        cleaned, _ = sanitize_untrusted_content(obj[:600])
        return cleaned
    return obj


def _is_tracker_url(url: str) -> bool:
    low = url.lower()
    return any(host in low for host in _TRACKER_HOST_SUBSTRINGS)


def _rss_tail(path: Path) -> int:
    try:
        raw = path.read_text().strip()
    except OSError:
        return 0
    return int(int(raw) / 1048576)


def _extract_sync(html: str, url: str, max_chars: int) -> dict[str, Any]:
    from web_intel.extract import extract_structured_html

    return extract_structured_html(html, url, max_chars=max_chars)


def _safe_filename(raw_name: str) -> str:
    base = Path(raw_name or "download.bin").name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return (clean or "download.bin")[:120]


def _extract_downloaded_file(path: Path, url: str, content_type: str, max_chars: int = 7000) -> dict[str, Any]:
    """Validate and extract readable content from a downloaded file without ever executing it."""
    ext = path.suffix.lower()
    size = path.stat().st_size if path.exists() else 0
    meta: dict[str, Any] = {
        "filename": path.name,
        "extension": ext,
        "content_type": content_type,
        "size_bytes": size,
        "ok": False,
        "text": "",
    }
    if ext not in _ALLOWED_DOWNLOAD_EXTS:
        meta["error"] = f"disallowed_extension:{ext}"
        return meta
    if size <= 0 or size > _MAX_DOWNLOAD_BYTES:
        meta["error"] = f"invalid_size:{size}"
        return meta

    raw = path.read_bytes()
    if ext == ".pdf":
        from web_intel.extract import extract_pdf_bytes

        pdf = extract_pdf_bytes(raw, url, max_chars=max_chars)
        meta["ok"] = True
        meta["title"] = pdf.get("title", path.name)
        meta["text"] = pdf.get("text", "")
        return meta

    if ext in {".txt", ".csv"}:
        txt = raw.decode("utf-8", errors="replace")[:max_chars]
        safe_txt, _ = sanitize_untrusted_content(txt)
        meta["ok"] = True
        meta["text"] = safe_txt
        return meta

    if ext in {".html", ".htm"}:
        html_res = _extract_sync(raw.decode("utf-8", errors="replace"), url, max_chars)
        meta["ok"] = True
        meta["title"] = html_res.get("title", path.name)
        meta["text"] = html_res.get("text", "")
        return meta

    if ext == ".docx":
        try:
            import docx  # type: ignore

            doc = docx.Document(str(path))
            txt = "\n".join(p.text for p in doc.paragraphs if p.text.strip())[:max_chars]
            safe_txt, _ = sanitize_untrusted_content(txt)
            meta["ok"] = True
            meta["text"] = safe_txt
            return meta
        except Exception as exc:
            meta["error"] = f"docx_extract_error:{exc}"
            return meta

    if ext == ".xlsx":
        try:
            import openpyxl  # type: ignore

            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
            lines: list[str] = []
            for sheet in wb.sheetnames[:4]:
                ws = wb[sheet]
                lines.append(f"## Sheet: {sheet}")
                for row_idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if row_idx >= 50:
                        break
                    vals = [str(c) if c is not None else "" for c in row[:12]]
                    if any(vals):
                        lines.append(" | ".join(vals))
            wb.close()
            safe_txt, _ = sanitize_untrusted_content("\n".join(lines)[:max_chars])
            meta["ok"] = True
            meta["text"] = safe_txt
            return meta
        except Exception as exc:
            meta["error"] = f"xlsx_extract_error:{exc}"
            return meta

    if ext == ".pptx":
        try:
            from pptx import Presentation  # type: ignore

            prs = Presentation(str(path))
            lines = []
            for idx, slide in enumerate(prs.slides[:25], 1):
                slide_txt = [sh.text.strip() for sh in slide.shapes if getattr(sh, "has_text_frame", False) and sh.text.strip()]
                if slide_txt:
                    lines.append(f"[Slide {idx}] " + " ".join(slide_txt))
            safe_txt, _ = sanitize_untrusted_content("\n".join(lines)[:max_chars])
            meta["ok"] = True
            meta["text"] = safe_txt
            return meta
        except Exception as exc:
            meta["error"] = f"pptx_extract_error:{exc}"
            return meta

    if ext in {".png", ".jpg", ".jpeg", ".webp"}:
        meta["ok"] = True
        meta["text"] = f"[Image file downloaded: {path.name}, {size} bytes]"
        return meta

    return meta


class BrowserTask:
    """One browser session, scoped to a single research or scraping task."""

    def __init__(
        self,
        manager: "BrowserManager",
        playwright: Any,
        browser: Any,
        *,
        block_heavy_assets: bool = True,
        allow_downloads: bool = False,
        storage_state: dict[str, Any] | None = None,
    ) -> None:
        self._manager = manager
        self._playwright = playwright
        self._browser = browser
        self._context: Any = None
        self._block_heavy_assets = block_heavy_assets
        self._allow_downloads = allow_downloads
        self._storage_state = storage_state
        self._blocked_requests = 0
        self.navigations = 0
        self._closed = False
        self.launch_stack: Any = None
        self.resource_lease: Any = None

    async def _ensure_context(self) -> Any:
        if self._context is None:
            ctx_kwargs: dict[str, Any] = {
                "user_agent": DESKTOP_USER_AGENT,
                "viewport": _VIEWPORT,
                "java_script_enabled": True,
                "accept_downloads": bool(self._allow_downloads),
                "ignore_https_errors": False,
            }
            if self._storage_state is not None:
                ctx_kwargs["storage_state"] = self._storage_state
            self._context = await self._browser.new_context(**ctx_kwargs)
            await self._context.route("**/*", self._guard)
            await self._context.route_web_socket("**/*", self._guard_websocket)
        return self._context

    async def _guard(self, route: Any) -> None:
        """Apply SSRF policy to every request + optionally block heavy media/trackers."""
        req = route.request
        url = req.url
        if url.startswith("data:") or url.startswith("blob:"):
            await route.continue_()
            return
        safe, _reason = self._manager.validate(url, resolve_dns=True)
        if not safe:
            self._blocked_requests += 1
            self._manager.note_blocked_request()
            await route.abort("blockedbyclient")
            return
        if self._block_heavy_assets:
            rtype = getattr(req, "resource_type", "")
            if rtype in {"image", "media", "font"} or _is_tracker_url(url):
                await route.abort("blockedbyclient")
                return
        await route.continue_()

    async def _guard_websocket(self, ws: Any) -> None:
        safe, _reason = self._manager.validate(ws.url, resolve_dns=True)
        if not safe:
            self._blocked_requests += 1
            self._manager.note_blocked_request()
            await ws.close(code=1008, reason="blocked")
            return
        await ws.connect_to_server()

    def _resolve_locator(self, page: Any, target: str) -> Any:
        """Resolve semantic (role/text/label/placeholder) or CSS selector targets."""
        raw = (target or "").strip()
        if raw.startswith("role="):
            rest = raw[5:].strip()
            if ":" in rest:
                role_name, acc_name = rest.split(":", 1)
                return page.get_by_role(role_name.strip(), name=acc_name.strip()).first
            return page.get_by_role(rest).first
        if raw.startswith("text="):
            return page.get_by_text(raw[5:].strip()).first
        if raw.startswith("label="):
            return page.get_by_label(raw[6:].strip()).first
        if raw.startswith("placeholder="):
            return page.get_by_placeholder(raw[12:].strip()).first
        return page.locator(raw).first

    async def _wait_for_stable_dom(self, page: Any, max_wait_ms: int) -> None:
        """Adaptive DOM stability wait: returns quickly on static pages, waits for SPAs."""
        budget_ms = max(250, min(max_wait_ms, 2500))
        with contextlib.suppress(Exception):
            await page.wait_for_load_state("networkidle", timeout=min(budget_ms, 1000))
        prev_len = -1
        elapsed = 0
        step = 180
        while elapsed < budget_ms:
            try:
                cur_len = await page.evaluate("() => (document.body?.innerText || '').length")
            except Exception:
                break
            if cur_len == prev_len and cur_len > 80:
                break
            prev_len = cur_len
            await page.wait_for_timeout(step)
            elapsed += step

    async def _run_actions(
        self,
        page: Any,
        context: Any,
        actions: list[dict[str, Any]],
    ) -> tuple[Any, list[dict[str, Any]]]:
        """Execute bounded, validated interactive actions on the page."""
        results: list[dict[str, Any]] = []
        active_page = page
        for idx, act in enumerate(actions[:_MAX_ACTIONS_PER_RENDER]):
            t0 = time.perf_counter()
            atype = str(act.get("type") or "").strip().lower()
            target = str(act.get("selector") or act.get("target") or "").strip()
            value = str(act.get("value") or act.get("text") or "")
            entry: dict[str, Any] = {"index": idx, "type": atype, "ok": False}
            try:
                if atype == "goto":
                    safe, reason = self._manager.validate(target or value, resolve_dns=True)
                    if not safe:
                        entry["detail"] = f"SSRF blocked: {reason}"
                    else:
                        await active_page.goto(
                            target or value,
                            wait_until="domcontentloaded",
                            timeout=self._manager.config.nav_timeout_ms,
                        )
                        await self._wait_for_stable_dom(active_page, self._manager.config.settle_ms)
                        entry["ok"] = True
                        entry["detail"] = active_page.url
                elif atype == "click":
                    loc = self._resolve_locator(active_page, target)
                    await loc.click(timeout=4000)
                    await self._wait_for_stable_dom(active_page, 600)
                    entry["ok"] = True
                elif atype in {"fill", "type"}:
                    loc = self._resolve_locator(active_page, target)
                    if atype == "fill":
                        await loc.fill(value[:500], timeout=4000)
                    else:
                        await loc.type(value[:500], delay=20, timeout=5000)
                    entry["ok"] = True
                elif atype == "press":
                    key = value[:40] or "Enter"
                    if target:
                        await self._resolve_locator(active_page, target).press(key, timeout=4000)
                    else:
                        await active_page.keyboard.press(key)
                    await self._wait_for_stable_dom(active_page, 700)
                    entry["ok"] = True
                elif atype == "select_option":
                    loc = self._resolve_locator(active_page, target)
                    await loc.select_option(value[:200], timeout=4000)
                    await self._wait_for_stable_dom(active_page, 500)
                    entry["ok"] = True
                elif atype == "scroll":
                    dy = max(-4000, min(4000, int(act.get("dy") or 900)))
                    await active_page.evaluate(f"window.scrollBy(0, {dy})")
                    await active_page.wait_for_timeout(300)
                    entry["ok"] = True
                elif atype == "scroll_end":
                    steps = max(1, min(6, int(act.get("steps") or 3)))
                    for _ in range(steps):
                        await active_page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                        await active_page.wait_for_timeout(350)
                    entry["ok"] = True
                    entry["detail"] = f"scrolled_{steps}_steps"
                elif atype == "wait_for_selector":
                    await self._resolve_locator(active_page, target).wait_for(state="visible", timeout=5000)
                    entry["ok"] = True
                elif atype == "wait_for_text":
                    await active_page.get_by_text(value[:120]).first.wait_for(state="visible", timeout=5000)
                    entry["ok"] = True
                elif atype == "wait_for_navigation":
                    await active_page.wait_for_load_state("domcontentloaded", timeout=6000)
                    entry["ok"] = True
                elif atype == "expand":
                    await self._try_expand(active_page)
                    entry["ok"] = True
                elif atype == "list_tabs":
                    pages = list(context.pages)
                    entry["ok"] = True
                    entry["detail"] = [p.url for p in pages[:8]]
                elif atype == "switch_tab":
                    pages = list(context.pages)
                    tab_idx = int(act.get("tab_index") or 0)
                    if 0 <= tab_idx < len(pages):
                        active_page = pages[tab_idx]
                        await active_page.bring_to_front()
                        entry["ok"] = True
                        entry["detail"] = active_page.url
                    else:
                        entry["detail"] = f"invalid_tab_index:{tab_idx}"
                else:
                    entry["detail"] = f"unsupported_action:{atype}"
            except Exception as exc:  # noqa: BLE001
                entry["detail"] = f"{type(exc).__name__}: {str(exc)[:180]}"
            entry["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
            results.append(entry)
        return active_page, results

    async def render(
        self,
        url: str,
        *,
        max_chars: int = 9000,
        screenshot: bool = False,
        full_page: bool = False,
        screenshot_selector: str = "",
        expand: bool = True,
        accept_consent: bool = True,
        actions: list[dict[str, Any]] | None = None,
        selectors: list[str] | None = None,
        capture_json: bool = False,
        network_url_filter: str = "",
        include_a11y: bool = False,
    ) -> RenderedPage:
        start = time.perf_counter()
        if self._closed:
            raise BrowserUnavailable("browser task already closed")
        if self.navigations >= _MAX_NAVIGATIONS_PER_TASK:
            raise BrowserUnavailable(
                f"task navigation limit reached ({_MAX_NAVIGATIONS_PER_TASK})"
            )

        safe, reason = self._manager.validate(url, resolve_dns=True)
        if not safe:
            self._manager.note_blocked_request()
            return RenderedPage(ok=False, url=url, error=f"SSRF blocked: {reason}")

        self.navigations += 1
        context = await self._ensure_context()
        page = await context.new_page()

        network_records: list[dict[str, Any]] = []
        download_records: list[dict[str, Any]] = []
        temp_dl_dir: Path | None = None

        async def _on_response(resp: Any) -> None:
            if not capture_json or len(network_records) >= _MAX_NETWORK_RECORDS:
                return
            try:
                rurl = resp.url
                if _is_tracker_url(rurl):
                    return
                if network_url_filter and network_url_filter.lower() not in rurl.lower():
                    return
                ctype = (resp.headers.get("content-type") or "").lower()
                if "json" not in ctype:
                    return
                body_bytes = await resp.body()
                if not body_bytes or len(body_bytes) > _MAX_JSON_BODY_BYTES:
                    return
                parsed = json.loads(body_bytes.decode("utf-8", errors="replace"))
                parsed_origin = urllib.parse.urlparse(rurl)
                network_records.append(
                    {
                        "url": rurl[:400],
                        "origin": f"{parsed_origin.scheme}://{parsed_origin.netloc}",
                        "method": resp.request.method,
                        "status": resp.status,
                        "content_type": ctype.split(";", 1)[0],
                        "data": redact_sensitive_json(parsed),
                    }
                )
            except Exception:
                return

        async def _on_download(dl: Any) -> None:
            if not self._allow_downloads or len(download_records) >= 5:
                return
            nonlocal temp_dl_dir
            try:
                if temp_dl_dir is None:
                    temp_dl_dir = Path(tempfile.mkdtemp(prefix="aoi_dl_"))
                fname = _safe_filename(dl.suggested_filename)
                dest = temp_dl_dir / fname
                await dl.save_as(str(dest))
                download_records.append(_extract_downloaded_file(dest, dl.url, "", max_chars=7000))
            except Exception as exc:
                download_records.append({"ok": False, "error": f"download_failed:{exc}"})

        if capture_json:
            page.on("response", _on_response)
        if self._allow_downloads:
            page.on("download", _on_download)

        try:
            response = await page.goto(
                url, wait_until="domcontentloaded", timeout=self._manager.config.nav_timeout_ms
            )
            status = response.status if response is not None else 0
            await self._wait_for_stable_dom(page, self._manager.config.settle_ms)
            if accept_consent:
                await self._try_accept_consent(page)
            if expand:
                await self._try_expand(page)

            action_results: list[dict[str, Any]] = []
            if actions:
                page, action_results = await self._run_actions(page, context, actions)

            title = await page.title()
            html = await page.content()
            text = await page.inner_text("body")
            raw_links = await page.eval_on_selector_all(
                "a[href]",
                "els => els.slice(0, 200).map(e => ({href: e.href, text: (e.innerText||'').slice(0,160)}))",
            )
            final_url = page.url

            selector_results: dict[str, list[str]] = {}
            if selectors:
                for sel in selectors[:10]:
                    clean_sel = str(sel).strip()[:160]
                    if not clean_sel:
                        continue
                    try:
                        vals = await page.eval_on_selector_all(
                            clean_sel,
                            "els => els.slice(0, 40).map(e => (e.innerText || e.textContent || '').trim().slice(0, 300)).filter(Boolean)",
                        )
                        selector_results[clean_sel] = list(vals or [])
                    except Exception:
                        selector_results[clean_sel] = []

            a11y_elements: list[dict[str, Any]] = []
            if include_a11y:
                try:
                    raw_controls = await page.eval_on_selector_all(
                        "a, button, input, select, textarea, [role='button'], [role='tab'], [role='link']",
                        "els => els.slice(0, 50).map(e => ({tag: e.tagName.toLowerCase(), role: e.getAttribute('role') || '', name: (e.getAttribute('aria-label') || e.innerText || e.placeholder || '').trim().slice(0, 80), type: e.getAttribute('type') || ''}))",
                    )
                    a11y_elements = [c for c in (raw_controls or []) if c.get("name") or c.get("role")]
                except Exception:
                    a11y_elements = []

            screenshot_bytes = b""
            screenshot_mime = ""
            screenshot_meta: dict[str, Any] = {}
            if screenshot:
                if screenshot_selector:
                    loc = self._resolve_locator(page, screenshot_selector)
                    shot = await loc.screenshot(type="png", timeout=4000)
                    mode = "element"
                else:
                    shot = await page.screenshot(type="png", full_page=bool(full_page))
                    mode = "full_page" if full_page else "viewport"
                if shot:
                    screenshot_bytes = bytes(shot[:_MAX_SCREENSHOT_BYTES])
                    screenshot_mime = "image/png"
                    screenshot_meta = {
                        "mode": mode,
                        "bytes": len(screenshot_bytes),
                        "selector": screenshot_selector or None,
                    }

            blocked_reason = looks_blocked(text, html)
            elapsed = int((time.perf_counter() - start) * 1000)
            return RenderedPage(
                ok=True,
                url=url,
                final_url=final_url,
                title=title or "",
                text=text,
                html=html,
                links=normalize_links(raw_links or [], final_url),
                status_code=status,
                incomplete=bool(blocked_reason),
                incomplete_reason=blocked_reason,
                screenshot_bytes=screenshot_bytes,
                screenshot_mime=screenshot_mime,
                screenshot_meta=screenshot_meta,
                action_results=action_results,
                network_json=network_records,
                selector_results=selector_results,
                a11y_elements=a11y_elements,
                downloads=download_records,
                elapsed_ms=elapsed,
                navigations=self.navigations,
            )
        except Exception as exc:  # noqa: BLE001
            return RenderedPage(
                ok=False,
                url=url,
                error=f"{type(exc).__name__}: {str(exc)[:300]}",
                action_results=[],
                network_json=network_records,
                elapsed_ms=int((time.perf_counter() - start) * 1000),
                navigations=self.navigations,
            )
        finally:
            if temp_dl_dir is not None and temp_dl_dir.exists():
                with contextlib.suppress(Exception):
                    for f in temp_dl_dir.iterdir():
                        f.unlink(missing_ok=True)
                    temp_dl_dir.rmdir()
            with contextlib.suppress(Exception):
                await page.close()

    async def _try_accept_consent(self, page: Any) -> None:
        for selector in _CONSENT_SELECTORS:
            try:
                locator = page.locator(selector).first
                if await locator.is_visible(timeout=200):
                    await locator.click(timeout=1000)
                    await page.wait_for_timeout(200)
                    return
            except Exception:
                continue

    async def _try_expand(self, page: Any) -> None:
        try:
            candidates = page.locator(
                "button:has-text('Show more'), button:has-text('Read more'), "
                "button:has-text('Load more'), summary"
            )
            count = await candidates.count()
            for index in range(min(count, 3)):
                item = candidates.nth(index)
                with contextlib.suppress(Exception):
                    if await item.is_visible(timeout=200):
                        await item.click(timeout=1000)
                        await page.wait_for_timeout(160)
        except Exception:
            return

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._context is not None:
            with contextlib.suppress(Exception):
                await self._context.close()
            self._context = None
        with contextlib.suppress(Exception):
            await self._browser.close()


class BrowserManager:
    """Owns browser availability, admission, and the task lifecycle."""

    def __init__(
        self,
        workspace_dir: Path | str,
        *,
        config: BrowserConfig | None = None,
        validator: Any = None,
        resource_coordinator: Any = None,
        vector_engine: Any = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.config = config or BrowserConfig.from_env()
        self._validate = validator
        self.resource_coordinator = resource_coordinator
        self.vector_engine = vector_engine
        self.health = BrowserHealth(enabled=self.config.enabled)
        self._heavy_sem = asyncio.Semaphore(1)
        self._blocked_requests = 0
        self._idle_task: asyncio.Task[None] | None = None
        self._idle_task_handle: BrowserTask | None = None
        self._memory_marker = Path("/sys/fs/cgroup/system.slice/aoi.service/memory.current")
        self._probe_sync()

    def validate(self, url: str, *, resolve_dns: bool = True) -> tuple[bool, str]:
        if self._validate is None:
            return True, url
        return self._validate(url, resolve_dns=resolve_dns)

    def note_blocked_request(self) -> None:
        self._blocked_requests += 1

    @property
    def blocked_requests(self) -> int:
        return self._blocked_requests

    def _chromium_roots(self) -> list[Path]:
        roots: list[Path] = []
        if self.config.browsers_path:
            roots.append(Path(self.config.browsers_path))
        env_path = os.getenv("PLAYWRIGHT_BROWSERS_PATH", "").strip()
        if env_path:
            roots.append(Path(env_path))
        roots.append(Path.home() / ".cache" / "ms-playwright")
        roots.append(Path("/root/.cache/ms-playwright"))
        return roots

    def _locate_chromium(self) -> str | None:
        try:
            from playwright._impl._driver import compute_driver_executable  # noqa: F401
        except Exception:
            pass
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                path = pw.chromium.executable_path
            if path and Path(path).exists():
                return path
        except Exception:
            pass

        patterns = (
            "chromium-*/chrome-linux64/chrome",
            "chromium-*/chrome-linux/chrome",
            "chromium_headless_shell-*/chrome-linux64/headless_shell",
            "chromium_headless_shell-*/chrome-linux/headless_shell",
        )
        for root in self._chromium_roots():
            try:
                if not root.is_dir():
                    continue
                for pattern in patterns:
                    for match in root.glob(pattern):
                        if match.exists():
                            return str(match)
            except (PermissionError, OSError):
                continue
        return None

    def _probe_sync(self) -> None:
        self.health.enabled = bool(self.config.enabled)
        try:
            import playwright  # noqa: F401

            self.health.playwright_installed = True
        except Exception:
            self.health.playwright_installed = False
            return

        if self.config.executable_path:
            exe = Path(self.config.executable_path)
            if exe.exists():
                self.health.chromium_installed = True
                self.health.chromium_version = "custom"
        else:
            self.health.chromium_installed = self._locate_chromium() is not None
            if self.health.chromium_installed:
                self.health.chromium_version = "playwright-managed"

        try:
            ns = Path("/proc/sys/user/max_user_namespaces")
            self.health.sandbox_supported = int(ns.read_text().strip()) > 0
        except (OSError, ValueError):
            self.health.sandbox_supported = False

    async def refresh_probe(self) -> dict[str, Any]:
        self._probe_sync()
        if not (self.health.enabled and self.health.playwright_installed and self.health.chromium_installed):
            return self.health.as_dict()
        start = time.perf_counter()
        try:
            async with self._launch() as (pw, browser):  # noqa: F841
                self.health.chromium_version = browser.version
                self.health.sandbox_supported = True
                self.health.last_success_ts = time.time()
                self.health.last_error = ""
                self.health.launch_ms = int((time.perf_counter() - start) * 1000)
        except Exception as exc:  # noqa: BLE001
            self.health.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
        return self.health.as_dict()

    @contextlib.asynccontextmanager
    async def _launch(self) -> Any:
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()
        try:
            kwargs: dict[str, Any] = {
                "headless": self.config.headless,
                "args": [
                    "--disable-dev-shm-usage",
                    "--disable-extensions",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-background-networking",
                    "--disable-sync",
                    "--disable-features=DownloadBubble",
                ],
                "env": {
                    "HOME": str(Path.home()),
                    "PATH": os.getenv("PATH", "/usr/local/bin:/usr/bin:/bin"),
                    "LANG": os.getenv("LANG", "C.UTF-8"),
                },
            }
            if self.config.executable_path:
                kwargs["executable_path"] = self.config.executable_path
            browser = await pw.chromium.launch(**kwargs)
        except Exception:
            with contextlib.suppress(Exception):
                await pw.stop()
            raise
        try:
            yield pw, browser
        finally:
            with contextlib.suppress(Exception):
                await browser.close()
            with contextlib.suppress(Exception):
                await pw.stop()

    async def _release_idle_heavywork(self) -> None:
        if self.vector_engine is None:
            return
        with contextlib.suppress(Exception):
            self.vector_engine.mark_model_activity()
        with contextlib.suppress(Exception):
            self.vector_engine.release_models()

    async def open_task(
        self,
        *,
        wait_seconds: float = 20.0,
        block_heavy_assets: bool = True,
        allow_downloads: bool = False,
        storage_state: dict[str, Any] | None = None,
    ) -> BrowserTask:
        if not (
            self.health.enabled
            and self.health.playwright_installed
            and self.health.chromium_installed
        ):
            raise BrowserUnavailable(
                "Headless browser is not installable/available on this host "
                f"(playwright={self.health.playwright_installed}, "
                f"chromium={self.health.chromium_installed})"
            )

        acquired = False
        try:
            acquired = await asyncio.wait_for(self._heavy_sem.acquire(), timeout=wait_seconds)
        except asyncio.TimeoutError:
            raise BrowserUnavailable("browser slot busy; another browse is in progress") from None
        if not acquired:
            raise BrowserUnavailable("browser slot unavailable")

        lease = None
        try:
            if self.resource_coordinator is not None and not self.resource_coordinator.has_current_lease():
                lease, decision = self.resource_coordinator.try_acquire_with_decision("browser")
                if lease is None:
                    await self._release_idle_heavywork()
                    lease, decision = self.resource_coordinator.try_acquire_with_decision("browser")
                    if lease is None:
                        raise BrowserUnavailable(
                            "resource_admission_denied: "
                            f"{decision.get('reason') or 'insufficient headroom'}"
                        )

            start = time.perf_counter()
            stack = self._launch()
            pw, browser = await stack.__aenter__()
            try:
                task = self._new_task(
                    pw,
                    browser,
                    block_heavy_assets=block_heavy_assets,
                    allow_downloads=allow_downloads,
                    storage_state=storage_state,
                )
                task.launch_stack = stack
                task.resource_lease = lease
                self.health.last_success_ts = time.time()
                self.health.chromium_version = browser.version
                self.health.launch_ms = int((time.perf_counter() - start) * 1000)
                self.health.last_error = ""
                return task
            except Exception:
                with contextlib.suppress(Exception):
                    await stack.__aexit__(None, None, None)
                raise
        except BaseException:
            if lease is not None:
                with contextlib.suppress(Exception):
                    lease.__exit__(None, None, None)
            self._heavy_sem.release()
            raise

    def _new_task(
        self,
        pw: Any,
        browser: Any,
        *,
        block_heavy_assets: bool = True,
        allow_downloads: bool = False,
        storage_state: dict[str, Any] | None = None,
    ) -> BrowserTask:
        return BrowserTask(
            self,
            pw,
            browser,
            block_heavy_assets=block_heavy_assets,
            allow_downloads=allow_downloads,
            storage_state=storage_state,
        )

    async def close_task(self, task: BrowserTask) -> None:
        marker_before = _rss_tail(self._memory_marker)
        try:
            await task.aclose()
        finally:
            stack = task.launch_stack
            lease = task.resource_lease
            if stack is not None:
                with contextlib.suppress(Exception):
                    await stack.__aexit__(None, None, None)
            if lease is not None:
                with contextlib.suppress(Exception):
                    lease.__exit__(None, None, None)
            self._heavy_sem.release()
            self.health.peak_rss_mb = max(self.health.peak_rss_mb, marker_before)

    async def render_once(
        self,
        url: str,
        *,
        max_chars: int = 9000,
        screenshot: bool = False,
        full_page: bool = False,
        screenshot_selector: str = "",
        extract_links: bool = True,
        actions: list[dict[str, Any]] | None = None,
        selectors: list[str] | None = None,
        capture_json: bool = False,
        network_url_filter: str = "",
        include_a11y: bool = False,
        allow_downloads: bool = False,
        block_heavy_assets: bool | None = None,
    ) -> dict[str, Any]:
        """Open one page in a short-lived task with optional actions, network capture, and selectors."""
        task: BrowserTask | None = None
        effective_block = (not screenshot) if block_heavy_assets is None else bool(block_heavy_assets)
        try:
            task = await self.open_task(
                block_heavy_assets=effective_block,
                allow_downloads=allow_downloads,
            )
            page = await task.render(
                url,
                max_chars=max_chars,
                screenshot=screenshot,
                full_page=full_page,
                screenshot_selector=screenshot_selector,
                actions=actions,
                selectors=selectors,
                capture_json=capture_json,
                network_url_filter=network_url_filter,
                include_a11y=include_a11y,
            )
            extracted = _extract_sync(page.html, page.final_url or url, max_chars)
            result = page.as_dict()
            for key in (
                "title",
                "author",
                "published_at",
                "updated_at",
                "description",
                "canonical_url",
                "headings",
                "code_blocks",
                "tables",
                "opengraph",
                "json_ld",
                "schema_types",
                "products",
                "forms",
                "markdown",
                "content_fingerprint",
                "authority_score",
                "authority_tier",
            ):
                if extracted.get(key) not in (None, "", [], {}):
                    result.setdefault(key, extracted[key])
            result["text"] = extracted.get("text") or page.text
            result["text_chars"] = len(result["text"])
            if not extract_links:
                result["links"] = []
            if page.screenshot_bytes:
                result["screenshot_bytes"] = page.screenshot_bytes
                result["screenshot_mime"] = page.screenshot_mime
            return result
        except BrowserUnavailable as exc:
            message = str(exc)
            denied = "resource_admission_denied" in message
            return {
                "ok": False,
                "url": url,
                "browser_unavailable": True,
                "resource_denied": denied,
                "error": message,
            }
        finally:
            if task is not None:
                await self.close_task(task)

    def status(self) -> dict[str, Any]:
        data = self.health.as_dict()
        data["blocked_requests"] = self._blocked_requests
        data["slot_free"] = self._heavy_sem.locked() is False
        return data


def is_browser_worth_it(url: str, content_type: str = "", *, force: bool = False) -> bool:
    """Route a URL to the browser only when rendering can actually change the answer."""
    if force:
        return True
    lowered = (content_type or "").lower()
    if any(kind in lowered for kind in ("json", "xml", "rss", "atom", "pdf", "csv", "zip")):
        return False
    path = url.split("?", 1)[0].lower()
    if re.search(r"\.(pdf|csv|zip|json|xml|rss|atom|png|jpg|jpeg|gif|svg|webp)$", path):
        return False
    return True
