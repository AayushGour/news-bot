"""Registry completeness and digest.

The registry test is the one that stops items disappearing forever: a status
with no registered stage is claimed by nobody and silently sits until someone
notices weeks later.
"""

import dataclasses
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from pipeline.__main__ import build_stage_registry, missing_statuses
from pipeline.digest import build_digest, make_failure_notifier, send_digest
from pipeline.models import WORKER_HALTS, Status


def _registry(db, settings):
    return build_stage_registry(
        db=db, llm=object(), http=object(), settings=settings, bot=object()
    )


async def test_registry_covers_every_worker_status(db, settings):
    registry = _registry(db, settings)
    assert missing_statuses(registry) == set(), "a status with no stage strands items"


async def test_registry_excludes_the_human_gate(db, settings):
    """Only the approval bot may move an item out of AWAITING_APPROVAL."""
    assert Status.AWAITING_APPROVAL not in _registry(db, settings)


async def test_registry_excludes_all_terminal_statuses(db, settings):
    registry = _registry(db, settings)
    for status in WORKER_HALTS:
        assert status not in registry


async def test_registry_next_statuses_form_the_expected_chain(db, settings):
    registry = _registry(db, settings)
    chain = {status: nxt for status, (_, nxt) in registry.items()}

    # Extraction precedes triage so triage can read image content.
    assert chain[Status.INGESTED] == Status.EXTRACTED
    assert chain[Status.EXTRACTED] == Status.TRIAGED
    assert chain[Status.TRIAGED] == Status.RESEARCHED
    assert chain[Status.RESEARCHED] == Status.SYNTHESIZED
    assert chain[Status.SYNTHESIZED] == Status.COMPOSED
    assert chain[Status.COMPOSED] == Status.RENDERED
    assert chain[Status.RENDERED] == Status.AWAITING_APPROVAL
    assert chain[Status.APPROVED] == Status.PUBLISHING
    assert chain[Status.PUBLISHING] == Status.PUBLISHED


async def test_revision_statuses_are_wired_correctly(db, settings):
    """T301: REVISION_REQUESTED has a stage; REVISION_CONFIRM is a human gate with none."""
    from pipeline.requeue import TARGETS

    registry = _registry(db, settings)
    assert registry[Status.REVISION_REQUESTED][1] == Status.COMPOSED
    assert Status.REVISION_REQUESTED not in WORKER_HALTS
    assert Status.REVISION_CONFIRM in WORKER_HALTS and Status.REVISION_CONFIRM not in registry
    assert Status.REVISION_REQUESTED.value not in TARGETS and Status.REVISION_CONFIRM.value not in TARGETS


def test_missing_statuses_detects_a_gap():
    assert Status.COMPOSED in missing_statuses({Status.INGESTED: (None, None)})


# --------------------------------------------------------------------- digest


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append(text)
        return SimpleNamespace(message_id=1)


async def _seed(db, status, msg_id, **fields):
    i = await db.insert_item(source="channel", source_chat_id=-100,
                             source_msg_id=msg_id, raw_text="some news text")
    if status != Status.INGESTED:
        await db.transition(i, status, fields or None)
    return i


async def test_digest_counts_each_outcome(db, settings):
    await _seed(db, Status.DROPPED, 1, triage_reason="no verifiable claim")
    await _seed(db, Status.DROPPED, 2, triage_reason="near-duplicate")
    await _seed(db, Status.AWAITING_APPROVAL, 3)
    await _seed(db, Status.FAILED, 4)

    text = await build_digest(db)

    assert "seen: 4" in text
    assert "dropped at triage: 2" in text
    assert "failed: 1" in text
    assert "awaiting your approval: 1" in text


async def test_digest_counts_revision_confirm_as_waiting(db, settings):
    """A plan awaiting the operator's Yes/No is waiting on them like an approval."""
    await _seed(db, Status.AWAITING_APPROVAL, 1)
    await _seed(db, Status.REVISION_CONFIRM, 2)
    await _seed(db, Status.REVISION_CONFIRM, 3)
    assert "awaiting your approval: 3" in await build_digest(db)


async def test_digest_lists_drop_reasons(db, settings):
    """Without this, a mis-tuned threshold looks identical to a quiet channel."""
    await _seed(db, Status.DROPPED, 1, triage_reason="no verifiable claim")
    assert "no verifiable claim" in await build_digest(db)


async def _aged(db, status, msg_id, days):
    """An item that entered ``status`` ``days`` days ago."""
    i = await _seed(db, status, msg_id)
    when = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    await db.conn.execute("UPDATE items SET status_updated_at=? WHERE id=?", (when, i))
    await db.conn.commit()
    return i


async def test_digest_names_previews_that_expire_within_three_days(db):
    soon = await _aged(db, Status.AWAITING_APPROVAL, 1, 28)   # 2 days left of 30
    soonest = await _aged(db, Status.AWAITING_APPROVAL, 2, 29.5)
    await _aged(db, Status.AWAITING_APPROVAL, 3, 10)          # 20 days left
    text = await build_digest(db, awaiting_max_days=30)
    assert f"2 previews expire within 3 days: #{soon}, #{soonest}" in text


async def test_digest_expiry_line_is_singular_for_one(db):
    i = await _aged(db, Status.AWAITING_APPROVAL, 1, 29)
    assert f"1 preview expires within 3 days: #{i}" in await build_digest(db, awaiting_max_days=30)


async def test_digest_has_no_expiry_line_when_retention_is_off(db):
    await _aged(db, Status.AWAITING_APPROVAL, 1, 400)
    assert "expire" not in await build_digest(db, awaiting_max_days=0)
    assert "expire" not in await build_digest(db)


async def test_digest_has_no_expiry_line_when_nothing_is_close(db):
    await _aged(db, Status.AWAITING_APPROVAL, 1, 5)
    await _aged(db, Status.APPROVED, 2, 29)  # only previews expire
    assert "expire" not in await build_digest(db, awaiting_max_days=30)


async def test_digest_expiry_line_stays_short_with_many_previews(db):
    for n in range(1, 16):
        await _aged(db, Status.AWAITING_APPROVAL, n, 29)
    line = next(ln for ln in (await build_digest(db, awaiting_max_days=30)).splitlines()
                if "expire" in ln)
    assert line.startswith("15 previews expire within 3 days") and line.count("#") == 10
    assert line.endswith("and 5 more")


@pytest.mark.parametrize("flag", [{"retention_enabled": False}, {"retention_dry_run": True}])
async def test_send_digest_has_no_expiry_line_when_retention_will_not_reject(db, settings, flag):
    """Retention off, or a dry run: nothing is auto-rejected, so there is nothing to warn about."""
    await _aged(db, Status.AWAITING_APPROVAL, 1, settings.awaiting_approval_max_days - 1)
    text = await send_digest(FakeBot(), db, dataclasses.replace(settings, **flag))
    assert "expire" not in text


async def test_digest_expiry_line_names_exactly_ten_without_a_more_suffix(db):
    for n in range(1, 11):
        await _aged(db, Status.AWAITING_APPROVAL, n, 29)
    line = next(ln for ln in (await build_digest(db, awaiting_max_days=30)).splitlines()
                if "expire" in ln)
    assert line.count("#") == 10 and "more" not in line


async def test_send_digest_takes_the_limit_from_the_retention_setting(db, settings):
    await _aged(db, Status.AWAITING_APPROVAL, 1, settings.awaiting_approval_max_days - 1)
    bot = FakeBot()
    assert "within 3 days" in await send_digest(bot, db, settings)


async def test_digest_is_sent_to_the_operator(db, settings):
    bot = FakeBot()
    await send_digest(bot, db, settings)
    assert len(bot.sent) == 1


async def test_failure_notifier_includes_reason_and_source_text(db, settings):
    bot = FakeBot()
    notify = make_failure_notifier(bot, settings)
    i = await _seed(db, Status.FAILED, 9)

    await notify(await db.get_item(i), "Retryable: ollama gibberish")

    assert "ollama gibberish" in bot.sent[0]
    assert "some news text" in bot.sent[0]


# ------------------------------------------------- listener supervision


class FlakyTelethon:
    """Disconnects after each run, the way a real network drop behaves."""

    def __init__(self, drops: int):
        self.drops = drops
        self.connects = 0
        self._connected = False

    def is_connected(self):
        return self._connected

    async def connect(self):
        self.connects += 1
        self._connected = True

    async def run_until_disconnected(self):
        self._connected = False
        if self.drops <= 0:
            raise AssertionError("supervisor kept reconnecting past the test bound")
        self.drops -= 1


class CountingListener:
    def __init__(self):
        self.backfills = 0

    async def backfill(self, limit=None):
        self.backfills += 1
        return 2


async def test_supervisor_reconnects_and_rebackfills_after_a_drop(monkeypatch):
    """Regression: Telethon gave up after 5 attempts, its task ended, and the
    process stayed alive silently deaf to the channel for over an hour."""
    import asyncio

    from pipeline import __main__ as main_mod

    monkeypatch.setattr(main_mod, "LISTENER_RETRY_S", 0.01)
    stop = asyncio.Event()
    client, listener = FlakyTelethon(drops=3), CountingListener()

    task = asyncio.create_task(main_mod.supervise_listener(client, listener, stop))
    await asyncio.sleep(0.2)
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    assert client.connects >= 3, "each drop must trigger a reconnect"
    assert listener.backfills >= 3, "every reconnect must re-backfill"


async def test_supervisor_survives_an_exception_and_keeps_going(monkeypatch):
    import asyncio

    from pipeline import __main__ as main_mod

    monkeypatch.setattr(main_mod, "LISTENER_RETRY_S", 0.01)
    stop = asyncio.Event()

    class Exploding(FlakyTelethon):
        async def run_until_disconnected(self):
            self._connected = False
            raise ConnectionError("network went away")

    client, listener = Exploding(drops=99), CountingListener()
    task = asyncio.create_task(main_mod.supervise_listener(client, listener, stop))
    await asyncio.sleep(0.15)
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    assert client.connects >= 2, "an exception must not end supervision"


async def test_supervisor_exits_promptly_on_stop():
    import asyncio

    from pipeline import __main__ as main_mod

    stop = asyncio.Event()
    stop.set()
    await asyncio.wait_for(
        main_mod.supervise_listener(FlakyTelethon(drops=0), CountingListener(), stop),
        timeout=1,
    )


# --------------------------------------- regenerate must actually re-compose


def test_regenerate_target_status_runs_compose(db, settings):
    """Regression: regenerate sent items to COMPOSED, whose registered stage is
    render — so it re-rendered identical slides and the regen_note was written
    but never read. The status a bounce targets must be the one whose stage is
    the work you want redone.
    """
    from pipeline.approval.bot import REGEN  # noqa: F401
    from pipeline.stages.compose import compose

    registry = _registry(db, settings)
    handler, _ = registry[Status.SYNTHESIZED]
    assert handler.__name__ == compose.__name__, \
        "SYNTHESIZED must be the status that triggers compose"


def test_composed_triggers_render_not_compose(db, settings):
    """The other half of the same confusion, stated explicitly."""
    from pipeline.stages.render import render

    handler, _ = _registry(db, settings)[Status.COMPOSED]
    assert handler.__name__ == render.__name__


async def test_recompose_bounce_does_not_loop(db, settings):
    """Recompose targeted COMPOSED, which re-runs render, which overflows
    again — and transition() resets attempts, so nothing bounded it."""
    from pipeline.errors import Recompose
    from pipeline.worker import Worker

    i = await db.insert_item(source="dm", source_chat_id=1, source_msg_id=1, raw_text="x")
    await db.transition(i, Status.RENDERED, {"brief": "B"})

    def overflow(item):
        raise Recompose(0, "too long")

    await Worker(db, {Status.RENDERED: (overflow, Status.AWAITING_APPROVAL)}).tick()

    item = await db.get_item(i)
    assert item.status == Status.SYNTHESIZED, (
        "must land where compose runs, so the next attempt produces "
        "different copy rather than the identical overflowing slides"
    )


async def test_the_revise_stage_gets_the_notifier_that_main_passes(db, settings):
    """T302: the registry binds `notify` into the revise stage (None when not given)."""
    sent = []

    async def notify(item, notice):
        sent.append((item.id, notice))

    bare = build_stage_registry(db=db, llm=object(), http=object(), settings=settings, bot=object())
    wired = build_stage_registry(
        db=db, llm=object(), http=object(), settings=settings, bot=object(), revise_notify=notify)
    assert bare[Status.REVISION_REQUESTED][1] == wired[Status.REVISION_REQUESTED][1] == Status.COMPOSED
    def bound(registry):
        """The kwargs `partial_stage` closed over for the revise stage."""
        return [c.cell_contents for c in registry[Status.REVISION_REQUESTED][0].__closure__
                if isinstance(c.cell_contents, dict)][0]

    assert bound(wired)["notify"] is notify
    assert bound(bare)["notify"] is None


async def test_preview_network_error_defers_without_spending_an_attempt(monkeypatch):
    """Item 1120: a Telegram drop while sending the preview failed the item."""
    import pytest
    from aiogram.exceptions import TelegramNetworkError

    from pipeline.__main__ import send_preview_stage
    from pipeline.approval import bot as bot_module
    from pipeline.errors import Retryforever

    async def drop(*_args, **_kwargs):
        raise TelegramNetworkError(method=None, message="Server disconnected")

    monkeypatch.setattr(bot_module, "send_preview", drop)
    with pytest.raises(Retryforever):
        await send_preview_stage(SimpleNamespace(id=1), None, None)


async def test_publishing_uses_the_refreshed_token(db, settings, monkeypatch):
    import pipeline.__main__ as main
    from pipeline.publish.tokens import token_store

    used = []

    async def publish(item, http, db, settings, **kw):
        used.append(settings.ig_access_token)
        return "P"

    monkeypatch.setattr(main, "publish_carousel", publish)
    stage, _ = _registry_for(db, settings)[Status.PUBLISHING]
    await stage(object())
    token_store(settings).save("refreshed")
    await stage(object())
    assert used == [settings.ig_access_token, "refreshed"]


def _registry_for(db, settings):
    from pipeline.__main__ import build_stage_registry
    return build_stage_registry(db=db, llm=object(), http=object(), settings=settings, bot=object())


async def test_the_approval_bot_keeps_trying_until_telegram_answers(monkeypatch):
    import asyncio

    import pipeline.__main__ as main

    monkeypatch.setattr(main, "LISTENER_RETRY_S", 0.01)
    stop, tries = asyncio.Event(), []

    class Dispatcher:
        async def start_polling(self, bot, **kw):
            tries.append(kw)
            if len(tries) < 3:
                raise ConnectionError("no network")
            stop.set()

    await asyncio.wait_for(main.supervise_polling(Dispatcher(), object(), stop), 2)
    assert len(tries) == 3 and tries[0]["close_bot_session"] is False
