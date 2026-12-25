"""Comprehensive unit & API tests for Friday Voice Resource Manager."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

import voice_engine
from friday_api import create_app
from voice_resource_manager import (
    CANONICAL_LANGUAGE,
    CANONICAL_PRIMARY_MODEL,
    CANONICAL_PROVIDER,
    CANONICAL_SECONDARY_MODEL,
    CANONICAL_VOICE_ID,
    ConversationSpeechComposer,
    MultiLayerVoiceCache,
    VoiceResourceManager,
    classify_gemini_http_failure,
)


def _seed_ws(tmp_path: Path) -> Path:
    for sub in ("brain", "config", "memory", "skills"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_credential_registry_security_project_isolation_and_no_quota_circumvention(
    tmp_path: Path, monkeypatch
) -> None:
    secret_a = "AIzaSyTESTFAKEKEYAAAAAAAAAAAAAAAAAAAAA1"
    secret_b = "AQ.Ab8RN6TESTFAKEKEYBBBBBBBBBBBBBBBBBBBBBBBB2"
    secret_c = "AQ.Ab8RN6TESTFAKEKEYCCCCCCCCCCCCCCCCCCCCCCCC3"

    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_A", secret_a)
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_A", "proj_alpha")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_TIER_A", "free")

    # Key B shares proj_alpha -> MUST share quota bucket with Key A!
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_B", secret_b)
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_B", "proj_alpha")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_TIER_B", "free")

    # Key C is on distinct free-tier proj_beta
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_C", secret_c)
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_C", "proj_beta")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_TIER_C", "free")
    monkeypatch.setenv("FRIDAY_VOICE_SELECTION_POLICY", "authorized_failover")
    monkeypatch.setenv("FRIDAY_VOICE_ACTIVE_RESOURCE", "gemini_project_a")

    mgr = VoiceResourceManager(cache_dir=tmp_path / "cache")
    diag = mgr.diagnostics_snapshot(
        voice_config=voice_engine.get_canonical_voice_config(),
        metrics=voice_engine.PLAYBACK_COORDINATOR.metrics_dict(),
    )

    # 1. All 3 credentials loaded, zero secrets leaked anywhere in serialized diagnostics!
    assert len(diag["resources"]) == 3
    serialized = json.dumps(diag)
    for sec in (secret_a, secret_b, secret_c):
        assert sec not in serialized
    assert diag["remaining_quota"] is None
    assert diag["remaining_quota_status"] == "unknown"
    assert diag["quota_bypass_rotation_allowed"] is False

    # 2. Same-project keys (A & B) collapse to 1 project bucket -> 2 total project buckets, not 3!
    assert len(diag["projects"]) == 2
    assert {p["project_id"] for p in diag["projects"]} == {"proj_alpha", "proj_beta"}

    # 3. Redaction scrubs raw secrets from error text
    redacted = mgr.redact_secrets(f"Upstream failed with {secret_a} and {secret_b}")
    assert secret_a not in redacted and secret_b not in redacted
    assert "[REDACTED_VOICE_KEY]" in redacted

    # 4. Daily quota exhaustion on free-tier proj_alpha MUST NOT rotate to free-tier proj_beta!
    for model in (CANONICAL_PRIMARY_MODEL, CANONICAL_SECONDARY_MODEL):
        mgr.record_failure(
            "gemini_project_a",
            model,
            status_code=429,
            body_text="RESOURCE_EXHAUSTED: Quota exceeded for quota metric RequestsPerDay",
        )
    rec, ready, err = mgr.select_resource_and_models([CANONICAL_PRIMARY_MODEL, CANONICAL_SECONDARY_MODEL])
    assert rec is None
    assert ready == []
    assert err is not None and err[1] == 429

    # 5. Distinct HTTP error classification
    assert classify_gemini_http_failure(429, "RequestsPerDay exceeded")[0] == "daily_quota_exhausted"
    assert classify_gemini_http_failure(429, "Too many concurrent requests")[0] == "concurrency_limit"
    assert classify_gemini_http_failure(429, "Rate limit exceeded", "45")[0] == "rate_limit_rpm"
    assert classify_gemini_http_failure(401, "API_KEY_INVALID")[0] == "auth_error"
    assert classify_gemini_http_failure(403, "PERMISSION_DENIED")[0] == "permission_error"
    assert classify_gemini_http_failure(404, "Model not found")[0] == "model_unavailable"


def test_duplicate_credentials_collapse_to_same_quota_bucket(tmp_path: Path, monkeypatch) -> None:
    same_key = "AIzaSyDUPLICATEKEYVALUE123456789012345"
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_A", same_key)
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_A", "proj_one")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_B", same_key)
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_B", "proj_two_claimed")
    monkeypatch.delenv("FRIDAY_VOICE_GEMINI_KEY_C", raising=False)

    mgr = VoiceResourceManager(cache_dir=tmp_path / "cache")
    diag = mgr.diagnostics_snapshot(voice_config={}, metrics={})
    res_b = next(r for r in diag["resources"] if r["slot"] == "B")
    assert res_b["duplicate_of"] == "gemini_project_a"
    assert res_b["project_id"] == "proj_one"
    assert len(diag["projects"]) == 1


def test_conversation_speech_composer_natural_speech_and_privacy_classification() -> None:
    # Compact telemetry line becomes natural spoken English & is marked memory-only (never stale disk replay)
    tel = ConversationSpeechComposer.compose("CPU: 78% | RAM: 12.4 GB | GPU: 65%")
    assert tel.speakable is True
    assert "CPU is at 78 percent" in tel.spoken_text
    assert "12.4 gigabytes" in tel.spoken_text
    assert "GPU usage is at 65 percent" in tel.spoken_text
    assert tel.cache_policy == "memory_only"

    # Internal reasoning & tool status are skipped
    assert ConversationSpeechComposer.compose("<think>internal plan</think>").speakable is False
    assert ConversationSpeechComposer.compose("[tool] running grep", intent_kind="internal_status").speakable is False

    # Pure JSON becomes natural spoken summary
    js = ConversationSpeechComposer.compose('{"status": "ok", "items": [1, 2, 3, 4, 5]}')
    assert js.speakable is True and "structured data on screen" in js.spoken_text

    # Markdown code fence & raw URLs are naturalized
    md = ConversationSpeechComposer.compose("See https://github.com/example/repo?token=1\n```python\nprint(1)\n```")
    assert "https://" not in md.spoken_text
    assert "github.com" in md.spoken_text
    assert "code snippet on screen" in md.spoken_text

    # Static reusable phrase gets Layer A static policy
    ack = ConversationSpeechComposer.compose("Done.")
    assert ack.is_static_phrase is True and ack.cache_policy == "static"

    # Sensitive content is strictly excluded from caching
    for secret_line in (
        "Your password is hunter2.",
        "Your OTP verification code is 482910.",
        "Email sent to alice@example.com.",
        "Your account balance is $4,250.",
    ):
        comp = ConversationSpeechComposer.compose(secret_line)
        assert comp.cache_policy == "no_cache"


def test_multi_layer_cache_integrity_eviction_ttl_and_privacy(tmp_path: Path) -> None:
    cache = MultiLayerVoiceCache(
        cache_dir=tmp_path / "voice_cache",
        max_disk_mb=0.02,  # ~20 KB cap for deterministic LRU eviction test
        max_disk_entries=10,
        static_ttl_sec=3600,
        turn_ttl_sec=60,
    )

    pcm_a = b"\x01\x02" * 2048  # 4 KB
    pcm_b = b"\x03\x04" * 2048
    k_static = cache.build_cache_key(spoken_text="Done.")
    k_turn1 = cache.build_cache_key(spoken_text="Good evening, everything looks calm.")
    k_turn_diff_model = cache.build_cache_key(
        spoken_text="Good evening, everything looks calm.",
        model=CANONICAL_SECONDARY_MODEL,
    )
    assert k_turn1 != k_turn_diff_model

    # Layer A static phrase stores on disk & hits static layer
    cache.store(k_static, pcm_a, {"voice_id": CANONICAL_VOICE_ID}, cache_policy="static")
    hit_s = cache.lookup(k_static, namespace_hint="static")
    assert hit_s is not None and hit_s[2] == "static" and hit_s[0] == pcm_a

    # Layer B exact turn stores on disk; Layer C session hit works across same (conv:resp)
    cache.store(k_turn1, pcm_b, {"voice_id": CANONICAL_VOICE_ID}, cache_policy="exact_turn", session_turn_id="c1:r1")
    hit_c = cache.lookup(k_turn1, session_turn_id="c1:r1")
    assert hit_c is not None and hit_c[2] == "session"

    # Sensitive policy ("no_cache") NEVER writes to disk or memory
    k_priv = cache.build_cache_key(spoken_text="Your verification code is 991234.")
    cache.store(k_priv, pcm_a, {"voice_id": CANONICAL_VOICE_ID}, cache_policy="no_cache")
    assert cache.lookup(k_priv) is None

    # Corrupt disk audio fails SHA-256 check and is rejected & purged
    cache._mem.clear()
    pcm_file = tmp_path / "voice_cache" / "turns" / f"{k_turn1}.pcm"
    assert pcm_file.is_file()
    pcm_file.write_bytes(b"\xff" * 4096)  # corrupt bytes!
    assert cache.lookup(k_turn1) is None
    assert cache.corrupt_rejected == 1
    assert not pcm_file.exists()

    # Disk LRU eviction enforces max_disk_bytes cleanly
    for idx in range(10):
        k = cache.build_cache_key(spoken_text=f"Eviction entry number {idx} with distinct wording.")
        cache.store(k, bytes([idx % 250]) * 4096, {"voice_id": CANONICAL_VOICE_ID}, cache_policy="exact_turn")
    st = cache.stats()
    assert st["disk_kb"] <= 24.0

    # TTL expiration rejects expired entry
    short_cache = MultiLayerVoiceCache(cache_dir=tmp_path / "ttl_cache", turn_ttl_sec=0.05)
    k_ttl = short_cache.build_cache_key(spoken_text="Short lived clip.")
    short_cache.store(k_ttl, pcm_a, {"voice_id": CANONICAL_VOICE_ID}, cache_policy="exact_turn")
    time.sleep(0.08)
    assert short_cache.lookup(k_ttl) is None


def test_inflight_deduplication_coalesces_concurrent_requests(monkeypatch) -> None:
    calls = 0

    async def fake_stream(raw_text: str, **kwargs):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.03)

        async def _gen():
            yield b"\x01\x00" * 1200

        return _gen(), {
            "provider": CANONICAL_PROVIDER,
            "engine": CANONICAL_PROVIDER,
            "voice_id": CANONICAL_VOICE_ID,
            "voice_name": "Aoede",
            "language": CANONICAL_LANGUAGE,
            "accent": "British English",
            "model": CANONICAL_PRIMARY_MODEL,
            "sample_rate": "24000",
            "cached": "0",
            "cache_layer": "miss",
        }

    monkeypatch.setattr(voice_engine, "stream_gemini_tts_pcm", fake_stream)

    async def _run():
        r1, r2, r3 = await asyncio.gather(
            voice_engine.synthesize_speech_with_meta("Concurrent request dedup test."),
            voice_engine.synthesize_speech_with_meta("Concurrent request dedup test."),
            voice_engine.synthesize_speech_with_meta("Concurrent request dedup test."),
        )
        return r1, r2, r3

    r1, r2, r3 = asyncio.run(_run())
    assert calls == 1
    assert r1[0] == r2[0] == r3[0]
    assert r2[2]["cache_layer"] == "inflight_dedup" or r3[2]["cache_layer"] == "inflight_dedup"


def test_voice_diagnostics_validate_select_and_clear_cache_endpoints(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_A", "AIzaSyENDPOINTKEYAAAAAAAAAAAAAAAAAAAA1")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_A", "acct_1")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_B", "AQ.Ab8RN6ENDPOINTKEYBBBBBBBBBBBBBBBBBBBBBBBB2")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_B", "acct_2")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_C", "AQ.Ab8RN6ENDPOINTKEYCCCCCCCCCCCCCCCCCCCCCCCC3")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_C", "acct_3")
    voice_engine.VOICE_RESOURCE_MANAGER.reload_credentials()

    ws = _seed_ws(tmp_path)
    app = create_app(workspace_dir=ws, live_mode=False)
    client = TestClient(app)

    diag = client.get("/api/voice/diagnostics")
    assert diag.status_code == 200
    body = diag.json()
    assert body["ok"] is True
    assert len(body["resources"]) == 3
    assert body["voice"]["voice"] == "Aoede"
    assert body["voice"]["language"] == "en-GB"
    assert "AIzaSyENDPOINTKEY" not in json.dumps(body)
    assert "AQ.Ab8RN6ENDPOINTKEY" not in json.dumps(body)

    val = client.post("/api/voice/resources/validate", json={})
    assert val.status_code == 200
    assert val.json()["ok"] is True

    sel = client.post("/api/voice/resources/select", json={"resource_id": "gemini_project_b"})
    assert sel.status_code == 200
    assert sel.json()["active_resource_id"] == "gemini_project_b"

    clr = client.post("/api/voice/cache/clear", json={"namespace": "all"})
    assert clr.status_code == 200
    assert clr.json()["ok"] is True


def test_all_ten_conversational_scenarios_and_priority_gate() -> None:
    from voice_resource_manager import PrioritySynthesisGate

    # 1. Short acknowledgement
    c1 = ConversationSpeechComposer.compose("Done.", intent_kind="acknowledgement")
    assert c1.speakable and c1.is_static_phrase and c1.cache_policy == "static"
    # 2. Natural follow-up
    c2 = ConversationSpeechComposer.compose("Would you like me to move that meeting to half past four?", intent_kind="answer")
    assert c2.speakable and "half past four" in c2.spoken_text
    # 3. Long explanation (trimmed cleanly at sentence boundary when exceeding max_chars)
    long_txt = " ".join(f"Sentence number {i} explains a step cleanly." for i in range(60))
    c3 = ConversationSpeechComposer.compose(long_txt, intent_kind="explanation", max_chars=260)
    assert c3.speakable and len(c3.spoken_text) <= 260 and c3.spoken_text.endswith(".")
    # 4. Technical names preserved cleanly
    c4 = ConversationSpeechComposer.compose("Open VS Code and check the DNS and HTTPS routes on Tailscale.")
    assert "VS Code" in c4.spoken_text and "DNS" in c4.spoken_text and "HTTPS" in c4.spoken_text
    # 5. Numbers and units accurately spoken
    c5 = ConversationSpeechComposer.compose("Latency is 8 ms, temp is 48°C, throughput is 120 Mbps.")
    assert "8 milliseconds" in c5.spoken_text and "48 degrees Celsius" in c5.spoken_text and "120 megabits per second" in c5.spoken_text
    # 6. Corrections
    c6 = ConversationSpeechComposer.compose("No problem — switching to Visual Studio Code instead.", intent_kind="answer")
    assert c6.speakable and "Visual Studio Code" in c6.spoken_text
    # 7. Interruptions / cancellation
    c7 = ConversationSpeechComposer.compose("Cancelled.", intent_kind="acknowledgement")
    assert c7.speakable and c7.cache_policy == "static"
    # 8. Internal tool progress filtered out (never spoken)
    c8 = ConversationSpeechComposer.compose("Running tool get_local_device_metrics...", intent_kind="internal_status")
    assert c8.speakable is False and c8.skip_reason == "internal_status_not_spoken"
    # 9. Error messages spoken calmly
    c9 = ConversationSpeechComposer.compose("I couldn't complete that.", intent_kind="error")
    assert c9.speakable and c9.cache_policy == "static"
    # 10. Conversation continuity (clean prose without synthetic greetings)
    c10 = ConversationSpeechComposer.compose("And your evening remains free after seven.", intent_kind="answer")
    assert c10.speakable and c10.spoken_text == "And your evening remains free after seven."

    # Priority gate: interactive request jumps ahead of queued background announcement
    async def _verify_priority() -> list[str]:
        gate = PrioritySynthesisGate(max_concurrent=1)
        order: list[str] = []
        await gate.acquire("interactive")  # hold the 1 slot

        async def _bg() -> None:
            await gate.acquire("background")
            order.append("background")
            gate.release()

        async def _inter() -> None:
            await gate.acquire("interactive")
            order.append("interactive")
            gate.release()

        t_bg = asyncio.create_task(_bg())
        await asyncio.sleep(0.01)
        t_in = asyncio.create_task(_inter())
        await asyncio.sleep(0.01)
        gate.release()  # MUST wake interactive before background!
        await asyncio.gather(t_bg, t_in)
        return order

    assert asyncio.run(_verify_priority()) == ["interactive", "background"]

