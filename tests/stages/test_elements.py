"""T384b: the element registry derives today's slide-type fields exactly."""

from __future__ import annotations

import hashlib
import json

from pipeline import elements
from pipeline.stages import compose

# Schema key order inside a slide arm comes from a set (pre-existing, run-to-run
# unstable), so schemas are hashed with sort_keys; list order stays significant.
# Re-pinned deliberately in T408 (matrix + lists arms, facts/compare prompt wording) and T430
# (the component slide types: prompt, both schemas, and a flow's `repeat`).
# Pinned from the pre-T384b code: field order is part of the prompt/schema bytes.
_PINNED_SLIDE_TYPE_FIELDS = {
    "hook": ("sub",),
    "point": ("bullets", "stat", "sub"),
    "facts": ("rows", "left_title", "right_title", "sub"),
    "kpi": ("tiles",),
    "chart": ("series", "unit", "caption"),
    "notes": ("body", "caption"),
    "code": ("code", "lang", "caption"),
    "flow": ("steps",),
    "compare": ("rows", "left_title", "right_title"),
    "matrix": ("columns", "rows"),
    "lists": ("left_title", "right_title", "left", "right"),
    "quote": ("quote", "attribution"),
    "photo": ("caption",),
    "repo": ("owner", "name", "url", "stars", "language", "sub", "bullets", "logo"),
    "links": ("links", "sub"),
    "takeaway": ("sub",),
    "sources": ("urls",),
    "follow": ("sub",),
}

_PINNED_HASHES = {
    "SYSTEM": "9b5cf6532c2d4fa10ae139ee420b74fe7509f109301034d2f1f8fff54e20e6d3",
    "SLIDES_SCHEMA": "1137ba8d1e12affd42bc8524c1720a551075678322bdbfee0c875abc0ec0734d",
    "SLIDES_SCHEMA_FLAT": "ebb14984b0400868190f28a0b626b3ca53f1afefd6d29d615be876361d42c75d",
}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_slide_type_fields_equal_today_including_order():
    # T430: a flow may also say it repeats; the component types read the limits table.
    expected = {**_PINNED_SLIDE_TYPE_FIELDS, "flow": ("steps", "repeat"),
                **{kind: elements.component_fields(kind) for kind in elements.COMPONENT_LIMITS}}
    assert compose.SLIDE_TYPE_FIELDS == expected
    for kind, fields in _PINNED_SLIDE_TYPE_FIELDS.items():
        assert compose.SLIDE_TYPE_FIELDS[kind][:len(fields)] == fields  # tuple order, not set


def test_prompt_and_schemas_byte_identical():
    assert _sha(compose.SYSTEM) == _PINNED_HASHES["SYSTEM"]
    assert _sha(json.dumps(compose.SLIDES_SCHEMA, sort_keys=True)) == _PINNED_HASHES["SLIDES_SCHEMA"]
    assert _sha(json.dumps(compose.SLIDES_SCHEMA_FLAT, sort_keys=True)) == _PINNED_HASHES["SLIDES_SCHEMA_FLAT"]


def test_presets_only_name_known_elements():
    for kind, names in elements.PRESETS.items():
        assert set(names) <= set(elements.ELEMENTS), kind


def test_image_modes_and_bg_constants():
    assert compose.IMAGE_MODES is elements.IMAGE_MODES
    assert elements.IMAGE_MODES == ["hero", "inset", "background"]
    assert elements.BG_TONES == ("dark", "light")
