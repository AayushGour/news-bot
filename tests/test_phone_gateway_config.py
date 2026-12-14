"""Gateway /config editor: real server, real files. Auth gates, re-auth lockout, validation,
protected key, lost-update guard, reveal, restart."""

import html
import os
import re

import pytest

from pipeline import env_file, web_auth
from tests.test_phone_gateway_login import req, srv  # noqa: F401
from tests.test_phone_gateway_update import TEST_PASSWORD, gw  # noqa: F401

SECRET = "sk-or-SUPERSECRET-123"
START = (
    "# keep me\n"
    "LLM_PROVIDER=openrouter\n"
    f"OPENROUTER_API_KEY={SECRET}\n"
    f"DASHBOARD_PASSWORD_HASH={web_auth.hash_password('x' * 12)}\n"
    "\n"
    "EXTRA_SETTING='two words'\n"
)


@pytest.fixture
def cfg(srv, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(srv, "REPO", str(tmp_path))
    (tmp_path / ".env").write_text(START)
    srv.envp = tmp_path / ".env"
    srv.cookie = srv.test_cookie
    srv.csrf = srv.AUTH.session_csrf(srv.test_cookie.split("=")[1])
    return srv


def digest_now(g):
    return env_file.digest(g.envp.read_text())


def post(g, path, body=None, *, csrf=True, password=TEST_PASSWORD, h=True, cookie=True):
    b = dict(body or {})
    if csrf:
        b.setdefault("csrf", g.csrf)
    if password is not None:
        b.setdefault("password", password)
    if h:
        b.setdefault("h", digest_now(g))
    return req(g, "POST", path, b, cookie=g.cookie if cookie else None)


def baks(g):
    return [f for f in os.listdir(g.envp.parent) if f.startswith(".env.bak-")]


# ---- gates --------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", ["/config/save", "/config/delete", "/config/reveal", "/config/restart"]
)
def test_no_session_means_redirect_and_no_effect(cfg, monkeypatch, path):
    monkeypatch.setattr(cfg, "start_restart", lambda: pytest.fail("restarted"))
    status, h, _, _ = post(
        cfg, path, {"key": "EXTRA_SETTING", "value": "x"}, cookie=False
    )
    assert status == 303 and h["location"] == "/login"
    assert cfg.envp.read_text() == START


@pytest.mark.parametrize(
    "path", ["/config/save", "/config/delete", "/config/reveal", "/config/restart"]
)
@pytest.mark.parametrize("token", [None, "", "forged", "x" * 64])
def test_bad_csrf_is_403_and_nothing_happens(cfg, monkeypatch, path, token):
    monkeypatch.setattr(cfg, "start_restart", lambda: pytest.fail("restarted"))
    body = {"key": "EXTRA_SETTING", "value": "x"}
    if token is not None:
        body["csrf"] = token
    status, *_ = post(cfg, path, body, csrf=False)
    assert status == 403
    assert cfg.envp.read_text() == START and baks(cfg) == []


def test_csrf_from_another_session_is_refused(cfg):
    other = cfg.AUTH.session_csrf(cfg.AUTH.create_session())
    assert (
        post(cfg, "/config/save", {"key": "A", "value": "1", "csrf": other})[0] == 403
    )


def test_get_is_never_a_mutation(cfg):
    for p in ["/config/save", "/config/delete", "/config/reveal", "/config/restart"]:
        status, *_ = req(cfg, "GET", p + "?key=EXTRA_SETTING", cookie=cfg.cookie)
        assert status == 404
    assert cfg.envp.read_text() == START


def test_oversize_body_is_413_not_truncated(cfg):
    status, *_ = post(cfg, "/config/save", {"key": "A", "value": "x" * 70000})
    assert status == 413 and cfg.envp.read_text() == START


# ---- save / add / delete ---------------------------------------------------------


def test_save_edits_in_place_backs_up_and_redirects(cfg):
    status, h, _, _ = post(
        cfg, "/config/save", {"key": "LLM_PROVIDER", "value": "ollama local"}
    )
    assert status == 303
    new = cfg.envp.read_text()
    assert new == START.replace(
        "LLM_PROVIDER=openrouter", "LLM_PROVIDER='ollama local'"
    )
    (bak,) = baks(cfg)
    assert (cfg.envp.parent / bak).read_text() == START
    assert h["location"] == f"/config?bak={bak}"
    page = req(cfg, "GET", h["location"], cookie=cfg.cookie)[2]
    assert "Restart to apply" in page and bak in page and "/config/restart" in page


def test_add_new_key_appends_at_end(cfg):
    assert post(cfg, "/config/save", {"key": "NEW_ONE", "value": "v"})[0] == 303
    assert cfg.envp.read_text() == START + "NEW_ONE=v\n"


def test_delete_removes_only_that_line(cfg):
    assert post(cfg, "/config/delete", {"key": "EXTRA_SETTING"})[0] == 303
    assert cfg.envp.read_text() == START.replace("EXTRA_SETTING='two words'\n", "")


@pytest.mark.parametrize(
    "value",
    ["a\nB=2", "it's", "a\x00b", "x" * 4097],
    ids=["newline", "quote", "nul", "toolong"],
)
def test_hostile_value_is_400_and_file_untouched(cfg, value):
    status, _, body, _ = post(
        cfg, "/config/save", {"key": "EXTRA_SETTING", "value": value}
    )
    assert status == 400 and html.escape(env_file.MSG_BAD_VALUE) in body
    assert cfg.envp.read_text() == START and baks(cfg) == []


@pytest.mark.parametrize("key", ["lower", "1A", "A B", "A=B", "", "A\nB"])
def test_bad_key_is_400(cfg, key):
    status, *_ = post(cfg, "/config/save", {"key": key, "value": "v"})
    assert status == 400 and cfg.envp.read_text() == START


def test_error_pages_never_echo_the_submitted_value(cfg):
    status, _, body, _ = post(
        cfg, "/config/save", {"key": "EXTRA_SETTING", "value": "bad'ZZSECRETZZ"}
    )
    assert status == 400 and "ZZSECRETZZ" not in body


# ---- re-auth + lockout -------------------------------------------------------------


@pytest.mark.parametrize("path", ["/config/save", "/config/delete"])
@pytest.mark.parametrize("pw", ["wrong password", "", None])
def test_wrong_or_missing_password_is_401_and_nothing_written(cfg, path, pw):
    status, _, body, _ = post(
        cfg, path, {"key": "EXTRA_SETTING", "value": "x"}, password=pw
    )
    assert status == 401 and web_auth.MSG_BAD_PASSWORD in body
    assert cfg.envp.read_text() == START and baks(cfg) == []


def test_reauth_failures_count_toward_login_lockout(cfg):
    for _ in range(web_auth.LOCK_AFTER):
        assert (
            post(cfg, "/config/save", {"key": "A", "value": "1"}, password="nope")[0]
            == 401
        )
    assert cfg.AUTH.locked()
    status, _, body, _ = post(
        cfg, "/config/save", {"key": "A", "value": "1"}
    )  # right password
    assert status == 429 and web_auth.MSG_LOCKED in body
    assert cfg.envp.read_text() == START


def test_password_not_tried_before_csrf(cfg):
    for _ in range(web_auth.LOCK_AFTER + 1):
        post(
            cfg,
            "/config/save",
            {"key": "A", "value": "1", "csrf": "bad"},
            password="nope",
        )
    assert not cfg.AUTH.locked()


# ---- lost update ---------------------------------------------------------------------


def test_changed_file_is_409_and_not_overwritten(cfg):
    stale = digest_now(cfg)
    cfg.envp.write_text(START + "SSH_EDIT=1\n")
    status, _, body, _ = post(
        cfg, "/config/save", {"key": "A", "value": "1", "h": stale}
    )
    assert status == 409 and env_file.MSG_CHANGED in body
    assert cfg.envp.read_text() == START + "SSH_EDIT=1\n" and baks(cfg) == []


def test_missing_digest_is_refused(cfg):
    assert post(cfg, "/config/save", {"key": "A", "value": "1", "h": ""})[0] == 409


# ---- protected key + secrets ----------------------------------------------------------


@pytest.mark.parametrize("path", ["/config/save", "/config/delete", "/config/reveal"])
def test_password_hash_cannot_be_changed_or_revealed(cfg, path):
    status, _, body, _ = post(
        cfg, path, {"key": "DASHBOARD_PASSWORD_HASH", "value": "x"}
    )
    assert status == 403
    assert cfg.envp.read_text() == START
    assert (
        env_file.parse(START)["DASHBOARD_PASSWORD_HASH"] not in body
    )  # never rendered


def test_page_never_contains_secret_until_reveal(cfg):
    page = req(cfg, "GET", "/config", cookie=cfg.cookie)[2]
    assert SECRET not in page and "DASHBOARD_PASSWORD_HASH" in page
    assert "change over SSH" in page
    assert not re.search(
        r'name="key" value="DASHBOARD_PASSWORD_HASH"', page
    )  # no controls for it


def test_reveal_shows_exactly_that_one_value_no_store(cfg):
    status, h, body, _ = post(
        cfg, "/config/reveal", {"key": "OPENROUTER_API_KEY"}, password=None, h=False
    )
    assert status == 200 and SECRET in body and body.count(SECRET) == 1
    assert h["cache-control"] == "no-store"
    again = req(cfg, "GET", "/config", cookie=cfg.cookie)[2]
    assert SECRET not in again


def test_secret_edit_form_is_not_prefilled(cfg):
    page = req(cfg, "GET", "/config", cookie=cfg.cookie)[2]
    assert f'value="{SECRET}"' not in page


# ---- restart ---------------------------------------------------------------------------


def test_restart_calls_programs_in_order_gateway_last(cfg, monkeypatch):
    calls, killed = [], []

    class Sup:
        def __getattr__(self, name):
            return lambda *a: calls.append((name, a))

    monkeypatch.setattr(cfg, "rpc", lambda: type("R", (), {"supervisor": Sup()})())
    monkeypatch.setattr(cfg.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    cfg.restart_services()
    assert [c[1][0] for c in calls] == [
        f"stack:{p}"
        for p in ("app", "app", "dashboard", "dashboard", "mediaproxy", "mediaproxy")
    ]
    assert [c[0] for c in calls][:2] == ["stopProcess", "startProcess"]
    assert killed == [(os.getpid(), cfg.signal.SIGTERM)]
    flat = repr(calls)
    for never in ("tailscaled", "sshd", "weed", "gateway", "supervisord"):
        assert never not in flat


def test_restart_does_not_kill_gateway_if_supervisor_is_unreachable(cfg, monkeypatch):
    def boom():
        raise OSError("down")

    monkeypatch.setattr(cfg, "rpc", boom)
    monkeypatch.setattr(cfg.os, "kill", lambda *a: pytest.fail("killed"))
    cfg.restart_services()


def test_restart_route_responds_then_starts(cfg, monkeypatch):
    started = []
    monkeypatch.setattr(cfg, "start_restart", lambda: started.append(1))
    status, _, body, _ = post(cfg, "/config/restart", password=None, h=False)
    assert status == 200 and started == [1] and "Restarting" in body


def test_flash_banner_only_for_real_backup_names(cfg):
    page = req(cfg, "GET", "/config?bak=<script>alert(1)</script>", cookie=cfg.cookie)[
        2
    ]
    assert "Restart to apply</button>" not in page and "<script>alert" not in page


@pytest.mark.parametrize("key", ["SUPERVISOR_USER", "SUPERVISOR_PASSWORD"])
@pytest.mark.parametrize("path", ["/config/save", "/config/delete", "/config/reveal"])
def test_supervisor_creds_are_protected(cfg, path, key):
    cfg.envp.write_text(START + f"{key}=sv-secret\n")
    before = cfg.envp.read_text()
    status, _, body, _ = post(cfg, path, {"key": key, "value": "x"})
    assert status == 403 and cfg.envp.read_text() == before
    assert "sv-secret" not in body


def test_multiline_value_edit_is_a_clean_400(cfg):
    cfg.envp.write_text('A=1\nGCP_JSON="{\n  x\n}"\n')
    before = cfg.envp.read_text()
    status, _, body, _ = post(cfg, "/config/save", {"key": "GCP_JSON", "value": "v"})
    assert status == 400 and "multi-line" in body
    assert cfg.envp.read_text() == before and baks(cfg) == []


def test_name_secret_detection_is_case_insensitive_and_wider(cfg):
    for n in ("my_api_token", "GCP_CREDENTIAL", "SLACK_WEBHOOK", "SENTRY_DSN"):
        assert cfg.is_secret(n), n
