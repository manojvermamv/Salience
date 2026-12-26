import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from salience.base.payloads import CycleData, Subject
from salience.base.timetable import StartResult, Timetable
from salience.intelligence.video_intent import VideoIntent
from salience.posting.contracts import WhoCanSee
from salience.posting.learning import MOST_TIMES, Form
from salience.shared.types import Detail
from salience.studio.contracts import Name
from salience.studio.production import LONGEST_POST, MOST_POSTS, SHORTEST_POST, TextSettings, VideoSettings
from salience.studio.slides import MOST_HOOK_WORDS, count_words
from salience.studio.story import Story
from salience.told import Refused

Mode = Literal["research_only", "draft", "approval", "sandbox_publish", "autonomous"]
Gate = Literal["evidence", "create", "publish"]
Stage = Literal["research", "evidence_gate", "brief", "create_gate", "creative", "publish_gate", "publication"]
STAGES: tuple[Stage, ...] = (
    "research",
    "evidence_gate",
    "brief",
    "create_gate",
    "creative",
    "publish_gate",
    "publication",
)
CycleState = Literal[
    "running", "waiting", "completed", "ended_at_ceiling", "ended_empty", "held", "rejected", "stopped", "failed"
]
TERMINAL_STATES = frozenset({"completed", "ended_at_ceiling", "ended_empty", "rejected", "stopped", "failed"})
# Why a step cannot go on, which decides what happens next: see `holds`.
Cause = Literal["passing", "needs_setup", "needs_owner", "nothing_to_do"]
ApproverKind = Literal["person", "auto"]
ApprovalStatus = Literal["pending", "approved", "rejected", "expired", "cancelled"]


def _uuid_string(value: str | None) -> str | None:
    """Ids stay typed str, but must parse as a UUID (stored in canonical form) so a bad one is a 422."""
    if value is None:
        return value
    try:
        return str(UUID(value))
    except (TypeError, ValueError):
        raise Refused("must be a UUID") from None


class PublishTarget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    publisher_account_id: str
    budget_id: str
    platform: str = "fixture"
    destination: str = "fixture://account"
    locale: str = "en"
    territory: str = "global"
    visibility: str = "private"
    capability_profile_version: int = 1
    sandbox: bool = True

    _ids_are_uuids = field_validator("publisher_account_id", "budget_id")(_uuid_string)


class PlaceWish(BaseModel):
    """One place where what a goal makes is put."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    place_id: Name
    # None is only the owner on another service, and everyone on the owner's own page, which stays on this machine.
    who_can_see: WhoCanSee | None = None
    at: str | None = None  # a time of day, such as 18:00: the next one after the yes. None is at once
    time_zone: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def says_when(self) -> Self:
        if self.at is None and self.time_zone is not None:
            raise Refused("A time zone goes only with a time of day.")
        if self.at is not None:
            if self.time_zone is None:
                raise Refused("A time of day needs its time zone, such as Europe/Berlin.")
            Timetable("1d", self.at, "UTC")  # says what is wrong with the time
        return self


class ChannelSettings(BaseModel):
    """A goal that chooses by itself what each of its posts is about, within its niche, and in which form and when it
    goes out. See `channel`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    forms: tuple[Form, ...] = Field(default=("video", "post", "thread"), min_length=1)
    posts: int = Field(default=5, ge=2, le=MOST_POSTS)  # of a thread, at most
    characters: int = Field(default=500, ge=SHORTEST_POST, le=LONGEST_POST)  # of one post, at most
    times: tuple[str, ...] = Field(default=(), max_length=MOST_TIMES)  # of day to try; none leaves it to the places
    time_zone: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def each_once(self) -> Self:
        if len(set(self.forms)) < len(self.forms) or len(set(self.times)) < len(self.times):
            raise Refused("Name each form and each time of day once.")
        if (self.time_zone is None) != (not self.times):
            raise Refused("Times of day need their time zone, such as Europe/Berlin, and a time zone goes only with them.")
        for at in self.times:
            Timetable("1d", at, "UTC")  # says what is wrong with the time
        return self


class GoalFields(BaseModel):
    """The fields a goal and a one-off run share; a run is a goal without max_cycles."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    workspace_id: str
    content_program_id: str
    niche: str = Field(min_length=1, max_length=500)
    mode: Mode = "draft"
    overrides: dict[Gate, Literal["person"]] = {}
    max_cycle_spend_micros: int = Field(default=0, ge=0)
    creative_budget_id: str | None = None
    approval_ttl_seconds: int = Field(default=86400, ge=60, le=2592000)
    target_profile_key: str = "fixture-short"
    target_profile_version: int = 1
    publish: PublishTarget | None = None
    video_intent: VideoIntent | None = None
    # How the video is wanted. None is every default; it counts only on a stack with tools that make videos.
    video: VideoSettings | None = None
    # A text instead of a video: a post, or a thread. What it is for says the video intent, as for a video.
    text: TextSettings | None = None
    places: tuple[PlaceWish, ...] = Field(default=(), max_length=20)
    # A timetable: `1h` to `720h` or `1d` to `31d`, with days also a time of day such as `09:00`.
    every: str | None = None
    at: str | None = None
    time_zone: str | None = Field(default=None, max_length=100)  # None is UTC
    month_limit_micros: int | None = Field(default=None, ge=0)  # for all cycles that the timetable starts in a month

    _ids_are_uuids = field_validator("workspace_id", "content_program_id", "creative_budget_id")(_uuid_string)

    @model_validator(mode="after")
    def spend_needs_budget(self) -> Self:
        if self.max_cycle_spend_micros > 0 and not self.creative_budget_id:
            raise Refused("a creative budget is required when spending is allowed")
        return self

    @model_validator(mode="after")
    def places_fit(self) -> Self:
        if self.places and self.publish is not None:
            raise Refused("A goal has either places or a publishing account, not both.")
        if len({wish.place_id for wish in self.places}) < len(self.places):
            raise Refused("Name each place once.")
        return self


    @model_validator(mode="after")
    def timetable_fits(self) -> Self:
        if self.every is None:
            return self  # the rest may stay for when it starts by itself again
        if self.at is not None and self.time_zone is None:
            raise Refused("A time of day needs its time zone, such as Europe/Berlin.")
        # Whether the zone is known is asked when it is given and not here: a stored goal has to be readable anywhere.
        Timetable(self.every, self.at, "UTC")
        return self


class GoalSpec(GoalFields):
    max_cycles: int | None = Field(default=None, ge=1)
    # Then `niche` is the field, and each cycle has a topic of its own.
    channel: ChannelSettings | None = None
    story: Story | None = None  # the owner's own script. Then nothing is researched, and `niche` is its title


_VIDEO_GIVEN = "video_given"  # beside a stored spec: the settings of the video that somebody gave


def stored_spec(spec: GoalSpec) -> dict[str, Any]:
    """A spec with all its settings, as every answer shows it. For a goal with places also which settings of the video
    its owner gave, since what was left open may be chosen from results."""
    stored = spec.model_dump(mode="json")
    if spec.places and spec.video is not None:
        stored[_VIDEO_GIVEN] = sorted(spec.video.model_fields_set)
    return stored


def read_spec(stored: Mapping[str, Any]) -> GoalSpec:
    """A stored spec. One that does not say what was given counts as given whole."""
    given = stored.get(_VIDEO_GIVEN)
    spec = GoalSpec.model_validate({key: value for key, value in stored.items() if key != _VIDEO_GIVEN})
    if given is None or spec.video is None:
        return spec
    return spec.model_copy(update={"video": VideoSettings.model_construct(set(given), **dict(spec.video))})


def check_new_goal(spec: GoalSpec) -> None:
    """Checks a goal must pass when it is created; a stored goal is never re-checked, so reading one cannot fail.

    A video intent researches the niche as its topic, which must be 1-160 characters.
    """
    if spec.text is not None:
        _check_text(spec)
    if spec.channel is not None:
        _check_channel(spec, spec.channel)
    if spec.story is not None and (spec.video is None or spec.video_intent is None or spec.every is not None):
        raise Refused("A story is one video, with its settings and what it is for.")
    if spec.video_intent is not None:
        spec.video_intent.validate_research_topic(spec.niche)
    elif spec.video is not None:
        raise Refused("A goal with video settings also needs a video intent, which says what the video is for.")
    elif spec.places:
        raise Refused("A goal with places also needs a video intent, which says what its video or text is for.")
    check_times(spec)
    if spec.every is None and (spec.at, spec.time_zone, spec.month_limit_micros) != (None, None, None):
        raise Refused("A time of day, a time zone and a limit for a month go only with how often one starts.")
    timetable_of(spec)


LONGEST_FIELD = 100  # letters of a channel's niche, so that a topic has room beside it


def _check_channel(spec: GoalSpec, channel: ChannelSettings) -> None:
    if spec.video_intent is None:
        raise Refused("A channel also needs a video intent, which says whom it is for and in which language.")
    if not spec.places:
        raise Refused("A channel needs a place to post to.")
    if spec.text is not None:
        raise Refused("A channel says in its forms whether it makes texts.")
    if spec.video is not None and "video" not in channel.forms:
        raise Refused("Settings for videos go only with a channel that makes videos.")
    if len(spec.niche) > LONGEST_FIELD:
        raise Refused(f"Say what the channel is about in {LONGEST_FIELD} letters at most.")
    if channel.times:
        if any(wish.at is not None for wish in spec.places):
            raise Refused("The times of day are the channel's or its places', not both.")
        assert channel.time_zone is not None
        Timetable("1d", channel.times[0], channel.time_zone)


def _check_text(spec: GoalSpec) -> None:
    if spec.video_intent is None:
        raise Refused("A goal with a text also needs a video intent, which says what the text is for and in which language.")
    if spec.video is not None:
        raise Refused("A goal makes either a video or a text, not both.")
    if spec.publish is not None:
        raise Refused("A text goes to places, not to a publishing account.")
    if spec.max_cycle_spend_micros > 0:
        raise Refused("A text costs nothing, so leave out what it may cost.")
    if spec.text is not None and spec.text.slides and count_words(spec.niche) > MOST_HOOK_WORDS:
        raise Refused(
            f"Say what the slides are about in {MOST_HOOK_WORDS} words at most, since it may stand on the cover."
        )


def check_times(spec: GoalSpec) -> None:
    """Raises ValueError for a place's time of day in a time zone that this computer does not know."""
    for wish in spec.places:
        if wish.at is not None and wish.time_zone is not None:
            Timetable("1d", wish.at, wish.time_zone)


def timetable_of(spec: GoalFields) -> Timetable | None:
    """When the goal's cycles start by themselves; None when they do not. Raises ValueError for an unknown time zone."""
    return None if spec.every is None else Timetable(spec.every, spec.at, spec.time_zone or "UTC")


class RunRequest(GoalFields):
    """The body of a one-off run; the run itself fixes the cycle limit at one."""

    @model_validator(mode="before")
    @classmethod
    def no_cycle_limit(cls, data: object) -> object:
        if isinstance(data, Mapping) and "max_cycles" in data:
            raise Refused("max_cycles is set by a run.")
        if isinstance(data, Mapping) and data.get("every") is not None:
            raise Refused("A one-off run has no timetable. Create a goal for that.")
        return data

    def to_spec(self) -> GoalSpec:
        return GoalSpec.model_validate({**dict(self), "max_cycles": 1})  # as it is, so what was left open stays open


_AGENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}")


def check_agent_name(name: str) -> str:
    """The name, if an agent can have it. One without a name could not be told from the person whose token it holds."""
    if _AGENT_NAME.fullmatch(name) is None:
        raise Refused(
            "An agent's name has 1 to 40 letters, digits, spaces, dots, dashes or underscores, and begins with a letter "
            "or digit."
        )
    return name


def is_agent(who: str) -> bool:
    """Whether this is how an agent is written down: see `Actor.label`."""
    return who.startswith("ai:")


def called(who: str) -> str:
    """Whoever is written down like this, to begin a sentence about what they did."""
    return f"An agent ({who.removeprefix('ai:')})" if is_agent(who) else "The owner"


@dataclass(frozen=True)
class Actor:
    """Who asks for something. `kind` is whose rights they have.

    An agent works with the token of a person, and `agent` is then its name. It has the rights of that token but is no
    person: its answer is not a person's yes, and everything it does is written down under its own name.
    """

    kind: Literal["owner", "reviewer", "rule", "ai"]
    name: str = ""
    may_spend: bool = False  # for a reviewer: whether their yes counts for what costs money
    may_publish: bool = False  # and for what goes outside this computer
    agent: str = ""

    @property
    def label(self) -> str:
        if self.agent:
            return f"ai:{self.agent}"
        return self.kind if self.kind == "owner" else f"{self.kind}:{self.name}"

    @property
    def is_person(self) -> bool:
        return self.kind in ("owner", "reviewer") and not self.agent

    @property
    def called(self) -> str:
        """To begin a sentence about what the owner, or an agent with the owner's token, did."""
        return called(self.label)


@dataclass(frozen=True)
class Reviewer:
    """Somebody whom the owner has invited to answer requests."""

    name: str
    may_spend: bool
    may_publish: bool
    invited_at: datetime


@dataclass(frozen=True)
class PastStart:
    """One time at which a goal's timetable was to start a cycle, and what became of it."""

    due_at: datetime
    result: StartResult
    says: str  # why no cycle was started; empty when one was
    cycle_id: str | None = None


@dataclass(frozen=True)
class Goal:
    goal_id: str
    spec: GoalSpec
    stopped: bool
    revision: int
    next_start_at: datetime | None = None  # None without a timetable, and while it is paused or the goal stopped
    timetable_paused_reason: str | None = None
    last_starts: tuple[PastStart, ...] = ()  # oldest first
    # Rises whenever something changes that a yes to paying rests on: the settings, what is allowed ahead of time, or
    # a stop. The database begins at a number that no goal had before.
    terms: int = 1
    ended_permissions: tuple[str, ...] = ()  # only in the answer of a stop: the gates of the permissions it ended
    as_set: GoalSpec | None = None  # only on a channel's goal as it is for one cycle: `spec` as its owner set it

    @property
    def own_spec(self) -> GoalSpec:
        """The settings as the owner gave them, which is what they allow ahead of time."""
        return self.as_set or self.spec


@dataclass(frozen=True)
class Cycle:
    cycle_id: str
    goal_id: str
    state: CycleState
    stage: Stage
    data: CycleData
    revision: int
    pending_approval_id: str | None = None
    hold_cause: Cause | None = None  # only while it is held
    retry_at: datetime | None = None  # when a held cycle is looked at again by itself


def only_when_held(cycle: Cycle) -> Cycle:
    """The cycle as it is kept: one that is not held has no cause and no time to be tried again."""
    return cycle if cycle.state == "held" else replace(cycle, hold_cause=None, retry_at=None)


@dataclass(frozen=True)
class Event:
    cycle_id: str
    seq: int
    at: datetime
    kind: str
    summary: str
    detail: Detail


@dataclass(frozen=True)
class Approval:
    approval_id: str
    workspace_id: str
    cycle_id: str
    gate: Gate
    status: ApprovalStatus
    approver_kind: ApproverKind
    subject: Subject
    subject_sha256: str
    summary: str
    expires_at: datetime
    decided_by: str | None = None
    decided_at: datetime | None = None
    reason: str | None = None
    terms: int | None = None  # the goal's `terms` when the request was answered


def subject_digest(subject: Mapping[str, object]) -> str:
    return hashlib.sha256(json.dumps(subject, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
