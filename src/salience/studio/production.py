"""The video as data: what is seen and said, by whom, what was tried for it, and what a person changed.

A production says what is wanted. Every attempt at one of its parts (a line, a shot, the music) is a take, and is kept.
Two things are always worked out and never stored, so they cannot be wrong: which takes still count (`recipe` and
`current_take`), and where in time everything is (`timeline`).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from itertools import accumulate, groupby
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from salience.intelligence.video_intent import VideoIntent
from salience.shared.wording import of_a_text
from salience.studio.contracts import (
    Ability,
    Aspect,
    Camera,
    Character,
    Check,
    GraphicWords,
    Licence,
    Name,
    Option,
    Order,
    Sentence,
    Sha256,
    Source,
    WordTime,
)
from salience.studio.edit.captions import is_unspaced
from salience.studio.edit.editlist import Join, frame_for
from salience.studio.names import NAMED, name_in
from salience.studio.safe import is_upright
from salience.studio.scenes import Scene, why_not

Pace = Literal["calm", "steady", "brisk"]
Captions = Literal["lines", "words", "pop"]
Titles = Literal["still", "moving"]
Sound = Literal["plain", "full"]
Opening = Literal["question", "fact", "scene"]
MusicKind = Literal["none", "quiet", "lively"]
TakeState = Literal["starting", "working", "ready", "refused", "failed", "cancelled", "unknown"]

Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Search = Annotated[tuple[Phrase, ...], Field(max_length=6)]
Wanted = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
IN_DOUBT = "scenes_in_doubt"  # the finding that scenes of a film were left out for a doubt about harm
NOBODY_IS_HARMED = "nobody_is_harmed"  # the check of whether a clip has anything that must not be shown
HARM_IN_DOUBT = "It cannot be ruled out that someone is hurt in it, or that it shows something shocking."
FROM_HERE = "kept-"  # how the job number of a take begins that no tool was asked for, as its film was here already
IS_SPOKEN = "is_spoken_in_it"  # the check of whether the people in a clip are heard saying their lines
SAYS_THE_WORDS = "says_the_words"  # the check of whether a line's take is heard as it was written
Spoken = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=400)]
Manner = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Voice = Annotated[str, StringConstraints(min_length=1, max_length=200)]  # a tool's own id for it
Micros = Annotated[int, Field(ge=0)]

SHORTEST_SHOT_SECONDS = 1.5
SHORTEST_POST, LONGEST_POST = 100, 5000  # characters; a shorter one could tell no fact with who says it
MOST_POSTS = 10  # of a text that is written here
FEWEST_SLIDES, MOST_SLIDES = 3, 10  # a cover, a fact and the sources; and what every network with slides takes, or more
NARRATOR = "narrator"  # who speaks a line that nobody in the cast speaks
MUSIC = "music"  # the part that is the music; the other parts are `line:<line_id>` and `shot:<shot_id>`

_UNFINISHED: frozenset[TakeState] = frozenset({"starting", "working", "unknown"})
# How long nothing is said after a line. This is what the pace decides, so changing it makes nothing out of date.
_PAUSE_MS: dict[Pace, int] = {"calm": 500, "steady": 300, "brisk": 150}
_END_MS = 1200  # that the last picture stays after the last word
_WORDS_A_SECOND = 2.4
_WIDE_LETTERS_A_SECOND = 5  # Chinese, Japanese and Korean, which are not counted in words
_FASTEST_SPEECH_PERCENT = 200


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- What is wanted


class VideoSettings(_Model):
    """How a goal wants its video. Everything has a default."""

    aspect: Aspect = "9:16"
    look: Note = ""
    pace: Pace = "steady"
    opening: Opening | None = None  # with a question, with a fact, or straight into the scene; None leaves it open
    voices: dict[Name, Voice] = {}  # the narrator's voice, by the id of the tool it belongs to
    voice_manner: Manner = ""  # how every line is spoken
    cast: tuple[Character, ...] = ()
    music: MusicKind = "quiet"
    # Lines look the same all their time. In words the one that is spoken now is lit. Pop is that with a few large words
    # at a time, and is what a new upright video has when nobody says: see `usual_captions`.
    captions: Captions = "words"
    titles: Titles = "moving"  # whether the headline comes and goes with a movement
    # Plain is the speech as it was spoken, and music. Full makes voices clearer, lays a quiet room under the whole video
    # and lets what moves in the picture be softly heard.
    sound: Sound = "full"
    tools: dict[Ability, tuple[str, ...]] = {}  # an ability that is left out allows every free tool and no paid one
    # Where `tools` leaves an ability out: the one that is asked before the free ones, though it costs money.
    first: dict[Ability, Name] = {}
    item_limit_micros: Micros = 0
    licences: tuple[Licence, ...] = ("public-domain", "cc0", "cc-by", "nasa-media")

    @model_validator(mode="after")
    def usual_captions(self) -> VideoSettings:
        """An upright video has short captions unless something else was said. It is not noted as given, so that a goal
        still knows what its owner left open. Nor is it the field's own default: a goal that was kept with lit words would
        then differ from the usual, and a permission that rests on its settings would end."""
        said = self.model_fields_set
        shape = frame_for(self.aspect)
        if "captions" not in said and is_upright(shape.width, shape.height) and not _KEPT_WITHOUT <= said:
            self.__dict__["captions"] = "pop"
        return self


# When all of these are said and nothing of captions, the settings were kept, whole, before captions had kinds.
_KEPT_WITHOUT = frozenset({"aspect", "look", "pace", "voices", "cast", "music", "tools", "item_limit_micros", "licences"})


class TextSettings(_Model):
    """How a goal wants a text instead of a video."""

    posts: int = Field(default=1, ge=1, le=MOST_POSTS)  # at most; more than one is a thread
    characters: int = Field(default=500, ge=SHORTEST_POST, le=LONGEST_POST)  # of one post, at most
    # Whether it is slides: pictures with one fact on each. Then `posts` counts all of them, the cover and the sources
    # too, and `characters` is what the words beside them may have. Left out where it is not, as texts were kept before.
    slides: bool = Field(default=False, exclude_if=lambda slides: not slides)

    @model_validator(mode="after")
    def slides_have_an_end(self) -> TextSettings:
        if self.slides and self.posts < FEWEST_SLIDES:
            raise ValueError(f"There have to be at least {FEWEST_SLIDES} slides: a cover, a fact and the sources.")
        return self

    @property
    def most_told(self) -> int:
        """How many posts may tell something: a thread keeps its last one for the sources, and slides the first one for the
        cover too."""
        return self.posts - 2 if self.slides else max(1, self.posts - 1)


class Line(_Model):
    """Something that is said, over one shot. Lines over the same shot are spoken in their order. In a text it is
    something that is read, in one post."""

    line_id: Name
    shot_id: Name  # in a text the post that it stands in: see `post_id`
    text: Spoken
    claim_ids: tuple[str, ...] = ()  # the checked claims it rests on; empty when it states no fact
    speaker: Name = NARRATOR  # or a character's id
    in_picture: bool = False  # whether the speaker is seen saying it, and not only heard
    chosen: str | None = None  # the take a person chose, which counts whatever its recipe


class Shot(_Model):
    """Something that is seen. Its place is its place among the shots."""

    shot_id: Name
    wanted: Wanted
    search: Search = ()
    camera: Camera = Camera()
    characters: tuple[Name, ...] = Field(default=(), max_length=9)
    # How long it is wished to be. `timeline` says how long it is.
    seconds: float = Field(ge=SHORTEST_SHOT_SECONDS, le=600)
    join: Join = "cut"  # how it follows the shot before
    note: Note = ""  # what a person asked for beyond `wanted`, mostly when they had it made again
    action: int | None = Field(default=None, ge=0)  # which of the intent's required actions it shows, from 0
    redone: int = Field(default=0, ge=0)  # how often a person asked for another take
    chosen: str | None = None  # the take a person chose, which counts whatever its recipe
    locked: bool = False  # whether the chosen take is kept from every change of the shot's picture
    is_graphic: bool = False  # whether it shows the words that are said over it, and not a picture of something
    # What somebody chose to be drawn for it, beside these words. `scene_of` says whether that counts now.
    scene: Scene | None = None


class MusicPart(_Model):
    mood: Manner = ""  # empty until someone says more than `VideoSettings.music` does
    search: Search = ()
    chosen: str | None = None


class Production(_Model):
    """One video, or one text, as it is wanted now.

    `doing` and `progress_at` are written often while it is made. They are not part of a revision, and saving a
    production does not write them.
    """

    contract_version: Literal["Production@v1"] = "Production@v1"
    production_id: str
    workspace_id: str
    content_program_id: str
    brief_id: str
    cycle_id: str | None = None
    budget_id: str | None = None  # what paid takes are paid from; without one only free tools can be used
    revision: int = Field(default=1, ge=1)
    settings: VideoSettings = VideoSettings()
    topic: str = Field(min_length=1, max_length=500)
    intent: VideoIntent
    headline: str = Field(default="", max_length=300)
    lines: tuple[Line, ...] = ()
    shots: tuple[Shot, ...] = ()
    music: MusicPart | None = None
    text: TextSettings | None = None  # there when it is a text: posts to read, with neither shots nor music
    is_story: bool = False  # whether its script is the owner's own and tells no facts, so that nothing rests on claims
    leave_out: tuple[str, ...] = ()  # claims that its goal has told before
    credits: tuple[str, ...] = ()
    doing: str = ""
    progress_at: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def as_texts_were_kept(cls, data: Any) -> Any:
        """In the first texts it stood with how the text is wanted what is left out."""
        if isinstance(data, dict) and isinstance(data.get("text"), dict) and "leave_out" in data["text"]:
            text = dict(data["text"])
            return {**data, "leave_out": text.pop("leave_out"), "text": text}
        return data

    @model_validator(mode="before")
    @classmethod
    def as_videos_looked(cls, data: Any) -> Any:
        """One that was kept before captions could follow each word, or before there was a full sound, goes on looking and
        sounding as it did."""
        if isinstance(data, dict) and isinstance(data.get("settings"), dict):
            return {**data, "settings": {"captions": "lines", "titles": "still", "sound": "plain", **data["settings"]}}
        return data

    @model_validator(mode="after")
    def hangs_together(self) -> Production:
        problem = _problem(self)
        if problem is not None:
            raise ValueError(problem)
        return self

    @property
    def called(self) -> str:
        """What a sentence about it says that it is."""
        return "video" if self.text is None else "text"

    def about(self, sentence: str) -> str:
        """One of our own sentences about a video, as it is said of this one: see `of_a_text`."""
        return sentence if self.text is None else of_a_text(sentence)

    @property
    def claim_ids(self) -> tuple[str, ...]:
        """The claims under its lines, each once, in the order in which they are told."""
        return tuple(dict.fromkeys(claim_id for line in self.lines for claim_id in line.claim_ids))


def captions_of(production: Production) -> Captions:
    """The captions that a video gets. Where a script puts no spaces between words, no short groups can be made of them,
    so what is spoken is lit in the usual ones."""
    wanted = production.settings.captions
    is_without = wanted == "pop" and is_unspaced(" ".join(line.text for line in production.lines))
    return "words" if is_without else wanted


def post_id(number: int) -> str:
    """How the lines of a text name the post that they stand in, from 1."""
    return f"post-{number}"


def posts_of(production: Production) -> tuple[tuple[Line, ...], ...]:
    """The lines of a text, post by post."""
    return tuple(tuple(lines) for _, lines in groupby(production.lines, key=lambda line: line.shot_id))


def _problem_of_text(production: Production, text: TextSettings) -> str | None:
    if production.shots or production.music is not None or production.settings.cast:
        return "A text has no shots, no music and no cast."
    if any(line.speaker != NARRATOR for line in production.lines):
        return "Nobody speaks the lines of a text."
    posts = [lines[0].shot_id for lines in posts_of(production)]
    if posts != [post_id(number) for number in range(1, len(posts) + 1)]:
        return "The lines of a text do not follow its posts."
    return f"The text has more than {text.posts} posts." if len(posts) > text.posts else None


def _problem(production: Production) -> str | None:
    """Why the parts of a production do not fit each other, as a sentence, or None when they do."""
    shots = [shot.shot_id for shot in production.shots]
    cast = [character.character_id for character in production.settings.cast]
    for what, ids in (("shots", shots), ("lines", [line.line_id for line in production.lines]), ("characters", cast)):
        if len(set(ids)) < len(ids):
            return f"Two {what} have the same name."
    if production.text is not None:
        return _problem_of_text(production, production.text)
    if production.settings.music == "none" and production.music is not None:
        return "The video has music although it should have none."
    if NARRATOR in cast:
        return "A character cannot be called the narrator."
    for number, line in enumerate(production.lines, 1):
        if line.shot_id not in shots:
            return f"Line {number} is spoken over a shot that is not in the video."
        if line.speaker != NARRATOR and line.speaker not in cast:
            return f"Line {number} is spoken by someone who is not in the cast."
        if line.in_picture and line.speaker not in next(one.characters for one in production.shots if one.shot_id == line.shot_id):
            return f"Line {number} is spoken in the picture by someone whom its shot does not show."
    for number, shot in enumerate(production.shots, 1):
        if not set(shot.characters) <= set(cast):
            return f"Shot {number} shows someone who is not in the cast."
        if shot.action is not None and shot.action >= len(production.intent.required_actions):
            return f"Shot {number} shows an action that the goal does not have."
        if shot.locked and shot.chosen is None:
            return f"Shot {number} is locked without a take."
    shown = [shot.action for shot in production.shots if shot.action is not None]
    if shown != sorted(shown):
        return "The shots do not show the goal's actions in order."
    return None


# --- Its parts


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


def speaks_itself(take: Take) -> bool:
    """Whether the clip of a shot has the voices of its people in it, so that its own sound is heard."""
    return any(check.name == IS_SPOKEN for check in take.checks)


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


# --- What was tried


Framing = Literal["fill", "whole"]


class Piece(_Model):
    """A stretch of a film that a shot shows. `focus` is what matters in the picture, from 0 to 1 across and down.

    `framing` is how a picture of another shape than the video's is shown: "fill" cuts off what is too much around the
    focus, and "whole" shows all of it over a dark and blurred copy of itself.
    """

    start_seconds: float = Field(ge=0)
    seconds: float = Field(gt=0)
    focus: tuple[float, float] = (0.5, 0.5)
    framing: Framing = "fill"


class Take(_Model):
    """One attempt at one part, and one start of a tool. `take_id` is the key the tool is given.

    `starting`: it was claimed. The tool has not heard of it while `starts_begun` is 0, and may have afterwards.
    `working`: the tool gave a job number, so it is only looked at from now on.
    `ready`: its file is kept and passed the checks. `refused`: its file did not pass them.
    `failed`, `cancelled`: it ended without a file.
    `unknown`: nobody can tell whether it ran. It is never started again, and its money stays held until a person says.
    """

    contract_version: Literal["Take@v1"] = "Take@v1"
    take_id: str
    production_id: str
    part: str
    recipe: Sha256
    try_number: int = Field(ge=1)  # which try at this part and recipe it is
    tool_id: Name
    tool_version: str
    tool_name: str
    order: Order  # exactly what was asked, so that the same can be asked again
    option: Option
    budget_id: str | None = None  # what its price is held against; None for a free tool, which holds nothing
    run_job_id: str | None = None  # the canonical job of the run that started it, which the cost ledger asks for
    same_key_same_job: bool = False  # as its tool's card said: whether starting it again makes no second job
    starts_begun: int = Field(default=0, ge=0)  # how often the tool was about to be called to start it
    state: TakeState
    job_id: str | None = None  # the tool's number for it
    price_micros: Micros  # the most it can cost, which is what is held
    charged_micros: int | None = Field(default=None, ge=0)  # None until it has ended
    charge_is_estimate: bool = False  # the service did not say what it took, so the held price counts
    file_sha256: Sha256 | None = None
    seconds: float | None = Field(default=None, ge=0)  # how much of the file can be used, from `start_seconds` on
    start_seconds: float = Field(default=0, ge=0)
    focus: tuple[float, float] | None = None  # what matters in the picture, from 0 to 1 across and down
    # Several stretches of its file, in the order of the film, which the edit puts one after the other. Empty for one
    # alone that fills the picture, which the three above tell. Then `seconds` is all of them together, and the others are of the first.
    pieces: tuple[Piece, ...] = ()
    words: tuple[WordTime, ...] = ()
    source: Source | None = None
    checks: tuple[Check, ...] = ()
    reason: Sentence | None = None  # why it did not end well
    again: Literal["now", "later", "never"] | None = None  # what its tool said, after a failure, of trying once more
    instead_of: Sentence | None = None  # why the tools that come before this one did not make it
    made_at: datetime  # when it was claimed

    @model_validator(mode="after")
    def says_how_it_ended(self) -> Take:
        if self.state == "ready" and self.file_sha256 is None:
            raise ValueError("a ready take has a file")
        if self.unfinished == (self.charged_micros is not None):
            raise ValueError("a take has a charge when it has ended, and not before")
        return self

    @property
    def stretches(self) -> tuple[Piece, ...]:
        """What a shot shows of its file, one stretch or several."""
        focus = self.focus or (0.5, 0.5)
        return self.pieces or (Piece(start_seconds=self.start_seconds, seconds=self.seconds or 1, focus=focus),)

    @property
    def paid(self) -> bool:
        return self.budget_id is not None

    @property
    def unfinished(self) -> bool:
        """Whether it still stands in the way of another try at the same part and recipe."""
        return self.state in _UNFINISHED

    @property
    def above_hold_micros(self) -> int:
        """How much more it cost than was held for it."""
        return max(0, (self.charged_micros or 0) - self.price_micros)


class Render(_Model):
    """One finished file of the whole video, and what it was made from."""

    contract_version: Literal["Render@v1"] = "Render@v1"
    render_id: str
    production_id: str
    revision: int = Field(ge=1)
    file_sha256: Sha256
    seconds: float = Field(gt=0)
    takes: dict[str, str]  # the take used for each part
    captions_sha256: Sha256 | None = None
    credits: tuple[str, ...] = ()
    checks: tuple[Check, ...] = ()  # empty until it was inspected
    made_at: datetime


def is_unchanged(one: Production, other: Production) -> bool:
    """Whether two copies are the same video. How far its making is tells nothing about that."""
    progress = {"doing": other.doing, "progress_at": other.progress_at}
    return one.model_copy(update=progress) == other


def current_take(production: Production, part: str, takes: Sequence[Take], *, at_least: float = 0) -> Take | None:
    """The take that counts for a part now, or None when it has to be made.

    A chosen take counts, even one shorter than `at_least` seconds, unless it is a graphic or a picture that is no longer
    right. Otherwise it is the last claimed of the ready takes with today's recipe that are long enough. So a job that
    ends late never takes the place of a newer one.
    """
    mine = [take for take in takes if take.part == part]
    chosen = _find(production, part).chosen
    if chosen is not None:
        one = next((take for take in mine if take.take_id == chosen), None)
        if one is None or is_right_still(production, one):
            return one
    wanted = recipe(production, part)

    return max(
        (
            take
            for take in mine
            if take.state == "ready"
            and take.recipe == wanted
            and (take.seconds is None or take.seconds >= at_least)
            and is_right_still(production, take)
        ),
        key=lambda take: (take.made_at, take.try_number),
        default=None,
    )


def is_right_still(production: Production, take: Take) -> bool:
    """Whether a graphic shows what is said over its shot now, whether it or a picture has the video's shape, and whether
    what was taken for its name is spoken of still. In another shape their words and credits would be cut off."""
    order, settings = take.order, take.option.settings
    is_graphic = settings.get("graphic") is True
    if order.ability == "shot" and take.source is not None and any(check.name == NAMED for check in take.checks):
        # It was taken since its source names what was said over it. That has to be said still.
        words = words_over(production, take.part.partition(":")[2])
        if words is None or name_in(take.source.title, words.text) is None:
            return False
    if order.ability != "shot" or not (is_graphic or settings.get("credit")):
        return True
    says_so = not is_graphic or order.words == words_over(production, take.part.partition(":")[2])
    return says_so and order.aspect == production.settings.aspect


def is_only_doubtful(take: Take) -> bool:
    """Whether a clip was refused for nothing but that harm in it could not be ruled out. A person who looks at it can
    tell. What the eye did see is no question for anyone."""
    is_all = is_a_doubt(take.checks, take.reason)
    return take.state == "refused" and is_all and take.seconds is not None and take.file_sha256 is not None


def show_the_same(one: Take, other: Take) -> bool:
    """Whether two takes share some seconds of one film."""
    if one.source is None or other.source is None or one.source.item != other.source.item:
        return False
    return any(
        mine.start_seconds < its.start_seconds + its.seconds and its.start_seconds < mine.start_seconds + mine.seconds
        for mine in one.stretches
        for its in other.stretches
    )


def waiting_for_a_word(production: Production, part: str, takes: Sequence[Take]) -> list[Take]:
    """The clips of a shot, as it is wished for now, of which only a person can say whether they may be shown. One that
    they turned down by having the shot made again is of an older wish. None shows seconds that another shot shows, or
    that wait for another one longer."""
    wishes = {shot_part(shot.shot_id): recipe(production, shot_part(shot.shot_id)) for shot in production.shots}
    # Another eye may have said no to the same clip since.
    waiting = [
        take
        for take in takes
        if wishes.get(take.part) == take.recipe
        and is_only_doubtful(take)
        and not (harm_was_seen(take, takes) or was_turned_down(take, takes))
    ]
    there = [take for one in wishes if (take := current_take(production, one, takes)) is not None]
    offered: list[Take] = []
    for take in waiting:
        if not any(other.part != take.part and show_the_same(other, take) for other in (*there, *offered)):
            offered.append(take)
    return [take for take in offered if take.part == part]


SCENES_IN_DOUBT = Check(
    name=IN_DOUBT, status="not_checked", says="Harm could not be ruled out in scenes that show it.", by="eye"
)


def has_doubt(take: Take) -> bool:
    """Whether a clip was refused though it, or more of its film, could do but for a doubt about harm."""
    is_some = any(check.name == IN_DOUBT for check in take.checks)
    return take.state == "refused" and (is_some or is_a_doubt(take.checks, take.reason))


def is_a_doubt(checks: Sequence[Check], reason: str | None) -> bool:
    """Whether nothing but a doubt about harm speaks against a clip with these checks, refused for this reason."""
    harm = next((check for check in checks if check.name == NOBODY_IS_HARMED), None)
    # The reason is what weighs most, and a doubt weighs least. So nothing else can be wrong with it.
    return harm is not None and harm.says == reason and (harm.status == "not_checked" or reason == HARM_IN_DOUBT)


def has_harm(take: Take) -> bool:
    """Whether harm was seen in its film. A doubt is about one picture and the eye that had it, and says nothing of
    the film. It was once kept as a no."""
    return any(
        check.name == NOBODY_IS_HARMED and check.status == "fail" and check.says != HARM_IN_DOUBT
        for check in take.checks
    )


def harm_was_seen(take: Take, takes: Sequence[Take]) -> bool:
    """Whether harm was seen in the file or the film of a take, by any eye and for whichever part."""

    def is_same(other: Take) -> bool:
        if take.source is not None and other.source is not None and take.source.item == other.source.item:
            return True
        return other.file_sha256 is not None and other.file_sha256 == take.file_sha256

    return has_harm(take) or any(has_harm(one) for one in takes if is_same(one))


def notes_on_harm(production: Production, used: Mapping[str, Take], takes: Sequence[Take]) -> list[str]:
    """What whoever says yes has to know of shots whose film turned out to have harm in it. The clip itself was found
    free of it, or a person took it, so it stays. `used` are the takes by their parts."""
    parts_ = [(number, used.get(shot_part(shot.shot_id))) for number, shot in enumerate(production.shots, 1)]
    return [
        f"Harm was seen in the film that shot {number} is from. Look at the shot again before you say yes."
        for number, take in parts_
        if take is not None and harm_was_seen(take, takes)
    ]


def is_a_clear_no(check: Check) -> bool:
    """Whether an eye said that a picture shows something else, is drawn, or has harm in it. A look that ended at a
    limit, and what was only measured, say no such thing."""
    is_told = check.name in ("shows_what_was_asked", "is_filmed", NOBODY_IS_HARMED)
    return is_told and check.by == "eye" and check.status == "fail" and check.says != HARM_IN_DOUBT


def was_turned_down(take: Take, takes: Sequence[Take]) -> bool:
    """Whether a later look at the same file, for the same wish, ended in a clear no. `takes` are in the order in which
    they were claimed."""
    later = takes[next((at for at, one in enumerate(takes, 1) if one.take_id == take.take_id), len(takes)) :]
    wish = (take.part, take.recipe, take.file_sha256)
    return any(
        is_a_clear_no(check)
        for one in later
        if (one.part, one.recipe, one.file_sha256) == wish and one.state == "refused"
        for check in one.checks
    )


def for_an_eye(wanted: str, cast: Iterable[Character]) -> str:
    """What must be seen, with what somebody looks like in the place of their name, which no eye can know."""
    for one in cast:
        looks = one.looks.partition(",")[0].strip().rstrip(".").replace("\\", r"\\")
        wanted = re.sub(rf"(?<!\w){re.escape(one.name)}(?!\w)", looks, wanted)
    return wanted


def says_other_words(line: Line, take: Take) -> bool:
    """Whether a take was spoken from other words than the line has. Then the plan and the captions would not match the
    voice."""
    return take.order.ability != "voice" or take.order.text != line.text


# --- What a person can change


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


# --- Where everything is in time


@dataclass(frozen=True)
class ShotPlace:
    shot_id: str
    start_frame: int
    frames: int


@dataclass(frozen=True)
class LinePlace:
    line_id: str
    start_ms: int
    end_ms: int
    measured: bool  # False while the line was not spoken yet, so its length is an estimate


@dataclass(frozen=True)
class Timeline:
    """Where every shot and line is. Or neither, and `why_not` as a sentence for a person."""

    fps: int
    shots: tuple[ShotPlace, ...] = ()
    lines: tuple[LinePlace, ...] = ()
    why_not: str | None = None
    # How much faster the speech must be to fit, 1.08 for 8% faster. None when it fits, or when no speed would help.
    speed_to_fit: float | None = None

    @property
    def seconds(self) -> float:
        return sum(shot.frames for shot in self.shots) / self.fps


def says_shorter(ordered: float, seconds: float) -> str | None:
    """What whoever ordered a video has to know when it is clearly shorter than that; None when it is not."""
    if seconds >= ordered * 0.85:
        return None
    return (
        f"It is {round(seconds)} seconds long and not {round(ordered)} as ordered: there was no more that is checked, "
        "fits and can be spoken clearly, and nobody looks at seconds in which nothing is told."
    )


def timeline(production: Production, takes: Sequence[Take], *, fps: int = 30, speed: float = 1) -> Timeline:
    """Where everything is, with the takes that count now. The shots together last as long as the intent says, or only
    as long as what is said once all of that is spoken: nobody looks at seconds in which nothing is told.

    Every shot lasts at least 1.5 seconds. What is said over it runs on over the shots after it that have no line of
    their own, unless it is said in the picture, and together they last as long as that. The rest of the time goes to the shots
    by their wished `seconds`, so they last exactly that when their wishes add up. The clips that are already there are
    kept inside their lengths, so that a change elsewhere does not ask for new ones. When all of them together are too
    short, one shot gets all that is missing. So a shot whose clip is shorter than its place here has to be made again:
    that one, and any whose words need more than its clip has. `speed` is how fast the lines that are not spoken yet are
    going to be; a take says itself how long it lasts.
    """
    shots, lasts = production.shots, production.intent.duration_seconds
    if not shots:
        return Timeline(fps, why_not="The video has no shots yet.")
    total = lasts * fps
    shortest = math.ceil(SHORTEST_SHOT_SECONDS * fps)
    usual = _PAUSE_MS[production.settings.pace]
    if len(shots) * shortest > total:
        return Timeline(
            fps,
            why_not=f"{len(shots)} shots of at least {SHORTEST_SHOT_SECONDS} seconds each do not fit "
            f"into {lasts} seconds.",
        )
    speech = {line.line_id: _speech_ms(production, line, takes, speed) for line in production.lines}
    over = _over_each_shot(production, {line_id: ms for line_id, (ms, _) in speech.items()})

    def needs(spoken: tuple[list[int], int], pause: int, percent: int = 100) -> int:
        """The frames a shot needs, with this pause after every line and speech at this speed."""
        said, shared_by = spoken
        whole = sum(ms * 100 + pause * percent for ms in said) * fps
        return max(shortest, _ceil_divide(whole, 1000 * percent * shared_by))

    after = 0  # pictures that the last shot has for itself, once it is known when the last word is said
    if speech and all(measured for _, measured in speech.values()):
        after = _ceil_divide(_END_MS * fps, 1000)
        total = min(total, sum(needs(spoken, usual) for spoken in over) + after)
    least = [needs(spoken, 0) for spoken in over]
    if sum(least) > total:
        faster = range(101, _FASTEST_SPEECH_PERCENT + 1)
        fits = next((percent for percent in faster if sum(needs(s, 0, percent) for s in over) <= total), None)
        return Timeline(
            fps,
            why_not=f"With at least {SHORTEST_SHOT_SECONDS} seconds for each shot, what is said needs "
            f"{_at_least(sum(least), fps)} seconds, but the video lasts {lasts} seconds.",
            speed_to_fit=fits / 100 if fits is not None else None,
        )
    kept = [current_take(production, shot_part(shot.shot_id), takes) for shot in shots]
    lengths = [None if take is None or take.seconds is None else int(round(take.seconds * fps, 6)) for take in kept]
    too_short = _choice_too_short(production, lengths, least, shortest, total, fps)
    if too_short is not None:
        return Timeline(fps, why_not=too_short)
    # A clip that cannot hold what is said over it holds its shot to nothing: it has to be made again anyway.
    ends = [length if length is not None and length >= need else None for length, need in zip(lengths, least)]

    def pauses(usual: int) -> list[int]:
        """The usual pause for each shot, closed as far as its clip asks for."""
        shorter = range(usual, -1, -10)
        each = [
            next(ms for ms in shorter if end is None or needs(spoken, ms) <= end) for spoken, end in zip(over, ends)
        ]
        # Shots that share a line share its pauses too.
        at = 0
        while at < len(each):
            shared_by = over[at][1]
            each[at : at + shared_by] = [min(each[at : at + shared_by])] * shared_by
            at += shared_by
        return each

    # Without any pause everything fits, as was checked above.
    each = (pauses(most) for most in range(usual, -1, -10))
    pause, needed = next(
        (pause, needed)
        for pause in each
        if sum(needed := [needs(spoken, ms) for spoken, ms in zip(over, pause)]) <= total
    )
    room = total - sum(needed) if ends[-1] is None else min(total - sum(needed), ends[-1] - needed[-1])
    needed[-1] += min(after, max(0, room))
    frames = _lengths(production, total, needed, ends, kept)
    return _placed(production, frames, speech, pause, fps)


def _over_each_shot(production: Production, speech: Mapping[str, int]) -> list[tuple[list[int], int]]:
    """What is said over each shot, in milliseconds for each line, and how many shots share it: the one that it begins
    with and those after it without a line of their own. Whoever is seen speaking has to be seen to the end."""
    with_lines = {line.shot_id for line in production.lines}
    seen_speaking = {line.shot_id for line in production.lines if line.in_picture}
    groups: list[list[str]] = []
    for shot in production.shots:
        if shot.shot_id in with_lines or not groups or groups[-1][0] not in with_lines - seen_speaking:
            groups.append([])
        groups[-1].append(shot.shot_id)
    found = []
    for group in groups:
        said = [speech[line.line_id] for line in production.lines if line.shot_id == group[0]]
        found += [(said, len(group))] * len(group)
    return found


def _lengths(
    production: Production,
    total: int,
    needed: Sequence[int],
    ends: Sequence[int | None],
    kept: Sequence[Take | None],
) -> list[int]:
    """The frames of each shot, with as few clips to make again as possible. `ends` are the clips' own lengths."""
    wishes = [Fraction(shot.seconds) for shot in production.shots]
    wished = _shared(total, wishes, needed, [total] * len(wishes))
    if all(end is None or frames <= end for frames, end in zip(wished, ends)):
        return wished
    # What is missing goes to clips that have room, while the other shots stay as long as was wished.
    most = [frames if end is None else end for frames, end in zip(wished, ends)]
    if sum(most) >= total:
        return _shared(total, wishes, needed, most)
    # Then to shots that have to be made anyway. Then to one that is made again: the one that cost least, or has least.
    growing = [number for number, end in enumerate(ends) if end is None]
    if not growing:
        costs = [
            ((take.charged_micros or 0) if take else 0, end or 0, number)
            for number, (shot, take, end) in enumerate(zip(production.shots, kept, ends))
            if shot.chosen is None
        ]
        growing = [min(costs)[2]]
    least = [needed[n] if n in growing else most[n] for n in range(len(most))]
    return _shared(total, wishes, least, [total if n in growing else most[n] for n in range(len(most))])


def _placed(
    production: Production,
    frames: Sequence[int],
    speech: dict[str, tuple[int, bool]],
    pauses: Sequence[int],
    fps: int,
) -> Timeline:
    starts = list(accumulate(frames, initial=0))
    places: list[LinePlace] = []
    for shot, start, pause in zip(production.shots, starts, pauses):
        at = start * 1000 // fps
        for line in production.lines:
            if line.shot_id == shot.shot_id:
                milliseconds, measured = speech[line.line_id]
                places.append(LinePlace(line.line_id, at, at + milliseconds, measured))
                at += milliseconds + pause
    shots = tuple(
        ShotPlace(shot.shot_id, start, length) for shot, start, length in zip(production.shots, starts, frames)
    )
    return Timeline(fps, shots, tuple(places))


def _choice_too_short(
    production: Production, lengths: Sequence[int | None], needed: Sequence[int], shortest: int, total: int, fps: int
) -> str | None:
    """Why the takes a person chose cannot fill their shots. Only a person can put that right."""
    chosen = [length if shot.chosen is not None else None for shot, length in zip(production.shots, lengths)]
    for number, (length, need) in enumerate(zip(chosen, needed), 1):
        if length is not None and length < need:
            if need == shortest:
                return (
                    f"The take chosen for shot {number} lasts {_at_most(length, fps)} seconds, "
                    f"but a shot lasts at least {SHORTEST_SHOT_SECONDS} seconds."
                )
            return (
                f"The take chosen for shot {number} lasts {_at_most(length, fps)} seconds, "
                f"but what is said over it needs {_at_least(need, fps)} seconds."
            )
    known = [length for length in chosen if length is not None]
    if len(known) == len(chosen) and sum(known) < total:
        together = _at_most(sum(known), fps)
        return f"The chosen takes last {together} seconds together, but the video lasts {total / fps:g} seconds."
    return None


def _shared(total: int, wishes: Sequence[Fraction], least: Sequence[int], most: Sequence[int]) -> list[int]:
    """Whole numbers that add up to `total`, in proportion to the wishes as far as the limits allow.

    The limits must allow it: `least` adds up to no more than `total`, and `most` to no less.
    """
    held: dict[int, int] = {}
    while True:
        free = [n for n in range(len(wishes)) if n not in held]
        rest = total - sum(held.values())
        weight = sum(wishes[n] for n in free)
        shares = {n: rest * wishes[n] / weight for n in free}
        within = {n: min(max(share, Fraction(least[n])), Fraction(most[n])) for n, share in shares.items()}
        # Too much was given or taken by the limits as a whole. The ones that did it stay where they are.
        off = sum(within.values()) - rest
        if off == 0:
            break
        held |= {n: int(within[n]) for n in free if (within[n] > shares[n] if off > 0 else within[n] < shares[n])}
    whole = held | {n: math.floor(share) for n, share in within.items()}
    missing = total - sum(whole.values())
    for n in sorted(within, key=lambda n: whole[n] - within[n])[:missing]:
        whole[n] += 1
    return [whole[n] for n in range(len(wishes))]


def _speech_ms(production: Production, line: Line, takes: Sequence[Take], speed: float) -> tuple[int, bool]:
    """How long a line takes to say, and whether that was measured."""
    take = current_take(production, line_part(line.line_id), takes)
    if take is not None and take.seconds is not None:
        return math.ceil(round(take.seconds * 1000, 3)), True
    wide = sum(unicodedata.east_asian_width(letter) in "WF" for letter in line.text)
    words = len("".join(" " if unicodedata.east_asian_width(c) in "WF" else c for c in line.text).split())
    return math.ceil(1000 * (words / _WORDS_A_SECOND + wide / _WIDE_LETTERS_A_SECOND) / speed), False


def _at_most(frames: int, fps: int) -> float:
    """Seconds to show to a person, rounded so that too short never looks long enough."""
    return frames * 10 // fps / 10


def _at_least(frames: int, fps: int) -> float:
    return _ceil_divide(frames * 10, fps) / 10


def _ceil_divide(number: int, by: int) -> int:
    return -(-number // by)
