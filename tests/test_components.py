"""T429: the component slide types' pure helpers (score colour, loop geometry, step sizing)
and their templates (no browser: layout facts live in the golden/fit test)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

from pipeline import components as C
from pipeline import elements as E
from pipeline.stages.render import THEMES_DIR, build_html, load_theme
from tests import component_decks as D

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "templates"
#: One theme per CSS style: they share a template, the style decides only looks.
STYLE_THEMES = ("signal", "newsprint", "blockprint", "aurora", "sketchbook", "doodle")


# ------------------------------------------------------------------ score colour

def tone(**reading) -> str:
    return C.score_tone(reading)


@pytest.mark.parametrize("reading, want", [
    # no known `better` and no fixed word: neutral, even with a perfect number
    ({"value": 9, "max": 10}, "none"),
    ({"value": 9, "max": 10, "better": "bigger"}, "none"),
    ({"value": 9, "max": 10, "better": None}, "none"),
    ({"value": 9, "max": 10, "word": "Low"}, "none"),
    # goodness boundaries, higher is better: 0.75 and 0.50 are inclusive
    ({"better": "higher", "value": 75, "max": 100}, "good"),
    ({"better": "higher", "value": 74.9, "max": 100}, "fair"),
    ({"better": "higher", "value": 50, "max": 100}, "fair"),
    ({"better": "higher", "value": 49.9, "max": 100}, "bad"),
    ({"better": "higher", "value": 0, "max": 100}, "bad"),
    ({"better": "higher", "value": 100, "max": 100}, "good"),
    # ... and lower is better (goodness = 1 - value/max)
    ({"better": "lower", "value": 25, "max": 100}, "good"),
    ({"better": "lower", "value": 25.1, "max": 100}, "fair"),
    ({"better": "lower", "value": 50, "max": 100}, "fair"),
    ({"better": "lower", "value": 50.1, "max": 100}, "bad"),
    ({"better": "lower", "value": 0, "max": 100}, "good"),
    ({"better": "lower", "value": 100, "max": 100}, "bad"),
    # float noise must not move a boundary: 0.6 / 0.8 is 0.7499999999999999 in floats
    ({"better": "higher", "value": 0.6, "max": 0.8}, "good"),
    # a % unit always means out of 100: any other max is ignored
    ({"better": "higher", "value": 41, "unit": "%"}, "bad"),
    ({"better": "lower", "value": 2, "unit": "%"}, "good"),
    ({"better": "higher", "value": 41, "unit": "%", "max": 50}, "bad"),
    ({"better": "higher", "value": 41, "unit": "%", "max": 5}, "bad"),
    ({"better": "higher", "value": 101, "unit": "%"}, "none"),
    ({"better": "higher", "value": -1, "unit": "%"}, "none"),
    # no natural maximum -> neutral; a value outside 0..max -> neutral
    ({"better": "lower", "value": 120, "unit": "ms"}, "none"),
    ({"better": "higher", "value": 5}, "none"),
    ({"better": "higher", "value": 11, "max": 10}, "none"),
    ({"better": "higher", "value": -0.1, "max": 10}, "none"),
    ({"better": "higher", "value": 5, "max": 0}, "none"),
    ({"better": "higher", "value": 5, "max": -10}, "none"),
    # no value -> neutral
    ({"better": "higher", "max": 10}, "none"),
    ({"better": "higher", "value": None, "max": 10}, "none"),
    # junk is not a number, and junk is never a crash
    ({"better": "higher", "value": "9", "max": 10}, "none"),
    ({"better": "higher", "value": True, "max": 10}, "none"),
    ({"better": "higher", "value": float("nan"), "max": 10}, "none"),
    ({"better": "higher", "value": 5, "max": float("inf")}, "none"),
    ({"better": "higher", "value": 10 ** 400, "max": 10}, "none"),
    ({"better": "higher", "value": 5, "max": 10 ** 400}, "none"),
    ({"better": [], "value": 5, "max": 10}, "none"),
    ({"better": {}, "value": 5, "max": 10}, "none"),
    ({"better": ["higher"], "word": ["High"]}, "none"),
])
def test_score_tone_rule(reading, want):
    assert C.score_tone(reading) == want


@pytest.mark.parametrize("word, want", [
    ("Critical", "bad"), ("Severe", "bad"), ("Poor", "bad"), ("Bad", "bad"),
    ("Fair", "fair"), ("Average", "fair"), ("Excellent", "good"), ("Good", "good"),
])
def test_fixed_words_mean_the_same_whatever_better_says(word, want):
    for better in ("higher", "lower", None, "sideways", []):
        assert tone(word=word, better=better) == want
    # ... but a word and a number that say OPPOSITE things (T430 R2) decide nothing
    opposite = tone(word=word, better="higher", value=0 if want == "good" else 100, max=100)
    assert opposite == ("none" if want in ("good", "bad") else want)


@pytest.mark.parametrize("word, level", [
    ("High", "high"), ("Medium", "middle"), ("Moderate", "middle"),
    ("Low", "low"), ("Minor", "low"), ("Minimal", "low"),
])
def test_level_words_are_read_with_better(word, level):
    higher = {"high": "good", "middle": "fair", "low": "bad"}[level]
    lower = {"high": "bad", "middle": "fair", "low": "good"}[level]
    assert tone(better="higher", word=word) == higher
    assert tone(better="lower", word=word) == lower
    assert tone(better="lower", word=word, value=100, max=100) == lower  # the word beats the number
    assert tone(word=word) == "none"  # no known `better`: nothing to read it with


def test_none_is_a_rating_only_when_lower_is_better():
    assert tone(better="lower", word="None") == "good"
    assert tone(better="higher", word="None") == "none"  # treated as no word
    assert tone(better="higher", word="None", value=90, max=100) == "good"  # ... so the number decides
    assert tone(word="None") == "none"


def test_critical_and_severe_are_red_even_when_higher_is_better():
    assert tone(better="higher", word="Critical") == "bad"
    assert tone(better="higher", word="Severe", value=100, max=100) == "none"  # the number says the opposite


def test_other_words_never_override_a_number():
    assert tone(better="lower", word="Elevated") == "none"  # no number either
    assert tone(better="lower", word="Elevated", value=2, unit="%") == "good"
    assert tone(better="higher", word="Great", value=41, unit="%") == "bad"
    assert tone(better="higher", word="  EXCELLENT ") == "good"  # known words: case and space free
    assert tone(better="lower", word=None, value=2, unit="%") == "good"


def test_score_view_wording_is_the_codes_not_the_models():
    view = C.score_view({"label": "Accuracy", "value": 41.0, "unit": "%", "better": "higher", "tone": "good"})
    assert (view["tone"], view["chip"], view["icon"]) == ("bad", "Bad", "cross")
    assert view["value"] == "41" and view["max"] == "" and view["direction"] == "Higher is better"
    assert C.score_view({"better": "lower", "value": 9.8, "max": 10})["value"] == "9.8"
    assert C.score_view(None) == C.score_view({})


def test_no_verdict_is_said_when_something_is_shown_and_nothing_decides():
    assert C.score_view({"label": "x", "value": 120, "unit": "ms"})["chip"] == "No verdict"
    assert C.score_view({"label": "x", "word": "Elevated"})["chip"] == "No verdict"
    nothing = C.score_view({"label": "x"})
    assert (nothing["tone"], nothing["chip"], nothing["value"], nothing["word"]) == ("none", "Not rated", "", "")
    assert C.score_view("not a reading")["chip"] == "Not rated"


def test_odd_optional_fields_come_out_absent_never_as_an_exception():
    view = C.score_view({"label": ["x"], "value": 10 ** 400, "max": float("nan"), "unit": 5, "by": {},
                         "word": 7, "better": []})
    assert view["value"] == view["max"] == view["word"] == view["unit"] == view["by"] == view["label"] == ""
    assert view["direction"] == "" and view["tone"] == "none"


def test_the_direction_is_not_shown_when_a_fixed_word_decided_the_colour():
    for word in ("Critical", "Severe", "Poor", "Bad", "Fair", "Average", "Good", "Excellent"):
        assert C.score_view({"word": word, "better": "higher"})["direction"] == ""
    assert C.score_view({"word": "High", "better": "higher"})["direction"] == "Higher is better"  # a level word
    assert C.score_view({"value": 5, "max": 10, "better": "lower"})["direction"] == "Lower is better"
    out = body({"type": "readout", "headline": "h", "rows": [], "reading": {"label": "S", "word": "Critical", "better": "higher"}})
    assert "ro-panel bad" in out and "Higher is better" not in out


def test_every_tone_has_a_distinct_chip_word_and_icon():
    assert len({C.TONE_CHIP[t] for t in C.TONE_CHIP}) == 4
    assert len({icon for _, icon in C.TONE_CHIP.values()}) == 4


def _luminance(hex_colour: str) -> float:
    rgb = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_dark_ink_on_every_score_fill_is_at_least_4_5_to_1():
    css = (TEMPLATES / "base.html.j2").read_text()
    root = re.search(r":root\{--good:(#\w{6});--fair:(#\w{6});--bad:(#\w{6});--ink:(#\w{6})\}", css)
    assert root, "score colour variables moved: update this test with them"
    *fills, ink = root.groups()
    for fill in fills:
        assert contrast(fill, ink) >= 4.5, (fill, ink)


# ------------------------------------------------------------------ step numbers and size

@pytest.mark.parametrize("no, of, want", [
    (3, 5, (3, 5)), (0, 5, (1, 5)), (9, 5, (5, 5)), (1, 1, (1, 2)), (1, 2, (1, 2)),
    (3, 8, (3, 8)), (3, 9, (3, 8)), (3, 10 ** 9, (3, 8)), (3, 10 ** 400, (3, 8)),
    (None, None, (1, 2)), ("3", "5", (1, 2)), (True, True, (1, 2)), (2.5, [5], (1, 2)), (-4, -4, (1, 2)),
])
def test_clamp_step_is_always_a_drawable_pair(no, of, want):
    assert C.clamp_step(no, of) == want


def test_an_unbounded_step_of_cannot_make_the_renderer_draw_a_million_circles():
    out = build_html([{"type": "step", "step_no": 1, "step_of": 10 ** 9, "headline": "h", "instruction": "i"}],
                     TEMPLATES, load_theme(THEMES_DIR / "signal.json"))
    assert out.count('class="pg-d') == E.STEP_OF_MAX


def test_step_weight_counts_only_text():
    assert C.step_weight({"headline": "ab", "instruction": "cde", "path": ["x", "yy"], "cmd": "z", "tip": "w"}) == 10
    assert C.step_weight({"headline": None, "instruction": 5, "path": "abc", "cmd": [], "tip": {}}) == 0
    assert C.step_weight({"path": ["ok", None, 7]}) == 2


def test_one_text_size_for_a_whole_sequence_set_by_its_fullest_step():
    seq = D.step_sequence()
    sizes = {s["step_size"] for s in C.assign_step_sizes(seq)}
    assert len(sizes) == 1  # nothing jumps between slides
    fullest = max(C.step_weight(s) for s in seq)
    assert sizes == {C.step_size(fullest)}
    short = {"type": "step", "step_no": 1, "step_of": 5, "headline": "Hi", "instruction": "Tap."}
    mixed = C.assign_step_sizes([short, *seq])
    assert mixed[0]["step_size"] == mixed[1]["step_size"] != C.step_size(C.step_weight(short))


def test_sequences_are_told_apart_by_step_of_and_inputs_are_not_mutated():
    a = {"type": "step", "step_no": 1, "step_of": 3, "headline": "Hi", "instruction": "Tap."}
    b = {"type": "step", "step_no": 1, "step_of": 4, **{k: D.fill(60) for k in ("headline", "instruction", "cmd")}}
    out = C.assign_step_sizes([a, b, {"type": "hook", "headline": "x"}])
    assert out[0]["step_size"] == "big" and out[1]["step_size"] == ""
    assert "step_size" not in a and "step_size" not in out[2]


@pytest.mark.parametrize("weight, size", [(0, "big"), (70, "big"), (71, "mid"), (140, "mid"), (141, "")])
def test_step_size_boundaries(weight, size):
    assert C.step_size(weight) == size


# ------------------------------------------------------------------ loop geometry

@pytest.mark.parametrize("n", range(C.LOOP_MIN, C.LOOP_MAX + 1))
def test_polygon_is_regular_clockwise_from_the_top(n):
    g = C.loop_polygon(n)
    cs = g["corners"]
    assert [c["i"] for c in cs] == list(range(1, n + 1))
    assert cs[0]["x"] == pytest.approx(g["cx"], abs=0.1) and cs[0]["y"] < g["cy"]  # step 1 on top
    for c in cs:  # all on one circle round the centre
        assert math.hypot(c["x"] - g["cx"], c["y"] - g["cy"]) == pytest.approx(C.LOOP_RADIUS[n], abs=0.2)
    angles = [math.atan2(c["x"] - g["cx"], g["cy"] - c["y"]) % (2 * math.pi) for c in cs]
    assert angles == sorted(angles)  # clockwise on screen: the angle from the top grows with i
    steps = [(b - a) % (2 * math.pi) for a, b in zip(angles, angles[1:] + [angles[0] + 2 * math.pi])]
    assert all(s == pytest.approx(2 * math.pi / n, abs=0.01) for s in steps)


@pytest.mark.parametrize("n", range(C.LOOP_MIN, C.LOOP_MAX + 1))
def test_every_edge_runs_to_the_next_corner_and_the_last_closes_the_loop(n):
    g = C.loop_polygon(n)
    cs, es = g["corners"], g["edges"]
    assert len(es) == n and [e["back"] for e in es] == [False] * (n - 1) + [True]
    for k, e in enumerate(es):
        a, b = cs[k], cs[(k + 1) % n]  # the last edge returns to step 1
        assert (e["x2"] - e["x1"]) * (b["x"] - a["x"]) + (e["y2"] - e["y1"]) * (b["y"] - a["y"]) > 0
        tip = [tuple(map(float, p.split(","))) for p in e["head"].split()][0]
        assert math.hypot(tip[0] - b["x"], tip[1] - b["y"]) == pytest.approx(g["nr"] + C.LOOP_ARROW_GAP, abs=0.3)
        assert math.hypot(e["x1"] - a["x"], e["y1"] - a["y"]) == pytest.approx(g["nr"] + C.LOOP_ARROW_GAP, abs=0.3)


@pytest.mark.parametrize("n", range(C.LOOP_MIN, C.LOOP_MAX + 1))
def test_everything_fits_inside_the_canvas_and_a_name_box_has_all_the_room_there_is(n):
    g = C.loop_polygon(n)
    w, h = g["w"], g["h"]
    for c in g["corners"]:
        assert g["nr"] <= c["x"] <= w - g["nr"] and g["nr"] <= c["y"] <= h - g["nr"]
        box = c["box"]
        left, width = box["left"] * w / 100, box["width"] * w / 100
        assert left >= 0 and (c["anchor"] == "end" or left + width == pytest.approx(w, abs=0.5))
        assert 0 <= box["top"] and box["top"] * h / 100 + C.LOOP_LABEL_H <= h + 0.5
        if c["anchor"] == "start":  # a name beside a corner starts outside its circle and runs to the edge
            assert left == pytest.approx(c["x"] + g["nr"] + C.LOOP_SIDE_GAP, abs=0.5)
            assert box["align"] == "left"
        if c["anchor"] == "end":  # ... or ends outside it and runs back to the left edge
            assert left == 0 and left + width == pytest.approx(c["x"] - g["nr"] - C.LOOP_SIDE_GAP, abs=0.5)
            assert box["align"] == "right"
        if c["anchor"] == "middle":
            assert (left, width) == (0, w) and box["align"] == "center"
    mid = g["center"]  # the centre label stays inside the ring of circles
    assert mid["left"] * w / 100 == pytest.approx(g["cx"] - C.LOOP_CENTER_W / 2, abs=0.5)
    assert C.LOOP_CENTER_W < 2 * (C.LOOP_RADIUS[n] - g["nr"])


@pytest.mark.parametrize("n", [0, 3, 4, 9, 12])
def test_polygon_refuses_counts_it_does_not_draw(n):
    with pytest.raises(ValueError):
        C.loop_polygon(n)


def test_name_sides_follow_the_corner_positions():
    assert [c["anchor"] for c in C.loop_polygon(8)["corners"]] == [
        "middle", "start", "start", "start", "middle", "end", "end", "end"]
    assert [c["anchor"] for c in C.loop_polygon(5)["corners"]] == ["middle", "start", "start", "end", "end"]


def test_loop_counts_come_from_the_limits_table_not_a_second_copy():
    assert (C.LOOP_MIN, C.LOOP_MAX) == (E.CYCLE_BOXES_MAX + 1, E.CYCLE_POLYGON_MAX)
    assert [C.is_polygon(n) for n in range(3, 9)] == [False, False, True, True, True, True]
    assert set(C.LOOP_RADIUS) == set(range(C.LOOP_MIN, C.LOOP_MAX + 1))


# ------------------------------------------------------------------ the limits table

def test_component_types_are_not_composer_presets():
    # PRESETS derives the composer's SLIDE_TYPE_FIELDS: adding these there is T430's call
    assert not set(E.COMPONENT_TYPES) & set(E.PRESETS)


def test_every_component_has_a_template_and_a_kicker_in_every_theme():
    for kind in E.COMPONENT_TYPES:
        assert (TEMPLATES / "slides" / f"{kind}.html.j2").exists(), kind
    for path in THEMES_DIR.glob("*.json"):
        theme = json.loads(path.read_text())
        for kind in E.COMPONENT_TYPES:
            assert kind in theme["kickers"], (path.name, kind)
            assert theme["kickers"][kind] == "" or len(theme["kickers"][kind]) <= 24
    assert load_theme(THEMES_DIR / "signal.json")["kickers"]["readout"] == "THE SCORE"


def test_cycle_caps_by_band_and_the_label_caps():
    assert [E.cycle_caps(n) for n in range(3, 9)] == [(20, 50)] * 2 + [(12, 36)] * 2 + [(12, 24)] * 2
    with pytest.raises(ValueError):
        E.cycle_caps(9)
    assert E.COMPONENT_LIMITS["cycle"]["center?"] == 8
    assert E.COMPONENT_LIMITS["roadmap"]["lanes"].item["label"] == 12
    assert E.FLOW_REPEAT_LIMITS["steps"].min == E.CYCLE_POLYGON_MAX + 1


def test_decks_honour_the_table():
    """The fixtures the layout is tested with really are at the table's caps."""
    assert len(D.max_slide("timeline")["events"]) == 5 and len(D.min_slide("timeline")["events"]) == 3
    top = D.max_slide("qa")["pairs"][0]
    assert (len(top["q"]), len(top["a"])) == (60, 110)
    step = D.max_slide("step")
    assert (len(step["instruction"]), len(step["cmd"]), len(step["tip"])) == (80, 60, 50)
    assert len(step["path"]) == 3 and all(len(p) == 14 for p in step["path"])
    assert "tip" not in D.min_slide("step") and "path" not in D.min_slide("step")
    few = D.max_slide("mythbust", few=True)
    assert len(few["pairs"]) == 2 and len(few["pairs"][0]["fact"]) == 70
    for n in range(3, 9):
        nodes = D.cycle_slide(n, high=True)["nodes"]
        name_cap, detail_cap = E.cycle_caps(n)
        assert name_cap - 1 <= len(nodes[0]["name"]) <= name_cap and len(nodes[0]["detail"]) == detail_cap
        assert nodes[0]["name"].startswith(D.WIDE_WORDS[0])  # wide words: B1/B2 would be caught


# ------------------------------------------------------------------ templates (no browser)

def html(slide: dict, theme: str = "signal") -> str:
    return build_html([slide], TEMPLATES, load_theme(THEMES_DIR / f"{theme}.json"))


def body(slide: dict, theme: str = "signal") -> str:
    """The slide's own markup: after the theme CSS, which has class names in it too."""
    return html(slide, theme).split('<div class="slide', 1)[1]


def slides_for(kind: str) -> list[dict]:
    if kind == "cycle":
        return [D.cycle_slide(n, high=h) for n in range(3, 9) for h in (False, True)]
    return [D.min_slide(kind), D.max_slide(kind), D.max_slide(kind, few=True)]


@pytest.mark.parametrize("theme", STYLE_THEMES)
@pytest.mark.parametrize("kind", E.COMPONENT_TYPES)
def test_every_component_renders_at_both_ends_in_every_style(kind, theme):
    for slide in slides_for(kind):
        assert 'class="cx' in body(slide, theme)


#: Every kind of wrong a model can send for a field.
ODD_VALUES = [None, [], {}, "", 0, 10 ** 400, ["x"], {"a": 1}, float("nan"), True]


def _optional_paths(fields: dict, prefix=()):
    for name, spec in fields.items():
        if name.endswith("?"):
            yield prefix + (name[:-1],)
        if isinstance(spec, dict):
            yield from _optional_paths(spec, prefix + (name.rstrip("?"),))
        elif isinstance(spec, E.Items) and isinstance(spec.item, dict):
            yield from _optional_paths(spec.item, prefix + (name.rstrip("?"), 0))


def _set(slide, path, value):
    node = slide
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value


@pytest.mark.parametrize("kind", E.COMPONENT_TYPES)
def test_null_or_odd_optional_fields_draw_as_absent_never_crash(kind):
    paths = list(_optional_paths(E.COMPONENT_LIMITS[kind]))
    base = D.max_slide(kind) if kind != "cycle" else D.cycle_slide(6, high=True)
    for path in paths:
        for value in ODD_VALUES:
            slide = json.loads(json.dumps(base))
            try:
                _set(slide, path, value)
            except (KeyError, IndexError, TypeError):
                continue
            body(slide)  # must not raise


@pytest.mark.parametrize("value", [None, [], {}, 10 ** 400, ["x", None, 3], "abc", True, float("nan")])
def test_odd_step_fields_do_not_crash_the_step_slide(value):
    for field in ("tip", "cmd", "path", "prev", "next", "step_no", "step_of", "instruction", "headline"):
        slide = {**D.max_slide("step"), field: value}
        out = body(slide)
        assert out.count('class="pg-d') in range(E.STEP_OF_MIN, E.STEP_OF_MAX + 1)


@pytest.mark.parametrize("kind", E.COMPONENT_TYPES)
def test_model_text_is_escaped_everywhere(kind):
    evil = '<img src=x onerror=alert(1)>&"'
    slide = D.max_slide(kind) if kind != "cycle" else D.cycle_slide(6, high=True)

    def taint(v):
        if isinstance(v, str):
            return evil
        if isinstance(v, list):
            return [taint(i) for i in v]
        if isinstance(v, dict):
            return {k: (val if k in ("type", "key", "better") or isinstance(val, (int, float)) else taint(val))
                    for k, val in v.items()}
        return v

    out = body(taint(slide))
    assert "<img" not in out and "onerror=alert(1)>" not in out
    assert "&lt;img src=x" in out


def test_cycle_labels_over_the_svg_are_escaped():
    slide = D.cycle_slide(6, high=False)
    slide["nodes"][0]["name"] = "<b>x</b>"
    slide["center"] = "</div><script>1</script>"
    out = body(slide)
    assert "<b>x</b>" not in out and "<script>" not in out and "&lt;b&gt;x" in out


def test_loop_names_are_html_so_the_overflow_guard_can_see_them():
    out = body(D.cycle_slide(8, high=True))
    assert out.count('class="lp-lab lp-name"') == 8 and "<text" not in out.split('class="lp-lab')[0].split("</svg>")[-1]
    assert out.count('class="lp-no"') == 8  # only the numbers inside the circles stay SVG text


def test_absent_optional_fields_draw_nothing():
    plain = body(D.min_slide("readout"))
    assert "ro-tag" not in plain and "ro-note" not in plain and "No rating given" in plain
    cycle = D.cycle_slide(6, high=False)
    cycle["center"] = None
    for node in cycle["nodes"]:
        node.pop("detail")
    out = body(cycle)
    assert "lp-mid" not in out and "lp-key" not in out
    howto = body(D.min_slide("howto"))
    assert "ht-need" not in howto and "ht-done" not in howto and "<code>" not in howto
    assert "pk-tag" not in body(D.min_slide("picks"))
    step = body(D.min_slide("step"))
    assert "stp-tip" not in step and "stp-path" not in step and "stp-cmd" not in step
    assert 'class="stp-prev"></div>' in step and 'class="stp-next"></div>' in step  # empty slots stay


def test_step_slots_and_text_size_are_identical_in_every_slide_of_a_sequence():
    seq = D.step_sequence()
    out = build_html(seq, TEMPLATES, load_theme(THEMES_DIR / "signal.json"))
    cards = re.findall(r'class="stp-card ?(\w*)"', out)
    assert len(cards) == 5 and len(set(cards)) == 1  # one size for the whole sequence
    for chunk in out.split('class="slide ')[1:]:
        assert chunk.count('class="pg-d') == 5  # five circles every time, nothing added or dropped
        assert chunk.index("stp-prog") < chunk.index("stp-prev") < chunk.index("stp-card") < chunk.index("stp-next")
        assert chunk.index("stp-main") < chunk.index("stp-tip") if "stp-tip" in chunk else True


def test_step_text_gets_larger_when_the_whole_sequence_is_short():
    short = {"type": "step", "step_no": 1, "step_of": 3, "headline": "Open it", "instruction": "Tap it."}
    assert 'class="stp-card big"' in body(short)
    assert 'class="stp-card "' in body(D.max_slide("step"))  # everything at its cap: the base size


def test_the_step_card_text_clips_so_the_guard_sees_it_and_centres_without_spilling():
    css = (TEMPLATES / "base.html.j2").read_text()
    main = re.search(r"\.stp-main\{([^}]*)\}", css).group(1)
    assert "overflow:hidden" in main and "justify-content" not in main  # auto margins centre; none spill up
    assert ".stp-main>:first-child{margin-top:auto}" in css


def test_a_full_step_of_wide_words_renders():
    assert 'class="stp-card "' in body(D.step_wide())


def test_progress_is_a_straight_line_of_circles_always():
    out = body(D.max_slide("step"))
    assert out.count('class="pg-d') == E.STEP_OF_MAX and '<svg class="pp' not in out
    assert out.count("pg-l") == E.STEP_OF_MAX - 1


def test_readout_colour_comes_from_the_reading_not_the_model():
    slide = D.min_slide("readout")
    slide["reading"] = {"label": "Accuracy", "value": 41, "unit": "%", "better": "higher"}
    slide["tone"] = "good"  # a model trying to choose its own colour
    out = body(slide)
    assert 'class="ro-panel bad"' in out and "Bad" in out


def test_readout_word_only_and_no_rating_wording():
    out = body({"type": "readout", "headline": "h", "rows": [{"k": "a", "v": "b"}],
                "reading": {"label": "Severity", "word": "Medium", "better": "lower"}})
    assert "ro-panel fair" in out and "Medium" in out and "No rating given" not in out
    odd = body({"type": "readout", "headline": "h", "rows": [], "reading": {"label": "Speed", "value": 120, "unit": "ms"}})
    assert "ro-panel none" in odd and "No verdict" in odd and "Not rated" not in odd
    assert "No rating given" in body({"type": "readout", "headline": "h", "rows": [], "reading": {"label": "S"}})


def test_cycle_draws_boxes_for_3_and_4_a_polygon_for_5_to_8():
    for n in (3, 4):
        out = body(D.cycle_slide(n, high=False))
        assert "cy-node" in out and 'class="lp"' not in out and out.count('class="no"') == n
    for n in range(5, 9):
        out = body(D.cycle_slide(n, high=False))
        assert 'class="lp"' in out and "cy-node" not in out and out.count("lp-c") == n
        assert out.count('class="lp-e') == n and out.count("lp-head") == n


def test_flow_repeat_line_only_when_asked_labels_only_and_plain_flow_is_untouched():
    steps = [{"label": f"Step {i}", "detail": f"Detail {i}"} for i in range(1, 10)]
    looped = body({"type": "flow", "headline": "h", "steps": steps, "repeat": True})
    plain = body({"type": "flow", "headline": "h", "steps": steps})
    assert "Then repeat from step 1" in looped and "flow long" in looped
    assert "Detail 1" not in looped and "Step 1" in looped  # labels only: a detail is unreadable that small
    assert "Then repeat from step 1" not in plain and 'class="flow"' in plain and 'class="cx' not in plain
    assert "Detail 1" in plain  # a plain flow keeps its details


def test_stairs_indent_is_the_same_distance_for_every_count():
    for n in (3, 4, 5):
        slide = D.min_slide("stairs")
        slide["stages"] = (slide["stages"] * 2)[:n]
        last = re.findall(r"margin-left:(\d+)px", body(slide))[-1]
        assert int(last) == (n - 1) * (240 // n)


def test_roadmap_lane_keys_style_the_lane():
    out = body(D.max_slide("roadmap"))
    for key in E.ROADMAP_KEYS:
        assert f'rm-lane {key}"' in out
