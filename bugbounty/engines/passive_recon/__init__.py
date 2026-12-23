"""Passive Recon Engine — authorized asset inventory & public endpoint organization."""

from __future__ import annotations

import json
from typing import Any

from bugbounty.core.models import Asset, Program, new_id
from bugbounty.core.scope_enforcer import ScopeEnforcer
from bugbounty.core.store import BugBountyStore


class PassiveReconEngine:
    def __init__(self, store: BugBountyStore, scope_enforcer: ScopeEnforcer | None = None) -> None:
        self.store = store
        self.scope = scope_enforcer or ScopeEnforcer()

    def register_assets(
        self,
        *,
        program: Program,
        assets: list[str],
        technologies: list[str] | None = None,
        endpoints: list[str] | None = None,
        source: str = "passive_inventory",
    ) -> dict[str, Any]:
        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        techs = sorted({t.strip() for t in (technologies or []) if t.strip()})
        eps = sorted({e.strip() for e in (endpoints or []) if e.strip()})

        with self.store.connect() as conn:
            for raw in assets:
                val = (raw or "").strip()
                if not val:
                    continue
                decision = self.scope.check_target(
                    target=val,
                    in_scope=program.in_scope,
                    out_of_scope=program.out_of_scope,
                    is_local_lab=(program.program_type == "local_lab"),
                )
                if not decision.allowed:
                    rejected.append({"asset": val, "reason": decision.reason})
                    continue

                asset_type = "local_lab" if program.program_type == "local_lab" else (
                    "api" if "/api" in val or val.startswith("api.") else "web"
                )
                existing = conn.execute(
                    "SELECT id, technologies_json, endpoints_json FROM assets WHERE program_id=? AND value=?",
                    (program.id, val),
                ).fetchone()
                if existing:
                    merged_techs = sorted(set(json.loads(existing["technologies_json"] or "[]")) | set(techs))
                    merged_eps = sorted(set(json.loads(existing["endpoints_json"] or "[]")) | set(eps))
                    conn.execute(
                        "UPDATE assets SET technologies_json=?, endpoints_json=?, in_scope=1 WHERE id=?",
                        (json.dumps(merged_techs), json.dumps(merged_eps), existing["id"]),
                    )
                    asset_id = existing["id"]
                else:
                    asset_id = new_id("ast")
                    conn.execute(
                        """
                        INSERT INTO assets (
                            id, program_id, value, asset_type, in_scope,
                            technologies_json, endpoints_json, source, discovered_at
                        ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, datetime('now'))
                        """,
                        (asset_id, program.id, val, asset_type, json.dumps(techs), json.dumps(eps), source),
                    )
                accepted.append({"id": asset_id, "asset": val, "asset_type": asset_type, "in_scope": True})
            conn.commit()
        for item in rejected:
            self.store.log_audit(
                program_id=program.id,
                action="passive_recon_register",
                target=item["asset"],
                actor="passive_recon",
                allowed=False,
                reason=item["reason"],
            )
        return {"accepted": accepted, "rejected": rejected}

    def list_assets(self, program_id: str) -> list[Asset]:
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM assets WHERE program_id=? ORDER BY discovered_at DESC",
                (program_id,),
            ).fetchall()
        return [
            Asset(
                id=r["id"],
                program_id=r["program_id"],
                value=r["value"],
                asset_type=r["asset_type"],
                in_scope=bool(r["in_scope"]),
                technologies=json.loads(r["technologies_json"] or "[]"),
                endpoints=json.loads(r["endpoints_json"] or "[]"),
                classification=json.loads(r["classification_json"] or "{}"),
                source=r["source"],
                discovered_at=r["discovered_at"],
            )
            for r in rows
        ]
