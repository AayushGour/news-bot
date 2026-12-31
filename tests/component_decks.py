"""Fixture slides for the component slide types (T429), built from the limits table.

``max_slide`` / ``min_slide`` fill every field of ``elements.COMPONENT_LIMITS`` to its cap
(or to its floor), so the numbers the renderer is tested at are the numbers the table
states; change a cap there and the decks follow. Shared by the template tests and the
golden/fit test.
"""

from __future__ import annotations

from pipeline import elements as E

# Mixed case, digits and punctuation: a worst case for width that lowercase prose is not.
_WORDS = (
    "Customers report failed sign-ins and slow pages in several regions after the "
    "Nimbus update on 3 March 2099, while Acme engineers roll back the faulty change "
    "and Wi-Fi links drop for Worst-case users "
)
SHORT = 8  # a minimum-length text: one short word or two
#: Wide ordinary words: a loop's names must fit with these, in every theme and on a host
#: whose fallback font is wider than the Mac's.
WIDE_WORDS = ("Recommended", "Improvements", "Acknowledged", "Communicate")


def wide(length: int, offset: int = 0) -> str:
    """Wide words joined and cut to ``length`` characters."""
    words = [WIDE_WORDS[(offset + i) % len(WIDE_WORDS)] for i in range(4)]
    return " ".join(words)[:length].rstrip()


def fill(length: int, offset: int = 0) -> str:
    """``length`` characters of deterministic text; ``offset`` varies it between items."""
    words = _WORDS.split()
    start = (offset * 5) % len(words)
    text = " ".join((words[start:] + words) * (length // 40 + 2))
    return text[:length].rstrip().ljust(length, "x")


def _value(spec, *, high: bool, n: int = 0, few: bool = False, scale: float = 1.0):
    """A value for one field spec, at its cap (``high``) or its floor; ``few`` keeps lists at
    their fewest items while the text stays at its cap; ``scale`` widens each text cap (the
    composer lets text run to TEXT_SLACK times its cap)."""
    if isinstance(spec, E.Range):
        return spec.max if high else spec.min
    if isinstance(spec, E.Items):
        count = spec.max if high and not few else spec.min
        return [_value(spec.item, high=high, n=i + n, few=few, scale=scale) for i in range(count)]
    if isinstance(spec, dict):
        return _object(spec, high=high, n=n, few=few, scale=scale)
    if isinstance(spec, tuple):
        return spec[n % len(spec)]
    if spec is float:
        return 9.8
    return fill(int(spec * scale) if high else SHORT, n) if spec else fill(20 if high else SHORT, n)


def _object(fields: dict, *, high: bool, n: int = 0, few: bool = False, scale: float = 1.0) -> dict:
    out = {}
    for name, spec in fields.items():
        optional = name.endswith("?")
        if optional and not high:
            continue
        out[name.rstrip("?")] = _value(spec, high=high, n=n, few=few, scale=scale)
    return out


def _slide(kind: str, *, high: bool, few: bool = False, scale: float = 1.0) -> dict:
    fields = dict(E.COMPONENT_LIMITS[kind])
    slide = {"type": kind, "headline": fill(fields.pop("headline", E.HEADLINE_MAX) if high else SHORT)}
    slide.update(_object(fields, high=high, few=few, scale=scale))
    return slide


def max_slide(kind: str, *, few: bool = False, slack: bool = False) -> dict:
    """``kind`` with every field present at its cap and its most items (``few``: its fewest
    items, which draw larger and so are their own worst case; ``slack``: every text at the
    most the composer lets through, TEXT_SLACK times its cap, the headline excepted)."""
    slide = _slide(kind, high=True, few=few, scale=E.TEXT_SLACK_BY_TYPE.get(kind, E.TEXT_SLACK) if slack else 1.0)
    if kind == "step":
        slide.update(step_no=3, step_of=E.STEP_OF_MAX)
    elif kind == "cycle":
        slide["nodes"] = cycle_slide(E.CYCLE_POLYGON_MAX, high=True)["nodes"]
    elif kind == "roadmap":
        for lane, key in zip(slide["lanes"], E.ROADMAP_KEYS):
            lane["key"] = key
    elif kind == "readout":  # a coherent reading, with every optional part present
        slide["reading"].update(value=9.8, max=10, unit="of ten", better="lower", word="Critical")
    return slide


def min_slide(kind: str) -> dict:
    """``kind`` with only its required fields, at the fewest items and short text."""
    slide = _slide(kind, high=False)
    if kind == "step":
        slide.update(step_no=1, step_of=E.STEP_OF_MIN)
    elif kind == "cycle":
        slide["nodes"] = [{"name": fill(SHORT, i)} for i in range(E.CYCLE_MIN)]
    elif kind == "roadmap":
        for lane, key in zip(slide["lanes"], E.ROADMAP_KEYS):
            lane["key"] = key
    return slide


def cycle_slide(count: int, *, high: bool) -> dict:
    """A cycle of ``count`` nodes, text at the cap for that count (or short)."""
    name_cap, detail_cap = E.cycle_caps(count)
    nodes = [
        {"name": wide(name_cap if high else SHORT, i), "detail": fill(detail_cap if high else SHORT, i + 3)}
        for i in range(count)
    ]
    return {"type": "cycle", "headline": fill(E.HEADLINE_MAX if high else SHORT), "nodes": nodes,
            "center": wide(8) if high else None}


def step_wide() -> dict:
    """A full step of wide ordinary words: the card's text must fit (or clip, tripping the
    guard) with these in every theme and in a wider fallback font."""
    # step_of 6, not the 5 of `step_sequence`: one number would make this slide part of that
    # sequence, and its sequence-wide text size would drag the sequence down to the smallest.
    return {"type": "step", "step_no": 3, "step_of": 6, "headline": wide(28), "instruction": wide(80, 1),
            "path": [wide(14, i) for i in range(3)], "cmd": wide(60, 2), "tip": wide(50, 3),
            "prev": wide(40, 1), "next": wide(40, 2)}


def step_sequence() -> list[dict]:
    """Five steps of one sequence: slots must sit identically across all of them."""
    texts = [
        ("Open your settings", "Find the gear icon and tap it.", None, None),
        ("Go to Security", "Scroll down and open the Security section.", ["Settings", "Security", "Two-step login"], None),
        ("Pick an authenticator app", "Choose one you already have, or install a free one.", None, "Not text messages."),
        ("Scan the code", "Point your camera at the code on screen.", None, None),
        ("Enter the 6-digit code", "Type the number your app shows to finish.", None, "Save your recovery codes now."),
    ]
    out = []
    for i, (head, do, path, tip) in enumerate(texts, 1):
        slide = {"type": "step", "step_no": i, "step_of": 5, "headline": head, "instruction": do}
        if path:
            slide["path"] = path
        if tip:
            slide["tip"] = tip
        if i > 1:
            slide["prev"] = texts[i - 2][0]
        if i < 5:
            slide["next"] = texts[i][0]
        out.append(slide)
    return out
