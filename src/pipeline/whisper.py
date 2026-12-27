"""Speech-to-text on this device, for videos without captions (whisper.cpp).

An hour of speech takes the phone from half an hour to several hours, and the worker
waits for its whole batch. So the stage never waits: ``transcript`` starts one background
job and raises ``Retryforever``, which defers the item without spending an attempt, until
the finished transcript is on disk. Audio is transcribed in chunks and each finished chunk
is saved, so a restart repeats one chunk at most.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
from pathlib import Path
from typing import Any

from . import youtube
from .errors import PipelineError, Retryable, Retryforever, Terminal

log = logging.getLogger(__name__)

CHUNK_S = 600
POLL_S = 60
#: Every core: on the phone 8 threads beat 4 by a third, and the job runs niced.
THREADS = os.cpu_count() or 4
FFMPEG_TIMEOUT_S = 300
#: A chunk slower than this many times real time is stuck, not slow.
MAX_SLOWDOWN = 20
#: A wav this small is a header: the seek landed past the end of the audio.
WAV_HEADER_BYTES = 1024
LEFTOVER_MAX_AGE_S = 7 * 24 * 3600

_jobs: dict[str, asyncio.Task] = {}
#: The phone has memory for one model at a time.
_one_at_a_time = asyncio.Semaphore(1)


def saved_path(vid: str, folder: Path) -> Path:
    return folder / f"{vid}.transcript.json"


def pending(vid: str) -> bool:
    """A job for this video is running, or finished with an error nobody has read yet."""
    return vid in _jobs


async def transcript(vid: str, language: str, duration: float, folder: Path,
                     settings: Any) -> list[dict]:
    """The finished segments, or the exception that says what the item should do."""
    saved = saved_path(vid, folder)
    if saved.is_file():
        return json.loads(saved.read_text())
    if not (settings.whisper_bin and settings.whisper_model):
        raise Terminal("This YouTube video has no captions, and speech-to-text is not set up "
                       "(WHISPER_BIN, WHISPER_MODEL).")
    job = _jobs.get(vid)
    if job is None:
        _jobs[vid] = asyncio.create_task(_transcribe(vid, language, duration, folder, settings))
    elif job.done():
        del _jobs[vid]
        error = None if job.cancelled() else job.exception()
        if isinstance(error, PipelineError):
            raise error
        raise Retryable(f"transcription failed: {error or 'interrupted'}") from error
    raise Retryforever("transcribing the video on this device", retry_after_s=POLL_S)


def _sweep(folder: Path) -> None:
    """Audio and chunks of transcriptions nobody came back for; no item records them."""
    for pattern in ("*.audio.*", "*.chunk*"):
        for path in folder.glob(pattern):
            if time.time() - path.stat().st_mtime > LEFTOVER_MAX_AGE_S:
                path.unlink(missing_ok=True)


async def _transcribe(vid: str, language: str, duration: float, folder: Path,
                      settings: Any) -> None:
    async with _one_at_a_time:
        _sweep(folder)
        audio = await youtube.download_audio(vid, folder)
        segments: list[dict] = []
        for n in range(math.ceil(duration / CHUNK_S)):
            segments += await _chunk(n, audio, vid, language, folder, settings)
            log.info("transcribed %d/%d chunks of %s", n + 1, math.ceil(duration / CHUNK_S), vid)
        if not segments:
            raise Terminal("Can't use this YouTube video: no captions, and no speech was heard.")
        _write(saved_path(vid, folder), segments)
        for path in (audio, *folder.glob(f"{vid}.chunk*")):
            path.unlink(missing_ok=True)
        _jobs.pop(vid, None)


async def _chunk(n: int, audio: Path, vid: str, language: str, folder: Path,
                 settings: Any) -> list[dict]:
    done = folder / f"{vid}.chunk{n}.done.json"
    if done.is_file():
        return json.loads(done.read_text())
    start = n * CHUNK_S
    stem = folder / f"{vid}.chunk{n}"
    wav = Path(f"{stem}.wav")
    rc, _, err = await youtube.run(
        ["nice", "ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", str(start),
         "-t", str(CHUNK_S), "-i", str(audio), "-ar", "16000", "-ac", "1", str(wav)],
        FFMPEG_TIMEOUT_S)
    if rc != 0:
        raise Retryable(f"ffmpeg could not read the audio: {err[-200:]}")
    segments: list[dict] = []
    if wav.stat().st_size > WAV_HEADER_BYTES:
        rc, _, err = await youtube.run(
            ["nice", "-n", "10", settings.whisper_bin, "-m", settings.whisper_model,
             "-f", str(wav), "-t", str(THREADS), "-l", language or "auto",
             "-bs", "1", "-bo", "1", "-oj", "-of", str(stem)],
            CHUNK_S * MAX_SLOWDOWN)
        if rc != 0:
            raise Retryable(f"whisper failed ({rc}): {err[-200:]}")
        raw = json.loads(Path(f"{stem}.json").read_text(errors="replace"))
        segments = [
            {"t": start + part["offsets"]["from"] / 1000, "text": text}
            for part in raw.get("transcription") or []
            if (text := " ".join(str(part.get("text", "")).split()))
        ]
    _write(done, segments)
    wav.unlink(missing_ok=True)
    return segments


def _write(path: Path, data: list[dict]) -> None:
    """Whole or not at all: a half-written chunk would be trusted after a restart."""
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(data))
    partial.replace(path)
