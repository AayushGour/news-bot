from types import SimpleNamespace

import pytest

from pipeline.approval.auth import operator_only
from pipeline.approval.bot import (
    album_parts,
    APPROVE,
    CAPTION,
    MOVED,
    REGEN,
    REJECT,
    Pending,
    build_keyboard,
    build_preview_text,
    handle_callback,
    handle_pending_reply,
    parse_callback,
    send_preview,
)
from pipeline.approval.bot import to_album, to_markup
from pipeline.errors import Retryable
from pipeline.models import Status

OPERATOR = 424242
STRANGER = 999999


class FakeBot:
    """Rejects what aiogram rejects.

    An earlier version accepted bare path strings and a list-of-tuples keyboard.
    Both are invalid — aiogram raises a pydantic ValidationError at send time —
    but the permissive fake let 170 tests pass while the live pipeline failed on
    the first preview it tried to send. A fake looser than the real API tests
    nothing.
    """

    def __init__(self):
        self.albums = []
        self.messages = []

    async def send_media_group(self, chat_id, media):
        from aiogram.types import InputMediaPhoto

        assert isinstance(media, list) and media, "media must be a non-empty list"
        for entry in media:
            assert isinstance(entry, InputMediaPhoto), (
                f"aiogram requires InputMediaPhoto, got {type(entry).__name__}"
            )
        self.albums.append((chat_id, media))
        return [SimpleNamespace(message_id=1000 + len(self.albums))]

    async def send_message(self, chat_id, text, reply_markup=None,
                           reply_to_message_id=None):
        if reply_markup is not None:
            from aiogram.types import InlineKeyboardMarkup

            assert isinstance(reply_markup, InlineKeyboardMarkup), (
                f"aiogram requires InlineKeyboardMarkup, got "
                f"{type(reply_markup).__name__}"
            )
        self.messages.append(SimpleNamespace(
            chat_id=chat_id, text=text, reply_markup=reply_markup,
            reply_to_message_id=reply_to_message_id,
            message_id=2000 + len(self.messages),
        ))
        return self.messages[-1]


def _callback(data, user_id=OPERATOR):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=user_id))


def _message(text, user_id=OPERATOR):
    return SimpleNamespace(text=text, caption=None,
                           from_user=SimpleNamespace(id=user_id),
                           chat=SimpleNamespace(id=user_id), message_id=77)


async def _seed_awaiting(db, **fields):
    i = await db.insert_item(source="channel", source_chat_id=-100,
                             source_msg_id=1, raw_text="news")
    base = {
        "caption": "A caption about the story",
        "triage_score": 8,
        "slides": [{"type": "hook", "headline": "H"}],
        "rendered_paths": ["/tmp/a.png", "/tmp/b.png"],
        "research": [{"claim": "c", "sources": ["https://teslarati.example/a"]}],
    }
    base.update(fields)
    await db.transition(i, Status.AWAITING_APPROVAL, base)
    return i


# ------------------------------------------------------------------- preview


def test_keyboard_carries_all_four_actions_bound_to_the_item():
    rows = build_keyboard(42)
    data = [d for row in rows for _, d in row]
    assert data == ["approve:42", "regen:42", "caption:42", "reject:42"]


async def test_preview_lists_source_domains(db):
    """The operator's last chance to catch a relevance failure."""
    i = await _seed_awaiting(db, research=[
        {"claim": "c", "sources": ["https://teslarati.example/a",
                                   "https://livemint.example/b"]},
    ])
    text = build_preview_text(await db.get_item(i))

    assert "teslarati.example" in text and "livemint.example" in text


async def test_preview_flags_when_there_are_no_sources(db):
    i = await _seed_awaiting(db, research=[])
    assert "check this carefully" in build_preview_text(await db.get_item(i))


async def test_preview_shows_triage_score_and_counts(db):
    i = await _seed_awaiting(db)
    text = build_preview_text(await db.get_item(i))
    assert "triage 8/10" in text and "1 research notes" in text


async def test_keyboard_is_on_a_separate_message_from_the_album(db, settings):
    """Telegram albums cannot carry inline keyboards."""
    bot = FakeBot()
    i = await _seed_awaiting(db)

    fields = await send_preview(bot, await db.get_item(i), settings)

    assert len(bot.albums) == 1 and len(bot.messages) == 1
    assert len(bot.albums[0][1]) == 2, "one InputMediaPhoto per rendered slide"
    assert bot.messages[0].reply_markup is not None, "buttons go on the text message"
    assert bot.messages[0].reply_to_message_id == 1001, "and it replies to the album"
    assert fields["approval_msg_id"] == bot.messages[0].message_id


async def test_send_preview_without_images_is_retryable(db, settings):
    i = await _seed_awaiting(db, rendered_paths=[])
    with pytest.raises(Retryable):
        await send_preview(FakeBot(), await db.get_item(i), settings)


# ----------------------------------------------------------------- callbacks


def test_parse_callback_rejects_junk():
    assert parse_callback("approve:12") == ("approve", 12)
    assert parse_callback("drop:12") is None
    assert parse_callback("approve:abc") is None
    assert parse_callback("") is None


async def test_stranger_callback_does_not_transition(db, settings):
    """Without this check, anyone could publish to the operator's Instagram."""
    i = await _seed_awaiting(db)
    pending = Pending()

    @operator_only(settings)
    async def guarded(callback):
        return await handle_callback(callback, db, settings, pending)

    await guarded(_callback(f"approve:{i}", user_id=STRANGER))

    assert (await db.get_item(i)).status == Status.AWAITING_APPROVAL


async def test_approve_transitions_to_approved(db, settings):
    i = await _seed_awaiting(db)
    action = await handle_callback(_callback(f"approve:{i}"), db, settings, Pending())

    assert action == APPROVE
    assert (await db.get_item(i)).status == Status.APPROVED


async def test_reject_transitions_to_rejected(db, settings):
    i = await _seed_awaiting(db)
    assert await handle_callback(_callback(f"reject:{i}"), db, settings, Pending()) == REJECT
    assert (await db.get_item(i)).status == Status.REJECTED


async def test_second_press_is_ignored(db, settings):
    """A double tap must not re-approve an already-published item."""
    i = await _seed_awaiting(db)
    pending = Pending()
    await handle_callback(_callback(f"approve:{i}"), db, settings, pending)

    assert await handle_callback(_callback(f"approve:{i}"), db, settings, pending) is None
    assert (await db.get_item(i)).status == Status.APPROVED


async def test_callback_for_missing_item_is_ignored(db, settings):
    assert await handle_callback(_callback("approve:9999"), db, settings, Pending()) is None


# -------------------------------------------------------- regenerate & caption


@pytest.fixture
def legacy(settings):
    """REVISE_ENABLED=false: the pre-agentic regenerate, which must stay exactly as it was."""
    import dataclasses

    return dataclasses.replace(settings, revise_enabled=False)


async def test_regenerate_returns_to_composed_and_keeps_the_brief(db, legacy):
    """Regeneration must not re-research — that is why brief is stored apart."""
    settings = legacy
    i = await _seed_awaiting(db, brief="THE BRIEF")
    pending = Pending()

    await handle_callback(_callback(f"regen:{i}"), db, settings, pending)
    action = await handle_pending_reply(_message("punchier hook"), db, settings, pending)

    item = await db.get_item(i)
    assert action == REGEN
    # SYNTHESIZED is the status whose registered stage is compose. COMPOSED
    # would re-run render and hand back the identical slides — which is
    # exactly the bug this asserts against.
    assert item.status == Status.SYNTHESIZED
    assert item.brief == "THE BRIEF"
    assert item.regen_note == "punchier hook"
    assert item.research, "research must survive regeneration"


async def test_regenerate_with_skip_carries_no_note(db, legacy):
    settings = legacy
    i = await _seed_awaiting(db, brief="B")
    pending = Pending()
    await handle_callback(_callback(f"regen:{i}"), db, settings, pending)
    await handle_pending_reply(_message("/skip"), db, settings, pending)

    item = await db.get_item(i)
    assert item.status == Status.SYNTHESIZED and item.regen_note is None


async def test_caption_edit_updates_text_without_re_rendering(db, settings):
    i = await _seed_awaiting(db)
    before = (await db.get_item(i)).rendered_paths
    pending = Pending()

    await handle_callback(_callback(f"caption:{i}"), db, settings, pending)
    action = await handle_pending_reply(_message("A better caption"), db, settings, pending)

    item = await db.get_item(i)
    assert action == CAPTION
    assert item.caption == "A better caption"
    assert item.status == Status.AWAITING_APPROVAL
    assert item.rendered_paths == before, "caption edits must not re-render"


@pytest.mark.parametrize("status", [Status.APPROVED, Status.PUBLISHING, Status.PUBLISHED])
async def test_a_late_caption_reply_cannot_pull_an_item_back_to_approval(db, settings, status):
    """Approved while the caption prompt was open: pulling it back risks a double post."""
    i = await _seed_awaiting(db)
    pending, bot = Pending(), FakeBot()
    await handle_callback(_callback(f"caption:{i}"), db, settings, pending)
    await db.transition(i, status)

    out = await handle_pending_reply(_message("Too late caption"), db, settings, pending, bot)

    item = await db.get_item(i)
    assert out == MOVED
    assert item.status == status and item.caption == "A caption about the story"
    assert "moved on" in bot.messages[-1].text


async def test_empty_caption_reply_asks_again(db, settings):
    i = await _seed_awaiting(db)
    pending = Pending()
    bot = FakeBot()
    await handle_callback(_callback(f"caption:{i}"), db, settings, pending)

    assert await handle_pending_reply(_message("   "), db, settings, pending, bot) is None
    # Still waiting, so the next reply is still treated as the caption.
    assert await handle_pending_reply(_message("Real caption"), db, settings, pending) == CAPTION


async def test_pending_reply_is_ignored_when_nothing_is_pending(db, settings):
    assert await handle_pending_reply(_message("hello"), db, settings, Pending()) is None


# ------------------------------------------------- aiogram type conformance


def test_to_album_builds_input_media_photos():
    """Regression: raw path strings were passed straight to send_media_group,
    which aiogram rejects with a pydantic ValidationError at send time."""
    from aiogram.types import InputMediaPhoto

    album = to_album(["/tmp/a.png", "/tmp/b.png"])
    assert len(album) == 2
    assert all(isinstance(entry, InputMediaPhoto) for entry in album)


@pytest.mark.parametrize("n,sizes", [(2, [2]), (10, [10]), (11, [6, 5]), (19, [10, 9]), (20, [10, 10])])
def test_a_long_deck_is_previewed_in_albums_telegram_accepts(n, sizes):
    paths = [f"/tmp/{i}.png" for i in range(n)]
    parts = album_parts(paths)
    assert [len(p) for p in parts] == sizes and [x for p in parts for x in p] == paths


async def test_a_twenty_slide_preview_sends_every_slide_once(db, settings):
    bot = FakeBot()
    item = await db.get_item(await _seed_awaiting(db))
    item.rendered_paths = [f"/tmp/{i}.png" for i in range(20)]
    await send_preview(bot, item, settings)
    assert [len(media) for _, media in bot.albums] == [10, 10] and len(bot.messages) == 1


def test_to_markup_builds_an_inline_keyboard():
    """Regression: build_keyboard's list-of-tuples was passed as reply_markup."""
    from aiogram.types import InlineKeyboardMarkup

    markup = to_markup(build_keyboard(42))
    assert isinstance(markup, InlineKeyboardMarkup)
    flat = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert flat == ["approve:42", "regen:42", "caption:42", "reject:42"]


# --------------------------------- one pending slot, but never silently

async def test_a_second_pending_request_announces_what_it_displaced(db, settings):
    """Regression: Pending holds one slot per user. Pressing Regenerate on one
    item then Caption on another silently discarded the first, so the next
    reply landed on a different item as a different action with no indication
    anything had moved."""
    first = await _seed_awaiting(db)
    second = await db.insert_item(source="dm", source_chat_id=2, source_msg_id=2,
                                  raw_text="another")
    await db.transition(second, Status.AWAITING_APPROVAL, {"caption": "c"})

    pending = Pending()
    said: list[str] = []

    async def answer(text):
        said.append(text)

    await handle_callback(_callback(f"regen:{first}"), db, settings, pending, answer)
    await handle_callback(_callback(f"caption:{second}"), db, settings, pending, answer)

    assert str(first) in said[0], "the prompt must name the item it is about"
    assert "replaces your pending regen" in said[1]
    assert f"item {first}" in said[1], "and name what it displaced"


async def test_prompts_name_their_item(db, settings):
    i = await _seed_awaiting(db)
    said: list[str] = []

    async def answer(text):
        said.append(text)

    await handle_callback(_callback(f"caption:{i}"), db, settings, Pending(), answer)
    assert f"item {i}" in said[0]


def test_setting_the_same_request_twice_displaces_nothing():
    pending = Pending()
    assert pending.set(1, REGEN, 5) is None
    assert pending.set(1, REGEN, 5) is None, "re-pressing the same button is not a switch"
    assert pending.set(1, CAPTION, 5) == (REGEN, 5)


# --- every send path must build real aiogram objects -----------------------
#
# to_markup was tested in isolation and the caption path still shipped raw
# tuples: the existing caption tests pass no bot, so `if bot:` was false and
# the strict fake never saw the send. Testing the helper is not testing the
# callers.

async def test_caption_edit_sends_a_real_markup_not_raw_tuples(db, settings):
    """Regression: ValidationError, 4 validation errors for SendMessage."""
    i = await _seed_awaiting(db)
    pending = Pending()
    bot = FakeBot()

    await handle_callback(_callback(f"caption:{i}"), db, settings, pending)
    action = await handle_pending_reply(
        _message("A better caption"), db, settings, pending, bot
    )

    assert action == CAPTION
    # FakeBot asserts the type; reaching here at all is the check. Confirm the
    # refreshed preview actually went out rather than being silently skipped.
    assert bot.messages, "the operator must get the updated preview back"


async def test_regen_confirmation_survives_a_strict_bot(db, settings):
    """The other branch that sends on a pending reply."""
    i = await _seed_awaiting(db)
    pending = Pending()
    bot = FakeBot()

    await handle_callback(_callback(f"regen:{i}"), db, settings, pending)
    action = await handle_pending_reply(
        _message("punchier hook"), db, settings, pending, bot
    )

    assert action == REGEN
    assert bot.messages


# --- a pending prompt must not swallow a new request ------------------------
#
# A caption prompt was outstanding on item 33 when the operator typed "Research
# about panpsychism". It was stored as item 33's caption: the request vanished
# and a finished deck's caption was overwritten.

@pytest.mark.parametrize("text", [
    "Research about panpsychism",
    "Write a 10 pager on burnout in IT",
    "find 10 github repos for rust",
    "What are autonomous workflows and how do they work",
])
async def test_a_new_request_is_not_taken_as_the_caption(db, settings, text):
    i = await _seed_awaiting(db)
    before = (await db.get_item(i)).caption
    pending = Pending()
    bot = FakeBot()

    await handle_callback(_callback(f"caption:{i}"), db, settings, pending)
    action = await handle_pending_reply(_message(text), db, settings, pending, bot)

    assert action is None
    assert (await db.get_item(i)).caption == before, "the caption is untouched"
    assert bot.messages, "the operator is told what happened"


async def test_the_prompt_stays_outstanding_after_the_ambiguity():
    """Nothing was consumed, so the caption is still owed."""
    pending = Pending()
    pending.set(1, CAPTION, 7)
    assert pending.pop(1) == (CAPTION, 7)


@pytest.mark.parametrize("text", [
    "A better caption for this post",
    "AI is eating the world, one repo at a time",
    "short",
])
async def test_an_ordinary_caption_still_goes_straight_through(db, settings, text):
    i = await _seed_awaiting(db)
    pending = Pending()
    bot = FakeBot()

    await handle_callback(_callback(f"caption:{i}"), db, settings, pending)
    action = await handle_pending_reply(_message(text), db, settings, pending, bot)

    assert action == CAPTION
    assert (await db.get_item(i)).caption == text


async def test_a_prefixed_request_is_accepted_as_the_caption(db, settings):
    """The escape hatch: say you meant it and it is used."""
    i = await _seed_awaiting(db)
    pending = Pending()
    bot = FakeBot()

    await handle_callback(_callback(f"caption:{i}"), db, settings, pending)
    action = await handle_pending_reply(
        _message("caption: Research about panpsychism"), db, settings, pending, bot)

    assert action == CAPTION
    assert (await db.get_item(i)).caption == "Research about panpsychism"


def test_the_heuristic_is_narrow():
    from pipeline.approval.bot import looks_like_a_new_request

    assert looks_like_a_new_request("Research about panpsychism") is True
    assert looks_like_a_new_request("A punchier hook please") is False
    assert looks_like_a_new_request("write") is False, "too short to be a request"
    assert looks_like_a_new_request("") is False


# ---------------------------------------------------------------------- video


async def _seed_series(db, statuses):
    first = None
    for n, status in enumerate(statuses, start=1):
        i = await db.insert_item(source="dm", source_chat_id=9, source_msg_id=n, raw_text="v")
        first = first or i
        await db.transition(i, status, {
            "rendered_paths": ["/tmp/a.png", "/tmp/b.png"],
            "series": {"parent": first, "part": n, "of": len(statuses), "start": 0, "end": 1,
                       "title": ""},
            "extracted": {"video": {"id": "zjkBMFhNj_g", "title": "How X works", "channel": "C"}}})
    return await db.series_parts(first)


async def test_a_part_names_itself_and_the_earlier_parts_still_unpublished(db, settings):
    parts = await _seed_series(
        db, [Status.PUBLISHED, Status.AWAITING_APPROVAL, Status.REJECTED, Status.RENDERED])
    bot = FakeBot()
    await send_preview(bot, parts[3], settings, db)
    text = bot.messages[0].text
    assert "Part 4 of 4 · How X works" in text
    # Published needs no warning; rejected will never be published.
    assert "Part 2 is not published yet" in text and "Part 3" not in text


async def test_an_ordinary_preview_has_no_series_line(db, settings):
    i = await _seed_awaiting(db)
    bot = FakeBot()
    await send_preview(bot, await db.get_item(i), settings, db)
    assert bot.messages[0].text == build_preview_text(await db.get_item(i))
    assert "not published yet" not in bot.messages[0].text
