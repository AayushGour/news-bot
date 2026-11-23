"""T386: watched channels live in the DB and are managed from the bot chat."""

from types import SimpleNamespace

import pytest
from telethon.tl.types import Channel, User

from pipeline.approval.bot import Pending, handle_channel_callback, register_approval
from pipeline.intake import channel as ch
from pipeline.intake.channel import ChannelListener

OPERATOR = 424242
CHAN = -1000000000005  # get_peer_id of Channel(id=5)


def _channel(id=5, title="The Hacker News", **kw):
    return Channel(id=id, title=title, photo=None, date=None, **({"broadcast": True} | kw))


class Client:
    def __init__(self, entity=None, latest=(), join_error=None):
        self.entity, self.latest, self.join_error = entity, list(latest), join_error
        self.asked, self.joined = [], []

    async def get_entity(self, target):
        self.asked.append(target)
        if self.entity is None:
            raise ValueError("Cannot find any entity")
        return self.entity

    async def get_messages(self, entity, limit):
        return self.latest[:limit]

    async def __call__(self, request):
        if self.join_error:
            raise self.join_error
        self.joined.append(request)


async def _listener(db, client, env=()):
    listener = ChannelListener(db, client, SimpleNamespace(channel_ids=tuple(env)))
    await listener.load()
    return listener


# ------------------------------------------------------------------ the table


async def test_env_seeds_once_and_a_removed_channel_stays_removed(db):
    first = await _listener(db, Client(), env=(-100, -200))
    assert first.watched == {-100, -200}
    await first.remove(-100)
    again = await _listener(db, Client(), env=(-100, -200))  # a restart
    assert again.watched == {-200}


async def test_empty_env_still_counts_as_seeded(db):
    await _listener(db, Client(), env=())
    await db.add_channel(-300, "x")
    await db.remove_channel(-300)
    again = await _listener(db, Client(), env=(-100,))
    assert again.watched == set()


async def test_add_remove_are_idempotent(db):
    assert await db.add_channel(-1, "A", 7) is True
    assert await db.add_channel(-1, "B", 9) is False
    assert await db.list_channels() == [{"chat_id": -1, "title": "A", "since_msg_id": 7}]
    assert await db.remove_channel(-1) is True
    assert await db.remove_channel(-1) is False


# ------------------------------------------------------------------ /addchannel


@pytest.mark.parametrize("text, target", [
    ("@thehackernews", "thehackernews"),
    ("https://t.me/thehackernews", "thehackernews"),
    ("http://t.me/thehackernews/123", "thehackernews"),
    ("https://t.me/thehackernews/", "thehackernews"),
    (f"{CHAN}", CHAN),
])
async def test_add_accepts_only_the_three_forms(db, text, target):
    client = Client(_channel(), latest=[SimpleNamespace(id=42)])
    listener = await _listener(db, client)
    reply = await listener.add(text)
    assert client.asked == [target]
    assert "Now watching The Hacker News" in reply
    assert len(client.joined) == 1
    assert await db.list_channels() == [
        {"chat_id": CHAN, "title": "The Hacker News", "since_msg_id": 42}]
    assert CHAN in listener.watched


@pytest.mark.parametrize("text", [
    "", "thehackernews", "@abc", "@" + "a" * 33, "@bad-name", "https://evil.com/thehackernews",
    "https://t.me/thehackernews/abc", "https://t.me/c/123/4", "ftp://t.me/thehackernews",
    "@name extra", "12ab", "1" * 21, "x" * 500, "@a\nb", "-", "--5",
])
async def test_add_rejects_everything_else_without_touching_telegram(db, text):
    client = Client(_channel())
    listener = await _listener(db, client)
    assert await listener.add(text) == ch.BAD_REF
    assert client.asked == [] and client.joined == []


@pytest.mark.parametrize("text", ["https://t.me/+AbCdEf123", "https://t.me/joinchat/AbCd"])
async def test_private_invites_are_refused_with_a_hint(db, text):
    client = Client(_channel())
    reply = await (await _listener(db, client)).add(text)
    assert reply == ch.INVITE_REFUSED and "reader account" in reply
    assert client.asked == [] and client.joined == []


async def test_an_unresolvable_id_is_refused_with_a_hint(db):
    client = Client(None)
    reply = await (await _listener(db, client)).add("-1009999")
    assert reply == ch.NOT_FOUND and client.joined == []


async def test_users_bots_and_legacy_groups_are_refused(db):
    user = User(id=9)
    for entity in (user, SimpleNamespace(title="old group")):
        client = Client(entity)
        listener = await _listener(db, client)
        assert await listener.add("@someuser") == ch.NOT_A_CHANNEL
        assert client.joined == [] and await db.list_channels() == []


async def test_megagroups_are_accepted(db):
    listener = await _listener(db, Client(_channel(broadcast=False, megagroup=True)))
    assert "Now watching" in await listener.add("@somegroup")


async def test_a_duplicate_is_a_friendly_no_op(db):
    client = Client(_channel())
    listener = await _listener(db, client, env=(CHAN,))
    assert "Already watching" in await listener.add("@thehackernews")
    assert client.joined == []


async def test_a_join_failure_is_reported_by_type_only_and_stores_nothing(db):
    client = Client(_channel(), join_error=RuntimeError("<b>secret</b> /root/path"))
    listener = await _listener(db, client)
    reply = await listener.add("@thehackernews")
    assert "RuntimeError" in reply and "secret" not in reply and "<" not in reply
    assert await db.list_channels() == [] and listener.watched == set()


async def test_an_empty_channel_starts_at_zero(db):
    await (await _listener(db, Client(_channel(), latest=[]))).add("@thehackernews")
    assert (await db.list_channels())[0]["since_msg_id"] == 0


# --------------------------------------------------------------------- backfill


async def test_backfill_skips_what_was_posted_before_the_channel_was_added(db):
    msgs = [SimpleNamespace(id=i, text=f"post {i}", media=None, chat_id=CHAN) for i in (9, 8, 7, 6)]
    client = Client(_channel(), latest=msgs[:1])  # newest = 9 at add time
    client.get_messages = lambda entity, limit: _async(msgs[:limit])
    listener = await _listener(db, client)
    await listener.add("@thehackernews")
    # 10 arrives while the process is down
    msgs.insert(0, SimpleNamespace(id=10, text="post 10", media=None, chat_id=CHAN))
    settings = SimpleNamespace(channel_ids=(), media_dir="/nonexistent", backfill_limit=20)
    listener.settings = settings
    assert await listener.backfill() == 1
    assert await db.max_source_msg_id(CHAN) == 10


async def test_a_seeded_channel_still_backfills_from_zero(db):
    msgs = [SimpleNamespace(id=i, text=f"post {i}", media=None, chat_id=-100) for i in (2, 1)]
    client = Client()
    client.get_messages = lambda chat_id, limit: _async(msgs)
    listener = await _listener(db, client, env=(-100,))
    listener.settings = SimpleNamespace(channel_ids=(-100,), media_dir="/x", backfill_limit=20)
    assert await listener.backfill() == 2


async def _async(value):
    return value


# --------------------------------------------------------------------- the bot


async def test_channels_titles_are_looked_up_once_for_seeded_rows(db):
    listener = await _listener(db, Client(_channel(title="Looked up")), env=(CHAN,))
    assert (await listener.channels())[0]["title"] == "Looked up"
    assert (await db.list_channels())[0]["title"] == "Looked up"
    unreachable = await _listener(db, Client(None), env=())
    await db.add_channel(-5, "")
    assert (await unreachable.channels())[1]["title"] == ch.UNNAMED


def _msg(text, user=OPERATOR):
    sent = []

    async def answer(t, **kw):
        sent.append((t, kw))

    return SimpleNamespace(from_user=SimpleNamespace(id=user), chat=SimpleNamespace(id=1),
                           message_id=1, text=text, caption=None, answer=answer), sent


async def test_the_bot_lists_with_a_remove_button_and_adds(db, settings):
    client = Client(_channel(), latest=[SimpleNamespace(id=3)])
    listener = await _listener(db, client)
    settings = SimpleNamespace(operator_user_id=OPERATOR, media_dir="/x")
    _, on_message = register_approval(None, db, settings, SimpleNamespace(), Pending(),
                                      listener=lambda: listener)
    message, sent = _msg("/addchannel@bot @thehackernews")
    await on_message(message)
    assert "Now watching" in sent[0][0]
    message, sent = _msg("/channels")
    await on_message(message)
    text, kw = sent[0]
    assert f"The Hacker News — {CHAN}" in text
    button = kw["reply_markup"].inline_keyboard[0][0]
    assert button.callback_data == f"chx:{CHAN}" and button.text.startswith("✕")


async def test_a_stranger_cannot_add_a_channel(db):
    client = Client(_channel())
    listener = await _listener(db, client)
    settings = SimpleNamespace(operator_user_id=OPERATOR)
    _, on_message = register_approval(None, db, settings, SimpleNamespace(), Pending(),
                                      listener=lambda: listener)
    message, sent = _msg("/addchannel @thehackernews", user=999)
    await on_message(message)
    assert sent == [] and client.asked == [] and listener.watched == set()


async def test_a_stranger_cannot_tap_remove(db):
    listener = await _listener(db, Client(), env=(-100,))
    settings = SimpleNamespace(operator_user_id=OPERATOR)
    on_callback, _ = register_approval(None, db, settings, SimpleNamespace(), Pending(),
                                       listener=lambda: listener)
    cb, answered = _callback("chx:-100", user=999)
    await on_callback(cb)
    assert listener.watched == {-100}


def _callback(data, user=OPERATOR):
    answered, edits = [], []

    async def answer(text="", **kw):
        answered.append(text)

    async def edit_text(text, **kw):
        edits.append(text)

    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=user), answer=answer,
                           message=SimpleNamespace(edit_text=edit_text), edits=edits), answered


async def test_the_remove_button_removes_answers_and_redraws(db):
    listener = await _listener(db, Client(), env=(-100, -200))
    await db.set_channel_title(-100, "One")
    await db.set_channel_title(-200, "Two")
    cb, answered = _callback("chx:-100")
    assert await handle_channel_callback(cb, listener) == "chx"
    assert listener.watched == {-200} and answered == ["Stopped watching."]
    assert "Two" in cb.edits[0] and "One" not in cb.edits[0]
    again, answered = _callback("chx:-100")
    await handle_channel_callback(again, listener)
    assert answered == ["Already removed."]


@pytest.mark.parametrize("data", ["chx:abc", "chx:", "chx", "st:p:0", "chx:-1; DROP", "chx:" + "9" * 40])
async def test_malformed_remove_data_is_ignored(db, data):
    listener = await _listener(db, Client(), env=(-100,))
    cb, answered = _callback(data)
    assert await handle_channel_callback(cb, listener) is None
    assert listener.watched == {-100} and answered == []
