"""Last-resort fit: shrink one slide a step at a time, deterministically.

Used when the model's rewrites still overflow. Each call to ``trim_slide`` drops the
last item of a list element (bullets, tiles, steps, rows, sources...) down to one, then
shortens the longest text field at a word boundary. It never goes below the headline
plus one item (or the type's ``MIN_ITEMS``) and never touches URLs, images or code;
a sources slide may lose trailing URLs. A headline that counts the list is renumbered.
"""

from __future__ import annotations

from .elements import ELEMENTS, MIN_ITEMS, PRESETS

#: ``items.integrity`` key: the 1-based slides that were shortened to make them fit.
TRIMMED_KEY = "trimmed_slides"
#: Fields whose text must stay exact: cutting them breaks the slide, not just its length.
_VERBATIM = frozenset({"urls", "links", "url", "image", "logo", "lang", "code", "name", "owner", "attribution"})
#: A list that sets the width of every row under it: dropping a header cell would leave
#: each matrix row one cell too long.
_SHAPE_FIELDS = frozenset({"columns"})
#: Text is never cut below this many characters.
MIN_TEXT_CHARS = 40
#: Each text cut keeps this share of the current length.
TEXT_KEEP = 0.8
ELLIPSIS = "…"


def _fields(slide: dict) -> list[str]:
    return [f for element in PRESETS.get(slide.get("type"), ()) for f in ELEMENTS[element]]


def _cut(text: str) -> str:
    """``text`` shortened to ~TEXT_KEEP of its length at a word boundary, plus an ellipsis."""
    limit = int(len(text) * TEXT_KEEP)
    head = text[:limit].rsplit(None, 1)[0] if " " in text[:limit] else text[:limit]
    return head.rstrip(" ,;:.-—") + ELLIPSIS


def _drop_last(slide: dict, field: str) -> dict:
    """``slide`` without the last item of ``field``; "4 reasons" over 3 becomes "3 reasons"."""
    from .stages.compose import _RECEIVED_COUNT_KEY, reconcile_headline_counts

    out = {**slide, field: slide[field][:-1]}
    out[_RECEIVED_COUNT_KEY] = len(slide[field])
    return reconcile_headline_counts([out])[0]  # also drops the marker key


def trim_slide(slide: dict) -> dict | None:
    """A copy of ``slide`` one step smaller, or None when it is already at the minimum."""
    fields = _fields(slide)
    for field in fields:
        value = slide.get(field)
        if (isinstance(value, list) and field not in _SHAPE_FIELDS
                and len(value) > MIN_ITEMS.get((slide.get("type"), field), 1)):
            return _drop_last(slide, field)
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
