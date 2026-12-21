"""
Phase N1 — Opt-In Commute & Departure Planning Engine (`commute_planner.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Reuses AOI's canonical SQLite database (`ops_state.db`) with strictly additive tables.

Honesty & Privacy Guarantees:
- Never tracks live GPS coordinates or assumes the user's current physical location.
- Uses explicit, user-editable corridor baselines (`pos_commute_profiles`) plus optional
  live BMKG / Open-Meteo rain forecasts (`WeatherIntelligence` / `OpsEngine`).
- Clearly distinguishes `configured_baseline` from `live_routing_provider` via a pluggable
  `RouteProvider` interface, explicitly reporting when live traffic data is unavailable.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

VALID_TRAVEL_MODES = frozenset({"motorbike", "car", "transit", "walk", "bicycle"})

DEFAULT_COMMUTE_PROFILES: tuple[dict[str, Any], ...] = (
    {
        "id": "route-home-campus",
        "label": "Home -> UNDIRA Campus",
        "origin_key": "pekayon",
        "origin_label": "Pekayon Jaya (Home)",
        "destination_key": "undira",
        "destination_label": "UNDIRA Tanjung Duren (Campus)",
        "destination_aliases": [
            "kampus",
            "campus",
            "undira",
            "kelas",
            "kuliah",
            "kulon",
            "tanjung duren",
            "class",
            "lecture",
        ],
        "travel_mode": "motorbike",
        "baseline_minutes": 45,
        "prep_buffer_minutes": 15,
        "rain_buffer_minutes": 15,
        "notes": "User-editable baseline corridor estimate; live traffic API not configured.",
    },
    {
        "id": "route-home-work",
        "label": "Home -> Cikarang Workplace",
        "origin_key": "pekayon",
        "origin_label": "Pekayon Jaya (Home)",
        "destination_key": "waluya",
        "destination_label": "Waluya, Cikarang Utara (Work)",
        "destination_aliases": [
            "kantor",
            "office",
            "work",
            "kerja",
            "cikarang",
            "waluya",
            "tempat kerja",
        ],
        "travel_mode": "motorbike",
        "baseline_minutes": 40,
        "prep_buffer_minutes": 15,
        "rain_buffer_minutes": 15,
        "notes": "User-editable baseline corridor estimate; live traffic API not configured.",
    },
)


class RouteEstimate(dict):
    """Typed dictionary wrapper for route duration estimates."""


class RouteProvider(Protocol):
    """Pluggable route estimation interface (baseline default or future live traffic provider)."""

    provider_name: str

    def estimate_route(
        self,
        profile: dict[str, Any],
        *,
        travel_mode: str | None = None,
        arrival_at_ms: int | None = None,
    ) -> dict[str, Any]:
        ...


class ConfiguredBaselineRouteProvider:
    """Honest, zero-cost route provider backed by user-configured corridor profiles."""

    provider_name = "configured_baseline"

    def estimate_route(
        self,
        profile: dict[str, Any],
        *,
        travel_mode: str | None = None,
        arrival_at_ms: int | None = None,
    ) -> dict[str, Any]:
        base = max(5, int(profile.get("baseline_minutes") or 30))
        mode = (travel_mode or profile.get("travel_mode") or "motorbike").strip().lower()
        if mode not in VALID_TRAVEL_MODES:
            mode = "motorbike"
        return {
            "ok": True,
            "duration_minutes": base,
            "travel_mode": mode,
            "provenance": self.provider_name,
            "live_traffic_available": False,
            "traffic_delay_minutes": 0,
            "traffic_status": "unavailable",
            "note": "Calculated from your configured corridor baseline (live traffic API not enabled).",
        }


def _json_loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _json_dumps(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False, default=str)


def _safe_tz(tz_name: str | None) -> tuple[str, ZoneInfo]:
    candidate = (tz_name or "").strip() or "Asia/Jakarta"
    try:
        return candidate, ZoneInfo(candidate)
    except ZoneInfoNotFoundError:
        return "Asia/Jakarta", ZoneInfo("Asia/Jakarta")


def evaluate_weather_rain_buffer(
    weather_snapshot: dict[str, Any] | None,
    *,
    max_rain_buffer_minutes: int = 15,
) -> dict[str, Any]:
    """
    Derive an honest rain-delay departure buffer from an existing cached weather snapshot.
    Never invents weather data when unavailable.
    """
    cap = max(0, min(90, int(max_rain_buffer_minutes)))
    if not isinstance(weather_snapshot, dict) or not weather_snapshot:
        return {
            "weather_status": "unavailable",
            "rain_risk": "unknown",
            "weather_buffer_minutes": 0,
            "advisory": "Live weather forecast unavailable; using baseline route estimate only.",
            "source": None,
        }

    # Support both OpsEngine commute radar format and normalized WeatherIntelligence summaries
    risk = str(weather_snapshot.get("overall_risk") or weather_snapshot.get("rain_risk") or "").strip().lower()
    prob = weather_snapshot.get("max_rain_prob_pct")
    if prob is None:
        prob = weather_snapshot.get("precipitation_probability_pct")
    rain_mm = weather_snapshot.get("max_rain_mm")
    if rain_mm is None:
        rain_mm = weather_snapshot.get("rain_mm")

    if not risk and (prob is not None or rain_mm is not None):
        p_val = float(prob) if isinstance(prob, (int, float)) else 0.0
        r_val = float(rain_mm) if isinstance(rain_mm, (int, float)) else 0.0
        if r_val >= 2.0 or p_val >= 65.0:
            risk = "high"
        elif r_val >= 0.3 or p_val >= 40.0:
            risk = "moderate"
        else:
            risk = "low"

    if risk == "high":
        buf = cap
        adv = f"High rain risk detected; added +{buf} min weather buffer and pack rain gear."
    elif risk == "moderate":
        buf = max(5, cap // 2) if cap > 0 else 0
        adv = f"Moderate rain risk detected; added +{buf} min weather buffer."
    elif risk == "low":
        buf = 0
        adv = "Low rain risk in the available forecast; no extra rain buffer needed."
    else:
        return {
            "weather_status": "unavailable",
            "rain_risk": "unknown",
            "weather_buffer_minutes": 0,
            "advisory": "Weather risk could not be verified; using baseline route estimate only.",
            "source": weather_snapshot.get("source"),
        }

    return {
        "weather_status": "verified",
        "rain_risk": risk,
        "weather_buffer_minutes": buf,
        "advisory": adv,
        "source": weather_snapshot.get("source") or "weather_cache",
        "max_rain_prob_pct": prob,
        "max_rain_mm": rain_mm,
        "checked_at": weather_snapshot.get("checked_at"),
    }


class CommutePlanner:
    """Manages opt-in commute route profiles and calculates departure reminder plans."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | None = None,
        route_provider: RouteProvider | None = None,
        auto_init: bool = True,
    ) -> None:
        self._connect = connect_fn
        self._lock = lock or threading.RLock()
        self.route_provider: RouteProvider = route_provider or ConfiguredBaselineRouteProvider()
        self._schema_ready = False
        if auto_init:
            self.ensure_schema()

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS pos_commute_profiles (
                        id TEXT PRIMARY KEY,
                        label TEXT NOT NULL,
                        origin_key TEXT NOT NULL DEFAULT 'pekayon',
                        origin_label TEXT NOT NULL DEFAULT 'Home',
                        destination_key TEXT NOT NULL,
                        destination_label TEXT NOT NULL,
                        destination_aliases_json TEXT NOT NULL DEFAULT '[]',
                        travel_mode TEXT NOT NULL DEFAULT 'motorbike',
                        baseline_minutes INTEGER NOT NULL DEFAULT 40,
                        prep_buffer_minutes INTEGER NOT NULL DEFAULT 15,
                        rain_buffer_minutes INTEGER NOT NULL DEFAULT 15,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        notes TEXT NOT NULL DEFAULT '',
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_commute_dest ON pos_commute_profiles(destination_key, enabled);
                    """
                )
                count_row = conn.execute("SELECT COUNT(*) FROM pos_commute_profiles").fetchone()
                if count_row and int(count_row[0]) == 0:
                    now_ms = int(time.time() * 1000)
                    for item in DEFAULT_COMMUTE_PROFILES:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO pos_commute_profiles
                            (id, label, origin_key, origin_label, destination_key, destination_label,
                             destination_aliases_json, travel_mode, baseline_minutes, prep_buffer_minutes,
                             rain_buffer_minutes, enabled, notes, created_at_ms, updated_at_ms)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                            """,
                            (
                                item["id"],
                                item["label"],
                                item["origin_key"],
                                item["origin_label"],
                                item["destination_key"],
                                item["destination_label"],
                                _json_dumps(item["destination_aliases"]),
                                item["travel_mode"],
                                int(item["baseline_minutes"]),
                                int(item["prep_buffer_minutes"]),
                                int(item["rain_buffer_minutes"]),
                                item["notes"],
                                now_ms,
                                now_ms,
                            ),
                        )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def _row_to_profile(self, row: Any) -> dict[str, Any]:
        return {
            "id": row[0],
            "label": row[1],
            "origin_key": row[2],
            "origin_label": row[3],
            "destination_key": row[4],
            "destination_label": row[5],
            "destination_aliases": _json_loads(row[6], []),
            "travel_mode": row[7],
            "baseline_minutes": int(row[8]),
            "prep_buffer_minutes": int(row[9]),
            "rain_buffer_minutes": int(row[10]),
            "enabled": bool(row[11]),
            "notes": row[12] or "",
            "created_at_ms": int(row[13]),
            "updated_at_ms": int(row[14]),
        }

    def list_profiles(self, *, include_disabled: bool = True) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                sql = (
                    "SELECT id, label, origin_key, origin_label, destination_key, destination_label, "
                    "destination_aliases_json, travel_mode, baseline_minutes, prep_buffer_minutes, "
                    "rain_buffer_minutes, enabled, notes, created_at_ms, updated_at_ms "
                    "FROM pos_commute_profiles"
                )
                if not include_disabled:
                    sql += " WHERE enabled = 1"
                sql += " ORDER BY updated_at_ms DESC, id ASC"
                rows = conn.execute(sql).fetchall()
            finally:
                conn.close()
        return [self._row_to_profile(r) for r in rows]

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT id, label, origin_key, origin_label, destination_key, destination_label, "
                    "destination_aliases_json, travel_mode, baseline_minutes, prep_buffer_minutes, "
                    "rain_buffer_minutes, enabled, notes, created_at_ms, updated_at_ms "
                    "FROM pos_commute_profiles WHERE id = ?",
                    (profile_id,),
                ).fetchone()
            finally:
                conn.close()
        return self._row_to_profile(row) if row else None

    def upsert_profile(
        self,
        *,
        profile_id: str | None = None,
        label: str,
        origin_key: str = "pekayon",
        origin_label: str = "Home",
        destination_key: str,
        destination_label: str,
        destination_aliases: list[str] | None = None,
        travel_mode: str = "motorbike",
        baseline_minutes: int = 40,
        prep_buffer_minutes: int = 15,
        rain_buffer_minutes: int = 15,
        enabled: bool = True,
        notes: str = "",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_label = (label or "").strip()
        clean_dest_key = (destination_key or "").strip().lower()
        clean_dest_label = (destination_label or "").strip()
        if not clean_label or not clean_dest_key or not clean_dest_label:
            raise ValueError("label, destination_key, and destination_label are required.")
        mode = (travel_mode or "motorbike").strip().lower()
        if mode not in VALID_TRAVEL_MODES:
            raise ValueError(f"Unsupported travel_mode: {travel_mode}")
        base_min = max(5, min(360, int(baseline_minutes)))
        prep_min = max(0, min(180, int(prep_buffer_minutes)))
        rain_min = max(0, min(120, int(rain_buffer_minutes)))
        aliases = [
            str(a).strip().lower()
            for a in (destination_aliases or [clean_dest_key, clean_dest_label.lower()])
            if str(a).strip()
        ]
        aliases = list(dict.fromkeys(aliases))[:20]
        pid = (profile_id or "").strip() or f"route-{uuid.uuid4().hex[:8]}"
        ts = now_ms if now_ms is not None else int(time.time() * 1000)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_commute_profiles
                    (id, label, origin_key, origin_label, destination_key, destination_label,
                     destination_aliases_json, travel_mode, baseline_minutes, prep_buffer_minutes,
                     rain_buffer_minutes, enabled, notes, created_at_ms, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        label = excluded.label,
                        origin_key = excluded.origin_key,
                        origin_label = excluded.origin_label,
                        destination_key = excluded.destination_key,
                        destination_label = excluded.destination_label,
                        destination_aliases_json = excluded.destination_aliases_json,
                        travel_mode = excluded.travel_mode,
                        baseline_minutes = excluded.baseline_minutes,
                        prep_buffer_minutes = excluded.prep_buffer_minutes,
                        rain_buffer_minutes = excluded.rain_buffer_minutes,
                        enabled = excluded.enabled,
                        notes = excluded.notes,
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (
                        pid,
                        clean_label[:120],
                        (origin_key or "pekayon").strip().lower()[:48],
                        (origin_label or "Home").strip()[:120],
                        clean_dest_key[:48],
                        clean_dest_label[:120],
                        _json_dumps(aliases),
                        mode,
                        base_min,
                        prep_min,
                        rain_min,
                        1 if enabled else 0,
                        (notes or "").strip()[:300],
                        ts,
                        ts,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        out = self.get_profile(pid)
        assert out is not None
        return out

    def delete_profile(self, profile_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM pos_commute_profiles WHERE id = ?", (profile_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def match_profile(self, destination_hint: str) -> dict[str, Any] | None:
        """Match a natural-language destination/event hint to an enabled commute profile."""
        hint = (destination_hint or "").strip().lower()
        if not hint:
            return None
        profiles = self.list_profiles(include_disabled=False)
        best: tuple[int, dict[str, Any]] | None = None
        for prof in profiles:
            score = 0
            if prof["destination_key"] in hint:
                score += 4
            if prof["destination_label"].lower() in hint:
                score += 4
            for alias in prof.get("destination_aliases") or []:
                if alias and alias in hint:
                    score += 3 if len(alias) >= 5 else 2
            if score > 0 and (best is None or score > best[0]):
                best = (score, prof)
        return best[1] if best is not None else None

    def calculate_departure_plan(
        self,
        *,
        arrival_at_ms: int,
        destination_hint: str = "",
        profile_id: str | None = None,
        travel_mode: str | None = None,
        extra_prep_minutes: int = 0,
        weather_snapshot: dict[str, Any] | None = None,
        timezone_name: str = "Asia/Jakarta",
    ) -> dict[str, Any]:
        """
        Calculate a transparent departure reminder timestamp for a target arrival time.
        Returns `ok=False, needs_clarification=True` if no matching route profile exists
        rather than inventing travel times.
        """
        tz_str, tz_obj = _safe_tz(timezone_name)
        profile = self.get_profile(profile_id) if profile_id else self.match_profile(destination_hint)
        if profile is None:
            return {
                "ok": False,
                "needs_clarification": True,
                "error": "no_matching_commute_profile",
                "question": "Tujuan berangkatnya ke mana dan biasanya butuh berapa menit perjalanan?",
                "available_profiles": [
                    {"id": p["id"], "label": p["label"], "baseline_minutes": p["baseline_minutes"]}
                    for p in self.list_profiles(include_disabled=False)
                ],
            }

        route_est = self.route_provider.estimate_route(
            profile,
            travel_mode=travel_mode,
            arrival_at_ms=arrival_at_ms,
        )
        route_min = max(1, int(route_est.get("duration_minutes") or profile["baseline_minutes"]))
        traffic_delay = max(0, int(route_est.get("traffic_delay_minutes") or 0))
        prep_min = max(0, int(profile.get("prep_buffer_minutes") or 0)) + max(0, int(extra_prep_minutes))
        weather_eval = evaluate_weather_rain_buffer(
            weather_snapshot,
            max_rain_buffer_minutes=int(profile.get("rain_buffer_minutes") or 15),
        )
        rain_min = int(weather_eval["weather_buffer_minutes"])
        total_lead_min = route_min + traffic_delay + prep_min + rain_min

        departure_at_ms = int(arrival_at_ms) - (route_min + traffic_delay + rain_min) * 60_000
        prep_start_at_ms = int(arrival_at_ms) - total_lead_min * 60_000

        dep_iso = datetime.fromtimestamp(departure_at_ms / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat()
        prep_iso = datetime.fromtimestamp(prep_start_at_ms / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat()
        arr_iso = datetime.fromtimestamp(int(arrival_at_ms) / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat()

        return {
            "ok": True,
            "needs_clarification": False,
            "profile": profile,
            "arrival_at_ms": int(arrival_at_ms),
            "arrival_local_iso": arr_iso,
            "departure_at_ms": departure_at_ms,
            "departure_local_iso": dep_iso,
            "prep_start_at_ms": prep_start_at_ms,
            "prep_start_local_iso": prep_iso,
            "timezone": tz_str,
            "breakdown": {
                "route_minutes": route_min,
                "traffic_delay_minutes": traffic_delay,
                "prep_buffer_minutes": prep_min,
                "weather_buffer_minutes": rain_min,
                "total_lead_minutes": total_lead_min,
            },
            "provenance": {
                "route_source": route_est.get("provenance", "configured_baseline"),
                "live_traffic_available": bool(route_est.get("live_traffic_available", False)),
                "traffic_status": route_est.get("traffic_status", "unavailable"),
                "weather_status": weather_eval["weather_status"],
                "weather_source": weather_eval.get("source"),
                "rain_risk": weather_eval["rain_risk"],
            },
            "advisory": weather_eval["advisory"],
            "explanation": (
                f"Depart by {dep_iso[11:16]} (start prep {prep_iso[11:16]}) for {arr_iso[11:16]} arrival: "
                f"{route_min}m route + {prep_min}m prep"
                + (f" + {rain_min}m rain buffer" if rain_min > 0 else "")
                + f" ({route_est.get('provenance', 'configured_baseline')})."
            ),
        }
