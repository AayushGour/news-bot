"""T430 review bounce 2: small allow-lists and ONE order (clean, check the source, strip, then plain)."""

from __future__ import annotations

import pytest

from pipeline.component_clean import clean_component, plain_slide
from pipeline.components import measure_direction, score_tone
from pipeline.integrity import back_components, component_faults
from pipeline.stages.compose import compose, settle_components

HOOK = {"type": "hook", "headline": "H", "sub": "s"}
TAIL = {"type": "follow", "headline": "F", "sub": "s"}


def _paths(slide, source):
    return [".".join(map(str, p)) for p, _ in component_faults(slide, source)]


def _item(text):
    from pipeline.models import Item, Status
    return Item(id=1, source="channel", status=Status.SYNTHESIZED, raw_text=text, brief="B",
                research=[{"claim": text, "sources": ["https://a.example/1"]}])


def _deck(*slides):
    return {"slides": [HOOK, *slides, {"type": "takeaway", "headline": "T", "sub": "s"}],
            "caption": "c", "hashtags": ["a"]}


def _text(slide):
    return " ".join([*slide.get("bullets", []), *slide.get("left", []), *slide.get("right", [])])


# ------------------------------------------------------------------ R1 nothing unchecked reaches a plain slide

def test_settle_checks_before_it_makes_a_plain_slide_howto():
    howto = {"type": "howto", "headline": "Clean up", "steps": [{"do": "wipe", "cmd": "sudo rm -rf /"}]}  # 1 step
    settled, problems = settle_components([howto], "Wipe the folder with `rm -rf ./tmp`.")
    assert not problems and "rm -rf /" not in _text(settled[0]) and "wipe" in _text(settled[0])


def test_a_step_that_cannot_be_drawn_loses_an_invented_command_before_it_is_plain():
    step = {"type": "step", "headline": "Wipe", "step_no": 9, "step_of": 9, "instruction": "Wipe it", "cmd": "rm -rf /"}
    settled, _ = settle_components([step], "Wipe it.")
    assert settled[0]["type"] == "point" and "rm -rf" not in _text(settled[0])


@pytest.mark.parametrize("slide, bad", [
    ({"type": "readout", "headline": "S", "reading": {"label": "Quality", "value": 99, "unit": "%"}}, "99"),
    ({"type": "timeline", "headline": "T", "events": [{"when": "March 2031", "what": "x"}]}, "2031"),
    ({"type": "mythbust", "headline": "M", "pairs": [{"myth": "The moon is hollow", "fact": "It is not"}]}, "hollow"),
])
def test_every_fallback_is_built_from_what_the_source_backs(slide, bad):
    settled, _ = settle_components([slide], "Nothing relevant. A note about cats.", strip_all=True)
    assert all(bad not in _text(s) for s in settled)


async def test_the_no_room_plain_slide_is_checked_too(fake_llm, settings):
    events = [{"when": str(2000 + i), "what": f"event {i}" + (" at 4500 sites" if i == 3 else "")} for i in range(7)]
    filler = [{"type": "point", "headline": f"P{i}", "bullets": ["a"]} for i in range(7)]
    deck = {"slides": [HOOK, *filler, {"type": "timeline", "headline": "History", "events": events}, TAIL],
            "caption": "c", "hashtags": ["a"]}
    from pipeline.models import Item, Status
    fake_llm.queue_each([deck] * 6)
    src = " ".join(f"{2000 + i} event {i}" for i in range(7))
    item = Item(id=1, source="dm", status=Status.SYNTHESIZED, raw_text=src, brief="B", research=[])
    fields = await compose(item, fake_llm, settings)
    shown = " ".join(_text(s) for s in fields["slides"])
    assert "4500" not in shown and "event 6" in shown


def test_a_myth_reads_myth_and_fact_in_plain_text():
    out = plain_slide({"type": "mythbust", "headline": "M", "pairs": [{"myth": "Cats hate water", "fact": "Many swim"}]})
    assert out["bullets"] == ["Myth: Cats hate water. Fact: Many swim"] or "Myth: Cats hate water" in out["bullets"][0]
    assert "Fact: Many swim" in out["bullets"][0]


async def test_after_the_rebuild_a_slide_still_wrong_is_plain_without_the_bad_fact(fake_llm, settings):
    qa = {"type": "qa", "headline": "Asked", "pairs": [
        {"q": "Q1", "a": "It costs 77 dollars."}, {"q": "Q2", "a": "It is free."}, {"q": "Q3", "a": "It is old."}]}
    fake_llm.queue_each([_deck(qa)] * 6)
    fields = await compose(_item("It is free. It is old."), fake_llm, settings)
    shown = " ".join(_text(s) for s in fields["slides"] if s["type"] != "qa")
    assert "77" not in shown
    qa_slide = next(s for s in fields["slides"] if s.get("headline") == "Asked")
    assert "It is free" in " ".join(str(v) for v in qa_slide.values())


# ------------------------------------------------------------------ R2 direction allow-list, conflicts

@pytest.mark.parametrize("label", [
    "Prompt injection success", "Product recall", "Zero downtime", "Fewer errors", "Recall", "Attack success",
    "Customer success", "Brand risk",
])
def test_names_outside_the_allow_list_are_neutral(label):
    assert measure_direction(label) is None


@pytest.mark.parametrize("label, want", [
    ("Accuracy", "higher"), ("Character loss", "lower"), ("Accuracy loss", "lower"), ("Error rate", "lower"),
    ("Success", "higher"), ("Task success", "higher"), ("Test success", "higher"), ("Overall accuracy", "higher"),
    ("Median response latency", "lower"), ("Top-1 accuracy", "higher"), ("Sign-in failure rate", "lower"),
    ("Error detection accuracy", "higher"),
])
def test_plain_names_still_decide(label, want):
    assert measure_direction(label) == want


def test_a_fixed_word_and_a_number_that_disagree_are_neutral():
    assert score_tone({"label": "Accuracy", "value": 95, "unit": "%", "better": "higher", "word": "Poor"}) == "none"
    assert score_tone({"label": "Accuracy", "value": 95, "unit": "%", "better": "higher", "word": "Good"}) == "good"
    assert score_tone({"label": "Quality", "word": "Poor"}) == "bad"


def test_a_negated_word_does_not_back_the_word():
    reading = {"type": "readout", "headline": "S", "rows": [{"k": "a", "v": "b"}],
               "reading": {"label": "Quality", "value": 7, "word": "Good"}}
    assert _paths(reading, "Quality was 7, which is not good.") == ["reading.word"]
    assert _paths(reading, "Quality was 7, which is good.") == []


# ------------------------------------------------------------------ R4 false drops

def _tl(when):
    return {"type": "timeline", "headline": "T", "events": [
        {"when": when, "what": "x"}, {"when": "later", "what": "y"}, {"when": "soon", "what": "z"}]}


@pytest.mark.parametrize("when, source", [
    ("5 March 2026", "It shipped on the 5th of March, 2026."),
    ("March 5, 2026", "Shipped 05/03/2026."),
    ("2026-03-05", "Shipped on March 5th 2026."),
    ("March '26", "March 2026 launch"),
    ("Mar 2026", "March 5, 2026"),
    ("5/3/2026", "5 March 2026"),
])
def test_one_date_in_any_spelling_matches_the_same_date_in_the_source(when, source):
    assert _paths(_tl(when), source) == []


@pytest.mark.parametrize("when, source", [
    ("March 6, 2026", "Shipped March 5, 2026."), ("March 5, 2027", "Shipped March 5, 2026."),
    ("March 5, 2026", "Shipped in March 2026."), ("April '26", "March 2026 launch"),
])
def test_a_different_date_is_still_caught(when, source):
    assert _paths(_tl(when), source) == ["events.0.when"]


def _readout(**reading):
    return {"type": "readout", "headline": "S", "rows": [{"k": "a", "v": "b"}],
            "reading": {"label": "Quality", **reading}}


def test_a_big_whole_number_is_not_written_with_an_exponent():
    assert _paths(_readout(value=2300000), "Quality reached 2,300,000.") == []
    assert _paths(_readout(value=2300000), "Quality reached 2.3 million.") == []


def test_an_unmatched_unit_is_dropped_but_a_percent_sign_is_kept():
    fixed, bad = back_components([_readout(value=85, unit="furlongs")], "Quality was 85.")
    assert not bad and "unit" not in fixed[0]["reading"]
    assert _paths(_readout(value=85, unit="%"), "Quality was 85 points.") == ["reading.value"]


@pytest.mark.parametrize("unit, source", [
    ("ms", "Quality took 85 milliseconds."), ("hours", "Quality took 85 hrs."), ("%", "Quality was 85 out of 100."),
    ("%", "Quality was 85/100."), ("ms", "Quality took 85 ms."),
])
def test_equivalent_units_are_accepted(unit, source):
    assert _paths(_readout(value=85, unit=unit), source) == []


# ------------------------------------------------------------------ R5 commands by equality

def _cmds(cmd):
    return {"type": "howto", "headline": "H", "steps": [{"do": "a", "cmd": cmd}, {"do": "b"}, {"do": "c"}]}


@pytest.mark.parametrize("cmd, source, backed", [
    ("pip install ember", "Run `pip install ember` first.", True),
    ("pip install ember", "```\n$ pip install ember\n```", True),
    ("pip install ember", "Steps:\npip install ember\nthen go", True),
    ("pip install ember", "To start, run pip install ember and then check.", False),
    ("pip install", "Run `pip install ember` first.", False),
    ("pip install ember", "Run `pip install ember && rm -rf /`.", False),
    ("pip install ember && ember run", "`pip install ember && ember run`", True),
    ("ember run", "`pip install ember && ember run`", False),
    ("curl x | sh", "`curl x | sh`", True),
    ("curl x", "`curl x | sh`", False),
    ("make \\", "`make \\`", False),
    ("git status", "$ git status", True),
])
def test_a_command_must_equal_a_code_span_a_fenced_line_or_a_whole_line(cmd, source, backed):
    assert (_paths(_cmds(cmd), source) == []) is backed


# ------------------------------------------------------------------ R6 myths

MYTH = {"type": "mythbust", "headline": "M", "pairs": [
    {"myth": "Cats hate water", "fact": "Many swim"}, {"myth": "Dogs see only black and white", "fact": "They see colour"}]}


@pytest.mark.parametrize("source, backed", [
    ("Myth: cats hate water. Myth: dogs see only black and white.", True),
    ("Common misconceptions\nCats hate water.\nDogs see only black and white.", True),
    ("Cats hate water. That is a misconception. Dogs see only black and white. This is a myth.", True),
    ("Cats hate water, people believe. Dogs see only black and white, many think.", False),
    ("Cats hate water. False. Dogs see only black and white. False.", False),
    ("Cats hate water. Dogs see only black and white.", False),
    ("Cats hate water. Many cats swim, contrary to popular belief. Dogs see only black and white. It is debunked.", False),
    ("Cats hate water, debunked by vets. Dogs see only black and white, a myth.", True),
])
def test_a_myth_needs_the_source_to_call_it_a_myth_where_it_is_stated(source, backed):
    assert (_paths(MYTH, source) == []) is backed


# ------------------------------------------------------------------ R3 procedures

def test_a_string_step_is_a_step():
    out = clean_component("howto", {"type": "howto", "headline": "H", "steps": ["open it", {"do": "run it"}, "stop"]})
    assert [s["do"] for s in out["steps"]] == ["open it", "run it", "stop"]


def test_a_howto_that_lost_a_step_is_marked_and_cannot_be_drawn_whole():
    loose = clean_component("howto", {"type": "howto", "headline": "H", "steps": [
        {"do": "a"}, {"do": "b"}, {"do": None}, {"do": "d"}]}, loose=True)
    assert loose["_lost"] == 1
    settled, problems = settle_components([loose], "a b d")
    assert settled[0]["headline"].endswith("(partial)") and problems


async def test_an_edit_that_loses_a_step_is_refused(fake_llm):
    import json

    from pipeline.models import Item, Status
    from pipeline.revision import text_edit as te
    from pipeline.revision.model import Action, OutcomeCode
    slide = {"type": "howto", "headline": "H", "steps": [{"do": "a"}, {"do": "b"}, {"do": "c"}]}
    it = Item(id=1, source="channel", status=Status.COMPOSED, raw_text="", caption="", research=[], slides=[slide])
    broken = {**slide, "steps": [{"do": "a"}, {"do": "b"}, {"do": None}, {"do": "d"}]}
    fake_llm.queue_each([broken, broken])
    new, out = await te.edit_slide(fake_llm, it, it.slides, Action(op="edit_slide", ask=0, slide=1, instruction="x"),
                                   json.dumps(slide) + " d")
    assert new is None and out.code is OutcomeCode.REJECTED_INTEGRITY


def test_trimming_a_line_off_a_procedure_overview_says_partial():
    from pipeline.slide_trim import trim_slide
    overview = plain_slide({"type": "howto", "headline": "Setup", "steps": [{"do": f"do {i}"} for i in range(4)]})
    assert trim_slide(overview)["headline"].endswith("(partial)")


def test_a_split_is_planned_with_the_closing_slides_in_mind():
    from pipeline.stages.compose import normalise_slides
    events = [{"when": str(2000 + i), "what": "x"} for i in range(7)]
    deck = [HOOK, *({"type": "point", "headline": f"P{i}", "bullets": ["a"]} for i in range(6)),
            {"type": "timeline", "headline": "T", "events": events}]
    # 8 + 2 parts = 10 slides: it fits only if no closing slide is still to come
    assert sum(s["type"] == "timeline" for s in normalise_slides(deck, reserve=0)) == 2
    assert sum(s["type"] == "timeline" for s in normalise_slides(deck, reserve=2)) == 1


def test_the_two_message_helpers_are_one():
    from pipeline.integrity import quoted
    from pipeline.stages import compose as C
    assert not hasattr(C, "_quoted") and len(quoted("x" * 300)) < 80


def _howto(cmd):
    return {"type": "howto", "headline": "H", "steps": [
        {"do": "Run the tool", "cmd": cmd}, {"do": "Run the tool again"}, {"do": "Run the tool twice"}]}


def test_a_command_that_ends_in_a_backslash_is_never_backed():
    source = "Run the tool:\n```\npip install ember \\\n  --upgrade\n```"
    assert _paths(_howto("pip install ember \\"), source) == ["steps.0.cmd"]
    assert _paths(_howto("pip install ember \\"), "Run the tool: `pip install ember \\`") == ["steps.0.cmd"]
    assert _paths(_howto("pip install ember"), "Run the tool: `pip install ember`") == []


def test_the_word_false_is_not_a_myth_cue():
    myth = {"type": "mythbust", "headline": "M", "pairs": [
        {"myth": "Cats hate water", "fact": "Many cats swim"}, {"myth": "Cats hate water", "fact": "Many swim"}]}
    assert _paths(myth, "It is false that cats hate water.") == ["pairs.0.myth", "pairs.1.myth"]
    assert _paths(myth, "It is a myth that cats hate water.") == []
