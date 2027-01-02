"""An album arrives as one message per picture and is one post."""

import asyncio
from types import SimpleNamespace

from pipeline.approval.bot import Pending, register_approval
from pipeline.intake.albums import AlbumBuffer
from pipeline.intake.channel import ChannelListener

OPERATOR = 424242


class Client:
    def __init__(self, messages=()):
        self.messages = list(messages)

    async def get_messages(self, chat_id, limit):
        return sorted(self.messages, key=lambda m: -m.id)

    async def download_media(self, message, target):
        if message.id == 99:
            raise OSError("gone")
        return f"{target}/{message.id}.jpg"


def _msg(id, text="", group=None, chat=-1005, media=True):
    return SimpleNamespace(id=id, chat_id=chat, text=text, grouped_id=group, media=object() if media else None)


async def _items(db):
    rows = await (await db.conn.execute("select id from items order by id")).fetchall()
    return [await db.get_item(r[0]) for r in rows]


async def test_the_first_caller_gets_the_whole_album_and_the_rest_nothing():
    buffer = AlbumBuffer(0.02)
    got = await asyncio.gather(*(buffer.collect("a", n) for n in range(3)), buffer.collect("b", 9))
    assert got == [[0, 1, 2], None, None, [9]]
    assert await buffer.collect(None, 5) == [5]
    assert await buffer.collect("a", 7) == [7]  # the key is free again


async def test_backfill_makes_one_item_of_an_album_and_does_not_repeat_it(db, settings):
    await db.add_channel(-1005, "C", 0)
    client = Client([_msg(1, "before", media=False), _msg(2, "The caption", 77), _msg(3, "", 77), _msg(4, "", 77),
                     _msg(5, "after")])
    listener = ChannelListener(db, client, settings)
    assert await listener.backfill() == 3
    items = await _items(db)
    assert [i.raw_text for i in items] == ["before", "The caption", "after"]
    assert [p.rsplit("/", 1)[1] for p in items[1].raw_media_paths] == ["2.jpg", "3.jpg", "4.jpg"]
    assert await listener.backfill() == 0


async def test_a_caption_on_any_picture_is_the_text_and_a_lost_picture_loses_only_itself(db, settings):
    listener = ChannelListener(db, Client(), settings)
    await listener.ingest(_msg(100, "Late caption", 7), _msg(98, "", 7), _msg(99, "", 7))
    (item,) = await _items(db)
    assert item.raw_text == "Late caption" and item.source_msg_id == 100
    assert [p.rsplit("/", 1)[1] for p in item.raw_media_paths] == ["98.jpg", "100.jpg"]


async def test_an_album_sent_to_the_bot_is_one_item_with_one_reply(db, settings, monkeypatch):
    monkeypatch.setattr("pipeline.intake.albums.ALBUM_QUIET_S", 0.02)
    replies = []

    async def answer(text, **kw):
        replies.append(text)

    async def download(file, destination):
        destination.write_bytes(b"x")

    def photo(n, caption=None):
        return SimpleNamespace(
            message_id=n, media_group_id="g", caption=caption, text=None, photo=[object()], document=None,
            from_user=SimpleNamespace(id=OPERATOR), chat=SimpleNamespace(id=OPERATOR), reply_to_message=None, answer=answer)

    _, on_message = register_approval(None, db, settings, SimpleNamespace(download=download), Pending())
    await asyncio.gather(on_message(photo(1)), on_message(photo(2, "A story about three screenshots")), on_message(photo(3)))
    (item,) = await _items(db)
    assert item.raw_text == "A story about three screenshots" and len(item.raw_media_paths) == 3
    assert len(replies) == 1
