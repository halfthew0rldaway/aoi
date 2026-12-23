"""Program Intelligence Engine — discovery catalog, policy snapshots, and change tracking."""

from __future__ import annotations

import json
from typing import Any

from bugbounty.core.models import AuthorizationRecord, Program, new_id, utc_now_iso
from bugbounty.core.policy_engine import PolicyEngine
from bugbounty.core.store import BugBountyStore

PLATFORM_REFERENCES: dict[str, dict[str, Any]] = {
    "hackerone": {
        "name": "HackerOne",
        "policy_url": "https://docs.hackerone.com/en/articles/8369826-hackerone-s-core-in-scope-requirements",
        "ai_policy": "Hacker-in-the-loop required; autonomous submission and unverified AI noise prohibited.",
        "safe_harbor_standard": True,
    },
    "bugcrowd": {
        "name": "Bugcrowd",
        "policy_url": "https://www.bugcrowd.com/resources/levelup/bugcrowd-university-getting-started/",
        "ai_policy": "Follow program VRT and Safe Harbor terms; manual PoC required.",
        "safe_harbor_standard": True,
    },
    "intigriti": {
        "name": "Intigriti",
        "policy_url": "https://kb.intigriti.com/en/articles/8686214-rules-of-engagement",
        "ai_policy": "Respect per-program rate caps and custom header rules.",
        "safe_harbor_standard": True,
    },
    "yeswehack": {
        "name": "YesWeHack",
        "policy_url": "https://docs.yeswehack.com/hunters/good-practices/",
        "ai_policy": "Stop at minimal PoC and include clear reproduction steps.",
        "safe_harbor_standard": True,
    },
}

# Seed catalog for safe onboarding (local lab only — live programs must be added explicitly with verified policy text)
DEFAULT_LOCAL_LAB_SEED = {
    "platform": "local_lab",
    "handle": "owasp-juice-shop-local",
    "name": "OWASP Juice Shop (Local Lab)",
    "url": "http://127.0.0.1:3000",
    "program_type": "local_lab",
    "safe_harbor": True,
    "reward_min": 0,
    "reward_max": 0,
    "in_scope": ["127.0.0.1", "localhost"],
    "out_of_scope": [],
    "exclusions": ["dos"],
    "automation_policy": "human_in_loop",
    "rate_limit_rps": 5.0,
    "disclosure_policy": "local_practice_only",
    "source_url": "https://owasp.org/www-project-juice-shop/",
    "status": "authorized",
    "raw_policy": (
        "Local intentionally vulnerable practice lab bound to 127.0.0.1:3000. "
        "Safe Harbor applies strictly to loopback testing. Rate limit: 5 req/sec. "
        "Human in the loop. Do not run denial of service."
    ),
}


class ProgramIntelligenceEngine:
    def __init__(self, store: BugBountyStore, policy_engine: PolicyEngine | None = None) -> None:
        self.store = store
        self.policy_engine = policy_engine or PolicyEngine()

    def seed_local_lab_if_empty(self) -> Program | None:
        if self.list_programs():
            return None
        prog = self.upsert_program(**DEFAULT_LOCAL_LAB_SEED)
        self.set_authorization(
            program_id=prog.id,
            authorized=True,
            active_testing_approved=True,
            approved_by="local_lab_seed",
            allowed_methods=["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"],
            max_requests_per_second=5.0,
            notes="Pre-authorized strictly for local loopback lab (127.0.0.1:3000).",
        )
        return prog

    def upsert_program(
        self,
        *,
        platform: str,
        handle: str,
        name: str,
        url: str = "",
        program_type: str = "vdp",
        safe_harbor: bool = False,
        reward_min: int = 0,
        reward_max: int = 0,
        currency: str = "USD",
        eligibility: str = "open",
        in_scope: list[str] | None = None,
        out_of_scope: list[str] | None = None,
        exclusions: list[str] | None = None,
        automation_policy: str = "passive_only",
        rate_limit_rps: float = 2.0,
        disclosure_policy: str = "coordinated_only",
        source_url: str = "",
        status: str = "review_required",
        raw_policy: str = "",
    ) -> Program:
        plat = platform.strip().lower()
        hdl = handle.strip().lower()
        now = utc_now_iso()
        in_sc = [s.strip() for s in (in_scope or []) if s.strip()]
        out_sc = [s.strip() for s in (out_of_scope or []) if s.strip()]
        excl = [e.strip() for e in (exclusions or []) if e.strip()]

        with self.store.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM programs WHERE platform = ? AND handle = ?",
                (plat, hdl),
            ).fetchone()
            prog_id = existing["id"] if existing else new_id("prog")
            if existing:
                conn.execute(
                    """
                    UPDATE programs SET name=?, url=?, program_type=?, safe_harbor=?, reward_min=?,
                        reward_max=?, currency=?, eligibility=?, in_scope_json=?, out_of_scope_json=?,
                        exclusions_json=?, automation_policy=?, rate_limit_rps=?, disclosure_policy=?,
                        source_url=?, status=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        name.strip(), url.strip(), program_type, 1 if safe_harbor else 0,
                        int(reward_min), int(reward_max), currency, eligibility,
                        json.dumps(in_sc), json.dumps(out_sc), json.dumps(excl),
                        automation_policy, min(float(rate_limit_rps), 5.0), disclosure_policy,
                        source_url.strip(), status, now, prog_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO programs (
                        id, platform, handle, name, url, program_type, safe_harbor,
                        reward_min, reward_max, currency, eligibility, in_scope_json,
                        out_of_scope_json, exclusions_json, automation_policy, rate_limit_rps,
                        disclosure_policy, source_url, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        prog_id, plat, hdl, name.strip(), url.strip(), program_type,
                        1 if safe_harbor else 0, int(reward_min), int(reward_max),
                        currency, eligibility, json.dumps(in_sc), json.dumps(out_sc),
                        json.dumps(excl), automation_policy, min(float(rate_limit_rps), 5.0),
                        disclosure_policy, source_url.strip(), status, now, now,
                    ),
                )
            conn.commit()

        if raw_policy.strip():
            self.record_policy_snapshot(prog_id, raw_policy=raw_policy, source_url=source_url or url)
        return self.get_program(prog_id)  # type: ignore[return-value]

    def record_policy_snapshot(self, program_id: str, *, raw_policy: str, source_url: str = "") -> dict[str, Any]:
        with self.store.connect() as conn:
            prev = conn.execute(
                "SELECT version_hash FROM policy_snapshots WHERE program_id=? ORDER BY captured_at DESC LIMIT 1",
                (program_id,),
            ).fetchone()
            prev_hash = prev["version_hash"] if prev else ""
            snapshot, changed = self.policy_engine.parse_policy(
                program_id=program_id,
                raw_policy=raw_policy,
                source_url=source_url,
                previous_hash=prev_hash,
            )
            conn.execute(
                """
                INSERT INTO policy_snapshots (
                    id, program_id, version_hash, raw_policy, parsed_json,
                    ambiguities_json, source_url, captured_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.id, snapshot.program_id, snapshot.version_hash,
                    snapshot.raw_policy, json.dumps(snapshot.parsed),
                    json.dumps(snapshot.ambiguities), snapshot.source_url, snapshot.captured_at,
                ),
            )
            conn.commit()
        return {"snapshot": snapshot.to_dict(), "policy_changed": changed}

    def list_policy_snapshots(self, program_id: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM policy_snapshots WHERE program_id=? ORDER BY captured_at DESC",
                (program_id,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "program_id": r["program_id"],
                "version_hash": r["version_hash"],
                "raw_policy": r["raw_policy"],
                "parsed": json.loads(r["parsed_json"] or "{}"),
                "ambiguities": json.loads(r["ambiguities_json"] or "[]"),
                "source_url": r["source_url"],
                "captured_at": r["captured_at"],
            }
            for r in rows
        ]

    def set_authorization(
        self,
        *,
        program_id: str,
        authorized: bool,
        active_testing_approved: bool = False,
        approved_by: str = "owner",
        expires_at: str = "",
        allowed_methods: list[str] | None = None,
        max_requests_per_second: float = 2.0,
        required_headers: dict[str, str] | None = None,
        notes: str = "",
    ) -> AuthorizationRecord:
        now = utc_now_iso()
        methods = [m.upper() for m in (allowed_methods or ["GET", "HEAD", "OPTIONS"])]
        capped_rps = min(float(max_requests_per_second), 5.0)
        rec = AuthorizationRecord(
            program_id=program_id,
            authorized=authorized,
            active_testing_approved=active_testing_approved,
            approved_by=approved_by if authorized else "",
            approved_at=now if authorized else "",
            expires_at=expires_at,
            allowed_methods=methods,
            max_requests_per_second=capped_rps,
            required_headers=required_headers or {},
            notes=notes,
        )
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO authorizations (
                    program_id, authorized, active_testing_approved, approved_by, approved_at,
                    expires_at, allowed_methods_json, max_requests_per_second,
                    required_headers_json, stop_conditions_json, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(program_id) DO UPDATE SET
                    authorized=excluded.authorized,
                    active_testing_approved=excluded.active_testing_approved,
                    approved_by=excluded.approved_by,
                    approved_at=excluded.approved_at,
                    expires_at=excluded.expires_at,
                    allowed_methods_json=excluded.allowed_methods_json,
                    max_requests_per_second=excluded.max_requests_per_second,
                    required_headers_json=excluded.required_headers_json,
                    notes=excluded.notes,
                    updated_at=excluded.updated_at
                """,
                (
                    rec.program_id, 1 if rec.authorized else 0,
                    1 if rec.active_testing_approved else 0, rec.approved_by,
                    rec.approved_at, rec.expires_at, json.dumps(rec.allowed_methods),
                    rec.max_requests_per_second, json.dumps(rec.required_headers),
                    json.dumps(rec.stop_conditions), rec.notes, now,
                ),
            )
            conn.execute(
                "UPDATE programs SET status=?, updated_at=? WHERE id=?",
                ("authorized" if authorized else "paused", now, program_id),
            )
            conn.commit()
        self.store.log_audit(
            program_id=program_id,
            action="set_authorization",
            target=program_id,
            actor=approved_by,
            allowed=authorized,
            reason=f"authorized={authorized}, active_testing_approved={active_testing_approved}",
        )
        return rec

    def get_authorization(self, program_id: str) -> AuthorizationRecord | None:
        with self.store.connect() as conn:
            r = conn.execute("SELECT * FROM authorizations WHERE program_id=?", (program_id,)).fetchone()
        if not r:
            return None
        return AuthorizationRecord(
            program_id=r["program_id"],
            authorized=bool(r["authorized"]),
            active_testing_approved=bool(r["active_testing_approved"]),
            approved_by=r["approved_by"],
            approved_at=r["approved_at"],
            expires_at=r["expires_at"],
            allowed_methods=json.loads(r["allowed_methods_json"] or '["GET","HEAD","OPTIONS"]'),
            max_requests_per_second=float(r["max_requests_per_second"]),
            required_headers=json.loads(r["required_headers_json"] or "{}"),
            stop_conditions=json.loads(r["stop_conditions_json"] or "[]"),
            notes=r["notes"],
        )

    def get_program(self, program_id: str) -> Program | None:
        with self.store.connect() as conn:
            r = conn.execute("SELECT * FROM programs WHERE id=?", (program_id,)).fetchone()
        return self._row_to_program(r) if r else None

    def list_programs(self, platform: str = "") -> list[Program]:
        with self.store.connect() as conn:
            if platform:
                rows = conn.execute(
                    "SELECT * FROM programs WHERE platform=? ORDER BY updated_at DESC",
                    (platform.strip().lower(),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM programs ORDER BY updated_at DESC").fetchall()
        return [self._row_to_program(r) for r in rows]

    def _row_to_program(self, r: Any) -> Program:
        return Program(
            id=r["id"],
            platform=r["platform"],
            handle=r["handle"],
            name=r["name"],
            url=r["url"],
            program_type=r["program_type"],
            safe_harbor=bool(r["safe_harbor"]),
            reward_min=int(r["reward_min"]),
            reward_max=int(r["reward_max"]),
            currency=r["currency"],
            eligibility=r["eligibility"],
            in_scope=json.loads(r["in_scope_json"] or "[]"),
            out_of_scope=json.loads(r["out_of_scope_json"] or "[]"),
            exclusions=json.loads(r["exclusions_json"] or "[]"),
            automation_policy=r["automation_policy"],
            rate_limit_rps=float(r["rate_limit_rps"]),
            disclosure_policy=r["disclosure_policy"],
            source_url=r["source_url"],
            status=r["status"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )
