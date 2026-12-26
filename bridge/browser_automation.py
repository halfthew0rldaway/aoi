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
import socket
import time
from typing import Any
from urllib.parse import urlparse


def _is_safe_http_url(raw_url: str) -> tuple[bool, str]:
    url = (raw_url or "").strip()
    if not url:
        return False, "Empty URL"
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False, f"Blocked scheme: {parsed.scheme or 'none'}"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "Missing hostname"
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False, "Loopback/local addresses are blocked by SSRF guard"
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False, "Private IP addresses are blocked by SSRF guard"
    except ValueError:
        try:
            resolved = socket.gethostbyname(host)
            ip = ipaddress.ip_address(resolved)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False, "Resolved host points to a private/loopback address"
        except OSError:
            pass
    return True, url


def probe_playwright_status() -> dict[str, Any]:
    """Check Playwright installation & browser target strategy without launching Chromium."""
    installed = importlib.util.find_spec("playwright") is not None
    cdp_url = (os.getenv("PLAYWRIGHT_CDP_URL") or "").strip()
    browsers_path = (os.getenv("PLAYWRIGHT_BROWSERS_PATH") or "").strip()
    chrome_candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    system_chrome = next((p for p in chrome_candidates if os.path.isfile(p)), None)
    return {
        "playwright_installed": installed,
        "cdp_url_configured": bool(cdp_url),
        "browsers_path": browsers_path or None,
        "system_chrome_found": bool(system_chrome),
        "system_chrome_path": system_chrome,
        "strategy": (
            "cdp_attach"
            if cdp_url
            else "system_chrome"
            if system_chrome
            else "managed_chromium"
            if browsers_path
            else "unavailable"
        ),
    }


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

    from playwright.async_api import async_playwright

    cdp_url = (os.getenv("PLAYWRIGHT_CDP_URL") or "").strip()
    try:
        async with async_playwright() as p:
            owns_browser = True
            if cdp_url:
                browser = await p.chromium.connect_over_cdp(cdp_url, timeout=timeout_ms)
                owns_browser = False
                context = browser.contexts[0] if browser.contexts else await browser.new_context()
                page = await context.new_page()
            elif status["system_chrome_found"]:
                browser = await p.chromium.launch(channel="chrome", headless=headless)
                context = await browser.new_context()
                page = await context.new_page()
            else:
                browser = await p.chromium.launch(headless=headless)
                context = await browser.new_context()
                page = await context.new_page()

            try:
                await page.goto(reason_or_url, wait_until="domcontentloaded", timeout=timeout_ms)
                title = await page.title()
                body_text = await page.evaluate(
                    "() => (document.body?.innerText || '').replace(/\\s+/g, ' ').trim()"
                )
                links = await page.evaluate(
                    "() => Array.from(document.querySelectorAll('a[href]')).slice(0, 12).map(a => ({text: (a.innerText||'').trim().slice(0,80), href: a.href}))"
                )
                final_url = page.url
                return {
                    "ok": True,
                    "adapter": "playwright_cdp" if cdp_url else "playwright_chrome",
                    "status": "verified",
                    "url": final_url,
                    "title": title,
                    "content_preview": str(body_text or "")[:max_chars],
                    "links": links,
                    "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                }
            finally:
                try:
                    await page.close()
                except Exception:
                    pass
                if owns_browser:
                    try:
                        await browser.close()
                    except Exception:
                        pass
    except Exception as exc:
        return {
            "ok": False,
            "adapter": "playwright",
            "status": "failed",
            "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
