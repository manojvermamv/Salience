"""The scenes that can stand for a shot, drawn in space: what each shows, what it is told, and when it may be shown.

A scene shows only what the checked words of its shot say. So whoever chooses one, a person or an agent, quotes: every
number, name and date in it is a piece of these words, and `why_not` says in a sentence what stands against a scene. The
words have to be said in one of a few plain ways that are understood whole (`salience.studio.quoting`). Beside every
scene stand all the words and who says them, so that nothing large is seen without what it means.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from itertools import pairwise
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

from salience.studio.figures import dates
from salience.studio.quoting import CENTRE_OF, HAPPENED, Figure, Statement, statements

Quoted = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- The scenes


class NumberScene(_Model):
    scene: Literal["number"] = "number"
    figure: Quoted


class Amount(_Model):
    label: Quoted
    figure: Quoted


class ComparisonScene(_Model):
    scene: Literal["comparison"] = "comparison"
    items: tuple[Amount, ...] = Field(min_length=2, max_length=4)


class ChartScene(_Model):
    scene: Literal["chart"] = "chart"
    items: tuple[Amount, ...] = Field(min_length=3, max_length=8)


class OrbitScene(_Model):
    scene: Literal["orbit"] = "orbit"
    traveller: Quoted
    centre: Quoted


class ObjectScene(_Model):
    scene: Literal["object"] = "object"
    thing: Quoted


class Moment(_Model):
    when: Quoted
    what: Quoted


class TimelineScene(_Model):
    scene: Literal["timeline"] = "timeline"
    points: tuple[Moment, ...] = Field(min_length=2, max_length=4)


Scene = Annotated[
    NumberScene | ComparisonScene | ChartScene | OrbitScene | ObjectScene | TimelineScene, Field(discriminator="scene")
]
_SCENE: TypeAdapter[Scene] = TypeAdapter(Scene)


# --- The listing


class Parameter(_Model):
    name: str
    what: str


class SceneCard(_Model):
    """One scene for whoever chooses."""

    scene: str
    shows: str
    parameters: tuple[Parameter, ...]
    only_when: str
    example_words: str  # what is said over a shot
    example: dict[str, Any]  # a scene for just these words


SCENES: tuple[SceneCard, ...] = (
    SceneCard(
        scene="number",
        shows="One number, large, with rings that turn around it.",
        parameters=(Parameter(name="figure", what="The number with all that belongs to it, up to where it ends."),),
        only_when=(
            "Say who, a plain verb such as has, sold, built, costs or weighs, and the number with what it counts: "
            "“The plant in Leeds uses twelve arms.”"
        ),
        example_words="Acme sold more than 60 million phones in 2025.",
        example={"scene": "number", "figure": "more than 60 million phones"},
    ),
    SceneCard(
        scene="comparison",
        shows="Two to four numbers side by side as columns, each as tall as its number.",
        parameters=(
            Parameter(
                name="items",
                what="For each column its `label` (who, a year or a place) and its `figure`, the number with its unit.",
            ),
        ),
        only_when=(
            "Say “Sales rose from 20 million dollars in 2024 to 60 million dollars in 2026.” or, with one verb and one "
            "thing counted, “Acme sold 60 million phones and Birch sold 20 million phones.”"
        ),
        example_words="Sales rose from 20 million dollars in 2024 to 60 million dollars in 2026.",
        example={
            "scene": "comparison",
            "items": [
                {"label": "2024", "figure": "20 million dollars"},
                {"label": "2026", "figure": "60 million dollars"},
            ],
        },
    ),
    SceneCard(
        scene="chart",
        shows=(
            "A line over three to six dates, as far apart as they are, or five to eight numbers as bars one under the other. "
            "They grow from zero together."
        ),
        parameters=(
            Parameter(
                name="items",
                what="For each point or bar its `label` (a date for a line, else who or a place) and its `figure`, whole.",
            ),
        ),
        only_when=(
            "Say each number with the same thing counted, dates in their order: “Sales were 20 million dollars in 2022, "
            "35 million dollars in 2023 and 60 million dollars in 2024.”"
        ),
        example_words="Sales were 20 million dollars in 2022, 35 million dollars in 2023 and 60 million dollars in 2024.",
        example={
            "scene": "chart",
            "items": [
                {"label": "2022", "figure": "20 million dollars"},
                {"label": "2023", "figure": "35 million dollars"},
                {"label": "2024", "figure": "60 million dollars"},
            ],
        },
    ),
    SceneCard(
        scene="orbit",
        shows="A globe with something that travels around it. Neither its size nor its distance is meant.",
        parameters=(
            Parameter(name="traveller", what="What orbits, by its name."),
            Parameter(name="centre", what="What it orbits: the Sun, a planet or one of the known moons."),
        ),
        only_when="Say “Europa Clipper will orbit Jupiter in 2030.”, with nothing before the one that orbits.",
        example_words="Europa Clipper will orbit Jupiter in 2030.",
        example={"scene": "orbit", "traveller": "Europa Clipper", "centre": "Jupiter"},
    ),
    SceneCard(
        scene="object",
        shows="A simple model of a rocket, a spacecraft or a chip that turns, with its name.",
        parameters=(Parameter(name="thing", what="The thing as the words call it, such as “Falcon Heavy rocket”."),),
        only_when=(
            "Say plainly what a rocket, spacecraft, probe, satellite or capsule did, with a word of space beside it: "
            "“A Falcon Heavy rocket carried the probe into space.” Or name AI, computer, graphics or memory chips."
        ),
        example_words="A Falcon Heavy rocket carried the probe into space.",
        example={"scene": "object", "thing": "Falcon Heavy rocket"},
    ),
    SceneCard(
        scene="timeline",
        shows="Two to four dates one behind the other, the first in front. The steps between them are all the same.",
        parameters=(Parameter(name="points", what="For each its date, `when`, and `what` happened, whole."),),
        only_when="Say in their order what happened when: “Acme opened a plant in 2020 and closed it in 2024.”",
        example_words="Europa Clipper launched in October 2024 and flew to Mars in March 2025.",
        example={
            "scene": "timeline",
            "points": [
                {"when": "October 2024", "what": "Europa Clipper launched"},
                {"when": "March 2025", "what": "flew to Mars"},
            ],
        },
    ),
)


def _card(name: str) -> SceneCard:
    return next(one for one in SCENES if one.scene == name)


def scene_from(name: str, parameters: Mapping[str, Any]) -> Scene:
    """The scene with this name, for whoever has its parameters apart. Raises ValueError with a sentence when there is
    no such scene, or its parameters are others. Whether the words allow it is only known where it is chosen."""
    card = next((one for one in SCENES if one.scene == name), None)
    if card is None:
        raise ValueError(f"There is no scene “{name}”. There are: {', '.join(one.scene for one in SCENES)}.")
    try:
        return _SCENE.validate_python({**parameters, "scene": name})
    except ValidationError as error:
        first = error.errors(include_url=False, include_input=False, include_context=False)[0]
        where = ".".join(str(part) for part in first["loc"][1:])
        needs = " ".join(f"`{one.name}`: {one.what}" for one in card.parameters)
        raise ValueError(f"The scene “{name}” was told something wrong at “{where}”. It is told {needs}") from None


def scenes_listed() -> list[dict[str, Any]]:
    """Every scene with what it is told and an example, for a program or a person. It changes nothing."""
    return [card.model_dump(mode="json") for card in SCENES]


# What stands before and behind the sign, for the scenes that are told a row of things.
_ROWS = {
    "comparison": ("items", "label", "figure"),
    "chart": ("items", "label", "figure"),
    "timeline": ("points", "when", "what"),
}


def scene_from_pairs(name: str, pairs: Sequence[str]) -> Scene:
    """The same from short texts, as a person types them: `figure=60 million phones` for a parameter by its name, and
    `2024=20 million dollars` for each column of a comparison or point of a chart, or `2024=closed it` for each date of a timeline.
    Raises ValueError with a sentence."""
    split = [pair.partition("=") for pair in pairs]
    is_wrong = [not (left.strip() and right.strip()) for left, _, right in split]
    wrong = next((pair for pair, one in zip(pairs, is_wrong) if one), None)
    if wrong is not None:
        raise ValueError(f"“{wrong}” is not of the form NAME=TEXT.")
    if name in _ROWS:
        row, left_is, right_is = _ROWS[name]
        return scene_from(name, {row: [{left_is: left, right_is: right} for left, _, right in split]})
    given = {left.strip(): right for left, _, right in split}
    if len(given) < len(split):
        raise ValueError("One parameter was given twice.")
    return scene_from(name, given)


# --- When it may be shown

MOST_LETTERS = 240  # of the words that stand beside a scene; more would be too small to read


class CannotBeShown(ValueError):
    """`str()` is a sentence for a person."""


def why_not(scene: Scene, words: str) -> str | None:
    """What in the words stands against a scene, as a sentence for a person, or None when it may be shown."""
    try:
        drawn(scene, words)
    except CannotBeShown as error:
        return str(error)
    return None


def drawn(scene: Scene, words: str) -> dict[str, Any]:
    """What a tool draws: every text as it stands in the words, and how tall each column is. Raises CannotBeShown when
    the words do not allow it, so that nothing else can be drawn."""
    words = " ".join(words.split())
    if len(words) > MOST_LETTERS:
        raise CannotBeShown(f"What is said has more than {MOST_LETTERS} letters, which leaves a scene no room.")
    parts = {name: value for name, value in scene.model_dump().items() if name != "scene"}
    rows = [row for value in parts.values() for row in (value if isinstance(value, tuple | list) else [])]
    quoted = [text for one in (rows or [parts]) for text in one.values()]
    missing = next((text for text in quoted if text.casefold() not in words.casefold()), None)
    if missing is not None:
        raise CannotBeShown(f"“{missing}” is not in what is said: “{words[:140]}{'…' * (len(words) > 140)}”")
    said = statements(words)
    if not said:
        raise CannotBeShown(f"It is not said plainly enough to be drawn. {_card(scene.scene).only_when}")
    match scene:
        case NumberScene():
            return _number(scene, said)
        case ComparisonScene():
            return _comparison(scene, said)
        case ChartScene():
            return _chart(scene, said)
        case OrbitScene():
            return _orbit(scene, said)
        case ObjectScene():
            return _object(scene, said, words)
        case TimelineScene():
            return _timeline(scene, said)


def _is(quoted: str, said: str) -> bool:
    """Whether this is all of it. The first letter of a sentence is large, and an article in front may be left out."""

    def plain(text: str) -> str:
        text = re.sub(r"^(?:the|a|an|its) ", "", text, flags=re.IGNORECASE)
        return text[:1].casefold() + text[1:]

    return plain(quoted) == plain(said)


def _number(scene: NumberScene, said: Sequence[Statement]) -> dict[str, Any]:
    figures = [one.figure.text for one in said if one.figure is not None]
    if scene.figure not in figures:
        whole = next((one for one in figures if scene.figure in one), None)
        if whole is None:
            raise CannotBeShown(f"“{scene.figure}” is no number there. {_card('number').only_when}")
        raise CannotBeShown(f"“{scene.figure}” stands there as “{whole}”.")
    return {"figure": scene.figure}


_NO_TRUE_ZERO = frozenset("degree degrees decibel decibels magnitude ph".split())
_LARGEST_RATIO = 50  # beyond this the smaller column could not be seen


_NEAREST = 0.12  # of all the time that a line shows: two dates that are nearer than this have no room for their numbers
_MOST_DATES = 6
_MOST_COLUMNS = 4


def _comparison(scene: ComparisonScene, said: Sequence[Statement]) -> dict[str, Any]:
    return {"items": _sized(scene, said)}


def _chart(scene: ChartScene, said: Sequence[Statement]) -> dict[str, Any]:
    """A line where the numbers are of different dates, and bars where they are of different ones or places."""
    items = _sized(scene, said)
    if not {item.label.casefold() for item in scene.items} <= {one.date.casefold() for one in said}:
        if len(items) <= _MOST_COLUMNS:
            raise CannotBeShown("Two to four numbers stand side by side in a `comparison`. Bars are for five and more.")
        return {"form": "bars", "items": items}
    times = _in_order([item.label for item in scene.items])
    first, last = times[0][0], times[-1][0]
    along = [(begin - first) / (last - first) for begin, _ in times]
    if len(items) > _MOST_DATES:
        raise CannotBeShown(f"A line has room for at most {_MOST_DATES} dates.")
    if min(after - before for before, after in pairwise(along)) < _NEAREST:
        raise CannotBeShown(
            "Two of these dates lie too near each other beside the others to be drawn as far apart as they are."
        )
    return {"form": "line", "items": [item | {"along": at} for item, at in zip(items, along, strict=True)]}


def _sized(scene: ComparisonScene | ChartScene, said: Sequence[Statement]) -> list[dict[str, Any]]:
    """Each number with its label, and how large it is beside the largest one."""
    figures = _side_by_side(scene, said)
    if not figures:
        raise CannotBeShown(f"The words do not set these numbers side by side. {_card(scene.scene).only_when}")
    if not all(one.is_plain for one in figures):
        raise CannotBeShown("Only exact numbers can be drawn as a size, with million or billion written out.")
    counted = {one.counted for one in figures}
    if len(counted) > 1 or not all(counted) or _NO_TRUE_ZERO & set(figures[0].counted.casefold().split()):
        raise CannotBeShown("Each number has to count the same thing, and one that can be drawn as a size.")
    largest, smallest = max(one.value for one in figures), min(one.value for one in figures)
    if smallest <= 0 or largest > _LARGEST_RATIO * smallest:
        raise CannotBeShown("These numbers are too different to be seen beside each other.")
    return [
        {"label": item.label, "figure": item.figure, "share": float(one.value / largest)}
        for item, one in zip(scene.items, figures, strict=True)
    ]


def _side_by_side(scene: ComparisonScene | ChartScene, said: Sequence[Statement]) -> list[Figure]:
    """The figures that are drawn, when the statements that have them are the same in all but who, when or where, and
    they are named by that. Empty when they are not."""
    for by in range(3):
        figures, names, rest = list[Figure](), set[str](), set[tuple[str, ...]]()
        for item in scene.items:
            for one in said:
                of = [one.who, one.date, " ".join(one.places).removeprefix("in ")]
                if one.figure is not None and one.figure.text == item.figure and _is(item.label, of[by]):
                    figures.append(one.figure)
                    names.add(name := of.pop(by))
                    # A year and a month do not last as long.
                    rest.add((one.verb, *of, str(len(name.split())) if by == 1 else ""))
                    break
        if len(figures) == len(names) == len(scene.items) and len(rest) == 1:
            return figures
    return []


def _orbit(scene: OrbitScene, said: Sequence[Statement]) -> dict[str, Any]:
    for one in said:
        if "orbit" in one.verb and _is(scene.traveller, one.who) and _is(scene.centre, one.what):
            traveller, centre = (re.sub(r"^[Tt]he ", "", text) for text in (one.who, one.what))
            if traveller == "Sun" or CENTRE_OF.get(traveller, centre) != centre:
                break
            return {"traveller": scene.traveller, "centre": scene.centre}
    says = f"The words do not say that “{scene.traveller}” orbits “{scene.centre}”."
    raise CannotBeShown(f"{says} {_card('orbit').only_when}")


_CRAFT = "rockets? spacecraft probes? satellites? capsules?".split()
_OF_SPACE = re.compile(rf"\b(?:NASA|ESA|JAXA|ISRO|SpaceX|space|orbit\w*|astronauts?|{'|'.join(CENTRE_OF)})\b")
_THERE = re.compile(rf"(?:to|into|in|at|on) (?:the )?(?:space|orbit|{'|'.join(CENTRE_OF)})")
_FLIES = frozenset(
    "launched launches launch carried carries carry flew flies fly landed built builds reached reaches weighs weighed "
    "tested delivered visited visits orbits orbited".split()
) | {"will orbit", "is orbiting"}


def _object(scene: ObjectScene, said: Sequence[Statement], words: str) -> dict[str, Any]:
    is_chip = re.fullmatch(r"(?:.+ )?(?:AI|computer|graphics|memory) (?:chip|processor)s?", scene.thing) is not None
    craft = re.fullmatch(rf"(?:.+ )?({'|'.join(_CRAFT)})", scene.thing)
    for one in said:
        named = [one.who, one.who.partition(" for ")[2], one.what, one.figure.counted if one.figure else ""]
        if any(_is(scene.thing, name) for name in named):
            if is_chip:
                return {"thing": scene.thing, "form": "chip"}
            # A probe can be an inquiry too, unless it goes there.
            is_one = craft is not None and (craft[1][:5] != "probe" or any(map(_THERE.fullmatch, one.places)))
            if craft is not None and is_one and one.verb in _FLIES and _OF_SPACE.search(words):
                return {"thing": scene.thing, "form": "rocket" if craft[1].startswith("rocket") else "spacecraft"}
    raise CannotBeShown(f"“{scene.thing}” is not surely such a thing there. {_card('object').only_when}")


def _timeline(scene: TimelineScene, said: Sequence[Statement]) -> dict[str, Any]:
    places = []
    for point in scene.points:
        at = next((n for n, one in enumerate(said) if one.date == point.when and point.what in one.happened), None)
        if at is None or said[at].verb not in HAPPENED or at in places:
            raise CannotBeShown(
                f"The words do not say that “{point.what}” happened in “{point.when}”. {_card('timeline').only_when}"
            )
        places.append(at)
    _in_order([point.when for point in scene.points], is_told_so=places == sorted(places))
    return {"points": [{"when": point.when, "what": point.what} for point in scene.points]}


def _in_order(given: Sequence[str], *, is_told_so: bool = True) -> list[tuple[int, int]]:
    """The stretch of each date. Raises CannotBeShown when one begins before the last one has ended."""
    times = [_stretch(one) for one in given]
    if not is_told_so or any(before[1] > after[0] for before, after in pairwise(times)):
        raise CannotBeShown("The dates have to be in their order, there as here, and none within another one.")
    return times


def _stretch(given: str) -> tuple[int, int]:
    """The first day and the day after the last, counted in months of 31 days. Without a year it is no stretch."""
    read = dates(given)
    year, month, day = (read[0].year, read[0].month, read[0].day) if read else (int(given), None, None)
    if year is None:
        raise CannotBeShown(f"“{given}” has no year, so nobody can tell which date comes first.")
    begin = year * 372 + ((month or 1) - 1) * 31 + ((day or 1) - 1)
    return begin, begin + (1 if day else 31 if month else 372)
