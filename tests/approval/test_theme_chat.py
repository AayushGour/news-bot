"""T388d: the template conversation in the bot, through the real handlers. The bot, model and
renderer are fakes; the store is the real one on a temp file (conftest isolates it)."""
from __future__ import annotations

import asyncio
import io
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pipeline import theme_store as S
from pipeline.approval import theme_chat as T
from pipeline.approval.bot import Pending, register_approval
from pipeline.stages import render
from tests.test_theme_draft import GOOD, StubLLM

OP = 424242
APPROVAL_MSG = 900


def _png() -> bytes:
    from PIL import Image

    img = Image.frombytes("RGB", (1000, 1000), os.urandom(1000 * 1000 * 3))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


PNG = _png()


class FakeBot:
    def __init__(self):
        self.sent, self.albums, self.edited, self.deleted = [], [], [], []
        self.fail_render = False
        self.downloads = 0

    async def send_message(self, chat_id=None, text="", reply_markup=None, **kw):
        await asyncio.sleep(0)  # a real suspension point: concurrent updates interleave here
        self.sent.append((text, reply_markup))
        return SimpleNamespace(message_id=100 + len(self.sent))

    async def send_media_group(self, chat_id=None, media=None, **kw):
        self.albums.append(media)
        return [SimpleNamespace(message_id=1)]

    async def edit_message_text(self, text="", chat_id=None, message_id=None, reply_markup=None, **kw):
        self.edited.append((text, message_id))

    async def delete_message(self, chat_id=None, message_id=None):
        self.deleted.append(message_id)

    async def send_chat_action(self, **kw):
        pass

    async def download(self, file, destination):
        await asyncio.sleep(0)
        self.downloads += 1
        Path(destination).write_bytes(PNG)

    @property
    def texts(self):
        return [t for t, _ in self.sent]


class FakeDB:
    async def get_item_by_approval_msg(self, mid):
        return None

    async def get_item(self, i):
        return None

    async def list_by_status(self, *a, **k):
        return []


class App:
    def __init__(self, tmp_path, monkeypatch, llm=None):
        self.bot, self.media = FakeBot(), tmp_path / "media"
        self.media.mkdir()
        self.scratch_seen = []
        self.fail_render = False
        app = self

        async def fake_render(theme, out_dir):
            Path(out_dir).mkdir(parents=True)
            app.scratch_seen.append(Path(out_dir))
            if app.fail_render:
                raise RuntimeError("boom secret")
            paths = [Path(out_dir) / f"s{i}.png" for i in range(5)]
            for p in paths:
                p.write_bytes(b"x")
            return paths

        monkeypatch.setattr(render, "render_sample", fake_render)
        self.llm = llm or StubLLM(dict(GOOD))
        self.intake = []
        import pipeline.intake.bot_intake as bi

        async def fake_dm(message, db, settings, download=None, reply=None):
            self.intake.append(message)
            return "intake"

        monkeypatch.setattr(bi, "handle_dm", fake_dm)
        settings = SimpleNamespace(operator_user_id=OP, media_dir=self.media, revise_enabled=True)
        self.pending = Pending()
        self.on_cb, self.on_msg = register_approval(
            None, FakeDB(), settings, self.bot, self.pending, llm=self.llm)

    async def say(self, text, user=OP, photo=False, reply_to=None, group=None, size=1000):
        msg = SimpleNamespace(
            from_user=SimpleNamespace(id=user), chat=SimpleNamespace(id=1), message_id=7,
            text=None if photo else text, caption=text if photo else None,
            photo=[SimpleNamespace(file_size=size)] if photo else None, document=None,
            media_group_id=group,
            reply_to_message=SimpleNamespace(message_id=reply_to) if reply_to else None,
            answer=self._answer)
        return await self.on_msg(msg)

    async def _answer(self, t, **kw):
        self.bot.sent.append((t, kw.get("reply_markup")))

    async def tap(self, data, user=OP):
        out = {"toasts": [], "edits": []}

        async def answer(t="", **kw):
            await asyncio.sleep(0)
            out["toasts"].append(t)

        async def edit_text(t, **kw):
            out["edits"].append((t, kw.get("reply_markup")))
        cb = SimpleNamespace(data=data, from_user=SimpleNamespace(id=user), answer=answer,
                             message=SimpleNamespace(edit_text=edit_text))
        out["ret"] = await self.on_cb(cb)
        return SimpleNamespace(**out)

    def scratch_dirs(self):
        return list(self.media.glob(".tpl-*"))


@pytest.fixture
def app(tmp_path, monkeypatch):
    return App(tmp_path, monkeypatch)


def buttons(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def all_cb_data(app):
    return [d for _, m in app.bot.sent if m for d in buttons(m)]


# ---- /templates list and cards
async def test_list_has_buttons_new_and_short_callbacks(app):
    await app.say("/templates")
    text, markup = app.bot.sent[-1]
    assert text == T.LIST_HEADER
    data = buttons(markup)
    assert "tpl:open:aurora" in data and data[-1] == "tpl:new"
    assert all(len(d.encode()) <= 64 for d in data)


def test_callbacks_for_longest_name_fit_64_bytes():
    name = "a" * S.NAME_MAX
    assert all(len(T.cb(v, name).encode()) <= 64 for v in T.NAME_VERBS)


def test_cb_refuses_oversize_data():
    with pytest.raises(ValueError):
        T.cb("resetc", "a" * 60)


async def test_card_variants(app):
    r = await app.tap("tpl:open:aurora")
    d = buttons(r.edits[0][1])
    assert "tpl:hide:aurora" in d and "tpl:del:aurora" not in d and "tpl:reset:aurora" not in d
    await S.save("aurora", "aurora", {"accent": "#112233"})
    d = buttons((await app.tap("tpl:open:aurora")).edits[0][1])
    assert "tpl:reset:aurora" in d and "tpl:del:aurora" not in d
    await S.save("sunset", "aurora", {"accent": "#112233"})
    d = buttons((await app.tap("tpl:open:sunset")).edits[0][1])
    assert "tpl:del:sunset" in d and "tpl:reset:sunset" not in d


async def test_delete_needs_second_tap_and_keep_it_changes_nothing(app):
    await S.save("sunset", "aurora", {"accent": "#112233"})
    r = await app.tap("tpl:del:sunset")
    assert "Delete sunset for good?" in r.edits[0][0] and S.get("sunset")
    assert "tpl:open:sunset" in buttons(r.edits[0][1])  # Keep it
    await app.tap("tpl:open:sunset")
    assert S.get("sunset")
    await app.tap("tpl:delc:sunset")
    assert S.get("sunset") is None


async def test_reset_only_edited_builtin_and_confirmed(app):
    r = await app.tap("tpl:reset:aurora")  # not edited
    assert r.toasts == ["Only an edited built-in can be reset."]
    await S.save("aurora", "aurora", {"accent": "#112233"})
    r = await app.tap("tpl:reset:aurora")
    assert "Reset aurora" in r.edits[0][0] and S.get("aurora")
    await app.tap("tpl:resetc:aurora")
    assert S.get("aurora") is None


async def test_delete_refused_for_builtin(app):
    r = await app.tap("tpl:del:aurora")
    assert r.toasts == ["Built-in templates can't be deleted."]
    r = await app.tap("tpl:delc:aurora")
    assert S.builtin_names() and "aurora" in S.builtin_names()


async def test_hide_last_visible_is_refused_with_store_message(app):
    keep = S.builtin_names()[0]
    for n in S.builtin_names()[1:]:
        await S.hide(n)
    r = await app.tap(f"tpl:hide:{keep}")
    assert r.toasts == ["Keep at least one template visible."]
    assert S.visible_names() == [keep]


async def test_hide_and_unhide(app):
    r = await app.tap("tpl:hide:aurora")
    assert r.toasts == [T.HIDDEN] and "aurora" not in S.visible_names()
    r = await app.tap("tpl:show:aurora")
    assert r.toasts == [T.UNHIDDEN] and "aurora" in S.visible_names()


async def test_unknown_name_says_gone_and_redraws(app):
    r = await app.tap("tpl:open:nosuch")
    assert r.toasts == [T.GONE] and r.edits[0][0] == T.LIST_HEADER


@pytest.mark.parametrize("data", ["tpl:evil:aurora", "tpl:open:Aurora", "tpl:open:../x", "tpl:open",
                                  "tpl:go:aurora", "tpl:open:aurora:x", "tpl:open:1abc", "tpl:open:a", "tpl:open:" + "a" * 25, "tpl:hide:a b", "tpl::x"])
async def test_bad_callback_data_ignored(app, data):
    r = await app.tap(data)
    assert r.ret is None and r.toasts == [""] and not r.edits  # answered, nothing else


async def test_preview_saved_template_sends_album_and_cleans_scratch(app):
    await app.tap("tpl:prev:aurora")
    assert len(app.bot.albums) == 1 and len(app.bot.albums[0]) == 5
    assert app.bot.albums[0][0].caption == "Preview: aurora (5 sample slides)"
    assert app.scratch_seen and not any(p.exists() for p in app.scratch_seen)
    assert app.bot.texts[-1].startswith("aurora")


async def test_preview_render_failure_cleans_scratch_and_hides_error(app):
    app.fail_render = True
    await app.tap("tpl:prev:aurora")
    assert app.scratch_seen and not any(p.exists() for p in app.scratch_seen)
    assert app.bot.texts[-1] == T.PREVIEW_FAILED and "boom" not in " ".join(app.bot.texts)


# ---- the draft flow
async def test_new_with_text_then_draft_review_save(app):
    await app.say("/newtemplate warm dusk look")
    assert app.bot.texts[-1].startswith("Got your description.")
    assert buttons(app.bot.sent[-1][1]) == ["tpl:go", "tpl:cancel"]
    assert not app.llm.calls  # nothing until Draft it
    await app.tap("tpl:go")
    assert app.llm.calls[0]["role"] == "good"
    assert len(app.bot.albums) == 1 and app.bot.albums[0][0].caption == "Preview: sunset (5 sample slides)"
    text, markup = app.bot.sent[-1]
    assert text.startswith("sunset · based on aurora\n") and buttons(markup) == [
        "tpl:save", "tpl:revise", "tpl:discard"]
    assert S.get("sunset") is None  # not saved yet
    await app.tap("tpl:save")
    assert S.get("sunset")["base"] == "aurora"
    assert app.bot.texts[-1] == T.SAVED.format(name="sunset")
    assert app.pending.peek(OP) is None
    assert not app.scratch_dirs()


async def test_draft_it_with_nothing_is_refused(app):
    await app.say("/newtemplate")
    r = await app.tap("tpl:go")
    assert r.toasts == [T.NOTHING] and not app.llm.calls


async def test_second_newtemplate_while_open(app):
    await app.say("/newtemplate")
    await app.say("/newtemplate")
    assert app.bot.texts[-1] == T.ALREADY_OPEN


async def test_album_of_three_photos_one_ack_no_model_call(app):
    await app.say("/newtemplate")
    for _ in range(3):
        assert await app.say("", photo=True, group="g1") == T.TPL
    acks = [t for t in app.bot.texts if "screenshot" in t and "added" in t]
    assert len(acks) == 1 and app.bot.edited[-1][0].startswith("3 screenshots added")
    assert not app.llm.calls
    assert len(list(app.scratch_dirs()[0].glob("img_*"))) == 3
    assert not list(app.scratch_dirs()[0].glob("dl*"))  # downloaded temp removed


async def test_fifth_photo_refused_first_four_kept(app):
    await app.say("/newtemplate")
    for g in "abcde":
        await app.say("", photo=True, group=g)
    assert app.bot.texts[-1] == T.TOO_MANY
    assert len(list(app.scratch_dirs()[0].glob("img_*"))) == 4


async def test_bad_image_refused_and_leaves_nothing(app, monkeypatch):
    await app.say("/newtemplate")

    async def junk(file, destination):
        Path(destination).write_bytes(b"not an image")

    app.bot.download = junk
    await app.say("", photo=True)
    assert app.bot.texts[-1] == T.BAD_IMAGE
    assert not list(app.scratch_dirs()[0].iterdir())


async def test_screenshots_use_vision_and_are_deleted_after_draft(app):
    await app.say("/newtemplate")
    await app.say("", photo=True)
    d = app.scratch_dirs()[0]
    await app.tap("tpl:go")
    assert app.llm.calls[0]["role"] == "vision" and len(app.llm.calls[0]["images"]) == 1
    assert not list(d.glob("img_*"))  # used, gone
    await app.tap("tpl:discard")
    assert not app.scratch_dirs() and app.bot.texts[-1] == T.DISCARDED


async def test_discard_and_cancel_save_nothing(app):
    await app.say("/newtemplate look")
    await app.tap("tpl:cancel")
    assert S.get("sunset") is None and app.bot.texts[-1] == T.DISCARDED
    assert app.pending.peek(OP) is None


async def test_revise_via_pending_text_then_save_edit_of_builtin(app):
    app.llm.results[:] = [dict(GOOD), {**GOOD, "knobs": {"accent": "#00ff00"}}]
    await app.say("/newtemplate look")
    await app.tap("tpl:go")
    await app.tap("tpl:revise")
    assert app.bot.texts[-1] == T.REVISE_PROMPT and app.pending.peek(OP) == (T.TPL, 0)
    assert await app.say("make it green") == T.TPL
    assert app.pending.peek(OP) is None
    assert "make it green" in app.llm.calls[1]["user"] and "#FF8800" in app.llm.calls[1]["user"]
    await app.tap("tpl:save")
    assert S.get("sunset")["knobs"]["accent"] == "#00FF00"


async def test_model_failure_keeps_inputs_and_offers_retry(app):
    app.llm.results.clear()
    app.llm.results.extend(["garbage", "garbage", dict(GOOD)])
    await app.say("/newtemplate warm look")
    await app.tap("tpl:go")
    assert app.bot.texts[-1] == T.DRAFT_FAILED
    assert buttons(app.bot.sent[-1][1]) == ["tpl:go", "tpl:cancel"]
    await app.tap("tpl:go")  # inputs kept
    assert app.bot.texts[-1].startswith("sunset")


async def test_render_failure_in_draft_still_reviewable_and_cleans(app):
    app.fail_render = True
    await app.say("/newtemplate look")
    await app.tap("tpl:go")
    assert app.bot.texts[-1] == T.RENDER_FAILED and "boom" not in " ".join(app.bot.texts)
    assert buttons(app.bot.sent[-1][1]) == ["tpl:revise", "tpl:discard"]
    assert not any(p.exists() for p in app.scratch_seen)


async def test_bad_hex_repaired_summary_shows_effective_values(app):
    app.llm.results[:] = [{"name": "x1", "base": "aurora", "summary": "s",
                           "knobs": {"accent": "#zzz", "fg": "#777777", "bg": "#888888"}}]
    await app.say("/newtemplate look")
    await app.tap("tpl:go")
    assert "accent #FFB27D" in app.bot.texts[-1] and T.READABILITY in app.bot.texts[-1]


async def test_edit_builtin_overwrites_and_keeps_name(app):
    app.llm.results[:] = [{"name": "ignored", "base": "aurora", "summary": "s",
                           "knobs": {"accent": "#112233"}}]
    await app.tap("tpl:edit:aurora")
    assert app.bot.texts[-1].startswith("Editing aurora.")
    await app.say("make it blue")
    await app.tap("tpl:go")
    assert app.llm.calls[0]["user"].count("aurora") >= 1
    await app.tap("tpl:save")
    assert S.get("aurora")["knobs"]["accent"] == "#112233"


async def test_save_store_refusal_surfaced_draft_kept(app):
    app.llm.results[:] = [{**GOOD, "name": "sunset"}]
    await app.say("/newtemplate look")
    await app.tap("tpl:go")

    async def refuse(*a, **k):
        raise S.ThemeStoreError("That name is taken.")

    import pipeline.approval.theme_chat as tc
    orig, tc.store.save = tc.store.save, refuse
    try:
        r = await app.tap("tpl:save")
    finally:
        tc.store.save = orig
    assert r.toasts == ["That name is taken."]
    r = await app.tap("tpl:save")
    assert S.get("sunset")


async def test_save_unexpected_error_does_not_leave_draft_stuck(app):
    app.llm.results[:] = [{**GOOD, "name": "sunset"}]
    await app.say("/newtemplate look")
    await app.tap("tpl:go")

    async def disk_full(*a, **k):
        raise OSError("No space left on device")

    import pipeline.approval.theme_chat as tc
    orig, tc.store.save = tc.store.save, disk_full
    try:
        r = await app.tap("tpl:save")
    finally:
        tc.store.save = orig
    assert r.toasts == [tc.SAVE_FAILED]
    await app.tap("tpl:save")  # back in REVIEW, so a retry works
    assert S.get("sunset")


# ---- expiry
async def test_idle_30_min_expires_taps_and_cleans_scratch(app, monkeypatch):
    assert T.EXPIRY_S == 30 * 60
    await app.say("/newtemplate look")
    await app.say("", photo=True)
    assert app.scratch_dirs()
    monkeypatch.setattr(T, "EXPIRY_S", -1)  # "30 minutes later"
    r = await app.tap("tpl:go")
    assert r.toasts == [T.EXPIRED] and not app.llm.calls
    assert not app.scratch_dirs() and app.pending.peek(OP) is None
    r = await app.tap("tpl:save")
    assert r.toasts == [T.EXPIRED] and S.get("sunset") is None


async def test_not_yet_expired_draft_works(app):
    await app.say("/newtemplate look")
    assert (await app.tap("tpl:go")).toasts == [""]


# ---- routing
async def test_bare_photo_with_no_draft_is_news(app):
    await app.say("", photo=True)
    assert len(app.intake) == 1 and not app.scratch_dirs()


async def test_photo_replying_to_item_during_draft_goes_to_t384(app, monkeypatch):
    await app.say("/newtemplate")
    called = []

    async def fake_reply(message, db, settings, bot, pending, download):
        called.append(1)
        return "photo"

    monkeypatch.setattr("pipeline.approval.bot.handle_photo_reply", fake_reply)
    assert await app.say("slide 2", photo=True, reply_to=APPROVAL_MSG) == "photo"
    assert called and not app.scratch_dirs()


async def test_text_without_waiting_draft_is_ordinary_intake(app):
    await app.say("/newtemplate")  # collect: text is the description
    await app.tap("tpl:cancel")
    await app.say("some news about something")
    assert len(app.intake) == 1


async def test_command_while_draft_waiting_still_runs(app):
    await app.say("/newtemplate")
    await app.say("/templates")
    assert app.bot.texts[-1] == T.LIST_HEADER and app.pending.peek(OP) == (T.TPL, 0)


async def test_item_reply_displaces_template_slot_with_message(app):
    from pipeline.approval.bot import REGEN, _displaced_text
    await app.say("/newtemplate")
    displaced = app.pending.set(OP, REGEN, 5)
    assert "template" in _displaced_text(displaced)


# ---- authorisation
async def test_non_operator_ignored_everywhere(app):
    assert await app.say("/templates", user=1) is None
    assert await app.say("/newtemplate", user=1) is None
    assert await app.say("", photo=True, user=1) is None
    r = await app.tap("tpl:hide:aurora", user=1)
    assert r.ret is None and not r.toasts and "aurora" in S.visible_names()
    assert not app.bot.sent and not app.intake and not app.scratch_dirs()


def test_sweep_removes_leftover_dirs_but_never_follows_a_symlink(tmp_path):
    media, outside = tmp_path / "m", tmp_path / "outside"
    (media / ".tpl-aa" / "sub").mkdir(parents=True)
    (media / ".tpl-aa" / "sub" / "f").write_bytes(b"x")
    (media / "keep").mkdir()
    (media / ".tplfile").write_bytes(b"x")
    outside.mkdir()
    (outside / "precious").write_bytes(b"x")
    (media / ".tpl-x").symlink_to(outside, target_is_directory=True)
    assert T.sweep_scratch(media) == 1
    assert not (media / ".tpl-aa").exists() and (media / "keep").exists()
    assert (outside / "precious").exists() and (media / ".tpl-x").is_symlink()
    assert T.sweep_scratch(tmp_path / "missing") == 0


# ---- concurrency (aiogram runs each update as its own task)
async def test_six_concurrent_photos_keep_four_and_refuse_the_rest(app):
    await app.say("/newtemplate")
    await asyncio.gather(*(app.say("", photo=True) for _ in range(6)))
    assert len(list(app.scratch_dirs()[0].glob("img_*"))) == 4
    assert app.bot.texts.count(T.TOO_MANY) == 2


async def test_concurrent_album_gets_one_ack_edited_in_place(app):
    await app.say("/newtemplate")
    await asyncio.gather(*(app.say("", photo=True, group="g") for _ in range(3)))
    acks = [t for t in app.bot.texts if "added" in t]
    assert len(acks) == 1 and app.bot.edited[-1][0].startswith("3 screenshots added")


async def test_double_tap_draft_it_drafts_once(app):
    await app.say("/newtemplate look")
    await asyncio.gather(app.tap("tpl:go"), app.tap("tpl:go"))
    assert len(app.llm.calls) == 1 and len(app.bot.albums) == 1
    assert app.bot.texts[-1].startswith("sunset")


# ---- edges from review
async def test_armed_slot_but_draft_expired_says_so_and_is_not_news(app, monkeypatch):
    await app.say("/newtemplate")
    monkeypatch.setattr(T, "EXPIRY_S", -1)
    assert await app.say("warm colours please") == T.TPL
    assert app.bot.texts[-1] == T.EXPIRED and not app.intake and app.pending.peek(OP) is None
    await app.say("later news text here")
    assert len(app.intake) == 1


async def test_oversize_file_refused_before_download(app):
    from pipeline.safe_download import MAX_IMAGE_BYTES
    await app.say("/newtemplate")
    await app.say("", photo=True, size=MAX_IMAGE_BYTES + 1)
    assert app.bot.texts[-1] == T.BAD_IMAGE and app.bot.downloads == 0
    await app.say("", photo=True, size=MAX_IMAGE_BYTES)
    assert app.bot.downloads == 1


async def test_photo_caption_joins_the_description(app):
    await app.say("/newtemplate")
    await app.say("copy the colours", photo=True)
    await app.tap("tpl:go")
    assert "copy the colours" in app.llm.calls[0]["user"]


async def test_displacing_another_slot_is_logged(app, caplog):
    import logging
    app.pending.set(OP, "regen", 5)
    with caplog.at_level(logging.INFO):
        await app.say("/newtemplate")
    assert "replaced a pending regen on item 5" in caplog.text
