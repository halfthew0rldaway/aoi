"""Opt-in KULON worker for the existing AOI Compute Mesh."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import hashlib
import io
import json
import os
import platform
import runpy
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from aoi_worker import DEFAULT_GAMING_EXCLUSIONS, collect_live_telemetry

CAMPUS_HOST = "kuliahonline.undira.ac.id"
VAULT_SERVICE = "AOI KULON Worker"
MAX_SNAPSHOT_BYTES = 1_500_000
SYNC_TIMEOUT = 300


def vault():
    # Select the OS vault explicitly so an installed plaintext fallback is never used.
    if sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring

        return WinVaultKeyring()
    from keyring.backends.SecretService import Keyring

    return Keyring()


def config_key(worker_id: str) -> str:
    return worker_id + ":config"


def campus_crawl(crawler: Path, digest: str, credentials: dict) -> dict:
    import requests
    from bs4 import BeautifulSoup

    if hashlib.sha256(crawler.read_bytes()).hexdigest() != digest:
        raise RuntimeError("crawler_unavailable")

    transport_failed = False

    class CampusSession(requests.Session):
        def send(self, request, **kwargs):
            nonlocal transport_failed
            url = urlsplit(request.url)
            if url.scheme != "https" or url.netloc.lower() != CAMPUS_HOST:
                raise requests.exceptions.InvalidURL("Request left the configured campus origin")
            try:
                response = super().send(request, **kwargs)
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
                transport_failed = True
                raise
            if response.status_code == 429 or response.status_code >= 500:
                transport_failed = True
            if url.path == "/my/courses.php" and response.ok:
                returned_to_login = urlsplit(response.url).path == "/login/index.php"
                if returned_to_login or BeautifulSoup(response.text, "html.parser").find("input", {"name": "logintoken"}):
                    raise RuntimeError("reauth_required")
            return response

    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        crawl = runpy.run_path(str(crawler))["scrape_kulon"]
        # Preserve the parser and legitimate login while routing publication through AOI.
        crawl.__globals__.update(
            requests=type("CampusRequests", (), {"Session": CampusSession}),
            load_known_items=set,
            save_known_items=lambda _: None,
            save_cache=lambda _: None,
            generate_ics=lambda _: None,
            sync_to_vps=lambda _: None,
        )
        try:
            result = crawl({
                "base_url": f"https://{CAMPUS_HOST}",
                "username": credentials["username"],
                "password": credentials["password"],
            })
        except RuntimeError as exc:
            if str(exc) in {"Failed to find logintoken on login page.", "Failed to extract sesskey after login."}:
                raise RuntimeError("reauth_required") from None
            raise
    if transport_failed or not isinstance(result, dict) or not isinstance(result.get("courses"), list):
        raise RuntimeError("campus_unreachable")
    # Keep the cache shape used by AOI while excluding the account identity and local diff history.
    return {"courses": result["courses"], "upcoming_events": result.get("upcoming_events", [])}


def crawl_process(args: argparse.Namespace) -> int:
    try:
        credentials = json.loads(vault().get_password(VAULT_SERVICE, config_key(args.worker_id)) or "{}")
        if not credentials.get("username") or not credentials.get("password"):
            raise RuntimeError("reauth_required")
        result = campus_crawl(args.crawler, args.sha256, credentials)
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_SNAPSHOT_BYTES:
            raise RuntimeError("crawler_unavailable")
        sys.stdout.buffer.write(encoded)
        return 0
    except Exception as exc:
        reason = str(exc) if isinstance(exc, RuntimeError) else ""
        if reason not in {"crawler_unavailable", "reauth_required"}:
            reason = "campus_unreachable"
        print(reason, file=sys.stderr)
        return 1


def run_job(args: argparse.Namespace, post, job: dict, running) -> str:
    command = [
        sys.executable, str(Path(__file__).resolve()), "crawl", "--worker-id", args.worker_id,
        "--crawler", str(args.crawler), "--sha256", args.sha256,
    ]
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            command, stdout=output, stderr=errors,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        deadline = time.monotonic() + SYNC_TIMEOUT
        error = ""
        try:
            while process.poll() is None:
                if not running() or not post("renew", job)["active"]:
                    return "credentials_ready"
                _, paused, _ = collect_live_telemetry(DEFAULT_GAMING_EXCLUSIONS)
                if paused and paused != "throttled":
                    error = "resource_paused"
                    break
                try:
                    process.wait(timeout=min(10, max(0, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        error = "sync_timeout"
                        break
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        if error or process.returncode != 0:
            errors.seek(0)
            reason = error or errors.read(256).decode("ascii", errors="ignore").strip()
            if reason not in {"crawler_unavailable", "reauth_required", "resource_paused", "sync_timeout"}:
                reason = "campus_unreachable"
            post("complete", {**job, "ok": False, "error": reason})
            return reason
        output.seek(0)
        snapshot = json.loads(output.read(MAX_SNAPSHOT_BYTES + 1))
        post("complete", {**job, "ok": True, "snapshot": snapshot})
        return "authenticated"


def validate_server(server: str) -> None:
    url = urlsplit(server)
    if not url.hostname or url.username or url.password or url.path not in {"", "/"} or url.query or url.fragment:
        raise ValueError("Use an AOI origin without a path or embedded credentials")
    if url.scheme == "https":
        return
    from ipaddress import ip_address, ip_network

    if url.scheme != "http" or ip_address(url.hostname) not in ip_network("100.64.0.0/10"):
        raise ValueError("Use HTTPS or AOI's private Tailscale IPv4 address")


def run(args: argparse.Namespace) -> None:
    validate_server(args.server)
    token = vault().get_password(VAULT_SERVICE, args.worker_id)
    if not token:
        raise SystemExit("Pair this device first")
    running = True

    def stop(_sig, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    base = f"/api/mesh/campus/devices/{args.worker_id}/"
    registered = False
    state = "credentials_ready"
    last_credentials = None
    retry_after = 0.0
    with httpx.Client(base_url=args.server, headers={"X-AOI-Device-Token": token}, timeout=8, trust_env=False) as client:
        def post(action, body):
            response = client.post(base + action, json=body)
            response.raise_for_status()
            return response.json()

        while running:
            try:
                if not registered:
                    post("register", {"device_name": platform.node(), "platform": sys.platform})
                    registered = True
                local_credentials = vault().get_password(VAULT_SERVICE, config_key(args.worker_id))
                if local_credentials and local_credentials != last_credentials:
                    state = "credentials_ready"
                last_credentials = local_credentials
                if not local_credentials:
                    state = "reauth_required"
                elif not args.crawler.is_file() or hashlib.sha256(args.crawler.read_bytes()).hexdigest() != args.sha256:
                    state = "crawler_unavailable"
                elif state in {"crawler_unavailable", "resource_paused", "campus_unreachable", "sync_timeout"} and time.monotonic() >= retry_after:
                    state = "credentials_ready"
                _, paused, _ = collect_live_telemetry(DEFAULT_GAMING_EXCLUSIONS)
                worker = post("heartbeat", {"campus_auth": state, "status_override": paused})["worker"]
                if worker["status"] == "authorized" and state in {"credentials_ready", "authenticated"}:
                    job = post("claim", {})["job"]
                    if job:
                        state = run_job(args, post, job, lambda: running)
                        retry_after = time.monotonic() + 300
                        print(f"KULON worker state: {state}", flush=True)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 401:
                    raise SystemExit("Campus device authorization was rejected") from None
                registered = exc.response.status_code != 409 and registered
            except httpx.RequestError:
                pass
            if running:
                time.sleep(10)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("pair", "login", "run", "crawl"))
    parser.add_argument("--worker-id", required=True)
    parser.add_argument("--server", default="http://100.111.24.88:18895")
    parser.add_argument("--crawler", type=Path)
    parser.add_argument("--sha256", default="")
    args = parser.parse_args()
    import re

    if sys.version_info < (3, 12):
        parser.error("KULON requires Python 3.12 or later to load the deployed crawler")
    if not re.fullmatch(r"campus-[a-z0-9-]{1,56}", args.worker_id):
        parser.error("Use a campus- worker ID containing lowercase letters, numbers or hyphens")
    if args.command == "pair":
        token = getpass.getpass("Campus device token: ").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            parser.error("Invalid campus device token format")
        vault().set_password(VAULT_SERVICE, args.worker_id, token)
    elif args.command == "login":
        username = getpass.getpass("KULON username: ").strip()
        password = getpass.getpass("KULON password: ")
        if not username or not password:
            parser.error("KULON username and password are required")
        vault().set_password(VAULT_SERVICE, config_key(args.worker_id), json.dumps({"username": username, "password": password}))
    else:
        if args.crawler is None or not re.fullmatch(r"[a-f0-9]{64}", args.sha256):
            parser.error("Set --crawler and its trusted --sha256")
        if args.command == "crawl":
            raise SystemExit(crawl_process(args))
        run(args)


if __name__ == "__main__":
    main()
