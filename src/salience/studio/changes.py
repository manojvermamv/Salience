"""What a person can change in a production, and what it is after that."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints

from salience.studio.contracts import Aspect, Camera, Name, Sha256
from salience.studio.edit.editlist import Join
from salience.studio.parts import _find, scene_of, shot_part, why_no_scene
from salience.studio.scenes import Scene
from salience.studio.tried import (
    SAYS_THE_WORDS,
    Take,
    current_take,
    harm_was_seen,
    is_only_doubtful,
    is_right_still,
    says_other_words,
    show_the_same,
    was_turned_down,
)
from salience.studio.wanted import (
    NARRATOR,
    SHORTEST_SHOT_SECONDS,
    Captions,
    Line,
    Manner,
    Micros,
    MusicKind,
    MusicPart,
    Note,
    Pace,
    Production,
    Search,
    Shot,
    Sound,
    Spoken,
    Titles,
    Voice,
    Wanted,
    _Model,
    _problem,
)


class SetLine(_Model):
    kind: Literal["set_line"] = "set_line"
    line_id: str
    text: Spoken | None = None
    claim_ids: tuple[str, ...] | None = None
    speaker: Name | None = None


class SetShot(_Model):
    """New `wanted` words drop the old search words and the old note, unless new ones come with them."""

    kind: Literal["set_shot"] = "set_shot"
    shot_id: str
    wanted: Wanted | None = None
    search: Search | None = None
    camera: Camera | None = None
    characters: Annotated[tuple[Name, ...], Field(max_length=9)] | None = None
    seconds: float | None = Field(default=None, gt=0, le=600)
    join: Join | None = None
    note: Note | None = None


class SetScene(_Model):
    """Have a scene drawn for a shot, one of `salience.studio.scenes`. None has it made as if there had been none. All
    that is seen in it has to stand in the words over the shot. When these change so that it no longer does, or somebody says
    what else the shot has to show, the scene is let go. Having the shot made again keeps it."""

    kind: Literal["set_scene"] = "set_scene"
    shot_id: str
    scene: Scene | None = None


class RedoShot(_Model):
    kind: Literal["redo_shot"] = "redo_shot"
    shot_id: str
    note: Note = ""


class ChooseTake(_Model):
    kind: Literal["choose_take"] = "choose_take"
    take_id: str


class LockShot(_Model):
    """Keep the take that counts now, or let go of it. After letting go it still counts until the shot is changed."""

    kind: Literal["lock_shot"] = "lock_shot"
    shot_id: str
    locked: bool = True


class MoveShot(_Model):
    kind: Literal["move_shot"] = "move_shot"
    shot_id: str
    to: int  # its new place, from 1


class SetLook(_Model):
    kind: Literal["set_look"] = "set_look"
    look: Note | None = None
    aspect: Aspect | None = None
    pace: Pace | None = None
    captions: Captions | None = None
    titles: Titles | None = None
    sound: Sound | None = None


class SetVoice(_Model):
    """The narrator's voice, and the manner every line is spoken in.

    Every voice counts, whichever tool it belongs to, since it is not known here which tool will speak. So a voice for
    one more tool also has all of the narrator's lines spoken, and maybe paid for, again.
    """

    kind: Literal["set_voice"] = "set_voice"
    voices: dict[Name, Voice] | None = None
    manner: Manner | None = None


class SetCharacter(_Model):
    kind: Literal["set_character"] = "set_character"
    character_id: str
    looks: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)] | None = None
    pictures: Annotated[tuple[Sha256, ...], Field(max_length=9)] | None = None
    voices: dict[Name, Voice] | None = None


class SetMusic(_Model):
    kind: Literal["set_music"] = "set_music"
    music: MusicKind | None = None
    mood: Manner | None = None
    search: Search | None = None


class SettleUnknown(_Model):
    """What became of a paid request whose outcome was unknown: what it cost, or None when it did not run."""

    kind: Literal["settle_unknown"] = "settle_unknown"
    take_id: str
    charged_micros: Micros | None


class ConfirmCharacters(_Model):
    """A person looked at a finished file, and everyone in the cast is the same in each of their shots. It counts for
    the clips in that file, and only where no tool can tell."""

    kind: Literal["confirm_characters"] = "confirm_characters"
    file_sha256: Sha256


class AcceptVideo(_Model):
    """A person looked at a finished file and takes it as it is, though the eye did not find all that was wished for in
    it. It counts for this very file, and only where a person decides."""

    kind: Literal["accept_video"] = "accept_video"
    file_sha256: Sha256
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class ConfirmWords(_Model):
    """A person answers for the words of a line, whatever the check of it says against them. It counts for this text and
    no other, for what they were told in `objection`, and only where a person decides. When more is wrong with it later,
    they are asked again."""

    kind: Literal["confirm_words"] = "confirm_words"
    line_id: str
    text: Spoken
    objection: str = Field(default="", max_length=20_000)  # all they were told against it


Change = Annotated[
    SetLine
    | SetShot
    | SetScene
    | RedoShot
    | ChooseTake
    | LockShot
    | MoveShot
    | SetLook
    | SetVoice
    | SetCharacter
    | SetMusic
    | SettleUnknown
    | ConfirmCharacters
    | ConfirmWords
    | AcceptVideo,
    Field(discriminator="kind"),
]


class ChangeRecord(_Model):
    """One change as it was recorded. `revision` is the one it made."""

    contract_version: Literal["ChangeRecord@v1"] = "ChangeRecord@v1"
    production_id: str
    revision: int
    change: Change
    changed_by: str
    changed_at: datetime


class ChangeRefused(ValueError):
    """The change makes no sense for this video. `str()` is a sentence for a person."""


def apply(production: Production, change: Change, takes: Sequence[Take] = ()) -> Production:
    """The production with the change made. The store numbers the revisions, so the revision stays as it was.

    No take is touched: what is out of date follows from the recipes. A newer wish for one part ends an older choice of
    its take, so that the wish has an effect; a change of the whole video's look does not. `takes` are the production's
    takes, without which nothing can be chosen, locked or settled.
    """
    after = _without_wrong_scenes(_changed(production, change, takes))
    problem = _problem(after)
    if problem is not None:
        raise ChangeRefused(problem)
    return after


def _changed(production: Production, change: Change, takes: Sequence[Take]) -> Production:
    if production.text is not None and not isinstance(change, SetLine | ConfirmWords):
        raise ChangeRefused("This is a text, so only its lines can be changed.")
    match change:
        case SetLine():
            line = _line(production, change.line_id)
            new = _differing(line, _given(change, "text", "claim_ids", "speaker"))
            if {"text", "speaker"} & new.keys():
                new["chosen"] = None
            return _with_line(production, line.model_copy(update=new))
        case SetShot():
            return _with_shot(production, _reshaped(production, _shot(production, change.shot_id), change))
        case SetScene():
            shot = _unlocked(production, _shot(production, change.shot_id))
            why = None if change.scene is None else why_no_scene(production, shot, change.scene)
            if why is not None:
                raise ChangeRefused(why)
            if change.scene == shot.scene:
                return production
            return _with_shot(production, shot.model_copy(update={"scene": change.scene, "chosen": None}))
        case RedoShot():
            shot = _unlocked(production, _shot(production, change.shot_id))
            new = {"note": change.note, "redone": shot.redone + 1, "chosen": None}
            return _with_shot(production, shot.model_copy(update=new))
        case ChooseTake():
            return _with_choice(production, _take(takes, change.take_id), takes)
        case LockShot():
            shot = _shot(production, change.shot_id)
            if not change.locked:
                return _with_shot(production, shot.model_copy(update={"locked": False}))
            kept = current_take(production, shot_part(shot.shot_id), takes)
            if kept is None:
                number = production.shots.index(shot) + 1
                raise ChangeRefused(f"Shot {number} has no finished take yet, so there is nothing to lock.")
            return _with_shot(production, shot.model_copy(update={"locked": True, "chosen": kept.take_id}))
        case MoveShot():
            return _moved(production, _shot(production, change.shot_id), change.to)
        case SetLook():
            return _with_settings(production, _given(change, "look", "aspect", "pace", "captions", "titles", "sound"))
        case SetVoice():
            new = _given(change, "voices", "manner")
            if "manner" in new:
                new["voice_manner"] = new.pop("manner")
            new = _differing(production.settings, new)
            after = _with_settings(production, new)
            # One speaker has one voice through a video, so no line may stay behind in the old one.
            if "voice_manner" in new:
                return _unchoose_lines(after, None)
            return _unchoose_lines(after, NARRATOR) if new else after
        case SetCharacter():
            return _recast(production, change)
        case SetMusic():
            return _retuned(production, change)
        case SettleUnknown():
            if _take(takes, change.take_id).state != "unknown":
                raise ChangeRefused("What became of that take is already known.")
            return production
        case ConfirmCharacters():
            if not production.settings.cast:
                raise ChangeRefused("This video has no cast, so there is nobody to confirm.")
            return production
        case AcceptVideo():
            return production  # whether that file can be taken is known where its findings are
        case ConfirmWords():
            if _line(production, change.line_id).text != change.text:
                raise ChangeRefused("These are not the words that the line has now. Look at it again, then confirm it.")
            return production


def _without_wrong_scenes(production: Production) -> Production:
    """The video without the scenes that no longer say what is said, so that nobody is shown a choice that counts for
    nothing."""
    for shot in production.shots:
        if shot.scene is not None and scene_of(production, shot) is None:
            production = _with_shot(production, shot.model_copy(update={"scene": None}))
    return production


def _given(change: BaseModel, *names: str) -> dict[str, Any]:
    """What a change says, by name. A change that says nothing is refused."""
    given = {name: getattr(change, name) for name in names if getattr(change, name) is not None}
    if not given:
        raise ChangeRefused("This change does not say what to change.")
    return given


def _differing(now: BaseModel, given: dict[str, Any]) -> dict[str, Any]:
    """What is new in a change. Someone may send back all that they were shown, and only the rest is a new wish."""
    return {name: value for name, value in given.items() if getattr(now, name) != value}


def _line(production: Production, line_id: str) -> Line:
    for line in production.lines:
        if line.line_id == line_id:
            return line
    raise ChangeRefused(f"There is no such line in this {production.called}.")


def _shot(production: Production, shot_id: str) -> Shot:
    for shot in production.shots:
        if shot.shot_id == shot_id:
            return shot
    raise ChangeRefused("There is no such shot in this video.")


def _take(takes: Sequence[Take], take_id: str) -> Take:
    for take in takes:
        if take.take_id == take_id:
            return take
    raise ChangeRefused("There is no such take of this video.")


def _unlocked(production: Production, shot: Shot) -> Shot:
    if shot.locked:
        number = production.shots.index(shot) + 1
        raise ChangeRefused(f"Shot {number} is locked. Unlock it before you change it.")
    return shot


def _with_line(production: Production, new: Line) -> Production:
    lines = tuple(new if line.line_id == new.line_id else line for line in production.lines)
    return production.model_copy(update={"lines": lines})


def _with_shot(production: Production, new: Shot) -> Production:
    shots = tuple(new if shot.shot_id == new.shot_id else shot for shot in production.shots)
    return production.model_copy(update={"shots": shots})


def _with_settings(production: Production, new: dict[str, Any]) -> Production:
    return production.model_copy(update={"settings": production.settings.model_copy(update=new)})


def _reshaped(production: Production, shot: Shot, change: SetShot) -> Shot:
    new = _differing(shot, _given(change, "wanted", "search", "camera", "characters", "seconds", "join", "note"))
    if new.keys() - {"seconds", "join"}:
        _unlocked(production, shot)
        new["chosen"] = None
    if "wanted" in new:
        # Both were about what was wanted before.
        new = {"search": change.search or (), "note": change.note or ""} | new
    if new.keys() & {"wanted", "search"}:
        new |= {"is_graphic": False, "scene": None}  # whoever says what is to be seen wants to see that
    if change.seconds is not None:
        if change.seconds < SHORTEST_SHOT_SECONDS:
            raise ChangeRefused(f"A shot lasts at least {SHORTEST_SHOT_SECONDS} seconds.")
        longest = production.intent.duration_seconds
        if change.seconds > longest:
            raise ChangeRefused(f"The video lasts {longest} seconds, so one shot cannot last {change.seconds:g}.")
    return shot.model_copy(update=new)


def _with_choice(production: Production, take: Take, takes: Sequence[Take]) -> Production:
    if harm_was_seen(take, takes):
        raise ChangeRefused("Harm was seen in that clip, so it cannot be chosen.")
    failed = {check.name for check in take.checks if check.status == "fail"}
    # A transcriber can mishear a good line, and a person who listened to it knows better.
    was_misheard = take.state == "refused" and failed == {SAYS_THE_WORDS}
    a_person_may = was_misheard or is_only_doubtful(take)
    if is_only_doubtful(take) and was_turned_down(take, takes):
        raise ChangeRefused("An eye that looked at that clip again turned it down, so it cannot be chosen.")
    if take.state == "refused" and not a_person_may:
        raise ChangeRefused("That take did not pass its checks, so it cannot be chosen.")
    if take.state != "ready" and not a_person_may:
        raise ChangeRefused("That take has no finished file, so it cannot be chosen.")
    try:
        part = _find(production, take.part)
    except KeyError:
        raise ChangeRefused("That take is for something that is no longer part of the video.") from None
    if isinstance(part, Shot):
        if not is_right_still(production, take):
            raise ChangeRefused("That take has other words or another shape than the video now, so it cannot be chosen.")
        _refuse_what_is_shown(production, take, takes)
        # What is chosen is what is seen, so a scene stays only when the take was ordered with it.
        new = {"chosen": take.take_id, "scene": take.order.scene if take.order.ability == "shot" else None}
        return _with_shot(production, _unlocked(production, part).model_copy(update=new))
    if isinstance(part, Line):
        if says_other_words(part, take):
            raise ChangeRefused("That take says other words than the line does now, so it cannot be chosen.")
        return _with_line(production, part.model_copy(update={"chosen": take.take_id}))
    return production.model_copy(update={"music": part.model_copy(update={"chosen": take.take_id})})


def _refuse_what_is_shown(production: Production, take: Take, takes: Sequence[Take]) -> None:
    """Raise ChangeRefused when another shot shows the same seconds. One that would give way to this take, since nobody
    chose it and it came later, does not count."""
    for number, shot in enumerate(production.shots, 1):
        other = current_take(production, shot_part(shot.shot_id), takes)
        if other is None or other.part == take.part or not show_the_same(other, take):
            continue
        came_first = (other.made_at, other.take_id) < (take.made_at, take.take_id)
        if shot.chosen is not None or came_first or take.state != "ready":
            raise ChangeRefused(
                f"Shot {number} already shows the same seconds of that film, so it cannot be chosen. "
                f"Have shot {number} made again first, or this one."
            )


def _moved(production: Production, shot: Shot, to: int) -> Production:
    shots = list(production.shots)
    if not 1 <= to <= len(shots):
        raise ChangeRefused(
            f"This video has {len(shots)} shots, so a shot can only move to a place from 1 to {len(shots)}."
        )
    number = shots.index(shot) + 1
    shots.remove(shot)
    shots.insert(to - 1, shot)
    after = production.model_copy(update={"shots": tuple(shots)})
    if _problem(after) is not None:
        when = "early" if to < number else "late"
        raise ChangeRefused(f"The goal's actions must be seen in order, and shot {number} would show one too {when}.")
    return after


def _recast(production: Production, change: SetCharacter) -> Production:
    cast = {character.character_id: character for character in production.settings.cast}
    if change.character_id not in cast:
        raise ChangeRefused("There is no such character in this video.")
    character = cast[change.character_id]
    new = _differing(character, _given(change, "looks", "pictures", "voices"))
    cast[change.character_id] = character.model_copy(update=new)
    after = _with_settings(production, {"cast": tuple(cast.values())})
    return _unchoose_lines(after, change.character_id) if "voices" in new else after


def _retuned(production: Production, change: SetMusic) -> Production:
    new = _given(change, "music", "mood", "search")
    kind = new.pop("music", production.settings.music)
    if kind == "none":
        if new:
            raise ChangeRefused(
                "A video without music has no mood or search words for it."
                if change.music == "none"
                else "This video has no music. Say first whether it should be quiet or lively."
            )
        return _with_settings(production, {"music": kind}).model_copy(update={"music": None})
    # Another kind of music starts afresh: the old mood, search words and choice were for the old kind.
    before = production.music if kind == production.settings.music and production.music else MusicPart()
    new = _differing(before, new)
    music = before.model_copy(update=new | {"chosen": None}) if new else before
    return _with_settings(production, {"music": kind}).model_copy(update={"music": music})


def _unchoose_lines(production: Production, speaker: str | None) -> Production:
    """Let go of the chosen takes of one speaker's lines, or of everyone's."""
    lines = tuple(
        line.model_copy(update={"chosen": None}) if speaker in (None, line.speaker) else line
        for line in production.lines
    )
    return production.model_copy(update={"lines": lines})
