"""The operator's photo reply (T384h): a photo sent as a reply to an item's preview, whose caption
names the slide ("slide 3", "bg slide 1"), becomes a revision request carrying that photo.

This module is the file half: is the message addressed to an item, and is the file a safe image
that can be kept. The conversation half (status guard, revision request, replies) is in ``bot``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..db import Database
from ..intake.bot_intake import IMAGE_SUFFIXES, message_text
from ..models import Item
from ..safe_download import MAX_IMAGE_BYTES, Downloaded, Refusal, decode_image

log = logging.getLogger(__name__)

#: ``"12: slide 3"`` addresses item 12 without replying to its preview.
_ID_PREFIX = re.compile(r"^\s*#?(\d{1,9})\s*:\s*")
#: File name stem of a kept operator photo: ``op_<hex><suffix>``.
OPERATOR_PHOTO_STEM = "op_"
RANDOM_BYTES = 8

REVISIONS_OFF = "Revisions are switched off, so I can't place a photo on a slide."
NEEDS_CAPTION = "Say which slide in the caption, e.g. \"slide 3\" or \"bg slide 3\", then send the photo again."
NOT_AN_IMAGE = "I couldn't use that file: send a jpeg, png or webp photo."
TOO_BIG = "That photo is too big (limit 8 MB). Send a smaller one."
TOO_SMALL = "That photo is too small or too narrow to fill a slide. Send a larger one."
SAVE_FAILED = "I couldn't download that photo. Try again."
REFUSAL_COPY = {
    Refusal.TOO_BIG: TOO_BIG,
    Refusal.TOO_SMALL: TOO_SMALL,
    Refusal.LOW_RESOLUTION: TOO_SMALL,
    Refusal.BAD_ASPECT: "That photo is too wide or tall to crop to a slide. Send a more square one.",
    Refusal.TOO_MANY_PIXELS: TOO_BIG,
}

Download = Callable[[Any, Path], Awaitable[list[str]]]


def _file_of(message: Any) -> Any | None:
    photos = getattr(message, "photo", None)
    if photos:
        return photos[-1]
    document = getattr(message, "document", None)
    if document is not None and getattr(document, "mime_type", None) in IMAGE_SUFFIXES:
        return document
    return None


def carries_image(message: Any) -> bool:
    return _file_of(message) is not None


async def addressed_item(message: Any, db: Database) -> tuple[Item, str, bool] | None:
    """The item this photo is for, the caption without any ``<id>:`` prefix, and whether it is a
    reply to the preview (False: matched by the prefix alone, which a caption like "5: ways to..."
    can do by accident). None when not addressed to an item (an ordinary photo for intake)."""
    caption = message_text(message)
    replied = getattr(getattr(message, "reply_to_message", None), "message_id", None)
    if isinstance(replied, int) and (item := await db.get_item_by_approval_msg(replied)):
        return item, _ID_PREFIX.sub("", caption, count=1).strip(), True
    if (m := _ID_PREFIX.match(caption)) and (item := await db.get_item(int(m.group(1)))):
        return item, caption[m.end():].strip(), False
    return None


def _write_new(directory: Path, blob: bytes, suffix: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{OPERATOR_PHOTO_STEM}{secrets.token_hex(RANDOM_BYTES)}{suffix}"
    with open(path, "xb") as out:  # exclusive: never overwrites or follows a planted file
        out.write(blob)
    return path


async def save_photo(message: Any, item: Item, settings: Any, download: Download) -> Path | str:
    """Download, verify and keep the message's image under ``media/<item id>/``.

    Returns the kept path, or the sentence to tell the operator. Whatever was downloaded is
    removed again whether or not it passed; a refused file leaves nothing on disk."""
    file = _file_of(message)
    if (size := getattr(file, "file_size", None)) and size > MAX_IMAGE_BYTES:
        return TOO_BIG  # refused before a byte is fetched
    # resolved: the path stored on a slide is the resolved one (revision.structural), so it must match
    directory = Path(settings.media_dir).resolve() / str(item.id)
    try:
        fetched = await download(message, directory)
    except Exception as exc:
        log.warning("operator photo download failed (%s)", type(exc).__name__)
        return SAVE_FAILED
    temp = Path(fetched[0]) if fetched else None
    try:
        if temp is None:
            return NOT_AN_IMAGE
        if temp.stat().st_size > MAX_IMAGE_BYTES:
            return TOO_BIG
        decoded = await asyncio.to_thread(lambda: decode_image(temp.read_bytes()))
        if not isinstance(decoded, Downloaded):
            log.info("operator photo refused (%s)", decoded.value)
            return REFUSAL_COPY.get(decoded, NOT_AN_IMAGE)
        return _write_new(directory, decoded.blob, decoded.suffix)
    except OSError as exc:
        log.warning("operator photo not kept (%s)", type(exc).__name__)
        return SAVE_FAILED
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
