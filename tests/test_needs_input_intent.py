"""T160: `intent` must survive a `NeedsInput` park.

Live evidence, pipeline DB item 238 (`dm`, four clauses about "the jev
model"): parked at the clause-coverage-failure raise in
`enumerate_items.py` holding four `kind:"repo"` notes, `intent` NULL. The
operator replied `/post`. The item was synthesized and composed as NEWS —
`LIST_SYSTEM`'s 80-word cap never applied, a 122-word brief shipped inside
the 250-word news cap — because every `item.intent == "list"` branch
downstream (compose.py, synthesize.py, examples.py, config.py) tested false
against NULL. Item 100, by contrast, carries `intent="list"` and got the
correct 66-word list-shaped brief.

Root cause: `NeedsInput.fields` (conversation.py) is the ONLY channel that
survives a park — `requeue.py` clears `intent` on the way into
`Status.TRIAGED`, and `/post` (conversation.py:219, deliberately, per the
item-116 comment there) resumes straight to `Status.RESEARCHED` without ever
re-entering the stage that would have recomputed it. A `raise NeedsInput(...,
fields={...})` that omits a key silently drops it for good.

This file:
  1. reproduces the actual item-238 bug path end to end (clause-coverage
     raise) and its sibling in the SAME function (the low-confidence raise,
     an identical omission found auditing every `NeedsInput` site in the
     codebase) — both fail before the fix and pass after;
  2. locks in research.py's symmetric, declared-harmless fix;
  3. is the anti-recurrence mechanism: an AST scan of every `raise
     NeedsInput(` inside the two stage functions that FIRST decide `intent`
     (enumerate_items() / research()), asserting each one's `fields=`
     literal carries it. Scoped there, and only there, on purpose — see the
     module docstring below the imports for why a codebase-wide "fields must
     be a superset of the eventual success return" check was considered and
     rejected (D107);
  4. attacks what the fix assumes away: empty fields, a non-`dm` (channel)
     park, /post with nothing gathered, and a double /post.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from pipeline.conversation import NeedsInput, POST, ask, handle_answer
from pipeline.models import Status
from pipeline.stages.enumerate_items import enumerate_items
from pipeline.stages.research import research

SRC = Path(__file__).resolve().parents[1] / "src" / "pipeline"


class FakeMessage:
    def __init__(self, text):
        self.text = text
        self.reply_to_message = None


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id=None, text=None, **kw):
        self.sent.append(text)


def _repo(name, stars=500, desc="A useful collection of things worth reading."):
    return {"url": f"https://github.com/{name}", "title": name,
            "content": desc, "popularity": stars, "tags": ["x"]}


async def _triaged(db, source="dm", text="what is the jev model, how does it "
                                          "work, what does it do, how is it "
                                          "different from chatgpt and claude"):
    """An item that has just cleared triage, exactly as `enumerate_items`
    finds it in production (research_or_enumerate is bound to Status.TRIAGED
    in __main__.py's stage registry)."""
    i = await db.insert_item(source=source, source_chat_id=1, source_msg_id=1,
                             raw_text=text)
    await db.transition(i, Status.TRIAGED)
    return i, await db.get_item(i)


# --------------------------------------------------------------------------
# 1. end-to-end regression: park -> /post -> intent must have survived
# --------------------------------------------------------------------------
#
# Both tests below drive the REAL park path: `worker._run_one` catches
# NeedsInput and calls `ask(db, bot, settings, item, exc.question,
# exc.resume_status, exc.confidence, exc.fields)` (worker.py:117-120) — that
# is reproduced literally, not re-implemented, then the real
# `handle_answer()` plays the operator's `/post`.


async def test_clause_coverage_park_survives_post_with_intent_list(
    db, settings, fake_llm, fake_http
):
    """Item 238's actual path: intent=list, 4 clauses, repo notes that leave
    every clause uncovered. Confidence clears the quality bar (4/4 kept, so
    this is NOT the low-confidence raise below) and the item parks on clause
    coverage instead — the raise this task was filed over."""
    clauses = ["what is jev model", "how does it work", "what does it do",
               "how is our different from chatgpt and claude"]
    fake_llm.queue({"intent": "list", "count": 4, "subject": "jev model",
                    "queries": ["jev model", "jev model github"],
                    "why": "enumerate repos", "catalogue": "repos",
                    "clauses": clauses})
    fake_llm.queue({"expansions": []})
    fake_http.respond(200, {"results": [
        _repo(f"o{i}/jev-model-{i}", 500) for i in range(4)
    ]})
    fake_llm.queue({"uncovered": clauses})

    _id, item = await _triaged(db)

    with pytest.raises(NeedsInput) as exc:
        await enumerate_items(item, fake_llm, fake_http, settings)
    assert exc.value.resume_status == Status.TRIAGED
    assert exc.value.fields["intent"] == "list", \
        "the exact T160 omission: the clause-coverage raise must carry intent"

    calls_before = (len(fake_llm.calls), len(fake_http.calls))
    await ask(db, None, settings, item, exc.value.question,
              exc.value.resume_status, exc.value.confidence, exc.value.fields)
    assert (await db.get_item(_id)).status == Status.NEEDS_INPUT.value

    action = await handle_answer(FakeMessage(POST), db, settings, FakeBot())
    assert action == "posting"

    resumed = await db.get_item(_id)
    assert resumed.status == Status.RESEARCHED.value
    assert resumed.intent == "list", \
        "item 238: intent reverted to NULL and the deck composed as news"
    assert len(resumed.research) == 4

    # item 116 guard (AC5): /post must not re-run any search or model call.
    assert (len(fake_llm.calls), len(fake_http.calls)) == calls_before, \
        "/post resumed research instead of using what was already gathered"


async def test_low_confidence_park_also_survives_post_with_intent_list(
    db, settings, fake_llm, fake_http
):
    """The sibling omission found auditing every NeedsInput site: the OTHER
    raise in enumerate_items() (too few items kept to trust the set) had the
    identical bug — intent dropped, /post would have produced the same
    hybrid. This raise fires before any clause is even looked at, so `count`
    is left at its default (8) and only one weak result is returned."""
    fake_llm.queue({"intent": "list", "count": 8, "subject": "jev model",
                    "queries": ["jev model"], "why": "enumerate repos",
                    "catalogue": "repos", "clauses": ["what is jev model"]})
    fake_llm.queue({"expansions": []})
    fake_http.respond(200, {"results": [_repo("solo/jev-model", 900)]})

    _id, item = await _triaged(db)

    with pytest.raises(NeedsInput) as exc:
        await enumerate_items(item, fake_llm, fake_http, settings)
    assert exc.value.confidence < 45
    assert exc.value.fields["intent"] == "list"

    await ask(db, None, settings, item, exc.value.question,
              exc.value.resume_status, exc.value.confidence, exc.value.fields)
    await handle_answer(FakeMessage(POST), db, settings, FakeBot())

    resumed = await db.get_item(_id)
    assert resumed.status == Status.RESEARCHED.value
    assert resumed.intent == "list"


async def test_a_channel_sourced_low_confidence_park_also_carries_intent(
    db, settings, fake_llm, fake_http
):
    """Non-`dm` items never reach the clause-coverage raise at all (clauses
    are discarded for them — research.py:351-352's comment applies equally
    here, enumerate_items.py's own clause line does the same), so the
    low-confidence raise is the ONLY one a channel item can park on. The
    fix must not have been accidentally scoped to `dm` only."""
    fake_llm.queue({"intent": "list", "count": 8, "subject": "jev model",
                    "queries": ["jev model"], "why": "enumerate repos",
                    "catalogue": "repos", "clauses": ["what is jev model"]})
    fake_llm.queue({"expansions": []})
    fake_http.respond(200, {"results": [_repo("solo/jev-model", 900)]})

    _id, item = await _triaged(db, source="channel")

    with pytest.raises(NeedsInput) as exc:
        await enumerate_items(item, fake_llm, fake_http, settings)
    assert exc.value.fields["intent"] == "list"

    await ask(db, None, settings, item, exc.value.question,
              exc.value.resume_status, exc.value.confidence, exc.value.fields)
    await handle_answer(FakeMessage(POST), db, settings, FakeBot())

    assert (await db.get_item(_id)).intent == "list"


# --------------------------------------------------------------------------
# 2. research.py's symmetric fix (declared harmless, checked anyway)
# --------------------------------------------------------------------------


async def test_research_clause_coverage_park_carries_intent_news(
    fake_llm, fake_http, settings, monkeypatch
):
    """research.py's raise never had a live bug (every downstream reader
    tests `== "list"`, so NULL and "news" read identically) — this locks in
    the fix made for symmetry, so this raise site is not the one left
    quietly dishonest the next time someone greps for the pattern."""
    import pipeline.stages.research as research_mod
    from pipeline.models import Item, Status as St

    async def one_note(index, query, subject, item, llm, http, s):
        return {"question": query, "claim": "a real finding", "detail": "d",
                "confidence": "high", "sources": ["https://a.example"]}

    monkeypatch.setattr(research_mod, "_research_one", one_note)
    fake_llm.queue({"entity": "burnout", "entity_context": "",
                    "queries": ["q1", "q2", "q3"], "image_query": "img",
                    "clauses": ["the early signs of burnout", "how AI affects it"]})
    fake_llm.queue({"uncovered": ["the early signs of burnout"]})

    item = Item(id=1, source="dm", status=St.TRIAGED, raw_text="x")
    with pytest.raises(NeedsInput) as exc:
        await research(item, fake_llm, fake_http, settings)
    assert exc.value.fields["intent"] == "news"


# --------------------------------------------------------------------------
# 3. anti-recurrence mechanism
# --------------------------------------------------------------------------
#
# A codebase-wide "every NeedsInput's fields must be a superset of the keys
# its enclosing stage's eventual success return produces" check was the
# first design and was rejected (D107): a NeedsInput raised mid-stage has no
# success-return dict to compare against yet, and enumerate_items.py's own
# low-confidence raise deliberately persists a CHEAPER note set (no logos,
# no extraction) than its final return — forcing full symmetry there would
# manufacture a defect, not fix one. compose.py's raise (line ~763, after a
# rebuilt deck fails integrity twice) is excluded for a different, stronger
# reason: by that point `intent` was already durably written at the
# TRIAGED->RESEARCHED transition, long before compose.py ever runs, so there
# is nothing left for that raise to lose.
#
# "intent" is exempt from both arguments. It is not a fetched artifact
# (logos, extracted things, a graded note) that costs a call and might
# legitimately be cheaper or absent depending on how far a stage got — it is
# a VERDICT already fully decided (`plan["intent"]`) before either function
# does anything else. There is no partial-progress excuse for leaving it
# out, in EITHER of the two functions that are ever allowed to decide it.
#
# So the check below is scoped exactly there: every `raise NeedsInput(` found
# by walking the AST of `enumerate_items()` and `research()` — the only two
# functions that ever produce this item's `intent` — must carry it in a
# literal `fields=` dict. Raise-site locations are found mechanically (not a
# hand-typed line/file list); only the SET of two function names being
# scanned, and the single required key, are asserted by hand — the smallest
# contract this check can be built from without re-deriving a third,
# independently-maintained copy of "what each stage returns" (the thing
# REQUIRED_BODY_FIELDS/SLIDE_TYPE_FIELDS/MAX_BODY_ITEMS/BODY_FIELDS already
# proved goes stale in this codebase).
#
# Limitation, stated plainly: this is a literal-dict-shape scan. A future
# raise site that builds `fields` from a variable instead of a dict literal
# defeats it silently — `_raise_field_keysets` raises loudly in that case
# instead of silently passing, which is the strongest static check available
# without executing every branch of both functions (T161's router-side
# `exc.fields.setdefault("intent", ...)` lift is the runtime backstop for
# exactly that gap, and is explicitly out of this task's scope).


def _literal_dict_keys(node: ast.expr | None) -> set[str] | None:
    """String keys of a dict literal, or None if this is not one."""
    if not isinstance(node, ast.Dict):
        return None
    keys: set[str] = set()
    for key in node.keys:
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            keys.add(key.value)
        else:
            return None
    return keys


def _find_function(tree: ast.Module, name: str) -> ast.AST:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"function {name!r} not found — has it been renamed?")


def _raise_field_keysets(path: Path, func_name: str) -> list[set[str]]:
    """Every literal `fields={...}` key set at a `raise NeedsInput(...)`
    found anywhere inside `func_name` (including nested closures)."""
    tree = ast.parse(path.read_text())
    func = _find_function(tree, func_name)
    keysets: list[set[str]] = []
    for node in ast.walk(func):
        if not isinstance(node, ast.Raise) or node.exc is None:
            continue
        call = node.exc
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                and call.func.id == "NeedsInput"):
            continue
        fields_kw = next((kw for kw in call.keywords if kw.arg == "fields"), None)
        if fields_kw is None:
            keysets.append(set())
            continue
        keys = _literal_dict_keys(fields_kw.value)
        assert keys is not None, (
            f"{path.name}:{node.lineno}: raise NeedsInput(...)'s fields= is "
            "not a literal dict — this mechanism cannot verify its keys "
            "statically. Either make it a literal dict, or extend this "
            "check (and say so loudly) rather than let it pass silently."
        )
        keysets.append(keys)
    return keysets


def test_every_needs_input_in_enumerate_items_carries_intent():
    keysets = _raise_field_keysets(SRC / "stages" / "enumerate_items.py",
                                    "enumerate_items")
    assert len(keysets) == 2, (
        "expected exactly the two known raise sites (low-confidence, "
        "clause-coverage) — a new one was added or removed; update this "
        "test's expectation deliberately, don't just bump the number"
    )
    for keys in keysets:
        assert "intent" in keys, (
            "a NeedsInput raised while enumerate_items() is still deciding "
            "intent must carry it in fields, or /post resumes with intent "
            "reverted to NULL (T160, item 238)"
        )


def test_every_needs_input_in_research_carries_intent():
    keysets = _raise_field_keysets(SRC / "stages" / "research.py", "research")
    assert len(keysets) == 1, (
        "expected exactly research()'s one known raise site — update this "
        "test's expectation deliberately if that changed"
    )
    assert "intent" in keysets[0]


def test_a_non_literal_fields_dict_fails_loudly_not_silently(tmp_path):
    """The mechanism's own documented limitation, proven rather than merely
    asserted in a comment: `fields=` built from a variable instead of a dict
    literal must raise, not silently report an empty/wrong key set. A silent
    pass here would mean the check could be defeated by the most ordinary of
    refactors (extracting `fields` to a local before the raise) with nobody
    told."""
    src = (
        "from pipeline.conversation import NeedsInput\n"
        "from pipeline.models import Status\n\n"
        "def enumerate_items(item):\n"
        "    payload = {\"research\": []}\n"
        "    raise NeedsInput('q', resume_status=Status.TRIAGED, fields=payload)\n"
    )
    path = tmp_path / "fake_stage.py"
    path.write_text(src)
    with pytest.raises(AssertionError, match="not a literal dict"):
        _raise_field_keysets(path, "enumerate_items")


def test_compose_raise_is_deliberately_excluded_and_stays_that_way():
    """Documents, mechanically, the boundary of this check: compose.py's
    raise (deck failed integrity twice) is untouched by T160 on purpose — by
    the time it can fire, `intent` was already durably persisted at the
    TRIAGED->RESEARCHED transition. If a future edit ever adds an `intent`
    key there anyway that is harmless, but if this test starts failing
    because the raise now needs OTHER carried state, that is exactly the
    kind of change this whole file exists to make someone stop and reason
    about instead of copy-pasting past."""
    keysets = _raise_field_keysets(SRC / "stages" / "compose.py", "compose")
    assert len(keysets) == 1
    assert keysets[0] == set(), (
        "compose.py's raise was expected to carry nothing (the rejected "
        "deck's own slides/caption/theme must NOT be carried forward, or "
        "the operator's fix-and-resume would resume with the bad deck) — "
        "it now carries something; re-check whether that is deliberate"
    )


# --------------------------------------------------------------------------
# 4. break-what-the-fix-assumes-away
# --------------------------------------------------------------------------


async def test_a_needs_input_with_no_fields_at_all_refuses_post_cleanly(
    db, settings
):
    """compose.py's real raise passes no `fields` kwarg at all (`fields=None`
    -> `{}`). `ask()` must not choke on that, and a subsequent /post must
    refuse — there is nothing gathered to send — rather than crash or
    silently "succeed" with an empty deck."""
    _id, item = await _triaged(db)
    exc = NeedsInput("deck failed integrity twice", resume_status=Status.RESEARCHED)
    assert exc.fields == {}

    await ask(db, None, settings, item, exc.question, exc.resume_status,
              exc.confidence, exc.fields)
    assert (await db.get_item(_id)).status == Status.NEEDS_INPUT.value

    bot = FakeBot()
    action = await handle_answer(FakeMessage(POST), db, settings, bot)
    assert action == "nothing-to-post"
    assert (await db.get_item(_id)).status == Status.NEEDS_INPUT.value
    assert any("nothing to send" in m for m in bot.sent)


async def test_a_double_post_is_a_harmless_no_op(db, settings, fake_llm, fake_http):
    """The first /post moves the item out of NEEDS_INPUT; a second /post
    against the same waiting-item snapshot must not double-transition it or
    silently repeat work."""
    clauses = ["what is jev model"]
    fake_llm.queue({"intent": "list", "count": 4, "subject": "jev model",
                    "queries": ["jev model"], "why": "w", "catalogue": "repos",
                    "clauses": clauses})
    fake_llm.queue({"expansions": []})
    fake_http.respond(200, {"results": [_repo(f"o{i}/jev-model-{i}") for i in range(4)]})
    fake_llm.queue({"uncovered": clauses})

    _id, item = await _triaged(db)
    with pytest.raises(NeedsInput) as exc:
        await enumerate_items(item, fake_llm, fake_http, settings)
    await ask(db, None, settings, item, exc.value.question,
              exc.value.resume_status, exc.value.confidence, exc.value.fields)

    first = await handle_answer(FakeMessage(POST), db, settings, FakeBot())
    assert first == "posting"
    after_first = await db.get_item(_id)
    assert after_first.status == Status.RESEARCHED.value
    assert after_first.intent == "list"

    second = await handle_answer(FakeMessage(POST), db, settings, FakeBot())
    assert second is None, "nothing was waiting -- a stray /post is ordinary intake"
    after_second = await db.get_item(_id)
    assert after_second.status == Status.RESEARCHED.value
    assert after_second.intent == "list", "a no-op reply must not disturb the item"
