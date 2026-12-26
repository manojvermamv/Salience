"""Judging one clip: which stretch of it shows what is wanted, and whether that stretch can be used."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import Check, Job
from salience.studio.edit.editlist import Frame, frame_for
from salience.studio.edit.ffmpeg import FileRefused
from salience.studio.edit.measure import check_clip, cuts, facts, pictures
from salience.studio.edit.shots import kept_share
from salience.studio.edit.sound import measure_sound, sound_of
from salience.studio.ears import listened, told_apart
from salience.studio.eyes import Looks, Proof, Seen, harm_check, look_at, looked_at_by, other_than_asked, overlay_check
from salience.studio.film import KEPT_SECONDS, Film, cleared_mark, scenes_of
from salience.studio.hearing import compared
from salience.studio.jobs import cut_to_a_sentence, part_name
from salience.studio.names import SOMETHING_REAL, is_not_the_thing
from salience.studio.orders import SPARE_SECONDS, name_of_the_news, named_check
from salience.studio.production import (
    HARM_IN_DOUBT,
    IS_SPOKEN,
    NOBODY_IS_HARMED,
    Piece,
    Production,
    Take,
    current_take,
    for_an_eye,
    has_harm,
    recipe,
    shot_part,
    waiting_for_a_word,
)
from salience.studio.proving import AS_CROPPED, SHOWN_WHOLE, Wish, prove_stretch, verdict_of
from salience.studio.stills import beside_credit
from salience.studio.timed import on_the_script
from salience.studio.takes import Verdict

ELSEWHERE = "Another shot of this video already shows this footage."
_HARMFUL = "Something that must not be shown was seen in this film when it was looked at before."


async def judge_clip(
    step: Step, video: Production, take: Take, path: Path, job: Job, *, known: Seen | None = None
) -> Verdict:
    """Find the best stretch for the shot and check it. Raises Trouble only for what is not the clip's fault. `known` is
    what was seen in the small picture of a still one."""
    taken = await shown_elsewhere(step, video, take)
    if taken is None:
        return Verdict(False, ELSEWHERE)
    if await _has_known_harm(step, take):
        return Verdict(False, _HARMFUL)
    name = part_name(video, take.part)
    await step.pulse.doing(f"Making {name[0].lower()}{name[1:]}: looking at take {take.try_number}.")
    try:
        async with step.scratch() as folder:
            found = await _judged(step, video, take, path, folder, taken=taken, known=known)
    except FileRefused as refused:
        return _bad("plays", str(refused))
    if found.good and overlaps(found, await shown_elsewhere(step, video, take)):
        return replace(found, good=False, reason=ELSEWHERE)
    # Another shot may have looked at the same film meanwhile.
    return replace(found, good=False, reason=_HARMFUL) if found.good and await _has_known_harm(step, take) else found


async def judge_film(
    step: Step, video: Production, take: Take, path: Path, *, kept: Sequence[Verdict] = ()
) -> Verdict:
    """Look through a film that is here already for the shot of this take, in what no other shot shows of it. `kept` are
    the pieces of it that the shot shows already."""
    taken = await shown_elsewhere(step, video, take)
    if taken is None:
        return Verdict(False, ELSEWHERE)
    try:
        async with step.scratch() as folder:
            return await _judged(step, video, take, path, folder, taken=taken, kept=kept)
    except FileRefused as refused:
        return _bad("plays", str(refused))


async def _judged(
    step: Step,
    video: Production,
    take: Take,
    path: Path,
    folder: Path,
    *,
    taken: Sequence[tuple[float, float]] = (),
    kept: Sequence[Verdict] = (),
    known: Seen | None = None,
) -> Verdict:
    """`taken` are the parts of the film that other shots show, and `kept` the pieces that this one shows already."""
    if (origin := origin_of(step, take)) in ("picture", "graphic"):
        return await _still(step, video, take, path, folder, is_graphic=origin == "graphic", known=known)
    # A photograph that the camera moves over passes every other check, and nobody may take it for footage.
    order, is_made = take.order, is_made_by_a_tool(step, take)
    assert order.ability == "shot"
    must_move = not is_made or video.intent.requires_subject_motion or not video.intent.allow_still_fallback
    clip = await facts(step.media, path)
    title = take.source.title if take.source is not None else ""
    news = await name_of_the_news(step, video, take.part, title)
    wish = Wish(
        step,
        video,
        path,
        for_an_eye(order.wanted, order.characters) if is_made else order.wanted,
        folder,
        must_move,
        must_be_filmed=not video.intent.allow_still_fallback or not is_made,
        made_by=take.tool_name if is_made else None,
        looks=Looks(step, take.part, is_film=not is_made),
        news=news if not is_made else None,
        title=title,
        kept=kept_share(clip, frame_for(video.settings.aspect)),
    )
    if wish.is_cropped:
        # What was proved before the crop was looked at may not have the wanted thing in it.
        as_shown_now = (AS_CROPPED, SHOWN_WHOLE)
        kept = [one for one in kept if any(text in check.says for check in one.checks for text in as_shown_now)]
    found = await _found(wish, order.seconds - SPARE_SECONDS, taken, kept)
    if found.framing == "whole" and not found.pieces and found.seconds:
        # How it is shown is told of each piece, so also of the only one.
        only = Piece(
            start_seconds=found.start_seconds,
            seconds=found.seconds,
            focus=found.focus or (0.5, 0.5),
            framing="whole",
        )
        found = replace(found, pieces=(only,))
    if video.is_story and take.paid and not found.good:
        found = _left_to_a_person(found, must_move=must_move)
    if found.good and order.speech and _lets_people_speak(step, take):
        found = await _with_its_words(step, video, take, path, folder, found)
    # An eye that is changed later may say otherwise.
    was_looked_at = bool(wish.looks.seen) or any(check.by == "eye" for check in found.checks)
    return replace(found, checks=(*found.checks, looked_at_by(step, video))) if was_looked_at else found


def _left_to_a_person(found: Verdict, *, must_move: bool) -> Verdict:
    """A clip that was paid for is kept when nothing stands against it but that the eye did not find in it all that was
    wished for. Another would cost as much again and might be no better, and a person can see that for themselves: the
    finished video is not called ready before one has looked at it and taken it. Harm, lettering that is laid over it,
    and whatever was measured refuse it as ever."""
    only_told = {"no_foreign_lettering", "is_filmed", *(() if must_move else ("moves_by_itself",))}
    against = {check.name: check for check in found.checks if check.status != "pass" and check.name not in only_told}
    if found.seconds is None or against.pop("shows_what_was_asked", None) is None:
        return found
    harm = against.pop(NOBODY_IS_HARMED, None)
    if against or (harm is not None and harm.status == "fail"):
        return found
    # Where harm could not be ruled out, that is what a person is asked about, before it goes into the video.
    return replace(found, good=harm is None, reason=harm.says if harm is not None else "")


def _lets_people_speak(step: Step, take: Take) -> bool:
    cards = {tool.card.tool_id: tool.card for tool in step.bench.toolbox.with_ability("shot")}
    return take.tool_id in cards and cards[take.tool_id].limits.speech is not None


async def _with_its_words(
    step: Step, video: Production, take: Take, path: Path, folder: Path, found: Verdict
) -> Verdict:
    """The verdict, with whether the people in the clip are heard saying what they were given. Other words than that would
    come out of somebody's mouth, so they are a no."""
    order = take.order
    assert order.ability == "shot"
    await step.pulse.doing(f"Listening to what is said in {part_name(video, take.part)[0].lower()}{part_name(video, take.part)[1:]}.")
    try:
        sound = await sound_of(step.media, path, found.start_seconds, found.seconds or order.seconds, folder / "said.wav")
        is_heard = (await measure_sound(step.media, sound)).loudness is not None
    except FileRefused:
        is_heard = False
    if not is_heard:
        return _with(found, Check(name=IS_SPOKEN, status="fail", says="Nobody is heard in it.", by="ffmpeg"))
    try:
        told = await listened(step, video, sound, folder, "said")
    except (Trouble, Held) as error:
        # It was paid for, and whoever says yes to the finished video hears it.
        says = cut_to_a_sentence(f"It was not checked whether its people say their words. {error}")
        return _with(found, Check(name=IS_SPOKEN, status="not_checked", says=says, by="ear"))
    lines = [one.text for one in order.speech]
    wrong = [one for one in compared(lines, told.text, order.language) if one.fault is not None]
    if wrong:
        return _with(found, Check(name=IS_SPOKEN, status="fail", says=cut_to_a_sentence(told_apart(wrong[0])), by="ear"))
    # When each word is said in the clip, counted from where its piece begins, so that captions light it as lips say it.
    words = on_the_script(" ".join(lines), told.words, found.seconds or order.seconds)
    found = replace(found, words=words)
    return _with(found, Check(name=IS_SPOKEN, status="pass", says="Its people are heard saying their words.", by="ear"))


def _with(found: Verdict, check: Check) -> Verdict:
    checks = (*found.checks, check)
    return replace(found, checks=checks, good=False, reason=check.says) if check.status == "fail" else replace(found, checks=checks)


async def _found(
    wish: Wish, needed: float, taken: Sequence[tuple[float, float]], kept: Sequence[Verdict]
) -> Verdict:
    if wish.made_by is None:
        return await Film(wish, needed, taken, kept).pieces()
    media, path = wish.step.media, wish.path
    scenes = scenes_of(await cuts(media, path), (await facts(media, path)).seconds, needed)
    if not scenes:
        return _bad("long_enough", f"It has no scene that lasts the {needed:.1f} seconds that are needed.")
    start, end = scenes[0]
    length = min(end - start, needed + KEPT_SECONDS)
    measured = await check_clip(media, path, start_seconds=start, seconds=length, needs_motion=wish.must_move)
    if any(check.status != "pass" for check in measured):
        return verdict_of(measured)
    return await prove_stretch(wish, start, length, measured=measured)


def origin_of(step: Step, take: Take) -> str | None:
    """What a clip is. When its tool is gone, what has no source was made, and only footage was measured for motion."""
    origins = {tool.card.tool_id: tool.card.origin for tool in step.bench.toolbox.with_ability("shot")}
    if take.tool_id in origins:
        return origins[take.tool_id]
    if take.source is None:
        return "graphic" if take.option.settings.get("graphic") is True else "generated"
    return "recorded" if any(check.name in _OF_FOOTAGE for check in take.checks) else "picture"


def is_made_by_a_tool(step: Step, take: Take) -> bool:
    """Whether nobody ever filmed it."""
    return origin_of(step, take) != "recorded"


_OF_FOOTAGE = ("not_frozen", "moves_by_itself")


async def _still(
    step: Step, video: Production, take: Take, path: Path, folder: Path, *, is_graphic: bool, known: Seen | None = None
) -> Verdict:
    """A picture that moves gently, looked at once as it is shown, or a graphic, whose words come from checked claims
    and in which there is nothing for an eye. `known` is what the eye said of the whole picture before it was fetched,
    and counts too."""
    order, clip = take.order, await facts(step.media, path)
    assert order.ability == "shot"
    if clip.seconds < order.seconds - SPARE_SECONDS:
        return _bad("long_enough", f"It lasts {clip.seconds:.1f} seconds, and {order.seconds:.1f} are needed.")
    if is_graphic:
        says = ("It is a graphic with checked words, and no footage.", "Nobody is in it.", "Its lettering is our own.")
        names = ("shows_what_was_asked", NOBODY_IS_HARMED, "no_foreign_lettering")
        checks = [
            Check(name=name, status="pass", says=text, by="studio") for name, text in zip(names, says, strict=True)
        ]
        return Verdict(True, seconds=clip.seconds, checks=tuple(checks))
    title = take.source.title if take.source is not None else ""
    news = await name_of_the_news(step, video, take.part, title)
    # An eye cannot know the name of what is spoken of. What it can tell is whether this is a photograph of something.
    wanted = SOMETHING_REAL if news is not None else order.wanted
    before = known
    if before is None:
        # As after a crash. Harm may be anywhere in it, also behind the credit.
        whole_folder = folder / "whole"
        whole_folder.mkdir(mode=0o700)
        (whole,) = await pictures(step.media, path, [clip.seconds / 2], whole_folder)
        before = (await look_at(step, video, whole, wanted, whole_folder)).seen
    # Our own credit is no lettering of somebody else, so it is left out here.
    first, last = beside_credit(Frame(clip.width, clip.height))
    part = (0, first, clip.width, last - first)
    (shown,) = await pictures(step.media, path, [clip.seconds / 2], folder, part=part)
    seen = (await look_at(step, video, shown, wanted, folder)).seen
    # Whether it is a photograph was told by its small picture already, and the clip only moves it.
    is_seen = seen.shows_it or (news is not None and before.shows_it)
    does_it = is_seen and seen.made != "drawn" and (news is None or not is_not_the_thing(seen.shows))
    status = "pass" if does_it else "fail" if seen.judged else "not_checked"
    told = "It is a still picture that shows it."
    if not is_seen:
        told = other_than_asked([seen]) or "It could not be told what it shows."
    elif not does_it:
        told = "It is drawn, and no photograph."
    elif news is not None:
        told = f"It is a still picture of {news}, which is spoken of here."
    shows = Check.model_validate({"name": "shows_what_was_asked", "status": status, "says": told, "by": "eye"})
    lettering = overlay_check(Proof((), None, seen.overlay))
    is_lettered = lettering.status == "fail"
    harm = harm_check([before, seen])
    mark = cleared_mark(step, video, take.source.item if take.source is not None else take.take_id)
    if harm.status == "pass":
        mark.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        mark.touch()
    elif harm.says == HARM_IN_DOUBT and mark.exists():
        cleared = "No harm was seen in it, and an earlier look at this very picture cleared it."
        harm = harm.model_copy(update={"status": "pass", "says": cleared})
    found = verdict_of([shows, harm, *([lettering] if is_lettered else [])], told=[] if is_lettered else [lettering])
    named = [named_check(news, title)] if news is not None and does_it else []
    return replace(found, seconds=clip.seconds, checks=(*found.checks, *named, looked_at_by(step, video)))


# --- What was found


def _bad(name: str, says: str) -> Verdict:
    return Verdict(False, says, checks=(Check(name=name, status="fail", says=says, by="ffmpeg"),))


async def _has_known_harm(step: Step, take: Take) -> bool:
    """Whether harm was seen in the film of a take, for whichever shot and at whatever time."""
    if take.source is None:
        return False
    others = [other for other in await step.takes() if other.take_id != take.take_id and other.source is not None]
    return any(other.source.item == take.source.item and has_harm(other) for other in others if other.source)


async def shown_elsewhere(step: Step, video: Production, take: Take) -> list[tuple[float, float]] | None:
    """The parts of a take's film that other shots show, as start and end. None when it may be all of it: another shot
    picked the same film at the same moment and is not done with it. Of those two the later one yields."""
    if take.source is None:
        return []
    takes, taken = await step.takes(), []
    for shot in video.shots:
        part = shot_part(shot.shot_id)
        if part == take.part:
            continue
        there = current_take(video, part, takes)
        if there is None and step.a_person_decides:
            # A person may take each of these, so no two shots offer them the same.
            for other in waiting_for_a_word(video, part, takes):
                if other.source is not None and other.source.item == take.source.item:
                    taken += [(piece.start_seconds, piece.start_seconds + piece.seconds) for piece in other.stretches]
        for other in takes:
            is_earlier = (other.made_at, other.take_id) < (take.made_at, take.take_id)
            is_same = other.source is not None and other.source.item == take.source.item
            if other.part != part or not is_earlier or not is_same:
                continue
            if other == there:
                taken += [(piece.start_seconds, piece.start_seconds + piece.seconds) for piece in other.stretches]
            elif other.unfinished and other.recipe == recipe(video, part):
                return None
    return taken


def overlaps(found: Verdict, taken: Sequence[tuple[float, float]] | None) -> bool:
    """Whether something of what was found is shown by another shot."""
    if taken is None:
        return True
    start = found.start_seconds
    mine = [(one.start_seconds, one.start_seconds + one.seconds) for one in found.pieces]
    mine = mine or [(start, start + (found.seconds or 0))]
    return any(begins < to and from_ < ends for begins, ends in mine for from_, to in taken)
