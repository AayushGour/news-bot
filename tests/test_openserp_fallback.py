"""OpenSERP is a fallback behind SearXNG: only on failure/thin, never raises."""

import pytest

from pipeline.errors import Retryforever
from pipeline.search import FALLBACK_MIN_RESULTS, openserp, search_many, searx

import pipeline.search as search_mod

SEARX = "http://searx"
OS = "http://os:7000"


@pytest.fixture(autouse=True)
def _reset_cooloff(monkeypatch):
    monkeypatch.setattr(search_mod, "_openserp_down_until", 0.0)


class Resp:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http")


class Http:
    def __init__(self, searx_body=None, searx_exc=None, os_bodies=None):
        self.searx_body, self.searx_exc = searx_body, searx_exc
        self.os_bodies = os_bodies or {}
        self.calls = []

    async def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        if url.startswith(SEARX):
            if self.searx_exc:
                raise self.searx_exc
            return Resp(self.searx_body)
        engine = url.split("/")[-2]
        body = self.os_bodies.get(engine, [])
        if isinstance(body, Exception):
            raise body
        return Resp(body)

    def os_calls(self):
        return [c for c in self.calls if c.startswith(OS)]


def sx(n):
    return {"results": [{"url": f"https://s{i}.example/", "title": "t", "content": "c"}
                        for i in range(n)]}


def hit(url, **kw):
    return {"url": url, "title": "T", "snippet": "S", "type": "organic", **kw}


async def test_healthy_searxng_never_calls_openserp():
    http = Http(searx_body=sx(FALLBACK_MIN_RESULTS))
    out = await searx(http, SEARX, "q", fallback_url=OS)
    assert len(out) == FALLBACK_MIN_RESULTS and http.os_calls() == []


async def test_unset_url_never_calls_openserp():
    http = Http(searx_body=sx(0), os_bodies={"duckduckgo": [hit("https://a.example/")]})
    assert await searx(http, SEARX, "q") == []
    assert http.os_calls() == []


async def test_outage_falls_back_in_searx_shape():
    http = Http(searx_exc=OSError("down"),
                os_bodies={"duckduckgo": [hit("https://a.example/x")]})
    out = await searx(http, SEARX, "q", fallback_url=OS)
    assert out == [{"url": "https://a.example/x", "title": "T", "content": "S",
                    "popularity": None, "tags": []}]


async def test_outage_with_dead_fallback_still_raises_original():
    http = Http(searx_exc=OSError("down"),
                os_bodies={"duckduckgo": OSError("x"), "bing": OSError("y")})
    with pytest.raises(Retryforever):
        await searx(http, SEARX, "q", fallback_url=OS)


async def test_blocked_engines_fall_back():
    body = {"results": [], "unresponsive_engines": [["bing", "Suspended: CAPTCHA"]]}
    http = Http(searx_body=body, os_bodies={"duckduckgo": [hit("https://a.example/")]})
    out = await searx(http, SEARX, "q", fallback_url=OS)
    assert [r["url"] for r in out] == ["https://a.example/"]


async def test_thin_results_topped_up_and_deduped():
    http = Http(searx_body=sx(1), os_bodies={"duckduckgo": [
        hit("https://s0.example/"), hit("https://new.example/")]})
    out = await searx(http, SEARX, "q", fallback_url=OS)
    assert [r["url"] for r in out] == ["https://s0.example/", "https://new.example/"]


async def test_engine_pinned_query_never_falls_back():
    http = Http(searx_body=sx(0), os_bodies={"duckduckgo": [hit("https://a.example/")]})
    assert await searx(http, SEARX, "q", engines="github", fallback_url=OS) == []
    assert http.os_calls() == []


async def test_ads_blocked_and_bad_urls_filtered():
    http = Http(os_bodies={"duckduckgo": [
        hit("https://ad.example/", type="ad"),
        hit("https://www.bing.com/aclk?ld=1"),
        hit("https://facebook.com/x"),
        hit("javascript:alert(1)"),
        hit("https://ok.example/")]})
    out = await openserp(http, OS, "q", limit=1)
    assert [r["url"] for r in out] == ["https://ok.example/"]


async def test_ddg_enough_skips_bing_else_bing_used():
    enough = [hit(f"https://d{i}.example/") for i in range(FALLBACK_MIN_RESULTS)]
    http = Http(os_bodies={"duckduckgo": enough})
    await openserp(http, OS, "q", limit=6)
    assert len(http.os_calls()) == 1
    http = Http(os_bodies={"duckduckgo": [hit("https://a.example/")],
                           "bing": [hit("https://b.example/")]})
    out = await openserp(http, OS, "q", limit=6)
    assert len(http.os_calls()) == 2 and len(out) == 2


async def test_openserp_error_returns_empty_not_raise():
    http = Http(os_bodies={"duckduckgo": TimeoutError(), "bing": {"oops": 1}})
    assert await openserp(http, OS, "q") == []


async def test_search_many_sequential_fallback_per_failed_query_only():
    http = Http(searx_exc=OSError("down"),
                os_bodies={"duckduckgo": [hit("https://a.example/")]})
    out = await search_many(http, SEARX, ["q1", "q2"], fallback_url=OS)
    assert [r["url"] for r in out] == ["https://a.example/"]
    assert len(http.os_calls()) == 4   # DDG+Bing (thin) once per failed query, not per-engine fan-out


async def test_both_engines_failing_starts_cooloff_then_expires(monkeypatch):
    http = Http(os_bodies={"duckduckgo": OSError(), "bing": OSError()})
    assert await openserp(http, OS, "q") == []
    assert len(http.os_calls()) == 2
    assert await openserp(http, OS, "q") == []
    assert len(http.os_calls()) == 2          # skipped during cool-off
    monkeypatch.setattr(search_mod, "_openserp_down_until", 0.0)
    await openserp(http, OS, "q")
    assert len(http.os_calls()) == 4


async def test_one_engine_failing_does_not_cool_off():
    http = Http(os_bodies={"duckduckgo": OSError(), "bing": [hit("https://b.example/")]})
    assert len(await openserp(http, OS, "q")) == 1
    await openserp(http, OS, "q")
    assert len(http.os_calls()) == 4


async def test_limit_slices_one_engine_over_returning():
    http = Http(os_bodies={"duckduckgo": [hit(f"https://d{i}.example/") for i in range(8)]})
    assert len(await openserp(http, OS, "q", limit=2)) == 2


async def test_same_url_from_both_engines_deduped_and_bad_entries_skipped():
    http = Http(os_bodies={"duckduckgo": [hit("https://a.example/"), "junk", None],
                           "bing": [hit("https://a.example/"), hit("https://b.example/", title=5)]})
    out = await openserp(http, OS, "q", limit=6)
    assert [r["url"] for r in out] == ["https://a.example/", "https://b.example/"]
    assert out[1]["title"] == "5"


async def test_covered_outage_is_logged(caplog):
    http = Http(searx_exc=OSError("down"), os_bodies={"duckduckgo": [hit("https://a.example/")]})
    await searx(http, SEARX, "q", fallback_url=OS)
    assert "using openserp fallback" in caplog.text


async def test_junk_entry_does_not_drop_rest_of_engine_or_cool_off():
    http = Http(os_bodies={"duckduckgo": ["junk", None, hit("https://a.example/")]})
    assert [r["url"] for r in await openserp(http, OS, "q")] == ["https://a.example/"]
