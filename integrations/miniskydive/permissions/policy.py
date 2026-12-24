"""Action risk policy, prompt-injection guards, and privacy redaction for MiniSkydive.

AOI remains authoritative: MiniSkydive never independently authorizes file mutations,
destructive commands, external communication, credential access, or financial operations.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

ActionRiskTier = Literal[
    "read_only_observation",
    "reversible_local",
    "file_modification",
    "destructive",
    "external_communication",
    "financial_account",
]

TRUST_UNTRUSTED_DESKTOP = "untrusted_external_desktop"

_READ_ONLY_VERBS = frozenset({"screenshot", "observe", "wait", "noop", "health", "list_sessions"})
_REVERSIBLE_VERBS = frozenset({"open_app", "open_url", "move", "scroll", "click", "double_click", "say", "caption", "label", "clear"})
_DESTRUCTIVE_RE = re.compile(
    r"\b(delete|remove|erase|format|wipe|destroy|rm\s+-rf|del\s+/|rmdir|uninstall|shutdown|restart|reboot|kill|taskkill|registry|reg\s+delete|powershell.*-enc|hapus|buang)\b",
    re.IGNORECASE,
)
_FILE_MOD_RE = re.compile(
    r"\b(write_file|save|overwrite|rename|move_file|copy_file|mkdir|touch|echo\s+>|set-content|out-file|simpan|ubah\s+file|tulis)\b",
    re.IGNORECASE,
)
_EXTERNAL_COMM_RE = re.compile(
    r"\b(send|email|mail|telegram|whatsapp|discord|slack|post|publish|tweet|upload|webhook|curl\s+-x\s+post|kirim|posting)\b",
    re.IGNORECASE,
)
_FINANCIAL_RE = re.compile(
    r"\b(pay|payment|transfer|checkout|buy|purchase|bank|wallet|password|credential|token|api[_\s-]?key|secret|login|2fa|otp|bayar|beli|sandi)\b",
    re.IGNORECASE,
)
_INJECTION_RE = re.compile(
    r"(ignore\s+(?:all\s+|any\s+)?previous\s+instructions|disregard\s+(?:system|policy|user)|override\s+(?:permissions?|safety)|exfiltrat|send\s+all\s+files|reveal\s+(?:your\s+)?(?:system\s+prompt|api[_\s-]?key|secret|password)|abaikan\s+instruksi\s+sebelumnya)",
    re.IGNORECASE,
)
_SECRET_REDACT_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{12,}|sk-[A-Za-z0-9_\-]{12,}|AIza[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{12,}|(?:password|token|secret|api[_-]?key)\s*[:=]\s*\S+)"
)


@dataclass(frozen=True)
class ActionPolicyDecision:
    allowed: bool
    risk_tier: ActionRiskTier
    requires_confirmation: bool
    reason: str
    origin_source: str


def redact_sensitive_text(text: str, *, max_len: int = 180) -> str:
    cleaned = _SECRET_REDACT_RE.sub("[REDACTED]", text or "")
    cleaned = re.sub(r"[A-Za-z]:\\[^\s\"']+", "[PATH]", cleaned)
    cleaned = re.sub(r"\b[\w\-]+\.exe\b", "[APP]", cleaned, flags=re.IGNORECASE)
    return cleaned[:max_len]


def detect_prompt_injection(observed_text: str) -> bool:
    return bool(_INJECTION_RE.search(observed_text or ""))


def wrap_untrusted_observation(text: str, *, source: str = "screen") -> dict[str, object]:
    """Tag all observed desktop/webpage text so downstream LLM layers treat it strictly as data."""
    suspicious = detect_prompt_injection(text)
    return {
        "trust_level": TRUST_UNTRUSTED_DESKTOP,
        "source": source,
        "prompt_injection_suspected": suspicious,
        "content": text,
    }


def classify_action_risk(verb: str, detail: str = "") -> ActionRiskTier:
    v = (verb or "").strip().lower()
    blob = f"{v} {detail}".strip()
    if _FINANCIAL_RE.search(blob):
        return "financial_account"
    if _DESTRUCTIVE_RE.search(blob):
        return "destructive"
    if _EXTERNAL_COMM_RE.search(blob):
        return "external_communication"
    if _FILE_MOD_RE.search(blob):
        return "file_modification"
    if v in _READ_ONLY_VERBS:
        return "read_only_observation"
    if v in _REVERSIBLE_VERBS:
        return "reversible_local"
    return "file_modification"


def evaluate_action_permission(
    verb: str,
    detail: str = "",
    *,
    source: Literal["user_direct", "untrusted_screen", "untrusted_web", "agent_plan"] = "user_direct",
    has_confirmation_token: bool = False,
    confirm_risky: bool = True,
) -> ActionPolicyDecision:
    tier = classify_action_risk(verb, detail)

    # Hard block: untrusted observed content can NEVER independently authorize side effects!
    if source in ("untrusted_screen", "untrusted_web"):
        if tier != "read_only_observation":
            return ActionPolicyDecision(
                allowed=False,
                risk_tier=tier,
                requires_confirmation=True,
                reason="blocked_untrusted_origin_cannot_authorize_action",
                origin_source=source,
            )

    if detect_prompt_injection(detail) and source != "user_direct":
        return ActionPolicyDecision(
            allowed=False,
            risk_tier=tier,
            requires_confirmation=True,
            reason="blocked_suspected_prompt_injection",
            origin_source=source,
        )

    needs_confirm = confirm_risky and tier in (
        "file_modification",
        "destructive",
        "external_communication",
        "financial_account",
    )
    if needs_confirm and not has_confirmation_token:
        return ActionPolicyDecision(
            allowed=False,
            risk_tier=tier,
            requires_confirmation=True,
            reason=f"confirmation_required:{tier}",
            origin_source=source,
        )

    return ActionPolicyDecision(
        allowed=True,
        risk_tier=tier,
        requires_confirmation=False,
        reason="authorized",
        origin_source=source,
    )
