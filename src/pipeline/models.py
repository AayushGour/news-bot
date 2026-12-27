"""Domain types and the pipeline state machine vocabulary."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Status(StrEnum):
    INGESTED = "ingested"
    TRIAGED = "triaged"
    EXTRACTED = "extracted"
    RESEARCHED = "researched"
    SYNTHESIZED = "synthesized"
    COMPOSED = "composed"
    RENDERED = "rendered"
    AWAITING_APPROVAL = "awaiting_approval"
    #: The pipeline asked the operator a question and is waiting for the answer.
    NEEDS_INPUT = "needs_input"
    #: The operator asked for a targeted edit of the awaiting deck (D248). The
    #: worker runs ``stages/revise.py`` on it. Operator-entered, like APPROVED;
    #: not a requeue target.
    REVISION_REQUESTED = "revision_requested"
    #: The revise plan holds a destructive action (remove a slide, rebuild the
    #: deck) and waits for the operator's Yes/No (U6/D269). A human gate: only
    #: ``revision.request.confirm_revision`` moves it.
    REVISION_CONFIRM = "revision_confirm"
    APPROVED = "approved"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    # terminals
    DROPPED = "dropped"
    REJECTED = "rejected"
    FAILED = "failed"


#: Statuses from which nothing further happens, ever.
TERMINAL: frozenset[Status] = frozenset(
    {Status.PUBLISHED, Status.DROPPED, Status.REJECTED, Status.FAILED}
)

#: Statuses the worker must never advance.
#:
#: ``AWAITING_APPROVAL`` is terminal *for the worker only* — the approval bot is
#: the sole thing that moves an item out of it. Keeping it here rather than
#: relying on a check inside the worker means the human gate is enforced by the
#: state machine itself and cannot be lost to a future refactor.
#: ``NEEDS_INPUT`` joins the human gate: an item waiting on an answer must not
#: be advanced by anything except the operator's reply, for the same reason
#: ``AWAITING_APPROVAL`` must not — a stage that could move it would be able to
#: publish work the human never saw.
#: ``REVISION_CONFIRM`` is the same kind of gate: a plan that deletes slides must
#: not run until the operator has said Yes (a dedicated status, rather than a flag
#: the worker has to remember to skip, is what makes that structural).
WORKER_HALTS: frozenset[Status] = TERMINAL | frozenset(
    {Status.AWAITING_APPROVAL, Status.NEEDS_INPUT, Status.REVISION_CONFIRM}
)


@dataclass(slots=True)
class ResearchNote:
    question: str
    claim: str
    detail: str
    confidence: str
    sources: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "question": self.question,
            "claim": self.claim,
            "detail": self.detail,
            "confidence": self.confidence,
            "sources": list(self.sources),
        }

    @classmethod
    def from_dict(cls, d: dict) -> ResearchNote:
        return cls(
            question=d.get("question", ""),
            claim=d.get("claim", ""),
            detail=d.get("detail", ""),
            confidence=d.get("confidence", "low"),
            sources=list(d.get("sources", [])),
        )


@dataclass(slots=True)
class Item:
    id: int
    source: str  # 'channel' | 'dm'
    status: Status

    source_chat_id: int | None = None
    source_msg_id: int | None = None
    created_at: str | None = None
    #: When the item last changed status. A real column that was never on the
    #: dataclass, so anything reading it off an Item — rather than straight out
    #: of SQL — raised AttributeError.
    status_updated_at: str | None = None

    raw_text: str = ""
    raw_media_paths: list[str] = field(default_factory=list)

    #: Higher runs sooner. 0 is the default, so an untouched queue stays
    #: oldest-first exactly as before.
    priority: int = 0
    attempts: int = 0
    next_attempt_at: str | None = None
    last_error: str | None = None

    triage_score: int | None = None
    triage_reason: str | None = None

    extracted: dict = field(default_factory=dict)
    #: Which part of a long video this item is: {parent, part, of, start, end, title}.
    #: None for everything else. Survives every requeue: it says what the item IS.
    series: dict | None = None
    research: list[dict] = field(default_factory=list)
    #: The distinct things the request asked for, as the planner split them.
    #: Checked against the research notes, then again against the slides.
    clauses: list[str] = field(default_factory=list)
    #: Parts of the request research could not answer. Carried into compose so
    #: a partial deck states its limit, rather than presenting the pipeline's
    #: own failure to find something as evidence that it does not exist.
    gaps: list[str] = field(default_factory=list)
    brief: str | None = None
    slides: list[dict] = field(default_factory=list)
    caption: str | None = None
    regen_note: str | None = None
    #: The COMPOSER's pick for the story, not the theme that was rendered: a
    #: THEME setting or ``theme_pin`` overrides it at render time (T283, D256;
    #: see ``render.wanted_theme``). Nothing reads it as 'what shipped'.
    theme: str | None = None
    #: "news" (verify a claim) or "list" (enumerate N things).
    intent: str | None = None
    #: What the pipeline asked the operator, when it could not proceed alone.
    question: str | None = None
    #: Telegram message id of the question, so a swipe-reply identifies which
    #: item an answer belongs to when several are waiting at once.
    question_msg_id: int | None = None
    #: The operator's answer, fed back into the stage that asked.
    answer: str | None = None
    #: 0-100 confidence in the researched material. Below the threshold the
    #: operator is asked rather than a thin post being generated.
    confidence: int | None = None
    #: Which status to resume from once the question is answered.
    resume_status: str | None = None

    rendered_paths: list[str] = field(default_factory=list)
    media_urls: list[str] = field(default_factory=list)
    #: Advisory pre-render verification record, holds verification metadata.
    #: Cleared by requeue.py's SYNTHESIZED entry and by earlier targets.
    verification: dict | None = None
    #: Integrity record: dropped slides and values, reason codes, fail-open notes.
    #: Shape: {dropped:[{slide_type,reason}], urls_dropped:int, values_dropped:int, fail_open_notes:int, forced_post:bool,
    #: trimmed_slides:[1-based slide numbers the worker shortened to fit]}
    #: Today only trimmed_slides is written; compose and requeue clear the column.
    integrity: dict | None = None
    #: Pending operator request for agentic revision. JSON structure is caller-defined.
    revision_request: dict | None = None
    #: Run history for agentic revision. Shape: {v:1, runs:[...]}.
    revision: dict | None = None
    #: Operator's per-item theme preference (plain text, not JSON).
    theme_pin: str | None = None
    #: The theme the deck was actually rendered with (T358) -- unlike ``theme``,
    #: which is only the composer's suggestion. Cleared with the render output.
    rendered_theme: str | None = None

    approval_msg_id: int | None = None
    ig_child_ids: list[str] = field(default_factory=list)
    ig_carousel_id: str | None = None
    ig_post_id: str | None = None
    #: Append-only history of every publication, newest last. Survives a
    #: requeue so the dashboard can say "this is already on the account".
    publish_log: list = field(default_factory=list)
    published_at: str | None = None

    @property
    def source_domains(self) -> list[str]:
        """Distinct domains that fed the research, for the approval preview.

        This is what gives the operator a chance to spot a relevance failure
        before it reaches Instagram.
        """
        from urllib.parse import urlparse

        seen: list[str] = []
        for note in self.research:
            for url in note.get("sources", []):
                host = urlparse(url).netloc
                if host and host not in seen:
                    seen.append(host)
        return seen
