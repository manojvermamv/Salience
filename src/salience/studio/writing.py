"""The shapes of the writer's work, and what code can check in a script without a model.

Actions, claims, shots and lines are all numbered from 1, so a writer never has to repeat an id.

`check_script` finds numbers and names that a line did not get from the claims it rests on. It cannot see a new fact
told in ordinary words, or a single new name that opens a sentence, since any word has a capital there. Those are for
the writer's `same_meaning` task, which must be asked as well.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

WORDS_A_SECOND = 2.4

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
SearchPhrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- script


class ScriptClaim(_Model):
    claim_id: str = Field(min_length=1)
    text: Text
    said_by: str = Field(default="", max_length=200)  # who a line must name when it uses this claim; empty for nobody


class ScriptGiven(_Model):
    topic: Text
    objective: str = Field(max_length=3000)
    audience: str = Field(max_length=600)
    # What must be seen, in order. Each is as long as `ShotOrder.wanted` can be.
    actions: tuple[Annotated[Text, StringConstraints(max_length=400)], ...] = Field(min_length=1, max_length=30)
    claims: tuple[ScriptClaim, ...] = Field(min_length=1, max_length=40)
    seconds: float = Field(gt=0, le=600)
    style: str = Field(default="", max_length=400)
    pace: Literal["calm", "steady", "brisk"] = "steady"


class ScriptLine(_Model):
    text: str = Field(max_length=600)
    claims: tuple[int, ...]  # what it rests on; empty when it states no fact
    shot: int


class ScriptShot(_Model):
    action: int
    wanted: str = Field(min_length=1, max_length=400)  # as `ShotOrder.wanted`
    search: tuple[SearchPhrase, ...] = Field(max_length=6)  # as `ShotOrder.search`


class ScriptAnswer(_Model):
    headline: str = Field(max_length=200)
    lines: tuple[ScriptLine, ...] = Field(min_length=1)
    shots: tuple[ScriptShot, ...] = Field(min_length=1)


# --- same_meaning


class SameMeaningGiven(_Model):
    line: Text
    claims: tuple[Text, ...] = Field(max_length=12)  # the words of the claims the line rests on


class SameMeaningAnswer(_Model):
    adds_nothing: bool
    added: str  # what the line says that no claim does; empty when it adds nothing


# --- search_words


class SearchWordsGiven(_Model):
    wanted: str = Field(min_length=1, max_length=400)
    tried: tuple[str, ...] = Field(default=(), max_length=40)  # phrases that found nothing of use


class SearchWordsAnswer(_Model):
    phrases: tuple[SearchPhrase, ...] = Field(min_length=1, max_length=6)


# --- shorten


class ShortenGiven(_Model):
    line: Text
    max_characters: int = Field(gt=0)


class ShortenAnswer(_Model):
    line: Text


# --- Checking a script


def check_script(given: ScriptGiven, answer: ScriptAnswer) -> tuple[str, ...]:
    """What is wrong with a script, each as a sentence. Empty when it is right."""
    return (
        *_shots_wrong(given, answer),
        *(wrong for number, line in enumerate(answer.lines, 1) for wrong in _line_wrong(given, answer, number, line)),
        *_order_wrong(answer),
        *_length_wrong(given, answer),
        *_headline_wrong(given, answer),
    )


def _shots_wrong(given: ScriptGiven, answer: ScriptAnswer) -> Iterator[str]:
    shown = [shot.action for shot in answer.shots]
    known = range(1, len(given.actions) + 1)
    for number, action in enumerate(shown, 1):
        if action not in known:
            yield f"Shot {number} shows action {action}, but there are only {len(known)} actions."
    for action in known:
        if action not in shown:
            yield f"No shot shows action {action}."
    if shown != sorted(shown):
        yield "The shots do not show the actions in order."


def _line_wrong(given: ScriptGiven, answer: ScriptAnswer, number: int, line: ScriptLine) -> Iterator[str]:
    if not _words(line.text):
        yield f"Line {number} has no words."
    if not 1 <= line.shot <= len(answer.shots):
        yield f"Line {number} is spoken over shot {line.shot}, but there are only {len(answer.shots)} shots."
    claims = []
    for claim in line.claims:
        if 1 <= claim <= len(given.claims):
            claims.append(given.claims[claim - 1])
        else:
            yield f"Line {number} rests on claim {claim}, but there are only {len(given.claims)} claims."
    for said_by in dict.fromkeys(claim.said_by for claim in claims if claim.said_by):
        if not _names_in(said_by) <= _names_in(line.text):
            yield f"Line {number} does not say that this comes from {said_by}."
    known = [given.topic, *(text for claim in claims for text in (claim.text, claim.said_by))]
    for what in _new_in(line.text, known):
        yield f"Line {number} has the {what}, which is not in what it rests on."


def _order_wrong(answer: ScriptAnswer) -> Iterator[str]:
    shots = [line.shot for line in answer.lines]
    if shots != sorted(shots):
        yield "The lines do not follow the order of the shots."


def _length_wrong(given: ScriptGiven, answer: ScriptAnswer) -> Iterator[str]:
    words = sum(len(_words(line.text)) for line in answer.lines)
    room = int(given.seconds * WORDS_A_SECOND)
    if words > room:
        yield f"It has {words} words, and {given.seconds:g} seconds hold {room}."


def _headline_wrong(given: ScriptGiven, answer: ScriptAnswer) -> Iterator[str]:
    known = [given.topic, *(text for claim in given.claims for text in (claim.text, claim.said_by))]
    words = [word for word in _words(answer.headline) if word[0].isalpha()]
    title_case = sum(word[0].isupper() for word in words) > len(words) / 2
    for what in _new_in(answer.headline, known):
        if not (title_case and what.startswith("name")):
            yield f"The headline has the {what}, which is in no claim."


def _new_in(text: str, known: Iterable[str]) -> Iterator[str]:
    """The numbers and names in `text` that are nowhere in `known`."""
    known = list(known)
    numbers = {number for source in known for number in _numbers(source)}
    for number in dict.fromkeys(_numbers(text)):
        if number not in numbers:
            yield f"number {number:f}"
    names = {_plain(word) for source in known for word in _words(source)}
    for name in dict.fromkeys(_names(text)):
        if _plain(name) not in names:
            yield f"name {name}"


# --- Words, names and numbers

_WORD = re.compile(r"[^\W_]+(?:['’.-][^\W_]+)*")
_SHORT_FORM = re.compile(r"Mrs?|Ms|Dr|Prof|St|vs|e\.g|i\.e|[A-Z]")  # its full stop ends no sentence
_SENTENCE_END = re.compile(r"[.!?…:;]['\"”’»)\]]*\s*[\s'\"“‘«(\[]*$")


def _words(text: str) -> list[str]:
    """What is spoken between the spaces and dashes; a sign or an emoji alone is no word."""
    return _WORD.findall(text)


def _plain(word: str) -> str:
    """A word as it is compared: without 's and without capitals."""
    return re.sub(r"['’]s?$", "", word).casefold()


def _names_in(text: str) -> set[str]:
    return {_plain(word) for word in _words(text)}


def _names(text: str) -> Iterator[str]:
    """Words with a capital that they do not have only because they open a sentence."""
    before: re.Match[str] | None = None
    for match in _WORD.finditer(text):
        word = re.sub(r"['’][^\W_]*$", "", match.group())
        opens = before is None or (
            _SENTENCE_END.search(text[before.end() : match.start()]) and not _SHORT_FORM.fullmatch(before.group())
        )
        before = match
        if any(letter.isupper() for letter in (word[1:] if opens else word)) and word != "I":
            yield word


_SMALL = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
} | {word: 10 * tens for tens, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALES = {"dozen": 12, "hundred": 100, "thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12}
_WHOLE = {"half": Decimal("0.5"), "twice": Decimal(2), "double": Decimal(2), "triple": Decimal(3)}
_FIGURE = r"\d{1,3}(?:[,\u00a0\u202f ]\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?"
_NUMBER_PART = re.compile(rf"(?P<figure>{_FIGURE})|(?P<word>[^\W\d_]+)|(?P<gap>[\s\u00a0-]+)|.", re.DOTALL)


def _numbers(text: str) -> list[Decimal]:
    """Every number in a text by its value, so "2,000", "2000" and "two thousand" are the same.

    "One" alone is left out, since it mostly stands for a thing: "a faulty one". Words are read in English only.
    """
    found: list[Decimal] = []
    closed = Decimal(0)  # the "two thousand" of "two thousand and twenty five"
    open_part: Decimal | None = None  # the "twenty" of it, that a "five" can still join
    said: list[str] = []  # the words of the number being read

    def end() -> None:
        nonlocal closed, open_part
        if said and said != ["one"]:
            found.append((closed + (open_part or 0)).normalize())
        closed, open_part = Decimal(0), None
        said.clear()

    for match in _NUMBER_PART.finditer(text):
        if match["gap"]:
            continue
        word = (match["word"] or "").casefold()
        scale = _SCALES.get(word.removesuffix("s"))
        if match["figure"]:
            end()
            open_part = Decimal(re.sub(r"[,\u00a0\u202f ]", "", match["figure"]))
        elif word in _SMALL:
            if open_part is not None and not _joins(open_part, _SMALL[word]):
                end()
            open_part = (open_part or 0) + Decimal(_SMALL[word])
        elif scale is not None:
            scaled = (1 if open_part is None else open_part) * Decimal(scale)
            if scale < 1000:
                open_part = scaled
            else:
                closed, open_part = closed + scaled, None
        elif word in _WHOLE:
            end()
            found.append(_WHOLE[word])
            continue
        elif word == "and" and said:
            continue
        else:
            end()
            continue
        said.append(word or match["figure"])
    end()
    return found


def _joins(part: Decimal, more: int) -> bool:
    """Whether "twenty" and "five", or "two hundred" and "forty", are one number."""
    return part > 0 and (part % 100 == 0 or (more < 10 and part % 10 == 0 and part % 100 >= 20))
