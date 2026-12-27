"""What was tried for a production: its takes and finished files, which of them count, and what speaks against one."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from salience.studio.contracts import Character, Check, Name, Option, Order, Sentence, Sha256, Source, WordTime
from salience.studio.names import NAMED, name_in
from salience.studio.parts import _find, recipe, shot_part, words_over
from salience.studio.wanted import Line, Micros, Production, _Model

TakeState = Literal["starting", "working", "ready", "refused", "failed", "cancelled", "unknown"]

IN_DOUBT = "scenes_in_doubt"  # the finding that scenes of a film were left out for a doubt about harm
NOBODY_IS_HARMED = "nobody_is_harmed"  # the check of whether a clip has anything that must not be shown
HARM_IN_DOUBT = "It cannot be ruled out that someone is hurt in it, or that it shows something shocking."
FROM_HERE = "kept-"  # how the job number of a take begins that no tool was asked for, as its film was here already
IS_SPOKEN = "is_spoken_in_it"  # the check of whether the people in a clip are heard saying their lines
SAYS_THE_WORDS = "says_the_words"  # the check of whether a line's take is heard as it was written

_UNFINISHED: frozenset[TakeState] = frozenset({"starting", "working", "unknown"})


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


def speaks_itself(take: Take) -> bool:
    """Whether the clip of a shot has the voices of its people in it, so that its own sound is heard."""
    return any(check.name == IS_SPOKEN for check in take.checks)
