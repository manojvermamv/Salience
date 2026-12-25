"""The runs that steps begin: started, waited for, asked to stop, and looked for when they were lost."""

import copy
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Literal, TypeIs

from salience.base import tries, videos
from salience.base.contracts import TERMINAL_STATES, Cycle, Goal, Stage
from salience.base.control import FINISHED, ControlCreativeRun, ControlIntelligenceRun, ControlPublicationRun
from salience.base.cycle_words import STEP_WORDS, refusal_sentence
from salience.base.holds import Hold, cause_of
from salience.base.payloads import CycleData, HaltableStage
from salience.base.steps.core import JOB_KEYS, Core, Step, logger, stage_job_id
from salience.base.store import NewEvent
from salience.shared.types import Detail

STAGE_DEADLINE_SECONDS = 900
DOES_NOT_STOP = (
    "The earlier run of this step was asked to stop and still goes on after an hour, so no new one was begun. "
    "Look whether the worker is running, then let it go on. Or end it and start a new one."
)
RUN_LOST = "The run of the {} step was lost: the program that runs the steps does not know it any more, so it has stopped."
ASK_AGAIN_AFTER = timedelta(minutes=10)  # a run that was asked to stop and is still there after this may have been lost
CANNOT_BE_STOPPED = (
    "The earlier run of this step could not be asked to stop for an hour, so no new one was begun. "
    "Look whether Temporal and the worker are running, then let it go on. Or end it and start a new one."
)
RECORD_NOT_FOUND_REASON = "a record it needs was not found"
# What has to be set up before a step can go on, by the code that a run gives.
PART_OF = {"feeds_not_usable": "feeds", "no_judge": "relevance_judge"}
IN_FLIGHT = ("running", "queued")
_VIDEO_IN_FLIGHT = (*IN_FLIGHT, "stopping")  # a video's run tells its end only when nothing of it works any more
HALT_KEYS: tuple[Literal["halt_requested_at", "halted_stage", "halt_failed"], ...] = (
    "halt_requested_at",
    "halted_stage",
    "halt_failed",
)


def has_a_run(stage: Stage) -> TypeIs[HaltableStage]:
    """Whether this stage starts a run, which can be asked to stop."""
    return stage in JOB_KEYS


def stop_not_sent(cycle: Cycle) -> bool:
    """Whether this cycle has stopped but its run could not be asked to, or may be there without the cycle knowing its
    id. Ending the cycle again then asks again."""
    return cycle.state == "stopped" and (cycle.data.get("halt_failed", False) or "run_key" in cycle.data)


class StartFailed(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class Runs(Core):
    async def _stop_what_was_lost(self, lost: Cycle, now: Cycle, run_key: str | None) -> None:
        """A step lost its save to a stop or to a change of the video, which cannot have seen the run that the step had
        just started. When asking it to stop fails too, a stopped cycle still has the run's key, so the status tells it
        and the next stop asks again. Another process that did the step as well has the same run, and that goes on."""
        is_over = now.state in TERMINAL_STATES
        if not has_a_run(lost.stage) or (run_key is None and not is_over):
            return
        is_wanted = not is_over and now.data.get("run_key") == run_key
        job_id = stage_job_id(lost.stage, lost.data)
        if job_id is not None and not is_wanted and job_id != stage_job_id(lost.stage, now.data):
            await self._cancel_run(lost.stage, job_id)

    async def _begin_anew(self, cycle: Cycle, data: CycleData) -> tuple[Cycle | None, list[NewEvent]]:
        """Forget the run of a research step, so that the next one is begun. One that has succeeded meanwhile is kept.
        No cycle when it is done; otherwise the one to save, because the run was asked to stop and still goes on."""
        events: list[NewEvent] = []
        run = await self._earlier_run(cycle.stage, data.get("research_job_id"))
        if run is not None and run.state not in FINISHED:
            events = await self._ask_to_stop("research", data, again=True)
            run = await self._earlier_run(cycle.stage, run.job_id)
            if run is not None and run.state not in FINISHED:
                return self._look_at_the_stop_later(cycle, data, events)
        if run is None or run.state != "succeeded":
            data.pop("research_job_id", None)
            data.pop("stage_started_at", None)
        for key in HALT_KEYS:
            data.pop(key, None)
        data.pop("stop_looks", None)
        return None, events

    def _look_at_the_stop_later(self, cycle: Cycle, data: CycleData, events: list[NewEvent]) -> Step:
        """Wait a little longer each time for a run that goes on although it has to stop. In the end its owner is asked."""
        later = tries.next_look_at_a_stop(data, self._clock())
        if later is not None:
            return replace(cycle, data=data, retry_at=later), events
        sentence = CANNOT_BE_STOPPED if data.get("halt_failed") else DOES_NOT_STOP
        held, told = self._held(cycle, data, Hold("needs_owner", sentence))
        return held, [*events, *told]

    def _was_asked_long_ago(self, data: CycleData) -> bool:
        asked = data.get("halt_requested_at")
        return asked is not None and self._clock() - datetime.fromisoformat(asked) >= ASK_AGAIN_AFTER

    def may_be_asked_again(self, cycle: Cycle) -> bool:
        """Whether stopping a stopped cycle once more can do anything: its run was never asked, or has not ended since."""
        return stop_not_sent(cycle) or (cycle.state == "stopped" and self._was_asked_long_ago(cycle.data))

    async def stop_left_over(self, cycle_id: str, stage: Stage, job_id: str) -> None:
        """Ask a run to stop whose cycle is over already."""
        cycle = await self._store.get_cycle(cycle_id)
        if not has_a_run(stage) or cycle.data.get("halted_stage") == stage:
            return
        if await self._cancel_run(stage, job_id) == "asked":
            # So that it is told as asked, and for how long: asking again does not make it younger.
            async with self._lock(cycle_id):
                cycle = await self._store.get_cycle(cycle_id)
                if job_id not in cycle.data.get("left_over_asked", {}):
                    data = copy.deepcopy(cycle.data)
                    data["left_over_asked"] = {job_id: self._clock().isoformat()}
                    await self._store.save_cycle(replace(cycle, data=data), [])

    async def _earlier_run(self, stage: Stage, job_id: str | None) -> Any:
        """The run this stage started, read now; None when it started none."""
        getters = {
            "research": self._control.get_intelligence,
            "brief": self._control.get_creative,
            "creative": self._control.get_creative,
            "publication": self._control.get_publication,
        }
        get = getters.get(stage)
        if not job_id or get is None:
            return None
        return await get(job_id)

    async def _ended_run(self, stage: Stage, data: CycleData) -> Any:
        """The run of a step that is over, read now. A video's run that was asked to stop and still goes on is asked
        once more: its workflow can be gone without a word, and only asking finds that out."""
        job_id = stage_job_id(stage, data)
        run = await self._earlier_run(stage, job_id)
        if run is None or run.state in FINISHED or "production_id" not in data:
            return run
        if "halt_requested_at" not in data and run.state != "stopping":
            return run
        if has_a_run(stage):
            await self._cancel_run(stage, job_id)
        return await self._earlier_run(stage, job_id)

    async def _find_lost_run(self, stage: Stage, data: CycleData) -> None:
        """Take up a run that was started when the save after it failed, by the key that was saved before it."""
        if "run_key" not in data or stage_job_id(stage, data) is not None:
            return
        run = await self._control.find_video(data["run_key"])
        if run is not None:
            data[JOB_KEYS[stage]] = run.job_id
            del data["run_key"]

    async def _ask_to_stop(
        self, stage: HaltableStage, data: CycleData, *, again: bool = False, pressed_at: datetime | None = None
    ) -> list[NewEvent]:
        """Ask the stage's run to stop and record that in `data`; returns the timeline line, if any.

        The run may take a while to stop, so the line only says it was asked. When asking failed the
        halt is still recorded (with `halt_failed`), so the status keeps listing the run until a read
        shows it ended, and the next stop asks again. A request that went out is only repeated after a while,
        because its run may have been lost, and only asking finds that out.
        `again`: nobody asked for this, so a try that fails like the one before is not told once more.
        `pressed_at`: when somebody pressed stop. A try that failed since then was for the same press, which is told
        once however often it is tried.
        """
        asked = data.get("halt_requested_at")
        same_press = pressed_at is not None and asked is not None and datetime.fromisoformat(asked) >= pressed_at
        failed_before = (again or same_press) and data.get("halt_failed", False)
        went_out = "halt_requested_at" in data and not data.get("halt_failed")
        if went_out and not again and not self._was_asked_long_ago(data):
            return []
        outcome = await self._cancel_run(stage, stage_job_id(stage, data))
        if outcome is None:
            # There is nothing left to stop, so an earlier request that failed no longer matters.
            for key in HALT_KEYS:
                data.pop(key, None)
            return []
        word = STEP_WORDS[stage]
        if outcome == "gone":
            for key in HALT_KEYS:
                data.pop(key, None)
            return [NewEvent("run_lost", RUN_LOST.format(word), {"stage": stage})]
        if went_out or (outcome == "failed" and failed_before):
            return []  # it says nothing new
        data["halt_requested_at"] = self._clock().isoformat()
        data["halted_stage"] = stage
        if outcome == "failed":
            data["halt_failed"] = True
            summary = f"The {word} step could not be asked to stop; it may still be running."
            return [NewEvent("stop_failed", summary, {"stage": stage})]
        data.pop("halt_failed", None)
        return [NewEvent("stop_requested", f"The {word} step was asked to stop.", {"stage": stage})]

    async def _cancel_run(self, stage: HaltableStage, job_id: str | None) -> Literal["asked", "failed", "gone"] | None:
        """Ask a step's run to stop. Never raises: a stop must always stop the cycle.

        None when there was nothing to ask (no run, a finished run, or the control plane sent
        nothing), "asked" when the request went out, "failed" when sending it failed, "gone" when the program that runs
        the steps surely has no such run any more, so that it counts as ended.
        """
        if not job_id:
            return None
        run: ControlIntelligenceRun | ControlCreativeRun | ControlPublicationRun | None
        try:
            if stage == "research":
                run = await self._control.get_intelligence(job_id)
            elif stage in ("brief", "creative"):
                run = await self._control.get_creative(job_id)
            else:
                run = await self._control.get_publication(job_id)
        except Exception:
            # Unsure whether it still runs, so it is asked to stop anyway.
            logger.exception("Reading the %s run %s failed; asking it to stop anyway", stage, job_id)
        else:
            if run is None or run.state in FINISHED:
                return None
        sent: ControlIntelligenceRun | ControlCreativeRun | ControlPublicationRun | None
        try:
            if stage == "research":
                sent = await self._control.cancel_intelligence(job_id)
            elif stage in ("brief", "creative"):
                sent = await self._control.cancel_creative(job_id)
            else:
                sent = await self._control.cancel_publication(job_id)
        except Exception:
            logger.exception("Asking the %s run %s to stop failed; the cycle stops anyway", stage, job_id)
            return "failed"
        if sent is None:
            return None
        return "gone" if sent.output.get("lost") else "asked"

    async def _job(
        self,
        cycle: Cycle,
        data: CycleData,
        start: Callable[[str], Awaitable[Any]],
        get: Callable[[str], Awaitable[Any]],
    ) -> tuple[Any, bool]:
        """Start the stage's run once, or read the one it started. Only stages in JOB_KEYS start a run."""
        job_key = JOB_KEYS[cycle.stage]
        job_id = data.get(job_key)
        if job_id:
            return await get(job_id), False
        try:
            run = await start(self._key(cycle, data))
        except KeyError as exc:
            # A KeyError's message is the missing key, usually an id; summaries never carry ids.
            raise StartFailed(RECORD_NOT_FOUND_REASON) from exc
        except (PermissionError, ValueError) as exc:
            raise StartFailed(self._why(cycle, exc)) from exc
        data[job_key] = run.job_id
        data["stage_started_at"] = self._clock().isoformat()
        return run, True

    def _past_deadline(self, data: CycleData) -> bool:
        started_at = data.get("stage_started_at")
        if not started_at:
            return False
        elapsed = self._clock() - datetime.fromisoformat(started_at)
        return elapsed > timedelta(seconds=STAGE_DEADLINE_SECONDS)

    async def _pending_or_failed(
        self, cycle: Cycle, data: CycleData, run: Any, started: bool, detail: Detail | None = None
    ) -> Step | None:
        """Handle a run that has not succeeded. Returns None when nothing changed.

        `detail` is what else the event of a refused or failed run should carry.
        """
        word = STEP_WORDS[cycle.stage]
        if run is not None and run.state in IN_FLIGHT:
            if started:
                return self._to(cycle, data, kind="stage_started", summary=f"The {word} step started.")
            if self._past_deadline(data):
                asked = await self._ask_to_stop(cycle.stage, data) if has_a_run(cycle.stage) else []
                late = f"The {word} step has not finished after 15 minutes."
                held, events = self._held(cycle, data, Hold(cause_of(cycle.stage, "run_overdue"), late))
                return held, [*events, *asked]
            return None
        if run is None:
            return self._held(cycle, data, Hold("needs_owner", f"The {word} step could not be found."))
        reason = run.output.get("denial_reason")
        code = run.output.get("failure_code") or reason
        prefix = f"The {word} step was refused" if run.state == "denied" else f"The {word} step did not finish"
        hold = Hold(cause_of(cycle.stage, code), refusal_sentence(prefix, str(reason or "")), part=PART_OF.get(str(code)))
        return self._held(cycle, data, hold, {"reason": reason, **(detail or {})})

    async def _video_not_done(
        self,
        cycle: Cycle,
        goal: Goal,
        data: CycleData,
        run: ControlCreativeRun | None,
        started: bool,
        phase: Literal["plan", "make"],
    ) -> Step | None:
        """Handle a video's run that has not succeeded. It may take hours, so only one that stands still is stopped."""
        doing = videos.about(goal.spec, "Planning the video" if phase == "plan" else "Making the video")
        if run is None:
            lost = f"The run that was {doing[0].lower()}{doing[1:]} could not be found. {videos.RESUMING_HELPS}"
            return self._held(cycle, data, Hold("needs_owner", lost))
        if run.state in _VIDEO_IN_FLIGHT:
            if started:
                return self._to(cycle, data, kind="stage_started", summary=f"{doing} started.")
            video = await self._videos.get(data["production_id"]) if self._videos is not None else None
            at = video.progress_at if video is not None else None
            if not self._progress.stands_still(run.job_id, at, self._clock()):
                return None
            self._progress.forget(run.job_id)
            asked = await self._ask_to_stop(cycle.stage, data) if has_a_run(cycle.stage) else []
            held, events = self._held(cycle, data, Hold("needs_owner", videos.about(goal.spec, videos.STOOD_STILL)))
            return held, [*events, *asked]
        self._progress.forget(run.job_id)
        why = videos.why_not_done(run.output, run.state, goal.spec)
        summary = why or f"{doing} was stopped before it was done. {videos.RESUMING_HELPS}"
        detail: Detail = {"reason": run.output.get("denial_reason")}
        for key in ("video_sha256", "may_be_taken", "stopped", "notes"):
            if run.output.get(key):
                detail[key] = run.output[key]
        return self._held(cycle, data, Hold("needs_owner", summary), detail)
