"""pipeline.env_file: the .env is bash-sourced, so every write must round-trip literally."""

import os
import shutil
import stat
import subprocess

import pytest
from dotenv import dotenv_values

from pipeline import env_file as ef

NASTY = [
    "plain",
    "has space",
    "$HOME and $PATH and $(id) and $",
    "`id`",
    'say "hi"',
    "a # not a comment",
    "back\\slash",
    "trailing space ",
    "  leading",
    "semi; rm -rf x",
    "x & y | z > w < v",
    "unicodé ✓",
    "a=b=c",
    "",
    "!history *glob? [x]",
    "http://u:p@h/p?q=1&r=2",
]


@pytest.fixture
def envp(tmp_path):
    p = tmp_path / ".env"
    p.write_text("# top comment\nA=1\n\nB='two words'\nexport C=3\nUNKNOWN LINE\n")
    return str(p)


def bash_value(path, key):
    out = subprocess.run(
        ["bash", "-c", f'set -a; . "{path}"; set +a; printf %s "${{{key}}}"'],
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout


@pytest.mark.parametrize("value", NASTY)
def test_round_trip_through_parse_dotenv_and_bash(tmp_path, value):
    text = ef.set_key("X=1\n", "KEY_ONE", value)
    assert ef.parse(text)["KEY_ONE"] == value
    p = tmp_path / ".env"
    p.write_text(text)
    assert dotenv_values(p)["KEY_ONE"] == value
    if shutil.which("bash"):
        assert bash_value(p, "KEY_ONE") == value


@pytest.mark.parametrize(
    "value",
    [
        "a\nb",
        "a\rb",
        "a\0b",
        "it's",
        "tab\there",
        "x\x1b[0m",
        "a\\\\b",
        "x" * 4097,
        "${PATH}",
        "trailing\\",
    ],
)
def test_hostile_values_refused(value):
    with pytest.raises(ef.EnvError) as e:
        ef.set_key("A=1\n", "K", value)
    assert str(e.value) == ef.MSG_BAD_VALUE


def test_value_at_max_length_ok():
    assert ef.parse(ef.set_key("", "K", "x" * 4096))["K"] == "x" * 4096


def test_injection_cannot_add_a_line_or_run_code(tmp_path):
    for evil in ("x\nEVIL=1", "x'; touch pwned; '", "$(touch pwned)", "`touch pwned`"):
        try:
            text = ef.set_key("A=1\n", "K", evil)
        except ef.EnvError:
            continue
        p = tmp_path / ".env"
        p.write_text(text)
        assert text.count("\n") == 2  # still exactly A and K
        bash_value(p, "K")
        assert not (tmp_path / "pwned").exists()
        assert not os.path.exists("pwned")


@pytest.mark.parametrize(
    "key", ["", "a", "1A", "A-B", "A B", "A\n", "A" * 65, "É", "_A"]
)
def test_bad_keys_refused(key):
    with pytest.raises(ef.EnvError):
        ef.set_key("", key, "v")
    with pytest.raises(ef.EnvError):
        ef.delete_key("", key)


def test_key_length_boundary():
    assert ef.valid_key("A" * 64) and not ef.valid_key("A" * 65)


def test_unquoted_only_when_safe():
    assert ef.format_value("abc/def:1.2,x@y%+=-") == "abc/def:1.2,x@y%+=-"
    assert ef.format_value("a b") == "'a b'"
    assert ef.format_value("") == ""
    assert ef.format_value("$x") == "'$x'"


def test_edit_in_place_preserves_everything_else():
    t = "# c\nA=1\n\nB=2\nWEIRD LINE\n"
    assert ef.set_key(t, "A", "9") == "# c\nA=9\n\nB=2\nWEIRD LINE\n"


def test_edit_keeps_export_prefix_and_ignores_comments():
    t = "# A=old\nexport A=1\n"
    assert ef.set_key(t, "A", "2") == "# A=old\nexport A=2\n"


def test_append_new_key_at_end_with_and_without_trailing_newline():
    assert ef.set_key("A=1\n", "B", "2") == "A=1\nB=2\n"
    assert ef.set_key("A=1", "B", "2") == "A=1\nB=2"
    assert ef.set_key("", "B", "2") == "B=2\n"


def test_duplicate_key_edits_last_delete_removes_all():
    t = "A=1\nB=x\nA=2\n"
    assert ef.set_key(t, "A", "3") == "A=1\nB=x\nA=3\n"
    assert ef.parse(ef.set_key(t, "A", "3"))["A"] == "3"
    assert ef.delete_key(t, "A") == "B=x\n"


def test_delete_missing_key_is_noop_and_keeps_rest():
    t = "# c\nA=1\n"
    assert ef.delete_key(t, "Z") == t
    assert ef.delete_key(t, "A") == "# c\n"


def test_prefix_keys_not_confused():
    t = "AB=1\nA=2\n"
    assert ef.set_key(t, "A", "9") == "AB=1\nA=9\n"
    assert ef.delete_key(t, "A") == "AB=1\n"


# ---- apply: atomic write, backup, lost-update guard -----------------------------


def test_apply_writes_backup_0600_and_file_0600(envp):
    before = open(envp).read()
    bak = ef.apply(envp, ef.digest(before), lambda t: ef.set_key(t, "A", "new"))
    d = os.path.dirname(envp)
    assert open(os.path.join(d, bak)).read() == before
    assert bak.startswith(".env.bak-")
    assert stat.S_IMODE(os.stat(os.path.join(d, bak)).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(envp).st_mode) == 0o600
    assert ef.parse(open(envp).read())["A"] == "new"
    assert not [f for f in os.listdir(d) if ".tmp-" in f]


def test_apply_refuses_changed_file_and_writes_nothing(envp):
    stale = ef.digest(open(envp).read())
    with open(envp, "a") as f:
        f.write("SNEAK=1\n")
    now = open(envp).read()
    with pytest.raises(ef.EnvChanged):
        ef.apply(envp, stale, lambda t: ef.set_key(t, "A", "x"))
    assert open(envp).read() == now
    assert not [
        f for f in os.listdir(os.path.dirname(envp)) if f.startswith(".env.bak")
    ]


def test_failed_edit_leaves_file_and_makes_no_backup(envp):
    before = open(envp).read()
    with pytest.raises(ef.EnvError):
        ef.apply(envp, ef.digest(before), lambda t: ef.set_key(t, "A", "bad'quote"))
    assert open(envp).read() == before
    assert not [
        f for f in os.listdir(os.path.dirname(envp)) if f.startswith(".env.bak")
    ]


def test_only_newest_five_backups_kept_even_within_one_second(envp):
    names = []
    for i in range(8):
        t = open(envp).read()
        names.append(
            ef.apply(envp, ef.digest(t), lambda t, i=i: ef.set_key(t, "A", str(i)))
        )
    baks = sorted(
        f for f in os.listdir(os.path.dirname(envp)) if f.startswith(".env.bak-")
    )
    assert len(baks) == ef.KEEP_BACKUPS == 5
    assert set(baks) == set(names[-5:])


def test_symlinked_env_is_edited_in_place(tmp_path):
    real = tmp_path / "real.env"
    real.write_text("A=1\n")
    link = tmp_path / ".env"
    link.symlink_to(real)
    ef.apply(str(link), ef.digest("A=1\n"), lambda t: ef.set_key(t, "A", "2"))
    assert link.is_symlink() and real.read_text() == "A=2\n"


def test_oversize_or_non_utf8_refused(tmp_path):
    p = tmp_path / ".env"
    p.write_bytes(b"A=" + b"x" * ef.ENV_MAX)
    with pytest.raises(ef.EnvError):
        ef.read(str(p))
    p.write_bytes(b"A=\xff\xfe\n")
    with pytest.raises(ef.EnvError):
        ef.read(str(p))


def test_parse_matches_legacy_reader_behaviour():
    t = "A=1\nexport B='two'\nC=3 # c\nbad line\n# D=4\n"
    assert ef.parse(t) == {"A": "1", "B": "two", "C": "3"}
    assert ef.parse(t, {"A"}) == {"A": "1"}


@pytest.mark.parametrize(
    "body",
    [
        '"{\n  rm -rf ~/x\n}"',
        "'a\nb'",
        '"only open',
        '"say \\"hi\\"\necho PWNED\n"',
        '"abc\\"\necho PWNED\n"',
        "abc\\\necho PWNED",
        '"a"b',
        "'a'b",
        "'a'b'",
        "a b",
        # shell syntax that bash reads across lines (reviewer fuzz, T413 #3)
        "`\necho hi\n`",
        "$(\necho hi\n)",
        '"$(printf "\nx")"',
        "a|\necho hi",
        "'a'\x0c#'\nline2'",
    ],
)
def test_multiline_existing_value_refused_for_edit_and_delete(body):
    t = f"A=1\nGCP_JSON={body}\nB=2\n"
    with pytest.raises(ef.EnvError) as e:
        ef.set_key(t, "GCP_JSON", "x")
    assert str(e.value) == ef.MSG_MULTILINE
    with pytest.raises(ef.EnvError):
        ef.delete_key(t, "GCP_JSON")
    assert ef.set_key(t, "B", "3").endswith("B=3\n")  # other keys still editable


def test_single_line_quoted_values_still_editable():
    assert ef.set_key("A=\"x y\"\nB='z'\n", "A", "1") == "A=1\nB='z'\n"
    assert ef.delete_key("B='z'\n", "B") == ""


@pytest.mark.parametrize("value", NASTY)
def test_every_value_the_page_writes_stays_editable_and_deletable(value):
    t = ef.set_key("A=1\n", "K", value)
    assert ef.parse(ef.set_key(t, "K", "next"))["K"] == "next"
    assert ef.delete_key(t, "K") == "A=1\n"


def test_trailing_comment_after_a_safe_value_is_allowed():
    assert ef.delete_key("K='a b' # it's \"x\n", "K") == ""
    assert ef.set_key("K=abc # note\n", "K", "1") == "K=1\n"
