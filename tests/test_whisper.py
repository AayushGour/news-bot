"""On-device transcription: one background job, resumable, never blocking a stage."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from pipeline import whisper
from pipeline.errors import Retryable, Retryforever, Terminal

VID = "zjkBMFhNj_g"
SETTINGS = SimpleNamespace(whisper_bin="/opt/whisper-cli", whisper_model="/opt/m.bin")


@pytest.fixture(autouse=True)
def clean_jobs():
    whisper._jobs.clear()
    yield
    whisper._jobs.clear()


class Tools:
    """Stands in for yt-dlp, ffmpeg and whisper-cli."""

    def __init__(self, monkeypatch, chunks=2, fail=None):
        self.transcribed, self.downloads, self.fail = [], 0, fail
        self.gate = asyncio.Event()
        self.gate.set()
        self.commands = []

        async def download_audio(vid, folder):
            self.downloads += 1
            path = folder / f"{vid}.audio.m4a"
            path.write_bytes(b"a")
            return path

        async def run(cmd, timeout):
            self.commands.append(cmd)
            if "ffmpeg" in cmd:
                n = int(cmd[cmd.index("-ss") + 1]) // whisper.CHUNK_S
                # ffmpeg seeks past the end without failing: an empty wav.
                body = b"x" * (whisper.WAV_HEADER_BYTES + (50_000 if n < chunks else 0))
                open(cmd[-1], "wb").write(body)
                return 0, b"", ""
            await self.gate.wait()
            if self.fail:
                return 1, b"", self.fail
            stem = cmd[cmd.index("-of") + 1]
            self.transcribed.append(stem)
            open(stem + ".json", "w").write(json.dumps({"transcription": [
                {"offsets": {"from": 5000, "to": 6000}, "text": " hello "},
                {"offsets": {"from": 7000, "to": 7000}, "text": "  "},
            ]}))
            return 0, b"", ""

        monkeypatch.setattr(whisper.youtube, "download_audio", download_audio)
        monkeypatch.setattr(whisper.youtube, "run", run)


async def _finish():
    await asyncio.gather(*whisper._jobs.values(), return_exceptions=True)


async def test_first_call_starts_one_job_and_defers(monkeypatch, tmp_path):
    tools = Tools(monkeypatch)
    tools.gate.clear()
    for _ in range(3):
        with pytest.raises(Retryforever) as caught:
            await whisper.transcript(VID, "en", 1200, tmp_path, SETTINGS)
        assert caught.value.retry_after_s == whisper.POLL_S
        await asyncio.sleep(0)
    tools.gate.set()
    await _finish()
    assert tools.downloads == 1


async def test_finished_job_returns_segments_with_chunk_offsets(monkeypatch, tmp_path):
    tools = Tools(monkeypatch)
    with pytest.raises(Retryforever):
        await whisper.transcript(VID, "hi", 1200, tmp_path, SETTINGS)
    await _finish()
    assert await whisper.transcript(VID, "hi", 1200, tmp_path, SETTINGS) == [
        {"t": 5.0, "text": "hello"}, {"t": 605.0, "text": "hello"},
    ]
    assert [p.name for p in tmp_path.iterdir()] == [f"{VID}.transcript.json"]
    cli = next(c for c in tools.commands if SETTINGS.whisper_bin in c)
    assert cli[0] == "nice" and cli[cli.index("-l") + 1] == "hi"


async def test_a_finished_transcript_is_reused_without_a_job(monkeypatch, tmp_path):
    tools = Tools(monkeypatch)
    whisper.saved_path(VID, tmp_path).write_text(json.dumps([{"t": 1.0, "text": "x"}]))
    assert await whisper.transcript(VID, "en", 60, tmp_path, SETTINGS) == [{"t": 1.0, "text": "x"}]
    assert tools.downloads == 0


async def test_restart_resumes_after_saved_chunks(monkeypatch, tmp_path):
    tools = Tools(monkeypatch)
    (tmp_path / f"{VID}.chunk0.done.json").write_text(json.dumps([{"t": 2.0, "text": "kept"}]))
    with pytest.raises(Retryforever):
        await whisper.transcript(VID, "en", 1200, tmp_path, SETTINGS)
    await _finish()
    assert len(tools.transcribed) == 1
    out = await whisper.transcript(VID, "en", 1200, tmp_path, SETTINGS)
    assert [s["text"] for s in out] == ["kept", "hello"]


async def test_failed_job_reports_once_then_may_restart(monkeypatch, tmp_path):
    tools = Tools(monkeypatch, fail="out of memory")
    with pytest.raises(Retryforever):
        await whisper.transcript(VID, "en", 1200, tmp_path, SETTINGS)
    await _finish()
    with pytest.raises(Retryable, match="out of memory") as caught:
        await whisper.transcript(VID, "en", 1200, tmp_path, SETTINGS)
    assert not isinstance(caught.value, Retryforever), "a failure must spend an attempt"
    tools.fail = None
    with pytest.raises(Retryforever):
        await whisper.transcript(VID, "en", 1200, tmp_path, SETTINGS)
    await _finish()


async def test_silence_is_a_failure_not_an_empty_post(monkeypatch, tmp_path):
    Tools(monkeypatch, chunks=0)
    with pytest.raises(Retryforever):
        await whisper.transcript(VID, "en", 1200, tmp_path, SETTINGS)
    await _finish()
    with pytest.raises(Terminal, match="no speech"):
        await whisper.transcript(VID, "en", 1200, tmp_path, SETTINGS)


async def test_unset_whisper_is_terminal(tmp_path):
    with pytest.raises(Terminal, match="no captions"):
        await whisper.transcript(VID, "en", 60, tmp_path,
                                 SimpleNamespace(whisper_bin="", whisper_model=""))


async def test_leftovers_of_an_abandoned_transcription_are_swept(monkeypatch, tmp_path):
    import os

    Tools(monkeypatch)
    old, recent = tmp_path / "AAAAAAAAAAA.audio.m4a", tmp_path / "BBBBBBBBBBB.chunk0.done.json"
    transcript = tmp_path / "CCCCCCCCCCC.transcript.json"
    for p in (old, recent, transcript):
        p.write_text("[]")
    for p in (old, transcript):
        os.utime(p, (1, 1))
    with pytest.raises(Retryforever):
        await whisper.transcript(VID, "en", 1200, tmp_path, SETTINGS)
    await _finish()
    assert not old.exists() and recent.exists()
    assert transcript.exists(), "a finished transcript belongs to an item; retention owns it"
