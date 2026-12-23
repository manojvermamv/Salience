"""One job of a tool, from its start to its end, whatever breaks in between.

The store decides everything: what a worker before this one left, and what may be done next. It is asked again right
before each call to a tool, because this process may have slept for an hour in the middle of anything. Timers stand
still then, while the times in the store go on.

- A paid tool is started once for a take. Only the same key where the card promises the same job is asked for again.
- One process does one thing with a take at a time. So it never starts one while its own earlier start is under way.
- A start of a paid tool is never cut off by a stop: its job number would be lost, and a person would have to be asked.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from typing import Any, Literal

from salience.base.store import Conflict
from salience.studio.bench import Held, Step, start_seconds, told_to_stop, within
from salience.studio.contracts import Job, Tool, ToolBroken
from salience.studio.production import MUSIC, Production, Take
from salience.studio.router import _dollars
from salience.studio.store import Ending

# How much longer than a start may take another worker is believed to be at it. Covers clocks that differ a little.
_ROOM_SECONDS = 30.0
# A free tool costs nothing, so its start is given up much sooner when its worker seems to be gone.
_FREE_START_SECONDS = 60.0
_SAVES = 5
_LONGEST_WAIT_SECONDS = 7200.0

logger = logging.getLogger(__name__)


@asynccontextmanager
async def alone_with(step: Step, take: Take) -> AsyncIterator[None]:
    """One at a time in this process, also with a start that a stop has to wait for. And a tool may write its file in
    place, so two that look at a job at once could find it half written."""
    lock = step.bench.locks.setdefault(take.take_id, asyncio.Lock())
    # Whoever holds it is watched by a pulse of its own.
    with step.pulse.patience(_LONGEST_WAIT_SECONDS):
        await lock.acquire()
    try:
        yield
    finally:
        lock.release()


async def until_it_ends(
    step: Step, video: Production, take: Take, *, claimed_now: bool
) -> tuple[Take, Job | None]:
    """The take with its finished job. Or without one, when the take itself has ended."""
    tool = tool_of(step, take)
    asked_again = 0
    while True:
        take = await newest(step, take)
        if not take.unfinished:
            return take, None
        if take.state == "unknown":
            raise Held(_ask_a_person(video, take))
        if take.state == "starting":
            job = await _start(step, take, tool, claimed_now=claimed_now)
            claimed_now = False
        else:
            job = await _look(step, video, take, tool)
        while job is not None and is_lost(job, take, tool) and asked_again < len(step.bench.waits.start_again):
            pause = step.bench.waits.start_again[asked_again]
            asked_again += 1
            with step.pulse.patience(pause + 60):
                await asyncio.sleep(pause)
            job = await start_again(step, take, tool)
        if job is None or job.state == "working":
            continue
        if job.state == "done":
            # Whoever keeps the file says whose job it was: the one looked at, or the one this start has just saved.
            return (await newest(step, take) if take.job_id is None else take), job
        await end_without_a_file(step, take, tool, job)


async def end_without_a_file(step: Step, take: Take, tool: Tool, job: Job, *, was_stopped: bool = False) -> None:
    """Record that a take came to nothing, or that nobody can tell. `take` is as it was when its job was looked at,
    since only its own job can say how it ended.

    A job that its service cancels by itself has failed, or the same would be ordered again and again. `cancelled` is
    for a video that was stopped, and uses up none of a shot's tries.
    """
    reason = job.reason or f"{tool.card.name} did not make it."
    if job.state == "unknown" and take.paid:
        await step.store.take_outcome_unknown(take.take_id, reason, job_id=take.job_id)
        return
    state: Literal["cancelled", "failed"] = "cancelled" if was_stopped and job.state == "cancelled" else "failed"
    # What became of a free job does not matter: it can be done again.
    charged = job.charged_micros if take.paid else 0
    ending = Ending(state=state, charged_micros=charged, reason=reason, again=job.again)
    ended = await step.store.take_ended(take.take_id, ending, job_id=take.job_id)
    if not ended.unfinished:
        if state == "failed":
            await _tell_rests(step, tool, job)
        clear(step, take)


async def _tell_rests(step: Step, tool: Tool, job: Job) -> None:
    """A tool that breaks is left alone for a while. One that cannot do this one order is not broken."""
    if job.state in ("unknown", "cancelled") or (job.state == "failed" and job.again != "never"):
        await step.bench.rests.failed(tool.card.tool_id, job.wait_seconds)


def is_lost(job: Job, take: Take, tool: Tool) -> bool:
    """Whether nobody can tell what became of it, and the same key would bring it back."""
    return job.state == "unknown" and take.paid and tool.card.same_key_same_job


# --- Starting


async def _start(step: Step, take: Take, tool: Tool, *, claimed_now: bool) -> Job | None:
    """What the start came to, or None when the store has to be asked again."""
    if not claimed_now:
        age = (step.bench.clock() - take.made_at).total_seconds()
        believed = start_seconds(tool.card) + _ROOM_SECONDS if take.paid else _FREE_START_SECONDS
        if age <= believed:
            with step.pulse.patience(believed + 60):
                await asyncio.sleep(min(step.bench.waits.look_at_most, max(believed - age, 0) + 0.05))
            return None
        if not take.paid:
            # Its worker is gone, or hangs. A new try has a folder of its own, so the two cannot get in each other's
            # way.
            reason = "What began it was gone before it ended."
            await step.store.take_ended(
                take.take_id, Ending(state="cancelled", charged_micros=0, reason=reason)
            )
            return None
    return await _call_start(step, take, tool)


async def start_again(step: Step, take: Take, tool: Tool) -> Job | None:
    """Ask for the same job with the same key. Only for tools whose card says that this makes no second one.

    `take` is as it was when its service had lost its job, if it had one."""
    now = await newest(step, take)
    if not now.unfinished or now.state == "unknown":
        return None
    return await _call_start(step, now, tool, lost=take.job_id)


async def _started(step: Step, take: Take, tool: Tool, lost: str | None) -> Job | None:
    # First, since a tool that was never called must not count as begun.
    folder = step.take_folder(take.take_id)
    try:
        # The store says whether the tool may be called, in the last moment before it is. Of all workers only one is
        # ever let through to a paid tool that could make a second job.
        begun = await step.store.start_begun(take.take_id)
    except Conflict:
        if (await newest(step, take)).state != "starting":
            return None
        return Job(job_id="", state="unknown", reason=f"It is not known whether {tool.card.name} was reached.")
    is_first = begun.starts_begun == 1 and begun.job_id is None
    try:
        job = await within(tool.card, tool.start(take.order, take.option, take.take_id, folder))
    except ToolBroken as error:
        if is_first and not error.may_have_started:
            await _saved(lambda: step.store.take_start_refused(take.take_id, _sentence(error)))
            await step.bench.rests.failed(tool.card.tool_id, None)
            return None
        return Job(job_id="", state="unknown", reason=_sentence(error))
    if job.state in ("failed", "cancelled"):
        reason = job.reason or f"{tool.card.name} did not make it."
        if take.paid and not is_first:
            # A later no says nothing of an earlier try, which may have been accepted.
            return Job(job_id="", state="unknown", reason=reason)
        charged = job.charged_micros if take.paid else 0
        await _saved(
            lambda: step.store.take_start_refused(take.take_id, reason, charged_micros=charged, again=job.again)
        )
        await _tell_rests(step, tool, job)
        return None
    if job.state != "unknown":
        if lost is not None and job.job_id != lost:
            # The same job has another number now. The old one has to be given up before the new one can be followed.
            reason = f"{tool.card.name} does not know the number of this job any more."
            await _saved(lambda: step.store.take_outcome_unknown(take.take_id, reason, job_id=lost))
        await _note_job(step, take, tool, job)
    return job


async def _note_job(step: Step, take: Take, tool: Tool, job: Job) -> None:
    """Save the job's number. Without it nobody would ever look at the job again."""
    try:
        await _saved(lambda: step.store.job_started(take.take_id, job.job_id or take.take_id))
    except Conflict:
        if (await newest(step, take)).unfinished:
            # Another worker asked with the same key, and was faster. The key stands for one job whatever its number,
            # so the saved number is looked at, and nothing is cancelled.
            return
        logger.error("a job of tool %s belongs to a take that has ended, so it is cancelled", tool.card.tool_id)
        if job.state == "working":
            await told_to_stop(tool, job.job_id)


async def _saved(write: Callable[[], Awaitable[Take]]) -> Take:
    """Write what became of a start, and try hard: what is lost here has to be asked of a person."""
    for attempt in range(1, _SAVES):
        try:
            return await write()
        except Conflict:
            raise
        except Exception as error:
            logger.warning("what became of a start could not be saved yet: %s", type(error).__name__)
            await asyncio.sleep(attempt)
    return await write()


async def _call_start(step: Step, take: Take, tool: Tool, *, lost: str | None = None) -> Job | None:
    """Start the tool, as a task of its own. When the step is stopped, a paid start is waited for all the same."""
    start = asyncio.create_task(_started(step, take, tool, lost))
    try:
        with step.pulse.patience(start_seconds(tool.card) + 60):
            job = await asyncio.shield(start)
    except asyncio.CancelledError:
        if not take.paid:
            start.cancel()
        await _through_a_stop(asyncio.wait({start}))
        if not start.cancelled():
            start.exception()  # how it ended is in the store, and nobody is there to hear of it
        if not take.paid:
            await _through_a_stop(_give_up(step, take))
        raise
    # The store is asked again unless this answer says how it ended.
    return None if job is None or job.state == "working" else job


async def _give_up(step: Step, take: Take) -> None:
    """End a free take whose start was stopped, so that the next worker need not wait to see whether it is alive."""
    if (await newest(step, take)).state == "starting":
        await step.store.take_ended(
            take.take_id, Ending(state="cancelled", charged_micros=0, reason="It was stopped before it was made.")
        )


async def _through_a_stop(work: Coroutine[Any, Any, Any]) -> None:
    """Do this to its end, however often the step is told to stop meanwhile."""
    task = asyncio.create_task(work)
    while not task.done():
        with suppress(asyncio.CancelledError):
            await asyncio.wait({task})
    if not task.cancelled() and task.exception() is not None:
        logger.warning("what a stop left could not be put right: %s", type(task.exception()).__name__)


# --- Looking


async def _look(step: Step, video: Production, take: Take, tool: Tool) -> Job | None:
    """Look at a job until it has ended."""
    pause, waits = step.bench.waits.look_first, step.bench.waits
    # From here on and not from the claim, which can be much older than the start.
    began, answered = step.bench.clock(), time.monotonic()
    with step.pulse.patience(tool.card.quiet_seconds + start_seconds(tool.card) + waits.no_answer + 60):
        while True:
            job = await look_once(step, take, tool)
            if job is not None and job.state != "working":
                return job
            if job is not None:
                answered = time.monotonic()
            # A machine that has just woken up finds an old job and no network yet. So a job is given up only when its
            # service says that it still works, or has said nothing for a while in which this process was awake.
            is_told = job is not None or time.monotonic() - answered > waits.no_answer
            if is_told and (step.bench.clock() - began).total_seconds() > tool.card.quiet_seconds:
                return await _stuck(step, video, take, tool)
            await asyncio.sleep(pause)
            pause = min(pause * 1.5, waits.look_at_most)


async def look_once(step: Step, take: Take, tool: Tool) -> Job | None:
    """How a job stands, or None when the tool did not say."""
    assert take.job_id is not None
    try:
        return await within(tool.card, tool.look(take.job_id, step.take_folder(take.take_id)))
    except ToolBroken as error:
        logger.info("tool %s could not be asked how a job stands: %s", tool.card.tool_id, error)
        return None


async def _stuck(step: Step, video: Production, take: Take, tool: Tool) -> Job | None:
    """End a job that has not moved for as long as its card allows."""
    minutes = max(1, round(tool.card.quiet_seconds / 60))
    result = await cancel(take, tool)
    if result == "too_late":
        # It ended in this very moment, or its service cannot say what became of it.
        job = await look_once(step, take, tool)
        if job is not None and job.state != "working":
            return job
    if result == "cancelled" or not take.paid:
        reason = f"{tool.card.name} had not finished after {minutes} minutes, so it was cancelled."
        ending = Ending(state="failed", charged_micros=0, reason=reason)
        await step.store.take_ended(take.take_id, ending, job_id=take.job_id)
        await step.bench.rests.failed(tool.card.tool_id, None)
        return None
    raise Held(
        f"{part_name(video, take.part)} has not come from {tool.card.name} after {minutes} minutes, and it cannot be "
        "stopped there. It is watched until it ends, and what it made is kept."
    )


async def cancel(take: Take, tool: Tool) -> str:
    assert take.job_id is not None
    return await told_to_stop(tool, take.job_id)


# --- Small things


def tool_of(step: Step, take: Take) -> Tool:
    try:
        return step.bench.toolbox.get(take.tool_id)
    except KeyError:
        why = f"{take.tool_name} is not installed here any more, so what it was making cannot be fetched."
        raise Held(why) from None


async def newest(step: Step, take: Take) -> Take:
    return next(one for one in await step.takes() if one.take_id == take.take_id)


def part_name(video: Production, part: str) -> str:
    """A part as a person knows it."""
    if part == MUSIC:
        return "The music"
    kind, _, name = part.partition(":")
    if kind == "shot":
        for number, shot in enumerate(video.shots, 1):
            if shot.shot_id == name:
                return f"Shot {number} ({shot.wanted})"
        return "A shot that is no longer in the video"
    for number, line in enumerate(video.lines, 1):
        if line.line_id == name:
            return f"Line {number}"
    return "A line that is no longer in the video"


def _ask_a_person(video: Production, take: Take) -> str:
    return (
        f"Nobody can tell whether {take.tool_name} made this: {part_name(video, take.part)}. It could have cost up to "
        f"{_dollars(take.price_micros)}. Look in your account there, then say what it cost or that it did not run."
    )


def clear(step: Step, take: Take) -> None:
    """The kept file is the only one that counts, so what the tool left can go."""
    shutil.rmtree(step.bench.folder / "takes" / take.take_id, ignore_errors=True)


def _sentence(error: Exception) -> str:
    return cut_to_a_sentence(str(error)) or "It did not say why."


def cut_to_a_sentence(text: str) -> str:
    text = text.strip()
    return text if len(text) <= 400 else f"{text[:399]}…"


def may_still_be_starting(step: Step, take: Take, tool: Tool) -> bool:
    """Whether another worker can be believed to be in the middle of starting it."""
    age = (step.bench.clock() - take.made_at).total_seconds()
    return age <= start_seconds(tool.card) + _ROOM_SECONDS
