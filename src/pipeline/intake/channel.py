"""Telethon channel listener and boot-time backfill.

Telethon delivers live events only. Anything posted while the process was down
is simply never seen, so the listener backfills on boot using the highest
``source_msg_id`` already stored per channel. The ``UNIQUE`` constraint on
``(source_chat_id, source_msg_id)`` makes that replay safe to run every time.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from ..db import Database
from .albums import AlbumBuffer

log = logging.getLogger(__name__)

#: Cap on how far back a single boot will reach. A process down for a week
#: should not wake up and research two hundred stale items.
BACKFILL_LIMIT = 20

#: Clips the vision model cannot read. A still from one stands in for it: items
#: 686-691 sent their .mp4 to vision, it failed, and the post lost its picture.
VIDEO_SUFFIXES = (".mp4", ".mov", ".webm", ".mkv")
FRAME_TIMEOUT_S = 60

#: A channel appends its sponsor line to normal posts (129 of them); it is cut so it
#: never reaches a prompt. Matched on the text with bold/italic marks and links removed.
SPONSOR_LINE = re.compile(
    r"\W*Rainbet\.com\s+the\s+#1\s+Non-KYC\s+Crypto\s+Casino\s+&\s+Sportsbook", re.IGNORECASE
)
#: A post that opens as the casino's own promo is an advert, not news (item 1912).
ADVERT_OPENING = re.compile(r"\W*Rainbet\s+is\s+the\s+#1\s+Non-KYC\s+crypto\s+casino", re.IGNORECASE)
#: Markdown Telethon renders: ** __ ` marks, and [label](url) reduced to label.
_MARKUP = re.compile(r"[*_`\[]|\]\([^)\n]*\)|\]")

UNNAMED = "(name unavailable: not joined, or a wrong id?)"

#: /addchannel input (length is bounded by the patterns): strictly @name, a t.me/name link (a /123 post suffix is dropped), or an id.
_NAME = r"([A-Za-z0-9_]{4,32})"
_HANDLE = re.compile(rf"@{_NAME}")
_LINK = re.compile(rf"https?://(?:www\.)?t\.me/{_NAME}(?:/\d+)?/?")
_INVITE = re.compile(r"https?://(?:www\.)?t\.me/(?:\+|joinchat/)")
_NUMERIC = re.compile(r"-?\d{1,19}")

BAD_REF = "Send /addchannel followed by @name, a t.me/name link, or a numeric channel id."
INVITE_REFUSED = ("That is a private invite link. Join it with the reader account first, "
                  "then /addchannel <id>.")
NOT_FOUND = ("I couldn't find that channel. If it is private, join it with the reader "
             "account first, then /addchannel <id>.")
NOT_A_CHANNEL = "That is not a channel or group I can watch."


async def video_frame(video: Path) -> Path | None:
    """A representative still from ``video`` as a JPEG beside it, or None."""
    frame = video.with_suffix(".jpg")
    proc = await asyncio.create_subprocess_exec(
        # Scaled first: "thumbnail" holds 100 decoded frames, ~1.75 GB at 4K.
        "ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(video),
        "-vf", "scale=1280:-2,thumbnail", "-frames:v", "1", "-q:v", "2", str(frame),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), FRAME_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        frame.unlink(missing_ok=True)
        return None
    if proc.returncode != 0 or not frame.is_file():
        log.warning("no frame from %s: %s", video.name, err.decode(errors="replace")[:200])
        frame.unlink(missing_ok=True)
        return None
    return frame


def plain(text: str) -> str:
    """``text`` without markdown marks and link targets, for matching only."""
    return _MARKUP.sub("", text)


def strip_sponsor(text: str | None) -> str:
    """``text`` without the channel's sponsor line, for channel posts and operator messages alike,
    so a forwarded post still hashes the same as the channel's copy."""
    text = text or ""
    lines = text.splitlines()
    kept = [ln for ln in lines if not SPONSOR_LINE.match(plain(ln))]
    return "\n".join(kept).strip() if len(kept) < len(lines) else text.strip()


def message_fields(message: Any) -> dict:
    """Extract the parts of a Telethon message the pipeline cares about."""
    chat_id = getattr(message, "chat_id", None)
    if chat_id is None:
        peer = getattr(message, "peer_id", None)
        chat_id = getattr(peer, "channel_id", None)
    return {
        "source_chat_id": chat_id,
        "source_msg_id": getattr(message, "id", None),
        "raw_text": strip_sponsor(getattr(message, "text", None)),
    }


def is_usable(message: Any) -> bool:
    """Worth storing at all? Text or media; anything else is noise."""
    text = (getattr(message, "text", None) or "").strip()
    return bool(text) or getattr(message, "media", None) is not None


class ChannelListener:
    def __init__(self, db: Database, client: Any, settings: Any) -> None:
        self.db = db
        self.client = client
        self.settings = settings
        self.watched: set[int] = set()
        self.albums = AlbumBuffer()

    async def ingest(self, *messages: Any) -> int | None:
        """One post: a message, or all the messages of an album."""
        messages = sorted((m for m in messages if is_usable(m)), key=lambda m: getattr(m, "id", 0) or 0)
        if not messages:
            return None

        parts = [message_fields(m) for m in messages]
        # The last id: backfill goes on after the highest one stored, so after the whole album.
        fields = {**parts[-1], "raw_text": "\n\n".join(p["raw_text"] for p in parts if p["raw_text"])}
        if any(ADVERT_OPENING.match(plain(getattr(m, "text", None) or "")) for m in messages):
            log.info("skipped advert from %s, message %s",
                     fields["source_chat_id"], fields["source_msg_id"])
            return None
        with_media = [m for m in messages if getattr(m, "media", None) is not None]
        if not fields["raw_text"] and not with_media:
            return None  # nothing was left but the sponsor line
        media_paths: list[str] = []

        for message in with_media:
            target = Path(self.settings.media_dir) / "channel"
            target.mkdir(parents=True, exist_ok=True)
            try:
                path = await self.client.download_media(message, str(target))
                if path and Path(path).suffix.lower() in VIDEO_SUFFIXES:
                    video = Path(path)
                    path = await video_frame(video)
                    video.unlink(missing_ok=True)  # nothing downstream uses the clip
                if path:
                    media_paths.append(str(path))
            except Exception as exc:
                # Media is a bonus; the text carries the story.
                log.warning("media download failed for %s: %s",
                            getattr(message, "id", None), exc)

        item_id = await self.db.insert_item(
            source="channel", raw_media_paths=media_paths, **fields
        )
        if item_id is not None:
            log.info("ingested channel item %s from %s",
                     item_id, fields["source_chat_id"])
        return item_id

    async def load(self) -> None:
        """Startup: CHANNEL_IDS seeds the table once; from then on the table decides."""
        await self.db.seed_channels(self.settings.channel_ids)
        self.watched = {c["chat_id"] for c in await self.db.list_channels()}

    async def channels(self) -> list[dict]:
        """Watched channels; a seeded one with no title yet gets its name looked up."""
        rows = await self.db.list_channels()
        for row in rows:
            if not row["title"]:
                try:
                    row["title"] = (await self.client.get_entity(row["chat_id"])).title
                    await self.db.set_channel_title(row["chat_id"], row["title"])
                except Exception:
                    row["title"] = UNNAMED
        return rows

    async def add(self, text: str) -> str:
        """The /addchannel reply. Joins a public channel with the reader account and starts
        watching from its latest post. Replies carry no exception text."""
        text = text.strip()
        if _INVITE.match(text):
            return INVITE_REFUSED
        if m := (_HANDLE.fullmatch(text) or _LINK.fullmatch(text)):
            target: str | int = m.group(1)
        elif _NUMERIC.fullmatch(text):
            target = int(text)
        else:
            return BAD_REF
        try:
            entity = await self.client.get_entity(target)
        except Exception:
            return NOT_FOUND
        if not (getattr(entity, "broadcast", False) or getattr(entity, "megagroup", False)):
            return NOT_A_CHANNEL
        from telethon.utils import get_peer_id

        chat_id, title = get_peer_id(entity), entity.title
        if chat_id in self.watched:
            return f"Already watching {title}."
        try:
            from telethon.tl.functions.channels import JoinChannelRequest

            await self.client(JoinChannelRequest(entity))
            latest = await self.client.get_messages(entity, limit=1)
        except Exception as exc:
            log.warning("could not join %s: %s", chat_id, exc)
            return f"Couldn't join {title} ({type(exc).__name__})."
        await self.db.add_channel(chat_id, title, latest[0].id if latest else 0)
        self.watched.add(chat_id)
        return f"Now watching {title}, from its next post."

    async def remove(self, chat_id: int) -> bool:
        self.watched.discard(chat_id)
        return await self.db.remove_channel(chat_id)

    async def backfill(self, limit: int | None = None) -> int:
        """Replay messages posted while the process was down."""
        limit = limit if limit is not None else getattr(
            self.settings, "backfill_limit", BACKFILL_LIMIT)
        total = 0
        for row in await self.db.list_channels():
            chat_id = row["chat_id"]
            try:
                last_seen = max(await self.db.max_source_msg_id(chat_id), row["since_msg_id"])
                messages = await self.client.get_messages(chat_id, limit=limit)
            except Exception as exc:
                log.warning("backfill failed for %s: %s", chat_id, exc)
                continue

            # get_messages returns newest first; ingest oldest first so ids
            # ascend the way live delivery would have produced them.
            posts: dict[Any, list] = {}
            for message in reversed(list(messages or [])):
                if last_seen and (getattr(message, "id", 0) or 0) <= last_seen:
                    continue
                album = getattr(message, "grouped_id", None)
                posts.setdefault(("album", album) if album else id(message), []).append(message)
            for post in posts.values():
                if await self.ingest(*post) is not None:
                    total += 1

        if total:
            log.info("backfilled %d missed messages", total)
        return total

    def register(self) -> None:
        """Subscribe to live messages; the watched set is checked per message so a
        /addchannel or removal applies at once, without a restart."""
        from telethon import events

        @self.client.on(events.NewMessage())
        async def _on_new_message(event: Any) -> None:  # pragma: no cover - needs network
            if event.chat_id not in self.watched:
                return
            try:
                album = getattr(event.message, "grouped_id", None)
                post = await self.albums.collect(album and (event.chat_id, album), event.message)
                if post:
                    await self.ingest(*post)
            except Exception:
                log.exception("failed to ingest channel message")
