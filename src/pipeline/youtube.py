"""YouTube videos: captions, chapters and still frames, through yt-dlp and ffmpeg.

A leaf module like ``reddit``: ``extract`` hands it a link and gets back data, and no
later stage touches YouTube. The pasted link only supplies a validated video id; every
command is an argument list built from that id, run with an environment that carries
none of the pipeline's secrets.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .errors import Retryable, Terminal

log = logging.getLogger(__name__)

HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"})
SHORT_HOST = "youtu.be"
#: Stills and transcripts live here, under media_dir.
MEDIA_DIR = "video"
_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{10}|-[A-Za-z0-9_][A-Za-z0-9_-]{9}")
_PATH_ID = re.compile(r"/(?:shorts|live|embed|v)/([^/]+)/?")

#: Editorial: past this, one evening of transcription and six parts cannot do it justice.
MAX_DURATION_S = 3 * 3600
#: A still this often is enough to find the slide or demo behind any point.
FRAME_EVERY_S = 15
INFO_TIMEOUT_S = 180
AUDIO_TIMEOUT_S = 900
#: Other items wait while stills are fetched, and a post works without them. Measured on
#: the phone: 72s for both steps on a one-hour video.
VIDEO_TIMEOUT_S = 300
FRAMES_TIMEOUT_S = 300
MAX_DOWNLOAD = "1G"

#: What a child process may see. Everything else (tokens, keys) stays here.
_ENV_KEEP = ("PATH", "HOME", "TMPDIR", "LANG", "PREFIX", "LD_LIBRARY_PATH", "LD_PRELOAD",
             "ANDROID_ROOT", "ANDROID_DATA", "SSL_CERT_FILE", "VIRTUAL_ENV", "PYTHONPATH")

_PERMANENT = (
    ("private video", "the video is private"),
    ("members-only", "the video is for channel members only"),
    ("this channel's members", "the video is for channel members only"),
    ("premieres in", "it has not started yet"),
    ("will begin in", "it has not started yet"),
    ("confirm your age", "the video is age-restricted"),
    ("video unavailable", "the video is unavailable or was removed"),
    ("has been removed", "the video was removed"),
    ("requires payment", "the video has to be bought"),
)


def video_id(url: str) -> str | None:
    """The 11-character id of a YouTube video link, else None."""
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if host == SHORT_HOST:
        found = parts.path.strip("/")
    elif host in HOSTS:
        if parts.path.rstrip("/") == "/watch":
            found = (parse_qs(parts.query).get("v") or [""])[0]
        else:
            match = _PATH_ID.fullmatch(parts.path)
            found = match.group(1) if match else ""
    else:
        return None
    return found if _ID.fullmatch(found) else None


def watch_url(vid: str, at: float | None = None) -> str:
    return f"https://www.youtube.com/watch?v={vid}" + (f"&t={int(at)}s" if at else "")


def child_env() -> dict[str, str]:
    return {k: v for k in _ENV_KEEP if (v := os.environ.get(k)) is not None}


async def run(cmd: list[str], timeout: float) -> tuple[int, bytes, str]:
    """(exit code, stdout, stderr). The child never outlives this call."""
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env=child_env(),
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        raise Retryable(f"{Path(cmd[0]).name} took longer than {timeout:.0f}s") from None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    return proc.returncode, out, err.decode(errors="replace")


async def _ytdlp(args: list[str], vid: str, timeout: float) -> bytes:
    rc, out, err = await run(
        [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-progress",
         "--js-runtimes", "node", "--max-filesize", MAX_DOWNLOAD, *args, "--", watch_url(vid)],
        timeout)
    if rc == 0:
        return out
    lowered = err.lower()
    for needle, reason in _PERMANENT:
        if needle in lowered:
            raise Terminal(f"Can't use this YouTube video: {reason}.")
    last = next((ln for ln in reversed(err.splitlines()) if ln.startswith("ERROR")), err[-200:])
    if "not a bot" in lowered:
        raise Retryable(f"YouTube is asking this network to prove it is not a bot: {last[:200]}")
    raise Retryable(f"yt-dlp failed (it may need updating): {last[:200]}")


async def info(vid: str) -> dict:
    """The video's metadata, or an error saying why it cannot be used."""
    meta = json.loads(await _ytdlp(["-J", "--skip-download"], vid, INFO_TIMEOUT_S) or b"{}")
    if meta.get("is_live") or meta.get("live_status") in ("is_live", "is_upcoming"):
        raise Terminal("Can't use this YouTube video: it is live or has not started yet.")
    duration = meta.get("duration") or 0
    if not 0 < duration <= MAX_DURATION_S:
        raise Terminal("Can't use this YouTube video: "
                       + (f"it is longer than {MAX_DURATION_S // 3600} hours." if duration
                          else "it has no length."))
    return meta


def spoken_language(meta: dict) -> str:
    """The base language code spoken in the video ("en"), or ""."""
    declared = str(meta.get("language") or "")
    if not declared:
        declared = next((k for k in meta.get("automatic_captions") or {}
                         if k.endswith("-orig")), "")
    return declared.split("-")[0].lower()


def pick_captions(meta: dict) -> tuple[str, str] | None:
    """Which caption track to read: human in the spoken language, then automatic in the
    spoken language, then any human one. An automatic track in another language is a
    machine translation and never used."""
    human = [k for k in meta.get("subtitles") or {} if k != "live_chat"]
    auto = list(meta.get("automatic_captions") or {})
    spoken = spoken_language(meta)
    if spoken:
        for keys, kind in ((human, "human"), (auto, "auto")):
            same = [k for k in keys if k.split("-")[0].lower() == spoken]
            if same:
                return max(same, key=lambda k: (k.endswith("-orig"), k.lower() == spoken)), kind
    return (human[0], "human") if human else None


def parse_json3(raw: dict) -> list[dict]:
    segments = []
    for event in raw.get("events") or []:
        if event.get("aAppend"):
            continue
        text = " ".join("".join(s.get("utf8", "") for s in event.get("segs") or []).split())
        if text:
            segments.append({"t": event.get("tStartMs", 0) / 1000, "text": text})
    return segments


async def captions(vid: str, meta: dict, folder: Path) -> tuple[list[dict], str] | None:
    """(segments, "human" | "auto"), or None when the video has no usable captions."""
    picked = pick_captions(meta)
    if picked is None:
        return None
    key, kind = picked
    stem = f"{vid}.captions"
    try:
        await _ytdlp(["--skip-download", "--write-subs" if kind == "human" else "--write-auto-subs",
                      "--sub-langs", re.escape(key), "--sub-format", "json3",
                      "-o", str(folder / stem)], vid, INFO_TIMEOUT_S)
        files = sorted(folder.glob(f"{stem}.*.json3"))
        segments = parse_json3(json.loads(files[0].read_text())) if files else []
    finally:
        for path in folder.glob(f"{stem}.*"):
            path.unlink(missing_ok=True)
    return (segments, kind) if segments else None


async def _download(vid: str, folder: Path, kind: str, args: list[str], timeout: float) -> Path:
    stem = f"{vid}.{kind}"
    await _ytdlp([*args, "-o", str(folder / f"{stem}.%(ext)s")], vid, timeout)
    files = [p for p in folder.glob(f"{stem}.*") if p.suffix != ".part"]
    if not files:
        raise Retryable(f"yt-dlp saved no {kind} for the video (larger than {MAX_DOWNLOAD}?)")
    return files[0]


async def download_audio(vid: str, folder: Path) -> Path:
    return await _download(vid, folder, "audio", ["-f", "wa*/w"], AUDIO_TIMEOUT_S)


async def frames(vid: str, folder: Path) -> list[dict]:
    """A still about every FRAME_EVERY_S, or [] — a post works without pictures."""
    try:
        video = await _download(vid, folder, "video",
                                ["-f", "bv*[vcodec^=avc1]/bv*/b", "-S", "res:720"], VIDEO_TIMEOUT_S)
        # Keyframes only: one pass over an hour costs seconds instead of a full decode.
        rc, _, err = await run(
            ["nice", "ffmpeg", "-nostdin", "-y", "-skip_frame", "nokey", "-i", str(video), "-vf",
             f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{FRAME_EVERY_S})',"
             "scale=1280:-2,showinfo", "-fps_mode", "vfr", "-q:v", "3",
             str(folder / f"{vid}-%05d.jpg")], FRAMES_TIMEOUT_S)
        if rc != 0:
            raise Retryable(f"ffmpeg failed: {err[-200:]}")
        times = [float(t) for t in re.findall(r"pts_time:([\d.]+)", err)]
        return [{"t": t, "path": str(p)}
                for t, p in zip(times, sorted(folder.glob(f"{vid}-*.jpg")))]
    except (Retryable, Terminal, OSError) as exc:
        log.warning("no frames from video %s: %s", vid, exc)
        return []
    finally:
        for path in folder.glob(f"{vid}.video.*"):
            path.unlink(missing_ok=True)


def cut(video: dict, start: float, end: float) -> dict:
    """The part of ``video`` between two times, as a new dict."""
    return {**video, **{
        key: [entry for entry in video.get(key) or [] if start <= entry["t"] < end]
        for key in ("segments", "frames", "chapters")
    }}
