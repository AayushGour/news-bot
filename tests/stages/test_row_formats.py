"""Rows a free model writes in another format than the schema's [label, value].

Eighteen table and step slides were dropped whole in six days on the live bot.
"""

import logging
import time

import pytest

from pipeline.stages.compose import normalise_slides

ROWS = [("Price", "Free"), ("Works on", "Docs: all plans"), ("Since", "2026")]
SHAPES = {
    "list": lambda a, b: [a, b],
    "object": lambda a, b: {"label": a, "value": b},
    "swapped object": lambda a, b: {"value": b, "label": a},
    "object with more": lambda a, b: {"id": 1, "label": a, "value": b},
    "wrapped object": lambda a, b: [{"label": a, "value": b}],
    "wrapped list": lambda a, b: [[a, b]],
    "colon": lambda a, b: f"{a}: {b}",
    "wrapped text": lambda a, b: [f"{a}: {b}"],
    "pipe": lambda a, b: f"| {a} | {b} |",
    "dash": lambda a, b: f"{a} — {b}",
}


@pytest.mark.parametrize("shape", SHAPES)
def test_a_table_survives_the_row_format(shape):
    deck = [{"type": "hook", "headline": "H", "sub": "S"},
            {"type": "facts", "headline": "F", "left_title": "Detail", "right_title": "Value",
             "rows": [SHAPES[shape](a, b) for a, b in ROWS]}]
    assert normalise_slides(deck, [])[1]["rows"] == [list(r) for r in ROWS]


def _compare(rows):
    deck = [{"type": "compare", "headline": "C", "left_title": "GPT", "right_title": "Claude",
             "rows": rows}]
    return next((x.get("rows") for x in normalise_slides(deck, [])), None)


@pytest.mark.parametrize("row, want", [
    (lambda i: [f"${i}", f"${i + 5}"], lambda i: [f"${i}", f"${i + 5}"]),
    (lambda i: {"right": f"${i + 5}", "left": f"${i}"}, lambda i: [f"${i}", f"${i + 5}"]),
    (lambda i: {"label": f"P{i}", "left": f"${i}", "right": f"${i + 5}"},
     lambda i: [f"P{i}: ${i}", f"P{i}: ${i + 5}"]),
])
def test_a_comparison_never_swaps_or_loses_a_side(row, want):
    assert _compare([row(i) for i in range(1, 5)]) == [want(i) for i in range(1, 5)]


@pytest.mark.parametrize("row", [
    "Price: $5 vs $6", "Price | $5 | $6", ["Price: $5"], {"label": "Price", "value": "$5"},
    {"claude": "$6", "gpt": "$5"}, {"left": "$5"}])
def test_a_comparison_row_whose_sides_are_unclear_is_not_guessed(row):
    assert not _compare([row] * 4)


@pytest.mark.parametrize("shape", ["object", "colon", "list"])
def test_a_flow_survives_the_step_format(shape):
    make = (lambda a, b: {"label": a, "detail": b}) if shape == "object" else SHAPES[shape]
    deck = [{"type": "flow", "headline": "F", "steps": [make(a, b) for a, b in ROWS]}]
    assert normalise_slides(deck, [])[0]["steps"] == [{"label": a, "detail": b} for a, b in ROWS]


def test_a_flow_written_as_text_keeps_every_step():
    steps = ["Open Settings", "Tap Privacy: Security", "Turn it on", "Restart: hold the button"]
    out = normalise_slides([{"type": "flow", "headline": "F", "steps": steps}], [])[0]["steps"]
    assert [x["label"] for x in out] == ["Open Settings", "Tap Privacy", "Turn it on", "Restart"]
    assert [x["detail"] for x in out] == ["", "Security", "", "hold the button"]


def test_a_zero_is_a_value_and_a_step_may_call_its_detail_value():
    deck = [{"type": "facts", "headline": "F", "rows": [
                {"label": "Price", "value": 0}, {"label": "Users", "value": 5}]},
            {"type": "flow", "headline": "G", "steps": [
                {"label": f"S{i}", "value": f"does {i}"} for i in range(3)]}]
    facts, flow = normalise_slides(deck, [])[:2]
    assert facts["rows"] == [["Price", "0"], ["Users", "5"]]
    assert [x["detail"] for x in flow["steps"]] == ["does 0", "does 1", "does 2"]


def test_a_very_long_row_is_read_in_time():
    start = time.perf_counter()
    for text in (" " * 40_000 + "x", "a | " * 10_000, "- " * 20_000, "\t" * 40_000):
        normalise_slides([{"type": "facts", "headline": "F", "rows": [text] * 5}], [])
    assert time.perf_counter() - start < 2


@pytest.mark.parametrize("junk", [None, 5, [], {}, "just words", [None], {"label": "only"}, [[]]])
def test_what_is_no_row_is_still_dropped_and_shown_in_the_log(junk, caplog):
    deck = [{"type": "facts", "headline": "F", "rows": [junk, junk]}]
    with caplog.at_level(logging.WARNING, "pipeline.stages.compose"):
        out = normalise_slides(deck, [])
    assert not any(s.get("rows") for s in out)
    assert "nothing usable in" in caplog.text


def test_a_time_or_a_link_is_not_split_into_two_cells():
    deck = [{"type": "facts", "headline": "F", "rows": [
        ["Starts", "09:30"], "Starts at 09:30", "https://a.example/x", ["Ends", "10:30"]]}]
    assert normalise_slides(deck, [])[0]["rows"] == [["Starts", "09:30"], ["Ends", "10:30"]]
