import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from pipeline.db import HOLD_CEILING, Database
from pipeline.models import Status


@pytest.fixture
async def db(tmp_path):
    d = await Database(tmp_path / "t.db").connect()
    yield d
    await d.close()


async def test_insert_and_get_roundtrip(db):
    item_id = await db.insert_item(
        source="channel", source_chat_id=-100123, source_msg_id=7, raw_text="hello"
    )
    item = await db.get_item(item_id)
    assert item.status == Status.INGESTED
    assert item.raw_text == "hello"
    assert item.attempts == 0
    assert item.research == [] and item.extracted == {}


async def test_duplicate_source_msg_is_rejected(db):
    """Backfill and restart replay must never create a second copy."""
    first = await db.insert_item(
        source="channel", source_chat_id=-100123, source_msg_id=7, raw_text="a"
    )
    dup = await db.insert_item(
        source="channel", source_chat_id=-100123, source_msg_id=7, raw_text="a"
    )
    assert first is not None
    assert dup is None


async def test_transition_writes_fields_and_event(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.transition(i, Status.TRIAGED, {"triage_score": 8, "triage_reason": "ok"})

    item = await db.get_item(i)
    assert item.status == Status.TRIAGED
    assert item.triage_score == 8

    events = await db.events_for(i)
    assert (events[-1]["from_status"], events[-1]["to_status"]) == ("ingested", "triaged")


async def test_transition_roundtrips_json_columns(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=2, raw_text="x")
    notes = [{"claim": "c", "sources": ["https://a.example/1"]}]
    await db.transition(i, Status.RESEARCHED, {"research": notes})
    assert (await db.get_item(i)).research == notes


async def test_transition_rejects_unknown_column(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=3, raw_text="x")
    with pytest.raises(KeyError):
        await db.transition(i, Status.TRIAGED, {"not_a_column": 1})


async def test_claim_items_respects_next_attempt_at(db):
    """A failing stage must back off, not spin."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=4, raw_text="x")
    await db.record_failure(i, "boom")
    assert await db.claim_items([Status.INGESTED]) == []

    await db.clear_backoff(i)
    claimed = await db.claim_items([Status.INGESTED])
    assert [c.id for c in claimed] == [i]


async def test_record_failure_fails_item_after_max_attempts(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=5, raw_text="x")
    for _ in range(2):
        await db.record_failure(i, "boom", max_attempts=3)
        assert (await db.get_item(i)).status == Status.INGESTED
    await db.record_failure(i, "boom", max_attempts=3)
    item = await db.get_item(i)
    assert item.status == Status.FAILED
    assert item.last_error == "boom"


async def test_record_failure_terminal_skips_retries(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=6, raw_text="x")
    await db.record_failure(i, "instagram 400", terminal=True)
    item = await db.get_item(i)
    assert item.status == Status.FAILED
    assert item.attempts == 1


async def test_transition_clears_prior_failure_state(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=7, raw_text="x")
    await db.record_failure(i, "transient")
    await db.transition(i, Status.TRIAGED)
    item = await db.get_item(i)
    assert item.attempts == 0 and item.last_error is None and item.next_attempt_at is None


async def test_seen_hash_recently_ignores_trivial_edits(db):
    await db.insert_item(
        source="channel", source_chat_id=-1, source_msg_id=1, raw_text="OpenAI blocks Cursor!"
    )
    assert await db.seen_hash_recently("openai   blocks cursor")
    assert not await db.seen_hash_recently("something entirely different")


async def test_max_source_msg_id_drives_backfill(db):
    for msg_id in (4, 9, 2):
        await db.insert_item(
            source="channel", source_chat_id=-100, source_msg_id=msg_id, raw_text="x"
        )
    assert await db.max_source_msg_id(-100) == 9
    assert await db.max_source_msg_id(-999) == 0


async def test_source_domains_dedupes_for_preview(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=8, raw_text="x")
    await db.transition(i, Status.RESEARCHED, {"research": [
        {"sources": ["https://teslarati.com/a", "https://teslarati.com/b"]},
        {"sources": ["https://livemint.com/c"]},
    ]})
    assert (await db.get_item(i)).source_domains == ["teslarati.com", "livemint.com"]


async def test_migration_adds_theme_to_an_existing_database(tmp_path):
    """CREATE TABLE IF NOT EXISTS skips existing tables, so a column added
    later never appears on a live database without an explicit migration.

    Builds the real prior schema — everything except `theme` — rather than a
    toy table, so this exercises the actual upgrade path.
    """
    import re

    import aiosqlite

    from pipeline.db import SCHEMA

    prior = re.sub(r"^\s*theme\s+TEXT,\n", "", SCHEMA, flags=re.MULTILINE)
    assert "theme" not in prior, "prior schema should not declare theme"

    path = tmp_path / "old.db"
    async with aiosqlite.connect(path) as conn:
        await conn.executescript(prior)
        await conn.execute(
            "INSERT INTO items (source, source_chat_id, source_msg_id, created_at,"
            " status, status_updated_at) VALUES ('channel', -1, 1, '2026-01-01', 'ingested', '2026-01-01')"
        )
        await conn.commit()

    db = await Database(path).connect()
    rows = await db.conn.execute_fetchall("PRAGMA table_info(items)")
    assert "theme" in {r["name"] for r in rows}

    # And the pre-existing row survives, readable through the new mapping.
    item = await db.get_item(1)
    assert item is not None and item.theme is None
    await db.close()


# --- one conversation per item, whichever surface it arrived on --------------

async def test_messages_come_back_in_order(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1,
                             raw_text="request")
    await db.add_message(i, "pipeline", "Which framework?", "telegram")
    await db.add_message(i, "operator", "pytorch", "dashboard")

    thread = await db.messages_for(i)
    assert [(m["role"], m["text"]) for m in thread] == [
        ("pipeline", "Which framework?"), ("operator", "pytorch")]


def _other(db):
    return db.insert_item(source="dm", source_chat_id=1, source_msg_id=2,
                          raw_text="other")


async def test_threads_do_not_leak_between_items(db):
    first = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1,
                                 raw_text="request")
    second = await _other(db)
    await db.add_message(first, "operator", "for the first", "dashboard")

    assert len(await db.messages_for(first)) == 1
    assert await db.messages_for(second) == []


async def test_a_telegram_question_and_a_dashboard_answer_share_one_thread(db):
    """The same exchange, so splitting by surface would show each side half."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1,
                             raw_text="request")
    await db.add_message(i, "pipeline", "Which timeframe?", "telegram")
    await db.add_message(i, "operator", "weekly", "dashboard")

    surfaces = {m["surface"] for m in await db.messages_for(i)}
    assert surfaces == {"telegram", "dashboard"}
    assert len(await db.messages_for(i)) == 2


async def test_status_counts_groups_the_queue(db):
    for n, status in enumerate((Status.AWAITING_APPROVAL, Status.AWAITING_APPROVAL,
                                Status.FAILED), start=1):
        i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=n,
                                 raw_text="x")
        await db.transition(i, status)

    counts = await db.status_counts()
    assert counts[Status.AWAITING_APPROVAL.value] == 2
    assert counts[Status.FAILED.value] == 1


async def test_status_updated_at_is_readable_from_the_item(db):
    """A real column that was missing from the dataclass, so anything reading
    it off an Item rather than straight out of SQL raised AttributeError."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1,
                             raw_text="request")
    assert (await db.get_item(i)).status_updated_at

    await db.transition(i, Status.TRIAGED)
    assert (await db.get_item(i)).status_updated_at


# --- priority ---------------------------------------------------------------
#
# The queue was strictly ORDER BY id, so an urgent request sat behind every
# older one. Priority defaults to 0 so an untouched queue is unchanged.

async def _queued(db, n):
    ids = []
    for k in range(n):
        i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=k,
                                 raw_text=f"request {k}")
        ids.append(i)
    return ids


CLAIMABLE = (Status.INGESTED,)


async def test_an_untouched_queue_is_still_oldest_first(db):
    ids = await _queued(db, 4)
    assert [i.id for i in await db.claim_items(CLAIMABLE, limit=10)] == ids


async def test_a_bumped_item_jumps_the_whole_line(db):
    ids = await _queued(db, 4)
    await db.set_priority(ids[-1], 1)

    order = [i.id for i in await db.claim_items(CLAIMABLE, limit=10)]
    assert order[0] == ids[-1]
    assert order[1:] == ids[:-1], "everything else keeps its order"


async def test_a_lowered_item_goes_to_the_back(db):
    ids = await _queued(db, 4)
    await db.set_priority(ids[0], -1)

    order = [i.id for i in await db.claim_items(CLAIMABLE, limit=10)]
    assert order[-1] == ids[0]


async def test_higher_priority_wins_and_ties_break_by_age(db):
    ids = await _queued(db, 5)
    await db.set_priority(ids[3], 5)
    await db.set_priority(ids[4], 2)
    await db.set_priority(ids[1], 2)

    order = [i.id for i in await db.claim_items(CLAIMABLE, limit=10)]
    assert order[0] == ids[3]
    assert order[1:3] == [ids[1], ids[4]], "same priority, older first"


async def test_priority_survives_a_reload(db):
    ids = await _queued(db, 2)
    await db.set_priority(ids[0], 3)
    assert (await db.get_item(ids[0])).priority == 3


async def test_priority_does_not_override_backoff(db):
    """A bumped item that is failing must not be retried in a tight loop."""
    ids = await _queued(db, 2)
    await db.set_priority(ids[0], 9)
    await db.defer(ids[0], 3600, "provider down")

    assert [i.id for i in await db.claim_items(CLAIMABLE, limit=10)] == [ids[1]]


async def test_priority_does_not_resurrect_a_halted_item(db):
    """Bumping something awaiting approval must not push it past the human."""
    ids = await _queued(db, 2)
    await db.transition(ids[0], Status.AWAITING_APPROVAL)
    await db.set_priority(ids[0], 9)

    assert [i.id for i in await db.claim_items(CLAIMABLE, limit=10)] == [ids[1]]


# --- T185: db.hold() -- a hold is not a failure ------------------------------
#
# The killer (D153): record_failure's minutes curve gave a starved item three
# minutes total before FAILED. `hold()` is the separate, hours-scale mechanism
# for TooEarly, on its own `holds` counter that never touches `attempts`.

async def test_holds_defaults_to_zero_on_insert(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    assert (await db.get_item(i)).holds == 0


async def test_record_failure_minutes_curve_is_pinned(db):
    """AC2: a plain Retryable's backoff must stay byte-identical to before
    T185 -- pinned against a real clock, not the (possibly mutated)
    HOLD_BACKOFF_BASE constant, so a future accidental import of that
    constant into record_failure would still be caught here."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")

    before = datetime.now(timezone.utc)
    await db.record_failure(i, "boom", max_attempts=5)
    after = datetime.now(timezone.utc)
    next_at = datetime.fromisoformat((await db.get_item(i)).next_attempt_at)
    assert before + timedelta(minutes=1) <= next_at <= after + timedelta(minutes=1)

    before = datetime.now(timezone.utc)
    await db.record_failure(i, "boom", max_attempts=5)
    after = datetime.now(timezone.utc)
    next_at = datetime.fromisoformat((await db.get_item(i)).next_attempt_at)
    assert before + timedelta(minutes=2) <= next_at <= after + timedelta(minutes=2)


async def test_hold_backs_off_in_hours_not_minutes(db):
    """D165's own figure, hardcoded here rather than imported from
    HOLD_BACKOFF_BASE -- a test that computed its expectation from the same
    constant it is meant to police could not catch that constant being
    wrong."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")

    before = datetime.now(timezone.utc)
    await db.hold(i, "too early")
    after = datetime.now(timezone.utc)

    next_at = datetime.fromisoformat((await db.get_item(i)).next_attempt_at)
    assert before + timedelta(hours=2) <= next_at <= after + timedelta(hours=2)
    assert next_at > after + timedelta(minutes=30), "nowhere near record_failure's curve"


async def test_hold_does_not_touch_attempts(db):
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.hold(i, "too early")
    item = await db.get_item(i)
    assert item.holds == 1
    assert item.attempts == 0


async def test_hold_and_attempts_are_independent_counters(db):
    """D172/D176: a fixture whose two compared quantities are EQUAL cannot
    prove they are separate. Two record_failures (attempts=2) against one
    hold (holds=1) so the values genuinely differ."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.record_failure(i, "transient a", max_attempts=5)
    await db.record_failure(i, "transient b", max_attempts=5)
    await db.hold(i, "too early")

    item = await db.get_item(i)
    assert item.attempts == 2
    assert item.holds == 1
    assert item.attempts != item.holds


async def test_hold_returns_the_post_increment_count(db):
    """T186's contract: hold() returns the true stored count, not a stale
    read -- the caller can trust it without a follow-up query."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    assert await db.hold(i, "e1") == 1
    assert await db.hold(i, "e2") == 2


async def test_hold_keeps_doubling_past_the_ceiling_without_refusing(db):
    """HOLD_CEILING is the CALLER's cutoff (T186), not hold()'s own: this
    method must hold unconditionally so the ceiling decision can live
    entirely at the raise site. Proven past HOLD_CEILING=2 by a third call
    still returning a sane, further-doubled delay rather than refusing or
    crashing."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")

    for n, expected_hours in enumerate((2, 4, 8), start=1):
        before = datetime.now(timezone.utc)
        new_holds = await db.hold(i, f"attempt {n}")
        after = datetime.now(timezone.utc)
        assert new_holds == n
        next_at = datetime.fromisoformat((await db.get_item(i)).next_attempt_at)
        assert before + timedelta(hours=expected_hours) <= next_at <= after + timedelta(
            hours=expected_hours
        )
    assert HOLD_CEILING == 2, "D165: two holds, not three -- the third above is past it"


async def test_concurrent_holds_on_the_same_item_both_count(db):
    """The atomic increment's whole point: `holds = holds + 1` inside the
    UPDATE, not record_failure's read-then-write, so two holds racing on one
    item cannot lose an update."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await asyncio.gather(db.hold(i, "race a"), db.hold(i, "race b"))
    assert (await db.get_item(i)).holds == 2


async def test_holds_survives_a_successful_transition(db):
    """T185 AC3: `holds` is deliberately absent from transition()'s own
    hardcoded reset list (unlike `attempts`) -- an ordinary stage advance
    that does not mention `holds` in its fields must leave it untouched."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.transition(i, Status.TRIAGED)
    await db.hold(i, "too early")
    assert (await db.get_item(i)).holds == 1

    await db.transition(i, Status.RESEARCHED, {"brief": None})
    item = await db.get_item(i)
    assert item.holds == 1, "an ordinary transition must not silently zero holds"
    assert item.attempts == 0, "attempts still resets to 0, as always"


async def test_hold_then_requeue_then_hold_again(db):
    """A held item requeued back to TRIAGED gets a genuinely fresh budget,
    not a count that keeps accumulating across unrelated research attempts."""
    from pipeline.requeue import requeue

    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.transition(i, Status.TRIAGED)
    await db.hold(i, "too early")
    await db.hold(i, "still too early")
    assert (await db.get_item(i)).holds == 2

    await requeue(db, i, Status.TRIAGED)
    assert (await db.get_item(i)).holds == 0, "requeue to TRIAGED zeroes the budget"

    before = datetime.now(timezone.utc)
    new_holds = await db.hold(i, "too early again")
    after = datetime.now(timezone.utc)
    assert new_holds == 1, "the fresh hold starts counting from zero, not from 2"
    next_at = datetime.fromisoformat((await db.get_item(i)).next_attempt_at)
    assert before + timedelta(hours=2) <= next_at <= after + timedelta(hours=2)


async def test_hold_writes_a_timezone_aware_next_attempt_at(db):
    """UTC has no DST transitions, so the only real hazard here is a future
    accidental switch to a naive `datetime.now()`: claim_items compares
    `next_attempt_at` as a STRING against `now_iso()`'s tz-aware format, and
    a naive string is a lexical PREFIX of the aware one at the same instant
    -- it would sort as earlier and let a held item through before its time."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.hold(i, "too early")
    next_at = (await db.get_item(i)).next_attempt_at
    assert next_at.endswith("+00:00"), "must be tz-aware like now_iso(), not naive local time"


async def test_hold_excludes_the_item_from_claim_items_until_it_resumes(db):
    """AC4: a held item stays in TRIAGED (never NEEDS_INPUT -- see
    conversation.py's own halting rule) so it is claimable again unaided,
    the moment its own backoff passes -- exactly like an ordinary
    record_failure backoff, via the same `next_attempt_at` column and the
    same `idx_items_status` index."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.transition(i, Status.TRIAGED)
    await db.hold(i, "too early")

    assert (await db.get_item(i)).status == Status.TRIAGED, "not NEEDS_INPUT"
    assert await db.claim_items([Status.TRIAGED]) == [], "excluded while held"

    await db.clear_backoff(i)
    claimed = await db.claim_items([Status.TRIAGED])
    assert [c.id for c in claimed] == [i], "resumes unaided once next_attempt_at passes"


async def test_hold_truncates_a_long_error_like_record_failure_does(db):
    """Same 2000-char cap as record_failure (D166 -- last_error reaches the
    dashboard via esc()) -- a hold must not widen that surface."""
    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.hold(i, "x" * 5000)
    assert len((await db.get_item(i)).last_error) == 2000


async def test_hold_on_a_nonexistent_item_id_is_a_no_op(db):
    assert await db.hold(999999, "ghost") == 0
    assert await db.get_item(999999) is None


async def test_migration_adds_holds_to_an_existing_database(tmp_path):
    """Same shape as test_migration_adds_theme_to_an_existing_database above:
    build the real prior schema (everything except `holds`) and confirm the
    upgrade path, not a toy table."""
    import re

    import aiosqlite

    from pipeline.db import SCHEMA

    prior = re.sub(
        r"^\s*-- A `TooEarly`.*\n(?:\s*--.*\n)*\s*holds\s+INTEGER NOT NULL DEFAULT 0,\n",
        "", SCHEMA, flags=re.MULTILINE,
    )
    assert "holds" not in prior, "prior schema should not declare holds"

    path = tmp_path / "old.db"
    async with aiosqlite.connect(path) as conn:
        await conn.executescript(prior)
        await conn.execute(
            "INSERT INTO items (source, source_chat_id, source_msg_id, created_at,"
            " status, status_updated_at) VALUES"
            " ('channel', -1, 1, '2026-01-01', 'ingested', '2026-01-01')"
        )
        await conn.commit()

    upgraded = await Database(path).connect()
    rows = await upgraded.conn.execute_fetchall("PRAGMA table_info(items)")
    assert "holds" in {r["name"] for r in rows}

    # The pre-existing row reads holds=0 -- factually true, it has been held
    # zero times, so no data migration is needed on top of the schema one.
    item = await upgraded.get_item(1)
    assert item is not None and item.holds == 0
    await upgraded.close()
