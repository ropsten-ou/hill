"""The band's glyphs are palace's (work/162): the mod keeps a copy of
app.py's GLYPHS, and DROPPED's hole, in parse.ts, since it can't import
Python; this reads that copy and fails when the two drift apart."""

import json
import re
from pathlib import Path

from hill.app import DROPPED, GLYPHS, ITEM_STATUSES

PARSE = Path(__file__).parent.parent / "src/hill/mod/hooks/parse.ts"


def _band_glyphs(source: str) -> dict[str, str]:
    """parse.ts's `export const GLYPHS ... = { open: '○', ... }`, as a dict."""
    table = re.search(r"^export const GLYPHS\b[^=]*=\s*\{(.*?)\}", source, re.M | re.S)
    assert table, "parse.ts has no GLYPHS table"
    return {key: json.loads(f'"{glyph}"') for key, glyph in re.findall(r"(\w+):\s*'([^']*)'", table[1])}


def test_band_glyphs_are_palaces():
    band = _band_glyphs(PARSE.read_text())
    palace = {status: glyph for status, glyph in GLYPHS.items() if status in ITEM_STATUSES}
    assert band == {**palace, "dropped": DROPPED}


def test_the_reader_takes_the_table_and_only_it():
    source = ("// GLYPHS: { open: 'x' } in a comment\n"
              "export const GLYPHS: Record<string, string> = {\n  open: '○', dropped: '🕳️',\n}\n"
              "export const OTHER = { ready: '▶' }\n")
    assert _band_glyphs(source) == {"open": "○", "dropped": "🕳️"}
