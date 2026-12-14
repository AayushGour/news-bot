"""One shared password login for the two web portals (phone gateway + admin dashboard).

Stdlib only and framework-free: both portals import this, and news-bot-phone ``stack/bin/gateway.py``
must stay stdlib-only. Pure functions plus two small classes; the portals own all HTTP.

Design (research/security/dashboard-auth.md, option 1): the tailnet is the network fence,
this is the second layer.

* The password is stored only as an scrypt hash (``salt_hex:hash_hex``) in the env var
  ``DASHBOARD_PASSWORD_HASH``. Make it with ``python -m pipeline.web_auth hash``.
  The separator is ``:`` not ``$`` on purpose: ``svc`` sources ``.env`` with bash, which
  would expand ``$...`` inside an unquoted value.
* FAIL CLOSED: no hash, or a malformed one, means ``Auth.enabled`` is False and the
  portals must serve nothing but a "login disabled" notice.
* Sessions are 256-bit random ids in a server-side dict; 30 min idle / 12 h absolute.
  A restart logs everyone out (fine for one owner).
* Lockout is global (one user): 5 failures in 15 min refuse every login for 15 min, even
  with the right password. A tailnet peer can therefore lock the owner out for 15 min;
  that is the accepted price of not being guessable.
* The password and session id are never logged here (this module logs nothing).
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import os
import secrets
import sys
import time
from collections.abc import Callable, Mapping
from http.cookies import SimpleCookie

#: The one env var both portals read (the dashboard through ``Settings``).
HASH_ENV = "DASHBOARD_PASSWORD_HASH"

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1  # ~16 MiB: phone-friendly
SALT_BYTES = 16
HASH_BYTES = 64  # scrypt dklen default
MIN_PASSWORD_LEN = 10

SESSION_IDLE_S = 30 * 60
SESSION_ABSOLUTE_S = 12 * 3600
SESSION_ID_BYTES = 32  # 256 bit

LOCK_AFTER = 5  # failures within LOCK_WINDOW_S ...
LOCK_WINDOW_S = 15 * 60
LOCK_S = 15 * 60  # ... refuse logins this long
#: Callers sleep this long after a failed login (the gateway is single-threaded,
#: the dashboard uses ``asyncio.sleep``); this module never blocks.
FAIL_DELAY_S = 1.0

CSRF_TTL_S = 600
CSRF_MAX_TOKENS = 5000  # unauthenticated GET /login issues tokens: bound the memory

LOGIN_PATH = "/login"
LOGOUT_PATH = "/logout"
LOGIN_OK, LOGIN_BAD, LOGIN_LOCKED = "ok", "bad", "locked"

MSG_BAD_PASSWORD = "Wrong password."
MSG_LOCKED = "Too many attempts. Try again in 15 minutes."
MSG_DISABLED = f"Login disabled: set {HASH_ENV} (python -m pipeline.web_auth hash)."

HTTPS_PROTO_HEADER = "X-Forwarded-Proto"
LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1"})

#: Both portals inline their CSS and a little JS, hence 'unsafe-inline'. Everything else
#: is same-origin only; no framing; forms may only post back to this origin.
CSP = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


# --------------------------------------------------------------------------- hashing


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode(),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=HASH_BYTES,
    )


def hash_password(password: str) -> str:
    salt = os.urandom(SALT_BYTES)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


def parse_hash(stored: str) -> tuple[bytes, bytes] | None:
    """``(salt, hash)`` if ``stored`` is exactly ``salt_hex:hash_hex`` of the right sizes."""
    try:
        salt_hex, hash_hex = (stored or "").strip().split(":")
        salt, want = bytes.fromhex(salt_hex), bytes.fromhex(hash_hex)
    except ValueError:
        return None
    if len(salt) != SALT_BYTES or len(want) != HASH_BYTES:
        return None
    return salt, want


def verify_password(password: str, stored: str) -> bool:
    parsed = parse_hash(stored)
    if parsed is None:
        return False
    salt, want = parsed
    return hmac.compare_digest(_scrypt(password, salt), want)


# --------------------------------------------------------------------------- CSRF


class CsrfStore:
    """Single-use form tokens with a TTL, bounded in size."""

    def __init__(
        self,
        ttl: float = CSRF_TTL_S,
        max_tokens: int = CSRF_MAX_TOKENS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.ttl, self.max_tokens, self.clock = ttl, max_tokens, clock
        self.tokens: dict[str, float] = {}

    def issue(self) -> str:
        now = self.clock()
        for k in [k for k, exp in self.tokens.items() if exp < now]:
            del self.tokens[k]
        # dicts keep insertion order: drop the oldest
        while len(self.tokens) >= self.max_tokens:
            del self.tokens[next(iter(self.tokens))]
        token = secrets.token_urlsafe(24)
        self.tokens[token] = now + self.ttl
        return token

    def consume(self, token: str) -> bool:
        return self.tokens.pop(token, 0) >= self.clock()


# --------------------------------------------------------------------------- sessions


_COOKIE_ATTRS = "Path=/; HttpOnly; SameSite=Strict"


class Auth:
    """Login state for one portal process: session store + global lockout."""

    def __init__(
        self,
        stored_hash: str,
        *,
        cookie_name: str,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.stored = stored_hash or ""
        self.cookie_name = cookie_name
        self.clock = clock
        self.sessions: dict[str, dict[str, float]] = {}
        self._fails: list[float] = []
        self._locked_until = 0.0
        self._csrf_key = secrets.token_bytes(32)

    @property
    def enabled(self) -> bool:
        return parse_hash(self.stored) is not None

    # -- login / logout
    def locked(self) -> bool:
        return self.clock() < self._locked_until

    def check_password(self, password: str) -> str:
        """``LOGIN_OK`` / ``LOGIN_BAD`` / ``LOGIN_LOCKED``. Failures count toward the one
        global lockout; used by login and by re-auth on sensitive actions."""
        now = self.clock()
        if not self.enabled or now < self._locked_until:
            return LOGIN_LOCKED if self.enabled else LOGIN_BAD
        if not verify_password(password, self.stored):
            self._fails = [t for t in self._fails if now - t < LOCK_WINDOW_S] + [now]
            if len(self._fails) >= LOCK_AFTER:
                self._locked_until, self._fails = now + LOCK_S, []
            return LOGIN_BAD
        self._fails = []
        return LOGIN_OK

    def login(self, password: str) -> tuple[str, str | None]:
        """``(LOGIN_OK, session_id)`` or ``(LOGIN_BAD | LOGIN_LOCKED, None)``."""
        state = self.check_password(password)
        return state, (self.create_session() if state == LOGIN_OK else None)

    def create_session(self) -> str:
        now = self.clock()
        self._expire(now)
        sid = secrets.token_urlsafe(SESSION_ID_BYTES)  # fresh on every login
        self.sessions[sid] = {"created": now, "seen": now}
        return sid

    def _expire(self, now: float) -> None:
        for sid in [
            s
            for s, v in self.sessions.items()
            if now - v["seen"] > SESSION_IDLE_S
            or now - v["created"] > SESSION_ABSOLUTE_S
        ]:
            del self.sessions[sid]

    def sid_from_cookie(self, cookie_header: str | None) -> str | None:
        try:
            jar = SimpleCookie(cookie_header or "")
        except Exception:  # a malformed Cookie header is just "no session"
            return None
        morsel = jar.get(self.cookie_name)
        return morsel.value if morsel else None

    def session_id(self, cookie_header: str | None) -> str | None:
        """The live session id for this ``Cookie`` header (and touches it), else None.
        Always None while ``enabled`` is False."""
        sid = self.sid_from_cookie(cookie_header)
        if not self.enabled or sid is None:
            return None
        now = self.clock()
        s = self.sessions.get(sid)
        if s is None:
            return None
        if now - s["seen"] > SESSION_IDLE_S or now - s["created"] > SESSION_ABSOLUTE_S:
            del self.sessions[sid]
            return None
        s["seen"] = now
        return sid

    def logout(self, sid: str | None) -> None:
        self.sessions.pop(sid or "", None)

    # -- logout-form CSRF: bound to the session, stateless
    def session_csrf(self, sid: str) -> str:
        return hmac.new(self._csrf_key, sid.encode(), hashlib.sha256).hexdigest()

    def session_csrf_ok(self, sid: str | None, token: str) -> bool:
        # bytes: compare_digest raises TypeError on non-ASCII str
        return bool(sid) and hmac.compare_digest(
            self.session_csrf(sid).encode(), (token or "").encode()
        )

    # -- cookie
    def set_cookie(self, sid: str, secure: bool) -> str:
        return f"{self.cookie_name}={sid}; {_COOKIE_ATTRS}" + (
            "; Secure" if secure else ""
        )

    def clear_cookie(self, secure: bool) -> str:
        return f"{self.cookie_name}=; {_COOKIE_ATTRS}; Max-Age=0" + (
            "; Secure" if secure else ""
        )


def is_https(headers: Mapping[str, str], peer_ip: str) -> bool:
    """True only when a local reverse proxy (``tailscale serve``) says it spoke HTTPS.
    The header is trusted from loopback peers only, so a client cannot forge it."""
    return (
        peer_ip in LOOPBACK_PEERS
        and (headers.get(HTTPS_PROTO_HEADER) or "").lower() == "https"
    )


# --------------------------------------------------------------------------- CLI


def _cli(argv: list[str]) -> int:
    if argv != ["hash"]:
        print("usage: python -m pipeline.web_auth hash", file=sys.stderr)
        return 2
    first = getpass.getpass("New portal password: ")
    if len(first) < MIN_PASSWORD_LEN:
        print(f"Too short (minimum {MIN_PASSWORD_LEN} characters).", file=sys.stderr)
        return 1
    if first != getpass.getpass("Repeat password: "):
        print("Passwords differ.", file=sys.stderr)
        return 1
    print(
        f"\nAdd this line to ~/news-bot/.env on the phone:\n\n{HASH_ENV}={hash_password(first)}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
