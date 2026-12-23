"""The two runs of a video: "plan" writes and prices it, "make" makes and checks it.

The workflow only orders the steps and ends them. Each step is one activity, which finds all it needs in the studio's
store, so it can be repeated by any worker. A run always ends with a look at what is still being made elsewhere: it is
cancelled, and a paid job that cannot be stopped gets a small run of its own that watches it to its end.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError, ApplicationErrorCategory, is_cancelled_exception
from temporalio.exceptions import TimeoutError as StepTimeout
from temporalio.exceptions import TimeoutType

with workflow.unsafe.imports_passed_through():
    from salience.base.store import NotFound
    from salience.studio.bench import Held, Step, Trouble
    from salience.studio.contracts import ToolBroken
    from salience.studio.edit.ffmpeg import EditFailed
    from salience.studio.files import FileTrouble
    from salience.studio.inspect import why_not_ready
    from salience.studio.maker import Maker
    from salience.studio.production import Production, Render
    from salience.studio.pulse import NothingMoved, Pulse, watched
    from salience.studio.store import CannotRead
    from salience.workflows.persistence import CanonicalJobStore, CanonicalRun

VIDEO_WORKFLOW_TYPE = "VideoWorkflow"
FOLLOW_UP_WORKFLOW_TYPE = "VideoFollowUpWorkflow"
PHASES = ("plan", "make")

VIDEO_LIMIT = timedelta(hours=2)
_AT_ONCE = 2  # shots, or a shot and the music
_ROUNDS = 3  # how often the shots are gone through, since a new length can make a take too short
# The beats of a step that works come every few seconds, so a worker that died is noticed within this time.
_HEARTBEAT = timedelta(seconds=45)
_END_ROOM_SECONDS = 30.0  # a step ends itself this long before Temporal would give it to another worker
_STATUS_SECONDS = 20.0
_RETRIES = RetryPolicy(
    initial_interval=timedelta(seconds=2), maximum_interval=timedelta(seconds=30), maximum_attempts=5
)
# The most that one try of a step may take, however well it goes.
_LIMITS = {
    "begin": timedelta(minutes=2),
    "write": timedelta(minutes=30),
    "price": timedelta(minutes=60),
    "speak": timedelta(minutes=45),
    "shots": timedelta(minutes=2),
    "shoot": timedelta(minutes=100),
    "music": timedelta(minutes=30),
    "edit": timedelta(minutes=45),
    "inspect": timedelta(minutes=45),
    "stop": timedelta(minutes=15),
    "complete": timedelta(minutes=2),
    "follow_up": timedelta(minutes=30),
}
_FOLLOWED_AT_MOST = 1000  # looks; a job that says nothing is given up by then
_LOOKS_IN_ONE_RUN = 200

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VideoRequest:
    production_id: str
    phase: str
    # The revision that somebody said yes to. A video that was changed since is not made.
    revision: int | None = None
    contract_version: str = "VideoRunRequest@v1"

    def __post_init__(self) -> None:
        if self.contract_version != "VideoRunRequest@v1":
            raise ValueError("unsupported video request contract")
        if not self.production_id or self.phase not in PHASES:
            raise ValueError("a video run needs a production and is either 'plan' or 'make'")


@dataclass(frozen=True)
class ShotRequest:
    production_id: str
    shot_id: str


@dataclass(frozen=True)
class VideoEnding:
    """How the steps of a run ended, for the last step to record."""

    production_id: str
    phase: str
    state: str  # "succeeded", "denied", "failed" or "cancelled"
    denial_reason: str | None = None
    plan: dict[str, Any] | None = None
    stopped: list[dict[str, Any]] = field(default_factory=list)
    took: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VideoResult:
    state: str
    job_id: str
    trace_id: str
    output: dict[str, Any]


@dataclass
class VideoWorkflowState:
    store: CanonicalJobStore
    maker: Maker
    beat_seconds: float = 3.0


# --- The steps


class VideoActivities:
    def __init__(self, state: VideoWorkflowState) -> None:
        self._state = state
        self._maker = state.maker
        self._running: dict[str, asyncio.Task[Any]] = {}

    @activity.defn(name="salience.video.begin")
    async def begin(self, request: VideoRequest) -> None:
        async def work(step: Step) -> None:
            video = await step.video()
            run = await self._run()
            if (video.workspace_id, video.content_program_id) != (str(run.workspace_id), str(run.content_program_id)):
                raise Held("This video belongs to another program.")
            if request.revision is not None and video.revision != request.revision:
                raise Held("The video was changed after it was approved. Look at the plan again before it is made.")
            if request.phase == "make" and not video.shots:
                raise Held("This video has no plan yet, so it cannot be made.")

        await self._step("begin", request.production_id, work)

    @activity.defn(name="salience.video.write")
    async def write(self, request: VideoRequest) -> None:
        async def work(step: Step) -> None:
            await self._maker.write(step)

        await self._step("write", request.production_id, work)

    @activity.defn(name="salience.video.price")
    async def price(self, request: VideoRequest) -> dict[str, Any]:
        return await self._step("price", request.production_id, self._maker.price)

    @activity.defn(name="salience.video.speak")
    async def speak(self, request: VideoRequest) -> None:
        async def work(step: Step) -> None:
            await self._maker.speak(step)

        await self._step("speak", request.production_id, work)

    @activity.defn(name="salience.video.shots")
    async def shots(self, request: VideoRequest) -> list[str]:
        return list(await self._step("shots", request.production_id, self._maker.shots_to_make))

    @activity.defn(name="salience.video.shoot")
    async def shoot(self, request: ShotRequest) -> None:
        async def work(step: Step) -> None:
            await self._maker.shoot(step, request.shot_id)

        await self._step(f"shoot:{request.shot_id}", request.production_id, work)

    @activity.defn(name="salience.video.music")
    async def music(self, request: VideoRequest) -> bool:
        return await self._step("music", request.production_id, self._maker.find_music)

    @activity.defn(name="salience.video.edit")
    async def edit(self, request: VideoRequest) -> None:
        async def work(step: Step) -> None:
            await self._maker.edit(step)

        await self._step("edit", request.production_id, work)

    @activity.defn(name="salience.video.inspect")
    async def inspect(self, request: VideoRequest) -> str | None:
        """Why the video is not ready, or None when it is."""

        async def work(step: Step) -> str | None:
            render = await self._maker.inspect(step)
            return why_not_ready(await step.video(), render.checks)

        return await self._step("inspect", request.production_id, work)

    @activity.defn(name="salience.video.stop")
    async def stop(self, request: VideoRequest) -> list[dict[str, Any]]:
        """What became of each take that was still being made."""

        async def work(step: Step) -> list[dict[str, Any]]:
            return [
                {
                    "part": one.part,
                    "tool": one.tool_name,
                    "result": one.result,
                    "says": one.says,
                    "goes_on": one.goes_on,
                }
                for one in await self._maker.stop(step)
            ]

        return await self._step("stop", request.production_id, work)

    @activity.defn(name="salience.video.follow_up")
    async def follow_up(self, production_id: str) -> bool:
        """Whether any job of the video still goes on."""
        return await self._step("follow_up", production_id, self._maker.follow_up, has_a_run=False)

    @activity.defn(name="salience.video.complete")
    async def complete(self, ending: VideoEnding) -> VideoResult:
        run = await self._run()

        async def work(step: Step) -> dict[str, Any]:
            store = self._maker.bench.store
            video = await step.video()
            says = ending.denial_reason or _LAST_WORDS.get((ending.phase, ending.state), "The video was stopped.")
            await store.progress(video.production_id, says)
            return _output(ending, video, await _last_render(step, video), says, await self._maker.spent_micros(step))

        try:
            output = await self._step("complete", ending.production_id, work)
        except ApplicationError as error:
            if error.type != "Held":
                raise
            # There is no such video, or it cannot be read. The run ends all the same, saying so.
            output = _output(ending, None, None, str(error), 0)
        await self._state.store.complete_with_output(run, status=str(output["state"]), output=output)
        return VideoResult(
            state=str(output["state"]), job_id=str(run.job_id), trace_id=run.trace_context.trace_id, output=output
        )

    # --- Around every step

    async def _run(self) -> CanonicalRun:
        return await self._state.store.run_for_workflow(activity.info().workflow_id)

    async def _step[Answer](
        self,
        name: str,
        production_id: str,
        work: Callable[[Step], Awaitable[Answer]],
        *,
        has_a_run: bool = True,
    ) -> Answer:
        """Do one step, alone in this process, with beats while it is well and an end when it hangs.

        What it raises has a sentence for a person: `Held` when somebody has to change something, and `Trouble` when
        another try may help.
        """
        status = _Status(self._maker, production_id)
        pulse = Pulse(status.tell)
        key = f"{production_id}:{name}"
        limit = (activity.info().start_to_close_timeout or VIDEO_LIMIT).total_seconds()

        async def alone() -> Answer:
            earlier = self._running.get(key)
            if earlier is not None and not earlier.done():
                # Temporal gave the step out again, since this process slept or hung. The first try has to be over.
                earlier.cancel()
                with pulse.patience(900):
                    await asyncio.wait({earlier})
            this = asyncio.current_task()
            assert this is not None
            self._running[key] = this
            try:
                run_job_id = str((await self._run()).job_id) if has_a_run else None
                return await work(self._maker.step(production_id, pulse, run_job_id))
            finally:
                if self._running.get(key) is this:
                    del self._running[key]

        try:
            return await watched(
                alone(),
                pulse,
                beat=status.beat,
                every=self._state.beat_seconds,
                hard_seconds=max(limit / 2, limit - _END_ROOM_SECONDS),
            )
        except (Held, CannotRead) as error:
            raise _told(error, "Held", non_retryable=True) from None
        except NotFound:
            raise _told(Held("There is no such video."), "Held", non_retryable=True) from None
        except (Trouble, NothingMoved, ToolBroken, FileTrouble, EditFailed) as error:
            raise _told(error, "Trouble") from None
        except Exception as error:
            logger.exception("a step of a video stopped with an error: %s", name)
            raise ApplicationError(type(error).__name__, type="Error") from None
        finally:
            await status.close()


def _told(error: Exception, kind: str, *, non_retryable: bool = False) -> ApplicationError:
    return ApplicationError(
        str(error), type=kind, non_retryable=non_retryable, category=ApplicationErrorCategory.BENIGN
    )


class _Status:
    """Beats for Temporal, and what is being done for whoever watches the video.

    Both come only while the step is well. So a video whose progress time stands still has a step that is stuck.
    """

    def __init__(self, maker: Maker, production_id: str) -> None:
        self._store = maker.bench.store
        self._production_id = production_id
        self._says: str | None = None
        self._written = time.monotonic()
        self._writing: asyncio.Task[None] | None = None

    async def tell(self, sentence: str) -> None:
        self._says = sentence
        await self._write()

    def beat(self) -> None:
        activity.heartbeat()
        is_old = time.monotonic() - self._written > _STATUS_SECONDS
        if self._says is not None and is_old and (self._writing is None or self._writing.done()):
            self._writing = asyncio.create_task(self._write())

    async def _write(self) -> None:
        self._written = time.monotonic()
        try:
            await self._store.progress(self._production_id, self._says or "")
        except Exception as error:
            # A status that cannot be written is no reason to stop the work.
            logger.warning("the status of a video could not be written: %s", type(error).__name__)

    async def close(self) -> None:
        if self._writing is not None:
            await asyncio.wait({self._writing})


# --- What a run says at its end

_LAST_WORDS = {
    ("plan", "succeeded"): "The plan of the video is ready.",
    ("make", "succeeded"): "The video is made and checked.",
}


async def _last_render(step: Step, video: Production) -> Render | None:
    """The file of the video as it is wanted now, if it was made."""
    renders = await step.store.renders(video.production_id)
    return next((one for one in reversed(renders) if one.revision == video.revision), None)


def _output(
    ending: VideoEnding, video: Production | None, render: Render | None, says: str, spent_micros: int
) -> dict[str, Any]:
    state = ending.state if video is not None else "failed"
    return {
        "contract_version": "VideoRun@v1",
        "state": state,
        "phase": ending.phase,
        "production_id": ending.production_id,
        "revision": video.revision if video else None,
        "video_sha256": render.file_sha256 if render else None,
        "captions_sha256": render.captions_sha256 if render else None,
        "credits": list(render.credits) if render else [],
        "seconds": render.seconds if render else None,
        "checks": [check.model_dump(mode="json") for check in render.checks] if render else [],
        "doing": says,
        "spent_micros": spent_micros,
        "took": ending.took,
        "plan": ending.plan,
        "stopped": ending.stopped,
        "denial_reason": says if state in ("denied", "failed") else None,
    }


# --- The workflows


async def _execute(name: str, argument: Any) -> Any:
    return await workflow.execute_activity(
        f"salience.video.{name}",
        argument,
        start_to_close_timeout=_LIMITS[name],
        heartbeat_timeout=_HEARTBEAT,
        retry_policy=_RETRIES,
        # A stopped step is waited for until it has really ended, so nothing works on when the run is over.
        cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
    )


@workflow.defn(name=VIDEO_WORKFLOW_TYPE)
class VideoWorkflow:
    def __init__(self) -> None:
        self._stop_asked = False
        self._ending = False
        self._plan: dict[str, Any] | None = None
        self._took: dict[str, float] = {}  # seconds by part, further tries and waiting included

    @workflow.signal
    def request_cancellation(self) -> None:
        self._stop_asked = True

    @workflow.run
    async def run(self, request: VideoRequest) -> VideoResult:
        steps = asyncio.create_task(self._steps(request))
        out_of_time = False
        try:
            await workflow.wait_condition(lambda: steps.done() or self._stop_asked, timeout=VIDEO_LIMIT)
        except asyncio.TimeoutError:
            out_of_time = True
        except asyncio.CancelledError:
            self._stop_asked = True
        self._ending = True
        if not steps.done():
            steps.cancel()
            await workflow.wait([steps])
        state, reason = _how_it_ended(steps, stop_asked=self._stop_asked, out_of_time=out_of_time)
        stopped = await self._stop_what_still_runs(request)
        return await workflow.execute_activity(
            "salience.video.complete",
            VideoEnding(request.production_id, request.phase, state, reason, self._plan, stopped, self._took),
            start_to_close_timeout=_LIMITS["complete"],
            heartbeat_timeout=_HEARTBEAT,
            # The run is not over before its end is recorded.
            # Without a job row there is nothing to record it on, however often it is tried.
            retry_policy=RetryPolicy(maximum_interval=timedelta(minutes=1), non_retryable_error_types=["KeyError"]),
            result_type=VideoResult,
        )

    async def _do(self, name: str, argument: Any) -> Any:
        """One step, unless the run is ending. A step that ended well in the moment of a stop must not lead to more."""
        if self._ending:
            raise asyncio.CancelledError
        began = workflow.now()
        try:
            answer = await _execute(name, argument)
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
        await self._do("begin", request)
        if request.phase == "plan":
            await self._do("write", request)
            self._plan = await self._do("price", request)
            return None
        await self._do("speak", request)
        for number in range(_ROUNDS):
            shots: list[str] = await self._do("shots", request)
            work = [("shoot", ShotRequest(request.production_id, shot_id)) for shot_id in shots]
            if number == 0:
                work.append(("music", request))
            if not work:
                break
            await self._two_at_a_time(work)
        await self._do("edit", request)
        why_not: str | None = await self._do("inspect", request)
        return why_not

    async def _two_at_a_time(self, work: list[tuple[str, Any]]) -> None:
        """Do these steps two at a time. When one fails for good the others are stopped, and have ended before it is
        told."""
        free = asyncio.Semaphore(_AT_ONCE)

        async def one(name: str, argument: Any) -> None:
            async with free:
                try:
                    await self._do(name, argument)
                except ActivityError as error:
                    # A video can do without music, but not without a shot.
                    if name != "music" or is_cancelled_exception(error):
                        raise

        tasks = [asyncio.create_task(one(name, argument)) for name, argument in work]
        try:
            await workflow.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        except asyncio.CancelledError:
            await _end_all(tasks)
            raise
        await _end_all(tasks)
        errors = [error for task in tasks if not task.cancelled() and (error := task.exception()) is not None]
        # One that was only stopped because of another one says nothing.
        real = [error for error in errors if not is_cancelled_exception(error)]
        for error in (*real, *errors):
            raise error

    async def _stop_what_still_runs(self, request: VideoRequest) -> list[dict[str, Any]]:
        try:
            stopped: list[dict[str, Any]] = await _execute("stop", request)
        except ActivityError:
            # It is not known whether anything still runs, so somebody has to go on looking.
            says = "It could not be found out what still runs at the services, so it is looked at again."
            stopped = [{"part": "", "tool": "", "result": "not_known", "says": says, "goes_on": True}]
        if any(one["goes_on"] for one in stopped):
            await workflow.start_child_workflow(
                VideoFollowUpWorkflow.run,
                args=[request.production_id, 0],
                id=f"{workflow.info().workflow_id}-jobs",
                parent_close_policy=workflow.ParentClosePolicy.ABANDON,
            )
        return stopped


async def _end_all(tasks: list[asyncio.Task[None]]) -> None:
    for task in tasks:
        task.cancel()
    await workflow.wait(tasks)


def _how_it_ended(steps: asyncio.Task[str | None], *, stop_asked: bool, out_of_time: bool) -> tuple[str, str | None]:
    error = None if steps.cancelled() else steps.exception()
    if error is None and not steps.cancelled():
        why_not = steps.result()
        return ("succeeded", None) if why_not is None else ("denied", why_not)
    if out_of_time:
        return "failed", "The video was not finished after 2 hours, so it was stopped."
    if stop_asked and (steps.cancelled() or is_cancelled_exception(error)):
        return "cancelled", None
    return _why(error)


def _why(error: BaseException | None) -> tuple[str, str]:
    """The state and the sentence for a step that failed for good."""
    cause = error
    while cause is not None:
        if isinstance(cause, StepTimeout):
            if cause.type == TimeoutType.HEARTBEAT:
                return "failed", "The worker that made the video stopped responding."
            return "failed", "A step of making the video took too long."
        if isinstance(cause, ApplicationError) and cause.type in ("Held", "Trouble"):
            return ("denied" if cause.type == "Held" else "failed"), cause.message
        cause = cause.__cause__
    return "failed", "Making the video stopped with an error."


@workflow.defn(name=FOLLOW_UP_WORKFLOW_TYPE)
class VideoFollowUpWorkflow:
    """Watches the paid jobs of a stopped video until they end, so that their cost is known and their files are kept."""

    @workflow.run
    async def run(self, production_id: str, looks: int) -> None:
        for _ in range(_LOOKS_IN_ONE_RUN):
            await asyncio.sleep(_pause(looks))
            looks += 1
            try:
                goes_on = await _execute("follow_up", production_id)
            except ActivityError as error:
                if is_cancelled_exception(error):
                    raise
                goes_on = True
            if not goes_on or looks >= _FOLLOWED_AT_MOST:
                return
        workflow.continue_as_new(args=[production_id, looks])


def _pause(looks: int) -> float:
    """Often at first, since most jobs end within minutes."""
    return 10 if looks < 30 else 60 if looks < 90 else 300
