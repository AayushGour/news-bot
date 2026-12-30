"""T429: the component slide types' pure helpers (score colour, loop geometry) and templates."""

from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

from pipeline import components as C
from pipeline import elements as E
from pipeline.stages.render import THEMES_DIR, available_themes, build_html, load_theme
from tests import component_decks as D

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "templates"


# ------------------------------------------------------------------ score colour

def tone(**reading) -> str:
    return C.score_tone(reading)


@pytest.mark.parametrize("reading, want", [
    # 1. better missing / unknown -> neutral, even with a word and a perfect number
    ({"value": 9, "max": 10}, "none"),
    ({"value": 9, "max": 10, "word": "Low"}, "none"),
    ({"value": 9, "max": 10, "better": "bigger"}, "none"),
    ({"value": 9, "max": 10, "better": None}, "none"),
    # 5. goodness boundaries, higher is better: 0.75 and 0.50 are inclusive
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
    # 4. a % unit implies a max of 100
    ({"better": "higher", "value": 41, "unit": "%"}, "bad"),
    ({"better": "lower", "value": 2, "unit": "%"}, "good"),
    ({"better": "higher", "value": 101, "unit": "%"}, "none"),
    ({"better": "higher", "value": -1, "unit": "%"}, "none"),
    # 4. no natural maximum -> neutral; a value outside 0..max -> neutral
    ({"better": "lower", "value": 120, "unit": "ms"}, "none"),
    ({"better": "higher", "value": 5}, "none"),
    ({"better": "higher", "value": 11, "max": 10}, "none"),
    ({"better": "higher", "value": -0.1, "max": 10}, "none"),
    ({"better": "higher", "value": 5, "max": 0}, "none"),
    ({"better": "higher", "value": 5, "max": -10}, "none"),
    # 3. no value -> neutral
    ({"better": "higher", "max": 10}, "none"),
    ({"better": "higher", "value": None, "max": 10}, "none"),
    # junk is not a number
    ({"better": "higher", "value": "9", "max": 10}, "none"),
    ({"better": "higher", "value": True, "max": 10}, "none"),
    ({"better": "higher", "value": float("nan"), "max": 10}, "none"),
    ({"better": "higher", "value": 5, "max": float("inf")}, "none"),
])
def test_score_tone_rule(reading, want):
    assert C.score_tone(reading) == want


@pytest.mark.parametrize("word, level", [
    ("Critical", "high"), ("Severe", "high"), ("High", "high"),
    ("Medium", "middle"), ("Moderate", "middle"),
    ("Low", "low"), ("Minor", "low"), ("None", "low"), ("Minimal", "low"),
])
def test_known_word_decides_and_is_read_with_better(word, level):
    higher = {"high": "good", "middle": "fair", "low": "bad"}[level]
    lower = {"high": "bad", "middle": "fair", "low": "good"}[level]
    assert tone(better="higher", word=word) == higher
    assert tone(better="lower", word=word) == lower
    # the word beats a number that says the opposite
    assert tone(better="lower", word=word, value=100, max=100) == lower


def test_word_is_case_and_space_insensitive_and_unknown_word_falls_through():
    assert tone(better="lower", word="  CRITICAL ") == "bad"
    assert tone(better="lower", word="Elevated") == "none"  # unknown, no value
    assert tone(better="lower", word="Elevated", value=2, unit="%") == "good"  # the number decides
    assert tone(better="lower", word=None, value=2, unit="%") == "good"


def test_score_view_wording_is_the_codes_not_the_models():
    view = C.score_view({"label": "Accuracy", "value": 41.0, "unit": "%", "better": "higher", "tone": "good"})
    assert (view["tone"], view["chip"], view["icon"]) == ("bad", "Bad", "cross")
    assert view["value"] == "41" and view["max"] == "" and view["direction"] == "Higher is better"
    assert C.score_view({"better": "lower", "value": 9.8, "max": 10})["value"] == "9.8"
    assert C.score_view(None) == C.score_view({})
    empty = C.score_view("not a reading")
    assert (empty["tone"], empty["chip"], empty["value"], empty["direction"]) == ("none", "Not rated", "", "")


def test_every_tone_has_a_distinct_chip_word_and_icon():
    assert {C.TONE_CHIP[t] for t in (C.TONE_GOOD, C.TONE_FAIR, C.TONE_BAD, C.TONE_NONE)}.__len__() == 4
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


# ------------------------------------------------------------------ loop geometry

@pytest.mark.parametrize("n", range(C.LOOP_MIN, C.LOOP_MAX + 1))
def test_polygon_is_regular_clockwise_from_the_top(n):
    g = C.loop_polygon(n)
    cs = g["corners"]
    assert [c["i"] for c in cs] == list(range(1, n + 1))
    # step 1 is straight above the centre
    assert cs[0]["x"] == pytest.approx(g["cx"], abs=0.1) and cs[0]["y"] < g["cy"]
    radius = C.LOOP_RADIUS[n]
    for c in cs:  # all on one circle round the centre
        assert math.hypot(c["x"] - g["cx"], c["y"] - g["cy"]) == pytest.approx(radius, abs=0.2)
    # clockwise on screen (y grows downward): the angle from the top increases with i
    angles = [math.atan2(c["x"] - g["cx"], g["cy"] - c["y"]) % (2 * math.pi) for c in cs]
    assert angles == sorted(angles)
    steps = [(b - a) % (2 * math.pi) for a, b in zip(angles, angles[1:] + [angles[0] + 2 * math.pi])]
    assert all(s == pytest.approx(2 * math.pi / n, abs=0.01) for s in steps)


@pytest.mark.parametrize("n", range(C.LOOP_MIN, C.LOOP_MAX + 1))
def test_every_edge_runs_to_the_next_corner_and_the_last_closes_the_loop(n):
    g = C.loop_polygon(n)
    cs, es = g["corners"], g["edges"]
    assert len(es) == n and [e["back"] for e in es] == [False] * (n - 1) + [True]
    for k, e in enumerate(es):
        a, b = cs[k], cs[(k + 1) % n]  # the last edge returns to step 1
        sx, sy = b["x"] - a["x"], b["y"] - a["y"]
        # the shaft points along the side, clear of both circles; the head's tip sits just short of b
        assert (e["x2"] - e["x1"]) * sx + (e["y2"] - e["y1"]) * sy > 0
        tip = [tuple(map(float, p.split(","))) for p in e["head"].split()][0]
        assert math.hypot(tip[0] - b["x"], tip[1] - b["y"]) == pytest.approx(g["nr"] + C.LOOP_ARROW_GAP, abs=0.3)
        assert math.hypot(e["x1"] - a["x"], e["y1"] - a["y"]) == pytest.approx(g["nr"] + C.LOOP_ARROW_GAP, abs=0.3)


@pytest.mark.parametrize("n", range(C.LOOP_MIN, C.LOOP_MAX + 1))
def test_everything_fits_inside_the_canvas(n):
    g = C.loop_polygon(n)
    for c in g["corners"]:
        assert g["nr"] <= c["x"] <= g["w"] - g["nr"] and g["nr"] <= c["y"] <= g["h"] - g["nr"]
        assert 0 <= c["lx"] <= g["w"] and 0 <= c["ly"] <= g["h"]
        # a name beside a corner starts outside its circle
        if c["anchor"] == "start":
            assert c["lx"] > c["x"] + g["nr"]
        if c["anchor"] == "end":
            assert c["lx"] < c["x"] - g["nr"]


@pytest.mark.parametrize("n", [0, 3, 4, 9, 12])
def test_polygon_refuses_counts_it_does_not_draw(n):
    with pytest.raises(ValueError):
        C.loop_polygon(n)


def test_name_sides_follow_the_corner_positions():
    anchors = [c["anchor"] for c in C.loop_polygon(8)["corners"]]
    assert anchors == ["middle", "start", "start", "start", "middle", "end", "end", "end"]
    assert [c["anchor"] for c in C.loop_polygon(5)["corners"]] == ["middle", "start", "start", "end", "end"]


# ------------------------------------------------------------------ the limits table

def test_component_types_are_not_composer_presets():
    # PRESETS derives the composer's SLIDE_TYPE_FIELDS: adding these there is T430's call
    assert not set(E.COMPONENT_TYPES) & set(E.PRESETS)


def test_every_component_has_a_template_and_a_kicker_in_every_theme():
    for kind in E.COMPONENT_TYPES:
        assert (TEMPLATES / "slides" / f"{kind}.html.j2").exists(), kind
    import json
    for path in THEMES_DIR.glob("*.json"):
        theme = json.loads(path.read_text())
        for kind in E.COMPONENT_TYPES:
            assert kind in theme["kickers"], (path.name, kind)
            assert theme["kickers"][kind] == "" or len(theme["kickers"][kind]) <= 24
    assert load_theme(THEMES_DIR / "signal.json")["kickers"]["readout"] == "THE SCORE"


def test_cycle_caps_by_band():
    assert [E.cycle_caps(n) for n in range(3, 9)] == [(22, 60)] * 2 + [(12, 36)] * 2 + [(12, 24)] * 2
    with pytest.raises(ValueError):
        E.cycle_caps(9)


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
        node = D.cycle_slide(n, high=True)["nodes"][0]
        assert (len(node["name"]), len(node["detail"])) == E.cycle_caps(n)


# ------------------------------------------------------------------ templates (no browser)

def html(slide: dict, theme: str = "signal") -> str:
    return build_html([slide], TEMPLATES, load_theme(THEMES_DIR / f"{theme}.json"))


def body(slide: dict, theme: str = "signal") -> str:
    """The slide's own markup: after the theme CSS, which has class names in it too."""
    return html(slide, theme).split('<div class="slide', 1)[1]


@pytest.mark.parametrize("theme", available_themes())
@pytest.mark.parametrize("kind", E.COMPONENT_TYPES)
def test_every_component_renders_at_both_ends_in_every_theme(kind, theme):
    slides = [D.min_slide(kind), D.max_slide(kind)]
    if kind == "cycle":
        slides = [D.cycle_slide(n, high=h) for n in range(3, 9) for h in (False, True)]
    for slide in slides:
        assert 'class="cx' in body(slide, theme)


@pytest.mark.parametrize("kind", E.COMPONENT_TYPES)
def test_model_text_is_escaped_everywhere_including_inside_svg(kind):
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


def test_cycle_svg_text_is_escaped():
    slide = D.cycle_slide(6, high=False)
    slide["nodes"][0]["name"] = "<b>x</b>"
    slide["center"] = "</text><script>1</script>"
    out = body(slide)
    assert "<b>x</b>" not in out and "<script>" not in out and "&lt;b&gt;x" in out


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


def test_step_slots_are_identical_in_every_slide_of_a_sequence():
    seq = D.step_sequence()
    for s in seq:
        out = body(s)
        assert out.count('class="pg-d') == 5  # five circles every time, nothing added or dropped
        # the four slots, always present and always in this order
        assert out.index("stp-prog") < out.index("stp-prev") < out.index("stp-card") < out.index("stp-next")


def test_step_text_gets_larger_when_the_card_is_nearly_empty():
    short = body({"type": "step", "step_no": 1, "step_of": 3, "headline": "Open it", "instruction": "Tap it."})
    medium = body(D.step_sequence()[2])
    full = body(D.max_slide("step"))
    assert 'class="stp-card big"' in short and 'class="stp-card mid"' in medium
    assert 'class="stp-card "' in full  # everything at its cap: the base size


def test_progress_is_a_straight_line_of_circles_always():
    out = body(D.max_slide("step"))
    assert out.count('class="pg-d') == E.STEP_OF_MAX and "<svg class=\"pp" not in out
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
    assert "ro-panel none" in body({"type": "readout", "headline": "h", "rows": [],
                                    "reading": {"label": "Severity"}})


def test_cycle_draws_boxes_for_3_and_4_a_polygon_for_5_to_8():
    for n in (3, 4):
        out = body(D.cycle_slide(n, high=False))
        assert "cy-node" in out and 'class="lp"' not in out and out.count('class="no"') == n
    for n in range(5, 9):
        out = body(D.cycle_slide(n, high=False))
        assert 'class="lp"' in out and "cy-node" not in out and out.count("lp-c") == n
        assert out.count('class="lp-e') == n and out.count("lp-head") == n


def test_flow_repeat_line_only_when_asked_and_plain_flow_is_untouched():
    steps = [{"label": f"Step {i}"} for i in range(1, 10)]
    looped = body({"type": "flow", "headline": "h", "steps": steps, "repeat": True})
    plain = body({"type": "flow", "headline": "h", "steps": steps})
    assert "Then repeat from step 1" in looped and 'flow long' in looped
    assert "Then repeat from step 1" not in plain and 'class="flow"' in plain and 'class="cx' not in plain


def test_stairs_indent_is_the_same_distance_for_every_count():
    for n in (3, 4, 5):
        slide = D.min_slide("stairs")
        slide["stages"] = (slide["stages"] * 2)[:n]
        last = re.findall(r"margin-left:(\d+)px", body(slide))[-1]
        assert int(last) == (n - 1) * (240 // n)


def test_roadmap_lane_keys_style_the_lane_and_labels_are_the_sources():
    out = body(D.max_slide("roadmap"))
    for key in E.ROADMAP_KEYS:
        assert f'rm-lane {key}"' in out
