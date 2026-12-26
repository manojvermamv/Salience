"""What makes the lines of a script hard to listen to, as far as code can tell without a model.

Each finding is a sentence that a writer can act on, and names its line, counted from 1. None is about facts: whether a
line says what its claims say is checked elsewhere, and a line may be right and still be hard to listen to.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Sequence

# Whoever listens decides within about three seconds, which hold seven or eight words. A sentence that is a little longer
# has said by then what it is about.
LONGEST_HOOK = 10
LONGEST_BREATH = 20  # words in one sentence, about eight seconds
FASTEST, SLOWEST = 170, 110  # words a minute; 140 to 160 are comfortable
# Fewer sentences than these can be alike by chance. More that differ by no more than two words, or a fifth, sound flat.
_ENOUGH_SENTENCES = 4
_ALIKE_WORDS, _ALIKE_PART = 2, 0.2

# What sounds like a machine or an advert, in English. Only whole phrases that a plain fact does not need.
_STOCK_PHRASES = (
    "game changer", "in today's world", "fast paced world", "in this day and age", "let's dive", "deep dive", "buckle up",
    "imagine a world", "little did they know", "the future is here", "to the next level", "look no further",
    "you won't believe", "will blow your mind", "here's the thing", "at the end of the day", "did you know", "in conclusion",
    "stay tuned", "hey guys", "welcome back", "like and subscribe", "smash that like", "don't forget to", "without further ado",
)  # fmt: skip
_STOCK = re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, _STOCK_PHRASES))})(?!\w)")
# Hindi in Latin letters, by common words that are not English ones. A voice reads them as if they were English.
_LATIN_HINDI = frozenset(
    "hai hain nahi nahin kya kyun kyon aur mein bhi yeh woh kuch bahut accha acha matlab yaar bhai lekin kaise tha thi raha "
    "rahi rahe karo karna toh abhi mera meri mujhe tum aap apna apne kaun kahan suno arre".split()
)

_ENDS = re.compile(r"[.!?…।॥][\"'”’»)\]]*$")
_SHORT_FORM = re.compile(r"[\"'“‘«(\[]*(?:Mrs?|Ms|Dr|Prof|St|vs|e\.g|i\.e|(?:[A-Z]\.)*[A-Z])\.")  # ends no sentence


def findings(
    lines: Sequence[str],
    language: str,
    seconds: float | None = None,
    *,
    longest_line: int | None = None,
    has_more: bool = False,
    passed_over: Collection[int] = (),
) -> tuple[str, ...]:
    """What a writer should change in these lines. Empty when they are easy to listen to.

    Without `seconds` the pace is not looked at. That it is slow counts only when the writer `has_more` to tell, since a
    video ends soon after its last word. With `longest_line` a whole line may have so many words, and not each sentence
    of it. The lines `passed_over` are ones that the writer cannot change.
    """
    spoken = {number: _sentences(line) for number, line in enumerate(lines, 1)}
    mine = {number: sentences for number, sentences in spoken.items() if sentences and number not in passed_over}
    found: list[str] = []
    for number, sentences in mine.items():
        found += _too_long(number, sentences, longest_line)
        found += _wrong_words(number, lines[number - 1], language.casefold())
    if not mine:
        return ()
    found += _flat(mine)
    if seconds is not None:
        found += _pace(sum(sum(one) for one in spoken.values()), len(lines), seconds, has_more)
    return tuple(found)


def _too_long(number: int, sentences: Sequence[int], longest_line: int | None) -> Iterator[str]:
    if number == 1 and sentences[0] > LONGEST_HOOK:
        yield (
            f"Line 1 opens with {sentences[0]} words in one sentence: say in at most {LONGEST_HOOK} what this is about, "
            "so that people stay."
        )
    elif longest_line is None and max(sentences) > LONGEST_BREATH:
        yield (
            f"Line {number} has a sentence of {max(sentences)} words, too long for one breath: "
            f"use at most {LONGEST_BREATH}, or make two of it."
        )
    if longest_line is not None and sum(sentences) > longest_line:
        yield f"Line {number} has {sum(sentences)} words: use at most {longest_line}."


def _wrong_words(number: int, line: str, language: str) -> Iterator[str]:
    if _is(language, "en"):
        plain = re.sub(r"[\s-]+", " ", line.replace("’", "'")).casefold()
        if stock := dict.fromkeys(_STOCK.findall(plain)):
            yield f"Line {number} has the stock phrase {' and '.join(f'“{one}”' for one in stock)}: say it plainly, or leave it out."
    if _is(language, "hi"):
        latin = [word for word in re.findall(r"[A-Za-z]+", line) if word.casefold() in _LATIN_HINDI]
        if latin:
            yield (
                f"Line {number} has Hindi in Latin letters ({', '.join(dict.fromkeys(latin))}): "
                "write Hindi words in Devanagari, and only English ones in Latin letters."
            )


def _flat(spoken: dict[int, list[int]]) -> Iterator[str]:
    lengths = [length for sentences in spoken.values() for length in sentences]
    shortest, longest = min(lengths), max(lengths)
    if len(lengths) >= _ENOUGH_SENTENCES and longest - shortest <= max(_ALIKE_WORDS, _ALIKE_PART * longest):
        yield (
            f"{_lines(min(spoken), max(spoken))} sentences of about the same length, {shortest} to {longest} words, which "
            "sounds flat: put a very short one beside a longer one."
        )


def _pace(words: int, lines: int, seconds: float, has_more: bool) -> Iterator[str]:
    has = f"{_lines(1, lines)} {words} words for {seconds:.0f} seconds"
    if words * 60 > FASTEST * seconds:
        yield f"{has}, which is too fast to follow: use at most {int(seconds * FASTEST / 60)}."
    elif has_more and words * 60 < SLOWEST * seconds:
        yield f"{has}, which is too slow: there is time to tell more of what was given."


def _lines(first: int, last: int) -> str:
    return f"Line {first} has" if first == last else f"Lines {first} to {last} have"


def _sentences(line: str) -> list[int]:
    """How many words each sentence has. Words are what stands between spaces, since the signs for vowels in Hindi are no
    letters to `\\w`."""
    lengths, count = list[int](), 0
    for word in line.split():
        count += any(letter.isalnum() for letter in word)
        if count and _ENDS.search(word) and not _SHORT_FORM.fullmatch(word):
            lengths.append(count)
            count = 0
    return [*lengths, count] if count else lengths


def _is(language: str, code: str) -> bool:
    return language.split("-")[0] == code
