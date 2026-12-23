"""Whether a statement says that somebody did wrong.

For a claim that does, three things hold wherever claims are used: it is never called confirmed, a goal that runs
unattended never uses it, and it is always said with who says it. No list of words can tell for sure that an accusation
is only an accusation, so this bounds what a mistake there can do.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from salience.research.blame_words import (
    HARMLESS,
    HARMS,
    IS,
    LESS,
    MORE,
    NATURE,
    NO_VERBS,
    SHADY,
    VERBS,
    WRONG_PHRASES,
    WRONGS,
)
from salience.research.reserve_marks import SMALL_WORDS

_WORD = re.compile(r"[^\W_]+(?:-[^\W_]+)*")
_APOSTROPHES = str.maketrans(dict.fromkeys("‘’‛`´", "'") | dict.fromkeys("\u00ad\u200b\u2060\ufeff"))
_NOT_DONE = re.compile(
    r"\w+n't\b|\b(?:never|not|nothing|nobody|nicht|nichts|nie|kein\w*|jamais|rien|nunca|nada|mai|niente|não)\b"
)
# "sell" begins "selling" and "sellers", but "un" must not begin "unión".
_LONGEST_ENDING = 5


def blames_someone(statement: str, language: str = "en") -> bool:
    """Whether a named person, firm or group is said to have done something unlawful, dishonest, harmful or shameful.

    Being investigated, sued, dismissed or convicted for it, admitting it and denying it are blame as well. When unsure
    the answer is yes, since a false alarm costs little and a miss a lot: a statement is only harmless when every verb
    in it is known to be. The words are known in English, German, French, Spanish, Italian and Portuguese; in any other
    language everything is blame.
    """
    language = re.split(r"[-_]", language)[0].casefold()
    if language not in WRONGS:
        return True
    text = " ".join(unicodedata.normalize("NFC", statement).translate(_APOSTROPHES).split())
    small = text.casefold()
    words = _WORD.findall(small)
    if _with(words, WRONGS[language]) or WRONG_PHRASES[language].search(small) or _NOT_DONE.search(small):
        return True
    if _is_in_another_language(words, language):
        return True
    verbs = _verbs(text, language)
    harms = _with(words, HARMS[language])
    if harms and not _is_by_nature(text, harms, language):
        # A vaccine that halves the deaths does no harm, but what kills does, whatever else it helps against.
        if not _with(words, LESS[language]) or verbs.intersection(harms):
            return True
    known = [word for word in words if word in harms or _is_harmless(word, language)]
    if not verbs.issubset(known):
        return True
    is_figure = any(word in IS[language] for word in words) and (
        re.search(r"\d", small) or MORE[language].search(small)
    )
    return not known and not is_figure


def _is_in_another_language(words: list[str], language: str) -> bool:
    hits = {name: sum(word in small.split() for word in words) for name, small in SMALL_WORDS.items()}
    # One more can be chance: many small words are the same in Spanish and Portuguese.
    return max(hits.values()) > hits[language] + 1


def _with(words: Iterable[str], beginnings: tuple[str, ...]) -> list[str]:
    """The words that have one of these beginnings, of which one with a stop is a whole word."""
    return [word for word in words if word.startswith(beginnings) or f"{word}." in beginnings]


def _is_by_nature(text: str, harms: list[str], language: str) -> bool:
    """Whether a storm or an illness did the harm: "The storm Ulla killed 12", "died in the flood".

    It is not when somebody stands before it, as in "Voltway's cancer drug", or when it only describes a thing.
    """
    found = _WORD.findall(text)
    small = {*SMALL_WORDS[language].split(), *IS[language]}

    def is_beside(word: str) -> bool:
        is_name = word[0].isupper() and language != "de"
        return word.casefold() in small or word.isdigit() or is_name

    for place, word in enumerate(found):
        beginnings = [one for one in NATURE[language] if word.casefold().startswith(one.rstrip("."))]
        if not beginnings or len(word) > len(max(beginnings, key=len)) + 3:
            continue
        after = found[place + 1 : place + 2]
        if after and not is_beside(after[0]) and after[0].casefold() not in harms:
            continue
        before = [one.casefold() for one in found[:place]]
        while before and before[-1] in small:
            before.pop()
        if not before or before[-1] in harms:
            return True
    return False


def _is_harmless(word: str, language: str) -> bool:
    return word not in SHADY[language] and any(
        word.startswith(beginning) and len(word) - len(beginning) <= min(_LONGEST_ENDING, len(beginning) + 1)
        for beginning in HARMLESS[language]
    )


def _verbs(text: str, language: str) -> set[str]:
    """What has the shape of a verb, and the words that hide one. A word with a capital is a name or a German noun."""
    found = {match[1] or match[0] if match.re.groups else match[0] for match in VERBS[language].finditer(text)}
    found |= {word for word in _WORD.findall(text) if word in SHADY[language]}
    leave_out = {*NO_VERBS[language], *SMALL_WORDS[language].split()} - set(SHADY[language])
    return {word for word in found if word.islower() and word not in leave_out}
