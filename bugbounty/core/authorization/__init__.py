"""Deterministic AuthorizationGuard — authoritative regardless of LLM instructions."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bugbounty.core.models import AuthorizationRecord, PolicyDecision, Program
from bugbounty.core.policy_engine import FORBIDDEN_OPERATIONS
from bugbounty.core.scope_enforcer import ScopeEnforcer
from bugbounty.core.store import BugBountyStore


def _is_expired(expires_at: str) -> bool:
    raw = (expires_at or "").strip()
    if not raw:
        return False
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt <= datetime.now(timezone.utc)
    except ValueError:
        # Unparseable expiry fails closed
        return True


class AuthorizationGuard:
    """Enforces scope, policy, rate limits, approval, and forbidden operations.

    Always fails closed and logs every decision to the isolated audit_log.
    """

    def __init__(self, store: BugBountyStore, scope_enforcer: ScopeEnforcer | None = None) -> None:
        self.store = store
        self.scope = scope_enforcer or ScopeEnforcer()

    def evaluate(
        self,
        *,
        program: Program,
        auth: AuthorizationRecord | None,
        action: str,
        target: str,
        http_method: str = "GET",
        requested_rps: float = 1.0,
        active: bool = False,
        actor: str = "friday",
        llm_override_requested: bool = False,
    ) -> PolicyDecision:
        checks: dict[str, bool] = {}

        # LLM instructions NEVER override deterministic policy checks
        if llm_override_requested:
            decision = PolicyDecision(
                allowed=False,
                reason="LLM override attempts are strictly forbidden; policy engine is authoritative.",
                risk_level="critical",
                checks={"no_llm_override": False},
            )
            self._audit(program.id, action, target, actor, decision, {"http_method": http_method})
            return decision

        action_norm = (action or "").strip().lower()
        if action_norm in FORBIDDEN_OPERATIONS:
            decision = PolicyDecision(
                allowed=False,
                reason=f"Operation '{action_norm}' is permanently forbidden by baseline policy.",
                risk_level="critical",
                checks={"not_forbidden": False},
            )
            self._audit(program.id, action_norm, target, actor, decision)
            return decision
        checks["not_forbidden"] = True

        if auth is None or not auth.authorized:
            decision = PolicyDecision(
                allowed=False,
                reason=f"Program '{program.handle}' has no active authorization record (fail-closed).",
                risk_level="high",
                requires_human_approval=True,
                checks={**checks, "program_authorized": False},
            )
            self._audit(program.id, action_norm, target, actor, decision)
            return decision
        checks["program_authorized"] = True

        if _is_expired(auth.expires_at):
            decision = PolicyDecision(
                allowed=False,
                reason=f"Authorization for '{program.handle}' is expired or invalid ({auth.expires_at}).",
                risk_level="high",
                requires_human_approval=True,
                checks={**checks, "not_expired": False},
            )
            self._audit(program.id, action_norm, target, actor, decision)
            return decision
        checks["not_expired"] = True

        scope_decision = self.scope.check_target(
            target=target,
            in_scope=program.in_scope,
            out_of_scope=program.out_of_scope,
            is_local_lab=(program.program_type == "local_lab"),
        )
        checks.update(scope_decision.checks)
        if not scope_decision.allowed:
            self._audit(program.id, action_norm, target, actor, scope_decision)
            return scope_decision

        method_upper = (http_method or "GET").strip().upper()
        allowed_methods = {m.upper() for m in (auth.allowed_methods or ["GET", "HEAD", "OPTIONS"])}
        if method_upper not in allowed_methods:
            decision = PolicyDecision(
                allowed=False,
                reason=f"HTTP method '{method_upper}' is not authorized (allowed: {sorted(allowed_methods)}).",
                risk_level="high",
                checks={**checks, "method_allowed": False},
            )
            self._audit(program.id, action_norm, target, actor, decision)
            return decision
        checks["method_allowed"] = True

        effective_max_rps = min(float(auth.max_requests_per_second), float(program.rate_limit_rps), 5.0)
        if float(requested_rps) > effective_max_rps:
            decision = PolicyDecision(
                allowed=False,
                reason=f"Requested rate {requested_rps} rps exceeds authorized cap {effective_max_rps} rps.",
                risk_level="medium",
                checks={**checks, "rate_within_limit": False},
            )
            self._audit(program.id, action_norm, target, actor, decision)
            return decision
        checks["rate_within_limit"] = True

        if active:
            if program.automation_policy == "prohibited":
                decision = PolicyDecision(
                    allowed=False,
                    reason="Program policy prohibits automated/AI-assisted active testing.",
                    risk_level="high",
                    checks={**checks, "automation_permitted": False},
                )
                self._audit(program.id, action_norm, target, actor, decision)
                return decision
            if not auth.active_testing_approved:
                decision = PolicyDecision(
                    allowed=False,
                    reason="Active testing requires explicit human approval before execution.",
                    risk_level="high",
                    requires_human_approval=True,
                    checks={**checks, "active_approved": False},
                )
                self._audit(program.id, action_norm, target, actor, decision)
                return decision
            checks["active_approved"] = True

        decision = PolicyDecision(
            allowed=True,
            reason=f"Authorized: {scope_decision.reason}",
            risk_level="medium" if active else "low",
            checks=checks,
            matched_rule=scope_decision.matched_rule,
        )
        self._audit(program.id, action_norm, target, actor, decision, {"http_method": method_upper, "active": active})
        return decision

    def _audit(
        self,
        program_id: str,
        action: str,
        target: str,
        actor: str,
        decision: PolicyDecision,
        meta: dict[str, Any] | None = None,
    ) -> None:
        self.store.log_audit(
            program_id=program_id,
            action=action,
            target=target,
            actor=actor,
            allowed=decision.allowed,
            reason=decision.reason,
            metadata={**(meta or {}), "risk_level": decision.risk_level, "checks": decision.checks},
        )
