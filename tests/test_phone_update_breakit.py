"""Adversarial extras for the wireless update (tester): missing repo, dead origin, odd refs, bad Content-Length."""
# ruff: noqa: F811
import io

import pytest

from tests.test_phone_apply_update import env, push_v2, run, sh  # noqa: F401,F811
from tests.test_phone_gateway_update import Fake, gw  # noqa: F401,F811


def test_missing_repo_fails_clean(env):
    r, st = run(env, REPO=str(env.tmp / "nope"))
    assert st["state"] == "failed" and r.returncode == 2


def test_not_a_git_repo_fails_clean(env):
    d = env.tmp / "plain"
    d.mkdir()
    r, st = run(env, REPO=str(d))
    assert st["state"] == "failed"


def test_unreachable_origin_keeps_head_and_never_restarts(env):
    v1 = sh(env.repo, "git", "rev-parse", "HEAD")
    sh(env.repo, "git", "remote", "set-url", "origin", str(env.tmp / "gone"))
    r, st = run(env)
    assert st["state"] == "failed" and st["step"] == "fetch"
    assert sh(env.repo, "git", "rev-parse", "HEAD") == v1
    assert not (env.tmp / "ctl.log").exists()


@pytest.mark.parametrize("ref", ["a b", "x;rm", "$(id)", "a`b`", "-x", "a\nb", "ref'q"])
def test_odd_refs_rejected(env, ref):
    r, st = run(env, UPDATE_REF=ref)
    assert st["state"] == "failed" and st["step"] == "validate"


def test_unknown_ref_fails_without_restart(env):
    v1 = sh(env.repo, "git", "rev-parse", "HEAD")
    r, st = run(env, UPDATE_REF="no-such-branch")
    assert st["state"] == "failed"
    assert sh(env.repo, "git", "rev-parse", "HEAD") == v1
    assert not (env.tmp / "ctl.log").exists()


def test_rollback_keeps_env_and_data(env):
    push_v2(env)
    env.sup.states = ["FATAL"]
    run(env)
    assert (env.repo / ".env").read_text() == "SECRET=1\n"
    assert (env.repo / "data/app.db").read_text() == "db\n"


# "-5" once read unbounded (rfile.read(-5)); _read_body now clamps to [0, MAX_POST].
@pytest.mark.parametrize("cl", ["abc", "9999999999", "-5"])
def test_gateway_bad_content_length_does_not_hang_or_spawn(gw, monkeypatch, cl):
    spawned = []
    monkeypatch.setattr(gw, "spawn_apply", lambda: spawned.append(1))
    f = Fake(gw, "token=s3cret&confirm=yes")
    f.headers = {"Content-Length": cl}
    f.rfile = io.BytesIO(b"x" * 10000)
    f.reply = lambda code, text="": f.sent.append(code)
    try:
        gw.H.do_update(f)
    except ValueError:
        pass  # unhandled parse error: connection dropped, still no spawn
    assert not spawned
    assert f.rfile.tell() <= gw.MAX_POST


def test_oversized_body_truncated_so_token_lost(gw, monkeypatch):
    spawned = []
    monkeypatch.setattr(gw, "spawn_apply", lambda: spawned.append(1))
    c = gw.csrf_issue()
    body = ("pad=" + "a" * 5000 + f"&token=s3cret&csrf={c}&confirm=yes").encode()
    f = Fake(gw, "")
    f.headers = {"Content-Length": str(len(body))}
    f.rfile = io.BytesIO(body)
    f.reply = lambda code, text="": f.sent.append(code)
    gw.H.do_update(f)
    assert 403 in f.sent and not spawned and f.rfile.tell() == gw.MAX_POST
