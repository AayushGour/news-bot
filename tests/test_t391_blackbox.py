"""T391 blackbox: OpenSERP as a fallback behind SearXNG, through research's real search path.

Fake HTTP for both services; no network. ``_research_one`` is driven end to end with only the
page fetch and the LLM stubbed.
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

import pipeline.search as S
from pipeline.config import Settings
from pipeline.errors import EnginesBlocked, Retryforever
from pipeline.stages import research as R
from tests.test_t366 import PAGE, _cfg, _dm

SEARX, OS = "http://searxng:8080", "http://openserp:7000"
ROOT = Path(__file__).resolve().parents[1]
SECRET_Q = "ZZSECRETQUERYZZ"


class Resp:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http")


class Http:
    def __init__(self, searx=None, searx_exc=None, ddg=None, bing=None, blocked=False):
        self.searx, self.searx_exc, self.ddg, self.bing = searx, searx_exc, ddg, bing
        self.blocked = blocked
        self.calls: list[str] = []

    async def get(self, url, params=None, timeout=None, **kw):
        self.calls.append(url)
        if url.startswith(SEARX):
            if self.searx_exc:
                raise self.searx_exc
            body = {"results": self.searx or []}
            if self.blocked:
                body["unresponsive_engines"] = [["bing", "Suspended: CAPTCHA"]]
            return Resp(body)
        body = self.ddg if "/duckduckgo/" in url else self.bing
        if isinstance(body, Exception):
            raise body
        return Resp(body or [])

    def os_calls(self):
        return [c for c in self.calls if c.startswith(OS)]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(S, "_openserp_down_until", 0.0)


def sx(n, prefix="s"):
    return [{"url": f"https://{prefix}{i}.example/a", "title": "t", "content": "c"} for i in range(n)]


def os_hit(url, **kw):
    return {"url": url, "title": "T", "snippet": "S", "type": "organic", **kw}


@pytest.fixture
def research(monkeypatch, fake_llm, settings):
    """Drive _research_one; page fetch and relevance gate are stubbed, search is real."""
    async def fetch(http, url, *a, **k):
        return PAGE

    async def gate(*a, **k):
        return R._GateVerdict.ACCEPTED

    monkeypatch.setattr(R, "fetch_text", fetch)
    monkeypatch.setattr(R, "_is_relevant", gate)
    cfg = replace(_cfg(settings, searxng_url=SEARX, openserp_url=OS), docs_per_query=3)

    async def run(http, cfg=cfg, query="q"):
        fake_llm.queue({"claim": "c", "detail": "d", "confidence": "high", "answers": True})
        return await R._research_one(0, query, "NCM", _dm(), fake_llm, http, cfg)
    run.cfg = cfg
    return run


async def test_healthy_searxng_never_touches_openserp(research):
    http = Http(searx=sx(5))
    note = await research(http)
    assert note and http.os_calls() == []


async def test_blocked_engines_research_still_succeeds_via_fallback(research, caplog):
    http = Http(blocked=True,
                ddg=[os_hit("https://d1.example/x"), os_hit("https://d2.example/y"),
                     os_hit("https://d3.example/z")])
    with caplog.at_level(logging.WARNING):
        note = await research(http, query=SECRET_Q)
    assert note and all(u.startswith("https://d") for u in note["sources"])
    assert any("fallback" in r.getMessage() for r in caplog.records)
    assert SECRET_Q not in caplog.text and "captcha" not in caplog.text  # class only


async def test_outage_with_empty_fallback_reraises_original(research):
    http = Http(searx_exc=Retryforever("searxng down"), ddg=[], bing=[])
    with pytest.raises(Retryforever):
        await research(http)
    http = Http(blocked=True, ddg=[], bing=[])
    S._openserp_down_until = 0.0
    with pytest.raises(EnginesBlocked):
        await research(http)


async def test_thin_and_empty_searxng_topped_up_same_shape_deduped_merged(research):
    dup = sx(1)[0]["url"]
    http = Http(searx=sx(2), ddg=[os_hit(dup), os_hit("https://new.example/1"),
                                   os_hit("https://new2.example/1")])
    out = await S.searx(http, SEARX, "q", 6, fallback_url=OS)
    urls = [r["url"] for r in out]
    assert urls[:2] == [r["url"] for r in sx(2)] and urls.count(dup) == 1 and len(urls) == 4
    assert all(set(r) == {"url", "title", "content", "popularity", "tags"} for r in out)
    S._openserp_down_until = 0.0
    out = await S.searx(Http(searx=[], ddg=[os_hit("https://only.example/")]), SEARX, "q",
                        fallback_url=OS)
    assert [r["url"] for r in out] == ["https://only.example/"]


async def test_exactly_min_results_is_not_thin():
    assert S.FALLBACK_MIN_RESULTS == 3
    http = Http(searx=sx(3), ddg=[os_hit("https://x.example/")])
    out = await S.searx(http, SEARX, "q", fallback_url=OS)
    assert len(out) == 3 and http.os_calls() == []


async def test_github_pinned_never_falls_back_even_on_outage():
    http = Http(searx_exc=Retryforever("down"), ddg=[os_hit("https://x.example/")])
    with pytest.raises(Retryforever):
        await S.searx(http, SEARX, "q", engines="github", fallback_url=OS)
    http = Http(searx=[], ddg=[os_hit("https://x.example/")])
    assert await S.searx(http, SEARX, "q", engines="github", fallback_url=OS) == []
    assert http.os_calls() == []


async def test_filters_ads_bing_aclk_non_http_blocked_domains():
    bad = [os_hit("https://ad.example/", type="ad"),
           os_hit("https://www.bing.com/aclk?x=1"),
           os_hit("javascript:alert(1)"), os_hit("ftp://f.example/x"), os_hit("file:///etc/passwd"),
           os_hit(""), {"title": "no url"}, "junk", None]
    blocked = next(iter(getattr(S, "BLOCKED_DOMAINS", ()) or ()), None)
    if blocked:
        bad.append(os_hit(f"https://{blocked}/p"))
    good = [os_hit("https://ok1.example/"), os_hit("https://ok2.example/"),
            os_hit("http://ok3.example/")]
    out = await S.openserp(Http(ddg=bad + good), OS, "q", 10)
    assert [r["url"] for r in out] == ["https://ok1.example/", "https://ok2.example/",
                                       "http://ok3.example/"]


async def test_ddg_enough_skips_bing_and_thin_ddg_uses_bing():
    http = Http(ddg=[os_hit(f"https://d{i}.example/") for i in range(3)], bing=[os_hit("https://b.example/")])
    await S.openserp(http, OS, "q")
    assert [c.split("/")[-2] for c in http.os_calls()] == ["duckduckgo"]
    http = Http(ddg=[os_hit("https://d.example/")], bing=[os_hit("https://b.example/")])
    out = await S.openserp(http, OS, "q")
    assert [c.split("/")[-2] for c in http.os_calls()] == ["duckduckgo", "bing"] and len(out) == 2


@pytest.mark.parametrize("bad", [RuntimeError("boom"), TimeoutError(), ValueError("x")])
async def test_openserp_errors_never_raise_and_malformed_ok(bad):
    assert await S.openserp(Http(ddg=bad, bing=bad), OS, "q") == []
    S._openserp_down_until = 0.0
    for body in ({"not": "list"}, "str", 5, [[], 1, None]):
        S._openserp_down_until = 0.0
        assert await S.openserp(Http(ddg=body, bing=body), OS, "q") == []


async def test_both_fail_cooloff_five_minutes_then_resumes(monkeypatch):
    assert S.OPENSERP_COOLOFF_S == 300
    now = [1000.0]
    monkeypatch.setattr(S.time, "monotonic", lambda: now[0])
    http = Http(ddg=RuntimeError("x"), bing=RuntimeError("y"))
    await S.openserp(http, OS, "q")
    n = len(http.os_calls())
    await S.openserp(http, OS, "q")
    assert len(http.os_calls()) == n  # cooling off: no calls
    now[0] += 299
    await S.openserp(http, OS, "q")
    assert len(http.os_calls()) == n
    now[0] += 2
    await S.openserp(http, OS, "q")
    assert len(http.os_calls()) == n + 2


async def test_unset_url_never_called_via_research(research):
    http = Http(searx=[], ddg=[os_hit("https://x.example/")])
    await research(http, cfg=replace(research.cfg, openserp_url=""))
    assert http.os_calls() == []
    http = Http(searx_exc=Retryforever("down"), ddg=[os_hit("https://x.example/")])
    with pytest.raises(Retryforever):
        await research(http, cfg=replace(research.cfg, openserp_url=""))
    assert http.os_calls() == []


async def test_search_many_sequential_fallback_only_for_failed_queries():
    class H(Http):
        async def get(self, url, params=None, timeout=None, **kw):
            if url.startswith(SEARX) and params and params.get("q") == "bad":
                self.calls.append(url)
                raise Retryforever("down")
            return await super().get(url, params, timeout)
    http = H(searx=sx(4), ddg=[os_hit(f"https://f{i}.example/") for i in range(3)])
    out = await S.search_many(http, SEARX, ["good", "bad"], fallback_url=OS)
    assert out and len(http.os_calls()) == 1


def test_settings_default_empty_and_env_read():
    assert Settings.load(env={}).openserp_url == ""
    assert replace(Settings.load(env={"OPENSERP_URL": "http://o:7000"})).openserp_url == "http://o:7000"


# ---- compose
def _compose_env(env_extra: dict | None):
    import os
    env = {k: v for k, v in os.environ.items() if k != "OPENSERP_URL"}
    env.update(env_extra or {})
    out = subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=ROOT, env=env,
                         capture_output=True, text=True)
    if out.returncode:
        pytest.skip("docker compose config unavailable")
    import json
    return json.loads(out.stdout)


def test_compose_openserp_url_default_and_empty_disables():
    cfg = _compose_env(None)
    assert cfg["services"]["app"]["environment"]["OPENSERP_URL"] == "http://openserp:7000"
    cfg = _compose_env({"OPENSERP_URL": ""})
    assert cfg["services"]["app"]["environment"]["OPENSERP_URL"] == ""


def test_compose_openserp_service_hardening():
    svc = _compose_env(None)["services"]["openserp"]
    assert "ports" not in svc
    assert re.search(r"@sha256:[0-9a-f]{64}$", svc["image"])
    assert svc["restart"] == "always" and svc["pids_limit"] == 256
    assert svc["mem_limit"] in (536870912, "536870912", "512m")
    assert "no-new-privileges:true" in svc["security_opt"]
