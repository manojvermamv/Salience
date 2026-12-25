"""The steps of a video's runs, each an activity that any worker can repeat.

Around every step are beats while it is well, one try at a time in this process, and an end that a person can read.
"""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from temporalio import activity
from temporalio.client import WorkflowExecutionStatus
from temporalio.exceptions import ApplicationError, ApplicationErrorCategory
from temporalio.service import RPCError, RPCStatusCode

from salience.base.store import NotFound
from salience.studio.approval import Approval
from salience.studio.bench import Held, NotMade, Step, Trouble, WaitsForOthers
from salience.studio.contracts import ToolBroken
from salience.studio.edit.ffmpeg import EditFailed
from salience.studio.edit.still import HEADLINE_SECONDS, still_of
from salience.studio.files import FileTrouble
from salience.studio.inspect import how_to_accept, notes, why_not_ready
from salience.studio.maker import Maker
from salience.studio.production import Production, Render
from salience.studio.shoot import may_be_taken
from salience.studio.pulse import NothingMoved, Pulse, watched
from salience.studio.store import CannotRead
from salience.studio.voices import has_all_voices, laid_out
from salience.told import kind_and_place
from salience.workflows.persistence import CanonicalJobStore, CanonicalRun
from salience.workflows.video import (
    ASKS,
    NOT_MADE,
    VIDEO_LIMIT,
    WAITS,
    LateStop,
    ShotRequest,
    VideoEnding,
    VideoRequest,
    VideoResult,
)

_END_ROOM_SECONDS = 30.0  # a step ends itself this long before Temporal would give it to another worker
_STATUS_SECONDS = 20.0
_PICTURE_SECONDS = 60.0  # the last step has two minutes
_JOIN_SECONDS = 0.6  # a shot can come out of the one before it this much earlier

_ANOTHER = (
    "Another run of this video is still going, or still being stopped. "
    "Wait until it has ended, then start this one again."
)

logger = logging.getLogger(__name__)


@dataclass
class VideoWorkflowState:
    store: CanonicalJobStore
    maker: Maker
    beat_seconds: float = 3.0


class VideoActivities:
    def __init__(self, state: VideoWorkflowState) -> None:
        self._state = state
        self._maker = state.maker
        self._running: dict[str, asyncio.Task[Any]] = {}

    @activity.defn(name="salience.video.begin")
    async def begin(self, request: VideoRequest) -> int:
        """The revision that the run works on."""

        async def work(step: Step) -> int:
            video = await self._maker.bench.store.get(request.production_id)
            run = await self._run()
            if (video.workspace_id, video.content_program_id) != (str(run.workspace_id), str(run.content_program_id)):
                raise Held("This video belongs to another program.")
            over = await self._refuse_beside_another(run, request.production_id)
            planned = None
            if request.plan_job_id is not None:
                plan = await self._state.store.approved_plan(request.plan_job_id, request.production_id)
                if plan is None:
                    raise Held("The plan that was approved cannot be found, so the video is not made.")
                planned = plan["revision"]
            if any(wanted not in (None, video.revision) for wanted in (request.revision, planned)):
                raise Held("The video was changed after it was approved. Look at the plan again before it is made.")
            if request.phase == "make" and not (video.shots and has_all_voices(video)):
                raise Held("This video has no whole plan yet, so it cannot be made.")
            began = await self._state.store.begin_video_run(run, request.production_id, over)
            if began == "another":
                raise Held(_ANOTHER)
            if began == "over":
                raise Held("This run was stopped, or another one took its place, before it began.")
            return video.revision

        return await self._step("begin", request, work)

    async def _refuse_beside_another(self, run: CanonicalRun, production_id: str) -> list[str]:
        """Two runs of one video would cancel each other's work, and pay for it twice. Gives the workflows of the other
        runs that are over, though they never told their end."""
        over = []
        for other in await self._state.store.other_video_runs(run, production_id):
            try:
                described = await activity.client().get_workflow_handle(other.workflow_id).describe()
            except RPCError as error:
                if error.status != RPCStatusCode.NOT_FOUND:
                    raise Trouble(
                        "It could not be found out whether another run of this video is still going."
                    ) from None
                # It was not started yet, or was lost with its server. From here on it cannot begin.
                await self._state.store.give_up_video_run(other.workflow_id)
                over.append(other.workflow_id)
                continue
            if described.status != WorkflowExecutionStatus.RUNNING:
                over.append(other.workflow_id)
            elif other.has_begun or other.is_earlier:
                raise Held(_ANOTHER)
        return over

    @activity.defn(name="salience.video.ending")
    async def ending(self, request: VideoRequest) -> None:
        """Mark the run's job, after which the store lets it begin nothing more."""

        async def work(step: Step) -> None:
            await self._state.store.mark_video_run_ending(await self._run())

        await self._step("ending", replace(request, revision=None), work)

    @activity.defn(name="salience.video.write")
    async def write(self, request: VideoRequest) -> int:
        """The revision that the script is in."""

        async def work(step: Step) -> int:
            return (await self._maker.write(step)).revision

        return await self._step("write", request, work)

    @activity.defn(name="salience.video.price")
    async def price(self, request: VideoRequest) -> dict[str, Any]:
        return await self._step("price", request, self._maker.price)

    @activity.defn(name="salience.video.speak")
    async def speak(self, request: VideoRequest) -> None:
        async def work(step: Step) -> None:
            await self._maker.speak(step)

        await self._step("speak", request, work)

    @activity.defn(name="salience.video.preview")
    async def preview(self, request: VideoRequest) -> None:
        async def work(step: Step) -> None:
            await self._maker.preview(step)

        await self._step("preview", request, work)

    @activity.defn(name="salience.video.shots")
    async def shots(self, request: VideoRequest) -> list[list[str]]:
        """Those that are to be made, with those together that wish for the same."""
        return [list(group) for group in await self._step("shots", request, self._maker.shots_by_wish)]

    @activity.defn(name="salience.video.shoot")
    async def shoot(self, request: ShotRequest) -> None:
        async def work(step: Step) -> None:
            await self._maker.shoot(step, request.shot_id)

        await self._step(f"shoot:{request.shot_id}", request.video, work)

    @activity.defn(name="salience.video.offer")
    async def offer(self, request: ShotRequest) -> dict[str, Any]:
        """Whether a shot that could not be made has a clip after all, or one that a person can take."""

        async def work(step: Step) -> dict[str, Any]:
            found = await self._maker.offer(step, request.shot_id)
            return {"is_made": found.is_made, "says": found.says}

        return await self._step(f"offer:{request.shot_id}", request.video, work)

    @activity.defn(name="salience.video.music")
    async def music(self, request: VideoRequest) -> bool:
        return await self._step("music", request, self._maker.find_music)

    @activity.defn(name="salience.video.edit")
    async def edit(self, request: VideoRequest) -> None:
        async def work(step: Step) -> None:
            await self._maker.edit(step)

        await self._step("edit", request, work)

    @activity.defn(name="salience.video.inspect")
    async def inspect(self, request: VideoRequest) -> str | None:
        """Why the video is not ready, or None when it is."""

        async def work(step: Step) -> str | None:
            video = await step.video()
            render = await self._maker.inspect(step)
            # What was made is told in any case. But nobody wants it any more when it was changed meanwhile.
            await step.video()
            why_not = why_not_ready(video, render.checks)
            offers = how_to_accept(video, render.checks) if why_not and step.a_person_decides else ""
            return f"{why_not}{offers}" if why_not else None

        return await self._step("inspect", request, work)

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

        return await self._step("stop", replace(request, revision=None), work)

    @activity.defn(name="salience.video.stop_late")
    async def stop_late(self, late: LateStop) -> None:
        """The stop that a run could not do itself. Not when another run has begun meanwhile: it goes on with what is
        being made."""

        async def work(step: Step) -> None:
            run = await self._state.store.run_for_workflow(late.workflow_id)
            others = await self._state.store.other_video_runs(run, late.production_id)
            if not any(other.has_begun for other in others):
                await self._maker.stop(step)

        await self._step("stop_late", VideoRequest(late.production_id, "make"), work, has_a_run=False)

    @activity.defn(name="salience.video.follow_up")
    async def follow_up(self, request: VideoRequest) -> bool:
        """Whether any job of the video still goes on."""
        return await self._step("follow_up", request, self._maker.follow_up, has_a_run=False)

    @activity.defn(name="salience.video.complete")
    async def complete(self, ending: VideoEnding) -> VideoResult:
        run = await self._run()

        async def work(step: Step) -> dict[str, Any]:
            store = self._maker.bench.store
            video = await step.video()
            says = ending.denial_reason or _LAST_WORDS.get((ending.phase, ending.state), "The video was stopped.")
            if video.text is not None:
                says = _OF_A_TEXT.get(says, says)
            if ending.revision is not None:
                # Otherwise another run may be at work, whose status this is.
                await store.progress(video.production_id, says)
            render = await _last_render(step, ending.revision) if ending.phase == "make" else None
            offered = may_be_taken(video, await step.takes()) if ending.phase == "make" else []
            picture = await picture_for(step, render) if render is not None and ending.state == "succeeded" else None
            return _output(ending, video, render, says, await self._maker.spent_micros(step), offered, picture)

        try:
            output = await self._step("complete", VideoRequest(ending.production_id, ending.phase), work)
        except ApplicationError as error:
            if error.type != "Held":
                raise
            # There is no such video, or it cannot be read. The run ends all the same, saying so.
            output = _output(ending, None, None, str(error), 0, [], None)
        await self._state.store.complete_with_output(run, status=str(output["state"]), output=output)
        return VideoResult(
            state=str(output["state"]), job_id=str(run.job_id), trace_id=run.trace_context.trace_id, output=output
        )

    # --- Around every step

    async def _run(self) -> CanonicalRun:
        return await self._state.store.run_for_workflow(activity.info().workflow_id or "")

    async def _step[Answer](
        self,
        name: str,
        request: VideoRequest,
        work: Callable[[Step], Awaitable[Answer]],
        *,
        has_a_run: bool = True,
    ) -> Answer:
        """Do one step, alone in this process, with beats while it is well and an end when it hangs.

        What it raises has a sentence for a person: `Held` when somebody has to change something, and `Trouble` when
        another try may help.
        """
        status = _Status(self._maker, request.production_id)
        # What is looked at after a stop is not being made any more, and the video must not say so.
        pulse = Pulse(status.tell if has_a_run else None)
        key = f"{activity.info().workflow_id}:{name}"
        limit = (activity.info().start_to_close_timeout or VIDEO_LIMIT).total_seconds()
        hard_seconds = max(limit / 2, limit - _END_ROOM_SECONDS)
        ends = time.monotonic() + hard_seconds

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
                step = await self._as_allowed(request, pulse, has_a_run)
                step.ends = ends
                return await work(step)
            finally:
                if self._running.get(key) is this:
                    del self._running[key]

        try:
            return await watched(
                alone(),
                pulse,
                beat=status.beat,
                every=self._state.beat_seconds,
                hard_seconds=hard_seconds,
            )
        except NotMade as error:
            kind = WAITS if isinstance(error, WaitsForOthers) else ASKS if error.asks else NOT_MADE
            raise _told(error, kind, non_retryable=True) from None
        except (Held, CannotRead) as error:
            raise _told(error, "Held", non_retryable=True) from None
        except NotFound:
            raise _told(Held("There is no such video."), "Held", non_retryable=True) from None
        except (Trouble, NothingMoved, ToolBroken, FileTrouble, EditFailed) as error:
            raise _told(error, "Trouble") from None
        except Exception as error:
            # Only its kind and its place: the message can hold an address or a key.
            place = traceback.extract_tb(error.__traceback__)[-1]
            kind = type(error).__name__
            logger.error("step %s of a video stopped with %s at %s:%s", name, kind, place.filename, place.lineno)
            raise ApplicationError(type(error).__name__, type="Error") from None
        finally:
            await status.close()

    async def _as_allowed(self, request: VideoRequest, pulse: Pulse, has_a_run: bool) -> Step:
        """The step, with what its run may do and pay for."""
        step = self._maker.step(request.production_id, pulse)
        step.revision, step.is_planning, step.approval = request.revision, request.phase == "plan", Approval()
        step.a_person_decides = request.a_person_decides
        if has_a_run:
            run = await self._run()
            step.run_job_id, step.is_dry = str(run.job_id), run.dry_run
        if request.plan_job_id is not None:
            plan = await self._state.store.approved_plan(request.plan_job_id, request.production_id)
            step.approval = Approval.of(plan) if plan is not None else Approval()
        return step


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
# The same about a text. The workflow says some of these itself, and does not know what it is that it plans.
_OF_A_TEXT = {
    "The plan of the video is ready.": "The text is written and checked.",
    "The video was stopped.": "The text was stopped.",
    "The worker that made the video stopped again and again.": "The worker that wrote the text stopped again and again.",
    "A step of making the video took too long.": "A step of writing the text took too long.",
    _ANOTHER: _ANOTHER.replace("video", "text"),
    "The video was not finished within 2 hours, so it was stopped. "
    "What is made already is kept: start it again, and it goes on where it was.": "The text was not finished within 2 "
    "hours, so it was stopped. Start it again.",
    "Making the video stopped with an error.": "Writing the text stopped with an error.",
}


async def _last_render(step: Step, revision: int | None) -> Render | None:
    """The file of the video as this run was to make it, if it did."""
    renders = await step.store.renders(step.production_id)
    return next((one for one in reversed(renders) if one.revision == revision), None)


async def picture_for(step: Step, render: Render) -> str | None:
    """A clear moment of the first shot, kept as a picture that stands for the video before it plays. The video is as good
    without one, so what goes wrong here is only logged."""
    try:
        async with asyncio.timeout(_PICTURE_SECONDS):
            video = await step.video()
            shots = laid_out(video, await step.takes()).places
            until = shots.shots[0].frames / shots.fps if shots.shots else HEADLINE_SECONDS
            if len(video.shots) > 1 and video.shots[1].join != "cut":
                until -= _JOIN_SECONDS
            async with step.scratch() as folder:
                file = await step.kept_file(render.file_sha256)
                picture = await still_of(step.media, file, folder, until=until)
                return await step.bench.files.keep(picture) if picture is not None else None
    except Exception as error:
        logger.warning("a video has no picture, because making it stopped with %s", kind_and_place(error))
        return None


def _output(
    ending: VideoEnding,
    video: Production | None,
    render: Render | None,
    says: str,
    spent_micros: int,
    offered: list[dict[str, Any]],
    picture_sha256: str | None,
) -> dict[str, Any]:
    state = ending.state if video is not None else "failed"
    return {
        "contract_version": "VideoRun@v1",
        "state": state,
        "phase": ending.phase,
        "production_id": ending.production_id,
        "revision": ending.revision,
        "video_sha256": render.file_sha256 if render else None,
        "captions_sha256": render.captions_sha256 if render else None,
        "picture_sha256": picture_sha256,  # what stands for it before it plays
        "credits": list(render.credits) if render else [],
        "seconds": render.seconds if render else None,
        "checks": [check.model_dump(mode="json") for check in render.checks] if render else [],
        # Whoever decides whether it is published has to be shown these.
        "notes": notes(video, render.checks) if video and render else [],
        # Clips that a person may take with `ChooseTake`, after looking at them.
        "may_be_taken": offered,
        "doing": says,
        "spent_micros": spent_micros,
        "took": ending.took,
        "plan": ending.plan,
        "stopped": ending.stopped,
        "denial_reason": says if state in ("denied", "failed") else None,
    }
