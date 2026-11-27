"""T388d blackbox: the whole template flow through the real register_approval handlers.

Fakes: Telegram bot, LLM. Real: theme_store on tmp state, theme_draft, theme_chat, and (where
marked) the real render_sample with headless Chromium.
"""

from __future__ import annotations

import asyncio

import pytest

from pipeline import theme_store as S
from pipeline.approval import theme_chat as T
from pipeline.stages import render
from tests.approval.test_theme_chat import OP, App, all_cb_data, buttons
from tests.test_theme_draft import GOOD, StubLLM

REAL_RENDER = render.render_sample


@pytest.fixture
def app(tmp_path, monkeypatch):
    return App(tmp_path, monkeypatch)


def use_real_render(app, monkeypatch):
    monkeypatch.setattr(render, "render_sample", REAL_RENDER)


async def test_full_flow_real_render_save_rotation_and_templates_list(tmp_path, monkeypatch):
    app = App(tmp_path, monkeypatch, llm=StubLLM(
        {**GOOD, "name": "sunset", "knobs": {"accent": "#ff8800", "fg": "#777777", "bg": "#888888"}},
        {**GOOD, "name": "sunset", "knobs": {"accent": "#00aa44", "pattern": "dots"}}))
    use_real_render(app, monkeypatch)
    await app.say("/newtemplate")
    # album of 3 concurrent screenshots -> one ack, no model call
    await asyncio.gather(*(app.say("", photo=True, group="g1") for _ in range(3)))
    assert not app.llm.calls and app.bot.downloads == 3
    await app.say("copy the colours and the serif font")
    await app.tap("tpl:go")
    assert app.llm.calls[0]["role"] == "vision" and len(app.llm.calls[0]["images"]) == 3
    assert len(app.bot.albums) == 1 and len(app.bot.albums[0]) == 5  # real render: 5 PNGs
    summary, markup = app.bot.sent[-1]
    assert "sunset" in summary and "readability" in summary  # AC5: repaired contrast surfaced
    assert buttons(markup) == ["tpl:save", "tpl:revise", "tpl:discard"]
    assert not app.scratch_dirs() or all(p.is_dir() for p in app.scratch_dirs())
    # revise via text
    await app.tap("tpl:revise")
    await app.say("make it green with dots")
    assert len(app.llm.calls) == 2 and "dots" in app.bot.texts[-1] or "green" in str(app.llm.calls[1]["user"])
    r = await app.tap("tpl:save")
    assert r.toasts == ["Saved."]
    rec = S.get("sunset")
    assert rec and rec["knobs"].get("accent") == "#00AA44"
    t = S.apply_knobs(S.builtin_theme(rec["base"]), rec["knobs"])
    assert S.contrast(t["fg"], t["bg"]) >= 4.5
    assert "sunset" in render.available_themes()
    assert {render.resolve_theme("rotate", i)["name"] for i in range(1, 40)} >= {"sunset"}
    await app.say("/templates")
    assert any("sunset (mine)" in b.text for _, m in app.bot.sent if m
               for row in m.inline_keyboard for b in row)
    assert not app.scratch_dirs()


async def test_real_render_of_saved_card_preview(tmp_path, monkeypatch):
    app = App(tmp_path, monkeypatch)
    use_real_render(app, monkeypatch)
    await app.say("/templates")
    r = await app.tap("tpl:prev:signal")
    assert len(app.bot.albums[-1]) == 5 and r.toasts
    assert not app.scratch_dirs()


async def test_discard_cleans_scratch_with_screenshots_present(app):
    await app.say("/newtemplate")
    await app.say("", photo=True)
    assert app.scratch_dirs()
    await app.tap("tpl:cancel")
    assert not app.scratch_dirs() and app.pending.peek(OP) is None
    await app.say("/newtemplate look")
    await app.tap("tpl:go")
    await app.tap("tpl:discard")
    assert S.get("sunset") is None and not app.scratch_dirs()


async def test_card_actions_end_to_end(app):
    await S.save("mine", "aurora", {"accent": "#112233"})
    await S.save("riso", "riso", {"accent": "#445566"})
    # hide / unhide
    r = await app.tap("tpl:hide:mine")
    assert r.toasts == [T.HIDDEN] and "mine" not in S.visible_names()
    r = await app.tap("tpl:show:mine")
    assert r.toasts == [T.UNHIDDEN] and "mine" in S.visible_names()
    # reset confirm then keep
    r = await app.tap("tpl:reset:riso")
    assert r.edits[-1][0] == T.CONFIRM_RESET.format(name="riso") and S.get("riso")
    await app.tap("tpl:open:riso")
    assert S.get("riso")
    await app.tap("tpl:resetc:riso")
    assert S.get("riso") is None
    # reset of an unedited built-in / of a custom refused
    r = await app.tap("tpl:reset:riso")
    assert r.toasts and "edited" in r.toasts[-1].lower()
    r = await app.tap("tpl:reset:mine")
    assert S.get("mine")
    # delete: built-in refused, custom needs confirm
    r = await app.tap("tpl:del:aurora")
    assert "aurora" in S.builtin_names() and r.toasts
    await app.tap("tpl:del:mine")
    assert S.get("mine")
    await app.tap("tpl:delc:mine")
    assert S.get("mine") is None
    # edit (describe) a built-in enters COLLECT with that name, save overwrites it
    app.llm.results[:] = [{**GOOD, "name": "whatever", "base": "aurora", "knobs": {"radius": "large"}}]
    await app.tap("tpl:edit:aurora")
    assert app.bot.texts[-1].startswith("Editing aurora")
    await app.say("rounder please")
    await app.tap("tpl:go")
    await app.tap("tpl:save")
    assert S.get("aurora")["knobs"]["radius"] == "large" and "whatever" not in S.visible_names()


async def test_last_visible_refused_end_to_end(app):
    others = [n for n in S.builtin_names() if n != "tidal"]
    for n in others:
        await app.tap(f"tpl:hide:{n}")
    r = await app.tap("tpl:hide:tidal")
    assert r.toasts == ["Keep at least one template visible."] and S.visible_names() == ["tidal"]


async def test_routing_matrix(app, monkeypatch):
    await app.say("", photo=True)                       # bare photo, no draft -> news
    assert len(app.intake) == 1
    await app.say("/newtemplate")
    await app.say("/templates")                          # slash command mid-draft still runs
    assert app.bot.texts[-1] == T.LIST_HEADER
    assert await app.say("", photo=True) == T.TPL        # photo during draft -> draft
    assert len(app.intake) == 1
    called = []

    async def fake_reply(message, db, settings, bot, pending, download):
        called.append(1)
        return "photo"
    with monkeypatch.context() as m:
        m.setattr("pipeline.approval.bot.handle_photo_reply", fake_reply)
        assert await app.say("fix", photo=True, reply_to=900) == "photo" and called
    # expiry: text -> EXPIRED, not news (a fresh draft; the item reply above displaced the slot)
    await app.tap("tpl:cancel")
    await app.say("/newtemplate")
    monkeypatch.setattr(T, "EXPIRY_S", -1)
    await app.say("warm colours")
    assert app.bot.texts[-1] == T.EXPIRED and len(app.intake) == 1
    r = await app.tap("tpl:save")
    assert r.toasts == [T.EXPIRED] and not S.list_records()
    assert not app.scratch_dirs()


async def test_callback_data_within_64_bytes_for_longest_names(app):
    long = "a" * 24
    await S.save(long, "aurora", {"accent": "#112233"})
    await S.hide("riso")
    await S.save("carbon", "carbon", {"accent": "#112233"})
    await app.say("/templates")
    for n in (long, "riso", "carbon"):
        for verb in ("open", "prev", "edit", "hide", "show", "reset", "del"):
            await app.tap(f"tpl:{verb}:{n}")
    await app.say("/newtemplate x")
    await app.say("", photo=True)
    await app.tap("tpl:go")
    data = all_cb_data(app)
    assert data and all(len(d.encode()) <= 64 for d in data)
    # edits (card/confirm views) too
    async def grab():
        return None
    r = await app.tap(f"tpl:del:{long}")
    for _, m in r.edits:
        assert all(len(d.encode()) <= 64 for d in buttons(m))


async def test_non_operator_cannot_touch_anything(app):
    await S.save("mine", "aurora", {})
    for data in ("tpl:delc:mine", "tpl:hide:mine", "tpl:new", "tpl:go", "tpl:save"):
        r = await app.tap(data, user=999)
        assert r.ret is None and not r.toasts
    await app.say("/newtemplate", user=999)
    await app.say("make it red", user=999)
    assert S.get("mine") and not app.bot.sent and not app.scratch_dirs() and not app.llm.calls


async def test_double_tap_save_is_meaningful_when_save_yields(app, monkeypatch):
    """store.save really suspends here, so the second tap lands mid-save."""
    await app.say("/newtemplate look")
    await app.tap("tpl:go")
    calls = []
    orig = S.save

    async def slow_save(*a, **k):
        calls.append(1)
        await asyncio.sleep(0.01)
        return await orig(*a, **k)

    monkeypatch.setattr(T.store, "save", slow_save)
    r1, r2 = await asyncio.gather(app.tap("tpl:save"), app.tap("tpl:save"))
    assert len(calls) == 1
    assert app.bot.texts.count(T.SAVED.format(name="sunset")) == 1
    assert sorted(r1.toasts + r2.toasts) == sorted(["Saved.", T.STILL_WORKING])


async def test_save_failure_oserror_returns_to_review_then_retry(app, monkeypatch):
    await app.say("/newtemplate look")
    await app.tap("tpl:go")

    async def boom(*a, **k):
        raise OSError("disk /secret/path full")
    with monkeypatch.context() as m:
        m.setattr(T.store, "save", boom)
        r = await app.tap("tpl:save")
    assert r.toasts == [T.SAVE_FAILED] and "secret" not in str(app.bot.sent)
    r = await app.tap("tpl:save")
    assert r.toasts == ["Saved."]


async def test_no_scratch_left_after_every_exit_path(app):
    app.llm.results[:] = [dict(GOOD), dict(GOOD, name="sunset-two")]
    await app.say("/newtemplate")
    await app.say("", photo=True)
    await app.say("look")
    await app.tap("tpl:go")                 # review
    await app.tap("tpl:revise")
    await app.say("", photo=True)
    await app.say("more")
    await app.tap("tpl:save")
    assert not app.scratch_dirs()
    app.fail_render = True                  # render failure path
    app.llm.results[:] = [dict(GOOD, name="other")]
    await app.say("/newtemplate look")
    await app.tap("tpl:go")
    assert app.bot.texts[-1] == T.RENDER_FAILED and "boom" not in " ".join(app.bot.texts)
    await app.tap("tpl:discard")
    assert not app.scratch_dirs()
