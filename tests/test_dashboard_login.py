"""Admin dashboard login: the real app (build(settings)) behind aiohttp's TestClient, gate ON."""

from __future__ import annotations

import re

import pytest
from aiohttp.test_utils import TestClient, TestServer

from pipeline import web_auth
from pipeline.config import Settings
from tests.conftest import TEST_ENV
from tests.test_dashboard_shell import SCRIPT, _load

PW = "correct horse battery"
HASH = web_auth.hash_password(PW)
HTML = {"Accept": "text/html"}
PAGES = ["/", "/overview", "/queue", "/logs", "/item/1", "/media/1/a.png", "/nope"]


@pytest.fixture
def dash(monkeypatch):
    mod = _load(SCRIPT, "dashboard_login_under_test")
    monkeypatch.setattr(web_auth, "FAIL_DELAY_S", 0)
    return mod


async def make_client(dash, tmp_path, password_hash):
    cfg = Settings.load(
        env={
            **TEST_ENV,
            "DB_PATH": str(tmp_path / "d.db"),
            "DASHBOARD_PASSWORD_HASH": password_hash,
        }
    )
    app = await dash.build(cfg)  # the gate is ON: no require_login=False
    c = TestClient(TestServer(app))
    await c.start_server()
    return c


@pytest.fixture
async def client(dash, tmp_path):
    c = await make_client(dash, tmp_path, HASH)
    yield c
    await c.close()


def csrf_of(text):
    return re.search(r"name=csrf value='([^']+)'", text).group(1)


async def login(c, password=PW, csrf=None):
    if csrf is None:
        csrf = csrf_of(await (await c.get("/login")).text())
    return await c.post(
        "/login", data={"csrf": csrf, "password": password}, allow_redirects=False
    )


def sid_cookie(resp):
    return resp.headers["Set-Cookie"].split(";")[0]


# ------------------------------------------------------------------ settings wiring


def test_settings_reads_the_hash_from_the_one_config_module():
    assert (
        Settings.load(
            env={**TEST_ENV, "DASHBOARD_PASSWORD_HASH": HASH}
        ).dashboard_password_hash
        == HASH
    )
    assert Settings.load(env=TEST_ENV).dashboard_password_hash == ""


# ------------------------------------------------------------------ gate


@pytest.mark.parametrize("path", PAGES)
async def test_unauthenticated_requests_redirect_to_login(client, path):
    r = await client.get(path, allow_redirects=False, headers=HTML)
    assert r.status == 303 and r.headers["Location"] == "/login"
    assert "Mission control" not in await r.text()


@pytest.mark.parametrize(
    "path", ["/new", "/queue/1/up", "/item/1/say", "/item/1/approve", "/logout"]
)
async def test_unauthenticated_post_redirects_and_never_reaches_the_handler(
    client, path
):
    r = await client.post(path, data={"text": "x"}, allow_redirects=False)
    assert r.status == 303 and r.headers["Location"] == "/login"


async def test_forged_cookie_and_other_portals_cookie_do_not_pass(client):
    forged = await client.get(
        "/", allow_redirects=False, headers={"Cookie": "dash_sid=" + "A" * 43}
    )
    assert forged.status == 303
    sid = client.server.app["auth"].create_session()
    gateway_cookie = await client.get(
        "/", allow_redirects=False, headers={"Cookie": f"gw_sid={sid}"}
    )
    assert gateway_cookie.status == 303


@pytest.mark.parametrize("stored", ["", "garbage", HASH[:-4]])
async def test_fail_closed_without_a_usable_hash(dash, tmp_path, stored):
    c = await make_client(dash, tmp_path, stored)
    try:
        sid = c.server.app["auth"].create_session()
        for path in ["/", "/overview", "/queue", "/login", "/nope"]:
            r = await c.get(
                path, allow_redirects=False, headers={"Cookie": f"dash_sid={sid}"}
            )
            body = await r.text()
            assert (
                r.status == 503
                and "Login disabled" in body
                and "DASHBOARD_PASSWORD_HASH" in body
            )
            assert "Mission control</a>" not in body
        r = await c.post(
            "/login", data={"password": PW, "csrf": "x"}, allow_redirects=False
        )
        assert r.status == 503 and "Set-Cookie" not in r.headers
        r = await c.post("/new", data={"text": "x"}, allow_redirects=False)
        assert r.status == 503
    finally:
        await c.close()


# ------------------------------------------------------------------ login form


async def test_login_page_is_accessible_and_has_csrf(client):
    r = await client.get("/login")
    body = await r.text()
    assert r.status == 200
    assert "<label for=pw>" in body and "id=pw" in body and "autofocus" in body
    assert "type=password" in body and "autocomplete=current-password" in body
    assert csrf_of(body)
    assert "<nav" not in body  # no navigation to protected pages before login


async def test_wrong_password_is_generic_with_no_cookie(client):
    r = await login(client, "wrong password!")
    body = await r.text()
    assert r.status == 401 and "Set-Cookie" not in r.headers
    assert web_auth.MSG_BAD_PASSWORD in body and "wrong password!" not in body


async def test_right_password_sets_hardened_cookie_and_opens_the_app(client):
    r = await login(client)
    assert r.status == 303 and r.headers["Location"] == "/"
    flags = r.headers["Set-Cookie"].split("; ")
    assert flags[0].startswith("dash_sid=") and len(flags[0]) > 40
    assert {"HttpOnly", "SameSite=Strict", "Path=/"} <= set(
        flags
    ) and "Secure" not in flags
    page = await client.get("/", headers=HTML)
    assert page.status == 200 and "Mission control" in await page.text()


async def test_secure_cookie_flag_when_loopback_proxy_says_https(client):
    csrf = csrf_of(await (await client.get("/login")).text())
    r = await client.post(
        "/login",
        data={"csrf": csrf, "password": PW},
        allow_redirects=False,
        headers={"X-Forwarded-Proto": "https"},
    )
    assert "Secure" in r.headers["Set-Cookie"].split("; ")


async def test_login_post_needs_valid_single_use_csrf(client):
    r = await login(client, csrf="forged")
    assert r.status == 403 and "Set-Cookie" not in r.headers
    csrf = csrf_of(await (await client.get("/login")).text())
    assert (await login(client, csrf=csrf)).status == 303
    replay = await login(client, csrf=csrf)
    assert replay.status == 403 and "Set-Cookie" not in replay.headers


async def test_lockout_blocks_the_right_password_then_recovers(client):
    clock = [9_000_000.0]
    client.server.app["auth"].clock = lambda: clock[0]
    for _ in range(web_auth.LOCK_AFTER):
        assert (await login(client, "bad bad bad")).status == 401
    r = await login(client)
    assert r.status == 429 and "Set-Cookie" not in r.headers
    assert web_auth.MSG_LOCKED in await r.text()
    clock[0] += web_auth.LOCK_S + 1
    assert (await login(client)).status == 303


# ------------------------------------------------------------------ logout


async def test_logout_form_then_logout_kills_the_session(client):
    r = await login(client)
    ck = {"Cookie": sid_cookie(r)}
    body = await (await client.get("/", headers={**HTML, **ck})).text()
    assert "action='/logout'" in body
    token = csrf_of(body.split("action='/logout'")[1])
    out = await client.post(
        "/logout", data={"csrf": token}, headers=ck, allow_redirects=False
    )
    assert (
        out.status == 303
        and out.headers["Location"] == "/login"
        and "Max-Age=0" in out.headers["Set-Cookie"]
    )
    assert (
        await client.get("/", headers=ck, allow_redirects=False)
    ).status == 303  # server-side gone


async def test_logout_needs_this_sessions_csrf(client):
    ck = {"Cookie": sid_cookie(await login(client))}
    client.session.cookie_jar.clear()  # a second, separate browser
    other = {"Cookie": sid_cookie(await login(client))}
    client.session.cookie_jar.clear()
    other_token = client.server.app["auth"].session_csrf(other["Cookie"].split("=")[1])
    for bad in ["", "forged", other_token]:
        r = await client.post(
            "/logout", data={"csrf": bad}, headers=ck, allow_redirects=False
        )
        assert r.status == 403
    assert (await client.get("/", headers=ck, allow_redirects=False)).status == 200


async def test_login_page_redirects_when_already_logged_in(client):
    ck = {"Cookie": sid_cookie(await login(client))}
    r = await client.get("/login", headers=ck, allow_redirects=False)
    assert r.status == 303 and r.headers["Location"] == "/"


# ------------------------------------------------------------------ headers


@pytest.mark.parametrize("authed", [False, True])
@pytest.mark.parametrize("path", ["/login", "/", "/nope", "/media/1/a.png"])
async def test_security_headers_on_every_response(client, path, authed):
    headers = {"Cookie": sid_cookie(await login(client))} if authed else {}
    r = await client.get(path, allow_redirects=False, headers=headers)
    for k, v in web_auth.SECURITY_HEADERS.items():
        assert r.headers[k] == v, (k, r.status)


async def test_the_login_and_logout_never_log_the_password(client, caplog):
    caplog.set_level(0)
    await login(client)
    await login(client, "bad bad bad")
    assert PW not in caplog.text and "bad bad bad" not in caplog.text
