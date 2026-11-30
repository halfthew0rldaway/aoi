"""The model must never answer with protocol markup.

The router intermittently returned DeepSeek's internal DSML tool protocol as the final
text. It reached the user verbatim, and because the markup was "non-empty" the turn was
reported as a success. Both halves of that are bugs.
"""

from __future__ import annotations

import pytest

from friday_chat import DsmlStreamFilter, _strip_dsml_markup


@pytest.mark.parametrize(
    "raw",
    [
        "<｜｜DSML｜｜ calls> <｜｜DSML｜｜",
        "<｜DSML｜function_calls>",
        "｜DSML｜tool_calls>",
        "<｜｜DSML｜｜invoke name=web_search>",
    ],
)
def test_markup_only_answers_become_empty(raw: str) -> None:
    """A reply made only of protocol fragments has no content to show."""
    assert _strip_dsml_markup(raw) == ""


def test_real_content_survives_alongside_markup() -> None:
    """Prose before a tool block is kept; the block itself runs to end of message."""
    mixed = "Berikut hasilnya:<｜｜DSML｜｜tool_calls> <｜｜DSML｜｜"
    assert _strip_dsml_markup(mixed) == "Berikut hasilnya:"


def test_ordinary_text_is_untouched() -> None:
    text = "Halo Bleu, jawaban normal tanpa tag apa pun. Harga $19.99 < 20."
    assert _strip_dsml_markup(text) == text


@pytest.mark.parametrize(
    "chunks",
    [
        ["<｜｜DSML｜｜", " calls> <｜｜DSML｜｜"],
        ["<｜", "｜DSML｜｜", "tool_calls>"],
    ],
)
def test_streaming_filter_blocks_fragmented_markup(chunks: list[str]) -> None:
    """Fragments split across chunks must not leak to the UI either."""
    filt = DsmlStreamFilter()
    out = "".join(filt.feed(c) for c in chunks)
    assert out == ""
    assert filt.flush() == ""


def test_streaming_filter_preserves_text_before_markup() -> None:
    filt = DsmlStreamFilter()
    emitted = filt.feed("Jawaban singkat") + filt.feed("<｜｜DSML｜｜tool_calls>")
    assert emitted == "Jawaban singkat"
