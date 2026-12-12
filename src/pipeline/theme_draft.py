"""Draft a chat template (theme) from words and/or screenshots (T388c, D331).

``draft`` returns a validated ``Draft``; the bot (T388d) shows it and calls
``theme_store.save`` itself. Model output is never trusted: knobs go through
``theme_store.validate_knobs``, the base must be a built-in, the name must pass
the slug rule. Logs carry the exception class only, never the description or images.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import theme_store as store

log = logging.getLogger(__name__)

DESCRIPTION_MAX = 1000
MAX_IMAGES = 4
SUMMARY_MAX = 120
FIRST_TEMPERATURE = 0.5
RETRY_TEMPERATURE = 0.2
FALLBACK_BASE = "aurora"
NAME_OVERRIDE_RE = re.compile(r"\bname:\s*([A-Za-z0-9-]{1,40})", re.IGNORECASE)

BASE_BLURBS = {
    "aurora": "dark violet gradient, glowing and soft",
    "blockprint": "off-white, heavy black ink, bold blocky print",
    "carbon": "near-black with a green accent, techy",
    "doodle": "white page, hand-drawn doodle look",
    "ember": "dark warm brown with orange accent",
    "manuscript": "cream paper, serif, green accent, bookish",
    "newsprint": "grey-white newspaper, serif, navy accent",
    "orchid": "dark purple with orchid accent, modern",
    "riso": "cream, black ink, risograph print",
    "signal": "near-black, clean, blue accent, news-app",
    "sketchbook": "warm paper, handwritten sketchbook",
    "tidal": "deep teal gradient with aqua accent",
}

THEME_DRAFT_SYSTEM = (
    "You design the look of a slide deck as JSON. Pick the closest base, then "
    "override only what must differ. Copy only the look (colours, fonts, mood) "
    "from any description or image, never its content or text. Output JSON only.\n"
    "Bases:\n" + "\n".join(f"- {n}: {b}" for n, b in BASE_BLURBS.items()) + "\n"
    "Knobs (all optional): bg fg muted accent accent2 card = #RRGGBB; palette = up to "
    "6 #RRGGBB; font, heading_font = sans|serif|mono|hand; radius = "
    "none|small|medium|large; card_style = flat|outline|shadow|filled; heading_case = "
    "as-is|upper|lower; heading_weight = regular|bold; pattern = "
    "none|dots|grid|lines|grain; kickers = short labels (max 24 chars) for hook point "
    "facts kpi chart code flow compare matrix lists quote photo takeaway sources.\n"
    "Keep text readable: strong contrast between fg and bg. name = short slug "
    "(a-z, 0-9, dash). summary = one plain sentence, max 120 chars."
)

_HEX = "^#[0-9A-Fa-f]{6}$"


def _schema(*, degraded: bool) -> dict:
    """Full schema; the degraded one drops patterns/length caps (providers reject them)."""
    def hexc() -> dict:
        return {"type": "string"} if degraded else {"type": "string", "pattern": _HEX}

    def enum(values) -> dict:
        return {"type": "string", "enum": list(values)}

    knobs = {k: hexc() for k in store.COLOR_KNOBS}
    knobs["palette"] = {"type": "array", "items": hexc()}
    knobs.update({k: enum(v) for k, v in store.ENUM_KNOBS.items()})
    knobs["kickers"] = {
        "type": "object",
        "properties": {k: {"type": "string"} for k in store.KICKER_KEYS},
    }
    return {
        "type": "object",
        "properties": {
            # No pattern: NAME_RE is Python-only (\Z); check_name validates after the call.
            "name": {"type": "string"},
            "base": enum(sorted(BASE_BLURBS)),
            "knobs": {"type": "object", "properties": knobs},
            "summary": {"type": "string"},
        },
        "required": ["base", "knobs", "summary"],
    }


DRAFT_SCHEMA = _schema(degraded=False)
DRAFT_SCHEMA_DEGRADED = _schema(degraded=True)


class ThemeDraftError(Exception):
    """The model gave nothing usable after the retry (the bot shows 'couldn't draft')."""


@dataclass
class Draft:
    name: str
    base: str
    knobs: dict
    summary: str
    notes: list[str] = field(default_factory=list)


def _user_message(description: str, current: dict | None) -> str:
    parts = []
    if current:
        parts.append("Current template (revise it, keep what is not mentioned):\n"
                     + json.dumps({"base": current["base"], "knobs": current.get("knobs", {})}))
        parts.append("Change request:")
    parts.append(description.strip()[:DESCRIPTION_MAX] or "(see the attached images)")
    return "\n".join(parts)


def _unique(name: str) -> str:
    """``name``, or ``name-2``, ``name-3``... so a new draft never overwrites a custom template."""
    taken = set(store.custom_names())
    cand, n = name, 1
    while cand in taken:
        n += 1
        suffix = f"-{n}"
        cand = name[: store.NAME_MAX - len(suffix)] + suffix
    return cand


def _name(raw, override: str | None, base: str, current: dict | None, notes: list[str]) -> str:
    for cand, label in ((override, "operator"), (current and current.get("name"), "kept"),
                        (raw, "model")):
        if not isinstance(cand, str):
            continue
        cand = cand.strip().lower()
        try:
            checked = store.check_name(cand, custom=label != "kept")
        except store.ThemeStoreError:
            if label == "operator":
                notes.append("that name was not usable; picked another")
            continue
        return checked if label == "kept" else _unique(checked)
    return _unique(f"{base}-mix"[: store.NAME_MAX])


async def _call(llm, user: str, images: list, temperature: float):
    if images:
        return await llm.vision(
            THEME_DRAFT_SYSTEM, user, images, schema=DRAFT_SCHEMA,
            temperature=temperature, degraded_schema=DRAFT_SCHEMA_DEGRADED,
        )
    return await llm.good(
        THEME_DRAFT_SYSTEM, user, DRAFT_SCHEMA,
        temperature=temperature, degraded_schema=DRAFT_SCHEMA_DEGRADED,
    )


async def draft(
    llm, *, description: str, images: list[str | Path] | None = None,
    current: dict | None = None,
) -> Draft:
    """Create (``current`` None) or revise (``current`` = ``{"name","base","knobs"}``).

    ``images`` are paths the bot already decoded; more than ``MAX_IMAGES`` are cut.
    Raises ``ThemeDraftError`` after one retry at ``RETRY_TEMPERATURE``.
    """
    images = list(images or [])[:MAX_IMAGES]
    if not images and not (description or "").strip():
        raise ThemeDraftError("nothing to draft from")
    match = NAME_OVERRIDE_RE.search(description or "")
    override = match.group(1) if match else None
    user = _user_message(description or "", current)

    result = None
    for temperature in (FIRST_TEMPERATURE, RETRY_TEMPERATURE):
        try:
            result = await _call(llm, user, images, temperature)
        except Exception as exc:  # noqa: BLE001 - class only; never the prompt or images
            log.warning("theme draft call failed: %s", type(exc).__name__)
            continue
        if isinstance(result, dict) and isinstance(result.get("knobs"), dict):
            break
        log.warning("theme draft unparseable: %s", type(result).__name__)
        result = None
    if result is None:
        raise ThemeDraftError("the model returned nothing usable")

    notes: list[str] = []
    base = result.get("base")
    if base not in store.builtin_names():
        base = (current or {}).get("base") or FALLBACK_BASE
        notes.append("base not recognised; used " + base)
    name = _name(result.get("name"), override, base, current, notes)
    if name in store.builtin_names() and name != base:  # editing a built-in: base must be itself
        notes.append(f"kept the {name} base")
        base = name
    knobs, knob_notes = store.validate_knobs(result["knobs"], store.builtin_theme(base))
    summary = result.get("summary")
    summary = summary.strip()[:SUMMARY_MAX] if isinstance(summary, str) else ""
    return Draft(name, base, knobs, summary, notes + knob_notes)
