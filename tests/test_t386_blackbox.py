"""T386 blackbox: watched channels managed from bot chat, through the real bot handlers,
the real ChannelListener (incl. its registered live handler) and a real temp Database.
Telegram (Telethon client) is a fake; nothing touches the network, .env or data/."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from telethon.tl.types import Channel, User

from pipeline.approval.bot import Pending, register_approval
from pipeline.config import Settings
from pipeline.db import Database
from pipeline.intake.channel import ChannelListener
from tests.conftest import TEST_ENV

OPERATOR = 424242
CHAN = -1000000000005


def chan(id=5, title="The Hacker News", **kw):
    return Channel(id=id, title=title, photo=None, date=None, **({"broadcast": True} | kw))


class FakeTG:
    """get_entity/JoinChannelRequest/get_messages fake that also records `.on` handlers."""
    def __init__(self, entity=None, latest=()):
        self.entity, self.latest = entity, list(latest)
        self.asked, self.joined, self.handlers = [], [], []

    def on(self, event):
        def deco(fn):
            self.handlers.append(fn)
            return fn
        return deco

    async def get_entity(self, target):
        self.asked.append(target)
        if self.entity is None:
            raise ValueError("nope")
        return self.entity

    async def get_messages(self, entity, limit):
        return self.latest[:limit]

    async def __call__(self, req):
        self.joined.append(req)

    @property
    def calls(self):
        return len(self.asked) + len(self.joined)


class App:
    def __init__(self, listener, tg, on_cb, on_msg):
        self.listener, self.tg, self.on_cb, self.on_msg = listener, tg, on_cb, on_msg

    async def say(self, text, user=OPERATOR):
        sent = []

        async def answer(t, **kw):
            sent.append((t, kw))
        m = SimpleNamespace(from_user=SimpleNamespace(id=user), chat=SimpleNamespace(id=1),
                            message_id=1, text=text, caption=None, answer=answer)
        await self.on_msg(m)
        return sent

    async def tap(self, data, user=OPERATOR):
        answered, edits = [], []

        async def answer(t="", **kw):
            answered.append(t)

        async def edit_text(t, **kw):
            edits.append((t, kw))
        cb = SimpleNamespace(data=data, from_user=SimpleNamespace(id=user), answer=answer,
                             message=SimpleNamespace(edit_text=edit_text))
        await self.on_cb(cb)
        return answered, edits

    async def live(self, chat_id, msg_id, text="breaking news"):
        ev = SimpleNamespace(chat_id=chat_id, message=SimpleNamespace(
            id=msg_id, text=text, media=None, chat_id=chat_id))
        await self.tg.handlers[0](ev)


async def build(db, tg, env=()):
    listener = ChannelListener(db, tg, SimpleNamespace(
        channel_ids=tuple(env), media_dir="/nonexistent", backfill_limit=20))
    await listener.load()
    listener.register()
    settings = SimpleNamespace(operator_user_id=OPERATOR, media_dir="/x")
    on_cb, on_msg = register_approval(None, db, settings, SimpleNamespace(), Pending(),
                                      listener=lambda: listener)
    return App(listener, tg, on_cb, on_msg)


async def ingested(db, chat_id):
    return await db.max_source_msg_id(chat_id)


# ---- AC1
@pytest.mark.parametrize("ref", ["@thehackernews", "https://t.me/thehackernews",
                                 "t.me/thehackernews" and "https://t.me/thehackernews/123", "-1000000000005"])
async def test_add_forms_join_store_list_and_ingest_live(db, ref):
    tg = FakeTG(chan(), latest=[SimpleNamespace(id=3)])
    app = await build(db, tg)
    reply = (await app.say(f"/addchannel {ref}"))[0][0]
    assert "Now watching The Hacker News" in reply
    assert len(tg.joined) == 1
    assert [c["chat_id"] for c in await db.list_channels()] == [CHAN]
    text, kw = (await app.say("/channels"))[0]
    assert f"The Hacker News — {CHAN}" in text and kw["reply_markup"]
    await app.live(CHAN, 4)                      # no restart
    assert await ingested(db, CHAN) == 4
    await app.live(-1009999999999, 1)            # unwatched chat
    assert await ingested(db, -1009999999999) == 0


async def test_handler_registered_before_add_sees_nothing_until_added(db):
    app = await build(db, FakeTG(chan()))
    await app.live(CHAN, 1)
    assert await ingested(db, CHAN) == 0


# ---- AC2
async def test_remove_stops_ingest_redraws_and_repeat_tap_is_harmless(db):
    app = await build(db, FakeTG(chan(), latest=[SimpleNamespace(id=1)]))
    await app.say("/addchannel @thehackernews")
    await app.live(CHAN, 2)
    answered, edits = await app.tap(f"chx:{CHAN}")
    assert answered == ["Stopped watching."]
    assert "not watching any channels" in edits[0][0]
    await app.live(CHAN, 3)
    assert await ingested(db, CHAN) == 2
    answered, _ = await app.tap(f"chx:{CHAN}")
    assert answered == ["Already removed."]
    assert await db.list_channels() == []
    assert "not watching" in (await app.say("/channels"))[0][0]


# ---- AC3
async def test_seed_once_restart_does_not_resurrect_and_empty_env_ok(tmp_path):
    path = tmp_path / "s.db"
    db = await Database(path).connect()
    app = await build(db, FakeTG(), env=(-100, -200))
    assert app.listener.watched == {-100, -200}
    await app.tap("chx:-100")
    await db.close()
    db = await Database(path).connect()
    app = await build(db, FakeTG(), env=(-100, -200))   # same env after restart
    assert app.listener.watched == {-200}
    await db.close()
    db = await Database(tmp_path / "e.db").connect()
    app = await build(db, FakeTG(), env=())
    assert app.listener.watched == set()
    assert "not watching" in (await app.say("/channels"))[0][0]
    await db.close()


def test_settings_load_without_channel_ids(tmp_path):
    env = {k: v for k, v in TEST_ENV.items() if k != "CHANNEL_IDS"}
    s = Settings.load(env={**env, "DB_PATH": str(tmp_path / "x.db")})
    assert tuple(s.channel_ids) == ()


# ---- AC4
async def test_backfill_new_vs_seeded(db):
    tg = FakeTG(chan(), latest=[SimpleNamespace(id=9, text="x", media=None, chat_id=CHAN)])
    app = await build(db, tg, env=(-777,))
    await app.say("/addchannel @thehackernews")
    msgs = {
        CHAN: [SimpleNamespace(id=i, text=f"n{i}", media=None, chat_id=CHAN) for i in (10, 9, 8)],
        -777: [SimpleNamespace(id=i, text=f"s{i}", media=None, chat_id=-777) for i in (2, 1)],
    }

    async def get_messages(chat, limit):
        return msgs[chat if isinstance(chat, int) else CHAN]
    tg.get_messages = get_messages
    assert await app.listener.backfill() == 3      # CHAN: only 10; seeded: both
    assert await ingested(db, CHAN) == 10
    assert await ingested(db, -777) == 2


# ---- AC5
BAD = ["garbage words", "", "https://t.me/+AbCdEf123", "https://t.me/joinchat/AAAA",
       "1" * 20, "-" + "1" * 20, "a" * 500, "@" + "a" * 500, "https://t.me/" + "a" * 500,
       "@ab", "javascript:alert(1)", "-100 ; DROP TABLE channels"]


@pytest.mark.parametrize("text", BAD)
async def test_bad_input_refused_without_telegram_call(db, text):
    tg = FakeTG(chan())
    app = await build(db, tg)
    sent = await app.say(f"/addchannel {text}")
    assert len(sent) == 1 and sent[0][0]
    assert tg.calls == 0
    assert await db.list_channels() == []
    assert len(sent[0][0]) < 300


@pytest.mark.parametrize("entity", [User(id=7, first_name="Bob", bot=False),
                                    User(id=8, first_name="Bot", bot=True)])
async def test_user_or_bot_entity_refused(db, entity):
    tg = FakeTG(entity)
    app = await build(db, tg)
    sent = await app.say("/addchannel @someuser")
    assert "not a channel" in sent[0][0]
    assert tg.joined == [] and await db.list_channels() == []


async def test_duplicate_add_is_a_noop(db):
    tg = FakeTG(chan(), latest=[SimpleNamespace(id=3)])
    app = await build(db, tg)
    await app.say("/addchannel @thehackernews")
    sent = await app.say("/addchannel @thehackernews")
    assert "Already watching" in sent[0][0]
    assert len(tg.joined) == 1 and len(await db.list_channels()) == 1


async def test_large_in_range_id_is_stored(db):
    big = 2**63 - 1   # 19 digits, fits SQLite int
    tg = FakeTG(None)
    app = await build(db, tg)
    sent = await app.say(f"/addchannel {big}")
    assert "couldn't find" in sent[0][0].lower()  # reached Telegram lookup, no overflow crash


# ---- AC6
async def test_non_operator_cannot_add_or_remove(db):
    tg = FakeTG(chan(), latest=[SimpleNamespace(id=1)])
    app = await build(db, tg, env=(-100,))
    assert await app.say("/addchannel @thehackernews", user=999) == []
    assert await app.say("/channels", user=999) == []
    assert tg.calls == 0
    answered, edits = await app.tap("chx:-100", user=999)
    assert app.listener.watched == {-100}
    assert [c["chat_id"] for c in await db.list_channels()] == [-100]
    assert edits == []
