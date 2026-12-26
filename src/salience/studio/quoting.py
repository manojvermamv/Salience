"""Reads a plain statement whole, from its first word to its last, or not at all.

A scene shows single numbers and names large, and what they mean hangs on every word around them: "failed to sell",
"a rival of", "up to". Such words cannot be listed. So this knows a few plain ways to say something, and what is said
in any other way is not read. Then the words are shown whole, as on every other graphic. It reads English only.

    [In DATE,] WHO VERB [WHAT | FIGURE] [in|on|at|from|to|into|for DATE or PLACE]
    WHO rose|fell from FIGURE in YEAR to FIGURE in YEAR
    WHO orbits|orbited|will orbit BODY [in DATE]

Several can be joined with "and", "while" or a comma, and may then leave out who, or who and the verb.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from fractions import Fraction

from salience.research.reserve_marks import SMALL_WORDS
from salience.studio.figures import NUMBER_WORDS, numbers


def _any(words: Iterable[str]) -> str:
    return rf"(?:{'|'.join(sorted(map(re.escape, words), key=lambda word: (-len(word), word)))})"


# What orbits what. Everything else is a thing that somebody made, or nothing that a globe may stand for.
PLANETS = frozenset("Mercury Venus Earth Mars Jupiter Saturn Uranus Neptune Pluto Ceres Vesta Bennu Ryugu Eros".split())
MOONS = {
    "Moon": "Earth", "Phobos": "Mars", "Deimos": "Mars", "Io": "Jupiter", "Europa": "Jupiter", "Ganymede": "Jupiter",
    "Callisto": "Jupiter", "Titan": "Saturn", "Enceladus": "Saturn", "Mimas": "Saturn", "Rhea": "Saturn",
    "Titania": "Uranus", "Miranda": "Uranus", "Triton": "Neptune", "Charon": "Pluto",
}  # fmt: skip
CENTRE_OF = MOONS | dict.fromkeys(PLANETS, "Sun")
_BODY = rf"(?:the )?{_any({*CENTRE_OF, 'Sun'})}"

UP, DOWN = frozenset("rose grew increased climbed".split()), frozenset("fell dropped declined decreased".split())
HAPPENED = frozenset(
    "opened closed launched landed started began ended arrived flew completed reached built sold made carried visited "
    "tested delivered".split()
)
_VERBS = HAPPENED | frozenset(
    "has have had owns own owned sells sell makes make builds build reaches reach carries carry completes complete "
    "costs cost weighs weigh weighed employs employ employed uses use used produces produce produced "
    "covers cover covered "
    "spends spend spent contains contain contained holds hold held measures measured spans spanned earns earned checks "
    "check checked serves serve served cuts cut runs run ran launches opens flies fly delivers visits".split()
)
# Things that can have a word before them that says which one: "the robot arm". Behind the verb any word will do.
_THINGS = _any(
    word + ending
    for word in "company firm plant factory market industry rocket spacecraft probe satellite capsule telescope "
    "helicopter rover lander mission robot arm machine computer chip processor sensor camera phone car truck ship "
    "plane train bridge tower tunnel station building hall city country team school hospital farm "
    "bank shop store".split()
    for ending in ("", "s")
)
# What a number can simply be: "The price is 60 dollars". A goal, a limit or a guess is none of them.
_MEASURES = _any(
    "sales revenue price cost length height width depth weight mass distance speed age population budget total".split()
)
_ADJECTIVES = "long|tall|high|wide|deep|old|heavy|thick|away"

_SMALL = frozenset(SMALL_WORDS["en"].split()) - {"people", "year"}  # they turn what stands beside them
# At the start every word has a large letter, so "Imagine Acme" looks like a name of two words. Only behind one of these
# is it surely one, or behind an article.
_OPEN_A_NAME = frozenset("NASA ESA JAXA ISRO SpaceX Falcon Artemis New United".split()) | CENTRE_OF.keys()
_NOBODY = frozenset("nobody none nothing neither few zero never almost".split())
_LOW = rf"(?!{_any(_SMALL | _NOBODY)}\b)[a-z][a-z-]*(?<!ly)"
_CAPITAL = r"(?:[A-Z][\w'’&-]*|[a-z]+[A-Z]\w*)"
_NAME = rf"{_CAPITAL}(?: (?:{_CAPITAL}|\d{{1,3}}(?! (?:{'|'.join(('thousand', 'million', 'billion', 'trillion'))}))))*"
_SAYS_WHICH = r"(?:the|a|an|its|their|our|his|her)"
_ANY_CASE = r"(?:The|A|An|Its|Their|Our|His|Her|This|the|a|an|its|their|our|his|her|this)"
_THING = rf"(?:(?:{_CAPITAL}['’]s )?(?:{_NAME} )?(?:{_LOW} )?{_THINGS})"
_WHERE = rf"(?: (?:in|of|for|at) (?:the )?(?:AI chips|{_NAME}|{_THINGS}))?"
_WHO = (
    rf"(?:It|it|They|they|He|he|She|she|We|we|(?:{_ANY_CASE} {_THING}|{_CAPITAL}['’]s {_THING}|{_NAME}(?: {_THINGS})?"
    rf"|(?:The|Its|Their|Our|A|the|its|their|our|a) (?:{_NAME}|{_LOW})|{_THINGS}){_WHERE})"
)
_MEASURED = rf"(?:(?:{_ANY_CASE} |{_CAPITAL}['’]s )?(?i:{_MEASURES}){_WHERE})"

_MONTH = "(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_YEAR = r"(?:1[5-9]|20)\d\d(?![\d,.]\d)"
DATE = rf"(?:(?:\d{{1,2}} )?{_MONTH}(?: \d{{1,2}},?)?(?: {_YEAR})?|{_YEAR})"
_PREPOSITION = "(?:in|on|at|from|to|into|for|since)"
_BEHIND = rf"(?: {_PREPOSITION} (?:{DATE}|{_BODY}|space|orbit|(?:the )?{_THINGS}|{_NAME}))"

_SCALE = r"(?:thousand|million|billion|trillion)"
# With a scale that is stuck to it, too.
_DIGITS = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?(?:%|[kKmM]|[bBtTmM][nN])?(?![\w,.]*\d)"
_SPELLED = rf"(?:{_any(NUMBER_WORDS)})(?:-{_any(NUMBER_WORDS)})?"
_HEDGE = (
    "(?:more than|less than|fewer than|at least|at most|up to|about|around|nearly|almost|over|under|roughly|only|just)"
)
_COUNTED = rf"(?!{_any(_SMALL)}\b)[A-Za-z][\w-]*"
_FIGURE = (
    rf"(?:{_HEDGE} )?(?:[$€£]?{_DIGITS}|{_SPELLED})(?: {_SCALE})?(?: {_COUNTED}){{0,3}}"
    rf"(?: of(?: (?:the|its|their|all))?(?: {_COUNTED}){{1,3}})?(?: (?:per|a|an) {_COUNTED})?"
)
_CHANGE = rf"{_any(UP | DOWN)} by"  # so much a part of the figure that it is quoted with it: "rose by 12%"
_FIGURE_PARTS = re.compile(
    rf"(?P<hedge>(?:{_CHANGE} )?(?:{_HEDGE} )?)(?P<sign>[$€£]?)"
    rf"(?P<number>(?:{_DIGITS}|{_SPELLED})(?: {_SCALE})?)(?P<counted>.*)"
)
_WHAT = rf"(?:it|(?:{_SAYS_WHICH} )?(?:{_NAME}(?: {_THINGS})?|(?:{_NAME} )?(?:{_LOW} )?{_THINGS}|{_LOW}))"

_CLAUSES = tuple(
    re.compile(rf"(?:[Ii]n (?P<front>{DATE}) )?{shape}")
    for shape in (
        rf"(?P<who>{_WHO}) (?P<verb>{_any(UP | DOWN)}) from (?P<figure>{_FIGURE}) in (?P<year>{_YEAR})"
        rf" to (?P<then>{_FIGURE}) in (?P<later>{_YEAR})",
        rf"(?P<who>{_WHO}) (?P<verb>orbits|orbited|will orbit|is orbiting) (?P<body>{_BODY})(?P<rest>{_BEHIND}?)",
        rf"(?P<who>{_WHO}) (?=(?P<verb>\w+))(?P<figure>{_CHANGE} {_FIGURE})(?P<rest>{_BEHIND}*)",
        rf"(?P<who>{_WHO}) (?P<verb>learned to {_LOW}) in (?P<figure>{_FIGURE})",
        rf"(?P<who>It) (?P<verb>took)(?: the {_THINGS})? (?P<figure>{_FIGURE}) to learn to {_LOW}",
        rf"(?P<who>{_WHO}) (?P<verb>spent) (?P<figure>{_FIGURE}) on (?:it|(?:{_LOW} )?{_LOW})(?P<rest>{_BEHIND}*)",
        rf"(?P<who>{_MEASURED}) (?P<verb>is|was|are|were) (?P<figure>{_FIGURE})(?P<rest>{_BEHIND}*)",
        rf"(?P<who>{_WHO}) (?P<verb>is|was|are|were) (?P<figure>{_FIGURE} (?:{_ADJECTIVES}))",
        rf"(?:(?P<who>{_WHO}) )?(?P<verb>{_any(_VERBS)}) (?P<figure>{_FIGURE})(?P<rest>{_BEHIND}*)",
        rf"(?:(?P<who>{_WHO}) )?(?P<verb>{_any(_VERBS)})(?: (?P<what>{_WHAT}))?(?P<rest>{_BEHIND}*)",
        rf"(?P<figure>{_FIGURE})(?P<rest>{_BEHIND}+)",
    )
)
# Behind a year a comma joins too, when a number follows: "20 cars in 2022, 35 cars in 2023".
_JOINED = re.compile(
    r"(?<!\d),(?: and| while)? |(?<=[A-Za-z%]),(?: and| while)? "
    r"|(?:(?<= in 20\d\d)|(?<= in 1[5-9]\d\d)),(?: and)? (?=[$€£]?\d)| and | while "
)
_BEHIND_PARTS = re.compile(rf"(?:in|on) (?P<date>{DATE})(?= |$)|(?P<place>\w+ .+?)(?= {_PREPOSITION} |$)")


@dataclass(frozen=True)
class Figure:
    """A number with everything that belongs to it, as `text` has it."""

    text: str
    value: Fraction
    counted: str  # what there are so many of, with the sign of a currency
    is_plain: bool  # an exact amount with its scale written out: neither "nearly 60" nor "60bn"


@dataclass(frozen=True)
class Statement:
    """One thing that is said, in which every word was understood."""

    text: str
    who: str
    verb: str
    figure: Figure | None = None
    what: str = ""
    places: tuple[str, ...] = ()  # each with the word before it: "in Leeds"
    date: str = ""

    @property
    def happened(self) -> tuple[str, str]:
        """What is said without its date, with and without who."""
        plain = re.sub(rf"^[Ii]n {DATE} |(?: (?:in|on|at) {DATE})$", "", self.text)
        return plain, plain.removeprefix(f"{self.who} ")


def statements(text: str) -> list[Statement]:
    """All that is said, in order. Empty when there is a word in it that does not belong to one of the shapes."""
    found: list[Statement] = []
    for sentence in re.split(r"(?<=[a-z\d%]\.) (?=[A-Z])", text):
        last: Statement | None = None
        # "In 2024, it opened": the comma joins nothing.
        sentence = re.sub(rf"^(In {DATE}), ", r"\1 ", sentence.removesuffix("."))
        for clause in _JOINED.split(sentence):
            read = _read(clause, last)
            if not read or (last is None and not _is_somebody(read[0].who)):
                return []
            found += read
            last = read[-1]
    return found


def _read(clause: str, last: Statement | None) -> list[Statement]:
    for shape in _CLAUSES:
        match = shape.fullmatch(clause)
        if match is None:
            continue
        parts = match.groupdict()
        who, verb = parts.get("who") or (last.who if last else ""), parts.get("verb") or (last.verb if last else "")
        behind = list(_BEHIND_PARTS.finditer((parts.get("rest") or "").strip()))
        dates = [one["date"] for one in behind if one["date"]] + ([parts["front"]] if parts.get("front") else [])
        if not who or not verb or len(dates) > 1:
            return []
        figures = [figure(parts[name]) for name in ("figure", "then") if parts.get(name)]
        if None in figures:
            return []
        said = Statement(
            clause, who, verb, figures[0] if figures else None, parts.get("what") or parts.get("body") or "",
            tuple(one["place"] for one in behind if one["place"]), dates[0] if dates else "",
        )  # fmt: skip
        if said.figure is not None and figures[1:] and figures[1] is not None:
            if (figures[1].value > said.figure.value) != (verb in UP):
                return []
            return [replace(said, date=parts["year"]), replace(said, figure=figures[1], date=parts["later"])]
        return [said]
    return []


def _is_somebody(who: str) -> bool:
    """Whether the first words of a sentence name somebody, and do not only look so because of the large letter."""
    first, *more = re.split(r" (?:in|of|for|at) ", who)[0].split()
    if re.fullmatch(rf"{_ANY_CASE}|(?i:it|they|he|she|we)", first):
        return True
    if not more:
        return first.casefold() not in _SMALL | _NOBODY
    is_owner = re.fullmatch(rf"{_CAPITAL}['’]s", first) is not None and not re.search("[A-Z]", " ".join(more))
    return first.removesuffix("'s").removesuffix("’s") in _OPEN_A_NAME or is_owner


def figure(text: str) -> Figure | None:
    """A whole figure by its parts, or None when it does not have exactly one number."""
    parts, read = _FIGURE_PARTS.fullmatch(text), numbers(text)
    if parts is None or len(read) != 1:
        return None
    is_plain = not parts["hedge"] and re.search(r"\d[A-Za-z]", parts["number"]) is None
    unit = parts["sign"] + ("%" if "%" in parts["number"] else "")
    return Figure(text, read[0].value, f"{unit}{parts['counted']}".strip(), is_plain)
