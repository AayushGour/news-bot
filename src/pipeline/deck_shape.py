"""Deck-shape constants shared by compose and the revision package.

A leaf module (imports nothing from the pipeline) so that ``revision`` can know
what a deck is allowed to look like without importing the whole composer.
``compose`` re-exports every name here, so ``compose.MAX_SLIDES`` and friends
keep working unchanged.
"""

from __future__ import annotations

import re

MIN_SLIDES = 3
MAX_SLIDES = 10  # Instagram carousel hard maximum, and Telegram album maximum.

#: A list deck needs this many item slides to be worth posting.
MIN_LIST_ITEMS = 3
#: What a list deck holds: the hook and the two closing slides (links or sources,
#: then follow) leave room for this many items. Counting any more than this on the
#: cover means an item is cut after the count was promised.
MAX_LIST_ITEMS = MAX_SLIDES - 3

SLIDE_TYPES = [
    "hook", "point", "facts", "kpi", "chart", "notes", "flow", "compare",
    "matrix", "lists", "quote", "photo", "repo", "links", "takeaway", "sources", "follow",
    # Component slides (T429 draws them, T430 lets the composer choose them): their shapes
    # and caps live in elements.COMPONENT_LIMITS.
    "step", "timeline", "readout", "mythbust", "changes", "howto", "ifthen", "stairs",
    "cycle", "picks", "qa", "roadmap",
]

#: Retired slide type (T362): stored decks still carry it; it is converted to
#: "notes" at render / edit time (rich_text.migrate_slide) and never composed.
LEGACY_SLIDE_TYPES = ("code",)

#: The tail of every deck, in the order they must appear. A deck ending on a
#: body slide has no attribution, so one of these is guaranteed, not requested.
CLOSING_TYPES = ("links", "sources", "follow")


def overflow_note(slide_index: int, reason: str) -> str:
    """The ``regen_note`` the worker leaves when a slide did not fit."""
    return f"Slide {slide_index + 1} did not fit: {reason}. Shorten it."


def is_overflow_note(note: str | None) -> bool:
    """Is this the worker's own note, not an operator's?"""
    return bool(re.match(r"Slide \d+ did not fit: ", note or ""))
