"""Daily digest and failure alerts.

The pipeline drops a lot of items at triage by design. Without a digest that is
invisible, and there is no way to tell "the channel was quiet" from "triage is
mis-tuned and threw away everything worth posting".
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import Database
from .models import Status
from .retention import parse_ts

log = logging.getLogger(__name__)

#: A preview this close to the retention limit is named in the digest.
EXPIRY_WARNING_DAYS = 3
#: Ids named in that line; the rest are counted.
MAX_EXPIRING_LISTED = 10

FAILURE_ALERT = "❌ Item {id} failed after retries.\n\n{reason}\n\nSource text:\n{text}"


async def build_digest(db: Database, hours: int = 24, awaiting_max_days: int = 0) -> str:
    """``awaiting_max_days`` is the retention limit for previews (0 = never expire)."""
    counts = await db.status_counts_since(hours)
    previews = await db.list_by_status(Status.AWAITING_APPROVAL)
    # A revision_confirm item is waiting on the operator's Yes/No: it is waiting too.
    waiting = len(previews) + len(await db.list_by_status(Status.REVISION_CONFIRM))
    published = await db.published_since(hours)

    total = sum(counts.values())
    dropped = counts.get(Status.DROPPED.value, 0)
    failed = counts.get(Status.FAILED.value, 0)

    lines = [
        f"📊 Last {hours}h",
        "",
        f"seen: {total}",
        f"dropped at triage: {dropped}",
        f"published: {published}",
        f"failed: {failed}",
        f"awaiting your approval: {waiting}",
    ]

    if dropped:
        reasons = await db.dropped_reasons_since(hours, limit=5)
        if reasons:
            lines += ["", "recent drops:"] + [f"· {r}" for r in reasons]

    if waiting:
        lines += ["", f"{waiting} preview(s) still need a decision."]

    if awaiting_max_days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=awaiting_max_days - EXPIRY_WARNING_DAYS)
        expiring = [p.id for p in previews
                    if (since := parse_ts(p.status_updated_at)) and since < cutoff]
        if expiring:
            ids = ", ".join(f"#{i}" for i in expiring[:MAX_EXPIRING_LISTED])
            if len(expiring) > MAX_EXPIRING_LISTED:
                ids += f" and {len(expiring) - MAX_EXPIRING_LISTED} more"
            noun = "preview expires" if len(expiring) == 1 else "previews expire"
            lines.append(f"{len(expiring)} {noun} within {EXPIRY_WARNING_DAYS} days: {ids}")

    return "\n".join(lines)


async def send_digest(bot: Any, db: Database, settings: Any, hours: int = 24) -> str:
    # Retention only rejects previews when it is on and not a dry run; otherwise no warning.
    limit = (settings.awaiting_approval_max_days
             if settings.retention_enabled and not settings.retention_dry_run else 0)
    text = await build_digest(db, hours, limit)
    if bot is not None:
        await bot.send_message(settings.operator_user_id, text)
    return text


def make_failure_notifier(bot: Any, settings: Any):
    """Build the ``on_failure`` callback the worker uses for terminal failures."""

    async def notify(item, reason: str) -> None:
        if bot is None:
            return
        text = FAILURE_ALERT.format(
            id=item.id, reason=reason,
            text=(item.raw_text or "") or "(no text)",
        )
        await bot.send_message(settings.operator_user_id, text)

    return notify
