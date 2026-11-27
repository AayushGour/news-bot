"""Chat template drafting (T388c). The model is a stub; no network."""

import asyncio
import json

import pytest

from pipeline import theme_draft as D
from pipeline import theme_store as S
from pipeline.config import Settings

run = asyncio.run
GOOD = {"name": "sunset", "base": "aurora", "summary": "warm dusk",
        "knobs": {"accent": "#ff8800", "radius": "large"}}
IMAGE_TOKENS = 1500  # generous per-image estimate for a vision model
CHARS_PER_TOKEN = 3


class StubLLM:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    async def _next(self, role, system, user, schema, temperature, degraded, images=None):
        self.calls.append({"role": role, "system": system, "user": user, "schema": schema,
                           "temperature": temperature, "degraded": degraded, "images": images})
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    async def good(self, system, user, schema=None, temperature=0.5, degraded_schema=None):
        return await self._next("good", system, user, schema, temperature, degraded_schema)

    async def vision(self, system, user, image_paths, schema=None, temperature=0.2,
                     degraded_schema=None):
        return await self._next("vision", system, user, schema, temperature, degraded_schema,
                                list(image_paths))


def test_good_draft_words_only_uses_good_role():
    llm = StubLLM(dict(GOOD))
    d = run(D.draft(llm, description="warm dusk"))
    assert llm.calls[0]["role"] == "good"
    assert (d.name, d.base, d.summary) == ("sunset", "aurora", "warm dusk")
    assert d.knobs == {"accent": "#FF8800", "radius": "large"}
    assert llm.calls[0]["schema"] is D.DRAFT_SCHEMA
    assert llm.calls[0]["degraded"] is D.DRAFT_SCHEMA_DEGRADED


def test_images_use_vision_role_capped_at_four():
    llm = StubLLM(dict(GOOD))
    run(D.draft(llm, description="like this", images=[f"/x/{i}.png" for i in range(6)]))
    c = llm.calls[0]
    assert c["role"] == "vision"
    assert c["images"] == [f"/x/{i}.png" for i in range(4)]


def test_bad_values_repaired_with_notes():
    bad = {"name": "x", "base": "nope", "summary": "s" * 500,
           "knobs": {"accent": "red", "radius": "huge", "font": "serif"}}
    d = run(D.draft(StubLLM(bad), description="x"))
    assert d.base == D.FALLBACK_BASE
    assert d.knobs == {"font": "serif"}
    assert len(d.notes) >= 3
    assert len(d.summary) == D.SUMMARY_MAX
    S.check_name(d.name)


def test_retry_once_at_low_temperature_then_success():
    llm = StubLLM("not json at all", dict(GOOD))
    d = run(D.draft(llm, description="x"))
    assert [c["temperature"] for c in llm.calls] == [D.FIRST_TEMPERATURE, D.RETRY_TEMPERATURE]
    assert d.name == "sunset"


def test_exception_then_success_and_clean_failure(caplog):
    llm = StubLLM(RuntimeError("secret description leak"), dict(GOOD))
    assert run(D.draft(llm, description="private words")).name == "sunset"
    llm = StubLLM(ValueError("secret description leak"), None)
    with pytest.raises(D.ThemeDraftError):
        run(D.draft(llm, description="private words"))
    assert len(llm.calls) == 2
    assert "private words" not in caplog.text
    assert "secret description leak" not in caplog.text
    assert "ValueError" in caplog.text


def test_knobs_not_an_object_is_unparseable():
    llm = StubLLM({"base": "aurora", "knobs": "red"}, {"base": "aurora", "knobs": []})
    with pytest.raises(D.ThemeDraftError):
        run(D.draft(llm, description="x"))


def test_edit_mode_sends_current_and_keeps_name():
    cur = {"name": "sunset", "base": "tidal", "knobs": {"accent": "#112233"}}
    llm = StubLLM({"name": "other", "base": "tidal", "knobs": {"radius": "none"}, "summary": ""})
    d = run(D.draft(llm, description="make it squarer", current=cur))
    user = llm.calls[0]["user"]
    assert '"base": "tidal"' in user and "#112233" in user and "make it squarer" in user
    assert d.name == "sunset"


def test_name_override_and_invalid_override():
    d = run(D.draft(StubLLM(dict(GOOD)), description="warm. name: my-dusk"))
    assert d.name == "my-dusk"
    d = run(D.draft(StubLLM(dict(GOOD)), description="name: random"))
    assert d.name == "sunset" and d.notes


@pytest.mark.parametrize("name", ["aurora", "random", "Bad Name!", "../x", None, 5])
def test_unusable_model_names_fall_back(name):
    d = run(D.draft(StubLLM({**GOOD, "name": name}), description="x"))
    assert d.name == "aurora-mix"
    S.check_name(d.name)


def test_description_capped():
    llm = StubLLM(dict(GOOD))
    run(D.draft(llm, description="a" * 5000))
    assert llm.calls[0]["user"].count("a") == D.DESCRIPTION_MAX


def test_blurbs_cover_every_builtin_and_schema_enum():
    assert sorted(D.BASE_BLURBS) == S.builtin_names()
    assert D.DRAFT_SCHEMA["properties"]["base"]["enum"] == S.builtin_names()
    assert set(D.DRAFT_SCHEMA["properties"]["knobs"]["properties"]) == set(S.ALL_KNOBS)
    assert "pattern" in json.dumps(D.DRAFT_SCHEMA)
    # JSON Schema regexes are JavaScript: no Python-only \\Z anchors.
    assert "\\\\Z" not in json.dumps(D.DRAFT_SCHEMA)
    assert "pattern" not in json.dumps(D.DRAFT_SCHEMA_DEGRADED).replace('"pattern": {', "")
    assert len(D.THEME_DRAFT_SYSTEM) < 2200


def test_prompt_fits_context_of_each_role():
    cur = {"name": "sunset", "base": "aurora",
           "knobs": {**{k: "#AABBCC" for k in S.COLOR_KNOBS}, "palette": ["#AABBCC"] * 6,
                     "kickers": {k: "x" * 24 for k in S.KICKER_KEYS}}}
    user = D._user_message("d" * 5000, cur)
    chars = len(D.THEME_DRAFT_SYSTEM) + len(user) + len(json.dumps(D.DRAFT_SCHEMA_DEGRADED))
    text_tokens = chars / CHARS_PER_TOKEN
    s = Settings()
    assert text_tokens < s.num_ctx_good / 2
    assert text_tokens + D.MAX_IMAGES * IMAGE_TOKENS < s.num_ctx_vision


def test_edit_of_builtin_forces_base_to_the_name():
    cur = {"name": "aurora", "base": "aurora", "knobs": {}}
    llm = StubLLM({"base": "tidal", "knobs": {"radius": "none"}, "summary": ""})
    d = run(D.draft(llm, description="squarer", current=cur))
    assert (d.name, d.base) == ("aurora", "aurora")
    assert any("aurora" in n for n in d.notes)


def test_new_names_never_collide_with_custom_templates(monkeypatch):
    monkeypatch.setattr(S, "custom_names", lambda: ["sunset", "sunset-2", "aurora-mix"])
    assert run(D.draft(StubLLM(dict(GOOD)), description="x")).name == "sunset-3"
    d = run(D.draft(StubLLM(dict(GOOD)), description="name: sunset"))
    assert d.name == "sunset-3"
    d = run(D.draft(StubLLM({**GOOD, "name": None}), description="x"))
    assert d.name == "aurora-mix-2"
    long = "a" * 24
    monkeypatch.setattr(S, "custom_names", lambda: [long])
    d = run(D.draft(StubLLM({**GOOD, "name": long}), description="x"))
    assert d.name == "a" * 22 + "-2" and S.NAME_RE.match(d.name)


def test_edit_keeps_own_custom_name_even_though_it_exists(monkeypatch):
    monkeypatch.setattr(S, "custom_names", lambda: ["sunset"])
    cur = {"name": "sunset", "base": "aurora", "knobs": {}}
    d = run(D.draft(StubLLM(dict(GOOD)), description="x", current=cur))
    assert d.name == "sunset"


@pytest.mark.parametrize("desc", ["", "   \n"])
def test_nothing_to_draft_from_does_not_call_model(desc):
    llm = StubLLM(dict(GOOD))
    with pytest.raises(D.ThemeDraftError):
        run(D.draft(llm, description=desc))
    assert llm.calls == []
    assert run(D.draft(llm, description=desc, images=["/x.png"])).name == "sunset"


def test_first_collision_gets_dash_two(monkeypatch):
    monkeypatch.setattr(S, "custom_names", lambda: ["sunset"])
    assert run(D.draft(StubLLM(dict(GOOD)), description="x")).name == "sunset-2"


def test_edit_of_builtin_with_matching_base_adds_no_note():
    cur = {"name": "aurora", "base": "aurora", "knobs": {}}
    llm = StubLLM({"base": "aurora", "knobs": {}, "summary": ""})
    assert run(D.draft(llm, description="x", current=cur)).notes == []
