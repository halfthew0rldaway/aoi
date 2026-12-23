"""Secret, credential, token, and PII redaction utilities.

Applied to logs, evidence artifacts, generated reports, and summaries
returned to the general Friday conversation layer.
"""

from __future__ import annotations

import re
from typing import Any

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"(?i)(authorization\s*:\s*basic\s+)[A-Za-z0-9+/=]{6,}"), r"\1[REDACTED_BASIC_AUTH]"),
    (re.compile(r"(?i)((?:x-api-key|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passwd|secret)\s*[\"']?\s*[:=]\s*[\"']?)([^\"'\s&,;]{6,})"), r"\1[REDACTED_SECRET]"),
    (re.compile(r"(?i)(cookie\s*:\s*)([^\r\n]+)"), r"\1[REDACTED_COOKIE]"),
    (re.compile(r"(?i)(set-cookie\s*:\s*)([^\r\n]+)"), r"\1[REDACTED_SET_COOKIE]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}\b"), "[REDACTED_JWT]"),
    (re.compile(r"\b(?:sk|pk|ghp|gho|glpat|AKIA)[A-Za-z0-9_-]{12,}\b"), "[REDACTED_KEY]"),
)


def redact_text(text: str) -> str:
    if not text:
        return text
    out = text
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out


def redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact_value(v) for v in value]
    if isinstance(value, dict):
        sensitive_keys = {"password", "passwd", "token", "access_token", "refresh_token", "api_key", "secret", "cookie", "authorization", "private_key"}
        out: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).strip().lower() in sensitive_keys and isinstance(v, str) and v:
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_value(v)
        return out
    return value
