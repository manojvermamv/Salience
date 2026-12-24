"""The words that footage is searched with, and how the writer is asked for anything."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from itertools import pairwise
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from salience.studio.bench import SaysNo, Step, Trouble
from salience.studio.contracts import WriterOrder
from salience.studio.production import Production
from salience.studio.writing import SearchWordsAnswer, SearchWordsGiven

_PHRASES, _PHRASE_WORDS = 3, 3
_SMALL_WORDS = frozenset(
    "a an and are as at be being by for from her his in into is it its of on or over some that the their them they "
    "this to under up while who with".split()
)

Task = Literal["script", "same_meaning", "search_words", "shorten"]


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


def names_the_wish(title: str, wanted: str) -> bool:
    """Whether a film's own title shares at least two telling words with what is wished for, in whatever form they have:
    "sewing blankets" and "sews a blanket". One is often chance, and a place or a body says nothing of what is seen."""
    words = _words(wanted)
    # In a sentence a capital means a name, such as that of a place. Where most words have one, it means nothing.
    is_sentence = sum(word[0].isupper() for word in words) <= len(words) / 2
    names = {_stem(word) for word in words[1:] if word[0].isupper() and is_sentence}
    telling = {_stem(word) for word in words if len(word) > 2} - names - _NOT_TELLING
    return len(telling & {_stem(word) for word in _words(title)}) >= 2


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
