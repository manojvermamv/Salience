"""The takes of one part: what a worker before left is brought to its end, and a new one is made when none counts."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from salience.base.store import Conflict
from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import Check, Job, Option, Order, Tool, WordTime
from salience.studio.files import FileTrouble, NoRoom
from salience.studio.jobs import alone_with, clear, cut_to_a_sentence, part_name, until_it_ends
from salience.studio.money import NotEnoughLeft
from salience.studio.production import Production, Take, current_take, recipe
from salience.studio.store import Ending

TRIES = 3  # takes for one wish, before a person is asked
CHANGED = "The video was changed while it was being made, so this was stopped. Start it again to make what is wanted now."


@dataclass(frozen=True)
class Verdict:
    """What was found out about a finished file."""

    good: bool
    reason: str = ""  # why it is refused
    seconds: float | None = None
    start_seconds: float = 0
    focus: tuple[float, float] | None = None
    words: tuple[WordTime, ...] = ()
    checks: tuple[Check, ...] = ()


Judge = Callable[[Step, Production, Take, Path, Job], Awaitable[Verdict]]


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
    async with alone_with(step, take):
        take, job = await until_it_ends(step, video, take, claimed_now=claimed_now)
        return take if job is None else await keep(step, video, take, job, judge)


# --- Keeping what was made


async def keep(step: Step, video: Production, take: Take, job: Job, judge: Judge) -> Take:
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
            reason=cut_to_a_sentence(found.reason) or None,
        )
    ended = await step.store.take_ended(take.take_id, ending)
    await step.bench.rests.worked(take.tool_id)
    clear(step, take)
    return ended
