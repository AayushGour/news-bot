"""gateway.py POST /update auth + detached spawn (off-phone, no real spawn)."""
import importlib.util
import io
import pathlib

import pytest

from pipeline import web_auth

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEST_PASSWORD = "correct horse battery"
TEST_HASH = web_auth.hash_password(TEST_PASSWORD)  # one scrypt for the module


@pytest.fixture
def gw(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("gateway", ROOT / "phone/bin/gateway.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "CACHE", str(tmp_path))
    monkeypatch.setattr(m, "STATUS_FILE", str(tmp_path / "s.json"))
    monkeypatch.setattr(m, "APPLY_COPY", str(tmp_path / "run.sh"))
    monkeypatch.setattr(m, "APPLY_LOG", str(tmp_path / "log"))
    monkeypatch.setattr(m, "KILL_FILE", str(tmp_path / "kill"))
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    monkeypatch.setattr(m, "incoming_commits", lambda: ("abc1234", ["d34db33 fix thing"]))
    monkeypatch.setenv("UPDATE_TOKEN", "s3cret")
    # a logged-in owner: tests of the pages/POST routes carry this cookie (see Fake, Get)
    m.AUTH = web_auth.Auth(TEST_HASH, cookie_name="gw_sid")
    m.test_cookie = f"gw_sid={m.AUTH.create_session()}"
    return m


class Fake:
    def __init__(self, gw, body):
        raw = body.encode()
        self.headers = {"Content-Length": str(len(raw)), "Cookie": gw.test_cookie}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.sent = []
        self.gw = gw

    def send_response(self, c):
        self.sent.append(c)

    def send_header(self, *a):
        self.sent.append(a)

    def end_headers(self):
        pass


def post(gw, monkeypatch, token="s3cret", csrf=True, confirm="yes", csrf_val=None):
    spawned = []
    monkeypatch.setattr(gw, "spawn_apply", lambda: spawned.append(1))
    c = csrf_val if csrf_val is not None else (gw.csrf_issue() if csrf else "")
    f = Fake(gw, f"token={token}&csrf={c}&confirm={confirm}")
    f.reply = lambda code, text="": f.sent.append(code)
    gw.H.do_update(f)
    return f, spawned


def test_valid_post_spawns_and_303s(gw, monkeypatch):
    f, spawned = post(gw, monkeypatch)
    assert f.sent[0] == 303 and ("Location", "/updates") in f.sent
    assert spawned == [1]


@pytest.mark.parametrize("kw", [
    dict(token="wrong"), dict(token=""), dict(csrf=False), dict(csrf_val="forged"),
    dict(confirm="no"),
])
def test_rejected_without_spawn(gw, monkeypatch, kw):
    f, spawned = post(gw, monkeypatch, **kw)
    assert f.sent == [403] and spawned == []


def test_no_token_env_disables(gw, monkeypatch):
    monkeypatch.delenv("UPDATE_TOKEN")
    f, spawned = post(gw, monkeypatch, token="")
    assert f.sent == [403] and spawned == []
    page = gw.render_updates(confirm=True)
    assert "UPDATE_TOKEN is not set" in page and 'action="/update"' not in page


def test_csrf_single_use(gw, monkeypatch):
    c = gw.csrf_issue()
    assert gw.csrf_consume(c) and not gw.csrf_consume(c)


def test_csrf_expiry(gw, monkeypatch):
    c = gw.csrf_issue()
    gw._CSRF[c] = 0
    assert not gw.csrf_consume(c)


def test_busy_blocks_second_apply(gw, monkeypatch):
    gw.write_status("restarting")
    f, spawned = post(gw, monkeypatch)
    assert f.sent == [409] and spawned == []


def test_updates_page_two_step(gw):
    p1 = gw.render_updates()
    assert "d34db33 fix thing" in p1 and 'action="/update"' not in p1 and "confirm=1" in p1
    p2 = gw.render_updates(confirm=True)
    assert 'name="csrf"' in p2 and 'name="token"' in p2


def test_spawn_detached_copy(gw, monkeypatch):
    calls = {}
    monkeypatch.setattr(gw.subprocess, "Popen", lambda *a, **k: calls.update(a=a, k=k))
    gw.spawn_apply()
    assert calls["k"]["start_new_session"] is True
    assert calls["a"][0] == ["bash", gw.APPLY_COPY]
    assert pathlib.Path(gw.APPLY_COPY).read_text() == (ROOT / "phone/bin/apply-update.sh").read_text()
    assert gw.read_update_status()["state"] == "starting"


def test_charge_requires_csrf(gw, monkeypatch):
    """POST /charge is a mutating network route, so it must not be blind-POSTable
    cross-site: no/forged CSRF -> 403 and no toggle; a valid single-use token toggles."""
    toggled = []
    monkeypatch.setattr(gw, "toggle_charge_flag", lambda: toggled.append(1))

    bad = Fake(gw, "csrf=forged")
    bad.path = "/charge"
    bad.reply = lambda code, text="": bad.sent.append(code)
    gw.H.do_POST(bad)
    assert bad.sent == [403] and toggled == []

    c = gw.csrf_issue()
    good = Fake(gw, f"csrf={c}")
    good.path = "/charge"
    good.reply = lambda code, text="": good.sent.append(code)
    gw.H.do_POST(good)
    assert toggled == [1] and 303 in good.sent


# ---- kill switch ----------------------------------------------------------
def kill_post(gw, body):
    f = Fake(gw, body)
    f.reply = lambda code, text="": f.sent.append(code)
    gw.H.do_update_kill(f)
    return f


def test_kill_blocks_update_before_auth(gw, monkeypatch):
    gw.set_kill(True)
    f, spawned = post(gw, monkeypatch)  # fully valid token+csrf+confirm
    assert f.sent == [403] and spawned == []


def test_kill_page_shows_disabled_and_reenable_not_apply(gw):
    gw.set_kill(True)
    p = gw.render_updates()
    assert "UPDATES DISABLED" in p and "Re-enable updates" in p
    assert "Pull &amp; apply" not in p and 'value="arm"' not in p


def test_normal_page_offers_arm_not_disarm(gw):
    p = gw.render_updates()
    assert 'value="arm"' in p and "Re-enable" not in p and "Pull &amp; apply" in p


def test_arm_needs_csrf_but_no_token(gw):
    f = kill_post(gw, f"action=arm&csrf={gw.csrf_issue()}")
    assert f.sent[0] == 303 and gw.kill_active()


def test_arm_without_csrf_rejected(gw):
    f = kill_post(gw, "action=arm&csrf=forged")
    assert f.sent == [403] and not gw.kill_active()


@pytest.mark.parametrize("token,csrf_ok", [("wrong", True), ("", True), ("s3cret", False)])
def test_disarm_needs_token_and_csrf(gw, token, csrf_ok):
    gw.set_kill(True)
    c = gw.csrf_issue() if csrf_ok else "forged"
    f = kill_post(gw, f"action=disarm&token={token}&csrf={c}")
    assert f.sent == [403] and gw.kill_active()


def test_disarm_ok_with_token_and_csrf(gw):
    gw.set_kill(True)
    f = kill_post(gw, f"action=disarm&token=s3cret&csrf={gw.csrf_issue()}")
    assert f.sent[0] == 303 and not gw.kill_active()


def test_unknown_action_is_treated_as_disarm(gw):
    gw.set_kill(True)  # no token => must not clear it
    f = kill_post(gw, f"action=bogus&csrf={gw.csrf_issue()}")
    assert f.sent == [403] and gw.kill_active()


def test_disarm_with_no_token_env_cannot_clear(gw, monkeypatch):
    monkeypatch.delenv("UPDATE_TOKEN")
    gw.set_kill(True)
    f = kill_post(gw, f"action=disarm&token=&csrf={gw.csrf_issue()}")
    assert f.sent == [403] and gw.kill_active()


def test_kill_unreadable_path_fails_closed(gw, tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr(gw, "KILL_FILE", str(blocker / "kill"))  # ENOTDIR, not ENOENT
    assert gw.kill_active() is True


def test_arm_ignores_stale_pid_of_finished_run(gw, monkeypatch):
    import json
    killed = []
    monkeypatch.setattr(gw.os, "kill", lambda pid, sig: killed.append(pid))
    pathlib.Path(gw.STATUS_FILE).write_text(json.dumps(
        {"state": "success", "step": "", "detail": "", "ts": 1, "pid": 4242}))
    kill_post(gw, f"action=arm&csrf={gw.csrf_issue()}")
    assert killed == []


def test_arm_while_busy_sigterms_recorded_pid(gw, monkeypatch):
    killed = []
    monkeypatch.setattr(gw.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    gw.write_status("restarting")
    import json
    st = json.loads(pathlib.Path(gw.STATUS_FILE).read_text())
    st["pid"] = 4242
    pathlib.Path(gw.STATUS_FILE).write_text(json.dumps(st))
    assert "pid 4242" in gw.render_updates()
    kill_post(gw, f"action=arm&csrf={gw.csrf_issue()}")
    assert killed == [(4242, gw.signal.SIGTERM)]


def test_arm_when_idle_signals_nobody(gw, monkeypatch):
    killed = []
    monkeypatch.setattr(gw.os, "kill", lambda pid, sig: killed.append(pid))
    gw.write_status("success")
    kill_post(gw, f"action=arm&csrf={gw.csrf_issue()}")
    assert killed == []
