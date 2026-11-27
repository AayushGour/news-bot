"""Chat templates in the bot (T388d): /templates, /newtemplate, the draft conversation.

One draft per operator, in memory (a restart just starts over). Screenshots live in a scratch
dir until the draft ends; sample renders live in their own scratch dir for one send. The model
only fills validated knobs (``theme_draft``); nothing is saved until the operator taps Save.
Messages are plain text, and no exception text is ever echoed (store/draft messages are
operator-safe by design, everything else is logged by class only).
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import theme_draft, theme_store as store
from ..limits import TELEGRAM_CALLBACK_DATA_LIMIT
from ..safe_download import MAX_IMAGE_BYTES, Downloaded, decode_image

log = logging.getLogger(__name__)

TPL = "template"  # the Pending slot action while a draft waits for the operator's text
PREFIX = "tpl"
EXPIRY_S = 30 * 60
LABEL_MAX = 30

#: verbs that carry a template name / that do not
NAME_VERBS = frozenset({"open", "prev", "edit", "hide", "show", "reset", "resetc", "del", "delc"})
PLAIN_VERBS = frozenset({"back", "new", "go", "cancel", "save", "revise", "discard"})
_DRAFT_VERBS = frozenset({"go", "cancel", "save", "revise", "discard"})

COLLECT, DRAFTING, REVIEW, REVISE = "collect", "drafting", "review", "revise"

NEW_PROMPT = ("Send up to 4 screenshots of the look you want and say what to copy (colours, "
              "fonts, background). Then tap Draft it.")
GOT_TEXT = "Got your description. Add screenshots, or tap Draft it."
EDIT_PROMPT = ("Editing {name}. Say what to change, or send screenshots of a look to copy. "
               "Then tap Draft it.")
ALREADY_OPEN = "A draft is already open. Finish it or tap Discard."
ADDED = "{n} screenshot{s} added (max 4). "
ADDED_TAIL = {COLLECT: "Add more, or tap Draft it.", REVISE: "Add more, or type what should change.",
              REVIEW: "Tap Revise to use them."}
TOO_MANY = "That's 4 screenshots, the most I'll use. Extra ones ignored."
BAD_IMAGE = "I couldn't read that image. Send it as a photo, not a file."
NOTHING = "Send a screenshot or describe the look first."
WORKING = "Drafting the template..."
STILL_WORKING = "Still drafting, one moment."
DRAFT_FAILED = "I couldn't draft that. Try again, or describe the look in words."
RENDER_FAILED = "I drafted it but couldn't render the preview. Revise it or discard."
REVISE_PROMPT = "What should change? Describe it, add screenshots, or type name: newname."
SAVED = "Saved {name}. It's in the rotation. /templates to manage it."
SAVE_FAILED = "I couldn't save that. Try Save again."
DISCARDED = "Draft discarded."
EXPIRED = "The template draft timed out. /newtemplate to start again."
GONE = "That template is gone."
HIDDEN, UNHIDDEN = "Hidden. It won't be picked.", "Back in rotation."
RESET_DONE, DELETE_DONE = "Reset to the original look.", "Deleted."
PREVIEW_CAPTION = "Preview: {name} (5 sample slides)"
READABILITY = "I adjusted the text colour for readability."
LIST_HEADER = "Templates (tap one to manage):"
CONFIRM_DELETE = "Delete {name} for good? Posts already made keep their look."
CONFIRM_RESET = "Reset {name} to the original look? Your edits are lost."
PREVIEW_FAILED = "I couldn't render that preview."

#: Whole callback shape: ``tpl:<verb>`` or ``tpl:<verb>:<name>`` (checked, never trusted).
_CB = re.compile(r"tpl:([a-z]+)(?::([a-z0-9-]+))?")


def cb(verb: str, name: str | None = None) -> str:
    data = f"{PREFIX}:{verb}" + (f":{name}" if name else "")
    if len(data.encode()) > TELEGRAM_CALLBACK_DATA_LIMIT:
        raise ValueError("template callback data exceeds Telegram's limit")
    return data


def parse_callback(data: str) -> tuple[str, str | None] | None:
    """``(verb, name)`` for one of our buttons, else None (strict allow-list)."""
    m = _CB.fullmatch(data or "")
    if not m:
        return None
    verb, name = m.groups()
    if verb in PLAIN_VERBS and name is None:
        return verb, None
    if verb in NAME_VERBS and name is not None and store.NAME_RE.fullmatch(name):
        return verb, name
    return None


@dataclass
class DraftState:
    state: str = COLLECT
    text: str = ""
    images: list[Path] = field(default_factory=list)
    dir: Path | None = None
    current: dict | None = None       # {"name","base","knobs"}: the edit target / last draft
    result: theme_draft.Draft | None = None
    ack: tuple[str | None, int | None] = (None, None)  # (media group id, ack message id)
    touched: float = 0.0


def sweep_scratch(media_dir: Path) -> int:
    """Remove scratch dirs a restart or crash left in ``media_dir`` (direct children only,
    real directories only: a symlink is never followed). Returns how many went."""
    from ..stages.render import SAMPLE_SCRATCH_PREFIX

    root, count = Path(media_dir), 0
    if root.is_dir():
        for p in root.glob(f"{SAMPLE_SCRATCH_PREFIX}*"):
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p, ignore_errors=True)
                count += 1
    log.info("removed %d leftover template scratch dir(s)", count)
    return count


class ThemeDrafts:
    """One draft per operator with a lazy 30-minute expiry; ``end`` removes its scratch files."""

    def __init__(self, clock=time.monotonic, expiry_s: float | None = None) -> None:
        self._by_user: dict[int, DraftState] = {}
        self._clock, self._expiry = clock, expiry_s

    def get(self, user_id: int) -> DraftState | None:
        d = self._by_user.get(user_id)
        if d is not None and self._clock() - d.touched > (EXPIRY_S if self._expiry is None else self._expiry):
            self.end(user_id)
            return None
        return d

    def start(self, user_id: int, current: dict | None = None, text: str = "") -> DraftState:
        self.end(user_id)
        d = self._by_user[user_id] = DraftState(text=text, current=current, touched=self._clock())
        return d

    def touch(self, user_id: int) -> None:
        if d := self._by_user.get(user_id):
            d.touched = self._clock()

    def end(self, user_id: int) -> None:
        d = self._by_user.pop(user_id, None)
        if d is not None and d.dir is not None:
            shutil.rmtree(d.dir, ignore_errors=True)


# ------------------------------------------------------------------ views


def _kind(name: str, rec: dict | None) -> str:
    if name not in store.builtin_names():
        return "Custom"
    return "Edited" if rec and rec["knobs"] else "Built-in"


def _facts(name: str) -> tuple[str, str, bool]:
    """(kind, one-line look, hidden) of a saved template."""
    rec = store.get(name) or {"base": name, "knobs": {}, "hidden": False}
    return _kind(name, rec), _look(name, rec["base"], rec["knobs"], long=False), bool(rec["hidden"])


def _look(name: str, base: str, knobs: dict, *, long: bool = True) -> str:
    theme = store.apply_knobs(store.builtin_theme(base), knobs, name)
    font = knobs.get("font", "base")
    head = knobs.get("heading_font", font if "font" in knobs else "base")
    card = knobs.get("card_style", "base")
    line = f"{font}/{head} · bg {theme.get('bg')} · accent {theme.get('accent')} · {card} cards"
    return line + (f" · {knobs.get('pattern', 'none')}" if long else "")


def summary_text(d: theme_draft.Draft) -> str:
    text = f"{d.name} · based on {d.base}\n{_look(d.name, d.base, d.knobs)}"
    if any("readab" in n for n in d.notes):
        text += "\n" + READABILITY
    return text


def _label(name: str) -> str:
    rec = store.get(name)
    tag = {"Custom": " (mine)", "Edited": " (edited)", "Built-in": ""}[_kind(name, rec)]
    if rec and rec["hidden"]:
        tag = " (hidden)"
    return name[: LABEL_MAX - len(tag)] + tag


def _ordered_names() -> list[str]:
    """custom, edited built-ins, built-ins, hidden last."""
    recs, builtins = store.list_records(), store.builtin_names()

    def rank(n: str) -> tuple[int, str]:
        if recs.get(n, {}).get("hidden"):
            return 3, n
        if n not in builtins:
            return 0, n
        return (1 if recs.get(n, {}).get("knobs") else 2), n

    return sorted({*builtins, *recs}, key=rank)


def list_view() -> tuple[str, list[list[tuple[str, str]]]]:
    buttons = [(_label(n), cb("open", n)) for n in _ordered_names()]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([("New template", cb("new"))])
    return LIST_HEADER, rows


def card_view(name: str) -> tuple[str, list[list[tuple[str, str]]]]:
    kind, look, hidden = _facts(name)
    custom = kind == "Custom"
    text = f"{_label(name)}\n{kind} · {look}"
    second = [("Unhide", cb("show", name)) if hidden else ("Hide", cb("hide", name))]
    if custom:
        second.append(("Delete", cb("del", name)))
    elif kind == "Edited":
        second.append(("Reset", cb("reset", name)))
    return text, [[("Preview", cb("prev", name)), ("Edit", cb("edit", name))], second,
                  [("Back", cb("back"))]]


def _yn(yes_label: str, yes: str, name: str) -> list[list[tuple[str, str]]]:
    return [[(yes_label, cb(yes, name)), ("Keep it", cb("open", name))]]


def _step_rows(state: str) -> list[list[tuple[str, str]]] | None:
    if state == COLLECT:
        return [[("Draft it", cb("go")), ("Cancel", cb("cancel"))]]
    if state == REVIEW:
        return [[("Save", cb("save")), ("Revise", cb("revise")), ("Discard", cb("discard"))]]
    return None


def _exists(name: str) -> bool:
    return name in store.builtin_names() or name in store.list_records()


# ------------------------------------------------------------------ chat


class ThemeChat:
    """The bot-side half. ``bot``/``settings`` as elsewhere; ``llm`` is the pipeline's client."""

    def __init__(self, bot: Any, settings: Any, pending: Any, llm: Any = None,
                 drafts: ThemeDrafts | None = None) -> None:
        self.bot, self.settings, self.pending, self.llm = bot, settings, pending, llm
        self.drafts = drafts or ThemeDrafts()
        self.uid = settings.operator_user_id
        self._photo_lock = asyncio.Lock()  # albums arrive as concurrent updates
        if getattr(settings, "media_dir", None):  # built once at startup: nothing of ours is live yet
            sweep_scratch(settings.media_dir)

    # -- plumbing
    def _markup(self, rows):
        from .bot import to_markup  # lazy: bot imports this module

        return to_markup(rows) if rows else None

    async def _send(self, text: str, rows=None) -> Any:
        return await self.bot.send_message(chat_id=self.uid, text=text, reply_markup=self._markup(rows))

    def _arm(self) -> None:
        displaced = self.pending.set(self.uid, TPL, 0)
        if displaced:
            log.info("template reply replaced a pending %s on item %s", displaced[0], displaced[1])

    def _disarm(self) -> None:
        if self.pending.peek(self.uid) == (TPL, 0):
            self.pending.clear(self.uid)

    def _end(self) -> None:
        self.drafts.end(self.uid)
        self._disarm()

    def waiting(self) -> bool:
        return self.pending.peek(self.uid) == (TPL, 0)

    # -- commands
    async def command(self, word: str, text: str) -> str:
        if word == "/templates":
            await self._send(*list_view())
        else:
            await self._open(text.partition(" ")[2].strip(), None)
        return word

    async def _open(self, text: str, current: dict | None, name: str = "") -> None:
        """Start a draft (create, or edit when ``current``) unless one is already open."""
        if self.drafts.get(self.uid):
            await self._send(ALREADY_OPEN, _step_rows(self.drafts.get(self.uid).state))
            return
        d = self.drafts.start(self.uid, current, text)
        self._arm()
        first = NEW_PROMPT if current is None else EDIT_PROMPT.format(name=name)
        await self._send(("Got your description.\n" if text else "") + first, _step_rows(d.state))

    # -- text and photos
    async def text(self, message: Any) -> str | None:
        """The operator's words while a draft waits for them; None if not ours."""
        d = self.drafts.get(self.uid)
        text = (getattr(message, "text", None) or "").strip()
        if not text or text.startswith("/"):
            return None  # a command goes on to its own handler; the slot stays armed
        if d is None:  # armed, but the draft timed out: say so rather than start a news item
            self._disarm()
            await self._send(EXPIRED)
            return TPL
        if d.state not in (COLLECT, REVISE):
            self._disarm()
            return None
        self.drafts.touch(self.uid)
        if d.state == COLLECT:
            d.text = (d.text + "\n" + text).strip()
            await self._send(GOT_TEXT, _step_rows(COLLECT))
        else:
            description = (d.text + "\n" + text).strip()
            d.text = ""
            self._disarm()
            await self._run(d, description)
        return TPL

    async def photo(self, message: Any, download: Any) -> str | None:
        """A photo for the open draft; None (-> ordinary intake) when none is open."""
        async with self._photo_lock:
            return await self._photo(message, download)

    async def _photo(self, message: Any, download: Any) -> str | None:
        from . import photo_reply

        d = self.drafts.get(self.uid)
        if d is None or not photo_reply.carries_image(message):
            return None
        if d.state == DRAFTING:
            await self._send(STILL_WORKING)
            return TPL
        self.drafts.touch(self.uid)
        if len(d.images) >= theme_draft.MAX_IMAGES:
            await self._send(TOO_MANY)
            return TPL
        path = await self._keep(message, d, download)
        if path is None:
            await self._send(BAD_IMAGE)
            return TPL
        d.images.append(path)
        caption = (getattr(message, "caption", None) or "").strip()
        if caption and not caption.startswith("/") and d.state in (COLLECT, REVISE):
            d.text = (d.text + "\n" + caption).strip()
        n = len(d.images)
        text = ADDED.format(n=n, s="" if n == 1 else "s") + ADDED_TAIL[d.state]
        group, ack_id = d.ack
        mine = getattr(message, "media_group_id", None)
        if mine and mine == group and ack_id:
            try:
                await self.bot.edit_message_text(
                    text=text, chat_id=self.uid, message_id=ack_id,
                    reply_markup=self._markup(_step_rows(d.state)))
                return TPL
            except Exception as exc:  # cosmetic: fall back to a fresh ack
                log.debug("ack not edited (%s)", type(exc).__name__)
        sent = await self._send(text, _step_rows(d.state))
        d.ack = (mine, getattr(sent, "message_id", None))
        return TPL

    async def _keep(self, message: Any, d: DraftState, download: Any) -> Path | None:
        """Download, verify as an image, keep a clean copy in the draft's scratch dir."""
        from . import photo_reply

        file = photo_reply._file_of(message)
        if (size := getattr(file, "file_size", None)) and size > MAX_IMAGE_BYTES:
            return None
        if d.dir is None:
            from ..stages import render

            d.dir = render.sample_scratch_dir(Path(self.settings.media_dir))
        d.dir.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            fetched = await download(message, d.dir)
            temp = Path(fetched[0]) if fetched else None
            if temp is None or temp.stat().st_size > MAX_IMAGE_BYTES:
                return None
            decoded = await asyncio.to_thread(lambda: decode_image(temp.read_bytes()))
            if not isinstance(decoded, Downloaded):
                return None
            path = d.dir / f"img_{secrets.token_hex(8)}{decoded.suffix}"
            with open(path, "xb") as out:  # exclusive: never overwrites or follows a planted file
                out.write(decoded.blob)
            return path
        except Exception as exc:
            log.warning("draft photo not kept (%s)", type(exc).__name__)
            return None
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    # -- drafting
    async def _run(self, d: DraftState, description: str) -> None:
        d.state = DRAFTING
        working = await self._send(WORKING)
        try:
            await self.bot.send_chat_action(chat_id=self.uid, action="typing")
        except Exception as exc:  # cosmetic
            log.debug("typing action failed (%s)", type(exc).__name__)
        try:
            result = await theme_draft.draft(
                self.llm, description=description, images=d.images, current=d.current)
        except Exception as exc:  # ThemeDraftError, or anything the client raises; class only
            log.warning("theme draft failed (%s)", type(exc).__name__)
            d.state = COLLECT
            d.text = description
            self._arm()
            await self._send(DRAFT_FAILED, _step_rows(COLLECT))
            return
        self.drafts.touch(self.uid)
        d.result, d.state, d.text = result, REVIEW, ""
        d.current = {"name": result.name, "base": result.base, "knobs": result.knobs}
        for p in d.images:  # used: the knobs carry what they said
            p.unlink(missing_ok=True)
        d.images = []
        try:
            await self.bot.delete_message(chat_id=self.uid, message_id=working.message_id)
        except Exception as exc:  # cosmetic
            log.debug("working message not removed (%s)", type(exc).__name__)
        theme = store.apply_knobs(store.builtin_theme(result.base), result.knobs, result.name)
        if await self._album(theme, PREVIEW_CAPTION.format(name=result.name)):
            await self._send(summary_text(result), _step_rows(REVIEW))
        else:
            await self._send(RENDER_FAILED, [[("Revise", cb("revise")), ("Discard", cb("discard"))]])

    async def _album(self, theme: dict, caption: str) -> bool:
        """Render the 5 sample slides and send them as an album; the scratch dir always goes."""
        from ..stages import render
        from .bot import to_album

        out = render.sample_scratch_dir(Path(self.settings.media_dir))
        try:
            paths = await render.render_sample(theme, out)
            media = to_album([str(p) for p in paths])
            media[0] = media[0].model_copy(update={"caption": caption})
            await self.bot.send_media_group(chat_id=self.uid, media=media)
            return True
        except Exception as exc:
            log.warning("template preview failed (%s)", type(exc).__name__)
            return False
        finally:
            shutil.rmtree(out, ignore_errors=True)

    # -- buttons
    async def callback(self, callback: Any) -> str | None:
        parsed = parse_callback(getattr(callback, "data", "") or "")
        if parsed is None:
            await callback.answer()  # a button must never spin
            return None
        verb, name = parsed

        async def toast(text: str) -> None:
            await callback.answer(text)

        async def show(view) -> None:
            text, rows = view
            try:
                await callback.message.edit_text(text, reply_markup=self._markup(rows))
            except Exception as exc:  # cosmetic (message unchanged, or too old to edit)
                log.debug("template view not redrawn (%s)", type(exc).__name__)

        if verb in _DRAFT_VERBS:
            await self._draft_button(verb, toast)
        elif verb == "back":
            await toast("")
            await show(list_view())
        elif verb == "new":
            await toast("")
            await self._open("", None)
        elif not _exists(name):
            await toast(GONE)
            await show(list_view())
        else:
            await self._template_button(verb, name, toast, show)
        return f"{PREFIX}:{verb}"

    async def _template_button(self, verb: str, name: str, toast, show) -> None:
        custom = name not in store.builtin_names()
        try:
            if verb == "open":
                await toast("")
            elif verb == "prev":
                from ..stages import render

                await toast("Rendering...")
                theme = render.theme_by_name(name)
                ok = theme is not None and await self._album(theme, PREVIEW_CAPTION.format(name=name))
                await self._send(*(card_view(name) if ok else (PREVIEW_FAILED, None)))
                return
            elif verb == "edit":
                rec = store.get(name) or {"base": name, "knobs": {}}
                await toast("")
                await self._open("", {"name": name, "base": rec["base"], "knobs": rec["knobs"]}, name)
                return
            elif verb == "hide":
                await store.hide(name)
                await toast(HIDDEN)
            elif verb == "show":
                await store.show(name)
                await toast(UNHIDDEN)
            elif verb == "del":
                if not custom:
                    raise store.ThemeStoreError("Built-in templates can't be deleted.")
                await toast("")
                await show((CONFIRM_DELETE.format(name=name), _yn("Yes, delete", "delc", name)))
                return
            elif verb == "reset":
                if custom or not (store.get(name) or {}).get("knobs"):
                    raise store.ThemeStoreError("Only an edited built-in can be reset.")
                await toast("")
                await show((CONFIRM_RESET.format(name=name), _yn("Yes, reset", "resetc", name)))
                return
            elif verb == "delc":
                await store.delete(name)
                await toast(DELETE_DONE)
                await show(list_view())
                return
            elif verb == "resetc":
                await store.reset(name)
                await toast(RESET_DONE)
        except store.ThemeStoreError as exc:  # operator-safe by design
            await toast(str(exc))
        await show(card_view(name) if _exists(name) else list_view())

    async def _draft_button(self, verb: str, toast) -> None:
        d = self.drafts.get(self.uid)
        if d is None:
            self._disarm()
            await toast(EXPIRED)
            return
        self.drafts.touch(self.uid)
        if d.state == DRAFTING:
            await toast(STILL_WORKING)
        elif verb in ("cancel", "discard"):
            self._end()
            await toast(DISCARDED)
            await self._send(DISCARDED)
        elif verb == "go":
            if d.state != COLLECT:
                await toast(STILL_WORKING)
            elif not d.text.strip() and not d.images:
                await toast(NOTHING)
            else:
                d.state = DRAFTING  # before any await: a double tap must not draft twice
                self._disarm()
                await toast("")
                await self._run(d, d.text)
        elif d.state != REVIEW or d.result is None:
            await toast(EXPIRED)
        elif verb == "revise":
            d.state = REVISE
            self._arm()
            await toast("")
            await self._send(REVISE_PROMPT)
        elif verb == "save":
            r = d.result
            d.state = DRAFTING  # busy: a double tap must not save (and announce) twice
            try:
                await store.save(r.name, r.base, r.knobs, r.summary)
            except store.ThemeStoreError as exc:
                d.state = REVIEW
                await toast(str(exc))
                return
            except Exception as exc:  # e.g. a disk error: never leave the draft stuck
                d.state = REVIEW
                log.warning("template save failed (%s)", type(exc).__name__)
                await toast(SAVE_FAILED)
                return
            self._end()
            await toast("Saved.")
            await self._send(SAVED.format(name=r.name))

