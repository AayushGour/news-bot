"""T384e: golden pixel baseline of tones, hero, bg photo and doodle images (opt-in: ``-m golden``).

The T384a deck pins what must NOT change; this deck pins what T384e added: bg tones
(dark/light) on every element family, a bg photo with and without a tone, a bg photo
plus a content image, the hero on non-photo slides (incl. a long-text hero with a tall
image, which must shrink rather than raise Recompose), and doodle with images.

    .venv/bin/python -m pytest -q -p no:cacheprovider -m golden tests/golden/test_element_golden.py
    UPDATE_GOLDEN=1 ...   # regenerate (review the diff before committing)
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from pipeline.models import Item, Status
from pipeline.stages.render import available_themes, render

from .test_slide_golden import GOLDEN_DIR as _BASE_GOLDEN_DIR
from .test_slide_golden import ROOT, _make_images, _shrink

pytestmark = pytest.mark.golden

GOLDEN_DIR = _BASE_GOLDEN_DIR.parent / "slides_t384e"
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"
ITEM_ID = 1

LONG_BULLETS = ["Takes effect within ninety days of the notice.",
                "Affects roughly five percent of all Cursor traffic.",
                "Existing contracts keep working until they are renewed.",
                "Migration guides are due before the cutoff date."]


def deck(img: dict[str, str]) -> list[dict]:
    """``img`` paths must live inside media_dir (``bg.image`` is contained there)."""
    dark, light = {"tone": "dark"}, {"tone": "light"}
    return [
        {"type": "point", "headline": "Dark Tone Point", "bg": dark,
         "bullets": ["Takes effect within 90 days.", "Affects roughly 5% of traffic."],
         "stat": {"value": "3 Months", "label": "Time Until Block"}},
        {"type": "facts", "headline": "Dark Tone Table", "bg": dark, "sub": "As reported.",
         "rows": [["Early adopter", "$8M seed round"], ["Traffic share", "5%"]],
         "left_title": "Fact", "right_title": "Detail"},
        {"type": "chart", "headline": "Light Tone Chart", "bg": light, "caption": "Last quarter",
         "unit": "% of requests",
         "series": [{"label": "Cursor", "value": 5, "pct": 100.0, "display": "5%"},
                    {"label": "Others", "value": 3, "pct": 60.0, "display": "3%"}]},
        {"type": "compare", "headline": "Light Tone Compare", "bg": light,
         "left_title": "Before", "right_title": "After",
         "rows": [["Open access", "Blocked"], ["Free tier", "Paid only"]]},
        {"type": "code", "headline": "Dark Tone Code", "bg": dark, "lang": "python",
         "code": "def f(x):\n    return x * 2\n"},
        {"type": "flow", "headline": "Light Tone Flow", "bg": light,
         "steps": [{"label": "Notice", "detail": "Access is revoked"}, {"label": "Ship"}]},
        {"type": "notes", "headline": "Dark Tone Notes", "bg": dark,
         "body": "## Why\n\n- First **bold** point\n- Second point\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"},
        {"type": "hook", "headline": "Photo Backdrop Dark", "sub": "bg photo with a dark tone.",
         "bg": {"tone": "dark", "image": img["landscape"]}},
        {"type": "point", "headline": "Photo Backdrop Light And Inset", "bullets": ["Inset card above the photo."],
         "bg": {"tone": "light", "image": img["tall"]}, "image": img["wide"], "image_mode": "inset"},
        {"type": "point", "headline": "Photo Backdrop With Hero", "bullets": ["No tone, hero on top."],
         "bg": {"image": img["landscape"]}, "image": img["wide"], "image_mode": "hero"},
        {"type": "point", "headline": "A Long Headline That Takes Three Lines Of Text Here",
         "bullets": LONG_BULLETS, "image": img["tall"], "image_mode": "hero"},
        {"type": "hook", "headline": "Hero On A Hook", "sub": "The image leads.",
         "image": img["landscape"], "image_mode": "hero"},
        {"type": "chart", "headline": "Hero On A Chart", "caption": "Last quarter", "unit": "%",
         "series": [{"label": "Cursor", "value": 5, "pct": 100.0, "display": "5%"}],
         "image": img["wide"], "image_mode": "hero"},
        {"type": "point", "headline": "Inset With Tall Image", "bullets": LONG_BULLETS[:2],
         "image": img["tall"], "image_mode": "inset"},
    ]


@pytest.mark.parametrize("theme", available_themes())
async def test_tones_hero_and_backdrop_match_golden(theme, settings, tmp_path):
    media = tmp_path / "media"
    (media / str(ITEM_ID)).mkdir(parents=True)
    slides = deck(_make_images(media / str(ITEM_ID)))
    cfg = replace(settings, media_dir=media, template_dir=ROOT / "templates",
                  theme_path=ROOT / "config" / "theme.json", theme=theme)
    out = await render(Item(id=ITEM_ID, source="channel", status=Status.COMPOSED, slides=slides), cfg)
    paths = [Path(p) for p in out["rendered_paths"]]
    assert out["rendered_theme"] == theme and len(paths) == len(slides)

    gdir = GOLDEN_DIR / theme
    bad = []
    for n, path in enumerate(paths, 1):
        golden = gdir / f"{n:02d}.png"
        got = _shrink(path)
        if UPDATE:
            gdir.mkdir(parents=True, exist_ok=True)
            got.save(golden, optimize=True)
            continue
        assert golden.exists(), f"missing golden {golden}; run with UPDATE_GOLDEN=1"
        with Image.open(golden) as want:
            want = want.convert("RGB")
        if got.size != want.size or ImageChops.difference(got, want).getbbox():
            bad.append(f"{n:02d}({slides[n - 1]['headline']})")
    assert not bad, f"{theme}: slides differ from golden: {', '.join(bad)}"
