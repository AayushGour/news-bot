"""Safe line-level editing of the phone's ``.env`` (used by the gateway ``/config`` page).

Stdlib only (``phone/bin/gateway.py`` imports it from the repo, like ``web_auth``).

``.env`` is *sourced by bash* (``phone/bin/svc``: ``set -a; . ./.env``), so a value that is
written wrongly is code execution or an injected line. The rules that prevent that:

* Keys match ``^[A-Z][A-Z0-9_]{0,63}$``.
* Values: printable characters only (no newline, CR, NUL, tab, control chars), no single
  quote, no ``\\\\`` (python-dotenv reads it as one backslash, bash as two), no ``${`` (python-dotenv
  interpolates it even inside single quotes, bash does not), at most
  ``VALUE_MAX`` chars. Written single-quoted (bash takes everything literally inside) unless
  the value is entirely ``SAFE_UNQUOTED``.
* Comments, blank lines, order and unknown lines are left exactly as they were. A key's
  line is replaced in place; a new key is appended. Duplicate keys: the LAST line wins in
  bash and dotenv, so edit replaces the last one and delete removes every one.
* Write is atomic (temp file in the same dir + ``os.replace``, 0600, fsync) after a 0600
  backup ``.env.bak-<UTC>`` of the previous file; the newest ``KEEP_BACKUPS`` are kept.
* A caller passes the digest of the text it rendered; a changed file is refused.

Error messages never contain a value.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from collections.abc import Callable

ENV_MAX = 65536  # bytes of .env we will read / edit
VALUE_MAX = 4096
KEEP_BACKUPS = 5
BACKUP_PREFIX = ".env.bak-"
KEY_RE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
SAFE_UNQUOTED = re.compile(r"[A-Za-z0-9_.,:/@%+=-]*")
_LINE_RE = re.compile(r"\s*(export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)")
FILE_MODE = 0o600

MSG_BAD_KEY = "Name must be A-Z, 0-9 and _, start with a letter, max 64 characters."
MSG_BAD_VALUE = (
    "Value must be printable text without ', double backslashes or ${, "
    f"max {VALUE_MAX} characters."
)
MSG_TOO_BIG = "The .env file is too large or not valid UTF-8 to edit here."
MSG_CHANGED = "The .env file changed since this page was loaded. Reload and retry."
MSG_MULTILINE = "That setting has a multi-line value; edit it over SSH."
MSG_PROTECTED = "That setting cannot be changed from this page."


class EnvError(ValueError):
    """A refused edit. ``str()`` is safe to show (never contains a value)."""


class EnvChanged(EnvError):
    """The file differs from the digest the caller rendered from (lost-update guard)."""


def valid_key(key: str) -> bool:
    return KEY_RE.fullmatch(key or "") is not None


def valid_value(value: str) -> bool:
    return (
        len(value) <= VALUE_MAX
        and value.isprintable()
        and "'" not in value
        and "\\\\" not in value
        and "${" not in value
        and not value.endswith("\\")
    )


def format_value(value: str) -> str:
    if not valid_value(value):
        raise EnvError(MSG_BAD_VALUE)
    return value if SAFE_UNQUOTED.fullmatch(value) else f"'{value}'"


def _decode(raw: str) -> str:
    v = raw.strip()
    if len(v) >= 2 and v[0] in "\"'" and v[-1] == v[0]:
        return v[1:-1]
    return v.split(" #")[0].rstrip()


def parse(text: str, wanted=None) -> dict[str, str]:
    """``{key: value}`` (last wins). Keeps only ``wanted`` keys when given."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = _LINE_RE.fullmatch(line)
        if m and (wanted is None or m.group(2) in wanted):
            out[m.group(2)] = _decode(m.group(3))
    return out


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def read(path: str) -> str:
    """The file's text. OSError if unreadable; EnvError if too big / not UTF-8."""
    with open(path, "rb") as f:
        raw = f.read(ENV_MAX + 1)
    if len(raw) > ENV_MAX:
        raise EnvError(MSG_TOO_BIG)
    try:
        return raw.decode()
    except UnicodeDecodeError:
        raise EnvError(MSG_TOO_BIG) from None


def _key_lines(lines: list[str], key: str) -> list[int]:
    out = []
    for i, line in enumerate(lines):
        m = None if line.lstrip().startswith("#") else _LINE_RE.fullmatch(line)
        if m and m.group(2) == key:
            out.append(i)
    return out


#: The only line shapes we will replace or delete (allow-list, not escape counting): a
#: single-quoted, double-quoted (no backslash) or plain word, then an optional comment.
#: Anything else (escapes, continuations, odd quoting, shell syntax) may span lines.
#: Only space/tab before `#`: bash treats other blanks (\f, \v, NBSP) as part of the word.
_SAFE_VALUE = re.compile(
    r"""(?:'[^']*'|"[^"\\`$]*"|[^'"\\\s#`$(){}<>|&;!]*)(?:[ \t]+#.*)?""", re.S
)


def _refuse_multiline(lines: list[str], idx: list[int]) -> None:
    """Replacing one line of a multi-line value would leave the rest behind as bash
    commands, so refuse any line not matching ``_SAFE_VALUE``."""
    for i in idx:
        if not _SAFE_VALUE.fullmatch(
            _LINE_RE.fullmatch(lines[i]).group(3).strip(" \t")
        ):
            raise EnvError(MSG_MULTILINE)


def set_key(text: str, key: str, value: str) -> str:
    """Replace the (last) line of ``key`` in place, or append a new one."""
    if not valid_key(key):
        raise EnvError(MSG_BAD_KEY)
    lines = text.split("\n")
    hits = _key_lines(lines, key)
    _refuse_multiline(lines, hits[-1:])
    export = "export " if hits and _LINE_RE.fullmatch(lines[hits[-1]]).group(1) else ""
    new = f"{export}{key}={format_value(value)}"
    if hits:
        lines[hits[-1]] = new
    elif lines[-1] == "":  # keep the trailing newline
        lines.insert(len(lines) - 1, new)
    else:
        lines.append(new)
    return "\n".join(lines)


def delete_key(text: str, key: str) -> str:
    """Remove every line of ``key`` (removing only the last would resurrect an older one)."""
    if not valid_key(key):
        raise EnvError(MSG_BAD_KEY)
    lines = text.split("\n")
    hits = _key_lines(lines, key)
    _refuse_multiline(lines, hits)
    drop = set(hits)
    return "\n".join(line for i, line in enumerate(lines) if i not in drop)


def _write_new(path: str, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _backup(path: str, old: str) -> str:
    """Write ``.env.bak-<UTC>`` (0600) next to ``path``; prune to the newest KEEP_BACKUPS."""
    d = os.path.dirname(path)
    # microseconds: the name sorts by age and is never reused after a prune
    now = time.time()
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(now))
    stamp += f"{int(now * 1e6) % 10**6:06d}Z"
    name = BACKUP_PREFIX + stamp
    _write_new(os.path.join(d, name), old.encode())
    baks = sorted(f for f in os.listdir(d) if f.startswith(BACKUP_PREFIX))
    for old_name in baks[:-KEEP_BACKUPS]:
        try:
            os.remove(os.path.join(d, old_name))
        except OSError:
            pass
    return name


def apply(path: str, expected_digest: str, edit: Callable[[str], str]) -> str:
    """Read ``path``; refuse if it no longer matches ``expected_digest``; back it up;
    atomically write ``edit(text)``. Returns the backup file name."""
    path = os.path.realpath(path)  # a symlinked .env is edited where it points
    text = read(path)
    if digest(text) != expected_digest:
        raise EnvChanged(MSG_CHANGED)
    new = edit(text)
    backup = _backup(path, text)
    tmp = f"{path}.tmp-{os.getpid()}"
    try:
        _write_new(tmp, new.encode())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    try:  # make the rename durable; not every FS allows opening a dir
        dfd = os.open(os.path.dirname(path), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass
    return backup
