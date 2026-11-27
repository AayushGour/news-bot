"""T388b: golden baseline of a custom template using every knob, through ``render_sample``."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from pipeline import theme_store
from pipeline.stages.render import load_theme, render_sample

pytestmark = pytest.mark.golden

GOLDEN_DIR = Path(__file__).parent / "slides_t388"
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"
SCALE = 4

ALL_KNOBS = {
    "bg": "#FBF3E4", "fg": "#2B1D14", "muted": "#6B4F3A", "accent": "#C2410C",
    "accent2": "#0F766E", "card": "#F1E3C8", "palette": ["#FBF3E4", "#F6E7CC"],
    "font": "serif", "heading_font": "hand", "radius": "large", "card_style": "shadow",
    "heading_case": "upper", "heading_weight": "bold", "pattern": "dots",
    "kickers": {"hook": "HELLO", "point": "DETAILS"},
}


async def test_all_knobs_golden(tmp_path):
    base = load_theme(theme_store.BUILTIN_DIR / "aurora.json")
    theme = theme_store.apply_knobs(base, ALL_KNOBS, "sunset")
    paths = await render_sample(theme, tmp_path / "out")
    assert len(paths) == 5
    GOLDEN_DIR.mkdir(exist_ok=True)
    bad = []
    for n, path in enumerate(paths, 1):
        with Image.open(path) as im:
            got = im.convert("RGB").resize((im.width // SCALE, im.height // SCALE), Image.LANCZOS)
        golden = GOLDEN_DIR / f"{n:02d}.png"
        if UPDATE:
            got.save(golden, optimize=True)
            continue
        assert golden.exists(), f"missing golden {golden}; run with UPDATE_GOLDEN=1"
        with Image.open(golden) as want:
            want = want.convert("RGB")
        if got.size != want.size or ImageChops.difference(got, want).getbbox():
            bad.append(f"{n:02d}")
    assert not bad, f"slides differ from golden: {', '.join(bad)}"
