"""One try at one part, from the order to a finished take, whatever breaks in between.

The store decides everything: what a worker before this one left, and what may be done next. It is asked again right
before each call to a tool, because this process may have slept for an hour in the middle of anything. Timers stand
still then, while the times in the store go on.

- A paid tool is started once for a take. Only the same key where the card promises the same job is asked for again.
- One process never starts a take while its own earlier start of that take is still under way.
- A start of a paid tool is never cut off by a stop: its job number would be lost, and a person would have to be asked.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from salience.base.store import Conflict
from salience.studio.bench import Held, Step, Trouble, start_seconds, within
from salience.studio.contracts import Check, Job, Option, Order, Tool, ToolBroken, WordTime
from salience.studio.files import FileTrouble, NoRoom
from salience.studio.money import NotEnoughLeft
from salience.studio.production import MUSIC, Production, Take, current_take, recipe
from salience.studio.router import _dollars
from salience.studio.store import Ending

# How much longer than a start may take another worker is believed to be at it. Covers clocks that differ a little.
_ROOM_SECONDS = 30.0
# A free tool costs nothing, so its start is given up much sooner when its worker seems to be gone.
_FREE_START_SECONDS = 60.0
# A job that its service says nothing of for so long is a person's question.
_LONGEST_FOLLOWED_SECONDS = 86_400.0
_SAVES = 5
TRIES = 3  # takes for one wish, before a person is asked
CHANGED = "The video was changed while it was being made, so this was stopped. Start it again to make what is wanted now."

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Verdict:
    """What was found out about a finished file."""

    good: bool
    reason: str = ""  # why it is refused
    seconds: float | None = None
    start_seconds: float = 0
    focus: tuple[float, float] | None = None
    words: tuple[WordTime, ...] = ()
    checks: tuple[Check, ...] = field(default=())


Judge = Callable[[Step, Production, Take, Path, Job], Awaitable[Verdict]]


@dataclass(frozen=True)
class Stopped:
    """What became of one unfinished take when its video was stopped. `says` is a sentence for a person."""

    part: str
    tool_name: str
    result: Literal["cancelled", "asked", "still_running", "too_late", "not_known"]
    says: str
    goes_on: bool  # whether it has to be watched until it ends


class _NotStarted(Exception):
    """The tool certainly did not start it."""


# --- Beginning and following a take


async def make_take(
    step: Step, video: Production, part: str, tool: Tool, order: Order, option: Option, judge: Judge
) -> Take:
    """Order one try, wait for it, keep its file and judge it. The take comes back ended."""
    wanted = recipe(video, part)
    tries = [take for take in await step.takes() if (take.part, take.recipe) == (part, wanted)]
    try:
        take, mine = await step.store.claim_take(
            video.production_id,
            part,
            wanted,
            try_number=len(tries) + 1,
            card=tool.card,
            order=order,
            option=option,
            run_job_id=step.run_job_id,
        )
    except Conflict:
        raise Held(CHANGED) from None
    except NotEnoughLeft as error:
        raise Held(f"{part_name(video, part)} was not ordered. {error}") from None
    return await finish(step, video, take, judge, claimed_now=mine)


Attempt = Callable[[Sequence[Take], Sequence[Take]], Awaitable[None]]


async def part_made(
    step: Step, video: Production, part: str, judge: Judge, attempt: Attempt, *, at_least: float = 0
) -> Take:
    """The take that counts for a part, made now when there is none that lasts `at_least` so many seconds.

    What a worker before left unfinished is brought to its end first. `attempt` makes one more take. It hears of all
    takes of the video, and of those for this very wish that did not turn out well.
    """
    wanted = recipe(video, part)
    while True:
        takes = await step.takes()
        made = current_take(video, part, takes, at_least=at_least)
        if made is not None:
            return made
        mine = [take for take in takes if (take.part, take.recipe) == (part, wanted)]
        unfinished = next((take for take in mine if take.unfinished), None)
        if unfinished is not None:
            await finish(step, video, unfinished, judge)
            continue
        failed = [take for take in mine if take.state != "cancelled"]
        if len(failed) >= TRIES:
            why = failed[-1].reason or "None of them is long enough."
            raise Held(f"{part_name(video, part)} could not be made in {TRIES} tries. {why}")
        await attempt(takes, failed)


async def finish(step: Step, video: Production, take: Take, judge: Judge, *, claimed_now: bool = False) -> Take:
    """Bring a take that was claimed, now or by a worker before, to its end."""
    take, job = await _until_it_ends(step, video, take, claimed_now=claimed_now)
    return take if job is None else await _keep(step, video, take, job, judge)


async def _until_it_ends(
    step: Step, video: Production, take: Take, *, claimed_now: bool
) -> tuple[Take, Job | None]:
    """The take with its finished job. Or without one, when the take itself has ended."""
    tool = tool_of(step, take)
    asked_again = 0
    while True:
        take = await _newest(step, take)
        if not take.unfinished:
            return take, None
        if take.state == "unknown":
            raise Held(_ask_a_person(video, take))
        if take.state == "starting":
            job = await _start(step, take, tool, claimed_now=claimed_now)
            claimed_now = False
        else:
            job = await _look(step, video, take, tool)
        while job is not None and _is_lost(job, take, tool) and asked_again < len(step.bench.waits.start_again):
            pause = step.bench.waits.start_again[asked_again]
            asked_again += 1
            with step.pulse.patience(pause + 60):
                await asyncio.sleep(pause)
            job = await _start_again(step, take, tool)
        if job is None or job.state == "working":
            continue
        if job.state == "done":
            return await _newest(step, take), job
        await _end_without_a_file(step, take, tool, job)


async def _end_without_a_file(step: Step, take: Take, tool: Tool, job: Job) -> None:
    reason = job.reason or f"{tool.card.name} did not make it."
    if job.state == "unknown" and take.paid:
        await step.store.take_outcome_unknown(take.take_id, reason)
        return
    if job.state == "cancelled":
        ending = Ending(state="cancelled", charged_micros=job.charged_micros, reason=reason)
    else:
        # What became of a free job does not matter: it can be done again.
        charged = job.charged_micros if take.paid else 0
        ending = Ending(state="failed", charged_micros=charged, reason=reason)
        if job.state == "unknown" or job.again != "never":
            await step.bench.rests.failed(tool.card.tool_id, job.wait_seconds)
    await step.store.take_ended(take.take_id, ending)
    _clear(step, take)


def _is_lost(job: Job, take: Take, tool: Tool) -> bool:
    """Whether nobody can tell what became of it, and the same key would bring it back."""
    return job.state == "unknown" and take.paid and tool.card.same_key_same_job


# --- Starting


async def _start(step: Step, take: Take, tool: Tool, *, claimed_now: bool) -> Job | None:
    """What the start came to, or None when the store has to be asked again."""
    under_way = step.bench.starts.get(take.take_id)
    if under_way is not None:
        return await _wait_for(step, take, tool, under_way)
    age = (step.bench.clock() - take.made_at).total_seconds()
    limit = start_seconds(tool.card)
    if claimed_now:
        if age > limit and take.paid and not tool.card.same_key_same_job:
            # This process slept between the claim and the start. Another worker may be asking a person by now.
            # Nobody but the one who claimed it starts such a take, so it is certain that nothing was ordered.
            with suppress(Conflict):
                await step.store.take_not_started(take.take_id, "It was not started in time, so nothing was ordered.")
            return None
        return await _wait_for(step, take, tool, _call_start(step, take, tool, first=True))
    believed = limit + _ROOM_SECONDS if take.paid else _FREE_START_SECONDS
    if age <= believed:
        with step.pulse.patience(believed + 60):
            await asyncio.sleep(min(step.bench.waits.look_at_most, max(believed - age, 0) + 0.05))
        return None
    if not take.paid:
        # Its worker is gone, or hangs. A new try has a folder of its own, so the two cannot get in each other's way.
        await step.store.take_ended(
            take.take_id, Ending(state="cancelled", charged_micros=0, reason="What began it was gone before it ended.")
        )
        return None
    if tool.card.same_key_same_job:
        return await _start_again(step, take, tool)
    return Job(job_id="", state="unknown", reason=f"It is not known whether {tool.card.name} was reached.")


async def _start_again(step: Step, take: Take, tool: Tool) -> Job | None:
    """Ask for the same job with the same key. Only for tools whose card says that this makes no second one."""
    take = await _newest(step, take)
    if not take.unfinished or take.state == "unknown":
        return None
    under_way = step.bench.starts.get(take.take_id) or _call_start(step, take, tool, first=False)
    return await _wait_for(step, take, tool, under_way)


def _call_start(step: Step, take: Take, tool: Tool, *, first: bool) -> asyncio.Task[Job]:
    """The start as a task of its own, which goes on when the step is stopped, and is known to the whole process."""
    starts = step.bench.starts
    task = asyncio.create_task(_started(step, take, tool, first=first))
    starts[take.take_id] = task

    def forget(done: asyncio.Task[Job]) -> None:
        starts.pop(take.take_id, None)
        if not done.cancelled():
            done.exception()  # whoever waits for it hears of it; nobody may be waiting

    task.add_done_callback(forget)
    return task


async def _started(step: Step, take: Take, tool: Tool, *, first: bool) -> Job:
    try:
        call = tool.start(take.order, take.option, take.take_id, step.take_folder(take.take_id))
        job = await within(tool.card, call)
    except ToolBroken as error:
        if _never_began(first, may_have_started=error.may_have_started):
            raise _NotStarted(str(error)) from None
        return Job(job_id="", state="unknown", reason=_sentence(error))
    if job.state in ("failed", "cancelled") and take.paid and not first:
        return Job(job_id="", state="unknown", reason=job.reason or f"{tool.card.name} did not begin it again.")
    if job.state != "unknown":
        await _note_job(step, take, tool, job)
    return job


def _never_began(first: bool, *, may_have_started: bool) -> bool:
    """Whether a refused start proves that nothing runs and nothing is charged. Only the very first start of a take
    can: a later no says nothing of an earlier try, which may have been accepted."""
    return first and not may_have_started


async def _note_job(step: Step, take: Take, tool: Tool, job: Job) -> None:
    """Save the job's number. Without it nobody would ever look at the job again, so this is tried hard."""
    for attempt in range(1, _SAVES + 1):
        try:
            await step.store.job_started(take.take_id, job.job_id or take.take_id)
            return
        except Conflict:
            # The take has ended, or another job makes it. So nobody follows this one.
            logger.error("a job of tool %s belongs to no take any more, so it is cancelled", tool.card.tool_id)
            if job.state == "working":
                with suppress(ToolBroken):
                    await tool.cancel(job.job_id)
            return
        except Exception:
            if attempt == _SAVES:
                raise
            await asyncio.sleep(attempt)


async def _wait_for(step: Step, take: Take, tool: Tool, start: asyncio.Task[Job]) -> Job | None:
    """The answer of a start under way. When the step is stopped, a paid one is waited for all the same."""
    try:
        with step.pulse.patience(start_seconds(tool.card) + 60):
            job = await asyncio.shield(start)
    except asyncio.CancelledError:
        if not take.paid:
            start.cancel()
        await _through_a_stop(asyncio.wait({start}))
        if not take.paid:
            await _through_a_stop(_give_up(step, take))
        raise
    except _NotStarted as not_started:
        with suppress(Conflict):
            await step.store.take_not_started(take.take_id, str(not_started))
        await step.bench.rests.failed(tool.card.tool_id, None)
        return None
    # The store is asked again unless this answer says how it ended.
    return None if job.state == "working" else job


async def _give_up(step: Step, take: Take) -> None:
    """End a free take whose start was stopped, so that the next worker need not wait to see whether it is alive."""
    if (await _newest(step, take)).state == "starting":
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
    pause = step.bench.waits.look_first
    with step.pulse.patience(tool.card.quiet_seconds + start_seconds(tool.card) + 60):
        while True:
            job = await look_once(step, take, tool)
            if job is not None and job.state != "working":
                return job
            if (step.bench.clock() - take.made_at).total_seconds() > tool.card.quiet_seconds:
                return await _stuck(step, video, take, tool)
            await asyncio.sleep(pause)
            pause = min(pause * 1.5, step.bench.waits.look_at_most)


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
    result = await _cancel(take, tool)
    if result == "too_late":
        # It ended in this very moment, or its service cannot say what became of it.
        job = await look_once(step, take, tool)
        if job is not None and job.state != "working":
            return job
    if result == "cancelled" or not take.paid:
        reason = f"{tool.card.name} had not finished after {minutes} minutes, so it was cancelled."
        await step.store.take_ended(take.take_id, Ending(state="failed", charged_micros=0, reason=reason))
        await step.bench.rests.failed(tool.card.tool_id, None)
        return None
    raise Held(
        f"{part_name(video, take.part)} has not come from {tool.card.name} after {minutes} minutes, and it cannot be "
        "stopped there. It is watched until it ends, and what it made is kept."
    )


async def _cancel(take: Take, tool: Tool) -> str:
    assert take.job_id is not None
    try:
        async with asyncio.timeout(60):
            return (await tool.cancel(take.job_id)).result
    except (ToolBroken, TimeoutError):
        return "not_known"


# --- Keeping what was made


async def _keep(step: Step, video: Production, take: Take, job: Job, judge: Judge) -> Take:
    """Keep the file first and judge it then, so that what was paid for is there whatever comes next."""
    kind = "video/" if take.part.startswith("shot:") else "audio/"
    made = next((file.path for file in job.files if file.media_type.startswith(kind)), None)
    charged = job.charged_micros if take.paid else 0
    try:
        if made is None:
            raise FileTrouble(f"{take.tool_name} made nothing that can be used here.")
        sha256 = await step.bench.files.keep(made)
        path = await step.kept_file(sha256)
    except NoRoom as error:
        raise Trouble(str(error)) from None
    except FileTrouble as error:
        ending = Ending(state="failed", charged_micros=charged, reason=str(error))
    else:
        found = await judge(step, video, take, path, job)
        ending = Ending(
            state="ready" if found.good else "refused",
            charged_micros=charged,
            file_sha256=sha256,
            seconds=found.seconds,
            start_seconds=found.start_seconds,
            focus=found.focus,
            words=found.words,
            checks=found.checks,
            reason=_short(found.reason) or None,
        )
    ended = await step.store.take_ended(take.take_id, ending)
    await step.bench.rests.worked(take.tool_id)
    _clear(step, take)
    return ended


def _clear(step: Step, take: Take) -> None:
    """The kept file is the only one that counts, so what the tool left can go."""
    shutil.rmtree(step.bench.folder / "takes" / take.take_id, ignore_errors=True)


# --- After a stop


async def stop(step: Step, video: Production, take: Take) -> Stopped:
    """Cancel an unfinished take, and say honestly what became of it. Nothing is started any more."""
    name = part_name(video, take.part)

    def told(result: Literal["cancelled", "asked", "still_running", "too_late", "not_known"], says: str) -> Stopped:
        return Stopped(name, take.tool_name, result, f"{name}: {says}", goes_on=result != "cancelled")

    async def cancelled(says: str) -> Stopped:
        await step.store.take_ended(
            take.take_id, Ending(state="cancelled", charged_micros=0, reason="The video was stopped.")
        )
        _clear(step, take)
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
        return told("not_known", f"it is not known yet whether {take.tool_name} began it.")
    result = await _cancel(take, tool)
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
    age = (step.bench.clock() - take.made_at).total_seconds()
    try:
        tool = tool_of(step, take)
    except Held as gone:
        await step.store.take_outcome_unknown(take.take_id, str(gone))
        return False
    if take.state == "starting":
        if take.take_id in step.bench.starts or age <= start_seconds(tool.card) + _ROOM_SECONDS:
            return True
        # Even the same key could begin it only now, and nothing is begun for a video that was stopped.
        reason = f"It is not known whether {tool.card.name} began it before the video was stopped."
        await step.store.take_outcome_unknown(take.take_id, reason)
        return False
    job = await look_once(step, take, tool)
    if job is not None and job.state == "unknown":
        for pause in step.bench.waits.start_again if _is_lost(job, take, tool) else ():
            with step.pulse.patience(pause + 60):
                await asyncio.sleep(pause)
            job = await _start_again(step, take, tool)
            if job is None or job.state != "unknown":
                return True  # it was found again
    if job is None or job.state == "working":
        if age <= max(_LONGEST_FOLLOWED_SECONDS, 2 * tool.card.quiet_seconds):
            return True
        job = Job(job_id="", state="unknown", reason=f"{tool.card.name} has not said for a day what became of it.")
    if job.state == "done":
        await _keep(step, video, await _newest(step, take), job, _judged_if_it_can_be(judge))
    else:
        await _end_without_a_file(step, take, tool, job)
    return False


def _judged_if_it_can_be(judge: Judge) -> Judge:
    """What was paid for is kept and settled also when nobody can look at it now."""

    async def looked_at(step: Step, video: Production, take: Take, path: Path, job: Job) -> Verdict:
        try:
            return await judge(step, video, take, path, job)
        except (Held, Trouble) as error:
            why = _short(f"It was made after the video was stopped, and could not be checked. {error}")
            unchecked = Check(name="looked_at", status="not_checked", says=why, by="studio")
            return Verdict(False, why, checks=(unchecked,))

    return looked_at


# --- Small things


def tool_of(step: Step, take: Take) -> Tool:
    try:
        return step.bench.toolbox.get(take.tool_id)
    except KeyError:
        raise Held(f"{take.tool_name} is not installed here any more, so what it was making cannot be fetched.") from None


async def _newest(step: Step, take: Take) -> Take:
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


def _sentence(error: Exception) -> str:
    return _short(str(error)) or "It did not say why."


def _short(text: str) -> str:
    text = text.strip()
    return text if len(text) <= 400 else f"{text[:399]}…"
