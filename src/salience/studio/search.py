"""The words that footage is searched with, and how the writer is asked for anything."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from salience.studio.bench import Held, SaysNo, Step, Trouble
from salience.studio.contracts import WriterOrder
from salience.studio.production import Production
from salience.studio.writing import PickAnswer, PickGiven, SearchWordsAnswer, SearchWordsGiven

_PHRASES, _PHRASE_WORDS = 3, 3
_SMALL_WORDS = frozenset(
    "a an and are as at be being by for from her his in into is it its of on or over some that the their them they "
    "this to under up while who with".split()
)

Task = Literal["script", "same_meaning", "search_words", "shorten", "pick", "picture_of"]


async def ask_writer[Answer: BaseModel](
    step: Step, video: Production, task: Task, given: BaseModel, shape: type[Answer], folder: Path
) -> Answer:
    order = WriterOrder(task=task, given=given.model_dump(mode="json"), language=video.intent.language)
    job = await step.ask(order, video.settings, folder)
    try:
        return shape.model_validate(job.answer)
    except ValidationError:
        raise SaysNo("The writer gave an answer that could not be understood.") from None


async def search_words(
    step: Step, video: Production, wanted: str, tried: Collection[str], folder: Path
) -> tuple[str, ...]:
    """New words to search footage with. Empty when there are none that were not tried. One word alone is only ever
    searched for when the wish itself has no other."""
    given = SearchWordsGiven(wanted=wanted, tried=tuple(tried)[:40])
    phrases: tuple[str, ...] = ()
    try:
        phrases = tidy((await ask_writer(step, video, "search_words", given, SearchWordsAnswer, folder)).phrases, tried)
    except Trouble:
        pass  # the wish's own words will do
    words = _words(wanted)
    if len(words) == 1 and not tried:
        return phrases or tuple(words)
    return phrases or tidy([" ".join(pair) for pair in pairwise(words)], tried)


_PICKED_FROM = 24  # descriptions in one question


async def pick(step: Step, video: Production, wanted: str, descriptions: Sequence[str]) -> list[int]:
    """The places, from 0, of the descriptions that show what is wanted, the best first. It only says where to look: what
    is picked is proved by its pictures. A small model picks something also when nothing fits, so each has to share a
    telling word with the wish where that can be compared."""
    found: list[int] = []
    many = range(0, len(descriptions), _PICKED_FROM)
    async with step.scratch() as folder:
        try:
            for first in many:
                some = [text[:300] for text in descriptions[first : first + _PICKED_FROM]]
                given = PickGiven(wanted=wanted[:400], descriptions=tuple(some))
                answer = await ask_writer(step, video, "pick", given, PickAnswer, folder)
                found += [first + number - 1 for number in answer.numbers if 1 <= number <= len(some)]
        except (Trouble, Held):
            found = list(range(len(descriptions)))  # no writer here can tell, so the words alone decide
    if video.intent.language.casefold().startswith("en") and _telling(wanted):  # what is seen is told in English
        found = [at for at in found if shared(descriptions[at], wanted)]
    if len(many) > 1 or not found:
        # The best of each question stand beside each other, so words decide between them.
        found.sort(key=lambda at: -shared(descriptions[at], wanted))
    return list(dict.fromkeys(found))


def shared(text: str, wanted: str) -> int:
    """How many telling words two texts share, in whatever form they have."""
    return len(_telling(wanted) & {_stem(word) for word in _words(text)})


def much_the_same(one: str, other: str) -> bool:
    """Whether two sentences tell nearly the same, as two papers do of one event."""
    mine, its = _telling(one), _telling(other)
    least = min(len(mine), len(its))
    return least >= _ENOUGH_TO_TELL and len(mine & its) >= _ALIKE * least


def _telling(text: str) -> set[str]:
    return {_stem(word) for word in _words(text) if len(word) > 2} - _NOT_TELLING


def tidy(phrases: Iterable[str], tried: Collection[str] = ()) -> tuple[str, ...]:
    """At most three phrases of two or three words. A source wants all words to match, so a long one finds nothing. One
    word alone finds what has nothing to do with the wish: "works" brought films of a space station."""
    known = {phrase.casefold() for phrase in tried}
    kept: dict[str, str] = {}
    for phrase in phrases:
        short = " ".join(phrase.split()[:_PHRASE_WORDS])[:80].strip()
        if " " in short and short.casefold() not in known:
            kept.setdefault(short.casefold(), short)
    return tuple(kept.values())[:_PHRASES]


def without_last_words(phrases: Iterable[str], tried: Collection[str] = ()) -> tuple[str, ...]:
    """The same phrases, each with its last word left out. Phrases of two words cannot be made any wider."""
    return tidy([phrase.rsplit(" ", 1)[0] for phrase in phrases], tried)


def _words(wanted: str) -> list[str]:
    return [word for word in re.findall(r"[^\W\d_]+", wanted) if word.casefold() not in _SMALL_WORDS]


def _stem(word: str) -> str:
    """An English word without its ending: "sew" of "sewing", "sews" and "sewed"."""
    word = word.casefold()
    for ending in ("ing", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) > 2:
            word = word.removesuffix(ending)
            break
    word = word.removesuffix("e")
    return word[:-1] if len(word) > 3 and word[-1] == word[-2] else word


# Words that many titles have, whatever is seen, and places and bodies that are not always written as names.
_ENOUGH_TO_TELL = 4  # telling words; fewer are alike by chance
_ALIKE = 0.6  # of the telling words of the shorter one
_NOT_TELLING = frozenset(
    _stem(word)
    for word in (
        "person people man men woman women someone somebody work working video film footage clip scene shot show "
        "close view wide aerial new look make use first world nasa esa jaxa jpl iss space earth moon mars"
    ).split()
)


def shortened(text: str, most: int) -> str:
    """At most so many characters, ending with a whole word."""
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most + 1].rsplit(" ", 1)[0][:most]
