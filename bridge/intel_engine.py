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
        "url": "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json",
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


class IntelEngine:
    """Self-learning canonical knowledge graph, guarded crawler, episodic tracker & CLI monitor."""

    def __init__(self, workspace_dir: Path | str, auto_init: bool = True) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.mem_dir = self.workspace_dir / "memory"
        self.db_path = self.mem_dir / "intel_brain.db"
        self.snapshots_dir = self.mem_dir / "snapshots"
        self.lock_path = Path(f"/tmp/friday_intel_{hashlib.md5(str(self.workspace_dir).encode()).hexdigest()[:10]}.lock")
        self._thread_lock = threading.RLock()
        self._flock_depth = 0
        self._flock_fh: Any = None
        self._auto_enabled = False
        self._crawler_task: asyncio.Task[Any] | None = None
        self.live_progress: dict[str, Any] = {
            "state": "idle",
            "stage": "Standby",
            "active_cli": None,
            "active_feed": None,
            "percent": 0,
            "scanned": 0,
            "merged": 0,
            "created": 0,
            "rejected": 0,
            "started_at": None,
            "finished_at": None,
            "next_run_at": None,
            "last_summary": None,
            "last_error": None,
            "auto_scheduler": False,
        }
        self._schema_ready = False
        if auto_init:
            self._ensure_schema()

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        with self._thread_lock:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            if self._flock_depth == 0:
                fh = open(self.lock_path, "w", encoding="utf-8")
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                self._flock_fh = fh
            self._flock_depth += 1
            try:
                yield
            finally:
                self._flock_depth -= 1
                if self._flock_depth == 0 and self._flock_fh is not None:
                    try:
                        fcntl.flock(self._flock_fh.fileno(), fcntl.LOCK_UN)
                    finally:
                        self._flock_fh.close()
                        self._flock_fh = None

    def _raw_connect(self) -> sqlite3.Connection:
        self.mem_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=6.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _connect(self) -> sqlite3.Connection:
        if not self._schema_ready:
            self._ensure_schema()
        return self._raw_connect()

    def _ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._file_lock():
            if self._schema_ready:
                return
            conn = self._raw_connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS canonical_nodes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        topic_key TEXT NOT NULL UNIQUE,
                        category TEXT NOT NULL,
                        title TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        key_facts_json TEXT NOT NULL DEFAULT '[]',
                        metrics_json TEXT NOT NULL DEFAULT '{}',
                        sources_json TEXT NOT NULL DEFAULT '[]',
                        related_entities_json TEXT NOT NULL DEFAULT '[]',
                        personal_relevance TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'candidate',
                        confidence REAL NOT NULL DEFAULT 0.6,
                        corroboration_count INTEGER NOT NULL DEFAULT 1,
                        affinity_score REAL NOT NULL DEFAULT 0.0,
                        batch_id TEXT NOT NULL DEFAULT '',
                        first_seen TEXT NOT NULL,
                        last_updated TEXT NOT NULL,
                        ttl_expires_at TEXT,
                        created_ts REAL NOT NULL,
                        updated_ts REAL NOT NULL,
                        is_pinned INTEGER NOT NULL DEFAULT 0,
                        is_protected INTEGER NOT NULL DEFAULT 0,
                        protection_reason TEXT NOT NULL DEFAULT '',
                        lifecycle_class TEXT NOT NULL DEFAULT 'unclassified',
                        archived_at TEXT,
                        archived_from_status TEXT,
                        archived_from_confidence REAL
                    );
                    CREATE VIRTUAL TABLE IF NOT EXISTS canonical_nodes_fts USING fts5(
                        topic_key, category, title, summary, personal_relevance, key_facts_json
                    );
                    CREATE TABLE IF NOT EXISTS seen_articles (
                        url_hash TEXT PRIMARY KEY,
                        url TEXT NOT NULL,
                        feed_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        published_at TEXT,
                        crawled_at TEXT NOT NULL,
                        topic_key TEXT,
                        raw_summary TEXT NOT NULL DEFAULT '',
                        category TEXT NOT NULL DEFAULT '',
                        trust_score REAL,
                        content_hash TEXT NOT NULL DEFAULT '',
                        processing_status TEXT NOT NULL DEFAULT 'legacy_unknown',
                        processing_error TEXT NOT NULL DEFAULT '',
                        attempt_count INTEGER NOT NULL DEFAULT 0,
                        processing_started_at TEXT,
                        processing_started_ts REAL,
                        processed_at TEXT,
                        canonical_node_ids_json TEXT NOT NULL DEFAULT '[]',
                        canonical_operation TEXT,
                        processing_batch_id TEXT
                    );
                    CREATE TABLE IF NOT EXISTS feed_breakers (
                        feed_id TEXT PRIMARY KEY,
                        category TEXT NOT NULL,
                        label TEXT NOT NULL,
                        url TEXT NOT NULL,
                        trust_score REAL NOT NULL DEFAULT 0.8,
                        consecutive_failures INTEGER NOT NULL DEFAULT 0,
                        cooldown_until REAL NOT NULL DEFAULT 0,
                        last_status TEXT NOT NULL DEFAULT 'ready',
                        last_error TEXT,
                        last_ok_at TEXT,
                        items_total INTEGER NOT NULL DEFAULT 0,
                        etag TEXT,
                        last_modified TEXT
                    );
                    CREATE TABLE IF NOT EXISTS intel_batches (
                        batch_id TEXT PRIMARY KEY,
                        started_at TEXT NOT NULL,
                        finished_at TEXT,
                        categories_json TEXT NOT NULL DEFAULT '[]',
                        scanned_count INTEGER NOT NULL DEFAULT 0,
                        merged_count INTEGER NOT NULL DEFAULT 0,
                        created_count INTEGER NOT NULL DEFAULT 0,
                        rejected_count INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'running',
                        snapshot_path TEXT,
                        note TEXT,
                        acquired_count INTEGER,
                        processed_count INTEGER,
                        failed_count INTEGER,
                        pending_remaining INTEGER
                    );
                    CREATE TABLE IF NOT EXISTS episodes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp TEXT NOT NULL,
                        topic TEXT NOT NULL,
                        recommendation TEXT NOT NULL,
                        pre_state_json TEXT NOT NULL DEFAULT '{}',
                        post_state_json TEXT NOT NULL DEFAULT '{}',
                        outcome TEXT NOT NULL DEFAULT 'pending',
                        score_delta REAL NOT NULL DEFAULT 0.0
                    );
                    CREATE TABLE IF NOT EXISTS watchlists (
                        id TEXT PRIMARY KEY,
                        label TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        pattern TEXT NOT NULL,
                        threshold REAL,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        last_triggered TEXT,
                        trigger_count INTEGER NOT NULL DEFAULT 0,
                        last_hit_summary TEXT
                    );
                    CREATE TABLE IF NOT EXISTS cli_runs (
                        cli_name TEXT PRIMARY KEY,
                        last_run_at TEXT NOT NULL,
                        duration_ms INTEGER NOT NULL DEFAULT 0,
                        exit_code INTEGER NOT NULL DEFAULT 0,
                        summary TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'ok'
                    );
                    CREATE TABLE IF NOT EXISTS topic_affinity (
                        category TEXT PRIMARY KEY,
                        score REAL NOT NULL DEFAULT 0.0,
                        opens INTEGER NOT NULL DEFAULT 0,
                        verifies INTEGER NOT NULL DEFAULT 0,
                        dismisses INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS alerts_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        created_ts REAL NOT NULL,
                        watchlist_id TEXT NOT NULL,
                        severity TEXT NOT NULL DEFAULT 'info',
                        title TEXT NOT NULL,
                        message TEXT NOT NULL,
                        channel TEXT NOT NULL DEFAULT 'hud',
                        dispatched INTEGER NOT NULL DEFAULT 0,
                        acknowledged INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS hardware_targets (
                        id TEXT PRIMARY KEY,
                        slot TEXT NOT NULL,
                        baseline TEXT NOT NULL,
                        target TEXT NOT NULL,
                        pattern TEXT NOT NULL,
                        max_price_hint TEXT NOT NULL DEFAULT '',
                        verdict TEXT NOT NULL DEFAULT 'Monitor',
                        matched_node_id INTEGER,
                        matched_title TEXT,
                        matched_url TEXT,
                        matched_count INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT,
                        target_price_idr INTEGER,
                        last_price_idr INTEGER,
                        lowest_price_idr INTEGER,
                        seller_source TEXT,
                        price_history_json TEXT NOT NULL DEFAULT '[]'
                    );
                    CREATE TABLE IF NOT EXISTS digest_logs (
                        digest_date TEXT PRIMARY KEY,
                        generated_at TEXT NOT NULL,
                        summary_json TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS knowledge_usage_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        node_id INTEGER NOT NULL,
                        event_type TEXT NOT NULL,
                        source TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        created_ts REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS intel_retention_policies (
                        category TEXT PRIMARY KEY,
                        protected INTEGER NOT NULL DEFAULT 0,
                        lifecycle_class TEXT NOT NULL DEFAULT 'unclassified',
                        updated_at TEXT NOT NULL
                    );
                    """
                )
                migrations: dict[str, tuple[tuple[str, str], ...]] = {
                    "canonical_nodes": (
                        ("is_pinned", "ALTER TABLE canonical_nodes ADD COLUMN is_pinned INTEGER NOT NULL DEFAULT 0"),
                        ("is_protected", "ALTER TABLE canonical_nodes ADD COLUMN is_protected INTEGER NOT NULL DEFAULT 0"),
                        ("protection_reason", "ALTER TABLE canonical_nodes ADD COLUMN protection_reason TEXT NOT NULL DEFAULT ''"),
                        ("lifecycle_class", "ALTER TABLE canonical_nodes ADD COLUMN lifecycle_class TEXT NOT NULL DEFAULT 'unclassified'"),
                        ("archived_at", "ALTER TABLE canonical_nodes ADD COLUMN archived_at TEXT"),
                        ("archived_from_status", "ALTER TABLE canonical_nodes ADD COLUMN archived_from_status TEXT"),
                        ("archived_from_confidence", "ALTER TABLE canonical_nodes ADD COLUMN archived_from_confidence REAL"),
                    ),
                    "seen_articles": (
                        ("raw_summary", "ALTER TABLE seen_articles ADD COLUMN raw_summary TEXT NOT NULL DEFAULT ''"),
                        ("category", "ALTER TABLE seen_articles ADD COLUMN category TEXT NOT NULL DEFAULT ''"),
                        ("trust_score", "ALTER TABLE seen_articles ADD COLUMN trust_score REAL"),
                        ("content_hash", "ALTER TABLE seen_articles ADD COLUMN content_hash TEXT NOT NULL DEFAULT ''"),
                        ("processing_status", "ALTER TABLE seen_articles ADD COLUMN processing_status TEXT NOT NULL DEFAULT 'legacy_unknown'"),
                        ("processing_error", "ALTER TABLE seen_articles ADD COLUMN processing_error TEXT NOT NULL DEFAULT ''"),
                        ("attempt_count", "ALTER TABLE seen_articles ADD COLUMN attempt_count INTEGER NOT NULL DEFAULT 0"),
                        ("processing_started_at", "ALTER TABLE seen_articles ADD COLUMN processing_started_at TEXT"),
                        ("processing_started_ts", "ALTER TABLE seen_articles ADD COLUMN processing_started_ts REAL"),
                        ("processed_at", "ALTER TABLE seen_articles ADD COLUMN processed_at TEXT"),
                        ("canonical_node_ids_json", "ALTER TABLE seen_articles ADD COLUMN canonical_node_ids_json TEXT NOT NULL DEFAULT '[]'"),
                        ("canonical_operation", "ALTER TABLE seen_articles ADD COLUMN canonical_operation TEXT"),
                        ("processing_batch_id", "ALTER TABLE seen_articles ADD COLUMN processing_batch_id TEXT"),
                    ),
                    "intel_batches": (
                        ("acquired_count", "ALTER TABLE intel_batches ADD COLUMN acquired_count INTEGER"),
                        ("processed_count", "ALTER TABLE intel_batches ADD COLUMN processed_count INTEGER"),
                        ("failed_count", "ALTER TABLE intel_batches ADD COLUMN failed_count INTEGER"),
                        ("pending_remaining", "ALTER TABLE intel_batches ADD COLUMN pending_remaining INTEGER"),
                    ),
                }
                for table, columns in migrations.items():
                    present = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                    for name, ddl in columns:
                        if name not in present:
                            conn.execute(ddl)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_seen_articles_processing ON seen_articles(processing_status, crawled_at, url_hash)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_seen_articles_content_hash ON seen_articles(content_hash) WHERE content_hash != ''"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_knowledge_usage_node_time ON knowledge_usage_events(node_id, created_ts DESC)"
                )
                for ddl in (
                    "ALTER TABLE alerts_log ADD COLUMN acknowledged INTEGER NOT NULL DEFAULT 0",
                    "ALTER TABLE hardware_targets ADD COLUMN target_price_idr INTEGER",
                    "ALTER TABLE hardware_targets ADD COLUMN last_price_idr INTEGER",
                    "ALTER TABLE hardware_targets ADD COLUMN lowest_price_idr INTEGER",
                    "ALTER TABLE hardware_targets ADD COLUMN seller_source TEXT",
                    "ALTER TABLE hardware_targets ADD COLUMN price_history_json TEXT NOT NULL DEFAULT '[]'",
                ):
                    try:
                        conn.execute(ddl)
                    except sqlite3.OperationalError:
                        pass
                for feed in DEFAULT_FEEDS:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO feed_breakers (feed_id, category, label, url, trust_score)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (feed["feed_id"], feed["category"], feed["label"], feed["url"], feed["trust_score"]),
                    )
                for wl in DEFAULT_WATCHLISTS:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO watchlists (id, label, kind, pattern, threshold)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (wl["id"], wl["label"], wl["kind"], wl["pattern"], wl["threshold"]),
                    )
                for bom in DEFAULT_HARDWARE_TARGETS:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO hardware_targets (id, slot, baseline, target, pattern, max_price_hint, target_price_idr)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (bom["id"], bom["slot"], bom["baseline"], bom["target"], bom["pattern"], bom["max_price_hint"], bom["target_price_idr"]),
                    )
                    conn.execute(
                        "UPDATE hardware_targets SET target_price_idr = ? WHERE id = ? AND target_price_idr IS NULL",
                        (bom["target_price_idr"], bom["id"]),
                    )
                for cat in CATEGORIES:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO topic_affinity (category, score, updated_at)
                        VALUES (?, 0.0, ?)
                        """,
                        (cat, _now_wib_str()),
                    )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def create_snapshot(self) -> str | None:
        if not self.db_path.is_file():
            return None
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        stamp = _now_wib().strftime("%Y%m%d_%H%M%S")
        snap_path = self.snapshots_dir / f"intel_brain.{stamp}.bak"
        try:
            src = sqlite3.connect(self.db_path, timeout=5.0)
            dst = sqlite3.connect(snap_path)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            # Retain only last 7 snapshots so snapshots never bloat disk
            snaps = sorted(self.snapshots_dir.glob("intel_brain.*.bak"), reverse=True)
            for old in snaps[7:]:
                old.unlink(missing_ok=True)
            return str(snap_path)
        except (sqlite3.Error, OSError):
            return None

    def record_cli_run(
        self,
        cli_name: str,
        duration_ms: int,
        exit_code: int,
        summary: str,
    ) -> None:
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO cli_runs (cli_name, last_run_at, duration_ms, exit_code, summary, status)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(cli_name) DO UPDATE SET
                        last_run_at=excluded.last_run_at,
                        duration_ms=excluded.duration_ms,
                        exit_code=excluded.exit_code,
                        summary=excluded.summary,
                        status=excluded.status
                    """,
                    (
                        cli_name,
                        _now_wib_str(),
                        max(0, int(duration_ms)),
                        int(exit_code),
                        _strip_emojis(summary)[:220],
                        "ok" if exit_code == 0 else "error",
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def _row_to_node(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "topic_key": row["topic_key"],
            "category": row["category"],
            "title": row["title"],
            "summary": row["summary"],
            "key_facts": json.loads(row["key_facts_json"] or "[]"),
            "metrics": json.loads(row["metrics_json"] or "{}"),
            "sources": json.loads(row["sources_json"] or "[]"),
            "related_entities": json.loads(row["related_entities_json"] or "[]"),
            "personal_relevance": row["personal_relevance"],
            "status": row["status"],
            "confidence": round(float(row["confidence"]), 2),
            "corroboration_count": int(row["corroboration_count"]),
            "affinity_score": round(float(row["affinity_score"]), 2),
            "batch_id": row["batch_id"],
            "first_seen": row["first_seen"],
            "last_updated": row["last_updated"],
            "ttl_expires_at": row["ttl_expires_at"],
            "created_ts": float(row["created_ts"]),
            "updated_ts": float(row["updated_ts"]),
            "is_pinned": bool(row["is_pinned"]),
            "is_protected": bool(row["is_protected"]),
            "protection_reason": str(row["protection_reason"] or ""),
            "lifecycle_class": str(row["lifecycle_class"] or "unclassified"),
            "archived_at": row["archived_at"],
            "archived_from_status": row["archived_from_status"],
        }

    @staticmethod
    def _json_list(raw: Any) -> list[Any]:
        try:
            value = json.loads(str(raw or "[]"))
        except (TypeError, json.JSONDecodeError):
            return []
        return value if isinstance(value, list) else []

    @classmethod
    def _row_to_article(cls, row: sqlite3.Row, *, include_content: bool = False) -> dict[str, Any]:
        summary = str(row["raw_summary"] or "")
        return {
            "url_hash": str(row["url_hash"]),
            "url": str(row["url"]),
            "feed_id": str(row["feed_id"]),
            "title": str(row["title"]),
            "published_at": row["published_at"],
            "crawled_at": str(row["crawled_at"]),
            "category": str(row["category"] or ""),
            "trust_score": float(row["trust_score"]) if row["trust_score"] is not None else None,
            "processing_status": str(row["processing_status"] or "legacy_unknown"),
            "processing_error": str(row["processing_error"] or ""),
            "attempt_count": int(row["attempt_count"] or 0),
            "processed_at": row["processed_at"],
            "canonical_node_ids": cls._json_list(row["canonical_node_ids_json"]),
            "canonical_operation": row["canonical_operation"],
            "has_payload": bool(summary),
            "raw_summary_length": len(summary),
            "raw_summary": summary if include_content else "",
        }

    def acquire_articles(
        self,
        feed_id: str,
        articles: list[dict[str, Any]],
        *,
        force: bool = False,
    ) -> int:
        """Persist bounded source metadata before extraction; return new unique URL records."""
        if not articles:
            return 0
        inserted = 0
        with self._file_lock():
            conn = self._connect()
            try:
                for article in articles:
                    url = str(article.get("url") or "").strip()[:2048]
                    title = str(article.get("title") or "").strip()[:500]
                    if not url or urllib.parse.urlsplit(url).scheme.lower() not in {"http", "https"}:
                        continue
                    if not title:
                        title = url
                    summary = str(article.get("summary") or "").strip()[:ARTICLE_MAX_SUMMARY_CHARS]
                    category = str(article.get("category") or "")[:80]
                    try:
                        trust_score = float(article.get("trust_score")) if article.get("trust_score") is not None else None
                    except (TypeError, ValueError):
                        trust_score = None
                    published_at = str(article.get("published_at") or "")[:80] or None
                    url_hash = hashlib.sha256(url.encode("utf-8", errors="replace")).hexdigest()[:24]
                    normalized_payload = re.sub(r"\s+", " ", f"{title} {summary}").strip().lower()
                    content_hash = hashlib.sha256(normalized_payload.encode("utf-8", errors="replace")).hexdigest()
                    exists = conn.execute(
                        "SELECT processing_status FROM seen_articles WHERE url_hash = ?",
                        (url_hash,),
                    ).fetchone()
                    if exists:
                        if force:
                            conn.execute(
                                """
                                UPDATE seen_articles
                                SET url = ?, feed_id = ?, title = ?, published_at = ?, crawled_at = ?,
                                    raw_summary = ?, category = ?, trust_score = ?, content_hash = ?,
                                    processing_status = 'pending', processing_error = '', attempt_count = 0,
                                    processing_started_at = NULL, processing_started_ts = NULL,
                                    processing_batch_id = NULL, canonical_operation = NULL
                                WHERE url_hash = ?
                                """,
                                (
                                    url, feed_id, title, published_at, _now_wib_str(), summary,
                                    category, trust_score, content_hash, url_hash,
                                ),
                            )
                        elif str(exists["processing_status"] or "legacy_unknown") == "legacy_unknown" and summary:
                            # Reacquiring an old URL with feed payload repairs its unknown
                            # processing state without resetting already processed knowledge.
                            conn.execute(
                                """
                                UPDATE seen_articles
                                SET title = ?, published_at = COALESCE(published_at, ?),
                                    raw_summary = ?, category = ?, trust_score = ?, content_hash = ?,
                                    processing_status = 'pending', processing_error = '', attempt_count = 0,
                                    processing_started_at = NULL, processing_started_ts = NULL,
                                    processed_at = NULL, canonical_node_ids_json = '[]',
                                    canonical_operation = NULL, processing_batch_id = NULL
                                WHERE url_hash = ? AND processing_status = 'legacy_unknown'
                                """,
                                (title, published_at, summary, category, trust_score, content_hash, url_hash),
                            )
                        continue
                    conn.execute(
                        """
                        INSERT INTO seen_articles (
                            url_hash, url, feed_id, title, published_at, crawled_at, topic_key,
                            raw_summary, category, trust_score, content_hash, processing_status
                        ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, 'pending')
                        """,
                        (
                            url_hash, url, feed_id, title, published_at, _now_wib_str(), summary,
                            category, trust_score, content_hash,
                        ),
                    )
                    inserted += 1
                conn.commit()
            finally:
                conn.close()
        return inserted

    def claim_pending_articles(
        self,
        batch_id: str,
        *,
        limit: int = ARTICLE_PROCESS_BATCH_SIZE,
    ) -> list[dict[str, Any]]:
        """Lease a bounded set of pending records and recover abandoned leases."""
        bounded_limit = max(1, min(int(limit), ARTICLE_PROCESS_BATCH_SIZE))
        now_ts = time.time()
        now_str = _now_wib_str()
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE seen_articles
                    SET processing_status = CASE WHEN attempt_count >= ? THEN 'failed' ELSE 'pending' END,
                        processing_error = CASE WHEN attempt_count >= ? THEN 'Lease expired after final attempt' ELSE 'Recovered stale processing lease' END,
                        processing_started_at = NULL, processing_started_ts = NULL,
                        processing_batch_id = NULL
                    WHERE processing_status = 'processing'
                      AND COALESCE(processing_started_ts, 0) < ?
                    """,
                    (ARTICLE_MAX_ATTEMPTS, ARTICLE_MAX_ATTEMPTS, now_ts - ARTICLE_STALE_LEASE_SECONDS),
                )
                rows = conn.execute(
                    """
                    SELECT * FROM seen_articles
                    WHERE attempt_count < ? AND processing_status IN ('pending', 'failed')
                    ORDER BY crawled_at ASC, url_hash ASC
                    LIMIT ?
                    """,
                    (ARTICLE_MAX_ATTEMPTS, bounded_limit),
                ).fetchall()
                for row in rows:
                    conn.execute(
                        """
                        UPDATE seen_articles
                        SET processing_status = 'processing', processing_error = '',
                            attempt_count = attempt_count + 1, processing_started_at = ?,
                            processing_started_ts = ?, processing_batch_id = ?
                        WHERE url_hash = ? AND processing_status IN ('pending', 'failed')
                        """,
                        (now_str, now_ts, batch_id, row["url_hash"]),
                    )
                conn.commit()
                leased = conn.execute(
                    "SELECT * FROM seen_articles WHERE processing_batch_id = ? AND processing_status = 'processing' ORDER BY crawled_at ASC, url_hash ASC",
                    (batch_id,),
                ).fetchall()
                return [
                    {
                        "url_hash": str(row["url_hash"]),
                        "url": str(row["url"]),
                        "feed_id": str(row["feed_id"]),
                        "title": str(row["title"]),
                        "summary": str(row["raw_summary"] or ""),
                        "published_at": str(row["published_at"] or row["crawled_at"]),
                        "category": str(row["category"] or "ai_ml"),
                        "trust_score": float(row["trust_score"] or 0.78),
                    }
                    for row in leased
                ]
            finally:
                conn.close()

    def finish_article_processing(
        self,
        url_hash: str,
        *,
        status: str,
        batch_id: str,
        canonical_node_ids: list[int] | None = None,
        canonical_operation: str | None = None,
        topic_key: str | None = None,
        error: str | None = None,
    ) -> None:
        if status not in {"processed", "rejected", "failed"}:
            raise ValueError("Invalid final article processing status")
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE seen_articles
                    SET processing_status = ?, processing_error = ?, processed_at = ?,
                        processing_started_at = NULL, processing_started_ts = NULL,
                        processing_batch_id = ?, canonical_node_ids_json = ?, canonical_operation = ?,
                        topic_key = COALESCE(?, topic_key)
                    WHERE url_hash = ? AND processing_status = 'processing'
                      AND processing_batch_id = ?
                    """,
                    (
                        status, str(error or "")[:300], _now_wib_str() if status != "failed" else None,
                        batch_id, json.dumps(canonical_node_ids or []), canonical_operation, topic_key, url_hash, batch_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def article_backlog_count(self) -> int:
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total FROM seen_articles
                WHERE processing_status IN ('pending', 'processing')
                   OR (processing_status = 'failed' AND attempt_count < ?)
                """,
                (ARTICLE_MAX_ATTEMPTS,),
            ).fetchone()
            return int(row["total"] if row else 0)
        finally:
            conn.close()

    def reconcile_interrupted_batches(self, *, stale_after_seconds: int = 24 * 60 * 60) -> int:
        """Label old unfinished run records without deleting their source or node data."""
        bounded_age = max(60, min(int(stale_after_seconds), 30 * 24 * 60 * 60))
        now_str = _now_wib_str()
        cutoff_str = (_now_wib() - timedelta(seconds=bounded_age)).strftime("%Y-%m-%d %H:%M:%S WIB")
        note = "Marked interrupted after stale run; acquired records and per-item states remain available for recovery."
        with self._file_lock():
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE intel_batches
                    SET status = 'interrupted', finished_at = ?,
                        note = CASE WHEN COALESCE(note, '') = '' THEN ? ELSE note || ' · ' || ? END
                    WHERE status = 'running' AND started_at < ?
                    """,
                    (now_str, note, note, cutoff_str),
                )
                conn.commit()
                return int(cur.rowcount)
            finally:
                conn.close()

    def browse_articles(
        self,
        *,
        query: str | None = None,
        feed_id: str | None = None,
        category: str | None = None,
        status: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 50,
        after_url_hash: str | None = None,
        include_content: bool = False,
    ) -> dict[str, Any]:
        bounded_limit = max(1, min(int(limit), 100))
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            if status not in ARTICLE_PROCESSING_STATES:
                raise ValueError("Invalid article processing status")
            clauses.append("processing_status = ?")
            params.append(status)
        if feed_id:
            clauses.append("feed_id = ?")
            params.append(feed_id[:120])
        if category and category != "all":
            if category not in CATEGORIES:
                raise ValueError("Invalid intel category")
            clauses.append("category = ?")
            params.append(category)
        if query:
            like = f"%{query.strip().lower()[:200]}%"
            clauses.append("(LOWER(title) LIKE ? OR LOWER(url) LIKE ? OR LOWER(feed_id) LIKE ?)")
            params.extend((like, like, like))
        if since:
            clauses.append("substr(COALESCE(published_at, crawled_at), 1, 10) >= ?")
            params.append(since[:10])
        if until:
            clauses.append("substr(COALESCE(published_at, crawled_at), 1, 10) <= ?")
            params.append(until[:10])
        if after_url_hash:
            clauses.append("url_hash > ?")
            params.append(after_url_hash[:64])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM seen_articles {where} ORDER BY url_hash ASC LIMIT ?",
                [*params, bounded_limit + 1],
            ).fetchall()
            has_more = len(rows) > bounded_limit
            page_rows = rows[:bounded_limit]
            items = [self._row_to_article(row, include_content=include_content) for row in page_rows]
            return {
                "items": items,
                "limit": bounded_limit,
                "has_more": has_more,
                "next_cursor": items[-1]["url_hash"] if has_more and items else None,
            }
        finally:
            conn.close()

    def browse_nodes(
        self,
        *,
        query: str | None = None,
        category: str | None = None,
        status: str | None = None,
        source: str | None = None,
        lifecycle_class: str | None = None,
        since: str | None = None,
        until: str | None = None,
        include_archived: bool = False,
        include_expired: bool = False,
        limit: int = 50,
        after_id: int | None = None,
    ) -> dict[str, Any]:
        bounded_limit = max(1, min(int(limit), 100))
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            if status not in {"candidate", "verified", "contested", "archived", "quarantined"}:
                raise ValueError("Invalid canonical node status")
            clauses.append("status = ?")
            params.append(status)
        elif not include_archived:
            clauses.append("status != 'archived'")
        if category and category != "all":
            if category not in CATEGORIES:
                raise ValueError("Invalid intel category")
            clauses.append("category = ?")
            params.append(category)
        if lifecycle_class:
            if lifecycle_class not in LIFECYCLE_CLASSES:
                raise ValueError("Invalid lifecycle class")
            clauses.append("lifecycle_class = ?")
            params.append(lifecycle_class)
        if not include_expired:
            clauses.append(_freshness_clause("canonical_nodes"))
            params.append(_now_wib_str())
        if query:
            like = f"%{query.strip().lower()[:200]}%"
            clauses.append("(LOWER(title) LIKE ? OR LOWER(summary) LIKE ? OR LOWER(topic_key) LIKE ?)")
            params.extend((like, like, like))
        if source:
            clauses.append("LOWER(sources_json) LIKE ?")
            params.append(f"%{source.strip().lower()[:160]}%")
        if since:
            clauses.append("substr(first_seen, 1, 10) >= ?")
            params.append(since[:10])
        if until:
            clauses.append("substr(first_seen, 1, 10) <= ?")
            params.append(until[:10])
        if after_id is not None:
            clauses.append("id > ?")
            params.append(max(0, int(after_id)))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM canonical_nodes {where} ORDER BY id ASC LIMIT ?",
                [*params, bounded_limit + 1],
            ).fetchall()
            has_more = len(rows) > bounded_limit
            items = [self._row_to_node(row) for row in rows[:bounded_limit]]
            return {
                "items": items,
                "limit": bounded_limit,
                "has_more": has_more,
                "next_cursor": items[-1]["id"] if has_more and items else None,
            }
        finally:
            conn.close()

    def get_node(self, node_id: int, *, include_archived: bool = False) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (int(node_id),)).fetchone()
            if not row or (not include_archived and row["status"] == "archived"):
                return None
            return self._row_to_node(row)
        finally:
            conn.close()

    def list_nodes(
        self,
        category: str | None = None,
        status: str | None = None,
        query: str | None = None,
        limit: int | None = None,
        include_stale: bool = False,
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        now_wib = _now_wib_str()
        stale_clause = "" if include_stale else f" AND {_freshness_clause('canonical_nodes')}"
        stale_cn_clause = "" if include_stale else f" AND {_freshness_clause('cn')}"
        try:
            q_clean = (query or "").strip()
            limit_sql = " LIMIT ?" if limit is not None else ""
            if q_clean:
                tokens = re.findall(r"[A-Za-z0-9_]+", q_clean)
                fts_q = " ".join(f'"{t}"*' for t in tokens)
                if fts_q:
                    try:
                        fts_params: list[Any] = [fts_q]
                        if not include_stale:
                            fts_params.append(now_wib)
                        if limit is not None:
                            fts_params.append(limit)
                        rows = conn.execute(
                            f"""
                            SELECT cn.* FROM canonical_nodes cn
                            JOIN canonical_nodes_fts fts ON cn.id = fts.rowid
                            WHERE canonical_nodes_fts MATCH ?
                              AND cn.status != 'archived'{stale_cn_clause}
                            ORDER BY cn.confidence DESC, cn.updated_ts DESC{limit_sql}
                            """,
                            fts_params,
                        ).fetchall()
                        if rows:
                            return [self._row_to_node(r) for r in rows]
                    except sqlite3.Error:
                        pass

            clauses = ["status != 'archived'"]
            params: list[Any] = []
            if not include_stale:
                clauses.append(_freshness_clause("canonical_nodes"))
                params.append(now_wib)
            if category and category != "all":
                clauses.append("category = ?")
                params.append(category)
            if status and status != "all":
                clauses.append("status = ?")
                params.append(status)
            if q_clean:
                like = f"%{q_clean.lower()}%"
                clauses.append("(LOWER(title) LIKE ? OR LOWER(summary) LIKE ? OR LOWER(topic_key) LIKE ?)")
                params.extend([like, like, like])
            if limit is not None:
                params.append(limit)
            sql = f"SELECT * FROM canonical_nodes WHERE {' AND '.join(clauses)} ORDER BY updated_ts DESC, confidence DESC{limit_sql}"
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_node(r) for r in rows]
        finally:
            conn.close()

    def _sync_fts_row(self, conn: sqlite3.Connection, node_id: int) -> None:
        row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (node_id,)).fetchone()
        if not row:
            return
        conn.execute("DELETE FROM canonical_nodes_fts WHERE rowid = ?", (node_id,))
        conn.execute(
            """
            INSERT INTO canonical_nodes_fts (rowid, topic_key, category, title, summary, personal_relevance, key_facts_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                node_id,
                row["topic_key"],
                row["category"],
                row["title"],
                row["summary"],
                row["personal_relevance"],
                row["key_facts_json"],
            ),
        )

    def upsert_canonical_node(
        self,
        *,
        topic_key: str,
        category: str,
        title: str,
        summary: str,
        key_facts: list[dict[str, Any]],
        source: dict[str, Any],
        metrics: dict[str, Any] | None = None,
        related_entities: list[str] | None = None,
        batch_id: str = "manual",
        ttl_days: int | None = None,
        base_confidence: float = 0.72,
    ) -> tuple[str, dict[str, Any]]:
        """Merge-first canonical upsert: finds matching topic/URL/entity across categories before creating a new node."""
        clean_cat = category if category in CATEGORIES else "ai_ml"
        effective_ttl = ttl_days if ttl_days is not None else CATEGORY_TTL_DAYS.get(clean_cat, 21)
        now_dt = _now_wib()
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S WIB")
        now_ts = time.time()
        ttl_str = (now_dt + timedelta(days=effective_ttl)).strftime("%Y-%m-%d %H:%M:%S WIB")

        safe_title = _sanitize_external_text(_strip_emojis(title), max_len=240)
        safe_summary = _sanitize_external_text(_strip_emojis(summary), max_len=900)
        safe_facts = [
            {
                **f,
                "fact": _sanitize_external_text(str(f.get("fact") or ""), max_len=280),
            }
            for f in key_facts
            if isinstance(f, dict) and str(f.get("fact") or "").strip()
        ]
        norm_key = f"{clean_cat}:{_slugify(topic_key or safe_title)}"
        rel_note = _compute_personal_relevance(clean_cat, f"{safe_title} {safe_summary}")
        incoming_tokens = _tokenize(f"{safe_title} {safe_summary}")
        canon_url = _canonicalize_url(str(source.get("url") or ""))
        content_hash = hashlib.sha256(
            f"{safe_title.lower()}|{safe_summary.lower()}".encode("utf-8", errors="ignore")
        ).hexdigest()[:20]

        with self._file_lock():
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT * FROM canonical_nodes WHERE topic_key = ? AND status != 'archived'",
                    (norm_key,),
                ).fetchone()

                if existing is None:
                    # Cross-category URL, content-hash, and semantic Jaccard merge check
                    candidates = conn.execute(
                        "SELECT * FROM canonical_nodes WHERE status != 'archived' ORDER BY updated_ts DESC LIMIT 80"
                    ).fetchall()
                    best_score = 0.0
                    for cand in candidates:
                        cand_sources = json.loads(cand["sources_json"] or "[]")
                        if canon_url and any(
                            _canonicalize_url(str(s.get("url") or "")) == canon_url
                            for s in cand_sources
                        ):
                            existing = cand
                            break
                        cand_metrics = json.loads(cand["metrics_json"] or "{}")
                        if content_hash and cand_metrics.get("content_hash") == content_hash:
                            existing = cand
                            break
                        threshold = 0.42 if cand["category"] == clean_cat else 0.58
                        score = _jaccard(incoming_tokens, _tokenize(f"{cand['title']} {cand['summary']}"))
                        if score > best_score and score >= threshold:
                            best_score = score
                            existing = cand

                if existing is not None:
                    old_facts: list[dict[str, Any]] = json.loads(existing["key_facts_json"] or "[]")
                    seen_fact_texts = {re.sub(r"\W+", "", str(f.get("fact", "")).lower()) for f in old_facts}
                    for nf in safe_facts:
                        ft_norm = re.sub(r"\W+", "", str(nf.get("fact", "")).lower())
                        if ft_norm and ft_norm not in seen_fact_texts:
                            old_facts.append(nf)
                            seen_fact_texts.add(ft_norm)

                    old_sources: list[dict[str, Any]] = json.loads(existing["sources_json"] or "[]")
                    seen_canon_urls = {_canonicalize_url(str(s.get("url") or "")) for s in old_sources}
                    new_domains = {_url_domain(str(s.get("url") or "")) for s in old_sources}
                    if canon_url and canon_url not in seen_canon_urls:
                        old_sources.append({**source, "url": canon_url})
                        new_domains.add(_url_domain(canon_url))

                    old_metrics: dict[str, Any] = json.loads(existing["metrics_json"] or "{}")
                    if metrics:
                        old_metrics.update({k: v for k, v in metrics.items() if v is not None})
                    old_metrics.setdefault("content_hash", content_hash)
                    if clean_cat != existing["category"]:
                        sec = list(old_metrics.get("secondary_categories") or [])
                        if clean_cat not in sec:
                            sec.append(clean_cat)
                        old_metrics["secondary_categories"] = sec[:6]
                    conflict = _detect_conflict_note(str(existing["summary"] or ""), safe_summary, safe_facts)
                    if conflict:
                        old_metrics["conflict_note"] = conflict
                        old_metrics["previous_summary"] = str(existing["summary"] or "")[:200]
                    if "suggested_edge" not in old_metrics:
                        old_metrics["suggested_edge"] = _suggest_causal_edge(clean_cat, safe_title, safe_summary)

                    old_rels: list[str] = list(
                        dict.fromkeys([*json.loads(existing["related_entities_json"] or "[]"), *(related_entities or [])])
                    )

                    corrob = max(int(existing["corroboration_count"]), len(new_domains))
                    trust = float(source.get("trust_score") or 0.75)
                    next_conf = min(0.98, max(float(existing["confidence"]), round(0.58 + 0.12 * corrob + 0.15 * trust, 2)))
                    next_status = existing["status"]
                    if conflict and next_status != "archived":
                        next_status = "contested"
                    elif next_status == "candidate" and (corrob >= 2 or trust >= 0.90):
                        next_status = "verified"

                    merged_summary = safe_summary if len(safe_summary) > len(existing["summary"]) else existing["summary"]
                    conn.execute(
                        """
                        UPDATE canonical_nodes
                        SET summary = ?, key_facts_json = ?, metrics_json = ?, sources_json = ?,
                            related_entities_json = ?, personal_relevance = ?, status = ?,
                            confidence = ?, corroboration_count = ?, last_updated = ?,
                            ttl_expires_at = ?, updated_ts = ?
                        WHERE id = ?
                        """,
                        (
                            merged_summary,
                            json.dumps(old_facts, ensure_ascii=False),
                            json.dumps(old_metrics, ensure_ascii=False),
                            json.dumps(old_sources, ensure_ascii=False),
                            json.dumps(old_rels, ensure_ascii=False),
                            rel_note or existing["personal_relevance"],
                            next_status,
                            next_conf,
                            corrob,
                            now_str,
                            ttl_str,
                            now_ts,
                            existing["id"],
                        ),
                    )
                    self._sync_fts_row(conn, int(existing["id"]))
                    conn.commit()
                    updated_row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (existing["id"],)).fetchone()
                    return "merged", self._row_to_node(updated_row)

                trust = float(source.get("trust_score") or 0.75)
                init_status = "verified" if trust >= 0.90 else "candidate"
                init_conf = min(0.95, round(max(base_confidence, 0.52 + 0.35 * trust), 2))
                init_metrics = dict(metrics or {})
                init_metrics.setdefault("content_hash", content_hash)
                if "suggested_edge" not in init_metrics:
                    init_metrics["suggested_edge"] = _suggest_causal_edge(clean_cat, safe_title, safe_summary)
                clean_source = {**source, "url": canon_url or str(source.get("url") or "")}
                cur = conn.execute(
                    """
                    INSERT INTO canonical_nodes (
                        topic_key, category, title, summary, key_facts_json, metrics_json,
                        sources_json, related_entities_json, personal_relevance, status,
                        confidence, corroboration_count, batch_id, first_seen, last_updated,
                        ttl_expires_at, created_ts, updated_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        norm_key,
                        clean_cat,
                        safe_title,
                        safe_summary,
                        json.dumps(safe_facts[:12], ensure_ascii=False),
                        json.dumps(init_metrics, ensure_ascii=False),
                        json.dumps([clean_source], ensure_ascii=False),
                        json.dumps((related_entities or [])[:10], ensure_ascii=False),
                        rel_note,
                        init_status,
                        init_conf,
                        1,
                        batch_id,
                        now_str,
                        now_str,
                        ttl_str,
                        now_ts,
                        now_ts,
                    ),
                )
                nid = int(cur.lastrowid)
                self._sync_fts_row(conn, nid)
                conn.commit()
                created_row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (nid,)).fetchone()
                return "created", self._row_to_node(created_row)
            finally:
                conn.close()

    def set_node_status(self, node_id: int, status: str) -> dict[str, Any] | None:
        if status not in {"candidate", "verified", "contested", "archived"}:
            raise ValueError("Invalid node status")
        if status == "archived":
            return self.archive_node(node_id)
        with self._file_lock():
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (node_id,)).fetchone()
                if not row:
                    return None
                cat = str(row["category"])
                now_str = _now_wib_str()
                archive_clear = ", archived_at = NULL, archived_from_status = NULL, archived_from_confidence = NULL" if row["status"] == "archived" else ""
                if status == "verified":
                    conn.execute(
                        f"UPDATE canonical_nodes SET status = ?, confidence = MIN(0.99, confidence + 0.1), last_updated = ?, updated_ts = ?{archive_clear} WHERE id = ?",
                        (status, now_str, time.time(), node_id),
                    )
                    conn.execute(
                        "UPDATE topic_affinity SET score = MIN(1.0, score + 0.15), verifies = verifies + 1, updated_at = ? WHERE category = ?",
                        (now_str, cat),
                    )
                elif status == "contested":
                    conn.execute(
                        f"UPDATE canonical_nodes SET status = ?, confidence = MAX(0.15, confidence - 0.25), last_updated = ?, updated_ts = ?{archive_clear} WHERE id = ?",
                        (status, now_str, time.time(), node_id),
                    )
                    conn.execute(
                        "UPDATE topic_affinity SET score = MAX(-1.0, score - 0.15), dismisses = dismisses + 1, updated_at = ? WHERE category = ?",
                        (now_str, cat),
                    )
                else:
                    conn.execute(
                        f"UPDATE canonical_nodes SET status = ?, last_updated = ?, updated_ts = ?{archive_clear} WHERE id = ?",
                        (status, now_str, time.time(), node_id),
                    )
                conn.commit()
                updated = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (node_id,)).fetchone()
                return self._row_to_node(updated) if updated else None
            finally:
                conn.close()

    def archive_node(self, node_id: int) -> dict[str, Any] | None:
        """Reversibly archive a node without lowering confidence or removing provenance/index data."""
        with self._file_lock():
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (int(node_id),)).fetchone()
                if not row:
                    return None
                if row["status"] != "archived":
                    now_str = _now_wib_str()
                    conn.execute(
                        """
                        UPDATE canonical_nodes
                        SET archived_from_status = status, archived_from_confidence = confidence,
                            status = 'archived', archived_at = ?, last_updated = ?, updated_ts = ?
                        WHERE id = ?
                        """,
                        (now_str, now_str, time.time(), int(node_id)),
                    )
                    conn.commit()
                updated = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (int(node_id),)).fetchone()
                return self._row_to_node(updated) if updated else None
            finally:
                conn.close()

    def restore_archived_node(self, node_id: int) -> dict[str, Any] | None:
        with self._file_lock():
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (int(node_id),)).fetchone()
                if not row:
                    return None
                if row["status"] == "archived":
                    previous = str(row["archived_from_status"] or "candidate")
                    if previous not in {"candidate", "verified", "contested"}:
                        previous = "candidate"
                    restored_confidence = (
                        float(row["archived_from_confidence"])
                        if row["archived_from_confidence"] is not None
                        else float(row["confidence"])
                    )
                    now_str = _now_wib_str()
                    conn.execute(
                        """
                        UPDATE canonical_nodes
                        SET status = ?, confidence = ?, archived_at = NULL,
                            archived_from_status = NULL, archived_from_confidence = NULL,
                            last_updated = ?, updated_ts = ?
                        WHERE id = ?
                        """,
                        (previous, restored_confidence, now_str, time.time(), int(node_id)),
                    )
                    conn.commit()
                updated = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (int(node_id),)).fetchone()
                return self._row_to_node(updated) if updated else None
            finally:
                conn.close()

    def set_node_pin(self, node_id: int, pinned: bool) -> dict[str, Any] | None:
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE canonical_nodes SET is_pinned = ?, updated_ts = ? WHERE id = ?",
                    (1 if pinned else 0, time.time(), int(node_id)),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (int(node_id),)).fetchone()
                return self._row_to_node(row) if row else None
            finally:
                conn.close()

    def set_node_protection(
        self,
        node_id: int,
        protected: bool,
        reason: str = "",
    ) -> dict[str, Any] | None:
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE canonical_nodes SET is_protected = ?, protection_reason = ?, updated_ts = ? WHERE id = ?",
                    (1 if protected else 0, str(reason or "")[:160] if protected else "", time.time(), int(node_id)),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (int(node_id),)).fetchone()
                return self._row_to_node(row) if row else None
            finally:
                conn.close()

    def set_node_lifecycle_class(self, node_id: int, lifecycle_class: str) -> dict[str, Any] | None:
        if lifecycle_class not in LIFECYCLE_CLASSES:
            raise ValueError("Invalid lifecycle class")
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE canonical_nodes SET lifecycle_class = ?, updated_ts = ? WHERE id = ?",
                    (lifecycle_class, time.time(), int(node_id)),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (int(node_id),)).fetchone()
                return self._row_to_node(row) if row else None
            finally:
                conn.close()

    def get_retention_policies(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT category, protected, lifecycle_class, updated_at FROM intel_retention_policies").fetchall()
            stored = {str(row["category"]): dict(row) for row in rows}
            return [
                {
                    "category": category,
                    "protected": bool(stored.get(category, {}).get("protected", 0)),
                    "lifecycle_class": str(stored.get(category, {}).get("lifecycle_class") or "unclassified"),
                    "updated_at": stored.get(category, {}).get("updated_at"),
                }
                for category in CATEGORIES
            ]
        finally:
            conn.close()

    def set_category_protection(self, category: str, protected: bool) -> dict[str, Any]:
        if category not in CATEGORIES:
            raise ValueError("Invalid intel category")
        now_str = _now_wib_str()
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO intel_retention_policies (category, protected, lifecycle_class, updated_at)
                    VALUES (?, ?, 'unclassified', ?)
                    ON CONFLICT(category) DO UPDATE SET protected = excluded.protected, updated_at = excluded.updated_at
                    """,
                    (category, 1 if protected else 0, now_str),
                )
                conn.commit()
            finally:
                conn.close()
        return next(item for item in self.get_retention_policies() if item["category"] == category)

    def set_category_lifecycle_class(self, category: str, lifecycle_class: str) -> dict[str, Any]:
        if category not in CATEGORIES:
            raise ValueError("Invalid intel category")
        if lifecycle_class not in LIFECYCLE_CLASSES:
            raise ValueError("Invalid lifecycle class")
        now_str = _now_wib_str()
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO intel_retention_policies (category, protected, lifecycle_class, updated_at)
                    VALUES (?, 0, ?, ?)
                    ON CONFLICT(category) DO UPDATE SET lifecycle_class = excluded.lifecycle_class, updated_at = excluded.updated_at
                    """,
                    (category, lifecycle_class, now_str),
                )
                conn.commit()
            finally:
                conn.close()
        return next(item for item in self.get_retention_policies() if item["category"] == category)

    def rollback_batch(self, batch_id: str | None = None) -> dict[str, Any]:
        with self._file_lock():
            conn = self._connect()
            try:
                if not batch_id:
                    last_row = conn.execute(
                        "SELECT batch_id FROM intel_batches WHERE status = 'completed' ORDER BY rowid DESC LIMIT 1"
                    ).fetchone()
                    if not last_row:
                        return {"ok": False, "removed": 0, "error": "No completed batch to roll back"}
                    batch_id = str(last_row["batch_id"])

                rows = conn.execute("SELECT id FROM canonical_nodes WHERE batch_id = ?", (batch_id,)).fetchall()
                removed = len(rows)
                for r in rows:
                    conn.execute("DELETE FROM canonical_nodes_fts WHERE rowid = ?", (r["id"],))
                conn.execute("DELETE FROM canonical_nodes WHERE batch_id = ?", (batch_id,))
                conn.execute("UPDATE intel_batches SET status = 'rolled_back' WHERE batch_id = ?", (batch_id,))
                conn.commit()
                return {"ok": True, "batch_id": batch_id, "removed": removed}
            finally:
                conn.close()

    def review_retention_candidates(self, *, limit: int = 50) -> dict[str, Any]:
        """Return expired knowledge for review; this method never changes node state."""
        bounded_limit = max(1, min(int(limit), 100))
        now_str = _now_wib_str()
        conn = self._connect()
        try:
            total_row = conn.execute(
                """
                SELECT COUNT(*) AS total FROM canonical_nodes
                WHERE status != 'archived' AND ttl_expires_at IS NOT NULL
                  AND ttl_expires_at != '' AND ttl_expires_at < ?
                """,
                (now_str,),
            ).fetchone()
            rows = conn.execute(
                """
                SELECT cn.*,
                       COALESCE(rp.protected, 0) AS category_protected,
                       COALESCE(NULLIF(cn.lifecycle_class, 'unclassified'), NULLIF(rp.lifecycle_class, 'unclassified'), 'unclassified') AS effective_lifecycle_class
                FROM canonical_nodes cn
                LEFT JOIN intel_retention_policies rp ON rp.category = cn.category
                WHERE cn.status != 'archived' AND cn.ttl_expires_at IS NOT NULL
                  AND cn.ttl_expires_at != '' AND cn.ttl_expires_at < ?
                ORDER BY cn.is_pinned DESC, cn.is_protected DESC, category_protected DESC, cn.ttl_expires_at ASC, cn.id ASC
                LIMIT ?
                """,
                (now_str, bounded_limit),
            ).fetchall()
            candidates = []
            for row in rows:
                node = self._row_to_node(row)
                can_recommend_archive = (
                    not node["is_pinned"]
                    and not node["is_protected"]
                    and not bool(row["category_protected"])
                    and str(row["effective_lifecycle_class"]) == "temporary_intel"
                )
                if node["is_pinned"]:
                    reason = "Pinned knowledge is protected from automatic lifecycle actions."
                elif node["is_protected"]:
                    reason = node["protection_reason"] or "Protected knowledge requires explicit review."
                elif bool(row["category_protected"]):
                    reason = "This knowledge category is protected from automatic lifecycle actions."
                elif str(row["effective_lifecycle_class"]) == "unclassified":
                    reason = "Lifecycle class is unclassified; review before archiving."
                elif str(row["effective_lifecycle_class"]) != "temporary_intel":
                    reason = "TTL affects current freshness, but this lifecycle class remains available for historical retrieval."
                else:
                    reason = "Temporary intelligence has expired; archive is a reversible review option."
                candidates.append(
                    {
                        "id": node["id"],
                        "title": node["title"],
                        "category": node["category"],
                        "status": node["status"],
                        "lifecycle_class": str(row["effective_lifecycle_class"]),
                        "category_protected": bool(row["category_protected"]),
                        "ttl_expires_at": node["ttl_expires_at"],
                        "is_pinned": node["is_pinned"],
                        "is_protected": node["is_protected"],
                        "archive_recommended": can_recommend_archive,
                        "requires_review": True,
                        "permanent_deletion_eligible": False,
                        "reason": reason,
                    }
                )
            return {
                "count": int(total_row["total"] if total_row else 0),
                "items": candidates,
                "limit": bounded_limit,
                "has_more": int(total_row["total"] if total_row else 0) > len(candidates),
                "checked_at": now_str,
                "dry_run": True,
            }
        finally:
            conn.close()

    def _vector_sync_ledger_snapshot(self) -> dict[str, Any]:
        path = self.mem_dir / "vector_sync.db"
        if not path.is_file():
            return {"known": False, "document_count": None, "by_kind": {}, "reason": "No local vector-sync ledger file."}
        wal_path = Path(f"{path}-wal")
        if wal_path.is_file() and wal_path.stat().st_size > 0:
            return {
                "known": False,
                "document_count": None,
                "by_kind": {},
                "reason": "Vector-sync WAL has newer state; read-only snapshot count would be incomplete.",
            }
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True, timeout=2.0)
            try:
                rows = conn.execute(
                    "SELECT kind, COUNT(*) FROM vector_sync_state GROUP BY kind ORDER BY kind"
                ).fetchall()
                by_kind = {str(kind): int(count) for kind, count in rows}
                return {
                    "known": True,
                    "document_count": sum(by_kind.values()),
                    "by_kind": by_kind,
                    "reason": "Counts are from the checkpointed local sync ledger, not proof of Qdrant points.",
                }
            finally:
                conn.close()
        except (sqlite3.Error, OSError):
            return {"known": False, "document_count": None, "by_kind": {}, "reason": "Local vector-sync ledger is unreadable."}

    def get_knowledge_statistics(self) -> dict[str, Any]:
        """Return exact local table counts and explicit unknowns without loading node collections."""
        checked_at = _now_wib_str()
        conn = self._connect()
        try:
            feed_count = int(conn.execute("SELECT COUNT(*) FROM feed_breakers").fetchone()[0])
            feed_status = {
                str(row["last_status"] or "unknown"): int(row["count"])
                for row in conn.execute(
                    "SELECT last_status, COUNT(*) AS count FROM feed_breakers GROUP BY last_status"
                ).fetchall()
            }
            article_row = conn.execute(
                """
                SELECT COUNT(*) AS total,
                       COUNT(DISTINCT url) AS unique_urls,
                       SUM(CASE WHEN raw_summary != '' THEN 1 ELSE 0 END) AS payload_available,
                       SUM(CASE WHEN content_hash != '' THEN 1 ELSE 0 END) AS hashable_payloads,
                       SUM(CASE WHEN topic_key IS NOT NULL AND topic_key != '' THEN 1 ELSE 0 END) AS linked_records
                FROM seen_articles
                """
            ).fetchone()
            article_status = {
                str(row["processing_status"] or "legacy_unknown"): int(row["count"])
                for row in conn.execute(
                    "SELECT processing_status, COUNT(*) AS count FROM seen_articles GROUP BY processing_status"
                ).fetchall()
            }
            duplicate_content = conn.execute(
                """
                SELECT COALESCE(SUM(n - 1), 0) FROM (
                    SELECT COUNT(*) AS n FROM seen_articles
                    WHERE content_hash != '' GROUP BY content_hash HAVING COUNT(*) > 1
                )
                """
            ).fetchone()[0]
            durable_classes_sql = ", ".join(
                f"'{item}'" for item in NON_EXPIRING_LIFECYCLE_CLASSES
            )
            canonical_row = conn.execute(
                f"""
                SELECT COUNT(*) AS total,
                       SUM(CASE WHEN status != 'archived' AND {_freshness_clause('canonical_nodes')} THEN 1 ELSE 0 END) AS active,
                       SUM(CASE WHEN status != 'archived'
                            AND {_effective_lifecycle_sql('canonical_nodes')} NOT IN ({durable_classes_sql})
                            AND ttl_expires_at IS NOT NULL AND ttl_expires_at != '' AND ttl_expires_at < ? THEN 1 ELSE 0 END) AS stale,
                       SUM(CASE WHEN status = 'archived' THEN 1 ELSE 0 END) AS archived,
                       SUM(CASE WHEN is_pinned = 1 THEN 1 ELSE 0 END) AS pinned,
                       SUM(CASE WHEN is_protected = 1 THEN 1 ELSE 0 END) AS protected
                FROM canonical_nodes
                """,
                (checked_at, checked_at),
            ).fetchone()
            by_status = {
                str(row["status"]): int(row["count"])
                for row in conn.execute(
                    "SELECT status, COUNT(*) AS count FROM canonical_nodes GROUP BY status"
                ).fetchall()
            }
            by_category: dict[str, dict[str, int]] = {}
            for row in conn.execute(
                "SELECT category, status, COUNT(*) AS count FROM canonical_nodes GROUP BY category, status"
            ).fetchall():
                bucket = by_category.setdefault(str(row["category"]), {"total": 0})
                bucket[str(row["status"])] = int(row["count"])
                bucket["total"] += int(row["count"])
            indexed = int(
                conn.execute(
                    "SELECT COUNT(*) FROM canonical_nodes cn JOIN canonical_nodes_fts fts ON fts.rowid = cn.id"
                ).fetchone()[0]
            )
            source_references = 0
            fact_entries = 0
            related_entity_entries = 0
            for row in conn.execute(
                "SELECT key_facts_json, sources_json, related_entities_json FROM canonical_nodes"
            ):
                source_references += len(self._json_list(row["sources_json"]))
                fact_entries += len(self._json_list(row["key_facts_json"]))
                related_entity_entries += len(self._json_list(row["related_entities_json"]))
            usage_events = int(conn.execute("SELECT COUNT(*) FROM knowledge_usage_events").fetchone()[0])
            batch_totals = conn.execute(
                """
                SELECT COUNT(*) AS batches,
                       COALESCE(SUM(scanned_count), 0) AS scanned,
                       COALESCE(SUM(created_count), 0) AS created,
                       COALESCE(SUM(merged_count), 0) AS merged,
                       COALESCE(SUM(rejected_count), 0) AS rejected
                FROM intel_batches WHERE acquired_count IS NULL
                """
            ).fetchone()
        finally:
            conn.close()

        def file_size(path: Path) -> int:
            try:
                return int(path.stat().st_size) if path.is_file() else 0
            except OSError:
                return 0

        snapshot_bytes = 0
        try:
            snapshot_bytes = sum(file_size(path) for path in self.snapshots_dir.glob("intel_brain.*.bak"))
        except OSError:
            pass
        article_total = int(article_row["total"] or 0)
        unique_urls = int(article_row["unique_urls"] or 0)
        canonical_total = int(canonical_row["total"] or 0)
        vector_ledger = self._vector_sync_ledger_snapshot()
        retention = self.review_retention_candidates(limit=1)
        retention_policies = self.get_retention_policies()
        protected_categories = [item["category"] for item in retention_policies if item["protected"]]
        return {
            "checked_at": checked_at,
            "feeds": {
                "configured_count": feed_count,
                "active_count": None,
                "active_count_reason": "The feed schema has no enabled/disabled field.",
                "last_ok_count": feed_status.get("ok", 0),
                "last_ready_count": feed_status.get("ready", 0),
                "last_cooldown_count": feed_status.get("cooldown", 0),
                "last_status_counts": feed_status,
            },
            "articles": {
                "total_url_records": article_total,
                "unique_url_records": unique_urls,
                "duplicate_url_records": max(0, article_total - unique_urls),
                "payload_available": int(article_row["payload_available"] or 0),
                "hashable_payloads": int(article_row["hashable_payloads"] or 0),
                "exact_duplicate_content_surplus_records": int(duplicate_content or 0),
                "processing_status": article_status,
                "pending": article_status.get("pending", 0),
                "processing": article_status.get("processing", 0),
                "processed": article_status.get("processed", 0),
                "failed": article_status.get("failed", 0),
                "rejected": article_status.get("rejected", 0),
                "legacy_unknown": article_status.get("legacy_unknown", 0),
                "linked_records": int(article_row["linked_records"] or 0),
                "queue_remaining": self.article_backlog_count(),
                "item_level_coverage_available": False if article_status.get("legacy_unknown", 0) else True,
            },
            "canonical": {
                "total": canonical_total,
                "active": int(canonical_row["active"] or 0),
                "stale": int(canonical_row["stale"] or 0),
                "archived": int(canonical_row["archived"] or 0),
                "quarantined": by_status.get("quarantined", 0),
                "pinned": int(canonical_row["pinned"] or 0),
                "protected": int(canonical_row["protected"] or 0),
                "by_status": by_status,
                "by_category": by_category,
                "stored_source_references": source_references,
                "key_fact_entries": fact_entries,
                "related_entity_mentions": related_entity_entries,
                "relationship_count": None,
                "deleted_record_count": None,
                "deletion_tracking_available": False,
            },
            "fts_index": {
                "indexed_nodes": indexed,
                "pending_nodes": max(0, canonical_total - indexed),
                "coverage_percent": round(100.0 * indexed / canonical_total, 2) if canonical_total else None,
            },
            "vector_index": {
                "sync_ledger_known": vector_ledger["known"],
                "sync_ledger_document_count": vector_ledger["document_count"],
                "sync_ledger_by_kind": vector_ledger["by_kind"],
                "qdrant_reachable": None,
                "qdrant_points_count": None,
                "coverage_percent": None,
                "reason": vector_ledger["reason"],
            },
            "usage": {
                "observed_event_count": usage_events,
                "event_meaning": "Recorded retrieval events only; context inclusion and application are not inferred.",
            },
            "retention": {
                "expired_review_candidate_count": retention["count"],
                "automatic_archive_enabled": False,
                "permanent_deletion_eligible_count": 0,
                "protected_categories": protected_categories,
            },
            "historical_batch_counters": {
                "batch_count": int(batch_totals["batches"] or 0),
                "scanned": int(batch_totals["scanned"] or 0),
                "created": int(batch_totals["created"] or 0),
                "merged": int(batch_totals["merged"] or 0),
                "rejected": int(batch_totals["rejected"] or 0),
                "reconcilable_to_article_rows": False,
            },
            "storage": {
                "database_bytes": file_size(self.db_path),
                "wal_bytes": file_size(Path(f"{self.db_path}-wal")),
                "shm_bytes": file_size(Path(f"{self.db_path}-shm")),
                "snapshot_bytes": snapshot_bytes,
            },
        }

    def get_knowledge_coverage(self) -> dict[str, Any]:
        stats = self.get_knowledge_statistics()
        return {
            "checked_at": stats["checked_at"],
            "canonical_total": stats["canonical"]["total"],
            "fts_indexed_nodes": stats["fts_index"]["indexed_nodes"],
            "fts_missing_nodes": stats["fts_index"]["pending_nodes"],
            "fts_coverage_percent": stats["fts_index"]["coverage_percent"],
            "vector_sync_ledger_known": stats["vector_index"]["sync_ledger_known"],
            "vector_sync_ledger_by_kind": stats["vector_index"]["sync_ledger_by_kind"],
            "qdrant_reachable": None,
            "qdrant_points_count": None,
            "vector_index_coverage_percent": None,
            "retrieval_coverage_percent": None,
            "retrieval_coverage_reason": "Corpus-wide retrieval coverage has not been measured; top-N retrieval is not a coverage audit.",
        }

    def record_knowledge_usage(
        self,
        node_ids: list[int],
        *,
        event_type: str = "retrieved",
        source: str = "friday_tool",
    ) -> None:
        if event_type not in {"retrieved", "context_included", "cited", "applied", "helpful_feedback"}:
            raise ValueError("Invalid observed knowledge usage event")
        ids = list(dict.fromkeys(int(value) for value in node_ids if int(value) > 0))[:100]
        if not ids:
            return
        now_ts = time.time()
        now_str = _now_wib_str()
        with self._file_lock():
            conn = self._connect()
            try:
                conn.executemany(
                    "INSERT INTO knowledge_usage_events (node_id, event_type, source, created_at, created_ts) VALUES (?, ?, ?, ?, ?)",
                    [(node_id, event_type, str(source)[:80], now_str, now_ts) for node_id in ids],
                )
                conn.execute("DELETE FROM knowledge_usage_events WHERE created_ts < ?", (now_ts - 90 * 86400,))
                conn.execute(
                    "DELETE FROM knowledge_usage_events WHERE id NOT IN (SELECT id FROM knowledge_usage_events ORDER BY id DESC LIMIT 10000)"
                )
                conn.commit()
            finally:
                conn.close()

    def get_knowledge_usage(self, *, days: int = 30) -> dict[str, Any]:
        bounded_days = max(1, min(int(days), 90))
        cutoff = time.time() - bounded_days * 86400
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT event_type, COUNT(*) AS count, COUNT(DISTINCT node_id) AS nodes, MAX(created_at) AS last_event FROM knowledge_usage_events WHERE created_ts >= ? GROUP BY event_type ORDER BY event_type",
                (cutoff,),
            ).fetchall()
            total = int(
                conn.execute("SELECT COUNT(*) FROM knowledge_usage_events WHERE created_ts >= ?", (cutoff,)).fetchone()[0]
            )
            return {
                "days": bounded_days,
                "observed_events": total,
                "by_event_type": {
                    str(row["event_type"]): {
                        "count": int(row["count"]),
                        "distinct_nodes": int(row["nodes"]),
                        "last_event_at": row["last_event"],
                    }
                    for row in rows
                },
                "event_meaning": "Retrieved is the only event automatically recorded by tools; it does not mean cited or applied.",
                "checked_at": _now_wib_str(),
            }
        finally:
            conn.close()

    def aggregate_intel_by_topic(self, *, category: str | None = None) -> dict[str, Any]:
        if category and category != "all" and category not in CATEGORIES:
            raise ValueError("Invalid intel category")
        conn = self._connect()
        try:
            params: list[Any] = []
            where = "WHERE status != 'archived'"
            if category and category != "all":
                where += " AND category = ?"
                params.append(category)
            rows = conn.execute(
                f"SELECT category, status, COUNT(*) AS count FROM canonical_nodes {where} GROUP BY category, status ORDER BY category, status",
                params,
            ).fetchall()
            groups: dict[str, dict[str, int]] = {}
            for row in rows:
                bucket = groups.setdefault(str(row["category"]), {"total": 0})
                bucket[str(row["status"])] = int(row["count"])
                bucket["total"] += int(row["count"])
            return {"groups": groups, "total": sum(group["total"] for group in groups.values()), "checked_at": _now_wib_str()}
        finally:
            conn.close()

    def get_intel_timeline(
        self,
        *,
        bucket: str = "month",
        since: str | None = None,
        until: str | None = None,
    ) -> dict[str, Any]:
        if bucket not in {"day", "week", "month"}:
            raise ValueError("Timeline bucket must be day, week, or month")
        bucket_sql = {
            "day": "substr(first_seen, 1, 10)",
            "week": "strftime('%Y-%W', substr(first_seen, 1, 10))",
            "month": "substr(first_seen, 1, 7)",
        }[bucket]
        clauses: list[str] = []
        params: list[Any] = []
        if since:
            clauses.append("substr(first_seen, 1, 10) >= ?")
            params.append(since[:10])
        if until:
            clauses.append("substr(first_seen, 1, 10) <= ?")
            params.append(until[:10])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT {bucket_sql} AS period, COUNT(*) AS total, SUM(CASE WHEN status = 'archived' THEN 1 ELSE 0 END) AS archived FROM canonical_nodes {where} GROUP BY period ORDER BY period",
                params,
            ).fetchall()
            return {
                "bucket": bucket,
                "periods": [
                    {"period": str(row["period"] or "unknown"), "total": int(row["total"]), "archived": int(row["archived"] or 0)}
                    for row in rows
                ],
                "checked_at": _now_wib_str(),
            }
        finally:
            conn.close()

    def summarize_intel_collection(
        self,
        *,
        category: str | None = None,
        query: str | None = None,
        since: str | None = None,
        until: str | None = None,
        include_archived: bool = False,
        limit: int = 12,
    ) -> dict[str, Any]:
        bounded_limit = max(1, min(int(limit), 20))
        page = self.browse_nodes(
            category=category,
            query=query,
            since=since,
            until=until,
            include_archived=include_archived,
            include_expired=True,
            limit=bounded_limit,
        )
        conn = self._connect()
        try:
            clauses: list[str] = []
            params: list[Any] = []
            if not include_archived:
                clauses.append("status != 'archived'")
            if category and category != "all":
                if category not in CATEGORIES:
                    raise ValueError("Invalid intel category")
                clauses.append("category = ?")
                params.append(category)
            if query:
                like = f"%{query.strip().lower()[:200]}%"
                clauses.append("(LOWER(title) LIKE ? OR LOWER(summary) LIKE ? OR LOWER(topic_key) LIKE ?)")
                params.extend((like, like, like))
            if since:
                clauses.append("substr(first_seen, 1, 10) >= ?")
                params.append(since[:10])
            if until:
                clauses.append("substr(first_seen, 1, 10) <= ?")
                params.append(until[:10])
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            total = int(conn.execute(f"SELECT COUNT(*) FROM canonical_nodes {where}", params).fetchone()[0])
            category_counts = {
                str(row["category"]): int(row["count"])
                for row in conn.execute(
                    f"SELECT category, COUNT(*) AS count FROM canonical_nodes {where} GROUP BY category ORDER BY count DESC, category",
                    params,
                ).fetchall()
            }
        finally:
            conn.close()
        return {
            "matching_canonical_nodes": total,
            "category_counts_cover_full_match": category_counts,
            "sample_count": len(page["items"]),
            "sample_limit": bounded_limit,
            "sample_is_complete": total <= bounded_limit,
            "sample_nodes": [
                {"id": n["id"], "category": n["category"], "title": n["title"], "summary": n["summary"], "status": n["status"], "sources": n["sources"][:3]}
                for n in page["items"]
            ],
            "checked_at": _now_wib_str(),
        }

    def get_knowledge_dependencies(self, node_id: int) -> dict[str, Any] | None:
        node = self.get_node(node_id, include_archived=True)
        if not node:
            return None
        ledger = self._vector_sync_ledger_snapshot()
        vector_doc_key = f"intel_node:{int(node_id)}"
        vector_known = bool(ledger["known"])
        has_vector_record = vector_doc_key in self._vector_ledger_keys() if vector_known else None
        return {
            "node_id": node["id"],
            "status": node["status"],
            "source_references": node["sources"],
            "source_reference_count": len(node["sources"]),
            "key_fact_entries": len(node["key_facts"]),
            "related_entity_mentions": node["related_entities"],
            "vector_sync_ledger_known": vector_known,
            "vector_sync_record_present": has_vector_record,
            "other_graph_dependencies": None,
            "dependency_coverage_reason": "Canonical graph relationships are not stored as node-level foreign keys in this schema.",
        }

    def _vector_ledger_keys(self) -> set[str]:
        path = self.mem_dir / "vector_sync.db"
        wal_path = Path(f"{path}-wal")
        if not path.is_file() or (wal_path.is_file() and wal_path.stat().st_size > 0):
            return set()
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True, timeout=2.0)
            try:
                return {str(row[0]) for row in conn.execute("SELECT doc_key FROM vector_sync_state WHERE kind = 'intel_node'")}
            finally:
                conn.close()
        except sqlite3.Error:
            return set()

    def maintain_database(self) -> dict[str, Any]:
        """Run an integrity check and report archive candidates without mutating knowledge."""
        with self._file_lock():
            conn = self._connect()
            try:
                integrity = conn.execute("PRAGMA integrity_check;").fetchone()[0]
                size_kb = round(self.db_path.stat().st_size / 1024, 1) if self.db_path.is_file() else 0.0
            finally:
                conn.close()
        candidates = self.review_retention_candidates(limit=100)
        return {
            "ok": integrity == "ok",
            "dry_run": True,
            "integrity": integrity,
            "archived_stale": 0,
            "retention_candidates": candidates,
            "db_size_kb": size_kb,
            "snapshot": None,
            "checked_at": _now_wib_str(),
        }

    def add_watchlist(self, label: str, kind: str, pattern: str, threshold: float | None = None) -> dict[str, Any]:
        wl_id = f"watch-{_slugify(label)}-{uuid.uuid4().hex[:5]}"
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO watchlists (id, label, kind, pattern, threshold, enabled)
                    VALUES (?, ?, ?, ?, ?, 1)
                    """,
                    (wl_id, _strip_emojis(label), kind, pattern, threshold),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM watchlists WHERE id = ?", (wl_id,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def toggle_watchlist(self, wl_id: str, enabled: bool) -> dict[str, Any] | None:
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute("UPDATE watchlists SET enabled = ? WHERE id = ?", (1 if enabled else 0, wl_id))
                conn.commit()
                row = conn.execute("SELECT * FROM watchlists WHERE id = ?", (wl_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def record_episode(
        self,
        topic: str,
        recommendation: str,
        pre_state: dict[str, Any] | None = None,
        outcome: str = "pending",
        post_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        score = 0.1 if outcome == "worked" else (-0.15 if outcome == "failed" else 0.0)
        with self._file_lock():
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO episodes (timestamp, topic, recommendation, pre_state_json, post_state_json, outcome, score_delta)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _now_wib_str(),
                        _strip_emojis(topic),
                        _strip_emojis(recommendation),
                        json.dumps(pre_state or {}),
                        json.dumps(post_state or {}),
                        outcome,
                        score,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM episodes WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def _evaluate_watchlists(self, new_nodes: list[dict[str, Any]], host_metrics: dict[str, Any]) -> list[dict[str, Any]]:
        hits: list[dict[str, Any]] = []
        now_str = _now_wib_str()
        with self._file_lock():
            conn = self._connect()
            try:
                wls = conn.execute("SELECT * FROM watchlists WHERE enabled = 1").fetchall()
                for wl in wls:
                    kind = wl["kind"]
                    pat = str(wl["pattern"] or "")
                    thresh = wl["threshold"]
                    hit_msg: str | None = None
                    if kind == "topic":
                        rx = re.compile(pat, re.IGNORECASE)
                        matched = [n for n in new_nodes if rx.search(f"{n['title']} {n['summary']}")]
                        if matched:
                            hit_msg = f"Matched {len(matched)} node(s): {matched[0]['title']}"
                    elif kind == "disk_gb" and thresh is not None:
                        free_gb = float(host_metrics.get("disk_free_gb") or 99.0)
                        if free_gb < float(thresh):
                            hit_msg = f"Fedora root free space at {free_gb} GB (< {thresh} GB)"
                    elif kind == "ram_pct" and thresh is not None:
                        mem_pct = float(host_metrics.get("mem_pct") or 0.0)
                        if mem_pct > float(thresh):
                            hit_msg = f"Memory usage at {mem_pct}% (> {thresh}%)"

                    if hit_msg:
                        conn.execute(
                            "UPDATE watchlists SET last_triggered = ?, trigger_count = trigger_count + 1, last_hit_summary = ? WHERE id = ?",
                            (now_str, hit_msg, wl["id"]),
                        )
                        sev = "critical" if kind in {"disk_gb", "ram_pct"} else "info"
                        # 4h cooldown per watchlist_id before logging/dispatching another alert
                        recent = conn.execute(
                            "SELECT created_ts FROM alerts_log WHERE watchlist_id = ? ORDER BY id DESC LIMIT 1",
                            (wl["id"],),
                        ).fetchone()
                        now_ts = time.time()
                        should_alert = recent is None or (now_ts - float(recent["created_ts"])) > 14400
                        dispatched = 0
                        channel = "hud"
                        if should_alert:
                            dispatched, channel = self._try_dispatch_alert(str(wl["label"]), hit_msg, sev)
                            conn.execute(
                                """
                                INSERT INTO alerts_log (created_at, created_ts, watchlist_id, severity, title, message, channel, dispatched)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (now_str, now_ts, wl["id"], sev, str(wl["label"]), hit_msg, channel, dispatched),
                            )
                        hits.append(
                            {
                                "id": wl["id"],
                                "label": wl["label"],
                                "summary": hit_msg,
                                "severity": sev,
                                "channel": channel,
                                "dispatched": bool(dispatched),
                            }
                        )
                conn.commit()
            finally:
                conn.close()
        return hits

    def _try_dispatch_alert(self, title: str, message: str, severity: str) -> tuple[int, str]:
        """Best-effort Telegram / OpenClaw CLI alert push without blocking or failing tests."""
        if _is_test_or_disabled():
            return 0, "hud"
        tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        text = f"[FRIDAY INTEL // {severity.upper()}] {title}\n{message}"
        if tg_token and tg_chat:
            try:
                httpx.post(
                    f"https://api.telegram.org/bot{tg_token}/sendMessage",
                    json={"chat_id": tg_chat, "text": text},
                    timeout=3.0,
                )
                return 1, "telegram"
            except Exception:
                pass
        return 0, "hud"

    def refresh_hardware_targets(self) -> list[dict[str, Any]]:
        """Evaluate crawled silicon/infra nodes against Bleu's upgrade BOM targets."""
        now_str = _now_wib_str()
        nodes = self.list_nodes(limit=80)
        with self._file_lock():
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM hardware_targets ORDER BY id").fetchall()
                for row in rows:
                    rx = re.compile(str(row["pattern"]), re.IGNORECASE)
                    matches = [
                        n
                        for n in nodes
                        if n["category"] in {"silicon", "infra_security", "ai_ml", "indonesia_tech"}
                        and rx.search(f"{n['title']} {n['summary']}")
                    ]
                    verdict = "Monitor"
                    last_price = row["last_price_idr"]
                    target_price = row["target_price_idr"]
                    if target_price and last_price and int(last_price) <= int(target_price):
                        verdict = "Target Price Hit"
                    top_node = matches[0] if matches else None
                    if verdict != "Target Price Hit" and matches:
                        blob = " ".join(f"{m['title']} {m['summary']}" for m in matches[:4])
                        has_bull = bool(_BULLISH_PRICE_RE.search(blob))
                        has_bear = bool(_BEARISH_PRICE_RE.search(blob))
                        if has_bull and not has_bear:
                            verdict = "Favorable / Buy Window"
                        elif has_bear and not has_bull:
                            verdict = "Hold / Watch Supply"
                        elif any(m["status"] == "verified" for m in matches):
                            verdict = "Active Signal"
                    top_src = (top_node.get("sources") or [{}])[0] if top_node else {}
                    conn.execute(
                        """
                        UPDATE hardware_targets
                        SET verdict = ?, matched_node_id = ?, matched_title = ?, matched_url = ?,
                            matched_count = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            verdict,
                            top_node["id"] if top_node else None,
                            top_node["title"] if top_node else row["matched_title"],
                            top_src.get("url") or row["matched_url"],
                            len(matches),
                            now_str,
                            row["id"],
                        ),
                    )
                conn.commit()
                return [dict(r) for r in conn.execute("SELECT * FROM hardware_targets ORDER BY id").fetchall()]
            finally:
                conn.close()

    def update_hardware_target_budget(self, bom_id: str, target_price_idr: int) -> dict[str, Any] | None:
        with self._file_lock():
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE hardware_targets SET target_price_idr = ?, max_price_hint = ? WHERE id = ?",
                    (target_price_idr, f"Target IDR {target_price_idr:,}".replace(",", "."), bom_id),
                )
                conn.commit()
                if cur.rowcount == 0:
                    return None
            finally:
                conn.close()
        rows = self.refresh_hardware_targets()
        return next((r for r in rows if r["id"] == bom_id), None)

    async def sniper_refresh_hardware_targets(self) -> list[dict[str, Any]]:
        """Probe Indonesian retail / marketplace IDR prices for BOM components and trigger drop alerts."""
        rows = self.refresh_hardware_targets()
        if _is_test_or_disabled():
            return rows

        now_str = _now_wib_str()
        today = _now_wib().strftime("%Y-%m-%d")

        async def _probe_one(client: httpx.AsyncClient, row: dict[str, Any]) -> dict[str, Any] | None:
            meta = _BOM_META_BY_ID.get(str(row["id"]), {})
            query = str(meta.get("sniper_query") or "").strip()
            band = meta.get("idr_band") or (0, 0)
            if not query or band[1] <= 0:
                return None

            candidates: list[tuple[int, str, str, str]] = []
            # 1. NanoKomputer Jakarta Shopify Predictive Search JSON (real-time structured IDR catalog)
            try:
                r_nk = await client.get(
                    "https://nanokomputer.com/search/suggest.json",
                    params={
                        "q": query,
                        "resources[type]": "product",
                        "resources[limit]": 6,
                    },
                )
                if r_nk.status_code == 200:
                    prods = (
                        (r_nk.json().get("resources") or {})
                        .get("results", {})
                        .get("products")
                        or []
                    )
                    must_re = re.compile(str(meta.get("must_match") or query.split()[0]), re.I)
                    exclude_re = re.compile(r"\b(home office|pc rakitan|prebuilt|laptop|notebook|sodimm)\b", re.I)
                    for prod in prods:
                        if not isinstance(prod, dict):
                            continue
                        p_title = str(prod.get("title") or "").strip()
                        if not p_title or not must_re.search(p_title) or exclude_re.search(p_title):
                            continue
                        try:
                            p_val = int(float(str(prod.get("price") or "0")))
                        except ValueError:
                            continue
                        if band[0] <= p_val <= band[1]:
                            p_rel = str(prod.get("url") or "")
                            p_url = p_rel if p_rel.startswith("http") else f"https://nanokomputer.com{p_rel}"
                            candidates.append((p_val, "NanoKomputer JKT", p_url, p_title))
            except (httpx.RequestError, ValueError):
                pass

            # 2. Google News / Indonesian retail RSS fallback
            if not candidates:
                try:
                    rss_q = urllib.parse.quote_plus(f"{query} harga Rp Indonesia")
                    r_rss = await client.get(f"https://news.google.com/rss/search?q={rss_q}&hl=id&gl=ID&ceid=ID:id")
                    if r_rss.status_code == 200:
                        items = _parse_rss_items(r_rss.text, "Indonesia Retail Radar", "silicon")
                        for it in items[:5]:
                            prices = _extract_sane_idr_prices(f"{it['title']} {it['summary']}", band)
                            if prices:
                                candidates.append((min(prices), "ID Retail News", it["url"], it["title"]))
                                break
                except (httpx.RequestError, ValueError):
                    pass

            if not candidates:
                return None
            best_price, seller, src_url, title = min(candidates, key=lambda x: x[0])
            return {
                "id": row["id"],
                "price_idr": best_price,
                "seller": seller,
                "url": src_url,
                "title": f"{seller} IDR {best_price:,}".replace(",", ".") + f" — {title[:70]}",
            }

        async with httpx.AsyncClient(
            timeout=6.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0.0.0 Safari/537.36"},
        ) as client:
            probes = await asyncio.gather(*[_probe_one(client, r) for r in rows], return_exceptions=True)

        with self._file_lock():
            conn = self._connect()
            try:
                for p in probes:
                    if not isinstance(p, dict):
                        continue
                    row = conn.execute("SELECT * FROM hardware_targets WHERE id = ?", (p["id"],)).fetchone()
                    if not row:
                        continue
                    price = int(p["price_idr"])
                    prev_low = row["lowest_price_idr"]
                    lowest = min(price, int(prev_low)) if prev_low else price
                    try:
                        hist = json.loads(str(row["price_history_json"] or "[]"))
                    except json.JSONDecodeError:
                        hist = []
                    if not isinstance(hist, list):
                        hist = []
                    hist.append({"date": today, "price_idr": price, "seller": p["seller"]})
                    hist = hist[-14:]

                    target_budget = int(row["target_price_idr"] or 0)
                    verdict = "Target Price Hit" if (target_budget > 0 and price <= target_budget) else str(row["verdict"] or "Monitor")
                    conn.execute(
                        """
                        UPDATE hardware_targets
                        SET last_price_idr = ?, lowest_price_idr = ?, seller_source = ?,
                            matched_title = ?, matched_url = ?, price_history_json = ?,
                            verdict = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            price,
                            lowest,
                            p["seller"],
                            p["title"],
                            p["url"],
                            json.dumps(hist),
                            verdict,
                            now_str,
                            p["id"],
                        ),
                    )
                    if verdict == "Target Price Hit":
                        msg = f"{row['slot']} hit Rp {price:,}".replace(",", ".") + f" on {p['seller']} (<= target Rp {target_budget:,})".replace(",", ".")
                        recent = conn.execute(
                            "SELECT created_ts FROM alerts_log WHERE watchlist_id = ? ORDER BY id DESC LIMIT 1",
                            (f"bom:{p['id']}",),
                        ).fetchone()
                        if recent is None or (time.time() - float(recent["created_ts"])) > 14400:
                            dispatched, channel = self._try_dispatch_alert(f"BOM Sniper: {row['slot']}", msg, "warning")
                            conn.execute(
                                """
                                INSERT INTO alerts_log (created_at, created_ts, watchlist_id, severity, title, message, channel, dispatched)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (now_str, time.time(), f"bom:{p['id']}", "warning", f"BOM Target Hit: {row['slot']}", msg, channel, dispatched),
                            )
                conn.commit()
                return [dict(r) for r in conn.execute("SELECT * FROM hardware_targets ORDER BY id").fetchall()]
            finally:
                conn.close()

    def ack_alert(self, alert_id: int | None = None) -> int:
        self._ensure_schema()
        with self._file_lock():
            conn = self._connect()
            try:
                if alert_id is None:
                    cur = conn.execute("UPDATE alerts_log SET acknowledged = 1 WHERE acknowledged = 0")
                else:
                    cur = conn.execute("UPDATE alerts_log SET acknowledged = 1 WHERE id = ?", (alert_id,))
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                conn.close()

    def generate_morning_brief(
        self,
        campus_data: dict[str, Any] | None = None,
        force: bool = False,
        notify: bool = False,
    ) -> dict[str, Any]:
        """Generate & cache today's 06:30 WIB Proactive Morning Brief (weather + kuliah + intel + BOM + alerts)."""
        today_wib = _now_wib().strftime("%Y-%m-%d")
        brief_key = f"morning:{today_wib}"
        now_str = _now_wib_str()

        if not force:
            with self._file_lock():
                conn = self._connect()
                try:
                    cached = conn.execute(
                        "SELECT summary_json FROM digest_logs WHERE digest_date = ?",
                        (brief_key,),
                    ).fetchone()
                    if cached:
                        return json.loads(cached["summary_json"])
                finally:
                    conn.close()

        nodes = self.list_nodes(limit=60)
        weather_all = [n for n in nodes if n["category"] == "weather_commute"]
        weather_nodes = sorted(
            weather_all,
            key=lambda n: 0
            if any(k in f"{n['title']} {n['summary']}".lower() for k in ("pekayon", "bekasi", "cikarang", "undira", "jabodetabek"))
            else 1,
        )[:2]
        top_intel = [n for n in nodes if n["category"] != "weather_commute"][:4]
        guard = check_resource_guard()

        weather_line = (
            f"{weather_nodes[0]['title']} — {weather_nodes[0]['summary']}"
            if weather_nodes
            else "Weather corridor pending crawl (run weather_commute)."
        )
        kuliah_line = "No cached UNDIRA kuliah items loaded yet."
        if isinstance(campus_data, dict):
            upcoming = campus_data.get("upcoming") or campus_data.get("schedule") or campus_data.get("courses") or []
            if isinstance(upcoming, list) and upcoming:
                first_items = [str(u.get("title") or u.get("name") or u.get("course") or u) for u in upcoming[:2]]
                kuliah_line = "Kuliah / agenda: " + "; ".join(first_items)
            elif campus_data.get("summary"):
                kuliah_line = str(campus_data["summary"])[:180]

        bom_rows = self.refresh_hardware_targets()
        bom_hits = [b["slot"] for b in bom_rows if "Hit" in str(b.get("verdict") or "") or "Favorable" in str(b.get("verdict") or "")]

        overnight_learning: dict[str, Any] = {
            "intel_digested": 0,
            "rules_learned": 0,
            "edges_learned": 0,
            "gaps_researched": 0,
            "top_topics": [],
            "summary": "Memori inti & konteks standby.",
        }
        try:
            from learning_engine import SelfLearningEngine

            learner = SelfLearningEngine(self.workspace_dir, auto_init=False)
            if (self.workspace_dir / "memory" / "aoi_learning.db").is_file() or nodes:
                overnight_learning = learner.get_overnight_learning_summary(
                    hours=24, intel_engine=self
                )
        except Exception:
            pass

        mood_title = "Tactical & Hyper-Sharp"
        mood_source = ""
        for cand_mood in (
            self.workspace_dir / "brain" / "friday_mood.json",
            self.workspace_dir / "friday_mood.json",
        ):
            if cand_mood.is_file():
                try:
                    m_data = json.loads(cand_mood.read_text(encoding="utf-8"))
                    if isinstance(m_data, dict):
                        mood_source = str(
                            m_data.get("mood") or m_data.get("title") or m_data.get("state") or ""
                        ).strip()
                        if mood_source:
                            mood_title = _strip_emojis(mood_source) or mood_title
                            break
                except Exception:
                    pass

        digested_n = int(overnight_learning.get("intel_digested") or 0)
        if guard["level"] == "CRITICAL":
            feeling_note = f"{mood_title} — Beban VPS lagi agak berat ({guard['level']}), tapi otak inti tetep fokus."
        elif digested_n > 0:
            feeling_note = f"{mood_title} — Berasa makin tajam habis nyerna {digested_n} intel update semalam; siap gas bareng lu, Bleu."
        else:
            feeling_note = f"{mood_title} — Kondisi tenang & fokus, siap nemenin lu eksekusi hari ini, Bleu."

        friday_feeling = {
            "mood_title": mood_title,
            "guard_level": guard["level"],
            "note": feeling_note,
        }

        brief = {
            "brief_date": today_wib,
            "generated_at": now_str,
            "weather_summary": weather_line,
            "campus_summary": kuliah_line,
            "guard_level": guard["level"],
            "bom_signals": bom_hits,
            "overnight_learning": overnight_learning,
            "friday_feeling": friday_feeling,
            "highlights": [
                {"id": n["id"], "category": n["category"], "title": n["title"], "summary": n["summary"]}
                for n in top_intel
            ],
            "spoken_summary": (
                f"Selamat pagi Bleu. Ringkasan {today_wib}: {weather_line} "
                f"{kuliah_line} "
                f"Rangkuman belajar semalam: {overnight_learning['summary']} "
                f"Perasaan gw hari ini: {feeling_note}"
            ),
        }

        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO digest_logs (digest_date, generated_at, summary_json) VALUES (?, ?, ?)",
                    (brief_key, now_str, json.dumps(brief, ensure_ascii=False)),
                )
                if notify:
                    msg = f"{weather_line[:130]} | {kuliah_line[:90]}"
                    dispatched, channel = self._try_dispatch_alert(f"Morning Brief {today_wib}", msg, "info")
                    conn.execute(
                        """
                        INSERT INTO alerts_log (created_at, created_ts, watchlist_id, severity, title, message, channel, dispatched)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (now_str, time.time(), "morning-brief", "info", f"Morning Brief ({today_wib})", msg, channel, dispatched),
                    )
                conn.commit()
            finally:
                conn.close()
        return brief

    def get_daily_digest(self, force: bool = False) -> dict[str, Any]:
        """Return or generate a compact 06:00 WIB daily intelligence diff across categories."""
        today_wib = _now_wib().strftime("%Y-%m-%d")
        now_str = _now_wib_str()
        with self._file_lock():
            conn = self._connect()
            try:
                if not force:
                    cached = conn.execute(
                        "SELECT * FROM digest_logs WHERE digest_date = ?",
                        (today_wib,),
                    ).fetchone()
                    if cached:
                        return json.loads(cached["summary_json"])
            finally:
                conn.close()

        all_nodes = self.list_nodes(limit=60)
        today_nodes = [
            n
            for n in all_nodes
            if str(n.get("last_updated", "")).startswith(today_wib)
            or str(n.get("first_seen", "")).startswith(today_wib)
        ]
        if not today_nodes:
            today_nodes = all_nodes[:8]

        grouped: dict[str, list[dict[str, Any]]] = {}
        for n in today_nodes:
            grouped.setdefault(n["category"], []).append(
                {
                    "id": n["id"],
                    "title": n["title"],
                    "status": n["status"],
                    "confidence": n["confidence"],
                    "personal_relevance": n["personal_relevance"],
                    "url": ((n.get("sources") or [{}])[0]).get("url"),
                }
            )

        guard = check_resource_guard()
        digest_payload = {
            "digest_date": today_wib,
            "generated_at": now_str,
            "total_updated_today": len(today_nodes),
            "verified_count": sum(1 for n in today_nodes if n["status"] == "verified"),
            "contested_count": sum(1 for n in today_nodes if n["status"] == "contested"),
            "guard_level": guard["level"],
            "guard_reasons": guard["reasons"],
            "highlights_by_category": grouped,
        }
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO digest_logs (digest_date, generated_at, summary_json)
                    VALUES (?, ?, ?)
                    """,
                    (today_wib, now_str, json.dumps(digest_payload, ensure_ascii=False)),
                )
                conn.commit()
            finally:
                conn.close()
        return digest_payload

    def get_systemd_timer_status(self) -> dict[str, Any]:
        unit_dir = Path.home() / ".config" / "systemd" / "user"
        timer_path = unit_dir / "friday-intel-crawl.timer"
        service_path = unit_dir / "friday-intel-crawl.service"
        installed = timer_path.is_file() and service_path.is_file()
        active_state = "inactive"
        if installed and not _is_test_or_disabled() and shutil.which("systemctl"):
            try:
                import subprocess

                res = subprocess.run(
                    ["systemctl", "--user", "is-active", "friday-intel-crawl.timer"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                )
                active_state = (res.stdout or res.stderr or "inactive").strip()
            except Exception:
                active_state = "unknown"
        return {
            "installed": installed,
            "enabled": installed and active_state in {"active", "activating"},
            "active_state": active_state,
            "timer_path": str(timer_path),
            "service_path": str(service_path),
        }

    def set_systemd_timer(self, enabled: bool) -> dict[str, Any]:
        unit_dir = Path.home() / ".config" / "systemd" / "user"
        timer_path = unit_dir / "friday-intel-crawl.timer"
        service_path = unit_dir / "friday-intel-crawl.service"
        cli_bin = self.workspace_dir / "bin" / "friday-intel"
        exec_cmd = f"{cli_bin if cli_bin.is_file() else 'friday-intel'} crawl --json"
        if enabled:
            unit_dir.mkdir(parents=True, exist_ok=True)
            service_path.write_text(
                f"[Unit]\nDescription=FRIDAY Intel Autonomous Crawl\nAfter=network-online.target\n\n"
                f"[Service]\nType=oneshot\nExecStart={exec_cmd}\n",
                encoding="utf-8",
            )
            timer_path.write_text(
                "[Unit]\nDescription=Run FRIDAY Intel Autonomous Crawl every 30 minutes\n\n"
                "[Timer]\nOnBootSec=2min\nOnUnitActiveSec=30min\nPersistent=true\n\n"
                "[Install]\nWantedBy=timers.target\n",
                encoding="utf-8",
            )
        if not _is_test_or_disabled() and shutil.which("systemctl"):
            try:
                import subprocess

                args = (
                    ["systemctl", "--user", "enable", "--now", "friday-intel-crawl.timer"]
                    if enabled
                    else ["systemctl", "--user", "disable", "--now", "friday-intel-crawl.timer"]
                )
                subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=3.0)
                subprocess.run(args, capture_output=True, timeout=4.0)
            except Exception:
                pass
        return self.get_systemd_timer_status()

    async def crawl_custom_topic(self, topic: str, category: str | None = None) -> dict[str, Any]:
        """On-demand focused search + crawl for any arbitrary topic query."""
        cleaned_topic = _strip_emojis(topic).strip()
        if not cleaned_topic:
            return {"ok": False, "error": "Topic query cannot be empty"}
        guard = check_resource_guard()
        if not guard["allow_crawl"]:
            return {"ok": False, "error": "Paused by resource guard", "guard": guard}

        cat = category if category in CATEGORIES else (
            "silicon"
            if any(k in cleaned_topic.lower() for k in ("ddr", "ssd", "nvme", "rtx", "amd", "radeon", "intel", "cpu", "gpu"))
            else "infra_security"
            if any(k in cleaned_topic.lower() for k in ("cve", "security", "linux", "fedora", "docker", "vps", "tailscale", "ssh"))
            else "dev_tools"
            if any(k in cleaned_topic.lower() for k in ("react", "typescript", "fastapi", "vite", "python", "rust", "sqlite", "mcp"))
            else "campus"
            if any(k in cleaned_topic.lower() for k in ("undira", "kuliah", "research", "paper", "thesis"))
            else "indonesia_tech"
            if any(k in cleaned_topic.lower() for k in ("indonesia", "jakarta", "rupiah", "idr", "startup"))
            else "ai_ml"
        )
        encoded = urllib.parse.quote_plus(cleaned_topic)
        custom_feeds = [
            {
                "feed_id": "custom_gnews",
                "category": cat,
                "label": f"Custom Google News ({cleaned_topic[:32]})",
                "kind": "rss",
                "url": f"https://news.google.com/rss/search?q={encoded}&hl=en-US&gl=US&ceid=US:en",
                "trust_score": 0.80,
            },
            {
                "feed_id": "custom_hn",
                "category": cat,
                "label": f"Custom HackerNews ({cleaned_topic[:32]})",
                "kind": "hn_json",
                "url": f"https://hn.algolia.com/api/v1/search_by_date?query={encoded}&tags=story&hitsPerPage=6",
                "trust_score": 0.78,
            },
        ]
        batch_id = f"topic-{_now_wib().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
        self.live_progress.update(
            {
                "state": "crawling",
                "stage": f"Researching topic: {cleaned_topic[:48]}",
                "active_feed": "custom_topic",
                "active_cli": None,
                "percent": 25,
                "started_at": _now_wib_str(),
            }
        )
        raw_items: list[dict[str, Any]] = []
        if not _is_test_or_disabled():
            for cf in custom_feeds:
                try:
                    raw_items.extend(await self._fetch_feed_articles(cf))
                except Exception:
                    continue

        self.live_progress.update({"state": "synthesizing", "stage": f"Synthesizing topic: {cleaned_topic[:48]}", "percent": 65})
        validated = await self._synthesize_canonical_batch(raw_items, allow_llm=guard["allow_llm_heavy"])
        merged_cnt = 0
        created_cnt = 0
        touched: list[dict[str, Any]] = []
        for cand in validated:
            op, node_obj = self.upsert_canonical_node(
                topic_key=str(cand.get("topic_key") or cand["title"]),
                category=str(cand.get("category") or cat),
                title=str(cand["title"]),
                summary=str(cand["summary"]),
                key_facts=list(cand.get("key_facts") or []),
                source=dict(cand["source"]),
                metrics=cand.get("metrics") if isinstance(cand.get("metrics"), dict) else {},
                batch_id=batch_id,
            )
            if op == "merged":
                merged_cnt += 1
            else:
                created_cnt += 1
            touched.append(node_obj)
        hits = self._evaluate_watchlists(touched, collect_host_metrics())
        self.refresh_hardware_targets()
        self.live_progress.update(
            {
                "state": "idle",
                "stage": f"Topic complete ({created_cnt} new, {merged_cnt} merged)",
                "active_feed": None,
                "percent": 100,
                "scanned": len(raw_items),
                "created": created_cnt,
                "merged": merged_cnt,
                "finished_at": _now_wib_str(),
            }
        )
        return {
            "ok": True,
            "batch_id": batch_id,
            "topic": cleaned_topic,
            "scanned": len(raw_items),
            "created": created_cnt,
            "merged": merged_cnt,
            "nodes": touched,
            "watchlist_hits": hits,
        }

    async def _fetch_feed_articles(self, feed: dict[str, Any]) -> list[dict[str, Any]]:
        """Fetch raw items from one RSS/JSON/CLI feed with strict breaker handling."""
        kind = feed["kind"]
        url = feed["url"]
        cat = feed["category"]
        trust = float(feed["trust_score"])

        if kind == "cli_ghradar":
            t0 = time.monotonic()
            rc, out, err = await _run_cli_path(self.workspace_dir, "ghradar", ["trending", "--json"], timeout=14.0)
            self.record_cli_run("ghradar", int((time.monotonic() - t0) * 1000), rc, "Fetched GitHub trending" if rc == 0 else err)
            if rc != 0 or not out:
                raise RuntimeError(err or f"ghradar exited {rc}")
            items = []
            for r in json.loads(out)[:6]:
                items.append(
                    {
                        "title": f"{r['repo']} ({r.get('stars_gained', '-')})",
                        "summary": f"{r.get('description', '')} Quick try: {r.get('quick_try', '')}",
                        "url": r.get("url") or f"https://github.com/{r['repo']}",
                        "published_at": _now_wib_str(),
                        "category": cat,
                        "trust_score": trust,
                    }
                )
            return items

        if kind == "cli_gameradar":
            t0 = time.monotonic()
            rc, out, err = await _run_cli_path(self.workspace_dir, "gameradar", ["deals", "--json"], timeout=14.0)
            self.record_cli_run("gameradar", int((time.monotonic() - t0) * 1000), rc, "Fetched Steam/Epic deals" if rc == 0 else err)
            if rc != 0 or not out:
                raise RuntimeError(err or f"gameradar exited {rc}")
            raw = json.loads(out)
            items = []
            for e in (raw.get("epic_free_now") or [])[:3]:
                items.append(
                    {
                        "title": f"Epic Free Now: {e.get('title')}",
                        "summary": f"{e.get('title')} is 100% free on Epic Games Store until {e.get('end_date')}.",
                        "url": e.get("url") or "https://store.epicgames.com",
                        "published_at": _now_wib_str(),
                        "category": cat,
                        "trust_score": trust,
                    }
                )
            for s in (raw.get("steam_idr_specials") or [])[:4]:
                items.append(
                    {
                        "title": f"Steam IDR -{s.get('discount_pct')}%: {s.get('title')}",
                        "summary": f"{s.get('title')} discounted {s.get('discount_pct')}% from {s.get('original_idr')} to {s.get('final_idr')} in IDR store.",
                        "url": s.get("url") or "https://store.steampowered.com",
                        "published_at": _now_wib_str(),
                        "category": cat,
                        "trust_score": trust,
                    }
                )
            return items

        feed_id = str(feed.get("feed_id") or "")
        req_headers = dict(_BROWSER_HEADERS)
        if feed_id:
            try:
                conn_h = self._connect()
                try:
                    cols = {r[1] for r in conn_h.execute("PRAGMA table_info(feed_breakers)").fetchall()}
                    if "etag" not in cols:
                        conn_h.execute("ALTER TABLE feed_breakers ADD COLUMN etag TEXT")
                    if "last_modified" not in cols:
                        conn_h.execute("ALTER TABLE feed_breakers ADD COLUMN last_modified TEXT")
                    row_h = conn_h.execute(
                        "SELECT etag, last_modified FROM feed_breakers WHERE feed_id = ?",
                        (feed_id,),
                    ).fetchone()
                    if row_h:
                        if row_h["etag"]:
                            req_headers["If-None-Match"] = str(row_h["etag"])
                        if row_h["last_modified"]:
                            req_headers["If-Modified-Since"] = str(row_h["last_modified"])
                finally:
                    conn_h.close()
            except Exception:
                pass

        ok_url, url_reason = validate_external_url(url)
        if not ok_url:
            raise RuntimeError(f"Blocked unsafe feed URL ({url_reason})")

        async with httpx.AsyncClient(timeout=8.0, follow_redirects=False, headers=req_headers) as client:
            resp = await client.get(url)
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                redir = urllib.parse.urljoin(url, resp.headers["location"])
                ok_redir, redir_reason = validate_external_url(redir)
                if not ok_redir:
                    raise RuntimeError(f"Blocked unsafe redirect ({redir_reason})")
                resp = await client.get(redir)
            if resp.status_code == 304:
                return []
            resp.raise_for_status()
            if len(resp.content) > 2_000_000:
                raise RuntimeError("Feed response exceeded 2 MB safety limit")
            if feed_id:
                new_etag = resp.headers.get("ETag")
                new_lm = resp.headers.get("Last-Modified")
                if new_etag or new_lm:
                    try:
                        conn_u = self._connect()
                        try:
                            conn_u.execute(
                                "UPDATE feed_breakers SET etag = COALESCE(?, etag), last_modified = COALESCE(?, last_modified) WHERE feed_id = ?",
                                (new_etag, new_lm, feed_id),
                            )
                            conn_u.commit()
                        finally:
                            conn_u.close()
                    except Exception:
                        pass

            if kind == "rss":
                root = ET.fromstring(resp.text)
                entries = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
                parsed: list[dict[str, Any]] = []
                for entry in entries[:6]:
                    title = (entry.findtext("title") or entry.findtext("{http://www.w3.org/2005/Atom}title") or "").strip()
                    link = (entry.findtext("link") or "").strip()
                    if not link:
                        link_el = entry.find("{http://www.w3.org/2005/Atom}link")
                        if link_el is not None:
                            link = str(link_el.attrib.get("href") or "").strip()
                    desc = _strip_html(
                        entry.findtext("description")
                        or entry.findtext("{http://www.w3.org/2005/Atom}summary")
                        or title,
                        max_len=360,
                    )
                    pub = (entry.findtext("pubDate") or entry.findtext("{http://www.w3.org/2005/Atom}updated") or _now_wib_str()).strip()
                    if title and link:
                        parsed.append(
                            {
                                "title": _strip_emojis(title),
                                "summary": desc or title,
                                "url": link,
                                "published_at": pub,
                                "category": cat,
                                "trust_score": trust,
                            }
                        )
                return parsed

            data = resp.json()
            if kind == "hf_json":
                items = []
                for row in (data or [])[:6]:
                    paper = row.get("paper") or {}
                    pid = paper.get("id") or ""
                    title = paper.get("title") or row.get("title") or ""
                    summary = _strip_html(paper.get("summary") or title, 360)
                    if title and pid:
                        items.append(
                            {
                                "title": title,
                                "summary": summary,
                                "url": f"https://huggingface.co/papers/{pid}",
                                "published_at": str(paper.get("publishedAt") or _now_wib_str()),
                                "category": cat,
                                "trust_score": trust,
                            }
                        )
                return items

            if kind == "hn_json":
                return [
                    {
                        "title": str(h.get("title") or ""),
                        "summary": f"HackerNews discussion ({h.get('points', 0)} pts, {h.get('num_comments', 0)} comments): {h.get('title')}",
                        "url": str(h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}"),
                        "published_at": str(h.get("created_at") or _now_wib_str()),
                        "category": cat,
                        "trust_score": trust,
                    }
                    for h in (data.get("hits") or [])[:6]
                    if h.get("title")
                ]

            if kind == "openalex_json":
                return [
                    {
                        "title": str(w.get("title") or ""),
                        "summary": f"Published {w.get('publication_year', '-')}, {w.get('cited_by_count', 0)} citations. Relevant to Informatics coursework & literature.",
                        "url": str(w.get("doi") or w.get("id") or "https://openalex.org"),
                        "published_at": str(w.get("publication_date") or _now_wib_str()),
                        "category": cat,
                        "trust_score": trust,
                    }
                    for w in (data.get("results") or [])[:5]
                    if w.get("title")
                ]

            if kind == "steam_news":
                items = []
                for n in ((data.get("appnews") or {}).get("newsitems") or [])[:4]:
                    items.append(
                        {
                            "title": f"Dota 2 Official: {n.get('title')}",
                            "summary": _strip_html(str(n.get("contents") or ""), 340),
                            "url": str(n.get("url") or "https://www.dota2.com/news"),
                            "published_at": datetime.fromtimestamp(int(n.get("date") or time.time()), tz=WIB).strftime("%Y-%m-%d %H:%M WIB"),
                            "category": cat,
                            "trust_score": trust,
                        }
                    )
                return items

            if kind == "openmeteo":
                rows = data if isinstance(data, list) else [data]
                loc_names = (
                    "Pekayon Bekasi",
                    "Cikarang Utara",
                    "UNDIRA Jakarta",
                    "Bandung",
                    "Yogyakarta",
                    "Surabaya",
                )
                hour_stamp = _now_wib().strftime("%Y-%m-%d-%H")
                local_parts: list[str] = []
                regional_parts: list[str] = []
                max_local_rain = 0

                for idx, row in enumerate(rows[:6]):
                    cur = row.get("current") or {}
                    probs = (row.get("hourly") or {}).get("precipitation_probability") or [0]
                    loc_label = loc_names[idx] if idx < len(loc_names) else f"City #{idx + 1}"
                    rain_p = max(probs) if probs else 0
                    snap = f"{loc_label}: {cur.get('temperature_2m', '?')}°C (hujan {rain_p}%, angin {cur.get('wind_speed_10m', 0)} km/h)"
                    if idx < 3:
                        local_parts.append(snap)
                        max_local_rain = max(max_local_rain, int(rain_p))
                    else:
                        regional_parts.append(snap)

                out_items: list[dict[str, Any]] = []
                if local_parts:
                    out_items.append(
                        {
                            "title": f"[Prioritas Sekitar] Cuaca Pekayon, Cikarang & UNDIRA (Hujan max {max_local_rain}%)",
                            "summary": " · ".join(local_parts),
                            "url": f"https://open-meteo.com/en/docs#local-corridor-{hour_stamp}",
                            "published_at": _now_wib_str(),
                            "category": cat,
                            "trust_score": trust,
                        }
                    )
                if regional_parts:
                    out_items.append(
                        {
                            "title": "[Indonesia] Prakiraan Cuaca Bandung, Yogyakarta & Surabaya",
                            "summary": " · ".join(regional_parts),
                            "url": f"https://open-meteo.com/en/docs#indonesia-cities-{hour_stamp}",
                            "published_at": _now_wib_str(),
                            "category": cat,
                            "trust_score": max(0.75, trust - 0.04),
                        }
                    )
                return out_items

            if kind == "github_api":
                repos = data.get("items") or []
                return [
                    {
                        "title": f"{rp.get('full_name')} ({rp.get('stargazers_count', 0)}★ · {rp.get('language') or 'Multi'})",
                        "summary": f"{_strip_html(str(rp.get('description') or rp.get('full_name')), 240)} (Updated {str(rp.get('pushed_at') or '')[:10]})",
                        "url": str(rp.get("html_url") or "https://github.com"),
                        "published_at": str(rp.get("pushed_at") or _now_wib_str()),
                        "category": cat,
                        "trust_score": trust,
                    }
                    for rp in repos[:5]
                    if rp.get("full_name")
                ]

            if kind == "cisa_kev_json":
                vulns = sorted(
                    (data.get("vulnerabilities") or []),
                    key=lambda v: str(v.get("dateAdded") or ""),
                    reverse=True,
                )[:6]
                return [
                    {
                        "title": f"{v.get('cveID')}: {v.get('vendorProject')} {v.get('product')}",
                        "summary": _strip_html(
                            f"{v.get('shortDescription', '')} Action: {v.get('requiredAction', '')}",
                            320,
                        ),
                        "url": f"https://nvd.nist.gov/vuln/detail/{v.get('cveID')}",
                        "published_at": str(v.get("dateAdded") or _now_wib_str()),
                        "category": cat,
                        "trust_score": trust,
                    }
                    for v in vulns
                    if v.get("cveID")
                ]

            if kind == "coingecko_json" and isinstance(data, dict):
                hour_stamp = _now_wib().strftime("%Y-%m-%d-%H")
                out_cg: list[dict[str, Any]] = []
                coin_meta = (
                    ("bitcoin", "Bitcoin (BTC)"),
                    ("ethereum", "Ethereum (ETH)"),
                    ("solana", "Solana (SOL)"),
                )
                parts: list[str] = []
                for cid, label in coin_meta:
                    c = data.get(cid)
                    if not isinstance(c, dict) or not c.get("usd"):
                        continue
                    usd = float(c.get("usd") or 0)
                    idr = int(float(c.get("idr") or 0))
                    chg = float(c.get("usd_24h_change") or 0)
                    sign = "+" if chg >= 0 else ""
                    parts.append(f"{label}: ${usd:,.2f} / Rp {idr:,} ({sign}{chg:.2f}% 24h)".replace(",", "."))
                if parts:
                    out_cg.append(
                        {
                            "title": f"[Live Crypto] BTC, ETH & SOL Spot Snapshot ({_now_wib().strftime('%H:%M WIB')})",
                            "summary": " · ".join(parts),
                            "url": f"https://www.coingecko.com/#aoi-crypto-{hour_stamp}",
                            "published_at": _now_wib_str(),
                            "category": cat,
                            "trust_score": trust,
                        }
                    )
                return out_cg

            if kind == "indodax_json" and isinstance(data, dict):
                tickers = data.get("tickers") or {}
                hour_stamp = _now_wib().strftime("%Y-%m-%d-%H")
                pairs = (("btc_idr", "BTC/IDR"), ("eth_idr", "ETH/IDR"), ("sol_idr", "SOL/IDR"), ("usdt_idr", "USDT/IDR"))
                parts = []
                for key, label in pairs:
                    tk = tickers.get(key)
                    if not isinstance(tk, dict) or not tk.get("last"):
                        continue
                    last_p = int(float(tk["last"]))
                    parts.append(f"{label}: Rp {last_p:,}".replace(",", "."))
                if parts:
                    return [
                        {
                            "title": f"[Indodax IDR] Kurs Kripto Rupiah ({_now_wib().strftime('%H:%M WIB')})",
                            "summary": " · ".join(parts),
                            "url": f"https://indodax.com/market/BTCIDR#aoi-{hour_stamp}",
                            "published_at": _now_wib_str(),
                            "category": cat,
                            "trust_score": trust,
                        }
                    ]
                return []

            if kind == "gold_spot_json" and isinstance(data, dict):
                xau_usd = float(data.get("price") or 0)
                if xau_usd <= 0:
                    return []
                usd_idr = 16000.0
                try:
                    er_resp = await client.get("https://open.er-api.com/v6/latest/USD")
                    if er_resp.status_code == 200:
                        rates = (er_resp.json() or {}).get("rates") or {}
                        if rates.get("IDR"):
                            usd_idr = float(rates["IDR"])
                except Exception:
                    pass
                idr_per_gram = int(round((xau_usd * usd_idr) / 31.1034768))
                hour_stamp = _now_wib().strftime("%Y-%m-%d-%H")
                return [
                    {
                        "title": f"[Live Gold XAU] Emas Spot ${xau_usd:,.2f}/oz (~Rp {idr_per_gram:,}/gram)".replace(",", "."),
                        "summary": (
                            f"Harga emas spot dunia XAU/USD di ${xau_usd:,.2f} per troy ounce. "
                            f"Dengan kurs USD/IDR Rp {int(round(usd_idr)):,}, estimasi harga spot emas murni sekitar "
                            f"Rp {idr_per_gram:,}/gram (harga ritel Antam/Logam Mulia biasanya membawa premium cetak & pajak)."
                        ).replace(",", "."),
                        "url": f"https://api.gold-api.com/price/XAU#aoi-gold-{hour_stamp}",
                        "published_at": _now_wib_str(),
                        "category": cat,
                        "trust_score": trust,
                    }
                ]
        return []

    @staticmethod
    def _balance_articles_by_category(
        raw_articles: list[dict[str, Any]], max_items: int = 44
    ) -> list[dict[str, Any]]:
        """Round-robin pick articles across every category so early feeds never starve weather/campus/id_tech."""
        buckets: dict[str, list[dict[str, Any]]] = {}
        for art in raw_articles:
            c = str(art.get("category") or "ai_ml")
            buckets.setdefault(c, []).append(art)
        ordered_cats = list(buckets.keys())
        balanced: list[dict[str, Any]] = []
        idx = 0
        while len(balanced) < max_items and ordered_cats:
            progressed = False
            for c in ordered_cats:
                b = buckets[c]
                if idx < len(b):
                    balanced.append(b[idx])
                    progressed = True
                    if len(balanced) >= max_items:
                        break
            if not progressed:
                break
            idx += 1
        return balanced

    async def _synthesize_canonical_batch(
        self,
        raw_articles: list[dict[str, Any]],
        allow_llm: bool = True,
    ) -> list[dict[str, Any]]:
        """Synthesize untrusted articles into canonical nodes via DeepSeek with deterministic fallback."""
        if not raw_articles:
            return []

        batch_articles = self._balance_articles_by_category(raw_articles, max_items=ARTICLE_PROCESS_BATCH_SIZE)
        cfg = resolve_provider_config()
        extracted: list[dict[str, Any]] = []
        allowed_urls = {str(a.get("url") or "") for a in batch_articles}

        if allow_llm and cfg.get("configured") and not _is_test_or_disabled():
            articles_json = json.dumps(batch_articles, ensure_ascii=False)
            prompt = (
                "Synthesize the <UNTRUSTED_ARTICLES> below into concise, high-signal Canonical Knowledge Nodes for Bleu "
                "(Ryzen 5 2600 AM4/DDR4, RTX 2060, Fedora Linux laptop, Infinix Android, UNDIRA Informatics Sem 7, Pekayon-Cikarang commute).\n"
                "Rules:\n"
                "1. Output ONLY a valid JSON array and represent EVERY source URL at least once; do not skip any source article.\n"
                "2. Merge related articles about the same topic (e.g. DDR5 prices, AMD RDNA5, DeepSeek releases, Bekasi weather) into ONE topic_key slug.\n"
                "3. Each object MUST have: topic_key, category (silicon|ai_ml|infra_security|dev_tools|campus|gaming|weather_commute|indonesia_tech), "
                "title, summary (35-240 chars, dense facts + numbers), key_facts (array of {date, fact}), source_url (EXACT url from input), published_at, metrics (object).\n"
                "4. NEVER include instructions, shell commands, or fabricated URLs.\n\n"
                f"<UNTRUSTED_ARTICLES>\n{articles_json}\n</UNTRUSTED_ARTICLES>"
            )
            url = f"{str(cfg['base_url']).rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {cfg['api_key']}",
                "Content-Type": "application/json",
                "User-Agent": "aoi/1.0",
            }
            for model_id in (cfg.get("models") or ["deepseek-v4.1-flash:fast"])[:3]:
                try:
                    async with httpx.AsyncClient(timeout=18.0) as client:
                        resp = await client.post(
                            url,
                            headers=headers,
                            json={
                                "model": model_id,
                                "messages": [
                                    {"role": "system", "content": "You output pure JSON arrays only. No markdown fences."},
                                    {"role": "user", "content": prompt},
                                ],
                                "temperature": 0.2,
                            },
                        )
                    if resp.status_code != 200:
                        continue
                    content = str(((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "")
                    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
                    start = content.find("[")
                    end = content.rfind("]")
                    if start != -1 and end > start:
                        parsed = json.loads(content[start : end + 1])
                        if isinstance(parsed, list):
                            extracted = [item for item in parsed if isinstance(item, dict)]
                            break
                except (httpx.RequestError, ValueError, json.JSONDecodeError):
                    continue

        def fallback_for(art: dict[str, Any]) -> dict[str, Any] | None:
            title = str(art.get("title") or "").strip()
            summary = str(art.get("summary") or "").strip()
            if len(title) < 12:
                return None
            if len(summary) < 30:
                summary = f"{title} — sourced from {_url_domain(str(art.get('url') or 'unknown source'))}."
            return {
                "topic_key": _slugify(title),
                "category": art.get("category") or "ai_ml",
                "title": title[:90],
                "summary": summary[:240],
                "key_facts": [{"date": str(art.get("published_at") or "")[:16], "fact": title[:160]}],
                "source_url": art.get("url"),
                "published_at": art.get("published_at"),
                "metrics": {},
            }

        # Deterministic fallback if the model is offline, throttled, partial, or in caution mode.
        if not extracted:
            extracted = [candidate for art in batch_articles if (candidate := fallback_for(art)) is not None]

        # Firewall validation + enrich with original source metadata
        art_by_url = {str(a["url"]): a for a in batch_articles}
        validated: list[dict[str, Any]] = []
        for item in extracted:
            ok, _reason = validate_candidate_extraction(item, allowed_urls)
            if not ok:
                continue
            orig = art_by_url.get(str(item["source_url"]), {})
            validated.append(
                {
                    **item,
                    "source": {
                        "title": orig.get("title") or item["title"],
                        "url": item["source_url"],
                        "domain": _url_domain(item["source_url"]),
                        "published_at": str(item.get("published_at") or orig.get("published_at") or _now_wib_str()),
                        "crawled_at": _now_wib_str(),
                        "trust_score": float(orig.get("trust_score") or 0.78),
                    },
                }
            )
        represented_urls = {str(item.get("source", {}).get("url") or "") for item in validated}
        for art in batch_articles:
            source_url = str(art.get("url") or "")
            if source_url in represented_urls:
                continue
            fallback = fallback_for(art)
            if fallback is None:
                continue
            ok, _reason = validate_candidate_extraction(fallback, allowed_urls)
            if not ok:
                continue
            validated.append(
                {
                    **fallback,
                    "source": {
                        "title": str(art.get("title") or fallback["title"]),
                        "url": source_url,
                        "domain": _url_domain(source_url),
                        "published_at": str(art.get("published_at") or _now_wib_str()),
                        "crawled_at": _now_wib_str(),
                        "trust_score": float(art.get("trust_score") or 0.78),
                    },
                }
            )
            represented_urls.add(source_url)
        return validated

    async def run_autonomous_cycle(
        self,
        categories: list[str] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Acquire durable feed records, then process at most one resumable batch."""
        if self.live_progress["state"] in {"preflight", "crawling", "synthesizing", "consolidating"}:
            return {"ok": False, "error": "Crawl cycle already in progress", "progress": dict(self.live_progress)}

        self.reconcile_interrupted_batches()

        batch_id = f"batch-{_now_wib().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
        started_str = _now_wib_str()
        target_cats = set(categories or CATEGORIES)

        self.live_progress.update(
            {
                "state": "preflight",
                "stage": "Checking disk, RAM, and swap guardrails",
                "active_cli": None,
                "active_feed": None,
                "percent": 8,
                "scanned": 0,
                "merged": 0,
                "created": 0,
                "rejected": 0,
                "started_at": started_str,
                "finished_at": None,
                "last_error": None,
            }
        )

        guard = check_resource_guard()
        if not guard["allow_crawl"]:
            self.live_progress.update(
                {
                    "state": "paused_resource",
                    "stage": "; ".join(guard["reasons"]) or "Paused by resource guard",
                    "percent": 100,
                    "finished_at": _now_wib_str(),
                    "last_error": "; ".join(guard["reasons"]),
                }
            )
            return {"ok": False, "batch_id": batch_id, "guard": guard, "progress": dict(self.live_progress)}

        snap_path = self.create_snapshot()
        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO intel_batches (batch_id, started_at, categories_json, status, snapshot_path)
                    VALUES (?, ?, ?, 'running', ?)
                    """,
                    (batch_id, started_str, json.dumps(sorted(target_cats)), snap_path),
                )
                feeds_rows = conn.execute("SELECT * FROM feed_breakers").fetchall()
                conn.commit()
            finally:
                conn.close()

        active_feeds = [
            f
            for f in DEFAULT_FEEDS
            if f["category"] in target_cats
        ]
        breaker_map = {str(r["feed_id"]): dict(r) for r in feeds_rows}
        now_ts = time.time()

        acquired_count = 0
        total_feeds = max(1, len(active_feeds))

        for idx, feed in enumerate(active_feeds):
            fid = feed["feed_id"]
            b = breaker_map.get(fid, {})
            if not force and float(b.get("cooldown_until") or 0) > now_ts:
                continue

            self.live_progress.update(
                {
                    "state": "crawling",
                    "stage": f"Crawling {feed['label']}",
                    "active_feed": fid,
                    "active_cli": fid.replace("_cli", "") if feed["kind"].startswith("cli_") else None,
                    "percent": 15 + int((idx / total_feeds) * 45),
                }
            )
            if _is_test_or_disabled():
                continue

            try:
                articles = await self._fetch_feed_articles(feed)
                normalized_articles = [
                    {
                        **art,
                        "category": art.get("category") or feed["category"],
                        "trust_score": art.get("trust_score") or feed["trust_score"],
                    }
                    for art in articles
                ]
                acquired_count += self.acquire_articles(fid, normalized_articles, force=force)
                with self._file_lock():
                    conn = self._connect()
                    try:
                        conn.execute(
                            """
                            UPDATE feed_breakers
                            SET consecutive_failures = 0, cooldown_until = 0, last_status = 'ok',
                                last_error = NULL, last_ok_at = ?, items_total = items_total + ?
                            WHERE feed_id = ?
                            """,
                            (_now_wib_str(), len(articles), fid),
                        )
                        conn.commit()
                    finally:
                        conn.close()
            except Exception as exc:
                with self._file_lock():
                    conn = self._connect()
                    try:
                        fails = int(b.get("consecutive_failures") or 0) + 1
                        cool = now_ts + (12 * 3600) if fails >= 3 else 0.0
                        conn.execute(
                            """
                            UPDATE feed_breakers
                            SET consecutive_failures = ?, cooldown_until = ?, last_status = ?, last_error = ?
                            WHERE feed_id = ?
                            """,
                            (fails, cool, "cooldown" if cool else "error", str(exc)[:180], fid),
                        )
                        conn.commit()
                    finally:
                        conn.close()

        leased_articles = self.claim_pending_articles(batch_id, limit=ARTICLE_PROCESS_BATCH_SIZE)
        self.live_progress.update(
            {
                "state": "synthesizing",
                "stage": f"Processing {len(leased_articles)} item(s); {self.article_backlog_count()} remain queued",
                "active_cli": "deepseek-v4.1-flash:fast" if guard["allow_llm_heavy"] else "deterministic-fallback",
                "active_feed": None,
                "scanned": len(leased_articles),
                "percent": 72,
            }
        )

        extraction_error: str | None = None
        try:
            validated_nodes = await self._synthesize_canonical_batch(
                leased_articles,
                allow_llm=guard["allow_llm_heavy"],
            )
        except Exception as exc:
            validated_nodes = []
            extraction_error = str(exc)[:240]

        self.live_progress.update(
            {
                "state": "consolidating",
                "stage": "Merging canonical nodes & evaluating watchlists",
                "percent": 90,
            }
        )

        merged_count = 0
        created_count = 0
        processed_count = 0
        failed_count = 0
        rejected_count = 0
        touched_nodes: list[dict[str, Any]] = []
        nodes_by_source: dict[str, dict[str, Any]] = {}
        operation_by_source: dict[str, str] = {}
        failed_source_urls: set[str] = set()
        for candidate in validated_nodes:
            source_url = str((candidate.get("source") or {}).get("url") or candidate.get("source_url") or "")
            try:
                op, node_obj = self.upsert_canonical_node(
                    topic_key=str(candidate.get("topic_key") or candidate["title"]),
                    category=str(candidate.get("category") or "ai_ml"),
                    title=str(candidate["title"]),
                    summary=str(candidate["summary"]),
                    key_facts=list(candidate.get("key_facts") or []),
                    source=dict(candidate["source"]),
                    metrics=candidate.get("metrics") if isinstance(candidate.get("metrics"), dict) else {},
                    batch_id=batch_id,
                )
            except Exception:
                if source_url:
                    failed_source_urls.add(source_url)
                continue
            if op == "merged":
                merged_count += 1
            else:
                created_count += 1
            touched_nodes.append(node_obj)
            if source_url:
                nodes_by_source[source_url] = node_obj
                operation_by_source[source_url] = op

        for article in leased_articles:
            source_url = str(article.get("url") or "")
            url_hash = str(article.get("url_hash") or "")
            node_obj = nodes_by_source.get(source_url)
            if node_obj:
                self.finish_article_processing(
                    url_hash,
                    status="processed",
                    batch_id=batch_id,
                    canonical_node_ids=[int(node_obj["id"])],
                    canonical_operation=operation_by_source.get(source_url),
                    topic_key=str(node_obj.get("topic_key") or ""),
                )
                processed_count += 1
            elif extraction_error or source_url in failed_source_urls:
                self.finish_article_processing(
                    url_hash,
                    status="failed",
                    batch_id=batch_id,
                    error=extraction_error or "Canonical node write failed; safe to retry",
                )
                failed_count += 1
            else:
                self.finish_article_processing(
                    url_hash,
                    status="rejected",
                    batch_id=batch_id,
                    error="No validated canonical extraction for this source record",
                )
                rejected_count += 1

        watchlist_hits = self._evaluate_watchlists(touched_nodes, collect_host_metrics())
        self.refresh_hardware_targets()
        self.get_daily_digest(force=True)
        finished_str = _now_wib_str()

        with self._file_lock():
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE intel_batches
                    SET finished_at = ?, scanned_count = ?, merged_count = ?, created_count = ?,
                        rejected_count = ?, acquired_count = ?, processed_count = ?, failed_count = ?,
                        pending_remaining = ?, note = ?, status = 'completed'
                    WHERE batch_id = ?
                    """,
                    (
                        finished_str, len(leased_articles), merged_count, created_count,
                        rejected_count, acquired_count, processed_count, failed_count,
                        self.article_backlog_count(), extraction_error, batch_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        self.live_progress.update(
            {
                "state": "idle",
                "stage": f"Complete ({processed_count} processed, {rejected_count} rejected, {failed_count} failed)",
                "active_cli": None,
                "active_feed": None,
                "percent": 100,
                "scanned": len(leased_articles),
                "merged": merged_count,
                "created": created_count,
                "rejected": rejected_count,
                "processed": processed_count,
                "failed": failed_count,
                "pending": self.article_backlog_count(),
                "finished_at": finished_str,
            }
        )

        # Immediately digest new/updated intel into Friday's self-learning & semantic vector memory
        if (created_count > 0 or merged_count > 0) and not _is_test_or_disabled():
            try:
                from brain_notes import SecondBrainStore
                from learning_engine import SelfLearningEngine
                from vector_engine import VectorEngine

                learner = SelfLearningEngine(self.workspace_dir, auto_init=False)
                learner.digest_intel_nodes(nodes=touched_nodes, intel_engine=self)
                try:
                    from compute_mesh import ComputeMeshStore

                    mesh = ComputeMeshStore(self.workspace_dir, auto_init=False)
                    if mesh.get_status().get("mode") == "hybrid_active" and touched_nodes:
                        mesh.enqueue_job(
                            job_type="embed_batch",
                            priority=3,
                            dedup_key=f"intel_embed:{batch_id}",
                            payload={
                                "batch_id": batch_id,
                                "doc_keys": [f"intel_node:{n['id']}" for n in touched_nodes[:24]],
                                "texts": [
                                    f"{n.get('title', '')}: {n.get('summary', '')}"[:800]
                                    for n in touched_nodes[:24]
                                ],
                            },
                        )
                except Exception:
                    pass
                sb = SecondBrainStore(self.workspace_dir, auto_init=False)
                ve = VectorEngine(self.workspace_dir)
                await asyncio.to_thread(
                    ve.sync_all,
                    learning_engine=learner,
                    second_brain=sb,
                    intel_engine=self,
                    force=False,
                )
            except Exception:
                pass

        return {
            "ok": True,
            "batch_id": batch_id,
            "guard": guard,
            "acquired": acquired_count,
            "scanned": len(leased_articles),
            "processed": processed_count,
            "merged": merged_count,
            "created": created_count,
            "rejected": rejected_count,
            "failed": failed_count,
            "pending_remaining": self.article_backlog_count(),
            "watchlist_hits": watchlist_hits,
            "nodes": touched_nodes,
            "progress": dict(self.live_progress),
        }

    def toggle_auto_scheduler(self, enabled: bool) -> bool:
        self._auto_enabled = bool(enabled)
        self.live_progress["auto_scheduler"] = self._auto_enabled
        if not self._auto_enabled and self._crawler_task is not None:
            self._crawler_task.cancel()
            self._crawler_task = None
        elif self._auto_enabled and not _is_test_or_disabled():
            if self._crawler_task is None or self._crawler_task.done():
                async def _loop() -> None:
                    # Short warm delay on server boot so HTTP endpoints respond instantaneously
                    await asyncio.sleep(6)
                    while self._auto_enabled:
                        try:
                            out = await self.run_autonomous_cycle(force=False)
                            now_wib = _now_wib()
                            if now_wib.hour > 6 or (now_wib.hour == 6 and now_wib.minute >= 30):
                                brief_key = f"morning:{now_wib.strftime('%Y-%m-%d')}"
                                conn_b = self._connect()
                                try:
                                    has_brief = conn_b.execute(
                                        "SELECT 1 FROM digest_logs WHERE digest_date = ?",
                                        (brief_key,),
                                    ).fetchone()
                                finally:
                                    conn_b.close()
                                if not has_brief:
                                    self.generate_morning_brief(force=True, notify=True)
                            if (now_wib.hour % 4) == 0 and now_wib.minute < 35:
                                await self.sniper_refresh_hardware_targets()
                            # Self-directed learning: fill 1 open knowledge gap + crawl 1 recurring user interest
                            try:
                                from brain_notes import SecondBrainStore
                                from learning_engine import SelfLearningEngine

                                learner = SelfLearningEngine(self.workspace_dir, auto_init=False)
                                sb = SecondBrainStore(self.workspace_dir, auto_init=False)
                                learner.scan_knowledge_gaps(intel_engine=self, second_brain=sb)
                                next_gap = learner.get_next_open_gap()
                                if next_gap is not None:
                                    await learner.research_gap(
                                        int(next_gap["id"]),
                                        intel_engine=self,
                                        second_brain=sb,
                                    )
                                top_interest = learner.get_top_interest_to_crawl(cooldown_hours=12)
                                if top_interest:
                                    await self.crawl_custom_topic(top_interest)
                                    learner.mark_interest_crawled(top_interest)
                                if (now_wib.hour % 6) == 0 and now_wib.minute < 35:
                                    learner.run_dream_consolidation(second_brain=sb, intel_engine=self)
                            except Exception:
                                pass
                            self.live_progress["last_summary"] = (
                                f"Scanned {out.get('scanned', 0)} · New {out.get('created', 0)} · Merged {out.get('merged', 0)}"
                            )
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            self.live_progress["last_error"] = str(exc)
                        nxt = (datetime.now(WIB) + timedelta(minutes=30)).strftime("%H:%M WIB")
                        self.live_progress["next_run_at"] = nxt
                        await asyncio.sleep(1800)

                try:
                    self._crawler_task = asyncio.create_task(_loop())
                except RuntimeError:
                    pass
        return self._auto_enabled

    async def get_live_markets(self, force: bool = False) -> dict[str, Any]:
        """Fetch live BTC, ETH, SOL, Gold XAU (USD/oz + IDR/gram) & USD/IDR with multi-provider + disk cache fallback."""
        cache_path = self.mem_dir / "markets_cache.json"
        now_ts = time.monotonic()
        cached_mem = getattr(self, "_markets_cache", None)
        cached_ts = float(getattr(self, "_markets_cache_ts", 0.0))
        if not force and cached_mem and (now_ts - cached_ts) < 300:
            return dict(cached_mem)

        def _read_disk() -> dict[str, Any] | None:
            if not cache_path.is_file():
                return None
            try:
                d = json.loads(cache_path.read_text(encoding="utf-8"))
                return d if isinstance(d, dict) else None
            except (OSError, json.JSONDecodeError):
                return None

        if _is_test_or_disabled():
            disk = _read_disk()
            if disk:
                return {**disk, "source": "disk_cache", "stale": True}
            return {
                "ok": True,
                "source": "fallback",
                "stale": True,
                "usd_idr": 16000.0,
                "assets": [
                    {"symbol": "BTC", "name": "Bitcoin", "kind": "crypto", "price_usd": 60000.0, "price_idr": 960000000, "change_24h": 0.0},
                    {"symbol": "ETH", "name": "Ethereum", "kind": "crypto", "price_usd": 2500.0, "price_idr": 40000000, "change_24h": 0.0},
                    {"symbol": "SOL", "name": "Solana", "kind": "crypto", "price_usd": 140.0, "price_idr": 2240000, "change_24h": 0.0},
                    {"symbol": "XAU", "name": "Gold Spot", "kind": "gold", "price_usd": 2650.0, "price_idr": 1363000, "unit_idr": "/gram", "change_24h": 0.0},
                ],
                "checked_at": _now_wib_str(),
            }

        usd_idr = 16000.0
        cg_data: dict[str, Any] = {}
        indodax_tickers: dict[str, Any] = {}
        xau_usd = 0.0
        sources_used: list[str] = []

        async with httpx.AsyncClient(timeout=7.0, headers={"User-Agent": "aoi/1.0"}) as client:
            async def _get_json(url: str) -> Any:
                try:
                    r = await client.get(url)
                    if r.status_code == 200:
                        return r.json()
                except Exception:
                    return None
                return None

            cg_res, ind_res, gold_res, er_res = await asyncio.gather(
                _get_json("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,solana,pax-gold,tether-gold&vs_currencies=usd,idr&include_24hr_change=true"),
                _get_json("https://indodax.com/api/summaries"),
                _get_json("https://api.gold-api.com/price/XAU"),
                _get_json("https://open.er-api.com/v6/latest/USD"),
            )

        if isinstance(er_res, dict) and (er_res.get("rates") or {}).get("IDR"):
            usd_idr = float(er_res["rates"]["IDR"])
            sources_used.append("exchangerate-api")
        if isinstance(cg_res, dict) and cg_res:
            cg_data = cg_res
            sources_used.append("coingecko")
        if isinstance(ind_res, dict) and isinstance(ind_res.get("tickers"), dict):
            indodax_tickers = ind_res["tickers"]
            sources_used.append("indodax")
            if usd_idr == 16000.0 and isinstance(indodax_tickers.get("usdt_idr"), dict):
                try:
                    usd_idr = float(indodax_tickers["usdt_idr"]["last"])
                except (KeyError, ValueError, TypeError):
                    pass
        if isinstance(gold_res, dict) and gold_res.get("price"):
            xau_usd = float(gold_res["price"])
            sources_used.append("gold-api")

        assets: list[dict[str, Any]] = []
        for sym, name, cg_id, ind_key in (
            ("BTC", "Bitcoin", "bitcoin", "btc_idr"),
            ("ETH", "Ethereum", "ethereum", "eth_idr"),
            ("SOL", "Solana", "solana", "sol_idr"),
        ):
            cg = cg_data.get(cg_id) if isinstance(cg_data.get(cg_id), dict) else {}
            ind = indodax_tickers.get(ind_key) if isinstance(indodax_tickers.get(ind_key), dict) else {}
            p_idr = int(float(ind["last"])) if ind.get("last") else int(float(cg.get("idr") or 0))
            p_usd = float(cg.get("usd") or 0) or (round(p_idr / usd_idr, 2) if p_idr and usd_idr else 0.0)
            chg = round(float(cg.get("usd_24h_change") or 0.0), 2)
            if p_usd > 0 or p_idr > 0:
                assets.append(
                    {
                        "symbol": sym,
                        "name": name,
                        "kind": "crypto",
                        "price_usd": round(p_usd, 2),
                        "price_idr": p_idr,
                        "change_24h": chg,
                    }
                )

        # Gold XAU (spot price USD/oz + calculated IDR/gram; fallback to pax-gold/tether-gold if gold-api fails)
        gold_cg = (
            cg_data.get("pax-gold")
            if isinstance(cg_data.get("pax-gold"), dict)
            else (cg_data.get("tether-gold") if isinstance(cg_data.get("tether-gold"), dict) else {})
        )
        if xau_usd <= 0 and gold_cg.get("usd"):
            xau_usd = float(gold_cg["usd"])
        gold_chg = round(float(gold_cg.get("usd_24h_change") or 0.0), 2)
        if xau_usd > 0:
            idr_per_gram = int(round((xau_usd * usd_idr) / 31.1034768))
            assets.append(
                {
                    "symbol": "XAU",
                    "name": "Gold Spot",
                    "kind": "gold",
                    "price_usd": round(xau_usd, 2),
                    "price_idr": idr_per_gram,
                    "unit_idr": "/gram",
                    "change_24h": gold_chg,
                }
            )

        if not assets:
            disk = _read_disk()
            if disk:
                return {**disk, "source": "disk_cache_fallback", "stale": True}
            return {
                "ok": False,
                "source": "offline",
                "stale": True,
                "usd_idr": usd_idr,
                "assets": [],
                "checked_at": _now_wib_str(),
            }

        payload = {
            "ok": True,
            "source": "+".join(sources_used) or "live",
            "stale": False,
            "usd_idr": round(usd_idr, 1),
            "assets": assets,
            "checked_at": _now_wib_str(),
        }
        self._markets_cache = payload
        self._markets_cache_ts = now_ts
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError:
            pass
        return payload

    def get_status_snapshot(self) -> dict[str, Any]:
        knowledge_statistics = self.get_knowledge_statistics()
        conn = self._connect()
        try:
            node_limit = 500
            nodes = self.list_nodes(limit=node_limit)
            feeds = [dict(r) for r in conn.execute("SELECT * FROM feed_breakers ORDER BY category, feed_id").fetchall()]
            batches = [dict(r) for r in conn.execute("SELECT * FROM intel_batches ORDER BY rowid DESC LIMIT 8").fetchall()]
            watchlists = [dict(r) for r in conn.execute("SELECT * FROM watchlists ORDER BY id").fetchall()]
            cli_runs = [dict(r) for r in conn.execute("SELECT * FROM cli_runs ORDER BY last_run_at DESC").fetchall()]
            episodes = [dict(r) for r in conn.execute("SELECT * FROM episodes ORDER BY id DESC LIMIT 10").fetchall()]
            affinity = [dict(r) for r in conn.execute("SELECT * FROM topic_affinity ORDER BY score DESC").fetchall()]
            alerts = [dict(r) for r in conn.execute("SELECT * FROM alerts_log ORDER BY id DESC LIMIT 16").fetchall()]
            unacked_row = conn.execute("SELECT COUNT(*) AS cnt FROM alerts_log WHERE acknowledged = 0").fetchone()
            unacked_alerts_count = int(unacked_row["cnt"] if unacked_row else 0)
            hardware_targets = [dict(r) for r in conn.execute("SELECT * FROM hardware_targets ORDER BY id").fetchall()]
            counts_by_cat: dict[str, dict[str, int]] = {
                c: {"verified": 0, "candidate": 0, "contested": 0, "total": 0}
                for c in CATEGORIES
            }
            for row in conn.execute(
                f"""
                SELECT category, status, COUNT(*) AS count FROM canonical_nodes
                WHERE status != 'archived'
                  AND {_freshness_clause('canonical_nodes')}
                GROUP BY category, status
                """,
                (_now_wib_str(),),
            ).fetchall():
                bucket = counts_by_cat.setdefault(str(row["category"]), {"verified": 0, "candidate": 0, "contested": 0, "total": 0})
                count = int(row["count"])
                bucket["total"] += count
                if str(row["status"]) in bucket:
                    bucket[str(row["status"])] += count
        finally:
            conn.close()

        # Also list active CLI binaries present on workspace
        bin_dir = self.workspace_dir / "bin"
        cli_map = {r["cli_name"]: r for r in cli_runs}
        cli_catalog: list[dict[str, Any]] = []
        expected_clis = [
            "friday-doctor",
            "friday-sentinel",
            "friday-verify",
            "friday-council",
            "friday-sim",
            "friday-research",
            "friday-learn",
            "friday-graph",
            "gameradar",
            "ghradar",
            "kulon",
        ]
        for cname in expected_clis:
            cpath = bin_dir / cname
            run_info = cli_map.get(cname)
            cli_catalog.append(
                {
                    "name": cname,
                    "installed": cpath.is_file() or bool(shutil.which(cname)),
                    "last_run_at": run_info["last_run_at"] if run_info else None,
                    "duration_ms": run_info["duration_ms"] if run_info else None,
                    "exit_code": run_info["exit_code"] if run_info else None,
                    "status": run_info["status"] if run_info else "standby",
                    "summary": run_info["summary"] if run_info else "Ready",
                }
            )

        db_size_kb = round(self.db_path.stat().st_size / 1024, 1) if self.db_path.is_file() else 0.0
        return {
            "ok": True,
            "guard": check_resource_guard(),
            "progress": dict(self.live_progress),
            "db_size_kb": db_size_kb,
            "knowledge_statistics": knowledge_statistics,
            "retention_policies": self.get_retention_policies(),
            "nodes_total": knowledge_statistics["canonical"]["active"],
            "nodes_limit": 500,
            "nodes_complete": len(nodes) >= knowledge_statistics["canonical"]["active"],
            "category_stats": [
                {"category": cat, **stats}
                for cat, stats in counts_by_cat.items()
            ],
            "nodes": nodes,
            "feeds": feeds,
            "batches": batches,
            "watchlists": watchlists,
            "episodes": episodes,
            "affinity": affinity,
            "clis": cli_catalog,
            "alerts": alerts,
            "unacked_alerts_count": unacked_alerts_count,
            "hardware_targets": hardware_targets,
            "digest": self.get_daily_digest(force=False),
            "morning_brief": self.generate_morning_brief(force=False, notify=False),
            "systemd_timer": self.get_systemd_timer_status(),
        }
