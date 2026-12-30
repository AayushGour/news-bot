"""List posts (T425): a post that already holds its list is not searched for.

Real failures: a post naming eight tools with eight GitHub links was published
as seven unrelated repositories; a post whose linked article held the list was
searched for instead of read; an eight-item list always lost an item to the
closing slides while the cover still said eight; a deck with no items was
published; a links slide repeated one URL. All text and names below are invented.
"""

import pytest

from pipeline.conversation import NeedsInput
from pipeline.deck_shape import MAX_LIST_ITEMS, MAX_SLIDES, MIN_LIST_ITEMS
from pipeline.errors import Retryable
from pipeline.models import Item, Status
from pipeline.stages.compose import compose, normalise_slides
from pipeline.stages.enumerate_items import MAX_ITEMS, enumerate_items

# ---------------------------------------------------------------- enumerate

TOOLS = ["alpha", "bravo", "charlie", "delta"]


def _gh(name):
    return f"https://github.com/example-org/{name}"


def _post(names=TOOLS):
    links = "\n".join(f"{n.title()}: {_gh(n)}" for n in names)
    return f"Four tools worth trying:\n{links}"


def _item(text=None, pages=None, **kw):
    text = text if text is not None else _post()
    extracted = {"url_texts": [{"url": u, "text": t} for u, t in (pages or [])]}
    base = dict(id=7, source="channel", status=Status.TRIAGED, raw_text=text,
                extracted=extracted)
    base.update(kw)
    return Item(**base)


def _plan(listed=True, count=8, catalogue="repos"):
    return {"intent": "list", "count": count, "subject": "dev tools",
            "queries": ["dev tools"], "why": "w", "catalogue": catalogue,
            "clauses": ["dev tools"], "listed": listed}


def _things(*entries):
    return {"things": [{"name": n, "detail": f"{n} does a job.", "source": "1", "url": u}
                       for n, u in entries]}


def _pages(names=TOOLS):
    return [(_gh(n), f"{n} is a small tool for one job.") for n in names]


async def test_a_post_that_links_its_items_is_built_from_them_not_searched(
        fake_llm, fake_http, settings):
    fake_llm.queue(_plan())
    fake_llm.queue(_things(*[(n.title(), _gh(n)) for n in TOOLS]))

    out = await enumerate_items(_item(pages=_pages()), fake_llm, fake_http, settings)

    assert [n["name"] for n in out["research"]] == TOOLS          # source order
    assert [n["url"] for n in out["research"]] == [_gh(n) for n in TOOLS]
    assert all(n["kind"] == "repo" and n["owner"] == "example-org" for n in out["research"])
    assert all(n["stars"] is None for n in out["research"]), "never invented"
    assert not [c for c in fake_http.calls if c.params], "must not search"
    assert fake_llm.calls[1].role == "good"
    assert _gh("bravo") in fake_llm.calls[1].user, "the post's own links are shown"


async def test_the_list_can_live_in_a_linked_article(fake_llm, fake_http, settings):
    article = "https://news.example/best-tools"
    fake_llm.queue(_plan())
    fake_llm.queue({"things": [
        {"name": n.title(), "detail": "d", "source": "2", "url": ""} for n in TOOLS]})

    out = await enumerate_items(
        _item("see this", pages=[(article, "1. Alpha 2. Bravo 3. Charlie 4. Delta")]),
        fake_llm, fake_http, settings)

    assert [n["claim"] for n in out["research"]] == [n.title() for n in TOOLS]
    assert {n["url"] for n in out["research"]} == {article}
    assert [n["sources"] for n in out["research"]] == [[article]] * 4


async def test_a_link_the_source_never_contained_is_not_trusted(
        fake_llm, fake_http, settings):
    fake_llm.queue(_plan())
    fake_llm.queue(_things(("Alpha", _gh("alpha")), ("Bravo", _gh("bravo")),
                           ("Charlie", "https://evil.example/x"),
                           ("Delta", "https://github.com/../../etc/passwd")))

    out = await enumerate_items(_item(pages=_pages()), fake_llm, fake_http, settings)

    urls = [n["url"] for n in out["research"]]
    assert "https://evil.example/x" not in urls
    assert all("passwd" not in u and ".." not in u for u in urls)


async def test_a_blocked_host_is_not_used_as_an_items_link(fake_llm, fake_http, settings):
    post = _post() + "\nSee https://www.facebook.com/someone"
    fake_llm.queue(_plan())
    fake_llm.queue(_things(("Alpha", _gh("alpha")), ("Bravo", _gh("bravo")),
                           ("Charlie", _gh("charlie")),
                           ("Delta", "https://www.facebook.com/someone")))
    out = await enumerate_items(_item(post, pages=_pages()), fake_llm, fake_http, settings)
    assert all("facebook" not in n["url"] for n in out["research"])


async def test_more_items_than_fit_keeps_the_first_that_fit(fake_llm, fake_http, settings):
    names = [f"tool{i}" for i in range(12)]
    fake_llm.queue(_plan(count=12))
    fake_llm.queue(_things(*[(n, _gh(n)) for n in names]))

    out = await enumerate_items(_item(_post(names), pages=_pages(names)),
                                fake_llm, fake_http, settings)

    assert [n["name"] for n in out["research"]] == names[:MAX_LIST_ITEMS]
    assert MAX_ITEMS == MAX_LIST_ITEMS == MAX_SLIDES - 3


async def test_a_named_item_with_no_link_is_kept_without_a_url(fake_llm, fake_http, settings):
    fake_llm.queue(_plan(catalogue="web"))
    fake_llm.queue({"things": [
        {"name": n, "detail": "d", "source": "1", "url": ""}
        for n in ("Alpha", "Bravo", "Charlie")]})

    out = await enumerate_items(_item("Try Alpha, Bravo and Charlie."),
                                fake_llm, fake_http, settings)

    assert [n["claim"] for n in out["research"]] == ["Alpha", "Bravo", "Charlie"]
    assert all(n["sources"] == [] and n["url"] == "" for n in out["research"])


async def test_a_source_with_no_usable_list_falls_back_to_searching(
        fake_llm, fake_http, settings):
    fake_llm.queue(_plan())
    fake_llm.queue({"things": []})
    fake_http.respond(200, {"results": []})

    with pytest.raises(NeedsInput):
        await enumerate_items(_item(pages=_pages()), fake_llm, fake_http, settings)

    assert [c for c in fake_http.calls if c.params], "searched when the source had no list"


async def test_fewer_than_three_source_items_is_not_a_list(fake_llm, fake_http, settings):
    fake_llm.queue(_plan())
    fake_llm.queue(_things(("Alpha", _gh("alpha")), ("Bravo", _gh("bravo"))))
    fake_http.respond(200, {"results": []})

    assert MIN_LIST_ITEMS == 3
    with pytest.raises(NeedsInput):
        await enumerate_items(_item(pages=_pages()), fake_llm, fake_http, settings)
    assert [c for c in fake_http.calls if c.params]


async def test_an_operator_answer_still_corrects_the_search(fake_llm, fake_http, settings):
    fake_llm.queue(_plan())
    fake_http.respond(200, {"results": []})

    with pytest.raises(NeedsInput):
        await enumerate_items(_item(pages=_pages(), answer="rust cli tools"),
                              fake_llm, fake_http, settings)

    assert fake_http.calls[0].params["q"] == "rust cli tools"
    assert len([c for c in fake_llm.calls if c.role == "good"]) == 0, "source not re-read"


async def test_a_plain_request_with_no_source_makes_no_extra_model_call(
        fake_llm, fake_http, settings):
    fake_llm.queue(_plan(listed=False))
    fake_http.respond(200, {"results": []})

    with pytest.raises(NeedsInput):
        await enumerate_items(_item("10 repos for interview prep", pages=[]),
                              fake_llm, fake_http, settings)

    assert "good" not in [c.role for c in fake_llm.calls], "the source extraction was skipped"


async def test_the_empty_question_offers_only_replies_that_work(
        fake_llm, fake_http, settings):
    fake_llm.queue(_plan(listed=False))
    fake_http.respond(200, {"results": []})

    with pytest.raises(NeedsInput) as exc:
        await enumerate_items(_item("10 repos for interview prep", pages=[]),
                              fake_llm, fake_http, settings)

    assert "post what you have" not in exc.value.question.lower()
    assert "/drop" in exc.value.question


# ------------------------------------------------------------------ compose


def _repo_slide(i):
    return {"type": "repo", "headline": f"Tool {i}", "owner": "example-org",
            "name": f"tool{i}", "sub": "Does one job.", "bullets": ["a", "b"]}


def _deck(n, hook="7 tools worth trying", extra=(), caption="7 tools worth trying."):
    return {"slides": [{"type": "hook", "headline": hook, "sub": "s"},
                       *[_repo_slide(i) for i in range(n)], *extra,
                       {"type": "follow", "headline": "Follow", "sub": "s"}],
            "caption": caption, "hashtags": ["ai"]}


def _notes(n):
    return [{"claim": f"example-org/tool{i}", "name": f"tool{i}", "owner": "example-org",
             "url": _gh(f"tool{i}"), "sources": [_gh(f"tool{i}")], "detail": "d",
             "kind": "repo", "stars": None, "language": ""} for i in range(n)]


def _list_item(n, **kw):
    base = dict(id=1, source="channel", status=Status.SYNTHESIZED, raw_text="tools",
                brief="BRIEF", intent="list", research=_notes(n), clauses=[])
    base.update(kw)
    return Item(**base)


async def test_a_list_deck_with_too_few_items_is_refused(fake_llm, settings):
    """Item 1822 shipped as hook + links + follow: the generated links slide hid it."""
    fake_llm.queue(_deck(MIN_LIST_ITEMS - 1))
    with pytest.raises(Retryable):
        await compose(_list_item(5), fake_llm, settings)


async def test_a_deck_with_no_items_is_refused_even_though_links_would_be_added(
        fake_llm, settings):
    fake_llm.queue(_deck(0))
    with pytest.raises(Retryable):
        await compose(_list_item(5), fake_llm, settings)


async def test_the_smallest_list_deck_is_accepted(fake_llm, settings):
    fake_llm.queue(_deck(MIN_LIST_ITEMS, hook="3 tools", caption="3 tools."))
    out = await compose(_list_item(MIN_LIST_ITEMS), fake_llm, settings)
    assert sum(s["type"] == "repo" for s in out["slides"]) == MIN_LIST_ITEMS


async def test_a_full_list_loses_no_item_and_the_cover_matches(fake_llm, settings):
    """Eight of eight lists lost an item to the closing slides. The model also
    writes its own sources slide here, as the channel prompt asked it to."""
    fake_llm.queue(_deck(MAX_LIST_ITEMS, extra=[
        {"type": "sources", "headline": "Sources", "urls": [_gh("tool0")]}]))
    out = await compose(_list_item(MAX_LIST_ITEMS), fake_llm, settings)

    types = [s["type"] for s in out["slides"]]
    assert types.count("repo") == MAX_LIST_ITEMS
    assert len(types) <= MAX_SLIDES
    assert types[-2:] == ["links", "follow"] and "sources" not in types
    assert out["slides"][0]["headline"] == f"{MAX_LIST_ITEMS} tools worth trying"


async def test_a_cover_count_the_deck_cannot_meet_is_corrected(fake_llm, settings):
    fake_llm.queue(_deck(6, hook="8 tools worth trying", caption="8 tools worth trying. Save it."))
    out = await compose(_list_item(6), fake_llm, settings)

    assert out["slides"][0]["headline"] == "6 tools worth trying"
    assert out["caption"].startswith("6 tools worth trying")
    assert "8" not in out["caption"]


async def test_a_model_that_overfills_the_deck_is_counted_after_the_cut(fake_llm, settings):
    fake_llm.queue(_deck(9, hook="9 tools worth trying", caption="9 tools."))
    out = await compose(_list_item(9), fake_llm, settings)

    shown = sum(s["type"] == "repo" for s in out["slides"])
    assert out["slides"][0]["headline"] == f"{shown} tools worth trying"
    assert len(out["slides"]) <= MAX_SLIDES


async def test_the_list_prompt_does_not_also_ask_for_a_sources_slide(fake_llm, settings):
    fake_llm.queue(_deck(4, hook="4 tools", caption="4 tools."))
    await compose(_list_item(4), fake_llm, settings)
    assert 'end with a "sources" slide' not in fake_llm.calls[0].user


def test_a_links_slide_never_repeats_a_url():
    url = _gh("tool0")
    out = normalise_slides([
        {"type": "links", "headline": "All the links", "links": [url, url + "/", _gh("tool1"), url]},
        {"type": "sources", "headline": "Sources", "urls": [url, url]},
    ])
    assert out[0]["links"] == [url, _gh("tool1")]
    assert out[1]["urls"] == [url]


def test_one_distinct_link_is_not_an_index():
    url = _gh("tool0")
    out = normalise_slides([
        {"type": "hook", "headline": "h", "sub": "s"},
        {"type": "links", "headline": "All 8 links", "links": [url] * 8},
    ])
    assert [s["type"] for s in out] == ["hook"]


def test_a_repo_slide_carrying_one_link_is_not_dropped_as_an_index():
    out = normalise_slides([{"type": "repo", "headline": "Tool", "name": "tool",
                             "sub": "s", "links": [_gh("tool")]}])
    assert [s["type"] for s in out] == ["repo"]


def test_a_title_count_follows_the_distinct_links():
    urls = [_gh(f"tool{i}") for i in range(3)]
    out = normalise_slides([{"type": "links", "headline": "All 6 links", "links": urls * 2}])
    from pipeline.stages.compose import reconcile_headline_counts
    assert reconcile_headline_counts(out)[0]["headline"] == "All 3 links"


@pytest.mark.parametrize("url", [
    "https://github.com/example-org/..",
    "https://github.com/example-org/.",
    "https://github.com/-bad/repo",
    "https://github.com/example org/repo",
    "https://evil.example/example-org/repo",
    "https://github.com.evil.example/example-org/repo",
    "https://github.com/example-org",
])
def test_only_a_plain_github_repository_link_becomes_a_repo(url):
    from pipeline.stages.enumerate_items import _github_repo
    assert _github_repo(url) is None


def test_a_github_repository_link_gives_owner_and_name():
    from pipeline.stages.enumerate_items import _github_repo
    assert _github_repo("https://github.com/example-org/tool/blob/main/README.md") == (
        "example-org", "tool")
