"""List posts (T425): a post that already holds its list is not searched for.

Real failures: a post naming eight tools with eight GitHub links was published
as seven unrelated repositories; a post whose linked article held the list was
searched for instead of read; an eight-item list always lost an item to the
closing slides while the cover still said eight; a deck with no items was
published; a links slide repeated one URL. All text and names below are invented.
"""

import time

import pytest

from pipeline.conversation import NeedsInput
from pipeline.deck_shape import LINKS_PER_SLIDE, MAX_LIST_ITEMS, MAX_SLIDES, MIN_LIST_ITEMS
from pipeline.errors import Retryable
from pipeline.models import Item, Status
from pipeline.stages.compose import _without_link_promise, compose, normalise_slides
from pipeline.stages.enumerate_items import MAX_ITEMS, _holds_its_own_list, enumerate_items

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


@pytest.mark.parametrize("line", [
    "\u2022 [{n}]({u}) \u2014 does one job", "1. [{n}]({u}): does one job",
    "**2. **[**{n} does one job**]({u})", "  * {n} does one job {u}"])
async def test_a_posts_own_linked_list_is_not_read_together_with_its_pages(
        fake_llm, fake_http, settings, line):
    """Item 2006: the parts of the first tool's page were read as the list's items."""
    post = "Four tools worth trying:\n" + "\n".join(line.format(n=n, u=_gh(n)) for n in TOOLS)
    fake_llm.queue(_plan())
    fake_llm.queue(_things(*[(n.title(), _gh(n)) for n in TOOLS]))

    out = await enumerate_items(_item(post, pages=_pages()), fake_llm, fake_http, settings)

    assert [n["name"] for n in out["research"]] == TOOLS
    shown = fake_llm.calls[1].user
    assert _gh("delta") in shown
    assert "is a small tool for one job" not in shown, "a page's own parts are not items"


def _lines(line, n=4, u="https://x.example/{i}"):
    return "\n".join(line.format(i=i, u=u.format(i=i)) for i in range(n))


@pytest.mark.parametrize("text,own", [
    (_lines("- Tool {i} does one job: {u}", MIN_LIST_ITEMS), True),
    (_lines("- Tool {i} does one job: {u}", MIN_LIST_ITEMS - 1), False),
    (_lines("- {u}"), False),                                   # only the pages describe these
    (_lines("- Site: {u}"), False),                             # a footer
    (_lines("- Read this now: {u}"), False),                    # three words say little
    ("- One tool does one job: https://a.example https://b.example https://c.example", False),
    (_lines("- Read more about it: {u}", u="https://x.example/a"), False),   # one link repeated
    (_lines("Tool {i} does one job: {u}"), False),              # no bullets
    (_lines("**Tool {i} does** one job: {u}"), False),          # bold is not a bullet
])
def test_what_counts_as_a_posts_own_list(text, own):
    assert _holds_its_own_list(text) is own


@pytest.mark.parametrize("text", [
    "\n" * 5000 + "\u2022" * 5000, "\n" * 5000 + "-" * 5000, "- " * 5000, ".\n" * 5000,
    "- " + "[(" * 5000, "- " + "https://" * 1300, "- " + "a." * 5000])
def test_a_hostile_post_cannot_stall_the_list_check(text):
    start = time.perf_counter()
    _holds_its_own_list(text)
    assert time.perf_counter() - start < 1


async def test_two_linked_lines_do_not_hide_the_article_that_holds_the_list(
        fake_llm, fake_http, settings):
    article = "https://news.example/best-tools"
    fake_llm.queue(_plan())
    fake_llm.queue({"things": [
        {"name": n.title(), "detail": "d", "source": "2", "url": ""} for n in TOOLS]})
    post = f"The best small tools of the year, tested by us:\n- [The list]({article})\n- [Archive](https://news.example/old)"
    await enumerate_items(_item(post, pages=[(article, "1. Alpha 2. Bravo 3. Charlie")]),
                          fake_llm, fake_http, settings)
    assert "2. Bravo" in fake_llm.calls[-1].user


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
    names = [f"tool{i}" for i in range(18)]
    fake_llm.queue(_plan(count=18))
    fake_llm.queue(_things(*[(n, _gh(n)) for n in names]))

    out = await enumerate_items(_item(_post(names), pages=_pages(names)),
                                fake_llm, fake_http, settings)

    assert [n["name"] for n in out["research"]] == names[:MAX_LIST_ITEMS]
    links = -(-MAX_LIST_ITEMS // LINKS_PER_SLIDE)
    assert MAX_ITEMS == MAX_LIST_ITEMS == MAX_SLIDES - 2 - links  # the hook, the links, the follow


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
    fake_llm.queue_each([_deck(MIN_LIST_ITEMS - 1)] * 2)
    with pytest.raises(Retryable):
        await compose(_list_item(5), fake_llm, settings)


async def test_a_deck_with_no_items_is_refused_even_though_links_would_be_added(
        fake_llm, settings):
    fake_llm.queue_each([_deck(0)] * 2)
    with pytest.raises(Retryable):
        await compose(_list_item(5), fake_llm, settings)


async def test_the_smallest_list_deck_is_accepted(fake_llm, settings):
    fake_llm.queue(_deck(MIN_LIST_ITEMS, hook="3 tools", caption="3 tools."))
    out = await compose(_list_item(MIN_LIST_ITEMS), fake_llm, settings)
    assert sum(s["type"] == "repo" for s in out["slides"]) == MIN_LIST_ITEMS


async def test_a_full_list_loses_no_item_and_the_cover_matches(fake_llm, settings):
    """Eight of eight lists lost an item to the closing slides. The model also
    writes its own sources slide here, as the channel prompt asked it to."""
    fake_llm.queue(_deck(MAX_LIST_ITEMS, hook=f"{MAX_LIST_ITEMS} tools worth trying", extra=[
        {"type": "sources", "headline": "Sources", "urls": [_gh("tool0")]}]))
    out = await compose(_list_item(MAX_LIST_ITEMS), fake_llm, settings)

    types = [s["type"] for s in out["slides"]]
    assert types.count("repo") == MAX_LIST_ITEMS
    assert len(types) == MAX_SLIDES
    assert types[-4:] == ["links"] * 3 + ["follow"] and "sources" not in types
    assert sum(len(s["links"]) for s in out["slides"] if s["type"] == "links") == MAX_LIST_ITEMS
    assert out["slides"][0]["headline"] == f"{MAX_LIST_ITEMS} tools worth trying"


async def test_a_cover_count_the_deck_cannot_meet_is_rewritten_once(fake_llm, settings):
    fake_llm.queue(_deck(6, hook="8 tools worth trying", caption="8 tools."))
    fake_llm.queue(_deck(6, hook="6 tools worth trying", caption="6 tools."))
    out = await compose(_list_item(6), fake_llm, settings)

    assert out["slides"][0]["headline"] == "6 tools worth trying"
    assert out["caption"].startswith("6 tools")
    assert len(fake_llm.calls) == 2
    assert "6" in fake_llm.calls[1].user.split("REVISION REQUESTED")[-1]


async def test_ten_of_ten_listed_things_all_get_a_slide_and_a_link(fake_llm, settings):
    """Item 2052 shipped "7 of the 10 free AI YouTube channels"."""
    fake_llm.queue(_deck(10, hook="10 tools worth trying", caption="10 tools."))
    out = await compose(_list_item(10), fake_llm, settings)
    assert [s["name"] for s in out["slides"] if s["type"] == "repo"] == [f"tool{i}" for i in range(10)]
    assert [u for s in out["slides"] if s["type"] == "links" for u in s["links"]] == [_gh(f"tool{i}") for i in range(10)]
    assert len(fake_llm.calls) == 1


async def test_an_item_the_composer_left_out_is_asked_for_by_name(fake_llm, settings):
    fake_llm.queue(_deck(8, hook="8 tools", caption="8 tools."))
    fake_llm.queue(_deck(10, hook="10 tools", caption="10 tools."))
    out = await compose(_list_item(10), fake_llm, settings)
    asked = fake_llm.calls[1].user.split("REVISION REQUESTED")[-1]
    assert "tool8" in asked and "tool9" in asked and "tool7" not in asked
    assert "say 8" not in asked and "say 10" in asked  # one instruction, not two opposite ones
    assert sum(s["type"] == "repo" for s in out["slides"]) == 10


INTRO = {"type": "point", "headline": "Why these", "bullets": ["a", "b"]}
TAKEAWAY = {"type": "takeaway", "headline": "Start here", "sub": "s"}


async def test_an_intro_slide_does_not_hide_a_missing_item(fake_llm, settings):
    fake_llm.queue(_deck(9, hook="10 tools", caption="10 tools.", extra=[INTRO]))
    fake_llm.queue(_deck(10, hook="10 tools", caption="10 tools."))
    out = await compose(_list_item(10), fake_llm, settings)
    assert "tool9" in fake_llm.calls[1].user.split("REVISION REQUESTED")[-1]
    assert sum(s["type"] == "repo" for s in out["slides"]) == 10


async def test_a_full_list_loses_its_intro_not_its_last_item(fake_llm, settings):
    deck = _deck(MAX_LIST_ITEMS, hook="15 tools", caption="15 tools.", extra=[TAKEAWAY])
    deck["slides"].insert(1, INTRO)
    fake_llm.queue(deck)
    out = await compose(_list_item(MAX_LIST_ITEMS), fake_llm, settings)
    assert [s["name"] for s in out["slides"] if s["type"] == "repo"] == [f"tool{i}" for i in range(MAX_LIST_ITEMS)]
    assert len(out["slides"]) == MAX_SLIDES and len(fake_llm.calls) == 1


async def test_a_full_list_keeps_a_card_whose_name_the_model_changed(fake_llm, settings):
    deck = _deck(MAX_LIST_ITEMS, hook="15 tools", caption="15 tools.", extra=[TAKEAWAY])
    deck["slides"].insert(1, INTRO)
    for i in (7, MAX_LIST_ITEMS + 1):  # one in the middle, and the last
        deck["slides"][i] = {**deck["slides"][i], "headline": f"Renamed {i}", "name": f"Renamed {i}", "url": ""}
    fake_llm.queue(deck)
    out = await compose(_list_item(MAX_LIST_ITEMS), fake_llm, settings)
    assert sum(s["type"] == "repo" for s in out["slides"]) == MAX_LIST_ITEMS


async def test_a_short_list_keeps_its_intro_and_takeaway(fake_llm, settings):
    deck = _deck(10, hook="10 tools", caption="10 tools.", extra=[INTRO, TAKEAWAY])
    fake_llm.queue(deck)
    out = await compose(_list_item(10), fake_llm, settings)
    assert {"Why these", "Start here"} <= {s["headline"] for s in out["slides"]}


@pytest.mark.parametrize("n", [9, 10])
async def test_renamed_cards_are_not_asked_for_again(fake_llm, settings, n):
    deck = _deck(n, hook=f"{n} tools", caption=f"{n} tools.")
    for s in deck["slides"]:
        if s["type"] == "repo":
            s["headline"] = s["name"] = s["name"].upper() + " AI"
            s.pop("url", None)
    fake_llm.queue_each([deck] * 2)
    await compose(_list_item(10), fake_llm, settings)
    asked = "".join(c.user.split("REVISION REQUESTED")[-1] for c in fake_llm.calls[1:])
    assert "tool0" not in asked and ("tool9" in asked) == (n == 9)


async def test_an_item_the_operator_removed_is_not_asked_for_again(fake_llm, settings):
    fake_llm.queue(_deck(5, hook="5 tools", caption="5 tools."))
    await compose(_list_item(6, slides=_deck(6)["slides"], regen_note="drop tool5"), fake_llm, settings)
    assert not any("has no slide" in c.user for c in fake_llm.calls)


async def test_a_correct_cover_costs_no_rewrite(fake_llm, settings):
    fake_llm.queue(_deck(6, hook="6 tools worth trying", caption="6 tools."))
    await compose(_list_item(6), fake_llm, settings)
    assert len(fake_llm.calls) == 1


async def test_numbers_in_the_post_and_the_caption_are_never_rewritten(fake_llm, settings):
    """Cursor runs 10 agents / Windows 11 / GPT 5 are true statements, not stale counts."""
    text = "Cursor runs 10 agents. Windows 11 tools. GPT 5 prompts. 8 tools worth a look"
    caption = "Cursor runs 10 agents. GPT 5 prompts for Windows 11 tools."
    fake_llm.queue(_deck(6, hook="6 tools", caption=caption))
    out = await compose(_list_item(6, raw_text=text), fake_llm, settings)
    assert out["caption"].startswith(caption)
    assert len(fake_llm.calls) == 1


async def test_a_model_that_overfills_the_deck_is_asked_again_after_the_cut(fake_llm, settings):
    fake_llm.queue(_deck(17, hook="17 tools worth trying", caption="17 tools."))
    fake_llm.queue(_deck(17, hook="15 tools worth trying", caption="15 tools."))
    out = await compose(_list_item(17), fake_llm, settings)

    assert sum(s["type"] == "repo" for s in out["slides"]) == MAX_LIST_ITEMS
    assert out["slides"][0]["headline"] == "15 tools worth trying"
    assert len(out["slides"]) <= MAX_SLIDES


async def test_point_slides_are_items_too(fake_llm, settings):
    """N3: a web list is written as point slides; it is not refused for having no repo cards."""
    points = [{"type": "point", "headline": f"Thing {i}", "sub": "s", "bullets": ["a", "b"]}
              for i in range(4)]
    deck = {"slides": [{"type": "hook", "headline": "4 things", "sub": "s"}, *points,
                       {"type": "follow", "headline": "Follow", "sub": "s"}],
            "caption": "4 things.", "hashtags": []}
    fake_llm.queue(deck)
    out = await compose(_list_item(4, research=_web_notes(4)), fake_llm, settings)
    assert [s["type"] for s in out["slides"]].count("point") == 4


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
    names = [f"tool{i}" for i in range(18)]
    fake_llm.queue(_plan(count=18))
    fake_llm.queue(_things(*[(n, _gh(n)) for n in names]))
    post = "Tools worth trying:\n" + "\n".join(f"- {n} does one job: {_gh(n)}" for n in names)
    out = await enumerate_items(_item(post, pages=_pages(names)), fake_llm, fake_http, settings)
    assert {n["total"] for n in out["research"]} == {18}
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


async def test_a_takeaway_and_a_photo_are_not_items(fake_llm, settings):
    deck = _deck(2, extra=[
        {"type": "takeaway", "headline": "Why", "sub": "x"},
        {"type": "photo", "headline": "Pic", "sub": "y"}])
    fake_llm.queue_each([deck] * 2)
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
    deck = _deck(3, hook="3 tools")
    deck["slides"][1]["sub"] = "Subscribe to feeds in the terminal"
    fake_llm.queue_each([deck] * 2)
    with pytest.raises(Retryable):
        await compose(_list_item(3), fake_llm, settings)


# --- third pass: links, minimum, totals, unmatched facts, attribution


async def _links_of(fake_llm, fake_http, settings, urls, text=None):
    fake_llm.queue(_plan(catalogue="web"))
    fake_llm.queue(_things(*[(f"Item {i}", u) for i, u in enumerate(urls)]))
    text = text or "Four things worth your time:\n" + "\n".join(urls)
    out = await enumerate_items(_item(text), fake_llm, fake_http, settings)
    return [n["url"] for n in out["research"]]


@pytest.mark.parametrize("urls", [
    [f"https://video.example/watch?v=vid{i}" for i in range(4)],
    [f"https://forum.example/item?id={i}" for i in range(4)],
    [f"https://docs.example/page#part{i}" for i in range(4)],
    [f"https://wiki.example/wiki/T{i}_(tool)" for i in range(4)],
])
async def test_links_that_differ_only_in_query_fragment_or_brackets_stay_distinct_and_whole(
        fake_llm, fake_http, settings, urls):
    assert await _links_of(fake_llm, fake_http, settings, urls) == urls


async def test_a_tracking_parameter_does_not_make_two_spellings_two_links(
        fake_llm, fake_http, settings):
    spelled = [f"https://x.dev/t{i}?utm_source=a&id={i}" for i in range(3)]
    asked = [f"x.dev/t{i}?id={i}" for i in range(3)]
    fake_llm.queue(_plan(catalogue="web"))
    fake_llm.queue(_things(*[(f"T{i}", u) for i, u in enumerate(asked)]))
    out = await enumerate_items(_item("Tools:\n" + "\n".join(spelled)), fake_llm,
                                fake_http, settings)
    assert [n["url"] for n in out["research"]] == spelled


async def test_one_or_two_items_from_the_pages_ask_the_operator_without_offering_post(
        fake_llm, fake_http, settings):
    """N4: three pages found, but only two items in them."""
    fake_llm.queue(_plan(listed=False, catalogue="web"))
    fake_http.respond(200, {"results": [
        {"url": f"https://site{i}.example/dev/tools-article",
         "title": "The dev tools everyone should know about",
         "content": "dev tools " * 30} for i in range(4)]})
    fake_llm.queue({"queries": []})
    fake_llm.queue(_things(("Alpha", ""), ("Bravo", "")))
    with pytest.raises(NeedsInput) as exc:
        await enumerate_items(_item("dev tools worth using", pages=[]),
                              fake_llm, fake_http, settings)
    assert "/post" not in exc.value.question


def _total_of(out):
    return {n.get("total") for n in out["research"]}


async def test_the_total_is_the_number_the_post_states(fake_llm, fake_http, settings):
    names = [f"S{i}" for i in range(18)]
    fake_llm.queue(_plan(count=18, catalogue="web"))
    fake_llm.queue({"things": [{"name": n, "detail": "d", "source": "2", "url": ""} for n in names]})
    page = "https://news.example/18"
    out = await enumerate_items(_item(f"The 18 top startups {page}", pages=[(page, "x")]),
                                fake_llm, fake_http, settings)
    assert len(out["research"]) == MAX_LIST_ITEMS and _total_of(out) == {18}


async def test_items_counted_in_an_article_are_no_total_but_more_is_known(
        fake_llm, fake_http, settings):
    page = "https://news.example/best"

    async def run(text):
        from tests.conftest import FakeLLM
        llm = FakeLLM()
        llm.queue(_plan(count=8, catalogue="web"))
        llm.queue({"things": [{"name": f"S{i}", "detail": "d", "source": "2", "url": ""}
                              for i in range(18)]})
        return await enumerate_items(_item(f"Best startups of the year, a long read that is worth your time {page}",
                                           pages=[(page, text)]),
                                     llm, fake_http, settings)

    for text in ("short", "word " * 6000):
        out = await run(text)
        assert _total_of(out) == {None}, "the same article counts to another number next time"
        assert all(n["more"] is True for n in out["research"])


async def test_the_composer_is_told_when_the_source_has_more_than_the_deck(fake_llm, settings):
    fake_llm.queue(_deck(7, hook="7 of the year's worst hacks"))
    await compose(_list_item(7, research=[{**n, "more": True} for n in _notes(7)]), fake_llm, settings)
    assert "the source lists more" in fake_llm.calls[0].user
    assert len(fake_llm.calls) == 1
    fake_llm.calls.clear()
    fake_llm.queue(_deck(7, hook="7 hacks"))
    await compose(_list_item(7), fake_llm, settings)
    assert "the source lists more" not in fake_llm.calls[0].user


async def test_a_repo_slide_that_matches_no_note_loses_every_invented_fact(
        fake_llm, settings):
    """S1: "Thing-0" is not "Thing 0", and a note with the same name but another owner."""
    notes = [{**n, "claim": f"Thing {i}", "name": f"Thing {i}", "url": "", "sources": [],
              "kind": "web"} for i, n in enumerate(_notes(3))]
    deck = _deck(3, hook="3 things")
    for i, s in enumerate(deck["slides"][1:4]):
        s.update(name=f"Thing-{i}", url=f"https://evil.example/{i}", stars=42000,
                 owner="made-up", language="Rust", logo="/x.png")
    fake_llm.queue(deck)
    out = await compose(_list_item(3, research=notes), fake_llm, settings)
    for s in [s for s in out["slides"] if s["type"] == "repo"]:
        assert not {"url", "owner", "stars", "language", "logo"} & s.keys(), s


def test_an_unmatched_name_is_matched_by_its_url_and_an_unmatched_owner_is_stripped():
    from pipeline.stages.compose import _restore_repo_facts
    notes = [{"name": "tool", "owner": "a", "stars": 1, "url": "https://github.com/a/tool"},
             {"name": "tool", "owner": "b", "stars": 2, "url": "https://github.com/b/tool"}]
    by_url = [{"type": "repo", "name": "Tool!", "url": "https://github.com/b/tool/", "stars": 9}]
    assert _restore_repo_facts(by_url, notes)[0]["stars"] == 2
    neither = [{"type": "repo", "name": "tool", "owner": "c", "stars": 9, "url": "https://x"}]
    out = _restore_repo_facts(neither, notes)[0]
    assert not {"stars", "owner", "url"} & out.keys()


@pytest.mark.parametrize("source", ["channel", "dm"])
async def test_an_article_whose_items_have_their_own_links_is_credited(
        fake_llm, settings, source):
    page = "https://news.example/best"
    notes = [{**n, "sources": [n["url"], page]} for n in _notes(4)]
    fake_llm.queue(_deck(4, hook="4 tools"))
    out = await compose(_list_item(4, source=source, research=notes), fake_llm, settings)
    assert "Source: " in out["caption"] and page in out["caption"]


async def test_a_page_a_slide_already_shows_is_not_credited_twice(fake_llm, settings):
    page = "https://news.example/best"
    notes = _web_notes(4, page, [page])
    fake_llm.queue(_deck(4, hook="4 things"))
    out = await compose(_list_item(4, research=notes), fake_llm, settings)
    assert page not in out["caption"], "the sources slide shows it"


async def test_a_cover_that_claims_the_whole_source_is_asked_again_and_of_the_total_is_kept(
        fake_llm, settings):
    notes = [{**n, "total": 18} for n in _notes(7)]
    fake_llm.queue(_deck(7, hook="18 top AI startups", caption="18 top AI startups."))
    fake_llm.queue(_deck(7, hook="7 of the 18 top AI startups", caption="7 of the 18."))
    out = await compose(_list_item(7, research=notes), fake_llm, settings)
    assert out["slides"][0]["headline"] == "7 of the 18 top AI startups"
    assert "say 7 of the 18" in fake_llm.calls[1].user.split("REVISION REQUESTED")[-1]

    fake_llm.calls.clear()
    fake_llm.queue(_deck(7, hook="7 of the 18 top AI startups", caption="7 of the 18."))
    await compose(_list_item(7, research=notes), fake_llm, settings)
    assert len(fake_llm.calls) == 1, "a correct cover is not rewritten"


async def test_a_list_read_to_the_extraction_cap_claims_no_total(fake_llm, fake_http, settings):
    page = "https://news.example/best"
    fake_llm.queue(_plan(count=8, catalogue="web"))
    fake_llm.queue({"things": [{"name": f"S{i}", "detail": "d", "source": "2", "url": ""}
                               for i in range(45)]})
    out = await enumerate_items(
        _item(f"Best startups of the year, a long read that is worth your time {page}",
              pages=[(page, "short")]), fake_llm, fake_http, settings)
    assert len(out["research"]) == MAX_LIST_ITEMS and _total_of(out) == {None}


async def test_a_page_one_item_links_to_is_not_credited_again(fake_llm, settings):
    page = "https://news.example/best"
    notes = [{**n, "sources": [n["url"], page]} for n in _notes(3)]
    notes.append({**_web_notes(1, page, [page])[0], "claim": "Thing 9", "name": "Thing 9"})
    fake_llm.queue(_deck(4, hook="4 tools"))
    out = await compose(_list_item(4, research=notes), fake_llm, settings)
    assert page not in out["caption"], "the links slide already shows it"


async def test_two_pages_holding_three_or_more_things_are_enough(fake_llm, fake_http, settings):
    """N4 the other way: the minimum counts items, so two pages with four things go on."""
    fake_llm.queue(_plan(listed=False, catalogue="web", count=3))
    fake_http.respond(200, {"results": [
        {"url": f"https://site{i}.example/dev/tools-article",
         "title": "The dev tools everyone should know about",
         "content": "dev tools " * 30} for i in range(2)]})
    fake_llm.queue({"queries": []})
    fake_llm.queue(_things(*[(f"Item {i}", "") for i in range(4)]))
    out = await enumerate_items(_item("dev tools worth using", pages=[]),
                                fake_llm, fake_http, settings)
    assert len(out["research"]) == MIN_LIST_ITEMS


async def test_a_name_that_is_nearly_right_never_takes_another_items_name(fake_llm, settings):
    """One article lists them all, so they share its url and it cannot tell them apart."""
    page = "https://news.example/best"
    names = ["Mint", "Coral", "Reed", "Slate"]
    notes = [{**n, "claim": x, "name": x, "url": page}
             for x, n in zip(names, _web_notes(4, page, [page]), strict=True)]
    deck = _deck(4, hook="4 startups")
    for slide, x in zip([s for s in deck["slides"] if s["type"] == "repo"], names, strict=True):
        slide.update(name=f"{x} AI", url=page)
    fake_llm.queue(deck)
    out = await compose(_list_item(4, research=notes), fake_llm, settings)
    assert [s["name"] for s in out["slides"] if s["type"] == "repo"] == [f"{x} AI" for x in names]


async def test_a_card_keeps_its_name_when_the_note_has_none(fake_llm, settings):
    notes = [{k: v for k, v in n.items() if k != "name"} for n in _notes(3)]
    deck = _deck(3, hook="3 tools")
    for slide, n in zip([s for s in deck["slides"] if s["type"] == "repo"], notes, strict=True):
        slide["url"] = n["url"]
    fake_llm.queue(deck)
    out = await compose(_list_item(3, research=notes), fake_llm, settings)
    cards = [s for s in out["slides"] if s["type"] == "repo"]
    assert len(cards) == 3 and all(s.get("name") for s in cards)


@pytest.mark.parametrize("text, count, found, total", [
    ("Free tools that 3 developers shared this week", 8, 4, None),   # 8 is the classifier's default
    ("The 18 top startups of the year", 18, 9, 18),
    ("The 18 top startups of the year", 8, 9, None),                 # wrong count: no number
    ("Tools with 3,600 users and version 1.8", 8, 4, None),
    ("Tools with 1.8 million users", 8, 4, None),
    ("Tools that run on 8GB laptops", 8, 4, None),
    ("Tools for under $8", 8, 4, None),
    ("The 9 best tools of the year", 9, 12, None),
    ("Predictions for next year\n" + "\n".join(f"{i}. Thing {i}" for i in range(1, 13)), 8, 12, None),
])
async def test_a_total_is_the_number_in_the_posts_headline(
        fake_llm, fake_http, settings, text, count, found, total):
    page = "https://news.example/best"
    fake_llm.queue(_plan(count=count, catalogue="web"))
    fake_llm.queue(_things(*[(f"Thing {i}", "") for i in range(found)]))
    out = await enumerate_items(_item(f"{text}, and why they are worth your time {page}",
                                      pages=[(page, "short")]), fake_llm, fake_http, settings)
    assert _total_of(out) == {total}


async def test_a_rewrite_that_loses_items_does_not_replace_the_deck(fake_llm, settings):
    fake_llm.queue(_deck(6, hook="10 tools"))
    fake_llm.queue(_deck(4, hook="4 tools"))
    out = await compose(_list_item(6), fake_llm, settings)
    assert len([s for s in out["slides"] if s["type"] == "repo"]) == 6


async def test_a_request_for_five_shows_five_and_claims_no_total_for_the_source(
        fake_llm, fake_http, settings):
    page = "https://news.example/best"
    fake_llm.queue(_plan(count=5, catalogue="web"))
    fake_llm.queue(_things(*[(f"Thing {i}", "") for i in range(12)]))
    out = await enumerate_items(_item(f"Give me five tools from this article {page}", source="dm",
                                      pages=[(page, "short")]), fake_llm, fake_http, settings)
    assert len(out["research"]) == 5 and _total_of(out) == {None}


async def test_an_intro_slide_does_not_spoil_a_correct_cover(fake_llm, settings):
    deck = _deck(5, hook="5 tools")
    deck["slides"].insert(1, {"type": "point", "headline": "Why these", "bullets": ["a", "b"]})
    fake_llm.queue(deck)
    out = await compose(_list_item(5), fake_llm, settings)
    assert len(fake_llm.calls) == 1 and out["slides"][0]["headline"] == "5 tools"


async def test_a_card_whose_name_is_off_keeps_a_link_from_the_list_only(fake_llm, settings):
    page = "https://news.example/best"
    notes = [{**n, "url": page} for n in _web_notes(4, page, [page])]
    deck = _deck(4, hook="4 startups")
    cards = [s for s in deck["slides"] if s["type"] == "repo"]
    for i, slide in enumerate(cards):
        slide.update(name=f"Near miss {i}", url=page if i else "https://evil.example/x", stars=42000)
    fake_llm.queue(deck)
    out = await compose(_list_item(4, research=notes), fake_llm, settings)
    urls = [s.get("url") for s in out["slides"] if s["type"] == "repo"]
    assert urls == [None, page, page, page]
    assert not any(s.get("stars") for s in out["slides"])


@pytest.mark.parametrize("sub, want", [
    ("What failed in the boom, and why. All 7 links are on the last slide.",
     "What failed in the boom, and why."),
    ("Links on the final slide. Seven tools for writers.", "Seven tools for writers."),
    ("Seven tools for writers, no links needed. Free!", "Seven tools for writers, no links needed. Free!"),
    ("A tool that links each slide to its source", "A tool that links each slide to its source"),
    ("Links on the last slide.", "Links on the last slide."),       # never an empty cover
    ("Tools for Node.js devs, links on the last slide.", "Tools for Node.js devs, links on the last slide."),
    ("Tested on GPT-5.2 and ranked. Links on last slide. Free.", "Tested on GPT-5.2 and ranked. Free."),
])
async def test_a_cover_does_not_promise_which_slide_holds_the_links(fake_llm, settings, sub, want):
    deck = _deck(5, hook="5 tools")
    deck["slides"][0]["sub"] = sub
    fake_llm.queue(deck)
    out = await compose(_list_item(5), fake_llm, settings)
    assert out["slides"][0]["sub"] == want


def test_a_hostile_cover_line_cannot_stall_the_link_check():
    start = time.perf_counter()
    for text in ("link " * 20_000, "slide link. " * 10_000, "." * 100_000, " " * 100_000):
        _without_link_promise(text)
    assert time.perf_counter() - start < 2
