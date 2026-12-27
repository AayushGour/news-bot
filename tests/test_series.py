"""Splitting a long video into parts, once, at sensible places."""

import pytest

from pipeline import series
from pipeline.errors import Retryforever
from pipeline.models import Status
from pipeline.stages.triage import triage

LINK = "https://youtu.be/zjkBMFhNj_g"


def video(duration=3600, chapters=(), step=10):
    return {
        "id": "zjkBMFhNj_g", "url": "u", "title": "How X works", "channel": "Chan",
        "duration": duration, "language": "en", "caption_source": "auto",
        "chapters": [{"t": t, "title": f"c{t}"} for t in chapters],
        "segments": [{"t": float(t), "text": f"word{t}"} for t in range(0, duration, step)],
        "frames": [{"t": float(t), "path": f"/f/{t}.jpg"} for t in range(0, duration, 15)],
    }


async def stored(db, text=LINK, **kw):
    """A video item as triage meets it."""
    item_id = await db.insert_item(source="dm", source_chat_id=7, source_msg_id=70, raw_text=text)
    await db.transition(item_id, Status.EXTRACTED,
                        {"extracted": {"url_texts": [], "image_descriptions": [], "video": video(**kw)}})
    return await db.get_item(item_id)


@pytest.mark.parametrize("duration,parts", [(60, 1), (720, 1), (721, 2), (3600, 5), (10800, 6)])
def test_part_count(duration, parts):
    assert series.part_count(duration) == parts


def test_request_text_is_what_is_left_without_the_link():
    assert series.request_text(f"{LINK}?si=1\n") == ""
    assert series.request_text(f"the 3 tips  {LINK} please") == "the 3 tips please"


def test_cuts_snap_to_chapters_and_cover_everything():
    v = video(3600, chapters=(0, 700, 1500, 2100, 2950))
    cuts = series.cut_points(v, 5, v["chapters"])
    assert [c["start"] for c in cuts] == [0, 700, 1500, 2100, 2950]
    assert [c["title"] for c in cuts] == ["c0", "c700", "c1500", "c2100", "c2950"]
    assert all(a["end"] == b["start"] for a, b in zip(cuts, cuts[1:]))
    assert cuts[-1]["end"] > 3600


def test_cuts_without_chapters_fall_on_a_caption():
    v = video(1500, step=7)
    cuts = series.cut_points(v, 2, [])
    assert cuts[1]["start"] in {s["t"] for s in v["segments"]}
    assert abs(cuts[1]["start"] - 750) <= 7


def test_a_part_with_no_speech_is_not_made():
    v = video(3600)
    v["segments"] = [s for s in v["segments"] if s["t"] < 1000]
    cuts = series.cut_points(v, 5, [])
    assert all(any(c["start"] <= s["t"] < c["end"] for s in v["segments"]) for c in cuts)


async def test_short_link_only_video_is_one_carousel_and_costs_no_call(db, fake_llm, settings):
    item = await stored(db, duration=600)
    assert await series.plan(item, fake_llm, settings) == []
    assert fake_llm.calls == []


async def test_long_video_with_chapters_splits_without_a_call(db, fake_llm, settings):
    item = await stored(db, chapters=(0, 700, 1500, 2100, 2950))
    slices = await series.plan(item, fake_llm, settings)
    assert [s["series"]["part"] for s in slices] == [1, 2, 3, 4, 5]
    assert slices[1]["series"]["of"] == 5 and slices[1]["series"]["parent"] == item.id
    inside = slices[1]["extracted"]["video"]
    assert inside["segments"][0]["t"] == 700 and inside["segments"][-1]["t"] < 1500
    assert fake_llm.calls == []


async def test_long_video_without_chapters_asks_once_and_ignores_bad_times(db, fake_llm, settings):
    item = await stored(db)
    fake_llm.queue({"posts": 1, "topics": [
        {"t": 723, "title": "good"}, {"t": 99999, "title": "bad"}, {"t": -5, "title": "bad"}, "x"]})
    slices = await series.plan(item, fake_llm, settings)
    # "posts" is the model's reading of a request, and there was none.
    assert len(slices) == 5 and len(fake_llm.calls) == 1
    assert slices[1]["series"]["start"] == 720 and slices[1]["series"]["title"] == "good"


@pytest.mark.parametrize("posts,parts", [(1, 0), (0, 5), (3, 3), (99, 5), ("x", 5)])
async def test_a_request_decides_the_number_of_posts(db, fake_llm, settings, posts, parts):
    item = await stored(db, text=f"summarise this {LINK}")
    fake_llm.queue({"posts": posts, "topics": []})
    assert len(await series.plan(item, fake_llm, settings)) == parts


async def test_a_failed_plan_falls_back_to_length_but_an_outage_defers(db, fake_llm, settings):
    item = await stored(db)
    fake_llm.queue(ValueError("not json"))
    assert len(await series.plan(item, fake_llm, settings)) == 5
    fake_llm.queue(Retryforever("quota"))
    with pytest.raises(Retryforever):
        await series.plan(item, fake_llm, settings)


async def test_triage_creates_the_parts_as_ordinary_items(db, fake_llm, settings):
    item = await stored(db, chapters=(0, 700, 1500, 2100, 2950))
    out = await triage(item, fake_llm, db, settings)
    assert out["_next"] == Status.TRIAGED

    parts = await db.series_parts(item.id)
    assert [p.series["part"] for p in parts] == [1, 2, 3, 4, 5]
    assert parts[0].id == item.id and parts[0].status == Status.EXTRACTED
    for part in parts[1:]:
        assert (part.source, part.source_chat_id, part.source_msg_id) == ("dm", 7, None)
        assert part.status == Status.TRIAGED and part.raw_text == item.raw_text
        assert part.extracted["video"]["segments"][0]["t"] == part.series["start"]


async def test_a_retried_triage_does_not_split_again(db, fake_llm, settings):
    """The process can die between the split and the transition that follows it."""
    item = await stored(db, chapters=(0, 700, 1500, 2100, 2950))
    await triage(item, fake_llm, db, settings)
    again = await db.get_item(item.id)
    assert (await triage(again, fake_llm, db, settings))["_next"] == Status.TRIAGED
    assert len(await db.series_parts(item.id)) == 5


async def test_requeue_keeps_a_part_a_part(db, fake_llm, settings):
    from pipeline.requeue import requeue

    item = await stored(db, chapters=(0, 700, 1500, 2100, 2950))
    await triage(item, fake_llm, db, settings)
    second = (await db.series_parts(item.id))[1]
    await requeue(db, second.id, Status.INGESTED)
    assert (await db.get_item(second.id)).series == second.series


async def test_labels_and_credit(db):
    item = await stored(db)
    assert series.label(item) == "Video · How X works"
    item.series = {"parent": 1, "part": 2, "of": 4, "start": 0, "end": 1, "title": ""}
    assert series.label(item) == "Part 2 of 4 · How X works"
    assert series.credit(item) == (
        "“How X works” by Chan on YouTube: https://youtu.be/zjkBMFhNj_g")
    item.extracted = {}
    assert series.label(item) == series.credit(item) == ""


async def test_hashtags_in_a_title_do_not_reach_the_caption(db):
    """Instagram refuses a caption over its tag limit, and only at publish."""
    from pipeline.stages.compose import MAX_HASHTAGS, build_caption

    item = await stored(db)
    item.extracted["video"].update(title="Agent in 60s #shorts #ai  #coding", channel="Dev #1")
    credit = series.credit(item)
    assert "“Agent in 60s shorts ai coding” by Dev 1" in credit
    once = build_caption("Hi.", ["a", "b", "c", "d", "e", "f"], credit)
    assert once.count("#") == MAX_HASHTAGS
    assert build_caption(once, [], credit).count("Source:") == 1


async def test_every_part_keeps_the_operators_photo_from_retention(db, fake_llm, settings):
    item = await stored(db, chapters=(0, 700, 1500, 2100, 2950))
    await db.update_fields(item.id, {"raw_media_paths": ["/m/photo.jpg"]})
    await triage(await db.get_item(item.id), fake_llm, db, settings)
    assert all(p.raw_media_paths == ["/m/photo.jpg"] for p in await db.series_parts(item.id))
