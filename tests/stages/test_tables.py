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


def test_lists_at_the_cap_are_kept_and_over_it_continue_on_the_next_slide():
    cap = MAX_BODY_ITEMS[("lists", "left")]
    at = _one(_lists([f"l{i}" for i in range(cap)], ["x", "y"]))
    assert at["type"] == "lists" and len(at["left"]) == cap
    first, rest = normalise_slides([_lists([f"l{i}" for i in range(cap + 1)], ["x", "y"])])
    assert first["type"] == "lists" and first["left"] == [f"l{i}" for i in range(cap)]
    assert rest["bullets"] == [f"Hit: l{cap}"]


def test_an_over_cap_lists_in_a_full_deck_becomes_one_point_with_every_item():
    from pipeline.deck_shape import MAX_SLIDES
    cap = MAX_BODY_ITEMS[("lists", "left")]
    fillers = [{"type": "point", "headline": f"S{i}", "bullets": ["x"]} for i in range(MAX_SLIDES - 1)]
    over = normalise_slides(fillers + [_lists([f"l{i}" for i in range(cap + 1)], ["x", "y"])])[-1]
    assert over["type"] == "point"
    assert over["bullets"] == ["Hit: " + "; ".join(f"l{i}" for i in range(cap + 1)), "Safe: x; y"]


def test_a_lists_side_under_the_floor_becomes_a_point():
    out = _one(_lists(["a", "b", "c"], ["x"]))
    assert out["type"] == "point"
    assert out["bullets"] == ["Hit: a; b; c", "Safe: x"]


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


def test_a_real_fact_that_looks_like_a_label_is_never_dropped_as_a_header():
    rows = [["Developer", "Google"], ["Parameters", "70B"], ["Released", "2024"]]
    assert _one(_facts(rows, left_title="Model", right_title="Size"))["rows"] == rows
    rows = [["Status", "Patched"], ["CVE-2026-1", "9.9"], ["CVE-2026-2", "7.5"]]
    assert _one(_facts(rows, left_title="Item", right_title="Value"))["rows"] == rows
    rows = [["License", "Apache"], ["Stars", "12k"]]
    out = _one(_facts(rows, left_title="Item", right_title="Value"))
    assert out["type"] == "facts" and out["rows"] == rows


def test_a_table_whose_rows_all_look_like_labels_is_data_not_a_header():
    rows = [["Owner", "Google"], ["Founder", "Larry"], ["Status", "Active"]]
    assert _one(_facts(rows, left_title="Fact", right_title="Value"))["rows"] == rows


def test_the_header_row_is_never_a_bullet_when_the_table_falls_back_to_a_point():
    out = _one(_facts([["Package", "Fixed in"], ["openssl", "3.0.2"]],
                      left_title="Package", right_title="Fixed in"))
    assert out["type"] == "point" and out["bullets"] == ["openssl: 3.0.2"]


def test_a_matrix_with_too_many_columns_falls_back_to_a_point_not_nothing():
    cols = ["", "A", "B", "C", "D"]
    out = _one(_matrix([[f"c{i}", "1", "2", "3", "4"] for i in range(3)], columns=cols))
    assert out["type"] == "point"
    assert out["bullets"][0] == "c0: A 1; B 2; C 3; D 4"


def test_matrix_cells_that_are_none_or_objects_read_as_text_or_blank():
    rows = [["x", None, "b"], ["y", {"k": 1}, "b"], ["z", "c", "d"], ["w", "e", "f"]]
    out = _one(_matrix(rows))
    assert out["rows"] == [["y", "1", "b"], ["z", "c", "d"], ["w", "e", "f"]]
    assert "None" not in str(out)


def test_a_matrix_without_columns_keeps_every_cell_in_its_point():
    slide = _matrix([["a", "1", "2", "3"], ["b", "4", "5", "6"]])
    del slide["columns"]
    out = _one(slide)
    assert out["type"] == "point" and out["bullets"] == ["a: 1 vs 2 vs 3", "b: 4 vs 5 vs 6"]


def test_a_ragged_matrix_keeps_its_text_as_a_point():
    rows = [["a", "1", "2"], ["b", "3"], ["c", "4", "5", "6"]]  # only one row fits the header
    out = _one(_matrix(rows))
    assert out["type"] == "point"
    assert out["bullets"] == ["a: 2011 1; 2026 2", "b: 3", "c: 4 vs 5 vs 6"]


def test_matrix_rows_that_are_not_lists_are_recovered_as_text():
    out = _one(_matrix(["Speed: fast vs slow", {"k": "Cost", "v": "low"}, ["Size", "S", "L"]]))
    assert out["type"] == "point"
    assert out["bullets"] == ["Speed: fast vs slow", "Cost: low", "Size: 2011 S; 2026 L"]


def test_a_matrix_with_nothing_recoverable_is_dropped():
    assert normalise_slides([_matrix([None, "", [" ", ""]])]) == []


def test_a_runaway_matrix_cell_is_clipped_but_a_slight_overrun_is_left_alone():
    from pipeline.stages.compose import MATRIX_CELL_MAX_CHARS

    slight = "word " * 8  # over the prompt's 30, under the backstop
    runaway = "word " * 60
    out = _one(_matrix([["a", slight.strip(), "x"], ["b", runaway, "x"], ["c", "y", "x"]]))
    assert out["rows"][0][1] == slight.strip()
    assert len(out["rows"][1][1]) <= MATRIX_CELL_MAX_CHARS and out["rows"][1][1].endswith("…")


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


# ----------------------------------------------------------- T409: no "None", no silent loss


def test_a_none_list_item_is_dropped_not_rendered_as_none():
    out = _one(_lists(["a", None, "b"], ["c", "d"]))
    assert out["left"] == ["a", "b"]


def test_a_none_compare_cell_makes_the_row_incomplete_not_the_word_none():
    rows = [["1", None]] + [[f"old {i}", f"new {i}"] for i in range(4)]
    out = _one({"type": "compare", "headline": "H", "left_title": "A", "right_title": "B", "rows": rows})
    assert out["type"] == "compare" and ["1", "None"] not in out["rows"] and len(out["rows"]) == 4


def test_a_facts_row_missing_a_side_is_dropped():
    out = _one(_facts([[None, "1"], ["a", "2"], ["b", "3"]], left_title="K", right_title="V"))
    assert out["rows"] == [["a", "2"], ["b", "3"]]


def test_a_thin_facts_table_with_a_blank_label_keeps_the_value_as_a_bullet():
    out = _one(_facts([[None, "1"], ["a", "2"]], left_title="K", right_title="V"))
    assert out["type"] == "point" and out["bullets"] == ["1", "a: 2"]


def test_dropped_malformed_matrix_rows_are_logged(caplog):
    rows = [["p", "1", "2"], ["q", "3", "4"], ["r", "5", "6"], ["bad", "1"]]
    with caplog.at_level("INFO"):
        out = _one(_matrix(rows))
    assert out["rows"] == rows[:3]
    assert "dropped 1 malformed row" in caplog.text


def test_lists_prompt_says_split_and_never_drop():
    collapsed = " ".join(SYSTEM.split())
    assert 'Split across two "lists" slides; never drop an item.' in collapsed


def test_a_string_lists_side_counts_as_one_item_for_headline_counts():
    # The headline's 11 matches the string's character count, not its one item:
    # counting characters would "correct" a headline that was never about them.
    slide = _lists("PB-100 only", ["p", "q"], headline="11 models affected")
    assert _one(slide)["headline"] == "11 models affected"


def test_an_overlong_point_continues_on_a_second_slide_keeping_every_bullet():
    bullets = [f"PB-{i}" for i in range(6)]
    out = normalise_slides([{"type": "point", "headline": "Six models pulled", "bullets": bullets}])
    assert [s["headline"] for s in out] == ["Six models pulled", "Six models pulled (cont.)"]
    assert sum((s["bullets"] for s in out), []) == bullets


def test_an_overlong_lists_side_continues_without_losing_an_item():
    left = [f"PB-{i}" for i in range(6)]
    out = normalise_slides([_lists(left, ["PB-700", "PB-800"])])
    assert out[0]["type"] == "lists" and out[0]["left"] == left[:5]
    assert "PB-5" in " ".join(out[1]["bullets"])


def test_no_split_when_the_deck_would_pass_the_carousel_maximum():
    from pipeline.deck_shape import MAX_SLIDES
    fillers = [{"type": "point", "headline": f"S{i}", "bullets": ["x"]} for i in range(MAX_SLIDES - 1)]
    long = {"type": "point", "headline": "Long", "bullets": [f"b{i}" for i in range(6)]}
    out = normalise_slides(fillers + [long])
    assert len(out) == MAX_SLIDES and out[-1]["headline"] == "Long"
