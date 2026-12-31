"""Make a model-written component slide fit ``elements.COMPONENT_LIMITS``, or say why not.

A leaf module (imports ``elements`` and ``slide_trim.ELLIPSIS``). The twelve component types
(and a ``flow`` that repeats) are drawn from structured fields; the model's output is
untrusted, so everything here is table-driven off the one limits table:

* ``clean_component`` -- the slide with only its declared fields, every text a trimmed string
  within its cap, numbers as numbers, lists as lists of objects with their required text and a
  count in range; ``None`` when it cannot be a slide of its type.
* ``loop_slide`` -- 3-8 steps of a loop are a ``cycle``, 9-12 a ``flow`` with ``repeat``.
* ``plain_bullets`` -- the facts of a slide that could not be repaired, for a plain ``point``.
* ``repair_step_sequences`` -- ``step`` slides numbered 1..N of N, in deck order.

Nothing is dropped without a log line. A model-written ``tone`` (or any undeclared key) is
ignored: the renderer's colour is the code's call.
"""

from __future__ import annotations

import logging
import math
from typing import Any

from .elements import (
    COMPONENT_LIMITS,
    CYCLE_MIN,
    CYCLE_POLYGON_MAX,
    FLOW_REPEAT_LIMITS,
    HEADLINE_MAX,
    ROADMAP_KEYS,
    Items,
    Range,
    cycle_caps,
)
from .slide_trim import ELLIPSIS

log = logging.getLogger(__name__)

#: A reading is bounded (a 400-digit number would print 400 digits). Editorial: no figure a
#: news slide shows reaches a trillion.
NUMBER_MAX = 1e12
#: Fields whose text is exact: a cut command is a different command, so one over its cap is
#: dropped (and logged), never shortened.
VERBATIM_KEYS = frozenset({"cmd"})
#: A step may carry two of these, not all three: the card's text would be too small to read.
#: Editorial: the tip is the one dropped (advice, where a path or a command is a fact).
STEP_CROWD = ("path", "cmd", "tip")
LOOP_TYPE, FLOW_TYPE = "cycle", "flow"
FLOW_REPEAT_MIN, FLOW_REPEAT_MAX = FLOW_REPEAT_LIMITS["steps"].min, FLOW_REPEAT_LIMITS["steps"].max
STEP_TYPE = "step"
_MISSING = object()


def clip(text: str, limit: int) -> str:
    """``text`` within ``limit`` characters: cut at a word boundary, with an ellipsis."""
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    return (head.rsplit(None, 1)[0] if " " in head else head).rstrip() + ELLIPSIS


# ---------------------------------------------------------------- one value against its spec


def _text(raw: Any, cap: int | None, key: str) -> Any:
    """A string, whitespace collapsed; a number is its digits; anything else is absent."""
    if isinstance(raw, bool) or raw is None or isinstance(raw, (dict, list, tuple)):
        return _MISSING
    if isinstance(raw, (int, float)):
        if isinstance(raw, float) and not math.isfinite(raw):
            return _MISSING
        raw = f"{raw:g}" if isinstance(raw, float) else str(raw)
    text = " ".join(str(raw).split())
    if not text:
        return _MISSING
    if cap is not None and len(text) > cap:
        if key in VERBATIM_KEYS:
            log.warning("component %s: %d characters over its %d cap, dropped (never cut)",
                        key, len(text), cap)
            return _MISSING
        text = clip(text, cap)
    return text


def _number(raw: Any) -> Any:
    """A finite number within ``NUMBER_MAX``; "41", "41%" and "1,200" are read; else absent."""
    if isinstance(raw, bool):
        return _MISSING
    if isinstance(raw, str):
        try:
            raw = float(raw.strip().rstrip("%").strip().replace(",", ""))
        except ValueError:
            return _MISSING
    if not isinstance(raw, (int, float)):
        return _MISSING
    try:
        number = float(raw)  # a 400-digit integer overflows here
    except OverflowError:
        return _MISSING
    if not math.isfinite(number) or abs(number) > NUMBER_MAX:
        return _MISSING
    return int(number) if number.is_integer() else number


def _whole(raw: Any, spec: Range) -> Any:
    """A whole number in ``spec`` (an int, 5.0 or "5"); anything else is absent."""
    if isinstance(raw, bool):
        return _MISSING
    if isinstance(raw, str) and raw.strip().isascii() and raw.strip().isdecimal():
        raw = int(raw.strip())
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    if not isinstance(raw, int) or not spec.min <= raw <= spec.max:
        return _MISSING
    return raw


def _clean(spec: Any, raw: Any, key: str, where: str) -> Any:
    """``raw`` as ``spec`` says, or ``_MISSING`` when it cannot be."""
    if isinstance(spec, Range):
        return _whole(raw, spec)
    if isinstance(spec, Items):
        return _items(spec, raw, key, where)
    if isinstance(spec, tuple):  # a fixed set of words
        word = raw.strip().lower() if isinstance(raw, str) else None
        return word if word in spec else _MISSING
    if isinstance(spec, dict):
        return _object(spec, raw, where)
    if spec is float:
        return _number(raw)
    return _text(raw, spec, key)  # an int cap, or None for no stated cap


def _object(spec: dict, raw: Any, where: str) -> Any:
    """One nested object: every required key present and good, optional ones only if good."""
    if not isinstance(raw, dict):
        return _MISSING
    out = {}
    for name, sub in spec.items():
        key = name.rstrip("?")
        value = _clean(sub, raw.get(key), key, f"{where}.{key}")
        if value is _MISSING:
            if not name.endswith("?"):
                return _MISSING
            if raw.get(key) not in (None, ""):
                log.info("component %s: unusable optional value dropped", f"{where}.{key}")
            continue
        out[key] = value
    return out


def _items(spec: Items, raw: Any, key: str, where: str) -> Any:
    """A list of ``spec.min``..``spec.max`` good items; a bad item is dropped, and logged."""
    if not isinstance(raw, list):
        return _MISSING
    items = [v for v in (_clean(spec.item, el, key, where) for el in raw) if v is not _MISSING]
    if len(items) < len(raw):
        log.info("component %s: dropped %d of %d unusable item(s)", where, len(raw) - len(items), len(raw))
    if len(items) > spec.max:
        log.warning("component %s: %d items, kept the first %d", where, len(items), spec.max)
        items = items[: spec.max]
    return items if len(items) >= spec.min else _MISSING


# ---------------------------------------------------------------- per-type rules


def _reading_prep(raw: dict) -> dict:
    """A reading's "41%" is the value 41 with the unit %, unless a unit was given."""
    reading = raw.get("reading")
    if isinstance(reading, dict):
        sent = reading.get("value")
        if isinstance(sent, str) and sent.strip().endswith("%") and not reading.get("unit"):
            raw = {**raw, "reading": {**reading, "unit": "%"}}
    return raw


def _lanes_prep(raw: dict) -> dict:
    """Lanes keyed now/next/later (any case); a lane with no label is named after its key."""
    lanes, sent = [], raw.get("lanes") if isinstance(raw.get("lanes"), list) else []
    for lane in sent:
        key = lane.get("key") if isinstance(lane, dict) else None
        key = key.strip().lower() if isinstance(key, str) else key
        if key in ROADMAP_KEYS:
            label = lane.get("label")
            lanes.append({**lane, "key": key,
                          "label": label if isinstance(label, str) and label.strip() else key.capitalize()})
    if len(lanes) < len(sent):
        log.warning("roadmap: dropped %d lane(s) whose key is not now/next/later", len(sent) - len(lanes))
    return {**raw, "lanes": lanes}


def _one_lane_per_key(slide: dict) -> dict:
    """Two lanes with one key become one while its items fit; the rest is logged, in time order."""
    merged: dict[str, dict] = {}
    cap = COMPONENT_LIMITS["roadmap"]["lanes"].item["items"].max
    for lane in slide["lanes"]:
        first = merged.setdefault(lane["key"], lane)
        if first is lane:
            continue
        room = cap - len(first["items"])
        first["items"] = first["items"] + lane["items"][:room]
        if len(lane["items"]) > room:
            log.warning("roadmap: %d item(s) of a repeated %r lane did not fit", len(lane["items"]) - room, lane["key"])
    slide["lanes"] = sorted(merged.values(), key=lambda lane: ROADMAP_KEYS.index(lane["key"]))
    return slide


def _step_rules(slide: dict) -> dict | None:
    """step_no <= step_of; a step with a path, a command AND a tip loses the tip."""
    if slide["step_no"] > slide["step_of"]:
        log.warning("step %d of %d: not a step of its own sequence", slide["step_no"], slide["step_of"])
        return None
    if all(f in slide for f in STEP_CROWD):
        log.warning("step %d: path, command and tip together are too much text; tip dropped: %r",
                    slide["step_no"], slide["tip"])
        del slide["tip"]
    return slide


def _cycle_rules(slide: dict) -> dict:
    """Cut each node's name and detail to the caps of a loop THIS many steps long."""
    for node in slide["nodes"]:
        for key, cap in zip(("name", "detail"), cycle_caps(len(slide["nodes"]))):
            if key in node:
                node[key] = clip(node[key], cap)
    return slide


_RULES = {"readout": _reading_prep, "roadmap": _lanes_prep}
_AFTER = {STEP_TYPE: _step_rules, LOOP_TYPE: _cycle_rules, "roadmap": _one_lane_per_key}


def clean_component(kind: str, raw: dict) -> dict | None:
    """The component slide ``raw`` of ``kind``, within its limits; None when it cannot be one."""
    spec = COMPONENT_LIMITS[kind]
    raw = _RULES.get(kind, lambda r: r)(raw)
    head = _text(raw.get("headline"), spec.get("headline", HEADLINE_MAX), "headline")
    body = _object({k: v for k, v in spec.items() if k != "headline"}, raw, kind)
    if head is _MISSING or body is _MISSING:
        log.info("%s slide %r cannot be drawn: a required field is missing or out of range", kind, raw.get("headline"))
        return None
    slide = {"type": kind, "headline": head, **body}
    slide = _AFTER.get(kind, lambda s: s)(slide)
    return slide


# ---------------------------------------------------------------- loops


def loop_nodes(raw: dict) -> list[dict]:
    """The usable {name, detail?} steps of a loop, whichever of nodes/steps held them."""
    held = raw.get("nodes") if isinstance(raw.get("nodes"), list) else raw.get("steps")
    nodes = []
    for el in held if isinstance(held, list) else []:
        if not isinstance(el, dict):
            continue
        name = _text(el.get("name", el.get("label")), None, "name")
        if name is _MISSING:
            continue
        detail = _text(el.get("detail"), None, "detail")
        nodes.append({"name": name, **({} if detail is _MISSING else {"detail": detail})})
    return nodes


def loop_slide(raw: dict) -> dict | None:
    """A `cycle` or a repeating `flow` as the slide its length makes it, or None.

    3-8 steps are a cycle (drawn as boxes or a polygon), 9-12 a `flow` with `repeat` that
    draws labels only, fewer than 3 is no loop. Loops over 12 steps are split before they
    get here (``compose._split_overflow``)."""
    nodes = loop_nodes(raw)
    head = _text(raw.get("headline"), HEADLINE_MAX, "headline")
    if head is _MISSING or len(nodes) < CYCLE_MIN:
        return None
    if len(nodes) > FLOW_REPEAT_MAX:
        log.warning("loop %r has %d steps: kept the first %d", head, len(nodes), FLOW_REPEAT_MAX)
        nodes = nodes[:FLOW_REPEAT_MAX]
    if len(nodes) <= CYCLE_POLYGON_MAX:
        slide = {"headline": head, "nodes": nodes, "center": raw.get("center")}
        return clean_component(LOOP_TYPE, slide)
    lost = sum("detail" in n for n in nodes)
    if lost:
        log.warning("loop %r has %d steps: a 9+ loop draws labels only, %d detail(s) not shown",
                    head, len(nodes), lost)
    cap = FLOW_REPEAT_LIMITS["steps"].item
    return {"type": FLOW_TYPE, "headline": head, "repeat": True,
            "steps": [{"label": clip(n["name"], cap)} for n in nodes]}


# ---------------------------------------------------------------- repair: plain slide + step sequences


def _leaves(value: Any, skip: frozenset) -> list[str]:
    if isinstance(value, dict):
        return [t for k, v in value.items() if k not in skip for t in _leaves(v, skip)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _leaves(v, skip)]
    text = _text(value, None, "")
    return [] if text is _MISSING else [text]


#: Keys that are drawing instructions, not facts.
_NOT_FACTS = frozenset({"type", "headline", "step_no", "step_of", "key", "repeat", "tone", "prev", "next"})


def plain_bullets(raw: dict) -> list[str]:
    """The facts of a component slide as plain lines, one per list item or text, for a `point`
    when the slide cannot be drawn as its own type. An item's texts are joined: "name: what"."""
    bullets = []
    for key, value in raw.items():
        if key in _NOT_FACTS:
            continue
        if key == "path" and isinstance(value, list):  # a trail: Settings > Security
            bullets.append(" > ".join(_leaves(value, _NOT_FACTS)))
        elif isinstance(value, list):
            bullets += [" - ".join(parts) for el in value if (parts := _leaves(el, _NOT_FACTS))]
        else:
            bullets += _leaves(value, _NOT_FACTS)
    return bullets


def repair_step_sequences(slides: list[dict]) -> list[dict]:
    """Number every run of `step` slides 1..N of N, in deck order.

    A sequence is the steps sharing one ``step_of``; a second "step 1" starts the next. A sequence that is complete and in order is left alone. One with a gap
    (a step removed, a slide dropped), a repeat or a wrong total is renumbered (logged); a
    lone step is no sequence and becomes a plain `point` with its facts. Slides are updated
    in place so callers keyed on identity keep working."""
    open_runs: dict[int, list[dict]] = {}
    runs: list[list[dict]] = []
    for slide in slides:
        if slide.get("type") != STEP_TYPE:
            continue
        run = open_runs.get(slide.get("step_of"))
        if run is None or (slide.get("step_no") == 1 and any(s.get("step_no") == 1 for s in run)):
            run = open_runs[slide.get("step_of")] = []
            runs.append(run)
        run.append(slide)
    for run in runs:
        total = len(run)
        if [s.get("step_no") for s in run] == list(range(1, total + 1)) and all(
                s.get("step_of") == total for s in run):
            continue
        if total < COMPONENT_LIMITS[STEP_TYPE]["step_of"].min:
            only = run[0]
            log.warning("step %r is alone, shown as a point", only.get("headline"))
            head, bullets = only.get("headline", ""), plain_bullets(only)
            only.clear()
            only.update({"type": "point", "headline": head, "bullets": bullets})
            continue
        log.info("step sequence of %d renumbered 1..%d", total, total)
        for n, slide in enumerate(run, start=1):
            slide["step_no"], slide["step_of"] = n, total
    return slides

