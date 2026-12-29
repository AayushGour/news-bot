"""The page check on Google's free models: Decision 2, then Flash-Lite, then OpenRouter."""

import json
from types import SimpleNamespace

import httpx
import pytest

from pipeline import page_check
from pipeline.logredact import redact
from pipeline.stages import research

KEY = "AQ.not-a-real-key-0123456789abcdef"


@pytest.fixture(autouse=True)
def rested():
    page_check._resting.clear()
    yield
    page_check._resting.clear()


def lite(text):
    return {"candidates": [{"content": {"parts": [
        {"text": "thinking {", "thought": True}, {"text": text}]}}]}


class Google:
    """Answers per model with a status and a body; records every request."""

    def __init__(self, decision=(200, None), backup=(200, None), p=0.9):
        self.answers = {
            page_check.DECISION_MODEL: (decision[0], decision[1] or {"answers": {"same": {"noul": p}}}),
            page_check.BACKUP_MODEL: (backup[0], backup[1] or lite('{"relevant": false, "why": "other"}')),
        }
        self.requests, self.asked = [], []

    def __call__(self, request):
        self.requests.append(request)
        model = (page_check.DECISION_MODEL if request.url.path.endswith("/decisions")
                 else page_check.BACKUP_MODEL)
        self.asked.append(model)
        status, body = self.answers[model]
        if isinstance(status, Exception):
            raise status
        return httpx.Response(status, json=body)

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


async def ask(google):
    async with google.client() as http:
        return await page_check.ask_google(http, KEY, "RULES", "SUBJECT: x")


@pytest.mark.parametrize("p, kept", [(0.99, True), (0.36, True), (0.35, False), (0.02, False)])
async def test_decision_model_keeps_a_page_only_above_the_cut_off(p, kept):
    google = Google(p=p)
    assert (await ask(google))["relevant"] is kept
    assert google.asked == [page_check.DECISION_MODEL]


async def test_the_key_travels_in_a_header_never_in_the_address():
    google = Google(decision=(500, {}))
    await ask(google)
    assert len(google.requests) == 2
    for request in google.requests:
        assert KEY not in str(request.url) and request.headers["x-goog-api-key"] == KEY


@pytest.mark.parametrize("failure", [
    (429, {}), (503, {}), (httpx.ReadTimeout("slow"), None), (200, {"answers": {}}),
])
async def test_flash_lite_answers_when_the_decision_model_does_not(failure):
    google = Google(decision=failure)
    assert await ask(google) == {"relevant": False, "why": "other"}


@pytest.mark.parametrize("text", ["not json", "[]", '{"why": "x"}', '{"relevant": "no", "why": "x"}'])
async def test_an_unusable_backup_answer_is_no_answer(text):
    assert await ask(Google(decision=(429, {}), backup=(200, lite(text)))) is None


async def test_a_refusing_model_rests_then_is_asked_again(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(page_check.time, "monotonic", lambda: now[0])
    google = Google(decision=(429, {}))
    await ask(google)
    await ask(google)
    assert google.asked == [page_check.DECISION_MODEL] + [page_check.BACKUP_MODEL] * 2
    now[0] += page_check.REST_S
    await ask(google)
    assert google.asked[-2] == page_check.DECISION_MODEL


class Llm:
    def __init__(self, http):
        self.http, self.calls = http, []

    async def cheap(self, system, user, schema=None):
        self.calls.append(user)
        return {"relevant": True, "why": "openrouter"}


async def gate(google, key):
    async with google.client() as http:
        llm = Llm(http)
        verdict = await research._is_relevant(
            llm, "Cursor", "https://a.example/x", "A page about mouse cursors.",
            SimpleNamespace(gemini_api_key=key), request="Cursor was hacked",
        )
    return verdict, llm


async def test_the_gate_uses_google_and_spends_no_openrouter_call():
    google = Google(p=0.01)
    verdict, llm = await gate(google, KEY)
    assert verdict is research._GateVerdict.REFUSED and llm.calls == []
    sent = json.loads(google.requests[0].content)["input"]
    assert sent.startswith("SUBJECT: Cursor\n\nREQUEST: Cursor was hacked\n\nPAGE URL: https://a.example/x")
    assert "mouse cursors" in sent


async def test_the_gate_falls_back_to_openrouter_when_google_is_out():
    verdict, llm = await gate(Google(decision=(503, {}), backup=(429, {})), KEY)
    assert verdict is research._GateVerdict.ACCEPTED and len(llm.calls) == 1


async def test_without_a_key_google_is_never_asked():
    google = Google()
    _, llm = await gate(google, "")
    assert google.requests == [] and len(llm.calls) == 1


@pytest.mark.parametrize("key", [KEY, "AIza" + "x" * 35])
def test_google_keys_are_scrubbed_from_logs(key):
    assert key not in redact(f"failed with {key} today")
