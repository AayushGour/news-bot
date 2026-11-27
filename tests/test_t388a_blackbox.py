"""T388a blackbox: public theme_store/backup API against design section 2."""

import asyncio
import hashlib
import importlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from pipeline import backup as B
from pipeline import theme_store as S
from pipeline.config import themes_state_path

run = asyncio.run
AURORA = S.builtin_theme("aurora")
JSON_ANY = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=12),
    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=8), c, max_size=4),
    max_leaves=12)


def _tree_hash():
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in S.BUILTIN_DIR.glob("*.json")}


def test_override_reset_restores_and_builtins_untouched():
    before = _tree_hash()
    run(S.save("aurora", "aurora", {"accent": "#ff0000", "radius": "large"}))
    assert S.get("aurora")["knobs"]["accent"] == "#FF0000"
    assert S.apply_knobs(AURORA, S.get("aurora")["knobs"])["accent"] == "#FF0000"
    run(S.reset("aurora"))
    assert S.get("aurora") is None
    assert "aurora" in S.visible_names()
    assert _tree_hash() == before


def test_reset_keeps_hidden_and_custom_reset_refused():
    run(S.save("aurora", "aurora", {"radius": "small"}))
    run(S.hide("aurora"))
    run(S.reset("aurora"))
    rec = S.get("aurora")
    assert rec["hidden"] is True and rec["knobs"] == {}
    run(S.save("sunset", "aurora", {}))
    with pytest.raises(S.ThemeStoreError):
        run(S.reset("sunset"))


def test_hide_show_and_save_keeps_hidden():
    run(S.hide("riso"))
    assert "riso" not in S.visible_names() and "riso" in S.builtin_names()
    run(S.save("riso", "riso", {"accent": "#00ff00"}))
    assert S.get("riso")["hidden"] is True
    run(S.show("riso"))
    assert "riso" in S.visible_names()
    run(S.reset("riso"))
    assert S.get("riso") is None


def test_hide_unknown_refused():
    with pytest.raises(S.ThemeStoreError):
        run(S.hide("nope-x"))


def test_delete_custom_only():
    with pytest.raises(S.ThemeStoreError):
        run(S.delete("aurora"))
    with pytest.raises(S.ThemeStoreError):
        run(S.delete("ghost"))
    run(S.save("sunset", "aurora", {"accent": "#ff0000"}))
    assert "sunset" in S.visible_names()
    run(S.delete("sunset"))
    assert S.get("sunset") is None and "sunset" not in S.visible_names()


def test_last_visible_cannot_be_hidden_or_deleted():
    others = [n for n in S.builtin_names() if n != "aurora"]
    for n in others:
        run(S.hide(n))
    assert S.visible_names() == ["aurora"]
    with pytest.raises(S.ThemeStoreError):
        run(S.hide("aurora"))
    # custom last visible: hide builtin aurora after adding custom, then delete custom refused
    run(S.save("sunset", "aurora", {}))
    run(S.hide("aurora"))
    assert S.visible_names() == ["sunset"]
    with pytest.raises(S.ThemeStoreError):
        run(S.delete("sunset"))
    with pytest.raises(S.ThemeStoreError):
        run(S.hide("sunset"))
    run(S.show("aurora"))
    run(S.delete("sunset"))
    assert S.visible_names() == ["aurora"]


def test_hidden_custom_can_be_deleted_when_others_visible():
    run(S.save("sunset", "aurora", {}))
    run(S.hide("sunset"))
    run(S.delete("sunset"))
    assert S.get("sunset") is None


@pytest.mark.parametrize("bad", ["../x", "x/y", "sunset\n", "random", "rotate", "default",
                                 "", "A", "a", "-ab", "x" * 25, "a b", "..", None, 5,
                                 "sun.set", "sun\x00set"])
def test_bad_custom_names_rejected_and_nothing_written(bad):
    with pytest.raises(S.ThemeStoreError):
        run(S.save(bad, "aurora", {}))
    assert not themes_state_path().exists()


def test_builtin_name_not_usable_as_custom():
    with pytest.raises(S.ThemeStoreError):
        S.check_name("aurora")


def test_unknown_base_and_builtin_name_mismatch_rejected():
    with pytest.raises(S.ThemeStoreError):
        run(S.save("sunset", "../aurora", {}))
    with pytest.raises(S.ThemeStoreError):
        run(S.save("aurora", "riso", {}))


@given(JSON_ANY)
@settings(max_examples=150, deadline=None)
def test_property_any_json_yields_only_allowed(raw):
    knobs, _ = S.validate_knobs(raw, AURORA)
    assert set(knobs) <= set(S.ALL_KNOBS)
    for k in S.COLOR_KNOBS:
        if k in knobs:
            assert S.HEX_RE.match(knobs[k])
    for k, allowed in S.ENUM_KNOBS.items():
        if k in knobs:
            assert knobs[k] in allowed
    assert len(knobs.get("palette", [])) <= S.PALETTE_MAX
    for v in knobs.get("kickers", {}).values():
        assert 1 <= len(v) <= S.KICKER_MAX
    theme = S.apply_knobs(AURORA, raw)
    assert S.contrast(theme["fg"], theme["bg"]) >= 4.5
    assert S.contrast(theme["muted"], theme["bg"]) >= 4.5
    for cls in theme["knob_classes"].split():
        assert cls.startswith("k-")


hexes = st.integers(0, 0xFFFFFF).map(lambda n: f"#{n:06x}")


@given(hexes, hexes, hexes)
@settings(max_examples=300, deadline=None)
def test_property_contrast_floor_any_colours(bg, fg, muted):
    t = S.apply_knobs(AURORA, {"bg": bg, "fg": fg, "muted": muted})
    assert S.contrast(t["fg"], t["bg"]) >= 4.5
    assert S.contrast(t["muted"], t["bg"]) >= 4.5


def test_mid_gray_contrast_777_on_888():
    t = S.apply_knobs(AURORA, {"fg": "#777777", "bg": "#888888"})
    assert S.contrast(t["fg"], t["bg"]) >= 4.5
    assert S.contrast(t["muted"], t["bg"]) >= 4.5


def test_css_injection_values_never_survive():
    t = S.apply_knobs(AURORA, {"accent": "red;}</style><script>", "font": "x;}",
                               "radius": "large\" onload=", "kickers": {"hook": "a\nb", "zz": "x"}})
    blob = json.dumps(t)
    assert "<script" not in blob and "onload" not in blob and "x;}" not in blob
    assert t["knob_classes"] == ""


@pytest.mark.parametrize("content", [
    "", "not json", "[]", "null", '{"themes": []}', '{"themes": 5}', '{}', "\x00\xff",
    '{"themes": {"../x": {"base": "aurora"}, "random": {"base": "aurora"}, "ok-one": 5,'
    ' "bad": {"base": "../aurora"}, "aurora": {"base": "riso"}}}'])
def test_corrupt_hostile_file_builtins_only(content):
    themes_state_path().write_bytes(content.encode("latin-1"))
    assert S.list_records() == {}
    assert S.visible_names() == S.builtin_names()
    assert S.custom_names() == []


def test_hand_edited_hostile_knobs_cleaned_on_load():
    themes_state_path().write_text(json.dumps({"version": 1, "themes": {"sunset": {
        "base": "aurora", "knobs": {"accent": "url(x)", "radius": "huge", "fg": "#777777",
                                    "bg": "#888888"}}}}))
    rec = S.get("sunset")
    assert "accent" not in rec["knobs"] and "radius" not in rec["knobs"]
    t = S.apply_knobs(S.builtin_theme("aurora"), rec["knobs"])
    assert S.contrast(t["fg"], t["bg"]) >= 4.5


def test_restart_sees_saved_records():
    run(S.save("sunset", "aurora", {"accent": "#abcdef"}, "warm"))
    run(S.hide("riso"))
    importlib.reload(S)
    assert S.get("sunset")["knobs"] == {"accent": "#ABCDEF"}
    assert S.get("sunset")["description"] == "warm"
    assert "riso" not in S.visible_names()
    assert not list(themes_state_path().parent.glob("*.tmp"))


def test_concurrent_saves_all_persist():
    async def go():
        await asyncio.gather(*(S.save(f"t-{i}", "aurora", {}) for i in range(8)))
    run(go())
    assert S.custom_names() == sorted(f"t-{i}" for i in range(8))


# ---- backup ----
def _db(path):
    import sqlite3
    c = sqlite3.connect(path)
    c.execute("create table t(x)")
    c.commit()
    c.close()


def test_run_backup_copies_themes_and_skips_missing(tmp_path):
    db, out = tmp_path / "app.db", tmp_path / "bk"
    _db(db)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    # missing themes file: DB backup still made, no themes copy, no crash
    assert B.run_backup(db, out, now=now, themes_path=tmp_path / "none.json")
    assert not list(out.glob("themes-*.json"))
    run(S.save("sunset", "aurora", {"accent": "#ff0000"}))
    p = B.run_backup(db, out, now=now + timedelta(hours=1), themes_path=themes_state_path())
    assert p and p.exists()
    copies = list(out.glob("themes-*.json"))
    assert len(copies) == 1
    assert copies[0].read_bytes() == themes_state_path().read_bytes()
    assert copies[0].name.split("themes-")[1] == p.name.split("app-")[1].replace(".db", ".json")


def test_pruning_keeps_db_backups_intact(tmp_path):
    db, out = tmp_path / "app.db", tmp_path / "bk"
    _db(db)
    run(S.save("sunset", "aurora", {}))
    base = datetime(2026, 1, 1, tzinfo=UTC)
    for i in range(6):
        B.run_backup(db, out, now=base + timedelta(hours=i), keep=3, themes_path=themes_state_path())
    assert len(list(out.glob("app-*.db"))) == 3
    assert len(list(out.glob("themes-*.json"))) == 3
    assert sorted(p.name for p in out.glob("themes-*.json"))[-1].startswith("themes-")
    # prune of themes never touches db files and vice versa
    B.prune_backups(out, 1, prefix="themes-", suffix=".json")
    assert len(list(out.glob("app-*.db"))) == 3


def test_backup_job_copies_themes(tmp_path):
    from types import SimpleNamespace
    db, out = tmp_path / "app.db", tmp_path / "bk"
    _db(db)
    run(S.save("sunset", "aurora", {}))
    run(B.backup_job(SimpleNamespace(db_path=db, backup_dir=out)))
    assert len(list(out.glob("app-*.db"))) == 1
    assert len(list(out.glob("themes-*.json"))) == 1


def test_copy_failure_never_raises(tmp_path):
    bad = tmp_path / "dir.json"
    bad.mkdir()
    assert B.copy_themes(bad, tmp_path / "o.json") is False
