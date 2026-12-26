"""The shapes of the writer's work, and what code can check in a script without a model.

Actions, claims, shots and lines are all numbered from 1, so a writer never has to repeat an id.

`check_script` finds numbers and names that a line did not get from the claims it rests on. It cannot see a new fact
told in ordinary words, or a single new name that opens a sentence, since any word has a capital there. Those are for
the writer's `same_meaning` task, which must be asked as well.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
)

from salience.studio.figures import new_dates, new_numbers
from salience.studio.sites import site_named

WORDS_A_SECOND = 2.4
SCENE_FIRST_SECONDS = 2.0  # how long a video that goes straight into the scene shows it before the first word

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
SearchPhrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- script


class ScriptClaim(_Model):
    claim_id: str = Field(min_length=1)
    text: Text
    # Who a line must name when it uses this claim; empty for nobody. Always empty for a writer of scripts, whose lines
    # get the name in front afterwards.
    said_by: str = Field(default="", max_length=200)


LEFT_TO_CODE = (
    "Write only what is told. Who says a claim, and from which month it is, is put in front of its line afterwards, so "
    "never name a source or a month yourself, and do not write that something was said or reported."
)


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
    # How the video begins: a first line that asks something, one that tells a claim, or a shot without a word.
    opening: Literal["question", "fact", "scene"] | None = None
    # The lines of an earlier answer that were hard to listen to, and what was found in them.
    before: tuple[str, ...] = ()
    findings: tuple[str, ...] = ()
    rule: str = LEFT_TO_CODE  # for a writer that takes instructions

    @model_serializer(mode="wrap")
    def only_what_is_wished(self, serialize: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """A writer is told of the opening only when there is a wish for it, and of an earlier answer only after one."""
        given: dict[str, Any] = serialize(self)
        for name in ("opening", "before", "findings"):
            if not given.get(name):
                given.pop(name, None)
        return given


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


# --- pick


class PickGiven(_Model):
    wanted: str = Field(min_length=1, max_length=400)
    descriptions: tuple[Annotated[str, StringConstraints(max_length=300)], ...] = Field(min_length=1, max_length=40)


class PickAnswer(_Model):
    numbers: tuple[int, ...]  # of the descriptions that clearly show what is wanted, counted from 1, the best first


# --- picture_of


class PictureOfGiven(_Model):
    line: Text
    topic: Text
    nth: int = Field(default=1, ge=1, le=4)  # which picture for this line, each of another thing


class PictureOfAnswer(_Model):
    wanted: str = Field(min_length=1, max_length=400)  # one real thing or scene that a camera can take a picture of
    search: tuple[SearchPhrase, ...] = Field(max_length=6)


# --- shorten


class ShortenGiven(_Model):
    line: Text
    max_characters: int = Field(gt=0)


class ShortenAnswer(_Model):
    line: Text


# --- Checking a script


def check_script(given: ScriptGiven, answer: ScriptAnswer, *, finds_names: bool = True) -> tuple[str, ...]:
    """What is wrong with a script, each as a sentence. Empty when it is right.

    `finds_names` is for languages in which a capital means a name. In German every noun has one.
    """
    lines = enumerate(answer.lines, 1)
    return (
        *_shots_wrong(given, answer),
        *(wrong for number, line in lines for wrong in _line_wrong(given, answer, number, line, finds_names)),
        *_order_wrong(answer),
        *_length_wrong(given, answer),
        *opening_wrong(given, answer),
        *_headline_wrong(given, answer, finds_names),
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


def _line_wrong(
    given: ScriptGiven, answer: ScriptAnswer, number: int, line: ScriptLine, finds_names: bool
) -> Iterator[str]:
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
        if not is_said_by(said_by, line.text):
            yield f"Line {number} does not say that this comes from {said_by}."
    known = [given.topic, *(text for claim in claims for text in (claim.text, claim.said_by))]
    for what in _new_in(line.text, known, finds_names):
        yield f"Line {number} has the {what}, which is not in what it rests on."


def _order_wrong(answer: ScriptAnswer) -> Iterator[str]:
    shots = [line.shot for line in answer.lines]
    if shots != sorted(shots):
        yield "The lines do not follow the order of the shots."


def opening_wrong(given: ScriptGiven, answer: ScriptAnswer) -> tuple[str, ...]:
    """Whether the script begins otherwise than was wished."""
    if given.opening is None or not answer.lines:
        return ()
    first = answer.lines[0]
    asks = first.text.rstrip().endswith("?")
    shows_first = (first.shot - 1) * given.seconds / len(answer.shots) >= SCENE_FIRST_SECONDS
    if given.opening == "scene":
        if shows_first:
            return ()
        return (f"No shot of at least {SCENE_FIRST_SECONDS:g} seconds comes before the first word.",)
    if shows_first:
        return ("The scene is shown before the first line is said.",)
    if given.opening == "question" and not asks:
        return ("The first line does not ask a question.",)
    if given.opening == "fact" and (asks or not first.claims):
        return ("The first line does not tell a fact.",)
    return ()


def _length_wrong(given: ScriptGiven, answer: ScriptAnswer) -> Iterator[str]:
    words = sum(len(_words(line.text)) for line in answer.lines)
    room = int(given.seconds * WORDS_A_SECOND)
    if words > room:
        yield f"It has {words} words, and {given.seconds:g} seconds hold {room}."


def _headline_wrong(given: ScriptGiven, answer: ScriptAnswer, finds_names: bool) -> Iterator[str]:
    known = [given.topic, *(text for claim in given.claims for text in (claim.text, claim.said_by))]
    words = [word for word in _words(answer.headline) if word[0].isalpha()]
    title_case = sum(word[0].isupper() for word in words) > len(words) / 2
    for what in _new_in(answer.headline, known, finds_names):
        if not (title_case and what.startswith("name")):
            yield f"The headline has the {what}, which is in no claim."


def _new_in(text: str, known: Iterable[str], finds_names: bool) -> Iterator[str]:
    """The numbers and names in `text` that are nowhere in `known`."""
    known = list(known)
    for number in new_numbers(text, known):
        yield f"number {number}"
    for date in new_dates(text, known):
        yield f"date {date}"
    if not finds_names:
        return
    names = {_plain(word) for source in known for word in _words(source)}
    for name in dict.fromkeys(_names(text)):
        if _plain(name) not in names:
            yield f"name {name}"


# --- Words and names

_WORD = re.compile(r"[^\W_]+(?:['’.-][^\W_]+)*")
_SHORT_FORM = re.compile(r"Mrs?|Ms|Dr|Prof|St|vs|e\.g|i\.e|[A-Z]")  # its full stop ends no sentence
_SENTENCE_END = re.compile(r"[.!?…:;]['\"”’»)\]]*\s*[\s'\"“‘«(\[]*$")


def _words(text: str) -> list[str]:
    """What is spoken between the spaces and dashes; a sign or an emoji alone is no word."""
    return _WORD.findall(text)


def _plain(word: str) -> str:
    """A word as it is compared: without 's and without capitals."""
    return re.sub(r"['’]s?$", "", word).casefold()


_SAYS = (
    r"says?|said|reports?|reported|writes|wrote|warns?|warned|argues?|argued|estimates|estimated|believes?|believed"
    r"|sagt|sagte|dit|dice|disse|diz"
)
_BY = r"according to|laut|selon|d['’]après|según|secondo|segundo"


def source_sentence(speaker: str, in_when: str = "") -> str:
    """Who says it in a sentence of its own, for in front of what is said. In English only."""
    return f"{speaker[:1].upper()}{speaker[1:]} reported this{f' {in_when}' if in_when else ''}. "


def holds_its_source(speaker: str, text: str) -> bool:
    """Whether a text has "according to" before this name. Then nobody else needs to say whose word it is.

    Names are compared as they are written, since "wired networks" are not Wired. That a sentence begins with the name
    is not enough, since "Science shows that ..." need not mean the journal. To name a source twice is a small fault
    beside leaving it out.
    """
    name = _name(speaker)
    found = re.finditer(rf"(?<!\w)(?i:{_BY})\s+{name}(?!\w|['’]s?\b)", text) if name else ()
    return any(_AFTER_A_SOURCE.match(text, one.end()) for one in found)


# What may follow the name of a source: the end, a sign that is not part of a longer name, the month that code puts
# there, or a word for what the source itself put out. Anything else can make it somebody else: "Nvidia critics".
_AFTER_A_SOURCE = re.compile(
    r"\s*$|\s?[,;:!?)\]\"”’»…]|\.(?!\w)|\s[–—(]"
    r"|\s+(?:in|im|en|a|em)\s+\w+(?:\s+de)?(?:\s+\d{4}\b|\s?:)"
    r"|\s+(?:research|data|figures|stud(?:y|ies)|reports?)\b"
)


def without_source_at_end(speaker: str, text: str) -> str | None:
    """The text without ", according to CIO." at its end, or None when it does not end like that."""
    name = _name(speaker)
    found = re.search(rf",\s+(?i:{_BY})\s+{name}\s*\.?\s*$", text) if name else None
    return f"{text[: found.start()]}." if found and found.start() else None


def is_said_by(speaker: str, text: str) -> bool:
    """Whether a line gives this name as the one who says it: with "according to", or as "CIO says: ..." with a colon,
    which leaves no doubt."""
    opening = source_sentence(speaker).removesuffix(". ") if speaker else ""
    if opening and re.match(rf"{re.escape(opening)}(?: in \w+ \d{{4}})?\. \S", text):
        return True
    name = _name(speaker)
    says = rf"^\W*{name}\s+(?:also\s+)?(?:{_SAYS})(?:\s+(?:in|im|en|a|em)\s+\w+(?:\s+de)?(?:\s+\d{{4}})?)?\s?:"
    return holds_its_source(speaker, text) or (bool(name) and re.search(says, text) is not None)


def without_month(speaker: str, in_when: str, text: str) -> str | None:
    """The text without the month in which its source said it, or None when it does not say that. Only a front that
    code writes counts, or "CIO says in May 2026:", both with the colon. Anywhere else, also beside a comma, a month can
    be the date of what happened.

    `in_when` is the month as it is said, such as "in May 2026".
    """
    name = _name(speaker)
    if not name:
        return None
    opening = source_sentence(speaker, in_when)
    if text.startswith(opening):
        return source_sentence(speaker) + text.removeprefix(opening)
    month = rf"(?P<month>\s+{re.escape(in_when)})"
    by = rf"^(?i:{_BY})\s+{name}{month}(?=\s?:)"
    says = rf"^{name}\s+(?:also\s+)?(?:{_SAYS}){month}(?=\s?:)"
    found = re.search(by, text) or re.search(says, text)
    return None if found is None else text[: found.start("month")] + text[found.end("month") :]


def _name(speaker: str) -> str:
    """How a source's name is found in a text."""
    site = site_named(speaker.strip())
    if site:
        # With or without "the website", and with whatever stands before it in the address.
        before = re.escape(speaker.strip().removesuffix(site).strip())
        return rf"(?:(?i:{before})\s+)?(?i:(?:[\w-]+\.)*{re.escape(site)})"
    words = _words(re.sub(r"^[Tt]he\s+", "", speaker.strip()))
    return rf"(?:[Tt]he\s+)?{r'\W+'.join(map(re.escape, words))}" if words else ""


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
