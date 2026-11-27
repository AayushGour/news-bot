"""Chat template store (T388a). State goes to tmp (conftest isolates THEMES_STATE_PATH)."""

import asyncio
import json
from datetime import UTC, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from pipeline import backup as B
from pipeline import theme_store as S
from pipeline.config import themes_state_path

AURORA = json.loads((S.BUILTIN_DIR / "aurora.json").read_text())
run = asyncio.run


def records():
    return S.list_records()


# ---- config ----
def test_state_path_env_then_db_parent(tmp_path):
    assert themes_state_path({"THEMES_STATE_PATH": "/x/t.json"}).as_posix() == "/x/t.json"
    assert themes_state_path({"DB_PATH": "/state/app.db"}).as_posix() == "/state/themes.json"
    assert themes_state_path({}).name == "themes.json"


# ---- validation ----
def test_valid_knobs_pass_and_uppercase():
    k, n = S.validate_knobs({"accent": "#ff00aa", "radius": "large", "pattern": "dots",
                             "kickers": {"hook": " NEW "}}, AURORA)
    assert k == {"accent": "#FF00AA", "radius": "large", "pattern": "dots",
                 "kickers": {"hook": "NEW"}}
    assert n == []


@pytest.mark.parametrize("raw", [
    {"accent": "red"}, {"accent": "#fff"}, {"accent": "#GGGGGG"}, {"accent": 5},
    {"accent": "#ffffff; background:url(x)"}, {"radius": "huge"}, {"font": "Comic Sans"},
    {"accent": "#FFFFFF\n"}, {"pattern": ["dots"]}, {"heading_case": None}, {"unknown": "x"},
])
def test_bad_values_dropped_with_note(raw):
    k, n = S.validate_knobs(raw, AURORA)
    assert k == {}
    assert (n or raw.keys() == {"unknown"})


@pytest.mark.parametrize("raw", [None, 5, "x", [], [1], {}])
def test_non_object_never_raises(raw):
    assert S.validate_knobs(raw, AURORA)[0] == {}


def test_kickers_validated():
    k, n = S.validate_knobs({"kickers": {"hook": "x" * 25, "point": "a\nb", "nope": "ok",
                                         "facts": "", "kpi": 3, "chart": "x" * 24}}, AURORA)
    assert k == {"kickers": {"chart": "x" * 24}}
    assert n


def test_palette_trim_and_bad_entries():
    pal = ["#222222"] * 7
    k, n = S.validate_knobs({"palette": pal}, AURORA)
    assert len(k["palette"]) == 6 and n
    k, _ = S.validate_knobs({"palette": ["#222222", "nope", 3]}, AURORA)
    assert k["palette"] == ["#222222"]
    assert S.validate_knobs({"palette": "x"}, AURORA)[0] == {}


# ---- contrast ----
def test_low_fg_bg_repaired():
    k, n = S.validate_knobs({"fg": "#777777", "bg": "#888888"}, AURORA)
    assert S.contrast(k["fg"], k["bg"]) >= 4.5
    assert "adjusted for readability" in n


def test_fg_repair_picks_the_better_of_dark_light():
    assert S.validate_knobs({"bg": "#FFFFFF", "fg": "#EEEEEE"}, AURORA)[0]["fg"] == S.DARK_TEXT
    assert S.validate_knobs({"bg": "#000000", "fg": "#111111"}, AURORA)[0]["fg"] == S.LIGHT_TEXT


def test_good_contrast_untouched_no_note():
    k, n = S.validate_knobs({"bg": "#FFFFFF", "fg": "#000000", "muted": "#444444"}, AURORA)
    assert k == {"bg": "#FFFFFF", "fg": "#000000", "muted": "#444444"} and n == []


def test_muted_repaired_to_fg_mix():
    k, _ = S.validate_knobs({"bg": "#FFFFFF", "fg": "#000000", "muted": "#EEEEEE"}, AURORA)
    assert S.contrast(k["muted"], "#FFFFFF") >= 4.5
    assert k["muted"] == S.mix("#000000", "#FFFFFF", 0.7)


def test_base_bg_change_repairs_base_muted():
    # aurora's muted is light; a white bg makes it unreadable and it is repaired.
    k, _ = S.validate_knobs({"bg": "#FFFFFF", "fg": "#000000"}, AURORA)
    assert S.contrast(k["muted"], "#FFFFFF") >= 4.5


def test_palette_entries_vs_fg_dropped():
    k, n = S.validate_knobs(
        {"bg": "#000000", "fg": "#FFFFFF", "palette": ["#FFFFFF", "#111111"]}, AURORA)
    assert k["palette"] == ["#111111"] and n


def test_mid_tone_bg_still_readable():
    for bg in ("#EE0030", "#808080", "#777777"):
        k, _ = S.validate_knobs({"bg": bg, "fg": bg}, AURORA)
        assert S.contrast(k["fg"], bg) >= 4.5 and S.contrast(k["muted"], bg) >= 4.5


def test_exhaustive_grid_readable():
    for r in range(0, 256, 17):
        for g in range(0, 256, 17):
            for b in range(0, 256, 17):
                bg = f"#{r:02X}{g:02X}{b:02X}"
                k, _ = S.validate_knobs({"bg": bg}, AURORA)
                t = S.apply_knobs(AURORA, k)
                assert S.contrast(t["fg"], bg) >= 4.5 and S.contrast(t["muted"], bg) >= 4.5


def test_rule_derived_only_when_bg_or_fg_set():
    t = S.apply_knobs(AURORA, {"bg": "#FFFFFF", "fg": "#000000"})
    assert t["rule"] == S.mix("#000000", "#FFFFFF", S.RULE_FG_WEIGHT)
    assert S.apply_knobs(AURORA, {"radius": "none"})["rule"] == AURORA["rule"]


# ---- apply ----
def test_apply_no_knobs_no_classes_and_base_untouched():
    t = S.apply_knobs(AURORA, {}, "aurora")
    assert t["knob_classes"] == "" and t["bg"] == AURORA["bg"] and t["font"] == AURORA["font"]


def test_apply_overlays_and_classes_from_enums_only():
    t = S.apply_knobs(AURORA, {"bg": "#FFFFFF", "fg": "#000000", "font": "hand",
                               "heading_font": "serif", "radius": "none", "card_style": "outline",
                               "heading_case": "upper", "heading_weight": "bold",
                               "pattern": "grid", "kickers": {"hook": "HI"}}, "sunset")
    assert t["name"] == "sunset" and t["bg"] == "#FFFFFF"
    assert t["font"] == S.FONT_STACKS["hand"] and t["head_font"] == S.FONT_STACKS["serif"]
    assert (t["font_key"], t["head_font_key"]) == ("hand", "serif")
    assert t["kickers"]["hook"] == "HI" and t["kickers"]["point"] == AURORA["kickers"]["point"]
    assert set(t["knob_classes"].split()) == {
        "k-radius-none", "k-card-outline", "k-case-upper", "k-weight-bold", "k-pattern-grid"}


def test_apply_revalidates_hostile_knobs():
    t = S.apply_knobs(AURORA, {"radius": "x; } body{display:none", "accent": "red;}"})
    assert t["knob_classes"] == "" and t["accent"] == AURORA["accent"]


# ---- names ----
@pytest.mark.parametrize("name", [
    "random", "rotate", "default", "", "a", "../x", "x/y", "A-b", "1abc", "a b", "x" * 25,
    "a\n", "sunset\n", "ab.json", None, 5,
])
def test_custom_names_rejected(name):
    with pytest.raises(S.ThemeStoreError):
        run(S.save(name, "aurora", {}))
    assert records() == {}


def test_unknown_base_rejected():
    with pytest.raises(S.ThemeStoreError):
        run(S.save("sunset", "nope", {}))
    with pytest.raises(S.ThemeStoreError):
        run(S.save("aurora", "riso", {"radius": "none"}))  # override must keep its own base


# ---- store semantics (design section 2) ----
def test_save_custom_and_roundtrip():
    rec, notes = run(S.save("sunset", "aurora", {"radius": "large"}, "warm"))
    assert records()["sunset"]["knobs"] == {"radius": "large"} and notes == []
    assert records()["sunset"]["description"] == "warm" and rec["hidden"] is False
    assert S.custom_names() == ["sunset"] and "sunset" in S.visible_names()


def test_save_custom_keeps_hidden_flag_and_empty_knobs_allowed():
    run(S.save("sunset", "aurora", {}))
    assert "sunset" in records()
    run(S.hide("sunset"))
    run(S.save("sunset", "aurora", {"radius": "none"}))
    assert records()["sunset"]["hidden"] is True


def test_override_builtin_is_same_name_record():
    run(S.save("aurora", "aurora", {"accent": "#112233"}))
    assert records()["aurora"]["base"] == "aurora"
    assert S.custom_names() == [] and "aurora" in S.visible_names()


def test_override_with_no_knobs_leaves_no_record():
    run(S.save("aurora", "aurora", {"accent": "#112233"}))
    run(S.save("aurora", "aurora", {}))
    assert records() == {}


def test_reset_visible_override_removes_record():
    run(S.save("aurora", "aurora", {"accent": "#112233"}))
    run(S.reset("aurora"))
    assert records() == {}


def test_reset_hidden_override_keeps_hidden_drops_knobs():
    run(S.save("aurora", "aurora", {"accent": "#112233"}))
    run(S.hide("aurora"))
    run(S.reset("aurora"))
    assert records()["aurora"]["knobs"] == {} and records()["aurora"]["hidden"] is True


def test_reset_custom_or_unedited_is_refused_or_noop():
    run(S.save("sunset", "aurora", {}))
    with pytest.raises(S.ThemeStoreError):
        run(S.reset("sunset"))
    run(S.reset("riso"))
    assert "riso" not in records()


def test_hide_builtin_creates_empty_hidden_record_and_show_removes_it():
    run(S.hide("riso"))
    assert records()["riso"] == {**records()["riso"], "base": "riso", "knobs": {}, "hidden": True}
    assert "riso" not in S.visible_names() and "riso" in S.hidden_names()
    run(S.show("riso"))
    assert records() == {} and "riso" in S.visible_names()


def test_show_edited_builtin_keeps_edits():
    run(S.save("aurora", "aurora", {"accent": "#112233"}))
    run(S.hide("aurora"))
    run(S.show("aurora"))
    assert records()["aurora"]["knobs"] == {"accent": "#112233"}
    assert records()["aurora"]["hidden"] is False


def test_hide_unknown_refused():
    with pytest.raises(S.ThemeStoreError):
        run(S.hide("ghost"))


def test_hide_last_visible_refused():
    for n in S.builtin_names()[1:]:
        run(S.hide(n))
    with pytest.raises(S.ThemeStoreError):
        run(S.hide(S.builtin_names()[0]))
    assert len(S.visible_names()) == 1


def test_hide_twice_is_noop():
    run(S.hide("riso"))
    run(S.hide("riso"))
    assert len(records()) == 1


def test_delete_last_visible_refused():
    run(S.save("sunset", "aurora", {}))
    for n in S.builtin_names():
        run(S.hide(n))
    with pytest.raises(S.ThemeStoreError):
        run(S.hide("sunset"))
    assert S.visible_names() == ["sunset"]
    with pytest.raises(S.ThemeStoreError):
        run(S.delete("sunset"))
    assert "sunset" in records()


def test_delete_custom_only():
    run(S.save("sunset", "aurora", {}))
    run(S.delete("sunset"))
    assert records() == {}
    with pytest.raises(S.ThemeStoreError):
        run(S.delete("sunset"))
    with pytest.raises(S.ThemeStoreError):
        run(S.delete("aurora"))


def test_builtin_files_never_written():
    before = {p.name: p.read_bytes() for p in S.BUILTIN_DIR.glob("*.json")}
    run(S.save("aurora", "aurora", {"accent": "#112233"}))
    run(S.reset("aurora"))
    assert before == {p.name: p.read_bytes() for p in S.BUILTIN_DIR.glob("*.json")}


# ---- file integrity ----
def test_missing_and_corrupt_file_read_empty():
    assert records() == {}
    for junk in ("{not json", "[]", '{"themes": 5}', '{"themes": []}', "\x00\xff"):
        themes_state_path().write_text(junk, encoding="utf-8", errors="ignore")
        assert records() == {} and S.visible_names() == S.builtin_names()


def test_load_revalidates_hand_edited_file():
    themes_state_path().write_text(json.dumps({"version": 1, "themes": {
        "good": {"base": "aurora", "knobs": {"accent": "red", "radius": "large"}},
        "../evil": {"base": "aurora", "knobs": {}},
        "random": {"base": "aurora", "knobs": {}},
        "nobase": {"base": "../x", "knobs": {}},
        "riso": {"base": "aurora", "knobs": {}},  # override must keep its own base
        "rotate": 5, "junk": None,
    }}))
    assert records() == {"good": {**records()["good"], "knobs": {"radius": "large"}}}
    assert list(records()) == ["good"]


def test_write_is_atomic_no_tmp_left(tmp_path):
    run(S.save("sunset", "aurora", {}))
    assert [p.name for p in themes_state_path().parent.glob("test-themes*")] == ["test-themes.json"]


def test_concurrent_saves_all_land():
    async def go():
        await asyncio.gather(*(S.save(f"t-{i}", "aurora", {}) for i in range(10)))
    run(go())
    assert len(records()) == 10


# ---- property: any JSON in -> only allowed values out ----
JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(),
    lambda c: st.lists(c, max_size=8) | st.dictionaries(st.text(), c, max_size=8), max_leaves=30)
KNOB_KEY = st.sampled_from(S.ALL_KNOBS)
HEXISH = st.one_of(st.from_regex(r"#[0-9a-fA-F]{6}", fullmatch=True), st.text(max_size=10), JSON)
KNOBS = st.dictionaries(KNOB_KEY, JSON | HEXISH, max_size=len(S.ALL_KNOBS)) | JSON


@settings(max_examples=300, deadline=None)
@given(KNOBS)
def test_property_validate_yields_only_allowed(raw):
    knobs, notes = S.validate_knobs(raw, AURORA)
    assert set(knobs) <= set(S.ALL_KNOBS) and isinstance(notes, list)
    for k in S.COLOR_KNOBS:
        if k in knobs:
            assert S.HEX_RE.match(knobs[k])
    assert len(knobs.get("palette", [])) <= S.PALETTE_MAX
    assert all(S.HEX_RE.match(c) for c in knobs.get("palette", []))
    for k, allowed in S.ENUM_KNOBS.items():
        if k in knobs:
            assert knobs[k] in allowed
    for key, v in knobs.get("kickers", {}).items():
        assert key in S.KICKER_KEYS and 1 <= len(v) <= S.KICKER_MAX and v.isprintable()
    bg = knobs.get("bg", AURORA["bg"])
    assert S.contrast(knobs.get("fg", AURORA["fg"]), bg) >= 4.5
    assert S.contrast(knobs.get("muted", AURORA["muted"]), bg) >= 4.5
    assert S.validate_knobs(knobs, AURORA)[0] == knobs  # idempotent
    classes = S.apply_knobs(AURORA, raw if isinstance(raw, dict) else {})["knob_classes"]
    allowed_cls = {f"{S.CLASS_PREFIX[k]}{v}" for k in S.CLASS_PREFIX for v in S.ENUM_KNOBS[k]}
    assert set(classes.split()) <= allowed_cls


# ---- backup copies the file ----
def _db(tmp_path):
    import sqlite3
    p = tmp_path / "live.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE t(x)")
    c.commit()
    c.close()
    return p


def test_backup_copies_themes_with_retention(tmp_path):
    db, bdir = _db(tmp_path), tmp_path / "b"
    run(S.save("sunset", "aurora", {"radius": "large"}))
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    for i in range(3):
        now = t0.replace(hour=i)
        assert B.run_backup(db, bdir, now=now, keep=2, themes_path=themes_state_path())
    copies = sorted(p.name for p in bdir.glob("themes-*.json"))
    assert copies == ["themes-20260101T0100.json", "themes-20260101T0200.json"]
    assert json.loads((bdir / copies[0]).read_text()) == json.loads(themes_state_path().read_text())
    assert not list(bdir.glob("*.tmp"))


def test_backup_without_themes_file_skips_silently(tmp_path, caplog):
    out = B.run_backup(_db(tmp_path), tmp_path / "b", themes_path=themes_state_path())
    assert out and not list((tmp_path / "b").glob("themes-*"))
    assert not caplog.records


def test_backup_job_passes_themes_path(tmp_path):
    from pipeline.config import Settings
    from tests.conftest import TEST_ENV
    s = Settings.load(env={**TEST_ENV, "DB_PATH": str(tmp_path / "a.db"),
                           "BACKUP_DIR": str(tmp_path / "bk")})
    _db(tmp_path).rename(s.db_path)
    run(S.save("sunset", "aurora", {}))
    run(B.backup_job(s))
    assert len(list((tmp_path / "bk").glob("themes-*.json"))) == 1
