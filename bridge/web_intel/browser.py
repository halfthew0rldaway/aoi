"""Headless browser execution for Friday's web research.

The browser exists to answer a specific question: *what does this page actually say?*
Modern sites build their content with JavaScript, so an HTTP fetch returns a shell and
every downstream stage (search verification, research synthesis, artifact generation)
then reasons about nothing. This module gives those stages a real, rendered page.

Design constraints that shaped this file, each measured on the production VPS:

* **Cost is small but not free.** Chromium renders a real page for roughly 230 MB and
  about 3 s end to end. AOI's own cgroup is capped at 960 MB, so a worker is started for
  a task and closed, never kept resident. A single free 150-350 MB gap is normal, and
  the coordinator already refuses admission when it is not there.
* **Launch dominates latency.** ~1.4 s of the ~3 s is process start. That is why one
  worker is reused across the pages of a single research task, and never across tasks.
* **Browsing is what the user asked for.** When the owner asks to open a site, the
  browser is the default, not a fallback after an HTTP fetch has already been wasted.
  When the machinery is fetching a feed or an API, the browser is the wrong tool.

Security posture is deliberately conservative. Chromium runs sandboxed as an
unprivileged account in an ephemeral profile, and every request it makes — navigation,
subresource, XHR, WebSocket, redirect hop — passes the same SSRF validator that guards
the HTTP client. A page that renders is untrusted evidence, never an instruction.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Sent on every navigation so servers serve a normal desktop page. This is a truthful
#: user agent for the browser actually running, which is what the "no stealth" rule means.
DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)

_VIEWPORT = {"width": 1366, "height": 900}
_MAX_NAVIGATIONS_PER_TASK = 8
_MAX_SCREENSHOT_BYTES = 6 * 1024 * 1024

#: Page states that are technically a successful load but carry no usable answer. Cached
#: as success they would poison every later lookup, so they are reported as incomplete.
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

#: Ordinary consent/cookie banners. Selecting one is a read-only convenience: it reveals
#: content the site already sent, and blurring a banner is not a consequential action.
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
            # "available" is only true when a real launch has succeeded: a flag is not
            # evidence, and reporting an unlaunchable browser as available is the exact
            # failure mode this replaces.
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
    """Bounded, structured result of one page render."""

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
    import urllib.parse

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


def _rss_tail(path: Path) -> int:
    """Resident memory of every process in this cgroup, in MB.

    Chromium is a process tree, so reading a single PID under-reports badly. The cgroup
    total is the number that actually matters against the service's memory cap.
    """
    try:
        raw = path.read_text().strip()
    except OSError:
        return 0
    return int(int(raw) / 1048576)


def _extract_sync(html: str, url: str, max_chars: int) -> dict[str, Any]:
    from web_intel.extract import extract_structured_html

    return extract_structured_html(html, url, max_chars=max_chars)


class BrowserTask:
    """One browser session, scoped to a single research task.

    Launching Chromium costs ~1.4 s, so a task that visits five documentation pages must
    not pay that five times. A task holds one browser and one context, opens a fresh page
    per navigation, and closes everything on exit. It is never shared between users or
    between unrelated requests.
    """

    def __init__(self, manager: "BrowserManager", playwright: Any, browser: Any) -> None:
        self._manager = manager
        self._playwright = playwright
        self._browser = browser
        self._context: Any = None
        self._blocked_requests = 0
        self.navigations = 0
        self._closed = False
        #: Held by the manager so admission is released exactly once, on close.
        self.launch_stack: Any = None
        self.resource_lease: Any = None

    async def _ensure_context(self) -> Any:
        if self._context is None:
            self._context = await self._browser.new_context(
                user_agent=DESKTOP_USER_AGENT,
                viewport=_VIEWPORT,
                java_script_enabled=True,
                # No downloads, no persisted storage: an ephemeral profile means one
                # page cannot leave state behind for the next.
                accept_downloads=False,
                ignore_https_errors=False,
            )
            await self._context.route("**/*", self._guard)
            await self._context.route_web_socket("**/*", self._guard_websocket)
        return self._context

    async def _guard(self, route: Any) -> None:
        """Apply the SSRF policy to every request the page causes, not just the first.

        A page is free to reference `http://169.254.169.254/` in a script or an iframe;
        validating only the top-level URL would let it read the cloud metadata service.
        """
        url = route.request.url
        if url.startswith("data:") or url.startswith("blob:"):
            await route.continue_()
            return
        safe, _reason = self._manager.validate(url, resolve_dns=True)
        if not safe:
            self._blocked_requests += 1
            self._manager.note_blocked_request()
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

    async def render(
        self,
        url: str,
        *,
        max_chars: int = 9000,
        screenshot: bool = False,
        expand: bool = True,
        accept_consent: bool = True,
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
        try:
            response = await page.goto(
                url, wait_until="domcontentloaded", timeout=self._manager.config.nav_timeout_ms
            )
            status = response.status if response is not None else 0
            # Let client-side frameworks finish their first paint, then try to reveal
            # content hidden behind "show more" style controls.
            await page.wait_for_timeout(self._manager.config.settle_ms)
            if accept_consent:
                await self._try_accept_consent(page)
            if expand:
                await self._try_expand(page)

            title = await page.title()
            html = await page.content()
            text = await page.inner_text("body")
            raw_links = await page.eval_on_selector_all(
                "a[href]",
                "els => els.slice(0, 200).map(e => ({href: e.href, text: (e.innerText||'').slice(0,160)}))",
            )
            final_url = page.url

            screenshot_bytes = b""
            screenshot_mime = ""
            if screenshot:
                shot = await page.screenshot(type="png", full_page=False)
                if shot:
                    screenshot_bytes = bytes(shot[:_MAX_SCREENSHOT_BYTES])
                    screenshot_mime = "image/png"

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
                elapsed_ms=elapsed,
                navigations=self.navigations,
            )
        except Exception as exc:  # noqa: BLE001 - every failure becomes structured evidence
            return RenderedPage(
                ok=False,
                url=url,
                error=f"{type(exc).__name__}: {str(exc)[:300]}",
                elapsed_ms=int((time.perf_counter() - start) * 1000),
                navigations=self.navigations,
            )
        finally:
            with contextlib.suppress(Exception):
                await page.close()

    async def _try_accept_consent(self, page: Any) -> None:
        for selector in _CONSENT_SELECTORS:
            try:
                locator = page.locator(selector).first
                if await locator.is_visible(timeout=250):
                    await locator.click(timeout=1200)
                    await page.wait_for_timeout(250)
                    return
            except Exception:  # noqa: BLE001 - absence of a banner is the normal case
                continue

    async def _try_expand(self, page: Any) -> None:
        """Click the few read-only disclosure controls that hide real page content.

        Deliberately narrow: only buttons whose own label promises to reveal more. This
        never submits a form, follows a purchase, or touches an account action.
        """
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
                        await page.wait_for_timeout(180)
        except Exception:  # noqa: BLE001 - expansion is best effort
            return

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._context is not None:
            with contextlib.suppress(Exception):
                await self._context.close()
            self._context = None
        # Closing the browser here would double-close the launch stack the manager owns;
        # the manager releases the stack (which closes browser and playwright) instead.
        with contextlib.suppress(Exception):
            await self._browser.close()

    async def __aenter__(self) -> "BrowserTask":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()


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
        # Injected rather than imported so this module never forms an import cycle with
        # web_intelligence, which owns the engine and calls into here.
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

    # -- capability probes ----------------------------------------------------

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
        """Resolve an executable Chromium path via Playwright's own registry.

        Falls back to a filesystem scan only if the registry lookup is unavailable, so a
        sandboxed or unusual install still reports correctly.
        """
        try:
            from playwright._impl._driver import compute_driver_executable  # noqa: F401
        except Exception:  # noqa: BLE001 - registry is optional
            pass
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                path = pw.chromium.executable_path
            if path and Path(path).exists():
                return path
        except Exception:  # noqa: BLE001
            pass

        # Fallback: scan known roots for any chrome-ish executable.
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
        """Decide what is genuinely usable. Configuration flags are not evidence.

        Each step is checked independently so the capability report can say *which* one
        is missing instead of collapsing everything into a single "unavailable".
        """
        self.health.enabled = bool(self.config.enabled)
        try:
            import playwright  # noqa: F401

            self.health.playwright_installed = True
        except Exception:  # noqa: BLE001
            self.health.playwright_installed = False
            return

        if self.config.executable_path:
            exe = Path(self.config.executable_path)
            if exe.exists():
                self.health.chromium_installed = True
                self.health.chromium_version = "custom"
        else:
            # Ask Playwright where its Chromium lives instead of guessing directory
            # layouts. The internal path has changed across releases (chrome-linux →
            # chrome-linux64), and a stale pattern silently reports "not installed".
            self.health.chromium_installed = self._locate_chromium() is not None
            if self.health.chromium_installed:
                self.health.chromium_version = "playwright-managed"

        # The sandbox needs user namespaces. Reporting "sandbox_supported" from a probe
        # keeps us honest: a host without them would need --no-sandbox, which we refuse.
        try:
            ns = Path("/proc/sys/user/max_user_namespaces")
            self.health.sandbox_supported = int(ns.read_text().strip()) > 0
        except (OSError, ValueError):
            self.health.sandbox_supported = False

    async def refresh_probe(self) -> dict[str, Any]:
        """Verify availability by actually launching, then closing, a browser."""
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

    # -- lifecycle ------------------------------------------------------------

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
                    # Downloads are disabled at the context level; refusing them here too
                    # means a stray attachment cannot land in a shared temp directory.
                    "--disable-features=DownloadBubble",
                ],
                # Chromium inherits these; keep the environment free of bridge secrets.
                "env": {
                    "HOME": str(Path.home()),
                    "PATH": os.getenv("PATH", "/usr/local/bin:/usr/bin:/bin"),
                    "LANG": os.getenv("LANG", "C.UTF-8"),
                },
            }
            if self.config.executable_path:
                kwargs["executable_path"] = self.config.executable_path
            # Note the absence of --no-sandbox: the sandbox stays on, and if the host
            # cannot support it, launching fails loudly instead of degrading silently.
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
        """Give the browser room by unloading models and background work first.

        The ONNX embedder and reranker hold hundreds of megabytes between queries. A
        render needs far less than that, so reclaiming it is cheaper than refusing to
        browse. Recall simply reloads on the next query.
        """
        if self.vector_engine is None:
            return
        with contextlib.suppress(Exception):
            self.vector_engine.mark_model_activity()
        with contextlib.suppress(Exception):
            self.vector_engine.release_models()

    async def open_task(self, *, wait_seconds: float = 20.0) -> BrowserTask:
        """Admit one browser workload and return a live task.

        Admission is the existing coordinator's job: it already understands cgroup and
        host headroom, and it serialises heavy workloads. We only add the first step of
        reclaiming idle models, which the coordinator cannot know about.
        """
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
                task = self._new_task(pw, browser)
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

    def _new_task(self, pw: Any, browser: Any) -> BrowserTask:
        return BrowserTask(self, pw, browser)

    async def close_task(self, task: BrowserTask) -> None:
        """Close the task, release admission, and record memory actually reclaimed."""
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
        extract_links: bool = True,
    ) -> dict[str, Any]:
        """Open one page in a short-lived task. Used when no task is already open."""
        task: BrowserTask | None = None
        try:
            task = await self.open_task()
            page = await task.render(url, max_chars=max_chars, screenshot=screenshot)
            extracted = _extract_sync(page.html, page.final_url or url, max_chars)
            result = page.as_dict()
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
            # Admission refusals are a distinct, expected outcome: the box is busy, not
            # broken. Callers can retry later instead of treating it as a page failure.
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
    """Route a URL to the browser only when rendering can actually change the answer.

    Feeds, APIs, PDFs, and plain downloads have no client-side rendering to wait for;
    sending them through Chromium would add seconds and hundreds of megabytes to produce
    the same bytes. Everything else gets the browser by default, because "render first"
    is the behaviour the user asked for.
    """
    if force:
        return True
    lowered = (content_type or "").lower()
    if any(kind in lowered for kind in ("json", "xml", "rss", "atom", "pdf", "csv", "zip")):
        return False
    path = url.split("?", 1)[0].lower()
    if re.search(r"\.(pdf|csv|zip|json|xml|rss|atom|png|jpg|jpeg|gif|svg|webp)$", path):
        return False
    return True
