"""Checks a deck has to pass before anything renders it.

The compose prompt asks for grounded slides, and mostly gets them. This is the
part that does not depend on asking.

The failure that motivated it: item 116 requested "the psychology of
narcissistic people and how they affect kids in their childhood which turns
into illness as adults". Research returned eight general "what is NPD"
articles and nothing about developmental outcomes, which the coverage gate
correctly caught. /post then built a deck anyway, compose found a hole it had
not been told about, and filled it with a thesis — "What the research doesn't
show", "The gap is the finding", and a caption asserting "that research simply
hasn't been done yet".

That claim is false, and more importantly it is not a claim the pipeline is in
any position to make: it searched a handful of pages and found nothing, which
says something about the search and nothing about the literature. Presenting
your own failure to find something as evidence that it does not exist is the
one error here that actively misinforms a reader, so it is the one checked in
code rather than requested in a prompt.
"""

from __future__ import annotations

import copy
import logging
import re
import unicodedata
from difflib import SequenceMatcher
from typing import NamedTuple

from .components import PERCENT, measure_direction, number_text
from .elements import COMPONENT_COUNT_FIELD, COMPONENT_LIMITS, MIN_ITEMS, slide_strings

log = logging.getLogger(__name__)

# --- T249: material-evidence gates (deck-length budget). Each threshold names its decision. ---
CODE_LINE_MIN_CHARS = 8           # D219, T248: code lines shorter than this are not evidence
CODE_MIN_MATCHED_LINES = 2        # D230, T277: matched qualifying lines needed to back code...
CODE_SINGLE_LINE_MIN_CHARS = 20   # D230, T277: ...unless one matched line is at least this long
SMALL_INT_MAX = 10                # D230, T277: a bare integer <= this needs a digit match, not a number word
CODE_EVIDENCE_FRACTION = 0.5      # D219, T248: verbatim-line share that counts as "code present"
CHART_MIN_SERIES = MIN_ITEMS[("chart", "series")]              # D219, T248: minimum series with values in material
QUOTE_FUZZY_THRESHOLD = 0.9       # D226, T248: share of quote tokens in >=3-token runs
QUOTE_MIN_RUN_TOKENS = 3          # D226, T248: minimum token run length for quote substring match

#: Slide types the pipeline writes itself (or code adds); they carry no reportable
#: material, so they neither count toward the content budget nor need backing.
NON_CONTENT_TYPES = frozenset({"hook", "takeaway", "sources", "follow", "links", "photo"})

#: Magnitude suffix -> multiplier (numbers_in).
_MAGNITUDES = {
    "k": 1e3, "thousand": 1e3,
    "m": 1e6, "million": 1e6, "mn": 1e6,
    "b": 1e9, "bn": 1e9, "billion": 1e9,
    "t": 1e12, "trillion": 1e12,
}
#: Number words recognised by numbers_in (zero-twenty, round tens up to sixty, hundred).
_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "hundred": 100,
}
NUM_RE = re.compile(
    r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*"
    r"(trillion|billion|million|thousand|bn|mn|k|m|b|t|%|percent|per\s+cent|x|×)?(?![A-Za-z0-9])",
    re.I,
)
_WORDNUM_RE = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\b", re.I)
# ---------------------------------------------------------------------------

#: Ways a deck can claim something is not there. Deliberately about absence of
#: EVIDENCE — "experts disagree" or "the study found no effect" are findings a
#: source can support, and are not matched here.
ABSENCE_CLAIMS = (
    re.compile(r"\b(research|stud(?:y|ies)|data|evidence|literature)\b[^.]{0,40}"
               r"\b(doesn'?t|does not|hasn'?t|has not|never|no longer)\b"
               r"[^.]{0,20}\b(exist|been done|show|been conducted|been published)\b",
               re.IGNORECASE),
    re.compile(r"\bno\s+(longitudinal\s+)?(research|studies|data|evidence)\b"
               r"[^.]{0,30}\b(exist|available|found|published)\b", re.IGNORECASE),
    re.compile(r"\b(this|that|the)\s+research\s+(simply\s+)?"
               r"(hasn'?t|has not|doesn'?t|does not)\b", re.IGNORECASE),
    re.compile(r"\bthe\s+(gap|absence|silence)\s+is\s+the\s+(finding|story|point)\b", re.IGNORECASE),
    re.compile(r"\bwhat\s+the\s+(research|data|evidence)\s+doesn'?t\s+show\b", re.IGNORECASE),
)


def absence_claims(text: str) -> list[str]:
    """The absence-of-evidence assertions in ``text``, if any."""
    found: list[str] = []
    for pattern in ABSENCE_CLAIMS:
        found.extend(match.group(0).strip() for match in pattern.finditer(text or ""))
    return found


#: A post made from a video that talks about the video instead of its subject. "the video
#: model" or "make a video" is a subject, so a noun alone is never enough.
_SOURCE = r"(?:video|explainer|episode|tutorial|clip|talk|transcript|speaker|narrator|presenter)"
_SOURCE_MENTION = re.compile(
    r"\b(?:the|this) (?:speaker|narrator|presenter|transcript)\b"
    rf"|\b(?:in|from|by|per|to|throughout) (?:the|this) {_SOURCE}\b(?! (?:model|generat|edit|app|tool))"
    rf"|\b(?:the|this) {_SOURCE} (?:also |then |even )?(?:says?|said|explains?|covers?|shows?|"
    r"breaks?|walks?|describes?|argues?|claims?|uses?|discusses|mentions?|gives?|notes?|"
    r"points?|goes|looks?|dives?|teaches|compares?|starts?|ends?|will)\b",
    re.I)


def source_mentions(texts: list[str]) -> list[str]:
    """The lines that speak of the video a post was made from (user 2026-12-28:
    readers get the details, never "the video explains")."""
    return [t for t in texts if _SOURCE_MENTION.search(t)]


#: Our own working vocabulary in a reader's deck: readers never saw the post, the brief or the
#: notes (T427). A bare noun ("the post", "the notes") is something a story can be about, so each
#: needs a reporting verb; "post" is lowercase only (The Post is a newspaper) and "in the post"
#: is left out (it is normal when the story is a social post). "our research" is kept only
#: where it reports ("Our research ran ...", "Our research:"), not "our research team".
_REPORTS = (r"(?:says?|said|claims?|claimed|states?|stated|mentions?|mentioned|reports?|reported"
            r"|describes?|described|alleges?|alleged|shows?|showed|confirms?|confirmed"
            r"|contradicts?|contains?|did not|does not|do not|didn't|doesn't|don't)")
_INTERNAL_MENTION = re.compile(
    r"(?i:\bresearch notes\b|(?:^|\bone |\bthe |\bour )research note\b"
    rf"|\b(?:the|our) (?:brief|notes) {_REPORTS}\b|\baccording to the post\b|\bsource channel\b"
    r"|\bour research(?::| (?:review|ran|found|finds|shows?|showed|did|does|has|had|says?)\b))"
    rf"|\b(?:[Tt]he|[Tt]his) (?:original )?post {_REPORTS}\b")
_QUOTED = re.compile(r'"[^"]*"|\u201c[^\u201d]*\u201d')


def internal_mentions(texts: list[str]) -> list[str]:
    """The lines that talk about the post, brief or research notes instead of the story.
    Text inside quotation marks is somebody else's words and is skipped."""
    return [t for t in texts if _INTERNAL_MENTION.search(_QUOTED.sub(" ", t))]


def unsupported_absence(deck_text: str, notes: list[dict]) -> list[str]:
    """Absence claims the research does not actually support.

    A source may genuinely report that something has not been studied, and a
    deck is entitled to repeat that. What it may not do is reach the
    conclusion itself because its own search came back thin — so the claim is
    allowed only when the same kind of statement appears in a note.
    """
    claimed = absence_claims(deck_text)
    if not claimed:
        return []
    supported = absence_claims(" ".join(
        f"{n.get('claim', '')} {n.get('detail', '')}"
        for n in notes if isinstance(n, dict)
    ))
    return [] if supported else claimed


#: A slide whose content is mostly about what could not be found. One such
#: line is honest; a deck built out of them is not worth a reader's swipe.
GAP_PHRASES = re.compile(
    r"\b(the\s+)?(provided\s+)?sources?\s+(do|does)\s+not\b"
    r"|\bno\s+(provided\s+)?sources?\b"
    r"|\bnot\s+(covered|addressed|available)\s+(here|in\s+(these|the)\s+sources?)\b"
    r"|\bthese\s+sources?\s+(do|does)\s+not\b",
    re.IGNORECASE,
)

#: At most this many slides may be about absent material.
MAX_GAP_SLIDES = 1


def _component_text(slide: dict) -> str:
    """What a component slide says in its nested fields: no other check reads `events[1].what`."""
    return " ".join(slide_strings(slide)) if slide.get("type") in COMPONENT_LIMITS else ""


def gap_slides(slides: list[dict]) -> list[int]:
    """1-based positions of slides that are mostly about what is missing."""
    found = []
    for index, slide in enumerate(slides, start=1):
        body = " ".join([
            str(slide.get("headline", "")), str(slide.get("sub", "")),
            " ".join(map(str, slide.get("bullets", []) or [])), str(slide.get("body", "")),
            _component_text(slide),
        ])
        if GAP_PHRASES.search(body):
            found.append(index)
    return found


#: A small integer that stands for "how many things follow" — "7 Best
#: Practices", "Top 12 Rust Tools" — as opposed to a version ("3.13"), a year
#: ("2026"), a multiplier ("100x"), a ratio's own numerator ("3" in "3 of 5" —
#: the "N of" prefix is what's excluded; the denominator "5" is not
#: distinguishable from a genuine count and IS matched, e.g. "3 of 5 startups
#: failed" reads as [5], not []), a percentage ("45%"), money ("$65B"), or
#: either half of a hyphenated range, spaced or not ("5-7 ways to ship",
#: "5 - 7 ways to ship", "5 – 7 ways to ship", "5 — 7 ways to ship" — neither
#: the 5 nor the 7 is itself a count, and rewriting only the second half
#: produces a malformed, reversed-looking range; a SPACED range is the
#: likelier defect of the two, since a model writing "5 – 7 ways to ship"
#: tends to emit exactly 7 bullets — it is writing to its own stated upper
#: bound, so the coincidence rate with a real receipt is far above the
#: unspaced form's). \b alone already excludes a digit glued to a letter
#: (GPT-4o's "4o", $65B's "65B", 100x's "100" is 3 digits so it never even
#: reaches \d{1,2}) — the lookarounds below handle what \b does not: a
#: decimal/version number (the "." creates a \b on both sides of each half),
#: the two prose shapes "N of M" and "N%" that \b cannot distinguish from a
#: genuine count, and either side of a hyphenated range, including one with
#: spaces around the dash ("-" is a non-word char, so \b sits right next to
#: it too; the spaced form additionally needs the explicit ` ` in the
#: lookaround, since \b does not span whitespace).
#:
#: This is NOT a semantic count detector, and a bare digit match cannot be
#: one: a proper noun with a trailing version number ("Windows 7 finally
#: dies") is structurally identical to a genuine count ("Top 7 picks") — same
#: shape, same position, same digit — and nothing in the text distinguishes
#: them without knowing "Windows" names a product. On its own that is a
#: precise false-positive on nearly every such headline; it only becomes a
#: real residual for a caller that ALSO gates on the number equalling
#: something external to the text — e.g. `compose.reconcile_headline_counts`
#: only rewrites a digit that matches the slide's OWN received item count, so
#: the surviving collision is narrower still: a proper noun with a trailing
#: version number that ALSO happens to equal this slide's own received item
#: count. That collision is a known, undecided residual (T102 bounce 1); it
#: is not reachable by widening this regex without also breaking the "Top 7
#: picks" case it must keep matching, since both share the identical local
#: shape.
HEADLINE_COUNT_RE = re.compile(
    r"(?<![-–—])(?<![-–—] )(?<!\.)\b(\d{1,2})\b(?!\.\d)(?!\s*(?:of|%))(?!\s*[-–—]\s*\d)"
)


def headline_counts(headline: str) -> list[int]:
    """Every number in ``headline`` that reads as an item count, in the order
    it appears — never a version, year, multiplier, a ratio's numerator,
    money figure, or either half of a hyphenated range (spaced or not). A
    ratio's denominator ("5" in "3 of 5") IS returned — it is not
    distinguishable from a genuine count at this level.

    A number that coincidentally matches a real count (a proper noun's
    trailing version number, e.g. "Windows 7") is NOT excluded by this
    function alone — it has no way to know "Windows" names a product. A
    caller that additionally gates on the number matching some external
    receipt (`compose.reconcile_headline_counts` gates on the slide's own
    received item count) narrows the residual to a proper noun whose version
    number ALSO happens to equal that receipt — see HEADLINE_COUNT_RE's own
    docstring for why even that narrower collision cannot be closed here."""
    return [int(m) for m in HEADLINE_COUNT_RE.findall(headline or "")]


def check_deck(slides: list[dict], notes: list[dict], caption: str = "") -> list[str]:
    """Every integrity problem in this deck, as human-readable strings.

    Empty means it may render.
    """
    problems: list[str] = []

    text = " ".join(
        " ".join([
            str(s.get("headline", "")), str(s.get("sub", "")),
            str(s.get("quote", "")), " ".join(map(str, s.get("bullets", []) or [])),
            str(s.get("body", "")), _component_text(s),
        ]) for s in slides
    ) + " " + (caption or "")

    for claim in unsupported_absence(text, notes):
        problems.append(
            f"claims absence of evidence that no source supports: {claim!r}"
        )

    if not slides:
        problems.append("deck has no slides")

    # Naming a gap once is honest. Item 116's rebuild spent two of seven
    # slides on it — one headed "Childhood exposure effects" whose bullets
    # were a single sentence about the sources not covering childhood
    # exposure — which is a deck about its own shortfall.
    gaps_at = gap_slides(slides)
    if len(gaps_at) > MAX_GAP_SLIDES:
        problems.append(
            f"{len(gaps_at)} slides are about missing material (positions "
            f"{gaps_at}); at most {MAX_GAP_SLIDES} may be"
        )

    return problems


#: T104: the user's report was "the heading says 7 best but the rest of the
#: image contains only max of 4 points" -- a headline promising a count the
#: deck does not deliver. A bare leading digit is not enough to raise that
#: claim: "Python 3.13 is out", "2026 in review" and "3 of 5 startups failed"
#: all carry one, with no enumeration behind it. A match therefore requires
#: an explicit "top"/"best" qualifier beside the number, or a listicle noun
#: within a bounded gap of it -- narrow on purpose, matching the scope rule
#: below.
#: `\d{1,2}` (never 3+ digits) already excludes a 4-digit year; the `\b`
#: required directly after the digits excludes a version ("3.13"), a
#: multiplier ("100x") and a currency scale ("$65B", "GPT-4o") -- none of
#: those leave a word boundary right after the digits for a bare `\d{1,2}\b`
#: to land on, since digit and the following letter are both `\w`.
#:
#: Bounce 1 (reviewer, real data): the original "listicle noun immediately
#: after the digits" version returned `[]` on all three decks in this
#: repo's own `data/eval/golden_current.json` that are the user's exact
#: complaint shape -- "8 GitHub repos for technical interview prep" (id
#: 26), "8 GitHub repos worth studying" (id 29), "8 GitHub repos for
#: interview prep" (id 30), each carrying 7 `repo` slides -- because a
#: qualifier ("GitHub", "curated", ...) sat between the digit and the
#: listicle noun. A detector that never fires on the exact defect it exists
#: to catch is the D78/D92 shape: zero hits reads as "clean" while
#: guarding nothing. Fixed by allowing a bounded gap of 0-3 words between
#: the digit and the count word -- `(?:\s+[\w'’-]+){0,3}?` (lazy, so it
#: takes the smallest gap that still reaches a real count word). The gap
#: still requires literal `\s+` before each gap word and before the count
#: word, so a hyphen-glued token right after the digit ("06-CSS3",
#: "30-Days-Of-Python", "...8-hour plan into 16-hour ordeal") still cannot
#: match at all -- there is no whitespace immediately after the digit for
#: that mandatory `\s+` to land on, gap or no gap. ids 26/29/30 in
#: `golden_listonly.json` (the same hooks, delivering counts that match)
#: still resolve consistent, because the gap only changes what counts as a
#: *stated* number, never whether stated equals delivered; id 34 "4
#: panpsychism research projects" (a 2-word gap, 4 stated == 4 delivered)
#: is the same free negative control.
_COUNT_WORDS = (
    r"best|worst|essential|key|biggest|greatest|must-\w+|"
    r"ways|things|reasons|tips|tricks|hacks|secrets|mistakes|facts|ideas|"
    r"examples|features|steps|picks|"
    r"tools|repos?|repositories|projects|libraries|frameworks|languages|"
    r"apps|links|sources"
)
_HEADLINE_COUNT = re.compile(
    rf"\b(?:top|best)\s+(\d{{1,2}})(?!\.\d)\b"
    rf"|\b(\d{{1,2}})(?!\.\d)\b(?:\s+[\w'’-]+){{0,3}}?\s+(?:{_COUNT_WORDS})\b",
    re.IGNORECASE,
)


def _stated_count(headline: str) -> int | None:
    """The count a headline states, or None if it states none.

    Searched once per slide's own headline text only -- body prose is a
    different claim (D5/rule 8's territory), not this one.
    """
    match = _HEADLINE_COUNT.search(headline or "")
    if not match:
        return None
    return int(match.group(1) or match.group(2))


def headline_count_slides(slides: list[dict], intent: str) -> list[int]:
    """1-based positions of slides whose headline states a count the deck
    does not actually deliver.

    Scope rule (architect, T104), deliberately narrow -- no other case is a
    checkable claim:
      1. A slide carrying its own list-shaped ("countable") field is checked
         against that field's own `len()`. No per-type field-name table is
         hand-maintained here to decide which field that is (see the module
         docstring: this module may import only `logging` + `re`, and
         `compose.py` -- the owner of that contract -- imports `check_deck`
         from here, so importing compose.py's registry back would be
         circular) -- a field is "countable" purely by its own runtime
         shape, so a slide is consistent if ANY of its list-shaped fields'
         length equals the stated count.
      2. A `hook` slide on a `list`-intent deck is checked against the
         number of `repo` slides that survived into the final deck --
         `hook`'s only body field is `sub`, a string, so it has no
         list-shaped field of its own to fall under rule 1.
      3. Everything else (a `hook` on a non-list deck, a `quote`, a `repo`'s
         own headline, ...) has no structural claim behind its number and is
         left alone -- flagging it would mean guessing what the number
         means, which is exactly what this function exists not to do.

    House rule 11: name who wrote what this reads. `headline` is read on
    every slide, including the ones the pipeline itself writes --
    `ensure_closing_slide`'s "Sources" and "Follow for more",
    `ensure_links_slide`'s "All the links" (compose.py). None of the three
    is digit-bearing, so today they cannot distort this metric either way.
    A `repo` slide's headline, unlike its `name`/`url`/`stars`/`language`/
    `logo`/`sub` fields, is never touched by `_restore_repo_facts` -- it
    stays whatever the model wrote. This metric therefore carries no
    composite weight in `quality.py`, correctly: it is a raw shape count in
    `scripts/eval_compose.py`'s per-deck row, not folded into
    `substance_composite`.
    """
    found: list[int] = []
    for position, slide in enumerate(slides, start=1):
        stated = _stated_count(str(slide.get("headline", "")))
        if stated is None:
            continue
        if slide.get("type") == "hook" and intent == "list":
            delivered = [sum(1 for s in slides if s.get("type") == "repo")]
        else:
            delivered = [len(v) for v in slide.values() if isinstance(v, list)]
        if not delivered:
            continue  # no countable claim on this slide -- leave it alone
        if stated not in delivered:
            found.append(position)
    return found


# --- T249: Material-grounding helpers for deck-length calibration (D217, D219, D226) ---

#: The one synonym table: these are one thing to the word checks ("two-factor login", "2FA").
_ONE_THING = re.compile(r"\b(?:(?:two|2|multi) (?:factor|step)|mfa)\b")


#: Words that are one word (read as one on both sides): ordinals up to tenth and a few irregular verbs.
_VARIANTS = {
    **{f"{n}{'st' if n == 1 else 'nd' if n == 2 else 'rd' if n == 3 else 'th'}": w for n, w in enumerate(
        "first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1)},
    **dict.fromkeys(("falls", "fall"), "fell"), **dict.fromkeys(("rises", "rise"), "rose"),
    **dict.fromkeys(("begins", "begin"), "began"), **dict.fromkeys(("finds", "find"), "found"),
    **dict.fromkeys(("makes", "make"), "made"),
}


def _norm_text(s: str) -> str:
    """Normalize text: lowercase, fold curly quotes, replace punctuation with spaces, collapse whitespace."""
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))  # "Café" is "cafe"
    # Fold curly quotes to ASCII straight quotes
    s = (s.replace("\u2018", "'").replace("\u2019", "'")
          .replace("\u201c", '"').replace("\u201d", '"'))
    # Replace punctuation with spaces
    s = re.sub(r"[^a-z0-9']+", " ", s)
    s = _ONE_THING.sub("2fa", s)
    s = " ".join(_VARIANTS.get(w, w) for w in s.split())
    # Collapse whitespace
    return re.sub(r"\s+", " ", s).strip()


def numbers_in(text: str) -> set[float]:
    """Canonical numeric values from text: raw numbers and scaled values for magnitude suffixes.

    Recognizes:
    - Digits with optional commas (drop commas for parsing)
    - Magnitude suffixes: k/thousand/m/million/mn/b/bn/billion/t/trillion (yields both raw and scaled)
    - Percent/percentage/x suffixes (raw value only, no scaling)
    - Number words zero-twenty, tens (30/40/50/60), hundred (all converted to digits)

    D226 (T248): "3 months" normalizes the same as "3" — number words are included.
    """
    out: set[float] = set()
    for m in NUM_RE.finditer(text or ""):
        try:
            raw = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        out.add(round(raw, 6))
        suffix = " ".join((m.group(2) or "").lower().split())
        if suffix in _MAGNITUDES:
            out.add(round(raw * _MAGNITUDES[suffix], 6))
    for m in _WORDNUM_RE.finditer(text or ""):
        out.add(float(_NUMBER_WORDS[m.group(1).lower()]))
    return out


_UNIT_SUFFIX_CLASS = {"%": "pct", "percent": "pct", "per cent": "pct", "x": "x", "×": "x"}
_PLAIN_CLASSES = ("num", "word")


def typed_numbers_in(text: str) -> set[tuple[float, str]]:
    """Like ``numbers_in`` but each value carries its unit class (T277, D230).

    Classes: ``num`` bare digits, ``word`` number word, ``pct`` (%/percent),
    ``x`` (multiplier), ``mag`` (value scaled by a magnitude suffix) and
    ``raw_mag`` (the unscaled digits of a magnitude figure; plain-matching only).
    """
    out: set[tuple[float, str]] = set()
    for m in NUM_RE.finditer(text or ""):
        try:
            raw = round(float(m.group(1).replace(",", "")), 6)
        except ValueError:
            continue
        suffix = " ".join((m.group(2) or "").lower().split())
        if suffix in _MAGNITUDES:
            out.add((round(raw * _MAGNITUDES[suffix], 6), "mag"))
            out.add((raw, "raw_mag"))
        else:
            out.add((raw, _UNIT_SUFFIX_CLASS.get(suffix, "num")))
    for m in _WORDNUM_RE.finditer(text or ""):
        out.add((float(_NUMBER_WORDS[m.group(1).lower()]), "word"))
    return out


def _token_backed(value: float, cls: str, material: set[tuple[float, str]]) -> bool:
    """One typed figure against typed material numbers (T277, D230)."""
    if cls == "raw_mag":
        return False  # only a plain-matching aid on the material side
    if cls in ("pct", "x"):
        return (value, cls) in material
    if cls == "mag":
        return (value, "mag") in material or (value, "num") in material
    small = float(value).is_integer() and value <= SMALL_INT_MAX
    return any(
        (value, c) in material
        for c in ("num", "pct", "x", "mag", "raw_mag") + (("word",) if (not small or cls == "word") else ())
    )


def figure_backed(text: str, material: str | set[tuple[float, str]]) -> bool:
    """True if any figure in ``text`` is backed by a same-unit-class number in ``material``
    (raw material text, or its already-computed ``typed_numbers_in`` set)."""
    mat = typed_numbers_in(material) if isinstance(material, str) else material
    return any(_token_backed(v, c, mat) for v, c in typed_numbers_in(text))


def unbacked_figures(text: str, material: set[tuple[float, str]], known: str = "") -> list[str]:
    """Figures in ``text`` that are in neither ``material`` (a ``typed_numbers_in``
    set) nor ``known`` (text whose figures are already accounted for, e.g. the
    slide before an edit). Rendered ``{value:g}``, sorted. T298."""
    already = typed_numbers_in(known)
    # ``raw_mag`` ("2" of "2 billion") is a material-side matching aid; as a text
    # token it is never backed, so it would flag every magnitude figure. The
    # paired ``mag`` token ("2e9") carries the claim and is checked.
    return sorted(
        f"{v:g}" for v, c in typed_numbers_in(text) - already
        if c != "raw_mag" and not _token_backed(v, c, material)
    )


def material_text(item) -> str:
    """Concatenate material for evidence gates: research notes (claim + detail, skip fail_open) + raw_text.

    Each note contributes its claim and detail (skipping those marked fail_open).
    D226 (T248): raw_text is always appended; the budget normaliser uses this to assess
    how many distinct claims and raw text support material.
    """
    parts = []
    for n in item.research if item.research else []:
        if not isinstance(n, dict) or n.get("fail_open"):
            continue
        claim = str(n.get("claim") or "").strip()
        detail = str(n.get("detail") or "").strip()
        if claim:
            parts.append(claim)
        if detail:
            parts.append(detail)
    parts.append(item.raw_text or "")
    return "\n".join(parts)


def material_units(item) -> int:
    """Count of distinct non-fail-open notes with non-empty normalised claim.

    D226 (T248): low-confidence notes ARE counted (included). Fail_open notes are
    skipped. A note contributes 1 unit if its claim, once normalised, is non-empty
    and not a duplicate of another note's normalised claim.
    """
    seen = set()
    for n in item.research if item.research else []:
        if not isinstance(n, dict) or n.get("fail_open"):
            continue
        claim = _norm_text(str(n.get("claim") or ""))
        if claim:
            seen.add(claim)
    return len(seen)


def has_code_evidence(code: str, material: str) -> bool:
    """True if >=50% of the code's lines (>=8 chars) appear verbatim in the material.

    D230 (corrects D219 reading): content match, never fence presence. A fenced
    block in the material only matters through what is inside it; the lines of a
    fenced block are part of ``material``, so one flattened-material check covers
    "inside one fenced block" and "elsewhere in the material" alike. Whitespace is
    collapsed on both sides; lines under CODE_LINE_MIN_CHARS are noise.
    """
    if not code or not material:
        return False
    code_lines = [
        re.sub(r"\s+", " ", ln.strip())
        for ln in code.splitlines()
        if len(ln.strip()) >= CODE_LINE_MIN_CHARS
    ]
    if not code_lines:
        return False
    flat_material = re.sub(r"\s+", " ", material)
    matched_lines = [ln for ln in code_lines if ln in flat_material]
    if len(matched_lines) / len(code_lines) < CODE_EVIDENCE_FRACTION:
        return False
    # D230 (T277): a lone `import os` / `return None` is not evidence for a 2-line slide.
    return (len(matched_lines) >= CODE_MIN_MATCHED_LINES
            or any(len(ln) >= CODE_SINGLE_LINE_MIN_CHARS for ln in matched_lines))


def quote_in_material(quote: str, material: str) -> bool:
    """True if all segments of the quote (split on …, …, or sentence ends) appear in material.

    D226 (T248): strict rule — every segment of the quote must be a normalised substring
    of the material. If strict fails, fallback to fuzzy: ≥90% of quote tokens appear in
    runs of ≥3 consecutive tokens from the material. The tolerant fallback handles
    near-verbatim quotes (e.g., dropped lead-ins, spliced sentences).
    """
    if not quote or not material:
        return False

    mat_norm = _norm_text(material)

    # Strict: split on …, …, sentence ends; each segment must be a normalised substring
    quote_segments = [
        _norm_text(x)
        for x in re.split(r"\.{2,}|…|(?<=[.!?])\s+", quote)
        if _norm_text(x)
    ]

    if not quote_segments:
        return False

    # Token-bounded: "ai" must not match inside "said", "rain" not inside "train"
    padded = f" {mat_norm} "
    if all(f" {seg} " in padded for seg in quote_segments):
        return True

    # Tolerant fallback: ≥90% of quote tokens in >=3-token runs
    quote_tokens = _norm_text(quote).split()
    if not quote_tokens:
        return False

    material_tokens = mat_norm.split()
    sm = SequenceMatcher(None, quote_tokens, material_tokens, autojunk=False)

    # Sum sizes of matching blocks with ≥3-token runs
    matching_tokens = sum(
        block.size
        for block in sm.get_matching_blocks()
        if block.size >= QUOTE_MIN_RUN_TOKENS
    )

    coverage = matching_tokens / len(quote_tokens)
    return coverage >= QUOTE_FUZZY_THRESHOLD


def chart_backed(values: list[dict], material: str) -> bool:
    """True if ≥2 series values (value or display field) appear in material numbers.

    D219 (T248): a chart has backing if at least 2 of its series' numeric values
    (either the `value` field or the `display` field) can be found in the material.
    """
    if not values or not material:
        return False

    mat_typed = typed_numbers_in(material)
    if not mat_typed:
        return False

    # Count how many values from the series can be found in material numbers
    hit_count = 0
    for item in values:
        if not isinstance(item, dict):
            continue

        # T277: a unit-bearing display ("65%") is the claim; only a unit-free one falls back to value.
        display = str(item.get("display") or "")
        fields = [display] if any(c not in _PLAIN_CLASSES for _, c in typed_numbers_in(display)) else [
            display, str(item.get("value") if item.get("value") is not None else "")]
        if any(f and figure_backed(f, mat_typed) for f in fields):
            hit_count += 1

    return hit_count >= CHART_MIN_SERIES


def kpi_tile_backed(tile: dict, material: str) -> bool:
    """True if tile value appears in material (as number or normalised substring).

    D226 (T248): for numeric values, check if any parsed number is in material numbers.
    For non-numeric (string) values, check if the normalised value is a substring.
    """
    if not tile or not material:
        return False

    value = str(tile.get("value") or "").strip()
    if not value:
        return False

    mat_norm = _norm_text(material)

    # Try to parse as number(s)
    if numbers_in(value):
        # T277: same unit class; a bare integer <= SMALL_INT_MAX needs a digit match
        return figure_backed(value, material)

    # Non-numeric: check if normalised value is a substring
    return f" {_norm_text(value)} " in f" {mat_norm} "


def slide_backed(slide: dict, material: str) -> bool:
    """The one evidence gate for a slide (T249; T251 reuses it, rule 8).

    Quote / code / chart / kpi need their payload traced to ``material`` (D219,
    D230); every other type is backed by construction.
    """
    kind = slide.get("type")
    if kind == "quote":
        return quote_in_material(slide.get("quote") or "", material)
    if kind == "code":
        return has_code_evidence(slide.get("code") or "", material)
    if kind == "chart":
        return chart_backed(slide.get("series") or [], material)
    if kind == "kpi":
        tiles = [t for t in (slide.get("tiles") or []) if isinstance(t, dict)]
        return bool(tiles) and all(kpi_tile_backed(t, material) for t in tiles)  # T277: no tiles = nothing backed
    if kind in COMPONENT_CHECKS:
        return not component_faults(slide, material)
    return True


# ---------------------------------------------------------------- component facts (T430)

#: Which facts of each component type must be traced to the source, as ``field path: check``.
#: ``*`` is every item of a list. A figure is any number in the text; a date is a ``when``; a name
#: is a product, pick or score word; a command must EQUAL a code span or a line of the source. A
#: readout's value, unit, maximum, word and direction are judged together (``_reading_faults``).
COMPONENT_CHECKS: dict[str, tuple[tuple[str, str], ...]] = {
    "step": (("instruction", "figures"), ("instruction", "support"), ("instruction", "prose_command"),
             ("tip", "figures"), ("tip", "prose_command"), ("cmd", "command"), ("path.*", "name")),
    "howto": (("needs.*", "name"), ("steps.*.do", "figures"), ("steps.*.do", "support"),
              ("steps.*.do", "prose_command"), ("steps.*.do", "option"), ("steps.*.cmd", "command"), ("done", "figures"),
              ("done", "support"), ("done", "prose_command")),
    "timeline": (("events.*.when", "date"), ("events.*.what", "figures"), ("events.*.what", "support")),
    "readout": (("reading.by", "name"), ("rows.*.v", "figures"), ("rows.*.v", "support"),
                ("note.text", "figures"), ("note.text", "support"), ("note.text", "prose_command")),
    "mythbust": (("pairs.*.myth", "myth"), ("pairs.*.fact", "figures"), ("pairs.*.fact", "support")),
    "changes": (("changes.*.before", "figures"), ("changes.*.after", "figures"),
                ("changes.*.before", "before"), ("changes.*.after", "paired")),
    "ifthen": (("rules.*.if", "figures"), ("rules.*.if", "support"), ("rules.*.then", "figures"),
               ("rules.*.then", "support"), ("rules.*.then", "prose_command"), ("rules.*.then", "negation")),
    "stairs": (("stages.*.detail", "figures"), ("stages.*.detail", "support")),
    "cycle": (("nodes.*.name", "support"), ("nodes.*.detail", "figures"), ("nodes.*.detail", "support")),
    "picks": (("picks.*.name", "name"), ("picks.*.what", "figures"), ("picks.*.what", "support"),
              ("picks.*.tag", "support")),
    "qa": (("pairs.*.a", "figures"), ("pairs.*.a", "support"), ("pairs.*.a", "negation")),
    "flow": (("steps.*.label", "support"),),  # only a loop (`repeat`): see component_faults
    "roadmap": (("lanes.*.label", "date"), ("lanes.*.items.*", "figures"), ("lanes.*.items.*", "support")),
}
#: A fact the slide can lose and still be true and drawable (a command, a unit, a maximum, a
#: direction, a score word, who rated it, a chip): removed and logged. Any other unbacked fact
#: sends the slide back to the model once; after that it is removed too (``strip_all``).
COMPONENT_DROPPABLE = frozenset({"cmd", "path", "needs", "max", "unit", "better", "word", "by", "tag"})
#: A claim of a pair that can be unbacked while its partner is true: when cutting the whole item
#: would leave the list under its minimum, only this field goes and the rest is shown as text.
COMPONENT_PAIRED = frozenset({"before", "after"})
#: A "before" that only says nothing was there ("Not supported", "No bot identity", "N/A"): the
#: source must state that absence in the sentence that names the item.
_ABSENT = re.compile(r"^(?:no|not|none|never|without|nothing|n a|na|nil)\b|n't\b")
#: Characters of model-written text a message back to the model may repeat (editorial).
QUOTED_MAX = 60
#: Editorial: share of a myth's content words the source must contain, in ONE sentence.
MYTH_OVERLAP = 0.6
#: Editorial: of an action's or claim's content words the source may lack one in this many
#: (rounded down): "Restart the device if required" is not in a patch advisory that never says to.
SUPPORT_MISSING = 3
#: From this many content words a claim may lack half of them (paraphrase gets more room).
SUPPORT_LONG = 4
#: A claim whose best source sentence shares this much of it is about that sentence (negation is compared).
SUPPORT_NEGATION = 0.5
#: Word stems are compared by this many leading letters ("click"/"clicking", "disable"/"disabled").
STEM = 5
#: Starts a fault that is an invented action: removing one is not a step lost.
INVENTED = "unsupported claim: "
#: A heading line is at most this long and does not end like a sentence.
HEADING_MAX = 60
_STOPWORDS = frozenset(
    "a an and are as at be by can do does for in is it not of on or that the their they this to was were will with "
    "you your use using used has have had get from into when if about also just".split())
#: The source must call it a myth: these words only, in the myth's sentence, in the heading above
#: it, or in a next sentence that starts That/This/It.
_MYTH_CUE = re.compile(r"\b(?:myths?|misconceptions?|debunk(?:ed|s)?|contrary to popular belief)\b", re.I)
_NEXT_REFERS = re.compile(r"^\s*(?:that|this|it)\b", re.I)
_PRONOUN_START = re.compile(r"^\s*(?:it|this|they)\b", re.I)
_BETTER_WORDS = r"(?:better|good|best)"
_DIRECTION_CUE = {
    "higher": re.compile(rf"\b(?:higher|more|bigger|larger)\b[^.]{{0,20}}\b{_BETTER_WORDS}\b"
                         rf"|\b{_BETTER_WORDS}\b[^.]{{0,10}}\bhigher\b", re.I),
    "lower": re.compile(rf"\b(?:lower|less|smaller|fewer)\b[^.]{{0,20}}\b{_BETTER_WORDS}\b"
                        rf"|\b{_BETTER_WORDS}\b[^.]{{0,10}}\blower\b", re.I),
}
#: Units that are one unit written two ways.
_UNIT_GROUPS = ({"ms", "millisecond", "milliseconds"}, {"s", "sec", "secs", "second", "seconds"},
                {"h", "hr", "hrs", "hour", "hours"}, {"min", "mins", "minute", "minutes"},
                {"gb", "gigabyte", "gigabytes"}, {"mb", "megabyte", "megabytes"}, {"usd", "dollar", "dollars"})

# Dates, in the source and on the slide, are read to one form (year, month, day) and compared.
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
          r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_SLASH_DATE = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b")
_NAMED_DATE = re.compile(
    rf"(?:\b{_DAY}(?: of)?\s+)?\b{_MONTH}\b\.?(?:\s+{_DAY}\b)?(?:,?\s+['’]?(\d{{4}}|\d\d)\b(?!:\d))?", re.I)
_QUARTER = re.compile(r"\bq([1-4])\b")
_NAMED_QUARTER = re.compile(r"\b(first|1st|second|2nd|third|3rd|fourth|4th) quarter\b")
_QUARTER_NO = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}


def quoted(text) -> str:
    """Model-written text repeated in a message to the model: bounded, one line, quoted."""
    return repr(str(text)[:QUOTED_MAX])


def _year(text: str | None) -> int | None:
    return None if not text else int(text) + (2000 if len(text) == 2 else 0)


def _scan_dates(text: str) -> tuple[list[list[tuple]], str]:
    """The dates in ``text``, each as its readings ``(year|None, month, day|None)`` (12/03/2026 is
    read both ways), and ``text`` without them. March 5th, 5 March, "the 5th of March" and
    2026-03-05 are one date; "March '26" is March 2026."""
    found: list[list[tuple]] = []

    def numeric(match, order):
        a, b, c = match.groups()
        year, pairs = (int(a), [(b, c)]) if order == "iso" else (int(c), [(a, b), (b, a)])
        found.append([(year, int(m) - 1, int(d)) for m, d in pairs if 1 <= int(m) <= 12 and 1 <= int(d) <= 31])
        return " "

    text = _ISO_DATE.sub(lambda m: numeric(m, "iso"), text)
    text = _SLASH_DATE.sub(lambda m: numeric(m, "slash"), text)

    def named(match):
        before, month, after, year = match.groups()
        day = before or after
        found.append([(_year(year), _MONTHS.index(month[:3].lower()), int(day) if day else None)])
        return " "

    text = _NAMED_DATE.sub(named, text)
    return [f for f in found if f], text


def _same_date(slide: tuple, source: tuple) -> bool:
    (y, m, d), (sy, sm, sd) = slide, source
    return m == sm and (d is None or d == sd) and (y is None or y == sy)


def _quarters(norm: str) -> frozenset:
    """"third quarter" and "Q3" are the same quarter."""
    return frozenset(int(q) for q in _QUARTER.findall(_NAMED_QUARTER.sub(
        lambda m: f"q{_QUARTER_NO[m.group(1)]}", norm)))


class _Sentence(NamedTuple):
    text: str
    numbers: frozenset  # its figures, typed
    words: frozenset
    heading: str  # the last heading line above it


class _Facts(NamedTuple):
    """The source, read once: its figures, its commands (code spans and whole lines), its
    sentences, its words, its dates and its quarters."""

    numbers: set
    commands: frozenset
    sentences: list
    padded: str
    words: frozenset
    dates: list
    quarters: frozenset
    flat: str  # the source on one line, without backticks
    denied: frozenset  # words the source only ever denies ("do not RESTART")
    denials: frozenset  # words it denies somewhere, up to three after the "no" ("without any DOWNTIME")


def _command_forms(material: str) -> frozenset:
    """Every text a source offers as a command: an inline code span, a line of a fenced block, or a
    whole line (a list marker or a "$ " prompt aside). A command is backed only if it EQUALS one,
    so `a && b` backs "a && b" and neither "a" nor "b"."""
    def norm(text: str) -> str:
        return re.sub(r"^(?:[$>#]|[-*]|\d+[.)])\s+", "", " ".join(text.split()))

    forms = {norm(m) for m in re.findall(r"`{1,3}([^`\n]{1,300})`{1,3}", material or "")}
    forms |= {norm(line) for line in (material or "").splitlines()}
    return frozenset(f for f in forms if f and not f.endswith("\\"))


#: A word right after one of these is denied ("do not restart"): it does not back an action.
_DENIERS = frozenset("not never no avoid without cannot cant can't dont don't doesnt doesn't wont won't stop".split())


def _live_words(norm: str) -> frozenset:
    """The words of ``norm`` that are said at least once without being denied."""
    tokens = norm.split()
    return frozenset(w for i, w in enumerate(tokens) if i == 0 or tokens[i - 1] not in _DENIERS)


def _denials(words: list[str]) -> frozenset:
    return frozenset(w for i, t in enumerate(words) if t in _DENIERS for w in words[i + 1: i + 4])


def _facts(material: str) -> _Facts:
    sentences, heading = [], ""
    for line in (re.sub(r"\s+", " ", raw).strip() for raw in (material or "").splitlines()):
        if not line:
            continue
        if len(line) <= HEADING_MAX and (line.startswith("#") or not line.endswith((".", "!", "?", ":"))):
            heading = line  # a short line is a heading AND a fact ("Accuracy: 41%")
        for text in re.split(r"(?<=[.!?])\s+", line):
            sentences.append(_Sentence(text, frozenset(typed_numbers_in(text)),
                                       frozenset(_norm_text(text).split()), heading))
    norm = _norm_text(material)
    return _Facts(typed_numbers_in(material), _command_forms(material), sentences, f" {norm} ",
                  _live_words(norm), _scan_dates(material or "")[0], _quarters(norm),
                  " ".join((material or "").replace("`", "").split()), frozenset(norm.split()) - _live_words(norm),
                  _denials(norm.split()))


def _unbacked(text: str, numbers) -> list[str]:
    """The figures in ``text`` no number in ``numbers`` backs. A number WORD ("one", "no one",
    "two-factor") is prose, not a figure."""
    return sorted(number_text(v) for v, c in typed_numbers_in(text)
                  if c not in ("word", "raw_mag") and not _token_backed(v, c, numbers))


def _date_fault(text: str, facts: _Facts) -> str | None:
    dates, rest = _scan_dates(text)
    for readings in dates:
        if not any(_same_date(r, s) for r in readings for known in facts.dates for s in known):
            return f"the date in {quoted(text)} is not in the source"
    if (missing := _quarters(_norm_text(text)) - facts.quarters):
        return f"quarter(s) {sorted(missing)} are not in the source"
    bad = _unbacked(rest, facts.numbers)
    return f"figure(s) {', '.join(bad)} are not in the source" if bad else None


def _command_fault(text: str, facts: _Facts) -> str | None:
    """A command must EQUAL a code span, a fenced line or a whole line of the source (``_command_forms``
    never offers one that ends in a backslash): no prose matching, since a cut command is dangerous."""
    command = re.sub(r"^[$>#]\s+", "", " ".join(text.strip().strip("`").split()))
    if command and command in facts.commands:
        return None
    return f"command {quoted(text)} is not in the source as a whole code span or line"


def _name_fault(text: str, facts: _Facts) -> str | None:
    clipped = text.endswith("…")  # a name cut at its cap is checked by its start
    norm = _norm_text(text[:-1] if clipped else text)
    if norm and (f" {norm}" if clipped else f" {norm} ") not in facts.padded:
        return f"{quoted(text)} is not in the source"
    return None


def _same_word(a: str, b: str) -> bool:
    """One word in two endings ("edit"/"edits", "disable"/"disabled"); a shared 5-letter start is
    checked by ``_covered``."""
    return a + "s" == b or b + "s" == a or (
        min(len(a), len(b)) >= 4 and abs(len(a) - len(b)) <= 3 and (a.startswith(b) or b.startswith(a)))


def _covered(text: str, source_words, denials=None) -> tuple[int, int]:
    """(content words of ``text`` the source has, content words of ``text``): stopwords out, a word
    and its ending-varied form the same."""
    tokens = _norm_text(text).split()
    have = total = 0
    for i, w in enumerate(tokens):
        denied = i > 0 and tokens[i - 1] in _DENIERS
        if w in _STOPWORDS or len(w) <= 2 or (denied and w == "one"):  # "no one" names nobody
            continue
        # "No downtime" is a claim: the source must deny the same word.
        known = denials if denied and denials is not None else source_words
        total += 1
        have += any(w[:STEM] == k[:STEM] or _same_word(w, k) for k in known)
    return have, total


def _overlap(text: str, source_words) -> float:
    """The share of ``text``'s content words the source has."""
    have, total = _covered(text, source_words)
    return have / total if total else 1.0


def _supported(text: str, source_words, denials=None) -> bool:
    """A short claim (up to 2 content words) needs them all ("Summon the reviewer" is not "reviewers
    praised"), a longer one may lack a third of them, from four words on half."""
    have, total = _covered(text, source_words, denials)
    return total - have <= (total // 2 if total >= SUPPORT_LONG else total // SUPPORT_MISSING)


#: "You run X" asks who a rule is for: the claim is X.
_WHO = re.compile(r"^(?:if )?you(?:'re| are)? (?:run|running|use|using|have) (?=\S)")
_UPDATE_VERBS = frozenset({"update", "upgrade", "patch"})
_UPDATE_TO = re.compile(r"(?:update|upgrade|patch) to (?:version )?v?(\d+(?:\.\d+)+)(?: or (?:later|newer|above|higher))?\.?", re.I)


def _updates_to_fix(text: str, facts: _Facts) -> bool:
    """"Update to 2.14.15 or later" says what "fixed in version 2.14.15" says, unless the source
    also tells readers not to update."""
    if not (m := _UPDATE_TO.fullmatch(text.strip())) or _UPDATE_VERBS & facts.denials:
        return False
    fix = re.compile(rf"(?<!not )(?:fixed|patched|resolved|addressed) (?:in|by|with) (?:version )?v?{re.escape(m[1])}(?!\.?\d)", re.I)
    return bool(fix.search(facts.flat))


def _support_fault(text: str, facts: _Facts) -> str | None:
    """An action the source never mentions ("Restart the device if required") is invented, and so
    is one whose verb the source only denies ("do not restart")."""
    tokens = _norm_text(text).split()  # the verb: its first content word, unless the text denies it itself
    first = next((w for i, w in enumerate(tokens)
                  if (i == 0 or tokens[i - 1] not in _DENIERS) and w not in _STOPWORDS and len(w) > 2), "")
    claim = _WHO.sub("", _norm_text(text))
    if (not _supported(claim, facts.words, facts.denials) or first in facts.denied) and not _updates_to_fix(text, facts):
        return f"{INVENTED}{quoted(text)} is not supported by the source"
    return None


def _names_item(item: str, words) -> bool:
    """The sentence is about the item: most of its words, or its first content word ("Pro" of "Pro price")."""
    first = next((w for w in _norm_text(item).split() if w not in _STOPWORDS and len(w) > 2), "")
    return _overlap(item, words) >= MYTH_OVERLAP or bool(first and _covered(first, words)[0])


def _paired_fault(text: str, facts: _Facts, item: str) -> str | None:
    """One side of a change: apart from the item's own words, its content words must be said of the
    item, in a sentence that names it (or the one next to it that starts It/This/They)."""
    own = {w[:STEM] for w in _norm_text(item).split()}
    rest = " ".join(w for w in _norm_text(text).split() if w[:STEM] not in own)
    if not [w for w in rest.split() if w not in _STOPWORDS and len(w) > 2]:
        return None
    for i, sentence in enumerate(facts.sentences):
        if not _names_item(item, sentence.words):
            continue
        words, after = set(sentence.words), facts.sentences[i + 1:i + 2]
        if after and _PRONOUN_START.match(after[0].text):
            words |= after[0].words
        if _supported(rest, words):
            return None
    return f"{INVENTED}{quoted(text)} is not said of {quoted(item)} in the source"


def _before_fault(text: str, facts: _Facts, item: str) -> str | None:
    """A "before" is the source's own words; one that only says "not there" counts when the source
    says that of the item, in the sentence that names it."""
    if not _ABSENT.search(_norm_text(text)):
        return _paired_fault(text, facts, item)
    for sentence in facts.sentences:
        if _names_item(item, sentence.words) and any(_ABSENT.search(w) for w in sentence.words):
            return None
    return f"{INVENTED}{quoted(text)}: the source does not say it of {quoted(item)}"


#: Tools nobody mistakes for a word: with an argument after them anywhere in an action, it is a command.
_TOOLS = frozenset("npm npx pip pip3 uv brew apt apt-get curl wget sudo docker git kubectl rm chmod chown "
                   "powershell yarn pnpm cargo ollama winget".split())
#: Words that are also ordinary English ("make a list"): a command only at the start or after run/type/enter.
_ORDINARY = frozenset("make kill go cut mv cp cat sh bash python python3 node".split())
_RUN_VERBS = frozenset("run use type enter execute call launch".split())
#: Words that end a command in prose: the next word is not an argument.
_CLOSERS = _STOPWORDS | frozenset("first next then now again afterwards later too".split())
_FLAG = re.compile(r"^--?[A-Za-z][\w-]*(?:=\S*)?$")
_PATH = re.compile(r"^[~.]{0,2}/?[\w.@-]+(?:/[\w.@-]+)+/?$|^/[\w.@-]+/?$")
_NOT_PATHS = frozenset({"and/or", "yes/no", "he/she", "w/o", "n/a", "either/or", "his/her", "24/7", "i/o", "on/off"})
_JOINERS = frozenset({"|", "&&", "||", ";"})


def _command_start(tokens: list[str]) -> int | None:
    """Where a command begins in an action's words: a backtick, a pipe or flag (from the word before),
    a path, a known tool with an argument after it, or an ordinary word that is a tool at the start
    ("Run make build"); None for plain prose."""
    for i, tok in enumerate(tokens):
        bare = tok.rstrip(".,;:!?)")
        if "`" in tok:
            return i
        if tok in _JOINERS or _FLAG.match(bare):
            return max(i - 1, 0)
        if "/" in bare and re.search(r"[A-Za-z]", bare) and bare.lower() not in _NOT_PATHS and "://" not in bare \
                and _PATH.match(bare):
            return i
        argument = i + 1 < len(tokens) and tokens[i + 1].rstrip(".,;:!?)").lower() not in _CLOSERS
        if argument and (bare in _TOOLS or (bare in _ORDINARY and (i == 0 or (i == 1 and tokens[0].lower() in _RUN_VERBS)))):
            return i
    return None


def _run_in(tail: str, facts: _Facts) -> bool:
    """``tail`` is a whole run of the source that ends where its command ends: not inside a longer
    word or path, and not followed by another argument, a flag or a pipe."""
    flat, low = facts.flat.lower(), tail.lower()
    at = flat.find(low)
    while at != -1:
        end = at + len(low)
        before, rest = flat[at - 1:at], flat[end:]
        next_word = rest.split()[0].rstrip(".,;:!?)\"'") if rest.split() else ""
        ends = (not rest or (rest[0] in ".,;:!?)\"'" and not (rest[0] == "." and rest[1:2].isalnum()))
                or (rest[0] == " " and (not next_word or next_word in _CLOSERS)))
        if (not before or not re.match(r"[\w/\\.~$@-]", before)) and ends:
            return True
        at = flat.find(low, at + 1)
    return False


def _prose_command_fault(text: str, facts: _Facts) -> str | None:
    """A command hidden in an action's words must be in the source as written, from its tool on:
    a whole code span or line, or a whole run of it that is not the front of a longer command."""
    tokens = text.split()
    start = _command_start(tokens)
    if start is None:
        return None
    tail = " ".join(tokens[start:]).replace("`", "").strip().rstrip(".,;:!?)").strip()
    norm = " ".join(tail.split())
    if norm in facts.commands:
        return None
    if _run_in(norm, facts):
        return None
    return f"{INVENTED}the command {quoted(norm)} is not in the source as written"


def _negated(norm: str) -> bool:
    return any(t in _DENIERS or t.endswith("n't") for t in norm.split())


def _negation_fault(text: str, facts: _Facts) -> str | None:
    """"You are not affected" against a source that says affected, and the reverse: the claim is about
    the source sentence it matches best, and must not turn it round."""
    best = max(facts.sentences, key=lambda s: _overlap(text, s.words), default=None)
    if best and _overlap(text, best.words) >= SUPPORT_NEGATION and _negated(_norm_text(text)) != _negated(_norm_text(best.text)):
        return f"{INVENTED}{quoted(text)} turns round what the source says"
    return None


def _option_fault(text: str, facts: _Facts) -> str | None:
    """"Or migrate the server" is another way, not the next step of this one."""
    return f"{quoted(text)} is an alternative, not a step: one procedure only" if re.match(
        r"(?:or|alternatively|otherwise)\b", text.strip(), re.I) else None


def _myth_fault(text: str, facts: _Facts) -> str | None:
    """The source must say the myth (most of its words in ONE sentence) and call it a myth: a cue
    word in that sentence, in the heading above it, or in a next sentence starting That/This/It."""
    for i, sentence in enumerate(facts.sentences):
        if _overlap(text, sentence.words) >= MYTH_OVERLAP:
            after = facts.sentences[i + 1].text if i + 1 < len(facts.sentences) else ""
            if _MYTH_CUE.search(f"{sentence.text} {sentence.heading}") or (
                    _NEXT_REFERS.match(after) and _MYTH_CUE.search(after)):
                return None
    return f"the source does not call {quoted(text)} a myth"


def _unit_in(unit: str, sentence: _Sentence) -> bool:
    """Every word of the unit is in the sentence, as written or as an equivalent ("hrs" for "hours")."""
    return all(any(alt in sentence.words for alt in next((g for g in _UNIT_GROUPS if w in g), {w}))
               for w in _norm_text(unit).split())


def _says_word(sentence: _Sentence, word: str) -> bool:
    """The sentence says ``word`` and does not deny it ("not good")."""
    norm = _norm_text(sentence.text)
    return f" {word} " in f" {norm} " and not re.search(
        rf"\b(?:not|never|no|\w+n't)\b(?: \w+){{0,2}} {re.escape(word)}\b", norm)


#: A percentage is a LEVEL only where the sentence says so: "is/was/at/reached/scored/hit/has 41%",
#: "fell TO 4%", "Accuracy: 41%". Anything else ("an 80% drop", "saves 60%", "12% faster") is not one.
_LEVEL_BEFORE = frozenset("is was are were at reached scored hit has had reads stands stood".split())
_CHANGE_AFTER = frozenset("more less faster slower higher lower better worse fewer cheaper smaller larger bigger "
                          "greater quicker".split())
_FILLERS = frozenset("now just only about around roughly still currently already also".split())
_CHANGE_VERBS = frozenset("fell dropped rose fall drop rise climbed jumped declined grew increased decreased "
                          "improved".split())
#: A sentence that speaks of a change ("Errors: 80% drop", "the gain was 12%"), or a signed figure.
_CHANGE_NOUN = re.compile(r"\b(?:drop|reduction|increase|decrease|saving|gain|cut|decline|growth|improvement|hike|jump"
                          r"|discount)s?\b|\b(?:off|up|down)\b(?! from \d)", re.I)
_SIGNS = "+-\u2212\u2013"


def _is_level(reading: dict, facts: _Facts) -> bool:
    """False for a percentage the source does not state as a level: it is then shown with no verdict."""
    if reading.get("value") is None or reading.get("unit") != PERCENT:
        return True
    shown, seen = number_text(reading["value"]), False
    for sentence in facts.sentences:
        change = _CHANGE_NOUN.search(sentence.text)
        for m in re.finditer(rf"(?<![\d.]){re.escape(shown)}\s*%", sentence.text):
            before = re.findall(r"[\w']+|:", sentence.text[:m.start()].lower())
            while before and before[-1] in _FILLERS:
                before.pop()
            after = re.findall(r"[\w']+", sentence.text[m.end():].lower())[:1]
            last = before[-1] if before else ""
            level = last in _LEVEL_BEFORE or last == ":" or (last == "to" and before[-2:-1] and before[-2] in _CHANGE_VERBS)
            if not level or (after and after[0] in _CHANGE_AFTER) or sentence.text[:m.start()][-1:] in tuple(_SIGNS) \
                    or (last != "to" and change):
                return False
            seen = True
    return seen


def _reading_faults(slide: dict, facts: _Facts) -> list[tuple[tuple, str]]:
    """A reading's value, unit, maximum, word and direction, judged TOGETHER: the value (as a
    percentage when the unit is %, also as "85 out of 100") in some sentence, and the unit,
    maximum and word in that same sentence. A direction the measure's name decides is not asked of
    the source; otherwise a cue ("higher accuracy is better") must be in a sentence naming the measure."""
    reading = slide.get("reading")
    if not isinstance(reading, dict):
        return []
    label = {w for w in _norm_text(str(reading.get("label") or "")).split() if w not in _STOPWORDS and len(w) > 2}
    value, unit = reading.get("value"), str(reading.get("unit") or "")
    percent = unit == PERCENT
    faults = []
    if value is None:
        about = [s for s in facts.sentences if label & s.words]
    else:
        shown = number_text(value)
        out_of_100 = re.compile(rf"\b{re.escape(shown)}\s*(?:/|out of)\s*100\b")

        def states(sentence: _Sentence) -> bool:
            if percent:
                return not _unbacked(f"{shown}%", sentence.numbers) or bool(out_of_100.search(sentence.text))
            return not _unbacked(shown, sentence.numbers)

        about = [s for s in facts.sentences if states(s)]
        if not about:
            faults.append((("reading", "value"), f"{shown}{PERCENT if percent else ''} is not stated as such in one sentence"))
    if unit and not percent and about and not any(_unit_in(unit, s) for s in about):
        faults.append((("reading", "unit"), f"the unit {quoted(unit)} is not in the sentence of the value"))
    if reading.get("max") is not None and not any(not _unbacked(number_text(reading["max"]), s.numbers) for s in about):
        faults.append((("reading", "max"), "the maximum is not in the sentence of the value"))
    word = _norm_text(str(reading.get("word") or ""))
    if word and not any(_says_word(s, word) for s in about):
        faults.append((("reading", "word"), f"{quoted(reading['word'])} is not said in the sentence of the value"))
    better = reading.get("better")
    if better in _DIRECTION_CUE and better != measure_direction(reading.get("label")) and not any(
            label & s.words and _DIRECTION_CUE[better].search(s.text) for s in facts.sentences):
        faults.append((("reading", "better"), f"the source does not say {better} is better for this measure"))
    return faults


_FAULT = {"date": _date_fault, "command": _command_fault, "name": _name_fault, "myth": _myth_fault,
          "support": _support_fault, "prose_command": _prose_command_fault, "negation": _negation_fault,
          "option": _option_fault}


def _fact_fault(check: str, value, facts: _Facts, parent: dict | None = None) -> str | None:
    """Why ``value`` is not in the source, or None when it is (or cannot be told)."""
    text = number_text(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)
    if check == "figures":
        bad = _unbacked(text, facts.numbers)
        return f"figure(s) {', '.join(bad)} are not in the source" if bad else None
    if check in ("before", "paired"):
        return (_before_fault if check == "before" else _paired_fault)(text, facts, str((parent or {}).get("item") or ""))
    return _FAULT[check](text, facts)


def _at(value, parts: list[str], path: tuple = ()):
    """(path, value) for every place ``parts`` (``a.*.b``) reaches in ``value``."""
    if not parts:
        yield path, value
    elif parts[0] == "*":
        if isinstance(value, list):
            for i, item in enumerate(value):
                yield from _at(item, parts[1:], (*path, i))
    elif isinstance(value, dict) and parts[0] in value:
        yield from _at(value[parts[0]], parts[1:], (*path, parts[0]))


def _parent(slide: dict, path: tuple) -> dict | None:
    """The object holding the fact at ``path``."""
    node = slide
    for step in path[:-1]:
        node = node[step]
    return node if isinstance(node, dict) else None


def _backed_by_command(check: str, parent: dict | None, facts: _Facts) -> bool:
    """A step whose command the source states is supported, whatever its wording."""
    return check == "support" and bool((parent or {}).get("cmd")) and _command_fault(parent["cmd"], facts) is None


def component_faults(slide: dict, material: str | _Facts) -> list[tuple[tuple, str]]:
    """``(path, reason)`` for every fact of a component slide the source does not back."""
    facts = material if isinstance(material, _Facts) else _facts(material)
    if slide.get("type") == "flow" and str(slide.get("repeat")).lower() != "true":
        return []
    found = [
        (path, reason)
        for pattern, check in COMPONENT_CHECKS.get(slide.get("type"), ())
        for path, value in _at(slide, pattern.split("."))
        if value not in (None, "") and not _backed_by_command(check, _parent(slide, path), facts)
        and (reason := _fact_fault(check, value, facts, _parent(slide, path)))
    ]
    return found + (_reading_faults(slide, facts) if slide.get("type") == "readout" else [])


def _remove(slide: dict, path: tuple) -> None:
    """Delete the field (or list item) at ``path``; a list emptied this way goes too."""
    parent = slide
    for step in path[:-1]:
        parent = parent[step]
    del parent[path[-1]]
    if isinstance(parent, list) and not parent:
        _remove(slide, path[:-1])


def _list_at(slide: dict, path: tuple) -> list:
    node = slide
    for step in path:
        node = node[step]
    return node


def recount_headline(headline: str, was: int, now: int) -> str:
    """``headline`` with the one count that says ``was`` saying ``now``; as it was when there is not
    exactly one such number (never a guess)."""
    if was == now or headline_counts(headline).count(was) != 1:
        return headline
    return HEADLINE_COUNT_RE.sub(lambda m: str(now) if m.group(1) == str(was) else m.group(0), headline)


#: The list whose parts ARE the procedure or loop: losing one is said ("partial"), never a shorter whole.
COMPONENT_PARTS = {"howto": "steps", "cycle": "nodes", "stairs": "stages", "flow": "steps"}
_COUNTED = {**COMPONENT_COUNT_FIELD, "flow": "steps"}


def _decide(slide: dict, faults: list, strip_all: bool) -> tuple[set, set, list[str]]:
    """Once per item: the field paths to remove, the list items to remove, and the problems left for
    the composer. Faults of one item are weighed together; a pair (before/after) that would leave
    its list under the minimum loses only its unbacked side."""
    fields, items, problems = set(), {}, []
    for path, reason in faults:
        field = next(x for x in reversed(path) if isinstance(x, str))
        where = ".".join(map(str, path))
        droppable = field in COMPONENT_DROPPABLE or (field == "label" and slide["type"] == "roadmap")
        if not (droppable or strip_all):
            problems.append(f"the {slide['type']} slide {quoted(slide.get('headline'))} ({where}): {reason}")
            continue
        log.warning("%s slide %s: %s removed, %s", slide["type"], quoted(slide.get("headline")), where, reason)
        ints = [i for i, x in enumerate(path) if isinstance(x, int)]
        if droppable or not ints:
            fields.add(path)
        else:
            items.setdefault(path[: ints[-1] + 1], []).append(path)
    lists: dict[tuple, list] = {}
    for item in items:
        lists.setdefault(item[:-1], []).append(item)
    for where, group in lists.items():
        paired = all(path[-1] in COMPONENT_PAIRED for item in group for path in items[item])
        if paired and len(_list_at(slide, where)) - len(group) < MIN_ITEMS.get((slide["type"], str(where[-1])), 1):
            fields |= {path for item in group for path in items.pop(item)}  # keep the rows, lose the sides
    return fields, set(items), problems


def back_components(slides: list[dict], material: str, strip_all: bool = False) -> tuple[list[dict], dict[int, list[str]]]:
    """The deck with every unbacked DROPPABLE component fact removed (logged), and
    ``{id(slide): problems}`` (the slides of the returned deck) for slides still carrying an unbacked
    fact that is not droppable. Keyed by identity: positions change when slides are replaced.
    ``strip_all`` (the composer has had its one chance) removes those facts too, a whole list
    item at a time, and reports nothing: what remains is settled as plain text.

    Component slides are checked against ``material``; every other slide is returned as it was."""
    facts = _facts(material)
    out, bad = [], {}
    for slide in slides:
        if slide.get("type") == "readout" and isinstance(slide.get("reading"), dict) and not _is_level(slide["reading"], facts):
            slide = {**slide, "reading": {k: v for k, v in slide["reading"].items() if k != "better"}}  # no verdict
        faults = component_faults(slide, facts)
        if not faults:
            out.append(slide)
            continue
        fixed = copy.deepcopy(slide)
        fields, items, problems = _decide(slide, faults, strip_all)
        part = COMPONENT_PARTS.get(slide["type"])
        for path in sorted(fields, reverse=True, key=lambda p: tuple(str(x).zfill(6) for x in p)):
            if path[-1] == "label" and slide["type"] == "roadmap":  # a lane is named after its key instead
                fixed["lanes"][path[1]]["label"] = fixed["lanes"][path[1]]["key"].capitalize()
            elif not any(path[: len(item)] == item for item in items):  # not inside an item that goes whole
                _remove(fixed, path)
        for item in sorted((i for i in items if not any(i[: len(o)] == o and i != o for o in items)), reverse=True):
            _remove(fixed, item)
        if part:  # a procedure or loop that lost a step, a command or a node says so
            fixed["_lost"] = fixed.get("_lost", 0) + sum(p[0] == part for p in (*items, *fields))
        field = _COUNTED.get(slide["type"])
        if field and field in slide and field in fixed and not fixed.get("_lost"):  # "4 steps (partial)" stays 4
            fixed["headline"] = recount_headline(fixed.get("headline", ""), len(slide[field]), len(fixed[field]))
        out.append(fixed)
        if problems:
            bad[id(fixed)] = problems
    return out, bad
