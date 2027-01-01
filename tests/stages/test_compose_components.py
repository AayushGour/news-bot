"""T430: the composer can choose the component slide types, and chooses them safely."""

from __future__ import annotations

import copy
import json
import logging

import jsonschema
import pytest

from pipeline.conversation import NeedsInput
from pipeline.errors import Retryable
from pipeline.elements import COMPONENT_LIMITS, COMPONENT_TYPES, FLOW_REPEAT_LIMITS
from pipeline.models import Item, Status
from pipeline.stages import compose as C
from pipeline.stages.compose import (
    SLIDE_TYPE_FIELDS,
    SLIDES_SCHEMA,
    SLIDES_SCHEMA_FLAT,
    SYSTEM,
    compose,
    enumerate_claims,
    is_body_cta,
    list_items,
    normalise_slides,
)
from pipeline.component_clean import plain_slide
from tests.component_decks import max_slide, min_slide

HOOK = {"type": "hook", "headline": "H", "sub": "s"}
TAIL = {"type": "follow", "headline": "F", "sub": "s"}
ITEM_SCHEMA = SLIDES_SCHEMA["properties"]["slides"]["items"]
FLAT_ITEM = SLIDES_SCHEMA_FLAT["properties"]["slides"]["items"]
KINDS = sorted(COMPONENT_TYPES)


def _norm(*slides):
    return normalise_slides([HOOK, *slides, TAIL])[1:-1]


def _valid(slide: dict) -> None:
    jsonschema.validate(slide, ITEM_SCHEMA, cls=jsonschema.Draft7Validator)
    jsonschema.validate(slide, FLAT_ITEM, cls=jsonschema.Draft7Validator)


# ------------------------------------------------------------------ schema and prompt


@pytest.mark.parametrize("kind", KINDS)
def test_the_schema_accepts_a_full_and_a_minimal_slide_of_every_component(kind):
    _valid(max_slide(kind))
    _valid(min_slide(kind))


@pytest.mark.parametrize("kind", KINDS)
def test_the_schema_refuses_a_bare_headline_a_stray_field_and_a_missing_required_field(kind):
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"type": kind, "headline": "H"}, ITEM_SCHEMA, cls=jsonschema.Draft7Validator)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**min_slide(kind), "bullets": ["x"]}, ITEM_SCHEMA, cls=jsonschema.Draft7Validator)
    for name in [n for n in COMPONENT_LIMITS[kind] if not n.endswith("?") and n != "headline"]:
        slide = {k: v for k, v in min_slide(kind).items() if k != name}
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(slide, ITEM_SCHEMA, cls=jsonschema.Draft7Validator)


def test_the_schema_counts_come_from_the_limits_table():
    events = COMPONENT_LIMITS["timeline"]["events"]
    props = C._slide_variant("timeline")["properties"]["events"]
    assert (props["minItems"], props["maxItems"]) == (events.min, events.max)
    step = C._slide_variant("step")["properties"]
    assert (step["step_of"]["minimum"], step["step_of"]["maximum"]) == (2, 8)


def test_a_cycle_may_be_written_up_to_the_longest_loop_and_not_beyond():
    nodes = lambda n: [{"name": f"n{i}"} for i in range(n)]  # noqa: E731
    _valid({"type": "cycle", "headline": "L", "nodes": nodes(FLOW_REPEAT_LIMITS["steps"].max)})
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"type": "cycle", "headline": "L", "nodes": nodes(13)}, ITEM_SCHEMA,
                            cls=jsonschema.Draft7Validator)


def test_a_flow_may_say_it_repeats():
    assert "repeat" in SLIDE_TYPE_FIELDS["flow"]
    _valid({"type": "flow", "headline": "F", "steps": [{"label": "a"}] * 3, "repeat": True})


def test_the_prompt_names_every_type_with_its_caps_and_says_when_not_to_force_it():
    for kind in COMPONENT_TYPES:
        assert f'- "{kind}":' in SYSTEM
    assert "never force one" in SYSTEM and "never pad" in SYSTEM
    assert "<<" not in SYSTEM
    # a number in the table is a number in the prompt
    assert "events 3-5 x {when 30, what 70}" in SYSTEM and "instruction 80" in SYSTEM


def test_the_flat_schema_stays_small():
    assert len(json.dumps(SLIDES_SCHEMA_FLAT)) < 3500


# ------------------------------------------------------------------ clean decks pass through


@pytest.mark.parametrize("kind", [k for k in KINDS if k not in ("step", "cycle")])
def test_a_slide_inside_every_limit_is_kept_exactly(kind):
    for slide in (max_slide(kind), min_slide(kind)):
        assert _norm(slide) == [slide]


def test_a_full_cycle_keeps_every_node_and_a_full_step_loses_only_its_tip():
    cycle = max_slide("cycle")
    assert _norm(cycle) == [cycle]
    step = max_slide("step")
    kept = _norm(step, {**step, "step_no": 4})  # two steps of an 8-step sequence
    assert all(k in kept[0] for k in ("path", "cmd")) and "tip" not in kept[0]


# ------------------------------------------------------------------ nothing vanishes


def test_a_timeline_over_its_maximum_is_split_and_every_event_survives():
    events = [{"when": str(2000 + i), "what": f"event {i}"} for i in range(7)]
    parts = _norm({"type": "timeline", "headline": "History", "events": events})
    assert [p["headline"] for p in parts] == ["History", "History (cont.)"]
    assert [e for p in parts for e in p["events"]] == events
    assert all(len(p["events"]) >= COMPONENT_LIMITS["timeline"]["events"].min for p in parts)


def test_a_split_howto_keeps_its_needs_first_and_its_done_line_last():
    steps = [{"do": f"do {i}"} for i in range(7)]
    parts = _norm({"type": "howto", "headline": "Setup", "needs": ["A"], "steps": steps, "done": "All set"})
    assert [e for p in parts for e in p["steps"]] == steps
    assert "needs" in parts[0] and "needs" not in parts[1]
    assert "done" not in parts[0] and parts[1]["done"] == "All set"


def test_a_loop_of_twelve_is_a_repeating_flow_and_says_its_details_are_not_drawn(caplog):
    caplog.set_level(logging.WARNING)
    out = _norm({"type": "cycle", "headline": "Loop", "nodes": [{"name": f"S{i}", "detail": "d"} for i in range(12)]})
    assert out[0]["type"] == "flow" and out[0]["repeat"] is True and len(out[0]["steps"]) == 12
    assert "12 detail(s) not shown" in caplog.text


def test_a_loop_over_twelve_becomes_plain_flows_that_carry_every_step():
    steps = [{"name": f"S{i}"} for i in range(14)]
    out = _norm({"type": "cycle", "headline": "Loop", "nodes": steps})
    assert [s["type"] for s in out] == ["flow"] * len(out) and len(out) >= 2
    assert [s["label"] for part in out for s in part["steps"]] == [f"S{i}" for i in range(14)]
    assert all("repeat" not in part and len(part["steps"]) >= 3 for part in out)


def test_a_flow_marked_to_repeat_with_few_steps_is_a_cycle():
    flow = {"type": "flow", "headline": "L", "repeat": "true", "steps": [{"label": f"s{i}"} for i in range(4)]}
    assert _norm(flow)[0]["type"] == "cycle"


def test_a_plain_flow_is_unchanged_by_the_loop_rules():
    flow = {"type": "flow", "headline": "F", "steps": [{"label": f"s{i}", "detail": "d"} for i in range(4)]}
    assert _norm(flow) == [{**flow, "steps": [{"label": f"s{i}", "detail": "d"} for i in range(4)]}]


@pytest.mark.parametrize("raw", [
    {"type": "mythbust", "headline": "M", "pairs": [{"myth": "a", "fact": "b"}]},
    {"type": "timeline", "headline": "T", "events": [{"when": "2020", "what": "a"}]},
    {"type": "picks", "headline": "P", "picks": "none"},
    {"type": "qa", "headline": "Q", "pairs": [None, 4]},
    {"type": "cycle", "headline": "L", "nodes": [{"name": "a"}, {"name": "b"}]},
])
def test_a_component_that_cannot_be_drawn_is_a_plain_point_with_its_facts(raw):
    from pipeline.stages.compose import settle_components
    out, _ = settle_components(_norm(raw), json.dumps(raw))  # the source is asked first, then plain text
    if not out:  # nothing but junk to keep
        assert raw["type"] in ("picks", "qa")
        return
    assert out[0]["type"] == "point" and out[0]["bullets"] and out[0]["headline"] == raw["headline"]


def test_a_gap_in_a_sequence_is_never_renumbered_away_by_the_cleaning():
    steps = [{"type": "step", "headline": f"S{n}", "step_no": n, "step_of": 5, "instruction": "do it"}
             for n in (1, 2, 4, 5)]
    out = _norm(*steps)
    assert [(s["step_no"], s["step_of"]) for s in out] == [(1, 5), (2, 5), (4, 5), (5, 5)]


# ------------------------------------------------------------------ headline counts


def test_a_headline_counting_the_picks_is_corrected_when_two_of_them_were_unusable():
    picks = [{"name": f"Tool {i}", "what": "does a thing"} for i in range(3)] + [None, 7]
    out = _norm({"type": "picks", "headline": "5 tools worth it", "picks": picks})
    assert len(out[0]["picks"]) == 3 and out[0]["headline"] == "3 tools worth it"


# ------------------------------------------------------------------ list posts


def test_a_component_is_never_a_list_item():
    slides = [HOOK, {"type": "repo", "headline": "r", "name": "r"}, max_slide("picks"), max_slide("qa"), TAIL]
    assert [s["type"] for s in list_items(slides)] == ["repo"]


async def test_a_list_deck_drops_the_components_a_model_adds(fake_llm, settings):
    repos = [{"type": "repo", "headline": f"r{i}", "name": f"r{i}", "sub": "s"} for i in range(3)]
    picks = {"type": "picks", "headline": "Top picks",  # backed by the notes, so only the list rule can remove it
             "picks": [{"name": f"r{i}", "what": "a tool"} for i in range(3)]}
    doc = {"slides": [HOOK, *repos, picks, TAIL], "caption": "c", "hashtags": ["a"]}
    fake_llm.queue(doc)
    fake_llm.queue_each([doc] * 3)
    item = Item(id=1, source="channel", status=Status.SYNTHESIZED, raw_text="n", intent="list", brief="b",
                research=[{"name": f"r{i}", "claim": f"r{i}", "url": f"https://github.com/o/r{i}",
                           "sources": [f"https://github.com/o/r{i}"]} for i in range(3)])
    fields = await compose(item, fake_llm, settings)
    kinds = [s["type"] for s in fields["slides"]]
    assert "picks" not in kinds and kinds.count("repo") == 3
    assert "component slides (step, picks...)" in fake_llm.calls[0].user  # the model is told, too


# ------------------------------------------------------------------ the text walkers see nested fields


def test_a_call_to_action_hidden_in_a_nested_field_is_found():
    slide = {**min_slide("picks"), "picks": [{"name": "A", "what": "Follow for more"}] * 3}
    assert is_body_cta(slide)
    assert not is_body_cta(min_slide("picks"))


def test_the_deck_text_the_coverage_judge_reads_includes_nested_fields():
    slide = {**min_slide("timeline"), "events": [{"when": "1999", "what": "Quantum thing"}] * 3}
    assert "Quantum thing" in C._deck_text([slide])[0]


def test_the_reader_text_for_internal_wording_sees_nested_fields():
    slide = {**min_slide("qa"), "pairs": [{"q": "Why?", "a": "The post says it works."}] * 2}
    assert any("The post says" in t for t in C._reader_text([slide], {}))


def test_every_claim_in_a_component_is_enumerated_without_python_reprs():
    slide = {**min_slide("roadmap"), "lanes": [
        {"key": "now", "label": "Now", "items": ["Ship A", "Ship B"]},
        {"key": "next", "label": "Next", "items": ["Ship C"]}]}
    texts = [c["text"] for c in enumerate_claims([slide], "")]
    assert any("Ship A — Ship B" in t for t in texts)
    assert not any("[" in t or "{" in t for t in texts)


def test_step_numbers_are_not_claims():
    fields = {c["field"] for c in enumerate_claims([max_slide("step")], "")}
    assert "step_no" not in fields and "step_of" not in fields and "instruction" in fields


# ------------------------------------------------------------------ the sources back what a slide says


def _item(research_text: str, source: str = "channel", **kw) -> Item:
    return Item(id=1, source=source, status=Status.SYNTHESIZED, raw_text=research_text,
                brief="THE BRIEF", research=[{"claim": research_text, "sources": ["https://a.example/1"]}], **kw)


def _doc(*slides, caption="A caption."):
    return {"slides": [HOOK, *slides, {"type": "takeaway", "headline": "T", "sub": "s"}],
            "caption": caption, "hashtags": ["a"]}


STEPS = [{"type": "howto", "headline": "Install", "steps": [
    {"do": "Install the tool", "cmd": "pip install ember"}, {"do": "Run it", "cmd": "ember run"},
    {"do": "Check output"}]}]


async def test_an_invented_command_is_removed_and_the_rest_of_the_slide_ships(fake_llm, settings, caplog):
    caplog.set_level(logging.WARNING)
    src = "To start, run `pip install ember` and then check the output."
    fake_llm.queue_each([_doc(*STEPS)] * 4)
    fields = await compose(_item(src), fake_llm, settings)
    assert "howto" not in [s["type"] for s in fields["slides"]]  # a step lost its command: said, as a plain slide
    plain = next(s for s in fields["slides"] if s["headline"].startswith("Install"))
    assert plain["headline"].endswith("(partial)") and "pip install ember" in str(plain)
    assert "ember run" not in str(plain) and "ember run" in caplog.text  # logged, not silent


async def test_an_invented_figure_is_sent_back_once_and_then_the_slide_is_dropped(fake_llm, settings, caplog):
    caplog.set_level(logging.WARNING)
    bad = {**min_slide("changes"), "headline": "Price", "changes": [
        {"item": "Price", "before": "$5", "after": "$9"}, {"item": "Seats", "before": "1", "after": "2"}]}
    point = {"type": "point", "headline": "More", "bullets": ["a", "b"]}
    fake_llm.queue_each([_doc(bad, point)] * 5)
    fields = await compose(_item("The price went from $5 to $6 and seats stay the same."), fake_llm, settings)
    assert "changes" not in [s["type"] for s in fields["slides"]]
    assert "$9" not in " ".join(str(s) for s in fields["slides"])  # a plain slide, without the bad fact at most
    retry = [c for c in fake_llm.calls if "REJECTED" in c.user]
    assert retry and "$9" in retry[0].user or "9" in retry[0].user
    assert "removed" in caplog.text  # logged, not silent


async def test_a_good_component_ships_and_numbers_the_steps(fake_llm, settings):
    steps = [{"type": "step", "headline": f"Step {n}", "step_no": n, "step_of": 3, "instruction": "Do it."}
             for n in (1, 2, 3)]
    fake_llm.queue_each([_doc(*steps)] * 4)
    fields = await compose(_item("Do it. Do it. Do it."), fake_llm, settings)
    assert [(s["step_no"], s["step_of"]) for s in fields["slides"] if s["type"] == "step"] == [(1, 3), (2, 3), (3, 3)]


async def test_dropping_an_unbacked_step_leaves_a_partial_overview_not_a_renumbered_procedure(fake_llm, settings):
    steps = [{"type": "step", "headline": f"Step {n}", "step_no": n, "step_of": 4,
              "instruction": "Wait 99 minutes." if n == 2 else "Do it."} for n in (1, 2, 3, 4)]
    fake_llm.queue_each([_doc(*steps, {"type": "point", "headline": "More", "bullets": ["a"]})] * 5)
    fields = await compose(_item("Do it. Do it. Do it."), fake_llm, settings)
    assert "step" not in [s["type"] for s in fields["slides"]]
    assert any("partial" in s["headline"] for s in fields["slides"])


async def test_an_absence_claim_hidden_in_a_nested_field_still_trips_the_integrity_gate(fake_llm, settings):
    slide = {**min_slide("qa"), "pairs": [
        {"q": "Is there research?", "a": "No studies exist on this at all."}] * 2}
    fake_llm.queue_each([_doc(slide)] * 6)
    with pytest.raises((NeedsInput, Retryable)):  # the claim never ships: the gate or the support check removes it
        await compose(_item("Studies exist on this at all and it is new."), fake_llm, settings)


# ------------------------------------------------------------------ hostile input


from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=True, allow_infinity=True)
    | st.text(max_size=120),
    lambda inner: st.lists(inner, max_size=14) | st.dictionaries(st.text(max_size=8), inner, max_size=6),
    max_leaves=40,
)


@st.composite
def _hostile(draw):
    kind = draw(st.sampled_from([*KINDS, "flow"]))
    fields = [*SLIDE_TYPE_FIELDS[kind], "tone", "repeat", "headline"]
    slide = {"type": kind, **{f: draw(_JSON) for f in draw(st.lists(st.sampled_from(fields), max_size=7))}}
    slide.setdefault("headline", "H")
    return slide


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(_hostile(), max_size=6))
def test_no_junk_a_model_sends_crashes_the_cleaning_and_what_ships_is_stable(slides):
    from pipeline.stages.compose import settle_components
    out, _ = settle_components(normalise_slides([HOOK, *slides, TAIL]), json.dumps(slides, default=str))
    again, _ = settle_components(normalise_slides(copy.deepcopy(out)), json.dumps(slides, default=str))
    assert [s["type"] for s in again] == [s["type"] for s in out]
    for slide in out:
        json.dumps(slide)  # plain data only: no NaN keys, no objects
        assert "tone" not in slide
        if slide["type"] == "step":
            assert 2 <= slide["step_of"] <= 8 and 1 <= slide["step_no"] <= slide["step_of"]
        if slide["type"] == "cycle":
            assert 3 <= len(slide["nodes"]) <= 8
        if slide["type"] == "flow" and slide.get("repeat"):
            assert 9 <= len(slide["steps"]) <= 12
        if slide["type"] in COMPONENT_TYPES:
            for name, spec in COMPONENT_LIMITS[slide["type"]].items():
                assert name.endswith("?") or name == "headline" or name in slide
            assert len(slide["headline"]) <= 45


# ------------------------------------------------------------------ nothing is lost for lack of room


def _full_deck(timeline):
    """A full deck with one timeline: a split has no room."""
    filler = [{"type": "point", "headline": f"P{i}", "bullets": ["a"]} for i in range(C.MAX_SLIDES - 3)]
    return {"slides": [HOOK, *filler, timeline, TAIL], "caption": "A caption.", "hashtags": ["a"]}


EVENTS = [{"when": str(2000 + i), "what": f"event {i}"} for i in range(7)]
TIMELINE = {"type": "timeline", "headline": "History", "events": EVENTS}
SRC = " ".join(f"{2000 + i} event {i}" for i in range(7))


def test_a_split_that_does_not_fit_the_deck_is_a_problem_to_rebuild():
    assert list(C._no_room(_full_deck(TIMELINE)["slides"])) == [C.MAX_SLIDES - 2]
    assert C._no_room(_doc(TIMELINE)["slides"]) == {}  # room to split: no problem


async def test_the_composer_is_asked_once_for_fewer_slides_and_a_shorter_deck_ships(fake_llm, settings):
    short = {"slides": [HOOK, {"type": "point", "headline": "P", "bullets": ["a"]},
                        {**TIMELINE, "events": EVENTS[:5]}, TAIL], "caption": "c", "hashtags": ["a"]}
    fake_llm.queue(_full_deck(TIMELINE))
    fake_llm.queue_each([short] * 6)
    fields = await compose(_item(SRC, "dm"), fake_llm, settings)
    asked = [c for c in fake_llm.calls if "no room for a second one" in c.user]
    assert len(asked) == 1
    assert [e["what"] for s in fields["slides"] if s["type"] == "timeline" for e in s["events"]] == [
        e["what"] for e in EVENTS[:5]]


async def test_if_it_still_does_not_fit_every_item_goes_on_one_plain_slide(fake_llm, settings):
    fake_llm.queue_each([_full_deck(TIMELINE)] * 6)
    fields = await compose(_item(SRC, "dm"), fake_llm, settings)
    kinds = [s["type"] for s in fields["slides"]]
    assert "timeline" not in kinds and "lists" in kinds, kinds
    lists = next(s for s in fields["slides"] if s["type"] == "lists")
    assert len(lists["left"]) + len(lists["right"]) == 7
    assert all(f"event {i}" in " ".join(lists["left"] + lists["right"]) for i in range(7))


def test_a_howto_without_room_becomes_a_plain_slide_with_every_step_and_command():
    steps = [{"do": f"do {i}", "cmd": f"cmd {i}"} for i in range(7)]
    plain = plain_slide({"type": "howto", "headline": "Setup", "steps": steps})
    text = " ".join([*plain.get("left", []), *plain.get("right", []), *plain.get("bullets", [])])
    assert all(f"do {i} (cmd {i})" in text for i in range(7)) and "partial" not in plain["headline"]


async def test_a_step_sequence_the_closing_slides_would_cut_is_never_published_truncated(fake_llm, settings):
    steps = [{"type": "step", "headline": f"S{n}", "step_no": n, "step_of": 8, "instruction": "do it"}
             for n in range(1, 9)]
    filler = [{"type": "point", "headline": f"P{i}", "bullets": ["a"]} for i in range(10)]
    deck = {"slides": [HOOK, *filler, *steps, {"type": "takeaway", "headline": "T", "sub": "s"}],
            "caption": "c", "hashtags": ["a"]}
    fake_llm.queue_each([deck] * 6)
    fields = await compose(_item("do it"), fake_llm, settings)
    kinds = [s["type"] for s in fields["slides"]]
    assert "step" not in kinds
    overview = next(s for s in fields["slides"] if s["headline"] == "The steps, in short")
    assert "S8" in " ".join([*overview.get("left", []), *overview.get("right", []), *overview.get("bullets", [])])
    assert any("would not ship whole" in c.user for c in fake_llm.calls)


def test_a_readout_with_too_many_rows_is_asked_about_then_capped():
    rows = [{"k": f"k{i}", "v": "v"} for i in range(6)]
    slide = {**min_slide("readout"), "rows": rows}
    assert list(C._no_room([slide])) == [0]
    from pipeline.stages.compose import settle_components
    out = settle_components(normalise_slides([HOOK, slide, TAIL]), json.dumps(slide))[0][1]
    assert out["type"] == "point" or out["type"] == "lists"  # six rows are not a readout: plain, none lost
    assert all(f"k{i}: v" in str(out) for i in range(6))


def test_a_flow_whose_steps_are_not_a_list_does_not_crash():
    for junk in (1.0, {"": None}, "text", True):
        normalise_slides([HOOK, {"type": "flow", "headline": "F", "steps": junk}, TAIL])
