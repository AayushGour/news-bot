"""Slide element registry: which fields each element owns, which elements a slide type uses.

A leaf module (imports nothing from the pipeline, like ``deck_shape``) so the composer,
renderer and revision package share one vocabulary. ``compose`` derives
``SLIDE_TYPE_FIELDS`` from ``PRESETS`` + ``ELEMENTS`` and re-exports ``IMAGE_MODES``.

``headline`` is on every slide and is not listed. Field order inside an element and
element order inside a preset are load-bearing: they fix the order of the model schema
and prompt, so change them only deliberately.
"""

from __future__ import annotations

#: How a reusable image may be placed on a slide.
IMAGE_MODES = ["hero", "inset", "background"]
#: The mode whose image is drawn as the slide's backdrop (legacy: before ``bg.image``).
IMAGE_MODE_BACKDROP = "background"

#: Slide-level background (operator-set): {"tone": one of BG_TONES, "image": path}.
BG_KEY = "bg"
BG_TONE_KEY = "tone"
BG_IMAGE_KEY = "image"
BG_TONES = ("dark", "light")

#: Element name -> the slide fields it owns.
ELEMENTS: dict[str, tuple[str, ...]] = {
    "sub": ("sub",),
    "bullets": ("bullets",),
    "stat": ("stat",),
    "table": ("rows", "left_title", "right_title"),
    "grid": ("columns", "rows"),
    "twolists": ("left_title", "right_title", "left", "right"),
    "tiles": ("tiles",),
    "chart": ("series", "unit"),
    "caption": ("caption",),
    "markdown": ("body",),
    "code": ("code", "lang"),  # legacy (T362): stored decks only
    "steps": ("steps",),
    "quote": ("quote", "attribution"),
    "repo_card": ("owner", "name", "url", "stars", "language"),
    "logo": ("logo",),
    "links": ("links",),
    "urls": ("urls",),
}

#: (slide type, list field) -> the fewest items before the slide stops reading as its
#: type (a flow of one step is no sequence). Shared by compose, integrity and the
#: deterministic trim; any other pair may go down to one item.
MIN_ITEMS: dict[tuple[str, str], int] = {
    ("flow", "steps"): 3,
    ("kpi", "tiles"): 2,
    ("chart", "series"): 2,
    ("repo", "bullets"): 3,
    # User rule (2026-12-13): an A-vs-B with under four points a side is too thin.
    ("compare", "rows"): 4,
    # A comparison grid under three criteria is a sentence; and its 3 columns are
    # the criterion label plus the two subjects being compared.
    ("matrix", "rows"): 3,
    ("matrix", "columns"): 3,
    # Two lists side by side need two or more entries each, or one side is a stub.
    ("lists", "left"): 2,
    ("lists", "right"): 2,
}

#: Slide type -> its elements, in render order. Today's types ARE the presets.
PRESETS: dict[str, tuple[str, ...]] = {
    "hook": ("sub",),
    "point": ("bullets", "stat", "sub"),
    "facts": ("table", "sub"),
    "kpi": ("tiles",),
    "chart": ("chart", "caption"),
    "notes": ("markdown", "caption"),
    "code": ("code", "caption"),
    "flow": ("steps",),
    "compare": ("table",),
    "matrix": ("grid",),
    "lists": ("twolists",),
    "quote": ("quote",),
    "photo": ("caption",),
    "repo": ("repo_card", "sub", "bullets", "logo"),
    "links": ("links", "sub"),
    "takeaway": ("sub",),
    "sources": ("urls",),
    "follow": ("sub",),
}
