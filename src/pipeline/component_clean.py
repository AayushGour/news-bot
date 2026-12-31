"""Make a model-written component slide fit ``elements.COMPONENT_LIMITS``, or say why not.

A leaf module (imports ``elements`` and ``slide_trim.ELLIPSIS``). The twelve component types
(and a ``flow`` that repeats) are drawn from structured fields; the model's output is
untrusted, so everything here is table-driven off the one limits table:

* ``clean_component`` -- the slide with only its declared fields, every text a trimmed string
  within its cap, numbers as numbers, lists as lists of objects with their required text and a
  count in range; ``None`` when it cannot be a slide of its type.
* ``loop_slide`` -- 3-8 steps of a loop are a ``cycle``, 9-12 a ``flow`` with ``repeat``.
* ``plain_slide`` -- a slide that cannot be drawn as its type, as a plain slide with ALL its facts.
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
    TEXT_SLACK,
    TEXT_SLACK_BY_TYPE,
    Items,
    Range,
    cycle_caps,
)
from .components import measure_direction, number_text
from .slide_trim import ELLIPSIS, PARTIAL, PROCEDURE_KEY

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
        raw = number_text(raw)
    text = " ".join(str(raw).split())
    if not text:
        return _MISSING
    if cap is not None and len(text) > cap:
        if key in VERBATIM_KEYS:
            log.warning("component %s: %d characters over its %d cap, dropped (never cut)",
                        key, len(text), cap)
            return _MISSING
        before = text
        text = clip(text, cap)
        log.info("component %s clipped from %d to %d characters: %r", key, len(before), len(text), before[:80])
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


def _clean(spec: Any, raw: Any, key: str, where: str, loose: bool) -> Any:
    """``raw`` as ``spec`` says, or ``_MISSING`` when it cannot be. ``loose`` keeps every fact that
    is usable by itself (no minimum, no maximum, no required field): what a slide that cannot be
    drawn as its type is made plain from, AFTER the source has been asked about it."""
    if isinstance(spec, Range):
        return _whole(raw, spec)
    if isinstance(spec, Items):
        return _items(spec, raw, key, where, loose)
    if isinstance(spec, tuple):  # a fixed set of words
        word = raw.strip().lower() if isinstance(raw, str) else None
        return word if word in spec else _MISSING
    if isinstance(spec, dict):
        return _object(spec, raw, where, loose)
    if spec is float:
        return _number(raw)
    return _text(raw, spec, key)  # an int cap, or None for no stated cap


def _as_object(spec: dict, raw: Any) -> Any:
    """An item written another way, read only when nothing needs guessing: a single-key wrapper
    ({"rule": {...}}), or an array of plain texts in the declared field order whose length fits
    the required..total field count (["If A", "do B"])."""
    if isinstance(raw, dict) and len(raw) == 1 and not set(raw) & {n.rstrip("?") for n in spec}:
        inner = next(iter(raw.values()))
        return inner if isinstance(inner, dict) else raw
    plain = isinstance(raw, (list, tuple)) and all(
        isinstance(v, (str, int, float)) and not isinstance(v, bool) for v in raw)
    if plain and not any(isinstance(sub, (dict, Items, Range)) for sub in spec.values()):
        required = sum(not n.endswith("?") for n in spec)
        if required <= len(raw) <= len(spec):
            return {n.rstrip("?"): v for n, v in zip(spec, raw)}
    return raw


def _object(spec: dict, raw: Any, where: str, loose: bool) -> Any:
    """One nested object: every required key present and good, optional ones only if good."""
    raw = _as_object(spec, raw)
    if not isinstance(raw, dict):
        return _MISSING
    out = {}
    for name, sub in spec.items():
        key = name.rstrip("?")
        value = _clean(sub, raw.get(key), key, f"{where}.{key}", loose)
        if value is _MISSING:
            if not name.endswith("?") and not loose:
                return _MISSING
            if raw.get(key) not in (None, ""):
                log.info("component %s: unusable value dropped", f"{where}.{key}")
            continue
        out[key] = value
    return out or _MISSING


def _items(spec: Items, raw: Any, key: str, where: str, loose: bool) -> Any:
    """A list of ``spec.min``..``spec.max`` good items; a bad item is dropped, and logged."""
    if not isinstance(raw, list):
        return _MISSING
    items = [v for v in (_clean(spec.item, el, key, where, loose) for el in raw) if v is not _MISSING]
    if len(items) < len(raw):
        log.info("component %s: dropped %d of %d unusable item(s)", where, len(raw) - len(items), len(raw))
    if len(items) > spec.max and not loose:
        log.warning("component %s: %d items, kept the first %d", where, len(items), spec.max)
        items = items[: spec.max]
    return items if items and (loose or len(items) >= spec.min) else _MISSING


# ---------------------------------------------------------------- per-type rules


def _reading_prep(raw: dict) -> dict:
    """A reading's "41%" is the value 41 with the unit %, unless a unit was given. Which way is
    better is read from the WHOLE label, before it is clipped, and overrides the model's."""
    reading = raw.get("reading")
    if isinstance(reading, dict):
        sent = reading.get("value")
        if isinstance(sent, str) and sent.strip().endswith("%") and not reading.get("unit"):
            reading = {**reading, "unit": "%"}
        named = measure_direction(reading.get("label"))
        raw = {**raw, "reading": {**reading, **({"better": named} if named else {})}}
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


def _one_lane_per_key(slide: dict, loose: bool) -> dict:
    """Two lanes with one key become one while its items fit; the rest is logged, in time order."""
    merged: dict[str, dict] = {}
    cap = COMPONENT_LIMITS["roadmap"]["lanes"].item["items"].max
    for lane in slide.get("lanes", []):
        first = merged.setdefault(lane["key"], lane)
        if first is lane:
            continue
        room = cap - len(first.get("items", []))
        first["items"] = first.get("items", []) + lane.get("items", [])[:room]
        if len(lane.get("items", [])) > room:
            log.warning("roadmap: %d item(s) of a repeated %r lane did not fit", len(lane["items"]) - room, lane["key"])
    if "lanes" in slide:
        slide["lanes"] = sorted(merged.values(), key=lambda lane: ROADMAP_KEYS.index(lane["key"]))
    return slide


def _step_rules(slide: dict, loose: bool) -> dict | None:
    """step_no <= step_of; a step with a path, a command AND a tip loses the tip. A loose step
    whose numbers do not hold has none: it is settled as plain text."""
    if "step_no" in slide and "step_of" in slide and slide["step_no"] > slide["step_of"]:
        log.warning("step %d of %d: not a step of its own sequence", slide["step_no"], slide["step_of"])
        if not loose:
            return None
        del slide["step_no"], slide["step_of"]
    if all(f in slide for f in STEP_CROWD):
        log.warning("step: path, command and tip together are too much text; tip dropped: %r", slide["tip"])
        del slide["tip"]
    return slide


def _cycle_rules(slide: dict, loose: bool) -> dict:
    """Cut each node's name and detail to the caps of a loop THIS many steps long."""
    nodes = slide.get("nodes", [])
    if CYCLE_MIN <= len(nodes) <= CYCLE_POLYGON_MAX:
        for node in nodes:
            for key, cap in zip(("name", "detail"), cycle_caps(len(nodes))):
                if key in node:
                    node[key] = clip(node[key], cap)
    return slide


def _howto_prep(raw: dict) -> dict:
    """A step written as a bare string is a step: {"do": text}."""
    steps = raw.get("steps")
    if isinstance(steps, list):
        raw = {**raw, "steps": [{"do": st} if isinstance(st, str) else st for st in steps]}
    return raw


_RULES = {"readout": _reading_prep, "roadmap": _lanes_prep, "howto": _howto_prep}
_AFTER = {STEP_TYPE: _step_rules, LOOP_TYPE: _cycle_rules, "roadmap": _one_lane_per_key}


def _scaled(spec: Any, slack: float) -> Any:
    """``spec`` with every text cap widened by ``slack`` (counts and numbers are left alone)."""
    if isinstance(spec, int) and not isinstance(spec, bool):
        return int(spec * slack)
    if isinstance(spec, Items):
        return spec._replace(item=_scaled(spec.item, slack))
    if isinstance(spec, dict):
        return {name: _scaled(sub, slack) for name, sub in spec.items()}
    return spec


def overlong(kind: str, raw: dict) -> list[str]:
    """Paths of the texts of a raw component far enough over their caps (TEXT_SLACK) that the
    composer is asked to shorten them; the cleaning clips them only after that."""
    spec = _scaled({"headline": HEADLINE_MAX, **COMPONENT_LIMITS[kind]}, TEXT_SLACK_BY_TYPE.get(kind, TEXT_SLACK))
    found: list[str] = []

    def walk(sub: Any, value: Any, where: str) -> None:
        if isinstance(sub, int) and isinstance(value, str):
            if len(" ".join(value.split())) > sub and where.rsplit(".", 1)[-1] not in VERBATIM_KEYS:
                found.append(where)
        elif isinstance(sub, Items) and isinstance(value, list):
            for i, el in enumerate(value):
                walk(sub.item, el, f"{where}.{i}")
        elif isinstance(sub, dict):
            value = _as_object(sub, value)
            for name, inner in sub.items():
                if isinstance(value, dict):
                    walk(inner, value.get(name.rstrip("?")), f"{where}.{name.rstrip('?')}".lstrip("."))

    walk(spec, raw, "")
    return found


def clean_component(kind: str, raw: dict, loose: bool = False) -> dict | None:
    """The component slide ``raw`` of ``kind``, within its limits; None when it cannot be one.

    ``loose`` keeps every usable fact whether or not the slide can be drawn (see ``_clean``); a
    howto that lost steps says how many in ``_lost``. Settling decides what is drawn, and what is plain."""
    spec = COMPONENT_LIMITS[kind]
    raw = _RULES.get(kind, lambda r: r)(raw)
    head = _text(raw.get("headline"), spec.get("headline", HEADLINE_MAX), "headline")
    body = _object(_scaled({k: v for k, v in spec.items() if k != "headline"},
                           TEXT_SLACK_BY_TYPE.get(kind, TEXT_SLACK)), raw, kind, loose)
    if head is _MISSING or body is _MISSING:
        log.info("%s slide %r cannot be drawn: a required field is missing or out of range", kind, raw.get("headline"))
        return None
    slide = _AFTER.get(kind, lambda s, loose: s)({"type": kind, "headline": head, **body}, loose)
    if slide is not None and loose and kind == "howto" and isinstance(raw.get("steps"), list):
        lost = len(raw["steps"]) - len(slide.get("steps", []))
        if lost > 0:
            slide["_lost"] = lost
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


def loop_slide(raw: dict, loose: bool = False) -> dict | None:
    """A `cycle` or a repeating `flow` as the slide its length makes it, or None.

    3-8 steps are a cycle (drawn as boxes or a polygon), 9-12 a `flow` with `repeat` that
    draws labels only, fewer than 3 is no loop. Loops over 12 steps are split before they
    get here (``compose._split_overflow``); ``loose`` keeps every step of one that was not, and
    of a short one, as a plain cycle for settling."""
    nodes = loop_nodes(raw)
    head = _text(raw.get("headline"), HEADLINE_MAX, "headline")
    if head is _MISSING or not nodes or (len(nodes) < CYCLE_MIN and not loose):
        return None
    if len(nodes) > FLOW_REPEAT_MAX and not loose:
        log.warning("loop %r has %d steps: kept the first %d", head, len(nodes), FLOW_REPEAT_MAX)
        nodes = nodes[:FLOW_REPEAT_MAX]
    if len(nodes) <= CYCLE_POLYGON_MAX or len(nodes) > FLOW_REPEAT_MAX:
        slide = {"headline": head, "nodes": nodes, "center": raw.get("center")}
        return clean_component(LOOP_TYPE, slide, loose)
    lost = sum("detail" in n for n in nodes)
    if lost:
        log.warning("loop %r has %d steps: a 9+ loop draws labels only, %d detail(s) not shown",
                    head, len(nodes), lost)
    cap = FLOW_REPEAT_LIMITS["steps"].item
    return {"type": FLOW_TYPE, "headline": head, "repeat": True,
            "steps": [{"label": clip(n["name"], cap)} for n in nodes]}


def draws(slide: dict) -> bool:
    """Can this (loosely cleaned) component be drawn as its own type, exactly as it is?"""
    if slide.get("_lost"):
        return False
    own = {k: v for k, v in slide.items() if not k.startswith("_")}
    strict = loop_slide(own) if slide["type"] == LOOP_TYPE or own.get("repeat") else clean_component(slide["type"], own)
    if strict and "reading" in own and "better" not in own["reading"]:  # a reading with no verdict stays so
        strict = {**strict, "reading": {k: v for k, v in strict["reading"].items() if k != "better"}}
    return strict == own


# ---------------------------------------------------------------- repair: plain slide + step sequences


def _leaves(value: Any, skip: frozenset) -> list[str]:
    if isinstance(value, dict):
        return [t for k, v in value.items() if k not in skip for t in _leaves(v, skip)]
    if isinstance(value, (list, tuple)):
        return [t for v in value for t in _leaves(v, skip)]
    text = _text(value, None, "")
    return [] if text is _MISSING else [text]


#: Keys that are drawing instructions, not facts.
_NOT_FACTS = frozenset({"type", "headline", "step_no", "step_of", "key", "repeat", "tone", "prev", "next",
                        "procedure"})
#: The key of an item that only names it: with nothing else left there is no fact to show.
_HEADS = frozenset({"label", "item", "k", "q"})
PROCEDURE_TYPES = ("step", "howto")
#: A `point` holds this many lines, a `lists` slide this many in all (MAX_BODY_ITEMS: 5 a side).
POINT_LINES, LISTS_LINES = 4, 10


def _reading_line(reading: dict) -> str:
    """"Accuracy: 41%", with the maximum and the source's own word; never a direction."""
    def get(key, number=False):
        got = (_number if number else lambda v: _text(v, None, key))(reading.get(key))
        return None if got is _MISSING else got

    value, unit, top = get("value", True), get("unit") or "", get("max", True)
    shown = "" if value is None else f"{value}{unit}" if unit == "%" else f"{value} {unit}".strip()
    shown += "" if top is None else f" of {top}"
    shown += f" ({get('word')})" if get("word") else ""
    return f"{get('label') or ''}: {shown}".strip(": ") if shown else ""  # a bare label says nothing


def _lines(raw: dict) -> list[str]:
    """The facts of a component slide as plain lines: one per list item or text (an item's texts
    joined "name - what"), a howto's needs on one line, a reading as "Accuracy: 41%"."""
    lines: list[str] = []
    for key, value in raw.items():
        if key in _NOT_FACTS or key.startswith("_"):
            continue
        if key == "pairs" and raw.get("type") == "mythbust" and isinstance(value, list):
            lines += [f"Myth: {m}. Fact: {f}" for p in value if isinstance(p, dict)
                      and (m := _text(p.get("myth"), None, "myth")) is not _MISSING
                      and (f := _text(p.get("fact"), None, "fact")) is not _MISSING]
        elif key == "reading" and isinstance(value, dict):
            lines.append(_reading_line(value))
        elif key == "path" and isinstance(value, list):  # a trail: Settings > Security
            lines.append("Path: " + " > ".join(_leaves(value, _NOT_FACTS)))
        elif key == "rows" and isinstance(value, list):  # a readout's "Tested on: 2,000 items"
            lines += [f"{k}: {v}" for row in value if isinstance(row, dict)
                      and (k := _text(row.get("k"), None, "k")) is not _MISSING
                      and (v := _text(row.get("v"), None, "v")) is not _MISSING]
        elif key == "note" and isinstance(value, dict):
            lines += [f"{a}: {b}" for a in [_text(value.get("label"), None, "label")]
                      for b in [_text(value.get("text"), None, "text")] if _MISSING not in (a, b)]
        elif key == "needs" and isinstance(value, list):
            lines.append("Needs: " + ", ".join(_leaves(value, _NOT_FACTS)))
        elif key == "steps" and raw.get("type") == "howto" and isinstance(value, list):
            for step in value:
                parts = [t for k in ("do", "cmd") if isinstance(step, dict)
                         and (t := _text(step.get(k), None, k)) is not _MISSING]
                if parts:
                    lines.append(f"{parts[0]} ({parts[1]})" if len(parts) == 2 else parts[0])
        elif isinstance(value, list):  # a row that kept only its heading ("Later", "Price") says nothing
            lines += [" - ".join(parts) for el in value if (parts := _leaves(el, _NOT_FACTS))
                      and not (isinstance(el, dict) and not _leaves(el, _NOT_FACTS | _HEADS))]
        else:
            lines += _leaves(value, _NOT_FACTS)
    return [line for line in lines if line]


def plain_slide(raw: dict, partial: bool = False) -> dict | None:
    """The one way a component becomes an existing plain slide with ALL its facts (no `better`):
    a `point` for up to 4 lines, a `lists` slide for up to 10, and past that 4 bullets that
    join the lines (nothing is cut). ``partial`` says the procedure shown is not the whole one.
    None when there is no headline or no text."""
    lines, head = _lines(raw), str(raw.get("headline") or "").strip()
    if not lines or not head:
        return None
    if partial:
        head = clip(head, HEADLINE_MAX - len(PARTIAL)) + PARTIAL
    mark = {PROCEDURE_KEY: True} if raw.get("type") in PROCEDURE_TYPES or raw.get(PROCEDURE_KEY) else {}
    if len(lines) <= POINT_LINES:
        return {"type": "point", "headline": head, "bullets": lines, **mark}
    if len(lines) <= LISTS_LINES:
        half = -(-len(lines) // 2)
        return {"type": "lists", "headline": head, "left_title": "First", "right_title": "Then",
                "left": lines[:half], "right": lines[half:], **mark}
    per = -(-len(lines) // POINT_LINES)
    return {"type": "point", "headline": head, **mark,
            "bullets": ["; ".join(lines[i:i + per]) for i in range(0, len(lines), per)]}


def step_runs(slides: list[dict]) -> list[list[dict]]:
    """The `step` slides in deck order, as sequences: a second "step 1" starts the next one.
    The model's own ``step_of`` is not trusted to group them."""
    runs: list[list[dict]] = []
    for slide in slides:
        if slide.get("type") != STEP_TYPE:
            continue
        if not runs or (slide.get("step_no") == 1 and any(s.get("step_no") == 1 for s in runs[-1])):
            runs.append([])
        runs[-1].append(slide)
    return runs


def run_is_complete(run: list[dict]) -> bool:
    """Steps 1..N in order, each saying "of N": nothing is missing from the procedure."""
    return [s.get("step_no") for s in run] == list(range(1, len(run) + 1)) and all(
        s.get("step_of") == len(run) for s in run)


def repair_step_sequences(slides: list[dict]) -> list[dict]:
    """An operator removed or moved a step: number each run 1..N of N, in deck order, and point
    each step's prev/next at its new neighbours. Compose never calls this (a procedure with a
    gap goes back to the model); a lone step becomes a plain `point`. Updates in place."""
    for run in step_runs(slides):
        if run_is_complete(run):
            continue
        if len(run) < COMPONENT_LIMITS[STEP_TYPE]["step_of"].min:
            log.warning("step %r is alone, shown as a point", run[0].get("headline"))
            plain = plain_slide(run[0]) or {"type": "point", "headline": run[0].get("headline", ""),
                                            "bullets": [run[0].get("instruction", "")]}
            run[0].clear()
            run[0].update(plain)
            continue
        log.info("step sequence of %d renumbered 1..%d", len(run), len(run))
        for n, slide in enumerate(run, start=1):
            slide["step_no"], slide["step_of"] = n, len(run)
            for key, near in (("prev", run[n - 2] if n > 1 else None), ("next", run[n] if n < len(run) else None)):
                if near is None:
                    slide.pop(key, None)
                elif key in slide:
                    slide[key] = clip(near["headline"], COMPONENT_LIMITS[STEP_TYPE][key + "?"])
    return slides
