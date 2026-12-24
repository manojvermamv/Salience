"""Music is wanted, not required: a video without it is still a video, and its report says so."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

from salience.studio.accepting import accepted
from salience.studio.bench import Held, Step, Trouble, nobody_can
from salience.studio.contracts import Check, Job
from salience.studio.edit.ffmpeg import FileRefused
from salience.studio.edit.sound import measure_sound
from salience.studio.orders import items_had, music_order, rules_of, still_to_pay
from salience.studio.production import MUSIC, Production, Take
from salience.studio.rights import why_not_usable
from salience.studio.takes import Verdict, make_take, part_made

logger = logging.getLogger(__name__)


async def find_music(step: Step) -> bool:
    """Whether the video has all the music it wants."""
    video = await step.video()
    if video.music is None or await accepted(step) is not None:
        return True  # what a person took as it is gets no other music

    async def attempt(takes: Sequence[Take], failed: Sequence[Take]) -> None:
        await step.pulse.doing("Looking for music.")
        async with step.scratch() as folder:
            order = music_order(video, items_had(takes, MUSIC))
            left = await step.left_micros()
            if failed:
                left -= await still_to_pay(step, video, MUSIC, {}, folder)
            if await step.pays_no_more(MUSIC):
                left = 0
            choice = await step.choose(order, rules_of(video.settings), folder, left_micros=left)
            if choice.tool is None or choice.plan is None:
                raise nobody_can("music", choice.passed_over)
            usable = [
                option
                for option in choice.plan.options
                if option.source is None or why_not_usable(option.source, video.settings.licences) is None
            ]
            if not usable:
                raise Held("None of the music that was found may be used.")
            why = " ".join(f"{tool.name}: {tool.why}" for tool in choice.passed_over) or None
            await make_take(step, video, MUSIC, choice.tool, order, usable[0], judge_tune, instead_of=why)

    try:
        await part_made(step, video, MUSIC, judge_tune, attempt)
    except (Held, Trouble) as error:
        logger.info("a video is made without music: %s", error)
        return False
    return True


async def judge_tune(step: Step, video: Production, take: Take, path: Path, job: Job) -> Verdict:
    try:
        heard = await measure_sound(step.media, path)
    except FileRefused:
        why = "It cannot be read as sound."
    else:
        if heard.loudness is not None:
            says = f"It is {heard.seconds:.0f} seconds of music."
            return Verdict(True, seconds=heard.seconds, checks=(_check("pass", says),))
        why = "Nothing can be heard in it."
    return Verdict(False, why, checks=(_check("fail", why),))


def _check(status: str, says: str) -> Check:
    return Check.model_validate({"name": "is_heard", "status": status, "says": says, "by": "ffmpeg"})

