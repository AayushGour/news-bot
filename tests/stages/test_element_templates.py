"""T384c: the element registry and the element/preset templates stay in sync."""

from __future__ import annotations

import re
from pathlib import Path

from pipeline.elements import ELEMENTS, PRESETS

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
# Elements drawn by another element's macro: the logo is repo_card's header image.
_DRAWN_BY = {"logo": "repo_card"}
# A preset may draw an element through a variant macro (compare's two-column table).
_VARIANT = {("compare", "table"): "versus"}


def test_every_element_has_a_macro():
    macros = set(
        re.findall(r"{% macro (\w+)\(", (TEMPLATES / "elements.html.j2").read_text())
    )
    assert {_DRAWN_BY.get(el, el) for el in ELEMENTS} <= macros


def test_every_preset_template_calls_its_elements():
    for slide_type, elements in PRESETS.items():
        text = (TEMPLATES / "slides" / f"{slide_type}.html.j2").read_text()
        for el in elements:
            macro = _VARIANT.get((slide_type, el), _DRAWN_BY.get(el, el))
            assert f"el.{macro}(" in text, (slide_type, el)
