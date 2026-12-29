"""Lazy Playwright Browser Automation Adapter for Friday.

Preserves SSRF safety, avoids desktop-coordinate clicking for browser workflows,
and reuses the installed `playwright` Python package without downloading a duplicate
Chromium binary onto a low-free-space C: drive (prefers `PLAYWRIGHT_CDP_URL`,
system `channel="chrome"`, or an explicit `PLAYWRIGHT_BROWSERS_PATH` on D:).
"""

from __future__ import annotations

import importlib.util
import ipaddress
import os
import re
import socket
import time
from typing import Any
from urllib.parse import urlparse


def _is_ip_public(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return bool(
        ip_obj.is_global
        and not ip_obj.is_private
        and not ip_obj.is_loopback
        and not ip_obj.is_link_local
        and not ip_obj.is_multicast
        and not ip_obj.is_reserved
        and not ip_obj.is_unspecified
    )


def _is_safe_http_url(raw_url: str) -> tuple[bool, str]:
    url = (raw_url or "").strip()
    if not url:
        return False, "Empty URL"
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False, f"Blocked scheme: {parsed.scheme or 'none'}"
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "Missing hostname"
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local") or host.endswith(".localhost"):
        return False, "Loopback/local addresses are blocked by SSRF guard"
    # Reject decimal/hex/octal obfuscated IPv4 literals (e.g. http://2130706433/, 0x7f000001, 0177.0.0.1)
    if re.fullmatch(r"(?:0x[0-9a-f]+|\d+)", host):
        return False, "Numeric IP literal obfuscation is blocked by SSRF guard"
    if re.fullmatch(r"[0-9a-fx.]+", host) and all(
        (p.startswith("0x") or (p.startswith("0") and len(p) > 1)) or p.isdigit()
        for p in host.split(".")
        if p
    ):
        if any(p.startswith("0x") or (p.startswith("0") and len(p) > 1) for p in host.split(".") if p):
            return False, "Octal/hex IP literal obfuscation is blocked by SSRF guard"
    try:
        ip = ipaddress.ip_address(host)
        if not _is_ip_public(ip):
            return False, "Non-public IP addresses are blocked by SSRF guard"
        return True, url
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        for info in infos:
            addr = info[4][0]
            ip = ipaddress.ip_address(addr.split("%", 1)[0])
            if not _is_ip_public(ip):
                return False, "Resolved host points to a non-public address"
    except OSError:
        pass
    return True, url


def probe_local_cdp_endpoint(port: int = 9222, *, timeout_s: float = 0.6) -> str | None:
    """Safely probe strictly loopback Chrome DevTools Protocol (`127.0.0.1:<port>/json/version`)."""
    import urllib.request

    safe_port = max(1024, min(65535, int(port)))
    url = f"http://127.0.0.1:{safe_port}/json/version"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if getattr(resp, "status", 0) == 200:
                body = resp.read(2048).decode("utf-8", errors="ignore")
                if "webSocketDebuggerUrl" in body or "Browser" in body:
                    return f"http://127.0.0.1:{safe_port}"
    except Exception:
        pass
    return None


def effective_cdp_url() -> str:
    """Return configured `PLAYWRIGHT_CDP_URL` or a verified live loopback Chrome debug endpoint."""
    configured = (os.getenv("PLAYWRIGHT_CDP_URL") or "").strip()
    if configured:
        return configured
    port_raw = (os.getenv("PLAYWRIGHT_CDP_PORT") or "9222").strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = 9222
    return probe_local_cdp_endpoint(port=port) or ""


def probe_playwright_status() -> dict[str, Any]:
    """Check Playwright installation & browser target strategy without launching Chromium."""
    installed = importlib.util.find_spec("playwright") is not None
    cdp_url = (os.getenv("PLAYWRIGHT_CDP_URL") or "").strip()
    local_cdp = cdp_url or (probe_local_cdp_endpoint() or "")
    browsers_path = (os.getenv("PLAYWRIGHT_BROWSERS_PATH") or "").strip()
    chrome_candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    system_chrome = next((p for p in chrome_candidates if os.path.isfile(p)), None)
    return {
        "playwright_installed": installed,
        "cdp_url_configured": bool(cdp_url),
        "local_cdp_live": bool(local_cdp),
        "browsers_path": browsers_path or None,
        "system_chrome_found": bool(system_chrome),
        "system_chrome_path": system_chrome,
        "strategy": (
            "cdp_attach"
            if local_cdp
            else "system_chrome"
            if system_chrome
            else "managed_chromium"
            if browsers_path
            else "unavailable"
        ),
    }


class PlaywrightSession:
    """Scoped, reusable Chrome browser session for multi-page workflows (no permanent daemon).

    Every page opened through this session installs the SSRF `page.route` guard so redirects
    and subresource requests to loopback/private/link-local hosts are aborted before connecting.
    """

    def __init__(self, *, headless: bool = True, timeout_ms: int = 15000, idle_ttl_s: float = 60.0) -> None:
        self._headless = headless
        self._timeout_ms = timeout_ms
        self._idle_ttl_s = max(5.0, idle_ttl_s)
        self._pw_cm: Any = None
        self._pw: Any = None
        self._browser: Any = None
        self._owns_browser = True
        self._adapter = "playwright_chrome"
        self._last_used_at: float = 0.0

    def is_expired(self) -> bool:
        return self._last_used_at > 0.0 and (time.monotonic() - self._last_used_at) > self._idle_ttl_s

    def is_healthy(self) -> bool:
        if self._browser is None:
            return False
        try:
            return bool(self._browser.is_connected()) and not self.is_expired()
        except Exception:
            return False

    async def _connect_browser(self) -> None:
        from playwright.async_api import async_playwright

        status = probe_playwright_status()
        if not status["playwright_installed"]:
            raise RuntimeError("Playwright package is not installed in this environment.")
        if self._pw is None:
            self._pw_cm = async_playwright()
            self._pw = await self._pw_cm.__aenter__()
        cdp_url = effective_cdp_url()
        if cdp_url:
            self._browser = await self._pw.chromium.connect_over_cdp(cdp_url, timeout=self._timeout_ms)
            self._owns_browser = False
            self._adapter = "playwright_cdp"
        elif status["system_chrome_found"]:
            self._browser = await self._pw.chromium.launch(channel="chrome", headless=self._headless)
            self._owns_browser = True
            self._adapter = "playwright_chrome"
        else:
            self._browser = await self._pw.chromium.launch(headless=self._headless)
            self._owns_browser = True
            self._adapter = "playwright_chromium"
        self._last_used_at = time.monotonic()

    async def __aenter__(self) -> "PlaywrightSession":
        await self._connect_browser()
        return self

    async def _close_browser_only(self) -> None:
        if self._browser is not None and self._owns_browser:
            try:
                await self._browser.close()
            except Exception:
                pass
        self._browser = None

    async def __aexit__(self, *_exc: object) -> None:
        await self._close_browser_only()
        if self._pw_cm is not None:
            try:
                await self._pw_cm.__aexit__(None, None, None)
            except Exception:
                pass
        self._pw_cm = None
        self._pw = None

    async def navigate_and_extract(self, url: str, *, max_chars: int = 3000) -> dict[str, Any]:
        t0 = time.perf_counter()
        safe, reason_or_url = _is_safe_http_url(url)
        if not safe:
            return {
                "ok": False,
                "adapter": self._adapter,
                "status": "blocked_ssrf",
                "error": reason_or_url,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        # One-shot recovery if browser disconnected or expired between calls
        recovered = False
        if not self.is_healthy():
            await self._close_browser_only()
            await self._connect_browser()
            recovered = True

        ctx = await self._browser.new_context()
        page = await ctx.new_page()
        blocked_redirect: list[str] = []
        try:
            async def _ssrf_route_guard(route: Any) -> None:
                req_url = str(route.request.url or "")
                if route.request.is_navigation_request() or req_url.startswith(
                    ("http://", "https://", "file://", "ftp://")
                ):
                    ok_u, why = _is_safe_http_url(req_url)
                    if not ok_u:
                        if route.request.is_navigation_request():
                            blocked_redirect.append(f"{req_url}: {why}")
                        await route.abort("blockedbyclient")
                        return
                await route.continue_()

            await page.route("**/*", _ssrf_route_guard)
            try:
                await page.goto(reason_or_url, wait_until="domcontentloaded", timeout=self._timeout_ms)
            except Exception as nav_exc:
                err_name = type(nav_exc).__name__
                is_timeout = "timeout" in err_name.lower() or "timeout" in str(nav_exc).lower()
                return {
                    "ok": False,
                    "adapter": self._adapter,
                    "status": "page_timeout" if is_timeout else "navigation_failed",
                    "error": (
                        "That page took too long to load. Try again or check your connection."
                        if is_timeout
                        else f"{err_name}: {str(nav_exc)[:180]}"
                    ),
                    "recovered_session": recovered,
                    "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                }
            final_url = page.url
            final_ok, final_why = _is_safe_http_url(final_url)
            if blocked_redirect or not final_ok:
                return {
                    "ok": False,
                    "adapter": self._adapter,
                    "status": "blocked_ssrf_redirect",
                    "error": blocked_redirect[0] if blocked_redirect else final_why,
                    "recovered_session": recovered,
                    "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                }
            title = await page.title()
            body_text = await page.evaluate(
                "() => (document.body?.innerText || '').replace(/\\s+/g, ' ').trim()"
            )
            links = await page.evaluate(
                "() => Array.from(document.querySelectorAll('a[href]')).slice(0, 12).map(a => ({text: (a.innerText||'').trim().slice(0,80), href: a.href}))"
            )
            self._last_used_at = time.monotonic()
            return {
                "ok": True,
                "adapter": self._adapter,
                "status": "verified",
                "url": final_url,
                "title": title,
                "content_preview": str(body_text or "")[:max_chars],
                "links": links,
                "recovered_session": recovered,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
        finally:
            try:
                await page.close()
            except Exception:
                pass
            try:
                await ctx.close()
            except Exception:
                pass

    async def list_open_tabs(self, *, limit: int = 20) -> list[dict[str, str]]:
        """Enumerate open tabs on an attached CDP Chrome session (never spawns a blank browser)."""
        if self._browser is None or self._owns_browser:
            return []
        tabs: list[dict[str, str]] = []
        cap = max(1, min(50, int(limit)))
        for ctx in getattr(self._browser, "contexts", []) or []:
            for pg in getattr(ctx, "pages", []) or []:
                if len(tabs) >= cap:
                    return tabs
                try:
                    tabs.append({"title": str(await pg.title())[:140], "url": str(pg.url or "")[:300]})
                except Exception:
                    continue
        return tabs

    async def ensure_youtube_tab_playing(self, video_id: str | None = None) -> dict[str, Any]:
        """Unpause/play an open YouTube `watch?v=` tab over CDP without disrupting unrelated tabs."""
        if self._browser is None or self._owns_browser:
            return {"ok": False, "status": "cdp_not_attached"}
        vid = (video_id or "").strip()
        if vid and not _YT_VIDEO_ID_RE.fullmatch(vid):
            return {"ok": False, "status": "invalid_video_id"}
        for ctx in getattr(self._browser, "contexts", []) or []:
            for pg in getattr(ctx, "pages", []) or []:
                url = str(getattr(pg, "url", "") or "")
                if "youtube.com/watch" not in url.lower():
                    continue
                if vid and f"v={vid}" not in url:
                    continue
                try:
                    res = await pg.evaluate(
                        """() => {
                            const v = document.querySelector('video');
                            if (!v) return { ok: false, status: 'no_video_element' };
                            const wasPaused = v.paused;
                            if (v.paused) {
                                const p = v.play();
                                if (p && typeof p.catch === 'function') p.catch(() => {});
                            }
                            return { ok: true, status: wasPaused ? 'resumed' : 'already_playing', title: document.title || '' };
                        }"""
                    )
                    if isinstance(res, dict):
                        return res
                except Exception as exc:
                    return {"ok": False, "status": "eval_error", "error": str(exc)[:140]}
        return {"ok": False, "status": "youtube_tab_not_found"}


async def navigate_and_extract(
    url: str,
    *,
    headless: bool = True,
    timeout_ms: int = 15000,
    max_chars: int = 3000,
) -> dict[str, Any]:
    """Navigate safely to an HTTP(S) page via Playwright and extract structured accessible content.

    Falls back gracefully with an actionable status if Playwright or Chrome is unavailable.
    """
    t0 = time.perf_counter()
    safe, reason_or_url = _is_safe_http_url(url)
    if not safe:
        return {
            "ok": False,
            "adapter": "playwright",
            "status": "blocked_ssrf",
            "error": reason_or_url,
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }

    status = probe_playwright_status()
    if not status["playwright_installed"]:
        return {
            "ok": False,
            "adapter": "playwright",
            "status": "playwright_not_installed",
            "error": "Playwright package is not installed in this environment.",
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }

    try:
        async with PlaywrightSession(headless=headless, timeout_ms=timeout_ms) as session:
            return await session.navigate_and_extract(reason_or_url, max_chars=max_chars)
    except Exception as exc:
        return {
            "ok": False,
            "adapter": "playwright",
            "status": "failed",
            "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }


_YT_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YT_INITIAL_DATA_RE = re.compile(r"var ytInitialData = (\{.*?\});</script>")


def parse_youtube_search_results_html(html: str, *, limit: int = 5) -> list[dict[str, str]]:
    """Extract canonical non-ad YouTube `watch?v=` results from search HTML `ytInitialData`.

    Validates every video ID strictly (`^[A-Za-z0-9_-]{11}$`) and reconstructs URLs solely on
    `https://www.youtube.com/watch?v=<id>` so untrusted redirects/schemes can never leak through.
    """
    import json as _json

    if not html:
        return []
    m = _YT_INITIAL_DATA_RE.search(html)
    if not m:
        return []
    try:
        data = _json.loads(m.group(1))
    except Exception:
        return []
    cap = max(1, min(10, int(limit)))
    seen: set[str] = set()
    found: list[dict[str, str]] = []

    def _walk(obj: Any) -> None:
        if len(found) >= cap:
            return
        if isinstance(obj, dict):
            vr = obj.get("videoRenderer")
            if isinstance(vr, dict):
                vid = str(vr.get("videoId") or "").strip()
                if _YT_VIDEO_ID_RE.fullmatch(vid) and vid not in seen:
                    runs = ((vr.get("title") or {}).get("runs") or [])
                    title = "".join(str(x.get("text") or "") for x in runs if isinstance(x, dict)).strip()
                    if title:
                        seen.add(vid)
                        owner_runs = ((vr.get("ownerText") or {}).get("runs") or [])
                        channel = "".join(str(x.get("text") or "") for x in owner_runs if isinstance(x, dict)).strip()
                        dur = str((vr.get("lengthText") or {}).get("simpleText") or "").strip()
                        found.append(
                            {
                                "video_id": vid,
                                "title": title[:140],
                                "channel": channel[:80],
                                "duration": dur[:20],
                                "url": f"https://www.youtube.com/watch?v={vid}",
                                "snippet": f"{channel} · {dur}".strip(" ·") if (channel or dur) else "YouTube video",
                            }
                        )
            for v in obj.values():
                if len(found) >= cap:
                    return
                _walk(v)
        elif isinstance(obj, list):
            for x in obj:
                if len(found) >= cap:
                    return
                _walk(x)

    _walk(data)
    return found


async def resolve_youtube_videos(query: str, *, limit: int = 5, timeout_s: float = 5.0) -> list[dict[str, str]]:
    """Resolve top playable YouTube watch URLs for `query` from hardcoded `www.youtube.com`."""
    from urllib.parse import quote_plus
    import httpx

    clean_q = re.sub(r"\s+", " ", (query or "").strip())
    if not clean_q:
        return []
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(clean_q)}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=True) as client:
            resp = await client.get(search_url, headers=headers)
            if resp.status_code != 200:
                return []
            return parse_youtube_search_results_html(resp.text, limit=limit)
    except Exception:
        return []
