import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from ui_block_cache import (
    cache_ui_blocks,
    extract_aoi_blocks,
    lookup_cached_ui_blocks,
)


def test_extract_aoi_blocks_validates_allowlist():
    md = """
Here is your brief:

```aoi-block
{"type": "key_takeaways", "title": "Diff Best Practices", "points": ["Keep commits small"]}
```

```aoi-block
{"type": "evil_script", "html": "<script>alert(1)</script>"}
```
"""
    blocks = extract_aoi_blocks(md)
    assert len(blocks) == 1
    assert blocks[0]["type"] == "key_takeaways"


def test_cache_and_lookup_ui_blocks(tmp_path):
    db_file = tmp_path / "ui_cache.db"
    blocks = [{"type": "curated_cards", "title": "Coffee", "items": [{"title": "Latte", "description": "Hot"}]}]
    assert cache_ui_blocks("Butuh resep minuman kopi?", blocks, db_path=db_file) is True

    hit = lookup_cached_ui_blocks("  butuh resep minuman kopi  ", db_path=db_file)
    assert hit is not None
    assert hit[0]["type"] == "curated_cards"
    assert lookup_cached_ui_blocks("totally different query", db_path=db_file) is None
