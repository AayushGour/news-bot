"""Reading a YouTube video: link parsing, caption choice, failure classes."""

import json
import sys

import pytest

from pipeline import youtube
from pipeline.errors import Retryable, Retryforever, Terminal

VID = "zjkBMFhNj_g"


@pytest.mark.parametrize("url", [
    f"https://www.youtube.com/watch?v={VID}&t=3s",
    f"https://youtube.com/watch?app=desktop&v={VID}",
    f"https://youtu.be/{VID}?si=abc",
    f"https://www.youtube.com/shorts/{VID}",
    f"https://www.youtube.com/live/{VID}?feature=share",
    f"https://www.youtube.com/embed/{VID}",
    f"https://m.youtube.com/watch?v={VID}",
    f"https://music.youtube.com/watch?v={VID}",
])
def test_video_id_accepts_every_link_shape(url):
    assert youtube.video_id(url) == VID


@pytest.mark.parametrize("url", [
    f"https://youtube.com.evil.com/watch?v={VID}",
    f"https://evil.com/youtu.be/{VID}",
    "https://www.youtube.com/playlist?list=PL123",
    "https://www.youtube.com/@channel",
    "https://youtu.be/zjkBMFhNj_",
    "https://www.youtube.com/watch?v=--exec=aaaa",
    "https://[bad",
])
def test_video_id_refuses(url):
    assert youtube.video_id(url) is None


def test_spoken_language_auto_beats_a_translated_human_track():
    pick = youtube.pick_captions
    auto = {"en": [1], "hi": [1], "hi-orig": [1]}
    assert pick({"language": "hi", "subtitles": {"en": [1]},
                 "automatic_captions": auto}) == ("hi-orig", "auto")
    assert pick({"language": "hi", "subtitles": {"en": [1], "hi": [1]},
                 "automatic_captions": auto}) == ("hi", "human")
    assert pick({"language": "en", "subtitles": {"en-GB": [1]}}) == ("en-GB", "human")


def test_captions_fall_back_to_any_human_track_and_ignore_live_chat():
    pick = youtube.pick_captions
    assert pick({"language": "hi", "subtitles": {"en": [1]}}) == ("en", "human")
    # No declared language: the "-orig" track says which one was spoken.
    assert pick({"automatic_captions": {"en": [1], "ta-orig": [1]}}) == ("ta-orig", "auto")
    assert pick({"subtitles": {"live_chat": [1]}}) is None
    # Machine translations alone never stand in for the speech.
    assert pick({"language": "hi", "automatic_captions": {"en": [1]}}) is None


def test_parse_json3_drops_append_events_and_blank_lines():
    raw = {"events": [
        {"tStartMs": 0, "wWinId": 1},
        {"tStartMs": 1200, "segs": [{"utf8": "hello"}, {"utf8": " world"}]},
        {"tStartMs": 1300, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 4000, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 5000, "segs": [{"utf8": "next\nline"}]},
    ]}
    assert youtube.parse_json3(raw) == [
        {"t": 1.2, "text": "hello world"}, {"t": 5.0, "text": "next line"},
    ]


def _ytdlp(monkeypatch, rc=0, out=None, err=""):
    seen = []

    async def run(cmd, timeout):
        seen.append(cmd)
        return rc, json.dumps(out or {}).encode(), err

    monkeypatch.setattr(youtube, "run", run)
    return seen


@pytest.mark.parametrize("err,kind", [
    ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", Terminal),
    ("ERROR: [youtube] x: Video unavailable. This video has been removed", Terminal),
    ("ERROR: [youtube] x: Sign in to confirm your age.", Terminal),
    ("ERROR: [youtube] x: Join this channel to get access to members-only content", Terminal),
    ("ERROR: [youtube] x: Premieres in 3 hours", Terminal),
    ("ERROR: [youtube] x: This live event will begin in 2 days.", Terminal),
    ("ERROR: [youtube] x: This video is available to this channel's members on level", Terminal),
    ("ERROR: [youtube] x: Sign in to confirm you’re not a bot.", Retryable),
    ("ERROR: unable to download video data: HTTP Error 403: Forbidden", Retryable),
])
async def test_info_classifies_errors(monkeypatch, err, kind):
    _ytdlp(monkeypatch, rc=1, err=err)
    with pytest.raises(kind) as caught:
        await youtube.info(VID)
    assert type(caught.value) is kind
    if kind is Retryable and "403" in err:
        assert "yt-dlp" in str(caught.value)


@pytest.mark.parametrize("meta", [
    {"is_live": True, "duration": 10},
    {"live_status": "is_upcoming"},
    {"duration": 10801},
    {"duration": 0},
])
async def test_info_refuses_live_and_overlong(monkeypatch, meta):
    _ytdlp(monkeypatch, out={"id": VID, **meta})
    with pytest.raises(Terminal):
        await youtube.info(VID)


async def test_info_passes_only_a_rebuilt_url(monkeypatch):
    seen = _ytdlp(monkeypatch, out={"id": VID, "duration": 10800})
    assert (await youtube.info(VID))["duration"] == 10800
    assert seen[0][-1] == f"https://www.youtube.com/watch?v={VID}"
    assert "--ignore-config" in seen[0] and "--no-playlist" in seen[0]


async def test_children_do_not_inherit_secrets(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "sekret")
    rc, out, _ = await youtube.run(
        [sys.executable, "-c", "import os; print(sorted(os.environ))"], 30)
    assert rc == 0 and b"PATH" in out
    assert b"TELEGRAM_BOT_TOKEN" not in out


async def test_run_kills_a_child_that_overruns():
    with pytest.raises(Retryable):
        await youtube.run([sys.executable, "-c", "import time; time.sleep(30)"], 0.3)


async def test_captions_come_back_parsed(monkeypatch, tmp_path):
    async def run(cmd, timeout):
        target = cmd[cmd.index("-o") + 1]
        (tmp_path / f"{target.rsplit('/', 1)[1]}.en.json3").write_text(json.dumps(
            {"events": [{"tStartMs": 0, "segs": [{"utf8": "hi there"}]}]}))
        return 0, b"", ""

    monkeypatch.setattr(youtube, "run", run)
    info = {"language": "en", "subtitles": {"en": [1]}}
    segments, source = await youtube.captions(VID, info, tmp_path)
    assert segments == [{"t": 0.0, "text": "hi there"}] and source == "human"
    assert list(tmp_path.iterdir()) == [], "caption scratch files are removed"


async def test_a_video_without_captions_has_none(tmp_path):
    assert await youtube.captions(VID, {"subtitles": {}}, tmp_path) is None


async def test_frames_failure_is_survivable(monkeypatch, tmp_path):
    async def run(cmd, timeout):
        raise Retryable("403")

    monkeypatch.setattr(youtube, "run", run)
    assert await youtube.frames(VID, tmp_path) == []


async def test_frames_carry_their_real_timestamps_and_drop_the_video(monkeypatch, tmp_path):
    async def run(cmd, timeout):
        if "ffmpeg" not in cmd:
            (tmp_path / f"{VID}.video.mp4").write_bytes(b"v")
            return 0, b"", ""
        for n in (1, 2):
            (tmp_path / f"{VID}-{n:05d}.jpg").write_bytes(b"j")
        return 0, b"", "[showinfo] n:0 pts_time:0 x\n[showinfo] n:1 pts_time:17.25 x\n"

    monkeypatch.setattr(youtube, "run", run)
    out = await youtube.frames(VID, tmp_path)
    assert [f["t"] for f in out] == [0.0, 17.25]
    assert not (tmp_path / f"{VID}.video.mp4").exists()


def test_cut_keeps_only_the_range():
    video = {
        "id": VID, "duration": 100,
        "chapters": [{"t": 0, "title": "a"}, {"t": 50, "title": "b"}],
        "segments": [{"t": 1.0, "text": "x"}, {"t": 50.0, "text": "y"}, {"t": 99.0, "text": "z"}],
        "frames": [{"t": 0.0, "path": "0"}, {"t": 60.0, "path": "1"}],
    }
    out = youtube.cut(video, 50, 99)
    assert [s["text"] for s in out["segments"]] == ["y"]
    assert [f["path"] for f in out["frames"]] == ["1"]
    assert out["chapters"] == [{"t": 50, "title": "b"}]
    assert out["duration"] == 100 and len(video["segments"]) == 3


def test_a_timeout_is_not_an_infrastructure_defer():
    """A defer never spends an attempt, so a video that always times out would loop."""
    assert not issubclass(Retryable, Retryforever)
