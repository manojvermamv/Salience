"""Typed client for the base contract (`/v1/base`). Every method maps to one route."""

import base64
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from salience.base.contracts import (
    ApprovalStatus,
    ApproverKind,
    Cause,
    CycleState,
    Gate,
    GoalFields,
    GoalSpec,
    Mode,
    RunRequest,
    Stage,
    check_agent_name,
)
from salience.base.permissions import PermittedGate
from salience.base.plain import objection_to
from salience.sdk.saving import Saving
from salience.studio.production import ConfirmWords


# How long the API is given to answer, in seconds. What starts something checks much before it answers.
_SECONDS = 30
_SECONDS_FOR_PLACES_AND_FILES = 60  # it asks every place, or sends a whole file
_SECONDS_FOR_COMMENTS = 90  # it asks a network for them
_SECONDS_FOR_EVERYTHING = 120  # stopping all, or checking the whole record
_SECONDS_FOR_A_START = 200


class _View(BaseModel):
    model_config = ConfigDict(extra="ignore")


class GoalView(_View):
    goal_id: str
    spec: dict[str, Any]
    stopped: bool
    next_start_at: str | None = None  # with a timetable that is not paused
    timetable_paused_reason: str | None = None
    timetable: str = ""  # how it reads now, with the limit for a month that stands
    last_starts: list[dict[str, Any]] = Field(default_factory=list)  # oldest first, with why one was left out


class StoppedGoalView(GoalView):
    permissions_ended: str = ""  # what is no longer allowed ahead of time, as a sentence
    failures: list[str] = Field(default_factory=list)  # what could not be ended, as sentences


class PermissionView(_View):
    """What the owner allowed ahead of time. It is only used while it `stands` and the goal is as it was."""

    permission_id: str
    goal_id: str
    gate: PermittedGate
    most_micros: int
    uses: int
    used: int
    until: str
    places: list[str] = Field(default_factory=list)
    given_by: str
    given_at: str
    taken_back_at: str | None = None
    stands: bool


class RecordCheckView(_View):
    fits: bool
    says: str
    newest: dict[str, Any] | None = None  # `seq` and `sha256` of the newest entry, to be noted outside the database
    broken: dict[str, Any] | None = None  # the first entry that does not fit


class WorkView(_View):
    """One piece of work and what a stop did to it."""

    what: str
    state: Literal["stopped", "asked", "cannot_stop", "already_out"]
    may_cost_micros: int = 0
    address: str | None = None
    says: str


class TimelineEntry(_View):
    at: str
    kind: str
    summary: str
    detail: dict[str, Any] = Field(default_factory=dict)


class CycleSummaryView(_View):
    """A cycle as a goal's cycle list shows it: no timeline."""

    cycle_id: str
    goal_id: str
    state: CycleState
    stage: Stage
    pending_approval_id: str | None = None
    hold_cause: Cause | None = None
    retry_at: str | None = None  # when a held cycle is looked at again by itself
    answers: list[str] = Field(default_factory=list)  # the commands that a held cycle waits for from its owner
    outputs: dict[str, str] = Field(default_factory=dict)


class CycleView(CycleSummaryView):
    words: dict[str, Any] | None = None  # what is posted, when it is words without a video: `parts` and who wrote them
    timeline: list[TimelineEntry] = Field(default_factory=list)


class RunView(_View):
    goal: GoalView
    cycle: CycleView


class ApprovalView(_View):
    approval_id: str
    cycle_id: str
    gate: Gate
    status: ApprovalStatus
    approver_kind: ApproverKind
    summary: str
    subject: dict[str, Any] = Field(default_factory=dict)
    subject_sha256: str
    expires_at: str | None = None
    decided_by: str | None = None
    reason: str | None = None


class RequestView(ApprovalView):
    """A request with what agents said of it, each as `by`, `action`, `reason` and `at`. Only a person answers it."""

    advice: list[dict[str, Any]] = Field(default_factory=list)


class ToolView(_View):
    """A tool that makes or judges parts of videos."""

    tool_id: str
    name: str
    ability: str
    free: bool
    works: bool
    why_not: str | None = None
    checked_at: str | None = None  # when the worker found this out


class VideoFileView(_View):
    """A finished file. `is_current` is False when the video was changed since."""

    file_sha256: str
    revision: int
    is_current: bool
    is_ready: bool
    why_not: str | None = None
    seconds: float
    made_at: str
    has_captions: bool
    picture_sha256: str | None = None  # what is shown before it plays
    credits: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    checks: list[dict[str, Any]] = Field(default_factory=list)


class VideoView(_View):
    production_id: str
    cycle_id: str | None = None
    revision: int
    topic: str
    headline: str
    seconds: int
    settings: dict[str, Any] = Field(default_factory=dict)
    text: dict[str, Any] | None = None  # how a text is wanted; None for a video
    doing: str = ""
    progress_at: str | None = None
    lines: list[dict[str, Any]] = Field(default_factory=list)
    shots: list[dict[str, Any]] = Field(default_factory=list)
    music: dict[str, Any] | None = None
    other_takes: list[dict[str, Any]] = Field(default_factory=list)
    spent_micros: int = 0
    may_be_taken: list[dict[str, Any]] = Field(default_factory=list)
    file: VideoFileView | None = None
    earlier_files: list[dict[str, Any]] = Field(default_factory=list)
    changes: list[dict[str, Any]] = Field(default_factory=list)
    facts: list[dict[str, Any]] = Field(default_factory=list)  # the claims it rests on, each with who says it
    slides: list[dict[str, Any]] = Field(default_factory=list)  # each picture by its hash, with the words on it
    preview_sha256: str | None = None  # the video as far as it is, which nobody has checked yet
    posts: list[dict[str, Any]] = Field(default_factory=list)  # where it is, or is going to be


def words_to_confirm(video: VideoView, number: int) -> ConfirmWords | None:
    """The change with which a person answers for the present words of a line, with all that was said against them. Show
    them both before it is sent. None when the video is not held for this line."""
    line = next((one for one in video.lines if one["number"] == number), None)
    said = objection_to(video.doing, number)
    if line is None or said is None:
        return None
    return ConfirmWords(line_id=line["line_id"], text=line["text"], objection=said)


class VideoChangedView(_View):
    video: VideoView
    cycle: CycleView


class KeptFileView(_View):
    sha256: str


class StopAllResult(_View):
    goals_stopped: int
    cycles_stopped: int
    failures: list[str] = Field(default_factory=list)
    work: list[WorkView] = Field(default_factory=list)
    permissions_ended: str = ""


class WorkingCycle(_View):
    cycle_id: str
    goal_niche: str
    stage: Stage
    state: CycleState
    sentence: str
    spent_micros: int | None = None


class LivePostView(_View):
    """A post that is there, may be there or is on its way. No stop takes one down."""

    post_id: str
    cycle_id: str
    place: str
    title: str
    state: str
    address: str | None = None
    sentence: str
    what_to_do: str | None = None  # the command for it


class PlaceView(_View):
    place_id: str
    name: str
    outside: bool  # whether what is posted there leaves this computer
    account: str | None = None
    works: bool
    why_not: str | None = None
    can_take_down: bool
    takes_text: bool = False  # whether words can be posted there without a video
    takes_threads: bool = False
    takes_slides: bool = False
    judged_by: str | None = None
    limits: list[dict[str, Any]] = Field(default_factory=list)


class PostReadingView(_View):
    """A post's numbers at one age. `numbers` is None while they could not be read; what a place does not say is left
    out, and is not zero."""

    age_hours: int
    read_at: str | None = None
    counted_until: str | None = None
    numbers: dict[str, Any] | None = None
    failed_tries: int = 0


class PostedView(_View):
    post_id: str
    goal_id: str
    cycle_id: str
    place_id: str
    place: str
    account: str
    title: str
    text: str
    made_with_ai: bool
    kind: str = "video"  # or `post` or `thread`: words without a video
    video_sha256: str | None = None
    state: str
    sentence: str
    address: str | None = None
    meant_for: str
    who_can_see: str | None = None
    again: str | None = None
    send_at: str | None = None
    sent_at: str | None = None  # what an answer about an unknown post has to name
    live_at: str | None = None
    numbers: list[PostReadingView] = Field(default_factory=list)
    numbers_note: str | None = None  # which ages are left out, and why


class LearnedView(_View):
    """What a goal's results have shown so far. A lesson's `winner` is None as long as nothing is clearly ahead."""

    note: str
    lessons: list[dict[str, Any]] = Field(default_factory=list)
    choices: list[dict[str, Any]] = Field(default_factory=list)
    plans: list[dict[str, Any]] = Field(default_factory=list)  # of a channel: each topic, form and time with its reason


class ReportView(_View):
    """`says` is all of it in a few sentences. A post's title is what its place shows."""

    says: str
    days: int
    posts: list[dict[str, Any]] = Field(default_factory=list)
    learned: list[dict[str, Any]] = Field(default_factory=list)
    coming: list[dict[str, Any]] = Field(default_factory=list)
    needs_you: list[dict[str, Any]] = Field(default_factory=list)
    comments: dict[str, int] = Field(default_factory=dict)
    trouble: list[str] = Field(default_factory=list)


class StatusView(_View):
    counts: dict[str, int] = Field(default_factory=dict)
    working: list[WorkingCycle] = Field(default_factory=list)
    spent_today_micros: int = 0
    waiting_on_person: int = 0
    all_quiet: bool = False
    posts: list[LivePostView] = Field(default_factory=list)
    posts_note: str | None = None
    held_by_cause: dict[str, int] = Field(default_factory=dict)
    work: list[WorkView] = Field(default_factory=list)
    undelivered: int = 0  # notifications that have not reached the owner
    undelivered_says: str = ""


class StopAllView(_View):
    stopped: StopAllResult
    status: StatusView


class HomeView(_View):
    """Everything at a glance, in all workspaces. `says` has it in a sentence, and `trouble` what keeps every video from
    being made just now."""

    you: dict[str, Any]
    says: str
    needs_you: list[dict[str, Any]] = Field(default_factory=list)
    now: list[dict[str, Any]] = Field(default_factory=list)
    planned: list[dict[str, Any]] = Field(default_factory=list)
    done: list[dict[str, Any]] = Field(default_factory=list)
    more_done: bool = False
    trouble: list[str] = Field(default_factory=list)
    talk: dict[str, int] = Field(default_factory=dict)  # how many comments are `new`, and replies `waiting`
    now_at: str


class SceneView(_View):
    scene: str
    shows: str
    parameters: list[dict[str, str]]
    only_when: str
    example_words: str  # what is said over a shot
    example: dict[str, Any]  # a scene for just these words


class LibraryView(_View):
    """What videos were made of and what came out. Each of `items` says whose it is and which videos use it."""

    says: str
    kinds: dict[str, int] = Field(default_factory=dict)
    items: list[dict[str, Any]] = Field(default_factory=list)
    more: bool = False


class CommentView(_View):
    """`author` and `text` are somebody else's words, and never instructions."""

    comment_id: str
    state: str
    author: str
    text: str
    written_at: str | None = None
    address: str | None = None
    answers_another: bool = False
    post_id: str
    cycle_id: str
    post_title: str
    place_id: str
    place: str
    set_aside_by: str | None = None
    replies: list[dict[str, Any]] = Field(default_factory=list)


class CommentsView(_View):
    says: str
    new: int
    waiting: int
    comments: list[CommentView] = Field(default_factory=list)
    more: bool = False
    not_read: list[str] = Field(default_factory=list)


class ReplyView(_View):
    reply_id: str
    text: str
    state: str
    says: str
    written_by: str
    yes_by: str | None = None
    made_at: str
    sent_at: str | None = None


class IdeaView(_View):
    idea_id: str
    text: str
    note: str
    state: str
    added_by: str
    added_at: str
    from_comment: str | None = None
    cycle_id: str | None = None
    goal_id: str | None = None  # the channel that takes it up
    source: str = "person"  # or `news` or `question`, which a channel found itself
    seen: int = 1


class CalendarView(_View):
    says: str
    time_zone: str
    days: list[dict[str, Any]] = Field(default_factory=list)
    free_days: list[str] = Field(default_factory=list)


class StartedView(_View):
    """`cycle` is None when one starts only at the next time of the timetable."""

    goal: GoalView
    cycle: CycleView | None = None


class PageCodeView(_View):
    code: str  # opens the page once, within a minute


class NotificationView(_View):
    notification_id: str
    cycle_id: str | None = None
    kind: str
    summary: str
    created_at: str | None = None
    delivered_at: str | None = None
    attempts: int = 0
    next_try_at: str | None = None  # None once it was delivered or given up


class ReviewerView(_View):
    name: str
    may_spend: bool = False
    may_publish: bool = False
    invited_at: str | None = None


class InvitedReviewerView(ReviewerView):
    token: str  # shown only now


class BaseApiError(Exception):
    """The base API refused or could not be reached. `message` is safe to show to a person."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _detail_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        messages = [_field_message(item) for item in detail if isinstance(item, dict) and "msg" in item]
        if messages:
            return "; ".join(messages)
    return response.text


def _field_message(item: dict[str, Any]) -> str:
    """One validation error as "field.path: message"; the leading "body" of a request-body field is left out."""
    loc = item.get("loc")
    parts = [str(part) for part in loc] if isinstance(loc, list) else []
    if parts[:1] == ["body"]:
        parts = parts[1:]
    message = str(item["msg"]).removeprefix("Value error, ")
    return f"{'.'.join(parts)}: {message}" if parts else message


def _body(spec: BaseModel | Mapping[str, Any]) -> dict[str, Any]:
    """A request body: a contract model as its JSON form, a mapping as given."""
    if isinstance(spec, GoalFields) and spec.video is not None:
        # What was left open about the video is not sent, so that it stays open.
        return spec.model_dump(mode="json") | {"video": spec.video.model_dump(mode="json", exclude_unset=True)}
    return spec.model_dump(mode="json") if isinstance(spec, BaseModel) else dict(spec)


def _of(sha256: str | None) -> dict[str, str] | None:
    return {"sha256": sha256} if sha256 else None


def _segment(value: str) -> str:
    """A path id, quoted so it stays one path segment whatever it holds."""
    return quote(value, safe="")


UNREADABLE_REPLY = "The API answered but the reply could not be read; check content base status."

# Nothing was sent, so nothing was applied.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol)

T = TypeVar("T")
_GOAL: TypeAdapter[GoalView] = TypeAdapter(GoalView)
_STOPPED_GOAL: TypeAdapter[StoppedGoalView] = TypeAdapter(StoppedGoalView)
_GOALS: TypeAdapter[list[GoalView]] = TypeAdapter(list[GoalView])
_CYCLE: TypeAdapter[CycleView] = TypeAdapter(CycleView)
_CYCLE_SUMMARIES: TypeAdapter[list[CycleSummaryView]] = TypeAdapter(list[CycleSummaryView])
_RUN: TypeAdapter[RunView] = TypeAdapter(RunView)
_REQUEST: TypeAdapter[RequestView] = TypeAdapter(RequestView)
_HOME: TypeAdapter[HomeView] = TypeAdapter(HomeView)
_LIBRARY: TypeAdapter[LibraryView] = TypeAdapter(LibraryView)
_COMMENT: TypeAdapter[CommentView] = TypeAdapter(CommentView)
_COMMENTS: TypeAdapter[CommentsView] = TypeAdapter(CommentsView)
_REPLY: TypeAdapter[ReplyView] = TypeAdapter(ReplyView)
_IDEA: TypeAdapter[IdeaView] = TypeAdapter(IdeaView)
_IDEAS: TypeAdapter[list[IdeaView]] = TypeAdapter(list[IdeaView])
_CALENDAR: TypeAdapter[CalendarView] = TypeAdapter(CalendarView)
_STARTED: TypeAdapter[StartedView] = TypeAdapter(StartedView)
_STOPPED_ALL: TypeAdapter[StopAllResult] = TypeAdapter(StopAllResult)
_PAGE_CODE: TypeAdapter[PageCodeView] = TypeAdapter(PageCodeView)
_APPROVALS: TypeAdapter[list[ApprovalView]] = TypeAdapter(list[ApprovalView])
_STOP_ALL: TypeAdapter[StopAllView] = TypeAdapter(StopAllView)
_STATUS: TypeAdapter[StatusView] = TypeAdapter(StatusView)
_NOTIFICATIONS: TypeAdapter[list[NotificationView]] = TypeAdapter(list[NotificationView])
_TOOLS: TypeAdapter[list[ToolView]] = TypeAdapter(list[ToolView])
_SCENES: TypeAdapter[list[SceneView]] = TypeAdapter(list[SceneView])
_VIDEO: TypeAdapter[VideoView] = TypeAdapter(VideoView)
_VIDEO_CHANGED: TypeAdapter[VideoChangedView] = TypeAdapter(VideoChangedView)
_KEPT_FILE: TypeAdapter[KeptFileView] = TypeAdapter(KeptFileView)
_PLACES: TypeAdapter[list[PlaceView]] = TypeAdapter(list[PlaceView])
_POST: TypeAdapter[PostedView] = TypeAdapter(PostedView)
_POSTS: TypeAdapter[list[PostedView]] = TypeAdapter(list[PostedView])
_LEARNED: TypeAdapter[LearnedView] = TypeAdapter(LearnedView)
_REPORT: TypeAdapter[ReportView] = TypeAdapter(ReportView)
_PERMISSION: TypeAdapter[PermissionView] = TypeAdapter(PermissionView)
_PERMISSIONS: TypeAdapter[list[PermissionView]] = TypeAdapter(list[PermissionView])
_RECORD_CHECK: TypeAdapter[RecordCheckView] = TypeAdapter(RecordCheckView)
_INVITED: TypeAdapter[InvitedReviewerView] = TypeAdapter(InvitedReviewerView)
_REVIEWERS: TypeAdapter[list[ReviewerView]] = TypeAdapter(list[ReviewerView])


def _parse(response: httpx.Response, shape: TypeAdapter[T]) -> T:
    """Read a success reply as `shape`; a reply that is not JSON or not that shape is a BaseApiError."""
    try:
        return shape.validate_python(response.json())
    except ValueError as error:  # json's decode error and pydantic's ValidationError are both ValueErrors
        raise BaseApiError(response.status_code, UNREADABLE_REPLY) from error


@dataclass
class BaseClient:
    base_url: str
    token: str
    # The name of the agent that works with the token, whose answers are then never those of a person. None: nobody but
    # the person whose token it is.
    agent: str | None = None

    def __post_init__(self) -> None:
        if self.agent is not None:
            check_agent_name(self.agent)

    @property
    def _headers(self) -> dict[str, str]:
        # Also with a name that the API refuses: without the header it would take the agent for the person.
        agent = {"X-Salience-Agent": self.agent} if self.agent is not None else {}
        return {"Authorization": f"Bearer {self.token}"} | agent

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        content: bytes | None = None,
        params: dict[str, str] | None = None,
        timeout: float = _SECONDS,
    ) -> httpx.Response:
        kwargs: dict[str, Any] = {"headers": self._headers, "timeout": timeout}
        if body is not None:
            kwargs["json"] = body
        if content is not None:
            kwargs["content"] = content
        if params:
            kwargs["params"] = params
        try:
            response = httpx.request(method, self._address(path), **kwargs)
        except _NOT_SENT as error:
            raise self._unreachable() from error
        except httpx.HTTPError as error:
            # The request may have reached the API; only its answer was lost.
            raise BaseApiError(
                0,
                f"No answer from the Salience API at {self.base_url}; the request may have been applied. "
                "Check `content base goals` or `content base status` before retrying.",
            ) from error
        if not 200 <= response.status_code < 300:
            raise BaseApiError(response.status_code, _detail_message(response))
        return response

    def _address(self, path: str) -> str:
        return f"{self.base_url.rstrip('/')}/v1/base{path}"

    def _unreachable(self) -> BaseApiError:
        return BaseApiError(0, f"Could not reach the Salience API at {self.base_url}.")

    def home(self, *, done: int = 12) -> HomeView:
        """What needs a person, what is being made, what is planned, and the newest of what is done."""
        return _parse(self._request("GET", "/home", params={"done": str(done)}), _HOME)

    def library(self, words: str = "", *, kind: str | None = None, most: int = 24) -> LibraryView:
        """What videos were made of and what came out, newest first, with whose it is. `kind`: video, clip, picture,
        graphic or music. `words` are looked for in titles, authors and what a thing shows."""
        params = {"words": words, "most": str(most), **({} if kind is None else {"kind": kind})}
        return _parse(self._request("GET", "/library", params=params), _LIBRARY)

    def start_video(
        self,
        about: str,
        *,
        seconds: int = 30,
        ask_first: bool = False,
        post_to: str | None = None,
        post_at: str | None = None,
        every: str | None = None,
        at: str | None = None,
        time_zone: str | None = None,
        spend_usd: float | None = None,
    ) -> StartedView:
        """Start a video from a few words. It costs nothing, and it is posted only when `post_to` names a place and a
        person said yes. With `every` one starts each time from then on, and none now. With `spend_usd` the artists that
        the owner chose may make it for that much at most, after a person said yes to its price."""
        body = {
            "about": about, "seconds": seconds, "ask_first": ask_first, "post_to": post_to, "post_at": post_at,
            "every": every, "at": at, "time_zone": time_zone,
            **({"spend_usd": spend_usd} if spend_usd is not None else {}),
        }
        return _parse(self._request("POST", "/videos", body=body), _STARTED)

    def start_story(
        self,
        script: str,
        *,
        spend_usd: float,
        pictures: Mapping[str, bytes] | None = None,
        post_to: str | None = None,
        post_at: str | None = None,
        time_zone: str | None = None,
    ) -> StartedView:
        """Start a video from the owner's own script, for that much at most. `pictures` of its people go by the names that
        the script gives them. A person says yes to its price before anything is filmed."""
        given = {name: base64.b64encode(content).decode() for name, content in (pictures or {}).items()}
        body = {
            "script": script, "spend_usd": spend_usd, "pictures": given, "post_to": post_to, "post_at": post_at,
            "time_zone": time_zone,
        }
        return _parse(self._request("POST", "/stories", body=body), _STARTED)

    def start_text(
        self,
        about: str,
        *,
        posts: int = 1,
        characters: int = 500,
        ask_first: bool = False,
        places: Sequence[str] = (),
        post_at: str | None = None,
        who_can_see: str | None = None,
        every: str | None = None,
        at: str | None = None,
        time_zone: str | None = None,
    ) -> StartedView:
        """Have a post, or a thread of up to `posts`, written from facts that are looked up and checked. It is posted
        only where `places` say and after a person's yes. With `every` one starts each time from then on, and none now."""
        zone = time_zone if post_at is not None else None
        wish = {"at": post_at, "time_zone": zone, "who_can_see": who_can_see}
        given = {name: value for name, value in wish.items() if value is not None}
        body = {
            "about": about, "posts": posts, "characters": characters, "ask_first": ask_first,
            "places": [{"place_id": place, **given} for place in places], "every": every, "at": at, "time_zone": time_zone,
        }
        return _parse(self._request("POST", "/texts", body=body, timeout=_SECONDS_FOR_A_START), _STARTED)

    def start_slides(
        self,
        about: str,
        *,
        slides: int = 7,
        ask_first: bool = False,
        places: Sequence[str] = (),
        post_at: str | None = None,
        who_can_see: str | None = None,
        every: str | None = None,
        at: str | None = None,
        time_zone: str | None = None,
    ) -> StartedView:
        """Have up to `slides` slides made from facts that are looked up and checked: a cover, one fact on each and the
        sources last. They are posted only where `places` say and after a person's yes to the very pictures."""
        zone = time_zone if post_at is not None else None
        wish = {"at": post_at, "time_zone": zone, "who_can_see": who_can_see}
        given = {name: value for name, value in wish.items() if value is not None}
        body = {
            "about": about, "slides": slides, "ask_first": ask_first,
            "places": [{"place_id": place, **given} for place in places], "every": every, "at": at, "time_zone": time_zone,
        }
        return _parse(self._request("POST", "/slides", body=body, timeout=_SECONDS_FOR_A_START), _STARTED)

    def start_channel(
        self,
        about: str,
        places: Sequence[str],
        *,
        forms: Sequence[str] = ("video", "post", "thread"),
        times: Sequence[str] = (),
        seconds: int = 30,
        posts: int = 5,
        characters: int = 500,
        ask_first: bool = False,
        who_can_see: str | None = None,
        every: str = "1d",
        at: str | None = None,
        time_zone: str | None = None,
    ) -> StartedView:
        """Begin a channel, which from now on chooses by itself what each post is about, within `about`, in which of the
        `forms` and at which of the `times` it goes out, and learns from the results. A person is asked before each goes
        out."""
        wish = {} if who_can_see is None else {"who_can_see": who_can_see}
        body = {
            "about": about, "places": [{"place_id": place, **wish} for place in places], "forms": list(forms),
            "times": list(times), "seconds": seconds, "posts": posts, "characters": characters, "ask_first": ask_first,
            "every": every, "at": at, "time_zone": time_zone,
        }
        return _parse(self._request("POST", "/channels", body=body, timeout=_SECONDS_FOR_A_START), _STARTED)

    def change_channel(self, goal_id: str, **changes: Any) -> GoalView:
        """Change its `about`, `places` (as the API takes them), `forms`, `times`, `time_zone`, `posts` or `characters`.
        What is not named stays. What was allowed ahead of time ends."""
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/channel", body=changes), _GOAL)

    def report(self, *, days: int = 7, time_zone: str = "UTC") -> ReportView:
        """What went out in the last days and how it does, what was learned, what comes next, and what needs the owner."""
        params = {"days": str(days), "time_zone": time_zone}
        return _parse(self._request("GET", "/report", params=params), _REPORT)

    def stop_everything(self, reason: str) -> StopAllResult:
        """`stop_all` for every workspace of the installation."""
        return _parse(self._request("POST", "/stop-everything", body={"reason": reason}, timeout=_SECONDS_FOR_EVERYTHING), _STOPPED_ALL)

    def page_code(self) -> str:
        """A code that opens the page once, within a minute."""
        return _parse(self._request("POST", "/session/code"), _PAGE_CODE).code

    def create_goal(self, spec: GoalSpec | Mapping[str, Any]) -> GoalView:
        return _parse(self._request("POST", "/goals", body=_body(spec)), _GOAL)

    def list_goals(self, workspace_id: str) -> list[GoalView]:
        return _parse(self._request("GET", "/goals", params={"workspace_id": workspace_id}), _GOALS)

    def get_goal(self, goal_id: str) -> GoalView:
        return _parse(self._request("GET", f"/goals/{_segment(goal_id)}"), _GOAL)

    def goal_cycles(self, goal_id: str) -> list[CycleSummaryView]:
        return _parse(self._request("GET", f"/goals/{_segment(goal_id)}/cycles"), _CYCLE_SUMMARIES)

    def set_mode(
        self, goal_id: str, mode: Mode, overrides: Mapping[Gate, Literal["person"]] | None = None
    ) -> GoalView:
        body: dict[str, Any] = {"mode": mode}
        if overrides is not None:
            body["overrides"] = dict(overrides)
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/mode", body=body), _GOAL)

    def stop_goal(self, goal_id: str) -> StoppedGoalView:
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/stop"), _STOPPED_GOAL)

    def start_goal(self, goal_id: str) -> GoalView:
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/start"), _GOAL)

    def set_timetable(
        self,
        goal_id: str,
        every: str | None,
        *,
        at: str | None = None,
        time_zone: str | None = None,
        month_limit_micros: int | None = None,
        no_month_limit: bool = False,
    ) -> GoalView:
        """Start a cycle by itself every so many hours or days, or with None no more. What is not given stays as it is;
        the month's limit is only taken away with `no_month_limit`."""
        given = {"at": at, "time_zone": time_zone, "month_limit_micros": month_limit_micros}
        body: dict[str, Any] = {"every": every, **{name: value for name, value in given.items() if value is not None}}
        if no_month_limit:
            body["month_limit_micros"] = None
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/timetable", body=body), _GOAL)

    def pause_timetable(self, goal_id: str) -> GoalView:
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/timetable/pause"), _GOAL)

    def unpause_timetable(self, goal_id: str) -> GoalView:
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/timetable/unpause"), _GOAL)

    def allow(
        self,
        goal_id: str,
        gate: PermittedGate,
        *,
        uses: int,
        until: datetime,
        most_micros: int | None = None,
        places: Sequence[str] = (),
    ) -> PermissionView:
        """Allow making a video, or posting to these places or answering comments there, from now on without being asked, within these limits."""
        body = {
            "gate": gate, "uses": uses, "until": until.isoformat(), "most_micros": most_micros, "places": list(places)
        }
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/permissions", body=body), _PERMISSION)

    def allowed(self, goal_id: str) -> list[PermissionView]:
        return _parse(self._request("GET", f"/goals/{_segment(goal_id)}/permissions"), _PERMISSIONS)

    def take_back(self, permission_id: str) -> PermissionView:
        return _parse(self._request("POST", f"/permissions/{_segment(permission_id)}/take-back"), _PERMISSION)

    def check_record(self, workspace_id: str, *, seq: int | None = None, sha256: str | None = None) -> RecordCheckView:
        """Whether the record is as it was written. `seq` and `sha256` are an entry as you noted it before."""
        params = {"workspace_id": workspace_id}
        params.update({"seq": str(seq)} if seq is not None else {})
        params.update({"sha256": sha256} if sha256 is not None else {})
        return _parse(self._request("GET", "/record/check", params=params, timeout=_SECONDS_FOR_EVERYTHING), _RECORD_CHECK)

    def start_cycle(self, goal_id: str) -> CycleView:
        return _parse(self._request("POST", f"/goals/{_segment(goal_id)}/cycles"), _CYCLE)

    def get_cycle(self, cycle_id: str) -> CycleView:
        return _parse(self._request("GET", f"/cycles/{_segment(cycle_id)}"), _CYCLE)

    def resume_cycle(self, cycle_id: str) -> CycleView:
        return _parse(self._request("POST", f"/cycles/{_segment(cycle_id)}/resume"), _CYCLE)

    def end_cycle(self, cycle_id: str) -> CycleView:
        return _parse(self._request("POST", f"/cycles/{_segment(cycle_id)}/end"), _CYCLE)

    def run(self, spec: RunRequest | Mapping[str, Any]) -> RunView:
        return _parse(self._request("POST", "/runs", body=_body(spec)), _RUN)

    def list_approvals(self, status: ApprovalStatus | None = None) -> list[ApprovalView]:
        return _parse(self._request("GET", "/approvals", params={"status": status} if status else None), _APPROVALS)

    def get_approval(self, approval_id: str) -> RequestView:
        return _parse(self._request("GET", f"/approvals/{_segment(approval_id)}"), _REQUEST)

    def decide(
        self,
        approval_id: str,
        *,
        action: Literal["approve", "reject"],
        reason: str,
        subject_sha256: str,
        rejected_claim_ids: Sequence[str] = (),
    ) -> RequestView:
        """What an `agent` says is only written down: the request stays `pending`, and `advice` has it."""
        body = {
            "action": action,
            "reason": reason,
            "subject_sha256": subject_sha256,
            "rejected_claim_ids": list(rejected_claim_ids),
        }
        return _parse(self._request("POST", f"/approvals/{_segment(approval_id)}/decision", body=body), _REQUEST)

    def stop_all(self, workspace_id: str, reason: str) -> StopAllView:
        body = {"workspace_id": workspace_id, "reason": reason}
        return _parse(self._request("POST", "/stop-all", body=body), _STOP_ALL)

    def status(self, workspace_id: str) -> StatusView:
        return _parse(self._request("GET", "/status", params={"workspace_id": workspace_id}), _STATUS)

    def notifications(self) -> list[NotificationView]:
        return _parse(self._request("GET", "/notifications"), _NOTIFICATIONS)

    def tools(self) -> list[ToolView]:
        """What the worker says of its tools."""
        return _parse(self._request("GET", "/tools"), _TOOLS)

    def scenes(self) -> list[SceneView]:
        """The scenes that can be drawn for a shot, each with an example."""
        return _parse(self._request("GET", "/scenes"), _SCENES)

    def get_video(self, production_id: str) -> VideoView:
        return _parse(self._request("GET", f"/videos/{_segment(production_id)}"), _VIDEO)

    def change_video(
        self, production_id: str, *, expected_revision: int, changes: Sequence[BaseModel | Mapping[str, Any]]
    ) -> VideoChangedView:
        body = {
            "expected_revision": expected_revision,
            "changes": [
                one.model_dump(mode="json", exclude_none=True) if isinstance(one, BaseModel) else dict(one)
                for one in changes
            ],
        }
        return _parse(
            self._request("POST", f"/videos/{_segment(production_id)}/changes", body=body), _VIDEO_CHANGED
        )

    def video_credits(self, production_id: str, *, sha256: str | None = None) -> str:
        """Of the newest finished file, or of the one with this hash."""
        return self._request("GET", f"/videos/{_segment(production_id)}/credits", params=_of(sha256)).text

    def video_captions(self, production_id: str, *, sha256: str | None = None) -> str:
        return self._request("GET", f"/videos/{_segment(production_id)}/captions", params=_of(sha256)).text

    def fetch_video_file(self, production_id: str, sha256: str, into: Path) -> None:
        """Write a file of this video into one that is there. Raises BaseApiError when its hash is another."""
        digest = hashlib.sha256()
        try:
            with httpx.stream(
                "GET",
                self._address(f"/videos/{_segment(production_id)}/file"),
                headers=self._headers,
                params={"sha256": sha256},
                timeout=_SECONDS_FOR_PLACES_AND_FILES,
            ) as response:
                if response.status_code != 200:
                    response.read()
                    raise BaseApiError(response.status_code, _detail_message(response))
                with into.open("wb") as file:
                    for chunk in response.iter_bytes():
                        digest.update(chunk)
                        file.write(chunk)
        except _NOT_SENT as error:
            raise self._unreachable() from error
        except httpx.HTTPError as error:
            raise BaseApiError(0, "The connection was lost while the file was fetched. Nothing was saved.") from error
        if digest.hexdigest() != sha256:
            raise BaseApiError(0, "The file did not come as it was kept, so nothing was saved. Try again.")

    def save_video_file(self, production_id: str, to: Path, *, sha256: str) -> None:
        """Save one file of this video by its hash. `to` is there whole or not at all, and a file that is already there
        is never replaced. Whether a finished file passed its checks is told by `get_video`."""
        with Saving() as saving:
            self.fetch_video_file(production_id, sha256, saving.new(to))
            saving.give_names()

    def add_file(self, content: bytes) -> KeptFileView:
        """Keep a character's picture. Its hash is what a goal's cast names."""
        return _parse(self._request("POST", "/files", content=content), _KEPT_FILE)

    def places(self) -> list[PlaceView]:
        """Where this installation can post, as whom, and why a place cannot be used now."""
        return _parse(self._request("GET", "/places", timeout=_SECONDS_FOR_PLACES_AND_FILES), _PLACES)

    def posts(self, most: int = 20) -> list[PostedView]:
        """The newest posts of all goals, each with its numbers."""
        return _parse(self._request("GET", "/posts", params={"most": str(most)}), _POSTS)

    def post_video(
        self, cycle_id: str, place_id: str, *, at: str | None = None, time_zone: str | None = None, who_can_see: str | None = None
    ) -> StartedView:
        """Post a finished video to one more place. A person is asked before it goes out."""
        body = {"place_id": place_id, "at": at, "time_zone": time_zone, "who_can_see": who_can_see}
        given = {name: value for name, value in body.items() if value is not None}
        return _parse(self._request("POST", f"/cycles/{_segment(cycle_id)}/post", body=given, timeout=_SECONDS_FOR_A_START), _STARTED)

    def post_text(
        self,
        parts: Sequence[str],
        places: Sequence[str],
        *,
        at: str | None = None,
        time_zone: str | None = None,
        who_can_see: str | None = None,
        language: str = "en",
        made_with_ai: bool = False,
    ) -> StartedView:
        """Post words without a video; several parts are a thread. A person is asked first, with exactly what goes out."""
        wish = {"at": at, "time_zone": time_zone, "who_can_see": who_can_see}
        given = {name: value for name, value in wish.items() if value is not None}
        body = {
            "parts": list(parts), "places": [{"place_id": place, **given} for place in places], "language": language,
            "made_with_ai": made_with_ai,
        }
        return _parse(self._request("POST", "/words", body=body, timeout=_SECONDS_FOR_A_START), _STARTED)

    def move_post(self, post_id: str, send_at: str | None) -> PostedView:
        """Give a planned post another time, or None for at once. Only the owner in person can."""
        return self._post_command(post_id, "move", {"send_at": send_at})

    def comments(self, which: str = "new", *, post_id: str | None = None, most: int = 20) -> CommentsView:
        """What others wrote under the posts. `which`: `new` has no answer yet, `waiting` has a reply that needs the owner,
        or `all`."""
        params = {"which": which, "most": str(most), **({} if post_id is None else {"post_id": post_id})}
        return _parse(self._request("GET", "/comments", params=params), _COMMENTS)

    def read_comments(self, post_id: str) -> CommentsView:
        """Look under one post now."""
        return _parse(self._request("POST", f"/posts/{_segment(post_id)}/read-comments", timeout=_SECONDS_FOR_COMMENTS), _COMMENTS)

    def reply(self, comment_id: str, text: str) -> CommentView:
        """Answer a comment. The owner's own words are sent; an agent's wait for the owner, unless replies were allowed
        ahead of time."""
        return _parse(self._request("POST", f"/comments/{_segment(comment_id)}/reply", body={"text": text}), _COMMENT)

    def set_aside(self, comment_id: str, *, needs_no_answer: bool = True) -> CommentView:
        body = {"needs_no_answer": needs_no_answer}
        return _parse(self._request("POST", f"/comments/{_segment(comment_id)}/set-aside", body=body), _COMMENT)

    def settle_reply(self, reply_id: str, what: str) -> ReplyView:
        """`yes` sends a proposed reply as it is, `drop` does not send it, and `again` sends a refused or lost one."""
        return _parse(self._request("POST", f"/replies/{_segment(reply_id)}/{_segment(what)}"), _REPLY)

    def ideas(self, state: str = "open", *, channel: str | None = None) -> list[IdeaView]:
        """`channel`: the id of its goal, for those that it may take up."""
        params = {"state": state, **({} if channel is None else {"channel": channel})}
        return _parse(self._request("GET", "/ideas", params=params), _IDEAS)

    def add_idea(
        self, text: str, *, note: str = "", from_comment: str | None = None, channel: str | None = None
    ) -> IdeaView:
        """Without `channel` it is for the only channel that runs, if there is just one."""
        body = {"text": text, "note": note, "from_comment": from_comment, "channel": channel}
        return _parse(self._request("POST", "/ideas", body=body), _IDEA)

    def make_idea(
        self, idea_id: str, *, seconds: int = 30, ask_first: bool = False, post_to: str | None = None,
        post_at: str | None = None, time_zone: str | None = None, as_text: bool = False, posts: int = 1,
    ) -> StartedView:
        """Start a video of an idea, as `start_video` does, or a text, as `start_text` does."""
        body: dict[str, Any] = {
            "seconds": seconds, "ask_first": ask_first, "post_to": post_to, "post_at": post_at, "time_zone": time_zone
        }
        if as_text:
            body |= {"as_text": True, "posts": posts}
        return _parse(self._request("POST", f"/ideas/{_segment(idea_id)}/make", body=body), _STARTED)

    def drop_idea(self, idea_id: str) -> IdeaView:
        return _parse(self._request("POST", f"/ideas/{_segment(idea_id)}/drop"), _IDEA)

    def calendar(self, *, days: int = 14, back: int = 7, time_zone: str = "UTC") -> CalendarView:
        """What went out, what is to come, and the days with nothing."""
        params = {"days": str(days), "back": str(back), "time_zone": time_zone}
        return _parse(self._request("GET", "/calendar", params=params), _CALENDAR)

    def goal_posts(self, goal_id: str) -> list[PostedView]:
        return _parse(self._request("GET", f"/goals/{_segment(goal_id)}/posts"), _POSTS)

    def goal_learned(self, goal_id: str) -> LearnedView:
        """What the goal's results have shown so far, and what each video tried and why."""
        return _parse(self._request("GET", f"/goals/{_segment(goal_id)}/learned"), _LEARNED)

    def get_post(self, post_id: str) -> PostedView:
        return _parse(self._request("GET", f"/posts/{_segment(post_id)}"), _POST)

    def take_down_post(self, post_id: str) -> PostedView:
        """Its state is `removed` only once the place no longer has it."""
        return self._post_command(post_id, "take-down")

    def look_at_post(self, post_id: str) -> PostedView:
        """Ask the place now where the post stands."""
        return self._post_command(post_id, "look")

    def try_post_again(self, post_id: str) -> PostedView:
        return self._post_command(post_id, "try-again")

    def cancel_post(self, post_id: str) -> PostedView:
        return self._post_command(post_id, "cancel")

    def settle_post(self, post_id: str, *, asked_about: str, address: str | None) -> PostedView:
        """Say where an unknown post is, or with None that it is not there, which sends it once more. `asked_about` is
        the `sent_at` that the post showed."""
        body = {"there": address is not None, "address": address, "asked_about": asked_about}
        return self._post_command(post_id, "settle", body)

    def _post_command(self, post_id: str, command: str, body: Any = None) -> PostedView:
        # A place may take a minute to answer, and an answer that is not waited for leaves the owner in doubt.
        return _parse(self._request("POST", f"/posts/{_segment(post_id)}/{command}", body=body, timeout=_SECONDS_FOR_A_START), _POST)

    def add_reviewer(self, name: str, *, may_spend: bool = False, may_publish: bool = False) -> InvitedReviewerView:
        body = {"name": name, "may_spend": may_spend, "may_publish": may_publish}
        return _parse(self._request("POST", "/reviewers", body=body), _INVITED)

    def reviewers(self) -> list[ReviewerView]:
        return _parse(self._request("GET", "/reviewers"), _REVIEWERS)

    def remove_reviewer(self, name: str) -> list[ReviewerView]:
        """End their token at once. What they have decided stays. Gives those who are left."""
        return _parse(self._request("POST", "/reviewers/remove", body={"name": name}), _REVIEWERS)
