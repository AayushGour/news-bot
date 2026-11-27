"""T388b: store-aware theme lookup, hidden exclusion, pin fallback, knob classes in HTML."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from pipeline import theme_store
from pipeline.models import Item, Status
from pipeline.stages import render as R

ROOT = Path(__file__).resolve().parents[2]
SLIDES = [{"type": "hook", "headline": "Hi", "sub": "there"}]


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "themes.json"
    monkeypatch.setenv("THEMES_STATE_PATH", str(path))

    def write(themes):
        path.write_text(json.dumps({"version": 1, "themes": themes}))
    return write


def _rec(base="aurora", knobs=None, hidden=False):
    return {"base": base, "knobs": knobs or {}, "hidden": hidden, "description": "", "updated_at": ""}


def test_no_store_file_is_built_ins_only():
    assert R.available_themes() == R.available_themes(R.THEMES_DIR) == theme_store.builtin_names()


def test_custom_added_hidden_removed(store):
    store({"sunset": _rec(knobs={"radius": "large"}), "riso": _rec("riso", hidden=True)})
    names = R.available_themes()
    assert "sunset" in names and "riso" not in names
    assert "riso" in R.available_themes(R.THEMES_DIR)  # explicit dir behaves as before


def test_hidden_never_picked_by_rotation_or_random(store):
    store({"riso": _rec("riso", hidden=True)})
    for i in range(60):
        for mode in ("rotate", "random"):
            assert R.resolve_theme(mode, item_id=i)["name"] != "riso"


def test_pin_to_hidden_or_deleted_rotates_with_one_warning(store, caplog):
    store({"riso": _rec("riso", hidden=True)})
    visible = R.available_themes()
    with caplog.at_level(logging.WARNING):
        got = R.resolve_theme("riso", item_id=5)
    assert got["name"] == visible[5 % len(visible)]
    assert caplog.text.count("not an available theme") == 1
    assert R.resolve_theme("ghost", item_id=5)["name"] == got["name"]
    # avoid is honoured by the fallback rotation
    assert R.resolve_theme("riso", item_id=5, avoid=frozenset({got["name"]}))["name"] != got["name"]
    item = Item(id=3, source="channel", status=Status.COMPOSED, theme_pin="riso")
    assert R.wanted_theme(item, "rotate") == "rotate"


def test_custom_resolves_to_base_plus_knobs(store):
    store({"sunset": _rec(knobs={"radius": "large", "heading_font": "serif"})})
    theme = R.resolve_theme("sunset")
    assert theme["name"] == "sunset" and theme["style"] == "aurora"
    assert theme["knob_classes"] == "k-radius-large" and "Georgia" in theme["head_font"]


def test_builtin_unedited_has_no_knob_classes():
    theme = R.resolve_theme("signal")
    assert theme["name"] == "signal" and not theme.get("knob_classes")


def test_edited_builtin_override(store):
    store({"signal": _rec("signal", knobs={"pattern": "grid"})})
    assert R.resolve_theme("signal")["knob_classes"] == "k-pattern-grid"


def test_html_knob_hooks(store):
    base = R.load_theme(theme_store.BUILTIN_DIR / "signal.json")
    on = theme_store.apply_knobs(base, {"pattern": "dots", "heading_font": "hand"}, "x")
    html = R.build_html(SLIDES, ROOT / "templates", on)
    assert 'class="slide style-signal k-pattern-dots"' in html and 'class="kpat"' in html and "@font-face" in html
    assert "--head-font:" in html and ".slide.slide :is(h1,h2)" in html
    off = theme_store.apply_knobs(base, {"pattern": "none"}, "x")
    assert 'class="kpat"' not in R.build_html(SLIDES, ROOT / "templates", off)
    plain = R.build_html(SLIDES, ROOT / "templates", base)
    assert 'class="slide style-signal"' in plain
    assert 'class="kpat"' not in plain and "@font-face" not in plain
    assert f"--head-font:{base['font']}" in plain and ".slide.slide :is(h1,h2)" not in plain


def test_sample_deck_is_five_known_slides():
    deck = json.loads(R.SAMPLE_DECK.read_text())
    assert len(deck) == 5 and {s["type"] for s in deck} <= {"hook", "point", "facts", "kpi", "quote", "takeaway"}


def test_sample_scratch_dir_prefix(tmp_path):
    d = R.sample_scratch_dir(tmp_path)
    assert d.parent == tmp_path and d.name.startswith(R.SAMPLE_SCRATCH_PREFIX) and not d.exists()


async def test_render_sample_renders_five(tmp_path):
    base = R.load_theme(theme_store.BUILTIN_DIR / "carbon.json")
    paths = await R.render_sample(theme_store.apply_knobs(base, {"card_style": "outline"}, "x"), tmp_path / "o")
    assert len(paths) == 5 and all(p.exists() for p in paths)


def test_theme_by_name_rejects_bad_names():
    assert R.theme_by_name("../themes/signal") is None
    assert R.theme_by_name("Signal") is None
    assert R.theme_by_name("signal")["name"] == "signal"


def test_no_templates_at_all_is_none(monkeypatch):
    monkeypatch.setattr(R, "available_themes", lambda *a: [])
    assert R.resolve_theme("signal") is None and R.resolve_theme("rotate") is None
