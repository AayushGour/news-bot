"""T430 findings from real model output: invented filler steps, clipped text, array-style rows."""

from __future__ import annotations

import pytest

from pipeline.component_clean import clean_component, overlong
from pipeline.integrity import component_faults
from pipeline.stages.compose import compose, settle_components

HOOK = {"type": "hook", "headline": "H", "sub": "s"}
ADVISORY = ("A patch fixes the flaw. Disable remote access in the settings. Install the update from the vendor "
            "site. Reboot afterwards.")


def _paths(slide, source):
    return [".".join(map(str, p)) for p, _ in component_faults(slide, source)]


def _howto(*dos):
    return {"type": "howto", "headline": "Patch it", "steps": [{"do": d} for d in dos]}


# ------------------------------------------------------------------ L1 invented filler steps

def test_an_action_the_source_does_not_support_is_unbacked():
    steps = _howto("Disable remote access", "Install the update", "Restart the device if required",
                   "Confirm the fix is applied")
    assert _paths(steps, ADVISORY) == ["steps.2.do", "steps.3.do"]


@pytest.mark.parametrize("do", ["Disabling remote access", "Installed the updates", "Rebooting afterwards"])
def test_light_stemming_lets_clicking_agree_with_click(do):
    assert _paths(_howto(do, "Install the update", "Reboot afterwards"), ADVISORY) == []


def test_step_instruction_and_ifthen_then_are_checked_the_same_way():
    step = {"type": "step", "headline": "H", "step_no": 1, "step_of": 2, "instruction": "Call your vendor hotline"}
    assert _paths(step, ADVISORY) == ["instruction"]
    rules = {"type": "ifthen", "headline": "H", "rules": [
        {"if": "A patch fixes the flaw", "then": "Install the update"}, {"if": "A patch fixes the flaw", "then": "Call your vendor hotline"}]}
    assert _paths(rules, ADVISORY) == ["rules.1.then"]


def test_a_removed_invented_action_is_a_lost_step_and_a_short_howto_is_plain_and_partial():
    steps = _howto("Disable remote access", "Install the update", "Restart the device if required",
                   "Confirm the fix is applied")
    loose = clean_component("howto", steps, loose=True)
    settled, _ = settle_components([loose], ADVISORY, strip_all=True)
    assert settled[0]["type"] == "point" and settled[0]["headline"].endswith("(partial)")
    assert "Restart" not in str(settled) and "Disable remote access" in str(settled)


async def test_an_invented_action_is_sent_back_once(fake_llm, settings):
    from pipeline.models import Item, Status
    howto = _howto("Disable remote access", "Install the update", "Reboot afterwards", "Confirm the fix is applied")
    deck = {"slides": [HOOK, howto, {"type": "takeaway", "headline": "T", "sub": "s"},
                       {"type": "point", "headline": "P", "bullets": ["a"]}], "caption": "c", "hashtags": ["a"]}
    fake_llm.queue_each([deck] * 6)
    item = Item(id=1, source="channel", status=Status.SYNTHESIZED, raw_text=ADVISORY, brief="B",
                research=[{"claim": ADVISORY, "sources": ["https://a.example/1"]}])
    fields = await compose(item, fake_llm, settings)
    assert any("Confirm the fix" in c.user for c in fake_llm.calls)
    assert "Confirm the fix" not in str(fields["slides"])


# ------------------------------------------------------------------ L2 clipped text

def _step(**kw):
    return {"type": "step", "headline": "Update", "step_no": 1, "step_of": 2, "instruction": "Update your device to the patched version",
            **kw}


def test_text_a_little_over_its_cap_is_not_cut():
    out = clean_component("step", _step(instruction=" ".join(["abcd"] * 17)))
    assert out["instruction"] == " ".join(["abcd"] * 17)  # 84 characters: over the cap of 80, under 1.1 x 80
    tl = {"type": "timeline", "headline": "T", "events": [
        {"when": "2026", "what": "w" * 77}, {"when": "2027", "what": "x"}, {"when": "2028", "what": "y"}]}
    assert len(clean_component("timeline", tl)["events"][0]["what"]) == 77  # cap 70, a timeline takes 1.1 x


def test_text_far_over_is_a_problem_to_shorten_and_only_then_clipped():
    tl = {"type": "timeline", "headline": "T", "events": [
        {"when": "2026", "what": "w " * 60}, {"when": "2027", "what": "x"}, {"when": "2028", "what": "y"}]}
    assert overlong("timeline", tl) == ["events.0.what"]
    assert len(clean_component("timeline", tl)["events"][0]["what"]) <= 77  # the last resort
    assert overlong("timeline", {**tl, "events": [{"when": "2026", "what": "w" * 77}] * 3}) == []


def test_a_cycle_keeps_its_exact_caps():
    nodes = [{"name": "n" * 26} for _ in range(5)]
    out = clean_component("cycle", {"type": "cycle", "headline": "L", "nodes": nodes})
    assert all(len(n["name"]) <= 12 for n in out["nodes"])


# ------------------------------------------------------------------ L3 array rows and wrappers

@pytest.mark.parametrize("rules", [
    [["If you use A", "update A"], ["If you use B", "update B"]],
    [{"rule": {"if": "If you use A", "then": "update A"}}, {"rule": {"if": "If you use B", "then": "update B"}}],
])
def test_ifthen_rules_written_as_arrays_or_wrapped_are_accepted(rules):
    out = clean_component("ifthen", {"type": "ifthen", "headline": "H", "rules": rules})
    assert out["rules"] == [{"if": "If you use A", "then": "update A"}, {"if": "If you use B", "then": "update B"}]


def test_arrays_fill_the_declared_order_and_optional_fields_when_the_length_allows():
    out = clean_component("picks", {"type": "picks", "headline": "P", "picks": [
        ["A", "does a", "new"], ["B", "does b"], ["C", "does c"]]})
    assert out["picks"] == [{"name": "A", "what": "does a", "tag": "new"}, {"name": "B", "what": "does b"},
                            {"name": "C", "what": "does c"}]


@pytest.mark.parametrize("rows", [[["only one"]] * 3, [["a", "b", "c"]] * 3, [["a", None]] * 3, [["a", ["x"]]] * 3])
def test_an_array_that_does_not_fit_the_field_count_is_not_guessed_at(rows):
    assert clean_component("ifthen", {"type": "ifthen", "headline": "H", "rules": rows}) is None


def test_a_wrapper_with_two_keys_is_not_unwrapped():
    raw = [{"rule": {"if": "a", "then": "b"}, "extra": 1}] * 2
    assert clean_component("ifthen", {"type": "ifthen", "headline": "H", "rules": raw}) is None


# ------------------------------------------------------------------ L2 through the composer

async def test_far_over_text_goes_back_to_the_model_once_and_is_clipped_after(fake_llm, settings):
    from pipeline.models import Item, Status
    from pipeline.stages.compose import compose
    words = "alpha beta gamma delta " * 20
    qa = {"type": "qa", "headline": "Why", "pairs": [{"q": "Why?", "a": words.strip()}, {"q": "How?", "a": "alpha beta"}]}
    doc = {"slides": [{"type": "hook", "headline": "H", "sub": "s"}, qa,
                      {"type": "takeaway", "headline": "T", "sub": "s"}], "caption": "c", "hashtags": ["a"]}
    fake_llm.queue_each([doc] * 5)
    item = Item(id=1, source="channel", status=Status.SYNTHESIZED, raw_text=words, brief="b",
                research=[{"claim": words, "sources": ["https://a.example/1"]}])
    fields = await compose(item, fake_llm, settings)
    assert any("shorten" in c.user for c in fake_llm.calls[1:])
    answer = next(s for s in fields["slides"] if s["type"] == "qa")["pairs"][0]["a"]
    assert len(answer) <= 143 and answer.endswith("…")
