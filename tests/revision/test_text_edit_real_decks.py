"""T298 D1 audit: every slide type in real decks survives an identity-ish edit.

Cases are frozen in tests/fixtures/t298_real_decks.json (real decks, local paths
replaced by placeholders; rebuilt only by scripts/build_t298_fixture.py). The tests
never read the live database. For each real slide: reply = the original minus the
fields the model never sees, headline tweaked -> APPLIED; reply = the original
unchanged -> UNCHANGED. Pre-existing flaws in the stored slide (legacy headline-only
slides, a body CTA, unbacked payloads) must not be blamed on the edit.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from pipeline.models import Item, Status
from pipeline.revision import text_edit as te
from pipeline.revision.model import Action, OutcomeCode
from pipeline.deck_shape import LEGACY_SLIDE_TYPES
from pipeline.elements import COMPONENT_TYPES, MIN_ITEMS
from pipeline.rich_text import migrate_slide
from pipeline.stages.compose import REQUIRED_BODY_FIELDS

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "t298_real_decks.json"
DECKS = json.loads(FIXTURE.read_text())


# Stored decks predate the component types; those are covered by tests/revision/test_text_edit_components.py.
TYPES = sorted(set(REQUIRED_BODY_FIELDS) - set(LEGACY_SLIDE_TYPES) - set(COMPONENT_TYPES))


def _cases(kind):
    # T362: the fixture predates "notes"; its legacy "code" slides are edited as notes.
    return [
        (d["id"], d["slides"], i) for d in DECKS for i in d["idx"]
        if migrate_slide(d["slides"][i]).get("type") == kind
        # A compare under the row floor predates it and is edited into a point
        # (test_edit_of_a_legacy_thin_compare_becomes_a_point covers that).
        and not (kind == "compare" and len(d["slides"][i]["rows"]) < MIN_ITEMS[("compare", "rows")])
    ]


def test_fixture_covers_every_slide_type():
    assert {k for k in TYPES if not _cases(k)} == set()


@pytest.mark.parametrize("kind", TYPES)
async def test_identity_ish_edit_of_real_slides_applies(fake_llm, kind):
    cases = _cases(kind)
    assert cases, f"fixture has no {kind} slide"
    for iid, slides, idx in cases:
        it = Item(id=iid, source="channel", status=Status.COMPOSED, raw_text="", caption="", research=[],
                  slides=copy.deepcopy(slides))
        raw = copy.deepcopy(it.slides[idx])
        orig = migrate_slide(raw)
        material = json.dumps(orig, ensure_ascii=False)  # every figure/quote already "in the source"
        model_view = {k: v for k, v in orig.items() if k not in te._UNSENT_FIELDS}
        act = Action(op="edit_slide", ask=0, slide=idx + 1, instruction="tweak the headline")

        fake_llm.queue(model_view | {"headline": f"{orig['headline']}!"})
        new, out = await te.edit_slide(fake_llm, it, it.slides, act, material)
        assert out.code is OutcomeCode.APPLIED, (kind, iid, idx, out.reason)
        assert new["headline"].endswith("!") and new["type"] == kind
        for k in te._UNSENT_FIELDS:
            assert (k in new) == (k in orig) and new.get(k) == orig.get(k), (kind, iid, idx, k)
        assert it.slides[idx] == raw

        fake_llm.queue(model_view)
        new, out = await te.edit_slide(fake_llm, it, it.slides, act, material)
        assert new is None and out.code is OutcomeCode.UNCHANGED, (kind, iid, idx, out.reason)


async def test_edit_of_a_legacy_thin_compare_becomes_a_point(fake_llm):
    """A stored compare under the row floor (it predates the rule) is shown as a
    point once edited, the same as compose would ship it now."""
    iid, slides, idx = next(
        (d["id"], d["slides"], i) for d in DECKS for i in d["idx"]
        if d["slides"][i].get("type") == "compare"
        and len(d["slides"][i]["rows"]) < MIN_ITEMS[("compare", "rows")]
    )
    it = Item(id=iid, source="channel", status=Status.COMPOSED, raw_text="", caption="", research=[],
              slides=copy.deepcopy(slides))
    orig = migrate_slide(copy.deepcopy(it.slides[idx]))
    material = json.dumps(orig, ensure_ascii=False)
    fake_llm.queue({k: v for k, v in orig.items() if k not in te._UNSENT_FIELDS} | {"headline": "Edited"})
    act = Action(op="edit_slide", ask=0, slide=idx + 1, instruction="tweak the headline")
    new, out = await te.edit_slide(fake_llm, it, it.slides, act, material)
    assert out.code is OutcomeCode.APPLIED, out.reason
    assert new["type"] == "point" and len(new["bullets"]) == len(orig["rows"])
