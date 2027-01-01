"""T430: the deterministic last-resort trim (worker._trim_and_rerender) knows the component types."""

from __future__ import annotations

import copy

import pytest

from pipeline.component_clean import clean_component, loop_slide
from pipeline.elements import COMPONENT_LIMITS, COMPONENT_TYPES, FLOW_REPEAT_LIMITS, MIN_ITEMS, Items
from pipeline.slide_trim import MIN_TEXT_CHARS, trim_slide
from tests.component_decks import fill, max_slide

KINDS = sorted(COMPONENT_TYPES)


def exhaust(slide):
    steps = [slide]
    while (nxt := trim_slide(steps[-1])) is not None:
        assert nxt != steps[-1] and len(steps) < 300, "each trim must change the slide, and end"
        steps.append(nxt)
    return steps


def _redraw(slide):
    return loop_slide(slide) if slide["type"] == "cycle" else clean_component(slide["type"], slide)


@pytest.mark.parametrize("kind", KINDS)
def test_every_trim_step_of_a_full_component_is_still_a_valid_component(kind):
    original = max_slide(kind)
    snapshot = copy.deepcopy(original)
    steps = exhaust(original)
    assert original == snapshot and len(steps) > 1
    for slide in steps:
        assert slide["type"] == kind
        again = _redraw(copy.deepcopy(slide))
        assert again is not None, slide
        for name, spec in COMPONENT_LIMITS[kind].items():
            if isinstance(spec, Items):
                assert len(slide.get(name.rstrip("?"), [None] * spec.min)) >= MIN_ITEMS[(kind, name.rstrip("?"))]


@pytest.mark.parametrize("kind", KINDS)
def test_trim_ends_at_the_floor_of_every_list_and_cuts_text(kind):
    last = exhaust(max_slide(kind))[-1]
    for name, spec in COMPONENT_LIMITS[kind].items():
        if isinstance(spec, Items) and not name.endswith("?"):
            # a howto never loses a step: its words are cut instead
            assert len(last[name]) == (len(max_slide(kind)[name]) if (kind, name) == ("howto", "steps") else spec.min)
    longest = max((len(t) for t in __import__("pipeline.elements", fromlist=["x"]).slide_strings(last)), default=0)
    assert longest <= max(MIN_TEXT_CHARS, 60)  # only a verbatim command (60) may stay longer


def test_a_step_keeps_its_numbers_path_and_command_however_far_it_is_trimmed():
    step = max_slide("step")
    for slide in exhaust(step):
        assert (slide["step_no"], slide["step_of"]) == (step["step_no"], step["step_of"])
        assert slide["path"] == step["path"] and slide["cmd"] == step["cmd"]
    assert any(len(s["instruction"]) < len(step["instruction"]) for s in exhaust(step))


def test_trim_drops_the_last_item_first_and_a_counting_headline_follows():
    picks = {**max_slide("picks"), "headline": "5 picks for you"}
    first = trim_slide(picks)
    assert len(first["picks"]) == 4 and first["headline"] == "4 picks for you"


def test_a_trimmed_text_is_cut_in_the_nested_field_that_is_longest():
    slide = {**max_slide("qa"), "pairs": [{"q": fill(60), "a": fill(110)}, {"q": fill(60), "a": fill(50)}]}
    out = trim_slide(slide)
    assert len(out["pairs"][0]["a"]) < 110 and out["pairs"][0]["a"].endswith("…")
    assert out["pairs"][1] == slide["pairs"][1]


def test_a_repeating_flow_is_never_trimmed_below_a_loop():
    flow = loop_slide({"type": "cycle", "headline": "L", "nodes": [{"name": f"S{i}"} for i in range(12)]})
    assert flow["type"] == "flow" and flow["repeat"]
    steps = exhaust(flow)
    assert min(len(s["steps"]) for s in steps) == FLOW_REPEAT_LIMITS["steps"].min


def test_a_roadmap_keeps_two_lanes_with_their_keys():
    last = exhaust(max_slide("roadmap"))[-1]
    assert [lane["key"] for lane in last["lanes"]] == ["now", "next"]


def test_a_howto_loses_words_before_a_prerequisite_and_never_a_step():
    howto = {**max_slide("howto"), "steps": [{"do": fill(40, i), "cmd": f"cmd {i}"} for i in range(5)]}
    first = trim_slide({**howto, "steps": [{"do": "x" * 40 + " " + "y" * 30, "cmd": "c"}] * 5})
    assert first["needs"] == howto["needs"] and first["steps"][0]["do"].endswith("…")  # words, not a need
    steps = exhaust(howto)
    assert all(len(s["steps"]) == 5 for s in steps)


def test_a_step_loses_words_not_its_command_and_path():
    step = max_slide("step")
    assert trim_slide(step)["instruction"] != step["instruction"] or trim_slide(step)["tip"] != step["tip"]
