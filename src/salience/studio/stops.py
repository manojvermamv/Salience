"""What becomes of unfinished takes when a video is stopped: they are cancelled, or watched until they end."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from salience.base.store import Conflict
from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import Check, Job, ToolBroken
from salience.studio.edit.ffmpeg import EditFailed
from salience.studio.jobs import (
    alone_with,
    cancel,
    clear,
    cut_to_a_sentence,
    end_without_a_file,
    is_lost,
    look_once,
    may_still_be_starting,
    newest,
    part_name,
    start_again,
    tool_of,
)
from salience.studio.production import Production, Take
from salience.studio.store import Ending
from salience.studio.takes import Judge, Verdict, keep

# A job that its service says nothing of for so long is a person's question.
_LONGEST_FOLLOWED_SECONDS = 86_400.0


@dataclass(frozen=True)
class Stopped:
    """What became of one unfinished take when its video was stopped. `says` is a sentence for a person."""

    part: str
    tool_name: str
    result: Literal["cancelled", "asked", "still_running", "too_late", "not_known"]
    says: str
    goes_on: bool  # whether it has to be watched until it ends


async def stop(step: Step, video: Production, take: Take) -> Stopped:
    """Cancel an unfinished take, and say honestly what became of it. Nothing is started any more."""
    name = part_name(video, take.part)

    def told(result: Literal["cancelled", "asked", "still_running", "too_late", "not_known"], says: str) -> Stopped:
        return Stopped(name, take.tool_name, result, f"{name}: {says}", goes_on=result != "cancelled")

    async def cancelled(says: str) -> Stopped:
        ending = Ending(state="cancelled", charged_micros=0, reason="The video was stopped.")
        await step.store.take_ended(take.take_id, ending, job_id=take.job_id)
        clear(step, take)
        return told("cancelled", says)

    if take.state == "unknown":
        says = f"nobody can tell whether {take.tool_name} made it. A person has to say what became of it."
        return Stopped(name, take.tool_name, "not_known", f"{name}: {says}", goes_on=False)
    try:
        tool = tool_of(step, take)
    except Held:
        return told("not_known", f"{take.tool_name} is not installed here any more, so it could not be stopped.")
    if take.state == "starting":
        if not take.paid:
            return await cancelled("it was stopped.")
        try:
            # After this no worker can begin it any more.
            await step.store.take_not_started(take.take_id, "The video was stopped before this was ordered.")
        except Conflict:
            return told("not_known", f"it is not known yet whether {take.tool_name} began it.")
        return told("cancelled", "it had not been ordered yet, and costs nothing.")
    result = await cancel(take, tool)
    if result == "cancelled" or not take.paid:
        return await cancelled("it was cancelled, and costs nothing.")
    if result == "asked":
        return told("asked", f"{take.tool_name} was asked to stop, but it may still finish and be charged.")
    if result == "still_running":
        return told("still_running", f"{take.tool_name} cannot stop it any more, so it goes on and may be charged.")
    if result == "too_late":
        return told("too_late", f"{take.tool_name} had already finished it. What it made is kept.")
    return told("not_known", f"{take.tool_name} did not say whether it stopped.")


async def follow_up(step: Step, video: Production, take: Take, judge: Judge) -> bool:
    """Look once more at a paid take of a video that was stopped. Whether it still goes on."""
    async with alone_with(step, take):
        take = await newest(step, take)
        return take.unfinished and await _follow_up(step, video, take, judge)


async def _follow_up(step: Step, video: Production, take: Take, judge: Judge) -> bool:
    age = (step.bench.clock() - take.made_at).total_seconds()
    try:
        tool = tool_of(step, take)
    except Held as gone:
        await step.store.take_outcome_unknown(take.take_id, str(gone), job_id=take.job_id)
        return False
    if take.state == "starting":
        if may_still_be_starting(step, take, tool):
            return True
        # Even the same key could begin it only now, and nothing is begun for a video that was stopped.
        reason = f"It is not known whether {tool.card.name} began it before the video was stopped."
        await step.store.take_outcome_unknown(take.take_id, reason)
        return False
    job = await look_once(step, take, tool)
    if job is not None and job.state == "unknown":
        for pause in step.bench.waits.start_again if is_lost(job, take, tool) else ():
            with step.pulse.patience(pause + 60):
                await asyncio.sleep(pause)
            job = await start_again(step, take, tool)
            if job is None or job.state != "unknown":
                return True  # it was found again
    if job is None or job.state == "working":
        if age <= max(_LONGEST_FOLLOWED_SECONDS, 2 * tool.card.quiet_seconds):
            return True
        job = Job(job_id="", state="unknown", reason=f"{tool.card.name} has not said for a day what became of it.")
    if job.state == "done":
        try:
            return (await keep(step, video, take, job, _judged_if_it_can_be(judge))).unfinished
        except Trouble as error:
            if age <= _LONGEST_FOLLOWED_SECONDS:
                return True
            # Its money is held until somebody says what it cost, so this must not go on for ever.
            await step.store.take_outcome_unknown(take.take_id, str(error), job_id=take.job_id)
            return False
    await end_without_a_file(step, take, tool, job, was_stopped=True)
    after = await newest(step, take)
    return after.unfinished and after.state != "unknown"


def _judged_if_it_can_be(judge: Judge) -> Judge:
    """What was paid for is kept and settled also when nobody can look at it now."""

    async def looked_at(step: Step, video: Production, take: Take, path: Path, job: Job) -> Verdict:
        try:
            return await judge(step, video, take, path, job)
        except (Held, Trouble, ToolBroken, EditFailed) as error:
            why = cut_to_a_sentence(f"It was made after the video was stopped, and could not be checked. {error}")
            unchecked = Check(name="looked_at", status="not_checked", says=why, by="studio")
            return Verdict(False, why, checks=(unchecked,))

    return looked_at
