"""T384a: golden pixel baseline of slide rendering (opt-in: ``-m golden``).

Renders one fixture deck covering every slide type, the legacy ``code`` slide
and each image placement through the REAL render path, on all themes, and
compares every slide to a committed PNG under ``tests/golden/slides/<theme>/``.
The template refactor (T384c) must keep these identical.

    .venv/bin/python -m pytest -q -p no:cacheprovider -m golden tests/golden
    UPDATE_GOLDEN=1 .venv/bin/python -m pytest -q -p no:cacheprovider -m golden tests/golden

Goldens are stored downscaled (``SCALE``) to keep the repo small; the compare
is exact on the downscaled pixels (renders were verified bit-stable run to run).
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from pipeline.models import Item, Status
from pipeline.stages.render import available_themes, render

pytestmark = pytest.mark.golden

ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DIR = Path(__file__).parent / "slides"
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"
SCALE = 4  # 1080x1350 -> 270x337


def _make_images(tmp: Path) -> dict[str, str]:
    """Deterministic synthetic images (gradients + shapes), no repo media."""
    out = {}
    for name, size, (a, b) in [
        ("landscape", (1200, 800), ((200, 60, 60), (30, 30, 160))),
        ("wide", (1200, 400), ((90, 30, 140), (250, 170, 40))),
        ("tall", (800, 1200), ((40, 160, 90), (240, 220, 60))),
    ]:
        img = Image.new("RGB", size)
        w, h = size
        px = img.load()
        for y in range(h):
            for x in range(w):
                t = (x / w + y / h) / 2
                px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
        path = tmp / f"{name}.png"
        img.save(path)
        out[name] = str(path)
    logo = Image.new("RGB", (120, 120), (20, 120, 220))
    logo.paste((255, 255, 255), (30, 30, 90, 90))
    logo.save(tmp / "logo.png")
    out["logo"] = str(tmp / "logo.png")
    return out


def _deck(img: dict[str, str]) -> list[dict]:
    return [
        {"type": "hook", "headline": "OpenAI Blocks Cursor Users",
         "sub": "The AI coding tool faces a cutoff in three months."},
        {"type": "point", "headline": "Scope Of The Cutoff",
         "bullets": ["Takes effect within 90 days.", "Affects roughly 5% of Cursor traffic."],
         "stat": {"value": "3 Months", "label": "Time Until Block"}},
        {"type": "facts", "headline": "Partnership History",
         "rows": [["Early adopter", "$8M seed round"], ["Traffic share", "5%"]],
         "left_title": "Fact", "right_title": "Detail", "sub": "As reported."},
        {"type": "kpi", "headline": "By The Numbers",
         "tiles": [{"value": "90", "label": "Days", "delta": "-30"},
                    {"value": "5%", "label": "Traffic"},
                    {"value": "$8M", "label": "Seed"}]},
        {"type": "chart", "headline": "Share Of Traffic", "caption": "Last quarter",
         "unit": "% of requests",
         "series": [{"label": "Cursor", "value": 5, "pct": 100.0, "display": "5%"},
                     {"label": "Others", "value": 3, "pct": 60.0, "display": "3%"},
                     {"label": "Rest", "value": 1, "pct": 20.0, "display": "1%"}]},
        {"type": "notes", "headline": "Background Notes", "caption": "Markdown body",
         "body": "## Why it matters\n\n- First **bold** point\n- Second *italic* point\n\n"
                 "| A | B |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n"},
        {"type": "code", "headline": "Legacy Code Slide", "caption": "Stored old deck",
         "lang": "python", "code": "def f(x):\n    return x * 2\n"},
        {"type": "flow", "headline": "How It Unfolds",
         "steps": [{"label": "Notice", "detail": "Access is revoked"},
                    {"label": "Migrate"}, {"label": "Ship", "detail": "New provider"}]},
        {"type": "compare", "headline": "Before Versus After",
         "left_title": "Before", "right_title": "After",
         "rows": [["Open access", "Blocked"], ["Free tier", "Paid only"]]},
        {"type": "quote", "headline": "Said", "quote": "We could not keep subsidising it.",
         "attribution": "Company spokesperson"},
        {"type": "photo", "headline": "Ship Makes Its Final Approach",
         "caption": "The booster is caught by the tower arms.", "image": img["landscape"]},
        {"type": "repo", "headline": "Worth A Look", "owner": "octo", "name": "widget",
         "url": "https://github.com/octo/widget", "stars": 1234, "language": "Python",
         "sub": "A small widget library.", "bullets": ["Fast.", "Tiny."],
         "logo": img["logo"]},
        {"type": "links", "headline": "Read More", "sub": "Primary sources",
         "links": ["https://example.com/a", "http://example.org/b/c"]},
        {"type": "takeaway", "headline": "Implications For Developers",
         "sub": "Platform neutrality is not guaranteed."},
        {"type": "sources", "headline": "Further Reading",
         "urls": ["https://teslarati.example/a", "https://livemint.example/b"]},
        {"type": "follow", "headline": "Follow For More", "sub": "Daily AI news."},
        # image placements
        {"type": "point", "headline": "Inset Image", "image": img["wide"],
         "image_mode": "inset", "bullets": ["Text beside a small image."]},
        {"type": "hook", "headline": "Background Image", "sub": "Blurred behind the text.",
         "image": img["tall"], "image_mode": "background"},
        {"type": "point", "headline": "Hero Image", "image": img["landscape"],
         "image_mode": "hero", "bullets": ["Image leads."]},
        {"type": "photo", "headline": "Tall Photo", "image": img["tall"]},
    ]


def _shrink(path: Path) -> Image.Image:
    with Image.open(path) as im:
        im = im.convert("RGB")
        return im.resize((im.width // SCALE, im.height // SCALE), Image.LANCZOS)


@pytest.mark.parametrize("theme", available_themes())
async def test_slides_match_golden(theme, settings, tmp_path):
    deck = _deck(_make_images(tmp_path))
    cfg = replace(settings, media_dir=tmp_path / "media",
                  template_dir=ROOT / "templates",
                  theme_path=ROOT / "config" / "theme.json", theme=theme)
    item = Item(id=1, source="channel", status=Status.COMPOSED, slides=deck)
    out = await render(item, cfg)
    paths = [Path(p) for p in out["rendered_paths"]]
    assert out["rendered_theme"] == theme
    assert len(paths) == len(deck)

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
            bad.append(f"{n:02d}({deck[n - 1]['type']})")
    assert not bad, f"{theme}: slides differ from golden: {', '.join(bad)}"
