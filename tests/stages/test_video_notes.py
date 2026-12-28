"""Notes from a video: really said, in the order said, with a few good screenshots."""

import pytest
from PIL import Image

from pipeline.conversation import NeedsInput
from pipeline.errors import Retryable, Retryforever
from pipeline.models import Item, Status
from pipeline.stages import video_notes as vn

VID = "zjkBMFhNj_g"
LINK = f"https://youtu.be/{VID}"
SEGMENTS = [
    {"t": 10.0, "text": "A model is just two files,"},
    {"t": 14.0, "text": "the weights and the code that runs them."},
    {"t": 300.0, "text": "Training is the expensive part, it's like compressing the internet."},
    {"t": 754.0, "text": "Then you fine tune it on a hundred thousand good conversations."},
]
GOOD = [
    {"t": 750, "claim": "Fine-tuning", "detail": "d3", "on_screen": False,
     "quote": "fine tune it on a hundred thousand good conversations"},
    {"t": 10, "claim": "Two files", "detail": "d1", "on_screen": False,
     "quote": "two files, the weights and the code"},
    {"t": 300, "claim": "Training costs", "detail": "d2", "on_screen": True,
     "quote": "Training is the EXPENSIVE part; its like compressing"},
]


def _item(tmp_path=None, text=LINK, frames=(), **extracted):
    return Item(id=5, source="dm", status=Status.TRIAGED, raw_text=text, extracted={
        "url_texts": [], "image_descriptions": [], **extracted,
        "video": {"id": VID, "title": "How X works", "channel": "Chan", "duration": 800,
                  "segments": SEGMENTS, "frames": list(frames), "chapters": []}})


def _reply(points=GOOD, needs_web=False):
    return {"points": points, "needs_web": needs_web}


def _picture(path, pattern):
    """An 8x8 block picture: '#' bright, '.' darker."""
    image = Image.new("L", (8, 8))
    image.putdata([230 if c == "#" else 60 for c in pattern])
    image.resize((64, 64), Image.Resampling.NEAREST).save(path)
    return str(path)


RATED = {"transcript": "slide text", "description": "a slide", "usable": "hero", "why": "clear"}


async def test_a_view_or_an_ageing_claim_is_marked(fake_llm, fake_http, settings):
    """Nothing names the video any more, so its 2023 opinions must not read as facts."""
    kinds = ("dated", "fact", "view")
    fake_llm.queue(_reply([{**p, "kind": k} for p, k in zip(GOOD, kinds)]))
    item = _item()
    item.extracted["video"]["published"] = "20231122"
    out = await vn.video_notes(item, fake_llm, fake_http, settings)
    assert [n["detail"] for n in out["research"]] == [
        "d1", "(One view, not settled fact.) d2", "(As of November 2023.) d3"]

    # The model called this one a fact; its own words say otherwise.
    fake_llm.queue(_reply([{**p, "kind": "fact", "claim": "Current models cannot plan"} for p in GOOD]))
    out = await vn.video_notes(item, fake_llm, fake_http, settings)
    assert out["research"][0]["detail"] == "(As of November 2023.) d1"

    # A video stored before the date was kept has none to give.
    fake_llm.queue(_reply([{**p, "kind": "dated"} for p in GOOD]))
    out = await vn.video_notes(_item(), fake_llm, fake_http, settings)
    assert out["research"][0]["detail"] == "d1"


async def test_notes_follow_the_video_not_the_reply(fake_llm, fake_http, settings):
    fake_llm.queue(_reply())
    out = await vn.video_notes(_item(), fake_llm, fake_http, settings)
    assert [n["claim"] for n in out["research"]] == ["Two files", "Training costs", "Fine-tuning"]
    assert out["research"][2]["sources"] == [f"https://www.youtube.com/watch?v={VID}&t=754s"]
    assert out["intent"] == "video" and out["clauses"] == [] and out["gaps"] == []
    assert "[754]" in fake_llm.calls[0].user


async def test_the_raw_caption_stays_out_of_what_the_writers_read(fake_llm, fake_http, settings):
    """Automatic captions mishear names; a quoted "merily feifer" reached a slide."""
    fake_llm.queue(_reply())
    note = (await vn.video_notes(_item(), fake_llm, fake_http, settings))["research"][0]
    assert note["quote"] == GOOD[1]["quote"]
    assert note["detail"] == "d1"


def test_a_quote_may_span_lines_and_differ_in_punctuation():
    assert vn.locate("two files -- The weights and", SEGMENTS, 0) == 10.0


def test_an_invented_quote_is_nowhere():
    assert vn.locate("the model gained consciousness last tuesday", SEGMENTS, 0) is None
    assert vn.locate("the", SEGMENTS, 0) is None


def test_a_tidied_quote_needs_five_words_in_a_row():
    assert vn.locate("Then you fine tune it with many chats", SEGMENTS, 0) == 754.0
    assert vn.locate("we fine tune it now", SEGMENTS, 0) is None


def test_a_repeated_quote_is_placed_near_the_time_given():
    twice = [{"t": 1.0, "text": "this is the key"}, {"t": 90.0, "text": "this is the key"}]
    assert vn.locate("this is the key", twice, 80) == 90.0


def test_hindi_quotes_match():
    hindi = [{"t": 3.0, "text": "यह मॉडल दो फ़ाइलों से बनता है।"}]
    assert vn.locate("मॉडल दो फ़ाइलों से बनता है", hindi, 0) == 3.0
    # Same consonants, different vowel signs: different words.
    assert vn.locate("मडल द फइल स बनत ह", hindi, 0) is None


async def test_invented_points_are_dropped_and_too_few_retries(fake_llm, fake_http, settings):
    fake_llm.queue(_reply([*GOOD[:2], {**GOOD[2], "quote": "nobody ever said these words here"}]))
    with pytest.raises(Retryable, match="only 2 points"):
        await vn.video_notes(_item(), fake_llm, fake_http, settings)


@pytest.mark.parametrize("points", [None, "x", [None, 3, {}], [{"claim": "c"}]])
async def test_a_malformed_reply_retries(fake_llm, fake_http, settings, points):
    fake_llm.queue(_reply(points))
    with pytest.raises(Retryable):
        await vn.video_notes(_item(), fake_llm, fake_http, settings)


async def test_screenshots_prefer_what_is_shown_and_skip_dark_and_same(
    fake_llm, fake_http, settings, tmp_path,
):
    left, right = "####...." * 8, "....####" * 8
    frames = [
        {"t": 12.0, "path": _picture(tmp_path / "a.png", left)},
        {"t": 301.0, "path": _picture(tmp_path / "b.png", left)},  # same as a, but on screen
        {"t": 750.0, "path": _picture(tmp_path / "c.png", right)},
    ]
    fake_llm.queue_each([_reply(), RATED, RATED])
    out = await vn.video_notes(_item(frames=frames), fake_llm, fake_http, settings)
    images = out["extracted"]["image_descriptions"]
    assert [i["path"] for i in images] == [frames[1]["path"], frames[2]["path"]]
    assert all(i["usable"] == "hero" and i["video"] for i in images)
    assert "Training costs" in images[0]["description"]
    assert [c.role for c in fake_llm.calls] == ["good", "vision", "vision"]


async def test_a_black_missing_or_distant_still_is_never_rated(
    fake_llm, fake_http, settings, tmp_path,
):
    black = tmp_path / "k.png"
    Image.new("L", (64, 64)).save(black)
    frames = [{"t": 12.0, "path": str(black)}, {"t": 299.0, "path": str(tmp_path / "gone.png")},
              {"t": 600.0, "path": _picture(tmp_path / "far.png", "#......." * 8)}]
    fake_llm.queue(_reply())
    out = await vn.video_notes(_item(frames=frames), fake_llm, fake_http, settings)
    assert out["extracted"]["image_descriptions"] == []


async def test_vision_outage_ships_without_screenshots_when_optional(
    fake_http, settings, tmp_path, fake_llm,
):
    from types import SimpleNamespace

    frames = [{"t": 12.0, "path": _picture(tmp_path / "a.png", "####...." * 8)}]
    fake_llm.settings = SimpleNamespace(vision_optional=True)
    fake_llm.queue_each([_reply(), Retryforever("down")])
    out = await vn.video_notes(_item(frames=frames), fake_llm, fake_http, settings)
    assert len(out["research"]) == 3
    from pipeline.stages.compose import usable_images
    assert usable_images(Item(id=1, source="dm", status=Status.TRIAGED,
                              extracted=out["extracted"])) == []


async def test_a_rerun_replaces_its_own_screenshots(fake_llm, fake_http, settings):
    old = [{"path": "/mine.jpg", "description": "operator's", "usable": "hero"},
           {"path": "/old.jpg", "description": "x", "usable": "hero", "video": True}]
    fake_llm.queue(_reply())
    out = await vn.video_notes(_item(image_descriptions=old), fake_llm, fake_http, settings)
    assert [i["path"] for i in out["extracted"]["image_descriptions"]] == ["/mine.jpg"]


async def test_web_runs_only_when_the_request_needs_it(
    fake_llm, fake_http, settings, monkeypatch,
):
    asked = []

    async def research(item, llm, http, settings, hints=None):
        asked.append(hints)
        return {"research": [{"claim": "from the web", "sources": ["https://a.example"]}]}

    monkeypatch.setattr(vn, "research", research)
    fake_llm.queue(_reply(needs_web=True))
    await vn.video_notes(_item(), fake_llm, fake_http, settings)
    assert asked == [], "a bare link never goes to the web"

    fake_llm.queue(_reply(needs_web=True))
    out = await vn.video_notes(
        _item(text=f"fact check this {LINK}"), fake_llm, fake_http, settings)
    assert out["research"][-1]["claim"] == "from the web" and len(out["research"]) == 4
    assert asked[0]["clauses"] == ["fact check this"]


@pytest.mark.parametrize("error", [
    Retryable("thin"), NeedsInput("which?", resume_status=Status.TRIAGED)])
async def test_a_thin_web_is_a_stated_gap(fake_llm, fake_http, settings, monkeypatch, error):
    async def research(*a, **k):
        raise error

    monkeypatch.setattr(vn, "research", research)
    fake_llm.queue(_reply(needs_web=True))
    out = await vn.video_notes(
        _item(text=f"fact check this {LINK}"), fake_llm, fake_http, settings)
    assert len(out["research"]) == 3 and out["gaps"]


async def test_a_video_item_never_reaches_the_web_router(
    fake_llm, fake_http, settings, monkeypatch,
):
    from pipeline.__main__ import research_or_enumerate
    from pipeline.stages import enumerate_items

    async def never(*a, **k):
        raise AssertionError("classified a video as news")

    monkeypatch.setattr(enumerate_items, "enumerate_items", never)
    fake_llm.queue(_reply())
    out = await research_or_enumerate(_item(), fake_llm, fake_http, settings)
    assert out["intent"] == "video"


def test_quotes_match_in_languages_written_without_spaces():
    japanese = [{"t": 4.0, "text": "モデルは二つのファイルだけでできています"}]
    assert vn.locate("二つのファイルだけで", japanese, 0) == 4.0
    assert vn.locate("意識を獲得しました", japanese, 0) is None


async def test_an_article_sent_with_the_video_is_read_too(fake_llm, fake_http, settings):
    page = {"url": "https://a.example/x", "text": "The article says things."}
    fake_llm.queue_each([_reply(), {"claim": "from the article", "detail": "d",
                                    "confidence": "high", "answers": True}])
    item = _item(url_texts=[page, {"url": "https://dead.example", "error": "gone"}])
    out = await vn.video_notes(item, fake_llm, fake_http, settings)
    assert [n["claim"] for n in out["research"]][-1] == "from the article"
    assert out["research"][-1]["sources"] == ["https://a.example/x"]


@pytest.mark.parametrize("days, marked", [(0, False), (30, False), (31, True), (-2, False)])
def test_only_an_older_video_dates_its_claims(days, marked):
    """Item 1934 said "As of December 2026" about a video from that month."""
    from datetime import datetime, timedelta

    video = {"published": f"{datetime.now() - timedelta(days=days):%Y%m%d}"}
    point = {"kind": "dated", "claim": "nearly every chatbot today", "detail": ""}
    assert vn._caveat(point, video).startswith("(As of") is marked
