"""Gateway login: real http.server on an ephemeral loopback port (no fakes for the auth path)."""

import http.client
import re
import threading
from urllib.parse import urlencode

import pytest

from pipeline import web_auth
from tests.test_phone_gateway_update import TEST_HASH, TEST_PASSWORD, gw  # noqa: F401,F811

PAGES = [
    "/",
    "/updates",
    "/settings",
    "/config",
    "/logs?svc=app",
    "/nope",
    "/login-not",
]


@pytest.fixture
def srv(gw, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gw, "procs", lambda: [])
    server = gw.make_server("127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    gw.port = server.server_address[1]
    yield gw
    server.shutdown()
    server.server_close()


def req(g, method, path, body=None, cookie=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", g.port, timeout=5)
    h = dict(headers or {})
    if cookie:
        h["Cookie"] = cookie
    data = urlencode(body) if body is not None else None
    if data is not None:
        h["Content-Type"] = "application/x-www-form-urlencoded"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    text = r.read().decode()
    out = (r.status, {k.lower(): v for k, v in r.getheaders()}, text, r.getheaders())
    c.close()
    return out


def csrf_of(text):
    return re.search(r'name="csrf" value="([^"]+)"', text).group(1)


def login(g, password=TEST_PASSWORD, csrf=None, **kw):
    if csrf is None:
        csrf = csrf_of(req(g, "GET", "/login")[2])
    return req(g, "POST", "/login", {"csrf": csrf, "password": password}, **kw)


def cookie_pair(headers):
    return headers["set-cookie"].split(";")[0]


# --------------------------------------------------------------------------- gate


@pytest.mark.parametrize("path", PAGES)
def test_unauthenticated_get_redirects_to_login(srv, path):
    status, h, body, _ = req(srv, "GET", path)
    assert status == 303 and h["location"] == "/login"
    assert body == ""


@pytest.mark.parametrize(
    "path", ["/update", "/update-kill", "/charge", "/logout", "/nope"]
)
def test_unauthenticated_post_redirects_and_does_nothing(srv, monkeypatch, path):
    spawned = []
    monkeypatch.setattr(srv, "spawn_apply", lambda: spawned.append(1))
    monkeypatch.setattr(srv, "toggle_charge_flag", lambda: spawned.append(1))
    token = srv.csrf_issue()
    status, h, _, _ = req(
        srv,
        "POST",
        path,
        {"csrf": token, "token": "s3cret", "confirm": "yes", "action": "arm"},
    )
    assert status == 303 and h["location"] == "/login"
    assert spawned == [] and not srv.kill_active()


def test_forged_cookie_is_not_a_session(srv):
    status, *_ = req(srv, "GET", "/", cookie="gw_sid=" + "A" * 43)
    assert status == 303


def test_each_portal_has_its_own_cookie_name():
    """Cookies are per host, not per port: a shared name would make the two portals
    overwrite each other's session. Checked on a fresh import (the fixture swaps AUTH)."""
    import importlib.util
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]

    def load(rel, name):
        spec = importlib.util.spec_from_file_location(name, root / rel)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    assert load("phone/bin/gateway.py", "gw_cookie").AUTH.cookie_name == "gw_sid"
    assert load("scripts/dashboard.py", "dash_cookie").AUTH_COOKIE == "dash_sid"


def test_other_portals_cookie_name_is_not_accepted(srv):
    sid = srv.AUTH.create_session()
    assert req(srv, "GET", "/", cookie=f"dash_sid={sid}")[0] == 303


@pytest.mark.parametrize("stored", ["", "not-a-hash", TEST_HASH[:-4]])
def test_fail_closed_without_a_usable_hash(srv, stored):
    srv.AUTH = web_auth.Auth(stored, cookie_name="gw_sid")
    sid = (
        srv.AUTH.create_session()
    )  # even a live-looking session must not open anything
    for path in ["/", "/updates", "/config", "/login", "/nope"]:
        status, _, body, _ = req(srv, "GET", path, cookie=f"gw_sid={sid}")
        assert (
            status == 503
            and "Login disabled" in body
            and "DASHBOARD_PASSWORD_HASH" in body
        )
        assert "Services" not in body and "Model rotation" not in body
    status, h, *_ = req(srv, "POST", "/login", {"password": TEST_PASSWORD, "csrf": "x"})
    assert status == 503 and "set-cookie" not in h


def test_fail_closed_post_charge_does_not_toggle(srv, monkeypatch):
    srv.AUTH = web_auth.Auth("", cookie_name="gw_sid")
    toggled = []
    monkeypatch.setattr(srv, "toggle_charge_flag", lambda: toggled.append(1))
    status, *_ = req(srv, "POST", "/charge", {"csrf": srv.csrf_issue()})
    assert status == 503 and toggled == []


# --------------------------------------------------------------------------- login form


def test_login_page_is_accessible_and_has_csrf(srv):
    status, _, body, _ = req(srv, "GET", "/login")
    assert status == 200
    assert '<label for="pw">' in body and 'id="pw"' in body
    assert "autofocus" in body and 'type="password"' in body
    assert 'autocomplete="current-password"' in body
    assert csrf_of(body)
    assert 'aria-label="Main"' not in body  # no nav to protected pages before login


def test_wrong_password_is_generic_and_sets_no_cookie(srv):
    status, h, body, _ = login(srv, "wrong password!")
    assert status == 401 and "set-cookie" not in h
    assert web_auth.MSG_BAD_PASSWORD in body and "wrong password!" not in body


def test_right_password_sets_a_hardened_cookie_then_opens_pages(srv):
    status, h, _, _ = login(srv)
    assert status == 303 and h["location"] == "/"
    flags = h["set-cookie"].split("; ")
    assert flags[0].startswith("gw_sid=") and len(flags[0]) > 40
    assert {"HttpOnly", "SameSite=Strict", "Path=/"} <= set(flags)
    assert "Secure" not in flags  # plain HTTP over the tailnet today
    status, _, body, _ = req(srv, "GET", "/", cookie=cookie_pair(h))
    assert status == 200 and "Services" in body
    assert (
        cookie_pair(h).split("=")[1] != srv.test_cookie.split("=")[1]
    )  # fresh id per login


def test_secure_flag_only_when_loopback_proxy_says_https(srv):
    csrf = csrf_of(req(srv, "GET", "/login")[2])
    _, h, _, _ = login(srv, csrf=csrf, headers={"X-Forwarded-Proto": "https"})
    assert "Secure" in h["set-cookie"].split("; ")  # test client IS loopback


def test_login_post_requires_a_valid_single_use_csrf(srv):
    status, h, _, _ = login(srv, csrf="forged")
    assert status == 403 and "set-cookie" not in h
    csrf = csrf_of(req(srv, "GET", "/login")[2])
    assert login(srv, csrf=csrf)[0] == 303
    status, h, _, _ = login(srv, csrf=csrf)  # replay
    assert status == 403 and "set-cookie" not in h


def test_csrf_is_checked_before_the_password_is_tried(srv):
    for _ in range(web_auth.LOCK_AFTER + 2):
        login(srv, csrf="forged")
    assert (
        not srv.AUTH.locked()
    )  # forged-csrf spam must not burn the lockout either way
    assert login(srv)[0] == 303


def test_login_page_redirects_when_already_logged_in(srv):
    status, h, _, _ = req(srv, "GET", "/login", cookie=srv.test_cookie)
    assert status == 303 and h["location"] == "/"


def test_lockout_blocks_even_the_right_password_then_recovers(srv):
    clock = [5_000_000.0]
    srv.AUTH.clock = lambda: clock[0]
    for _ in range(web_auth.LOCK_AFTER):
        assert login(srv, "bad bad bad")[0] == 401
    status, h, body, _ = login(srv)
    assert status == 429 and "set-cookie" not in h and web_auth.MSG_LOCKED in body
    clock[0] += web_auth.LOCK_S + 1
    assert login(srv)[0] == 303


def test_failed_login_sleeps_to_slow_guessing(srv, monkeypatch):
    slept = []
    monkeypatch.setattr(srv.time, "sleep", slept.append)
    login(srv, "bad bad bad")
    assert slept == [web_auth.FAIL_DELAY_S]


# --------------------------------------------------------------------------- logout


def test_logout_form_present_and_logout_kills_the_session(srv):
    _, h, _, _ = login(srv)
    ck = cookie_pair(h)
    body = req(srv, "GET", "/settings", cookie=ck)[2]
    assert 'action="/logout"' in body
    status, h2, _, _ = req(
        srv,
        "POST",
        "/logout",
        {"csrf": csrf_of(body.split('action="/logout"')[1])},
        cookie=ck,
    )
    assert (
        status == 303 and h2["location"] == "/login" and "Max-Age=0" in h2["set-cookie"]
    )
    assert (
        req(srv, "GET", "/", cookie=ck)[0] == 303
    )  # server-side session is gone, not just the cookie


def test_logout_needs_the_sessions_csrf(srv):
    _, h, _, _ = login(srv)
    ck = cookie_pair(h)
    for bad in ["", "forged", srv.csrf_issue()]:
        assert req(srv, "POST", "/logout", {"csrf": bad}, cookie=ck)[0] == 403
    assert req(srv, "GET", "/", cookie=ck)[0] == 200  # still logged in


def test_logout_token_of_another_session_is_rejected(srv):
    _, h1, _, _ = login(srv)
    _, h2, _, _ = login(srv)
    other = srv.AUTH.session_csrf(cookie_pair(h2).split("=")[1])
    assert (
        req(srv, "POST", "/logout", {"csrf": other}, cookie=cookie_pair(h1))[0] == 403
    )


# --------------------------------------------------------------------------- headers / bind / supervisor


@pytest.mark.parametrize(
    "path,cookie", [("/login", None), ("/", True), ("/", None), ("/nope", True)]
)
def test_security_headers_on_every_response(srv, path, cookie):
    _, h, _, _ = req(srv, "GET", path, cookie=srv.test_cookie if cookie else None)
    for k, v in web_auth.SECURITY_HEADERS.items():
        assert h[k.lower()] == v, k


def test_security_headers_on_login_post_and_503(srv):
    assert login(srv, "bad bad bad")[1]["x-frame-options"] == "DENY"
    srv.AUTH = web_auth.Auth("", cookie_name="gw_sid")
    assert req(srv, "GET", "/")[1]["cache-control"] == "no-store"


def test_binds_loopback_by_default(gw):  # noqa: F811
    assert gw.BIND_HOST == "127.0.0.1"
    s = gw.make_server(port=0)
    try:
        assert s.server_address[0] == "127.0.0.1"
    finally:
        s.server_close()


def test_pages_and_session_never_reach_the_log(srv, capsys):
    login(srv)
    out = capsys.readouterr()
    assert TEST_PASSWORD not in out.out + out.err and "gw_sid" not in out.out + out.err


def test_supervisor_rpc_url_carries_credentials_only_when_both_set(gw, monkeypatch):  # noqa: F811
    for k in ("SUPERVISOR_USER", "SUPERVISOR_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    assert gw.supervisor_rpc_url() == "http://127.0.0.1:9001/RPC2"
    monkeypatch.setenv("SUPERVISOR_USER", "ops")
    assert (
        gw.supervisor_rpc_url() == "http://127.0.0.1:9001/RPC2"
    )  # half-set = as today
    monkeypatch.setenv("SUPERVISOR_PASSWORD", "p@ss/w:rd")
    assert gw.supervisor_rpc_url() == "http://ops:p%40ss%2Fw%3Ard@127.0.0.1:9001/RPC2"


def test_supervisor_proxy_sends_basic_auth(gw, monkeypatch):  # noqa: F811
    import base64
    from xmlrpc.server import SimpleXMLRPCRequestHandler, SimpleXMLRPCServer

    seen = []

    class Handler(SimpleXMLRPCRequestHandler):
        def do_POST(self):
            seen.append(self.headers.get("Authorization"))
            super().do_POST()

    srv = SimpleXMLRPCServer(
        ("127.0.0.1", 0), requestHandler=Handler, logRequests=False
    )
    srv.register_function(lambda: [], "supervisor.getAllProcessInfo")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(gw, "SUPERVISOR_HOST", f"127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("SUPERVISOR_USER", "ops")
    monkeypatch.setenv("SUPERVISOR_PASSWORD", "p@ss/w:rd")
    gw.rpc().supervisor.getAllProcessInfo()
    monkeypatch.delenv("SUPERVISOR_USER")
    gw.rpc().supervisor.getAllProcessInfo()
    srv.shutdown()
    assert seen[0] == "Basic " + base64.b64encode(b"ops:p@ss/w:rd").decode()
    assert seen[1] is None


def test_procs_never_leaks_supervisor_credentials_on_401(gw, monkeypatch):  # noqa: F811
    from xmlrpc.server import SimpleXMLRPCRequestHandler, SimpleXMLRPCServer

    class Deny(SimpleXMLRPCRequestHandler):
        def do_POST(self):
            self.send_error(401, "Unauthorized")

    srv = SimpleXMLRPCServer(("127.0.0.1", 0), requestHandler=Deny, logRequests=False)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(gw, "SUPERVISOR_HOST", f"127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("SUPERVISOR_USER", "admin")
    monkeypatch.setenv("SUPERVISOR_PASSWORD", "S3cretPW")
    out = gw.procs()
    srv.shutdown()
    assert out[0]["statename"] == "UNREACHABLE"
    assert "S3cretPW" not in repr(out) and "admin" not in repr(out)


def test_non_ascii_logout_csrf_is_403_not_a_crash(srv):
    _, h, _, _ = login(srv)
    ck = cookie_pair(h)
    assert req(srv, "POST", "/logout", {"csrf": "\u00e9"}, cookie=ck)[0] == 403
    assert req(srv, "GET", "/", cookie=ck)[0] == 200


def test_config_page_has_single_no_store_header(srv):
    _, _, _, raw = req(srv, "GET", "/config", cookie=srv.test_cookie)
    assert [k.lower() for k, _ in raw].count("cache-control") == 1
