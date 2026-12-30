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
    assert [n["name"] for n in out["research"]] == ["Alpha", "Bravo", "Charlie"], "named, so compose can strip"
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
    out = await compose(_list_item(6, raw_text="8 tools worth trying"), fake_llm, settings)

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


def test_a_single_link_slide_is_left_alone_outside_a_list():
    """A news deck may close on one link; only a list's index needs two."""
    out = normalise_slides([{"type": "links", "headline": "The repo", "links": [_gh("tool0")]}])
    assert [s["type"] for s in out] == ["links"]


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
    "https://github.com/example-org/tool/tree/main/sub",
    "https://github.com/features/copilot",
    "https://github.com/topics/llm",
    "https://github.com/orgs/example-org/repositories",
])
def test_only_a_plain_github_repository_link_becomes_a_repo(url):
    from pipeline.stages.enumerate_items import _github_repo
    assert _github_repo(url) is None


def test_a_github_repository_link_gives_owner_and_name():
    from pipeline.stages.enumerate_items import _github_repo
    assert _github_repo("https://github.com/example-org/tool") == ("example-org", "tool")
    assert _github_repo("https://github.com/example-org/tool.git") == ("example-org", "tool")


# ------------------------------------------------- review round (bounce 1)

README = "https://github.com/acme/awesome-tools"


async def test_items_listed_in_one_readme_are_not_all_that_repo(fake_llm, fake_http, settings):
    """B1: Ripgrep, Fd and Bat are named in a README; none of them is acme/awesome-tools."""
    fake_llm.queue(_plan())
    fake_llm.queue({"things": [{"name": n, "detail": "d", "source": "2", "url": ""}
                               for n in ("Ripgrep", "Fd", "Bat")]})

    out = await enumerate_items(_item("Top terminal tools today " + README,
                                      pages=[(README, "Ripgrep, Fd and Bat")]),
                                fake_llm, fake_http, settings)

    assert [(n["name"], n["kind"], n["url"]) for n in out["research"]] == [
        ("Ripgrep", "web", README), ("Fd", "web", README), ("Bat", "web", README)]


async def test_items_in_subfolders_of_one_repo_are_not_that_repo(fake_llm, fake_http, settings):
    urls = [f"https://github.com/acme/skills/tree/main/{n}" for n in "abc"]
    fake_llm.queue(_plan())
    fake_llm.queue(_things(*[(f"Skill {u[-1]}", u) for u in urls]))

    out = await enumerate_items(_item("Three skills:\n" + "\n".join(urls)),
                                fake_llm, fake_http, settings)

    assert [n["url"] for n in out["research"]] == urls
    assert {n["kind"] for n in out["research"]} == {"web"}


async def test_two_items_sharing_one_repo_link_are_both_kept_as_named(
        fake_llm, fake_http, settings):
    fake_llm.queue(_plan())
    fake_llm.queue(_things(("Alpha", _gh("alpha")), ("Alpha CLI", _gh("alpha")),
                           ("Bravo", _gh("bravo")), ("Charlie", _gh("charlie"))))
    out = await enumerate_items(_item(pages=_pages()), fake_llm, fake_http, settings)
    kinds = {n["claim"]: n["kind"] for n in out["research"]}
    assert kinds == {"Alpha": "web", "Alpha CLI": "web", "example-org/bravo": "repo",
                     "example-org/charlie": "repo"}


@pytest.mark.parametrize("posted, said", [
    ("https://github.com/o/t0/", "https://github.com/o/t0"),
    ("https://github.com/o/t0", "https://github.com/o/t0/"),
    ("**https://github.com/o/t0**", "https://github.com/o/t0"),
    ("[t](https://github.com/o/t0)", "https://github.com/o/t0"),
    ("`https://github.com/o/t0`", "https://github.com/o/t0"),
    ("github.com/o/t0", "https://github.com/o/t0"),
    ("github.com/o/t0", "github.com/o/t0"),
    ("http://github.com/o/t0", "https://github.com/o/t0"),
    ("https://x.dev/t0?utm_source=a", "https://x.dev/t0"),
])
async def test_a_link_the_source_holds_is_found_whatever_its_spelling(
        posted, said, fake_llm, fake_http, settings):
    """B3: the model's spelling is matched loosely, and the SOURCE's spelling is kept."""
    fake_llm.queue(_plan())
    fake_llm.queue(_things(*[(f"T{i}", said.replace("t0", f"t{i}")) for i in range(3)]))
    text = "Three tools worth your time:\n" + "\n".join(
        posted.replace("t0", f"t{i}") for i in range(3))

    out = await enumerate_items(_item(text), fake_llm, fake_http, settings)

    held = [n["url"] for n in out["research"]]
    assert all(u and "t" in u for u in held)
    assert not any(c in u for u in held for c in "*`[]()")
    assert "t0" in held[0]


async def test_the_page_that_listed_an_item_stays_in_its_sources(fake_llm, fake_http, settings):
    """B6: the item's own link and the page it was found on are both attributed."""
    page = "https://news.example/best-tools"
    fake_llm.queue(_plan())
    fake_llm.queue({"things": [{"name": n.title(), "detail": "d", "source": "2", "url": _gh(n)}
                               for n in TOOLS[:3]]})
    out = await enumerate_items(
        _item("Best tools", pages=[(page, " ".join(_gh(n) for n in TOOLS[:3]))]),
        fake_llm, fake_http, settings)
    assert all(n["sources"] == [n["url"], page] for n in out["research"])


async def test_a_post_that_only_links_a_page_is_not_searched_for_similar(
        fake_llm, fake_http, settings):
    """"find 10 repos similar to <link>" has a page but no list: it searches."""
    u = "https://github.com/acme/tool"
    fake_llm.queue(_plan(listed=False))
    fake_http.respond(200, {"results": []})
    with pytest.raises(NeedsInput):
        await enumerate_items(_item("find 10 repos similar to " + u, pages=[(u, "features")]),
                              fake_llm, fake_http, settings)
    assert [c for c in fake_http.calls if c.params], "searched"
    assert "good" not in [c.role for c in fake_llm.calls]


async def test_a_source_with_more_items_than_fit_records_its_total(
        fake_llm, fake_http, settings):
    names = [f"tool{i}" for i in range(12)]
    fake_llm.queue(_plan(count=12))
    fake_llm.queue(_things(*[(n, _gh(n)) for n in names]))
    out = await enumerate_items(_item("Tools worth trying:\n" + _post(names).split("\n", 1)[1],
                                      pages=_pages(names)), fake_llm, fake_http, settings)
    assert {n["total"] for n in out["research"]} == {12}
    assert len(out["research"]) == MAX_LIST_ITEMS


async def test_a_short_post_of_several_links_is_a_list_not_an_explainer(fake_llm):
    from pipeline.stages.enumerate_items import classify
    text = "AI agent tools:\n" + "\n".join(_gh(n) for n in "abcdef")
    fake_llm.queue(_plan())
    assert (await classify(_item(text), fake_llm))["intent"] == "list"


async def test_a_bare_link_is_still_an_explainer(fake_llm):
    from pipeline.stages.enumerate_items import classify
    fake_llm.queue(_plan())
    assert (await classify(_item(_gh("a")), fake_llm))["intent"] == "explain"


async def test_a_url_reply_is_not_offered(fake_llm, fake_http, settings):
    """B5: nothing reads a URL answer on this path, so no question offers one."""
    fake_llm.queue(_plan(listed=False))
    fake_http.respond(200, {"results": []})
    with pytest.raises(NeedsInput) as exc:
        await enumerate_items(_item("10 repos for interview prep", pages=[]),
                              fake_llm, fake_http, settings)
    assert "source" not in exc.value.question


# --- compose: facts, counts, attribution


def _web_notes(n, url="", sources=()):
    return [{"claim": f"Thing {i}", "name": f"Thing {i}", "detail": "d", "kind": "web",
             "url": url, "sources": list(sources)} for i in range(n)]


async def test_an_unlinked_item_cannot_gain_a_link_owner_stars_or_language(fake_llm, settings):
    """S1: the model invented all four for an item no source linked."""
    deck = _deck(3, hook="3 things")
    for i, slide in enumerate(deck["slides"][1:4]):
        slide.update(name=f"Thing {i}", url=f"https://github.com/made-up/thing{i}",
                     stars=42000, owner="made-up", language="Rust")
    fake_llm.queue(deck)

    out = await compose(_list_item(3, research=_web_notes(3)), fake_llm, settings)

    for slide in [s for s in out["slides"] if s["type"] == "repo"]:
        assert not {"url", "stars", "owner", "language"} & slide.keys(), slide


def test_same_named_repositories_keep_their_own_facts():
    from pipeline.stages.compose import _restore_repo_facts
    notes = [{"name": "tool", "owner": "a", "stars": 1, "url": "https://github.com/a/tool"},
             {"name": "tool", "owner": "b", "stars": 2, "url": "https://github.com/b/tool"}]
    slides = [{"type": "repo", "name": "tool", "owner": "b", "stars": 99}]
    assert _restore_repo_facts(slides, notes)[0]["stars"] == 2


async def test_a_list_links_slide_is_built_from_the_notes_with_a_plain_title(
        fake_llm, settings):
    deck = _deck(4, hook="4 tools", extra=[
        {"type": "links", "headline": "All 8 links", "links": [
            "https://made-up.example/a", "https://made-up.example/b"]}])
    fake_llm.queue(deck)
    out = await compose(_list_item(4), fake_llm, settings)
    index = next(s for s in out["slides"] if s["type"] == "links")
    assert index["headline"] == "All the links"
    assert index["links"] == [n["url"] for n in _notes(4)]


@pytest.mark.parametrize("source", ["channel", "dm"])
async def test_a_list_without_an_index_still_names_its_sources(fake_llm, settings, source):
    """B6: items all taken from one article have no index, and the article is credited."""
    page = "https://news.example/best"
    fake_llm.queue(_deck(4, hook="4 things"))
    out = await compose(_list_item(4, source=source, research=_web_notes(4, page, [page])),
                        fake_llm, settings)
    assert [s["type"] for s in out["slides"]][-2:] == ["sources", "follow"]
    assert out["slides"][-2]["urls"] == [page]


async def test_the_composer_is_told_the_exact_count_and_the_source_total(fake_llm, settings):
    notes = [{**n, "total": 38} for n in _notes(7)]
    fake_llm.queue(_deck(7, hook="7 of the 38 tools"))
    await compose(_list_item(7, research=notes), fake_llm, settings)
    assert 'exactly 7 items' in fake_llm.calls[0].user
    assert '"7 of the 38"' in fake_llm.calls[0].user


def _reconciled(headline, shown, caption="", stale=(), total=0):
    slides = [{"type": "hook", "headline": headline, "sub": "s"}, *[{"type": "repo"}] * shown]
    out, cap = reconcile_list_count(slides, caption, set(stale), total)
    return out[0]["headline"], cap


from pipeline.stages.compose import reconcile_list_count  # noqa: E402


@pytest.mark.parametrize("headline, caption, stale, total, want_headline, want_caption", [
    # a known stale count that counts the items is corrected, digits or words
    ("8 tools worth trying", "8 tools.", {8}, 0, "6 tools worth trying", "6 tools."),
    ("Eight tools worth trying", "Eight tools.", {8}, 0, "Six tools worth trying", "Six tools."),
    ("Eight best tools", "", {8}, 0, "Six best tools", ""),
    # the source's total keeps the honest "of the" wording
    ("38 tools worth trying", "", {38}, 38, "6 of the 38 tools worth trying", ""),
    # numbers that are not stale counts, or do not count the items, are never touched
    ("Windows 11 tools worth trying", "Windows 11 tools.", {8}, 0,
     "Windows 11 tools worth trying", "Windows 11 tools."),
    ("Tools under $8 a month", "only $8 a month", {8}, 0,
     "Tools under $8 a month", "only $8 a month"),
    ("Tools that save 8 hours", "save 8 hours", {8}, 0,
     "Tools that save 8 hours", "save 8 hours"),
    ("6 of 8 tools", "6 of 8 tools", {8}, 0, "6 of 8 tools", "6 of 8 tools"),
    ("6 tools", "", {8}, 0, "6 tools", ""),
    # cover and caption are judged separately
    ("Tools worth trying", "These 8 tools save time.", {8}, 0,
     "Tools worth trying", "These 6 tools save time."),
    ("6 tools worth trying", "These 8 tools save time.", {8}, 0,
     "6 tools worth trying", "These 6 tools save time."),
])
def test_only_a_known_stale_count_of_the_items_is_corrected(
        headline, caption, stale, total, want_headline, want_caption):
    assert _reconciled(headline, 6, caption, stale, total) == (want_headline, want_caption)


def test_a_takeaway_is_not_an_item():
    slides = [{"type": "hook", "headline": "7 tools", "sub": "s"}, *[{"type": "repo"}] * 6,
              {"type": "takeaway", "headline": "Why", "sub": "x"}]
    assert reconcile_list_count(slides, "", {7}, 0)[0][0]["headline"] == "6 tools"


async def test_items_that_are_not_repo_cards_do_not_pass_the_floor(fake_llm, settings):
    """B4: an intro point, a takeaway and a photo are not items."""
    deck = _deck(1, extra=[
        {"type": "takeaway", "headline": "Why", "sub": "x"},
        {"type": "point", "headline": "Intro", "sub": "y", "bullets": ["a", "b"]}])
    fake_llm.queue(deck)
    with pytest.raises(Retryable):
        await compose(_list_item(3), fake_llm, settings)


async def test_an_unlinked_item_is_not_taken_for_the_page_it_was_found_on(
        fake_llm, fake_http, settings):
    """B1: the one item with no link of its own must not become the page's repository."""
    fake_llm.queue(_plan())
    fake_llm.queue({"things": [
        {"name": "Alpha", "detail": "d", "source": "2", "url": _gh("alpha")},
        {"name": "Bravo", "detail": "d", "source": "2", "url": _gh("bravo")},
        {"name": "Charlie", "detail": "d", "source": "2", "url": ""}]})
    out = await enumerate_items(
        _item("Tools", pages=[(README, f"{_gh('alpha')} {_gh('bravo')} Charlie")]),
        fake_llm, fake_http, settings)
    assert [n["kind"] for n in out["research"]] == ["repo", "repo", "web"]
    assert out["research"][2]["url"] == README


async def test_the_sources_spelling_of_a_link_is_returned_not_the_models(
        fake_llm, fake_http, settings):
    fake_llm.queue(_plan())
    fake_llm.queue(_things(*[(f"T{i}", f"x.dev/t{i}") for i in range(3)]))
    text = "Tools:\n" + "\n".join(f"https://x.dev/t{i}?utm_source=a" for i in range(3))
    out = await enumerate_items(_item(text), fake_llm, fake_http, settings)
    assert [n["url"] for n in out["research"]] == [f"https://x.dev/t{i}?utm_source=a"
                                                   for i in range(3)]


async def test_an_item_dropped_as_a_call_to_action_still_counts_against_the_floor(
        fake_llm, settings):
    deck = _deck(3)
    deck["slides"][1]["sub"] = "Subscribe to feeds in the terminal"
    fake_llm.queue(deck)
    with pytest.raises(Retryable):
        await compose(_list_item(3), fake_llm, settings)


def test_the_cover_sub_line_is_corrected_too():
    slides = [{"type": "hook", "headline": "Tools", "sub": "8 tools, ranked"}, *[{"type": "repo"}] * 6]
    assert reconcile_list_count(slides, "", {8}, 0)[0][0]["sub"] == "6 tools, ranked"


@pytest.mark.parametrize("text", [
    "Save $8 on tools", "8 of our tools", "Save 8 hours of tools", "Save 8 free hours of tools",
])
def test_a_number_that_does_not_count_the_items_is_left_alone(text):
    assert _reconciled(text, 6, text, {8}) == (text, text)
