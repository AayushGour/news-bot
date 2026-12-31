"""T429: fit + golden pixel baseline of the component slide types (opt-in: ``-m golden``).

One deck holds every component at its fewest and most items and at its text caps (the
fewest items with full-length text too: fewer items draw larger, so that is their worst case), every
loop size, a whole step sequence, and the score colours. It goes through the REAL render
path on EVERY theme, so the overflow guard is the fit test: ``render`` raises ``Recompose``
for a slide that still overflows after the shrink step. The three themes the owner
reviewed (signal, blockprint, sketchbook) also have ~15 slides pixel-compared to committed PNGs.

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


def deck() -> tuple[list[dict], list[int]]:
    """Every slide that must fit, and the indices of the ~15 that are also pixel-pinned: one
    full slide per type (all optional parts at their caps) and loops of 4, 6 and 8."""
    slides, pinned = [], []

    def add(slide, *, pin=False):
        if pin:
            pinned.append(len(slides))
        slides.append(slide)

    for kind in E.COMPONENT_TYPES:
        if kind != "cycle":
            add(D.min_slide(kind))
            add(D.max_slide(kind), pin=True)
            add(D.max_slide(kind, few=True))
    four = D.max_slide("howto")  # sizing changes at 3, 4 and 5 steps
    four["steps"] = four["steps"][:4]
    add(four)
    for n in range(E.CYCLE_MIN, E.CYCLE_POLYGON_MAX + 1):  # wide words in every name
        add(D.cycle_slide(n, high=True), pin=n in (4, 6, 8))
    add(D.cycle_slide(E.CYCLE_MIN, high=False))
    add(D.cycle_slide(E.CYCLE_POLYGON_MAX, high=False))
    for slide in D.step_sequence():
        add(slide)
    add(D.step_wide())
    for reading in (
        {"label": "Accuracy", "value": 41, "unit": "%", "better": "higher"},
        {"label": "Reliability", "value": 6.2, "max": 10, "better": "higher"},
        {"label": "Scan loss", "value": 2, "unit": "%", "better": "lower"},
        {"label": "Severity", "word": "Medium", "better": "lower"},
        {"label": "Speed", "value": 120, "unit": "ms", "better": "lower"},
    ):
        add({"type": "readout", "headline": "Reading", "reading": reading,
             "rows": [{"k": "Tested on", "v": "2,000 items"}]})
    steps = [{"label": D.wide(26, i)} for i in range(12)]
    add({"type": "flow", "headline": "A loop", "repeat": True, "steps": steps[:9]}, pin=True)
    add({"type": "flow", "headline": "A longer loop", "repeat": True, "steps": steps})
    return slides, pinned


@pytest.mark.parametrize("theme", available_themes())
async def test_components_fit_and_match_golden(theme, settings, tmp_path):
    slides, pinned = deck()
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
    for n, index in enumerate(pinned, 1):
        path = paths[index]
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
            bad.append(f"{n:02d}({slides[index]['type']})")
    assert not bad, f"{theme}: slides differ from golden: {', '.join(bad)}"


@pytest.mark.parametrize("theme", available_themes())
async def test_text_at_the_composers_slack_fits_every_theme(theme, settings, tmp_path):
    """The composer keeps text up to ``TEXT_SLACK`` times its cap (less for a few types): that must
    fit, or trip the guard, in every theme. Rendered apart from the pixel deck, whose page counters
    the goldens pin."""
    slides = [D.max_slide(k, few=few, slack=True) for k in E.COMPONENT_TYPES if k != "cycle" for few in (False, True)]
    cfg = replace(settings, media_dir=tmp_path / "media", template_dir=ROOT / "templates",
                  theme_path=ROOT / "config" / "theme.json", theme=theme)
    out = await render(Item(id=1, source="channel", status=Status.COMPOSED, slides=slides), cfg)
    assert len(out["rendered_paths"]) == len(slides)
