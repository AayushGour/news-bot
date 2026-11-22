"""T384j blackbox: element slides (images + backgrounds) through the REAL stages.

Real temp ``Database`` + real ``Worker.tick`` + the real stage registry; the LLM, the
web (image search + download) and the Telegram bot are fakes. Every scenario ends in
the real ``build_html`` of the stored deck, and several in a real ``render`` (PNG)
too. Set ``T384_SHOTS=<dir>`` to keep the PNGs. No ``data/``, no ``.env``.

The operator-facing steps are the ones in docs/usage.md "Images and backgrounds".
"""
from __future__ import annotations

import copy
import itertools
import json
import os
import re
from io import BytesIO
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from pipeline.approval.bot import PHOTO
from pipeline.config import Settings
from pipeline.db import Database
from pipeline.models import Item, Status
from pipeline.revision import fetch as fetch_mod
from pipeline.revision import request as rq
from pipeline.revision.request import request_revision
from pipeline.safe_download import Downloaded
from pipeline.stages.compose import prompt_images
from pipeline.stages.render import build_html, load_theme, render
from tests.approval.test_photo_reply import PREVIEW_ID, Bot, photo_msg
from tests.approval.test_photo_reply import jpeg as operator_jpeg
from tests.approval.test_photo_reply import run as send_photo
from tests.conftest import TEST_ENV, FakeHTTP
from tests.golden.test_slide_golden import GOLDEN_DIR, _deck as golden_deck
from tests.golden.test_slide_golden import _make_images, _shrink
from tests.test_t301_blackbox import Env, ScriptLLM, act, plan, trimmed

ROOT = Path(__file__).resolve().parents[1]
THEMES = ROOT / "config" / "themes"
SHOTS = os.environ.get("T384_SHOTS")
_MSG = itertools.count(9000)

DECK = [
    {"type": "hook", "headline": "Blackwell B300 ships", "sub": "Nvidia moves its newest chip into volume."},
    {"type": "point", "headline": "Memory doubles", "bullets": ["288 GB of HBM3e per package.", "Same socket as B200."]},
    {"type": "point", "headline": "Power draw rises", "bullets": ["Racks need liquid cooling.", "1.4 kW per GPU."]},
    {"type": "takeaway", "headline": "What it means", "sub": "Capacity, not clocks, is the story."},
    {"type": "sources", "headline": "Sources", "urls": ["https://example.com/a", "https://example.com/b"]},
    {"type": "follow", "headline": "Follow for more", "sub": "Daily AI news."},
]


# ------------------------------------------------------------------ harness
@pytest.fixture
async def env(tmp_path):
    media = tmp_path / "media"
    media.mkdir()
    cfg = Settings.load(env={**TEST_ENV, "DB_PATH": str(tmp_path / "t.db")})
    cfg = replace(cfg, verify_enabled=False, media_dir=media, theme="signal")
    db = await Database(tmp_path / "t.db").connect()
    yield Env(db, ScriptLLM(), FakeHTTP(), cfg, media)
    await db.close()


def album(media: Path, item_id: int) -> list[str]:
    """Real image files in ``media/<id>/`` (three distinct shapes) and their paths."""
    d = media / str(item_id)
    d.mkdir(parents=True, exist_ok=True)
    got = _make_images(d)
    return [got["landscape"], got["wide"], got["tall"]]


async def make_item(env, *, status=Status.AWAITING_APPROVAL, slides=None, theme="signal", **fields) -> int:
    i = await env.db.insert_item(source="channel", source_chat_id=-1, source_msg_id=next(_MSG), raw_text="news")
    base = {"slides": copy.deepcopy(DECK if slides is None else slides), "caption": "A caption about the story",
            "brief": "B300 ships.", "theme": theme, "approval_msg_id": PREVIEW_ID,
            "research": [{"claim": "B300 ships", "sources": ["https://example.com/a"]}]}
    await env.db.transition(i, status, {**base, **fields})
    return i


def theme_of(name="signal") -> dict:
    return load_theme(THEMES / f"{name}.json")


def html_of(item: Item, env, theme="signal") -> str:
    return build_html(item.slides, ROOT / "templates", theme_of(theme), env.media)


def slide_html(html: str, n: int) -> str:
    """The markup of 1-based slide ``n``."""
    parts = re.split(r'(?=<div class="slide )', html)
    return next(p for p in parts if f'id="slide-{n - 1}"' in p[:400])


async def shot(item: Item, env, name: str, theme="signal") -> list[Path]:
    """A real render (Chromium) of the stored deck; keeps the PNGs when T384_SHOTS is set."""
    cfg = replace(env.cfg, theme=theme)
    out = await render(replace(item, theme_pin=None), cfg)
    paths = [Path(p) for p in out["rendered_paths"]]
    assert len(paths) == len(item.slides) and all(p.stat().st_size > 2000 for p in paths)
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        for n, p in enumerate(paths, 1):
            shutil.copy(p, Path(SHOTS) / f"{name}-{n}.png")
    return paths


def uri(path: str) -> str:
    return Path(path).resolve().as_uri()


async def reload(env, i) -> Item:
    return await env.db.get_item(i)


# ============================================================ 1. compose picks an image
async def test_1_compose_hero_on_a_point_slide_renders(env):
    i = await make_item(env, status=Status.SYNTHESIZED, slides=[], caption=None)
    paths = album(env.media, i)
    await env.db.update_fields(i, {"extracted": {"image_descriptions": [
        {"path": p, "usable": "hero", "description": d, "why": "w"}
        for p, d in zip(paths, ("a rack of GPUs", "a wide banner", "a tall render"))]}})
    slides = copy.deepcopy(DECK)
    slides[2] = {**slides[2], "image": 1, "image_mode": "hero"}  # "Power draw rises": the wide banner
    env.llm.q["compose"].append({"slides": slides[:4], "caption": "c", "hashtags": ["ai"]})
    assert await env.tick(only={Status.SYNTHESIZED}) == 1
    item = await reload(env, i)
    assert item.status is Status.COMPOSED, env.llm.unscripted
    user = [c for c in env.llm.calls if c[0] == "compose"][-1][2]
    assert "AVAILABLE IMAGES" in user and "[1] rating=hero" in user
    point = next(s for s in item.slides if s["headline"] == "Power draw rises")
    assert point["type"] == "point" and point["image"] == paths[1] and point["image_mode"] == "hero"
    n = item.slides.index(point) + 1
    cell = slide_html(html_of(item, env), n)
    assert 'class="photo hero"' in cell and f'<img src="{uri(paths[1])}"' in cell
    assert "has-bg" not in cell and "tone-" not in cell
    await shot(item, env, "s1-hero-on-point")


# ============================================================ 2. dark background
async def test_2_dark_background_on_slide_2(env):
    i = await make_item(env)
    item = await reload(env, i)
    assert await request_revision(env.db, item, origin="operator", note="dark background on slide 2", surface="telegram")
    assert await env.tick() == 1
    item = await reload(env, i)
    assert item.status is Status.COMPOSED
    assert item.slides[1]["bg"] == {"tone": "dark"} and all("bg" not in s for k, s in enumerate(item.slides) if k != 1)
    assert env.llm.n("plan") == 0, "rules fully explain it: no planner call"
    html = html_of(item, env)
    assert "tone-dark" in slide_html(html, 2) and "tone-" not in slide_html(html, 3)
    assert item.slides[1]["headline"] == DECK[1]["headline"], "text untouched"
    await shot(item, env, "s2-dark-bg")


# ============================================================ 3. web background photo
async def test_3_background_photo_of_x_via_search(env, monkeypatch):
    i = await make_item(env)
    seen = []

    async def fake_search(http, url, query):
        seen.append(query)
        return [{"url": "https://img.example/jensen.jpg"}]

    async def fake_download(http, url):
        buf = Path(env.media / "dl.jpg")
        Image.new("RGB", (1400, 900), (30, 90, 160)).save(buf, "JPEG")
        return Downloaded(blob=buf.read_bytes(), fmt="jpeg", width=1400, height=900)

    monkeypatch.setattr(fetch_mod, "image_search", fake_search)
    monkeypatch.setattr(fetch_mod, "download_public_image", fake_download)
    note = "background photo of Jensen Huang on slide 1"
    item = await reload(env, i)
    assert await request_revision(env.db, item, origin="operator", note=note, surface="telegram")
    env.llm.q["plan"].append(plan(["photo of Jensen Huang on slide 1"], act("replace_image", slide=1, query="Jensen Huang")))
    assert await env.tick() == 1
    item = await reload(env, i)
    assert item.status is Status.COMPOSED and seen == ["Jensen Huang"]
    bg = item.slides[0]["bg"]["image"]
    assert Path(bg).is_file() and Path(bg).is_relative_to(env.media.resolve()) and "image" not in item.slides[0]
    run = item.revision["runs"][-1]
    assert [(a["op"], a["outcome"]) for a in run["actions"]] == [("replace_image", "applied"), ("set_background", "applied")]
    cell = slide_html(html_of(item, env), 1)
    assert 'class="bg"' in cell and f'<img src="{uri(bg)}"' in cell and "has-bg" in cell
    await shot(item, env, "s3-web-bg")


# ============================================================ 4. operator photo reply
async def test_4_operator_photo_reply_to_background_and_regen_keeps_it(env, monkeypatch):
    i = await make_item(env)
    pool = [{"path": p, "usable": "hero", "description": f"album {n}", "why": "w"} for n, p in enumerate(album(env.media, i))]
    await env.db.update_fields(i, {"extracted": {"image_descriptions": pool}})  # an album already attached
    bot = Bot(operator_jpeg(1600, 1000))
    got, seen = await send_photo(photo_msg("bg slide 3"), env.db, env.cfg, bot, monkeypatch)
    assert got == PHOTO and not seen, "a reply to the preview is a revision, not a new item"
    item = await reload(env, i)
    assert item.status is Status.REVISION_REQUESTED
    att = item.revision_request[rq.K_ATTACHMENT]
    assert Path(att).name.startswith("op_") and Path(att).parent == env.media.resolve() / str(i)

    assert await env.tick() == 1
    item = await reload(env, i)
    assert item.status is Status.COMPOSED
    assert item.slides[2]["bg"] == {"image": att}
    assert item.revision["runs"][-1]["actions"][0]["op"] == "set_background"
    ops = [d for d in item.extracted["image_descriptions"] if d.get("operator")]
    assert [(d["path"], d["usable"]) for d in ops] == [(att, "hero")] and len(item.extracted["image_descriptions"]) == 4
    cell = slide_html(html_of(item, env), 3)
    assert f'<img src="{uri(att)}"' in cell and "has-bg" in cell
    await shot(item, env, "s4-operator-bg")

    # a later regenerate offers the operator's photo first
    await env.db.transition(i, Status.SYNTHESIZED, {"regen_note": "make it punchier"})
    env.llm.q["compose"].append({"slides": copy.deepcopy(DECK[:4]), "caption": "c", "hashtags": ["ai"]})
    assert await env.tick(only={Status.SYNTHESIZED}) == 1
    user = [c for c in env.llm.calls if c[0] == "compose"][-1][2]
    assert "[0] rating=hero — operator photo" in user
    assert prompt_images(await reload(env, i))[0]["path"] == att


async def test_4b_operator_photo_reply_as_slide_picture(env, monkeypatch):
    i = await make_item(env)
    await send_photo(photo_msg("slide 2"), env.db, env.cfg, Bot(operator_jpeg(1600, 1000)), monkeypatch)
    assert await env.tick() == 1
    item = await reload(env, i)
    att = item.extracted["image_descriptions"][0]["path"]
    assert item.slides[1]["image"] == att and item.slides[1]["image_mode"] == "inset"
    assert f'<img src="{uri(att)}"' in slide_html(html_of(item, env), 2)


# ============================================================ 5. doodle draws images
async def test_5_doodle_draws_an_inset_image_and_ignores_tones(env):
    i = await make_item(env, theme="doodle")
    img = album(env.media, i)[0]
    slides = copy.deepcopy(DECK)
    slides[1] = {**slides[1], "image": img, "image_mode": "inset"}
    slides[2] = {**slides[2], "bg": {"tone": "dark"}}
    await env.db.update_fields(i, {"slides": slides})
    item = await reload(env, i)
    html = html_of(item, env, "doodle")
    assert "style-doodle" in html and f'<img src="{uri(img)}"' in slide_html(html, 2)
    assert 'class="inset"' in slide_html(html, 2)
    assert "tone-" not in slide_html(html, 3), "doodle ignores tones"
    with_img = Image.open(BytesIO((await shot(item, env, "s5-doodle-inset", theme="doodle"))[1].read_bytes())).convert("RGB")
    no_img = await shot(replace(item, slides=[{k: v for k, v in s.items() if k not in ("image", "image_mode")}
                                                 for s in item.slides]), env, "s5-doodle-plain", theme="doodle")
    assert ImageChops.difference(with_img, Image.open(no_img[1]).convert("RGB")).getbbox(), "the image is drawn"


# ============================================================ 6. a text edit keeps bg
async def test_6_text_edit_keeps_the_background(env):
    i = await make_item(env)
    item = await reload(env, i)
    await request_revision(env.db, item, origin="operator", note="dark background on slide 2", surface="telegram")
    await env.tick()
    item = await reload(env, i)
    assert item.slides[1]["bg"] == {"tone": "dark"}
    before = copy.deepcopy(item.slides)
    await env.db.transition(i, Status.AWAITING_APPROVAL)
    assert await request_revision(env.db, await reload(env, i), origin="operator", note="shorten slide 2", surface="telegram")
    env.llm.q["plan"].append(plan(["shorten slide 2"], act("edit_slide", slide=2, instruction="shorter")))
    edited = trimmed(before[1])
    edited["bg"] = {"tone": "light"}  # a model must never be able to change it
    env.llm.q["edit"].append(edited)
    assert await env.tick() == 1
    item = await reload(env, i)
    assert item.status is Status.COMPOSED and item.slides[1]["bullets"] != before[1]["bullets"]
    assert item.slides[1]["bg"] == {"tone": "dark"}
    assert "tone-dark" in slide_html(html_of(item, env), 2)


# ============================================================ 7. old deck re-renders to the golden
@pytest.mark.parametrize("theme", ["signal", "doodle"])
async def test_7_pre_t384_deck_renders_identically_to_the_golden(env, theme):
    img = _make_images(env.media.parent)
    slides = json.loads(json.dumps(golden_deck(img)))
    assert not any("bg" in s for s in slides), "an old stored deck has no bg"
    item = Item(id=1, source="channel", status=Status.COMPOSED, slides=slides)
    cfg = replace(env.cfg, theme=theme)
    out = await render(item, cfg)
    bad = []
    for n, p in enumerate(out["rendered_paths"], 1):
        with Image.open(GOLDEN_DIR / theme / f"{n:02d}.png") as want:
            if ImageChops.difference(_shrink(Path(p)), want.convert("RGB")).getbbox():
                bad.append(n)
    assert not bad, f"{theme}: slides differ from golden: {bad}"


# ============================================================ 8. the docs/usage.md tables, row by row
@pytest.mark.parametrize("note,slide,want", [
    ("dark background on slide 3", 3, {"tone": "dark"}),
    ("light background on slide 3", 3, {"tone": "light"}),
    ("remove the background on slide 2", 2, None),
])
async def test_8_usage_doc_typed_phrasings(env, note, slide, want):
    i = await make_item(env, slides=[{**s, "bg": {"tone": "dark"}} if k == 1 else s for k, s in enumerate(DECK)])
    assert await request_revision(env.db, await reload(env, i), origin="operator", note=note, surface="telegram")
    assert await env.tick() == 1
    item = await reload(env, i)
    assert item.status is Status.COMPOSED and item.slides[slide - 1].get("bg") == want


async def test_8_dark_photo_background_on_slide_1_uses_the_slides_own_image(env):
    i = await make_item(env)
    img = album(env.media, i)[0]
    slides = copy.deepcopy(DECK)
    slides[0] = {**slides[0], "image": img, "image_mode": "inset"}
    await env.db.update_fields(i, {"slides": slides})
    await request_revision(env.db, await reload(env, i), origin="operator", note="dark photo background on slide 1", surface="telegram")
    assert await env.tick() == 1
    item = await reload(env, i)
    assert item.slides[0]["bg"] == {"tone": "dark", "image": img}
    assert "tone-dark" in slide_html(html_of(item, env), 1)


@pytest.mark.parametrize("caption,reply,n,field", [
    ("background 3", PREVIEW_ID, 3, "bg"),   # replying to the preview
    ("{id}: slide 3", None, 3, "image"),     # no reply: the id prefix addresses the item
])
async def test_8_usage_doc_photo_captions(env, monkeypatch, caption, reply, n, field):
    i = await make_item(env)
    msg = photo_msg(caption.format(id=i), reply_to=reply)
    got, _ = await send_photo(msg, env.db, env.cfg, Bot(operator_jpeg(1600, 1000)), monkeypatch)
    assert got == PHOTO and await env.tick() == 1
    item = await reload(env, i)
    assert field in item.slides[n - 1] and item.status is Status.COMPOSED


async def test_8_usage_doc_photo_without_caption_or_too_small_saves_nothing(env, monkeypatch):
    from pipeline.approval import photo_reply as pr
    i = await make_item(env)
    for msg, blob, copy_ in ((photo_msg(caption=None), operator_jpeg(1600, 1000), pr.NEEDS_CAPTION),
                             (photo_msg("slide 3"), operator_jpeg(600, 400), pr.TOO_SMALL)):
        bot = Bot(blob)
        await send_photo(msg, env.db, env.cfg, bot, monkeypatch)
        assert [m.text for m in bot.messages] == [copy_]
    assert (await reload(env, i)).status is Status.AWAITING_APPROVAL
    assert not [p for p in env.media.rglob("*") if p.is_file()]
