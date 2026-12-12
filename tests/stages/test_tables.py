"""T408: the four table templates. facts (descriptive), compare (differences),
matrix (comparative grid) and lists (two independent lists) each keep their own shape."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipeline.elements import MIN_ITEMS
from pipeline.quality import _slide_text
from pipeline.slide_trim import trim_slide
from pipeline.stages.compose import MAX_BODY_ITEMS, SYSTEM, normalise_slides
from pipeline.stages.render import DEFAULT_THEME, build_html
from pipeline.theme_store import KICKER_KEYS

ROOT = Path(__file__).resolve().parents[2]
COLS = ["", "2011", "2026"]


def _matrix(rows, columns=COLS, **extra):
    return {"type": "matrix", "headline": "H", "columns": columns, "rows": rows, **extra}


def _lists(left, right, **extra):
    return {"type": "lists", "headline": "H", "left_title": "Hit", "right_title": "Safe",
            "left": left, "right": right, **extra}


def _one(slide):
    out = normalise_slides([slide])
    assert len(out) == 1
    return out[0]


GOOD_ROWS = [["Status", "Unpatched", "Open"], ["Exploit", "Public", "Wild"], ["Fix", "None", "Pending"]]


# ------------------------------------------------------------------ matrix


def test_a_valid_matrix_is_kept_with_its_blank_criterion_head():
    out = _one(_matrix(GOOD_ROWS))
    assert out["type"] == "matrix"
    assert out["columns"] == COLS  # the blank head is not dropped, nothing shifts
    assert out["rows"] == GOOD_ROWS


def test_a_row_as_long_as_the_columns_survives_and_others_are_dropped():
    rows = GOOD_ROWS + [["Short", "only two"]]
    assert _one(_matrix(rows))["rows"] == GOOD_ROWS
    assert _one(_matrix([["Long", "a", "b", "c"]] + GOOD_ROWS))["rows"] == GOOD_ROWS


def test_a_row_with_a_blank_cell_is_dropped_not_shown_with_a_hole():
    assert _one(_matrix([["Blank", "a", " "]] + GOOD_ROWS))["rows"] == GOOD_ROWS


def test_matrix_rows_are_capped_at_the_measured_ceiling():
    cap = MAX_BODY_ITEMS[("matrix", "rows")]
    rows = [[f"c{i}", "a", "b"] for i in range(cap + 3)]
    assert len(_one(_matrix(rows))["rows"]) == cap


def test_a_four_column_matrix_keeps_four_cell_rows():
    out = _one(_matrix([["a", "1", "2", "3"]] * 3, columns=["", "A", "B", "C"]))
    assert out["type"] == "matrix" and out["rows"][0] == ["a", "1", "2", "3"]


@pytest.mark.parametrize("columns", [["", "only one"], ["", "A", ""], None])
def test_a_matrix_without_usable_subject_headers_becomes_a_point(columns):
    slide = _matrix(GOOD_ROWS)
    if columns is None:
        del slide["columns"]
    else:
        slide["columns"] = columns
    assert _one(slide)["type"] == "point"


def test_a_matrix_under_the_row_floor_becomes_a_point_that_keeps_the_content():
    floor = MIN_ITEMS[("matrix", "rows")]
    out = _one(_matrix(GOOD_ROWS[: floor - 1]))
    assert out["type"] == "point"
    assert out["bullets"][0] == "Status: 2011 Unpatched; 2026 Open"


# ------------------------------------------------------------------- lists


def test_lists_keep_independent_lengths():
    out = _one(_lists(["a", "b", "c", "d"], ["x", "y"]))
    assert out["type"] == "lists" and len(out["left"]) == 4 and len(out["right"]) == 2


def test_lists_cap_each_side():
    cap = MAX_BODY_ITEMS[("lists", "left")]
    out = _one(_lists([f"l{i}" for i in range(cap + 4)], [f"r{i}" for i in range(cap + 4)]))
    assert len(out["left"]) == len(out["right"]) == cap


def test_a_lists_side_under_the_floor_becomes_a_point():
    out = _one(_lists(["a", "b", "c"], ["x"]))
    assert out["type"] == "point"
    assert out["bullets"] == ["Hit: a", "Hit: b", "Hit: c", "Safe: x"]


def test_lists_without_a_title_become_a_point():
    out = _one(_lists(["a", "b"], ["x", "y"], right_title=""))
    assert out["type"] == "point"


def test_blank_list_items_are_dropped_before_the_floor_is_checked():
    assert _one(_lists(["a", " ", ""], ["x", "y"]))["type"] == "point"


# ----------------------------------------------------------- facts headers


def _facts(rows, **titles):
    return {"type": "facts", "headline": "H", "rows": rows, **titles}


def test_a_facts_header_row_that_repeats_the_titles_is_dropped():
    out = _one(_facts([["Package", "Fixed in"], ["openssl", "3.0.2"], ["curl", "8.1"]],
                      left_title="Package", right_title="Fixed in"))
    assert out["rows"] == [["openssl", "3.0.2"], ["curl", "8.1"]]


def test_a_lone_header_looking_first_row_is_dropped():
    out = _one(_facts([["Parameters", "Count"], ["GPT-4", "1.8T"], ["Llama", "70B"]],
                      left_title="Model", right_title="Size"))
    assert out["rows"] == [["GPT-4", "1.8T"], ["Llama", "70B"]]


def test_a_table_whose_rows_all_look_like_labels_is_data_not_a_header():
    rows = [["Owner", "Google"], ["Founder", "Larry"], ["Status", "Active"]]
    assert _one(_facts(rows, left_title="Fact", right_title="Value"))["rows"] == rows


def test_a_header_with_digits_or_a_long_cell_is_not_a_header():
    rows = [["Version", "2.0"], ["Owner", "Google"], ["GPT-4", "1.8T"]]
    assert _one(_facts(rows, left_title="A", right_title="B"))["rows"] == rows
    long = [["A Remarkably Long Heading Here", "Count"], ["GPT-4", "1.8T"], ["Llama", "70B"]]
    assert _one(_facts(long, left_title="A", right_title="B"))["rows"] == long


def test_the_header_row_is_never_a_bullet_when_the_table_falls_back_to_a_point():
    out = _one(_facts([["Package", "Fixed in"], ["openssl", "3.0.2"]],
                      left_title="Package", right_title="Fixed in"))
    assert out["type"] == "point" and out["bullets"] == ["openssl: 3.0.2"]


# ------------------------------------------------- trim, quality, kickers


def test_trim_never_drops_a_matrix_header_cell_and_stops_at_the_floor():
    cols = ["", "A", "B", "C"]  # 4 columns: above the 3-column floor, so a naive trim would drop one
    slide = _one(_matrix([[f"c{i}", "a", "b", "c"] for i in range(4)], columns=cols))
    step = trim_slide(slide)
    assert step["columns"] == cols and len(step["rows"]) == 3
    # at the row floor the only thing left to shorten is text, never the header
    assert (trim_slide(step) or step)["columns"] == cols


def test_trim_keeps_each_lists_side_at_its_floor():
    slide = _one(_lists(["a", "b", "c"], ["x", "y", "z"]))
    while (nxt := trim_slide(slide)) is not None:
        slide = nxt
    assert len(slide["left"]) == len(slide["right"]) == MIN_ITEMS[("lists", "left")]


def test_quality_text_sees_matrix_and_lists_cells():
    assert {"2011", "Unpatched"} <= set(_slide_text(_matrix(GOOD_ROWS)))
    assert {"a", "x"} <= set(_slide_text(_lists(["a"], ["x"])))


@pytest.mark.parametrize("name", sorted(p.stem for p in (ROOT / "config" / "themes").glob("*.json")))
def test_every_theme_has_a_kicker_entry_for_every_kicker_key(name):
    kickers = json.loads((ROOT / "config" / "themes" / f"{name}.json").read_text())["kickers"]
    assert set(KICKER_KEYS) <= set(kickers)


def test_the_default_theme_labels_the_new_types_rather_than_falling_back_to_the_hook():
    assert DEFAULT_THEME["kickers"]["matrix"] and DEFAULT_THEME["kickers"]["lists"]


# ------------------------------------------------------- markup + prompt


def test_compare_cells_are_emitted_in_left_right_pairs_on_one_grid():
    rows = [["l1", "r1"], ["l2", "r2"]]
    html = build_html([{"type": "compare", "headline": "H", "rows": rows,
                        "left_title": "A", "right_title": "B"}], ROOT / "templates", DEFAULT_THEME)
    assert ".vs{display:grid;grid-template-columns:1fr 1fr}" in html
    body = html[html.index('<div class="vs">'):]
    order = [body.index(t) for t in (">A<", ">B<", ">l1<", ">r1<", ">l2<", ">r2<")]
    assert order == sorted(order)


def test_matrix_and_lists_markup_has_no_row_pairing_where_none_is_meant():
    slides = normalise_slides([_matrix(GOOD_ROWS), _lists(["a", "b"], ["x", "y", "z"])])
    html = build_html(slides, ROOT / "templates", DEFAULT_THEME)
    assert html.count('class="mxc lab"') == 3 and html.count('class="mxh') == 3
    assert "<table" not in html[html.index('class="slide'):]
    assert html.count('<li>') == 0 and html.count('class="tli"') == 5


def test_the_prompt_tells_the_model_when_to_use_each_table():
    flat = " ".join(SYSTEM.split())
    for needle in ('"matrix"', '"lists"', "Picking a table", "no header row"):
        assert needle in flat
