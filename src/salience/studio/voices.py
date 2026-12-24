"""Speaking the lines: one voice for each speaker through the whole video, and speech that fits into its time."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from salience.studio.bench import Held, Step, Trouble, nobody_can
from salience.studio.contracts import Check, Job
from salience.studio.ears import written_down
from salience.studio.edit.ffmpeg import FileRefused
from salience.studio.edit.sound import measure_sound
from salience.studio.orders import DEFAULT_VOICE, rules_of, still_to_pay, voice_order, voices_of
from salience.studio.production import (
    NARRATOR,
    SAYS_THE_WORDS,
    Line,
    Production,
    Take,
    Timeline,
    line_part,
    timeline,
)
from salience.studio.router import Choice
from salience.studio.search import shortened
from salience.studio.hearing import Heard, compared
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.line_checks import check_lines
from salience.studio.takes import Verdict, make_take, part_made


class NotHeard(Held):
    """A line is spoken, and what is heard are other words. `reason` tells the two apart."""

    def __init__(self, says: str, reason: str) -> None:
        super().__init__(says)
        self.reason = reason


FASTEST = 1.12  # faster speech sounds hurried
_PARTS_SHOWN = 3  # of a line that was heard otherwise
_SPOKEN_AT_MOST = 2  # how often a line that is heard otherwise is spoken, before a person is asked


async def speak(step: Step) -> Production:
    """Every line spoken and measured. Raises Held when what is said does not fit into the video."""
    video = await step.video()
    await check_lines(step, video, await step.bench.claims.of(video))
    video = await choose_voices(step, video)
    for number in range(1, len(video.lines) + 1):
        await speak_line(step, video, number)
    laid = laid_out(video, await step.takes())
    if laid.places.why_not is not None:
        raise Held(does_not_fit(laid.places))
    return video


async def speak_line(step: Step, video: Production, number: int) -> None:
    line = video.lines[number - 1]
    await step.pulse.doing(f"Speaking line {number} of {len(video.lines)}.")
    part = line_part(line.line_id)

    async def attempt(takes: Sequence[Take], failed: Sequence[Take]) -> None:
        misheard = [take for take in failed if said_otherwise(take)]
        if len(misheard) >= _SPOKEN_AT_MOST:
            reason = misheard[-1].reason or ""
            says = f"Line {number} was spoken {len(misheard)} times and not heard as it is written. {reason}"
            raise NotHeard(says, reason)
        async with step.scratch() as folder:
            ((tool_id, voice),) = voices_of(video, line.speaker).items()
            order = voice_order(video, line, voice)
            left = await step.left_micros()
            if failed:
                left -= await still_to_pay(step, video, part, {}, folder)
            choice = await step.choose(order, rules_of(video.settings), folder, left_micros=left, only=tool_id)
            if choice.tool is None or choice.plan is None:
                is_paid = any(one.lacks_micros is not None for one in choice.passed_over)
                approved = await step.what_was_approved() if is_paid else ""
                raise _voice_is_gone(video, line, choice, approved)
            await make_take(step, video, part, choice.tool, order, choice.plan.options[0], judge_line)

    await part_made(step, video, part, judge_line, attempt)


def _voice_is_gone(video: Production, line: Line, choice: Choice, approved: str) -> Held | Trouble:
    tool = choice.passed_over[0]
    who = "The narrator" if line.speaker == NARRATOR else _name_of(video, line.speaker)
    sentence = f"{who}'s voice cannot be used any more. {tool.why} {approved}".strip()
    return Trouble(sentence) if tool.ask_again else Held(sentence)


def _name_of(video: Production, speaker: str) -> str:
    return next(one.name for one in video.settings.cast if one.character_id == speaker)


async def judge_line(step: Step, video: Production, take: Take, path: Path, job: Job) -> Verdict:
    try:
        heard = await measure_sound(step.media, path)
    except FileRefused:
        return _not_heard("It cannot be read as sound.")
    if heard.loudness is None:
        return _not_heard("Nothing can be heard in it.")
    sound = Check(name="is_heard", status="pass", says=f"It is {heard.seconds:.1f} seconds of sound.", by="ffmpeg")
    words = await _says_the_words(step, video, take, path)
    good, why = words.status != "fail", words.says if words.status == "fail" else ""
    return Verdict(good, why, seconds=heard.seconds, words=job.words, checks=(sound, words))


async def _says_the_words(step: Step, video: Production, take: Take, path: Path) -> Check:
    assert take.order.ability == "voice"
    try:
        async with step.scratch() as folder:
            text = await written_down(step, video, path, folder, f"take-{take.take_id}")
    except (Trouble, Held) as error:
        # It may have been paid for, and the finished file is listened to in any case.
        says = cut_to_a_sentence(f"It was not checked whether it says the words. {error}")
        return Check(name=SAYS_THE_WORDS, status="not_checked", says=says, by="ear")
    (heard,) = compared([take.order.text], text, take.order.language)
    if heard.fault is None and not heard.is_sure:
        says = f"It has a number that could not be compared. {told_apart(heard)}"
        return Check(name=SAYS_THE_WORDS, status="not_checked", says=cut_to_a_sentence(says), by="ear")
    if heard.fault is None:
        return Check(name=SAYS_THE_WORDS, status="pass", says="Its words are heard as they are written.", by="ear")
    return Check(name=SAYS_THE_WORDS, status="fail", says=cut_to_a_sentence(told_apart(heard)), by="ear")


def said_otherwise(take: Take) -> bool:
    return any(check.name == SAYS_THE_WORDS and check.status == "fail" for check in take.checks)


def told_apart(heard: Heard) -> str:
    """What was meant and what was heard, for a person."""
    if not heard.heard:
        return f"Nothing is heard of “{shortened(heard.meant, 300)}”."
    fault = f": {heard.fault}" if heard.fault else ""
    parts = [
        f"“{shortened(meant, 150)}” is heard as “{shortened(other, 150)}”" if other else f"“{meant}” is not heard"
        for meant, other in heard.apart[:_PARTS_SHOWN]
    ]
    return f"{', and '.join(parts) or 'It is heard rightly'}{fault}."


def _not_heard(why: str) -> Verdict:
    return Verdict(False, why, checks=(Check(name="is_heard", status="fail", says=why, by="ffmpeg"),))


# --- Whose voice it is


def has_all_voices(video: Production) -> bool:
    """Whether it is settled, as a plan does, who speaks each line."""
    return all(len(voices_of(video, line.speaker)) == 1 for line in video.lines)


async def choose_voices(step: Step, video: Production) -> Production:
    """Give every speaker who has none a voice, and keep only one of several, together with the tool it belongs to.

    From then on it is asked of no other tool. When it is gone, a person has to choose, since one voice in the middle
    of a video cannot be swapped for another.
    """
    settings = video.settings
    for line in video.lines:
        speaker = line.speaker
        if len(voices_of(video, speaker)) == 1:
            continue
        async with step.scratch() as folder:
            chosen = await _choose_voice(step, video, line, folder)
        if speaker == NARRATOR:
            settings = settings.model_copy(update={"voices": chosen})
        else:
            cast = tuple(
                one.model_copy(update={"voices": chosen}) if one.character_id == speaker else one
                for one in settings.cast
            )
            settings = settings.model_copy(update={"cast": cast})
        video = video.model_copy(update={"settings": settings})
    return await step.save(video)


async def _choose_voice(step: Step, video: Production, line: Line, folder: Path) -> dict[str, str]:
    named, rules = voices_of(video, line.speaker), rules_of(video.settings)
    left = await step.budget_micros()
    listed = rules.allowed.get("voice")
    order = listed or [tool.card.tool_id for tool in step.bench.toolbox.with_ability("voice")]
    # The tool that speaks for the narrator speaks for everyone if it can.
    tries: list[str | None] = [*filter(named.__contains__, order), *named] if named else [*video.settings.voices, None]
    passed_over = []
    for tool_id in dict.fromkeys(tries):
        wanted = voice_order(video, line, named.get(tool_id) if tool_id else None)
        choice = await step.choose(wanted, rules, folder, left_micros=left, only=tool_id)
        if choice.tool is not None and choice.plan is not None:
            voice = choice.plan.options[0].settings.get("voice")
            is_named = isinstance(voice, str) and 0 < len(voice) <= 200
            return {choice.tool.card.tool_id: str(voice) if is_named else DEFAULT_VOICE}
        passed_over += [tool for tool in choice.passed_over if tool not in passed_over]
    raise nobody_can("voice", passed_over)


# --- Fitting it into the time there is


@dataclass(frozen=True)
class Laid:
    """Where everything is, with speech at `speed`. `takes` have their lengths and word times at that speed."""

    places: Timeline
    speed: float
    takes: tuple[Take, ...]


def laid_out(video: Production, takes: Sequence[Take]) -> Laid:
    """The timeline, with speech a little faster when nothing else makes it fit. No line is spoken again for that."""
    takes = tuple(takes)
    places = timeline(video, takes)
    if places.why_not is None or places.speed_to_fit is None:
        return Laid(places, 1.0, takes)
    # The timeline counts whole pictures, so one step more can be needed than it says.
    for percent in range(round(places.speed_to_fit * 100), round(FASTEST * 100) + 1):
        faster = tuple(_faster(take, percent / 100) if take.part.startswith("line:") else take for take in takes)
        fitting = timeline(video, faster, speed=percent / 100)
        if fitting.why_not is None:
            return Laid(fitting, percent / 100, faster)
    return Laid(places, 1.0, takes)


def _faster(take: Take, speed: float) -> Take:
    words = tuple(
        word.model_copy(update={"start_ms": round(word.start_ms / speed), "end_ms": round(word.end_ms / speed)})
        for word in take.words
    )
    seconds = None if take.seconds is None else take.seconds / speed
    return take.model_copy(update={"seconds": seconds, "words": words})


def does_not_fit(places: Timeline) -> str:
    if places.speed_to_fit is None:
        return str(places.why_not)
    percent = round((FASTEST - 1) * 100)
    return f"{places.why_not} Speaking up to {percent}% faster is not enough, and no words are cut off."
