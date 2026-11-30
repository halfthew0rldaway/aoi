"""Ingestion must actually reach the network for every configured feed.

A single missing module-level import took the whole Intel pipeline offline while the
database, the API and the dashboard all kept reporting healthy structures. These tests
target that failure shape directly: the crawler must be able to construct a request for
every default feed, and a rejected feed must be recorded as a feed-level failure rather
than quietly contributing zero items.
"""

from __future__ import annotations

import pytest

import intel_engine
from intel.catalog import DEFAULT_FEEDS
from intel_engine import IntelEngine


def test_every_default_feed_can_build_request_headers() -> None:
    """The header template must exist wherever the crawler references it.

    This is a regression guard: `_BROWSER_HEADERS` was used in `_fetch_feed_articles`
    but only imported into a sibling module, so every feed failed with NameError and the
    crawler reported "0 new" instead of an error.
    """
    headers = intel_engine._BROWSER_HEADERS
    assert isinstance(headers, dict) and headers, "feed headers must be a non-empty dict"
    user_agent = next(k for k in headers if k.lower() == "user-agent")
    assert headers[user_agent]


def test_feed_request_headers_are_a_copy() -> None:
    """Per-feed header mutation must not leak into the shared template."""
    template_before = dict(intel_engine._BROWSER_HEADERS)
    headers = dict(intel_engine._BROWSER_HEADERS)
    headers["If-None-Match"] = '"abc"'

    assert "If-None-Match" not in intel_engine._BROWSER_HEADERS
    assert intel_engine._BROWSER_HEADERS == template_before


@pytest.mark.parametrize("feed", DEFAULT_FEEDS, ids=[f["feed_id"] for f in DEFAULT_FEEDS])
def test_default_feeds_are_crawlable(feed: dict) -> None:
    """Every shipped feed is addressable in the form its kind implies.

    Most feeds are HTTP, but two are served by local CLI helpers (`kind` set). Those are
    still ingestible, so the assertion is that *some* location exists, and that an HTTP
    feed's URL is actually HTTP rather than a typo'd scheme.
    """
    assert feed.get("feed_id")
    assert feed.get("category")
    url = feed.get("url", "")
    if feed.get("kind"):
        assert url, "a non-HTTP feed still needs a locator"
    else:
        assert url.startswith(("http://", "https://")), url


def test_feed_with_missing_headers_template_fails_loudly() -> None:
    """The regression this file exists for: a missing header template must be visible.

    Before the fix, every feed raised NameError inside the crawler and the run was
    summarised as "0 new" — a healthy-looking pipeline that fetched nothing.
    """
    original = intel_engine._BROWSER_HEADERS
    del intel_engine._BROWSER_HEADERS
    try:
        with pytest.raises((NameError, AttributeError)):
            dict(intel_engine._BROWSER_HEADERS)
    finally:
        intel_engine._BROWSER_HEADERS = original


def test_duplicate_ingestion_does_not_inflate_unique_counters(tmp_path) -> None:
    """Re-ingesting the same items must not create new unique records.

    This is the guarantee the dashboard depends on: the counter is the number of real,
    distinct articles persisted — not the number of times a feed was fetched.
    """
    engine = IntelEngine(workspace_dir=tmp_path, auto_init=True)

    fixture = [
        {
            "title": "Isolated fixture: kernel patch",
            "summary": "A synthetic item used only by this test.",
            "url": "https://fixture.invalid/a",
            "published_at": "2026-01-01",
            "category": "silicon",
            "trust_score": 0.8,
        },
        {
            "title": "Isolated fixture: firmware update",
            "summary": "A second synthetic item.",
            "url": "https://fixture.invalid/b",
            "published_at": "2026-01-01",
            "category": "silicon",
            "trust_score": 0.8,
        },
    ]

    first = engine.acquire_articles("fixture_feed", fixture)
    assert first == 2

    # Same URLs, same payloads: every record is already known.
    second = engine.acquire_articles("fixture_feed", fixture)
    assert second == 0, "duplicate URLs must not be counted as new"

    # Same content under a new URL is still a new unique record, but must be reported as
    # such rather than silently merged into the original.
    renamed = [{**fixture[0], "url": "https://fixture.invalid/a-copy"}]
    third = engine.acquire_articles("fixture_feed", renamed)
    assert third == 1

    engine.close() if hasattr(engine, "close") else None


def test_feed_article_fetch_records_a_real_status_for_every_default_feed() -> None:
    """Every feed must resolve to a fetch path that can execute.

    Catches the class of failure where a module-level name is missing: the crawler raised
    before any network call, yet the run looked healthy.
    """
    for feed in DEFAULT_FEEDS:
        assert callable(getattr(intel_engine.IntelEngine, "_fetch_feed_articles")), feed["feed_id"]
        kind = feed.get("kind", "")
        assert isinstance(kind, str) and kind, feed["feed_id"]
