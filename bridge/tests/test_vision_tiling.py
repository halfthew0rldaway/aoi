import base64
import io
import sys
from pathlib import Path

import pytest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from friday_chat import _prepare_vision_image_tiles


def _make_png_bytes(width: int, height: int) -> bytes:
    PIL = pytest.importorskip("PIL.Image")
    img = PIL.new("RGB", (width, height), color=(24, 32, 48))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_wide_hud_strip_generates_three_zoomed_tiles():
    raw = _make_png_bytes(1200, 200)
    b64 = base64.b64encode(raw).decode("ascii")
    tiles, meta = _prepare_vision_image_tiles(raw, "image/png", b64, "mirana-hud.png")

    assert len(tiles) == 4  # overview + left/center/right detail crops
    assert "1200x200" in meta
    assert "3 zoomed detail tiles" in meta
    labels = [label for _, _, label in tiles]
    assert any("Left zone" in lbl for lbl in labels)
    assert any("Center zone" in lbl for lbl in labels)
    assert any("Right zone" in lbl for lbl in labels)


def test_small_square_image_stays_single_overview():
    raw = _make_png_bytes(400, 400)
    b64 = base64.b64encode(raw).decode("ascii")
    tiles, meta = _prepare_vision_image_tiles(raw, "image/png", b64, "avatar.png")

    assert len(tiles) == 1
    assert meta == "400x400"
