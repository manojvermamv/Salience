"""Looking at the finished file and listening to it, and what that means for each thing the goal requires.

What could not be checked is never a pass.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from salience.creative.production_plan import build_video_production_plan
from salience.studio.bench import Held, SaysNo, Step, Trouble
from salience.studio.contracts import Character, Check
from salience.studio.ears import written_down
from salience.studio.edit.checks import check_master
from salience.studio.edit.ffmpeg import EditFailed
from salience.studio.edit.measure import pictures
from salience.studio.eyes import Seen, harm_check, look_at, prove
from salience.studio.finish import NOTE, Assembly, assembled, current_render, edit_list
from salience.studio.hearing import compared, difference
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.orders import put_off
from salience.studio.production import MUSIC, ConfirmCharacters, Production, Render, shot_part
from salience.studio.rights import why_not_usable
from salience.studio.swapped import all_answered, as_planned
from salience.studio.voices import told_apart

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
# Required of every video, whatever its goal says.
_ALWAYS = ("plays", "exact_length", "nobody_is_harmed")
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
)


async def inspect(step: Step) -> Render:
    """The current render with a finding for each check, and one for each thing the goal requires."""
    assembly = assembled(await step.video(), await step.takes())
    render = await current_render(step, assembly)
    if render is None:
        raise Held("The video was changed after it was put together, so there is no file of it to look at.")
    path = await step.kept_file(render.file_sha256)
    await step.pulse.doing("Checking the finished video.")
    async with step.scratch() as folder:
        try:
            measured = await check_master(step.media, path, await edit_list(step, assembly, folder))
            actions, seen = await _actions(step, assembly, path, folder)
            found = [
                *measured,
                *actions,
                *_from_the_clips(assembly, harm_check(seen) if seen else None),
                await _characters(step, assembly, path, folder),
                await _speech(step, assembly, path, folder),
                _captions(assembly),
                _rights(assembly),
                *_music(assembly),
                *(as_planned(assembly.video, assembly.takes, step.approval) if step.approval else ()),
                *all_answered(put_off(await step.takes()).values()),
                *(check for check in render.checks if check.name == NOTE),
            ]
        except EditFailed as error:
            raise Trouble(f"The finished video could not be checked. {error}") from None
    return await step.store.render_checked(render.render_id, (*_requirements(assembly.video, found), *found))


def why_not_ready(video: Production, checks: Iterable[Check]) -> str | None:
    """What keeps a video from being called ready, as a sentence, or None. One that was never looked at is not ready."""
    found = {check.name: check for check in checks}
    needed = [_told(found, name) for name in (*_ALWAYS, *_required(video))]
    wrong = dict.fromkeys(check.says for check in needed if check.status != "pass")
    return f"The video is not ready. {' '.join(wrong)}" if wrong else None


def _told(found: Mapping[str, Check], name: str) -> Check:
    return found.get(name) or _finding(name, None, "Not everything in it was checked.")


def _required(video: Production) -> tuple[str, ...]:
    """What the goal requires, by the same rule as for every other video of the base."""
    plan = build_video_production_plan(
        brief_id=video.brief_id,
        brief_version=1,
        target_profile_key="studio",
        target_profile_version=1,
        intent=video.intent,
    )
    return plan.review_requirements


def _requirements(video: Production, found: Sequence[Check]) -> list[Check]:
    by_name = {check.name: check for check in found}
    answers = []
    for name in _required(video):
        parts = [_told(by_name, part) for part in _ANSWERS[name]]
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


async def _actions(step: Step, assembly: Assembly, path: Path, folder: Path) -> tuple[list[Check], list[Seen]]:
    """Whether every required action is seen, and all that was looked at for it. The shots stand in the order of the
    actions, so it is enough that each action is seen in one of its own."""
    actions, fps = assembly.video.intent.required_actions, assembly.laid.places.fps
    places = {place.shot_id: place for place in assembly.laid.places.shots}
    looked_at: list[Seen] = []
    missing: list[str] = []
    unsure: list[str] = []
    for number, action in enumerate(actions):
        await step.pulse.doing(f"Checking the finished video: looking for action {number + 1} of {len(actions)}.")
        shown: list[bool | None] = []
        for shot in assembly.video.shots:
            if shot.action == number and True not in shown:
                place = places[shot.shot_id]
                start, length = place.start_frame / fps, place.frames / fps
                proof = await prove(step, assembly.video, path, start, length, action, folder / shot.shot_id)
                looked_at += proof.seen
                shown.append(proof.shows)
        if True not in shown:
            (unsure if None in shown else missing).append(action)
    if not actions:
        return [], looked_at
    if missing:
        says = f"This is not clearly seen in it: {'; '.join(missing)}."
        return [_finding("actions_in_order", False, says, "eye")], looked_at
    if unsure:
        says = f"The pictures of this could not be judged: {'; '.join(unsure)}."
        return [_finding("actions_in_order", None, says, "eye")], looked_at
    return [_finding("actions_in_order", True, "Every required action is seen in it, in order.", "eye")], looked_at


def _from_the_clips(assembly: Assembly, harm: Check | None) -> list[Check]:
    """What was found in every single clip, as one finding for the video. `harm` is what the finished file shows."""
    clips = {
        number: {check.name: check for check in assembly.takes[shot_part(shot.shot_id)].checks}
        for number, shot in enumerate(assembly.video.shots, 1)
    }
    findings = []
    for name, of_clip, asked, good in _OF_EACH_CLIP:
        told = {number: checks.get(of_clip) for number, checks in clips.items()}
        failed = [f"Shot {number}: {check.says}" for number, check in told.items() if check and check.status == "fail"]
        unchecked = [str(number) for number, check in told.items() if not check or check.status == "not_checked"]
        if name == "nobody_is_harmed" and harm is not None and harm.status == "fail":
            failed.append(harm.says)
        if failed:
            findings.append(_finding(name, False, " ".join(failed), "eye"))
        elif unchecked:
            says = f"It was not checked in shot {', '.join(unchecked)} whether {asked}."
            findings.append(_finding(name, None, says, "eye"))
        else:
            evidence = " ".join(f"Shot {number}: {check.says}" for number, check in told.items() if check)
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


async def _speech(step: Step, assembly: Assembly, path: Path, folder: Path) -> Check:
    """Whether every line is heard as it was written. The shots, and with them the lines, can have been moved, so the
    lines are taken in the order in which they are spoken."""
    name = "speech_is_the_script"
    lines = {line.line_id: (number, line) for number, line in enumerate(assembly.video.lines, 1)}
    spoken = [lines[place.line_id] for place in assembly.laid.places.lines]
    if not spoken:
        return _finding(name, True, "Nobody speaks in this video.")
    await step.pulse.doing("Checking the finished video: listening to it.")
    try:
        text = await written_down(step, assembly.video, path, folder, "sound")
    except SaysNo as no:
        return _finding(name, None, f"What is said could not be written down. {no}", "ear")
    script = [line.text for _, line in spoken]
    wrong, by_a_person = [], []
    for (number, line), heard in zip(spoken, compared(script, text), strict=True):
        if heard.fault is not None and line.chosen is not None:
            by_a_person.append(str(number))
        elif heard.fault is not None:
            wrong.append(f"Line {number}: {told_apart(heard)}")
    if wrong:
        return _finding(name, False, " ".join(wrong), "ear")
    says = f"Every line is heard as it is written. {difference(' '.join(script), text):.0%} of all words are not."
    if by_a_person:
        says = f"Line {' and '.join(by_a_person)} was heard otherwise, but a person chose the take of it."
    return _finding(name, True, says, "ear")


def _captions(assembly: Assembly) -> Check:
    """The captions are made from the script. This makes sure that nothing of it was lost or moved on the way."""
    texts = {line.line_id: line.text for line in assembly.video.lines}
    script = " ".join(texts[place.line_id] for place in assembly.laid.places.lines)
    shown = " ".join(cue.text for cue in assembly.captions)
    if "".join(shown.split()) == "".join(script.split()):
        return _finding("captions_match", True, "The captions are the words of the script.")
    return _finding("captions_match", False, "The captions are not the words of the script.")


def _music(assembly: Assembly) -> list[Check]:
    if assembly.video.music is None:
        return []
    if MUSIC in assembly.takes:
        return [_finding("music", True, "It has the music that was wished for.")]
    return [_finding("music", None, "No music was found that may be used, so the video has none.")]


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
