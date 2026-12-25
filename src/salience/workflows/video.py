"""The two runs of a video: "plan" writes and prices it, "make" makes and checks it.

The workflow only orders the steps and ends them. Each step is one activity, which finds all it needs in the studio's
store, so it can be repeated by any worker. A run always ends with a look at what is still being made elsewhere: it is
cancelled, and a paid job that cannot be stopped gets a small run of its own that watches it to its end.

A run works on one revision of the video and on no other. "plan" goes on with those that it saves itself. "make" pays
only for what somebody said yes to, which is the plan of the run that `plan_job_id` names. And a video has one run at
a time.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError, is_cancelled_exception
from temporalio.exceptions import TimeoutError as StepTimeout
from temporalio.exceptions import TimeoutType

VIDEO_WORKFLOW_TYPE = "VideoWorkflow"
FOLLOW_UP_WORKFLOW_TYPE = "VideoFollowUpWorkflow"
PHASES = ("plan", "make")

# How a step says that its shot is missing: for good, for a person's word, or since nothing is paid beside another one.
NOT_MADE, ASKS, WAITS = "NotMade", "Asks", "Waits"

# Changing this needs a patch marker, `workflow.patched("video-limit-...")`. A run that is under way keeps the timer
# that it began with. With another number here its replay breaks at the old limit, again and again until the new one is
# over.
VIDEO_LIMIT = timedelta(hours=2)
# Runs that began with the first offers try one again that breaks, and look for no music after them.
_PREVIEW_PATCH = "video-preview-v1"
_OFFERS_PATCH, _FIRST_OFFERS_PATCH = "video-offers-v2", "video-offers-v1"
_IS_OFFERED = "Look at it, then take it"  # what the sentence of a shot says that has a clip for a person to take
_HOW_TO_TAKE = (
    "To take a clip: “content base video show VIDEO” names its id. “content base video save VIDEO --take ID --to "
    "FILE.mp4” lets you see it, and “content base video choose-take VIDEO ID” takes it."
)
_THEN_ASKED = "Then you answer for it, and you are asked before the video goes out."
_TIME_FOR_OFFERS = timedelta(minutes=20)  # that has to be left of a run before clips in doubt are looked at once more
_AT_ONCE = 2  # shots, or a shot and the music
_ROUNDS = 3  # how often the shots are gone through, since a new length can make a take too short
# The beats of a step that works come every few seconds, so a worker that died is noticed within this time.
_HEARTBEAT = timedelta(seconds=45)
_TRIES = 5
_LOST_AT_MOST = 20  # tries whose worker was lost; a step that kills its worker each time must come to an end too
_LONGEST_PAUSE_SECONDS = 30
# The most that one try of a step may take, however well it goes.
_LIMITS = {
    "begin": timedelta(minutes=2),
    "ending": timedelta(minutes=2),
    "write": timedelta(minutes=30),
    "price": timedelta(minutes=60),
    "speak": timedelta(minutes=45),
    "preview": timedelta(minutes=5),
    "shots": timedelta(minutes=2),
    "shoot": timedelta(minutes=20),
    "offer": timedelta(minutes=5),
    "music": timedelta(minutes=30),
    "edit": timedelta(minutes=45),
    "inspect": timedelta(minutes=45),
    "stop": timedelta(minutes=15),
    "stop_late": timedelta(minutes=15),
    "complete": timedelta(minutes=2),
    "follow_up": timedelta(minutes=30),
}
_FOLLOWED_AT_MOST = 1000  # looks; a job that says nothing is given up by then
_LOOKS_IN_ONE_RUN = 200


@dataclass(frozen=True)
class VideoRequest:
    production_id: str
    phase: str
    revision: int | None = None  # the only one that this run works on; None for the one that is there when it begins
    # For "make": the job of the run whose plan somebody said yes to. Without it only free tools are used.
    plan_job_id: str | None = None
    # Whether a person looks at this video before it goes out. Then a clip that no tool can judge is offered to them.
    a_person_decides: bool = False
    contract_version: str = "VideoRunRequest@v1"

    def __post_init__(self) -> None:
        if self.contract_version != "VideoRunRequest@v1":
            raise ValueError("unsupported video request contract")
        if not self.production_id or self.phase not in PHASES:
            raise ValueError("a video run needs a production and is either 'plan' or 'make'")


@dataclass(frozen=True)
class ShotRequest:
    video: VideoRequest
    shot_id: str


@dataclass(frozen=True)
class LateStop:
    """The stop of a run that could not do it itself."""

    production_id: str
    workflow_id: str


@dataclass(frozen=True)
class VideoEnding:
    """How the steps of a run ended, for the last step to record."""

    production_id: str
    phase: str
    state: str  # "succeeded", "denied", "failed" or "cancelled"
    denial_reason: str | None = None
    revision: int | None = None  # that was planned or made; None when the run was not let begin
    plan: dict[str, Any] | None = None
    stopped: list[dict[str, Any]] = field(default_factory=list)
    took: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VideoResult:
    state: str
    job_id: str
    trace_id: str
    output: dict[str, Any]


async def _execute(
    name: str, argument: Any, is_over: Callable[[], bool] = lambda: False, *, tries: int | None = None
) -> Any:
    """One step, tried again when it breaks, unless what it is for `is_over`.

    Being told to stop reaches only the try that is under way. When that one ends by breaking or with its worker, the
    next one would hear nothing of it. So a step that is over raises the cancel and is not begun again.

    A try whose worker was lost says nothing against the step: the computer may have slept, or the worker was started
    again. So it uses up none of the tries, which Temporal's own retries could not tell apart.
    """
    broke = lost = 0
    while True:
        if is_over():
            raise asyncio.CancelledError
        try:
            return await workflow.execute_activity(
                f"salience.video.{name}",
                argument,
                start_to_close_timeout=_LIMITS[name],
                heartbeat_timeout=_HEARTBEAT,
                retry_policy=RetryPolicy(maximum_attempts=1),
                # A stopped step is waited for until it has really ended, so nothing works on when the run is over.
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
            )
        except ActivityError as error:
            if is_over():
                raise asyncio.CancelledError from error
            is_final = isinstance(error.cause, ApplicationError) and error.cause.non_retryable
            if is_final or is_cancelled_exception(error):
                raise
            if _was_lost(error.cause):
                lost += 1
            else:
                broke += 1
            if broke >= (tries or _TRIES) or lost >= _LOST_AT_MOST:
                raise
        await asyncio.sleep(min(_LONGEST_PAUSE_SECONDS, 2 ** max(1, broke)))


def _was_lost(cause: BaseException | None) -> bool:
    """Whether a try ended with its worker and not by itself: the worker was stopped, or fell silent."""
    if isinstance(cause, ApplicationError):
        return cause.type == "WorkerShutdown"
    return isinstance(cause, StepTimeout) and cause.type == TimeoutType.HEARTBEAT


class _Group:
    """Steps that go on beside each other, until one of them fails for good."""

    is_over = False


@workflow.defn(name=VIDEO_WORKFLOW_TYPE)
class VideoWorkflow:
    def __init__(self) -> None:
        self._stop_asked = False
        self._ending = False
        self._deadline: datetime | None = None
        self._revision: int | None = None  # that the run works on, once it was let begin
        self._plan: dict[str, Any] | None = None
        self._missing: dict[str, str] = {}  # the shots that could not be made, with why and what helps
        self._waiting: set[str] = set()  # those of them that only wait for the others
        self._is_given_up = False  # whether one of them needs more than a person's word
        self._took: dict[str, float] = {}  # seconds by part, further tries and waiting included

    @workflow.signal
    def request_cancellation(self) -> None:
        self._stop_asked = True

    @workflow.run
    async def run(self, request: VideoRequest) -> VideoResult:
        self._deadline = workflow.now() + VIDEO_LIMIT
        steps = asyncio.create_task(self._steps(request))
        try:
            await workflow.wait_condition(lambda: steps.done() or self._stop_asked, timeout=VIDEO_LIMIT)
        except asyncio.TimeoutError:
            pass
        except asyncio.CancelledError:
            self._stop_asked = True
        out_of_time, is_cut_off = self._is_out_of_time(), self._is_over()
        self._ending = True
        if is_cut_off:
            # Before anything else, so that the store refuses whatever a step still orders before it hears of the end.
            marking = asyncio.create_task(self._mark_the_end(request))
            steps.cancel()
            await workflow.wait([steps, marking])
        state, reason = _how_it_ended(
            steps, stop_asked=self._stop_asked, out_of_time=out_of_time, missing=self._what_is_missing(request)
        )
        # A run that was not let begin has made nothing. What still runs may be another one's.
        stopped = await self._stop_what_still_runs(request) if self._revision is not None else []
        result: VideoResult = await workflow.execute_activity(
            "salience.video.complete",
            VideoEnding(
                production_id=request.production_id,
                phase=request.phase,
                state=state,
                denial_reason=reason,
                revision=self._revision,
                plan=self._plan,
                stopped=stopped,
                took=self._took,
            ),
            start_to_close_timeout=_LIMITS["complete"],
            heartbeat_timeout=_HEARTBEAT,
            # The run is not over before its end is recorded.
            # Without a job row there is nothing to record it on, however often it is tried.
            retry_policy=RetryPolicy(maximum_interval=timedelta(minutes=1), non_retryable_error_types=["KeyError"]),
            result_type=VideoResult,
        )
        return result

    def _is_out_of_time(self) -> bool:
        return self._deadline is not None and workflow.now() >= self._deadline

    def _is_over(self) -> bool:
        """Asked by the clock and the signal themselves: a step can wake up in the same moment as the run, and first."""
        return self._ending or self._stop_asked or self._is_out_of_time()

    async def _mark_the_end(self, request: VideoRequest) -> None:
        try:
            await _execute("ending", request)
        except ActivityError:
            pass  # the steps are told to stop all the same

    async def _do(self, name: str, argument: Any, group: _Group | None = None, *, tries: int | None = None) -> Any:
        """One step, unless the run or its group is over. One that ended well in that moment must not lead to more."""

        def is_over() -> bool:
            return self._is_over() or (group is not None and group.is_over)

        began = workflow.now()
        try:
            answer = await _execute(name, argument, is_over, tries=tries)
        except ActivityError:
            self._note_time(name, argument, began)
            raise
        self._note_time(name, argument, began)
        return answer

    def _note_time(self, name: str, argument: Any, began: datetime) -> None:
        if name not in ("begin", "shots"):
            part = argument.shot_id if isinstance(argument, ShotRequest) else name
            seconds = (workflow.now() - began).total_seconds()
            self._took[part] = round(self._took.get(part, 0) + seconds, 1)

    async def _steps(self, request: VideoRequest) -> str | None:
        """All steps of the phase. Why the finished video is not ready, if it is not."""
        self._revision = await self._do("begin", request)
        request = replace(request, revision=self._revision)
        if request.phase == "plan":
            self._revision = await self._do("write", request)
            plan: dict[str, Any] = await self._do("price", replace(request, revision=self._revision))
            self._plan, self._revision = plan, plan["revision"]
            return None
        await self._do("speak", request)
        if workflow.patched(_PREVIEW_PATCH):
            try:
                await self._do("preview", request, tries=1)
            except ActivityError as error:
                if is_cancelled_exception(error):
                    raise  # otherwise the video is made all the same
        for number in range(_ROUNDS):
            # A run that began before shots came by their wishes has them one by one.
            found: list[str | list[str]] = await self._do("shots", request)
            groups = [[one] if isinstance(one, str) else one for one in found]
            left = [[one for one in group if one not in self._missing] for group in groups]
            work: list[list[str | None]] = [[*group] for group in left if group]
            if number == 0:
                work.append([None])
            if not work:
                break
            await self._two_at_a_time(request, work)
        if self._missing and not request.a_person_decides:
            await self._offer_what_is_in_doubt(request)
        if self._missing:
            return self._what_is_missing(request)
        await self._do("edit", request)
        why_not: str | None = await self._do("inspect", request)
        return why_not

    def _what_is_missing(self, request: VideoRequest) -> str:
        if not self._missing:
            return ""
        return _what_is_missing(self._missing.values(), self._is_given_up, request.a_person_decides)

    async def _offer_what_is_in_doubt(self, request: VideoRequest) -> None:
        """Where nobody decides: look whether whoever reads the hold can take a clip that is only in doubt. That takes
        minutes for each shot, so it comes after every shot had its turn, and only while there is time for it."""
        is_new = workflow.patched(_OFFERS_PATCH)
        if not is_new and not workflow.patched(_FIRST_OFFERS_PATCH):
            return
        # One try can use up all the time that was asked for.
        tries = 1 if is_new else None
        for shot_id, says in sorted(self._missing.items(), key=lambda one: _number_in(one[1])):
            has_time = self._deadline is not None and self._deadline - workflow.now() >= _TIME_FOR_OFFERS
            if not has_time or shot_id in self._waiting or _IS_OFFERED in says:
                continue
            try:
                offered: dict[str, Any] = await self._do("offer", ShotRequest(request, shot_id), tries=tries)
            except ActivityError as error:
                if is_cancelled_exception(error):
                    raise
                continue  # the shot is held for its own reason
            if offered["is_made"]:
                del self._missing[shot_id]
            elif offered["says"]:
                self._missing[shot_id] = f"{says} {offered['says']}"
        if is_new and not self._missing:
            # While a shot was missing no music was paid for. A video can do without it.
            try:
                await self._do("music", request)
            except ActivityError as error:
                if is_cancelled_exception(error):
                    raise

    async def _two_at_a_time(self, request: VideoRequest, work: list[list[str | None]]) -> None:
        """Make these shots two at a time, those of one list one after the other. None is the music. One that cannot be
        made stops no other. When a step breaks for good the others are stopped, and have ended before it is told."""
        free, group = asyncio.Semaphore(_AT_ONCE), _Group()

        async def one(shots: list[str | None]) -> None:
            for shot_id in shots:
                async with free:
                    try:
                        await self._do(
                            "music" if shot_id is None else "shoot",
                            request if shot_id is None else ShotRequest(request, shot_id),
                            group,
                        )
                    except ActivityError as error:
                        if is_cancelled_exception(error):
                            raise
                        # A video can do without music, but not without a shot.
                        if shot_id is not None and not self._is_missing(shot_id, error.cause):
                            raise

        tasks = [asyncio.create_task(one(shots)) for shots in work]
        try:
            await workflow.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        except asyncio.CancelledError:
            group.is_over = True
            await _end_all(tasks)
            raise
        group.is_over = True
        await _end_all(tasks)
        errors = [error for task in tasks if not task.cancelled() and (error := task.exception()) is not None]
        # One that was only stopped because of another one says nothing.
        real = [error for error in errors if not is_cancelled_exception(error)]
        for error in (*real, *errors):
            raise error

    def _is_missing(self, shot_id: str, cause: BaseException | None) -> bool:
        """Whether a step ended because this one shot cannot be made, and not the video. Then that is kept."""
        if not isinstance(cause, ApplicationError) or cause.type not in (NOT_MADE, ASKS, WAITS):
            return False
        self._missing[shot_id] = cause.message
        if cause.type == WAITS:
            self._waiting.add(shot_id)
        self._is_given_up = self._is_given_up or cause.type == NOT_MADE
        return True

    async def _stop_what_still_runs(self, request: VideoRequest) -> list[dict[str, Any]]:
        workflow_id = workflow.info().workflow_id
        not_stopped: str | None = None
        try:
            stopped: list[dict[str, Any]] = await _execute("stop", request)
        except ActivityError:
            # It is not known whether anything still runs, and nobody was asked to stop. The follow-up does both.
            not_stopped = workflow_id
            says = "It could not be found out what still runs at the services, so it is looked at again."
            stopped = [{"part": "", "tool": "", "result": "not_known", "says": says, "goes_on": True}]
        if any(one["goes_on"] for one in stopped):
            await workflow.start_child_workflow(
                VideoFollowUpWorkflow.run,
                args=[request.production_id, 0, not_stopped, request.a_person_decides],
                id=f"{workflow_id}-jobs",
                parent_close_policy=workflow.ParentClosePolicy.ABANDON,
            )
        return stopped


async def _end_all(tasks: list[asyncio.Task[None]]) -> None:
    for task in tasks:
        task.cancel()
    await workflow.wait(tasks)
    for task in tasks:
        if not task.cancelled():
            task.exception()  # read, or it is written to the log in full when the task is thrown away


def _number_in(says: str) -> int:
    """Which shot a sentence is about."""
    found = re.match(r"Shot (\d+)", says)
    return int(found[1]) if found else 0


def _what_is_missing(told: Iterable[str], is_given_up: bool, a_person_decides: bool) -> str:
    """All shots that need something, in their order, each with its own sentences, and what helps once for all."""
    says = sorted(told, key=_number_in)
    offers = any(_IS_OFFERED in one for one in says)
    how = [_HOW_TO_TAKE, *([] if a_person_decides else [_THEN_ASKED])] if offers else []
    helps = "Let what cannot be made show something else, or allow another tool for it."
    count = f"{len(says)} shots need something."
    return " ".join([*([count] if len(says) > 1 else []), *says, *how, *([helps] if is_given_up else [])])


def _how_it_ended(
    steps: asyncio.Task[str | None], *, stop_asked: bool, out_of_time: bool, missing: str
) -> tuple[str, str | None]:
    """The state and the reason. `missing` says which shots could not be made so far, if any."""
    error = None if steps.cancelled() else steps.exception()
    if error is None and not steps.cancelled():
        why_not = steps.result()
        return ("succeeded", None) if why_not is None else ("denied", why_not)
    if stop_asked:
        return "cancelled", None
    if out_of_time and (error is None or is_cancelled_exception(error)):
        # A computer that sleeps uses up this time too, so it does not mean that anything is broken.
        says = (
            "The video was not finished within 2 hours, so it was stopped. "
            "What is made already is kept: start it again, and it goes on where it was."
        )
        return "denied", f"{says} {missing}".rstrip()
    return _why(error)


def _why(error: BaseException | None) -> tuple[str, str]:
    """The state and the sentence for a step that failed for good."""
    cause = error
    while cause is not None:
        if _was_lost(cause):
            return "failed", "The worker that made the video stopped again and again."
        if isinstance(cause, StepTimeout):
            return "failed", "A step of making the video took too long."
        if isinstance(cause, ApplicationError) and cause.type in ("Held", NOT_MADE, ASKS, WAITS, "Trouble"):
            return ("failed" if cause.type == "Trouble" else "denied"), cause.message
        cause = cause.__cause__
    return "failed", "Making the video stopped with an error."


@workflow.defn(name=FOLLOW_UP_WORKFLOW_TYPE)
class VideoFollowUpWorkflow:
    """Watches the paid jobs of a stopped video until they end, so that their cost is known and their files are kept.

    `not_stopped` is the workflow of a run that could not ask the services to stop. Then that is done first.
    `a_person_decides` is as in the run, so that a clip which only a person can judge is kept for them to take."""

    @workflow.run
    async def run(
        self, production_id: str, looks: int, not_stopped: str | None = None, a_person_decides: bool = False
    ) -> None:
        followed = VideoRequest(production_id, "make", a_person_decides=a_person_decides)
        for _ in range(_LOOKS_IN_ONE_RUN):
            await asyncio.sleep(_pause(looks))
            looks += 1
            if not_stopped is not None:
                try:
                    await _execute("stop_late", LateStop(production_id, not_stopped))
                    not_stopped = None
                except ActivityError as error:
                    if is_cancelled_exception(error):
                        raise
            try:
                goes_on = await _execute("follow_up", followed)
            except ActivityError as error:
                if is_cancelled_exception(error):
                    raise
                goes_on = True
            if not (goes_on or not_stopped) or looks >= _FOLLOWED_AT_MOST:
                return
        workflow.continue_as_new(args=[production_id, looks, not_stopped, a_person_decides])


def _pause(looks: int) -> float:
    """Often at first, since most jobs end within minutes."""
    return 10 if looks < 30 else 60 if looks < 90 else 300
