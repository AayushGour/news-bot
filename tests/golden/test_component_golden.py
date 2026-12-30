"""T429: fit + golden pixel baseline of the component slide types (opt-in: ``-m golden``).

One deck holds every component at its fewest and most items and at its text caps (the
fewest items with full-length text too: fewer items draw larger, so that is their worst case), every
loop size, a whole step sequence, and the score colours. It goes through the REAL render
path on EVERY theme, so the overflow guard is the fit test: ``render`` raises ``Recompose``
for a slide that still overflows after the shrink step. The three themes the owner
reviewed (signal, blockprint, sketchbook) are also pixel-compared to committed PNGs.

    .venv/bin/python -m pytest -q -p no:cacheprovider -m golden tests/golden/test_component_golden.py
    UPDATE_GOLDEN=1 ...   # regenerate (review the diff before committing)

Fonts: the goldens were taken with the Mac's system fonts. A host without them (the
phone) falls back to its own sans-serif and will differ by a few pixels; the fit half of
this test still tells you whether text fits there.
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from pipeline import elements as E
from pipeline.models import Item, Status
from pipeline.stages.render import available_themes, render
from tests import component_decks as D

pytestmark = pytest.mark.golden

ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DIR = Path(__file__).parent / "slides_t429"
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"
SCALE = 6  # 1080x1350 -> 180x225: small files, still exact on those pixels
PIXEL_THEMES = ("signal", "blockprint", "sketchbook")


def deck() -> list[dict]:
    slides = []
    for kind in E.COMPONENT_TYPES:
        if kind == "cycle":
            continue
        slides += [D.min_slide(kind), D.max_slide(kind), D.max_slide(kind, few=True)]
    four = D.max_slide("howto")  # sizing changes at 3, 4 and 5 steps
    four["steps"] = four["steps"][:4]
    slides.append(four)
    slides += [D.cycle_slide(n, high=True) for n in range(E.CYCLE_MIN, E.CYCLE_POLYGON_MAX + 1)]
    slides += [D.cycle_slide(E.CYCLE_MIN, high=False), D.cycle_slide(E.CYCLE_POLYGON_MAX, high=False)]
    slides += D.step_sequence()
    for reading in (
        {"label": "Accuracy", "value": 41, "unit": "%", "better": "higher"},
        {"label": "Reliability", "value": 6.2, "max": 10, "better": "higher"},
        {"label": "Scan loss", "value": 2, "unit": "%", "better": "lower"},
        {"label": "Severity", "word": "Medium", "better": "lower"},
    ):
        slides.append({"type": "readout", "headline": "Reading", "reading": reading,
                       "rows": [{"k": "Tested on", "v": "2,000 items"}]})
    steps = [{"label": D.fill(26, i)} for i in range(12)]
    slides += [{"type": "flow", "headline": "A loop", "repeat": True, "steps": steps[:9]},
               {"type": "flow", "headline": "A longer loop", "repeat": True, "steps": steps}]
    return slides


@pytest.mark.parametrize("theme", available_themes())
async def test_components_fit_and_match_golden(theme, settings, tmp_path):
    slides = deck()
    cfg = replace(settings, media_dir=tmp_path / "media", template_dir=ROOT / "templates",
                  theme_path=ROOT / "config" / "theme.json", theme=theme)
    item = Item(id=1, source="channel", status=Status.COMPOSED, slides=slides)
    out = await render(item, cfg)  # raises Recompose if any slide still overflows after shrinking
    paths = [Path(p) for p in out["rendered_paths"]]
    assert len(paths) == len(slides)
    if theme not in PIXEL_THEMES:
        return
    gdir = GOLDEN_DIR / theme
    bad = []
    for n, path in enumerate(paths, 1):
        with Image.open(path) as im:
            got = im.convert("RGB").resize((im.width // SCALE, im.height // SCALE), Image.LANCZOS)
        golden = gdir / f"{n:02d}.png"
        if UPDATE:
            gdir.mkdir(parents=True, exist_ok=True)
            got.save(golden, optimize=True)
            continue
        assert golden.exists(), f"missing golden {golden}; run with UPDATE_GOLDEN=1"
        with Image.open(golden) as want:
            want = want.convert("RGB")
        if got.size != want.size or ImageChops.difference(got, want).getbbox():
            bad.append(f"{n:02d}({slides[n - 1]['type']})")
    assert not bad, f"{theme}: slides differ from golden: {', '.join(bad)}"
