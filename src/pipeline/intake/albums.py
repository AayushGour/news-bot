"""Telegram sends an album as one message per picture, a moment apart. They are one post."""

from __future__ import annotations

import asyncio
from typing import Any

#: An album is complete once no further picture has arrived for this long.
ALBUM_QUIET_S = 2.0


class AlbumBuffer:
    """Collects an album's messages: the first caller waits and gets them all, the rest get None."""

    def __init__(self, quiet_s: float | None = None) -> None:
        self.quiet_s = ALBUM_QUIET_S if quiet_s is None else quiet_s
        self._open: dict[Any, list] = {}

    async def collect(self, key: Any, message: Any) -> list | None:
        """``key`` names the album; None means the message is not part of one."""
        if key is None:
            return [message]
        if key in self._open:
            self._open[key].append(message)
            return None
        album = self._open[key] = [message]
        try:
            seen = 0
            while len(album) > seen:
                seen = len(album)
                await asyncio.sleep(self.quiet_s)
        finally:
            del self._open[key]
        return album
