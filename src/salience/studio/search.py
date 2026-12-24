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


def shortened(text: str, most: int) -> str:
    """At most so many characters, ending with a whole word."""
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most + 1].rsplit(" ", 1)[0][:most]
