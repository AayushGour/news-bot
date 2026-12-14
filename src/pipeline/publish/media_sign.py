"""Signed, expiring media paths. Stdlib only, no package imports.

One file, two users: media_host signs the URLs Instagram fetches, and
news-bot-phone stack/bin/mediaproxy.py (imports this file from the repo) verifies
them. The proxy sits on the public internet, so it never forwards the caller's
path: it rebuilds the bucket key from the groups captured here.

The signature rides in the PATH, not a query string: Instagram parses a raw
``&`` in ``image_url`` as Graph parameters (error 2207052).

    /m/<exp>/<sig>/items/<id>/item<id>_slide_NN.(png|jpg)
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time

#: Hex chars of the SHA-256 HMAC kept in the URL (128 bits).
SIG_LEN = 32
#: Long enough for child creation, container polling and media_publish.
MEDIA_TTL_S = 6 * 3600
SIGNED_PREFIX = "/m"

_KEY = r"items/(?P<id>[0-9]{1,9})/item(?P=id)_slide_[0-9]{2}\.(?:png|jpg)"
_SIGNED_RE = re.compile(
    rf"{SIGNED_PREFIX}/(?P<exp>[0-9]{{10}})/(?P<sig>[0-9a-f]{{{SIG_LEN}}})/(?P<key>{_KEY})")
#: The pre-signing shape: optional bucket name, then the same key.
_LEGACY_RE = re.compile(rf"(?:/[A-Za-z0-9_-]+)?/(?P<key>{_KEY})")
_KEY_RE = re.compile(_KEY)


def _mac(secret: str, exp: int, key: str) -> str:
    return hmac.new(secret.encode(), f"{exp}:{key}".encode(),
                    hashlib.sha256).hexdigest()[:SIG_LEN]


def sign_path(secret: str, key: str, now: float | None = None) -> str:
    """The public path for bucket ``key``. Raises ValueError for a key the proxy would refuse."""
    if not _KEY_RE.fullmatch(key):
        raise ValueError(f"not a servable media key: {key!r}")
    exp = int((time.time() if now is None else now) + MEDIA_TTL_S)
    return f"{SIGNED_PREFIX}/{exp}/{_mac(secret, exp, key)}/{key}"


def verify_path(secret: str, path: str, now: float | None = None) -> str | None:
    """The bucket key to serve, or None (caller answers a bare 404)."""
    m = _SIGNED_RE.fullmatch(path)
    if not secret or not m:
        return None
    exp, key = int(m["exp"]), m["key"]
    if exp < (time.time() if now is None else now):
        return None
    if not hmac.compare_digest(m["sig"], _mac(secret, exp, key)):
        return None
    return key


def legacy_key(path: str) -> str | None:
    """Bucket key for an unsigned path (rollout fallback only), or None."""
    m = _LEGACY_RE.fullmatch(path)
    return m["key"] if m else None
