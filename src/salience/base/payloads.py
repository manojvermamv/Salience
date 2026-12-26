"""Shared payload types for the base contract.

These describe JSON the base stores (a cycle's `data`, an approval's subject), so the keys one module
writes and another reads are checked statically. They change no stored shape.
"""

from collections.abc import Mapping
from typing import Any, Literal, NotRequired, TypedDict, TypeIs, cast, final

from salience.shared.types import WhoCanSee

ClaimLabel = Literal["confirmed", "one_source", "disputed", "not_checked"]
_LABELS = frozenset({"confirmed", "one_source", "disputed", "not_checked"})
JobKey = Literal["research_job_id", "plan_job_id", "creative_job_id", "publication_job_id"]
HaltableStage = Literal["research", "brief", "creative", "publication"]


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


class PendingChange(TypedDict):
    """A person's change of the cycle's video that was let in and is not finished yet."""

    expected_revision: int
    changes: list[dict[str, Any]]
    changed_by: str
    approval_id: str | None  # the request that was open, which has to be withdrawn first
    stage_before: NotRequired[str]
    state_before: str  # what the cycle goes back to when the change turns out to be impossible


class Parked(TypedDict):
    """The cycle was put aside because it could not even be looked at. It goes back to exactly what it was."""

    state: Literal["running", "waiting"]  # what the cycle goes back to
    tries: int
    since: str  # ISO time
    looked_at: str | None  # ISO time of the last try


class SlideShown(TypedDict):
    """One slide: the hash of its picture, and the words that stand on it."""

    sha256: str
    says: str


class WordsOrder(TypedDict):
    """A post without a video, as it was ordered."""

    parts: list[str]  # one, or those of a thread
    language: str
    made_with_ai: bool
    written_by: str  # who ordered it, as the record names them; `salience` when it was written here from checked facts
    # Of slides only. Then the one part is what stands beside them, and `headline` is what the cover says.
    slides: NotRequired[list[SlideShown]]
    headline: NotRequired[str]


class CyclePlan(TypedDict):
    """What one cycle of a channel makes, chosen when it began."""

    about: str  # the channel's field at that time, which its owner can change
    topic: str
    is_owners: bool  # whether the topic is in words of the owner's own, so that it may be shown to others
    form: Literal["video", "post", "thread"]
    at: str | None  # the time of day at which it goes out
    time_zone: str | None  # of that time


class CycleData(TypedDict, total=False):
    """What a cycle remembers between steps: the cycle's stored `data`. Every key may be missing.

    Cycles saved before the brief was written from the checked claims may also hold `brief_job_id`; nothing reads it.
    """

    plan: CyclePlan  # in a cycle of a channel, from its first step on
    topics_tried: list[str]  # that gave nothing to tell, before the one in `plan`
    attempts: dict[str, int]  # resumes used, per stage
    auto_tries: dict[str, int]  # tries that were made by itself, per stage, until the stage is left
    tries_before: dict[str, int]  # those from before the owner resumed, which the keys of new runs still count
    failing_since: str  # ISO time of the first failure of this stage that passes by itself
    held_part: str  # what has to be set up before it goes on
    told_setup: str  # what the owner was told to set up, so that they are told once
    stop_looks: int  # how often it was looked at whether an earlier run has stopped
    parked: Parked
    reminded: str  # the request that its owner was reminded of
    research_job_id: str
    plan_job_id: str  # the run that planned the video; what it planned is what a yes covers
    creative_job_id: str
    publication_job_id: str
    stage_started_at: str  # ISO time the current stage's run started
    held_reason: str  # the sentence the cycle was held with
    stopped_at: str  # ISO time the cycle was stopped
    halt_requested_at: str  # ISO time a run was asked to stop
    halted_stage: HaltableStage  # whose run that was
    left_over_asked: dict[str, str]  # a run that went on after its cycle was over, and when it was asked to stop
    halt_failed: bool  # asking it to stop failed, so it may still be running
    opportunity_id: str
    first_brief_id: str | None
    brief_id: str
    ready_package_id: str | None  # None when the creative step produced no package
    publish_approval_id: str
    used_approval_ids: list[str]  # approvals whose decision was already applied
    cycle_budget_id: str  # the cycle's own budget, when it may spend
    production_id: str  # the cycle's video or text, on a stack with tools that make them
    video_revision: int  # of the video that its planning run starts from; there while the brief step has one to plan
    run_key: str  # of a video's run from just before it is started until its id is saved, so that it can be found
    change: PendingChange
    video_sha256: str  # the finished and checked file
    picture_sha256: str  # the picture that is shown before it plays, when one was made
    words: WordsOrder  # what is posted, in a cycle that has no video. With a `production_id` it was written here
    go_ahead_used: bool  # a video was finished with the last yes, so making it again for money needs another one
    post_from: str  # ISO time that a post's time of day is counted from: when the yes came, or the owner resumed
    post_ids: list[str]  # one row of the ledger for each place; there once all of them are planned
    asked_anew: int  # how often in a row the posts did not come out as they were shown
    posts_again: bool  # the owner resumed: posts that were refused are sent once more
    posts_hold: str  # the sentence that the cycle is held with because of its posts. It goes on when that is settled


@final
class EvidenceSubject(TypedDict):
    """What is checked at the evidence gate. `disputed` is only there to be read: a decision does not touch it."""

    claims: list[ClaimView]
    disputed: NotRequired[list[DisputedClaim]]


class StepIn(TypedDict):
    """A tool that may make a part when the one before it cannot."""

    tool: str
    price_micros: int


class PlannedPart(TypedDict):
    """How one part of a video will be made."""

    tool: str | None  # None only for music that nobody can make
    price_micros: int
    may_step_in: list[StepIn]
    differs: list[str]  # what will be otherwise than wished, as sentences
    is_made: bool  # it is there already and is used as it is


class PlannedLine(PlannedPart):
    line_id: str
    speaker: str
    text: str


class PlannedShot(PlannedPart):
    shot_id: str
    what: str
    seconds: float
    how: list[str]  # the camera, who is in it, how it joins and what else was asked for, as sentences


class ClaimNotTold(TypedDict):
    """A checked claim that the video does not tell, and why."""

    text: str
    why: str


@final
class CreateSubject(TypedDict):
    """What is allowed at the create gate. A spending cycle names its own budget and that budget's limit."""

    brief_id: str
    dry_run: bool
    max_cycle_spend_micros: int
    cycle_budget_id: NotRequired[str]
    cycle_limit_micros: NotRequired[int]
    # The rest is there when the video is planned: exactly this is made.
    production_id: NotRequired[str]
    plan_sha256: NotRequired[str]
    revision: NotRequired[int]
    wishes_sha256: NotRequired[str]  # of all that decides how the video turns out, also what is not listed here
    headline: NotRequired[str]
    how: NotRequired[list[str]]  # shape, look, pace, voices, people and music, as sentences
    seconds: NotRequired[int]
    lines: NotRequired[list[PlannedLine]]
    shots: NotRequired[list[PlannedShot]]
    music: NotRequired[PlannedPart | None]
    price_micros: NotRequired[int]  # one take of everything, with the tools that come first
    most_micros: NotRequired[int]  # the most that all of it can cost, which is what a yes allows
    spent_micros: NotRequired[int]  # what the video has cost before this
    notes: NotRequired[list[str]]
    not_told: NotRequired[list[ClaimNotTold]]


@final
class PublishSubject(TypedDict):
    """What is allowed at the publish gate: a package, or a finished video by the hash of its file."""

    ready_package_id: NotRequired[str]
    production_id: NotRequired[str]
    video_sha256: NotRequired[str]
    notes: NotRequired[list[str]]  # what nobody could check, or was made otherwise than planned
    publisher_account_id: str
    platform: str
    destination: str
    locale: str
    territory: str
    visibility: str
    capability_profile_version: int


class PostView(TypedDict):
    """A post exactly as it will read in one place, and as whom, for whom and when."""

    place_id: str
    name: str  # of the place
    account: str
    title: str | None  # None where the place has no titles
    text: str  # with the credits, and the label that AI made it where the place has no other way to say so
    who_can_see: WhoCanSee
    send_at: str  # a sentence: at once, or at the next time of day after the yes
    outside: bool  # whether it leaves this computer
    parts: NotRequired[list[str]]  # each post of a thread; missing where it is one post
    has_picture: NotRequired[bool]  # whether one of its own is shown before it plays; missing in older requests
    post_sha256: str  # of every word and file of it, also what a place shows nowhere


class TextFact(TypedDict):
    """A checked claim that a text rests on, and where it is from."""

    text: str
    said_by: str
    address: str


@final
class PostSubject(TypedDict):
    """What is allowed at the publish gate of a goal with places: this file, in these places, with these words. Or words
    alone, and then it says in which language they are and has nothing about a file. What was written here from checked
    claims names its production and those facts. What somebody ordered says who wrote it, and nobody checked it."""

    production_id: NotRequired[str]
    video_sha256: NotRequired[str]
    title: str
    captions_sha256: NotRequired[str | None]
    picture_sha256: NotRequired[str]  # a moment of its first shot, for the places that take a picture
    to_see_the_picture: NotRequired[str]  # the command that saves it beside the video
    slides: NotRequired[list[SlideShown]]  # the very pictures that are posted, in their order
    to_see_the_slides: NotRequired[str]  # the command that saves them
    made_with_ai: bool
    written_by: NotRequired[str]  # the words, when nobody checked them
    facts: NotRequired[list[TextFact]]  # that the words rest on, when they were checked
    language: NotRequired[str]  # of the words
    posts: list[PostView]
    already_there: list[str]  # where this cycle's video is by now, as sentences. This is not asked about any more
    notes: list[str]  # what nobody could check, or was made otherwise than planned


Subject = EvidenceSubject | CreateSubject | PublishSubject | PostSubject


def is_about_posts(subject: Subject) -> TypeIs[PostSubject]:
    return "posts" in subject


def is_about_words(subject: Subject) -> bool:
    """Whether it asks to post words that have no video."""
    return "language" in subject or "written_by" in subject


def nobody_checked(subject: Subject) -> bool:
    """Whether it asks to post words that came from outside, so that nobody checked whether they are true."""
    return "written_by" in subject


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
