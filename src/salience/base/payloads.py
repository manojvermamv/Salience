"""Shared payload types for the base contract.

These describe JSON the base stores (a cycle's `data`, an approval's subject), so the keys one module
writes and another reads are checked statically. They change no stored shape.
"""

from collections.abc import Mapping
from typing import Any, Literal, NotRequired, TypedDict, cast, final

ClaimLabel = Literal["confirmed", "one_source", "disputed", "not_checked"]
_LABELS = frozenset({"confirmed", "one_source", "disputed", "not_checked"})
JobKey = Literal["research_job_id", "creative_job_id", "publication_job_id"]
HaltableStage = Literal["research", "creative", "publication"]


class ClaimProof(TypedDict, total=False):
    """Where a claim's words are and how well other sources bear it out. A claim from before claims had a proof has
    none of these."""

    label: ClaimLabel
    quote: str  # the exact words in the article
    said_by: str  # who published them
    published: str | None  # ISO time
    address: str


class Contradiction(TypedDict):
    """A source that says the opposite of a claim, and with which words."""

    publisher: str
    address: str
    words: str


class NamedArticle(TypedDict):
    """An article, by who published it and where it is."""

    publisher: str
    address: str


class DisputedClaim(TypedDict):
    """A claim that sources disagree about, for a person to read. Nobody can keep it."""

    text: str
    said_by: str
    published: str | None
    address: str
    contradicted_by: list[Contradiction]


class ClaimView(ClaimProof):
    """A claim awaiting review, with its evidence counts."""

    claim_id: str
    text: str
    supporting: int
    contradicting: int
    previously_reviewed_by: NotRequired[str | None]
    sources_say: NotRequired[str]  # what the proof means, as a sentence
    not_compared_with: NotRequired[list[NamedArticle]]  # what a person should read before keeping the claim


class ClaimRecord(ClaimProof):
    """A claim as stored now: its status ("unverified", "verified", "rejected" or "contradicted"), who verified
    it when it is verified (None otherwise, and when the research step verified it), and its real evidence
    counts."""

    claim_id: str
    text: str
    verification_status: str
    reviewed_by: str | None
    supporting: int
    contradicting: int
    compared: NotRequired[bool]  # False when there were other sources, and nobody could tell what they say of it
    blames: NotRequired[bool]  # it may say that somebody did something wrong, so only a person may keep it
    partly_compared: NotRequired[bool]  # another article says something close to it that nobody could compare
    not_compared_with: NotRequired[list[NamedArticle]]  # those articles
    contradicted_by: NotRequired[list[Contradiction]]


class CycleData(TypedDict, total=False):
    """What a cycle remembers between steps: the cycle's stored `data`. Every key may be missing.

    Cycles saved before the brief was written from the checked claims may also hold `brief_job_id`; nothing reads it.
    """

    attempts: dict[str, int]  # resumes used, per stage
    research_job_id: str
    creative_job_id: str
    publication_job_id: str
    stage_started_at: str  # ISO time the current stage's run started
    held_reason: str  # the sentence the cycle was held with
    halt_requested_at: str  # ISO time a research, creative or publishing run was asked to stop
    halted_stage: HaltableStage  # whose run that was
    halt_failed: bool  # asking it to stop failed, so it may still be running
    opportunity_id: str
    first_brief_id: str | None
    brief_id: str
    ready_package_id: str | None  # None when the creative step produced no package
    publish_approval_id: str
    used_approval_ids: list[str]  # approvals whose decision was already applied
    cycle_budget_id: str  # the cycle's own budget, when it may spend


@final
class EvidenceSubject(TypedDict):
    """What is checked at the evidence gate. `disputed` is only there to be read: a decision does not touch it."""

    claims: list[ClaimView]
    disputed: NotRequired[list[DisputedClaim]]


@final
class CreateSubject(TypedDict):
    """What is allowed at the create gate. A spending cycle names its own budget and that budget's limit."""

    brief_id: str
    dry_run: bool
    max_cycle_spend_micros: int
    cycle_budget_id: NotRequired[str]
    cycle_limit_micros: NotRequired[int]


@final
class PublishSubject(TypedDict):
    """What is allowed at the publish gate."""

    ready_package_id: str
    publisher_account_id: str
    platform: str
    destination: str
    locale: str
    territory: str
    visibility: str
    capability_profile_version: int


Subject = EvidenceSubject | CreateSubject | PublishSubject
Detail = dict[str, Any]


def subject_claims(subject: Subject) -> list[ClaimView]:
    """The claims an evidence request lists; a request at another gate lists none."""
    return subject["claims"] if "claims" in subject else []


class ReadProof(ClaimProof, total=False):
    """A stored proof as a `ClaimRecord` has it."""

    compared: bool
    blames: bool
    partly_compared: bool
    not_compared_with: list[NamedArticle]
    contradicted_by: list[Contradiction]


def proof_of(stored: object) -> ReadProof:
    """What a claim's stored `proof` says; empty for a claim that has none.

    One that cannot be read counts as not checked, so that a person looks at the claim.
    """
    if stored is None:
        return {}
    proof: Mapping[str, object] = stored if isinstance(stored, dict) else {}
    texts = {key: proof.get(key) for key in ("quote", "said_by", "address")}
    published, sources = proof.get("published_at"), proof.get("sources")
    is_readable = (
        proof.get("label") in _LABELS
        and all(isinstance(text, str) for text in texts.values())
        and (published is None or isinstance(published, str))
        and isinstance(sources, list)
        and all(isinstance(source, dict) for source in sources)
    )
    if not is_readable:
        return ReadProof(
            label="not_checked", quote="", said_by="", published=None, address="", compared=False, blames=False,
            partly_compared=False, not_compared_with=[], contradicted_by=[],
        )
    known = proof.get("not_compared_with")
    # The claim's own source stands first.
    others = [source.get("verdict") for source in cast(list[dict[str, object]], sources)[1:]]
    return ReadProof(
        label=cast(ClaimLabel, proof["label"]),
        quote=str(texts["quote"]),
        said_by=str(texts["said_by"]),
        published=cast(str | None, published),
        address=str(texts["address"]),
        compared=not others or any(verdict != "unchecked" for verdict in others),
        blames=proof.get("blames") is True,
        partly_compared=proof.get("partly_compared") is True,
        not_compared_with=[
            NamedArticle(publisher=str(article.get("publisher", "")), address=str(article.get("address", "")))
            for article in (known if isinstance(known, list) else [])
            if isinstance(article, dict)
        ],
        contradicted_by=[
            Contradiction(
                publisher=str(source.get("publisher", "")),
                address=str(source.get("address", "")),
                words=str(source.get("words", "")),
            )
            for source in cast(list[dict[str, object]], sources)
            if source.get("verdict") == "contradicts"
        ],
    )
