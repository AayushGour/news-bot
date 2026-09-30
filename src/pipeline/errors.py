"""Failure classification.

Treating all failures alike is how retry budget gets burned on errors that can
never succeed. Every stage raises one of these so the worker knows what to do.
"""

from __future__ import annotations


class PipelineError(Exception):
    """Base for everything this package raises deliberately."""


class Survivable(PipelineError):
    """Partial failure the stage absorbs; the item continues with less data.

    Example: one of five researchers dies, or one URL 404s. Raising this is
    unusual — stages normally just record the problem and carry on.
    """


class Retryable(PipelineError):
    """Transient failure. Back off and try again, up to ``max_attempts``."""


class Retryforever(Retryable):
    """Infrastructure is down, and it is not this item's fault.

    Ollama being unreachable should not consume an item's retry budget — the
    item is fine, the service is not. Backs off without incrementing attempts.
    """


class RateLimited(Retryforever):
    """The provider is throttling us.

    A subclass of Retryforever so anything that does not handle it explicitly
    still defers the item rather than failing it. The LLM client catches it to
    retry and then fall back to a local model.
    """


class BadCompletion(Retryable):
    """The provider answered, but the answer is unusable.

    Empty content, no choices, or prose where a schema was required. These are
    the model misbehaving rather than the request being wrong, so they are
    worth retrying and worth falling back to a different model — unlike a 4xx,
    which will fail identically forever.

    A type rather than a message match: the first version tested for the string
    "unparseable JSON" and an empty completion, arriving a day later, walked
    straight past it.
    """


class TooEarly(Retryable):
    """The story may be true; the web just has not caught up to it yet.

    A type, not a message: the same stage raises both a genuinely bad query
    plan (``research.py:354``, "query planner produced no usable queries" —
    worth retrying in seconds) and starvation on a breaking story (worth
    retrying in hours), so a stage-declared policy cannot tell the two apart
    on its own — the raise site decides which one this is by choosing which
    type to raise. ``BadCompletion``'s own docstring records that a string
    match already failed once in this codebase; this is a type match for the
    same reason.

    A ``Retryable``, not a ``Retryforever`` — following ``RateLimited``'s
    recorded precedent (above): anything that does not handle ``TooEarly``
    explicitly still falls through to ``worker.py``'s generic
    ``except Exception``, which defers via ``db.record_failure``'s existing
    minutes-scale backoff rather than crashing. Only a handler that knows
    this type by name (``worker.py``'s ``except TooEarly``) gets the
    hours-scale ``db.hold()`` behaviour instead.
    """


class Terminal(PipelineError):
    """Will never succeed without human intervention. Do not retry.

    Example: an Instagram 4xx, an expired token, a rate limit. Retrying these
    three times only delays the alert the operator actually needs.
    """


class Recompose(PipelineError):
    """Rendered output did not fit; send the item back for new slide copy.

    Carries which slide failed so the recompose prompt can be specific.
    """

    def __init__(self, slide_index: int, reason: str) -> None:
        super().__init__(f"slide {slide_index}: {reason}")
        self.slide_index = slide_index
        self.reason = reason
