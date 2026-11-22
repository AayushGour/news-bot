"""T384f: set_background / place_image (rules-only revision ops) and the bg field's guards."""

from __future__ import annotations

import hashlib
import json

import pytest

from pipeline.revision import structural as s
from pipeline.revision.model import (
    PLAN_SCHEMA, Action, Arg, Kind, Op, OutcomeCode, Source, execution_order, ground, parse_rules,
    validate_plan,
)
from pipeline.revision.plan import system_prompt
from pipeline.revision.request import action_from_dict, action_to_dict
from pipeline.revision.text_edit import _UNSENT_FIELDS
from pipeline.stages.compose import _PREVIOUS_DECK_DROPPED_FIELDS, enumerate_claims, normalise_slides

DECK = [
    {"type": "hook", "headline": "H0", "sub": "x"},
    {"type": "point", "headline": "H1", "bullets": ["b"]},
    {"type": "point", "headline": "H2", "bullets": ["b"]},
    {"type": "point", "headline": "H3", "bullets": ["b"]},
    {"type": "takeaway", "headline": "T", "sub": "t"},
    {"type": "sources", "headline": "S", "urls": ["http://a"]},
    {"type": "follow", "headline": "F", "sub": "f"},
]
SET, PLACE = Op.SET_BACKGROUND.value, Op.PLACE_IMAGE.value


def rules(note, **kw):
    acts, explained = parse_rules(note, DECK, [], **kw)
    return [(a.op, a.slide, a.bg) for a in acts], explained


# ---- phrasings (design s.5) -------------------------------------------------

@pytest.mark.parametrize("note,want", [
    ("dark background on slide 3", [(SET, 3, "dark")]),
    ("light background for slide 2", [(SET, 2, "light")]),
    ("dark photo background on slide 1", [(SET, 1, "photo"), (SET, 1, "dark")]),
    ("remove the background on slide 2", [(SET, 2, "none")]),
    ("plain background on slide 2", [(SET, 2, "none")]),
])
def test_phrasings_produce_the_stated_actions(note, want):
    got, explained = rules(note)
    assert got == want and explained


def test_background_photo_of_x_is_a_rules_half_plus_a_remainder_for_the_planner():
    got, explained = rules("background photo of Jensen Huang on slide 1")
    assert got == [(SET, 1, "photo")] and not explained  # the planner still has "Jensen Huang"


def test_background_photo_of_x_keeps_the_planners_replace_image_grounded():
    note = "background photo of Jensen Huang on slide 1"
    rep = Action(op="replace_image", slide=1, query="Jensen Huang")
    kept, dropped = ground([rep], note, DECK)
    assert kept == [rep], dropped
    plan = validate_plan(
        {"asks": ["a"], "global": False, "actions": [
            {"op": SET, "ask": 0, "slide": 1, "bg": "photo"},
            {"op": "replace_image", "ask": 0, "slide": 1, "query": "Jensen Huang"}]}, DECK, [])
    order = [a.op for a in execution_order(plan.actions)]
    assert order == ["replace_image", SET]  # IMAGE before STRUCTURAL
    assert Kind.IMAGE.value == "image" and Kind.STRUCTURAL.value == "structural"


def test_a_remark_is_not_a_command_and_negation_is_honoured():
    assert rules("the background on slide 2 is busy") == ([], False)
    assert rules("don't make a dark background on slide 3")[0] == []


@pytest.mark.parametrize("note", ["background 2 is too busy", "make the background 3 times darker", "bg 2", "dark bg 3"])
def test_short_background_form_needs_an_attachment(note):
    assert rules(note) == ([], False)


@pytest.mark.parametrize("note", ["bg slide 3", "background 3"])
def test_caption_short_forms_with_a_photo(note):
    assert rules(note, has_attachment=True) == ([(SET, 3, "photo")], True)


def test_short_form_with_attachment_and_no_background_beats_place_image():
    assert rules("background 2", has_attachment=True)[0] == [(SET, 2, "photo")]
    assert rules("no background on slide 2", has_attachment=True)[0] == [(SET, 2, "none")]


def test_place_image_only_with_an_attachment():
    assert rules("slide 3") == ([], False)
    assert rules("slide 3", has_attachment=True) == ([(PLACE, 3, "")], True)
    assert rules("bg slide 3", has_attachment=True)[0] == [(SET, 3, "photo")]


@pytest.mark.parametrize("note", [
    "dark background on slide 99", "dark background on slide 7", "dark background on slide 0",
])
def test_hostile_slide_numbers_are_never_explained(note):
    got, explained = rules(note)
    assert not explained  # 99 / 0 out of range, 7 = code-owned closing slide: dropped by validate_plan


def test_unknown_bg_word_is_not_parsed_and_a_hostile_stored_value_is_dropped():
    assert rules("purple background on slide 3")[0] == []  # no tone word, via-form: a remark
    res = validate_plan({"asks": [], "global": False, "actions": [
        {"op": SET, "ask": 0, "slide": 3, "bg": "../../etc"}]}, DECK, [])
    assert not res.actions and res.dropped


def test_rules_only_ops_are_dropped_when_model_planned():
    a = Action(op=SET, slide=3, bg="dark")
    kept, dropped = ground([a], "dark background on slide 3", DECK)
    assert not kept and dropped


# ---- planner prompt is byte-identical ---------------------------------------

def test_planner_prompt_and_schema_unchanged():
    assert hashlib.sha256(system_prompt("n" * 16).encode()).hexdigest() == (
        "71b0357afe7c13fddee9376d55586ebb9b53be5f212e04c57ecb171887b8e21f")
    assert hashlib.sha256(json.dumps(PLAN_SCHEMA, sort_keys=True).encode()).hexdigest() == (
        "70f1d6032cd92421b13863625e25c220349fbbf7588563bf23b141451801d9d9")
    assert Arg.BG.value not in PLAN_SCHEMA["properties"]["actions"]["items"]["properties"]


def test_new_ops_are_rules_only_structural():
    for op in (SET, PLACE):
        from pipeline.revision.model import ACTION_SPECS
        assert ACTION_SPECS[op].source is Source.RULES and ACTION_SPECS[op].kind is Kind.STRUCTURAL


def test_action_roundtrips_bg():
    a = Action(op=SET, slide=3, bg="dark", ask=0)
    assert action_from_dict(action_to_dict(a)) == a


# ---- executors --------------------------------------------------------------

@pytest.fixture
def media(tmp_path):
    root = tmp_path / "media"
    (root / "1").mkdir(parents=True)
    return root


def photo(media, name="a.jpg"):
    p = media / "1" / name
    p.write_bytes(b"x")
    return str(p.resolve())


def deck(**slide2):
    d = [dict(x) for x in DECK]
    d[2].update(slide2)
    return s.Deck.of(d)


def A(op, slide, bg=""):
    return Action(op=op, slide=slide, bg=bg)


def test_tone_sets_bg_and_is_idempotent(media):
    st = s.set_background(deck(), A(SET, 3, "dark"), media_root=media)
    assert st.outcome.code is OutcomeCode.APPLIED and st.deck.slides[2]["bg"] == {"tone": "dark"}
    again = s.set_background(st.deck, A(SET, 3, "dark"), media_root=media)
    assert again.outcome.code is OutcomeCode.UNCHANGED
    light = s.set_background(st.deck, A(SET, 3, "light"), media_root=media)
    assert light.deck.slides[2]["bg"] == {"tone": "light"}


def test_photo_prefers_attachment_then_own_image_then_pool(media):
    att, own, pool_img = photo(media, "att.jpg"), photo(media, "own.jpg"), photo(media, "pool.jpg")
    pool = [{"path": pool_img, "usable": "hero"}]
    d = deck(image=own, image_mode="inset")
    st = s.set_background(d, A(SET, 3, "photo"), media_root=media, attachment=att, pool=pool)
    assert st.deck.slides[2]["bg"]["image"] == att and st.deck.slides[2]["image"] == own
    st = s.set_background(d, A(SET, 3, "photo"), media_root=media, pool=pool)
    slide = st.deck.slides[2]
    assert slide["bg"]["image"] == own and "image" not in slide and "image_mode" not in slide
    st = s.set_background(deck(), A(SET, 3, "photo"), media_root=media, pool=pool)
    assert st.deck.slides[2]["bg"]["image"] == pool_img


def test_photo_pool_skips_used_and_unrated_images_then_not_found(media):
    used, inset = photo(media, "used.jpg"), photo(media, "inset.jpg")
    d = deck()
    d = s.Deck.of([*d.slides[:1], {**d.slides[1], "image": used, "image_mode": "inset"}, *d.slides[2:]])
    pool = [{"path": used, "usable": "hero"}, {"path": inset, "usable": "inset"}]
    st = s.set_background(d, A(SET, 3, "photo"), media_root=media, pool=pool)
    assert st.outcome.code is OutcomeCode.NOT_FOUND and st.outcome.reason == s.REASON_NO_BG_PHOTO
    assert st.deck is d


def test_a_photo_slides_only_picture_is_not_moved_to_the_backdrop(media):
    own = photo(media, "own.jpg")
    d = s.Deck.of([*DECK[:2], {"type": "photo", "headline": "P", "image": own}, *DECK[3:]])
    st = s.set_background(d, A(SET, 3, "photo"), media_root=media)
    assert st.outcome.code is OutcomeCode.NOT_FOUND and st.deck.slides[2]["image"] == own


def test_none_removes_bg_and_legacy_backdrop(media):
    own = photo(media)
    d = deck(bg={"tone": "dark", "image": own}, image=own, image_mode="background")
    st = s.set_background(d, A(SET, 3, "none"), media_root=media)
    assert st.outcome.code is OutcomeCode.APPLIED
    assert not {"bg", "image", "image_mode"} & set(st.deck.slides[2])
    assert s.set_background(st.deck, A(SET, 3, "none"), media_root=media).outcome.code is OutcomeCode.UNCHANGED


def test_none_keeps_an_inset_image(media):
    own = photo(media)
    st = s.set_background(deck(image=own, image_mode="inset", bg={"tone": "dark"}), A(SET, 3, "none"), media_root=media)
    assert st.deck.slides[2]["image"] == own and "bg" not in st.deck.slides[2]


def test_closing_missing_and_hostile_targets(media):
    assert s.set_background(deck(), A(SET, 6, "dark"), media_root=media).outcome.code is OutcomeCode.REFUSED_INVARIANT
    assert s.set_background(deck(), A(SET, 99, "dark"), media_root=media).outcome.code is OutcomeCode.NOT_FOUND
    assert s.set_background(deck(), A(SET, 3, "evil"), media_root=media).outcome.code is OutcomeCode.DROPPED_INVALID


def test_place_image_uses_attachment_with_default_mode(media):
    att = photo(media)
    st = s.place_image(deck(), A(PLACE, 3), media_root=media, attachment=att)
    assert st.outcome.code is OutcomeCode.APPLIED
    assert (st.deck.slides[2]["image"], st.deck.slides[2]["image_mode"]) == (att, "inset")
    hook = s.place_image(deck(), A(PLACE, 1), media_root=media, attachment=att)
    assert hook.deck.slides[0]["image_mode"] == "background"
    keep = s.place_image(deck(image_mode="hero"), A(PLACE, 3), media_root=media, attachment=att)
    assert keep.deck.slides[2]["image_mode"] == "hero"
    assert s.place_image(st.deck, A(PLACE, 3), media_root=media, attachment=att).outcome.code is OutcomeCode.UNCHANGED


def test_place_image_without_or_with_hostile_attachment_writes_nothing(media, tmp_path):
    outside = tmp_path / "secret.jpg"
    outside.write_bytes(b"x")
    link = media / "1" / "link.jpg"
    link.symlink_to(outside)
    d = deck()
    for bad in (None, "", "rel/a.jpg", str(outside), str(media / ".." / "secret.jpg"), str(link),
                str(media / "1"), str(media / "1" / "missing.jpg")):
        st = s.place_image(d, A(PLACE, 3), media_root=media, attachment=bad)
        assert st.outcome.code is OutcomeCode.NOT_FOUND and st.outcome.reason == s.REASON_NO_ATTACHMENT, bad
        assert st.deck is d
        st = s.set_background(d, A(SET, 3, "photo"), media_root=media, attachment=bad)
        assert st.outcome.code is OutcomeCode.NOT_FOUND, bad


def test_inputs_are_not_mutated(media):
    d = deck(image=photo(media), image_mode="inset")
    before = json.dumps(d.slides, sort_keys=True)
    s.set_background(d, A(SET, 3, "photo"), media_root=media)
    assert json.dumps(d.slides, sort_keys=True) == before


# ---- bg is operator-only ------------------------------------------------------

def test_bg_guards_everywhere():
    assert "bg" in _UNSENT_FIELDS and "bg" in _PREVIOUS_DECK_DROPPED_FIELDS
    slides = [{"type": "point", "headline": "H", "bullets": ["b"], "bg": {"tone": "dark", "image": "/x/y.jpg"}}]
    assert "bg" not in normalise_slides(slides)[0]
    claims = enumerate_claims([{"type": "point", "headline": "H", "bullets": ["b"], "bg": {"tone": "dark 99%"}}], "")
    assert not any("dark" in c["text"] for c in claims)


def test_text_edit_keeps_bg_and_never_takes_it_from_the_model():
    from pipeline.revision.text_edit import _finish
    orig = {"type": "point", "headline": "H", "bullets": ["b"], "bg": {"tone": "dark"}}
    kept = _finish({"type": "point", "headline": "H2", "bullets": ["c"], "bg": {"tone": "light"}}, orig, "point")
    assert kept["bg"] == {"tone": "dark"} and kept["headline"] == "H2"
    fresh = _finish({"type": "point", "headline": "H2", "bullets": ["c"], "bg": {"tone": "light"}}, None, "point")
    assert "bg" not in fresh


async def test_execute_round_runs_background_after_image_ops(media):
    from types import SimpleNamespace

    from pipeline.revision.execute import execute_round
    att = photo(media)
    settings = SimpleNamespace(media_dir=media)
    item = SimpleNamespace(source="channel", research=[], extracted={})
    acts = [A(SET, 3, "dark"), A(PLACE, 3)]
    res = await execute_round(
        acts, item=item, deck=deck(), caption="", theme_pin=None, note="n", llm=None, http=None,
        settings=settings, themes=[], attachment=att,
    )
    assert [o.code for o in res.outcomes] == [OutcomeCode.APPLIED] * 2
    assert res.deck.slides[2]["bg"] == {"tone": "dark"} and res.deck.slides[2]["image"] == att
    assert 2 in res.targeted


def test_a_slide_named_only_in_a_background_phrase_is_not_also_edited():
    note = "dark background on slide 3 and shorten slide 4"
    edit3, edit4 = Action(op="edit_slide", slide=3, instruction="x"), Action(op="edit_slide", slide=4, instruction="x")
    kept, dropped = ground([edit3, edit4], note, DECK)
    assert kept == [edit4] and dropped[0].reason.value == "consumed_by_rules"


def test_a_pronoun_after_a_background_phrase_points_back_at_its_slide():
    edit3 = Action(op="edit_slide", slide=3, instruction="x")
    kept, _ = ground([edit3], "dark background on slide 3, and make it punchier", DECK)
    assert kept == [edit3]


async def test_failed_search_does_not_make_the_old_image_the_backdrop(media):
    from types import SimpleNamespace

    from pipeline.revision.execute import execute_round
    own = photo(media)
    d = deck(image=own, image_mode="inset")
    from pipeline.models import Item, Status
    item = Item(id=7, source="channel", status=Status.AWAITING_APPROVAL, raw_text="r", research=[])
    settings = SimpleNamespace(media_dir=media, searxng_url="http://x")

    async def no_hits(*_a, **_k):
        return []
    import pipeline.revision.fetch as fetch
    orig, fetch.image_search = fetch.image_search, no_hits
    try:
        res = await execute_round(
            [Action(op="replace_image", slide=3, query="X"), A(SET, 3, "photo")], item=item, deck=d,
            caption="", theme_pin=None, note="n", llm=None, http=None, settings=settings, themes=[],
        )
    finally:
        fetch.image_search = orig
    assert [o.code for o in res.outcomes] == [OutcomeCode.NOT_FOUND] * 2
    assert res.outcomes[1].reason == s.REASON_NO_BG_PHOTO
    assert res.deck.slides[2]["image"] == own and "bg" not in res.deck.slides[2]
