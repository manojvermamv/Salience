"""Looking at the finished file and listening to it, and what that means for each thing the goal requires.

What could not be checked is never a pass.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from itertools import batched
from pathlib import Path
from statistics import median

from salience.shared.wording import listed
from salience.studio.accepting import (
    ALWAYS,
    HOW_TO_ACCEPT,
    MAKE_AGAIN,
    TAKEN,
    accepted,
    as_taken,
    can_be_accepted,
    in_the_way,
    required,
    told,
)
from salience.studio.bench import Held, SaysNo, Step, Trouble
from salience.studio.clips import is_made_by_a_tool, origin_of
from salience.studio.contracts import Character, Check
from salience.studio.ears import nobody_listens, told_apart, written_down
from salience.studio.edit.checks import check_master
from salience.studio.edit.editlist import CutShot, EditList, Frame
from salience.studio.edit.ffmpeg import EditFailed
from salience.studio.edit.measure import facts, looks, pictures
from salience.studio.edit.shots import cut_shot, sharp_part
from salience.studio.eyes import Seen, harm_check, look_at, prove
from salience.studio.finish import NOTE, Assembly, assembled, current_render, cuts_folder, edit_list, laid_over
from salience.studio.hearing import Heard, beyond, compared
from salience.studio.jobs import cut_to_a_sentence, part_name
from salience.studio.lettering import DRAWN
from salience.studio.line_checks import answered_for, doubts
from salience.studio.opening import first_picture_check
from salience.studio.orders import put_off
from salience.studio.production import (
    MUSIC,
    NOBODY_IS_HARMED,
    ChooseTake,
    ConfirmCharacters,
    Line,
    Production,
    Render,
    Shot,
    Take,
    for_an_eye,
    is_only_doubtful,
    recipe,
    line_part,
    notes_on_harm,
    shot_part,
)
from salience.studio.rights import why_not_usable
from salience.studio.swapped import all_answered, as_planned
from salience.studio.voices import said_otherwise

_HARM_IN_FILM = "harm_in_its_film"  # the name of one that tells of a shot whose film no other shot may use
_SAME_PICTURE = 12.0  # of 255; another scene differs by 30 and more
_SPEECH = "speech_is_the_script"
LISTEN = "listen_yourself"  # the name of one that asks a person to do what no tool here can
MADE = "made_by_a_tool"  # the name of a finding that only tells which clips nobody filmed

# Which findings answer each thing that a goal can require.
_ANSWERS: dict[str, tuple[str, ...]] = {
    "action_coverage": ("actions_in_order",),
    "subject_motion": ("moves_by_itself",),
    # A slow pan over a photograph is not still. Only the measure of what moves by itself tells it from a scene.
    "no_still_fallback": ("clips_are_not_still", "moves_by_itself"),
    "continuity": ("clean_joins", "not_black", "same_characters"),
    "audio_and_language": ("has_speech", "loudness", "speech_is_the_script", "captions_match"),
    "rights": ("rights_known",),
}
# What is asked of every single clip: the finding for the video, the clip's own check, what was asked, and a yes.
_OF_EACH_CLIP = (
    (
        "moves_by_itself",
        "moves_by_itself",
        "something moves by itself",
        "",  # then the measured numbers are told
    ),
    ("clips_are_not_still", "not_frozen", "it is more than a still picture", "No shot is a still picture."),
    (
        "nobody_is_harmed",
        "nobody_is_harmed",
        "nobody is hurt in it",
        "Nobody is hurt in it, and nothing else in it is shocking.",
    ),
    (
        "no_foreign_lettering",
        "no_foreign_lettering",
        "a logo or lettering of somebody else is in it",
        "No logo, watermark or lettering of somebody else was seen in the clips.",
    ),
    ("is_filmed", "is_filmed", "it is real footage", "Every clip is real footage, and not drawn or animated."),
)


async def inspect(step: Step) -> Render:
    """The current render with a finding for each check, and one for each thing the goal requires."""
    takes = await step.takes()
    assembly = assembled(await step.video(), takes)
    render = await current_render(step, assembly)
    if render is None:
        raise Held("The video was changed after it was put together, so there is no file of it to look at.")
    changes, stored = await step.store.changes(step.production_id), await step.bench.claims.under(assembly.video)
    gone = doubts(assembly.video, changes, stored, a_person_decides=step.a_person_decides)
    if gone:
        # A claim was turned down or contradicted while the video was made.
        raise Held(" ".join(one.says for one in gone))
    taken = await accepted(step)
    if taken is not None and taken[0].file_sha256 == render.file_sha256 and taken[0].takes == assembly.ids:
        return await step.store.render_checked(render.render_id, as_taken(*taken))
    path = await step.kept_file(render.file_sha256)
    clips = {number: assembly.takes[shot_part(shot.shot_id)] for number, shot in enumerate(assembly.video.shots, 1)}
    made = {number: take.tool_name for number, take in clips.items() if is_made_by_a_tool(step, take)}
    stills = {number for number, take in clips.items() if origin_of(step, take) in ("picture", "graphic")}
    await step.pulse.doing("Checking the finished video.")
    async with step.scratch() as folder:
        try:
            measured = await check_master(step.media, path, await edit_list(step, assembly, folder))
            whole, _ = await laid_over(step, assembly, folder)
            shots, seen = await _shots(step, assembly, whole, path, folder)
            took = await _taken_by_a_person(step, assembly)
            found = [
                *measured,
                await first_picture_check(step, assembly.video, path, whole.shots[0], whole.frame, folder),
                *shots,
                *_from_the_clips(assembly, made, stills, took, harm_check(_left_to_judge(seen, took)) if seen else None),
                *_told_who_took(took),
                *_made_by_tools(made),
                *(_finding(_HARM_IN_FILM, True, says) for says in notes_on_harm(assembly.video, assembly.takes, takes)),
                await _characters(step, assembly, path, folder),
                *await _speech(step, assembly, path, folder),
                _captions(assembly, next((check for check in render.checks if check.name == DRAWN), None)),
                _rights(assembly),
                *_music(assembly, takes),
                *as_planned(assembly.video, assembly.takes, step.approval),
                *all_answered(put_off(takes).values()),
                *(check for check in render.checks if check.name in (NOTE, DRAWN)),
            ]
        except EditFailed as error:
            raise Trouble(f"The finished video could not be checked. {error}") from None
    return await step.store.render_checked(render.render_id, (*_requirements(assembly.video, found), *found))


def how_to_accept(video: Production, checks: Iterable[Check]) -> str:
    """What a person can do instead of having it made again, or nothing."""
    return f" {HOW_TO_ACCEPT}" if can_be_accepted(video, checks) else ""


def why_not_ready(video: Production, checks: Iterable[Check]) -> str | None:
    """What keeps a video from being called ready, as a sentence, or None. One that was never looked at is not ready."""
    wrong = dict.fromkeys(check.says for check in in_the_way(video, checks))
    return f"The video is not ready. {' '.join(wrong)}" if wrong else None


def notes(video: Production, checks: Iterable[Check]) -> list[str]:
    """What a person has to know before they say yes to a video that is ready: whatever failed or could not be checked
    and did not stop it, what the edit made otherwise than wished, which clips a tool made, and which are from a film with
    harm in it. When a person took it as it is, also what had stood in the way."""
    checks, needed = list(checks), required(video)
    decides = {*ALWAYS, *needed, *(part for name in needed for part in _ANSWERS[name])}
    if any(check.name == TAKEN for check in checks):
        decides -= {"shots_show_it", "actions_in_order", "same_characters"}
    told = (one for one in checks if one.status != "pass" or one.name in (NOTE, MADE, _HARM_IN_FILM))
    return list(dict.fromkeys(one.says.removesuffix(MAKE_AGAIN) for one in told if one.name not in decides))


def _requirements(video: Production, found: Sequence[Check]) -> list[Check]:
    by_name = {check.name: check for check in found}
    answers = []
    for name in required(video):
        # What nobody here can hear a person is asked to, so it does not stand in the way of asking them.
        parts = [told(by_name, part) for part in _ANSWERS[name] if part != _SPEECH or LISTEN not in by_name]
        failed = [part for part in parts if part.status == "fail"]
        unchecked = [part for part in parts if part.status == "not_checked"]
        good = False if failed else None if unchecked else True
        answers.append(_finding(name, good, " ".join(part.says for part in failed or unchecked or parts)))
    return answers


def _finding(name: str, good: bool | None, says: str, by: str = "studio") -> Check:
    """None: it could not be checked."""
    status = {True: "pass", False: "fail", None: "not_checked"}[good]
    return Check.model_validate({"name": name, "status": status, "says": cut_to_a_sentence(says), "by": by})


# --- What is seen


async def _shots(
    step: Step, assembly: Assembly, whole: EditList, path: Path, folder: Path
) -> tuple[list[Check], dict[int, list[Seen]]]:
    """Whether every shot shows what was wanted for it where it is now, and every required action is seen. A shot whose
    pictures in the finished file are those that were judged in its clip is not judged again. Otherwise the eye looks at
    it, and what it saw is given too, by the number of the shot."""
    fps, seen = assembly.laid.places.fps, dict[int, list[Seen]]()
    cuts: dict[int, list[tuple[int, CutShot]]] = {}
    start = 0
    for at, cut in enumerate(whole.shots):
        cuts.setdefault(whole.number_of(at), []).append((start, cut))
        start += cut.frames

    async def shows(number: int, shot: Shot, wanted: str) -> bool | None:
        if is_made_by_a_tool(step, assembly.takes[shot_part(shot.shot_id)]):
            wanted = for_an_eye(wanted, assembly.video.settings.cast)
        shown: list[bool | None] = []
        for start, cut in cuts[number]:
            # Whoever watches looks at the picture and not at the dark copy around it, so that is shown to the eye.
            clip = await facts(step.media, cut.clip)
            part = sharp_part(clip, whole.frame, cut.top, cut.share) if cut.framing == "whole" else None
            # Its own captions are in these pictures: foreign lettering was looked for in the clips. What may be harm is
            # told further on.
            proof = await prove(
                step, assembly.video, path, start / fps, cut.frames / fps, wanted, folder / shot.shot_id,
                may_be_lettered=True, may_be_doubtful=True, part=part,
            )  # fmt: skip
            seen.setdefault(number, []).extend(proof.seen)
            shown.append(proof.shows)
        return False if False in shown else None if None in shown else True

    each: dict[str, bool | None] = {}
    video_is_story = assembly.video.is_story
    drawn: set[str] = set()  # what a graphic stands for
    for number, shot in enumerate(assembly.video.shots, 1):
        take = assembly.takes[shot_part(shot.shot_id)]
        await step.pulse.doing(f"Checking the finished video: looking at shot {number} of {len(assembly.video.shots)}.")
        found = next((check for check in take.checks if check.name == "shows_what_was_asked"), None)
        # A yes to another wish says nothing of this one, as when a person took the clip of an older one.
        order, aspect = take.order, assembly.video.settings.aspect
        was_asked = order.ability == "shot" and (order.wanted, order.aspect) == (shot.wanted, aspect)
        # What was paid for in a story was kept although the eye did not find all in it. Asked once more, it could only
        # be in doubt of something that it had passed.
        is_known = found is not None and (found.status == "pass" or (video_is_story and take.paid)) and was_asked
        if is_known and all([await _is_as_judged(step, path, start, cut, whole.frame) for start, cut in cuts[number]]):
            assert found is not None
            each[shot.shot_id] = {"pass": True, "fail": False}.get(found.status)
            if origin_of(step, take) == "graphic":
                drawn.add(shot.shot_id)
        else:
            each[shot.shot_id] = await shows(number, shot, shot.wanted)
    names = {part_name(assembly.video, shot_part(shot_id)): shown for shot_id, shown in each.items()}
    checks = [_seen("shots_show_it", names, "Every shot shows what was wanted for it.")]
    actions, stands_for = {}, dict[str, list[str]]()
    for number, action in enumerate(assembly.video.intent.required_actions):
        # The shots stand in the order of the actions, so it is enough that each is seen in one of its own.
        told: list[bool | None] = []
        mine = [(at, shot) for at, shot in enumerate(assembly.video.shots, 1) if shot.action == number]
        for at, shot in sorted(mine, key=lambda one: one[1].shot_id in drawn):
            if True not in told:
                told.append(
                    each[shot.shot_id] if shot.wanted == action or shot.shot_id in drawn else await shows(at, shot, action)
                )
                if told[-1] and shot.shot_id in drawn:
                    why = _why_it_is_drawn(step, assembly.takes[shot_part(shot.shot_id)])
                    stands_for.setdefault(why, []).append(action)
        actions[action] = True if True in told else None if None in told else False
    if actions:
        checks.append(_seen("actions_in_order", actions, "Every required action is seen in it, in order."))
    checks += [_finding(NOTE, True, f"{why}: {'; '.join(shown)}.") for why, shown in stands_for.items()]
    return checks, seen


def _why_it_is_drawn(step: Step, take: Take) -> str:
    """The beginning of the note for whoever decides, up to what is only drawn."""
    if take.order.ability != "shot" or take.order.scene is None:
        return "No free footage or picture was found of this, so a graphic stands for it"
    draw = [tool.card.tool_id for tool in step.bench.toolbox.with_ability("shot") if tool.card.limits.scenes]
    if take.tool_id in draw:
        return "A drawn scene was chosen for this, so no footage of it was looked for"
    return "A scene was chosen for this and could not be drawn, so a graphic with the words stands for it"


async def _is_as_judged(step: Step, path: Path, start: int, cut: CutShot, frame: Frame) -> bool:
    """Whether the finished file shows a piece as it was cut from its clip, but for the lettering over it."""
    made = await cut_shot(step.media, cut, frame, cuts_folder(step))
    at = [round(cut.frames * share) for share in (0.25, 0.5, 0.75)]
    shown = await looks(step.media, path, [(start + one) / frame.fps for one in at])
    own = await looks(step.media, made.path, [(made.skip + made.before + one) / frame.fps for one in at])
    return all(_unlike(one, other) < _SAME_PICTURE for one, other in zip(shown, own, strict=True))


def _unlike(one: bytes, other: bytes) -> float:
    """How much the middle one of the fields of two pictures differs, of 255. Captions cover only some of them."""
    fields = zip(batched(one, 3), batched(other, 3), strict=True)
    return median(sum(abs(a - b) for a, b in zip(mine, its, strict=True)) / 3 for mine, its in fields)


def _seen(name: str, shown: Mapping[str, bool | None], good: str) -> Check:
    missing = [one for one, was_seen in shown.items() if was_seen is False]
    unsure = [one for one, was_seen in shown.items() if was_seen is None]
    if missing:
        says = f"This is not clearly seen in it: {'; '.join(missing)}."
        return _finding(name, False, f"{says}{MAKE_AGAIN}", "eye")
    if unsure:
        return _finding(name, None, f"It could not be told whether this is seen in it: {'; '.join(unsure)}.", "eye")
    return _finding(name, True, good, "eye")


async def _taken_by_a_person(step: Step, assembly: Assembly) -> dict[int, str]:
    """Who took a clip after it had been refused, since harm in it could not be ruled out, by the number of its shot."""
    takes = {number: assembly.takes[shot_part(shot.shot_id)] for number, shot in enumerate(assembly.video.shots, 1)}
    changes = await step.store.changes(step.production_id)
    return {
        number: record.changed_by[:120] or "a person"
        for number, take in takes.items()
        if is_only_doubtful(take)
        for record in changes
        if isinstance(record.change, ChooseTake) and record.change.take_id == take.take_id
    }


def _left_to_judge(seen: Mapping[int, Sequence[Seen]], took: Mapping[int, str]) -> list[Seen]:
    """All that was seen, without the doubt that a person has answered. What was clearly seen stays."""
    return [
        one.model_copy(update={"harm": "none"}) if number in took and one.is_doubtful else one
        for number, pictures in seen.items()
        for one in pictures
    ]


def _told_who_took(took: Mapping[int, str]) -> list[Check]:
    says = "It could not be ruled out that someone is hurt in shot {}. A person looked at that clip and took it."
    return [_finding("a_persons_word", None, says.format(number), person) for number, person in took.items()]


def _made_by_tools(made: Mapping[int, str]) -> list[Check]:
    """A person has to know before they say yes that something was never filmed, however real it looks."""
    findings = []
    for name in dict.fromkeys(made.values()):
        shots = [str(number) for number, tool in made.items() if tool == name]
        which = f"Shots {listed(shots)} were" if len(shots) > 1 else f"Shot {shots[0]} was"
        are = "are" if len(shots) > 1 else "is"
        findings.append(_finding(MADE, True, f"{which} made by {name} and {are} no real footage."))
    return findings


def _from_the_clips(
    assembly: Assembly, made: Mapping[int, str], stills: Collection[int], took: Mapping[int, str], harm: Check | None
) -> list[Check]:
    """What was found in every single clip, as one finding for the video. `made` are the shots that a tool made, `stills`
    those of them that are a picture or a graphic, `took` those whose clip a person took, and `harm` is what the eye saw
    in the finished file, if it had to look."""
    clips = {
        number: {check.name: check for check in assembly.takes[shot_part(shot.shot_id)].checks}
        for number, shot in enumerate(assembly.video.shots, 1)
    }
    findings = []
    for name, of_clip, asked, good in _OF_EACH_CLIP:
        told = {number: checks.get(of_clip) for number, checks in clips.items()}
        if name in ("moves_by_itself", "clips_are_not_still", "is_filmed"):
            # Nobody takes these for footage: a picture has its author in it, and a graphic says that it is one.
            good = "" if stills else good  # then each of the others is told by itself
            told = {number: check for number, check in told.items() if number not in stills}
            if not told:
                continue
        if name == "is_filmed" and assembly.video.intent.allow_still_fallback:
            # Then only footage that was looked for has to be real, and not what a tool made.
            told = {number: check for number, check in told.items() if check}
            if not told:
                continue
        if name == NOBODY_IS_HARMED and took:
            answered = {number: _finding(name, True, "A person looked at its clip and took it.") for number in took}
            told, good = told | answered, "No harm was seen in it, and what could not be told a person answered."
        failed = [f"Shot {number}: {check.says}" for number, check in told.items() if check and check.status == "fail"]
        unsure = [f"Shot {number}: {check.says}" for number, check in told.items() if check and check.status != "pass"]
        unchecked = [str(number) for number, check in told.items() if not check]
        if name == NOBODY_IS_HARMED and harm is not None and harm.status != "pass":
            (failed if harm.status == "fail" else unsure).append(f"The finished video: {harm.says}")
        if failed:
            findings.append(_finding(name, False, " ".join(failed), "eye"))
        elif unsure or unchecked:
            if unchecked:
                unsure.append(f"It was not checked in shot {', '.join(unchecked)} whether {asked}.")
            findings.append(_finding(name, None, " ".join(unsure), "eye"))
        else:
            evidence = " ".join(f"Shot {number}: {check.says}" for number, check in told.items() if check)
            if name == "is_filmed" and made:
                good = ""  # not every clip is real footage, so each is told by itself
            findings.append(_finding(name, True, good or evidence, "eye"))
    return findings


async def _characters(step: Step, assembly: Assembly, path: Path, folder: Path) -> Check:
    """Whether everyone in the cast looks the same wherever they are seen."""
    if not assembly.video.settings.cast:
        return _finding("same_characters", True, "This video has no cast that has to look the same.")
    unsure = []
    for character in assembly.video.settings.cast:
        same = await _same_everywhere(step, assembly, path, character, folder)
        if same is False:
            return _finding("same_characters", False, f"{character.name} does not look the same in every shot.", "eye")
        if same is None:
            unsure.append(character.name)
    if unsure:
        person = await _confirmed_by(step, assembly)
        if person is not None:
            says = "A person looked at it and confirmed that everyone in the cast is the same in every shot."
            return _finding("same_characters", True, says, person)
        says = f"No tool can tell whether {' and '.join(unsure)} is the same in every shot, so a person has to look."
        return _finding("same_characters", None, says, "eye")
    return _finding("same_characters", True, "Everyone in the cast looks the same wherever they are seen.", "eye")


async def _confirmed_by(step: Step, assembly: Assembly) -> str | None:
    """Who said that the cast is the same everywhere, of a file with these very clips of them."""
    renders = {render.file_sha256: render for render in await step.store.renders(step.production_id)}
    theirs = [shot_part(shot.shot_id) for shot in assembly.video.shots if shot.characters]
    for record in reversed(await step.store.changes(step.production_id)):
        if isinstance(record.change, ConfirmCharacters):
            seen = renders.get(record.change.file_sha256)
            if seen is not None and all(seen.takes.get(part) == assembly.ids[part] for part in theirs):
                return record.changed_by[:120] or "a person"
    return None


async def _same_everywhere(
    step: Step, assembly: Assembly, path: Path, character: Character, folder: Path
) -> bool | None:
    fps = assembly.laid.places.fps
    seen_in = {shot.shot_id for shot in assembly.video.shots if character.character_id in shot.characters}
    moments = [
        (place.start_frame + place.frames / 2) / fps
        for place in assembly.laid.places.shots
        if place.shot_id in seen_in
    ]
    known = [await step.kept_file(sha256) for sha256 in character.pictures[:3]]
    shown = list(await pictures(step.media, path, moments, folder / f"of-{character.character_id}"))
    if not known:
        # Without pictures of their own, they are compared with how they look at first.
        known, shown = shown[:1], shown[1:]
    if not shown:
        return True
    await step.pulse.doing(f"Checking the finished video: comparing how {character.name} looks.")
    same = []
    for picture in shown:
        look = await look_at(step, assembly.video, picture, character.looks, folder, same_as=known)
        if look.seen.same is False:
            return False
        same.append(look.seen.same)
    return True if all(same) else None


# --- What is heard


async def _speech(step: Step, assembly: Assembly, path: Path, folder: Path) -> list[Check]:
    """Whether every line is heard as it was written, and what a person took on themselves. The shots, and with them
    the lines, can have been moved, so the lines are taken in the order in which they are spoken."""
    name = _SPEECH
    lines = {line.line_id: (number, line) for number, line in enumerate(assembly.video.lines, 1)}
    spoken = [lines[place.line_id] for place in assembly.laid.places.lines]
    if not spoken:
        return [_finding(name, True, "Nobody speaks in this video.")]
    if assembly.video.is_story and (listen := nobody_listens(step, assembly.video)) is not None:
        return [_finding(name, None, listen), _finding(LISTEN, None, listen)]
    claims = await step.bench.claims.of(assembly.video)
    answered = answered_for(assembly.video, claims, await step.store.changes(step.production_id))
    told = [note for _, line in spoken for note in answered.get(line.line_id, ())]
    await step.pulse.doing("Checking the finished video: listening to it.")
    try:
        text = await written_down(step, assembly.video, path, folder, "sound")
    except SaysNo as no:
        return [_finding(name, None, f"What is said could not be written down. {no}", "ear"), *_persons_word(told)]
    script = [line.text for _, line in spoken]
    wrong, unsure, is_taken = [], [], False
    by_line = compared(script, text, assembly.video.intent.language)
    for (number, line), heard in zip(spoken, by_line, strict=True):
        says = f"Line {number}: {told_apart(heard)}"
        if heard.fault is not None and await _was_told_before(step, assembly, line, heard, folder):
            told.append(f"{says} A person who had been told so chose this take.")
            is_taken = True
        elif heard.fault is not None:
            wrong.append(says)
        elif not heard.is_sure:
            unsure.append(f"{says} It has a number that could not be compared.")
    if wrong or unsure:
        found = _finding(name, False if wrong else None, " ".join(wrong or unsure), "ear")
    else:
        rest = "Every other line" if is_taken else "Every line"
        found = _finding(name, True, f"{rest} is heard as it is written.{_written_otherwise(by_line)}", "ear")
    return [found, *_persons_word(told)]


def _written_otherwise(lines: Sequence[Heard]) -> str:
    """How many words the ear wrote in another way, though no number, date or "not" is another one, and one of them."""
    words, count = sum(len(line.meant.split()) for line in lines), sum(line.wrong for line in lines)
    if not count:
        return ""
    pair = next(((one, other) for line in lines for one, other in line.slips if one and other), None)
    example = f", such as “{pair[0]}” as “{pair[1]}”" if pair else ""
    says = f"The tool that listened wrote {count} of its {words} words in another way{example}."
    return f" {says} That is usual for names."


def _persons_word(told: Sequence[str]) -> list[Check]:
    return [_finding("a_persons_word", None, says) for says in told]


async def _was_told_before(step: Step, assembly: Assembly, line: Line, heard: Heard, folder: Path) -> bool:
    """Whether a person chose this very take after it had been refused for all that is heard otherwise now. Only its
    words are listened to again: that it was refused is written on it."""
    take = assembly.takes[line_part(line.line_id)]
    if line.chosen != take.take_id or not said_otherwise(take) or take.file_sha256 is None:
        return False
    language = assembly.video.intent.language
    try:
        path = await step.kept_file(take.file_sha256)
        text = await written_down(step, assembly.video, path, folder, f"take-{take.take_id}")
    except (Trouble, Held):
        return False
    (alone,) = compared([line.text], text, language)
    return beyond(heard, alone, language).fault is None


def _captions(assembly: Assembly, drawn: Check | None) -> Check:
    """Whether the captions have the script's words, and were measured in the picture. It is not read what is there."""
    texts = {line.line_id: line.text for line in assembly.video.lines}
    script = " ".join(texts[place.line_id] for place in assembly.laid.places.lines)
    shown = " ".join(cue.text for cue in assembly.captions)
    if "".join(shown.split()) != "".join(script.split()):
        return _finding("captions_match", False, "The captions were not made from the words of the script.")
    if drawn is None:
        return _finding("captions_match", None, "It was not measured whether the captions are in the picture.")
    if drawn.status == "fail":
        return _finding("captions_match", False, drawn.says, drawn.by)
    says = f"The captions were made from the words of the script. {drawn.says}"
    return _finding("captions_match", True, says, drawn.by)


def _music(assembly: Assembly, takes: Sequence[Take]) -> list[Check]:
    if assembly.video.music is None:
        return []
    if MUSIC in assembly.takes:
        return [_finding("music", True, "It has the music that was wished for.")]
    wanted = recipe(assembly.video, MUSIC)
    tried = [take for take in takes if (take.part, take.recipe) == (MUSIC, wanted) and take.reason]
    why = f"The last try ended so: {tried[-1].reason}" if tried else "None could be had when it was made."
    return [_finding("music", None, f"It has no music, though it was wished for. {why}")]


# --- Whose it is


def _rights(assembly: Assembly) -> Check:
    licences = assembly.video.settings.licences
    wrong = [
        f"“{take.source.title[:80]}” {why}."
        for take in assembly.takes.values()
        if take.source is not None and (why := why_not_usable(take.source, licences)) is not None
    ]
    if wrong:
        return _finding("rights_known", False, " ".join(wrong))
    return _finding("rights_known", True, "All that is in it has a licence that is allowed, or was made for it.")
