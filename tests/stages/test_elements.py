"""T384b: the element registry derives today's slide-type fields exactly."""

from __future__ import annotations

import hashlib
import json

from pipeline import elements
from pipeline.stages import compose

# Schema key order inside a slide arm comes from a set (pre-existing, run-to-run
# unstable), so schemas are hashed with sort_keys; list order stays significant.
# Re-pinned deliberately in T408 (matrix + lists arms, facts/compare prompt wording).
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
    "SYSTEM": "3f37d48356651c58f5daaf9da61553b426d072aed67e0db42a4d6ac5f81f09de",
    "SLIDES_SCHEMA": "289265e826563a0bad8a1a8809cb36dfff1a2c5d8bf0d7d3ab053f4e8a7e368f",
    "SLIDES_SCHEMA_FLAT": "d258fa3f183bd4d3df6d0f644346d70cca5300125d492d13b1b7345e36189b54",
}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_slide_type_fields_equal_today_including_order():
    assert compose.SLIDE_TYPE_FIELDS == _PINNED_SLIDE_TYPE_FIELDS
    for kind, fields in _PINNED_SLIDE_TYPE_FIELDS.items():
        assert compose.SLIDE_TYPE_FIELDS[kind] == fields  # tuple order, not set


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
