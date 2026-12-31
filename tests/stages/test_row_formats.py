"""Rows a free model writes in another format than the schema's [label, value].

Eighteen table and step slides were dropped whole in six days on the live bot.
"""

import logging

import pytest

from pipeline.stages.compose import normalise_slides

ROWS = [("Price", "Free"), ("Works on", "Docs: all plans"), ("Since", "2026")]
SHAPES = {
    "list": lambda a, b: [a, b],
    "object": lambda a, b: {"label": a, "value": b},
    "sides": lambda a, b: {"left": a, "right": b},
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


@pytest.mark.parametrize("shape", ["object", "colon", "list"])
def test_a_flow_survives_the_step_format(shape):
    make = (lambda a, b: {"label": a, "detail": b}) if shape == "object" else SHAPES[shape]
    deck = [{"type": "flow", "headline": "F", "steps": [make(a, b) for a, b in ROWS]}]
    assert normalise_slides(deck, [])[0]["steps"] == [{"label": a, "detail": b} for a, b in ROWS]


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
