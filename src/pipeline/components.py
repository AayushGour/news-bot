"""Pure drawing helpers for the component slide types (T429).

A leaf module (imports only the leaf ``elements``). Jinja has no trigonometry and the
score colour must never be the model's call, so both live here as plain functions the
renderer hands to the templates as globals (``stages.render.build_html``).

* ``score_view`` -- the colour and wording of a ``readout`` slide's reading.
* ``loop_polygon`` -- the corners, arrows and label boxes of a ``cycle`` of 5 to 8 steps.
* ``clamp_step`` / ``assign_step_sizes`` -- a ``step`` slide's safe numbers, and one text size
  for a whole sequence.

Model output is untrusted: every optional field here may be null, the wrong type or absurd
(a 400-digit integer), and must come out as absent or neutral, never as an exception.
"""

from __future__ import annotations

import math
import re

from .elements import CYCLE_BOXES_MAX, CYCLE_POLYGON_MAX, STEP_OF_MAX, STEP_OF_MIN

# ---------------------------------------------------------------- readout score colour

BETTER_HIGHER = "higher"
BETTER_LOWER = "lower"
PERCENT = "%"
#: The unit of a figure that is a CHANGE ("fell 80%"), not a level: it is never judged good or bad.
CHANGE_UNIT = "% change"
PERCENT_MAX = 100

TONE_GOOD, TONE_FAIR, TONE_BAD, TONE_NONE = "good", "fair", "bad", "none"
#: goodness (0..1) at or above which a reading is good / fair; below the second it is bad.
GOOD_AT = 0.75
FAIR_AT = 0.50
#: Goodness is rounded before it is compared, so 0.6 of 0.8 is the 0.75 it should be.
GOODNESS_DIGITS = 9

#: Words whose meaning does not depend on which way is better.
FIXED_WORDS = {
    "critical": TONE_BAD, "severe": TONE_BAD, "poor": TONE_BAD, "bad": TONE_BAD,
    "fair": TONE_FAIR, "average": TONE_FAIR,
    "excellent": TONE_GOOD, "good": TONE_GOOD,
}
LEVEL_LOW, LEVEL_MIDDLE, LEVEL_HIGH = 0, 1, 2
#: A level word is read with ``better``: "High" is good when higher is better, bad when lower is.
LEVEL_WORDS = {
    "high": LEVEL_HIGH, "medium": LEVEL_MIDDLE, "moderate": LEVEL_MIDDLE,
    "low": LEVEL_LOW, "minor": LEVEL_LOW, "minimal": LEVEL_LOW, "none": LEVEL_LOW,
}
#: "None" is a rating (no risk) only where lower is better; elsewhere it is no word at all.
LOWER_ONLY_WORD = "none"
#: Level -> tone when higher is better; the order flips when lower is better.
_HIGHER_BETTER_TONES = (TONE_BAD, TONE_FAIR, TONE_GOOD)

#: tone -> (the chip's word, its icon). Colour is never the only signal: the word and the
#: icon's shape carry the verdict too.
TONE_CHIP = {
    TONE_GOOD: ("Good", "check"),
    TONE_FAIR: ("Fair", "bang"),
    TONE_BAD: ("Bad", "cross"),
    TONE_NONE: ("Not rated", "minus"),
}
#: A word or a value is on screen but nothing decides a colour: say so, do not say "not rated".
NO_VERDICT_CHIP = "No verdict"
DIRECTION_TEXT = {BETTER_HIGHER: "Higher is better", BETTER_LOWER: "Lower is better"}


def _number(value: object) -> float | None:
    """``value`` when it is a finite number (never a bool), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)  # a 400-digit integer overflows here
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


#: Which way is better is a fact about the MEASURE, so its name decides: "a low accuracy is bad,
#: a low character loss is good". Editorial, and deliberately narrow: only a plain name decides
#: (see ``measure_direction``); anything else is unknown, and a wrong colour is worse than none.
HIGHER_BETTER = frozenset({
    "accuracy", "precision", "uptime", "coverage", "satisfaction", "f1", "pass", "success",
})
LOWER_BETTER = frozenset({
    "loss", "error", "errors", "failure", "failures", "latency", "delay", "downtime", "vulnerability",
    "vulnerabilities", "hallucination", "hallucinations", "cost", "price", "cvss", "severity", "risk",
})
#: A trailing word that only says how the measure is expressed.
_UNIT_WORDS = frozenset({"rate", "score", "level", "percentage", "percent", "ratio"})
#: The only words allowed before the measure: neutral nouns. Anything else ("loss OF accuracy",
#: "ATTACK success", "ZERO downtime", "FEWER errors", "product recall") makes the name unknown.
_ALLOWED = frozenset({
    "character", "word", "test", "model", "overall", "average", "median", "top", "known", "response",
    "scan", "sign-in", "benchmark", "task", "token", "question", "answer", "mean", "final", "user",
})
#: "success" alone means a measure only as "success", "task success" or "test success".
_SUCCESS_BEFORE = frozenset({"task", "test"})
#: The only names that hold two measure words: "error detection accuracy" is about accuracy,
#: "accuracy loss" about loss.
_COMPOUNDS = frozenset({("error", "detection", "accuracy"), ("accuracy", "loss")})
_WORDS = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def measure_direction(label: object) -> str | None:
    """"higher" or "lower" from a measure's name, or None when it is not a plain one.

    Trailing rate/score/level are dropped; the LAST word must be a known measure and every
    other word one of the neutral nouns in ``_ALLOWED`` (digits and "top-1" too). Read the name
    whole, before any clipping. A wrong colour is worse than none."""
    if not isinstance(label, str):
        return None
    words = _WORDS.findall(label.lower())
    while words and words[-1] in _UNIT_WORDS:
        words.pop()
    if not words or words[-1] not in HIGHER_BETTER | LOWER_BETTER:
        return None
    others = words[:-1]
    for compound in _COMPOUNDS:  # the one place two measure words may meet
        if tuple(words[-len(compound):]) == compound:
            others = words[:-len(compound)]
    if any(w not in _ALLOWED and not re.fullmatch(r"\d+|top-\d+", w) for w in others):
        return None
    if words[-1] == "success" and (len(others) > 1 or set(others) - _SUCCESS_BEFORE):
        return None
    return BETTER_HIGHER if words[-1] in HIGHER_BETTER else BETTER_LOWER


def _better(reading: dict) -> str | None:
    """The direction a number is judged by: the reading's ``better`` (compose sets it from the
    measure's name, or keeps the model's when the source states it)."""
    better = reading.get("better")
    return better if isinstance(better, str) and better in DIRECTION_TEXT else None


def _word(reading: dict) -> str:
    word = reading.get("word")
    return word.strip().lower() if isinstance(word, str) else ""


def score_tone(reading: dict) -> str:
    """The traffic-light tone of a reading. In order:

    1. a fixed word decides, whatever ``better`` says: Critical/Severe/Poor/Bad are bad,
       Fair/Average fair, Excellent/Good good.
    2. High/Medium/Moderate/Low/Minor/Minimal (and None, only when lower is better) are read
       with ``better``; with no known ``better`` they decide nothing.
    3. any other word decides nothing and never overrides a number; the number is used.
    4. the number needs a known ``better`` and a value; unit "%" always means out of 100
       (any other ``max`` is ignored); otherwise a ``max`` is needed, and a value outside
       0..max is neutral.
    5. goodness = value/max (1 - value/max when lower is better): >= 0.75 good, >= 0.50 fair,
       else bad.
    """
    word, better = _word(reading), _better(reading)
    by_number = _number_tone(reading, better)
    if word in FIXED_WORDS:
        # a word and a number that say opposite things decide nothing
        return TONE_NONE if {FIXED_WORDS[word], by_number} == {TONE_GOOD, TONE_BAD} else FIXED_WORDS[word]
    if word in LEVEL_WORDS and better and (word != LOWER_ONLY_WORD or better == BETTER_LOWER):
        level = LEVEL_WORDS[word]
        return _HIGHER_BETTER_TONES[level if better == BETTER_HIGHER else LEVEL_HIGH - level]
    return by_number


def _number_tone(reading: dict, better: str | None) -> str:
    value = _number(reading.get("value"))
    if better is None or value is None:
        return TONE_NONE
    top = float(PERCENT_MAX) if reading.get("unit") == PERCENT else _number(reading.get("max"))
    if top is None or top <= 0 or not 0 <= value <= top:
        return TONE_NONE
    share = value / top
    goodness = round(share if better == BETTER_HIGHER else 1 - share, GOODNESS_DIGITS)
    if goodness >= GOOD_AT:
        return TONE_GOOD
    return TONE_FAIR if goodness >= FAIR_AT else TONE_BAD


def number_text(value: float) -> str:
    """41.0 -> "41", 9.8 -> "9.8": a whole number carries no trailing ".0"."""
    return str(int(value)) if float(value).is_integer() else str(value)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def score_view(reading: object) -> dict:
    """Everything the ``readout`` template draws from a reading, all worked out here.

    Keys: ``tone``, ``chip`` (word), ``icon``, ``direction`` (text or ""), ``value`` and
    ``max`` (text or ""), ``word`` ("" when absent), ``label``, ``unit``, ``by``. A reading
    that is missing or not an object is the empty one: neutral, nothing to show. A ``word``
    that is not text, or a ``better`` that is not one of the two, is absent.
    """
    r = reading if isinstance(reading, dict) else {}
    tone = score_tone(r)
    value, top = _number(r.get("value")), _number(r.get("max"))
    word = _text(r.get("word"))
    chip, icon = TONE_CHIP[tone]
    if tone == TONE_NONE and (word or value is not None):
        chip = NO_VERDICT_CHIP
    return {
        "tone": tone,
        "chip": chip,
        "icon": icon,
        # "Critical, Bad, Higher is better" says nothing: a fixed word decided the colour, so the
        # direction (which only matters to a number or a level word) is not shown
        "direction": "" if _word(r) in FIXED_WORDS else DIRECTION_TEXT.get(_better(r), ""),
        "value": number_text(value) if value is not None else "",
        "max": number_text(top) if top is not None else "",
        "word": word,
        "label": _text(r.get("label")),
        "unit": _text(r.get("unit")),
        "by": _text(r.get("by")),
    }


# ---------------------------------------------------------------- step

#: Characters (headline + instruction + path + cmd + tip) up to which a NOW card is nearly
#: empty and gets the largest text, and up to which it gets the middle size.
STEP_BIG_AT = 70
STEP_MID_AT = 140


def _int(value: object, default: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def clamp_step(step_no: object, step_of: object) -> tuple[int, int]:
    """``(step_no, step_of)`` made safe to draw: ``step_of`` within the allowed 2-8 (an
    unbounded one would draw that many circles), ``step_no`` within 1..step_of."""
    total = min(max(_int(step_of, STEP_OF_MIN), STEP_OF_MIN), STEP_OF_MAX)
    return min(max(_int(step_no, 1), 1), total), total


def step_weight(slide: dict) -> int:
    """How much text a step's NOW card holds, in characters; odd values count as absent."""
    path = slide.get("path")
    chips = "".join(p for p in path if isinstance(p, str)) if isinstance(path, list) else ""
    return sum(
        len(_text(slide.get(k))) for k in ("headline", "instruction", "cmd", "tip")
    ) + len(chips)


def step_size(weight: int) -> str:
    """The card's text-size class for ``weight``: "big", "mid" or "" (base)."""
    return "big" if weight <= STEP_BIG_AT else ("mid" if weight <= STEP_MID_AT else "")


def assign_step_sizes(slides: list[dict]) -> list[dict]:
    """Give every ``step`` slide the text size of the fullest step in its sequence (the steps
    sharing one ``step_of``), so the type never jumps size between slides of a sequence.
    Returns the slides, the steps copied with ``step_size`` and clamped numbers set."""
    out, fullest = [], {}
    for slide in slides:
        if slide.get("type") == "step":
            slide = dict(slide)
            slide["step_no"], slide["step_of"] = clamp_step(slide.get("step_no"), slide.get("step_of"))
            fullest[slide["step_of"]] = max(fullest.get(slide["step_of"], 0), step_weight(slide))
        out.append(slide)
    for slide in out:
        if slide.get("type") == "step":
            slide["step_size"] = step_size(fullest[slide["step_of"]])
    return out


# ---------------------------------------------------------------- cycle polygon

LOOP_MIN, LOOP_MAX = CYCLE_BOXES_MAX + 1, CYCLE_POLYGON_MAX


def is_polygon(count: int) -> bool:
    """3-4 steps are boxes; 5-8 are a polygon."""
    return count >= LOOP_MIN


#: The canvas is the slide's content width; each count has its own circumradius and node
#: size, tuned so the names beside the corners and the key below all fit.
LOOP_WIDTH = 904
LOOP_RADIUS = {5: 160, 6: 150, 7: 155, 8: 160}
LOOP_NODE_R = {5: 34, 6: 34, 7: 30, 8: 30}
#: Room above the top corner for its name, below the bottom corner for its name, and the
#: margin under a corner that has no name below it.
LOOP_NAME_ABOVE = 58
LOOP_SIDE_GAP = 12
LOOP_ARROW_GAP = 7
LOOP_ARROW_LEN = 20
LOOP_ARROW_HALF_WIDTH = 11
#: A corner this close to the vertical axis is "on top" or "at the bottom" (its name
#: centred above or below); the others put the name to their left or right.
LOOP_AXIS_EPS = 1
#: Names are HTML boxes laid over the SVG, not SVG text: Chromium leaves SVG text out of
#: scrollWidth, so the overflow guard cannot see a cut name. Each box spans exactly the room
#: it has (to the slide edge), clips, and so trips the guard when a name is too wide.
LOOP_LABEL_H = 44
LOOP_LABEL_OFFSET = 26  # a top/bottom name's centre, from its corner's edge
LOOP_CENTER_W = 200


def _pct(value: float, whole: float) -> float:
    return round(100 * value / whole, 2)


def loop_polygon(count: int) -> dict:
    """The corners and arrows of ``count`` steps on a regular polygon, step 1 on top,
    running clockwise, the last arrow looping back to step 1.

    Returns ``{w, h, cx, cy, nr, corners, edges, center}``. A corner is ``{i, x, y, lx,
    anchor, box}``: its centre, where its name is anchored (``anchor`` start/end/middle) and
    the name's box ``{left, top, width, align}`` in percent of the canvas. An edge is
    ``{x1, y1, x2, y2, head, back}``: the shaft, the arrowhead's three points, and whether
    it is the closing edge. ``center`` is the box for the label in the middle.
    """
    if count not in LOOP_RADIUS:
        raise ValueError(f"a loop polygon has {LOOP_MIN} to {LOOP_MAX} steps, not {count}")
    radius, nr, cx = LOOP_RADIUS[count], LOOP_NODE_R[count], LOOP_WIDTH / 2
    offsets = [
        (radius * math.cos(a), radius * math.sin(a))
        for a in (math.radians(-90 + i * 360 / count) for i in range(count))
    ]
    has_bottom = any(abs(dx) < LOOP_AXIS_EPS and dy > 0 for dx, dy in offsets)
    cy = nr + LOOP_NAME_ABOVE + radius
    height = cy + max(dy for _, dy in offsets) + (
        nr + LOOP_NAME_ABOVE if has_bottom else nr + LOOP_SIDE_GAP
    )
    corners = []
    for i, (dx, dy) in enumerate(offsets, 1):
        x, y = cx + dx, cy + dy
        if abs(dx) < LOOP_AXIS_EPS:
            lx, mid_y = x, y + (-1 if dy < 0 else 1) * (nr + LOOP_LABEL_OFFSET)
            anchor, left, width, align = "middle", 0, LOOP_WIDTH, "center"
        elif dx > 0:
            lx, mid_y = x + nr + LOOP_SIDE_GAP, y
            anchor, left, width, align = "start", lx, LOOP_WIDTH - lx, "left"
        else:
            lx, mid_y = x - nr - LOOP_SIDE_GAP, y
            anchor, left, width, align = "end", 0, lx, "right"
        corners.append({
            "i": i, "x": round(x, 1), "y": round(y, 1), "lx": round(lx, 1), "anchor": anchor,
            "box": {"left": left, "width": width, "align": align,
                    "top": mid_y - LOOP_LABEL_H / 2},
        })
    edges = []
    for k, a in enumerate(corners):
        b = corners[(k + 1) % count]
        ux, uy = b["x"] - a["x"], b["y"] - a["y"]
        length = math.hypot(ux, uy)
        ux, uy = ux / length, uy / length
        gap = nr + LOOP_ARROW_GAP
        tip_x, tip_y = b["x"] - ux * gap, b["y"] - uy * gap
        base_x, base_y = tip_x - ux * LOOP_ARROW_LEN, tip_y - uy * LOOP_ARROW_LEN
        nx, ny = -uy * LOOP_ARROW_HALF_WIDTH, ux * LOOP_ARROW_HALF_WIDTH
        edges.append({
            "x1": round(a["x"] + ux * gap, 1), "y1": round(a["y"] + uy * gap, 1),
            "x2": round(base_x, 1), "y2": round(base_y, 1),
            "head": f"{tip_x:.1f},{tip_y:.1f} {base_x + nx:.1f},{base_y + ny:.1f} "
                    f"{base_x - nx:.1f},{base_y - ny:.1f}",
            "back": k == count - 1,
        })
    for c in corners:  # canvas units -> percent, now that the height is known
        box = c["box"]
        c["box"] = {"left": _pct(box["left"], LOOP_WIDTH), "width": _pct(box["width"], LOOP_WIDTH),
                    "top": _pct(box["top"], height), "align": box["align"]}
    center = {"left": _pct(cx - LOOP_CENTER_W / 2, LOOP_WIDTH), "width": _pct(LOOP_CENTER_W, LOOP_WIDTH),
              "top": _pct(cy - LOOP_LABEL_H / 2, height), "align": "center"}
    return {"w": LOOP_WIDTH, "h": round(height), "cx": cx, "cy": cy, "nr": nr,
            "corners": corners, "edges": edges, "center": center}
