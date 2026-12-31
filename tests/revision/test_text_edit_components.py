"""T430: revising a deck that holds component slides: edits stay true, sequences stay numbered."""

from __future__ import annotations

import copy
import json

import pytest

from pipeline.models import Item, Status
from pipeline.revision import structural as s
from pipeline.revision import text_edit as te
from pipeline.revision.model import Action, OutcomeCode
from pipeline.elements import COMPONENT_TYPES, slide_strings
from tests.component_decks import max_slide, min_slide

KINDS = sorted(set(COMPONENT_TYPES) - {"step"})


def _item(slides, **kw):
    base = dict(id=1, source="channel", status=Status.COMPOSED, raw_text="", caption="", research=[],
                slides=copy.deepcopy(slides))
    base.update(kw)
    return Item(**base)


def _act(slide=1, instruction="tweak the headline"):
    return Action(op="edit_slide", ask=0, slide=slide, instruction=instruction)


@pytest.mark.parametrize("kind", sorted(COMPONENT_TYPES))
@pytest.mark.parametrize("maker", [max_slide, min_slide])
async def test_an_identity_ish_edit_of_every_component_applies_and_an_unchanged_reply_is_unchanged(
        fake_llm, kind, maker):
    slide = maker(kind)
    if kind == "readout":
        slide["reading"].setdefault("value", 41)  # a reading with neither value nor word is no readout
    it = _item([slide])
    # every figure and name is "in the source", every command a whole line of it
    material = json.dumps(slide, ensure_ascii=False) + "\n" + "\n".join(slide_strings(slide))
    fake_llm.queue({**slide, "headline": f"{slide['headline'][:20]}!"})
    new, out = await te.edit_slide(fake_llm, it, it.slides, _act(), material)
    assert out.code is OutcomeCode.APPLIED, out.reason
    assert new["type"] == kind and new["headline"].endswith("!")
    fake_llm.queue(slide)
    new, out = await te.edit_slide(fake_llm, it, it.slides, _act(), material)
    assert new is None and out.code is OutcomeCode.UNCHANGED


async def test_an_edit_cannot_renumber_a_step(fake_llm):
    slide = min_slide("step")
    it = _item([slide])
    material = json.dumps(slide)
    fake_llm.queue({**slide, "headline": "Changed", "step_no": 2, "step_of": 7})
    new, out = await te.edit_slide(fake_llm, it, it.slides, _act(), material)
    assert out.code is OutcomeCode.APPLIED
    assert (new["step_no"], new["step_of"]) == (slide["step_no"], slide["step_of"])


async def test_an_edit_may_not_add_a_command_the_source_does_not_state(fake_llm):
    slide = {**min_slide("howto"), "steps": [{"do": "Install it"}, {"do": "Run it"}, {"do": "Check it"}]}
    it = _item([slide])
    material = json.dumps(slide)
    edited = {**slide, "steps": [{"do": "Install it", "cmd": "sudo rm -rf /"}, *slide["steps"][1:]]}
    fake_llm.queue_each([edited, edited])
    new, out = await te.edit_slide(fake_llm, it, it.slides, _act(), material)
    assert new is None  # the invented command is removed as the edit is settled: nothing is left to apply
    assert out.code in (OutcomeCode.UNCHANGED, OutcomeCode.REJECTED_INTEGRITY)


async def test_an_edit_may_not_invent_a_myth(fake_llm):
    slide = min_slide("mythbust")
    it = _item([slide])
    material = json.dumps(slide)
    edited = {**slide, "pairs": [{"myth": "The moon is hollow", "fact": slide["pairs"][0]["fact"]}, slide["pairs"][1]]}
    fake_llm.queue_each([edited, edited])
    new, out = await te.edit_slide(fake_llm, it, it.slides, _act(), material)
    assert new is None and out.code is OutcomeCode.REJECTED_INTEGRITY


def test_a_new_slide_may_be_any_component_but_a_lone_step():
    assert "step" not in te.ADDABLE_TYPES
    assert set(te.ADDABLE_TYPES) >= set(KINDS)
    assert all(k in te.SYSTEM_ADD for k in KINDS)


# ------------------------------------------------------------------ a step sequence survives removal and reorder


CTX = {"is_dm": False, "source_urls": []}


def _steps(n):
    return [{"type": "step", "headline": f"S{i}", "step_no": i, "step_of": n, "instruction": f"do {i}"}
            for i in range(1, n + 1)]


def _deck(n=4):
    pre = [{"type": "hook", "headline": "H", "sub": "x"}]
    post = [{"type": "takeaway", "headline": "T", "sub": "x"}, {"type": "follow", "headline": "F", "sub": "x"}]
    return s.Deck.of([*pre, *_steps(n), *post])


def _numbers(deck):
    return [(x["step_no"], x["step_of"]) for x in deck.slides if x["type"] == "step"]


@pytest.mark.parametrize("which, left", [(2, [(1, 3), (2, 3), (3, 3)]), (1, [(1, 3), (2, 3), (3, 3)]),
                                          (4, [(1, 3), (2, 3), (3, 3)])])
def test_removing_one_step_renumbers_the_rest(which, left):
    step = s.remove_slide(_deck(), Action(op="remove_slide", slide=which + 1), **CTX)
    assert step.outcome.code is OutcomeCode.APPLIED
    assert _numbers(step.deck) == left
    assert [x["headline"] for x in step.deck.slides if x["type"] == "step"] == [
        f"S{i}" for i in range(1, 5) if i != which]


def test_removing_down_to_one_step_leaves_a_plain_slide_with_its_facts():
    deck = _deck(2)
    step = s.remove_slide(deck, Action(op="remove_slide", slide=2), **CTX)
    lone = step.deck.slides[1]
    assert lone["type"] == "point" and lone["headline"] == "S2" and lone["bullets"] == ["do 2"]


def test_moving_a_step_renumbers_by_its_new_place():
    deck = _deck(3)
    out = s.reorder(deck, Action(op="reorder", order=[1, 4, 3, 2, 5, 6]), **CTX)
    assert out.outcome.code is OutcomeCode.APPLIED
    steps = [x for x in out.deck.slides if x["type"] == "step"]
    assert [(x["headline"], x["step_no"]) for x in steps] == [("S3", 1), ("S2", 2), ("S1", 3)]


def test_slides_of_a_stored_deck_without_components_are_untouched_by_the_repair():
    plain = s.Deck.of([{"type": "hook", "headline": "H", "sub": "x"}, {"type": "point", "headline": "P", "bullets": ["b"]},
                       {"type": "point", "headline": "Q", "bullets": ["b"]}, {"type": "follow", "headline": "F", "sub": "x"}])
    out = s.remove_slide(plain, Action(op="remove_slide", slide=3), **CTX)
    assert [x["headline"] for x in out.deck.slides] == ["H", "P", "F"]

