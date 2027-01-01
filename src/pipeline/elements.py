"""Slide element registry: which fields each element owns, which elements a slide type uses.

A leaf module (imports nothing from the pipeline, like ``deck_shape``) so the composer,
renderer and revision package share one vocabulary. ``compose`` derives
``SLIDE_TYPE_FIELDS`` from ``PRESETS`` + ``ELEMENTS`` and re-exports ``IMAGE_MODES``.

``headline`` is on every slide and is not listed. Field order inside an element and
element order inside a preset are load-bearing: they fix the order of the model schema
and prompt, so change them only deliberately.
"""

from __future__ import annotations

from typing import NamedTuple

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


# ---------------------------------------------------------------- component slide types (T429)
#
# Twelve slide types drawn from structured fields (templates/slides/<type>.html.j2) with
# no element macros. They are deliberately NOT in PRESETS: PRESETS derives the composer's
# SLIDE_TYPE_FIELDS, and these types are renderable before the composer may choose them.
# COMPONENT_LIMITS is the one place their shapes and caps live; the renderer, the tests
# and the (later) composer contract all read it.

#: The cap every component headline shares unless COMPONENT_LIMITS gives it its own.
HEADLINE_MAX = 45
STEP_OF_MIN, STEP_OF_MAX = 2, 8
CYCLE_MIN = 3
CYCLE_BOXES_MAX = 4  # 3-4 steps are drawn as boxes, 5-8 as a polygon, more as a `flow`
CYCLE_POLYGON_MAX = 8
#: Per node count: (up to this many nodes, name cap, detail cap).
CYCLE_NODE_CAPS = ((CYCLE_BOXES_MAX, 20, 50), (6, 12, 36), (CYCLE_POLYGON_MAX, 12, 24))
ROADMAP_KEYS = ("now", "next", "later")
BETTER_VALUES = ("higher", "lower")


class Range(NamedTuple):
    """A whole number from ``min`` to ``max`` inclusive."""

    min: int
    max: int


class Items(NamedTuple):
    """A list of ``min``..``max`` items; ``item`` is a plain string's cap, or a spec."""

    min: int
    max: int
    item: int | dict


#: field -> int (text, at most this many characters), None (text, no stated cap), float
#: (any number), a tuple (one of these strings), Range, Items, or a dict (a nested object
#: of the same). A name ending "?" is optional: absent, it draws nothing. ``headline`` is
#: on every slide and is listed only where it has its own cap (step).
COMPONENT_LIMITS: dict[str, dict] = {
    "step": {
        "step_no": Range(1, STEP_OF_MAX), "step_of": Range(STEP_OF_MIN, STEP_OF_MAX),
        "headline": 28, "instruction": 80, "path?": Items(1, 3, 14), "tip?": 50,
        "prev?": 40, "next?": 40, "cmd?": 60,
    },
    "timeline": {"events": Items(3, 5, {"when": 30, "what": 70})},
    "readout": {
        "tag?": 24,
        "reading": {"label": 28, "value?": float, "max?": float, "unit?": 8,
                    "better?": BETTER_VALUES, "word?": 14, "by?": 24},
        "rows": Items(1, 4, {"k": 16, "v": 40}),
        "note?": {"label": 20, "text": 90},
    },
    "mythbust": {"pairs": Items(2, 3, {"myth": 50, "fact": 70})},
    "changes": {"changes": Items(2, 4, {"item": 28, "before": 40, "after": 40})},
    "howto": {
        "needs?": Items(1, 3, 16), "steps": Items(3, 5, {"do": 40, "cmd?": 48}), "done?": 60,
    },
    "ifthen": {"rules": Items(2, 4, {"if": 55, "then": 45})},
    "stairs": {"stages": Items(3, 5, {"name": 20, "detail": 36})},
    "cycle": {
        "nodes": Items(CYCLE_MIN, CYCLE_POLYGON_MAX, {"name": 20, "detail?": 50}),
        "center?": 8,
    },
    "picks": {"picks": Items(3, 5, {"name": 22, "what": 40, "tag?": 14})},
    "qa": {"pairs": Items(2, 3, {"q": 60, "a": 110})},
    "roadmap": {"lanes": Items(2, 3, {"key": ROADMAP_KEYS, "label": 12,
                                       "items": Items(1, 2, 40)})},
}
COMPONENT_TYPES: tuple[str, ...] = tuple(COMPONENT_LIMITS)

#: A text up to this many times its cap is kept whole: the renderer shrinks text and has an
#: overflow guard, and a cut instruction is worse than slightly smaller type. Further over is a
#: problem for the composer's one rebuild, and only after that clipped. Per type where it is
#: lower: a loop's boxes clip their text, so they keep their exact caps; the others overflow in
#: some themes at 1.3 (measured with the phone's own fonts: T430 fit test, every theme).
TEXT_SLACK = 1.3
TEXT_SLACK_BY_TYPE: dict[str, float] = {"cycle": 1.0, "howto": 1.1, "step": 1.1, "timeline": 1.1,
                                         "readout": 1.0}

#: A loop of CYCLE_POLYGON_MAX + 1 or more steps is not a `cycle`: it is a `flow` with
#: `repeat: true`, drawn with LABELS ONLY (a detail at that size is unreadable on a phone).
#: `detail` is dropped from the page, not shrunk, so whatever produces such a flow must
#: split the loop or move its details elsewhere rather than lose them silently. 12 label-only
#: steps fit in every theme, both unshrunk and shrunk.
FLOW_REPEAT_LIMITS = {"steps": Items(CYCLE_POLYGON_MAX + 1, 12, 26)}


def cycle_caps(count: int) -> tuple[int, int]:
    """(name cap, detail cap) for a cycle of ``count`` nodes, 3 to 8."""
    for most, name, detail in CYCLE_NODE_CAPS:
        if count <= most:
            return name, detail
    raise ValueError(f"a cycle of {count} nodes is drawn as a flow, not a cycle")


# ---------------------------------------------------------------- reading COMPONENT_LIMITS (T430)

#: The slide fields a component type sets besides its headline (the table's names, no "?").
def component_fields(kind: str) -> tuple[str, ...]:
    return tuple(n for name in COMPONENT_LIMITS[kind] if (n := name.rstrip("?")) != "headline")


#: Component type -> the one field whose presence means "this slide has content" (the first
#: required field that is not a number: a step's `step_no` alone is no step).
COMPONENT_BODY: dict[str, str] = {
    kind: next(n for n, spec in fields.items()
               if not n.endswith("?") and n != "headline" and not isinstance(spec, Range))
    for kind, fields in COMPONENT_LIMITS.items()
}
#: Component type -> its main required list, the one a headline may count ("5 picks").
COMPONENT_COUNT_FIELD: dict[str, str] = {
    kind: next(n for n, spec in fields.items() if not n.endswith("?") and isinstance(spec, Items))
    for kind, fields in COMPONENT_LIMITS.items()
    if any(not n.endswith("?") and isinstance(spec, Items) for n, spec in fields.items())
}
# A list's floor is the same fact for the composer, the trim and the checks.
MIN_ITEMS.update({(kind, name.rstrip("?")): spec.min
                  for kind, fields in COMPONENT_LIMITS.items()
                  for name, spec in fields.items() if isinstance(spec, Items)})

#: Slide keys that are not text a reader reads (or are urls): `slide_strings` skips them.
_NOT_TEXT_KEYS = frozenset({"type", "image", "image_mode", "logo", BG_KEY, "url", "urls", "links", "pct",
                             "key", "better"})


def slide_strings(slide: dict) -> list[str]:
    """Every string a slide shows, nested lists and objects included, in field order.

    The one walker for text checks that must see a component's nested fields
    (``events[2].what``, ``lanes[0].items[1]``): a check that read only ``bullets`` and
    ``sub`` would never see a command or a myth."""
    def walk(value):
        if isinstance(value, str):
            if value.strip():
                yield value
        elif isinstance(value, dict):
            for key, inner in value.items():
                if key not in _NOT_TEXT_KEYS:
                    yield from walk(inner)
        elif isinstance(value, (list, tuple)):
            for inner in value:
                yield from walk(inner)

    return list(walk(slide))
