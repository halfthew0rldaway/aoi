"""Privacy-gated Desktop Presence, Capability Registry & Canonical Hydration Hub for AOI Bridge."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any


DESKTOP_ONLINE_TTL_SEC = 95.0
ALLOWED_DESKTOP_ACTIONS = frozenset(
    {"launch_app", "list_apps", "list_windows", "media_control", "water_add", "close_app"}
)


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
            "water": {
                "date": datetime.now().strftime("%Y-%m-%d"),
                "intakeMl": 0,
                "goalMl": 2400,
                "entries": [],
                "updatedAt": 0,
            },
        }
        self._subscribers: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = {}
        self._pending_cmds: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Future[dict[str, Any]]]] = {}
        self._cmd_audit: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not self._state_path or not self._state_path.is_file():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                with self._lock:
                    if isinstance(raw.get("water"), dict):
                        self._state["water"] = raw["water"]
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
            }
            self._state_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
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
        for key in ("media", "device", "water", "prayer", "weather", "shelfMeta", "clipboardMeta", "appsCount"):
            if key not in raw_mods or raw_mods[key] is None:
                continue
            val = raw_mods[key]
            if key == "clipboardMeta" and isinstance(val, dict):
                safe_mods[key] = {
                    "enabled": bool(val.get("enabled", False)),
                    "count": int(val.get("count", 0)),
                    "latestKind": str(val.get("latestKind") or "none")[:24],
                }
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

            # Keep canonical water record in sync when desktop reports today's intake
            if isinstance(safe_mods.get("water"), dict):
                w = safe_mods["water"]
                today = datetime.now().strftime("%Y-%m-%d")
                w_date = str(w.get("date") or today)
                w_intake = max(0, int(w.get("intakeMl", 0)))
                w_goal = max(250, int(w.get("goalMl", 2400)))
                cur_w = self._state["water"]
                if cur_w.get("date") != w_date or w_intake >= int(cur_w.get("intakeMl", 0)):
                    self._state["water"] = {
                        "date": w_date,
                        "intakeMl": w_intake,
                        "goalMl": w_goal,
                        "entries": cur_w.get("entries", []) if cur_w.get("date") == w_date else [],
                        "updatedAt": int(now * 1000),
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
            return {
                "connected": connected,
                "commandChannelConnected": channel_live,
                "staleSec": round(age, 1) if age is not None else None,
                "deviceId": self._state.get("device_id"),
                "interfaceType": self._state.get("interface_type"),
                "capabilities": list(self._state.get("capabilities") or []) if connected else [],
                "permissions": dict(self._state.get("permissions") or {}) if connected else {},
                "modules": dict(self._state.get("modules") or {}) if connected else {},
                "water": dict(self._state.get("water") or {}),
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
        envelope = {
            "cmdId": cmd_id,
            "correlationId": corr_id,
            "nonce": uuid.uuid4().hex[:16],
            "action": act,
            "params": clean_params,
            "issuedAtSec": now_s,
            "expiresAtSec": now_s + 15,
        }

        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        with self._lock:
            if not self._subscribers:
                return {
                    "ok": False,
                    "status": "desktop_offline",
                    "message": "Friday Desktop is not currently connected to the direct command channel.",
                }
            self._pending_cmds[cmd_id] = (loop, fut)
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
        with self._lock:
            pending = self._pending_cmds.pop(cmd_id, None)
            self._state["last_seen_ts"] = time.time()
        if not pending:
            return False
        loop, fut = pending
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
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            w = dict(self._state.get("water") or {})
            if w.get("date") != today:
                w = {
                    "date": today,
                    "intakeMl": 0,
                    "goalMl": int(w.get("goalMl", 2400)),
                    "entries": [],
                    "updatedAt": int(time.time() * 1000),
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
    ) -> dict[str, Any]:
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            w = dict(self._state.get("water") or {})
            if w.get("date") != today:
                w = {"date": today, "intakeMl": 0, "goalMl": int(w.get("goalMl", 2400)), "entries": []}
            if goal_ml is not None:
                w["goalMl"] = max(250, min(10000, int(goal_ml)))
            if intake_ml is not None:
                w["intakeMl"] = max(0, min(20000, int(intake_ml)))
            elif add_ml is not None:
                w["intakeMl"] = max(0, min(20000, int(w.get("intakeMl", 0)) + int(add_ml)))
            if isinstance(entries, list):
                w["entries"] = entries[:40]
            w["updatedAt"] = int(time.time() * 1000)
            self._state["water"] = w
            self._save()
            return dict(w)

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
            for k in ("cpu", "ram", "memory", "gpu", "battery", "disk", "hardware", "pc", "laptop", "computer", "wifi", "ethernet")
        ):
            d = mods.get("device")
            if isinstance(d, dict):
                lines.append(
                    f"Local Desktop Telemetry: CPU {d.get('cpuPercent', '?')}%, "
                    f"RAM {d.get('ramUsedGb', '?')}/{d.get('ramTotalGb', '?')} GB, "
                    f"GPU {d.get('gpuName') or 'N/A'} ({d.get('gpuPercent', '?')}%), "
                    f"Power {'AC' if d.get('acOnline', True) else str(d.get('batteryPercent', '?')) + '%'}."
                )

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
