"""A story: a video from the owner's own script, with people who are seen speaking.

It is written as people write a scene: see `EXAMPLE`.

Before the first ">" a name says how somebody looks; after it, what they say. It tells no checked facts, so nothing is
researched for it, and whoever looks at the finished video is told that its people were made by an AI.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Annotated, Any, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from salience.intelligence.video_intent import VideoIntent
from salience.studio.contracts import Aspect, Camera, Character, Name, Sha256
from salience.studio.edit.editlist import Join
from salience.studio.production import NARRATOR, SHORTEST_SHOT_SECONDS, Line, MusicPart, Shot, VideoSettings
from salience.told import Refused

EXAMPLE = """\
# Gossip on the way to work
language: hi
look: Photorealistic, warm morning light, shot on a 50mm lens

Priya: an Indian woman of 28 with a long black plait and a magenta kurta
Katya: a Russian woman of 29 with long blonde hair

> wide, follow: Priya and Katya walk down a busy market street
Priya: अरे कात्या, सुना तूने?

> close, 5s: Katya turns to her, surprised
Katya: क्या?
Narrator: And so it began.
"""
LONGEST_SCRIPT = 20_000
LONGEST_SECONDS = 180
_WORDS_A_SECOND, _ROOM = 2.0, 1.6  # people in a scene speak slower than a narrator, and nobody may be cut off
_SILENT_SECONDS = 3.0  # of a shot in which nobody speaks
_FRAMINGS = ("wide", "medium", "close")
_MOVES = ("still", "pan", "tilt", "push in", "pull out", "follow", "orbit", "handheld")
_JOINS = tuple(one for one in get_args(Join) if one != "cut")  # how a shot comes in; without a word it is a cut
_KEYS = ("language", "shape", "look", "music")
_NAMED = re.compile(r"(?P<name>[^:()>#]{1,60}?)\s*(?:\((?P<beside>[^()]{1,120})\))?\s*:\s*(?P<rest>.+)")
_SECONDS = re.compile(r"(\d{1,2}(?:\.\d)?)\s*s")
_HEARD_ONLY = "heard only"

Words = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class StoryPerson(_Model):
    character_id: Name
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    looks: Words
    picture: str = Field(default="", max_length=120)  # the name of a file, as the script says it
    voice: str = Field(default="", max_length=120)  # the name of a voice, as the tool that speaks calls it
    pictures: tuple[Sha256, ...] = Field(default=(), max_length=9)  # and what is kept of it


class StoryLine(_Model):
    speaker: Name  # or the narrator, who is never seen
    text: Words
    in_picture: bool = True


class StoryShot(_Model):
    wanted: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    camera: Camera = Camera()
    join: Join = "cut"
    seconds: float | None = Field(default=None, ge=SHORTEST_SHOT_SECONDS, le=60)
    lines: tuple[StoryLine, ...] = Field(default=(), max_length=12)


class Story(_Model):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    language: str = Field(pattern=r"^[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8}){0,5}$")
    shape: Aspect = "9:16"
    look: str = Field(default="", max_length=400)
    music: bool = False  # a scene has sounds of its own
    cast: tuple[StoryPerson, ...] = Field(default=(), max_length=9)
    shots: tuple[StoryShot, ...] = Field(min_length=1, max_length=40)

    @property
    def seconds(self) -> int:
        """What it may last at most. It ends soon after its last word."""
        needed = sum(max(shot.seconds or 0, _lasts(shot)) for shot in self.shots)
        return max(4, math.ceil(needed * _ROOM))

    @property
    def speaks(self) -> bool:
        return any(line.in_picture for shot in self.shots for line in shot.lines)

    def with_pictures(self, kept: Mapping[str, str]) -> Story:
        """The same with the pictures of its people, by the names of their files."""
        cast = tuple(
            one.model_copy(update={"pictures": (kept[one.picture],)}) if one.picture in kept else one for one in self.cast
        )
        return self.model_copy(update={"cast": cast})


def _lasts(shot: StoryShot) -> float:
    words = sum(max(2, len(line.text.split())) for line in shot.lines)
    return words / _WORDS_A_SECOND + 0.5 * len(shot.lines) if shot.lines else _SILENT_SECONDS


# --- Reading a script


def read_story(script: str) -> Story:
    """Raises Refused with the number of the line that cannot be read."""
    if len(script) > LONGEST_SCRIPT:
        raise Refused(f"A script can have {LONGEST_SCRIPT:,} letters at most.")
    given: dict[str, Any] = {}
    cast: dict[str, StoryPerson] = {}
    shots: list[dict[str, Any]] = []
    for number, line in enumerate((one.strip() for one in script.splitlines()), 1):
        if not line or line.startswith("//"):
            continue
        try:
            if line.startswith("#"):
                given.setdefault("title", line.lstrip("# "))
            elif line.startswith(">"):
                shots.append(_shot(line[1:].strip()))
            elif (found := _NAMED.fullmatch(line)) is None:
                raise Refused("it has no name with a colon after it")
            elif shots:
                shots[-1]["lines"].append(_line(found, cast))
            elif found["name"].casefold() in _KEYS:
                _setting(found["name"].casefold(), found["rest"], given)
            else:
                person = _person(found, len(cast) + 1)
                cast[person.name.casefold()] = person
        except ValueError as wrong:
            raise Refused(f"Line {number} of the script cannot be read: {_in_words(wrong)}.") from None
    if "title" not in given:
        raise Refused("The script has no title. Begin it with a line such as “# A walk in the rain”.")
    if "language" not in given:
        raise Refused("The script does not say its language. Add a line such as “language: hi”.")
    if not shots:
        raise Refused("The script shows nothing. Begin what is seen with “>”, such as “> wide: two friends walk by”.")
    story = Story(**given, cast=tuple(cast.values()), shots=tuple(StoryShot(**one) for one in shots))
    if story.seconds > LONGEST_SECONDS * _ROOM:
        raise Refused(f"The story would last more than {LONGEST_SECONDS} seconds. Make it shorter, or make two of it.")
    return story


def _setting(name: str, value: str, given: dict[str, Any]) -> None:
    value = value.strip()
    if name == "shape" and value not in get_args(Aspect):
        raise Refused(f"a shape is one of {', '.join(get_args(Aspect))}")
    given[name] = value.casefold() in ("yes", "quiet", "on") if name == "music" else value


def _person(found: re.Match[str], number: int) -> StoryPerson:
    name = found["name"].strip()
    if name.casefold() == NARRATOR:
        raise Refused("the narrator is never seen, so nobody has to say how they look")
    plain = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    beside = [one.strip() for one in (found["beside"] or "").split(",") if one.strip()]
    voice = next((one[len("voice ") :].strip() for one in beside if one.casefold().startswith("voice ")), "")
    picture = next((one for one in beside if not one.casefold().startswith("voice ")), "")
    return StoryPerson(character_id=plain or f"person-{number}", name=name, looks=found["rest"], picture=picture, voice=voice)


def _shot(says: str) -> dict[str, Any]:
    """`wide, follow, slide, 5s: what is seen`, where all before the colon can be left out."""
    before, colon, after = says.partition(":")
    words = [one.strip().casefold() for one in before.split(",")]
    known = [one in _FRAMINGS or one in _MOVES or one in _JOINS or _SECONDS.fullmatch(one) is not None for one in words]
    if not colon or not all(known):
        return {"wanted": says, "lines": []}
    camera = {
        "framing": next((one for one in words if one in _FRAMINGS), None),
        "move": next((one.replace(" ", "_") for one in words if one in _MOVES), None),
    }
    seconds = next((float(length[1]) for one in words if (length := _SECONDS.fullmatch(one))), None)
    join = next((one for one in words if one in _JOINS), "cut")
    return {"wanted": after.strip(), "camera": Camera.model_validate(camera), "join": join, "seconds": seconds, "lines": []}


def _line(found: re.Match[str], cast: Mapping[str, StoryPerson]) -> StoryLine:
    name, beside = found["name"].strip(), (found["beside"] or "").strip().casefold()
    if name.casefold() == NARRATOR:
        return StoryLine(speaker=NARRATOR, text=found["rest"], in_picture=False)
    if name.casefold() not in cast:
        raise Refused(f"nobody in the cast is called {name}. Say before the first “>” how they look")
    return StoryLine(speaker=cast[name.casefold()].character_id, text=found["rest"], in_picture=beside != _HEARD_ONLY)


def _in_words(wrong: ValueError) -> str:
    errors = getattr(wrong, "errors", None)
    said = str(errors()[0]["msg"]) if callable(errors) else str(wrong)
    return said.rstrip(".")


# --- As a video


def intent_of(story: Story) -> VideoIntent:
    return VideoIntent(
        objective=story.title,
        visual_style="cinematic",
        audience="everybody",
        language=story.language,
        region="US",
        duration_seconds=story.seconds,
        required_actions=(),
        # A story may be drawn, and somebody who only talks hardly moves. That it comes from an artist its tools say.
        requires_subject_motion=False,
        allow_still_fallback=True,
    )


def settings_of(story: Story, artist: str, item_limit_micros: int, *, speaks: str | None = None) -> VideoSettings:
    """Only an artist can show people who were invented, so nothing else steps in for it. `speaks` is the tool whose
    voices the script names."""
    if any(one.voice for one in story.cast) and speaks is None:
        raise Refused("The script names a voice, and there is no tool here that speaks.")
    cast = tuple(
        Character(
            character_id=one.character_id, name=one.name, looks=one.looks, pictures=one.pictures,
            voices={speaks: one.voice} if one.voice and speaks else {},
        )
        for one in story.cast
    )  # fmt: skip
    return VideoSettings(
        aspect=story.shape,
        look=story.look,
        cast=cast,
        music="quiet" if story.music else "none",
        tools={"shot": (artist,)},
        item_limit_micros=item_limit_micros,
    )


def parts_of(story: Story) -> dict[str, Any]:
    """The lines and shots of its video. Whoever speaks or is named in a shot is in it."""
    shots, lines = list[Shot](), list[Line]()
    for number, one in enumerate(story.shots, 1):
        speaking = {line.speaker for line in one.lines if line.in_picture}
        named = {who.character_id for who in story.cast if re.search(rf"(?<!\w){re.escape(who.name)}(?!\w)", one.wanted, re.IGNORECASE)}
        seen = tuple(who.character_id for who in story.cast if who.character_id in speaking | named)
        shot_id = f"shot-{number}"
        shots.append(
            Shot(
                shot_id=shot_id, wanted=one.wanted, camera=one.camera, characters=seen, join=one.join,
                seconds=max(one.seconds or 0, _lasts(one)),
            )  # fmt: skip
        )
        for line in one.lines:
            lines.append(
                Line(line_id=f"line-{len(lines) + 1}", shot_id=shot_id, text=line.text, speaker=line.speaker, in_picture=line.in_picture)
            )
    music = MusicPart() if story.music else None
    return {"headline": "", "shots": tuple(shots), "lines": tuple(lines), "music": music, "is_story": True}
