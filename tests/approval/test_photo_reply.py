"""T384h: the operator's photo reply. Fakes only; no Telegram."""

from __future__ import annotations

import dataclasses
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from pipeline.approval import photo_reply as pr
from pipeline.approval.bot import PHOTO, Pending, register_approval
from pipeline.models import Status
from pipeline.revision import request as rq
from pipeline.stages.revise import _with_operator_photo
from tests.approval.test_bot import OPERATOR, STRANGER, FakeBot
from tests.approval.test_revision_bot import seed

PREVIEW_ID = 555


def jpeg(w=1200, h=1200) -> bytes:
    buf = BytesIO()
    Image.effect_noise((w, h), 80).convert("RGB").save(buf, "JPEG", quality=95)
    return buf.getvalue()


class Bot(FakeBot):
    def __init__(self, blob: bytes | None = None):
        super().__init__()
        self.blob = blob if blob is not None else jpeg()

    async def download(self, file, destination):
        Path(destination).write_bytes(self.blob)


def photo_msg(caption="slide 3", reply_to=PREVIEW_ID, user=OPERATOR, size=None):
    return SimpleNamespace(
        text=None, caption=caption, photo=[SimpleNamespace(file_size=size)], document=None,
        from_user=SimpleNamespace(id=user), chat=SimpleNamespace(id=user), message_id=88,
        reply_to_message=SimpleNamespace(message_id=reply_to) if reply_to else None,
        answer=None,
    )


@pytest.fixture
def env(db, settings, tmp_path):
    return dataclasses.replace(settings, media_dir=tmp_path / "media")


async def run(msg, db, env, bot, monkeypatch):
    seen = []

    async def fake_dm(message, *a, **k):
        seen.append(message)
        return 1

    monkeypatch.setattr("pipeline.intake.bot_intake.handle_dm", fake_dm)
    _, on_message = register_approval(None, db, env, bot, Pending())
    return await on_message(msg), seen


def files(env):
    return [p for p in env.media_dir.rglob("*") if p.is_file()] if env.media_dir.exists() else []


async def item_with_preview(db, **kw):
    i = await seed(db, **kw)
    await db.update_fields(i, {"approval_msg_id": PREVIEW_ID})
    return i


async def test_captioned_reply_becomes_a_revision_with_the_attachment(db, env, monkeypatch):
    i = await item_with_preview(db)
    bot = Bot()
    got, seen = await run(photo_msg(), db, env, bot, monkeypatch)
    assert got == PHOTO and not seen
    item = await db.get_item(i)
    assert item.status is Status.REVISION_REQUESTED
    req = item.revision_request
    assert req[rq.K_NOTE] == "slide 3"
    path = Path(req[rq.K_ATTACHMENT])
    assert path.is_file() and path.parent == env.media_dir.resolve() / str(i)
    assert path.name.startswith("op_") and path.suffix == ".jpg"
    assert files(env) == [path]  # the download temp is gone


async def test_id_prefix_addresses_an_item_without_a_reply(db, env, monkeypatch):
    i = await item_with_preview(db)
    got, _ = await run(photo_msg(f"{i}: bg slide 2", reply_to=None), db, env, Bot(), monkeypatch)
    assert got == PHOTO
    assert (await db.get_item(i)).revision_request[rq.K_NOTE] == "bg slide 2"


async def test_unaddressed_photo_still_becomes_a_new_item(db, env, monkeypatch):
    await item_with_preview(db)
    got, seen = await run(photo_msg(reply_to=999), db, env, Bot(), monkeypatch)
    assert got == 1 and len(seen) == 1 and not files(env)
    got, seen = await run(photo_msg("12345678: hi", reply_to=None), db, env, Bot(), monkeypatch)
    assert got == 1 and len(seen) == 1


async def test_no_caption_gets_one_hint_and_saves_nothing(db, env, monkeypatch):
    i = await item_with_preview(db)
    bot = Bot()
    got, _ = await run(photo_msg(caption=None), db, env, bot, monkeypatch)
    assert got == PHOTO and [m.text for m in bot.messages] == [pr.NEEDS_CAPTION]
    assert not files(env) and (await db.get_item(i)).status is Status.AWAITING_APPROVAL


@pytest.mark.parametrize("blob,expect", [
    (b"GIF89a" + b"\0" * 20_000, pr.NOT_AN_IMAGE),
    (b"not an image" * 5000, pr.NOT_AN_IMAGE),
    (jpeg(300, 300), pr.TOO_SMALL),
    (jpeg(1600, 1200)[:-3000], pr.NOT_AN_IMAGE),  # truncated
    (b"\0" * (pr.MAX_IMAGE_BYTES + 1), pr.TOO_BIG),
])
async def test_bad_files_are_refused_and_leave_nothing(db, env, monkeypatch, blob, expect):
    i = await item_with_preview(db)
    bot = Bot(blob)
    await run(photo_msg(), db, env, bot, monkeypatch)
    assert [m.text for m in bot.messages] == [expect]
    assert not files(env) and (await db.get_item(i)).status is Status.AWAITING_APPROVAL


async def test_a_pixel_bomb_is_refused(db, env, monkeypatch):
    i = await item_with_preview(db)
    buf = BytesIO()
    Image.new("1", (9000, 6000)).save(buf, "PNG")  # 54 MP, tiny on the wire
    blob = buf.getvalue().ljust(20_000, b"\0")
    bot = Bot(blob)
    await run(photo_msg(), db, env, bot, monkeypatch)
    assert len(bot.messages) == 1 and not files(env)
    assert (await db.get_item(i)).status is Status.AWAITING_APPROVAL


async def test_declared_oversize_is_refused_before_download(db, env, monkeypatch):
    await item_with_preview(db)
    bot = Bot()

    async def boom(*a, **k):
        raise AssertionError("downloaded")

    bot.download = boom
    await run(photo_msg(size=pr.MAX_IMAGE_BYTES + 1), db, env, bot, monkeypatch)
    assert [m.text for m in bot.messages] == [pr.TOO_BIG]


async def test_item_not_regenerable_is_refused(db, env, monkeypatch):
    i = await item_with_preview(db, status=Status.APPROVED)
    bot = Bot()
    got, seen = await run(photo_msg(), db, env, bot, monkeypatch)
    assert got == PHOTO and not seen and len(bot.messages) == 1 and not files(env)
    assert (await db.get_item(i)).status is Status.APPROVED


async def test_stranger_is_ignored(db, env, monkeypatch):
    i = await item_with_preview(db)
    bot = Bot()
    got, seen = await run(photo_msg(user=STRANGER), db, env, bot, monkeypatch)
    assert got is None and not seen and not bot.messages and not files(env)
    assert (await db.get_item(i)).status is Status.AWAITING_APPROVAL


async def test_a_lost_race_removes_the_saved_file(db, env, monkeypatch):
    await item_with_preview(db)

    async def lose(*a, **k):
        return False

    monkeypatch.setattr("pipeline.approval.bot.request_revision", lose)
    await run(photo_msg(), db, env, Bot(), monkeypatch)
    assert not files(env)


def test_applied_attachment_joins_the_pool_once():
    item = SimpleNamespace(extracted={"image_descriptions": [{"path": "/x.jpg"}]})
    slides = [{"type": "hook"}, {"type": "point", "bg": {"image": "/m/1/op_a.jpg"}}]
    out = _with_operator_photo(item, "/m/1/op_a.jpg", slides)
    assert out["image_descriptions"][-1] == {
        "path": "/m/1/op_a.jpg", "description": "operator photo", "usable": "hero",
        "why": "sent by the operator", "operator": True,
    }
    assert _with_operator_photo(item, "/m/1/op_a.jpg", [{"type": "hook"}]) is None  # not applied
    assert _with_operator_photo(item, None, slides) is None
    again = SimpleNamespace(extracted=out)
    assert _with_operator_photo(again, "/m/1/op_a.jpg", slides) is None  # no duplicate
    on_image = [{"type": "photo", "image": "/m/1/op_a.jpg"}]
    assert _with_operator_photo(item, "/m/1/op_a.jpg", on_image)


async def test_a_planted_file_is_never_overwritten(db, env, monkeypatch):
    i = await item_with_preview(db)
    monkeypatch.setattr(pr.secrets, "token_hex", lambda n: "fixed")
    planted = env.media_dir.resolve() / str(i) / "op_fixed.jpg"
    planted.parent.mkdir(parents=True)
    planted.write_bytes(b"planted")
    bot = Bot()
    await run(photo_msg(), db, env, bot, monkeypatch)
    assert planted.read_bytes() == b"planted"
    assert [m.text for m in bot.messages] == [pr.SAVE_FAILED]
    assert files(env) == [planted]


async def test_prefix_only_match_on_a_non_regenerable_item_is_a_new_item(db, env, monkeypatch):
    i = await item_with_preview(db, status=Status.APPROVED)
    bot = Bot()
    got, seen = await run(photo_msg(f"{i}: ways to save", reply_to=None), db, env, bot, monkeypatch)
    assert got == 1 and len(seen) == 1 and not bot.messages and not files(env)


async def test_revisions_off_says_so_not_moved(db, settings, env, monkeypatch):
    i = await item_with_preview(db)
    off = dataclasses.replace(env, revise_enabled=False)
    bot = Bot()
    got, _ = await run(photo_msg(), db, off, bot, monkeypatch)
    assert got == PHOTO and [m.text for m in bot.messages] == [pr.REVISIONS_OFF]
    assert (await db.get_item(i)).status is Status.AWAITING_APPROVAL and not files(env)
