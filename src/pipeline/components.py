"""Pure drawing helpers for the component slide types (T429).

A leaf module (imports nothing from the pipeline). Jinja has no trigonometry and the
score colour must never be the model's call, so both live here as plain functions the
renderer hands to the templates as globals (``stages.render.build_html``).

* ``score_view`` -- the colour and wording of a ``readout`` slide's reading.
* ``loop_polygon`` -- the corners and arrows of a ``cycle`` slide of 5 to 8 steps.
"""

from __future__ import annotations

import math

# ---------------------------------------------------------------- readout score colour

BETTER_HIGHER = "higher"
BETTER_LOWER = "lower"
PERCENT = "%"
PERCENT_MAX = 100

TONE_GOOD, TONE_FAIR, TONE_BAD, TONE_NONE = "good", "fair", "bad", "none"
#: goodness (0..1) at or above which a reading is good / fair; below the second it is bad.
GOOD_AT = 0.75
FAIR_AT = 0.50
#: Goodness is rounded before it is compared, so 0.6 of 0.8 is the 0.75 it should be.
GOODNESS_DIGITS = 9

LEVEL_LOW, LEVEL_MIDDLE, LEVEL_HIGH = 0, 1, 2
#: A source's own severity word, as a level. The word decides before any number does.
WORD_LEVELS = {
    "critical": LEVEL_HIGH, "severe": LEVEL_HIGH, "high": LEVEL_HIGH,
    "medium": LEVEL_MIDDLE, "moderate": LEVEL_MIDDLE,
    "low": LEVEL_LOW, "minor": LEVEL_LOW, "none": LEVEL_LOW, "minimal": LEVEL_LOW,
}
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
DIRECTION_TEXT = {BETTER_HIGHER: "Higher is better", BETTER_LOWER: "Lower is better"}


def _number(value: object) -> float | None:
    """``value`` when it is a finite number (never a bool), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def score_tone(reading: dict) -> str:
    """The traffic-light tone of a reading, in the owner's fixed order:

    1. ``better`` missing or unknown -> neutral.
    2. a known ``word`` decides (Critical/Severe/High high, Medium/Moderate middle,
       Low/Minor/None/Minimal low), read with ``better``.
    3. no value -> neutral.
    4. unit "%" implies a max of 100 when none is given; no natural maximum, or a value
       outside 0..max -> neutral.
    5. goodness = value/max (1 - value/max when lower is better): >= 0.75 good,
       >= 0.50 fair, else bad.
    """
    better = reading.get("better")
    if better not in (BETTER_HIGHER, BETTER_LOWER):
        return TONE_NONE
    word = reading.get("word")
    if isinstance(word, str) and word.strip().lower() in WORD_LEVELS:
        level = WORD_LEVELS[word.strip().lower()]
        return _HIGHER_BETTER_TONES[level if better == BETTER_HIGHER else LEVEL_HIGH - level]
    value = _number(reading.get("value"))
    if value is None:
        return TONE_NONE
    top = _number(reading.get("max"))
    if top is None and reading.get("unit") == PERCENT:
        top = PERCENT_MAX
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


def score_view(reading: object) -> dict:
    """Everything the ``readout`` template draws from a reading, all worked out here.

    Keys: ``tone``, ``chip`` (word), ``icon``, ``direction`` (text or ""), ``value`` and
    ``max`` (text or ""), ``word`` ("" when absent), ``label``, ``unit``, ``by``. A reading
    that is missing or not an object is the empty one: neutral, nothing to show.
    """
    r = reading if isinstance(reading, dict) else {}
    tone = score_tone(r)
    value, top = _number(r.get("value")), _number(r.get("max"))
    chip, icon = TONE_CHIP[tone]
    return {
        "tone": tone,
        "chip": chip,
        "icon": icon,
        "direction": DIRECTION_TEXT.get(r.get("better"), ""),
        "value": number_text(value) if value is not None else "",
        "max": number_text(top) if top is not None else "",
        "word": str(r.get("word") or ""),
        "label": str(r.get("label") or ""),
        "unit": str(r.get("unit") or ""),
        "by": str(r.get("by") or ""),
    }


# ---------------------------------------------------------------- cycle polygon

LOOP_MIN, LOOP_MAX = 5, 8
#: The canvas is the slide's content width; each count has its own circumradius and node
#: size, tuned so the names beside the corners and the key below all fit.
LOOP_WIDTH = 904
LOOP_RADIUS = {5: 160, 6: 150, 7: 155, 8: 160}
LOOP_NODE_R = {5: 34, 6: 34, 7: 30, 8: 30}
#: Room above the top corner for its name, below the bottom corner for its name, and the
#: margin under a corner that has no name below it.
LOOP_NAME_ABOVE = 58
LOOP_NAME_BELOW = 38
LOOP_SIDE_GAP = 12
LOOP_ARROW_GAP = 7
LOOP_ARROW_LEN = 20
LOOP_ARROW_HALF_WIDTH = 11
#: A corner this close to the vertical axis is "on top" or "at the bottom" (its name
#: centred above or below); the others put the name to their left or right.
LOOP_AXIS_EPS = 1


def loop_polygon(count: int) -> dict:
    """The corners and arrows of ``count`` steps on a regular polygon, step 1 on top,
    running clockwise, the last arrow looping back to step 1.

    Returns ``{w, h, cx, cy, nr, corners, edges}``. A corner is ``{i, x, y, lx, ly,
    anchor}``: its centre and where its name goes (text-anchor ``anchor``). An edge is
    ``{x1, y1, x2, y2, head, back}``: the shaft, the arrowhead's three points, and
    whether it is the closing edge.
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
            lx, ly, anchor = x, (y - nr - 14 if dy < 0 else y + nr + LOOP_NAME_BELOW), "middle"
        elif dx > 0:
            lx, ly, anchor = x + nr + LOOP_SIDE_GAP, y + 12, "start"
        else:
            lx, ly, anchor = x - nr - LOOP_SIDE_GAP, y + 12, "end"
        corners.append({"i": i, "x": round(x, 1), "y": round(y, 1),
                        "lx": round(lx, 1), "ly": round(ly, 1), "anchor": anchor})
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
    return {"w": LOOP_WIDTH, "h": round(height), "cx": cx, "cy": cy, "nr": nr,
            "corners": corners, "edges": edges}
