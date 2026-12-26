"""Privacy-gated Desktop Presence, Capability Registry & Canonical Hydration Hub for AOI Bridge."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


DESKTOP_ONLINE_TTL_SEC = 95.0
DESKTOP_STALE_WARN_SEC = 300.0
MAX_SEEN_NONCES = 512
ALLOWED_DESKTOP_ACTIONS = frozenset(
    {"launch_app", "list_apps", "list_windows", "media_control", "water_add", "close_app"}
)
WIB_TZ = ZoneInfo("Asia/Jakarta")


def _today_wib() -> str:
    return datetime.now(WIB_TZ).strftime("%Y-%m-%d")


def _now_ms() -> int:
    return int(time.time() * 1000)


class _SlidingRateLimiter:
    """Lightweight per-bucket sliding-window limiter (zero external deps)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}

    def allow(self, bucket: str, limit: int, window_sec: float = 60.0) -> bool:
        now = time.monotonic()
        dq = self._hits.setdefault(bucket, deque())
        cutoff = now - window_sec
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        return True


def _sanitize_display_name(raw: Any) -> str:
    s = str(raw or "").strip()
    if s.lower().endswith(".exe"):
        s = s[:-4].strip()
    return s[:64]


def _default_preferences() -> dict[str, Any]:
    return {
        "waterGoalMl": 2400,
        "waterBottleMl": 250,
        "waterReminders": True,
        "prayerCity": "Bekasi",
        "prayerShiftMin": 0,
        "weatherLocation": "Pekayon",
        "updatedAt": 0,
        "version": 0,
        "lastSource": "default",
    }


class DesktopContextHub:
    """Thread-safe store for paired Friday Desktop presence, authorized module context, and canonical water intake."""

    def __init__(self, state_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._state_path = state_path
        self._state: dict[str, Any] = {
            "device_id": None,
            "interface_type": None,
            "last_seen_ts": 0.0,
            "capabilities": [],
            "permissions": {},
            "modules": {},
            "devices": {},
            "water": {
                "date": _today_wib(),
                "intakeMl": 0,
                "goalMl": 2400,
                "entries": [],
                "updatedAt": 0,
                "version": 0,
                "lastSource": "default",
            },
            "preferences": _default_preferences(),
        }
        self._subscribers: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = {}
        self._pending_cmds: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Future[dict[str, Any]], int]] = {}
        self._seen_nonces: set[str] = set()
        self._nonce_order: deque[str] = deque()
        self._limiter = _SlidingRateLimiter()
        self._cmd_audit: list[dict[str, Any]] = []
        self._load()

    def allow_rate(self, bucket: str, limit: int, window_sec: float = 60.0) -> bool:
        with self._lock:
            return self._limiter.allow(bucket, limit, window_sec)

    def _load(self) -> None:
        if not self._state_path or not self._state_path.is_file():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                with self._lock:
                    if isinstance(raw.get("water"), dict):
                        merged_w = dict(self._state["water"])
                        merged_w.update(raw["water"])
                        merged_w.setdefault("version", 0)
                        merged_w.setdefault("lastSource", "persisted")
                        self._state["water"] = merged_w
                    if isinstance(raw.get("preferences"), dict):
                        merged_p = _default_preferences()
                        merged_p.update(raw["preferences"])
                        self._state["preferences"] = merged_p
                    if raw.get("device_id"):
                        self._state["device_id"] = raw["device_id"]
        except Exception:
            pass

    def _save(self) -> None:
        if not self._state_path:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "device_id": self._state.get("device_id"),
                "water": self._state.get("water"),
                "preferences": self._state.get("preferences"),
            }
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._state_path)
        except Exception:
            pass

    def update_context(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Accept a permission-filtered snapshot from Friday Desktop (never stores raw clipboard text or file bytes)."""
        now = time.time()
        device_id = str(payload.get("deviceId") or payload.get("device_id") or "windows-desktop").strip()[:96]
        iface = str(payload.get("interfaceType") or payload.get("interface_type") or "friday_desktop").strip()[:48]
        caps = payload.get("capabilities")
        clean_caps = [str(c).strip()[:64] for c in caps[:32]] if isinstance(caps, list) else []
        perms = payload.get("permissions") if isinstance(payload.get("permissions"), dict) else {}
        raw_mods = payload.get("modules") if isinstance(payload.get("modules"), dict) else {}

        # Strict privacy sanitization: strip any accidental raw clipboard text or file bytes
        safe_mods: dict[str, Any] = {}
        for key in (
            "media",
            "device",
            "water",
            "prayer",
            "weather",
            "shelfMeta",
            "clipboardMeta",
            "appsCount",
            "activity",
            "focus",
            "game",
            "pendingCapturesCount",
            "confirmedProject",
        ):
            if key not in raw_mods or raw_mods[key] is None:
                continue
            val = raw_mods[key]
            if key == "clipboardMeta" and isinstance(val, dict):
                safe_mods[key] = {
                    "enabled": bool(val.get("enabled", False)),
                    "count": int(val.get("count", 0)),
                    "latestKind": str(val.get("latestKind") or "none")[:24],
                }
            elif key == "activity" and isinstance(val, dict):
                raw_other = val.get("visibleOtherMonitors")
                clean_other: list[dict[str, str]] = []
                if isinstance(raw_other, list):
                    for item in raw_other[:6]:
                        if not isinstance(item, dict):
                            continue
                        dn = _sanitize_display_name(item.get("displayName"))
                        ml = str(item.get("monitorLabel") or "Other display").strip()[:28]
                        if dn:
                            clean_other.append({"displayName": dn, "monitorLabel": ml})
                safe_mods[key] = {
                    "currentApp": _sanitize_display_name(val.get("currentApp")),
                    "activeMode": str(val.get("activeMode") or "idle")[:24],
                    "category": str(val.get("category") or "unknown")[:32],
                    "sessionSec": max(0, int(val.get("sessionSec") or 0)),
                    "visibleOtherMonitors": clean_other,
                }
            elif key == "prayer" and isinstance(val, dict):
                safe_mods[key] = {
                    "city": str(val.get("city") or "")[:64],
                    "phase": str(val.get("phase") or "")[:24],
                    "phaseLabel": str(val.get("phaseLabel") or "")[:24],
                    "nextPrayer": str(val.get("nextPrayer") or "")[:24],
                    "nextTime": str(val.get("nextTime") or "")[:12],
                    "countdown": str(val.get("countdown") or "")[:24],
                    "shiftMin": max(-120, min(120, int(val.get("shiftMin") or 0))),
                    "isNight": bool(val.get("isNight", False)),
                }
            elif key == "focus" and isinstance(val, dict):
                safe_mods[key] = {
                    "active": bool(val.get("active", False)),
                    "label": str(val.get("label") or "")[:96],
                }
            elif key == "game" and isinstance(val, dict):
                safe_mods[key] = {
                    "active": bool(val.get("active", False)),
                    "name": str(val.get("name") or "")[:96],
                    "fps": None,  # never accept fabricated FPS unless provider is explicitly wired
                    "fpsProvider": str(val.get("fpsProvider") or "unavailable")[:32],
                    "gpuTempC": val.get("gpuTempC"),
                    "gpuClockMhz": val.get("gpuClockMhz"),
                    "vramUsedMb": val.get("vramUsedMb"),
                    "cpuFreqMhz": val.get("cpuFreqMhz"),
                }
            elif key == "pendingCapturesCount":
                safe_mods[key] = max(0, int(val))
            elif key == "confirmedProject":
                safe_mods[key] = str(val)[:64]
            elif key == "shelfMeta" and isinstance(val, dict):
                items = val.get("items") if isinstance(val.get("items"), list) else []
                safe_mods[key] = {
                    "count": int(val.get("count", len(items))),
                    "items": [
                        {"name": str(i.get("name") or "")[:120], "sizeKb": int(i.get("sizeKb", 0))}
                        for i in items[:10]
                        if isinstance(i, dict)
                    ],
                }
            else:
                safe_mods[key] = val

        with self._lock:
            self._state["device_id"] = device_id
            self._state["interface_type"] = iface
            self._state["last_seen_ts"] = now
            self._state["capabilities"] = clean_caps
            self._state["permissions"] = {str(k)[:48]: bool(v) for k, v in perms.items()}
            self._state["modules"] = safe_mods
            dev_map = self._state.setdefault("devices", {})
            raw_os = str(payload.get("operatingSystem") or payload.get("operating_system") or "").strip().lower()
            if not raw_os:
                raw_os = "linux" if "fedora" in device_id.lower() or "linux" in iface.lower() else "windows"
            dev_map[device_id] = {
                "device_id": device_id,
                "device_name": str(payload.get("deviceName") or payload.get("device_name") or ("Fedora Laptop" if "fedora" in device_id.lower() else "Windows Desktop"))[:64],
                "operating_system": raw_os,
                "architecture": str(payload.get("architecture") or "")[:32],
                "hostname": str(payload.get("hostname") or device_id)[:64],
                "client_type": iface,
                "connection_status": "connected",
                "available_capabilities": clean_caps,
                "last_seen_ts": now,
            }

            # Reconcile canonical water record via LWW (never let stale heartbeat clobber newer web/desktop write!)
            if isinstance(safe_mods.get("water"), dict):
                w = safe_mods["water"]
                today = _today_wib()
                w_date = str(w.get("date") or today)
                w_intake = max(0, min(20000, int(w.get("intakeMl", 0))))
                w_goal = max(250, min(10000, int(w.get("goalMl", 2400))))
                w_updated = max(0, int(w.get("updatedAt") or 0))
                cur_w = self._state["water"]
                cur_date = str(cur_w.get("date") or "")
                cur_updated = int(cur_w.get("updatedAt") or 0)
                if cur_date != w_date and w_date == today:
                    self._state["water"] = {
                        "date": today,
                        "intakeMl": w_intake,
                        "goalMl": w_goal,
                        "entries": [],
                        "updatedAt": w_updated or int(now * 1000),
                        "version": int(cur_w.get("version") or 0) + 1,
                        "lastSource": "desktop",
                    }
                elif cur_date == w_date and w_updated > cur_updated:
                    self._state["water"] = {
                        "date": w_date,
                        "intakeMl": w_intake,
                        "goalMl": w_goal,
                        "entries": cur_w.get("entries", []),
                        "updatedAt": w_updated,
                        "version": int(cur_w.get("version") or 0) + 1,
                        "lastSource": "desktop",
                    }
            self._save()
        return self.get_snapshot()

    def get_snapshot(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            last_seen = float(self._state.get("last_seen_ts") or 0.0)
            age = max(0.0, now - last_seen) if last_seen > 0 else None
            channel_live = len(self._subscribers) > 0
            connected = channel_live or (age is not None and age <= DESKTOP_ONLINE_TTL_SEC)
            sync_status = "live" if connected else ("stale" if (age is not None and age <= DESKTOP_STALE_WARN_SEC) else "offline")
            dev_map = self._state.get("devices") or {}
            devices_list = []
            for d_id, d_info in dev_map.items():
                d_age = max(0.0, now - float(d_info.get("last_seen_ts") or 0.0))
                devices_list.append({
                    **d_info,
                    "connection_status": (
                        "connected"
                        if d_age <= DESKTOP_ONLINE_TTL_SEC
                        else ("stale" if d_age <= DESKTOP_STALE_WARN_SEC else "offline")
                    ),
                })
            return {
                "connected": connected,
                "commandChannelConnected": channel_live,
                "syncStatus": sync_status,
                "serverTimeMs": int(now * 1000),
                "lastSyncAtMs": int(last_seen * 1000) if last_seen > 0 else None,
                "staleSec": round(age, 1) if age is not None else None,
                "deviceId": self._state.get("device_id"),
                "interfaceType": self._state.get("interface_type"),
                "devices": devices_list,
                "capabilities": list(self._state.get("capabilities") or []) if connected else [],
                "permissions": dict(self._state.get("permissions") or {}) if connected else {},
                "modules": dict(self._state.get("modules") or {}) if connected else {},
                "water": dict(self._state.get("water") or {}),
                "preferences": dict(self._state.get("preferences") or _default_preferences()),
            }

    # ── Phase 3: Fast Direct Web -> Desktop Typed Command Channel (SSE + Result Return) ──

    def subscribe_commands(self) -> tuple[str, asyncio.Queue[dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        sub_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._subscribers[sub_id] = (loop, q)
            self._state["last_seen_ts"] = time.time()
        return sub_id, q

    def unsubscribe_commands(self, sub_id: str) -> None:
        with self._lock:
            self._subscribers.pop(sub_id, None)

    async def dispatch_command(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_sec: float = 8.0,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        clean_params = dict(params or {})
        if act not in ALLOWED_DESKTOP_ACTIONS:
            return {
                "ok": False,
                "status": "rejected",
                "message": f"Action '{act}' is not in the authorized desktop command allowlist.",
            }

        # Canonical water update works even if Desktop is temporarily offline
        if act == "water_add":
            add_ml = int(clean_params.get("addMl") or clean_params.get("add_ml") or 250)
            w = self.update_water(add_ml=add_ml)
            return {
                "ok": True,
                "status": "updated",
                "provider": "aoi_canonical_water",
                "message": f"Added {add_ml} ml. Today's hydration: {w['intakeMl']} / {w['goalMl']} ml.",
                "water": w,
            }

        loop = asyncio.get_running_loop()
        cmd_id = f"dcmd-{uuid.uuid4().hex[:12]}"
        corr_id = correlation_id or uuid.uuid4().hex[:12]
        now_s = int(time.time())
        expires_s = now_s + 15
        envelope = {
            "cmdId": cmd_id,
            "correlationId": corr_id,
            "nonce": uuid.uuid4().hex[:16],
            "action": act,
            "params": clean_params,
            "issuedAtSec": now_s,
            "expiresAtSec": expires_s,
        }

        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        with self._lock:
            if not self._subscribers:
                return {
                    "ok": False,
                    "status": "desktop_offline",
                    "correlationId": corr_id,
                    "message": "Friday Desktop is not currently connected to the direct command channel.",
                }
            self._pending_cmds[cmd_id] = (loop, fut, expires_s)
            targets = list(self._subscribers.values())

        t0 = time.monotonic()
        delivered = False
        for sub_loop, q in targets:
            try:
                if sub_loop is loop:
                    q.put_nowait(envelope)
                else:
                    sub_loop.call_soon_threadsafe(q.put_nowait, envelope)
                delivered = True
            except Exception:
                continue

        if not delivered:
            with self._lock:
                self._pending_cmds.pop(cmd_id, None)
            return {
                "ok": False,
                "status": "desktop_offline",
                "message": "Unable to deliver command to Friday Desktop.",
            }

        try:
            result = await asyncio.wait_for(fut, timeout=max(1.0, min(20.0, timeout_sec)))
            rtt_ms = int((time.monotonic() - t0) * 1000)
            result.setdefault("roundTripMs", rtt_ms)
            result.setdefault("provider", "friday_native_direct")
            self._record_cmd_audit(cmd_id, act, result)
            return result
        except asyncio.TimeoutError:
            with self._lock:
                self._pending_cmds.pop(cmd_id, None)
            res = {
                "ok": False,
                "status": "timeout",
                "message": f"Friday Desktop did not respond to '{act}' within {timeout_sec:.1f}s.",
            }
            self._record_cmd_audit(cmd_id, act, res)
            return res

    def resolve_command_result(self, cmd_id: str, result: dict[str, Any]) -> bool:
        now_s = int(time.time())
        nonce = str(result.get("nonce") or "").strip()[:64]
        with self._lock:
            if nonce:
                if nonce in self._seen_nonces:
                    return False
                self._seen_nonces.add(nonce)
                self._nonce_order.append(nonce)
                while len(self._nonce_order) > MAX_SEEN_NONCES:
                    oldest = self._nonce_order.popleft()
                    self._seen_nonces.discard(oldest)
            pending = self._pending_cmds.pop(cmd_id, None)
            self._state["last_seen_ts"] = time.time()
        if not pending:
            return False
        loop, fut, expires_s = pending
        if now_s > expires_s + 5:
            if not fut.done():
                loop.call_soon_threadsafe(
                    fut.set_result,
                    {"ok": False, "status": "expired", "message": "Command response arrived after expiry."},
                )
            return False
        if not fut.done():
            loop.call_soon_threadsafe(fut.set_result, dict(result))
        return True

    def _record_cmd_audit(self, cmd_id: str, action: str, result: dict[str, Any]) -> None:
        with self._lock:
            self._cmd_audit.append(
                {
                    "cmdId": cmd_id,
                    "action": action,
                    "ok": bool(result.get("ok")),
                    "status": str(result.get("status") or ""),
                    "roundTripMs": result.get("roundTripMs"),
                    "ts": int(time.time()),
                }
            )
            if len(self._cmd_audit) > 50:
                self._cmd_audit = self._cmd_audit[-50:]

    def get_water(self) -> dict[str, Any]:
        today = _today_wib()
        with self._lock:
            w = dict(self._state.get("water") or {})
            if w.get("date") != today:
                w = {
                    "date": today,
                    "intakeMl": 0,
                    "goalMl": int(w.get("goalMl", 2400)),
                    "entries": [],
                    "updatedAt": _now_ms(),
                    "version": int(w.get("version") or 0) + 1,
                    "lastSource": "daily_reset",
                }
                self._state["water"] = w
                self._save()
            return w

    def update_water(
        self,
        *,
        intake_ml: int | None = None,
        add_ml: int | None = None,
        goal_ml: int | None = None,
        entries: list[dict[str, Any]] | None = None,
        date: str | None = None,
        client_updated_at: int | None = None,
        source: str = "api",
    ) -> dict[str, Any]:
        today = _today_wib()
        req_date = str(date or today).strip()[:10]
        if req_date != today:
            # Ignore stale cross-day payloads so yesterday never overwrites today
            out = self.get_water()
            out["staleRejected"] = True
            return out

        now_ms = _now_ms()
        with self._lock:
            w = dict(self._state.get("water") or {})
            if w.get("date") != today:
                w = {
                    "date": today,
                    "intakeMl": 0,
                    "goalMl": int(w.get("goalMl", 2400)),
                    "entries": [],
                    "updatedAt": 0,
                    "version": int(w.get("version") or 0),
                    "lastSource": "daily_reset",
                }
            cur_updated = int(w.get("updatedAt") or 0)
            if client_updated_at is not None and int(client_updated_at) > 0 and int(client_updated_at) < cur_updated:
                rejected = dict(w)
                rejected["staleRejected"] = True
                return rejected

            if goal_ml is not None:
                w["goalMl"] = max(250, min(10000, int(goal_ml)))
            if isinstance(entries, list):
                deduped: list[dict[str, Any]] = []
                seen_ids: set[str] = set()
                for e in entries[:40]:
                    if not isinstance(e, dict):
                        continue
                    eid = str(e.get("id") or "").strip()[:64]
                    ml = max(0, min(5000, int(e.get("ml") or 0)))
                    if ml <= 0 or (eid and eid in seen_ids):
                        continue
                    if eid:
                        seen_ids.add(eid)
                    deduped.append({"id": eid or uuid.uuid4().hex[:10], "ml": ml, "time": str(e.get("time") or "")[:16]})
                w["entries"] = deduped
            if intake_ml is not None:
                w["intakeMl"] = max(0, min(20000, int(intake_ml)))
            elif add_ml is not None:
                delta = max(25, min(2000, int(add_ml)))
                w["intakeMl"] = max(0, min(20000, int(w.get("intakeMl", 0)) + delta))
                cur_entries = list(w.get("entries") or [])
                new_entry = {
                    "id": f"web-{now_ms}-{uuid.uuid4().hex[:4]}",
                    "ml": delta,
                    "time": datetime.now(WIB_TZ).strftime("%H:%M"),
                }
                w["entries"] = [new_entry, *cur_entries][:40]
            w["updatedAt"] = max(now_ms, int(client_updated_at or 0))
            w["version"] = int(w.get("version") or 0) + 1
            w["lastSource"] = str(source or "api")[:24]
            self._state["water"] = w
            self._save()
            out = dict(w)
            out["staleRejected"] = False
            return out

    def get_preferences(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state.get("preferences") or _default_preferences())

    def update_preferences(self, patch: dict[str, Any], *, source: str = "api") -> dict[str, Any]:
        now_ms = _now_ms()
        client_ts = int(patch.get("updatedAt") or 0) if patch.get("updatedAt") is not None else None
        with self._lock:
            prefs = dict(self._state.get("preferences") or _default_preferences())
            cur_ts = int(prefs.get("updatedAt") or 0)
            if client_ts is not None and client_ts > 0 and client_ts < cur_ts:
                rejected = dict(prefs)
                rejected["staleRejected"] = True
                return rejected
            if "waterGoalMl" in patch and patch["waterGoalMl"] is not None:
                prefs["waterGoalMl"] = max(500, min(8000, int(patch["waterGoalMl"])))
            if "waterBottleMl" in patch and patch["waterBottleMl"] is not None:
                prefs["waterBottleMl"] = max(50, min(2000, int(patch["waterBottleMl"])))
            if "waterReminders" in patch and patch["waterReminders"] is not None:
                prefs["waterReminders"] = bool(patch["waterReminders"])
            if "prayerCity" in patch and patch["prayerCity"] is not None:
                city = str(patch["prayerCity"]).strip()[:64]
                if city:
                    prefs["prayerCity"] = city
            if "prayerShiftMin" in patch and patch["prayerShiftMin"] is not None:
                prefs["prayerShiftMin"] = max(-120, min(120, int(patch["prayerShiftMin"])))
            if "weatherLocation" in patch and patch["weatherLocation"] is not None:
                loc = str(patch["weatherLocation"]).strip()[:64]
                if loc:
                    prefs["weatherLocation"] = loc
            prefs["updatedAt"] = max(now_ms, int(client_ts or 0))
            prefs["version"] = int(prefs.get("version") or 0) + 1
            prefs["lastSource"] = str(source or "api")[:24]
            self._state["preferences"] = prefs
            self._save()
            out = dict(prefs)
            out["staleRejected"] = False
            return out

    def build_tiered_prompt_context(self, user_message: str) -> str:
        """Build token-efficient Tier 1 (presence/capabilities) + Tier 2 (relevance-gated module) context."""
        snap = self.get_snapshot()
        q = (user_message or "").lower()

        lines: list[str] = []
        if snap["connected"]:
            caps = ", ".join(snap["capabilities"][:12]) or "chat"
            lines.append(
                f"Friday Desktop status: CONNECTED (device={snap['deviceId'] or 'Windows PC'}, "
                f"authorized_capabilities=[{caps}])."
            )
        else:
            lines.append(
                "Friday Desktop status: DISCONNECTED (do not pretend to see live local media, hardware, or desktop state)."
            )

        mods = snap.get("modules") or {}

        # Tier 2: Relevance-gated module injection (0 extra tokens when not relevant!)
        if snap["connected"] and any(
            k in q for k in ("music", "song", "track", "playing", "spotify", "listen", "media", "lagu", "musik", "denger")
        ):
            m = mods.get("media")
            if isinstance(m, dict) and m.get("title"):
                state_lbl = "playing" if m.get("playing") else "paused"
                lines.append(
                    f"Desktop Media ({state_lbl}): \"{m.get('title')}\" by {m.get('artist') or 'Unknown'} "
                    f"[{m.get('sourceApp') or 'Player'}]."
                )
            else:
                lines.append("Desktop Media: no active media session currently detected.")

        if any(k in q for k in ("water", "hydrat", "drink", "minum", "air", "ml")):
            w = self.get_water()
            rem = max(0, int(w.get("goalMl", 2400)) - int(w.get("intakeMl", 0)))
            lines.append(
                f"Canonical Hydration ({w.get('date')}): {w.get('intakeMl', 0)} ml / {w.get('goalMl', 2400)} ml "
                f"(remaining: {rem} ml)."
            )

        if snap["connected"] and any(
            k in q
            for k in ("cpu", "ram", "memory", "gpu", "battery", "disk", "hardware", "pc", "laptop", "computer", "wifi", "ethernet", "fps", "temp", "vram")
        ):
            d = mods.get("device")
            if isinstance(d, dict):
                freq_s = f" @ {d.get('cpuFreqMhz')} MHz" if d.get("cpuFreqMhz") else ""
                gpu_clk = f" @ {d.get('gpuClockMhz')} MHz" if d.get("gpuClockMhz") else ""
                gpu_tmp = f", {d.get('gpuTempC')}°C" if d.get("gpuTempC") is not None else ""
                lines.append(
                    f"Local Desktop Telemetry: CPU {d.get('cpuPercent', '?')}%{freq_s}, "
                    f"RAM {d.get('ramUsedGb', '?')}/{d.get('ramTotalGb', '?')} GB, "
                    f"GPU {d.get('gpuName') or 'N/A'} ({d.get('gpuPercent', '?')}%{gpu_clk}{gpu_tmp}), "
                    f"Power {'AC' if d.get('acOnline', True) else str(d.get('batteryPercent', '?')) + '%'}."
                )

        if snap["connected"] and any(
            k in q
            for k in (
                "doing", "current app", "right now", "using now", "working on", "project", "focus",
                "lagi ngapain", "sedang", "buka apa", "proyek", "fokus",
            )
        ):
            act = mods.get("activity")
            if isinstance(act, dict) and (act.get("currentApp") or act.get("activeMode")):
                mins = int(act.get("sessionSec") or 0) // 60
                lines.append(
                    f"Desktop Activity (live): mode={act.get('activeMode', 'idle')}, "
                    f"app={act.get('currentApp') or 'none'}, session={mins}m."
                )
            foc = mods.get("focus")
            if isinstance(foc, dict) and foc.get("active"):
                lines.append(f"Desktop Focus session: {foc.get('label') or 'active'}.")
            if mods.get("confirmedProject"):
                lines.append(f"Confirmed desktop project: {mods['confirmedProject']}.")

        if snap["connected"] and any(
            k in q for k in ("game", "playing", "gaming", "main apa", "fps", "frametime")
        ):
            gm = mods.get("game")
            if isinstance(gm, dict) and gm.get("active"):
                lines.append(
                    f"Active Game: {gm.get('name') or 'Unknown'} "
                    f"(FPS unavailable — no capture hook; GPU temp={gm.get('gpuTempC', 'N/A')}°C, "
                    f"VRAM={gm.get('vramUsedMb', 'N/A')} MB)."
                )
            else:
                lines.append("Active Game: none detected right now.")

        if snap["connected"] and any(k in q for k in ("capture", "pending", "unsynced", "sync", "outbox")):
            if "pendingCapturesCount" in mods:
                lines.append(f"Desktop Quick Capture pending offline items: {mods['pendingCapturesCount']}.")

        if snap["connected"] and any(
            k in q for k in ("prayer", "sholat", "salat", "subuh", "dzuhur", "ashar", "maghrib", "isya", "adzan", "azan")
        ):
            p = mods.get("prayer")
            if isinstance(p, dict):
                lines.append(
                    f"Desktop Prayer ({p.get('city') or 'local'}): next {p.get('nextPrayer') or '?'} ({p.get('countdown') or ''})."
                )

        if snap["connected"] and any(k in q for k in ("shelf", "clipboard", "copied", "beam", "drop")):
            sm = mods.get("shelfMeta")
            cm = mods.get("clipboardMeta")
            if isinstance(sm, dict):
                names = ", ".join(i["name"] for i in (sm.get("items") or [])[:5] if i.get("name"))
                lines.append(f"Desktop Shelf metadata: {sm.get('count', 0)} item(s) [{names or 'empty'}].")
            if isinstance(cm, dict):
                lines.append(
                    f"Desktop Clipboard metadata (content private/local-only): "
                    f"enabled={cm.get('enabled')}, items={cm.get('count', 0)}, latestKind={cm.get('latestKind', 'none')}."
                )

        return "\n".join(lines)


_GLOBAL_HUB: DesktopContextHub | None = None
_HUB_LOCK = threading.Lock()


def get_desktop_context_hub(workspace_dir: Path | None = None) -> DesktopContextHub:
    global _GLOBAL_HUB
    with _HUB_LOCK:
        if _GLOBAL_HUB is None:
            path = (workspace_dir / "memory" / "desktop_context.json") if workspace_dir else None
            _GLOBAL_HUB = DesktopContextHub(state_path=path)
        return _GLOBAL_HUB
