"""T419a: OpenRouter account-wide limits, and the local: last resort."""

import asyncio
from dataclasses import replace

import pytest

import pipeline.llm as llm_mod
from tests.conftest import FakeResponse
from pipeline.errors import QuotaExhausted, RateLimited, Retryforever, Terminal
from pipeline.llm import LLMClient

NOW = 1_800_000_000.0
LOCAL_URL = "http://127.0.0.1:8099/v1/chat/completions"
OK = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}


def per_day_body(reset_ms: int) -> dict:
    return {"error": {
        "message": "Rate limit exceeded: free-models-per-day-high-balance. ",
        "code": 429,
        "metadata": {"headers": {
            "X-RateLimit-Limit": "1000", "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": str(reset_ms),
        }},
    }}


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    now = {"t": NOW}
    monkeypatch.setattr(llm_mod.time, "time", lambda: now["t"])
    return now


def make(openrouter_settings, *models, **kw):
    return replace(
        openrouter_settings, openrouter_models_cheap=tuple(models),
        fallback_to_local=False, local_text_url=LOCAL_URL,
        local_vision_url="http://127.0.0.1:8098/v1/chat/completions", **kw,
    )


def hosted(fake_http):
    return [c for c in fake_http.calls if "openrouter" in c.url]


async def test_per_day_quota_blocks_all_calls_and_defers_until_reset(
    openrouter_settings, fake_http
):
    s = make(openrouter_settings, "a:free", "b:free")
    fake_http.respond(429, per_day_body(int((NOW + 7200) * 1000)))
    client = LLMClient(s, fake_http)

    with pytest.raises(QuotaExhausted) as first:
        await client.cheap("s", "u")
    assert [c.json["model"] for c in fake_http.calls] == ["a:free"]  # no rotation
    assert first.value.retry_after_s == 7200

    with pytest.raises(QuotaExhausted) as second:  # any later call/role/item
        await client.good("s", "u")
    assert len(fake_http.calls) == 1  # zero HTTP while blocked
    assert second.value.retry_after_s == 7200


async def test_block_expires_after_reset(openrouter_settings, fake_http, clock):
    s = make(openrouter_settings, "a:free")
    fake_http.respond(429, per_day_body(int((NOW + 3600) * 1000)))
    client = LLMClient(s, fake_http)
    with pytest.raises(QuotaExhausted):
        await client.cheap("s", "u")

    clock["t"] = NOW + 3601
    fake_http.respond(200, OK)
    assert await client.cheap("s", "u") == "ok"
    assert len(fake_http.calls) == 2


@pytest.mark.parametrize("reset_s, expected", [
    (5, 60),                       # clamp up
    (10 * 24 * 3600, 24 * 3600),   # clamp down
])
async def test_retry_after_is_clamped(
    openrouter_settings, fake_http, reset_s, expected
):
    s = make(openrouter_settings, "a:free")
    fake_http.respond(429, per_day_body(int((NOW + reset_s) * 1000)))
    with pytest.raises(QuotaExhausted) as exc:
        await LLMClient(s, fake_http).cheap("s", "u")
    assert exc.value.retry_after_s == expected


async def test_unparseable_reset_defaults_to_an_hour(openrouter_settings, fake_http):
    s = make(openrouter_settings, "a:free")
    fake_http.respond(429, {"error": {"message": "free-models-per-day"}})
    with pytest.raises(QuotaExhausted) as exc:
        await LLMClient(s, fake_http).cheap("s", "u")
    assert exc.value.retry_after_s == llm_mod.QUOTA_RETRY_DEFAULT_S


async def test_remaining_zero_with_far_reset_is_the_daily_quota(
    openrouter_settings, fake_http
):
    s = make(openrouter_settings, "a:free", "b:free")
    body = per_day_body(int((NOW + 5000) * 1000))
    body["error"]["message"] = "Rate limit exceeded"  # no "per-day" wording
    fake_http.respond(429, body)
    with pytest.raises(QuotaExhausted):
        await LLMClient(s, fake_http).cheap("s", "u")
    assert len(fake_http.calls) == 1


async def test_per_minute_429_rotates_and_honours_retry_after(
    openrouter_settings, fake_http
):
    s = make(openrouter_settings, "a:free", "b:free")
    body = {"error": {"message": "free-models-per-min", "metadata": {
        "headers": {"Retry-After": "90", "X-RateLimit-Remaining": "0"}}}}
    fake_http.respond(429, body)
    client = LLMClient(s, fake_http)
    with pytest.raises(RateLimited) as exc:
        await client.cheap("s", "u")
    assert not isinstance(exc.value, QuotaExhausted)
    assert [c.json["model"] for c in fake_http.calls] == ["a:free", "b:free"]
    assert exc.value.retry_after_s == 90
    # not blocked: the next call goes out again
    with pytest.raises(RateLimited):
        await client.cheap("s", "u")
    assert len(fake_http.calls) == 4


async def test_402_blocks_like_the_quota(openrouter_settings, fake_http):
    s = make(openrouter_settings, "a:free", "b:free")
    fake_http.respond(402, {"error": {"message": "Insufficient credits"}})
    client = LLMClient(s, fake_http)
    with pytest.raises(QuotaExhausted) as exc:
        await client.cheap("s", "u")
    assert exc.value.retry_after_s == llm_mod.QUOTA_RETRY_DEFAULT_S
    with pytest.raises(QuotaExhausted):
        await client.cheap("s", "u")
    assert len(fake_http.calls) == 1


@pytest.mark.parametrize("status", [401, 403])
async def test_bad_key_is_terminal_not_a_silent_local_fallback(
    openrouter_settings, fake_http, status
):
    s = make(openrouter_settings, "a:free", "local:qwen")
    fake_http.respond(status, {"error": {"message": "invalid key"}})
    with pytest.raises(Terminal):
        await LLMClient(s, fake_http).cheap("s", "u")
    assert len(fake_http.calls) == 1


async def test_local_tail_serves_while_blocked(openrouter_settings, fake_http):
    s = make(openrouter_settings, "a:free", "b:free", "local:qwen")
    fake_http.respond_for("openrouter", per_day_body(int((NOW + 7200) * 1000)), 429)
    fake_http.respond_for("127.0.0.1", OK)
    client = LLMClient(s, fake_http)

    assert await client.cheap("s", "u") == "ok"
    assert len(hosted(fake_http)) == 1  # a:free only; b:free skipped
    assert await client.cheap("s", "u") == "ok"
    assert len(hosted(fake_http)) == 1  # blocked: zero further hosted calls
    last = fake_http.calls[-1]
    assert last.url == LOCAL_URL and last.json["model"] == "qwen"
    assert "Authorization" not in (last.headers or {})


async def test_local_slugs_route_by_role(openrouter_settings, fake_http):
    s = make(openrouter_settings, "local:qwen")
    s = replace(s, openrouter_models_vision=("local:smol",))
    fake_http.respond(200, OK)
    client = LLMClient(s, fake_http)
    await client.cheap("s", "u")
    await client.vision("s", "u", [])
    assert [c.url for c in fake_http.calls] == [
        LOCAL_URL, "http://127.0.0.1:8098/v1/chat/completions",
    ]


async def test_only_one_local_call_in_flight(openrouter_settings):
    s = make(openrouter_settings, "local:qwen")
    active = peak = 0

    class SlowHTTP:
        async def post(self, url, **kw):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.02)
            active -= 1
            return FakeResponse(200, OK)

    client = LLMClient(s, SlowHTTP())
    results = await asyncio.gather(client.cheap("s", "u"), client.cheap("s", "u"))
    assert results == ["ok", "ok"]
    assert peak == 1


async def test_local_deadline_starts_after_the_lock(
    openrouter_settings, monkeypatch
):
    """A call queued behind another must not burn its deadline while waiting."""
    monkeypatch.setattr(llm_mod, "CALL_DEADLINE_S", 0.05)
    s = make(openrouter_settings, "local:qwen")

    class SlowHTTP:
        async def post(self, url, **kw):
            await asyncio.sleep(0.03)
            return FakeResponse(200, OK)

    client = LLMClient(s, SlowHTTP())
    # 2 x 0.03s serialized = 0.06s > 0.05s deadline, but each call alone fits.
    assert await asyncio.gather(client.cheap("s", "u"), client.cheap("s", "u")) == [
        "ok", "ok"]


async def test_worker_defer_equals_time_to_reset_with_no_http(
    openrouter_settings, fake_http
):
    """No local tail + blocked: the Retryforever the worker defers on carries
    the time to reset, and costs no HTTP."""
    s = make(openrouter_settings, "a:free")
    fake_http.respond(429, per_day_body(int((NOW + 4000) * 1000)))
    client = LLMClient(s, fake_http)
    with pytest.raises(QuotaExhausted):
        await client.cheap("s", "u")
    calls = len(fake_http.calls)
    with pytest.raises(QuotaExhausted) as exc:
        await client.cheap("s", "u")
    assert len(fake_http.calls) == calls and exc.value.retry_after_s == 4000


async def test_failing_local_tail_while_blocked_defers_until_reset(
    openrouter_settings, fake_http
):
    s = make(openrouter_settings, "a:free", "local:qwen")
    fake_http.respond_for("openrouter", per_day_body(int((NOW + 4000) * 1000)), 429)
    fake_http.respond_for("127.0.0.1", {"error": "boom"}, 500)
    with pytest.raises(Retryforever) as exc:
        await LLMClient(s, fake_http).cheap("s", "u")
    assert exc.value.retry_after_s == 4000


async def test_failing_ollama_fallback_while_blocked_defers_until_reset(
    openrouter_settings, fake_http
):
    s = replace(make(openrouter_settings, "a:free"), fallback_to_local=True)
    fake_http.respond_for("openrouter", per_day_body(int((NOW + 4000) * 1000)), 429)
    fake_http.respond_for("api/chat", {"error": "down"}, 500)
    with pytest.raises(Retryforever) as exc:
        await LLMClient(s, fake_http).cheap("s", "u")
    assert exc.value.retry_after_s == 4000


async def test_local_slug_429_does_not_block_openrouter(
    openrouter_settings, fake_http
):
    s = make(openrouter_settings, "local:qwen", "a:free")
    fake_http.respond_for("127.0.0.1", per_day_body(int((NOW + 4000) * 1000)), 429)
    fake_http.respond_for("openrouter", OK)
    client = LLMClient(s, fake_http)
    assert await client.cheap("s", "u") == "ok"  # rotated on to a:free
    assert client._blocked_until == 0.0


@pytest.mark.parametrize("value", ["nan", "inf"])
async def test_nonfinite_reset_header_falls_back_to_default(
    openrouter_settings, fake_http, value
):
    s = make(openrouter_settings, "a:free")
    fake_http.respond(429, {"error": {"message": "free-models-per-day", "metadata": {
        "headers": {"Retry-After": value}}}})
    with pytest.raises(QuotaExhausted) as exc:
        await LLMClient(s, fake_http).cheap("s", "u")
    assert exc.value.retry_after_s == llm_mod.QUOTA_RETRY_DEFAULT_S
