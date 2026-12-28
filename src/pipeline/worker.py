"""The stage-advancing loop.

The worker is deliberately small. It knows how to pick items that are due, run
one stage, classify whatever went wrong, and commit. It knows nothing about
what any stage actually does.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any, Awaitable, Callable

from .conversation import NeedsInput, ask
from .db import Database
from .errors import Recompose, Retryable, Retryforever, Terminal
from .models import WORKER_HALTS, Item, Status
from .slide_trim import TRIMMED_KEY, trim_slide

log = logging.getLogger(__name__)

StageHandler = Callable[[Item], Awaitable[dict] | dict]
StageRegistry = dict[Status, tuple[StageHandler, Status]]

#: How long to wait before retrying when the infrastructure itself is down.
INFRA_BACKOFF_S = 60

#: Rewrites a deck gets for a slide that will not fit. Item 574 bounced 288
#: times over ten hours before this cap (T371).
MAX_RECOMPOSES = 5

#: The statuses of the compose -> render -> recompose cycle.
_RECOMPOSE_CYCLE = frozenset({Status.SYNTHESIZED, Status.COMPOSED, Status.RENDERED})


def recomposes_in_a_row(events: list[dict]) -> int:
    """Recomposes since the item last entered the compose/render cycle."""
    count = 0
    for event in reversed(events):
        if event["from_status"] not in _RECOMPOSE_CYCLE:
            break
        if event["to_status"] == Status.SYNTHESIZED:
            count += 1
    return count


class Worker:
    def __init__(
        self,
        db: Database,
        stages: StageRegistry,
        *,
        max_attempts: int = 3,
        batch: int = 3,
        on_failure: Callable[[Item, str], Awaitable[None]] | None = None,
        bot: Any = None,
        settings: Any = None,
    ) -> None:
        self.db = db
        self.bot = bot
        self.settings = settings
        self.max_attempts = max_attempts
        self.batch = batch
        self.on_failure = on_failure
        # Defensive: even if a caller hands us a registry containing
        # AWAITING_APPROVAL, the worker refuses to act on it. The human gate is
        # not something a registry mistake should be able to open.
        self.stages: StageRegistry = {
            status: pair for status, pair in stages.items() if status not in WORKER_HALTS
        }

    #: Stages that only move bytes and call one API. They are fast, and they
    #: are the last thing standing between an operator pressing approve and a
    #: post appearing — so they get their own loop. Sharing one with research
    #: meant a single compose call, which the free tier has stretched to 983
    #: seconds, blocked every approval behind it: tick() waits for its whole
    #: batch before it can claim again.
    FAST_STAGES: frozenset = frozenset({Status.APPROVED, Status.PUBLISHING})

    async def tick(self, only=None) -> int:
        """Advance every currently-due item by one stage. Returns how many ran."""
        wanted = [s for s in self.stages if s in only] if only else list(self.stages)
        if not wanted:
            return 0
        items = await self.db.claim_items(wanted, limit=self.batch)
        if not items:
            return 0
        results = await asyncio.gather(
            *(self._run_one(item) for item in items), return_exceptions=True
        )
        for result in results:
            if isinstance(result, BaseException):  # pragma: no cover - defensive
                log.exception("worker._run_one escaped", exc_info=result)
        return len(items)

    async def run(self, interval: float = 5.0, stop: asyncio.Event | None = None,
                  only=None) -> None:
        while stop is None or not stop.is_set():
            try:
                advanced = await self.tick(only)
            except Exception:  # pragma: no cover - loop must never die
                log.exception("worker tick failed")
                advanced = 0
            if not advanced:
                await asyncio.sleep(interval)

    async def run_slow(self, interval: float = 5.0,
                       stop: asyncio.Event | None = None) -> None:
        """Everything except publishing, up to ``batch`` items at a time.

        Unlike ``tick``, a slot is refilled as soon as its item finishes: one item
        rating screenshots for ten minutes must not hold up the others. Nothing in the
        database marks an item as being worked on, so ``running`` is what keeps it from
        being started twice.
        """
        wanted = [s for s in self.stages if s not in self.FAST_STAGES]
        running: dict[int, asyncio.Task] = {}
        try:
            while stop is None or not stop.is_set():
                try:
                    # Enough rows that the ones already running cannot hide a ready one.
                    due = await self.db.claim_items(wanted, limit=self.batch + len(running))
                except Exception:
                    log.exception("worker could not read the queue")
                    due = []
                ready = [item for item in due if item.id not in running]
                for item in ready[:self.batch - len(running)]:
                    running[item.id] = asyncio.create_task(self._run_one(item))
                if not running:
                    await asyncio.sleep(interval)
                    continue
                await asyncio.wait(running.values(), timeout=interval,
                                   return_when=asyncio.FIRST_COMPLETED)
                for item_id in [i for i, task in running.items() if task.done()]:
                    task = running.pop(item_id)
                    if not task.cancelled() and task.exception():
                        log.error("worker._run_one escaped", exc_info=task.exception())
        finally:
            for task in running.values():
                task.cancel()
            await asyncio.gather(*running.values(), return_exceptions=True)

    async def run_fast(self, interval: float = 2.0,
                       stop: asyncio.Event | None = None) -> None:
        """Upload and publish only, so approvals never queue behind research."""
        await self.run(interval, stop, only=self.FAST_STAGES)

    # ------------------------------------------------------------- internals

    async def _run_one(self, item: Item) -> None:
        handler, default_next = self.stages[item.status]
        try:
            result = handler(item)
            if inspect.isawaitable(result):
                result = await result
            fields: dict[str, Any] = dict(result or {})
            next_status = fields.pop("_next", default_next)
            # A stage may leave a one-line summary for the events timeline (T301).
            detail = fields.pop("_detail", None)
            # A callback to run once the transition has committed (T301: tell the
            # operator about the new state only after it exists in the DB).
            after = fields.pop("_after", None)
            await self.db.transition(item.id, Status(next_status), fields, detail=detail)
            if after is not None:
                await self._run_after(item, after)

        except NeedsInput as exc:
            # The stage cannot do its job honestly. Park the item and put the
            # question to the operator rather than generating a thin post that
            # costs them a review and looks like the system working.
            log.info("item %s needs operator input: %s", item.id, exc.question[:80])
            await ask(
                self.db, self.bot, self.settings, item,
                exc.question, exc.resume_status, exc.confidence, exc.fields,
            )

        except Recompose as exc:
            # Rendering did not fit. Send it back for tighter copy rather than
            # failing the item — this is a normal, expected outcome.
            #
            # SYNTHESIZED, not COMPOSED: COMPOSED re-runs render, which would
            # produce the identical overflowing slides and bounce again, with
            # attempts reset each time. That is an unbounded loop.
            log.info("item %s recompose: %s", item.id, exc)
            if recomposes_in_a_row(await self.db.events_for(item.id)) >= MAX_RECOMPOSES:
                # Out of rewrites: shorten the slide ourselves and render again. COMPOSED
                # is not a rewrite, so the count stays at the cap until nothing is left to cut.
                if await self._trim_and_rerender(item, exc):
                    return
                reason = f"still did not fit after {MAX_RECOMPOSES} rewrites: {exc}"
                await self.db.record_failure(item.id, reason, terminal=True)
                await self._notify(item, reason)
                return
            await self.db.transition(
                item.id, Status.SYNTHESIZED,
                {"regen_note": f"Slide {exc.slide_index + 1} did not fit: {exc.reason}. "
                               f"Shorten it."},
                detail=str(exc),
            )

        except Retryforever as exc:
            # Infrastructure down. Not this item's fault — do not spend an attempt.
            log.warning("item %s deferred: %s", item.id, exc)
            delay = (exc.retry_after_s if exc.retry_after_s is not None
                     else INFRA_BACKOFF_S)
            await self.db.defer(item.id, delay, str(exc))

        except Terminal as exc:
            log.error("item %s terminal: %s", item.id, exc)
            await self.db.record_failure(item.id, str(exc), terminal=True)
            await self._notify(item, str(exc))

        except Exception as exc:
            # Anything unclassified is assumed transient.
            reason = f"{type(exc).__name__}: {exc}"
            if not isinstance(exc, Retryable):
                log.exception("item %s unclassified failure", item.id)
            status = await self.db.record_failure(
                item.id, reason, max_attempts=self.max_attempts
            )
            if status == Status.FAILED:
                await self._notify(item, reason)

    async def _trim_and_rerender(self, item: Item, exc: Recompose) -> bool:
        """Cut the overflowing slide one step and send the deck back to render.
        False when the slide is already at its minimum (or absent)."""
        slides = list(item.slides or [])
        if not 0 <= exc.slide_index < len(slides):
            return False
        trimmed = trim_slide(slides[exc.slide_index])
        if trimmed is None:
            return False
        slides[exc.slide_index] = trimmed
        integrity = dict(item.integrity or {})
        integrity[TRIMMED_KEY] = sorted({*integrity.get(TRIMMED_KEY, []), exc.slide_index + 1})
        await self.db.transition(
            item.id, Status.COMPOSED, {"slides": slides, "integrity": integrity},
            detail=f"trimmed slide {exc.slide_index + 1} to fit",
        )
        return True

    async def _run_after(self, item: Item, after: Callable[[], Awaitable[None]]) -> None:
        """Best-effort post-commit hook: the transition already happened, so a
        failing notification must not be recorded as a failed stage."""
        try:
            await after()
        except Exception as exc:
            log.warning("item %s post-transition hook failed (%s)", item.id, type(exc).__name__)

    async def _notify(self, item: Item, reason: str) -> None:
        if self.on_failure is None:
            return
        try:
            await self.on_failure(item, reason)
        except Exception:  # pragma: no cover - alerting must not cascade
            log.exception("failure notification failed for item %s", item.id)
