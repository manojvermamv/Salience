"""The parts of a production, and what decides how each of them turns out."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from typing import Any

from salience.studio.contracts import GraphicWords
from salience.studio.scenes import Scene, why_not
from salience.studio.wanted import Line, MusicPart, Production, Shot

MUSIC = "music"  # the part that is the music; the other parts are `line:<line_id>` and `shot:<shot_id>`


def line_part(line_id: str) -> str:
    return f"line:{line_id}"


def shot_part(shot_id: str) -> str:
    return f"shot:{shot_id}"


def parts(production: Production) -> tuple[str, ...]:
    """Everything that has to be made before the video can be put together."""
    return (
        *(line_part(line.line_id) for line in production.lines),
        *(shot_part(shot.shot_id) for shot in production.shots),
        *((MUSIC,) if production.music is not None else ()),
    )


def _find(production: Production, part: str) -> Line | Shot | MusicPart:
    """The part itself, or KeyError."""
    kind, _, name = part.partition(":")
    found: Iterable[Line | Shot | MusicPart] = ()
    if kind == "line":
        found = (line for line in production.lines if line.line_id == name)
    elif kind == "shot":
        found = (shot for shot in production.shots if shot.shot_id == name)
    elif part == MUSIC and production.music is not None:
        found = (production.music,)
    for one in found:
        return one
    raise KeyError(part)


def recipe(production: Production, part: str) -> str:
    """The hash of everything that decides how a part turns out. KeyError for a part the video does not have.

    A take counts while its recipe is this one. So these are left out, and whoever makes a part must not let them
    decide what is in it: how long a shot is, its place and join, the pace, and the words before and after a line.
    """
    wanted = _find(production, part)
    settings, intent = production.settings, production.intent
    cast = {character.character_id: character for character in settings.cast}
    decides: dict[str, Any]
    if isinstance(wanted, Shot):
        decides = wanted.model_dump(mode="json", include={"wanted", "search", "camera", "note", "redone"}) | {
            "kind": "shot",
            "characters": [cast[name].model_dump(mode="json", exclude={"voices"}) for name in wanted.characters],
            "aspect": settings.aspect,
            "look": settings.look,
            "style": intent.visual_style,
        }
        scene = scene_of(production, wanted)
        if wanted.is_graphic or scene is not None:  # only then, so that takes from before there were graphics still count
            words = words_over(production, wanted.shot_id)
            decides["words"] = words.model_dump(mode="json") if words else None
        if scene is not None:
            decides["scene"] = scene.model_dump(mode="json")
        if said := said_in_picture(production, wanted.shot_id):
            decides["speech"] = [intent.language, *([line.speaker, line.text] for line in said)]
    elif isinstance(wanted, Line):
        speaker = cast.get(wanted.speaker)
        decides = {
            "kind": "line",
            "text": wanted.text,
            "speaker": wanted.speaker,
            "voices": settings.voices if speaker is None else speaker.voices,
            "manner": settings.voice_manner,
            "language": intent.language,
        }
    else:
        decides = {"kind": "music", "music": settings.music, "mood": wanted.mood, "search": wanted.search}
    return hashlib.sha256(json.dumps(decides, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def said_in_picture(production: Production, shot_id: str) -> tuple[Line, ...]:
    """The lines that somebody is seen saying in a shot."""
    return tuple(line for line in production.lines if line.shot_id == shot_id and line.in_picture)


def words_over(production: Production, shot_id: str) -> GraphicWords | None:
    """The line that is heard over a shot, as a graphic shows it: whole, with who says it apart. Before the first line it
    is that one. None where nothing is said: the topic is in nobody's checked words, so no graphic shows it."""
    line: Line | None = None
    is_past = False
    for shot in production.shots:
        line = next((one for one in production.lines if one.shot_id == shot.shot_id), line)
        is_past = is_past or shot.shot_id == shot_id
        if is_past and line is not None:
            return words_of(line.text)
    return GraphicWords(text=production.headline) if production.headline else None


def scene_of(production: Production, shot: Shot) -> Scene | None:
    """The scene that a shot shows now. One that was chosen counts only while the words over the shot allow it, since
    they can be changed by more than a person. Then the shot is made as if none had been chosen."""
    return shot.scene if shot.scene is not None and why_no_scene(production, shot, shot.scene) is None else None


def why_no_scene(production: Production, shot: Shot, scene: Scene) -> str | None:
    """What stands against this scene for this shot, as a sentence, or None when it can be shown."""
    if not production.intent.allow_still_fallback:
        return "This video may only have footage, so no scene can stand in it."
    if not re.fullmatch(r"en(?:[-_].*)?", production.intent.language, re.IGNORECASE):
        return "Only English words can be checked for a scene, and this video speaks another language."
    named = production.settings.tools.get("shot")
    if named is not None and not any(tool_id.endswith("-scene") for tool_id in named):
        return "This video's goal names the tools for its shots, and none of them draws scenes."
    words = words_over(production, shot.shot_id)
    return "Nothing is said over this shot that a scene could show." if words is None else why_not(scene, words.text)


def words_of(line: str) -> GraphicWords:
    said, source = line, ""
    for pattern in _FRONTS:
        if (found := pattern.match(said)) is not None:
            source, said = found["source"].strip(), found["rest"].strip()
            break
    return GraphicWords(text=said[:1].upper() + said[1:], source=source[:200])


# "According to CIO in May 2026: ..." and "CIO reported this in May 2026. ...", as code writes them in every language of a
# video. Any other colon belongs to what is said.
_BY = r"(?:according to|laut|selon|d['’]après|según|secondo|segundo)"
_FRONTS = (
    re.compile(rf"(?P<source>(?i:{_BY}) [^:]{{2,110}}?): (?P<rest>.+)", re.DOTALL),
    re.compile(rf"(?P<source>(?i:{_BY}) [^,:]{{2,80}}), (?P<rest>.+)", re.DOTALL),
    re.compile(r"(?P<source>.{3,100}? reported this[^.]{0,40})\. (?P<rest>.+)", re.DOTALL),
    re.compile(r"(?P<source>As reported in [^:]{3,40}): (?P<rest>.+)", re.DOTALL),
)
