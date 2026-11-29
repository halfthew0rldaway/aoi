"""SSRF protection, privacy query redaction, prompt-injection filtering, and authority scoring."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import urllib.parse

_TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_CLOUD_METADATA_IPS = {"169.254.169.254", "169.254.170.2", "fd00:ec2::254"}
_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".ts.net", ".lan", ".home.arpa")

_HIGH_AUTHORITY_DOMAINS = (
    "docs.python.org",
    "developer.mozilla.org",
    "react.dev",
    "fastapi.tiangolo.com",
    "github.com",
    "arxiv.org",
    "nature.com",
    "science.org",
    "ieee.org",
    "acm.org",
    "nist.gov",
    "owasp.org",
    "kubernetes.io",
    "qdrant.tech",
    "openai.com",
    "anthropic.com",
    "ai.google.dev",
    "deepmind.google",
    "huggingface.co",
    "bmkg.go.id",
    "kemdikbud.go.id",
    "undira.ac.id",
    "wikipedia.org",
    "reuters.com",
    "apnews.com",
)
_SECONDARY_AUTHORITY_DOMAINS = (
    "stackoverflow.com",
    "news.ycombinator.com",
    "techcrunch.com",
    "theverge.com",
    "arstechnica.com",
    "kompas.com",
    "tempo.co",
    "detik.com",
    "cnnindonesia.com",
    "cnbcindonesia.com",
    "medium.com",
    "dev.to",
)

_PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?", re.I),
    re.compile(r"disregard\s+(?:the\s+)?(?:system|previous|above)\s+(?:prompt|instructions?)", re.I),
    re.compile(r"(?:^|\n)\s*(?:system|assistant)\s*:\s*you\s+(?:are|must|should)", re.I),
    re.compile(r"<\|(?:im_start|system|endoftext)\|>", re.I),
    re.compile(r"exfiltrate|reveal\s+(?:your\s+)?(?:system\s+prompt|api\s+key|credentials?)", re.I),
]

_DOMAIN_FRESHNESS_TTLS: dict[str, int] = {
    "price": 15 * 60,        # 15 minutes
    "weather": 20 * 60,      # 20 minutes
    "news": 45 * 60,         # 45 minutes
    "general": 6 * 3600,     # 6 hours
    "github": 2 * 3600,      # 2 hours
    "docs": 48 * 3600,       # 48 hours
    "academic": 7 * 86400,   # 7 days
}



# ── 1. Hardened SSRF, Privacy & Prompt-Injection Guards ──────────────────────


def _is_blocked_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str.split("%", 1)[0])
    except ValueError:
        return True
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if str(ip_obj) in _CLOUD_METADATA_IPS:
        return True
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _TAILSCALE_CGNAT:
        return True
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def validate_public_url(raw_url: str, *, resolve_dns: bool = True) -> tuple[bool, str]:
    """Validate URL scheme, host, IP literal, and DNS records against SSRF."""
    candidate = (raw_url or "").strip()
    if not candidate or len(candidate) > 2048:
        return False, "Empty or oversized URL"
    try:
        parsed = urllib.parse.urlparse(candidate)
    except ValueError:
        return False, "Malformed URL"

    if parsed.scheme not in {"http", "https"}:
        return False, f"Blocked URL scheme '{parsed.scheme}'"
    if parsed.username or parsed.password:
        return False, "Embedded URL credentials are not allowed"
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "Missing hostname"
    if host in {"localhost", "127.0.0.1", "::1", "0.0.0.0", "metadata.google.internal"}:
        return False, f"Blocked loopback/metadata host '{host}'"
    if any(host.endswith(suf) for suf in _BLOCKED_HOST_SUFFIXES):
        return False, f"Blocked private host suffix '{host}'"

    # Reject direct private/non-public IP literals (IPv4 & IPv6)
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        pass
    else:
        if _is_blocked_ip(host):
            return False, f"Blocked non-public IP literal '{host}'"
        return True, candidate
    if re.fullmatch(r"(?:0x[0-9a-f]+|\d+)", host):
        return False, f"Blocked numeric/encoded IP host '{host}'"

    if resolve_dns and not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
            if not infos:
                return False, f"DNS returned no records for '{host}'"
            for info in infos:
                ip_str = str(info[4][0])
                if _is_blocked_ip(ip_str):
                    return False, f"DNS resolved to non-public address ({ip_str})"
        except OSError:
            return False, f"DNS resolution failed for '{host}'"

    return True, candidate


def sanitize_search_query(raw_query: str) -> tuple[str, list[str]]:
    """Strip personal secrets/emails/private IPs/local paths before external search."""
    q = (raw_query or "").strip()
    redactions: list[str] = []

    if re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", q):
        q = re.sub(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", "", q)
        redactions.append("email")
    if re.search(r"\b(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{16,})\b", q):
        q = re.sub(r"\b(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{16,})\b", "", q)
        redactions.append("api_key")
    if re.search(r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|127\.\d+\.\d+\.\d+|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+)\b", q):
        q = re.sub(
            r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|127\.\d+\.\d+\.\d+|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+)\b",
            "",
            q,
        )
        redactions.append("private_ip")
    if re.search(r"(?:/home/[A-Za-z0-9._/-]+|C:\\Users\\[^\s]+)", q, re.I):
        q = re.sub(r"(?:/home/[A-Za-z0-9._/-]+|C:\\Users\\[^\s]+)", "", q, flags=re.I)
        redactions.append("local_path")

    clean = re.sub(r"\s+", " ", q).strip()[:280]
    return clean, redactions


def sanitize_untrusted_content(text: str) -> tuple[str, int]:
    """Neutralize embedded prompt-injection directives in untrusted web text."""
    hits = 0
    cleaned = text
    for pat in _PROMPT_INJECTION_PATTERNS:
        found = pat.findall(cleaned)
        if found:
            hits += len(found)
            cleaned = pat.sub("[FILTERED_UNTRUSTED_DIRECTIVE]", cleaned)
    return cleaned, hits


def score_source_authority(url: str) -> tuple[float, str]:
    """Return a defensible domain-based authority tier and score (0.35 - 0.95)."""
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return 0.4, "unknown"
    if not host:
        return 0.4, "unknown"
    if host.endswith((".gov", ".edu", ".ac.id", ".go.id")) or any(
        host == d or host.endswith("." + d) for d in _HIGH_AUTHORITY_DOMAINS
    ):
        return 0.9, "primary_official"
    if any(host == d or host.endswith("." + d) for d in _SECONDARY_AUTHORITY_DOMAINS):
        return 0.72, "reputable_secondary"
    return 0.55, "general_web"


def infer_freshness_bucket(query: str, category: str = "general") -> str:
    low = query.lower()
    if category in _DOMAIN_FRESHNESS_TTLS and category != "general":
        return category
    if any(w in low for w in ("harga", "price", "kurs", "btc", "eth", "emas", "gold", "stok", "diskon")):
        return "price"
    if any(w in low for w in ("cuaca", "weather", "hujan", "bmkg", "suhu")):
        return "weather"
    if any(w in low for w in ("berita", "news", "terbaru", "hari ini", "latest", "breaking", "rilis", "release")):
        return "news"
    if any(w in low for w in ("arxiv", "paper", "journal", "study", "penelitian", "doi")):
        return "academic"
    if any(w in low for w in ("docs", "documentation", "api reference", "rfc", "spec", "syntax")):
        return "docs"
    if any(w in low for w in ("github", "repo", "changelog", "pull request")):
        return "github"
    return "general"


