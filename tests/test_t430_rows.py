"""T430: one padded row does not cost the whole deck a rewrite (real posts came back as plain bullets)."""

from pipeline.models import Item, Status
from pipeline.stages.compose import compose

HOOK = {"type": "hook", "headline": "H", "sub": "s"}
TAIL = {"type": "takeaway", "headline": "T", "sub": "s"}


def _point(*bullets, **kw):
    return {"type": "point", "headline": "Turn it off", "bullets": list(bullets), **kw}


SOURCE = ("Ember came out in May 2025. Ember added voice in June 2025. "
          "Ember reached Android in July 2025. Ember went free in August 2025.")
EVENTS = [{"when": "May 2025", "what": "Ember came out"}, {"when": "June 2025", "what": "Ember added voice"},
          {"when": "July 2025", "what": "Ember reached Android"}]


async def _compose(fake_llm, settings, slide):
    deck = {"slides": [HOOK, slide, _point("Ember went free"), TAIL], "caption": "c", "hashtags": ["a"]}
    fake_llm.queue_each([deck] * 6)
    item = Item(id=1, source="channel", status=Status.SYNTHESIZED, raw_text=SOURCE, brief=SOURCE,
                research=[{"claim": SOURCE, "sources": ["https://a.example/1"]}])
    out = await compose(item, fake_llm, settings)
    return out["slides"], [c for c in fake_llm.calls if "REJECTED" in c.user]


async def test_one_padded_row_goes_without_another_deck(fake_llm, settings):
    padded = {"type": "timeline", "headline": "Ember", "events": [
        *EVENTS, {"when": "March 2031", "what": "Ember conquers the galaxy"}]}
    slides, rewrites = await _compose(fake_llm, settings, padded)
    assert next(s for s in slides if s["type"] == "timeline")["events"] == EVENTS
    assert not rewrites


async def test_a_slide_that_would_not_survive_it_is_still_sent_back(fake_llm, settings):
    padded = {"type": "timeline", "headline": "Ember", "events": [
        *EVENTS[:2], {"when": "March 2031", "what": "Ember conquers the galaxy"}]}
    _, rewrites = await _compose(fake_llm, settings, padded)
    assert len(rewrites) == 1


async def test_a_howto_that_would_lose_a_step_is_still_sent_back(fake_llm, settings):
    howto = {"type": "howto", "headline": "Ember", "steps": [
        {"do": "Ember came out"}, {"do": "Ember added voice"}, {"do": "Ember went free"},
        {"do": "Reboot the galaxy"}]}
    _, rewrites = await _compose(fake_llm, settings, howto)
    assert len(rewrites) == 1
