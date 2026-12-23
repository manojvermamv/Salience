"""Proves that words are really in a text, and cuts a text into the sentences a claim can be made of.

A claim is one of the text's own sentences. Half of one can say the opposite: "It is false that Gen. Smith left." No
list of short forms is ever complete. So a full stop ends a sentence only when the word before it is known to be an
ordinary word. When it is not known, neither what stands before the stop nor what stands after it is offered.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator
from typing import Literal

from salience.research.relative_time import TIME_UNITS
from salience.research.word_lists import (
    BEFORE_A_NAME,
    BEFORE_A_NUMBER,
    COMMON_WORDS,
    DONE_FOR,
    GERMAN_WORDS,
    MONTHS,
    NAMES_WITH_MARK,
    NOT_PAST,
    POINTS_BACK,
    SHORT_FORMS,
    SHORT_WORDS,
    SMALL_WORDS,
    STARTERS,
    TITLES,
    VERBS,
    VERBS_OR_DESCRIPTIONS,
    VERBS_OR_NAMES,
    WORDS_TOO,
)

_PARAGRAPH_END = re.compile(r"\n\s*\n|\u2029")
# The end of a sentence, with the quotation marks and brackets that close after it. Each run of stops is tried only
# once, from its first, so that a page of nothing but stops cannot take minutes.
_SENTENCE_END = re.compile(r"(?<![.!?…])[.!?…]++[\"'”’»“)\]]*+(?=\s|$)|[。！？]+[」』”’)）]*")

# Quotation marks and brackets that hold what is between them together. One of `_HOLD_IF_OPEN` that is never closed
# holds the rest of its paragraph, as a quotation over several paragraphs is only closed in its last one.
_CLOSED_BY = {
    "“": "”", "„": "“”", "«": "»", "「": "」", "『": "』", '"': '"', "‘": "’", "'": "'", "(": ")", "[": "]",
}  # fmt: skip
_HOLD_IF_OPEN = "“„«「『\""
_APOSTROPHES = "'’"

# A word of so few letters may be a short form that is not listed.
_LONGEST_SHORT_FORM = 5
# "XIX" of "sec. XIX", but not "I" of "No. I was there".
_ROMAN = re.compile(r"(?!I\b)[IVXLC]+\b")
_AFTER_A_NUMBER = re.compile(r"\d[.ºª°]?(?: d[ei])? \w+$")
_SPEAKING = re.compile(r"\s+(?:\S{1,30}\s+){1,4}?(?:said|says|asked|asks|added|adds|told|wrote|writes)\b")

# What only says who spoke: "Ruiz wrote on Monday." It belongs to the quotation before it, also after a full stop.
_ONLY_SPEAKING = re.compile(
    r"\s+(?:[^\s.,;:]{1,30}\s+){1,9}?(?:said|says|wrote|writes|added|explained|replied|concluded)"
    r"(?:\s+(?:to|on|in|at|via|during|late|last|earlier)\s[^.,;:]{1,40})?\.(?=\s|$)"
)
_NEXT_WORD = re.compile(r"\s*(\S{1,30})")

# Words that point at a thing inside a sentence: "this problem". Not "this year", "such as", "such tools as saws" or
# "said this: ...".
_POINTS = {
    language: re.compile(
        rf"(?<![\w'])(?:{shape})(?!\w)(?!\s?:|'?\s?(?:\w+ )?{TIME_UNITS[language]}(?!\w))", re.IGNORECASE
    )
    for language, shape in {
        "en": r"this|these|such(?! as\b)(?![^.;:]*? (?:as|that)\b)",
        "de": r"diese[mnrs]?|solche[mnrs]?(?![^.;:]*?, (?:die|der|das|den|dem|deren|dessen|wie)\b)",
        "fr": r"(?:ce|cet|cette|ces)(?! (?:qui|que|qu'|dont|n'|sera|sont)\b)",
        "es": r"(?<!\bel )(?<!\bal )(?<!\bdel )(?:est|es)(?:e|a|o|os|as)",
        "pt": r"[nd]?(?:est|ess)[ea]s?|[nd]?is[ts]o",
        "it": r"quest[oaei]|quest(?=')",
    }.items()
}
# What was said in the sentence itself, a clause earlier, can be pointed at: "Acme builds robots, and these cost ...".
_AFTER_A_CLAUSE = re.compile(r"[,;:–—-]\s+(?:\w+\s+)?$")
_FEWEST_IN_A_CLAUSE = 3

_FEWEST_WORDS = 6
_MOST_WORDS = 45
# No sentence of so many words is as long. What is looked for inside one would take minutes in a word without end.
_MOST_CHARACTERS = 1_000
_WORD = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+")
_SENTENCES_IN_A_PASSAGE = 3

_PLAIN = str.maketrans(
    dict.fromkeys("“”„‟«»〝〞＂″", '"')
    | dict.fromkeys("‘’‚‛‹›＇′`´", "'")
    | dict.fromkeys("‐‑‒–—―−﹘﹣－", "-")
)
# Not seen on a page: soft hyphen, zero-width space, word joiner and byte order mark.
_UNSEEN = "\u00ad\u200b\u2060\ufeff"


def sentences(text: str) -> tuple[str, ...]:
    """The text's sentences, each exactly as it stands there.

    What stands on both sides of a stop is left out when it is not sure that the stop ends a sentence, as in
    "Beta Inc. The price" and after a short word that nobody knows.
    """
    return tuple(text[start:end] for start, end, is_sure in _places(text) if is_sure)


def ends_in_a_short_form(text: str) -> bool:
    """Whether the last stop may belong to a word such as "Gen." or "Inc.", and not end a sentence."""
    word = re.split(r"[\s(/'’-]", text[-20:].rstrip())[-1]
    short = word.removesuffix(".")
    is_listed = (short.lower() in TITLES or short in SHORT_FORMS) and short not in WORDS_TOO
    return short != word and (is_listed or _is_dotted(short))


def _is_dotted(word: str) -> bool:
    """Whether a word, without its last stop, is an initial or like "U.S"."""
    return re.fullmatch(r"(?:[^\W\d_]{1,3}\.)*[^\W\d_]", word) is not None or (
        re.fullmatch(r"(?:[^\W\d_]{1,3}\.)+[^\W\d_]{1,3}", word) is not None
    )


def after_first_sentence(text: str) -> str:
    """The text from its second sentence on."""
    later = list(_places(text))[1:]
    return next((text[start:] for start, _, is_sure in later if is_sure), "")


def stands_alone(sentence: str, language: str = "en") -> bool:
    """Whether the sentence is whole and can be understood without the one before it.

    `language` is a code such as "en" or "pt-BR". Only in English is a verb looked for. First words that point back are
    known for the languages in `POINTS_BACK`; in any other, only the length and the end of a sentence can tell.
    """
    if len(sentence) > _MOST_CHARACTERS:
        return False
    language = re.split(r"[-_]", language)[0].lower() or "en"
    words = [word for word in sentence.translate(_PLAIN).split() if any(map(str.isalnum, word))]
    if not _FEWEST_WORDS <= len(words) <= _MOST_WORDS:
        return False
    bare = [re.sub(r"^\W+|\W+$", "", word) for word in words]
    if bare[0].islower() or _points_back(words, bare, POINTS_BACK.get(language, frozenset())):
        return False
    if _points_out(sentence, language):
        return False
    is_whole = _is_finished(sentence) and _is_one(sentence) and _quotations_are_closed(sentence)
    if not is_whole or not _names_a_speaker(sentence):
        return False
    return language != "en" or _has_verb(bare)


def find(quote: str, text: str) -> tuple[int, int] | None:
    """Where the quote's exact words are in the text, or None.

    Only the kind of space, quotation mark and hyphen may differ. Part of a word or of a number is not a match:
    "5 million" is not in "1.5 million". Nor are words with an empty line between them, unless the quote has one too.
    """
    wanted, _ = _folded(quote)
    wanted = wanted.strip()
    if not wanted:
        return None
    plain, places = _folded(text)
    start = plain.find(wanted)
    while start >= 0:
        end = start + len(wanted)
        if not _cuts_before(plain, start, text, places) and not _cuts_after(plain, end, text, places):
            return places[start], places[end - 1] + 1
        start = plain.find(wanted, start + 1)
    return None


def closest(claim: str, text: str, *, count: int = 3) -> tuple[str, ...]:
    """The passages of the text that share the most main words with the claim, best first.

    A passage is up to 3 sentences that follow each other. None overlap, and one that shares nothing is left out.
    """
    wanted = main_words(claim)
    places = [(start, end) for start, end, _ in _places(text)]
    shared = [main_words(text[start:end]) & wanted for start, end in places]
    windows: list[tuple[int, int, int]] = []
    for first in range(len(places)):
        found: set[str] = set()
        for size in range(1, min(_SENTENCES_IN_A_PASSAGE, len(places) - first) + 1):
            more = shared[first + size - 1] - found
            # A sentence that adds nothing only makes the passage longer.
            if more:
                found |= more
                windows.append((-len(found), size, first))
    windows.sort()
    used: set[int] = set()
    passages: list[str] = []
    for _, size, first in windows:
        if len(passages) >= count:
            break
        members = range(first, first + size)
        if used.isdisjoint(members):
            used.update(members)
            passages.append(text[places[first][0] : places[first + size - 1][1]])
    return tuple(passages)


def main_words(text: str) -> set[str]:
    """What the text is about: its words without the small ones, one and many as the same word."""
    found: set[str] = set()
    for word in _WORD.findall(text.translate(dict.fromkeys(map(ord, _UNSEEN))).casefold()):
        if word not in SMALL_WORDS and (len(word) > 1 or word.isdigit()):
            found.add(word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word)
    return found


_KindOfEnd = Literal["end", "doubt", "none", "unknown"]


def _places(text: str) -> Iterator[tuple[int, int, bool]]:
    """Where each sentence begins and ends, and whether both are sure."""
    # A word that the text also uses without a stop is no short form.
    words = frozenset(re.findall(rf"(?<![\w.])([^\W\d_]{{1,{_LONGEST_SHORT_FORM}}})(?![\w.])", text))
    start = 0
    for mark in _PARAGRAPH_END.finditer(text):
        yield from _places_in_paragraph(text[start : mark.start()], start, words)
        start = mark.end()
    yield from _places_in_paragraph(text[start:], start, words)


def _places_in_paragraph(paragraph: str, offset: int, words: frozenset[str]) -> Iterator[tuple[int, int, bool]]:
    held = _held_together(paragraph)
    begins = [begin for begin, _ in held]
    ends = [(mark.end(), _kind_of_end(paragraph, mark, words)) for mark in _SENTENCE_END.finditer(paragraph)]
    start, is_sure = 0, True
    for end, kind in [*ends, (len(paragraph), "end")]:
        around = bisect_right(begins, end) - 1
        is_inside = around >= 0 and end < held[around][1] and end < len(paragraph)
        if kind in ("none", "unknown") or is_inside:
            is_sure &= is_inside or kind == "none"
            continue
        piece = paragraph[start:end]
        if piece.strip():
            begin = start + len(piece) - len(piece.lstrip())
            yield offset + begin, offset + start + len(piece.rstrip()), is_sure and kind == "end"
            is_sure = kind == "end"
        start = end


def _held_together(paragraph: str) -> list[tuple[int, int]]:
    """The quotations and brackets of a paragraph. The end of a sentence inside one does not end the sentence."""
    held: list[tuple[int, int]] = []
    never_closed: set[str] = set()
    at = 0
    for opening in re.finditer(r"[“„«「『\"‘'(\[]", paragraph):
        mark, begin = opening.group(), opening.start()
        if begin < at or mark in never_closed or not _opens(paragraph, begin):
            continue
        end = _closing(paragraph, mark, begin + 1)
        if end is None:
            never_closed.add(mark)
            if mark not in _HOLD_IF_OPEN:
                continue
            end = len(paragraph)
        held.append((begin, end))
        at = end
    return held


def _opens(paragraph: str, at: int) -> bool:
    """A straight mark opens a quotation only at a word's beginning: not in "6.1" screen" or "don't"."""
    return paragraph[at] not in "\"'‘" or at == 0 or not paragraph[at - 1].isalnum()


def _closing(paragraph: str, mark: str, start: int) -> int | None:
    closing = _CLOSED_BY[mark]
    # An apostrophe inside a word closes nothing.
    pattern = re.compile(f"[{re.escape(closing)}]" + (r"(?!\w)" if closing in _APOSTROPHES else ""))
    found = pattern.search(paragraph, start)
    return found.end() if found else None


def _kind_of_end(paragraph: str, mark: re.Match[str], words: frozenset[str]) -> _KindOfEnd:
    """Whether the stop ends a sentence: surely, only as far as the next word shows, not at all, or nobody can tell."""
    end = mark.end()
    following = _NEXT_WORD.match(paragraph, end)
    if following is None:
        return "end"
    next_word = following.group(1)
    if next_word[0].islower():
        return "none"
    stop = mark.group().rstrip("\"'”’»“)]」』）")
    if stop[0] in "!?." and len(mark.group()) > len(stop) and mark.group()[-1] in "\"'”’»“":
        # “It works!” Smith said.
        says_who = _SPEAKING if stop[0] in "!?" else _ONLY_SPEAKING
        if says_who.match(paragraph, end):
            return "none"
        if stop[0] in "!?":
            return "end"
    # The word before the stop. No short form is long, so only a little of the paragraph is looked at.
    before = paragraph[max(0, mark.start() - 30) : mark.start()]
    word = re.split(r"[\s(\[“\"«„]", before)[-1].lstrip("'‘’")
    # "Gen" of "Lt.-Gen", but "Covid-19" and "didn't" are words of their own.
    last_part = re.split(r"[/'’-]", word)[-1]
    if stop in ("!", "?") and word in NAMES_WITH_MARK:
        return "none"
    if stop[0] == "…" or stop.startswith(".."):
        # Words are left out, or the sentence goes on after a pause.
        return "doubt"
    if stop != "." or before.endswith(tuple(")]\"'”’»“")):
        # A short form has its stop inside the brackets: "(Inc.)".
        return "end"
    if last_part.lower() in BEFORE_A_NUMBER and (next_word[0].isdigit() or _ROMAN.match(next_word)):
        return "none"
    kind = _kind_of_word(word, last_part, words)
    if word in MONTHS and _AFTER_A_NUMBER.search(before):
        kind = "short"
    if kind == "ordinary":
        return "end"
    if kind == "title":
        return "none"
    if next_word in STARTERS:
        return "doubt"
    return "none" if kind == "short" else "unknown"


def _kind_of_word(word: str, last_part: str, words: frozenset[str]) -> Literal["title", "short", "ordinary", "unknown"]:
    """What a word before a stop is. `words` are those that the text also uses without one."""
    lower = last_part.lower()
    if word in WORDS_TOO:
        # "It goes on." and "on. Rossi". In "l'on. Rossi" it is surely the title.
        return "ordinary" if word in words else "unknown"
    if lower in TITLES:
        return "title"
    if last_part in SHORT_FORMS or lower.endswith("str") or _is_dotted(word):
        return "short"
    if word.isdigit() and len(word) <= 2 and not GERMAN_WORDS.isdisjoint(words):
        return "short"
    letters = sum(map(str.isalpha, word))
    is_known = (
        letters == 0
        or any(map(str.isdigit, word))
        or last_part in words
        or word in words
        or last_part in COMMON_WORDS
        or word in SHORT_WORDS
        # "Didn't" and "it's".
        or re.search(r"['’](?:s|t|re|ve|ll|d|m)$", word) is not None
    )
    if is_known or (letters > _LONGEST_SHORT_FORM and lower.capitalize() not in SHORT_FORMS):
        return "ordinary"
    return "unknown"


def _points_back(words: list[str], bare: list[str], pointing: frozenset[str]) -> bool:
    first, second, third = (word.lower() for word in bare[:3])
    # "C'est" begins with a word that lost its last letter. "There," is a place, "There are" is not.
    shortened, with_comma = first.split("'", 1)[0] + "'", words[0].lower().lstrip("\"'(")
    # "They" of "they've".
    alone = re.sub(r"'(?:ll|ve|d|s|re|m)$", "", first)
    openings = (first, alone, shortened, with_comma, f"{first} {second}", f"{first} {second} {third}")
    return not pointing.isdisjoint(openings)


def _points_out(sentence: str, language: str) -> bool:
    """Whether a word such as "this" points at something that the sentence does not name."""
    pointing = _POINTS.get(language)
    if pointing is None:
        return False
    plain = sentence.translate(_PLAIN)
    for found in pointing.finditer(plain):
        before = plain[: found.start()]
        named = main_words(before)
        what = main_words(" ".join(plain[found.end() :].split()[:2]))
        has_clause = len(named) >= _FEWEST_IN_A_CLAUSE and _AFTER_A_CLAUSE.search(before) is not None
        if not has_clause and named.isdisjoint(what):
            return True
    return False


def _is_finished(sentence: str) -> bool:
    end = sentence.rstrip().rstrip("\"'”’»“)]」』）")
    if re.split(r"[\s(/'’-]", end)[-1].removesuffix(".").lower() in TITLES - WORDS_TOO:
        return False
    return end.endswith((".", "!", "?", "。", "！", "？")) and not end.endswith("..")


def _is_one(sentence: str) -> bool:
    """Whether no other sentence begins right after a stop, without a space: "of research.Acme builds". An entry of a
    list of sources, with its web address, is none at all."""
    return re.search(r"[^\W\d_]{3}[.!?][^\W\d_a-zß-ÿ][^\W\d_]|\bhttps?://|\bwww\.", sentence) is None


def _names_a_speaker(sentence: str) -> bool:
    """Whether there are words outside the quotation, if the sentence begins with one: they say who speaks."""
    if sentence[0] not in "\"“„«":
        return True
    outside = re.sub(r"“[^“”]*”|\"[^\"]*\"|„[^“”]*[“”]|«[^«»]*»", " ", sentence)
    return len(re.findall(r"[^\W\d_]+", outside)) > 1


def _quotations_are_closed(sentence: str) -> bool:
    # A straight mark after a number is taken for inches.
    if len(re.findall(r'(?<!\d)"', sentence)) % 2:
        return False
    if sentence.count("«") != sentence.count("»"):
        return False
    low, high, closing = (sentence.count(mark) for mark in "„“”")
    # After a low mark, as in German, the high one closes.
    return low == high + closing if low else high == closing


def _has_verb(words: list[str]) -> bool:
    for at, word in enumerate(words):
        before = words[at - 1].lower() if at else ""
        after = " ".join(words[at + 1 : at + 3]).lower()
        # "Built for phones" and "built by Acme" describe a thing; "increased by 5 percent" does not.
        lower = word.lower()
        describes = lower not in DONE_FOR and re.match(r"for\b|by\b(?! \d)", after) is not None
        if lower in VERBS or lower == "there's" or re.search(r"(?:n't|'ll|'re|'ve)$", lower):
            return True
        if lower in VERBS_OR_DESCRIPTIONS and not describes:
            return True
        if at and lower in VERBS_OR_NAMES and before not in BEFORE_A_NAME:
            return True
        # A capital letter inside a sentence is a name's: "United".
        is_past = at > 0 and word.islower() and word.endswith("ed") and len(word) > 3 and word not in NOT_PAST
        if is_past and not describes and before not in BEFORE_A_NAME:
            return True
    return False


def _folded(text: str) -> tuple[str, list[int]]:
    """The text with one kind of space, quotation mark and hyphen, and where each of its characters came from.

    An empty line becomes a line break, which a space in a quote does not match.
    """
    plain: list[str] = []
    places: list[int] = []
    lines = 0
    for place, character in enumerate(text.translate(_PLAIN)):
        if character in _UNSEEN:
            continue
        if not character.isspace():
            lines = 0
            plain.append(character)
            places.append(place)
            continue
        lines += 2 if character == "\u2029" else character == "\n"
        if not plain or plain[-1] not in " \n":
            plain.append(" ")
            places.append(place)
        if lines > 1:
            plain[-1] = "\n"
    return "".join(plain), places


def _cuts_before(plain: str, start: int, text: str, places: list[int]) -> bool:
    """Whether a match that begins here leaves out the beginning of a word or number."""
    if start == 0:
        return False
    before, first = plain[start - 1], plain[start]
    further = plain[start - 2] if start > 1 else " "
    if before == " ":
        # The last part of "1 300".
        return further.isdigit() and _is_group_of_three(plain[start : start + 4])
    if first in "$€£¥":
        # "A$5" are other dollars.
        return before.isalpha()
    if first in ".,":
        return before.isdigit() and plain[start + 1 : start + 2].isdigit()
    if not first.isalnum():
        return False
    if before == "-":
        # A minus sign, a range or a compound word. A long dash stands between two parts of a sentence, or in a range.
        is_long = text[places[start - 1]] in "—―"
        return (first.isdigit() and further.isdigit()) if is_long else (first.isdigit() or further.isalnum())
    return before.isalnum() or (before in ".,/:" and first.isdigit() and further.isdigit())


def _cuts_after(plain: str, end: int, text: str, places: list[int]) -> bool:
    """Whether a match that ends here leaves out the end of a word or number."""
    if end == len(plain):
        return False
    last, after = plain[end - 1], plain[end]
    further = plain[end + 1 : end + 2]
    if unicodedata.category(after).startswith("M"):
        # An accent or a vowel of its own, which changes the letter before it.
        return True
    if after == " ":
        return last.isdigit() and (further == "%" or _is_group_of_three(plain[end + 1 : end + 5]))
    if last in ".,":
        return after.isdigit() and plain[end - 2 : end - 1].isdigit()
    if not last.isalnum():
        return False
    if after == "-":
        return text[places[end]] not in "—―" and further.isalnum()
    if after == "'":
        return further.isalpha()
    return after.isalnum() or (last.isdigit() and (after in "%°" or (after in ".,/:" and further.isdigit())))


def _is_group_of_three(text: str) -> bool:
    return len(text) >= 3 and text[:3].isdigit() and not text[3:4].isdigit()
