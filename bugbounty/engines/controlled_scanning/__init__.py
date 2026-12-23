"""Controlled Scanning Engine — policy-gated, rate-limited, stop-condition safe runner."""

from __future__ import annotations

import json
from typing import Any

from bugbounty.core.authorization import AuthorizationGuard
from bugbounty.core.models import AuthorizationRecord, Program, new_id, utc_now_iso
from bugbounty.core.store import BugBountyStore


class ControlledScanner:
    """Executes only explicitly authorized, rate-bounded checks.

    Never performs destructive, DoS, credential-stuffing, or unapproved active scans.
    """

    def __init__(self, store: BugBountyStore, auth_guard: AuthorizationGuard) -> None:
        self.store = store
        self.auth_guard = auth_guard

    def run_controlled_check(
        self,
        *,
        program: Program,
        auth: AuthorizationRecord | None,
        target_asset: str,
        mode: str = "passive_inventory",
        http_method: str = "GET",
        requested_rps: float = 1.0,
        active: bool = False,
        actor: str = "human_approved",
        llm_override_requested: bool = False,
        session_id: str = "",
    ) -> dict[str, Any]:
        decision = self.auth_guard.evaluate(
            program=program,
            auth=auth,
            action=f"scan:{mode}",
            target=target_asset,
            http_method=http_method,
            requested_rps=requested_rps,
            active=active,
            actor=actor,
            llm_override_requested=llm_override_requested,
        )
        run_id = new_id("scan")
        if not decision.allowed:
            self._persist_run(
                run_id=run_id,
                program_id=program.id,
                session_id=session_id,
                mode=mode,
                target_asset=target_asset,
                status="blocked",
                request_count=0,
                stop_reason=decision.reason,
                results=[],
            )
            return {
                "run_id": run_id,
                "status": "blocked",
                "allowed": False,
                "reason": decision.reason,
                "requires_human_approval": decision.requires_human_approval,
                "checks": decision.checks,
            }

        # Safe non-destructive execution plan (no blind exploit spraying)
        results = [
            {
                "check": mode,
                "target": target_asset,
                "method": http_method.upper(),
                "effective_rps_cap": min(float(requested_rps), float(program.rate_limit_rps)),
                "status": "planned_safe",
                "note": "Authorization verified. Scanner output is NEVER automatically promoted to confirmed vulnerability.",
            }
        ]
        self._persist_run(
            run_id=run_id,
            program_id=program.id,
            session_id=session_id,
            mode=mode,
            target_asset=target_asset,
            status="completed_safe",
            request_count=0,
            stop_reason="",
            results=results,
        )
        return {
            "run_id": run_id,
            "status": "completed_safe",
            "allowed": True,
            "reason": decision.reason,
            "results": results,
        }

    def list_runs(self, program_id: str = "", limit: int = 50) -> list[dict[str, Any]]:
        capped = max(1, min(int(limit), 200))
        with self.store.connect() as conn:
            if program_id:
                rows = conn.execute(
                    "SELECT * FROM scan_runs WHERE program_id=? ORDER BY created_at DESC LIMIT ?",
                    (program_id, capped),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM scan_runs ORDER BY created_at DESC LIMIT ?",
                    (capped,),
                ).fetchall()
        return [
            {
                "id": r["id"],
                "program_id": r["program_id"],
                "session_id": r["session_id"],
                "mode": r["mode"],
                "target_asset": r["target_asset"],
                "status": r["status"],
                "request_count": r["request_count"],
                "stop_reason": r["stop_reason"],
                "results": json.loads(r["results_json"] or "[]"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def _persist_run(
        self,
        *,
        run_id: str,
        program_id: str,
        session_id: str,
        mode: str,
        target_asset: str,
        status: str,
        request_count: int,
        stop_reason: str,
        results: list[dict[str, Any]],
    ) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO scan_runs (
                    id, program_id, session_id, mode, target_asset, status,
                    request_count, stop_reason, results_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, program_id, session_id, mode, target_asset,
                    status, request_count, stop_reason, json.dumps(results), utc_now_iso(),
                ),
            )
            conn.commit()
