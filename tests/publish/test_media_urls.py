"""media_host signs when MEDIA_URL_SECRET is set; post-publish delete; tunnel hygiene (T411b)."""
import ctypes
import signal
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from pipeline.errors import Retryable
from pipeline.publish import instagram, media_host, media_sign, tunnel

ORIGIN = "https://soft-recruiting-york-parliament.trycloudflare.com"
KEY = "items/5/item5_slide_01.png"


def cfg(settings, secret=""):
    return replace(settings, r2_bucket="slides", media_url_secret=secret,
                   r2_public_base=f"{ORIGIN}/slides")


def test_unsigned_without_secret(settings):
    assert media_host.media_url(f"{ORIGIN}/slides", KEY, cfg(settings)) == f"{ORIGIN}/slides/{KEY}"


def test_signed_with_secret_drops_the_bucket_segment(settings):
    url = media_host.media_url(f"{ORIGIN}/slides", KEY, cfg(settings, "sek"))
    assert url.startswith(f"{ORIGIN}/m/") and "?" not in url and "&" not in url
    assert media_sign.verify_path("sek", url.removeprefix(ORIGIN)) == KEY


def test_current_urls_re_signs_with_a_fresh_expiry(settings, monkeypatch):
    s = cfg(settings, "sek")
    monkeypatch.setattr(media_host, "public_base", lambda _s: f"{ORIGIN}/slides")
    stale = f"{ORIGIN}{media_sign.sign_path('sek', KEY, now=1_000_000_000)}"
    [fresh] = media_host.current_urls(5, [stale], s)
    assert fresh != stale
    assert media_sign.verify_path("sek", fresh.removeprefix(ORIGIN)) == KEY


def test_current_urls_legacy_shape_without_secret(settings, monkeypatch):
    monkeypatch.setattr(media_host, "public_base", lambda _s: "https://new.example/slides")
    out = media_host.current_urls(5, [f"https://old.example/slides/{KEY}"], cfg(settings))
    assert out == [f"https://new.example/slides/{KEY}"]


# ---- post-publish delete -------------------------------------------------

class _Store:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def purge_item(self, item_id, apply):
        self.calls.append((item_id, apply))
        if self.fail:
            raise RuntimeError("s3 down")
        return 1, 1


async def test_purge_called_for_the_item(settings, monkeypatch):
    store = _Store()
    monkeypatch.setattr("pipeline.retention.build_store", lambda _s: store)
    await instagram._purge_published_media(9, settings)
    assert store.calls == [(9, True)]


async def test_purge_error_is_swallowed(settings, monkeypatch):
    store = _Store(fail=True)
    monkeypatch.setattr("pipeline.retention.build_store", lambda _s: store)
    await instagram._purge_published_media(9, settings)
    assert store.calls == [(9, True)]


async def test_purge_not_configured_is_a_noop(settings, monkeypatch):
    monkeypatch.setattr("pipeline.retention.build_store", lambda _s: None)
    await instagram._purge_published_media(9, settings)


async def test_publish_purges_on_success_not_on_failure(settings, monkeypatch):
    calls = []

    async def fake_purge(item_id, _s):
        calls.append(item_id)

    monkeypatch.setattr(instagram, "_purge_published_media", fake_purge)

    class DB:
        async def published_since(self, _h):
            return 0

        async def update_fields(self, *a):
            pass

    item = SimpleNamespace(id=3, ig_post_id=None, media_urls=["https://x/1.png"],
                           ig_child_ids=[], ig_carousel_id=None, caption="")
    s = replace(settings, dry_run=False, ig_user_id="1", ig_access_token="t")

    async def noop(*a, **k):
        return None

    async def paced(*a, **k):
        return 0

    async def ok(*a, **k):
        return "POST1"

    async def boom(*a, **k):
        raise Retryable("nope")

    monkeypatch.setattr(instagram, "_pacing_remaining_s", paced)
    monkeypatch.setattr(instagram, "current_urls", lambda i, u, st: u)
    monkeypatch.setattr(instagram, "_verify_media_reachable", noop)
    monkeypatch.setattr(instagram, "_ensure_children", noop)
    monkeypatch.setattr(instagram, "_ensure_carousel", noop)

    monkeypatch.setattr(instagram, "_publish", ok)
    assert await instagram.publish_carousel(item, None, DB(), s) == "POST1"
    assert calls == [3]

    monkeypatch.setattr(instagram, "_publish", boom)
    with pytest.raises(Retryable):
        await instagram.publish_carousel(item, None, DB(), s)
    assert calls == [3]


# ---- cloudflared hygiene -------------------------------------------------

def test_preexec_uses_the_import_time_handle_and_does_no_import(monkeypatch):
    seen = []
    monkeypatch.setattr(tunnel, "_PRCTL", lambda *a: seen.append(a) or 0)
    monkeypatch.setattr(ctypes, "CDLL", lambda _n: pytest.fail("dlopen in preexec_fn"))
    monkeypatch.setattr("builtins.__import__", lambda *a, **k: pytest.fail("import in preexec_fn"))
    tunnel._die_with_parent()
    monkeypatch.undo()
    assert seen == [(1, signal.SIGTERM)]


def test_preexec_noop_without_a_handle(monkeypatch):
    monkeypatch.setattr(tunnel, "_PRCTL", None)
    tunnel._die_with_parent()


def test_prctl_resolved_only_on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ctypes, "CDLL", lambda _n: pytest.fail("must not load libc"))
    assert tunnel._load_prctl() is None
    libc = SimpleNamespace(prctl="handle")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ctypes, "CDLL", lambda _n: libc)
    assert tunnel._load_prctl() == "handle"
    # Termux/Android Python reports "android", and the phone is where this matters.
    monkeypatch.setattr(sys, "platform", "android")
    assert tunnel._load_prctl() == "handle"


class _HungProcess:
    """A cloudflared that never exits on its own and never prints a hostname."""
    pid = 4321
    returncode = None

    def __init__(self):
        import asyncio
        self.stdout = asyncio.StreamReader()
        self.terminated = False

    async def wait(self):
        import asyncio
        await asyncio.Event().wait()

    def terminate(self):
        self.terminated = True


async def test_cancelled_run_terminates_cloudflared_and_keeps_the_pidfile(tmp_path, monkeypatch):
    """App shutdown cancels _run_once before it can stop cloudflared. Dropping the
    pidfile there left the sweep nothing to kill, so tunnels piled up (T411b, seen
    live on the phone)."""
    import asyncio
    proc = _HungProcess()

    async def fake_exec(*a, **k):
        return proc

    monkeypatch.setattr(tunnel.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(tunnel, "PIDFILE", tmp_path / "cloudflared.pid")
    monkeypatch.setattr(tunnel, "ORIGIN_FILE", tmp_path / "tunnel-origin.txt")
    task = asyncio.create_task(tunnel._run_once(asyncio.Event(), "http://localhost:9100"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert proc.terminated
    assert (tmp_path / "cloudflared.pid").read_text() == "4321"


def _fake_proc(tmp_path, pid, cmdline):
    d = tmp_path / "proc" / str(pid)
    d.mkdir(parents=True)
    (d / "cmdline").write_bytes(cmdline)
    return tmp_path / "proc"


def test_sweep_kills_only_a_verified_cloudflared(tmp_path, monkeypatch):
    kills = []
    monkeypatch.setattr(tunnel.os, "kill", lambda pid, sig: kills.append((pid, sig)))
    pidfile = tmp_path / "cf.pid"

    pidfile.write_text("4242")
    proc = _fake_proc(tmp_path, 4242, b"cloudflared\0tunnel\0--url\0http://x\0")
    assert tunnel.sweep_stale_cloudflared(pidfile, proc) is True
    assert kills == [(4242, signal.SIGTERM)] and not pidfile.exists()

    kills.clear()
    pidfile.write_text("77")  # pid reused by something else
    proc = _fake_proc(tmp_path, 77, b"python\0app.py\0")
    assert tunnel.sweep_stale_cloudflared(pidfile, proc) is False
    assert kills == [] and not pidfile.exists()


@pytest.mark.parametrize("content", ["", "notapid", "999999"])
def test_sweep_survives_a_bad_or_dead_pidfile(tmp_path, monkeypatch, content):
    monkeypatch.setattr(tunnel.os, "kill", lambda *a: pytest.fail("must not kill"))
    pidfile = tmp_path / "cf.pid"
    pidfile.write_text(content)
    assert tunnel.sweep_stale_cloudflared(pidfile, tmp_path / "proc") is False
