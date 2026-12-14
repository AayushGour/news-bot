"""pipeline.web_auth: the shared password login (hash, sessions, lockout, cookie, CSRF)."""

from __future__ import annotations

import hmac

import pytest

from pipeline import web_auth as wa

PW = "correct horse battery"
HASH = wa.hash_password(PW)  # one scrypt for the module


class Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def auth(clock):
    return wa.Auth(HASH, cookie_name="t_sid", clock=clock)


def cookie(a: wa.Auth, sid: str) -> str:
    return f"{a.cookie_name}={sid}"


# --------------------------------------------------------------------------- hashing


def test_hash_round_trip_and_wrong_password():
    assert wa.verify_password(PW, HASH)
    assert not wa.verify_password(PW + "x", HASH)
    assert not wa.verify_password("", HASH)


def test_hash_is_salted_and_never_contains_the_password():
    other = wa.hash_password(PW)
    assert other != HASH and wa.verify_password(PW, other)
    assert PW not in HASH


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "nocolon",
        "zz:zz",
        "ab:cd",
        "a:b:c",
        HASH + ":extra",
        HASH[:-2],
        ":" + HASH.split(":")[1],
    ],
)
def test_malformed_hash_never_verifies(bad):
    assert wa.parse_hash(bad) is None
    assert not wa.verify_password(PW, bad)
    assert not wa.Auth(bad, cookie_name="x").enabled


def test_hash_with_surrounding_whitespace_still_parses():
    assert wa.verify_password(PW, f"  {HASH}\n")


def test_verify_uses_constant_time_compare(monkeypatch):
    calls = []
    real = hmac.compare_digest
    monkeypatch.setattr(
        wa.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b)
    )
    wa.verify_password(PW, HASH)
    assert calls


# --------------------------------------------------------------------------- login + sessions


def test_login_ok_creates_a_fresh_256bit_session_each_time(auth):
    s1, sid1 = auth.login(PW)
    s2, sid2 = auth.login(PW)
    assert s1 == s2 == wa.LOGIN_OK
    assert sid1 != sid2 and len(sid1) >= 43  # 32 bytes urlsafe
    assert auth.session_id(cookie(auth, sid1)) == sid1


def test_wrong_password_gives_no_session(auth):
    assert auth.login("nope") == (wa.LOGIN_BAD, None)
    assert auth.sessions == {}


def test_session_requires_this_portals_cookie_name(auth):
    _, sid = auth.login(PW)
    assert auth.session_id(f"other_sid={sid}") is None
    assert auth.session_id(f"t_sid={sid}x") is None
    assert auth.session_id(None) is None and auth.session_id("") is None
    assert auth.session_id("\x00;;;==") is None


def test_session_idle_expiry_slides_with_use(auth, clock):
    _, sid = auth.login(PW)
    clock.now += wa.SESSION_IDLE_S - 1
    assert auth.session_id(cookie(auth, sid))  # use slides the idle window
    clock.now += wa.SESSION_IDLE_S - 1
    assert auth.session_id(cookie(auth, sid))
    clock.now += wa.SESSION_IDLE_S + 1
    assert auth.session_id(cookie(auth, sid)) is None
    assert sid not in auth.sessions


def test_session_absolute_expiry_even_if_always_active(auth, clock):
    _, sid = auth.login(PW)
    while clock.now < 1_000_000.0 + wa.SESSION_ABSOLUTE_S:
        clock.now += wa.SESSION_IDLE_S - 1
        if clock.now - 1_000_000.0 > wa.SESSION_ABSOLUTE_S:
            break
        assert auth.session_id(cookie(auth, sid))
    clock.now = 1_000_000.0 + wa.SESSION_ABSOLUTE_S + 1
    assert auth.session_id(cookie(auth, sid)) is None


def test_logout_deletes_the_server_side_session(auth):
    _, sid = auth.login(PW)
    auth.logout(sid)
    assert auth.session_id(cookie(auth, sid)) is None
    auth.logout(None)  # idempotent / no crash


def test_expired_sessions_are_swept_on_next_login(auth, clock):
    _, old = auth.login(PW)
    clock.now += wa.SESSION_ABSOLUTE_S + 1
    _, new = auth.login(PW)
    assert list(auth.sessions) == [new] and old not in auth.sessions


# --------------------------------------------------------------------------- fail closed


@pytest.mark.parametrize("stored", ["", "garbage", HASH[:-1]])
def test_disabled_auth_never_issues_or_honours_sessions(stored, clock):
    a = wa.Auth(stored, cookie_name="t_sid", clock=clock)
    assert not a.enabled
    assert a.login(PW)[1] is None
    sid = a.create_session()  # even a forged live session must not pass
    assert a.session_id(f"t_sid={sid}") is None


# --------------------------------------------------------------------------- lockout


def test_lockout_trips_after_five_failures_and_refuses_the_right_password(auth):
    for _ in range(wa.LOCK_AFTER - 1):
        assert auth.login("bad")[0] == wa.LOGIN_BAD
    assert not auth.locked()
    assert auth.login("bad")[0] == wa.LOGIN_BAD  # the 5th failure trips it
    assert auth.locked()
    assert auth.login(PW) == (wa.LOGIN_LOCKED, None)


def test_lockout_recovers_after_the_lock_period(auth, clock):
    for _ in range(wa.LOCK_AFTER):
        auth.login("bad")
    clock.now += wa.LOCK_S - 1
    assert auth.login(PW)[0] == wa.LOGIN_LOCKED
    clock.now += 2
    state, sid = auth.login(PW)
    assert state == wa.LOGIN_OK and sid


def test_failures_outside_the_window_do_not_accumulate(auth, clock):
    for _ in range(wa.LOCK_AFTER - 1):
        auth.login("bad")
    clock.now += wa.LOCK_WINDOW_S + 1
    for _ in range(wa.LOCK_AFTER - 1):
        auth.login("bad")
    assert not auth.locked()
    assert auth.login(PW)[0] == wa.LOGIN_OK


def test_success_resets_the_failure_count(auth):
    for _ in range(wa.LOCK_AFTER - 1):
        auth.login("bad")
    assert auth.login(PW)[0] == wa.LOGIN_OK
    for _ in range(wa.LOCK_AFTER - 1):
        auth.login("bad")
    assert not auth.locked()


# --------------------------------------------------------------------------- csrf


def test_login_csrf_is_single_use_and_expires(clock):
    s = wa.CsrfStore(ttl=10, clock=clock)
    t = s.issue()
    assert s.consume(t) and not s.consume(t)
    t = s.issue()
    clock.now += 11
    assert not s.consume(t)
    assert not s.consume("forged") and not s.consume("")


def test_csrf_store_is_bounded():
    s = wa.CsrfStore(max_tokens=3)
    first = s.issue()
    for _ in range(5):
        s.issue()
    assert len(s.tokens) <= 3 and not s.consume(first)


def test_session_csrf_is_bound_to_the_session(auth):
    _, a = auth.login(PW)
    _, b = auth.login(PW)
    assert auth.session_csrf_ok(a, auth.session_csrf(a))
    assert not auth.session_csrf_ok(a, auth.session_csrf(b))
    assert not auth.session_csrf_ok(a, "")
    assert not auth.session_csrf_ok(None, auth.session_csrf(a))


# --------------------------------------------------------------------------- cookie / https


def test_cookie_flags(auth):
    c = auth.set_cookie("abc", secure=False)
    assert c.startswith("t_sid=abc;")
    assert {"HttpOnly", "SameSite=Strict", "Path=/"} <= set(c.split("; "))
    assert "Secure" not in c.split("; ")
    assert "Secure" in auth.set_cookie("abc", secure=True).split("; ")
    gone = auth.clear_cookie(secure=False)
    assert "Max-Age=0" in gone and gone.startswith("t_sid=;")


def test_https_only_trusted_from_loopback():
    h = {"X-Forwarded-Proto": "https"}
    assert wa.is_https(h, "127.0.0.1") and wa.is_https(h, "::1")
    assert not wa.is_https(h, "100.64.0.9")  # a tailnet peer cannot claim https
    assert not wa.is_https({}, "127.0.0.1")
    assert not wa.is_https({"X-Forwarded-Proto": "http"}, "127.0.0.1")


def test_security_headers_floor():
    h = wa.SECURITY_HEADERS
    assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert "default-src 'self'" in h["Content-Security-Policy"]
    assert h["X-Frame-Options"] == "DENY" and h["X-Content-Type-Options"] == "nosniff"
    assert h["Referrer-Policy"] == "no-referrer" and h["Cache-Control"] == "no-store"


# --------------------------------------------------------------------------- CLI


def test_cli_hash_prints_a_verifiable_env_line(monkeypatch, capsys):
    answers = iter([PW, PW])
    monkeypatch.setattr(wa.getpass, "getpass", lambda prompt="": next(answers))
    assert wa._cli(["hash"]) == 0
    out = capsys.readouterr().out
    line = next(ln for ln in out.splitlines() if ln.startswith(wa.HASH_ENV + "="))
    assert wa.verify_password(PW, line.split("=", 1)[1])
    assert PW not in out


def test_cli_rejects_mismatch_short_and_bad_usage(monkeypatch, capsys):
    answers = iter([PW, "different pass"])
    monkeypatch.setattr(wa.getpass, "getpass", lambda prompt="": next(answers))
    assert wa._cli(["hash"]) == 1
    monkeypatch.setattr(wa.getpass, "getpass", lambda prompt="": "short")
    assert wa._cli(["hash"]) == 1
    assert wa._cli([]) == 2 and wa._cli(["hash", "x"]) == 2
    assert wa.HASH_ENV + "=" not in capsys.readouterr().out


def test_session_csrf_non_ascii_token_is_false_not_typeerror(auth):
    _, sid = auth.login(PW)
    assert auth.session_csrf_ok(sid, "\u00e9") is False
