"""Chat tool handlers for AOI Credentials Vault, AOI Beam (2-Way Telegram), and Token/Ops Control & Hub.

Pure domain tool module: NEVER imports `friday_api` or `api.*`.
Enforces strict anti-exfiltration guards on Vault reveals, masked write confirmations,
SHA-256 verified Beam ingestion of chat attachments, and real runtime gating on Control Center.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
from typing import Any

from vault_engine import VAULT_CATEGORIES, VAULT_ENVIRONMENTS

_BEAM_CHUNK_BYTES = 4 * 1024 * 1024


_REVEAL_INTENT_RE = re.compile(
    r"\b(password|passwd|pw|sandi|api[\s_-]?key|token|secret|kunci|credential|kredensial|reveal|tampilkan|lihat|kasih\s*tau|ambil(?:in)?|pull|berapa\s+pass|apa\s+pass)\b",
    re.IGNORECASE,
)


def _mask_secret(value: str) -> str:
    s = str(value or "")
    if not s:
        return ""
    if len(s) <= 6:
        return f"•••• ({len(s)} chars)"
    return f"{s[:2]}••••{s[-3:]} ({len(s)} chars)"


def _infer_vault_category(title: str, host: str, url: str, secrets: dict[str, Any]) -> str:
    blob = f"{title} {host} {url}".lower()
    if any(k in blob for k in ("vps", "server", "ssh", "ubuntu", "oracle", "tencent", "fedora", "tailscale")):
        return "vps_server"
    if secrets.get("api_key") or any(k in blob for k in ("api", "router", "openai", "gemini", "clario", "ariaseta", "oauth", "token", "bot")):
        return "api_key"
    if any(k in blob for k in ("postgres", "mysql", "redis", "mongo", "qdrant", "database", "db")):
        return "database"
    if any(k in blob for k in ("oci", "aws", "gcp", "cloudflare", "azure", "cloud")):
        return "cloud_account"
    if any(k in blob for k in ("gmail", "email", "mail", "smtp", "imap")):
        return "email"
    if url or any(k in blob for k in ("login", "dashboard", "kulon", "kampus", "site", "web", "portal")):
        return "web_login"
    return "other"


def _find_vault_item(vault_engine: Any, *, item_id: str = "", title: str = "") -> dict[str, Any] | None:
    res = vault_engine.list_items(include_trash=False)
    items = res.get("items") or [] if isinstance(res, dict) else list(res or [])
    if item_id:
        for it in items:
            if it.get("id") == item_id:
                return it
    if title:
        target = title.strip().lower()
        for it in items:
            if str(it.get("title") or "").strip().lower() == target:
                return it
        for it in items:
            if target in str(it.get("title") or "").strip().lower():
                return it
    return None


async def handle_manage_vault(
    args: dict[str, Any],
    *,
    vault_engine: Any | None,
    user_message: str = "",
) -> str:
    if vault_engine is None:
        return json.dumps({"ok": False, "error": "Credentials Vault engine is not initialized."}, ensure_ascii=False)

    action = str(args.get("action") or "list").strip().lower()

    if action == "status":
        st = await asyncio.to_thread(vault_engine.get_status)
        return json.dumps({"ok": True, "status": st}, ensure_ascii=False)

    if action in {"list", "search"}:
        q = str(args.get("query") or "").strip()
        cat = str(args.get("category") or "").strip()
        env = str(args.get("environment") or "").strip()
        pinned_only = bool(args.get("pinned_only", False))
        limit = max(1, min(30, int(args.get("limit") or 15)))
        res = await asyncio.to_thread(
            vault_engine.list_items,
            query=q,
            category=cat,
            environment=env,
            only_pinned=pinned_only,
            include_trash=False,
        )
        items = res.get("items") or [] if isinstance(res, dict) else list(res or [])
        return json.dumps(
            {
                "ok": True,
                "count": len(items),
                "items": items[:limit],
                "security_note": "Zero-leak metadata only; plaintext secrets are encrypted at rest and never returned in search.",
            },
            ensure_ascii=False,
        )

    if action == "get_metadata":
        item = await asyncio.to_thread(
            _find_vault_item,
            vault_engine,
            item_id=str(args.get("item_id") or "").strip(),
            title=str(args.get("title") or "").strip(),
        )
        if not item:
            return json.dumps({"ok": False, "error": "Vault item not found."}, ensure_ascii=False)
        return json.dumps({"ok": True, "item": item}, ensure_ascii=False)

    if action in {"store", "update"}:
        title = str(args.get("title") or "").strip()
        item_id = str(args.get("item_id") or "").strip()
        if action == "store" and not title:
            return json.dumps({"ok": False, "error": "title is required to store a Vault entry."}, ensure_ascii=False)

        raw_secrets = args.get("secrets") if isinstance(args.get("secrets"), dict) else {}
        # Also accept flat convenience secret fields if model passed them directly
        secret_fields = (
            "password",
            "api_key",
            "token",
            "private_key",
            "recovery_codes",
            "totp_secret",
            "connection_string",
            "secret_notes",
        )
        secrets_clean: dict[str, str] = {}
        for sf in secret_fields:
            val = raw_secrets.get(sf) if sf in raw_secrets else args.get(sf)
            if val is not None and str(val).strip():
                secrets_clean[sf] = str(val).strip()

        host = str(args.get("host") or "").strip()
        url = str(args.get("url") or "").strip()
        category = str(args.get("category") or "").strip().lower()
        if category not in VAULT_CATEGORIES:
            category = _infer_vault_category(title, host, url, secrets_clean)

        environment = str(args.get("environment") or "personal").strip().lower()
        if environment not in VAULT_ENVIRONMENTS:
            environment = "personal"

        existing = await asyncio.to_thread(
            _find_vault_item,
            vault_engine,
            item_id=item_id,
            title=title if action == "store" else "",
        )

        payload: dict[str, Any] = {}
        for field in ("title", "provider", "username", "email", "host", "private_ip", "tailscale_ip", "port", "url", "notes", "expires_at"):
            if field in args and args[field] is not None:
                payload[field] = str(args[field]).strip()
        if title:
            payload["title"] = title
        payload["category"] = category
        payload["environment"] = environment
        if "tags" in args and isinstance(args["tags"], list):
            payload["tags"] = [str(t).strip() for t in args["tags"] if str(t).strip()]
        if "pinned" in args and args["pinned"] is not None:
            payload["pinned"] = bool(args["pinned"])
        if "rotate_every_days" in args and args["rotate_every_days"] is not None:
            payload["rotate_every_days"] = max(0, min(3650, int(args["rotate_every_days"])))
        elif not existing and category == "api_key":
            payload["rotate_every_days"] = 90
        if "custom_fields" in args and isinstance(args["custom_fields"], list):
            payload["custom_fields"] = args["custom_fields"]
        if secrets_clean:
            payload["secrets"] = secrets_clean

        if existing:
            saved = await asyncio.to_thread(vault_engine.update_item, existing["id"], payload)
            op = "updated_existing"
        else:
            saved = await asyncio.to_thread(vault_engine.create_item, payload)
            op = "created"

        masked = {k: _mask_secret(v) for k, v in secrets_clean.items()}
        return json.dumps(
            {
                "ok": True,
                "operation": op,
                "item": saved,
                "stored_secrets_masked": masked,
                "security_note": "Secrets encrypted at rest in vault.db; prior version archived automatically on update.",
            },
            ensure_ascii=False,
        )

    if action == "reveal":
        if not bool(args.get("confirm_owner_reveal", False)):
            return json.dumps(
                {
                    "ok": False,
                    "error": "reveal_requires_explicit_owner_confirmation",
                    "detail": "Set confirm_owner_reveal=true ONLY when Bleu explicitly asked to retrieve this specific secret in the current message.",
                },
                ensure_ascii=False,
            )
        if not _REVEAL_INTENT_RE.search(user_message or ""):
            return json.dumps(
                {
                    "ok": False,
                    "error": "reveal_blocked_no_direct_user_intent",
                    "detail": "Blocked secret reveal because the current user message did not explicitly request a password/key/token retrieval.",
                },
                ensure_ascii=False,
            )
        item = await asyncio.to_thread(
            _find_vault_item,
            vault_engine,
            item_id=str(args.get("item_id") or "").strip(),
            title=str(args.get("title") or "").strip(),
        )
        if not item:
            return json.dumps({"ok": False, "error": "Vault item not found."}, ensure_ascii=False)
        rev = await asyncio.to_thread(vault_engine.reveal_item, item["id"], actor="friday_chat_owner")
        return json.dumps(
            {
                "ok": True,
                "item_id": item["id"],
                "title": item["title"],
                "category": item["category"],
                "username": item.get("username", ""),
                "host": item.get("host", ""),
                "tailscale_ip": item.get("tailscale_ip", ""),
                "url": item.get("url", ""),
                "secrets": rev.get("secrets", {}),
                "audit_logged": True,
            },
            ensure_ascii=False,
        )

    return json.dumps({"ok": False, "error": f"Unknown vault action '{action}'."}, ensure_ascii=False)


async def handle_manage_beam(
    args: dict[str, Any],
    *,
    beam_engine: Any | None,
    attachments: list[dict[str, Any]] | None = None,
) -> str:
    if beam_engine is None:
        return json.dumps({"ok": False, "error": "AOI Beam engine is not initialized."}, ensure_ascii=False)

    action = str(args.get("action") or "list").strip().lower()

    if action == "status":
        st = await asyncio.to_thread(beam_engine.get_status)
        return json.dumps({"ok": True, "status": st}, ensure_ascii=False)

    if action in {"list", "search"}:
        q = str(args.get("query") or "").strip()
        direction = str(args.get("direction") or "").strip()
        if direction == "all":
            direction = ""
        limit = max(1, min(30, int(args.get("limit") or 12)))
        res = await asyncio.to_thread(
            beam_engine.list_items,
            query=q,
            direction=direction,
            include_trash=False,
        )
        items = res.get("items") or [] if isinstance(res, dict) else list(res or [])
        return json.dumps({"ok": True, "count": len(items), "items": items[:limit]}, ensure_ascii=False)

    if action == "get_item":
        item_id = str(args.get("item_id") or "").strip()
        query = str(args.get("query") or "").strip()
        res = await asyncio.to_thread(beam_engine.list_items, query=query if not item_id else "", include_trash=False)
        all_items = res.get("items") or [] if isinstance(res, dict) else list(res or [])
        item = None
        if item_id:
            for it in all_items:
                if it.get("id") == item_id:
                    item = it
                    break
        elif all_items:
            item = all_items[0]
        if not item:
            return json.dumps({"ok": False, "error": "Beam item not found."}, ensure_ascii=False)
        out = dict(item)
        if isinstance(out.get("snippet_text"), str) and len(out["snippet_text"]) > 6000:
            out["snippet_text"] = out["snippet_text"][:6000] + "\n... [truncated]"
        out["download_url"] = f"/api/beam/items/{item['id']}/download"
        return json.dumps({"ok": True, "item": out}, ensure_ascii=False)

    if action == "store_snippet":
        text = str(args.get("text") or "").strip()
        if not text:
            return json.dumps({"ok": False, "error": "text is required for store_snippet."}, ensure_ascii=False)
        send_tg = bool(args.get("send_to_telegram", False))
        item = await asyncio.to_thread(
            beam_engine.create_snippet,
            title=str(args.get("title") or args.get("caption") or "Chat Snippet").strip(),
            text=text,
            rich_html=str(args.get("rich_html") or "").strip(),
            content_format=str(args.get("content_kind") or "auto").strip(),
            language=str(args.get("language") or "").strip(),
            direction="aoi_to_telegram" if send_tg else "local_drop",
            ttl_preset="30d",
        )
        tg_res = None
        if send_tg:
            tg_res = await beam_engine.send_item_to_telegram(item["id"])
        return json.dumps({"ok": True, "item": item, "telegram_delivery": tg_res}, ensure_ascii=False)

    if action == "beam_chat_attachment":
        atts = list(attachments or [])
        if not atts:
            return json.dumps(
                {
                    "ok": False,
                    "error": "no_chat_attachments",
                    "detail": "No files were uploaded in the current chat turn. Ask Bleu to attach a file or paste text.",
                },
                ensure_ascii=False,
            )
        target_name = str(args.get("attachment_name") or "").strip().lower()
        idx = args.get("attachment_index")
        selected: list[dict[str, Any]] = []
        if idx is not None:
            i = int(idx)
            if 0 <= i < len(atts):
                selected = [atts[i]]
        elif target_name:
            selected = [a for a in atts if target_name in str(a.get("name") or "").lower()]
        if not selected:
            selected = atts[:3]

        send_tg = bool(args.get("send_to_telegram", True))
        caption = str(args.get("caption") or "").strip()
        beamed: list[dict[str, Any]] = []

        for att in selected:
            fname = str(att.get("name") or "chat-upload.bin").strip()[:160]
            mime = str(att.get("mime_type") or "application/octet-stream").strip()
            text_content = str(att.get("text_content") or "")
            b64_raw = str(att.get("data_base64") or "").strip()
            if "," in b64_raw and b64_raw.startswith("data:"):
                b64_raw = b64_raw.split(",", 1)[1]

            if b64_raw:
                raw_bytes = base64.b64decode(b64_raw, validate=False)
            elif text_content:
                raw_bytes = text_content.encode("utf-8")
                if not mime or mime == "application/octet-stream":
                    mime = "text/plain"
            else:
                continue

            item = await asyncio.to_thread(
                beam_engine.save_direct_file,
                filename=fname,
                content=raw_bytes,
                mime_type=mime,
                caption=caption or f"Beamed from Friday Chat ({fname})",
                direction="aoi_to_telegram" if send_tg else "local_drop",
                ttl_preset="30d",
                tags=["from-chat"],
            )
            tg_res = None
            if send_tg:
                tg_res = await beam_engine.send_item_to_telegram(item["id"])
            beamed.append({"item": item, "telegram_delivery": tg_res})

        return json.dumps({"ok": True, "beamed_count": len(beamed), "beamed": beamed}, ensure_ascii=False)

    if action == "send_to_telegram":
        item_id = str(args.get("item_id") or "").strip()
        if not item_id:
            res = await asyncio.to_thread(beam_engine.list_items, include_trash=False)
            latest = res.get("items") or [] if isinstance(res, dict) else list(res or [])
            if not latest:
                return json.dumps({"ok": False, "error": "No items in Beam to send."}, ensure_ascii=False)
            item_id = latest[0]["id"]
        res = await beam_engine.send_item_to_telegram(item_id)
        return json.dumps({"ok": bool(res.get("ok", True)), "item_id": item_id, "delivery": res}, ensure_ascii=False)

    if action == "sync_telegram":
        res = await asyncio.to_thread(beam_engine.sync_openclaw_inbound_media)
        return json.dumps({"ok": True, **res}, ensure_ascii=False)

    if action == "create_share_link":
        item_id = str(args.get("item_id") or "").strip()
        if not item_id:
            return json.dumps({"ok": False, "error": "item_id is required."}, ensure_ascii=False)
        hours = max(1, min(720, int(args.get("hours") or 24)))
        max_dl = max(1, min(100, int(args.get("max_downloads") or 5)))
        res = await asyncio.to_thread(beam_engine.create_share_link, item_id, hours=hours, max_downloads=max_dl)
        return json.dumps({"ok": True, **res}, ensure_ascii=False)

    return json.dumps({"ok": False, "error": f"Unknown beam action '{action}'."}, ensure_ascii=False)


async def handle_manage_aoi_control_and_hub(
    args: dict[str, Any],
    *,
    control_center: Any | None,
    token_ledger: Any | None,
    automation_hub: Any | None,
    intel_engine: Any | None = None,
    vault_engine: Any | None = None,
) -> str:
    action = str(args.get("action") or "token_overview").strip().lower()

    if action == "token_overview":
        if token_ledger is None:
            return json.dumps({"ok": False, "error": "Token ledger unavailable."}, ensure_ascii=False)
        days = max(1, min(60, int(args.get("days") or 14)))
        usage = await asyncio.to_thread(token_ledger.get_summary, recent_limit=10)
        timeline = await asyncio.to_thread(token_ledger.get_daily_timeline, days=days)
        return json.dumps({"ok": True, "usage": usage, "timeline": timeline}, ensure_ascii=False)

    if action == "list_features":
        if control_center is None:
            return json.dumps({"ok": False, "error": "Control Center unavailable."}, ensure_ascii=False)
        today_src = await asyncio.to_thread(token_ledger.get_today_tokens_by_source) if token_ledger else {}
        feats = await asyncio.to_thread(control_center.list_features, today_tokens_by_source=today_src)
        return json.dumps({"ok": True, "count": len(feats), "features": feats}, ensure_ascii=False)

    if action in {"pause_feature", "resume_feature", "update_schedule"}:
        if control_center is None:
            return json.dumps({"ok": False, "error": "Control Center unavailable."}, ensure_ascii=False)
        fid = str(args.get("feature_id") or "").strip()
        if not fid:
            return json.dumps({"ok": False, "error": "feature_id is required."}, ensure_ascii=False)
        patch: dict[str, Any] = {}
        if action == "pause_feature":
            patch["enabled"] = False
            patch["paused_reason"] = str(args.get("reason") or "Paused by Bleu via Friday Chat")
        elif action == "resume_feature":
            patch["enabled"] = True
            patch["paused_reason"] = ""
        else:
            for k in ("schedule_enabled", "active_start_wib", "active_end_wib", "days_of_week", "interval_minutes", "daily_token_cap"):
                if k in args and args[k] is not None:
                    patch[k] = args[k]
        updated = await asyncio.to_thread(control_center.update_feature, fid, patch)
        if "enabled" in patch:
            if fid == "intel_crawler" and intel_engine is not None:
                intel_engine.toggle_auto_scheduler(bool(updated["enabled"]))
            elif fid == "web_browser":
                os.environ["AOI_BROWSER_ENABLED"] = "1" if updated["enabled"] else "0"
        return json.dumps({"ok": True, "feature": updated}, ensure_ascii=False)

    if action in {"freeze_all_background", "resume_all_background"}:
        if control_center is None:
            return json.dumps({"ok": False, "error": "Control Center unavailable."}, ensure_ascii=False)
        paused = action == "freeze_all_background"
        affected = await asyncio.to_thread(control_center.freeze_all_background, paused=paused)
        for fid in affected:
            if fid == "intel_crawler" and intel_engine is not None:
                intel_engine.toggle_auto_scheduler(not paused)
            elif fid == "web_browser":
                os.environ["AOI_BROWSER_ENABLED"] = "0" if paused else "1"
        return json.dumps({"ok": True, "paused": paused, "affected": affected}, ensure_ascii=False)

    if action == "fleet_radar":
        if automation_hub is None:
            return json.dumps({"ok": False, "error": "Automation Hub unavailable."}, ensure_ascii=False)
        fleet = await automation_hub.get_fleet_radar()
        return json.dumps({"ok": True, "fleet": fleet}, ensure_ascii=False)

    if action == "renewals_radar":
        if automation_hub is None:
            return json.dumps({"ok": False, "error": "Automation Hub unavailable."}, ensure_ascii=False)
        vault_items = []
        if vault_engine is not None:
            v_res = await asyncio.to_thread(vault_engine.list_items, include_trash=False)
            vault_items = v_res.get("items") or [] if isinstance(v_res, dict) else []
        ren = await asyncio.to_thread(automation_hub.build_renewal_radar, vault_items)
        return json.dumps({"ok": True, "renewals": ren}, ensure_ascii=False)

    if action == "kulon_status":
        if automation_hub is None:
            return json.dumps({"ok": False, "error": "Automation Hub unavailable."}, ensure_ascii=False)
        probe = bool(args.get("probe_live", True))
        res = await automation_hub.get_kulon_autopilot_status(probe_live=probe)
        return json.dumps({"ok": True, "kulon": res}, ensure_ascii=False)

    if action == "watchers_list":
        if automation_hub is None:
            return json.dumps({"ok": False, "error": "Automation Hub unavailable."}, ensure_ascii=False)
        res = await asyncio.to_thread(automation_hub.list_watchers)
        return json.dumps({"ok": True, **res}, ensure_ascii=False)

    if action == "watcher_add":
        if automation_hub is None:
            return json.dumps({"ok": False, "error": "Automation Hub unavailable."}, ensure_ascii=False)
        label = str(args.get("label") or "").strip()
        url = str(args.get("url") or "").strip()
        if not label or not url:
            return json.dumps({"ok": False, "error": "label and url are required."}, ensure_ascii=False)
        res = await asyncio.to_thread(
            automation_hub.add_watcher,
            label=label,
            url=url,
            selector_keyword=str(args.get("selector_keyword") or "").strip(),
        )
        return json.dumps({"ok": True, "watcher": res}, ensure_ascii=False)

    if action == "watcher_check":
        if automation_hub is None:
            return json.dumps({"ok": False, "error": "Automation Hub unavailable."}, ensure_ascii=False)
        wid = str(args.get("watcher_id") or "").strip()
        if not wid:
            return json.dumps({"ok": False, "error": "watcher_id is required."}, ensure_ascii=False)
        res = await automation_hub.check_watcher(wid)
        return json.dumps({"ok": True, **res}, ensure_ascii=False)

    return json.dumps({"ok": False, "error": f"Unknown control/hub action '{action}'."}, ensure_ascii=False)


async def handle_inspect_system_awareness(
    args: dict[str, Any],
    *,
    system_awareness: Any | None,
    control_center: Any | None = None,
    openclaw_bridge: Any | None = None,
    vault_engine: Any | None = None,
    beam_engine: Any | None = None,
    automation_hub: Any | None = None,
    intel_engine: Any | None = None,
) -> str:
    """Read-only operational self-inspection tool for Friday."""
    if system_awareness is None:
        return json.dumps({"ok": False, "error": "SystemAwarenessEngine is not initialized."}, ensure_ascii=False)

    section = str(args.get("section") or "overview").strip().lower()
    do_refresh = bool(args.get("refresh", False))

    if do_refresh or system_awareness.get_current_manifest() is None:
        await asyncio.to_thread(
            system_awareness.reconcile,
            trigger="friday_tool_refresh" if do_refresh else "friday_tool_lazy_init",
            control_center=control_center,
            openclaw_bridge=openclaw_bridge,
            vault_engine=vault_engine,
            beam_engine=beam_engine,
            automation_hub=automation_hub,
            intel_engine=intel_engine,
        )

    overview = await asyncio.to_thread(system_awareness.get_overview)
    manifest = overview.get("manifest") or {}
    health = overview.get("awareness_health") or {}

    if section == "identity":
        return json.dumps({"ok": True, "identity": manifest.get("identity"), "git": manifest.get("git")}, ensure_ascii=False)
    if section in {"infrastructure", "resources"}:
        live_infra = await asyncio.to_thread(system_awareness.collect_infrastructure_manifest)
        return json.dumps({"ok": True, "infrastructure": live_infra}, ensure_ascii=False)
    if section == "installed":
        return json.dumps({"ok": True, "installed_components": manifest.get("installed_components")}, ensure_ascii=False)
    if section == "capabilities":
        return json.dumps(
            {
                "ok": True,
                "capabilities": manifest.get("capabilities"),
                "registered_tools_count": len(manifest.get("registered_tools") or []),
                "awareness_health": health,
            },
            ensure_ascii=False,
        )
    if section == "changelog":
        lim = max(1, min(50, int(args.get("limit") or 15)))
        ctype = str(args.get("change_type") or "").strip()
        entries = await asyncio.to_thread(system_awareness.list_changelog, limit=lim, change_type=ctype)
        return json.dumps({"ok": True, "count": len(entries), "changelog": entries}, ensure_ascii=False)
    if section == "relationships":
        return json.dumps({"ok": True, "architecture_relationships": manifest.get("architecture_relationships")}, ensure_ascii=False)
    if section == "limitations":
        return json.dumps({"ok": True, "known_limitations": manifest.get("known_limitations"), "awareness_health": health}, ensure_ascii=False)
    if section == "health":
        return json.dumps({"ok": True, "awareness_health": health}, ensure_ascii=False)

    # Compact overview
    caps = manifest.get("capabilities") or []
    return json.dumps(
        {
            "ok": True,
            "app_version": manifest.get("app_version"),
            "git": manifest.get("git"),
            "identity": manifest.get("identity"),
            "infrastructure_summary": (manifest.get("infrastructure") or {}).get("summary"),
            "infrastructure": manifest.get("infrastructure"),
            "capabilities_summary": [
                {"id": c["id"], "label": c["label"], "state": c["operational_state"], "reason": c["state_reason"]}
                for c in caps
            ],
            "registered_tools_count": len(manifest.get("registered_tools") or []),
            "recent_changelog": (overview.get("recent_changelog") or [])[:8],
            "awareness_health": health,
        },
        ensure_ascii=False,
    )

