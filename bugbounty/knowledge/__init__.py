"""Learning Engine — structured paths, authoritative links, and progress tracking for the human researcher."""

from __future__ import annotations

from typing import Any

from bugbounty.core.models import utc_now_iso
from bugbounty.core.store import BugBountyStore

CURRICULUM: list[dict[str, Any]] = [
    {
        "id": "access-control-fundamentals",
        "title": "Broken Access Control & Trust Boundaries",
        "difficulty": "beginner",
        "summary": "Understand server-side authorization checks, roles, and multi-tenant isolation.",
        "reference_url": "https://portswigger.net/web-security/access-control",
        "lab_hint": "Practice on OWASP Juice Shop (http://127.0.0.1:3000) or PortSwigger Access Control labs.",
    },
    {
        "id": "idor-bola-mastery",
        "title": "BOLA / IDOR Across REST & GraphQL",
        "difficulty": "beginner",
        "summary": "Highest-ROI beginner bug class: test object IDs strictly between two accounts you own.",
        "reference_url": "https://owasp.org/API-Security/",
        "lab_hint": "Compare requests across User A and User B on every GET/PUT/PATCH/DELETE endpoint.",
    },
    {
        "id": "auth-oauth-jwt",
        "title": "Authentication, OAuth 2.0 & JWT Safety",
        "difficulty": "intermediate",
        "summary": "Audit reset flows, redirect_uri matching, state CSRF protection, and JWT verification.",
        "reference_url": "https://portswigger.net/web-security/oauth",
        "lab_hint": "Walk through PortSwigger Authentication & OAuth Apprentice labs.",
    },
    {
        "id": "xss-safe-testing",
        "title": "XSS Contexts, CSP & Impact",
        "difficulty": "beginner",
        "summary": "Distinguish stored/reflected/DOM XSS from non-reportable Self-XSS using harmless canaries.",
        "reference_url": "https://portswigger.net/web-security/cross-site-scripting",
        "lab_hint": "Check HTML, attribute, and JS string encoding contexts on Juice Shop search/profile.",
    },
    {
        "id": "ssrf-validation",
        "title": "SSRF Detection & Cloud Boundaries",
        "difficulty": "intermediate",
        "summary": "Recognize URL fetchers, webhooks, and PDF generators; verify only with benign callbacks.",
        "reference_url": "https://portswigger.net/web-security/ssrf",
        "lab_hint": "Use PortSwigger SSRF Apprentice labs (never probe unauthorized metadata services).",
    },
    {
        "id": "business-logic-hunting",
        "title": "Business Logic & Workflow Invariants",
        "difficulty": "intermediate",
        "summary": "Find flaws scanners miss: negative quantities, step skipping, and coupon abuse.",
        "reference_url": "https://portswigger.net/web-security/logic-flaws",
        "lab_hint": "Test checkout invariants on local OWASP Juice Shop.",
    },
    {
        "id": "race-conditions",
        "title": "Race Conditions & Single-Packet Timing",
        "difficulty": "advanced",
        "summary": "Spot TOCTOU flaws in single-use limits, invites, and wallet balances safely.",
        "reference_url": "https://portswigger.net/web-security/race-conditions",
        "lab_hint": "Complete PortSwigger Race Conditions labs before testing any live target.",
    },
    {
        "id": "api-security-top10",
        "title": "OWASP API Security Top 10",
        "difficulty": "intermediate",
        "summary": "Mass assignment, BOLA, BOPLA, hidden API versions, and GraphQL authZ.",
        "reference_url": "https://owasp.org/API-Security/",
        "lab_hint": "Inspect REST JSON payloads for role/privilege attributes.",
    },
]


class LearningEngine:
    def __init__(self, store: BugBountyStore) -> None:
        self.store = store

    def list_lessons_with_progress(self) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute("SELECT * FROM learning_progress").fetchall()
        progress_map = {r["lesson_id"]: dict(r) for r in rows}
        return [
            {
                **lesson,
                "status": progress_map.get(lesson["id"], {}).get("status", "not_started"),
                "notes": progress_map.get(lesson["id"], {}).get("notes", ""),
                "quiz_score": progress_map.get(lesson["id"], {}).get("quiz_score", 0),
                "updated_at": progress_map.get(lesson["id"], {}).get("updated_at", ""),
            }
            for lesson in CURRICULUM
        ]

    def update_progress(self, *, lesson_id: str, status: str, notes: str = "", quiz_score: int = 0) -> dict[str, Any]:
        valid = {"not_started", "in_progress", "completed"}
        st = status.strip().lower()
        if st not in valid:
            raise ValueError(f"Invalid lesson status: {status}")
        now = utc_now_iso()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO learning_progress (lesson_id, status, notes, quiz_score, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(lesson_id) DO UPDATE SET
                    status=excluded.status,
                    notes=excluded.notes,
                    quiz_score=excluded.quiz_score,
                    updated_at=excluded.updated_at
                """,
                (lesson_id, st, notes, max(0, min(100, int(quiz_score))), now),
            )
            conn.commit()
        return {"lesson_id": lesson_id, "status": st, "notes": notes, "quiz_score": quiz_score, "updated_at": now}
