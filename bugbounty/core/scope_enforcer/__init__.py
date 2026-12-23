"""Deterministic fail-closed ScopeEnforcer — completely independent of LLM decisions.

Hardened against:
- Backslash / userinfo (@) URL parser confusion
- Decimal, hex, and octal obfuscated IPv4 literals (e.g. 2130706433, 0x7f000001, 0177.0.0.1)
- IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1)
- IDN / Unicode normalization (IDNA punycode canonicalization)
- Private, loopback, link-local, multicast, unspecified, and cloud metadata IPs
- Cross-host redirect chains
- Out-of-scope precedence (out-of-scope always overrides in-scope)
- Third-party SaaS boundaries unless explicitly exact-listed
"""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import urlparse

from bugbounty.core.models import PolicyDecision

_COMMON_THIRD_PARTY_HOSTS = (
    "zendesk.com",
    "intercom.io",
    "hubspot.com",
    "salesforce.com",
    "shopify.com",
    "wordpress.com",
    "medium.com",
    "github.io",
    "statuspage.io",
    "freshdesk.com",
)

_METADATA_IPS = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),
        ipaddress.ip_address("100.100.100.200"),
    }
)


def _has_url_confusion(raw: str) -> bool:
    if not raw:
        return True
    if any(ch in raw for ch in ("\\", "\x00", "\r", "\n", "\t", " ")):
        return True
    if "://" in raw:
        parsed = urlparse(raw)
        if parsed.username is not None or parsed.password is not None:
            return True
    elif "@" in raw.split("/", 1)[0]:
        return True
    return False


def _canonicalize_idn(host: str) -> str:
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        return ""
    if any(ord(c) > 127 for c in h):
        try:
            h = h.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return ""
    return h


def _parse_obfuscated_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse standard IPv4/IPv6, IPv4-mapped IPv6, and integer/hex/octal IPv4 forms."""
    clean = host.strip("[]")
    try:
        ip = ipaddress.ip_address(clean)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        return ip
    except ValueError:
        pass
    # Catch decimal (2130706433), hex (0x7f000001), octal (0177.0.0.1) IPv4 literals
    if re.match(r"^(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}$", clean, re.IGNORECASE):
        try:
            packed = socket.inet_aton(clean)
            return ipaddress.IPv4Address(packed)
        except OSError:
            pass
    return None


def extract_host(target: str) -> str:
    raw = (target or "").strip()
    if _has_url_confusion(raw):
        return ""
    if "://" in raw:
        parsed = urlparse(raw)
        host = parsed.hostname or ""
    else:
        host = raw.split("/", 1)[0]
        if host.startswith("["):
            host = host.split("]", 1)[0] + "]"
        elif host.count(":") == 1:
            host = host.split(":", 1)[0]
        host = host.strip("[]")
    return _canonicalize_idn(host)


def _normalize_pattern(pattern: str) -> str:
    p = (pattern or "").strip().lower()
    if "://" in p:
        p = urlparse(p).hostname or p
    p = p.split("/", 1)[0]
    if p.startswith("["):
        p = p.split("]", 1)[0].strip("[]")
    elif p.count(":") == 1:
        p = p.split(":", 1)[0]
    return _canonicalize_idn(p)


def host_matches_pattern(host: str, pattern: str, *, include_apex_for_wildcard: bool = False) -> bool:
    h = extract_host(host)
    p = _normalize_pattern(pattern)
    if not h or not p:
        return False
    if p.startswith("*."):
        suffix = p[2:]
        if not suffix or "." not in suffix:
            return False
        if include_apex_for_wildcard and h == suffix:
            return True
        return h.endswith("." + suffix)
    if "/" in pattern and "://" not in pattern:
        try:
            net = ipaddress.ip_network(pattern.strip(), strict=False)
            ip = _parse_obfuscated_ip(h)
            return ip is not None and ip in net
        except ValueError:
            pass
    return h == p


class ScopeEnforcer:
    """Fail-closed scope validator checking target hosts against explicit policy lists."""

    def check_target(
        self,
        *,
        target: str,
        in_scope: list[str],
        out_of_scope: list[str],
        is_local_lab: bool = False,
    ) -> PolicyDecision:
        raw = (target or "").strip()
        if _has_url_confusion(raw):
            return PolicyDecision(
                allowed=False,
                reason="Rejected malformed URL (whitespace, backslash, control char, or userinfo '@').",
                risk_level="high",
                checks={"no_url_confusion": False},
            )

        if "://" in raw and urlparse(raw).scheme.lower() not in {"http", "https"}:
            return PolicyDecision(
                allowed=False,
                reason="Only http/https schemes are allowed.",
                risk_level="high",
                checks={"safe_scheme": False},
            )

        host = extract_host(raw)
        if not host or ".." in host:
            return PolicyDecision(
                allowed=False,
                reason="Empty, invalid IDN, or unparseable target host (fail-closed).",
                risk_level="high",
                checks={"valid_host": False},
            )

        if not re.match(r"^[a-z0-9._:\-]+$", host):
            return PolicyDecision(
                allowed=False,
                reason=f"Host '{host}' contains disallowed characters.",
                risk_level="high",
                checks={"safe_host_chars": False},
            )

        parsed_ip = _parse_obfuscated_ip(host)

        # Reject private/loopback/metadata/Tailscale/obfuscated IPs unless explicitly a local_lab program
        if not is_local_lab:
            if host in {"localhost"} or host.endswith(".local") or host.endswith(".localhost"):
                return PolicyDecision(
                    allowed=False,
                    reason=f"Loopback/local target '{host}' denied for non-lab program.",
                    risk_level="high",
                    checks={"not_loopback": False},
                )
            if parsed_ip is not None:
                if (
                    parsed_ip in _METADATA_IPS
                    or parsed_ip.is_private
                    or parsed_ip.is_loopback
                    or parsed_ip.is_link_local
                    or parsed_ip.is_multicast
                    or parsed_ip.is_reserved
                    or parsed_ip.is_unspecified
                    or (isinstance(parsed_ip, ipaddress.IPv4Address) and parsed_ip in ipaddress.ip_network("100.64.0.0/10"))
                ):
                    return PolicyDecision(
                        allowed=False,
                        reason=f"Private, loopback, metadata, or reserved IP '{host}' (resolved {parsed_ip}) denied for non-lab program.",
                        risk_level="high",
                        checks={"not_private_ip": False},
                    )
            if any(host == tp or host.endswith("." + tp) for tp in _COMMON_THIRD_PARTY_HOSTS):
                explicit_exact = any(_normalize_pattern(p) == host and not p.strip().startswith("*.") for p in in_scope)
                if not explicit_exact:
                    return PolicyDecision(
                        allowed=False,
                        reason=f"Likely third-party SaaS host '{host}' blocked unless explicitly exact-listed in scope.",
                        risk_level="high",
                        checks={"not_third_party": False},
                    )
        else:
            is_loopback_name = host in {"localhost"}
            is_loopback_ip = parsed_ip is not None and parsed_ip.is_loopback
            if not (is_loopback_name or is_loopback_ip):
                return PolicyDecision(
                    allowed=False,
                    reason=f"Local lab program may only target loopback hosts (got '{host}').",
                    risk_level="high",
                    checks={"loopback_only_lab": False},
                )

        # Out-of-scope ALWAYS wins over in-scope (and wildcard exclusions also cover apex)
        for pat in out_of_scope:
            if host_matches_pattern(host, pat, include_apex_for_wildcard=True):
                return PolicyDecision(
                    allowed=False,
                    reason=f"Target '{host}' matches explicit out-of-scope rule '{pat}'.",
                    risk_level="high",
                    matched_rule=pat,
                    checks={"valid_host": True, "not_out_of_scope": False},
                )

        for pat in in_scope:
            if host_matches_pattern(host, pat, include_apex_for_wildcard=False):
                return PolicyDecision(
                    allowed=True,
                    reason=f"Target '{host}' matches in-scope rule '{pat}'.",
                    risk_level="low",
                    matched_rule=pat,
                    checks={"valid_host": True, "not_out_of_scope": True, "in_scope": True},
                )

        return PolicyDecision(
            allowed=False,
            reason=f"Target '{host}' is not covered by any explicit in-scope rule (fail-closed).",
            risk_level="high",
            checks={"valid_host": True, "not_out_of_scope": True, "in_scope": False},
        )

    def validate_redirect_chain(
        self,
        *,
        urls: list[str],
        in_scope: list[str],
        out_of_scope: list[str],
        is_local_lab: bool = False,
    ) -> PolicyDecision:
        """Verify every hop in a redirect chain stays strictly inside authorized scope."""
        if not urls:
            return PolicyDecision(allowed=False, reason="Empty redirect chain (fail-closed).", risk_level="high")
        for idx, hop in enumerate(urls):
            dec = self.check_target(
                target=hop,
                in_scope=in_scope,
                out_of_scope=out_of_scope,
                is_local_lab=is_local_lab,
            )
            if not dec.allowed:
                return PolicyDecision(
                    allowed=False,
                    reason=f"Redirect hop {idx} blocked: {dec.reason}",
                    risk_level="high",
                    matched_rule=dec.matched_rule,
                    checks={**dec.checks, "redirect_chain_safe": False},
                )
        return PolicyDecision(
            allowed=True,
            reason=f"All {len(urls)} redirect hops verified in-scope.",
            risk_level="low",
            checks={"redirect_chain_safe": True},
        )
