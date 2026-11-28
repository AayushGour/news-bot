"""T389 blackbox: the slide-fit fallback through the real worker step and the real renderer."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from pipeline.approval.bot import build_preview_text
from pipeline.elements import MIN_ITEMS
from pipeline.errors import Recompose
from pipeline.models import Item, Status
from pipeline.requeue import requeue
from pipeline.slide_trim import MIN_TEXT_CHARS, TRIMMED_KEY, trim_slide
from pipeline.stages.render import build_html
from pipeline.worker import MAX_RECOMPOSES, Worker
from tests.test_slide_trim import ROOT, _at_the_cap, _worker

DECKS = json.loads((ROOT / "tests" / "fixtures" / "overflow_decks.json").read_text("utf-8"))
LONG = ("word " * 60).strip()


def full_slides() -> dict[str, dict]:
    return {
        "hook": {"type": "hook", "headline": "H", "sub": LONG},
        "point": {"type": "point", "headline": "5 reasons to switch", "bullets": [LONG] * 5,
                  "stat": {"value": "9x", "label": "faster"}, "sub": LONG},
        "facts": {"type": "facts", "headline": "H", "rows": [["k%d" % i, LONG] for i in range(5)],
                  "left_title": "A", "right_title": "B"},
        "kpi": {"type": "kpi", "headline": "H", "tiles": [{"value": str(i), "label": "l"} for i in range(4)]},
        "chart": {"type": "chart", "headline": "H", "unit": "%", "series": [
            {"label": f"l{i}", "value": float(i + 1), "display": f"{i + 1}%"} for i in range(5)]},
        "flow": {"type": "flow", "headline": "5 steps", "steps": [
            {"label": f"s{i}", "text": LONG} for i in range(5)]},
        "compare": {"type": "compare", "headline": "H", "rows": [["a%d" % i, "b%d" % i] for i in range(6)],
                    "left_title": "L", "right_title": "R"},
        "quote": {"type": "quote", "headline": "H", "quote": LONG, "attribution": "Someone Real"},
        "repo": {"type": "repo", "headline": "H", "owner": "o", "name": "r", "url": "https://github.com/o/r",
                 "stars": 5, "language": "Py", "sub": LONG, "bullets": [LONG] * 5},
        "links": {"type": "links", "headline": "H", "links": [{"label": "a", "url": "https://a.example/"}] * 4,
                  "sub": LONG},
        "sources": {"type": "sources", "headline": "S", "urls": [f"https://s{i}.example/p" for i in range(8)]},
        "takeaway": {"type": "takeaway", "headline": "H", "sub": LONG},
    }


def exhaust(slide: dict):
    steps = [slide]
    while (nxt := trim_slide(steps[-1])) is not None:
        assert nxt != steps[-1] and len(steps) < 200, "must make progress and terminate"
        steps.append(nxt)
    return steps


@pytest.mark.parametrize("kind", sorted(full_slides()))
def test_every_trim_step_stays_valid_for_its_type(kind):
    original = full_slides()[kind]
    snapshot = copy.deepcopy(original)
    steps = exhaust(original)
    assert original == snapshot and len(steps) > 1
    for s in steps:
        assert s["type"] == kind
        if kind not in ("point", "flow"):
            assert s["headline"] == original["headline"]
        for (t, field), floor in MIN_ITEMS.items():
            if t == kind:
                assert len(s[field]) >= floor
        if kind in ("facts", "compare"):
            assert s["rows"] and all(len(r) == 2 for r in s["rows"])
            assert (s["left_title"], s["right_title"]) == (original["left_title"], original["right_title"])
        if kind == "chart":
            assert all(set(p) >= {"label", "value", "display"} for p in s["series"])
            assert s["unit"] == "%"
        if kind == "flow":
            assert all(set(p) >= {"label"} for p in s["steps"])
        if kind == "kpi":
            assert all("value" in t for t in s["tiles"])
        if kind == "repo":
            assert s["url"] == original["url"] and s["name"] == "r" and s["owner"] == "o"
        if kind == "links":
            assert all(link["url"] == "https://a.example/" for link in s["links"])
        if kind == "sources":
            assert s["urls"] and all(u.startswith("https://s") for u in s["urls"])
        if kind == "quote":
            assert s["attribution"] == "Someone Real"
        build_html([s], ROOT / "templates", {**__import__("pipeline.stages.render", fromlist=["x"]).load_theme(
            ROOT / "config" / "themes" / "signal.json"), "handle": "@x"})
    last = steps[-1]
    for k, v in last.items():
        if isinstance(v, str) and k not in ("type", "headline", "url", "attribution", "name", "owner",
                                            "lang", "left_title", "right_title", "language", "unit"):
            assert len(v) <= max(MIN_TEXT_CHARS + 1, len(original[k])), k


def test_counting_headline_renumbers_through_every_step():
    steps = exhaust(full_slides()["point"])
    assert [s["headline"] for s in steps[:4]] == [
        "5 reasons to switch", "4 reasons to switch", "3 reasons to switch", "2 reasons to switch"]
    for s in steps:
        assert s["headline"].startswith(str(len(s["bullets"])))
    flow = exhaust(full_slides()["flow"])
    assert [s["headline"] for s in flow[:3]] == ["5 steps", "4 steps", "3 steps"]


def test_notes_body_cut_stays_renderable():
    body = "**Bold intro** with `code` and a [link](https://a.example/x). " * 12
    slide = {"type": "notes", "headline": "H", "body": body, "caption": "c"}
    for s in exhaust(slide):
        build_html([s], ROOT / "templates",
                   __import__("pipeline.stages.render", fromlist=["x"]).load_theme(
                       ROOT / "config" / "themes" / "signal.json"))


# ---- worker, fake render stage: minimum, bound, headline, multi-slide note
async def _run(db, settings, tmp_path, deck, stage, ticks=200):
    i = await _at_the_cap(db, deck)
    w = Worker(db, {Status.COMPOSED: (stage, Status.RENDERED)})
    for _ in range(ticks):
        await w.tick()
        if (await db.get_item(i)).status != Status.COMPOSED:
            break
    return await db.get_item(i)


async def test_loop_is_bounded_and_fails_as_before_at_the_floor(db, settings, tmp_path):
    deck = {"theme": "signal", "slides": [
        {"type": "hook", "headline": "x", "sub": "fine"},
        {"type": "flow", "headline": "3 steps", "steps": [{"label": "a"}, {"label": "b"}, {"label": "c"}]},
        {"type": "takeaway", "headline": "e", "sub": "ok"}]}
    calls = []

    def always_overflow(item):
        calls.append(1)
        raise Recompose(1, "too long")
    item = await _run(db, settings, tmp_path, deck, always_overflow)
    assert item.status == Status.FAILED and f"after {MAX_RECOMPOSES} rewrites" in item.last_error
    assert len(item.slides[1]["steps"]) == 3 and not (item.integrity or {}).get(TRIMMED_KEY)
    assert len(calls) == 1


async def test_bound_with_a_slide_that_never_fits(db, settings, tmp_path):
    deck = {"theme": "signal", "slides": [{"type": "point", "headline": "5 reasons", "bullets": [LONG] * 5}]}
    calls = []

    def always_overflow(item):
        calls.append(1)
        raise Recompose(0, "too long")
    item = await _run(db, settings, tmp_path, deck, always_overflow)
    assert item.status == Status.FAILED
    assert item.integrity[TRIMMED_KEY] == [1]
    assert len(calls) < 150  # bounded by what there is left to cut
    assert len(item.slides[0]["bullets"]) == 1 and item.slides[0]["headline"] == "1 reasons"


async def test_two_slides_both_noted_sorted_and_headline_renumbered(db, settings, tmp_path):
    deck = {"theme": "signal", "slides": [
        {"type": "point", "headline": "4 tips", "bullets": ["a", "b", "c", "d"]},
        {"type": "hook", "headline": "x", "sub": "fine"},
        {"type": "point", "headline": "3 tips", "bullets": ["a", "b", "c"]}]}

    def stage(item):
        for n, s in enumerate(item.slides):
            if n != 1 and len(s["bullets"]) > 2:
                raise Recompose(n, "too long")
        return {"rendered_paths": ["p"] * 3, "rendered_theme": "signal"}
    item = await _run(db, settings, tmp_path, deck, stage)
    assert item.status == Status.RENDERED
    assert item.integrity[TRIMMED_KEY] == [1, 3]
    assert [s["headline"] for s in (item.slides[0], item.slides[2])] == ["2 tips", "2 tips"]
    assert build_preview_text(item).endswith("shortened to fit: slide 1, 3")


@pytest.mark.parametrize("item_id", ["898", "932", "957"])
async def test_real_failing_decks_render_clean_and_survive_requeue_rules(db, settings, tmp_path, item_id):
    deck = DECKS[item_id]
    i = await _at_the_cap(db, deck)
    worker = _worker(db, settings, tmp_path)
    for _ in range(80):
        await worker.tick()
        if (await db.get_item(i)).status != Status.COMPOSED:
            break
    item = await db.get_item(i)
    assert item.status == Status.RENDERED and item.integrity[TRIMMED_KEY]
    assert len(item.rendered_paths) == len(deck["slides"]) and all(Path(p).exists() for p in item.rendered_paths)
    untouched = [n for n in range(len(deck["slides"])) if n + 1 not in item.integrity[TRIMMED_KEY]]
    assert all(item.slides[n] == deck["slides"][n] for n in untouched)
    # re-render only (COMPOSED) keeps the trimmed deck and the note; a fresh synthesis clears it
    await requeue(db, i, Status.COMPOSED)
    kept = await db.get_item(i)
    assert kept.integrity[TRIMMED_KEY] and kept.slides == item.slides
    await requeue(db, i, Status.SYNTHESIZED)
    fresh = await db.get_item(i)
    assert fresh.integrity is None and "shortened" not in build_preview_text(fresh)


def test_untrimmed_preview_is_byte_identical_and_note_is_one_appended_line():
    base = dict(id=1, source="dm", status=Status.RENDERED, slides=[{}], caption="c")
    plain = build_preview_text(Item(**base))
    for integrity in (None, {}, {"dropped": []}, {TRIMMED_KEY: []}):
        assert build_preview_text(Item(**base, integrity=integrity)) == plain
    noted = build_preview_text(Item(**base, integrity={TRIMMED_KEY: [2, 4]}))
    assert noted == plain + "\nshortened to fit: slide 2, 4"
