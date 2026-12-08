"""Reddit posts, read through Reddit's own API.

Reddit refuses anonymous reads from this host (``.json`` answers 403, ``.rss``
429), so a pasted reddit link came back empty and research asked the operator
what it was about. With REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET set, the post
is read through the official API with app-only OAuth: title, body, the link it
shares and its top comments. Without keys, or when Reddit refuses, the title
is taken from the post URL's slug, which is still enough for research to find
the story.

Every request goes to a fixed Reddit host; the pasted URL only supplies a
validated path. The link a post shares is untrusted and is fetched by the
caller through the SSRF-guarded fetch, never here.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

HOSTS = frozenset({
    "reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com",
    "np.reddit.com", "m.reddit.com",
})
SHORT_HOST = "redd.it"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API_URL = "https://oauth.reddit.com"
#: Reddit asks for "<platform>:<app id>:<version>"; generic agents get throttled.
USER_AGENT = "python:news-bot:1.0 (personal news digest)"
TIMEOUT_S = 20
TOP_COMMENTS = 5
#: Refresh the token this long before Reddit says it expires.
TOKEN_SLACK_S = 60
MAX_TEXT_CHARS = 8000

_SUB = r"[A-Za-z0-9_]{2,21}"
_ID = r"[a-z0-9]{1,12}"
_POST_PATH = re.compile(rf"/r/({_SUB})/comments/({_ID})(?:/([^/?#]*))?")
_SHARE_PATH = re.compile(rf"/r/{_SUB}/s/[A-Za-z0-9]{{1,20}}/?\Z")
_SHORT_PATH = re.compile(rf"/({_ID})/?\Z")

_token: tuple[str, float] | None = None
_token_lock = asyncio.Lock()


@dataclass(frozen=True)
class Post:
    id: str
    sub: str = ""
    slug: str = ""


def is_reddit(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host in HOSTS or host == SHORT_HOST


async def post_text(http: Any, url: str, settings: Any = None) -> tuple[str | None, str | None]:
    """``(text, shared link)`` for a reddit post URL; ``(None, None)`` when it
    is not a post or nothing could be read."""
    try:
        post = await _locate(http, url)
    except Exception as exc:  # noqa: BLE001 - best effort, like every extract
        log.warning("reddit link not resolved (%s)", type(exc).__name__)
        return None, None
    if post is None:
        return None, None
    client_id = getattr(settings, "reddit_client_id", "")
    secret = getattr(settings, "reddit_client_secret", "")
    if client_id and secret:
        try:
            return await _read(http, post, client_id, secret)
        except Exception as exc:  # noqa: BLE001 - fall back to the slug
            log.warning("reddit api read failed (%s); using the title from the link",
                        type(exc).__name__)
    return _from_slug(post), None


async def _locate(http: Any, url: str) -> Post | None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path
    if host == SHORT_HOST:
        match = _SHORT_PATH.match(path)
        return Post(match.group(1)) if match else None
    if host not in HOSTS:
        return None
    if _SHARE_PATH.match(path):
        # A share link (/r/x/s/abc) only redirects to the real post. Ask the
        # fixed host and read the Location rather than following it anywhere.
        response = await http.get(f"https://www.reddit.com{path}", headers=_headers(),
                                  follow_redirects=False, timeout=TIMEOUT_S)
        target = urlsplit(response.headers.get("location", ""))
        if (target.hostname or "").lower() not in HOSTS:
            return None
        path = target.path
    match = _POST_PATH.match(path)
    if not match:
        return None
    return Post(match.group(2), match.group(1), match.group(3) or "")


def _from_slug(post: Post) -> str | None:
    title = post.slug.replace("_", " ").strip()
    if not title:
        return None
    return f"Reddit post in r/{post.sub}, titled: {title}"


async def _read(http: Any, post: Post, client_id: str, secret: str) -> tuple[str, str | None]:
    token = await _get_token(http, client_id, secret)
    response = await http.get(
        f"{API_URL}/comments/{post.id}",
        params={"limit": TOP_COMMENTS, "depth": 1, "sort": "top", "raw_json": 1},
        headers={**_headers(), "Authorization": f"bearer {token}"},
        follow_redirects=False, timeout=TIMEOUT_S,
    )
    if response.status_code == 401:
        _forget_token()
    response.raise_for_status()
    listing, comments = response.json()[:2]
    data = listing["data"]["children"][0]["data"]

    lines = [f"Reddit post in r/{data.get('subreddit') or post.sub}: {data.get('title', '')}"]
    if body := (data.get("selftext") or "").strip():
        lines.append(body)
    shared = None
    if not data.get("is_self") and (link := data.get("url_overridden_by_dest") or data.get("url")):
        if link.startswith(("http://", "https://")) and not is_reddit(link):
            shared = link
            lines.append(f"Links to: {link}")
    replies = [c["data"] for c in comments["data"]["children"] if c.get("kind") == "t1"]
    replies = [r for r in replies if (r.get("body") or "").strip()][:TOP_COMMENTS]
    if replies:
        lines.append("Top comments:")
        lines += [f"- {r['body'].strip()}" for r in replies]
    return "\n\n".join(lines)[:MAX_TEXT_CHARS], shared


async def _get_token(http: Any, client_id: str, secret: str) -> str:
    global _token
    async with _token_lock:
        if _token and _token[1] > time.monotonic():
            return _token[0]
        response = await http.post(
            TOKEN_URL, auth=(client_id, secret), data={"grant_type": "client_credentials"},
            headers=_headers(), follow_redirects=False, timeout=TIMEOUT_S,
        )
        response.raise_for_status()
        body = response.json()
        ttl = int(body.get("expires_in", 3600))
        _token = (body["access_token"], time.monotonic() + ttl - TOKEN_SLACK_S)
        return _token[0]


def _forget_token() -> None:
    global _token
    _token = None


def _headers() -> dict:
    return {"User-Agent": USER_AGENT}
