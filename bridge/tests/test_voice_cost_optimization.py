"""Comprehensive tests for Friday Cost-Aware Voice Generation, Interruptible TTS,
Voice Usage Ledger, Response Length Policy, Separated Caches, and Cancellation Propagation."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from dialogue_policy import ProactiveDialoguePolicy
from voice_engine import (
    PLAYBACK_COORDINATOR,
    _ActiveTtsStreamHandle,
    _build_gemini_tts_payload,
    _register_active_stream,
    _unregister_active_stream,
    cancel_active_tts,
    stream_gemini_tts_pcm,
)
from voice_policy import (
    ResponseLengthPolicyEngine,
    is_casual_checkin,
    segment_speech_chunks,
    split_into_sentences,
)
from voice_resource_manager import (
    CANONICAL_AUDIO_FORMAT,
    CANONICAL_LANGUAGE,
    CANONICAL_PROVIDER,
    CANONICAL_SAMPLE_RATE,
    CANONICAL_STYLE_TAG,
    CANONICAL_VOICE_ID,
    VOICE_RESOURCE_MANAGER,
    ConversationSpeechComposer,
    DynamicResponseTextCache,
    MultiLayerVoiceCache,
    VoiceResourceManager,
    classify_gemini_http_failure,
)
from voice_usage_ledger import (
    VOICE_USAGE_LEDGER,
    VoiceUsageLedger,
    compute_voice_estimated_cost,
    extract_gemini_tts_usage,
    pcm_bytes_to_duration_ms,
)


def test_voice_usage_ledger_extracts_live_gemini_metadata_and_distinguishes_played_vs_generated(tmp_path: Path) -> None:
    ledger = VoiceUsageLedger(db_path=tmp_path / "token_usage.db")
    live_meta = {
        "promptTokenCount": 241,
        "candidatesTokenCount": 71,
        "totalTokenCount": 312,
        "promptTokensDetails": [
            {"modality": "TEXT", "tokenCount": 17},
            {"modality": "AUDIO", "tokenCount": 224},
        ],
        "candidatesTokensDetails": [{"modality": "AUDIO", "tokenCount": 71}],
        "serviceTier": "standard",
    }
    parsed = extract_gemini_tts_usage(live_meta)
    assert parsed["input_token_count"] == 241
    assert parsed["input_text_token_count"] == 17
    assert parsed["output_audio_token_count"] == 71
    assert parsed["total_token_count"] == 312

    req_id = ledger.record_start(
        request_id="vreq-test-001",
        model_id="gemini-3.1-flash-tts-preview",
        project_id="google_account_1",
        credential_reference="gemini_project_a#970feb526d",
        input_text="Here is a longer explanation about how your system is performing.",
        conversation_id="conv-1",
        response_id="resp-1",
        client_id="desktop-notch-1",
        surface="desktop_notch",
    )
    gen_ms = pcm_bytes_to_duration_ms(136320, 24000)
    assert gen_ms == 2840

    # Completed generation, then user pressed Stop after 1.1s of playback
    fin = ledger.finalize_generation(
        request_id=req_id,
        status="completed",
        model_id="gemini-3.1-flash-tts-preview",
        generated_audio_duration_ms=gen_ms,
        ttfa_ms=610.0,
        generation_duration_ms=1450.0,
        usage_metadata=live_meta,
    )
    assert fin["usage_source"] == "provider_reported"
    assert fin["estimated_cost_usd"] is None  # Never fabricates USD cost when unconfigured!
    assert fin["cost_status"] == "unpriced_provider_tokens"

    pb = ledger.update_playback_metrics(
        request_id=req_id,
        state="barge_in",
        played_audio_duration_ms=1100,
        cancel_reason="user_barge_in",
    )
    assert pb is not None
    assert pb["generated_audio_duration_ms"] == 2840
    assert pb["played_audio_duration_ms"] == 1100
    assert pb["discarded_audio_duration_ms"] == 1740
    assert pb["request_status"] == "interrupted"

    # Cache hit records $0 API cost & zero API tokens explicitly
    ledger.record_cache_hit(
        request_id="vreq-test-002",
        model_id="gemini-3.1-flash-tts-preview",
        cache_layer="static",
        generated_audio_duration_ms=800,
        project_id="google_account_1",
        credential_reference="gemini_project_a",
        input_text="Sure.",
        response_id="resp-2",
    )

    # Sensitive text preview is redacted
    ledger.record_start(
        request_id="vreq-test-003",
        model_id="gemini-3.1-flash-tts-preview",
        input_text="Your API key is AIzaSyFakeKey12345678901234567890",
    )
    rec3 = ledger.get_request("vreq-test-003")
    assert rec3 is not None
    assert rec3["input_text"] == "[REDACTED_SENSITIVE]"
    assert "AIzaSy" not in str(rec3)

    summary = ledger.summary_and_recent(limit=10)
    assert summary["daily"]["requests_total"] == 3
    assert summary["daily"]["api_requests"] == 2
    assert summary["daily"]["cache_hits"] == 1
    assert summary["daily"]["cancelled_requests"] == 1
    assert summary["daily"]["input_tokens"] == 241
    assert summary["daily"]["output_audio_tokens"] == 71
    assert summary["daily"]["generated_audio_ms"] == 3640
    assert summary["daily"]["played_audio_ms"] == 1100
    assert summary["daily"]["discarded_audio_ms"] == 1740
    assert summary["daily"]["confirmed_cost_usd"] is None
    assert len(summary["by_model"]) >= 1
    assert len(summary["by_project"]) >= 1


def test_configured_voice_pricing_computes_estimate_only_when_explicitly_set() -> None:
    est_none, st_none = compute_voice_estimated_cost(
        model_id="gemini-3.1-flash-tts-preview",
        input_tokens=100,
        output_audio_tokens=200,
        cache_hit=False,
        pricing_override={},
    )
    assert est_none is None
    assert st_none == "unpriced_provider_tokens"

    est_known, st_known = compute_voice_estimated_cost(
        model_id="gemini-3.1-flash-tts-preview",
        input_tokens=1000,
        output_audio_tokens=2000,
        cache_hit=False,
        pricing_override={"gemini-3.1-flash-tts-preview": {"input_per_1m": 0.5, "output_audio_per_1m": 10.0}},
    )
    assert st_known == "estimated_from_configured_rates"
    assert est_known == round((1000 * 0.5 + 2000 * 10.0) / 1_000_000.0, 6)


def test_response_length_policy_shapes_casual_technical_warnings_and_detailed_properly() -> None:
    # Casual check-in -> zero-LLM short natural reply
    assert is_casual_checkin("Hey Friday, how's it going?") is True
    policy = ProactiveDialoguePolicy()
    reply = policy.on_casual_checkin("conv-casual")
    assert reply == "Pretty good! What's up?"
    is_static, cache_pol, _ = ConversationSpeechComposer.classify_cacheability(reply)
    assert is_static is True
    assert cache_pol == "static"

    # Technical question -> concise spoken summary + full details on screen
    long_diag = (
        "Your router dropped three consecutive ICMP probes to Cloudflare DNS. "
        "Packet loss spiked to twelve percent on the Wi-Fi link while local loopback stayed healthy. "
        "Your wireless adapter also logged two channel roam events during the last five minutes. "
        "Power saving mode on the NIC is enabled and the driver dates back to twenty twenty-four. "
        "Switching to the five gigahertz band or Ethernet will stabilize latency immediately."
    )
    shaped_tech = ResponseLengthPolicyEngine.shape_for_speech(
        long_diag,
        user_text="Why is my network disconnecting?",
    )
    assert shaped_tech.category == "technical_question"
    assert shaped_tech.truncated_for_speech is True
    assert "Full details are on screen." in shaped_tech.spoken_text
    assert len(shaped_tech.spoken_text) < len(long_diag)

    # Important warning -> NEVER truncated even when user interrupted frequently
    warning_text = (
        "Critical thermal warning: GPU temperature exceeded 92 degrees Celsius. "
        "Heavy compute workloads have been paused to protect hardware. "
        "Check your cooling fans immediately before resuming."
    )
    shaped_warn = ResponseLengthPolicyEngine.shape_for_speech(
        warning_text,
        intent_kind="important_warning",
        recent_interruptions=5,
    )
    assert shaped_warn.category == "important_warning"
    assert shaped_warn.truncated_for_speech is False
    assert "Check your cooling fans immediately" in shaped_warn.spoken_text

    # Detailed explanation explicitly requested -> preserved and chunked sentence-by-sentence
    shaped_detail = ResponseLengthPolicyEngine.shape_for_speech(
        long_diag,
        user_text="Explain in detail why my network is disconnecting.",
    )
    assert shaped_detail.category == "detailed_explanation"
    assert shaped_detail.truncated_for_speech is False
    assert len(shaped_detail.chunks) >= 2

    # Sentence splitter preserves decimals and abbreviations
    sents = split_into_sentences("Dr. Smith upgraded v2.2 to 24.5 milliseconds in the U.K. Next step is ready.")
    assert len(sents) == 2
    assert "v2.2" in sents[0] and "24.5" in sents[0]
    chunks = segment_speech_chunks(long_diag)
    assert len(chunks) >= 2


def test_separated_caches_enforce_strict_stale_and_privacy_exclusions() -> None:
    # Static short phrases -> static audio cache
    for phrase in ("Hmm?", "Yeah?", "I'm here.", "Sure.", "On it.", "All set.", "Pretty good! What's up?"):
        is_static, pol, _ = ConversationSpeechComposer.classify_cacheability(phrase)
        assert is_static is True and pol == "static", f"Expected static for {phrase!r}"

    # Stable non-time-sensitive explanation -> dynamic_audio cache + dynamic text cache eligible
    stable_q = "How does binary search work?"
    stable_a = "Binary search repeatedly halves a sorted array until it finds the target value."
    is_static, pol, _ = ConversationSpeechComposer.classify_cacheability(stable_a)
    assert is_static is False and pol == "dynamic_audio"

    text_cache = DynamicResponseTextCache()
    assert text_cache.put(stable_q, stable_a) is True
    assert text_cache.get(stable_q) == stable_a

    # Live/time-sensitive/private content -> strictly NO CACHE (never reused stale!)
    stale_or_private = [
        "It is 28 degrees Celsius with heavy rain in Pekayon Jaya.",
        "Bitcoin price is currently 95000 dollars.",
        "Your network latency spiked with packet loss on Wi-Fi.",
        "CPU usage is at 74 percent and RAM is at 11.2 gigabytes.",
        "Your next calendar meeting starts at 14:30.",
        "Your one-time verification code is 482910.",
    ]
    for sample in stale_or_private:
        _, pol, reason = ConversationSpeechComposer.classify_cacheability(sample)
        assert pol == "no_cache", f"Expected no_cache for stale/private sample: {sample!r} (got {pol})"
        assert reason in {"live_or_time_sensitive_excluded", "sensitive_content_excluded"}
        assert text_cache.put(sample, sample) is False
        assert text_cache.get(sample) is None


def test_real_time_generation_cancellation_aborts_active_stream_and_records_ledger() -> None:
    class FakeAsyncClient:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    async def _run() -> None:
        fake_client = FakeAsyncClient()
        req_id = VOICE_USAGE_LEDGER.new_request_id()
        VOICE_USAGE_LEDGER.record_start(
            request_id=req_id,
            model_id="gemini-3.1-flash-tts-preview",
            project_id="google_account_1",
            input_text="A long multi-sentence explanation that the user stops early.",
            response_id="resp-cancel-test",
        )
        VOICE_USAGE_LEDGER.finalize_generation(
            request_id=req_id,
            status="completed",
            model_id="gemini-3.1-flash-tts-preview",
            generated_audio_duration_ms=4200,
            usage_metadata={"promptTokenCount": 50, "candidatesTokenCount": 105, "totalTokenCount": 155},
        )
        handle = _ActiveTtsStreamHandle(
            request_id=req_id,
            response_id="resp-cancel-test",
            conversation_id="conv-cancel",
            client_id="desktop-1",
            cancel_event=asyncio.Event(),
            client=fake_client,  # type: ignore[arg-type]
        )
        PLAYBACK_COORDINATOR.claim_playback(
            response_id="resp-cancel-test",
            client_id="desktop-1",
            surface="desktop_notch",
        )
        _register_active_stream(handle)
        try:
            res = await cancel_active_tts(
                request_id=req_id,
                response_id="resp-cancel-test",
                client_id="desktop-1",
                reason="user_pressed_stop",
                played_audio_duration_ms=1350,
            )
            assert res["ok"] is True
            assert res["active_generation_aborted"] is True
            assert req_id in res["cancelled_active_streams"]
            assert handle.cancel_event.is_set() is True
            assert fake_client.closed is True
            assert res["ledger_update"]["played_audio_duration_ms"] == 1350
            assert res["ledger_update"]["discarded_audio_duration_ms"] == 2850
        finally:
            _unregister_active_stream(req_id)

    asyncio.run(_run())


def test_credential_error_classification_and_non_circumvention_policy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert classify_gemini_http_failure(401, "API_KEY_INVALID")[0] == "auth_error"
    assert classify_gemini_http_failure(403, "PERMISSION_DENIED")[0] == "permission_error"
    assert classify_gemini_http_failure(429, "requests per day limit exceeded")[0] == "daily_quota_exhausted"
    assert classify_gemini_http_failure(429, "RESOURCE_EXHAUSTED rpm")[0] == "rate_limit_rpm"
    assert classify_gemini_http_failure(503, "temporarily unavailable")[0] == "provider_transient"

    monkeypatch.setenv("FRIDAY_VOICE_SELECTION_POLICY", "authorized_failover")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_A", "AIzaSyTestFakeKeyAccountOne11111111111")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_A", "acct_1")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_TIER_A", "free")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_KEY_B", "AIzaSyTestFakeKeyAccountTwo22222222222")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_PROJECT_B", "acct_2")
    monkeypatch.setenv("FRIDAY_VOICE_GEMINI_TIER_B", "free")

    mgr = VoiceResourceManager(cache_dir=tmp_path / "cache")
    # Exhaust primary free-tier model -> must NOT silently rotate to second free-tier account!
    mgr.record_failure(
        "gemini_project_a",
        "gemini-3.8-flash-lite-tts",
        status_code=429,
        body_text="requests per day limit exceeded",
    )
    rec, models, err = mgr.select_resource_and_models(["gemini-3.8-flash-lite-tts"])
    assert rec is None
    assert models == []
    assert err is not None and err[1] == 429
    # Redaction never leaks raw key
    redacted = mgr.redact_secrets("Failed with AIzaSyTestFakeKeyAccountOne11111111111")
    assert "AIzaSyTestFake" not in redacted
    assert "[REDACTED_VOICE_KEY]" in redacted


def test_model_aware_tts_payload_saves_tokens_on_v3_and_prevents_25_text_error() -> None:
    p3 = _build_gemini_tts_payload("Sure.", model_name="gemini-3.1-flash-tts-preview")
    assert p3["contents"][0]["parts"][0]["text"] == "Sure."
    assert p3["generationConfig"]["speechConfig"]["languageCode"] == "en-GB"
    assert p3["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Aoede"

    p25 = _build_gemini_tts_payload("Sure.", model_name="gemini-2.5-flash-preview-tts")
    assert p25["contents"][0]["parts"][0]["text"].startswith("Say warmly in British English:")
    assert "languageCode" not in p25["generationConfig"]["speechConfig"]
    assert p25["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Aoede"


def test_cross_model_aoede_cache_reuse_avoids_duplicate_disk_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    orig_cache = VOICE_RESOURCE_MANAGER.cache
    test_cache = MultiLayerVoiceCache(cache_dir=tmp_path / "cross_model_cache")
    VOICE_RESOURCE_MANAGER.cache = test_cache
    monkeypatch.setenv("FRIDAY_TTS_LIVE_TEST", "1")
    try:
        spoken = "Binary search splits a sorted list in half at every step."
        # Seed cache under fallback model gemini-2.5-flash-preview-tts
        fallback_key = MultiLayerVoiceCache.build_cache_key(
            spoken_text=spoken,
            provider=CANONICAL_PROVIDER,
            voice_id=CANONICAL_VOICE_ID,
            model="gemini-2.5-flash-preview-tts",
            language=CANONICAL_LANGUAGE,
            style_tag=CANONICAL_STYLE_TAG,
            audio_format=CANONICAL_AUDIO_FORMAT,
            sample_rate=CANONICAL_SAMPLE_RATE,
        )
        pcm = b"\x01\x02" * 2400
        test_cache.store(
            fallback_key,
            pcm,
            {
                "provider": CANONICAL_PROVIDER,
                "voice_id": CANONICAL_VOICE_ID,
                "model": "gemini-2.5-flash-preview-tts",
                "sample_rate": str(CANONICAL_SAMPLE_RATE),
                "project_id": "google_account_1",
                "resource_id": "gemini_project_a",
            },
            cache_policy="dynamic_audio",
        )

        async def _lookup() -> tuple[bytes, dict[str, str]]:
            stream, meta = await stream_gemini_tts_pcm(spoken, response_id="cross-model-1")
            out = bytearray()
            async for ch in stream:
                out.extend(ch)
            return bytes(out), meta

        out_pcm, meta = asyncio.run(_lookup())
        assert out_pcm == pcm
        assert meta["cached"] == "1"
        assert meta["model"] == "gemini-2.5-flash-preview-tts"
        assert test_cache.stats()["disk_turn_entries"] == 1
    finally:
        VOICE_RESOURCE_MANAGER.cache = orig_cache

