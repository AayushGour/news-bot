"""T430: a model-written component slide is made to fit COMPONENT_LIMITS, or becomes plain text."""

from __future__ import annotations

import logging

import pytest

from pipeline.component_clean import (
    NUMBER_MAX,
    clean_component,
    loop_slide,
    plain_slide,
    repair_step_sequences,
)
from pipeline.elements import COMPONENT_LIMITS, TEXT_SLACK_BY_TYPE, cycle_caps


def _step(no=1, of=3, **extra):
    return {"type": "step", "headline": "Open it", "step_no": no, "step_of": of,
            "instruction": "Tap the gear.", **extra}


def _readout(**reading):
    return {"type": "readout", "headline": "Score",
            "reading": {"label": "Quality", **reading}, "rows": [{"k": "On", "v": "Test set"}]}


# ------------------------------------------------------------------ step numbers


@pytest.mark.parametrize("no, of, want", [
    ("2", "5", (2, 5)), (2.0, 5.0, (2, 5)), (1, 2, (1, 2)), (8, 8, (8, 8)), (" 3 ", 4, (3, 4)),
])
def test_step_numbers_are_whole_numbers_whatever_their_spelling(no, of, want):
    out = clean_component("step", _step(no, of))
    assert (out["step_no"], out["step_of"]) == want
    assert type(out["step_no"]) is int and type(out["step_of"]) is int


@pytest.mark.parametrize("no, of", [
    (7, 5),          # step 7 of 5
    (1, 1), (1, 9),  # a sequence of 2..8
    (0, 3), (-1, 3),
    (1.5, 3), ("two", 3), (None, 3), (True, 3), ([1], 3), (1, None), (1, "x"),
])
def test_a_step_that_cannot_be_numbered_is_no_step(no, of):
    assert clean_component("step", _step(no, of)) is None


def test_a_step_with_a_path_a_command_and_a_tip_loses_the_tip_and_says_so(caplog):
    caplog.set_level(logging.WARNING)
    out = clean_component("step", _step(path=["Settings"], cmd="ls -la", tip="Be careful."))
    assert "tip" not in out and out["path"] == ["Settings"] and out["cmd"] == "ls -la"
    assert "tip dropped" in caplog.text and "Be careful." in caplog.text


@pytest.mark.parametrize("keep", [("path", "cmd"), ("path", "tip"), ("cmd", "tip")])
def test_two_of_path_command_tip_are_kept(keep):
    extra = {"path": ["A"], "cmd": "ls", "tip": "t"}
    out = clean_component("step", _step(**{k: extra[k] for k in keep}))
    assert all(k in out for k in keep)


def test_null_and_blank_optional_fields_are_dropped_and_a_model_tone_is_ignored():
    out = clean_component("step", _step(path=None, tip="  ", prev=None, next="", cmd=None, tone="red"))
    assert set(out) == {"type", "headline", "step_no", "step_of", "instruction"}


def test_text_caps_come_from_the_table_and_the_cut_is_marked():
    cap, slack = COMPONENT_LIMITS["step"]["instruction"], TEXT_SLACK_BY_TYPE["step"]
    out = clean_component("step", _step(instruction="word " * 60, next="x" * 150))
    assert len(out["instruction"]) <= int(cap * slack)  # text may run a little over its cap
    assert out["instruction"].endswith("…") and len(out["next"]) == int(COMPONENT_LIMITS["step"]["next?"] * slack)
    assert len(clean_component("step", {**_step(), "headline": "h" * 99})["headline"]) <= 28


def test_a_command_over_its_cap_is_dropped_never_cut(caplog):
    caplog.set_level(logging.WARNING)
    out = clean_component("step", _step(cmd="git commit -m " + "x" * 80))
    assert "cmd" not in out and "never cut" in caplog.text


# ------------------------------------------------------------------ lists


@pytest.mark.parametrize("pairs", [None, 7, "text", {"myth": "m", "fact": "f"}, [], [{"myth": "m", "fact": "f"}],
                                   [None, 3, "x"]])
def test_a_list_that_is_not_enough_objects_makes_the_slide_plain(pairs):
    assert clean_component("mythbust", {"type": "mythbust", "headline": "M", "pairs": pairs}) is None


def test_items_missing_required_text_are_dropped_and_the_count_is_judged_after():
    pairs = [{"myth": "a", "fact": "b"}, {"myth": "c", "fact": None}, {"myth": "d", "fact": "e"}, "junk"]
    out = clean_component("mythbust", {"type": "mythbust", "headline": "M", "pairs": pairs})
    assert out["pairs"] == [{"myth": "a", "fact": "b"}, {"myth": "d", "fact": "e"}]
    one_left = pairs[:2]  # only one whole pair
    assert clean_component("mythbust", {"type": "mythbust", "headline": "M", "pairs": one_left}) is None


def test_a_null_text_is_never_printed_as_the_word_none():
    rows = [{"k": "a", "v": None}, {"k": "b", "v": "ok"}]
    out = clean_component("readout", {**_readout(value=1), "rows": rows})
    assert out["rows"] == [{"k": "b", "v": "ok"}]
    assert "None" not in str(out)


def test_a_list_over_its_maximum_keeps_the_first_and_logs(caplog):
    caplog.set_level(logging.WARNING)
    events = [{"when": str(2000 + i), "what": "x"} for i in range(8)]
    out = clean_component("timeline", {"type": "timeline", "headline": "T", "events": events})
    assert len(out["events"]) == 5 and "kept the first 5" in caplog.text


# ------------------------------------------------------------------ readings


@pytest.mark.parametrize("sent, value, unit", [
    (41, 41, None), ("41", 41, None), ("41%", 41, "%"), (" 41.5 ", 41.5, None), ("1,200", 1200, None),
    (41.0, 41, None),
])
def test_a_reading_is_a_number(sent, value, unit):
    reading = clean_component("readout", _readout(value=sent))["reading"]
    assert reading["value"] == value and type(reading["value"]) in (int, float)
    assert reading.get("unit") == unit


def test_a_given_unit_beats_the_percent_sign():
    assert clean_component("readout", _readout(value="41%", unit="pts"))["reading"]["unit"] == "pts"


@pytest.mark.parametrize("bad", ["lots", "", None, True, [1], {"a": 1}, float("nan"), float("inf"),
                                 10 ** 400, 1e300, NUMBER_MAX * 10, "1e300"])
def test_an_absurd_or_unreadable_value_is_absent_not_printed(bad):
    reading = clean_component("readout", _readout(value=bad, max=bad))["reading"]
    assert "value" not in reading and "max" not in reading


def test_the_largest_allowed_reading_survives():
    assert clean_component("readout", _readout(value=NUMBER_MAX))["reading"]["value"] == NUMBER_MAX


def test_better_is_lower_cased_and_anything_else_is_dropped():
    assert clean_component("readout", _readout(better=" Lower "))["reading"]["better"] == "lower"
    assert "better" not in clean_component("readout", _readout(better="best"))["reading"]
    assert "better" not in clean_component("readout", _readout(better=3))["reading"]


def test_blank_unit_and_word_are_trimmed_or_dropped_and_tone_is_ignored():
    reading = clean_component("readout", {**_readout(unit=" % ", word="  ", by=" Epoch ", tone="green"),
                                          "tone": "green"})
    assert reading["reading"] == {"label": "Quality", "unit": "%", "by": "Epoch"}
    assert "tone" not in reading


def test_a_reading_without_a_label_is_no_reading():
    out = {"type": "readout", "headline": "S", "reading": {"value": 4}, "rows": [{"k": "a", "v": "b"}]}
    assert clean_component("readout", out) is None


# ------------------------------------------------------------------ roadmap


def _lane(key, *items, label="Lane"):
    return {"key": key, "label": label, "items": list(items)}


def test_roadmap_keys_are_now_next_later_in_that_order():
    raw = {"type": "roadmap", "headline": "R",
           "lanes": [_lane("LATER", "c"), _lane(" now ", "a"), _lane("soon", "z"), _lane(3, "q")]}
    out = clean_component("roadmap", raw)
    assert [lane["key"] for lane in out["lanes"]] == ["now", "later"]


def test_a_lane_with_no_label_is_named_after_its_key_and_the_label_is_capped():
    raw = {"type": "roadmap", "headline": "R", "lanes": [
        {"key": "now", "items": ["a"]}, _lane("next", "b", label="a very long lane label")]}
    lanes = clean_component("roadmap", raw)["lanes"]
    assert lanes[0]["label"] == "Now"
    assert len(lanes[1]["label"]) <= 12


def test_two_lanes_with_one_key_merge_while_they_fit_and_the_rest_is_logged(caplog):
    caplog.set_level(logging.WARNING)
    raw = {"type": "roadmap", "headline": "R", "lanes": [_lane("now", "a"), _lane("now", "b", "c"), _lane("next", "d")]}
    lanes = clean_component("roadmap", raw)["lanes"]
    assert [lane["key"] for lane in lanes] == ["now", "next"] and lanes[0]["items"] == ["a", "b"]
    assert "did not fit" in caplog.text


def test_one_real_lane_is_not_a_roadmap():
    raw = {"type": "roadmap", "headline": "R", "lanes": [_lane("now", "a"), _lane("bogus", "b")]}
    assert clean_component("roadmap", raw) is None


# ------------------------------------------------------------------ loops


def _nodes(count, detail=True):
    return [{"name": f"Stage {i}", **({"detail": "what happens"} if detail else {})} for i in range(count)]


@pytest.mark.parametrize("count, kind", [(3, "cycle"), (8, "cycle"), (9, "flow"), (12, "flow")])
def test_a_loop_is_a_cycle_to_eight_steps_and_a_repeating_flow_to_twelve(count, kind):
    out = loop_slide({"type": "cycle", "headline": "Loop", "nodes": _nodes(count)})
    assert out["type"] == kind
    assert out.get("repeat") is (True if kind == "flow" else None)


@pytest.mark.parametrize("count", [0, 1, 2])
def test_fewer_than_three_steps_is_no_loop(count):
    assert loop_slide({"type": "cycle", "headline": "Loop", "nodes": _nodes(count)}) is None


@pytest.mark.parametrize("count", [3, 4, 5, 6, 7, 8])
def test_a_cycle_node_is_cut_to_the_caps_of_its_own_size(count):
    name_cap, detail_cap = cycle_caps(count)
    raw = [{"name": "n" * 40, "detail": "d" * 90} for _ in range(count)]
    for node in loop_slide({"type": "cycle", "headline": "L", "nodes": raw})["nodes"]:
        assert len(node["name"]) == name_cap and len(node["detail"]) == detail_cap


def test_a_repeating_flow_draws_labels_only_and_says_what_it_cannot_show(caplog):
    caplog.set_level(logging.WARNING)
    out = loop_slide({"type": "flow", "repeat": True, "headline": "L",
                      "steps": [{"label": "L" * 40, "detail": "x"} for _ in range(10)]})
    assert all(set(s) == {"label"} and len(s["label"]) <= 26 for s in out["steps"])
    assert "10 detail(s) not shown" in caplog.text


def test_a_flow_with_repeat_and_few_steps_is_a_cycle():
    raw = {"type": "flow", "repeat": True, "headline": "L",
           "steps": [{"label": f"s{i}", "detail": "d"} for i in range(4)]}
    assert loop_slide(raw)["type"] == "cycle"


def test_cycle_centre_is_capped_and_optional():
    raw = {"type": "cycle", "headline": "L", "nodes": _nodes(4), "center": "Repeat forever"}
    assert len(loop_slide(raw)["nodes"]) == 4 and len(loop_slide(raw)["center"]) <= 8
    assert "center" not in loop_slide({**raw, "center": None})


# ------------------------------------------------------------------ the plain fallback


def test_a_plain_slide_keeps_every_fact_of_a_slide_that_could_not_be_drawn():
    raw = {"type": "mythbust", "headline": "H", "pairs": [{"myth": "Cats hate water", "fact": "Many swim"}],
           "tone": "red"}
    assert plain_slide(raw)["bullets"] == ["Myth: Cats hate water. Fact: Many swim"]


def test_a_plain_slide_skips_drawing_instructions_and_nulls():
    assert plain_slide({"type": "step", "headline": "H", "step_no": 2, "step_of": 3, "instruction": "Tap",
                        "tip": None, "path": ["A", "B"], "prev": "x"})["bullets"] == ["Tap", "Path: A > B"]


# ------------------------------------------------------------------ step sequences


def _seq(*numbers, of=None):
    return [_step(n, of or max(numbers)) | {"headline": f"S{n}"} for n in numbers]


def _numbers(slides):
    return [(s["step_no"], s["step_of"]) for s in slides]


def test_a_complete_sequence_is_left_alone():
    slides = _seq(1, 2, 3)
    assert _numbers(repair_step_sequences(slides)) == [(1, 3), (2, 3), (3, 3)]


def test_a_missing_step_renumbers_the_rest_in_order(caplog):
    caplog.set_level(logging.INFO)
    slides = _seq(1, 2, 4, 5, of=5)  # step 3 is gone
    assert _numbers(repair_step_sequences(slides)) == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert "renumbered" in caplog.text


def test_a_wrong_total_or_a_repeated_number_is_made_consistent():
    assert _numbers(repair_step_sequences(_seq(1, 2, 3, of=5))) == [(1, 3), (2, 3), (3, 3)]
    twice = _seq(1, 2, 2, of=3)  # two "2"s: both are kept, in order
    assert _numbers(repair_step_sequences(twice)) == [(1, 3), (2, 3), (3, 3)]
    backwards = _seq(3, 2, 1)  # an operator moved them: numbered by where they now are
    assert _numbers(repair_step_sequences(backwards)) == [(1, 3), (2, 3), (3, 3)]


def test_a_lone_step_is_no_sequence_and_keeps_its_facts_as_a_point():
    slides = [_step(2, 3, path=["Settings"], cmd="ls") | {"headline": "Only"}]
    out = repair_step_sequences(slides)
    assert out[0]["type"] == "point" and out[0]["headline"] == "Only"
    assert out[0]["bullets"] == ["Tap the gear.", "Path: Settings", "ls"]
    assert "step_no" not in out[0]


def test_two_sequences_of_one_size_are_told_apart_by_their_restart():
    slides = _seq(1, 2, 3) + _seq(1, 2, 3)
    assert _numbers(repair_step_sequences(slides)) == [(1, 3), (2, 3), (3, 3)] * 2


def test_steps_apart_in_the_deck_stay_one_sequence_and_other_slides_are_untouched():
    mid = {"type": "point", "headline": "P", "bullets": ["x"]}
    slides = [*_seq(1, 2, of=3)[:1], mid, *_seq(3, of=3)]
    out = repair_step_sequences(slides)
    assert out[1] is mid and [s.get("step_no") for s in out] == [1, None, 2]
