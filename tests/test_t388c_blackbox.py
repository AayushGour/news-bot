"""T388c blackbox: theme_draft public API with a stub model (no network)."""

import asyncio
import json
import logging

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from pipeline import theme_draft as D
from pipeline import theme_store as S
from tests.test_theme_draft import GOOD, StubLLM

run = asyncio.run
JSON_ANY = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=12),
    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=8), c, max_size=4),
    max_leaves=10)
SECRET = "ZZSECRETDESCZZ"


def test_schema_has_no_python_only_regex_and_name_is_unconstrained():
    for schema in (D.DRAFT_SCHEMA, D.DRAFT_SCHEMA_DEGRADED):
        assert "\\Z" not in json.dumps(schema)
    assert "pattern" not in D.DRAFT_SCHEMA["properties"]["name"]
    assert '"pattern": "^' not in json.dumps(D.DRAFT_SCHEMA_DEGRADED)


def test_bad_hex_and_unknown_enum_repaired_with_notes_and_contrast():
    bad = {"name": "x1", "base": "aurora", "summary": "s",
           "knobs": {"accent": "#zzz", "radius": "huge", "fg": "#777777", "bg": "#888888"}}
    d = run(D.draft(StubLLM(bad), description="d"))
    assert "accent" not in d.knobs and "radius" not in d.knobs
    assert d.notes
    t = S.apply_knobs(S.builtin_theme(d.base), d.knobs)
    assert S.contrast(t["fg"], t["bg"]) >= 4.5


def test_unparseable_twice_clean_error_with_two_calls():
    llm = StubLLM("garbage", ["x"])
    with pytest.raises(D.ThemeDraftError):
        run(D.draft(llm, description="d"))
    assert [c["temperature"] for c in llm.calls] == [0.5, 0.2]


def test_edit_mode_sends_current_knobs_and_base():
    cur = {"name": "sunset", "base": "riso", "knobs": {"accent": "#112233"}}
    llm = StubLLM(dict(GOOD))
    run(D.draft(llm, description="make it bolder", current=cur))
    u = llm.calls[0]["user"]
    assert "#112233" in u and "riso" in u and "make it bolder" in u


def test_never_saves(tmp_path):
    from pipeline.config import themes_state_path
    run(D.draft(StubLLM(dict(GOOD)), description="d"))
    assert not themes_state_path().exists()


def test_collisions_dash2_dash3_within_24_chars():
    long = "a" * 24
    run(S.save(long, "aurora", {}))
    d = run(D.draft(StubLLM({**GOOD, "name": long}), description="d"))
    assert d.name == "a" * 22 + "-2" and len(d.name) <= 24
    run(S.save(d.name, "aurora", {}))
    d3 = run(D.draft(StubLLM({**GOOD, "name": long}), description="d"))
    assert d3.name == "a" * 22 + "-3"
    run(S.save("sunset", "aurora", {}))
    cur = {"name": "sunset", "base": "aurora", "knobs": {}}
    d = run(D.draft(StubLLM({**GOOD, "name": "other"}), description="d", current=cur))
    assert d.name == "sunset"  # the kept edit name is not suffixed


def test_edit_builtin_forces_base():
    cur = {"name": "riso", "base": "riso", "knobs": {}}
    d = run(D.draft(StubLLM({**GOOD, "base": "aurora"}), description="d", current=cur))
    assert d.name == "riso" and d.base == "riso"


@pytest.mark.parametrize("desc", ["", "   \n", None])
def test_empty_refused_without_call(desc):
    llm = StubLLM(dict(GOOD))
    with pytest.raises(D.ThemeDraftError):
        run(D.draft(llm, description=desc))
    assert llm.calls == []


def test_caps_applied_before_call():
    llm = StubLLM(dict(GOOD))
    run(D.draft(llm, description="q" * 5000, images=[f"/i{n}.png" for n in range(9)]))
    c = llm.calls[0]
    assert c["role"] == "vision" and len(c["images"]) == 4
    assert c["user"].count("q") <= D.DESCRIPTION_MAX


def test_no_images_good_role_images_vision_role():
    a, b = StubLLM(dict(GOOD)), StubLLM(dict(GOOD))
    run(D.draft(a, description="d"))
    run(D.draft(b, description="", images=["/i.png"]))
    assert (a.calls[0]["role"], b.calls[0]["role"]) == ("good", "vision")


def test_logs_never_contain_description_or_exception_text(caplog):
    caplog.set_level(logging.DEBUG)
    llm = StubLLM(RuntimeError(f"boom {SECRET}"), "junk")
    with pytest.raises(D.ThemeDraftError) as ei:
        run(D.draft(llm, description=f"{SECRET} look", images=["/secret-path.png"]))
    assert SECRET not in caplog.text and "secret-path" not in caplog.text
    assert SECRET not in str(ei.value)


@given(JSON_ANY)
@settings(max_examples=150, deadline=None)
def test_property_any_model_output_is_clean_draft_or_clean_error(raw):
    try:
        d = run(D.draft(StubLLM(raw, raw), description="d"))
    except D.ThemeDraftError:
        return
    assert S.NAME_RE.match(d.name) and d.name not in S.RESERVED_NAMES
    assert d.base in S.builtin_names()
    assert set(d.knobs) <= set(S.ALL_KNOBS) and len(d.summary) <= D.SUMMARY_MAX
    t = S.apply_knobs(S.builtin_theme(d.base), d.knobs)
    assert S.contrast(t["fg"], t["bg"]) >= 4.5
