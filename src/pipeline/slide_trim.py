"""Last-resort fit: shrink one slide a step at a time, deterministically.

Used when the model's rewrites still overflow. Each call to ``trim_slide`` drops the
last item of a list element (bullets, tiles, steps, rows, sources...) down to one, then
shortens the longest text field at a word boundary. It never goes below the headline
plus one item (or the type's ``MIN_ITEMS``) and never touches URLs, images or code;
a sources slide may lose trailing URLs. A headline that counts the list is renumbered.
"""

from __future__ import annotations

import copy

from .elements import COMPONENT_LIMITS, HEADLINE_MAX, ELEMENTS, FLOW_REPEAT_LIMITS, MIN_ITEMS, PRESETS, component_fields

#: ``items.integrity`` key: the 1-based slides that were shortened to make them fit.
TRIMMED_KEY = "trimmed_slides"
#: Fields whose text must stay exact: cutting them breaks the slide, not just its length.
_VERBATIM = frozenset({"urls", "links", "url", "image", "logo", "lang", "code", "name", "owner", "attribution",
                       "cmd", "path", "key", "better"})
#: A list that sets the width of every row under it: dropping a header cell would leave
#: each matrix row one cell too long.
_SHAPE_FIELDS = frozenset({"columns", "path"})  # a step's path chips are one trail: never one short
#: Text is never cut below this many characters.
MIN_TEXT_CHARS = 40
#: Each text cut keeps this share of the current length.
TEXT_KEEP = 0.8
ELLIPSIS = "…"
#: A plain slide made from a procedure carries this key, and says so when a trim cuts a line of it.
PROCEDURE_KEY = "procedure"
PARTIAL = " (partial)"
#: Component types that are a procedure: their text is shortened before anything else goes.
PROCEDURES = ("step", "howto")


def _fields(slide: dict) -> list[str]:
    if slide.get("type") in COMPONENT_LIMITS:
        return list(component_fields(slide["type"]))
    return [f for element in PRESETS.get(slide.get("type"), ()) for f in ELEMENTS[element]]


def _floor(slide: dict, field: str) -> int:
    """The fewest items ``field`` may keep: a repeating flow under its own floor is no loop."""
    if slide.get("repeat") and field == "steps":
        return FLOW_REPEAT_LIMITS["steps"].min
    if slide.get("type") == "howto" and field == "steps":
        return len(slide[field])  # a procedure never loses a step; its words are cut instead
    return MIN_ITEMS.get((slide.get("type"), field), 1)


def _component_texts(value, path: tuple = ()):
    """(length, path) of every text below ``value`` that may lose words, objects and lists
    included (``events[1].what``)."""
    if isinstance(value, str):
        yield len(value), path
    elif isinstance(value, dict):
        for key, inner in value.items():
            if key not in _VERBATIM:
                yield from _component_texts(inner, (*path, key))
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            yield from _component_texts(inner, (*path, index))


def _cut_at(slide: dict, path: tuple) -> dict:
    out = copy.deepcopy(slide)
    parent = out
    for step in path[:-1]:
        parent = parent[step]
    parent[path[-1]] = _cut(parent[path[-1]])
    return out


def _cut(text: str) -> str:
    """``text`` shortened to ~TEXT_KEEP of its length at a word boundary, plus an ellipsis."""
    limit = int(len(text) * TEXT_KEEP)
    head = text[:limit].rsplit(None, 1)[0] if " " in text[:limit] else text[:limit]
    return head.rstrip(" ,;:.-—") + ELLIPSIS


def _drop_last(slide: dict, field: str) -> dict:
    """``slide`` without the last item of ``field``; "4 reasons" over 3 becomes "3 reasons"."""
    from .stages.compose import _RECEIVED_COUNT_KEY, reconcile_headline_counts

    out = {**slide, field: slide[field][:-1]}
    if slide.get(PROCEDURE_KEY) and not str(slide.get("headline", "")).endswith(PARTIAL):
        head = str(slide["headline"])
        room = HEADLINE_MAX - len(PARTIAL)
        out["headline"] = (head if len(head) <= room else head[: room - 1].rstrip() + ELLIPSIS) + PARTIAL
    out[_RECEIVED_COUNT_KEY] = len(slide[field])
    return reconcile_headline_counts([out])[0]  # also drops the marker key


def trim_slide(slide: dict) -> dict | None:
    """A copy of ``slide`` one step smaller, or None when it is already at the minimum."""
    fields = _fields(slide)
    component = slide.get("type") in COMPONENT_LIMITS
    nested = [(n, p) for f in fields if component and f not in _SHAPE_FIELDS and f not in _VERBATIM
              for n, p in _component_texts(slide.get(f), (f,)) if n > MIN_TEXT_CHARS]
    if nested and slide["type"] in PROCEDURES:  # words go before any item of a procedure
        return _cut_at(slide, max(nested)[1])
    for field in fields:
        value = slide.get(field)
        if (isinstance(value, list) and field not in _SHAPE_FIELDS
                and len(value) > _floor(slide, field)):
            return _drop_last(slide, field)
    if component:
        return _cut_at(slide, max(nested)[1]) if nested else None
    # (length, field, index) of every text that can still lose words; index None = scalar.
    texts = []
    for field in fields:
        value = slide.get(field)
        if field in _VERBATIM or field in _SHAPE_FIELDS:
            continue
        if isinstance(value, str):
            texts.append((len(value), field, None))
        elif isinstance(value, list):
            texts += [(len(v), field, i) for i, v in enumerate(value) if isinstance(v, str)]
    texts = [t for t in texts if t[0] > MIN_TEXT_CHARS]
    if not texts:
        return None
    _, field, index = max(texts)
    if index is None:
        return {**slide, field: _cut(slide[field])}
    items = list(slide[field])
    items[index] = _cut(items[index])
    return {**slide, field: items}
