"""The shapes of the writer's work, and what code can check in a script without a model.

Actions, claims, shots and lines are all numbered from 1, so a writer never has to repeat an id.

`check_script` finds numbers and names that a line did not get from the claims it rests on. It cannot see a new fact
told in ordinary words, or a single new name that opens a sentence, since any word has a capital there. Those are for
the writer's `same_meaning` task, which must be asked as well.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from salience.studio.figures import new_numbers

WORDS_A_SECOND = 2.4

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
    rule: str = LEFT_TO_CODE  # for a writer that takes instructions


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
        if not _is_said_by(said_by, line.text):
            yield f"Line {number} does not say that this comes from {said_by}."
    known = [given.topic, *(text for claim in claims for text in (claim.text, claim.said_by))]
    for what in _new_in(line.text, known, finds_names):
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
    r"|(?:announced|claims?|claimed|found|finds?|states?|stated|told|confirmed|explained|shows?|showed) that"
    r"|sagt|sagte|dit|dice|disse|diz"
)
_BY = r"according to|laut|selon|d['’]après|según|secondo|segundo"


# Sources whose names are ordinary words too. At the start of a sentence such a word has a capital in any case, so
# "Science shows that ..." names nobody.
_ORDINARY = frozenset(
    "ars atlantic billboard bild business capital conversation edge entrepreneur esquire express focus forbes fortune "
    "guardian health hill independent information insider journal life local mail make mashable mirror money monde "
    "mundo nature news observer outside país paper people point politico post press punch quartz science sciences "
    "scientists slate spiegel standard stern sun technology telegraph time times tribune variety verge vogue "
    "wallpaper week welt wire wired zeit".split()
)


def _is_said_by(speaker: str, text: str) -> bool:
    """Whether a text plainly gives this name as the one who says it, in one of two forms: it begins with the name and
    a word for saying, or has "according to" before the name.

    Names are compared as they are written, since "wired networks" are not Wired. Anything else that looks like it can
    be about somebody else, and to name a source twice is a small fault beside leaving it out.
    """
    return any(re.search(form, text) for form in _ways_to_name(speaker))


def _ways_to_name(speaker: str) -> tuple[str, ...]:
    words = _words(re.sub(r"^[Tt]he\s+", "", speaker.strip()))
    if not words:
        return ()
    name = rf"(?:[Tt]he\s+)?{r'\W+'.join(map(re.escape, words))}"
    by = rf"(?<!\w)(?i:{_BY})\s+{name}(?!\w|['’]s?\b)"
    # Letters that no ordinary word has at the start of a sentence, such as in "CIO" and "TIME", make it a name.
    is_ordinary = len(words) == 1 and words[0].casefold() in _ORDINARY and words[0][1:].islower()
    return (by,) if is_ordinary else (by, rf"^\W*{name}\s+(?:also\s+)?(?:{_SAYS})(?!\w)")


def without_month(speaker: str, when: str, in_when: str, text: str) -> str | None:
    """The text without the month from which its source's words are, or None when it does not say that: beside who says
    it, or for a claim of nobody's at the very start. Anywhere else a month is the date of what happened.

    `in_when` is the month as it is said, such as "in May 2026".
    """
    month = rf"(?i:{re.escape(in_when.removesuffix(when))}){re.escape(when)}(?!\w)"
    if not speaker:
        return _opened(text, re.match(rf"^\W*{month}\s*[,:]?\s*", text))
    for form in _ways_to_name(speaker):
        if beside := re.search(rf"(?:{form})(?P<month>,?\s+{month})", text):
            return text[: beside.start("month")] + text[beside.end("month") :]
        bare = form.removeprefix(r"^\W*")
        if re.match(rf"^\W*{month}\s*[,:]?\s*{bare}", text):
            return _opened(text, re.match(rf"^\W*{month}\s*[,:]?\s*", text))
    return None


def _opened(text: str, front: re.Match[str] | None) -> str | None:
    """What follows the front, as a sentence of its own."""
    return None if front is None else text[front.end() :][:1].upper() + text[front.end() + 1 :]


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
