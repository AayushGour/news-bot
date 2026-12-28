"""Extract: turn attachments and links into plain text the researcher can use.

Everything here is best-effort. A dead link or an unreadable image records the
problem and the pipeline carries on — the original message text is usually
enough on its own.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from ..errors import Retryforever, Terminal
from .. import reddit, series, whisper, youtube
from ..models import Item
from ..search import extract_urls, fetch_text

log = logging.getLogger(__name__)

#: Words sent along with a video that make it a story of its own, not a request about it.
STORY_CHARS = 200
#: Scratch files are named by video id, and 4 GB of RAM has room for one ffmpeg.
_one_video_at_a_time = asyncio.Lock()

IMAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "transcript": {"type": "string"},
        "description": {"type": "string"},
        "usable": {
            "type": "string",
            "enum": ["hero", "inset", "background", "none"],
        },
        "why": {"type": "string"},
    },
    "required": ["transcript", "description", "usable", "why"],
}

VISION_SYSTEM = """You are reading an image attached to a tech-news post, for a
publisher who may reuse it in an Instagram carousel.

Return four things.

"transcript": any text visible in the image, transcribed exactly — headlines,
tweet text, chart labels, numbers, code, UI labels. Only what is actually
legible. Never guess at blurred text.

"description": one sentence on what the image shows.

"usable": how this image could be reused in a slide. Be strict — a bad image
hurts a post more than no image.
  "hero"       a strong standalone visual: a real photograph, product shot,
               chart, diagram, or screenshot that carries information on its
               own and would fill a slide well.
  "inset"      worth showing small inside a slide alongside text: a tweet
               screenshot, a small chart, a UI fragment, a logo lockup.
  "background" usable behind a headline. Be generous here — it is rendered
               blurred and heavily darkened, so it only has to provide colour,
               texture and atmosphere, not detail. A screenshot, a photo, a
               product shot, an event picture all qualify. Prefer this over
               "none" whenever an image has any visual interest at all, since a
               photographic background is far more striking than a flat field.
  "none"       do not use at all. Reserve this for watermarks, channel
               branding, other-brand watermarks, and images too small or
               degraded to survive being scaled up. Note that an image which is
               entirely text can still be "background" — blurred it reads as
               texture — even though it would be wrong as "hero" or "inset",
               where the text would duplicate the slide copy.

"why": one short sentence justifying the rating."""


async def extract(item: Item, llm, http, settings=None) -> dict:
    """Produce ``{"extracted": {"image_descriptions": [...], "url_texts": [...]}}``, plus
    ``"video"`` when the operator linked a YouTube video."""
    urls = extract_urls(item.raw_text)
    # First, and outside the gather below: a video still being transcribed defers the whole
    # item, which _extract_urls would record as one dead link.
    video, unusable = None, []
    videos = [u for u in urls if youtube.video_id(u)] if item.source == "dm" and settings else []
    if videos:
        urls = [u for u in urls if u not in videos]
        try:
            async with _one_video_at_a_time:
                video = await _extract_video(item, youtube.video_id(videos[0]), settings)
        except Terminal as exc:
            # The video is the whole request, or one detail of a story that stands without it.
            if not (urls or item.raw_media_paths
                    or len(series.request_text(item.raw_text)) >= STORY_CHARS):
                raise
            unusable = [{"url": videos[0], "error": str(exc)}]
        if len(videos) > 1:
            log.warning("item %s: only the first of %d videos is used", item.id, len(videos))

    url_texts, image_descriptions = await asyncio.gather(
        _extract_urls(http, urls, settings),
        _extract_images(llm, item.raw_media_paths),
    )

    extracted = {"url_texts": [*url_texts, *unusable], "image_descriptions": image_descriptions}
    if video is not None:
        extracted["video"] = video
    return {"extracted": extracted}


async def _extract_video(item: Item, vid: str, settings) -> dict:
    """A YouTube video the operator linked, as transcript, chapters and stills.

    Only a DM gets this: a watched channel's links keep going through ``fetch_text``.
    A part of a series keeps just its own time range.
    """
    folder = Path(settings.media_dir) / youtube.MEDIA_DIR
    folder.mkdir(parents=True, exist_ok=True)
    if whisper.pending(vid):
        await whisper.transcript(vid, "", 0, folder, settings)

    meta = await youtube.info(vid)
    duration = meta["duration"]
    found = await youtube.captions(vid, meta, folder)
    segments, source = found or (
        await whisper.transcript(vid, youtube.spoken_language(meta), duration, folder, settings),
        "whisper",
    )
    video = {
        "id": vid,
        "url": youtube.watch_url(vid),
        "title": str(meta.get("title") or "").strip(),
        "channel": str(meta.get("channel") or meta.get("uploader") or "").strip(),
        "duration": duration,
        "published": str(meta.get("upload_date") or ""),  # YYYYMMDD
        "language": youtube.spoken_language(meta),
        "caption_source": source,
        "chapters": [{"t": c.get("start_time") or 0, "title": str(c.get("title") or "")}
                     for c in meta.get("chapters") or []],
        "segments": segments,
        "frames": await youtube.frames(vid, folder),
        # Recorded so retention can remove it with the item.
        "transcript_path": str(whisper.saved_path(vid, folder)) if source == "whisper" else None,
    }
    log.info("video %s: %d segments (%s), %d stills",
             vid, len(segments), source, len(video["frames"]))
    if item.series:
        video = youtube.cut(video, item.series["start"], item.series["end"])
    return video


async def _extract_urls(http, urls: list[str], settings=None) -> list[dict]:
    if not urls:
        return []

    async def one(url: str) -> dict:
        if reddit.is_reddit(url):
            text = await _reddit_text(http, url, settings)
        else:
            text = await fetch_text(http, url)
        if not text:
            return {"url": url, "error": "unreachable or no extractable text"}
        return {"url": url, "text": text}

    results = await asyncio.gather(*(one(u) for u in urls), return_exceptions=True)
    out: list[dict] = []
    for url, result in zip(urls, results):
        if isinstance(result, BaseException):
            out.append({"url": url, "error": f"{type(result).__name__}: {result}"})
        else:
            out.append(result)
    return out


async def _reddit_text(http, url: str, settings) -> str | None:
    """A reddit post read through its API, plus the page it shares if any."""
    text, shared = await reddit.post_text(http, url, settings)
    if text and shared and (page := await fetch_text(http, shared)):
        text += f"\n\nShared page ({shared}):\n{page}"
    return text


async def _extract_images(llm, paths: list[str]) -> list[dict]:
    if not paths:
        return []

    descriptions: list[dict] = []
    for path in paths:
        try:
            verdict = await llm.vision(
                VISION_SYSTEM, "Transcribe, describe, and rate this image.",
                [path], schema=IMAGE_SCHEMA,
            )
        except (Retryforever, Terminal) as exc:
            # An outage is not "this image has no description": degrading would
            # persist a hole where the story may live, and nothing would retry
            # it. Defer the item instead (T260, D235) — UNLESS vision is
            # configured best-effort (free-tier, where vision cannot be kept
            # always-available): then skip the image and ship text-first.
            if not getattr(getattr(llm, "settings", None), "vision_optional", False):
                raise
            log.warning("vision unavailable for %s; vision_optional, shipping "
                        "without it: %s", path, exc)
            descriptions.append({"path": str(path),
                                 "error": f"vision unavailable: {type(exc).__name__}"})
            continue
        except Exception as exc:
            # A fault of this image is survivable; the post text usually carries
            # the story. Recorded with an error marker, not dropped silently.
            log.warning("vision failed for %s: %s", path, exc)
            descriptions.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
            continue

        if isinstance(verdict, str):  # a model that ignored the schema
            verdict = {"transcript": verdict, "description": verdict,
                       "usable": "none", "why": "unstructured reply"}

        usable = str(verdict.get("usable", "none")).lower()
        if usable not in ("hero", "inset", "background", "none"):
            usable = "none"

        descriptions.append({
            "path": str(path),
            # Kept as `description` so downstream stages that read it are
            # unchanged; it carries both the transcript and the summary.
            "description": (
                f"{verdict.get('transcript', '')}\n\n{verdict.get('description', '')}"
            ).strip(),
            "usable": usable,
            "why": str(verdict.get("why", ""))[:200],
        })
        log.info("image %s rated %s: %s", Path(path).name, usable,
                 str(verdict.get("why", ""))[:80])
    return descriptions
