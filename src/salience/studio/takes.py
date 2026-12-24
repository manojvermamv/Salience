"""The takes of one part: what a worker before left is brought to its end, and a new one is made when none counts."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from salience.base.store import Conflict
from salience.studio.bench import CHANGED, Held, NotMade, Step, Trouble, WaitsForOthers
from salience.studio.contracts import Charge, Check, Job, Option, Order, Tool, WordTime
from salience.studio.files import FileTrouble, NoRoom
from salience.studio.jobs import (
    alone_with,
    clear,
    cut_to_a_sentence,
    look_once,
    newest,
    part_name,
    tool_of,
    until_it_ends,
)
from salience.studio.money import NotEnoughLeft, OthersMissing
from salience.studio.production import FROM_HERE, Framing, Piece, Production, Take, current_take, has_harm, recipe
from salience.studio.store import Ending

TRIES = 3  # takes for one wish, before a person is asked


@dataclass(frozen=True)
class Verdict:
    """What was found out about a finished file."""

    good: bool
    reason: str = ""  # why it is refused
    seconds: float | None = None
    start_seconds: float = 0
    focus: tuple[float, float] | None = None
    framing: Framing = "fill"  # of a single stretch; each of the `pieces` has its own
    pieces: tuple[Piece, ...] = ()
    words: tuple[WordTime, ...] = ()
    checks: tuple[Check, ...] = ()


Judge = Callable[[Step, Production, Take, Path, Job], Awaitable[Verdict]]


async def make_take(
    step: Step,
    video: Production,
    part: str,
    tool: Tool,
    order: Order,
    option: Option,
    judge: Judge,
    *,
    instead_of: str | None = None,
) -> Take:
    """Order one try, wait for it, keep its file and judge it. The take comes back ended."""
    wanted = recipe(video, part)
    # The store looks at this part only. What was said yes to is the whole video as it was.
    await step.video()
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
            most_micros=step.most_micros,
            instead_of=instead_of,
        )
    except Conflict:
        raise Held(CHANGED) from None
    except OthersMissing as error:
        raise WaitsForOthers(f"{part_name(video, part)} could not be made. {error}") from None
    except NotEnoughLeft as error:
        raise Held(f"{part_name(video, part)} was not ordered. {error}") from None
    return await finish(step, video, take, judge, claimed_now=mine)


Attempt = Callable[[Sequence[Take], Sequence[Take]], Awaitable[None]]


async def part_made(
    step: Step,
    video: Production,
    part: str,
    judge: Judge,
    attempt: Attempt,
    *,
    made: Callable[[Sequence[Take]], Take | None] | None = None,
    take_up: Callable[[Take, Sequence[Take]], Awaitable[bool]] | None = None,
    look_again: Callable[[Sequence[Take]], Awaitable[bool]] | None = None,
    last_look: Callable[[Sequence[Take]], Awaitable[bool]] | None = None,
    is_no_try: Callable[[Take], bool] = lambda _: False,
) -> Take:
    """The take that counts for a part, made now when there is none. `made` tells which one it is, and else it is the
    current one.

    What a worker before left unfinished is brought to its end first, by `take_up` when that can do it without a tool.
    `look_again` finds out whether a clip that is there will do after all, before the tries are counted and before
    anything is bought, and `last_look` when the tries are used up. `attempt` makes one more take. It hears of all
    takes of the video, and of those for this very wish that did not turn out well. Those that are `is_no_try` do not
    count against the wish.
    """
    made = made or (lambda takes: current_take(video, part, takes))
    wanted = recipe(video, part)
    while True:
        takes = await step.takes()
        if (there := made(takes)) is not None:
            return there
        mine = [take for take in takes if (take.part, take.recipe) == (part, wanted)]
        unfinished = next((take for take in mine if take.unfinished), None)
        if unfinished is not None:
            if take_up is None or not await take_up(unfinished, takes):
                await finish(step, video, unfinished, judge)
            continue
        if look_again is not None and await look_again(takes):
            continue
        failed = [take for take in mine if take.state != "cancelled" and not is_no_try(take)]
        # A free source that is busy says nothing about the part. But nobody is asked for ever.
        counted = [take for take in failed if take.paid or take.again != "later"]
        if len(counted) >= TRIES or len(failed) >= 2 * TRIES:
            if last_look is not None and await last_look(takes):
                continue
            why = failed[-1].reason or "None of them is long enough."
            raise NotMade(f"{part_name(video, part)} could not be made{_how_often(part, failed)} {why}")
        await attempt(takes, failed)


def _how_often(part: str, failed: Sequence[Take]) -> str:
    """How many clips there were, which can be fewer than the tries: one can be looked at again by another eye."""
    count = len({take.file_sha256 for take in failed if take.file_sha256 is not None})
    if not count:
        return f" in {len(failed)} tries."
    what = {"shot": "clip", "line": "recording"}.get(part.partition(":")[0], "tune")
    if count == 1:
        return f". 1 {what} was tried for it, and it will not do."
    return f". {count} {what}s were tried for it, and none will do."


async def finish(step: Step, video: Production, take: Take, judge: Judge, *, claimed_now: bool = False) -> Take:
    """Bring a take that was claimed, now or by a worker before, to its end."""
    async with alone_with(step, take):
        while True:
            take, job = await until_it_ends(step, video, take, claimed_now=claimed_now)
            if job is not None:
                take = await keep(step, video, take, job, judge)
            if not take.unfinished:
                return take
            claimed_now = False


# --- Keeping what was made


async def keep(step: Step, video: Production, take: Take, job: Job, judge: Judge) -> Take:
    """Keep the file first and judge it then, so that what was paid for is there whatever comes next.

    `take` is as it was when this job was looked at. It comes back unfinished when it follows another job by now.
    """
    charged = job.charged_micros if take.paid else 0
    try:
        found_file = await _whole_file(step, take, job)
    except NoRoom as error:
        raise Trouble(str(error)) from None
    except FileTrouble as error:
        take = await newest(step, take)
        if not take.unfinished:
            return take  # another worker kept it, and tidied up
        if take.paid and not isinstance(error, _WrongKind):
            # It was made and paid for. So it is looked at again another time, and never called failed.
            raise Trouble(f"What {take.tool_name} made could not be kept yet. {error}") from None
        ending = Ending(state="failed", charged_micros=charged, reason=cut_to_a_sentence(str(error)))
    else:
        path = await step.kept_file(found_file)
        ending = _as_judged(await judge(step, video, take, path, job), found_file, charged)
    ended = await step.store.take_ended(take.take_id, ending, job_id=take.job_id)
    if ended.unfinished:
        return ended  # by now another job makes it, and this one's end says nothing
    await step.bench.rests.worked(take.tool_id)
    clear(step, take)
    return ended


def _as_judged(found: Verdict, file_sha256: str | None, charged_micros: int | None) -> Ending:
    return Ending(
        state="ready" if found.good else "refused" if file_sha256 is not None else "failed",
        charged_micros=charged_micros,
        file_sha256=file_sha256,
        seconds=found.seconds,
        start_seconds=found.start_seconds,
        focus=found.focus,
        pieces=found.pieces,
        words=found.words,
        checks=found.checks,
        reason=cut_to_a_sentence(found.reason) or None,
    )


async def take_from_here(
    step: Step, video: Production, part: str, film: Take, order: Order, tool: Tool, found: Verdict
) -> None:
    """A take of a film that another take of this video fetched already, or of a clip that was bought before, as it was
    judged for this part. Its tool is not asked for anything, so it costs nothing."""
    assert film.file_sha256 is not None
    await _made_from_here(step, video, part, film.option, order, tool, film.file_sha256, found)


async def note_harm(
    step: Step, video: Production, part: str, option: Option, order: Order, tool: Tool, check: Check
) -> None:
    """Keep that harm was seen in a small picture of a film, as a failed take of it, since it was never fetched. So no
    shot of the video uses the film, whichever worker makes it, and whoever says yes is told, as when harm is seen in
    the film itself."""
    known = {take.source.item for take in await step.takes() if take.source is not None and has_harm(take)}
    if option.source is None or option.source.item in known:
        return
    await _made_from_here(step, video, part, option, order, tool, None, Verdict(False, check.says, checks=(check,)))


async def _made_from_here(
    step: Step,
    video: Production,
    part: str,
    option: Option,
    order: Order,
    tool: Tool,
    file_sha256: str | None,
    found: Verdict,
) -> None:
    wanted = recipe(video, part)
    card = tool.card.model_copy(update={"charge": Charge(kind="free")})
    await step.video()
    tries = [take for take in await step.takes() if (take.part, take.recipe) == (part, wanted)]
    try:
        take, mine = await step.store.claim_take(
            video.production_id,
            part,
            wanted,
            try_number=len(tries) + 1,
            card=card,
            order=order,
            option=option.model_copy(update={"price_micros": 0}),
            run_job_id=step.run_job_id,
            most_micros=step.most_micros,
        )
        if mine:
            await end_from_here(step, take, file_sha256, found)
    except Conflict:
        raise Held(CHANGED) from None
    except NotEnoughLeft as error:
        raise Held(f"{part_name(video, part)} was not made. {error}") from None


async def end_from_here(step: Step, take: Take, file_sha256: str | None, found: Verdict) -> None:
    """End a take of a film that is here. Whoever comes after a crash between two of these can do it all again."""
    job_id = f"{FROM_HERE}{take.take_id}"
    if take.job_id is None:
        await step.store.start_begun(take.take_id)
        await step.store.job_started(take.take_id, job_id)
    await step.store.take_ended(take.take_id, _as_judged(found, file_sha256, 0), job_id=job_id)


class _WrongKind(FileTrouble):
    """The job ended without any file of the kind that was ordered."""


async def _whole_file(step: Step, take: Take, job: Job) -> str:
    """The hash of the kept copy of what a job made.

    Another worker's tool may be writing the same file in place just now. So one that is empty, gone, or changed while
    it was copied is looked at again, a little later each time.
    """
    kind = "video/" if take.part.startswith("shot:") else "audio/"
    pauses = iter(step.bench.waits.file)
    while True:
        made = next((file.path for file in job.files if file.media_type.startswith(kind)), None)
        if made is None:
            raise _WrongKind(f"{take.tool_name} made nothing that can be used here.")
        try:
            before = _written(made)
            sha256 = await step.bench.files.keep(made)
            if _written(made) != before:
                raise FileTrouble("Its file was still being written.")
            return sha256
        except NoRoom:
            raise
        except (FileTrouble, FileNotFoundError) as error:
            pause = next(pauses, None)
            if pause is None:
                raise error if isinstance(error, FileTrouble) else FileTrouble("Its file is gone.") from None
        await asyncio.sleep(pause)
        if not (await newest(step, take)).unfinished:
            raise FileTrouble("Another worker has kept it.")
        again = await look_once(step, take, tool_of(step, take))
        if again is not None and again.state == "done":
            job = again


def _written(path: Path) -> tuple[int, int, int]:
    facts = path.stat()
    return facts.st_ino, facts.st_size, facts.st_mtime_ns
