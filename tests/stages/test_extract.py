import pytest

from pipeline.models import Item, Status
from pipeline.search import dedupe_by_domain, extract_urls, is_blocked, searx
from pipeline.stages.extract import extract


def _item(text="", media=None):
    return Item(id=1, source="channel", status=Status.TRIAGED,
                raw_text=text, raw_media_paths=media or [])


# ------------------------------------------------------------------ url utils


def test_extract_urls_trims_trailing_punctuation():
    urls = extract_urls("see https://example.com/a, and https://b.example/x.")
    assert urls == ["https://example.com/a", "https://b.example/x"]


def test_extract_urls_dedupes():
    assert extract_urls("https://a.com https://a.com") == ["https://a.com"]


def test_blocklist_catches_the_poisoned_domains():
    """These are the real domains that polluted the PoC's research."""
    assert is_blocked("https://custom-cursor.com/en/collection/anime")
    assert is_blocked("https://www.rw-designer.com/cursor-set/anime")
    assert not is_blocked("https://www.teslarati.com/openai-cursor")


def test_dedupe_by_domain_keeps_one_per_site():
    results = [
        {"url": "https://a.com/1"}, {"url": "https://a.com/2"},
        {"url": "https://b.com/1"}, {"url": "https://c.com/1"},
    ]
    assert [r["url"] for r in dedupe_by_domain(results, keep=3)] == [
        "https://a.com/1", "https://b.com/1", "https://c.com/1",
    ]


# -------------------------------------------------------------------- searxng


async def test_searx_filters_blocked_domains(fake_http, settings):
    fake_http.respond({"results": [
        {"url": "https://custom-cursor.com/x", "title": "cursors", "content": ""},
        {"url": "https://teslarati.com/y", "title": "news", "content": ""},
    ]})
    results = await searx(fake_http, settings.searxng_url, "cursor openai")
    assert [r["url"] for r in results] == ["https://teslarati.com/y"]


async def test_searx_returns_empty_when_a_query_finds_nothing(fake_http, settings):
    """No results is a normal outcome for one query and must not stop the item."""
    fake_http.respond(200, {"results": []})
    assert await searx(fake_http, settings.searxng_url, "q") == []


# -------------------------------------------------------------------- extract


async def test_failed_url_is_recorded_not_raised(fake_http, fake_llm):
    """Spec §10: a dead link is survivable, not a failure."""
    fake_http.respond(404, "gone")
    out = await extract(_item("see https://example.com/x"), fake_llm, fake_http)

    entry = out["extracted"]["url_texts"][0]
    assert entry["url"] == "https://example.com/x"
    assert "error" in entry


async def test_successful_url_yields_text(fake_http, fake_llm):
    fake_http.respond(200, "<html><body><article>"
                           + ("Real article body. " * 40)
                           + "</article></body></html>")
    out = await extract(_item("https://example.com/a"), fake_llm, fake_http)

    entry = out["extracted"]["url_texts"][0]
    assert "Real article body" in entry.get("text", "")


async def test_text_only_item_extracts_nothing_and_does_not_fail(fake_http, fake_llm):
    out = await extract(_item("no links here at all"), fake_llm, fake_http)
    assert out["extracted"] == {"url_texts": [], "image_descriptions": []}
    assert fake_llm.calls == []


async def test_images_go_through_the_vision_model(fake_http, fake_llm):
    fake_llm.queue("Headline reads 'OpenAI blocks Cursor'. Screenshot of a tweet.")
    out = await extract(_item("look", media=["/tmp/a.png"]), fake_llm, fake_http)

    described = out["extracted"]["image_descriptions"][0]
    assert "OpenAI blocks Cursor" in described["description"]
    assert fake_llm.calls[0].role == "vision"


async def test_vision_failure_is_survivable(fake_http, fake_llm):
    """The post text usually carries the story on its own."""
    class Boom:
        async def vision(self, *a, **k):
            raise RuntimeError("model missing")

    out = await extract(_item("look", media=["/tmp/a.png"]), Boom(), fake_http)
    assert "error" in out["extracted"]["image_descriptions"][0]


async def test_fetch_preserves_fenced_code_blocks(fake_http):
    """Regression: trafilatura's default extraction silently drops <pre>/<code>.

    A page documenting a file format then yields only prose describing it, so
    the composer has no real syntax to show and correctly refuses to invent
    any. The failure looked like a prompting problem three stages downstream.
    """
    from pipeline.search import fetch_text

    html = (
        "<html><body><article>"
        "<p>The layout looks like this, and here is a longer sentence so the "
        "extractor treats this as a real article body worth keeping.</p>"
        "<pre><code>---\ntype: concept\ntitle: What is OKF\n---</code></pre>"
        "<p>Each concept file carries YAML frontmatter followed by Markdown, "
        "which is what makes the format readable without any tooling.</p>"
        "</article></body></html>"
    )
    fake_http.respond(200, html)

    text = await fetch_text(fake_http, "https://okf.example/spec")

    assert text, "extraction returned nothing"
    assert "type: concept" in text, "code block was stripped"


async def test_searxng_outage_defers_rather_than_failing_the_item(fake_http, settings):
    """Regression: searx() returned [] on any error, so a dead SearXNG
    surfaced as 'only 0 of 5 researchers produced notes' and burned the item's
    three attempts. An outage is not a research shortfall."""
    from pipeline.errors import Retryforever
    from pipeline.search import searx

    fake_http.raise_on_request = ConnectionError("connection refused")
    with pytest.raises(Retryforever, match="searxng unreachable"):
        await searx(fake_http, settings.searxng_url, "q")


async def test_searxng_server_error_defers(fake_http, settings):
    from pipeline.errors import Retryforever
    from pipeline.search import searx

    fake_http.respond(503, "overloaded")
    with pytest.raises(Retryforever):
        await searx(fake_http, settings.searxng_url, "q")


async def test_bad_query_still_returns_empty_not_a_deferral(fake_http, settings):
    """A 4xx is this query's problem, not the service being down."""
    from pipeline.search import searx

    fake_http.respond(400, "bad query")
    assert await searx(fake_http, settings.searxng_url, "q") == []


async def test_searx_queries_more_than_the_general_category(fake_http, settings):
    """Regression: SearXNG defaults to the general category, whose engines all
    CAPTCHA under sustained automated querying. When they suspend, general
    returns zero results while the service still answers 200, so research
    starved with no error anywhere. Measured live: general 0 results,
    general,it 106, news 49.
    """
    from pipeline.search import searx

    fake_http.respond(200, {"results": []})
    await searx(fake_http, settings.searxng_url, "anthropic")

    params = fake_http.calls[-1].params
    assert "categories" in params, "must not rely on the general-only default"
    for category in ("general", "it", "news"):
        assert category in params["categories"]


# ---------------------------------------------------------------------- video

VID = "zjkBMFhNj_g"
LINK = f"https://youtu.be/{VID}?si=x"


@pytest.fixture
def tube(monkeypatch):
    """A captioned video; a test overrides what it is about."""
    from pipeline import youtube

    async def info(vid):
        return {"title": "How X works", "channel": "Chan", "duration": 100, "language": "en", "upload_date": "20231122",
                "chapters": [{"start_time": 0.0, "title": "Intro"}]}

    async def captions(vid, meta, folder):
        return [{"t": 1.0, "text": "a"}, {"t": 60.0, "text": "b"}], "human"

    async def frames(vid, folder):
        return [{"t": 0.0, "path": str(folder / "0.jpg")}, {"t": 61.0, "path": str(folder / "1.jpg")}]

    for name, fn in (("info", info), ("captions", captions), ("frames", frames)):
        monkeypatch.setattr(youtube, name, fn)
    return monkeypatch


def _dm(text, **kw):
    return Item(id=1, source="dm", status=Status.INGESTED, raw_text=text, **kw)


async def test_dm_video_fills_extracted_video_and_is_not_fetched_as_a_page(
    tube, fake_http, fake_llm, settings,
):
    fake_http.respond(404, "gone")
    out = (await extract(_dm(f"{LINK} and https://a.example/x"), fake_llm, fake_http,
                         settings))["extracted"]
    video = out["video"]
    assert (video["id"], video["title"], video["channel"]) == (VID, "How X works", "Chan")
    assert video["published"] == "20231122"
    assert video["caption_source"] == "human" and len(video["segments"]) == 2
    assert video["chapters"] == [{"t": 0.0, "title": "Intro"}]
    assert [u["url"] for u in out["url_texts"]] == ["https://a.example/x"]


async def test_channel_youtube_link_is_unchanged(tube, fake_http, fake_llm, settings):
    out = await extract(_item(LINK), fake_llm, fake_http, settings)
    assert "video" not in out["extracted"]
    assert [u["url"] for u in out["extracted"]["url_texts"]] == [LINK]


async def test_transcribing_defer_escapes_extract(tube, fake_http, fake_llm, settings):
    from pipeline import whisper, youtube
    from pipeline.errors import Retryforever

    async def none(*a):
        return None

    async def busy(*a):
        raise Retryforever("transcribing", retry_after_s=60)

    tube.setattr(youtube, "captions", none)
    tube.setattr(whisper, "transcript", busy)
    with pytest.raises(Retryforever):
        await extract(_dm(LINK), fake_llm, fake_http, settings)


async def test_a_running_transcription_is_polled_without_asking_youtube(
    tube, fake_http, fake_llm, settings,
):
    from pipeline import whisper, youtube
    from pipeline.errors import Retryforever

    async def never(*a):
        raise AssertionError("asked YouTube again")

    async def busy(*a):
        raise Retryforever("transcribing", retry_after_s=60)

    tube.setattr(youtube, "info", never)
    tube.setattr(whisper, "pending", lambda vid: True)
    tube.setattr(whisper, "transcript", busy)
    with pytest.raises(Retryforever):
        await extract(_dm(LINK), fake_llm, fake_http, settings)


async def test_part_reextracts_only_its_range(tube, fake_http, fake_llm, settings):
    part = _dm(LINK, series={"parent": 1, "part": 2, "of": 2, "start": 50, "end": 100, "title": ""})
    video = (await extract(part, fake_llm, fake_http, settings))["extracted"]["video"]
    assert [s["text"] for s in video["segments"]] == ["b"]
    assert [f["t"] for f in video["frames"]] == [61.0]


async def test_one_video_is_read_by_one_item_at_a_time(tube, fake_http, fake_llm, settings):
    """Scratch files are named by video id, and each reader deletes them when done."""
    import asyncio

    from pipeline import youtube

    inside, most = 0, 0

    async def captions(vid, meta, folder):
        nonlocal inside, most
        inside += 1
        most = max(most, inside)
        await asyncio.sleep(0.01)
        inside -= 1
        return [{"t": 1.0, "text": "a"}], "human"

    tube.setattr(youtube, "captions", captions)
    await asyncio.gather(*(extract(_dm(LINK), fake_llm, fake_http, settings) for _ in range(3)))
    assert most == 1


async def test_an_unusable_video_does_not_sink_a_story_with_other_material(
    tube, fake_http, fake_llm, settings,
):
    from pipeline import youtube
    from pipeline.errors import Terminal

    async def private(vid):
        raise Terminal("Can't use this YouTube video: the video is private.")

    tube.setattr(youtube, "info", private)
    out = (await extract(_dm(f"{LINK} https://a.example/x"), fake_llm, fake_http,
                         settings))["extracted"]
    assert "video" not in out
    assert "private" in next(u for u in out["url_texts"] if u["url"] == LINK)["error"]
    await extract(_dm(f"{LINK} " + "a long forwarded story " * 20), fake_llm, fake_http, settings)
    with pytest.raises(Terminal):
        await extract(_dm(f"summarise {LINK}"), fake_llm, fake_http, settings)
