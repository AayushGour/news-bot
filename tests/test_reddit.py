"""Reddit links: share-link resolution, API read, slug fallback (T393)."""

from types import SimpleNamespace

import httpx
import pytest

from pipeline import reddit
from pipeline.stages import extract as extract_stage

SHARE = "https://www.reddit.com/r/SmallModel/s/WG94KgmZS4"
POST_PATH = "/r/SmallModel/comments/1y91eri/karpathy_says_1b_models_can_beat_most_current_llms/"
KEYS = SimpleNamespace(reddit_client_id="id", reddit_client_secret="secret")
NO_KEYS = SimpleNamespace(reddit_client_id="", reddit_client_secret="")


@pytest.fixture(autouse=True)
def fresh_token():
    reddit._forget_token()
    yield
    reddit._forget_token()


def listing(**post):
    data = {"subreddit": "SmallModel", "title": "Karpathy says 1B models can beat most LLMs",
            "selftext": "", "is_self": False, "url": "https://news.example/karpathy", **post}
    comments = [
        {"kind": "t1", "data": {"body": "Big if true"}},
        {"kind": "t1", "data": {"body": "  "}},
        {"kind": "more", "data": {"body": "not a comment"}},
    ]
    return [{"data": {"children": [{"data": data}]}}, {"data": {"children": comments}}]


def client(api=None, location=f"https://www.reddit.com{POST_PATH}?share_id=x", seen=None):
    """A fake Reddit: share links redirect, the token endpoint issues a token,
    the API answers ``api`` (a status code or a JSON body)."""
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if "/s/" in request.url.path:
            return httpx.Response(301, headers={"location": location})
        if request.url.path == "/api/v1/access_token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if isinstance(api, int):
            return httpx.Response(api)
        return httpx.Response(200, json=api if api is not None else listing())
    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


@pytest.mark.parametrize("url,expected", [
    (SHARE, True),
    ("https://old.reddit.com/r/x/comments/abc/t/", True),
    ("https://redd.it/abc123", True),
    ("https://REDDIT.com/r/x", True),
    ("https://notreddit.com/r/x/comments/abc", False),
    ("https://reddit.com.evil.example/r/x/comments/abc", False),
    ("https://i.redd.it/pic.jpg", False),
])
def test_is_reddit(url, expected):
    assert reddit.is_reddit(url) is expected


async def test_share_link_without_keys_uses_the_title_from_the_link():
    seen = []
    async with client(seen=seen) as http:
        text, shared = await reddit.post_text(http, SHARE, NO_KEYS)
    assert text == ("Reddit post in r/SmallModel, titled: "
                    "karpathy says 1b models can beat most current llms")
    assert shared is None
    assert [r.url.host for r in seen] == ["www.reddit.com"]


async def test_share_link_redirecting_off_reddit_is_not_followed():
    seen = []
    async with client(location="http://169.254.169.254/r/evil/comments/abc/slug", seen=seen) as http:
        assert await reddit.post_text(http, SHARE, KEYS) == (None, None)
    assert [r.url.host for r in seen] == ["www.reddit.com"]


async def test_api_read_has_title_body_shared_link_and_comments():
    body = listing(selftext="He said it on a podcast.")
    async with client(api=body) as http:
        text, shared = await reddit.post_text(http, SHARE, KEYS)
    assert text.startswith("Reddit post in r/SmallModel: Karpathy says 1B models")
    assert "He said it on a podcast." in text
    assert "Links to: https://news.example/karpathy" in text
    assert "- Big if true" in text and "Top comments:" in text
    assert "not a comment" not in text
    assert shared == "https://news.example/karpathy"


async def test_self_post_and_links_back_to_reddit_are_not_shared():
    for post in ({"is_self": True}, {"url": "https://www.reddit.com/r/x/comments/zz/"},
                 {"url": "javascript:alert(1)"}):
        async with client(api=listing(**post)) as http:
            text, shared = await reddit.post_text(http, SHARE, KEYS)
        assert shared is None and "Links to" not in text


async def test_token_is_reused_across_reads():
    seen = []
    async with client(seen=seen) as http:
        await reddit.post_text(http, SHARE, KEYS)
        await reddit.post_text(http, SHARE, KEYS)
    assert sum(r.url.path == "/api/v1/access_token" for r in seen) == 1
    api = [r for r in seen if r.url.host == "oauth.reddit.com"]
    assert len(api) == 2 and api[0].headers["authorization"] == "bearer tok"
    assert all(r.headers["user-agent"] == reddit.USER_AGENT for r in seen)


async def test_api_refusal_falls_back_to_the_title():
    async with client(api=403) as http:
        text, shared = await reddit.post_text(http, SHARE, KEYS)
    assert text.endswith("titled: karpathy says 1b models can beat most current llms")
    assert shared is None


async def test_rejected_token_is_dropped():
    async with client(api=401) as http:
        await reddit.post_text(http, SHARE, KEYS)
    assert reddit._token is None


async def test_malformed_api_answer_falls_back_to_the_title():
    async with client(api={"not": "a listing"}) as http:
        text, _ = await reddit.post_text(http, SHARE, KEYS)
    assert "titled:" in text


async def test_short_link_reads_through_the_api():
    seen = []
    async with client(seen=seen) as http:
        text, _ = await reddit.post_text(http, "https://redd.it/1y91eri", KEYS)
    assert text.startswith("Reddit post in r/SmallModel:")
    assert any(r.url.path == "/comments/1y91eri" for r in seen)


@pytest.mark.parametrize("url", [
    "https://www.reddit.com/r/SmallModel/",
    "https://www.reddit.com/user/someone",
    "https://www.reddit.com/r/x/comments/../../evil",
    "https://redd.it/",
])
async def test_non_post_links_yield_nothing(url):
    async with client() as http:
        assert await reddit.post_text(http, url, KEYS) == (None, None)


async def test_extract_reads_reddit_and_the_page_it_shares(monkeypatch):
    fetched = []

    async def fake_fetch(_http, url):
        fetched.append(url)
        return "Article body"

    monkeypatch.setattr(extract_stage, "fetch_text", fake_fetch)
    async with client() as http:
        out = await extract_stage._extract_urls(
            http, [SHARE, "https://other.example/a"], KEYS)
    assert out[0]["url"] == SHARE
    assert "Karpathy says" in out[0]["text"]
    assert "Shared page (https://news.example/karpathy):\nArticle body" in out[0]["text"]
    assert out[1] == {"url": "https://other.example/a", "text": "Article body"}
    assert fetched == ["https://news.example/karpathy", "https://other.example/a"]
