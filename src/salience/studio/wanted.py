"""What is wanted of a video or a text: its settings, its lines, its shots and its music, and whether they fit each other."""

from __future__ import annotations

from datetime import datetime
from itertools import groupby
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from salience.intelligence.video_intent import VideoIntent
from salience.shared.wording import of_a_text
from salience.studio.contracts import Ability, Aspect, Camera, Character, Licence, Name
from salience.studio.edit.captions import is_unspaced
from salience.studio.edit.editlist import Join, frame_for
from salience.studio.safe import is_upright
from salience.studio.scenes import Scene

Pace = Literal["calm", "steady", "brisk"]
Captions = Literal["lines", "words", "pop"]
Titles = Literal["still", "moving"]
Sound = Literal["plain", "full"]
Opening = Literal["question", "fact", "scene"]
MusicKind = Literal["none", "quiet", "lively"]

Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Search = Annotated[tuple[Phrase, ...], Field(max_length=6)]
Wanted = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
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


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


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
