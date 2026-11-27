"""T388b blackbox: store-aware render lookup, composer schema, hostile values, samples."""

from __future__ import annotations

import json
import logging

import pytest

from pipeline import theme_store as S
from pipeline.revision.structural import set_theme
from pipeline.stages import compose as C
from pipeline.stages import render as R

SLIDES = [{"type": "hook", "headline": "Hi", "sub": "there"},
          {"type": "takeaway", "headline": "Done", "sub": "ok"}]


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "themes.json"
    monkeypatch.setenv("THEMES_STATE_PATH", str(path))

    def write(themes):
        path.write_text(json.dumps({"version": 1, "themes": themes}))
    return write


def rec(base="aurora", knobs=None, hidden=False):
    return {"base": base, "knobs": knobs or {}, "hidden": hidden, "description": "", "updated_at": ""}


def _hide(store, names):
    store({n: rec(base=n, hidden=True) for n in names})


def test_hidden_never_picked_over_many_items(store):
    _hide(store, ["aurora", "signal"])
    for mode in ("rotate", "random"):
        picked = {R.resolve_theme(mode, item_id=i)["name"] for i in range(1, 60)}
        assert picked and not picked & {"aurora", "signal"}
    # avoid preference does not resurrect hidden ones either
    assert R.resolve_theme("rotate", 3, frozenset({"carbon"}))["name"] not in {"aurora", "signal"}


def test_hidden_not_offered_to_set_theme_revision(store):
    from pipeline.models import Item, Status
    from pipeline.revision.model import Action, OutcomeCode
    _hide(store, ["aurora"])
    item = Item(id=1, source="channel", status=Status.COMPOSED, slides=SLIDES)
    step = set_theme(item, Action(op="set_theme", slide=0, theme="aurora"))
    assert step.outcome.code is OutcomeCode.DROPPED_INVALID
    ok = set_theme(item, Action(op="set_theme", slide=0, theme="signal"))
    assert ok.outcome.code is OutcomeCode.APPLIED


def test_pin_hidden_or_deleted_warns_once_and_rotates(store, caplog):
    _hide(store, ["aurora"])
    with caplog.at_level(logging.WARNING):
        t = R.resolve_theme("aurora", 5)
        gone = R.resolve_theme("nonexistent-x", 5)
    assert t["name"] in R.available_themes() and t["name"] != "aurora"
    assert gone["name"] in R.available_themes()
    warns = [r for r in caplog.records if r.levelno == logging.WARNING and "rotating" in r.getMessage()]
    assert len(warns) == 2  # one per resolve call


def test_pin_visible_is_honoured_without_warning(store, caplog):
    _hide(store, ["aurora"])
    with caplog.at_level(logging.WARNING):
        assert R.resolve_theme("signal", 5)["name"] == "signal"
    assert not caplog.records


def test_composer_schema_untouched_when_nothing_hidden(store):
    kw = C._deck_schemas()
    assert kw["schema"] is C.SLIDES_SCHEMA and kw["degraded_schema"] is C.SLIDES_SCHEMA_FLAT


def test_composer_schema_narrows_to_visible(store):
    _hide(store, ["signal"])
    kw = C._deck_schemas()
    assert kw["schema"]["properties"]["theme"]["enum"] == ["newsprint", "blockprint", "aurora"]
    assert "signal" not in kw["degraded_schema"]["properties"]["theme"]["enum"]


def test_composer_schema_all_four_hidden_drops_theme_and_required(store):
    import copy
    before = copy.deepcopy((C.SLIDES_SCHEMA, C.SLIDES_SCHEMA_FLAT))
    _hide(store, C.THEMES)
    kw = C._deck_schemas()
    for k in ("schema", "degraded_schema"):
        assert "theme" not in kw[k]["properties"]
        assert "theme" not in kw[k]["required"]
    assert (C.SLIDES_SCHEMA, C.SLIDES_SCHEMA_FLAT) == before  # unmutated
    assert "theme" in C.SLIDES_SCHEMA["properties"]


def test_composer_pick_of_hidden_template_rotates(store, caplog):
    _hide(store, ["aurora"])
    with caplog.at_level(logging.WARNING):
        assert R.resolve_theme("aurora", 2)["name"] != "aurora"


def test_all_hidden_but_one_still_resolves_and_none_when_no_templates(store, monkeypatch):
    _hide(store, [n for n in S.builtin_names() if n != "tidal"])
    assert {R.resolve_theme("rotate", i)["name"] for i in range(10)} == {"tidal"}
    monkeypatch.setattr(S, "BUILTIN_DIR", S.BUILTIN_DIR / "nope")
    assert R.available_themes() == [] and R.resolve_theme("rotate", 1) is None


def test_hostile_hand_edited_store_never_reaches_html(store):
    evil = "</style><script>alert(1)</script>"
    store({"sunset": rec(knobs={
        "accent": evil, "bg": "url(javascript:x)", "font": evil, "radius": evil,
        "pattern": evil, "palette": [evil, "#112233"], "kickers": {"hook": evil, "<b>": "x"}}),
        "../x": rec(), "aurora": rec(knobs={"accent": evil})})
    html_parts = []
    for name in ("sunset", "aurora"):
        theme = R.resolve_theme(name, 1)
        html_parts.append(R.build_html(SLIDES, R.TEMPLATE_DIR, theme))
    for html in html_parts:
        assert "<script>alert" not in html and "javascript:x" not in html
        assert "alert(1)" not in html
        assert "</style><script" not in html
    assert R.theme_by_name("../x") is None


def test_edited_builtin_resolves_with_knobs_and_reset_restores(store):
    store({"carbon": rec(base="carbon", knobs={"accent": "#ff0000", "radius": "large"})})
    t = R.resolve_theme("carbon", 1)
    assert t["accent"] == "#FF0000" and "k-radius-large" in t["knob_classes"]
    store({})
    assert R.resolve_theme("carbon", 1)["accent"] == S.builtin_theme("carbon")["accent"]


async def test_render_sample_unsaved_draft_and_saved_custom(store, tmp_path):
    draft = S.apply_knobs(S.builtin_theme("tidal"), {"accent": "#ff8800", "pattern": "dots"}, "draft")
    p1 = await R.render_sample(draft, tmp_path / "a")
    assert len(p1) == 5 and all(p.suffix == ".png" and p.stat().st_size > 0 for p in p1)
    store({"sunset": rec(knobs={"card_style": "outline"})})
    p2 = await R.render_sample(R.theme_by_name("sunset"), tmp_path / "b")
    assert len(p2) == 5
    # sample did not persist anything into the store
    assert list(S.list_records()) == ["sunset"]
