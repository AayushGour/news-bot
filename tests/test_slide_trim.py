"""T389: a slide the model cannot fit is trimmed deterministically, not failed."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from pipeline.approval.bot import build_preview_text
from pipeline.models import Status
from pipeline.slide_trim import MIN_TEXT_CHARS, TRIMMED_KEY, trim_slide
from pipeline.stages.render import render
from pipeline.worker import MAX_RECOMPOSES, Worker

ROOT = Path(__file__).resolve().parent.parent
#: Real decks that failed "still did not fit after 5 rewrites" (items 898, 932, 957).
DECKS = json.loads((ROOT / "tests" / "fixtures" / "overflow_decks.json").read_text("utf-8"))


# ---------------------------------------------------------------- trim_slide


def test_drops_the_last_item_first():
    slide = {"type": "point", "headline": "H", "bullets": ["a", "b", "c"]}
    assert trim_slide(slide) == {"type": "point", "headline": "H", "bullets": ["a", "b"]}
    assert slide["bullets"] == ["a", "b", "c"], "the input is never mutated"


def test_works_on_any_list_element():
    flow = {"type": "flow", "headline": "H", "steps": [{"label": n} for n in "1234"]}
    kpi = {"type": "kpi", "headline": "H", "tiles": [{"value": n} for n in "123"]}
    facts = {"type": "facts", "headline": "H", "rows": [["a", "b"], ["c", "d"]]}
    assert trim_slide(flow)["steps"] == [{"label": n} for n in "123"]
    assert trim_slide(kpi)["tiles"] == [{"value": "1"}, {"value": "2"}]
    assert trim_slide(facts)["rows"] == [["a", "b"]]


def test_the_headline_count_follows_the_list():
    slide = {"type": "point", "headline": "4 reasons to switch", "bullets": ["a", "b", "c", "d"]}
    out = trim_slide(slide)
    assert out["headline"] == "3 reasons to switch" and out["bullets"] == ["a", "b", "c"]
    assert set(out) == set(slide), "no bookkeeping key leaks onto the slide"
    kpi = {"type": "kpi", "headline": "4 reasons", "tiles": [{}, {}, {}]}
    assert trim_slide(kpi)["headline"] == "4 reasons", "only a counted list renumbers it"


@pytest.mark.parametrize("slide,field,floor", [
    ({"type": "chart", "series": [{"label": "a"}, {"label": "b"}], "unit": "%"}, "series", 2),
    ({"type": "kpi", "tiles": [{"value": "1"}, {"value": "2"}]}, "tiles", 2),
    ({"type": "flow", "steps": [{"label": "1"}, {"label": "2"}, {"label": "3"}]}, "steps", 3),
    ({"type": "repo", "name": "r", "bullets": ["a", "b", "c"]}, "bullets", 3),
])
def test_compose_minimums_are_respected(slide, field, floor):
    slide = {"headline": "H", **slide}
    assert trim_slide(slide) is None
    longer = {**slide, field: [*slide[field], slide[field][0]]}
    assert len(trim_slide(longer)[field]) == floor


def test_at_a_minimum_it_moves_on_to_cutting_text():
    slide = {"type": "repo", "headline": "H", "name": "r", "bullets": ["a", "b", "word " * 20]}
    out = trim_slide(slide)
    assert out["bullets"][:2] == ["a", "b"] and out["bullets"][2].endswith("…")


def test_shortens_the_longest_text_at_a_word_boundary_once_lists_are_at_one():
    long = "word " * 40
    slide = {"type": "point", "headline": "H", "bullets": ["short one", long.strip()]}
    one = trim_slide(slide)
    assert one["bullets"] == ["short one"]
    only = trim_slide({**one, "bullets": [long.strip()]})
    assert only["bullets"][0].endswith("…") and len(only["bullets"][0]) < len(long)
    assert only["bullets"][0][:-1].split() == ["word"] * len(only["bullets"][0][:-1].split())


def test_a_scalar_text_is_shortened_too():
    slide = {"type": "takeaway", "headline": "H", "sub": "lorem ipsum " * 20}
    out = trim_slide(slide)
    assert out["sub"].endswith("…") and len(out["sub"]) < len(slide["sub"])


def test_returns_none_at_the_minimum():
    assert trim_slide({"type": "point", "headline": "H", "bullets": ["x" * MIN_TEXT_CHARS]}) is None
    assert trim_slide({"type": "hook", "headline": "H", "sub": "short"}) is None
    assert trim_slide({"type": "mystery", "headline": "H"}) is None


def test_an_attribution_is_never_cut():
    assert trim_slide({"type": "quote", "headline": "H", "quote": "short",
                       "attribution": "Dr Someone, Chief Executive of a Very Long Institute Name"}) is None


def test_urls_are_never_cut():
    url = "https://example.com/" + "a" * 100
    assert trim_slide({"type": "sources", "headline": "S", "urls": [url]}) is None


def test_repeated_trimming_terminates_at_headline_plus_one_item():
    slide = DECKS["898"]["slides"][1]
    steps = 0
    while (nxt := trim_slide(slide)) is not None:
        assert nxt != slide
        slide, steps = nxt, steps + 1
        assert steps < 100
    assert len(slide["bullets"]) == 1 and slide["headline"]


# ------------------------------------------------- worker fallback, really rendered


async def _at_the_cap(db, deck):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.transition(i, Status.COMPOSED, {"slides": deck["slides"], "theme_pin": deck["theme"]})
    for _ in range(MAX_RECOMPOSES):  # the rewrites already spent
        await db.transition(i, Status.SYNTHESIZED)
        await db.transition(i, Status.COMPOSED)
    return i


def _worker(db, settings, tmp_path):
    cfg = replace(settings, media_dir=tmp_path / "media", template_dir=ROOT / "templates",
                  theme_path=ROOT / "config" / "theme.json", theme="")

    async def render_stage(item):
        return await render(item, cfg, db)

    return Worker(db, {Status.COMPOSED: (render_stage, Status.RENDERED)})


@pytest.mark.parametrize("item_id", ["898", "932", "957"])
async def test_failed_decks_now_render_with_the_overflowing_slide_trimmed(
        db, settings, tmp_path, item_id):
    deck = DECKS[item_id]
    i = await _at_the_cap(db, deck)
    worker = _worker(db, settings, tmp_path)
    for _ in range(60):
        await worker.tick()
        if (await db.get_item(i)).status != Status.COMPOSED:
            break
    item = await db.get_item(i)
    assert item.status == Status.RENDERED, item.last_error
    assert len(item.rendered_paths) == len(deck["slides"])
    assert item.integrity[TRIMMED_KEY], "the trim is recorded"
    changed = [n for n, (new, old) in enumerate(zip(item.slides, deck["slides"]), 1) if new != old]
    assert changed and changed == item.integrity[TRIMMED_KEY], "the note names the slides cut"
    for n in changed:
        assert item.slides[n - 1]["headline"] == deck["slides"][n - 1]["headline"]
    assert "shortened to fit: slide" in build_preview_text(item)


async def test_a_fresh_compose_or_requeue_drops_the_trim_note(db):
    from pipeline.requeue import STAGE_OUTPUTS

    synthesized = dict(STAGE_OUTPUTS)[Status.SYNTHESIZED]
    assert synthesized["integrity"] is None
    i = await _at_the_cap(db, {"theme": "signal", "slides": []})
    await db.transition(i, Status.RENDERED, {"integrity": {TRIMMED_KEY: [2]}})
    assert "shortened" in build_preview_text(await db.get_item(i))
    await db.transition(i, Status.SYNTHESIZED, synthesized)
    assert "shortened" not in build_preview_text(await db.get_item(i))


async def test_below_the_minimum_it_still_fails_as_before(db):
    from pipeline.errors import Recompose

    deck = {"theme": "signal", "slides": [
        {"type": "hook", "headline": "Fine"},
        {"type": "point", "headline": "H", "bullets": ["short"]},  # nothing left to cut
        {"type": "takeaway", "headline": "End", "sub": "ok"},
    ]}
    i = await _at_the_cap(db, deck)

    def overflow(item):
        raise Recompose(1, "too long")

    await Worker(db, {Status.COMPOSED: (overflow, Status.RENDERED)}).tick()
    item = await db.get_item(i)
    assert item.status == Status.FAILED
    assert f"after {MAX_RECOMPOSES} rewrites" in item.last_error
    assert not (item.integrity or {}).get(TRIMMED_KEY)


def test_an_untrimmed_deck_previews_unchanged():
    from pipeline.models import Item
    assert "shortened" not in build_preview_text(Item(id=1, source="dm", status=Status.RENDERED, slides=[{}], caption="c"))
