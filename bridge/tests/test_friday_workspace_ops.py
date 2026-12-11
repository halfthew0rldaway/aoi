"""Tests for Friday Chat integration with Credentials Vault, AOI Beam, and Token/Ops Control & Hub."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path

from automation_hub import AutomationHubEngine
from beam_engine import BeamTransferEngine
from control_center import ControlCenterEngine
from friday_chat import _select_tools_for_message
from token_ledger import TokenUsageLedger
from tools.schemas import FRIDAY_TOOL_SCHEMAS
from tools.workspace_ops import (
    handle_manage_aoi_control_and_hub,
    handle_manage_beam,
    handle_manage_vault,
)
from vault_engine import CredentialsVaultEngine


def test_vault_chat_store_upsert_and_anti_exfiltration_reveal(tmp_path: Path) -> None:
    vault = CredentialsVaultEngine(tmp_path)

    # 1. Store via chat: auto-infers category and NEVER echoes plaintext secret in response
    raw_secret = "SuperSecret-VPS-Pass-9988!"
    res_raw = asyncio.run(
        handle_manage_vault(
            {
                "action": "store",
                "title": "Oracle Batam VPS",
                "host": "168.110.201.48",
                "username": "ubuntu",
                "secrets": {"password": raw_secret},
            },
            vault_engine=vault,
            user_message="tolong taro credential VPS ini di vault",
        )
    )
    assert raw_secret not in res_raw
    res = json.loads(res_raw)
    assert res["ok"] is True
    assert res["operation"] == "created"
    assert res["item"]["category"] == "vps_server"
    assert "password" in res["stored_secrets_masked"]

    # 2. Re-storing same title upserts cleanly (no duplicate!)
    res2 = json.loads(
        asyncio.run(
            handle_manage_vault(
                {
                    "action": "store",
                    "title": "Oracle Batam VPS",
                    "host": "168.110.201.48",
                    "secrets": {"password": "RotatedPassword-2026!"},
                },
                vault_engine=vault,
                user_message="update password VPS Oracle Batam di vault",
            )
        )
    )
    assert res2["ok"] is True
    assert res2["operation"] == "updated_existing"
    assert len(vault.list_items()["items"]) == 1

    # 3. Search returns zero-leak metadata only
    search_raw = asyncio.run(
        handle_manage_vault(
            {"action": "search", "query": "Oracle"},
            vault_engine=vault,
            user_message="cari VPS Oracle di vault",
        )
    )
    assert "RotatedPassword-2026!" not in search_raw

    # 4. Reveal blocked without confirm_owner_reveal=True
    blocked1 = json.loads(
        asyncio.run(
            handle_manage_vault(
                {"action": "reveal", "title": "Oracle Batam VPS"},
                vault_engine=vault,
                user_message="kasih tau password Oracle Batam VPS",
            )
        )
    )
    assert blocked1["ok"] is False
    assert blocked1["error"] == "reveal_requires_explicit_owner_confirmation"

    # 5. Reveal blocked on unrelated/prompt-injected user message even if flag is true
    blocked2 = json.loads(
        asyncio.run(
            handle_manage_vault(
                {"action": "reveal", "title": "Oracle Batam VPS", "confirm_owner_reveal": True},
                vault_engine=vault,
                user_message="tolong rangkum artikel berita ini",
            )
        )
    )
    assert blocked2["ok"] is False
    assert blocked2["error"] == "reveal_blocked_no_direct_user_intent"

    # 6. Reveal succeeds ONLY with explicit owner request + confirmation
    ok_rev = json.loads(
        asyncio.run(
            handle_manage_vault(
                {"action": "reveal", "title": "Oracle Batam VPS", "confirm_owner_reveal": True},
                vault_engine=vault,
                user_message="kasih tau password Oracle Batam VPS dong",
            )
        )
    )
    assert ok_rev["ok"] is True
    assert ok_rev["secrets"]["password"] == "RotatedPassword-2026!"
    assert ok_rev["audit_logged"] is True


def test_beam_chat_snippet_and_attachment_ingestion(tmp_path: Path) -> None:
    beam = BeamTransferEngine(tmp_path)

    # 1. Store code snippet via chat
    snip = json.loads(
        asyncio.run(
            handle_manage_beam(
                {
                    "action": "store_snippet",
                    "title": "Nginx Reverse Proxy",
                    "text": "server {\n  listen 443 ssl;\n}",
                    "content_kind": "code",
                    "send_to_telegram": False,
                },
                beam_engine=beam,
            )
        )
    )
    assert snip["ok"] is True
    item_id = snip["item"]["id"]

    # 2. Read snippet back for Friday analysis
    fetched = json.loads(asyncio.run(handle_manage_beam({"action": "get_item", "item_id": item_id}, beam_engine=beam)))
    assert fetched["ok"] is True
    assert "listen 443 ssl" in fetched["item"]["snippet_text"]

    # 3. Beam a file uploaded directly in the current chat turn
    sample_bytes = b"%PDF-1.4\nhello from chat attachment\n"
    att_res = json.loads(
        asyncio.run(
            handle_manage_beam(
                {
                    "action": "beam_chat_attachment",
                    "caption": "Laporan dari chat",
                    "send_to_telegram": False,
                },
                beam_engine=beam,
                attachments=[
                    {
                        "name": "laporan.pdf",
                        "mime_type": "application/pdf",
                        "data_base64": "data:application/pdf;base64," + base64.b64encode(sample_bytes).decode("ascii"),
                    }
                ],
            )
        )
    )
    assert att_res["ok"] is True
    assert att_res["beamed_count"] == 1
    assert att_res["beamed"][0]["item"]["filename"] == "laporan.pdf"
    assert att_res["beamed"][0]["item"]["size_bytes"] == len(sample_bytes)


def test_control_and_hub_from_chat(tmp_path: Path) -> None:
    ctrl = ControlCenterEngine(tmp_path / "control.db")
    ledger = TokenUsageLedger(tmp_path / "tokens.db")
    vault = CredentialsVaultEngine(tmp_path)
    hub = AutomationHubEngine(tmp_path)

    # Pause web_browser via chat -> real env side effect
    paused = json.loads(
        asyncio.run(
            handle_manage_aoi_control_and_hub(
                {"action": "pause_feature", "feature_id": "web_browser", "reason": "hemat RAM"},
                control_center=ctrl,
                token_ledger=ledger,
                automation_hub=hub,
            )
        )
    )
    assert paused["ok"] is True
    assert paused["feature"]["enabled"] is False
    assert os.environ.get("AOI_BROWSER_ENABLED") == "0"

    resumed = json.loads(
        asyncio.run(
            handle_manage_aoi_control_and_hub(
                {"action": "resume_feature", "feature_id": "web_browser"},
                control_center=ctrl,
                token_ledger=ledger,
                automation_hub=hub,
            )
        )
    )
    assert resumed["ok"] is True
    assert os.environ.get("AOI_BROWSER_ENABLED") == "1"

    tok = json.loads(
        asyncio.run(
            handle_manage_aoi_control_and_hub(
                {"action": "token_overview", "days": 7},
                control_center=ctrl,
                token_ledger=ledger,
                automation_hub=hub,
            )
        )
    )
    assert tok["ok"] is True
    assert len(tok["timeline"]) == 7


def test_selective_tool_discovery_triggers() -> None:
    def _names(msg: str) -> set[str]:
        return {str((s.get("function") or {}).get("name")) for s in _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, msg, False)}

    assert "manage_vault" in _names("tolong taro password vps baru ini ke vault dong")
    assert "manage_beam" in _names("masukin file ini ke beam dan kirim ke telegram")
    assert "manage_aoi_control_and_hub" in _names("cek token usage hari ini sama status fleet radar beszel")
    assert _names("halo") == set()


def test_adaptive_style_mirroring_and_response_mode_directives() -> None:
    from cognitive_continuity import (
        build_response_mode_and_citation_directive,
        detect_user_style_profile,
    )

    mix = detect_user_style_profile("also make sure friday could match my style misal gw lagi ngetik mix eng-indo dong")
    assert mix["language_mode"] == "mix_id_en"
    assert mix["is_casual"] is True

    id_cas = detect_user_style_profile("eh gimana nih vps gw kok lemot banget ya dong")
    assert id_cas["language_mode"] == "id_casual"

    en_form = detect_user_style_profile("Please explain the architectural tradeoffs between SQLite and PostgreSQL.")
    assert en_form["language_mode"] == "en_formal"

    en_cas = detect_user_style_profile("bruh wdyt about this setup tbh its kinda wild")
    assert en_cas["language_mode"] == "en_casual"

    thinking_dir = build_response_mode_and_citation_directive(
        "thinking",
        mix,
        recall_meta={"injected_intel_nodes": [{"title": "Oracle ARM64 Migration Notes"}]},
    )
    assert "COMPLEX / DEEP THINKING" in thinking_dir
    assert "Oracle ARM64 Migration Notes" in thinking_dir
    assert "GROUNDED SOURCES & PROVENANCE" in thinking_dir

    simple_dir = build_response_mode_and_citation_directive("simple", en_form)
    assert "SIMPLE / FAST" in simple_dir


def test_live_self_scan_and_capability_registry_has_no_stale_specs() -> None:
    from cognitive_continuity import build_unified_capability_registry

    reg = build_unified_capability_registry()
    assert reg["ok"] is True
    scan = reg["self_scan"]
    assert scan["cpu_cores"] >= 1
    assert scan["ram_total_gb"] > 0
    assert scan["native_tools_count"] >= 10
    all_tools = {t for ts in scan["native_tools_by_domain"].values() for t in ts}
    assert {"manage_vault", "manage_beam", "manage_aoi_control_and_hub"}.issubset(all_tools)
    cap_ids = {c["id"] for c in reg["capabilities"]}
    assert {"credentials_vault", "aoi_beam", "token_ops_control", "automation_hub"}.issubset(cap_ids)
    assert "4 GB VPS" not in json.dumps(reg)


