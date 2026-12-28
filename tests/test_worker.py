import asyncio

from pipeline.errors import Recompose, Retryable, Retryforever, Terminal
from pipeline.models import Status
from pipeline.worker import MAX_RECOMPOSES, Worker, recomposes_in_a_row


async def _seed(db, status=Status.INGESTED, msg_id=1, **fields):
    i = await db.insert_item(
        source="dm", source_chat_id=1, source_msg_id=msg_id, raw_text="x"
    )
    if status != Status.INGESTED or fields:
        await db.transition(i, status, fields or None)
    return i


async def test_worker_advances_through_registered_stage(db):
    i = await _seed(db)
    stages = {Status.INGESTED: (lambda item: {"triage_score": 9}, Status.TRIAGED)}
    assert await Worker(db, stages).tick() == 1

    item = await db.get_item(i)
    assert item.status == Status.TRIAGED and item.triage_score == 9


async def test_worker_supports_async_handlers(db):
    i = await _seed(db)

    async def handler(item):
        return {"triage_score": 7}

    await Worker(db, {Status.INGESTED: (handler, Status.TRIAGED)}).tick()
    assert (await db.get_item(i)).triage_score == 7


async def test_handler_can_override_next_status(db):
    """Triage uses this to route low scores to DROPPED instead of TRIAGED."""
    i = await _seed(db)
    stages = {Status.INGESTED: (
        lambda item: {"triage_score": 2, "_next": Status.DROPPED}, Status.TRIAGED
    )}
    await Worker(db, stages).tick()
    assert (await db.get_item(i)).status == Status.DROPPED


async def test_worker_never_advances_awaiting_approval(db):
    """The human gate is enforced by the state machine, not by a check.

    Even handed a registry that wrongly contains AWAITING_APPROVAL, the worker
    must refuse to act on it.
    """
    i = await _seed(db, Status.AWAITING_APPROVAL, msg_id=2)
    sabotage = {Status.AWAITING_APPROVAL: (lambda item: {}, Status.PUBLISHED)}

    assert await Worker(db, sabotage).tick() == 0
    assert (await db.get_item(i)).status == Status.AWAITING_APPROVAL


async def test_terminal_error_fails_immediately_without_retrying(db):
    i = await _seed(db, msg_id=3)

    def boom(item):
        raise Terminal("instagram 400")

    await Worker(db, {Status.INGESTED: (boom, Status.TRIAGED)}).tick()
    item = await db.get_item(i)
    assert item.status == Status.FAILED
    assert item.attempts == 1, "terminal errors must not consume three attempts"


async def test_retryable_error_backs_off_then_fails_after_max_attempts(db):
    i = await _seed(db, msg_id=4)

    def boom(item):
        raise Retryable("ollama gibberish")

    worker = Worker(db, {Status.INGESTED: (boom, Status.TRIAGED)}, max_attempts=3)
    for _ in range(3):
        await db.clear_backoff(i)
        await worker.tick()

    assert (await db.get_item(i)).status == Status.FAILED


async def test_retryforever_defers_without_consuming_attempts(db):
    """Ollama being down must never eventually mark items failed."""
    i = await _seed(db, msg_id=5)

    def boom(item):
        raise Retryforever("ollama unreachable")

    worker = Worker(db, {Status.INGESTED: (boom, Status.TRIAGED)}, max_attempts=3)
    for _ in range(5):
        await db.clear_backoff(i)
        await worker.tick()

    item = await db.get_item(i)
    assert item.status == Status.INGESTED
    assert item.attempts == 0


async def test_unclassified_exception_is_treated_as_retryable(db):
    i = await _seed(db, msg_id=6)

    def boom(item):
        raise ValueError("surprise")

    await Worker(db, {Status.INGESTED: (boom, Status.TRIAGED)}).tick()
    item = await db.get_item(i)
    assert item.status == Status.INGESTED
    assert item.attempts == 1
    assert "ValueError" in item.last_error


async def test_recompose_routes_back_to_composed_with_a_note(db):
    i = await _seed(db, Status.RENDERED, msg_id=7, brief="THE BRIEF")

    def boom(item):
        raise Recompose(2, "bullets overflow")

    await Worker(db, {Status.RENDERED: (boom, Status.AWAITING_APPROVAL)}).tick()
    item = await db.get_item(i)
    assert item.status == Status.SYNTHESIZED
    assert "Slide 3" in item.regen_note
    assert item.brief == "THE BRIEF", "research must survive a recompose"


async def test_recompose_gives_up_after_the_cap_and_alerts(db):
    """T371: a slide that never fits used to bounce forever (item 574: 288
    times); after MAX_RECOMPOSES rewrites the item fails and the operator hears."""
    i = await _seed(db, Status.RESEARCHED, msg_id=9)
    await db.transition(i, Status.SYNTHESIZED)
    alerted = []

    async def on_failure(item, reason):
        alerted.append(reason)

    def boom(item):
        raise Recompose(0, "too long")

    worker = Worker(db, {Status.SYNTHESIZED: (lambda item: {}, Status.COMPOSED),
                         Status.COMPOSED: (boom, Status.RENDERED)},
                    on_failure=on_failure)
    for _ in range(MAX_RECOMPOSES):
        await worker.tick()  # compose
        await worker.tick()  # render -> recompose
        assert (await db.get_item(i)).status == Status.SYNTHESIZED
    assert alerted == []

    await worker.tick()
    await worker.tick()
    item = await db.get_item(i)
    assert item.status == Status.FAILED
    assert alerted and f"after {MAX_RECOMPOSES} rewrites" in alerted[0]


def test_a_regenerate_starts_the_recompose_count_again():
    loop = [{"from_status": "composed", "to_status": "synthesized"},
            {"from_status": "synthesized", "to_status": "composed"}] * 3
    regen = [{"from_status": "awaiting_approval", "to_status": "synthesized"}]
    assert recomposes_in_a_row(loop) == 3
    assert recomposes_in_a_row(loop + regen + loop[:2]) == 1


async def test_failure_notification_fires_only_on_final_failure(db):
    i = await _seed(db, msg_id=8)
    alerted = []

    async def on_failure(item, reason):
        alerted.append((item.id, reason))

    def boom(item):
        raise Retryable("nope")

    worker = Worker(db, {Status.INGESTED: (boom, Status.TRIAGED)},
                    max_attempts=2, on_failure=on_failure)
    await worker.tick()
    assert alerted == [], "no alert while retries remain"

    await db.clear_backoff(i)
    await worker.tick()
    assert len(alerted) == 1 and alerted[0][0] == i


async def test_tick_processes_a_batch_and_isolates_failures(db):
    good = await _seed(db, msg_id=10)
    bad = await _seed(db, msg_id=11)

    def handler(item):
        if item.id == bad:
            raise Retryable("only this one")
        return {"triage_score": 5}

    await Worker(db, {Status.INGESTED: (handler, Status.TRIAGED)}, batch=5).tick()

    assert (await db.get_item(good)).status == Status.TRIAGED
    assert (await db.get_item(bad)).status == Status.INGESTED


# --- publishing must not queue behind research ------------------------------
#
# tick() gathers its whole batch before it can claim again, so one slow compose
# call — the free tier has stretched one to 983 seconds — blocked every
# approved item behind it. Two approvals sat untouched while item 91 composed.

async def test_the_fast_loop_ignores_research_stages(db):
    ran = []

    async def slow(item):
        ran.append(item.id)
        return {}

    stages = {
        Status.INGESTED: (slow, Status.EXTRACTED),
        Status.APPROVED: (slow, Status.PUBLISHING),
    }
    worker = Worker(db, stages)

    research_item = await db.insert_item(source="dm", source_chat_id=1,
                                         source_msg_id=1, raw_text="x")
    approved = await db.insert_item(source="dm", source_chat_id=1,
                                    source_msg_id=2, raw_text="y")
    await db.transition(approved, Status.APPROVED)

    assert await worker.tick(only=worker.FAST_STAGES) == 1
    assert ran == [approved], "the fast loop must not pick up research work"
    assert research_item not in ran


async def test_the_slow_loop_leaves_publishing_alone(db):
    ran = []

    async def stage(item):
        ran.append(item.id)
        return {}

    stages = {
        Status.INGESTED: (stage, Status.EXTRACTED),
        Status.APPROVED: (stage, Status.PUBLISHING),
    }
    worker = Worker(db, stages)

    fresh = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1,
                                 raw_text="x")
    approved = await db.insert_item(source="dm", source_chat_id=1,
                                    source_msg_id=2, raw_text="y")
    await db.transition(approved, Status.APPROVED)

    only = frozenset(worker.stages) - worker.FAST_STAGES
    assert await worker.tick(only=only) == 1
    assert ran == [fresh]


async def test_a_stalled_research_item_does_not_hold_up_an_approval(db):
    """The reported symptom: approve two posts, nothing happens."""
    import asyncio

    started = asyncio.Event()
    release = asyncio.Event()
    published = []

    async def never_finishes(item):
        started.set()
        await release.wait()
        return {}

    async def publish(item):
        published.append(item.id)
        return {}

    stages = {
        Status.INGESTED: (never_finishes, Status.EXTRACTED),
        Status.APPROVED: (publish, Status.PUBLISHING),
    }
    worker = Worker(db, stages)

    await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1,
                         raw_text="slow research")
    approved = await db.insert_item(source="dm", source_chat_id=1,
                                    source_msg_id=2, raw_text="approved post")
    await db.transition(approved, Status.APPROVED)

    only = frozenset(worker.stages) - worker.FAST_STAGES
    slow_tick = asyncio.create_task(worker.tick(only=only))
    await started.wait()

    # The slow tick is mid-flight and will not return. Publishing must still go.
    assert await worker.tick(only=worker.FAST_STAGES) == 1
    assert published == [approved]

    release.set()
    await slow_tick


async def test_config_fault_defers_without_consuming_attempts(db):
    """T259/D235: a missing model is the setup's fault, never the item's."""
    from pipeline.errors import ConfigFault

    i = await _seed(db, msg_id=50)

    def boom(item):
        raise ConfigFault("ollama has no model")

    worker = Worker(db, {Status.INGESTED: (boom, Status.TRIAGED)}, max_attempts=3)
    for _ in range(5):
        await db.clear_backoff(i)
        await worker.tick()

    item = await db.get_item(i)
    assert item.status == Status.INGESTED
    assert item.attempts == 0
    assert "ollama has no model" in item.last_error


async def test_retryforever_carries_its_own_delay(db):
    from datetime import datetime, timezone
    i = await _seed(db, msg_id=70)
    j = await _seed(db, msg_id=71)

    def long(item):
        raise Retryforever("throttled", retry_after_s=7200)

    def plain(item):
        raise Retryforever("down")

    await Worker(db, {Status.INGESTED: (long, Status.TRIAGED)}, batch=1).tick()
    await Worker(db, {Status.INGESTED: (plain, Status.TRIAGED)}, batch=1).tick()
    now = datetime.now(timezone.utc)
    waits = {}
    for n in (i, j):
        it = await db.get_item(n)
        waits[n] = (datetime.fromisoformat(it.next_attempt_at) - now).total_seconds()
        assert it.attempts == 0
    assert max(waits.values()) > 7000 and min(waits.values()) < 120


# ------------------------------------------------- T301: _detail and _after hooks


async def test_stage_detail_lands_on_the_event_row(db):
    i = await _seed(db, msg_id=20)
    stages = {Status.INGESTED: (lambda item: {"triage_score": 1, "_detail": "one-liner"}, Status.TRIAGED)}
    await Worker(db, stages).tick()
    events = await db.events_for(i)
    assert events[-1]["to_status"] == "triaged" and events[-1]["detail"] == "one-liner"
    assert (await db.get_item(i)).triage_score == 1  # the control keys are never columns


async def test_after_hook_runs_once_the_transition_has_committed(db):
    i = await _seed(db, msg_id=21)
    seen = []

    async def after():
        seen.append((await db.get_item(i)).status)

    stages = {Status.INGESTED: (lambda item: {"_after": after}, Status.TRIAGED)}
    await Worker(db, stages).tick()
    assert seen == [Status.TRIAGED]


async def test_a_failing_after_hook_does_not_fail_or_retry_the_stage(db):
    i = await _seed(db, msg_id=22)
    calls = []

    def handler(item):
        calls.append(1)
        return {"_after": boom}

    async def boom():
        raise RuntimeError("telegram is down")

    await Worker(db, {Status.INGESTED: (handler, Status.TRIAGED)}).tick()
    item = await db.get_item(i)
    assert item.status == Status.TRIAGED and item.attempts == 0 and item.last_error is None
    assert calls == [1]


# ------------------------------------------ a slow item must not hold the others


async def _add(db, n) -> int:
    return await db.insert_item(source="c", source_chat_id=-1, source_msg_id=n, raw_text=str(n))


async def _until(condition):
    for _ in range(400):
        if condition():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("never happened")


async def _stopped(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_ready_items_move_on_while_one_is_slow(db):
    """Item 1928 waited 19 of its 24 minutes for another item's screenshots."""
    slow = await _add(db, 1)
    gate, ran = asyncio.Event(), []

    async def first(item):
        ran.append(item.id)
        if item.id == slow:
            await gate.wait()
        return {}

    async def second(item):
        ran.append(-item.id)
        return {}

    worker = Worker(db, {Status.INGESTED: (first, Status.EXTRACTED),
                         Status.EXTRACTED: (second, Status.AWAITING_APPROVAL)})
    loop = asyncio.create_task(worker.run_slow(0.01))
    await _until(lambda: slow in ran)
    late = await _add(db, 2)  # arrives after the slow one has started
    await _until(lambda: -late in ran)
    assert ran.count(slow) == 1, "an item in progress must not be started again"
    gate.set()
    await _until(lambda: -slow in ran)
    await _stopped(loop)


async def test_no_more_than_a_batch_runs_at_once(db):
    for n in range(6):
        await _add(db, n)
    gate, now, most, done = asyncio.Event(), 0, 0, []

    async def stage(item):
        nonlocal now, most
        now += 1
        most = max(most, now)
        await gate.wait()
        now -= 1
        done.append(item.id)
        return {}

    worker = Worker(db, {Status.INGESTED: (stage, Status.AWAITING_APPROVAL)}, batch=3)
    loop = asyncio.create_task(worker.run_slow(0.01))
    await _until(lambda: now == 3)
    await asyncio.sleep(0.05)
    assert most == 3
    gate.set()
    await _until(lambda: len(done) == 6)
    assert most == 3 and len(set(done)) == 6
    await _stopped(loop)


async def test_a_shutdown_stops_the_items_in_progress(db):
    item_id = await _add(db, 1)
    state = []

    async def stage(item):
        state.append("started")
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            state.append("cancelled")
            raise

    worker = Worker(db, {Status.INGESTED: (stage, Status.EXTRACTED)})
    loop = asyncio.create_task(worker.run_slow(0.01))
    await _until(lambda: state)
    await _stopped(loop)
    assert state == ["started", "cancelled"]
    item = await db.get_item(item_id)
    assert item.status == Status.INGESTED and item.attempts == 0


async def test_the_loop_survives_a_database_error(db, monkeypatch):
    await _add(db, 1)
    real, calls, ran = db.claim_items, [], []

    async def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return await real(*a, **k)

    monkeypatch.setattr(db, "claim_items", flaky)

    async def stage(item):
        ran.append(item.id)
        return {}

    worker = Worker(db, {Status.INGESTED: (stage, Status.AWAITING_APPROVAL)})
    loop = asyncio.create_task(worker.run_slow(0.01))
    await _until(lambda: ran)
    await _stopped(loop)
