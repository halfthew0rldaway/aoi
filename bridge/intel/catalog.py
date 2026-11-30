from __future__ import annotations

import asyncio
import fcntl
import hashlib
import html as html_lib
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import httpx

from friday_chat import _strip_emojis, resolve_provider_config
from live_telemetry import _is_test_or_disabled, _run_cli_path, collect_host_metrics


WIB = timezone(timedelta(hours=7))
ARTICLE_PROCESS_BATCH_SIZE = 24
ARTICLE_MAX_SUMMARY_CHARS = 5000
ARTICLE_MAX_ATTEMPTS = 3
ARTICLE_STALE_LEASE_SECONDS = 15 * 60
ARTICLE_PROCESSING_STATES = ("pending", "processing", "processed", "rejected", "failed", "legacy_unknown")
LIFECYCLE_CLASSES = (
    "unclassified",
    "temporary_intel",
    "durable_technical",
    "historical",
    "personal",
    "reflective",
    "uncertain",
)
NON_EXPIRING_LIFECYCLE_CLASSES = (
    "durable_technical",
    "historical",
    "personal",
    "reflective",
    "uncertain",
)


def _effective_lifecycle_sql(alias: str) -> str:
    """Use explicit node classification first, then category policy."""
    return (
        f"COALESCE(NULLIF({alias}.lifecycle_class, 'unclassified'), "
        f"NULLIF((SELECT lifecycle_class FROM intel_retention_policies WHERE category = {alias}.category), 'unclassified'), "
        "'unclassified')"
    )


def _freshness_clause(alias: str) -> str:
    durable_classes = ", ".join(f"'{item}'" for item in NON_EXPIRING_LIFECYCLE_CLASSES)
    return (
        f"({_effective_lifecycle_sql(alias)} IN ({durable_classes}) OR "
        f"{alias}.ttl_expires_at IS NULL OR {alias}.ttl_expires_at = '' OR {alias}.ttl_expires_at >= ?)"
    )

CATEGORIES: tuple[str, ...] = (
    "silicon",
    "ai_ml",
    "infra_security",
    "dev_tools",
    "campus",
    "gaming",
    "weather_commute",
    "indonesia_tech",
    "indonesia_politics",
    "crypto",
    "gold_markets",
)

CATEGORY_TTL_DAYS: dict[str, int] = {
    "weather_commute": 1,
    "crypto": 3,
    "gold_markets": 5,
    "gaming": 7,
    "campus": 14,
    "infra_security": 14,
    "indonesia_tech": 14,
    "indonesia_politics": 14,
    "silicon": 21,
    "ai_ml": 21,
    "dev_tools": 30,
}

_PROMPT_INJECTION_RE = re.compile(
    r"(?:ignore\s+(?:all\s+)?previous\s+instructions?|disregard\s+(?:all\s+)?prior\s+instructions?|<\|(?:system|im_start|im_end)\|?>|<[｜|]DSML[｜|][^>]*>[\s\S]*?</[｜|]DSML[｜|][^>]*>|<[｜|]/?DSML[｜|][\s\S]*?>)",
    re.I,
)


def validate_external_url(raw_url: str) -> tuple[bool, str]:
    """Block SSRF against loopback, private LAN, link-local, metadata, and Tailscale CGNAT ranges."""
    u = (raw_url or "").strip()
    if not u:
        return False, "empty_url"
    try:
        parsed = urllib.parse.urlsplit(u)
    except Exception:
        return False, "invalid_url"
    if parsed.scheme.lower() not in {"http", "https"}:
        return False, f"blocked_scheme:{parsed.scheme}"
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "metadata.google.internal"}:
        return False, f"blocked_host:{host}"
    try:
        ip_obj = ipaddress.ip_address(host)
        infos = [(None, None, None, None, (str(ip_obj), 0))]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError:
            # DNS resolution failure will fail safely at HTTP client connect
            return True, "ok"

    cgnat = ipaddress.ip_network("100.64.0.0/10")
    for info in infos:
        addr = str(info[4][0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
            or (ip.version == 4 and ip in cgnat)
        ):
            return False, f"blocked_ip:{addr}"
    return True, "ok"


def _sanitize_external_text(raw: str, max_len: int = 800) -> str:
    """Neutralize indirect prompt-injection markers in untrusted crawled content."""
    txt = _PROMPT_INJECTION_RE.sub("[filtered]", raw or "")
    txt = re.sub(r"<\s*script[^>]*>[\s\S]*?<\s*/\s*script\s*>", "", txt, flags=re.I)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:max_len]


def _canonicalize_url(raw_url: str) -> str:
    """Strip tracking parameters and normalize URL for cross-category deduplication."""
    u = (raw_url or "").strip()
    if not u:
        return ""
    try:
        parsed = urllib.parse.urlsplit(u)
        drop_prefixes = ("utm_", "mc_", "fbclid", "gclid", "yclid", "ref", "source")
        qs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
            if not any(k.lower().startswith(p) for p in drop_prefixes)
        ]
        clean_query = urllib.parse.urlencode(sorted(qs))
        clean_path = parsed.path.rstrip("/") or "/"
        return urllib.parse.urlunsplit(
            (parsed.scheme.lower(), parsed.netloc.lower(), clean_path, clean_query, "")
        )
    except Exception:
        return u

DEFAULT_FEEDS: list[dict[str, Any]] = [
    {
        "feed_id": "gnews_silicon",
        "category": "silicon",
        "label": "Google News Silicon/GPU/RAM/SSD",
        "kind": "rss",
        "url": "https://news.google.com/rss/search?q=NVIDIA+OR+AMD+Radeon+OR+Intel+Core+OR+DDR5+OR+NVMe+SSD+OR+TSMC&hl=en-US&gl=US&ceid=US:en",
        "trust_score": 0.78,
    },
    {
        "feed_id": "phoronix_rss",
        "category": "silicon",
        "label": "Phoronix Linux & Drivers",
        "kind": "rss",
        "url": "https://www.phoronix.com/rss.php",
        "trust_score": 0.90,
    },
    {
        "feed_id": "tomshardware_rss",
        "category": "silicon",
        "label": "Tom's Hardware Silicon",
        "kind": "rss",
        "url": "https://www.tomshardware.com/feeds/all",
        "trust_score": 0.85,
    },
    {
        "feed_id": "hf_daily_papers",
        "category": "ai_ml",
        "label": "HuggingFace Daily AI Papers API",
        "kind": "hf_json",
        "url": "https://huggingface.co/api/daily_papers?limit=8",
        "trust_score": 0.92,
    },
    {
        "feed_id": "arxiv_ai_api",
        "category": "ai_ml",
        "label": "arXiv CS.AI / CS.LG Papers API",
        "kind": "rss",
        "url": "https://export.arxiv.org/api/query?search_query=cat:cs.AI+OR+cat:cs.LG&sortBy=submittedDate&sortOrder=descending&max_results=5",
        "trust_score": 0.95,
    },
    {
        "feed_id": "hn_tech_ai",
        "category": "ai_ml",
        "label": "HackerNews Tech & AI API",
        "kind": "hn_json",
        "url": "https://hn.algolia.com/api/v1/search_by_date?query=LLM+OR+DeepSeek+OR+AMD+OR+NVIDIA+OR+Linux&tags=story&hitsPerPage=8",
        "trust_score": 0.76,
    },
    {
        "feed_id": "ghradar_cli",
        "category": "ai_ml",
        "label": "GitHub Trending (ghradar)",
        "kind": "cli_ghradar",
        "url": "cli://ghradar",
        "trust_score": 0.90,
    },
    {
        "feed_id": "cisa_kev",
        "category": "infra_security",
        "label": "CISA Known Exploited CVEs API",
        "kind": "cisa_kev_json",
        # CISA's own CDN (Akamai) blocks datacenter IPs with 403, browser included. The
        # official cisagov GitHub mirror publishes the same catalog, so this is the same
        # authoritative data from a host that serves it.
        "url": "https://raw.githubusercontent.com/cisagov/kev-data/main/known_exploited_vulnerabilities.json",
        "fallback_url": "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json",
        "trust_score": 0.98,
    },
    {
        "feed_id": "github_infra_api",
        "category": "infra_security",
        "label": "GitHub Infra/Docker/Tailscale API",
        "kind": "github_api",
        "url": "https://api.github.com/search/repositories?q=tailscale+OR+docker+OR+fedora+security+stars:%3E80&sort=updated&per_page=5",
        "trust_score": 0.88,
    },
    {
        "feed_id": "gnews_infra_sec",
        "category": "infra_security",
        "label": "Linux, VPS & CVE Security News",
        "kind": "rss",
        "url": "https://news.google.com/rss/search?q=Linux+vulnerability+OR+OpenSSH+OR+Docker+CVE+OR+Fedora+kernel&hl=en-US&gl=US&ceid=US:en",
        "trust_score": 0.84,
    },
    {
        "feed_id": "github_devtools_api",
        "category": "dev_tools",
        "label": "GitHub TypeScript/FastAPI/React API",
        "kind": "github_api",
        "url": "https://api.github.com/search/repositories?q=fastapi+OR+typescript+OR+react+stars:%3E250&sort=updated&per_page=5",
        "trust_score": 0.88,
    },
    {
        "feed_id": "hn_devtools",
        "category": "dev_tools",
        "label": "HackerNews DevTools & Engineering API",
        "kind": "hn_json",
        "url": "https://hn.algolia.com/api/v1/search_by_date?query=TypeScript+OR+FastAPI+OR+React+OR+Vite+OR+SQLite&tags=story&hitsPerPage=6",
        "trust_score": 0.80,
    },
    {
        "feed_id": "openalex_campus",
        "category": "campus",
        "label": "OpenAlex UNDIRA Sem 7 Research API",
        "kind": "openalex_json",
        "url": "https://api.openalex.org/works?search=information+security+software+engineering+research+methodology&sort=publication_date:desc&per-page=6",
        "trust_score": 0.95,
    },
    {
        "feed_id": "arxiv_campus_se",
        "category": "campus",
        "label": "arXiv CS.SE / InfoSec Research API",
        "kind": "rss",
        "url": "https://export.arxiv.org/api/query?search_query=cat:cs.SE+OR+cat:cs.CR&sortBy=submittedDate&sortOrder=descending&max_results=5",
        "trust_score": 0.94,
    },
    {
        "feed_id": "gameradar_cli",
        "category": "gaming",
        "label": "GameRadar Steam/Epic Deals",
        "kind": "cli_gameradar",
        "url": "cli://gameradar",
        "trust_score": 0.92,
    },
    {
        "feed_id": "dota2_valve_news",
        "category": "gaming",
        "label": "Valve Dota 2 Official API",
        "kind": "steam_news",
        "url": "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=570&count=5",
        "trust_score": 0.98,
    },
    {
        "feed_id": "openmeteo_commute",
        "category": "weather_commute",
        "label": "Open-Meteo Sekitar Bleu (Pekayon/Cikarang/UNDIRA) + Kota Besar ID",
        "kind": "openmeteo",
        "url": "https://api.open-meteo.com/v1/forecast?latitude=-6.2615,-6.2640,-6.1781,-6.9175,-7.7956,-7.2575&longitude=106.9850,107.1525,106.7682,107.6191,110.3695,112.7521&current=temperature_2m,precipitation,weather_code,wind_speed_10m&hourly=precipitation_probability&forecast_days=1&timezone=Asia%2FJakarta",
        "trust_score": 0.96,
    },
    {
        "feed_id": "gnews_weather_commute",
        "category": "weather_commute",
        "label": "BMKG Cuaca & Lalu Lintas Sekitar Bekasi/Jakarta + Nasional",
        "kind": "rss",
        "url": "https://news.google.com/rss/search?q=cuaca+Bekasi+OR+Cikarang+OR+Jakarta+OR+Tol+Cikampek+OR+BMKG+peringatan+dini+Indonesia&hl=id&gl=ID&ceid=ID:id",
        "trust_score": 0.85,
    },
    {
        "feed_id": "gnews_id_tech",
        "category": "indonesia_tech",
        "label": "Teknologi, AI & Startup Indonesia",
        "kind": "rss",
        "url": "https://news.google.com/rss/search?q=teknologi+OR+kecerdasan+buatan+OR+data+center+OR+startup+Indonesia&hl=id&gl=ID&ceid=ID:id",
        "trust_score": 0.80,
    },
    {
        "feed_id": "gnews_id_macro",
        "category": "indonesia_tech",
        "label": "Ekonomi Digital & Kurs IDR",
        "kind": "rss",
        "url": "https://news.google.com/rss/search?q=ekonomi+digital+OR+kurs+rupiah+OR+Bank+Indonesia&hl=id&gl=ID&ceid=ID:id",
        "trust_score": 0.79,
    },
    # ── Indonesia Politics (Balanced Multi-Source) ──────────────────────────
    {
        "feed_id": "antara_politik_rss",
        "category": "indonesia_politics",
        "label": "ANTARA News Politik Indonesia",
        "kind": "rss",
        "url": "https://www.antaranews.com/rss/politik.xml",
        "trust_score": 0.88,
    },
    {
        "feed_id": "cnn_id_nasional_rss",
        "category": "indonesia_politics",
        "label": "CNN Indonesia Nasional & Politik",
        "kind": "rss",
        "url": "https://www.cnnindonesia.com/nasional/rss",
        "trust_score": 0.84,
    },
    {
        "feed_id": "tempo_nasional_rss",
        "category": "indonesia_politics",
        "label": "Tempo Nasional & Kebijakan",
        "kind": "rss",
        "url": "https://rss.tempo.co/nasional",
        "trust_score": 0.85,
    },
    {
        "feed_id": "bbc_indonesia_rss",
        "category": "indonesia_politics",
        "label": "BBC Indonesia News",
        "kind": "rss",
        "url": "https://feeds.bbci.co.uk/indonesia/rss.xml",
        "trust_score": 0.90,
    },
    {
        "feed_id": "gnews_id_politik",
        "category": "indonesia_politics",
        "label": "Google News Politik Indonesia (DPR/Kabinet/KPK/MK)",
        "kind": "rss",
        "url": "https://news.google.com/rss/search?q=politik+Indonesia+OR+DPR+OR+kabinet+OR+KPK+OR+MK+OR+kebijakan+pemerintah&hl=id&gl=ID&ceid=ID:id",
        "trust_score": 0.80,
    },
    # ── Crypto (Free Live Price APIs + News RSS) ────────────────────────────
    {
        "feed_id": "coingecko_crypto_api",
        "category": "crypto",
        "label": "CoinGecko Live Crypto & Gold Token API (USD/IDR)",
        "kind": "coingecko_json",
        "url": "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,solana,tether-gold,pax-gold&vs_currencies=usd,idr&include_24hr_change=true",
        "trust_score": 0.95,
    },
    {
        "feed_id": "indodax_idr_api",
        "category": "crypto",
        "label": "Indodax Indonesia IDR Crypto Market API",
        "kind": "indodax_json",
        "url": "https://indodax.com/api/summaries",
        "trust_score": 0.93,
    },
    {
        "feed_id": "coindesk_rss",
        "category": "crypto",
        "label": "CoinDesk Crypto News",
        "kind": "rss",
        "url": "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "trust_score": 0.86,
    },
    {
        "feed_id": "cointelegraph_rss",
        "category": "crypto",
        "label": "Cointelegraph Markets & Web3",
        "kind": "rss",
        "url": "https://cointelegraph.com/rss",
        "trust_score": 0.83,
    },
    {
        "feed_id": "gnews_crypto_id",
        "category": "crypto",
        "label": "Google News Kripto & Regulasi OJK Indonesia",
        "kind": "rss",
        "url": "https://news.google.com/rss/search?q=Bitcoin+OR+Ethereum+OR+Solana+OR+kripto+Indonesia+OJK&hl=id&gl=ID&ceid=ID:id",
        "trust_score": 0.80,
    },
    # ── Gold & Emas Antam / Spot XAU (Live API + News RSS) ──────────────────
    {
        "feed_id": "gold_spot_api",
        "category": "gold_markets",
        "label": "Gold Spot XAU/USD + Estimasi IDR/gram API",
        "kind": "gold_spot_json",
        "url": "https://api.gold-api.com/price/XAU",
        "trust_score": 0.96,
    },
    {
        "feed_id": "gnews_gold_antam",
        "category": "gold_markets",
        "label": "Harga Emas Antam, Logam Mulia & XAU Dunia",
        "kind": "rss",
        "url": "https://news.google.com/rss/search?q=harga+emas+Antam+OR+Logam+Mulia+OR+harga+emas+dunia+XAU&hl=id&gl=ID&ceid=ID:id",
        "trust_score": 0.84,
    },
]

DEFAULT_WATCHLISTS: list[dict[str, Any]] = [
    {
        "id": "watch-ssd-ram",
        "label": "DDR5 / NVMe SSD Price Drop or Spike",
        "kind": "topic",
        "pattern": "ddr5|nand|nvme|ssd|dram|price|spot",
        "threshold": None,
    },
    {
        "id": "watch-fedora-disk",
        "label": "Fedora Root Free Space Guard (< 3.5 GB)",
        "kind": "disk_gb",
        "pattern": "fedora_disk_free_gb",
        "threshold": 3.5,
    },
    {
        "id": "watch-vps-ram",
        "label": "VPS Memory Pressure Guard (> 85%)",
        "kind": "ram_pct",
        "pattern": "vps_mem_pct",
        "threshold": 85.0,
    },
    {
        "id": "watch-ai-weights",
        "label": "DeepSeek / Open-Weight Model Releases",
        "kind": "topic",
        "pattern": "deepseek|qwen|llama|weights|benchmark|flash",
        "threshold": None,
    },
    {
        "id": "watch-cve-linux",
        "label": "Linux / Docker / SSH Critical CVEs",
        "kind": "topic",
        "pattern": "cve|exploit|openssh|docker|linux kernel|tailscale|vulnerability",
        "threshold": None,
    },
    {
        "id": "watch-id-macro",
        "label": "Indonesia Tech & Rupiah Macro Signals",
        "kind": "topic",
        "pattern": "indonesia|rupiah|idr|data center|komdigi|startup",
        "threshold": None,
    },
    {
        "id": "watch-id-politics",
        "label": "Indonesia Politics, DPR, Cabinet & Policy",
        "kind": "topic",
        "pattern": "dpr|kabinet|prabowo|kpk|mahkamah konstitusi|ruu|pemerintah|politik|apbn|pajak|ppn",
        "threshold": None,
    },
    {
        "id": "watch-crypto-movers",
        "label": "Crypto Volatility & OJK Regulation (BTC/ETH/SOL)",
        "kind": "topic",
        "pattern": "bitcoin|btc|ethereum|eth|solana|sol|crypto|kripto|ojk|etf|indodax",
        "threshold": None,
    },
    {
        "id": "watch-gold-antam",
        "label": "Gold Spot XAU & Emas Antam IDR Signals",
        "kind": "topic",
        "pattern": "emas|antam|logam mulia|gold|xau|bullion|buyback",
        "threshold": None,
    },
]

DEFAULT_HARDWARE_TARGETS: list[dict[str, Any]] = [
    {
        "id": "bom-am5-ddr5",
        "slot": "Platform / RAM",
        "baseline": "Ryzen 5 2600 + AM4 + 16GB DDR4",
        "target": "AM5 B650 + Ryzen 5 7600/9600X + 32GB DDR5-6000",
        "pattern": "ddr5|am5|ryzen|memory|dram",
        "max_price_hint": "~IDR 5.5M bundle target",
        "target_price_idr": 5500000,
        "sniper_query": "DDR5 32GB 6000",
        "must_match": "ddr5|b650|ryzen",
        "idr_band": (1800000, 12500000),
    },
    {
        "id": "bom-nvme-ssd",
        "slot": "Storage / NVMe",
        "baseline": "Fedora 65 GB Root + Legacy SATA/NVMe",
        "target": "1TB Gen4 TLC NVMe SSD (DRAM cache)",
        "pattern": "nvme|ssd|nand|storage",
        "max_price_hint": "~IDR 1.3M target",
        "target_price_idr": 1300000,
        "sniper_query": "NVMe 1TB",
        "must_match": "nvme|1tb|ssd",
        "idr_band": (850000, 6000000),
    },
    {
        "id": "bom-gpu-upgrade",
        "slot": "Desktop GPU",
        "baseline": "NVIDIA RTX 2060 6GB",
        "target": "RTX 5060 Ti 16GB / Radeon RX 9060 XT",
        "pattern": "rtx|5060|5070|radeon|rdna|9060|9070|gpu|6700",
        "max_price_hint": "< IDR 7.5M street price",
        "target_price_idr": 7500000,
        "sniper_query": "RTX 5060",
        "must_match": "rtx|5060|9060|radeon",
        "idr_band": (4200000, 15500000),
    },
    {
        "id": "bom-fedora-stack",
        "slot": "Linux Stack",
        "baseline": "Dell Latitude 7490 Fedora",
        "target": "Linux Kernel / Mesa / Wayland Stability",
        "pattern": "fedora|linux|mesa|kernel|wayland|driver",
        "max_price_hint": "Upstream stability gate",
        "target_price_idr": 0,
        "sniper_query": "",
        "idr_band": (0, 0),
    },
]

_BOM_META_BY_ID: dict[str, dict[str, Any]] = {item["id"]: item for item in DEFAULT_HARDWARE_TARGETS}
_IDR_PRICE_RE = re.compile(
    r"(?:Rp\.?|IDR)\s*([0-9]{1,3}(?:[.,][0-9]{3})+|[0-9]+(?:[.,][0-9]+)?\s*(?:juta|jt)|[0-9]{6,8})",
    re.IGNORECASE,
)


def _extract_sane_idr_prices(text: str, band: tuple[int, int]) -> list[int]:
    lo, hi = band
    if hi <= 0:
        return []
    plain = re.sub(r"<[^>]+>", " ", html_lib.unescape(text))
    plain = re.sub(r"\s+", " ", plain)
    found: list[int] = []
    for m in _IDR_PRICE_RE.finditer(plain):
        raw = m.group(1).lower().strip()
        if "juta" in raw or "jt" in raw:
            num_str = re.sub(r"[^0-9.,]", "", raw).replace(",", ".")
            try:
                val = int(float(num_str) * 1_000_000)
            except ValueError:
                continue
        else:
            digits = re.sub(r"[^0-9]", "", raw)
            if not digits:
                continue
            val = int(digits)
        if lo <= val <= hi:
            found.append(val)
    return found

_BULLISH_PRICE_RE = re.compile(r"\b(drop(?:ped|s)?|cut(?:s|ting)?|discount(?:s|ed)?|deal(?:s)?|cheaper|fall(?:s|ing)?|fell|ease(?:d|s)?|decline(?:d|s)?|decrease(?:d|s)?|turun|fix(?:ed|es)?|patch(?:ed|es)?|land(?:ed|s)?)\b", re.I)
_BEARISH_PRICE_RE = re.compile(r"\b(spike(?:d|s)?|hike(?:d|s)?|increase(?:d|s)?|rise(?:n|s)?|rose|naik|lonjak|shortage(?:s)?|delay(?:ed|s)?|cancel(?:ed|led|s)?|recall(?:ed|s)?|bug(?:s)?|tariff(?:s)?|more expensive|surge(?:d|s)?)\b", re.I)


def _detect_conflict_note(old_summary: str, new_summary: str, new_facts: list[dict[str, Any]]) -> str | None:
    new_blob = f"{new_summary} " + " ".join(str(f.get("fact", "")) for f in new_facts)
    old_bull = bool(_BULLISH_PRICE_RE.search(old_summary))
    old_bear = bool(_BEARISH_PRICE_RE.search(old_summary))
    new_bull = bool(_BULLISH_PRICE_RE.search(new_blob))
    new_bear = bool(_BEARISH_PRICE_RE.search(new_blob))
    if (old_bull and new_bear) or (old_bear and new_bull):
        return "Conflicting trajectory between prior summary and latest report (price/release reversal detected)"
    return None


def _suggest_causal_edge(category: str, title: str, summary: str) -> dict[str, Any]:
    blob = f"{title} {summary}".lower()
    if any(k in blob for k in ("ddr5", "nand", "ssd", "dram", "price")):
        return {
            "cause": _slugify(title)[:40],
            "relation": "impacts",
            "effect": "pc_upgrade_timing_am5_ssd",
            "confidence": 0.82,
        }
    if any(k in blob for k in ("radeon", "amd", "linux", "kernel", "mesa", "fedora", "nvidia", "rtx")):
        return {
            "cause": _slugify(title)[:40],
            "relation": "affects",
            "effect": "workstation_gpu_linux_stability",
            "confidence": 0.84,
        }
    if category == "campus" or any(k in blob for k in ("undira", "research", "security", "software")):
        return {
            "cause": _slugify(title)[:40],
            "relation": "supports",
            "effect": "undira_sem7_capstone_research",
            "confidence": 0.85,
        }
    if category == "weather_commute" or any(k in blob for k in ("rain", "bekasi", "cikarang")):
        return {
            "cause": "bekasi_cikarang_rain_spike",
            "relation": "delays",
            "effect": "commute_window_24km",
            "confidence": 0.86,
        }
    if category == "gaming":
        return {
            "cause": _slugify(title)[:40],
            "relation": "influences",
            "effect": "afterhours_gaming_session",
            "confidence": 0.78,
        }
    return {
        "cause": _slugify(title)[:40],
        "relation": "informs",
        "effect": f"friday_{category}_context",
        "confidence": 0.80,
    }

_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, application/xml, text/xml, */*",
}

_FORBIDDEN_PAYLOAD_RE = re.compile(
    r"(?:\brm\s+-rf\b|\bcurl\s+[^|]+\|\s*(?:sh|bash)\b|\bwget\s+[^|]+\|\s*(?:sh|bash)\b|\bsk-[A-Za-z0-9]{20,}\b|\bcall\s+bleu\s+boss\b|\byour\s+boss\b)",
    re.IGNORECASE,
)


def _now_wib() -> datetime:
    return datetime.now(WIB)


def _now_wib_str() -> str:
    return _now_wib().strftime("%Y-%m-%d %H:%M:%S WIB")


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return cleaned[:48] or "topic"


def _tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]{3,}", text.lower())
        if tok not in {"the", "and", "for", "with", "that", "this", "from", "into", "over", "yang", "dan", "untuk"}
    }


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _strip_html(raw: str, max_len: int = 400) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    txt = re.sub(r"\s+", " ", html_lib.unescape(txt)).strip()
    return _strip_emojis(txt)[:max_len]


def _url_domain(url: str) -> str:
    try:
        return urllib.parse.urlparse(url).netloc.lower().lstrip("www.")
    except ValueError:
        return "unknown"


def _compute_personal_relevance(category: str, text_blob: str) -> str:
    lower = text_blob.lower()
    notes: list[str] = []
    if any(k in lower for k in ("am4", "ddr4", "ddr5", "dram", "ram", "memory price")):
        notes.append("Direct impact on Bleu's AM4/DDR4 Ryzen 5 2600 PC vs AM5 upgrade timing")
    if any(k in lower for k in ("nvme", "ssd", "nand", "disk")):
        notes.append("Relevant to storage pricing and Fedora 65 GB SSD health")
    if any(k in lower for k in ("nvidia", "rtx", "geforce", "cuda", "dlss")):
        notes.append("Relevant to Bleu's RTX 2060 desktop GPU setup")
    if any(k in lower for k in ("amd", "radeon", "rdna", "linux", "mesa", "fedora", "kernel", "wayland", "hyprland")):
        notes.append("Impacts Fedora Linux workstation stack")
    if any(k in lower for k in ("deepseek", "llm", "agent", "mcp", "coding", "fastapi", "rag")):
        notes.append("Applicable to AOI engine & AI workflow")
    if any(k in lower for k in ("security", "research", "software", "mobile", "methodology")) or category == "campus":
        notes.append("Maps to UNDIRA Semester 7 topics (KSI, MetoPen, Capstone, Mobile)")
    if any(k in lower for k in ("dota", "deadlock", "steam", "epic")):
        notes.append("Matches Bleu's Dota 2 Turbo / Deadlock / IDR Deals radar")
    if any(k in lower for k in ("rain", "hujan", "bekasi", "cikarang", "cuaca")) or category == "weather_commute":
        notes.append("Impacts Pekayon <-> Cikarang 24.3 km commute window")
    if category == "indonesia_politics" or any(k in lower for k in ("dpr", "kabinet", "kpk", "ruu", "apbn", "politik")):
        notes.append("Indonesia political & public-policy briefing (multi-source)")
    if category == "crypto" or any(k in lower for k in ("bitcoin", "ethereum", "solana", "kripto", "indodax")):
        notes.append("Live crypto market & Indonesia IDR liquidity signal")
    if category == "gold_markets" or any(k in lower for k in ("emas", "antam", "logam mulia", "xau", "gold")):
        notes.append("Gold spot XAU/USD & Indonesia Emas Antam IDR hedge signal")
    return " | ".join(notes[:2]) if notes else f"Tracked under {category} watchlist"


def validate_candidate_extraction(node_dict: dict[str, Any], allowed_urls: set[str]) -> tuple[bool, str]:
    """Firewall against prompt injection, fabricated URLs, or thin low-info fragments."""
    title = _strip_emojis(str(node_dict.get("title") or "")).strip()
    summary = _strip_emojis(str(node_dict.get("summary") or "")).strip()
    source_url = str(node_dict.get("source_url") or "").strip()
    key_facts = node_dict.get("key_facts") or []

    if len(title) < 6 or len(summary) < 30:
        return False, "Rejected thin node (title or summary too brief)"
    if not isinstance(key_facts, list) or len(key_facts) < 1:
        return False, "Rejected node without structured key_facts"
    if not source_url or (allowed_urls and source_url not in allowed_urls):
        return False, "Rejected node with unverified or fabricated source_url"

    combined = f"{title} {summary} " + " ".join(str(x) for x in key_facts)
    if _FORBIDDEN_PAYLOAD_RE.search(combined):
        return False, "Blocked suspicious shell/secret/persona override content"

    return True, "ok"


def check_resource_guard(host_metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate local host disk/RAM/swap headroom before autonomous crawl writes."""
    host = host_metrics or collect_host_metrics()
    disk_free = float(host.get("disk_free_gb") or 0.0)
    disk_pct = float(host.get("disk_pct") or 0.0)
    mem_avail = float(host.get("mem_available_mb") or 0.0)
    swap_pct = float(host.get("swap_pct") or 0.0)

    reasons: list[str] = []
    level = "nominal"

    if (disk_free > 0 and disk_free < 1.5) or disk_pct >= 95.0 or (mem_avail > 0 and mem_avail < 180):
        level = "critical"
        reasons.append(
            f"Hard write-pause triggered (disk free {disk_free} GB / {disk_pct}%, RAM avail {int(mem_avail)} MB)"
        )
    elif (disk_free > 0 and disk_free < 4.0) or disk_pct >= 90.0 or swap_pct >= 96.0:
        level = "caution"
        if disk_pct >= 90.0 or (disk_free > 0 and disk_free < 4.0):
            reasons.append(f"Disk tight ({disk_free} GB free / {disk_pct}%)")
        if swap_pct >= 96.0:
            reasons.append(f"Swap high ({swap_pct}%) — keeping batches lean")

    return {
        "level": level,
        "allow_crawl": level != "critical",
        "allow_llm_heavy": level == "nominal",
        "reasons": reasons,
        "disk_free_gb": disk_free,
        "disk_pct": disk_pct,
        "mem_available_mb": int(mem_avail),
        "swap_pct": swap_pct,
        "checked_at": _now_wib_str(),
    }


