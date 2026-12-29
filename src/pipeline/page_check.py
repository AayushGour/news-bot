"""Google's free models for one question: is this page about the same thing as the subject?

That check is about half of the bot's model calls, and OpenRouter's daily limit covers all of
them together. Google counts its own, per model. Decision 2 answers with a probability in
under a second; Flash-Lite is the backup. ``None`` means neither answered: the caller then
asks the OpenRouter model, as it does when no key is set.

The question, the cut-off and the order were measured on 119 fresh cases (2026-12-29: each
model 118 right). Change none of them without measuring again.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

API = "https://generativelanguage.googleapis.com/v1beta/"
DECISION_MODEL = "gemini-decision-2"
BACKUP_MODEL = "gemini-3.5-flash-lite"
#: Decision 2 returns a probability. Above this the page is kept.
KEEP_ABOVE = 0.35
TIMEOUT_S = 20.0
#: After a refusal or an outage a model is left alone this long.
REST_S = 60.0

QUESTION = {
    "type": "noul",
    "instructions": (
        "Is the page in PAGE EXCERPT about the same thing as the SUBJECT? REQUEST is the story "
        "the subject comes from and shows which sense is meant."
    ),
    "criteria": {
        "true_description": (
            "The page covers the subject, even partly, as background, as other news about it, "
            "or while disagreeing with it."
        ),
        "false_description": (
            "The page is about something different that only shares a name or word, about a "
            "different company, product or person of the same kind, or it is a login page, "
            "listing or homepage that never discusses the subject."
        ),
    },
}

#: Model -> monotonic time before which it is not asked.
_resting: dict[str, float] = {}


async def _post(http: Any, key: str, path: str, body: dict) -> dict:
    response = await http.post(
        API + path, json=body, headers={"x-goog-api-key": key}, timeout=TIMEOUT_S,
    )
    response.raise_for_status()
    return response.json()


async def _decision(http: Any, key: str, system: str, user: str) -> dict:
    data = await _post(http, key, "decisions", {
        "model": DECISION_MODEL, "input": user, "questions": {"same": QUESTION},
    })
    p = float(data["answers"]["same"]["noul"])
    return {"relevant": p > KEEP_ABOVE, "why": f"{DECISION_MODEL} {p:.2f}"}


async def _flash_lite(http: Any, key: str, system: str, user: str) -> dict:
    data = await _post(http, key, f"models/{BACKUP_MODEL}:generateContent", {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": 0.3,
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "properties": {"relevant": {"type": "BOOLEAN"}, "why": {"type": "STRING"}},
                "required": ["relevant", "why"],
            },
        },
    })
    parts = data["candidates"][0]["content"]["parts"]
    verdict = json.loads("".join(p.get("text", "") for p in parts if not p.get("thought")))
    if not isinstance(verdict["relevant"], bool):
        raise ValueError("relevant is not true or false")
    return verdict


async def ask_google(http: Any, key: str, system: str, user: str) -> dict | None:
    """``{"relevant": bool, "why": str}``, or None when neither model gave a usable answer."""
    for model, ask in ((DECISION_MODEL, _decision), (BACKUP_MODEL, _flash_lite)):
        if time.monotonic() < _resting.get(model, 0.0):
            continue
        try:
            return await ask(http, key, system, user)
        except httpx.HTTPError as exc:
            _resting[model] = time.monotonic() + REST_S
            status = getattr(getattr(exc, "response", None), "status_code", None)
            log.warning("page check: %s unavailable (%s); resting it %ds",
                        model, status or type(exc).__name__, REST_S)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            log.warning("page check: %s gave an unusable answer (%s)", model, type(exc).__name__)
    return None
