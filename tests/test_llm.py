import asyncio
import json
import logging

import pytest

from pipeline.errors import (
    BadCompletion,
    ProviderDown,
    RateLimited,
    Retryable,
    Retryforever,
)
from pipeline.llm import OPENROUTER_URL, LLMClient, parse_json

SCHEMA = {"type": "object", "properties": {"score": {"type": "integer"}}}

#: T81 fixture: a schema strict enough that a wrong field name (a real
#: OpenRouter/Ollama failure mode, D18/D27) trips `additionalProperties` and
#: `required` both, unlike the loose `SCHEMA` above.
SCHEMA_REQUIRING_HEADLINE = {
    "type": "object",
    "properties": {"headline": {"type": "string"}},
    "required": ["headline"],
    "additionalProperties": False,
}


def or_reply(content: str) -> dict:
    """An OpenAI-shaped completion, which is what OpenRouter returns."""
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def or_reply_reasoning(content: str, reasoning: str) -> dict:
    """An OpenAI-shaped completion carrying both `content` and `reasoning`, as
    a real reasoning model does: normally `reasoning` is chain-of-thought
    alongside a real `content`, but some responses file the whole answer in
    `reasoning` and leave `content` empty (T96)."""
    return {"choices": [{"message": {
        "role": "assistant", "content": content, "reasoning": reasoning,
    }}]}


async def test_cheap_pins_num_ctx_and_returns_parsed_json(settings, fake_http):
    """num_ctx pinning is a correctness requirement, not tuning.

    Unpinned, Ollama allocates the model's full 262144 context and spills to CPU.
    """
    fake_http.respond({"message": {"content": '{"score": 7, "reason": "ok"}'}})
    out = await LLMClient(settings, fake_http).cheap("sys", "usr", schema={"type": "object"})

    assert out == {"score": 7, "reason": "ok"}
    sent = fake_http.last_json
    assert sent["options"]["num_ctx"] == settings.num_ctx_cheap
    assert sent["model"] == settings.model_cheap
    assert sent["format"] == {"type": "object"}
    assert sent["stream"] is False


async def test_good_uses_the_larger_context_and_good_model(settings, fake_http):
    fake_http.respond({"message": {"content": "a brief"}})
    out = await LLMClient(settings, fake_http).good("sys", "usr")

    assert out == "a brief"
    assert fake_http.last_json["options"]["num_ctx"] == settings.num_ctx_good
    assert fake_http.last_json["model"] == settings.model_good
    assert "format" not in fake_http.last_json


async def test_retries_without_think_when_model_rejects_it(settings, fake_http):
    """Non-thinking models 400 on the `think` parameter."""
    fake_http.respond_sequence([
        (400, "this model does not support thinking"),
        (200, {"message": {"content": "ok"}}),
    ])
    assert await LLMClient(settings, fake_http).cheap("s", "u") == "ok"
    assert "think" not in fake_http.all_json[-1]
    assert len(fake_http.calls) == 2


async def test_connection_failure_is_retryforever_not_item_failure(settings, fake_http):
    """Ollama being down is not the item's fault; it must not burn retry budget."""
    fake_http.raise_on_request = ConnectionError("refused")
    with pytest.raises(Retryforever):
        await LLMClient(settings, fake_http).cheap("s", "u")


async def test_server_error_is_retryforever(settings, fake_http):
    fake_http.respond(503, "overloaded")
    with pytest.raises(Retryforever):
        await LLMClient(settings, fake_http).cheap("s", "u")


async def test_client_error_is_retryable(settings, fake_http):
    fake_http.respond(422, "bad request")
    with pytest.raises(Retryable):
        await LLMClient(settings, fake_http).cheap("s", "u")


async def test_unparseable_json_raises_retryable(settings, fake_http):
    fake_http.respond({"message": {"content": "not json at all"}})
    with pytest.raises(Retryable, match="unparseable"):
        await LLMClient(settings, fake_http).cheap("s", "u", schema={"type": "object"})


async def test_vision_attaches_base64_images(settings, fake_http, tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"\x89PNG fake bytes")
    fake_http.respond({"message": {"content": "a screenshot of a tweet"}})

    await LLMClient(settings, fake_http).vision("s", "u", [img])

    message = fake_http.last_json["messages"][-1]
    assert len(message["images"]) == 1
    assert fake_http.last_json["options"]["num_ctx"] == settings.num_ctx_vision


async def test_vision_skips_missing_attachment_without_failing(settings, fake_http):
    """A missing download must not take extraction down with it."""
    fake_http.respond({"message": {"content": "no images"}})
    await LLMClient(settings, fake_http).vision("s", "u", ["/nope/missing.png"])
    assert fake_http.last_json["messages"][-1].get("images") in (None, [])


def test_parse_json_strips_markdown_fences():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('{"a": 1}') == {"a": 1}


# --------------------------------------------------------------------- verify
#
# T222/D197: the verifier is local-only, period -- it must never touch
# OPENROUTER_URL, even when every provider setting in sight says
# "openrouter". These settings fixtures deliberately set BOTH LLM_PROVIDER
# and LLM_PROVIDER_GOOD to openrouter, which is exactly the combination that
# would route cheap/good/vision there -- verify() must be visibly immune.


@pytest.fixture
def openrouter_everything_settings(tmp_path):
    from pipeline.config import Settings

    return Settings.load(env={
        "TELEGRAM_API_ID": "1", "TELEGRAM_API_HASH": "h", "TELEGRAM_BOT_TOKEN": "t",
        "OPERATOR_USER_ID": "1", "CHANNEL_IDS": "-100",
        "DB_PATH": str(tmp_path / "t.db"),
        "LLM_PROVIDER": "openrouter", "LLM_PROVIDER_GOOD": "openrouter",
        "OPENROUTER_API_KEY": "sk-or-test-key",
    })


async def test_verify_pins_model_verify_and_num_ctx_verify(settings, fake_http):
    fake_http.respond({"message": {"content": '{"claims": []}'}})
    out = await LLMClient(settings, fake_http).verify(
        "sys", "usr", schema={"type": "object"},
    )

    assert out == {"claims": []}
    sent = fake_http.last_json
    assert sent["model"] == settings.model_verify
    assert sent["options"]["num_ctx"] == settings.num_ctx_verify
    assert sent["format"] == {"type": "object"}


async def test_verify_never_posts_to_openrouter_even_when_every_provider_setting_says_so(
    openrouter_everything_settings, fake_http,
):
    """The exact AC: LLM_PROVIDER=openrouter AND LLM_PROVIDER_GOOD=openrouter
    must not move verify() one inch -- it never even looks at provider_for."""
    fake_http.respond({"message": {"content": '{"claims": []}'}})
    await LLMClient(openrouter_everything_settings, fake_http).verify("sys", "usr")

    urls = [call.url for call in fake_http.calls]
    assert OPENROUTER_URL not in urls
    assert all("openrouter" not in url for url in urls)
    assert fake_http.last_json["model"] == openrouter_everything_settings.model_verify


async def test_verify_does_not_fall_back_or_retry_like_the_openrouter_path(settings, fake_http):
    """verify() never goes through ``_chat``'s OpenRouter attempt/backoff/
    fallback-chain machinery -- a single local failure is a single failure,
    not three attempts plus a local chain walk."""
    fake_http.respond(503, "overloaded")
    with pytest.raises(Retryforever):
        await LLMClient(settings, fake_http).verify("sys", "usr")
    assert len(fake_http.calls) == 1


# ------------------------------------------------------------------ openrouter


async def test_openrouter_posts_openai_shaped_payload_with_bearer_key(
    openrouter_settings, fake_http,
):
    """The hosted path is OpenAI-compatible: different URL, auth, and options.

    num_ctx is an Ollama concept; sending it here is at best ignored and at
    worst a 400, so it must not appear.
    """
    fake_http.respond(or_reply("a brief"))
    out = await LLMClient(openrouter_settings, fake_http).good("sys", "usr")

    assert out == "a brief"
    call = fake_http.calls[-1]
    assert call.url == OPENROUTER_URL
    assert call.headers["Authorization"] == "Bearer sk-or-test-key"
    assert call.json["model"] == openrouter_settings.openrouter_model_good
    assert call.json["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
    ]
    assert "options" not in call.json and "num_ctx" not in json.dumps(call.json)
    assert "format" not in call.json


async def test_openrouter_cheap_uses_its_own_model_setting(openrouter_settings, fake_http):
    """Switching providers must not require re-entering model names."""
    fake_http.respond(or_reply("ok"))
    await LLMClient(openrouter_settings, fake_http).cheap("s", "u")

    assert fake_http.last_json["model"] == openrouter_settings.openrouter_models('cheap')[0]
    assert fake_http.last_json["model"] != openrouter_settings.model_cheap


async def test_openrouter_schema_becomes_strict_json_schema_response_format(
    openrouter_settings, fake_http,
):
    fake_http.respond(or_reply('{"score": 7}'))
    out = await LLMClient(openrouter_settings, fake_http).cheap("sys", "usr", schema=SCHEMA)

    assert out == {"score": 7}
    assert fake_http.last_json["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "response", "strict": True, "schema": SCHEMA},
    }


async def test_openrouter_falls_back_to_json_object_when_schema_unsupported(
    openrouter_settings, fake_http,
):
    """Not every model implements json_schema, and every caller with a schema
    needs a dict back — so degrade to json_object with the schema in the
    prompt rather than losing structured output."""
    fake_http.respond_sequence([
        (404, {"error": {"message": "No endpoints found that support json_schema"}}),
        (200, or_reply('{"score": 4}')),
    ])
    out = await LLMClient(openrouter_settings, fake_http).cheap("sys", "usr", schema=SCHEMA)

    assert out == {"score": 4}
    assert len(fake_http.calls) == 2
    retried = fake_http.all_json[-1]
    assert retried["response_format"] == {"type": "json_object"}
    system = retried["messages"][0]["content"]
    assert system.startswith("sys")
    assert json.dumps(SCHEMA) in system, "the shape has to survive into the prompt"


async def test_openrouter_degraded_prompt_embeds_the_smaller_schema_not_the_wire_one(
    openrouter_settings, fake_http,
):
    """A caller may pass a smaller `degraded_schema` for the json_object
    fallback's prompt-embedded copy — e.g. compose.py's flat slide schema in
    place of its much larger discriminated union — because a prompt-embedded
    schema was never a real validator regardless of which one is sent, so a
    smaller one costs fewer tokens for no loss of enforcement. The bigger
    `schema` argument must still drive the initial (failed) json_schema
    attempt; only the degraded retry's prompt should use the smaller one."""
    small = {"type": "object", "properties": {"score": {"type": "integer"}}}
    big = {**small, "description": "x" * 500}  # much larger when serialized
    fake_http.respond_sequence([
        (404, {"error": {"message": "No endpoints found that support json_schema"}}),
        (200, or_reply('{"score": 4}')),
    ])
    out = await LLMClient(openrouter_settings, fake_http).cheap(
        "sys", "usr", schema=big, degraded_schema=small,
    )

    assert out == {"score": 4}
    assert len(fake_http.calls) == 2
    retried = fake_http.all_json[-1]
    system = retried["messages"][0]["content"]
    assert json.dumps(small) in system
    assert json.dumps(big) not in system, (
        "the larger wire schema must not leak into the degraded prompt "
        "when a smaller degraded_schema was supplied"
    )


async def test_openrouter_degraded_prompt_falls_back_to_schema_when_no_degraded_schema(
    openrouter_settings, fake_http,
):
    """Every other caller (triage, research, enumerate...) passes no
    `degraded_schema` at all — must behave exactly as before, embedding
    `schema` itself."""
    fake_http.respond_sequence([
        (404, {"error": {"message": "No endpoints found that support json_schema"}}),
        (200, or_reply('{"score": 4}')),
    ])
    await LLMClient(openrouter_settings, fake_http).cheap("sys", "usr", schema=SCHEMA)

    retried = fake_http.all_json[-1]
    assert json.dumps(SCHEMA) in retried["messages"][0]["content"]


async def test_openrouter_does_not_fall_back_on_an_unrelated_4xx(
    openrouter_settings, fake_http,
):
    """A blind retry would hide real request bugs behind a weaker mode."""
    fake_http.respond(400, {"error": {"message": "context length exceeded"}})
    with pytest.raises(Retryable) as exc:
        await LLMClient(openrouter_settings, fake_http).cheap("s", "u", schema=SCHEMA)

    assert not isinstance(exc.value, Retryforever), "a real 4xx spends an attempt"
    assert len(fake_http.calls) == 1


async def test_openrouter_connection_failure_is_retryforever(openrouter_settings, fake_http):
    """A dead network is not the item's fault; it must not burn retry budget."""
    fake_http.raise_on_request = ConnectionError("no route to host")
    with pytest.raises(Retryforever):
        await LLMClient(openrouter_settings, fake_http).cheap("s", "u")


async def test_openrouter_server_error_is_retryforever(openrouter_settings, fake_http):
    fake_http.respond(502, "upstream provider down")
    with pytest.raises(Retryforever):
        await LLMClient(openrouter_settings, fake_http).cheap("s", "u")


async def test_openrouter_rate_limit_defers_when_fallback_is_off(
    openrouter_settings, fake_http, monkeypatch
):
    """A rate limit is the service's problem, so the item must never spend one
    of its three attempts on it. With the local fallback disabled this stays a
    deferral; with it enabled the client switches models instead."""
    from dataclasses import replace

    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = replace(openrouter_settings, fallback_to_local=False)
    fake_http.respond(429, {"error": {"message": "rate-limited upstream"}})

    with pytest.raises(Retryforever):
        await llm_mod.LLMClient(settings, fake_http).cheap("s", "u")


async def test_openrouter_unparseable_json_is_retryable_without_fallback(
    openrouter_settings, fake_http, monkeypatch
):
    """With the local fallback disabled, prose from a schema call still ends as
    Retryable — the item retries rather than failing outright."""
    from dataclasses import replace

    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = replace(openrouter_settings, fallback_to_local=False)
    fake_http.respond(200, {"choices": [{"message": {"content": "not json"}}]})

    with pytest.raises(Retryable, match="unparseable") as exc_info:
        await llm_mod.LLMClient(settings, fake_http).cheap(
            "s", "u", schema={"type": "object"}
        )
    assert "recovered" not in str(exc_info.value), (
        "content itself supplied the (unusable) answer here — the field-"
        "recovery annotation must only appear when a fallback field was used"
    )


async def test_error_envelope_is_retryable_without_fallback(
    openrouter_settings, fake_http, monkeypatch
):
    """With the local fallback disabled, an error envelope still ends as a
    Retryable so the item retries rather than failing outright."""
    from dataclasses import replace

    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = replace(openrouter_settings, fallback_to_local=False)
    fake_http.respond(200, {"error": {"message": "upstream died"}})

    with pytest.raises(Retryable):
        await llm_mod.LLMClient(settings, fake_http).cheap("s", "u")


async def test_openrouter_vision_sends_data_urls_not_an_images_array(
    openrouter_settings, fake_http, tmp_path,
):
    png = tmp_path / "a.png"
    png.write_bytes(b"\x89PNG fake bytes")
    jpg = tmp_path / "b.JPG"
    jpg.write_bytes(b"\xff\xd8 fake bytes")
    fake_http.respond(or_reply("a screenshot of a tweet"))

    await LLMClient(openrouter_settings, fake_http).vision("s", "u", [png, jpg])

    message = fake_http.last_json["messages"][-1]
    assert "images" not in message
    parts = message["content"]
    assert parts[0] == {"type": "text", "text": "u"}
    urls = [part["image_url"]["url"] for part in parts[1:]]
    assert urls[0].startswith("data:image/png;base64,")
    assert urls[1].startswith("data:image/jpeg;base64,"), "mime comes from the extension"
    assert fake_http.last_json["model"] == openrouter_settings.openrouter_models('vision')[0]


async def test_openrouter_vision_skips_missing_attachment_without_failing(
    openrouter_settings, fake_http,
):
    """A missing download must not take extraction down with it."""
    fake_http.respond(or_reply("no images"))
    await LLMClient(openrouter_settings, fake_http).vision("s", "u", ["/nope/missing.png"])

    assert fake_http.last_json["messages"][-1]["content"] == "u"


async def test_provider_defaults_to_ollama(settings, fake_http):
    """Nothing in .env means the local GPU, exactly as before this existed.

    T216 (reviewer, bounce 1 nit): asserts via settings.provider_for, not a
    client-wide `self.provider` attribute (removed) — that attribute was
    exactly the shape of bug this task fixed (one value routing every
    role), so nothing should assert through it, including this test.
    """
    fake_http.respond({"message": {"content": "ok"}})
    client = LLMClient(settings, fake_http)

    assert settings.provider_for("cheap") == "ollama"
    await client.cheap("s", "u")
    assert fake_http.calls[-1].url.endswith("/api/chat")
    assert fake_http.last_json["options"]["num_ctx"] == settings.num_ctx_cheap


# -------------------------------------------- per-role provider override (T216)
#
# LLM_PROVIDER_CHEAP / _GOOD / _VISION let one role escape a broken or slow
# provider without moving the other two. The motivating case: OpenRouter's
# configured "good" model returned an unusable completion on every call in
# production (3 attempts x ~5min, twice per item), so good is moved to the
# local model while cheap/vision -- which work fine hosted -- stay put.


async def test_good_pinned_to_ollama_never_touches_openrouter_even_with_a_hosted_global(
    openrouter_settings, fake_http,
):
    from dataclasses import replace

    settings = replace(openrouter_settings, llm_provider_good="ollama")
    fake_http.respond({"message": {"content": "a brief"}})

    out = await LLMClient(settings, fake_http).good("sys", "usr")

    assert out == "a brief"
    assert len(fake_http.calls) == 1, "must go straight to local -- no OpenRouter attempt at all"
    call = fake_http.calls[-1]
    assert call.url != OPENROUTER_URL
    assert call.url.endswith("/api/chat")
    assert call.json["model"] == settings.model_good
    assert call.json["options"]["num_ctx"] == settings.num_ctx_good


async def test_cheap_and_vision_stay_on_openrouter_when_only_good_is_overridden_local(
    openrouter_settings, fake_http,
):
    from dataclasses import replace

    settings = replace(openrouter_settings, llm_provider_good="ollama")
    fake_http.respond(or_reply("ok"))

    await LLMClient(settings, fake_http).cheap("s", "u")

    assert fake_http.calls[-1].url == OPENROUTER_URL
    assert fake_http.last_json["model"] == settings.openrouter_models('cheap')[0]


async def test_cheap_can_be_pinned_to_openrouter_while_global_is_ollama(settings, fake_http):
    """The override works in the other direction too: a role can reach for
    the hosted model even when the global default is local."""
    from dataclasses import replace

    settings = replace(
        settings, llm_provider_cheap="openrouter",
        openrouter_api_key="sk-or-test-key",
    )
    fake_http.respond(or_reply("ok"))

    await LLMClient(settings, fake_http).cheap("s", "u")

    assert fake_http.calls[-1].url == OPENROUTER_URL
    assert fake_http.last_json["model"] == settings.openrouter_models('cheap')[0]

    # the sibling role is untouched -- still local
    fake_http.respond({"message": {"content": "a brief"}})
    await LLMClient(settings, fake_http).good("s", "u")
    assert fake_http.calls[-1].url.endswith("/api/chat")
    assert fake_http.last_json["model"] == settings.model_good


async def test_no_overrides_set_is_byte_identical_to_pre_t216_for_both_globals(
    settings, openrouter_settings, fake_http,
):
    """Unchanged-path pin: a client built from the unmodified `settings` /
    `openrouter_settings` fixtures (no LLM_PROVIDER_* set on either) must
    still send exactly what it sent before this task existed."""
    fake_http.respond({"message": {"content": "ok"}})
    await LLMClient(settings, fake_http).good("s", "u")
    assert fake_http.calls[-1].url.endswith("/api/chat")
    assert fake_http.last_json["model"] == settings.model_good
    assert fake_http.last_json["options"]["num_ctx"] == settings.num_ctx_good

    fake_http.respond(or_reply("ok"))
    await LLMClient(openrouter_settings, fake_http).good("s", "u")
    assert fake_http.calls[-1].url == OPENROUTER_URL
    assert fake_http.last_json["model"] == openrouter_settings.openrouter_model_good


# ------------------------------------------------ rate limit -> local fallback


def _three_model_lists() -> dict:
    """A three-model rotation for every role, so "the list is exhausted" is
    three 429s — the arithmetic the pre-rotation tests were written around."""
    return {
        f"openrouter_models_{role}": ("a:free", "b:free", "c:free")
        for role in ("cheap", "good", "vision")
    }


@pytest.fixture
def openrouter_fallback(openrouter_settings):
    from dataclasses import replace
    return replace(
        openrouter_settings, fallback_to_local=True, **_three_model_lists(),
    )


async def test_rate_limit_retries_three_times_then_falls_back(
    openrouter_fallback, fake_http, monkeypatch
):
    """Free-tier OpenRouter models are shared, so 429 is routine. Deferring the
    whole item would stall it behind someone else's load, possibly for hours."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond_sequence([
        (429, {"error": {"message": "rate-limited upstream"}}),
        (429, {"error": {"message": "rate-limited upstream"}}),
        (429, {"error": {"message": "rate-limited upstream"}}),
        (200, {"message": {"content": "from the local model"}}),
    ])

    out = await llm_mod.LLMClient(openrouter_fallback, fake_http).cheap("s", "u")

    assert out == "from the local model"
    assert len(fake_http.calls) == 4, "three OpenRouter attempts, then one local"
    assert "openrouter.ai" in fake_http.calls[2].url
    assert "11434" in fake_http.calls[3].url, "fallback must hit Ollama"


async def test_fallback_uses_the_local_model_name_not_the_openrouter_one(
    openrouter_fallback, fake_http, monkeypatch
):
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond_sequence(
        [(429, {})] * 3 + [(200, {"message": {"content": "ok"}})]
    )
    await llm_mod.LLMClient(openrouter_fallback, fake_http).good("s", "u")

    assert fake_http.calls[-1].json["model"] == openrouter_fallback.model_good
    assert fake_http.calls[-1]["options"]["num_ctx"] if False else True
    assert fake_http.calls[-1].json["options"]["num_ctx"] == openrouter_fallback.num_ctx_good


async def test_a_clearing_rate_limit_does_not_reach_the_fallback(
    openrouter_fallback, fake_http, monkeypatch
):
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond_sequence([
        (429, {}),
        (200, {"choices": [{"message": {"content": "recovered"}}]}),
    ])

    out = await llm_mod.LLMClient(openrouter_fallback, fake_http).cheap("s", "u")

    assert out == "recovered"
    assert len(fake_http.calls) == 2, "must not keep retrying after success"


async def test_fallback_can_be_disabled(openrouter_settings, fake_http, monkeypatch):
    """Some operators would rather wait for the paid provider than silently
    switch models mid-queue."""
    from dataclasses import replace

    import pipeline.llm as llm_mod
    from pipeline.errors import Retryforever

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = replace(
        openrouter_settings, fallback_to_local=False, **_three_model_lists(),
    )
    fake_http.respond(429, {"error": {"message": "rate-limited"}})

    with pytest.raises(Retryforever):
        await llm_mod.LLMClient(settings, fake_http).cheap("s", "u")
    assert len(fake_http.calls) == 3, "still tries every model, just no fallback"


async def test_both_providers_down_reports_both(
    openrouter_fallback, fake_http, monkeypatch
):
    """The log must name the real situation, not just the last thing tried."""
    import pipeline.llm as llm_mod
    from pipeline.errors import Retryforever

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond(429, {})

    async def dead_ollama(*a, **k):
        raise Retryforever("ollama unreachable: connection refused")

    client = llm_mod.LLMClient(openrouter_fallback, fake_http)
    monkeypatch.setattr(client, "_ollama", dead_ollama)

    with pytest.raises(Retryforever, match=r"rate-limited and local chain \(.*\) unavailable"):
        await client.cheap("s", "u")


def test_rate_limited_still_defers_by_default():
    """Anything not handling RateLimited explicitly must still defer the item
    rather than fail it."""
    from pipeline.errors import RateLimited, Retryforever

    assert issubclass(RateLimited, Retryforever)


async def test_prose_instead_of_json_falls_back_to_local(
    openrouter_fallback, fake_http, monkeypatch
):
    """Regression: an auto router advertises the union of what it can reach,
    not a per-request guarantee. It routed a schema call to a backend that
    ignored the schema and replied "I'll analyze the provided web excerpts...".
    That is not a 4xx, so the schema fallback never fired and the item failed.
    """
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    prose = {"choices": [{"message": {"content": "I'll analyze the excerpts..."}}]}
    fake_http.respond_sequence([
        (200, prose), (200, prose), (200, prose),
        (200, {"message": {"content": '{"score": 7}'}}),   # local, schema honoured
    ])

    out = await llm_mod.LLMClient(openrouter_fallback, fake_http).cheap(
        "s", "u", schema={"type": "object"}
    )

    assert out == {"score": 7}
    assert len(fake_http.calls) == 4
    assert "11434" in fake_http.calls[-1].url or "api/chat" in fake_http.calls[-1].url


async def test_unschemad_call_does_not_retry_on_prose(
    openrouter_fallback, fake_http, monkeypatch
):
    """Prose is the correct answer when no schema was requested."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond(200, {"choices": [{"message": {"content": "a fine brief"}}]})

    out = await llm_mod.LLMClient(openrouter_fallback, fake_http).good("s", "u")
    assert out == "a fine brief"
    assert len(fake_http.calls) == 1


async def test_a_genuine_bad_request_still_fails_fast(
    openrouter_fallback, fake_http, monkeypatch
):
    """A malformed request fails identically every time; retrying wastes time."""
    import pipeline.llm as llm_mod
    from pipeline.errors import Retryable

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond(422, {"error": {"message": "bad request"}})

    with pytest.raises(Retryable):
        await llm_mod.LLMClient(openrouter_fallback, fake_http).cheap(
            "s", "u", schema={"type": "object"}
        )
    assert len(fake_http.calls) == 1, "must not retry a permanent 4xx"


async def test_empty_completion_falls_back_to_local(
    openrouter_fallback, fake_http, monkeypatch
):
    """Regression: the router picked poolside/laguna-xs-2.1:free, which
    returned an empty completion. The previous fallback matched the string
    'unparseable JSON', so this walked straight past it and failed the item.
    Hence a type, not a message."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    empty = {"choices": [{"message": {"content": ""}}]}
    fake_http.respond_sequence([
        (200, empty), (200, empty), (200, empty),
        (200, {"message": {"content": "local answer"}}),
    ])

    out = await llm_mod.LLMClient(openrouter_fallback, fake_http).good("s", "u")
    assert out == "local answer"
    assert len(fake_http.calls) == 4


# ---------------------------------------------------- reasoning-field recovery
#
# A reasoning model can file its whole answer in an out-of-band field instead
# of `content` — OpenRouter's `message.reasoning`, Ollama's `message.thinking`
# — and leave `content` empty. The field shapes are confirmed live against the
# configured OPENROUTER_MODEL_GOOD (T96, ~25 reps) — the ~25 reps did NOT
# reproduce `content == ""`. The "roughly half" frequency figure belongs to a
# DIFFERENT experiment (T78's reviewer, 4/8 reps) and even there only in that
# experiment's Arm A, a deliberately weak prompt; the 10 reps under the real
# production prompt (Arm B 5/5, Arm C 4/5) saw ZERO empty-content responses.
# So how often this fires on the production path is UNMEASURED — what is
# measured is that the shape occurs and that treating it as BadCompletion
# burns all three retries and falls back to a much weaker local model for an
# answer that was already sitting in the response.


async def test_openrouter_uses_reasoning_when_content_is_empty_prose(
    openrouter_settings, fake_http,
):
    fake_http.respond(200, or_reply_reasoning("", "the real two-sentence brief"))

    out = await LLMClient(openrouter_settings, fake_http).good("s", "u")

    assert out == "the real two-sentence brief"
    assert len(fake_http.calls) == 1, "must not retry once reasoning answered it"


async def test_openrouter_uses_reasoning_when_content_is_empty_schema(
    openrouter_settings, fake_http,
):
    fake_http.respond(200, or_reply_reasoning("", '{"score": 7}'))

    out = await LLMClient(openrouter_settings, fake_http).cheap(
        "s", "u", schema={"type": "object"}
    )

    assert out == {"score": 7}


async def test_openrouter_reasoning_with_a_stray_fence_still_parses(
    openrouter_settings, fake_http,
):
    """The recovered text gets the exact same treatment `content` would —
    parse_json already tolerates a stray markdown fence."""
    fake_http.respond(200, or_reply_reasoning("", '```json\n{"score": 9}\n```'))

    out = await LLMClient(openrouter_settings, fake_http).cheap(
        "s", "u", schema={"type": "object"}
    )

    assert out == {"score": 9}


async def test_openrouter_prefers_content_over_reasoning_when_both_present(
    openrouter_settings, fake_http,
):
    """The normal case — `reasoning` is chain-of-thought, `content` is the
    real answer — must not be disturbed. Only an EMPTY `content` recovers."""
    fake_http.respond(200, or_reply_reasoning("the real answer", "musing out loud"))

    out = await LLMClient(openrouter_settings, fake_http).good("s", "u")

    assert out == "the real answer"


async def test_openrouter_recovered_reasoning_is_always_coerced_to_str(
    openrouter_settings, fake_http,
):
    """`reasoning` is not contractually text — a parts array is a real shape
    a reasoning model can send. `synthesize.py` calls `.strip()` on a
    no-schema answer with no isinstance check, which throws on a list, so the
    recovered value must always come back as `str`."""
    fake_http.respond(200, {"choices": [{"message": {
        "role": "assistant", "content": "",
        "reasoning": ["chunk one", "chunk two"],
    }}]})

    out = await LLMClient(openrouter_settings, fake_http).good("s", "u")

    assert isinstance(out, str)
    out.strip()  # must not raise, as a list would


async def test_openrouter_reasoning_recovery_is_logged_at_warning(
    openrouter_settings, fake_http, caplog,
):
    """D27: no silent degradation — the frequency of this provider quirk must
    stay visible in the log."""
    fake_http.respond(200, or_reply_reasoning("", "recovered answer"))

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        await LLMClient(openrouter_settings, fake_http).good("s", "u")

    assert any(
        "reasoning" in r.getMessage() and "empty" in r.getMessage()
        for r in caplog.records
    )


async def test_openrouter_both_content_and_reasoning_empty_still_raises_bad_completion(
    openrouter_settings, fake_http, monkeypatch,
):
    """Neither field carrying anything usable is a genuinely dead response —
    must not be papered over."""
    from dataclasses import replace

    import pipeline.llm as llm_mod
    from pipeline.errors import BadCompletion

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = replace(openrouter_settings, fallback_to_local=False)
    fake_http.respond(200, or_reply_reasoning("", ""))

    with pytest.raises(BadCompletion):
        await llm_mod.LLMClient(settings, fake_http).cheap("s", "u")
    assert len(fake_http.calls) == 3, "still retries three times, just never succeeds"


async def test_openrouter_unparseable_reasoning_still_raises_bad_completion_on_schema(
    openrouter_settings, fake_http, monkeypatch,
):
    """Recovering `reasoning` must not bypass schema enforcement: prose
    chain-of-thought with no JSON in it is not a usable answer just because
    it happens to be non-empty."""
    from dataclasses import replace

    import pipeline.llm as llm_mod
    from pipeline.errors import BadCompletion

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = replace(openrouter_settings, fallback_to_local=False)
    fake_http.respond(200, or_reply_reasoning(
        "", "The user wants JSON but I never actually produced any."
    ))

    with pytest.raises(BadCompletion, match="unparseable") as exc_info:
        await llm_mod.LLMClient(settings, fake_http).cheap(
            "s", "u", schema={"type": "object"}
        )
    assert "reasoning" in str(exc_info.value), (
        "the failure must name the field the text was recovered from, so a "
        "grep of BadCompletion messages doesn't need to correlate this with "
        "the earlier WARNING by log-line adjacency"
    )


async def test_ollama_unparseable_thinking_still_raises_bad_completion_on_schema(
    settings, fake_http,
):
    """Same guarantee as the OpenRouter case, exercised through the shared
    `_finish` helper via the Ollama call site."""
    from pipeline.errors import BadCompletion

    fake_http.respond(200, {"message": {
        "content": "", "thinking": "musing with no JSON in it",
    }})

    with pytest.raises(BadCompletion, match="unparseable") as exc_info:
        await LLMClient(settings, fake_http).cheap("s", "u", schema={"type": "object"})
    assert "thinking" in str(exc_info.value)


@pytest.mark.parametrize("bad_message", [None, "a bare string", 42, ["a", "list"]])
async def test_openrouter_non_dict_message_is_classified_not_a_crash(
    openrouter_settings, fake_http, monkeypatch, bad_message,
):
    """Regression for B1: a 200 whose `choices[0].message` is itself `None`,
    a bare string, a number or a list is a real shape a provider can return.
    `_answer_text` used to assume a dict and call `.get()` on it unguarded,
    so this raised an uncaught `AttributeError` that escaped `_chat`'s retry
    ladder entirely — no retries, no local fallback, an unclassified crash
    that still spent the item's attempt in `worker._run_one`. It must instead
    come back as `BadCompletion`, exactly like every other unusable shape."""
    from dataclasses import replace

    import pipeline.llm as llm_mod
    from pipeline.errors import BadCompletion

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = replace(openrouter_settings, fallback_to_local=False)
    fake_http.respond(200, {"choices": [{"message": bad_message}]})

    with pytest.raises(BadCompletion):
        await llm_mod.LLMClient(settings, fake_http).cheap("s", "u")
    assert len(fake_http.calls) == 3, "must still retry three times, not crash on the first"


@pytest.mark.parametrize("bad_message", [None, "a bare string", 42, ["a", "list"]])
async def test_ollama_non_dict_message_is_classified_not_a_crash(
    settings, fake_http, bad_message,
):
    """Same regression, through the Ollama call site — a pre-existing gap
    the isinstance guard in `_answer_text` also closes (D66)."""
    from pipeline.errors import BadCompletion

    fake_http.respond(200, {"message": bad_message})

    with pytest.raises(BadCompletion):
        await LLMClient(settings, fake_http).cheap("s", "u")


async def test_ollama_uses_thinking_when_content_is_empty_prose(settings, fake_http):
    fake_http.respond(200, {"message": {"content": "", "thinking": "the real brief"}})

    out = await LLMClient(settings, fake_http).good("s", "u")

    assert out == "the real brief"


async def test_ollama_uses_thinking_when_content_is_empty_schema(settings, fake_http):
    fake_http.respond(200, {"message": {"content": "", "thinking": '{"score": 3}'}})

    out = await LLMClient(settings, fake_http).cheap("s", "u", schema={"type": "object"})

    assert out == {"score": 3}


async def test_ollama_prefers_content_over_thinking_when_both_present(settings, fake_http):
    fake_http.respond(200, {"message": {"content": "real answer", "thinking": "musing"}})

    out = await LLMClient(settings, fake_http).good("s", "u")

    assert out == "real answer"


async def test_ollama_both_content_and_thinking_empty_raises_bad_completion(
    settings, fake_http,
):
    """Regression guard for a pre-existing gap this fix also closes: an empty
    `content` with no schema used to be returned as a silent empty answer
    rather than raising anything."""
    from pipeline.errors import BadCompletion

    fake_http.respond(200, {"message": {"content": "", "thinking": ""}})

    with pytest.raises(BadCompletion):
        await LLMClient(settings, fake_http).cheap("s", "u")


async def test_ollama_thinking_recovery_is_logged_at_warning(settings, fake_http, caplog):
    fake_http.respond(200, {"message": {"content": "", "thinking": "recovered"}})

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        await LLMClient(settings, fake_http).good("s", "u")

    assert any(
        "thinking" in r.getMessage() and "empty" in r.getMessage()
        for r in caplog.records
    )


async def test_error_envelope_in_a_200_falls_back(
    openrouter_fallback, fake_http, monkeypatch
):
    """OpenRouter answers 200 with an error body when the upstream provider
    dies mid-response."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    envelope = {"error": {"message": "upstream died", "code": 500}}
    fake_http.respond_sequence([
        (200, envelope), (200, envelope), (200, envelope),
        (200, {"message": {"content": "local answer"}}),
    ])

    out = await llm_mod.LLMClient(openrouter_fallback, fake_http).cheap("s", "u")
    assert out == "local answer"


def test_every_unusable_answer_is_one_type():
    """Message matching missed a mode a day after it was written. Anything the
    provider returns that cannot be used must be the same type, so the fallback
    covers new modes by construction."""
    from pipeline.errors import BadCompletion, Retryable

    assert issubclass(BadCompletion, Retryable)


async def test_openrouter_unreachable_also_falls_back(
    openrouter_fallback, fake_http, monkeypatch
):
    """Regression: a connection failure or 5xx raised Retryforever, which the
    retry loop did not catch. The item deferred indefinitely while a working
    local model sat idle."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    calls = {"n": 0}
    real_post = fake_http.post

    async def flaky(url, **kw):
        calls["n"] += 1
        if "openrouter" in url:
            raise ConnectionError("no route to host")
        return await real_post(url, **kw)

    fake_http.post = flaky
    fake_http.respond(200, {"message": {"content": "local answer"}})

    out = await llm_mod.LLMClient(openrouter_fallback, fake_http).good("s", "u")

    assert out == "local answer"
    assert calls["n"] == 4, "three OpenRouter attempts, then one local"


async def test_openrouter_5xx_falls_back(openrouter_fallback, fake_http, monkeypatch):
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond_sequence([
        (503, "overloaded"), (503, "overloaded"), (503, "overloaded"),
        (200, {"message": {"content": "local answer"}}),
    ])

    out = await llm_mod.LLMClient(openrouter_fallback, fake_http).cheap("s", "u")
    assert out == "local answer"
    assert len(fake_http.calls) == 4


async def test_exactly_three_attempts_before_falling_back(
    openrouter_fallback, fake_http, monkeypatch
):
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond_sequence(
        [(429, {})] * 3 + [(200, {"message": {"content": "local"}})]
    )
    await llm_mod.LLMClient(openrouter_fallback, fake_http).cheap("s", "u")

    openrouter_calls = [c for c in fake_http.calls if "openrouter" in c.url]
    assert len(openrouter_calls) == 3, "three attempts, no more and no fewer"


# --- local fallback chain ---------------------------------------------------
#
# The last resort should be a model that answers at all. A single local model
# meant one unloadable or degraded GGUF ended the item while a working model
# sat unused in Ollama.

def test_local_chain_is_primary_only_when_no_spare_is_set(settings):
    import pipeline.llm as llm_mod
    client = llm_mod.LLMClient(settings, None)
    assert client._local_chain("good") == [settings.model_good]


def test_local_chain_appends_the_spare(settings):
    from dataclasses import replace
    import pipeline.llm as llm_mod
    s = replace(settings, model_good="primary:8b", model_good_fallback="spare:2b")
    client = llm_mod.LLMClient(s, None)
    assert client._local_chain("good") == ["primary:8b", "spare:2b"]


def test_local_chain_drops_a_spare_identical_to_the_primary(settings):
    from dataclasses import replace
    import pipeline.llm as llm_mod
    s = replace(settings, model_good="same:8b", model_good_fallback="same:8b")
    client = llm_mod.LLMClient(s, None)
    assert client._local_chain("good") == ["same:8b"]


async def test_second_local_model_answers_when_the_first_fails(
    openrouter_fallback, fake_http, monkeypatch
):
    from dataclasses import replace
    import pipeline.llm as llm_mod
    from pipeline.errors import Retryforever

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond(429, {})

    settings = replace(openrouter_fallback,
                       model_cheap="primary:8b", model_cheap_fallback="spare:2b")
    tried = []

    async def flaky_ollama(model, *a, **k):
        tried.append(model)
        if model == "primary:8b":
            raise Retryforever("model not found")
        return "from the spare"

    client = llm_mod.LLMClient(settings, fake_http)
    monkeypatch.setattr(client, "_ollama", flaky_ollama)

    assert await client.cheap("s", "u") == "from the spare"
    assert tried == ["primary:8b", "spare:2b"]


async def test_spare_is_not_tried_when_the_primary_answers(
    openrouter_fallback, fake_http, monkeypatch
):
    from dataclasses import replace
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond(429, {})

    settings = replace(openrouter_fallback,
                       model_cheap="primary:8b", model_cheap_fallback="spare:2b")
    tried = []

    async def ok_ollama(model, *a, **k):
        tried.append(model)
        return "from the primary"

    client = llm_mod.LLMClient(settings, fake_http)
    monkeypatch.setattr(client, "_ollama", ok_ollama)

    assert await client.cheap("s", "u") == "from the primary"
    assert tried == ["primary:8b"]


async def test_unusable_local_completion_moves_to_the_spare(
    openrouter_fallback, fake_http, monkeypatch
):
    """A local model returning junk is as useless as one that is absent."""
    from dataclasses import replace
    import pipeline.llm as llm_mod
    from pipeline.errors import BadCompletion

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond(429, {})

    settings = replace(openrouter_fallback,
                       model_cheap="primary:8b", model_cheap_fallback="spare:2b")
    tried = []

    async def junk_then_good(model, *a, **k):
        tried.append(model)
        if model == "primary:8b":
            raise BadCompletion("model returned unparseable JSON: '...'")
        return {"ok": True}

    client = llm_mod.LLMClient(settings, fake_http)
    monkeypatch.setattr(client, "_ollama", junk_then_good)

    assert await client.cheap("s", "u", schema={}) == {"ok": True}
    assert tried == ["primary:8b", "spare:2b"]


# --- wall-clock deadline ----------------------------------------------------
#
# httpx applies `timeout` to connect/read/write individually, and its read
# timeout is the gap BETWEEN bytes. A provider trickling one token a minute
# never trips it: one compose call ran 983s against a 900s "timeout" and had
# no ceiling at all.

async def test_a_response_that_never_finishes_is_cut_off(settings, monkeypatch):
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "CALL_DEADLINE_S", 0.05)

    class Trickling:
        async def post(self, *a, **kw):
            await asyncio.sleep(10)   # bytes arrive, just never the last one

    with pytest.raises(Retryforever, match="exceeded"):
        await llm_mod.LLMClient(settings, Trickling()).cheap("s", "u")


async def test_the_deadline_also_covers_openrouter(openrouter_settings, monkeypatch):
    """Fallback off, so the message comes from the openrouter path itself —
    with it on, the local chain's own deadline message masks this one."""
    from dataclasses import replace

    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "CALL_DEADLINE_S", 0.05)
    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = replace(openrouter_settings, fallback_to_local=False)

    class Trickling:
        async def post(self, *a, **kw):
            await asyncio.sleep(10)

    with pytest.raises(Retryforever, match="openrouter exceeded"):
        await llm_mod.LLMClient(settings, Trickling()).good("s", "u")


def test_the_deadline_is_generous_enough_for_a_slow_local_model():
    """A large model on CPU is legitimately slow; the cap exists to stop
    forever, not to stop slow."""
    from pipeline.llm import CALL_DEADLINE_S

    assert CALL_DEADLINE_S >= 600


# ------------------------------- a provider's fault is not our request's fault


async def test_a_provider_side_404_is_infrastructure_not_a_bad_request(
    openrouter_settings, fake_http, monkeypatch,
):
    """Item 124 died on this. OpenRouter returned 404 with "Provider returned
    error" wrapping an upstream "Function id ... Not Found" — nothing about the
    request was wrong. Classified as a plain Retryable it escaped the retry
    ladder entirely: no retries, no local fallback, three item attempts burned,
    failed."""
    from dataclasses import replace

    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond(404, {"error": {"message": "Provider returned error",
                                      "code": 404,
                                      "metadata": {"raw": "Function id ... Not Found"}}})
    # Fallback off, so the classification itself is what surfaces rather than
    # whatever the local model happens to answer.
    no_fallback = replace(openrouter_settings, fallback_to_local=False)
    with pytest.raises(Retryforever):
        await LLMClient(no_fallback, fake_http).cheap("s", "u", schema=SCHEMA)


async def test_a_provider_side_404_reaches_the_local_model(
    openrouter_fallback, fake_http, monkeypatch,
):
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond_for("openrouter.ai", {
        "error": {"message": "Provider returned error", "code": 404,
                  "metadata": {"raw": "Function id ... Not Found"}}}, status=404)
    fake_http.respond_for("11434", {"message": {"content": '{"ok": true}'}})

    out = await llm_mod.LLMClient(openrouter_fallback, fake_http).cheap(
        "s", "u", schema={"type": "object"})
    assert out == {"ok": True}


async def test_our_own_bad_request_still_fails_loudly(openrouter_settings, fake_http):
    """The decision this preserves: falling back on a malformed request of ours
    would hide a real bug behind a weaker model."""
    fake_http.respond(400, {"error": {"message": "context length exceeded"}})
    with pytest.raises(Retryable) as exc:
        await LLMClient(openrouter_settings, fake_http).cheap("s", "u", schema=SCHEMA)

    assert not isinstance(exc.value, Retryforever), "our bad request spends an attempt"
    assert len(fake_http.calls) == 1, "and is not retried"


async def test_a_genuine_bad_request_does_not_reach_the_local_model(
    openrouter_fallback, fake_http, monkeypatch,
):
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    fake_http.respond(422, {"error": {"message": "bad request"}})

    with pytest.raises(Retryable):
        await llm_mod.LLMClient(openrouter_fallback, fake_http).cheap(
            "s", "u", schema={"type": "object"})
    assert len(fake_http.calls) == 1, "must not retry or degrade a permanent 4xx"


# --------------------------------------------------------- schema divergence (T81)
#
# D27: no provider on this tier reliably enforces the schema it is sent, so
# `parse_json` alone (proves valid JSON, not the right shape) is not enough.
# `_finish` now also diagnoses the parsed completion against the schema it
# was actually sent and logs the specific divergence at WARNING -- but never
# raises and never changes what is returned (see the module docstring and
# `_log_schema_divergence`'s docstring for why a gate here is the wrong
# trade).


def test_divergence_detail_uses_the_message_directly_when_there_is_no_context():
    """A leaf error (not from `oneOf`/`anyOf`) has no `.context` to dedupe --
    its own `.message` is already the most specific thing available."""
    import pipeline.llm as llm_mod
    from jsonschema.exceptions import ValidationError

    error = ValidationError("'headline' is a required property")

    assert llm_mod._divergence_detail(error) == "'headline' is a required property"


def test_divergence_detail_dedupes_repeated_context_messages():
    """SLIDES_SCHEMA's 15-arm discriminated union (D18/D27) fails one
    sub-error per arm in `.context`, and most arms repeat the same
    instance-level problem. `error.message` alone is just "is not valid
    under any of the given schemas" -- useless. Deduping recovers the
    specific, shared divergence and drops the generic wrapper."""
    import pipeline.llm as llm_mod
    from jsonschema.exceptions import ValidationError

    context = [
        ValidationError(
            "Additional properties are not allowed ('subheadline' was unexpected)"
        ),
        ValidationError("'rows' is a required property"),
        ValidationError(
            "Additional properties are not allowed ('subheadline' was unexpected)"
        ),
    ]
    error = ValidationError(
        "{...} is not valid under any of the given schemas", context=context,
    )

    detail = llm_mod._divergence_detail(error)

    assert detail.count("subheadline") == 1, "a repeated arm message collapses to one"
    assert "rows" in detail
    assert "is not valid under any of the given schemas" not in detail, (
        "the union's generic wrapper must not survive when a specific "
        "sub-error is available"
    )


def test_validator_cache_reuses_the_compiled_validator_for_the_same_schema_object():
    """T81 bounce 1 nit: `check_schema` re-validates the schema itself
    against the JSON Schema metaschema on every call unless cached --
    measured 13.73ms of a 13.87ms end-to-end cost against SLIDES_SCHEMA (see
    the handoff). Proves the cache is actually consulted, not just present
    and unused -- the D30 class of bug, a mutant that survives because
    nothing asserts the mechanism is USED, not merely that it exists."""
    import pipeline.llm as llm_mod

    llm_mod._validator_cache.clear()
    schema = {"type": "object", "required": ["headline"]}

    first = llm_mod._validator_for(schema)
    second = llm_mod._validator_for(schema)

    assert first is second, "the second call must reuse the cached validator object"
    assert len(llm_mod._validator_cache) == 1


def test_validator_cache_ignores_a_stale_entry_under_a_reused_id():
    """The cache is keyed by `id(schema)`, and CPython can and does reuse an
    id once the original object is garbage collected. Proves the cache's
    `cached[0] is schema` identity check actually matters: without it (keyed
    on id() alone), a schema object collected and replaced by an unrelated
    one at the same id would silently serve the WRONG compiled validator --
    deterministic simulation of that hazard (not relying on GC timing,
    which is not guaranteed) by planting the exact stale shape by hand."""
    import pipeline.llm as llm_mod

    llm_mod._validator_cache.clear()
    stale_schema = {"type": "object", "required": ["headline"]}
    stale_validator = llm_mod._validator_for(stale_schema)

    new_schema = {"type": "object", "required": ["caption"]}
    # Simulate the id-reuse hazard directly: a cache entry keyed on
    # `new_schema`'s id but holding the OLD, unrelated schema+validator --
    # exactly the shape a garbage-collected-and-reallocated id would produce.
    llm_mod._validator_cache[id(new_schema)] = (stale_schema, stale_validator)

    validator = llm_mod._validator_for(new_schema)

    assert validator is not stale_validator, (
        "must detect the identity mismatch and recompile, not trust a cache "
        "entry whose id matches but whose stored schema object does not"
    )
    errors = list(validator.iter_errors({"headline": "x"}))
    assert errors, "the recompiled validator must validate against new_schema, not the stale one"


async def test_ollama_schema_divergence_is_logged_but_completion_still_returns(
    settings, fake_http, caplog,
):
    """AC1: a completion that parses but violates the schema it was sent is
    logged with the specific divergence and still returned -- no new raise."""
    fake_http.respond({"message": {"content": '{"title": "wrong field name"}'}})

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(settings, fake_http).cheap(
            "s", "u", schema=SCHEMA_REQUIRING_HEADLINE,
        )

    assert out == {"title": "wrong field name"}, "diagnostic only -- still returned"
    divergence = [
        r for r in caplog.records if "diverges from the schema" in r.getMessage()
    ]
    assert len(divergence) == 1
    message = divergence[0].getMessage()
    assert "ollama" in message
    assert "headline" in message, "names the field the schema actually required"


async def test_schema_divergence_names_unexpected_fields_across_a_oneof_union(
    settings, fake_http, caplog,
):
    """The realistic shape (SLIDES_SCHEMA): a discriminated union where every
    failing arm shares the same instance-level problem. The log must name
    the actual field names, not just report "not valid under any of the
    given schemas"."""
    def variant(kind: str, extra: dict, required: list[str]) -> dict:
        props = {
            "type": {"type": "string", "enum": [kind]},
            "headline": {"type": "string"},
            **extra,
        }
        return {
            "type": "object", "properties": props,
            "required": ["type", "headline"] + required,
            "additionalProperties": False,
        }

    schema = {
        "type": "object",
        "properties": {"slides": {"type": "array", "items": {"oneOf": [
            variant("hook", {"sub": {"type": "string"}}, ["sub"]),
            variant("compare", {"rows": {"type": "array"}}, ["rows"]),
        ]}}},
        "required": ["slides"],
    }
    bad_slide = {"type": "compare", "headline": "x", "subheadline": "y"}
    fake_http.respond({"message": {"content": json.dumps({"slides": [bad_slide]})}})

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(settings, fake_http).cheap("s", "u", schema=schema)

    assert out == {"slides": [bad_slide]}
    [record] = [r for r in caplog.records if "diverges from the schema" in r.getMessage()]
    message = record.getMessage()
    assert "subheadline" in message, "names the field the model used instead"
    assert "rows" in message, "and the field the matching arm actually required"
    assert "at slides/0" in message, (
        "names WHICH slide diverges -- a hardcoded '<root>' would pass every "
        "other assertion here while telling an operator nothing about which "
        "of possibly ten slides is wrong"
    )


async def test_schema_divergence_message_is_bounded_against_an_enormous_completion(
    settings, fake_http, caplog,
):
    """B2 nit M7: dropping the `[:200]` truncation on `_divergence_detail`
    left the full failing value in the log line -- measured, a 500,000-char
    string value produces a 436,035-char single log line. The bound must
    hold regardless of how large the instance is."""
    huge = "x" * 500_000
    schema = {
        "type": "object",
        "properties": {"score": {"type": "integer"}},
        "required": ["score"],
    }
    fake_http.respond({"message": {"content": json.dumps({"score": huge})}})

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(settings, fake_http).cheap("s", "u", schema=schema)

    assert out == {"score": huge}, "diagnostic only -- the huge value is still returned"
    [record] = [r for r in caplog.records if "diverges from the schema" in r.getMessage()]
    assert len(record.getMessage()) < 500, (
        "the divergence detail must stay bounded -- it must not echo the "
        "whole failing instance into the log line"
    )


async def test_openrouter_schema_divergence_is_logged_through_the_same_path(
    openrouter_settings, fake_http, caplog,
):
    """AC3: both providers validate through `_finish`, not two paths."""
    fake_http.respond(200, or_reply('{"title": "wrong field name"}'))

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(openrouter_settings, fake_http).cheap(
            "s", "u", schema=SCHEMA_REQUIRING_HEADLINE,
        )

    assert out == {"title": "wrong field name"}
    [record] = [r for r in caplog.records if "diverges from the schema" in r.getMessage()]
    assert "openrouter" in record.getMessage()


async def test_schema_divergence_prefers_the_broader_error_over_a_deeper_one(
    settings, fake_http, caplog,
):
    """When several independent problems exist, the log names the shallower
    one (closer to the object root) -- it indicates more is wrong, per
    `jsonschema.exceptions.relevance`'s own ranking, not an arbitrary pick
    among several genuine candidates (picking the worst-ranked one instead
    is a real mutant this pins closed)."""
    schema = {
        "type": "object",
        "properties": {
            "slides": {"type": "array", "items": {
                "type": "object",
                "properties": {"headline": {"type": "string"}},
                "required": ["headline"],
                "additionalProperties": False,
            }},
            "caption": {"type": "string"},
        },
        "required": ["slides", "caption"],
    }
    fake_http.respond({"message": {"content": json.dumps(
        {"slides": [{"title": "not headline"}]}
    )}})

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(settings, fake_http).cheap("s", "u", schema=schema)

    assert out == {"slides": [{"title": "not headline"}]}
    [record] = [r for r in caplog.records if "diverges from the schema" in r.getMessage()]
    assert "caption" in record.getMessage(), (
        "the root-level 'caption' problem is shallower (and thus a stronger "
        "signal, per jsonschema's own relevance ranking) than the nested "
        "slide's own field mismatch"
    )


async def test_openrouter_degraded_path_diagnoses_against_the_degraded_schema(
    openrouter_settings, fake_http, caplog,
):
    """The degraded json_object path prompts the model with `degraded_schema`,
    not the bigger wire `schema` -- diagnosing the answer against the wire
    schema there would log a false divergence on every degraded call, for a
    shape nobody ever asked the model to follow."""
    wide = {
        "type": "object",
        "properties": {"score": {"type": "integer"}, "extra": {"type": "string"}},
        "required": ["score", "extra"],
        "additionalProperties": False,
    }
    narrow = {
        "type": "object",
        "properties": {"score": {"type": "integer"}},
        "required": ["score"],
        "additionalProperties": False,
    }
    fake_http.respond_sequence([
        (404, {"error": {"message": "No endpoints found that support json_schema"}}),
        (200, or_reply('{"score": 4}')),
    ])

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(openrouter_settings, fake_http).cheap(
            "sys", "usr", schema=wide, degraded_schema=narrow,
        )

    assert out == {"score": 4}
    assert not [r for r in caplog.records if "diverges from the schema" in r.getMessage()], (
        "{'score': 4} satisfies the degraded (narrow) schema it was actually "
        "sent -- validating against the wider wire schema instead would "
        "wrongly flag 'extra' as missing"
    )


async def test_openrouter_degraded_path_still_flags_a_real_divergence(
    openrouter_settings, fake_http, caplog,
):
    """The degraded path is still diagnosed, just against the right schema."""
    narrow = {
        "type": "object",
        "properties": {"score": {"type": "integer"}},
        "required": ["score"],
        "additionalProperties": False,
    }
    fake_http.respond_sequence([
        (404, {"error": {"message": "No endpoints found that support json_schema"}}),
        (200, or_reply('{"rank": 4}')),
    ])

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(openrouter_settings, fake_http).cheap(
            "sys", "usr", schema={"type": "object"}, degraded_schema=narrow,
        )

    assert out == {"rank": 4}
    [record] = [r for r in caplog.records if "diverges from the schema" in r.getMessage()]
    assert "openrouter" in record.getMessage()
    assert "score" in record.getMessage()


async def test_schema_divergence_check_never_raises_on_a_pathological_schema(
    settings, fake_http,
):
    """AC4: a validator that can crash is worse than no validator. A schema
    that is not itself valid JSON Schema must not turn a diagnostic into a
    new failure mode."""
    bad_schema = {"type": "not-a-real-json-schema-type"}
    fake_http.respond({"message": {"content": '{"whatever": true}'}})

    out = await LLMClient(settings, fake_http).cheap("s", "u", schema=bad_schema)

    assert out == {"whatever": True}, "still returns normally despite the bad schema"


async def test_schema_divergence_check_never_raises_when_jsonschema_is_unavailable(
    settings, fake_http, monkeypatch, caplog,
):
    """If `jsonschema` is ever missing at import time (it ships as a dev dep
    today, T88/D19), the diagnostic must degrade to a no-op, not crash the
    pipeline on startup or on any call."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "jsonschema", None)
    fake_http.respond({"message": {"content": '{"nonsense": true}'}})

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(settings, fake_http).cheap(
            "s", "u", schema={"type": "object", "required": ["headline"]},
        )

    assert out == {"nonsense": True}
    assert not [r for r in caplog.records if "diverges from the schema" in r.getMessage()]


async def test_schema_divergence_is_silent_when_the_completion_matches(
    settings, fake_http, caplog,
):
    """No false positives: a completion that actually satisfies the schema
    must not log anything."""
    fake_http.respond({"message": {"content": '{"score": 7}'}})

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(settings, fake_http).cheap("s", "u", schema=SCHEMA)

    assert out == {"score": 7}
    assert not [r for r in caplog.records if "diverges" in r.getMessage()]


async def test_no_schema_means_no_divergence_check_at_all(settings, fake_http, caplog):
    """A call with no schema at all (a prose-answer stage) must never run the
    check -- there is nothing to diverge from."""
    fake_http.respond({"message": {"content": "just prose, not even JSON"}})

    with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
        out = await LLMClient(settings, fake_http).cheap("s", "u")

    assert out == "just prose, not even JSON"
    assert not [r for r in caplog.records if "diverges" in r.getMessage()]


async def test_missing_jsonschema_warns_once_not_once_per_call(
    monkeypatch, settings, fake_http, caplog,
):
    """T81 bounce 1, B1: `jsonschema` sits in `pyproject.toml`'s `dev`
    extra, not `[project] dependencies` -- and BOTH documented production
    paths can run without it (the Dockerfile's `pip install .` takes no
    extras; the README/docs `uv sync` run path PRUNES extras). Before this
    fix the import guard degraded to a permanently silent no-op: an operator
    grepping "diverges from the schema" and finding nothing could not tell
    "no divergences" from "no validator" apart.

    Blocked at the meta-path (`builtins.__import__`), not monkeypatched onto
    the already-imported module (`test_schema_divergence_check_never_raises_
    when_jsonschema_is_unavailable` above does that, for AC4) -- this
    genuinely exercises the module's own `try: import jsonschema / except
    ImportError` branch on reload, the way it would run on a real box where
    the package is truly absent, not just its post-import symptom.

    Proves both halves: the warning fires at all (not zero -- a bug that
    silently drops the warning entirely would also read as "once"), and it
    fires only once across three skipped checks, not once per call.
    """
    import builtins
    import importlib

    import pipeline.llm as llm_mod

    real_import = builtins.__import__

    def blocked_import(name, *args, **kwargs):
        if name == "jsonschema":
            raise ImportError("jsonschema is not installed (simulated)")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked_import)
    reloaded = importlib.reload(llm_mod)
    try:
        assert reloaded.jsonschema is None, (
            "the import guard must degrade to None, not raise, on reload"
        )

        fake_http.respond({"message": {"content": '{"whatever": true}'}})
        client = reloaded.LLMClient(settings, fake_http)
        with caplog.at_level(logging.WARNING, logger="pipeline.llm"):
            await client.cheap("s", "u", schema={"type": "object", "required": ["headline"]})
            await client.cheap("s", "u", schema={"type": "object", "required": ["headline"]})
            await client.cheap("s", "u", schema={"type": "object", "required": ["headline"]})

        missing = [
            r for r in caplog.records if "jsonschema is not installed" in r.getMessage()
        ]
        assert len(missing) == 1, (
            "must warn exactly once across 3 skipped checks -- zero means the "
            "warning was dropped, more than one means it logs per call"
        )
    finally:
        # Restore the real `__import__` BEFORE reloading again, or the second
        # reload would also see jsonschema blocked and this worktree's whole
        # remaining test session would run with the diagnostic permanently
        # disabled.
        monkeypatch.undo()
        importlib.reload(llm_mod)


# ------------------------------------------------------------ model rotation

def _rotating(openrouter_settings, *models, **overrides):
    from dataclasses import replace

    return replace(
        openrouter_settings, openrouter_models_cheap=tuple(models), **overrides,
    )


async def test_429_advances_to_the_next_model_and_succeeds(
    openrouter_settings, fake_http, monkeypatch
):
    import pipeline.llm as llm_mod

    slept: list[float] = []

    async def _sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(llm_mod.asyncio, "sleep", _sleep)
    settings = _rotating(openrouter_settings, "a:free", "b:free", "c:free")
    fake_http.respond_sequence([(429, "slow down"), (200, or_reply('{"ok": true}'))])

    out = await llm_mod.LLMClient(settings, fake_http).cheap("s", "u", schema=SCHEMA)

    assert out == {"ok": True}
    assert [c.json["model"] for c in fake_http.calls] == ["a:free", "b:free"]
    assert slept == []  # rotating is not a backoff


async def test_model_gone_advances_to_the_next_model(
    openrouter_settings, fake_http
):
    settings = _rotating(openrouter_settings, "a:free", "b:free")
    fake_http.respond_sequence([
        (404, "No endpoints found for a:free"), (200, or_reply("fine")),
    ])

    out = await LLMClient(settings, fake_http).cheap("s", "u")

    assert out == "fine"
    assert [c.json["model"] for c in fake_http.calls] == ["a:free", "b:free"]


async def test_whole_list_rate_limited_falls_back_to_local(
    openrouter_settings, fake_http
):
    settings = _rotating(openrouter_settings, "a:free", "b:free", "c:free")
    fake_http.respond_sequence([
        (429, "x"), (429, "x"), (429, "x"),
        (200, {"message": {"content": "local answer"}}),
    ])

    out = await LLMClient(settings, fake_http).cheap("s", "u")

    assert out == "local answer"
    urls = [c.url for c in fake_http.calls]
    assert [c.json["model"] for c in fake_http.calls[:3]] == ["a:free", "b:free", "c:free"]
    assert all("openrouter" in u for u in urls[:3]) and "openrouter" not in urls[3]


async def test_whole_list_rate_limited_raises_when_fallback_is_off(
    openrouter_settings, fake_http
):
    settings = _rotating(
        openrouter_settings, "a:free", "b:free", fallback_to_local=False,
    )
    fake_http.respond(429, "x")

    with pytest.raises(RateLimited):
        await LLMClient(settings, fake_http).cheap("s", "u")

    assert len(fake_http.calls) == 2  # each model once, no retries of a 429


async def test_transient_failures_share_one_attempt_budget_across_the_list(
    openrouter_settings, fake_http, monkeypatch
):
    """An unreachable service is not one model's fault, and it is not the
    next model's fix either: it retries the SAME model and the budget stays
    OPENROUTER_ATTEMPTS calls in total, not attempts-per-model. (A 5xx is a
    different animal — that rotates; see the ProviderDown test below.)"""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = _rotating(
        openrouter_settings, "a:free", "b:free", "c:free", "d:free",
        fallback_to_local=False,
    )
    fake_http.raise_on_request = ConnectionError("down")  # unreachable, every call

    with pytest.raises(Retryforever):
        await llm_mod.LLMClient(settings, fake_http).cheap("s", "u")

    assert len(fake_http.calls) == llm_mod.OPENROUTER_ATTEMPTS
    assert {c.json["model"] for c in fake_http.calls} == {"a:free"}


async def test_a_provider_5xx_rotates_to_the_next_model(
    openrouter_settings, fake_http, monkeypatch
):
    """A 5xx is the provider failing one model (e.g. a 503 'provider returned
    error', a safety service offline), so it rotates straight to the next
    model instead of retrying the dead one — one call per model, no backoff."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = _rotating(
        openrouter_settings, "a:free", "b:free", "c:free", fallback_to_local=False,
    )
    fake_http.respond(503, "provider returned error")

    with pytest.raises(ProviderDown):
        await llm_mod.LLMClient(settings, fake_http).cheap("s", "u")

    assert [c.json["model"] for c in fake_http.calls] == ["a:free", "b:free", "c:free"]


async def test_a_provider_side_404_rotates_to_the_next_model(
    openrouter_settings, fake_http, monkeypatch
):
    """A free model's upstream can vanish (404 "Provider returned error") for
    days while the slug stays listed. Retrying it stalled every item for a day
    with a working model next in the list."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = _rotating(
        openrouter_settings, "a:free", "b:free", fallback_to_local=False,
    )
    fake_http.respond_sequence([
        (404, {"error": {"message": "Provider returned error", "code": 404,
                         "metadata": {"raw": "Function 'x': Not found"}}}),
        (200, or_reply('{"ok": true}')),
    ])

    out = await llm_mod.LLMClient(settings, fake_http).cheap("s", "u", schema=SCHEMA)

    assert out == {"ok": True}
    assert [c.json["model"] for c in fake_http.calls] == ["a:free", "b:free"]


async def test_a_bad_completion_rotates_to_the_next_model(
    openrouter_settings, fake_http, monkeypatch
):
    """A model that returns prose where a json_schema was required is THAT
    model's own fault, so the retry lands on the NEXT model (which is how a
    schema-ignoring model falls through to the local: tail) rather than
    hammering the same slug three times and never reaching the rest of the
    list. It still spends a shared attempt, unlike a free 429 rotation."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = _rotating(
        openrouter_settings, "a:free", "b:free", "c:free", fallback_to_local=False,
    )
    fake_http.respond_sequence([
        (200, or_reply("not json, just prose")),
        (200, or_reply("still not json")),
        (200, or_reply('{"ok": true}')),
    ])

    out = await llm_mod.LLMClient(settings, fake_http).cheap("s", "u", schema=SCHEMA)

    assert out == {"ok": True}
    assert [c.json["model"] for c in fake_http.calls] == ["a:free", "b:free", "c:free"]


async def test_bad_completions_across_the_list_reach_the_local_fallback(
    openrouter_settings, fake_http, monkeypatch
):
    """Every model returning junk exhausts the shared attempt budget rotating
    across models, then the item lands on the local model — it is not stuck
    retrying the first slug."""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = _rotating(
        openrouter_settings, "a:free", "b:free", "c:free", "d:free",
        fallback_to_local=True,
    )
    fake_http.respond_sequence(
        [(200, or_reply("prose"))] * llm_mod.OPENROUTER_ATTEMPTS
        + [(200, {"message": {"content": '{"ok": true}'}})]
    )

    out = await llm_mod.LLMClient(settings, fake_http).cheap("s", "u", schema=SCHEMA)

    assert out == {"ok": True}
    hit = [c.json["model"] for c in fake_http.calls if "openrouter" in c.url]
    assert hit == ["a:free", "b:free", "c:free"][:llm_mod.OPENROUTER_ATTEMPTS]
    assert "openrouter" not in fake_http.calls[-1].url  # local


async def test_local_slug_routes_to_the_self_hosted_endpoint(
    openrouter_settings, fake_http
):
    """A `local:<model>` slug in a rotation list routes to LOCAL_TEXT_URL (text role)
    with no auth header, and the model name is sent without the prefix."""
    settings = _rotating(
        openrouter_settings, "local:smolvlm",
        local_text_url="http://127.0.0.1:8099/v1/chat/completions",
    )
    fake_http.respond(200, or_reply("ok"))

    assert await LLMClient(settings, fake_http).cheap("s", "u") == "ok"
    call = fake_http.calls[-1]
    assert call.url == "http://127.0.0.1:8099/v1/chat/completions"
    assert call.json["model"] == "smolvlm"
    assert "Authorization" not in (call.headers or {})


async def test_single_model_list_still_works(openrouter_settings, fake_http):
    """Back-compat: only OPENROUTER_MODEL_CHEAP set -> a one-item list."""
    from pipeline.config import Settings

    settings = Settings.load(env={
        "DB_PATH": str(openrouter_settings.db_path),
        "LLM_PROVIDER": "openrouter", "OPENROUTER_API_KEY": "k",
        "OPENROUTER_MODEL_CHEAP": "only:free",
    })
    fake_http.respond(200, or_reply("hi"))

    assert await LLMClient(settings, fake_http).cheap("s", "u") == "hi"
    assert fake_http.last_json["model"] == "only:free"


async def test_verify_never_rotates_through_openrouter_models(
    openrouter_everything_settings, fake_http
):
    fake_http.respond(200, {"message": {"content": "ok"}})
    await LLMClient(openrouter_everything_settings, fake_http).verify("s", "u")
    assert fake_http.calls
    assert all("openrouter" not in c.url for c in fake_http.calls)


async def test_a_free_rotation_does_not_spend_the_transient_attempt_budget(
    openrouter_settings, fake_http, monkeypatch
):
    """A 429 moves on for free, never touching the shared OPENROUTER_ATTEMPTS
    budget — only a transient failure spends one. With two 429s then unusable
    completions, all FOUR models are reached; had the 429s spent attempts, the
    budget (3) would run out at the third model and d:free would never be
    tried. (An empty 200 body is a BadCompletion, which spends an attempt AND
    rotates to the next model.)"""
    import pipeline.llm as llm_mod

    monkeypatch.setattr(llm_mod, "OPENROUTER_BACKOFF_S", 0)
    settings = _rotating(
        openrouter_settings, "a:free", "b:free", "c:free", "d:free",
        fallback_to_local=False,
    )
    fake_http.respond_sequence([(429, "x"), (429, "x"), (200, {}), (200, {})])

    with pytest.raises(BadCompletion):
        await llm_mod.LLMClient(settings, fake_http).cheap("s", "u")

    assert [c.json["model"] for c in fake_http.calls] == [
        "a:free", "b:free", "c:free", "d:free",
    ]
