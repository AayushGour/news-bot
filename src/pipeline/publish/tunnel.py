"""Where the media host is reachable from the public internet, right now.

Instagram fetches slides from a URL it resolves itself, so that URL has to be
public. Local storage sits behind a Cloudflare quick tunnel, and a quick
tunnel's hostname is regenerated every time cloudflared starts. Pinning it in
R2_PUBLIC_BASE meant the config was stale from the next restart onward: item
100 was uploaded against a hostname that no longer resolved, Instagram fetched
nothing, and the failure surfaced as "Only photo or video can be accepted as
media type" — a message about file formats, for a DNS problem.

A hostname that changes on its own schedule is not configuration. The tunnel
supervisor writes the live origin to a file as soon as cloudflared reports it,
and uploads read that file at the moment they need it. R2_PUBLIC_BASE stays as
the fallback so a stable host — a named tunnel, a real bucket, a CDN — still
works by being set the ordinary way, and nothing here has to know which it is.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import signal
import sys
from pathlib import Path

from ..config import DEFAULT_TUNNEL_TARGET

log = logging.getLogger(__name__)

#: Written by scripts/tunnel.py, read at upload time. Deliberately a file
#: rather than an environment variable: the pipeline is a long-lived process
#: and the tunnel can be restarted underneath it, which an env var read at
#: startup could never reflect.
ORIGIN_FILE = Path(__file__).resolve().parents[3] / "data" / "tunnel-origin.txt"


def live_origin(path: Path | None = None) -> str:
    """The origin the tunnel currently answers on, or "" if unknown."""
    target = path or ORIGIN_FILE
    try:
        origin = target.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    # A half-written file, or a leftover from a failed start, must not become
    # the base of every media URL in a post.
    if not origin.startswith("https://"):
        if origin:
            log.warning("ignoring malformed tunnel origin %r in %s", origin[:60], target)
        return ""
    return origin.rstrip("/")


def public_base(settings, path: Path | None = None) -> str:
    """The base every media URL is built from.

    The live tunnel wins over the configured value, because the configured
    value cannot track a hostname that changes without anyone editing it. When
    no tunnel is running this returns R2_PUBLIC_BASE unchanged, so a hosted
    bucket or a named tunnel needs no special case.
    """
    origin = live_origin(path)
    if not origin:
        return (settings.r2_public_base or "").rstrip("/")
    bucket = (settings.r2_bucket or "").strip("/")
    return f"{origin}/{bucket}" if bucket else origin


# --------------------------------------------------------------- supervision

#: cloudflared prints the hostname it was assigned once, in a startup banner —
#: but it also mentions https://api.trycloudflare.com in ordinary log lines,
#: and a pattern that accepted any subdomain published THAT as the origin,
#: which would have sent Instagram to Cloudflare's API for every slide.
#: An assigned quick-tunnel hostname is always a hyphenated slug
#: ("talks-protective-columnists-copper"); the service endpoints are single
#: words. Requiring at least one hyphen separates them.
_ORIGIN_RE = re.compile(rb"https://[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com")

#: Wait before restarting a tunnel that exited. Short — every second down is a
#: publish that cannot run — but not zero, so a persistent failure cannot spin.
RESTART_DELAY_S = 5

#: How often to confirm the published origin still answers. A quick tunnel's
#: hostname can be withdrawn while cloudflared keeps running and retrying
#: internally: one ran for 29 hours after its hostname went NXDOMAIN, still
#: advertising it, and two finished decks failed publishing against it. Process
#: liveness is not tunnel liveness, so it has to be checked directly.
HEALTHCHECK_INTERVAL_S = 120

#: Consecutive failed probes before the tunnel is declared dead. One failure is
#: a blip on a residential connection; three in a row is the hostname being
#: gone.
HEALTHCHECK_FAILURES = 3

#: A probe is about reachability, not content — any HTTP response proves the
#: edge is still routing to us, including a 403 from the bucket root.
HEALTHCHECK_TIMEOUT_S = 20

#: How much of cloudflared's output to keep for a failure report.
TAIL_LINES = 12


#: Pid of the cloudflared this process spawned; swept at the next startup if the
#: app died without stopping it (a crash leaves it running, parent pid 1).
PIDFILE = ORIGIN_FILE.with_name("cloudflared.pid")
_CMDLINE_MARK = b"cloudflared\x00tunnel"
_PR_SET_PDEATHSIG = 1  # linux/prctl.h


def _load_prctl():
    """libc's prctl on Linux (Android's Python reports "android"), else None.
    Resolved at import, never in the fork."""
    if not sys.platform.startswith(("linux", "android")):
        return None
    import ctypes
    return ctypes.CDLL(None).prctl


_PRCTL = _load_prctl()


def _die_with_parent() -> None:
    """preexec_fn: have the kernel SIGTERM cloudflared when the app exits, however it exits.

    Runs in the forked child of a multithreaded process, so it must not import or
    dlopen anything (can deadlock on a lock another thread held at fork).
    """
    if _PRCTL is not None:
        _PRCTL(_PR_SET_PDEATHSIG, signal.SIGTERM)


def sweep_stale_cloudflared(pidfile: Path | None = None, proc: Path = Path("/proc")) -> bool:
    """Kill a cloudflared left by a previous run. Returns True if one was killed.

    The pid is only trusted if /proc/<pid>/cmdline still says cloudflared tunnel;
    pids are reused, and the pidfile must never be a way to kill something else.
    """
    target = pidfile or PIDFILE
    try:
        pid = int(target.read_text().strip())
        cmdline = (proc / str(pid) / "cmdline").read_bytes()
    except (OSError, ValueError):
        target.unlink(missing_ok=True)
        return False
    target.unlink(missing_ok=True)
    if _CMDLINE_MARK not in cmdline:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    log.warning("killed stale cloudflared (pid %s) from a previous run", pid)
    return True


def _write_origin(origin: str) -> None:
    ORIGIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Write-then-rename. An upload reading this file mid-write would otherwise
    # build every media URL in a post out of half a hostname.
    temp = ORIGIN_FILE.with_suffix(".tmp")
    temp.write_text(origin + "\n", encoding="utf-8")
    temp.replace(ORIGIN_FILE)
    log.info("tunnel origin published: %s", origin)


def clear_origin() -> None:
    """Drop the origin so uploads fall back to the configured base.

    A stale origin is worse than none: it names a host that resolves to
    nothing, which Instagram reports as a media-type error.
    """
    try:
        ORIGIN_FILE.unlink()
        log.info("tunnel origin cleared")
    except FileNotFoundError:
        pass


async def _probe(origin: str) -> bool:
    """Is the edge still routing to us? Any HTTP answer means yes."""
    try:
        import httpx
        async with httpx.AsyncClient(timeout=HEALTHCHECK_TIMEOUT_S) as client:
            await client.get(origin, follow_redirects=False)
        return True
    except Exception:  # noqa: BLE001 - deliberate, see below
        # Any failure at all means the edge is not routing to us: DNS gone,
        # connection refused, TLS broken, timeout. The probe's only job is to
        # answer that one question, and a probe that propagated an exception
        # would take down the supervisor watching the tunnel.
        return False


async def _watch_health(stop: asyncio.Event) -> None:
    """Return when the published origin has stopped answering.

    cloudflared does not exit when its hostname is withdrawn — it keeps
    running and retrying, so the supervisor's restart-on-exit never fires and
    the origin file goes on naming a host that no longer resolves. Returning
    from here is the signal to kill the process and let the normal restart
    path publish a fresh hostname.
    """
    failures = 0
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=HEALTHCHECK_INTERVAL_S)
            return  # asked to stop
        except TimeoutError:
            pass
        origin = live_origin()
        if not origin:
            continue  # nothing published yet; the reader will get there
        if await _probe(origin):
            failures = 0
            continue
        failures += 1
        log.warning("tunnel origin %s did not answer (%d/%d)",
                    origin, failures, HEALTHCHECK_FAILURES)
        if failures >= HEALTHCHECK_FAILURES:
            # Drop it immediately: an origin that names a dead host is worse
            # than none, because uploads would build every media URL from it
            # instead of falling back to the configured base.
            clear_origin()
            log.error("tunnel origin %s is gone; restarting cloudflared", origin)
            return

async def _run_once(stop: asyncio.Event, target: str) -> None:
    """Run one cloudflared process fronting ``target`` until it or ``stop`` ends."""
    process = await asyncio.create_subprocess_exec(
        "cloudflared", "tunnel", "--url", target, "--no-autoupdate",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        preexec_fn=_die_with_parent,
    )
    PIDFILE.parent.mkdir(parents=True, exist_ok=True)
    PIDFILE.write_text(str(process.pid))
    log.info("cloudflared started (pid %s) fronting %s", process.pid, target)
    seen = False

    # cloudflared's own output is the only account of why it failed, and
    # discarding it left "exited without ever printing a hostname" as the
    # entire diagnosis. Keep a short tail to log if that happens.
    tail: list[str] = []

    async def read() -> None:
        nonlocal seen
        assert process.stdout is not None
        async for line in process.stdout:
            text = line.decode(errors="replace").rstrip()
            tail.append(text)
            del tail[:-TAIL_LINES]
            match = _ORIGIN_RE.search(line)
            if match and not seen:
                seen = True
                _write_origin(match.group(0).decode())

    reader = asyncio.create_task(read())
    waiter = asyncio.create_task(process.wait())
    stopper = asyncio.create_task(stop.wait())
    health = asyncio.create_task(_watch_health(stop))
    try:
        done, _ = await asyncio.wait(
            {waiter, stopper, health}, return_when=asyncio.FIRST_COMPLETED)
        if waiter not in done:
            # Either we were asked to stop, or the health watch decided the
            # tunnel is dead despite the process still being up. Both mean
            # this cloudflared has to go.
            process.terminate()
            await waiter
    finally:
        for task in (reader, waiter, stopper, health):
            task.cancel()
        if process.returncode is None:
            # Cancelled mid-run (app shutdown): ask it to go, and keep the pidfile
            # so the next start's sweep kills it if it outlives us.
            try:
                process.terminate()
            except ProcessLookupError:
                pass
        else:
            PIDFILE.unlink(missing_ok=True)
        clear_origin()
    if not seen:
        log.error("cloudflared exited without ever printing a hostname; last "
                  "output:\n%s", "\n".join(tail) or "(nothing)")


async def supervise(stop: asyncio.Event, target: str = DEFAULT_TUNNEL_TARGET) -> None:
    """Keep a quick tunnel up for the life of the process.

    Runs inside the pipeline rather than as its own launchd job: macOS blocks
    newly added background items until a human approves them in System
    Settings, so a second service silently exits 78 until someone notices.
    Tying the tunnel to the process that depends on it also means it cannot be
    running while the pipeline is not, or the reverse.

    ``target`` is what cloudflared fronts (``Settings.tunnel_target``): MinIO's
    S3 port, which serves the bucket over HTTP.
    """
    sweep_stale_cloudflared()
    while not stop.is_set():
        try:
            await _run_once(stop, target)
        except FileNotFoundError:
            log.error("cloudflared is not installed; media URLs will use "
                      "R2_PUBLIC_BASE unchanged")
            return
        except asyncio.CancelledError:
            clear_origin()
            raise
        except Exception:
            log.exception("tunnel supervisor failed")
        if stop.is_set():
            break
        log.warning("tunnel down; restarting in %ss", RESTART_DELAY_S)
        try:
            await asyncio.wait_for(stop.wait(), timeout=RESTART_DELAY_S)
        except TimeoutError:
            pass
    clear_origin()
