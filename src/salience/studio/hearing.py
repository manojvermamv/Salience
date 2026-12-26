"""Whether each line is heard as it was written, word by word.

A transcriber mishears a word here and there, which says nothing. But another number, or a "not" that is lost or
added, turns a line into another one, however few words that are.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal

from salience.studio.figures import dates, with_years, without_slashes

MOST_DIFFERENT = 1 / 3  # of a line's words

# Words that turn a sentence round, in the languages that videos are made in.
_NOT = re.compile(
    r"not|no|never|none|nobody|nothing|neither|nor|without"
    r"|nicht|nichts|nie|niemals|niemand|kein\w*|ohne"
    r"|pas|jamais|rien|aucune?s?|sans"
    r"|nunca|jamás|nada|nadie|ning[uú]n\w*|sin"
    r"|non|mai|niente|nulla|nessun\w*|senza"
    r"|não|jamais|ninguém|nenhuma?s?|sem"
)
# Those of one language only, since some are other words elsewhere: "mat" is English too. Hindi's "ना" is left out: it
# also ends a friendly sentence, and a transcriber drops it freely.
_NOT_THERE = {
    "hi": "नहीं|नही|न|मत|बिना|बग़ैर|बगैर|nahi|nahin|nahee|mat|bina|bagair",
}
_SMALL = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
} | {word: 10 * tens for tens, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALES = {"hundred": 100, "thousand": 10**3, "million": 10**6, "billion": 10**9}
_SIGNS = {"%": " percent ", "&": " and ", "+": " plus ", "°": " degrees "}
_MONEY = {"$": "dollars", "€": "euros", "£": "pounds"}
# Scripts that are written without spaces, so that every letter counts as a word.
_SPACELESS = "\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff"


def _ranges(kinds: str) -> str:
    """Every sign of these kinds below U+FFFF, as the inside of a character class."""
    spans: list[list[int]] = []
    for code in range(0x300, 0x10000):
        if unicodedata.category(chr(code))[0] in kinds:
            if spans and spans[-1][1] == code - 1:
                spans[-1][1] = code
            else:
                spans.append([code, code])
    return "".join(f"\\u{first:04x}-\\u{last:04x}" for first, last in spans)


# The vowel signs of Hindi, Bengali or Arabic are no letters to a pattern, and a word without them is another word, or
# only splinters of one.
_MARKS = _ranges("M")
_WORD = re.compile(
    rf"\d+(?:st|nd|rd|th)\b|\d+(?:\.\d+)?|[{_SPACELESS}]|[^\W\d_{_SPACELESS}](?:[^\W\d_{_SPACELESS}]|[{_MARKS}])*"
)
_PLACES = {
    word: f"{place}th"
    for place, word in enumerate(
        "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split(), 1
    )
}
_PARTS = {"2": "half", "3": "third", "4": "quarter", "5": "fifth", "10": "tenth"}
_AMOUNTS = {
    word: name
    for name, words in {
        "half": "half halves halved halving",
        "twice": "twice double doubled doubles doubling",
        "triple": "triple tripled triples tripling thrice",
        "quarter": "quarter quarters",
        "dozens": "dozen dozens",
        "hundreds": "hundreds",
        "thousands": "thousands",
        "millions": "millions",
        "billions": "billions",
        "all": "all every",
        "most": "most",
    }.items()
    for word in words.split()
}
# How numbers are written in words where they are not read as figures, to know when one could not be compared.
_NO_WORD = re.compile(r"(?!)")
_NUMBER_WORDS = {
    "de": re.compile(
        r"(?:ein|zwei|drei|vier|fünf|sechs?|sieb(?:en)?|acht|neun|zehn|elf|zwölf|zwan|und|zig|ßig|hundert|tausend"
        r"|million(?:en)?|milliarden?|halb\w*|doppelt\w*|dutzend\w*)+"
    ),
    "fr": re.compile(
        r"deux|trois|quatre|cinq|six|sept|huit|neuf|dix|onze|douze|treize|quatorze|quinze|seize|vingts?|trente"
        r"|quarante|cinquante|soixante|cents?|mille|millions?|milliards?|moitié|demie?|double|triple|douzaines?"
    ),
    "es": re.compile(
        r"dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|trece|catorce|quince|dieci\w+|veint\w+|treinta"
        r"|cuarenta|cincuenta|sesenta|setenta|ochenta|noventa|cien\w*|\w+cient[oa]s|mil|mill(?:ón|ones)|mitad|medi[oa]"
        r"|dobles?|triple|docenas?"
    ),
    "it": re.compile(
        r"due|tre|quattro|cinque|sei|sette|otto|nove|dieci|undici|dodici|\w+dici|vent\w*|trent\w*|quarant\w*"
        r"|cinquant\w*|sessant\w*|settant\w*|ottant\w*|novant\w*|\w*cento\w*|mille|\w*mila|milion[ei]|miliard[oi]"
        r"|metà|mezz[oa]|doppi[oa]|triplo|dozzin[ae]"
    ),
    # Up to a hundred each has a name of its own. In Latin letters only those that are no English word.
    "hi": re.compile(
        unicodedata.normalize(
            "NFC",
            "एक|दो|तीन|चार|पांच|पाँच|छह|छः|छ|सात|आठ|नौ|दस|ग्यारह|बारह|तेरह|चौदह|पंद्रह|पन्द्रह|सोलह|सत्रह|अठारह|उन्नीस|बीस"
            "|इक्कीस|बाईस|तेईस|चौबीस|पच्चीस|छब्बीस|सत्ताईस|अट्ठाईस|उनतीस|तीस|इकतीस|बत्तीस|तैंतीस|चौंतीस|पैंतीस|छत्तीस|सैंतीस"
            "|अड़तीस|उनतालीस|चालीस|इकतालीस|बयालीस|तैंतालीस|चवालीस|पैंतालीस|छियालीस|सैंतालीस|अड़तालीस|उनचास|पचास|इक्यावन"
            "|बावन|तिरपन|चौवन|पचपन|छप्पन|सत्तावन|अट्ठावन|उनसठ|साठ|इकसठ|बासठ|तिरसठ|चौंसठ|पैंसठ|छियासठ|सड़सठ|अड़सठ|उनहत्तर"
            "|सत्तर|इकहत्तर|बहत्तर|तिहत्तर|चौहत्तर|पचहत्तर|छिहत्तर|सतहत्तर|अठहत्तर|उन्यासी|अस्सी|इक्यासी|बयासी|तिरासी|चौरासी"
            "|पचासी|छियासी|सत्तासी|अट्ठासी|नवासी|नब्बे|इक्यानवे|बानवे|तिरानवे|चौरानवे|पंचानवे|छियानवे|सत्तानवे|अट्ठानवे|निन्यानवे"
            "|सौ|हज़ार|हजार|लाख|करोड़|अरब|आधा|आधी|आधे|डेढ़|ढाई|पौने|सवा|साढ़े|दोगुना|दुगना|तिगुना|दर्जन"
            "|teen|paanch|saat|aath|nau|bees|tees|pachas|sau|hazaa?r|lakh|crore",
        )
    ),
    "pt": re.compile(
        r"dois|duas|três|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|catorze|quinze|dezasseis|dezess\w+"
        r"|deza?\w*(?:sete|oito|nove)|vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento"
        r"|\w+centos|mil|milh(?:ão|ões)|mil milhões|metade|mei[oa]|dobro|triplo|dúzias?"
    ),
}
# What sounds the same as a number, and is no other one.
_SOUND_ALIKE = {("to", "2"), ("too", "2"), ("for", "4"), ("won", "1"), ("ate", "8")}


_ADDRESS = re.compile(r"(?<![\w.@-])(?:[\w-]+\.)+[a-z]{2,24}(?![\w-])")
_LONG_NAME = 6  # letters from which two words can be one name
_DATE_SIGN = "\u2010"  # joins a date to one word; no text is compared with it
_MONTHS = "january february march april may june july august september october november december".split()
_SURELY_MONTHS = frozenset(_MONTHS) - {"march", "may"}  # those are other words too
_Pair = tuple[str | None, str | None]  # a word of the script, and what was heard in its place


@dataclass(frozen=True)
class Heard:
    """How one line was heard."""

    meant: str  # the words of the script, as they are compared
    heard: str
    wrong: int  # how many words were heard otherwise, left out or added
    fault: str | None  # what makes it another line, as a clause, or None
    is_sure: bool = True  # False when it has a number that could not be compared
    slips: tuple[_Pair, ...] = ()  # each word that was heard otherwise, left out or added
    apart: tuple[tuple[str, str], ...] = ()  # the parts that decide, as they were meant and as they were heard


@dataclass(frozen=True)
class _Known:
    """What can be read in the language of a text."""

    figures: bool  # whether its number words are read as figures
    number_words: re.Pattern[str]
    turns_round: re.Pattern[str] = _NOT  # the words that turn a sentence round


def compared(lines: Sequence[str], heard: str, language: str = "en") -> list[Heard]:
    """Each line of a script beside the part of what was heard that belongs to it."""
    if not lines:
        return []
    # The Mac's ear writes English dates as Americans do, unless it was asked for the English of another country.
    is_american = re.split(r"[-_]", language.casefold()) in (["en"], ["en", "us"])
    script = [spoken_words(without_slashes(line, month_first=is_american)) for line in lines]
    told = spoken_words(without_slashes(heard, month_first=is_american))
    known = _known(language)
    heard_words = _apart_again(_as_one_word(told, {word for words in script for word in words}), lines, known)
    whose = [number for number, words in enumerate(script) for _ in words]
    beside: list[list[_Pair]] = [[] for _ in script]
    at = 0
    for meant, other in _aligned([word for words in script for word in words], heard_words):
        at += meant is not None
        # A word that no line has belongs to the one that was being said.
        beside[whose[max(at, 1) - 1] if whose else 0].append((meant, other))
    return [_judged(pairs, known) for pairs in beside]


def _as_one_word(heard: Sequence[str], meant: Collection[str]) -> list[str]:
    """What was heard, where "dragon wing" is the script's "Dragonwing". Names are written in many ways."""
    words, found, at = list(heard), list[str](), 0
    while at < len(words):
        for count in (3, 2):
            whole = "".join(words[at : at + count])
            if at + count <= len(words) and whole.isalpha() and len(whole) >= _LONG_NAME and whole in meant:
                found.append(whole)
                at += count
                break
        else:
            found.append(words[at])
            at += 1
    return found


def _apart_again(heard: Sequence[str], lines: Sequence[str], known: _Known) -> list[str]:
    """What was heard, where "robotsblogspot.co.uk" is the script's "robots.blogspot.co.uk". Only the parts of an
    address may run together, and never to a word that turns a sentence round or is a number: "without", "dreizehn"."""
    joined: dict[str, Sequence[str]] = {}
    for address in _ADDRESS.findall(" ".join(lines).casefold()):
        labels = address.split(".")
        for count in (2, 3):
            for at in range(len(labels) - count + 1):
                parts = labels[at : at + count]
                whole = "".join(parts)
                if whole.isalpha() and not _turns([whole, *parts], known) and not known.number_words.fullmatch(whole):
                    joined.setdefault(whole, parts)
    return [part for word in heard for part in (joined.get(word, (word,)) if len(word) >= _LONG_NAME else (word,))]


def beyond(heard: Heard, before: Heard, language: str = "en") -> Heard:
    """What was heard, with every slip that was there `before` taken for right."""
    slips = Counter(heard.slips) - Counter(before.slips)
    meant = Counter(one for one, _ in slips.elements() if one is not None)
    pairs: list[_Pair] = []
    for word in heard.meant.split():
        if meant[word]:
            meant[word] -= 1
        else:
            pairs.append((word, word))
    return _judged([*pairs, *slips.elements()], _known(language))


def _judged(pairs: Sequence[_Pair], known: _Known) -> Heard:
    pairs = [
        (one, one) if (one, other) in _SOUND_ALIKE or (other, one) in _SOUND_ALIKE else (one, other)
        for one, other in pairs
    ]
    meant = [one for one, _ in pairs if one is not None]
    heard = [other for _, other in pairs if other is not None]
    slips = tuple(pair for pair in pairs if pair[0] != pair[1])
    wrong, fault = len(slips), None
    numbers = {pair: _other_number(*pair, known) for pair in slips}
    decides = {pair for pair in slips if numbers[pair]}
    if decides:
        is_date = any(word is not None and _is_date(word) for pair in decides for word in pair)
        fault = f"another {'date' if is_date else 'number'} is heard"
    elif _turns(meant, known) != _turns(heard, known):
        fault = "a word like “not” is lost or added"
        decides = {pair for pair in slips if _turns([word for word in pair if word is not None], known)}
    elif wrong > MOST_DIFFERENT * len(meant):
        fault = f"{wrong} of its {len(meant)} words are heard otherwise"
        decides = set(slips)
    else:
        decides = {pair for pair in slips if numbers[pair] is None}
    is_sure = None not in numbers.values()
    return Heard(" ".join(meant), " ".join(heard), wrong, fault, is_sure, slips, _apart(pairs, decides))


def _apart(pairs: Sequence[_Pair], decides: Collection[_Pair]) -> tuple[tuple[str, str], ...]:
    """The parts of a line that decide, each with whatever else is wrong beside it, and with one word
    before it unless nothing was heard there."""
    found: list[tuple[str, str]] = []
    at = 0
    while at < len(pairs):
        if pairs[at] not in decides:
            at += 1
            continue
        first, last = at, at
        while first and pairs[first - 1][0] != pairs[first - 1][1]:
            first -= 1
        while last + 1 < len(pairs) and pairs[last + 1][0] != pairs[last + 1][1]:
            last += 1
        is_lost = all(pair[1] is None for pair in pairs[first : last + 1])
        part = pairs[first if is_lost else max(0, first - 1) : last + 1]
        meant, heard = (" ".join(_shown(pair[side]) for pair in part if pair[side] is not None) for side in (0, 1))
        found.append((meant, heard))
        at = last + 1
    return tuple(found)


def _shown(word: str | None) -> str:
    """A word as a person reads it."""
    return " ".join(part.title() if part in _MONTHS else part for part in (word or "").split(_DATE_SIGN))


def _is_date(word: str) -> bool:
    return _DATE_SIGN in word or word in _MONTHS


def _other_number(one: str | None, other: str | None, known: _Known) -> bool | None:
    """Whether two words that differ are different numbers or amounts. None when nobody here can tell, as with a number
    in words in a language whose number words are not read."""
    amounts = [_amount(word) for word in (one, other)]
    if any(amounts):
        in_words = [word is not None and known.number_words.fullmatch(word) is not None for word in (one, other)]
        if known.figures or all(amounts) or None in (one, other):
            return amounts[0] != amounts[1]
        return None if any(in_words) else True
    if known.figures:
        return False
    return None if any(word is not None and known.number_words.fullmatch(word) for word in (one, other)) else False


def _amount(word: str | None) -> str:
    """What a word says of how much there is, or nothing. "Twice" and "double" are the same."""
    if word is None:
        return ""
    if _DATE_SIGN in word or word in _SURELY_MONTHS:
        return word
    return word if word[0].isdigit() else _AMOUNTS.get(word, "")


def _known(language: str) -> _Known:
    plain = re.split(r"[-_]", language)[0].casefold()
    too = _NOT_THERE.get(plain)
    turns = _NOT if too is None else re.compile(f"{_NOT.pattern}|{_same_signs(too)}")
    return _Known(plain == "en", _NUMBER_WORDS.get(plain, _NO_WORD), turns)


def _turns(words: Sequence[str], known: _Known) -> int:
    return sum(known.turns_round.fullmatch(word) is not None for word in words)


def _same_signs(text: str) -> str:
    """A letter with its sign is written as one or as two. Here always in the same way."""
    return unicodedata.normalize("NFC", text)


def _aligned(one: Sequence[str], other: Sequence[str]) -> list[_Pair]:
    """The words of two texts beside each other, with as few differences as can be. None where one of them has no
    word."""
    table = [list(range(len(other) + 1))]
    for row, word in enumerate(one, 1):
        line = [row]
        above = table[-1]
        for column, heard in enumerate(other, 1):
            line.append(min(above[column] + 1, line[-1] + 1, above[column - 1] + (word != heard)))
        table.append(line)
    return list(_way_back(table, one, other))[::-1]


def _way_back(table: Sequence[Sequence[int]], one: Sequence[str], other: Sequence[str]) -> Iterator[_Pair]:
    row, column = len(one), len(other)
    while row or column:
        here = table[row][column]
        if row and column and here == table[row - 1][column - 1] + (one[row - 1] != other[column - 1]):
            row, column = row - 1, column - 1
            yield one[row], other[column]
        elif row and here == table[row - 1][column] + 1:
            row -= 1
            yield one[row], None
        else:
            column -= 1
            yield None, other[column]


def spoken_words(text: str) -> list[str]:
    """The words of a text as they are compared: "$5", "5 dollars" and "five dollars" are the same, and
    so are "2026" and "twenty twenty six". A date is one word, however it is said."""
    # A transcriber puts a full stop where the voice pauses, also within a date: "in April. 2026."
    text = with_years(_NUMBERED.sub(_in_figures, _PAUSE_IN_A_DATE.sub(r"\1 ", _same_signs(text))))
    words: list[str] = []
    at = 0
    for date in dates(text):
        parts = (date.day, _MONTHS[date.month - 1], date.year)
        words += [*_words_of(text[at : date.start]), _DATE_SIGN.join(str(part) for part in parts if part is not None)]
        at = date.end
    return [*words, *_words_of(text[at:])]


# "Artemis II" is said, and written down by a transcriber, as "Artemis 2". A single letter can be anything.
_NUMBERED = re.compile(r"\b([A-Z][\w’'-]*\s)(X{0,3}(?:IX|IV|V?I{2,3}|VI|V|I)?)\b(?<=[IVX]{2})")
_PAUSE_IN_A_DATE = re.compile(rf"\b({'|'.join(_MONTHS)})[.;:]\s+(?=(?:19|20)\d\d\b)", re.IGNORECASE)
_ROMAN = {"I": 1, "V": 5, "X": 10}


def _in_figures(match: re.Match[str]) -> str:
    values = [_ROMAN[letter] for letter in match[2]]
    after = [*values[1:], 0]
    return f"{match[1]}{sum(-one if one < other else one for one, other in zip(values, after, strict=True))}"


def _words_of(text: str) -> list[str]:
    text = re.sub(r"(?<=\w)\s+dot\s+(?=(?:com|org|net|co|io|gov|edu|in|uk|eu|de|fr)\b)", ".", text.casefold())
    text = re.sub(r"(?<=\d)[,\u00a0\u202f](?=\d{3}(?!\d))", "", text)
    text = re.sub(r"\bcannot\b", "can not", re.sub(r"n['’]t\b", " not", text))  # "doesn't" is "does not"
    text = re.sub(r"['’]", "", text)
    for sign, name in _MONEY.items():
        text = re.sub(
            rf"{re.escape(sign)}\s?(\d+(?:\.\d+)?(?:\s(?:hundred|thousand|million|billion))?)", rf"\1 {name} ", text
        )
    text = re.sub(r"(?<=\d)\s?(?:½|\s1/2(?![\d/]))", ".5", re.sub(r"(?<=\d)\s?(?:¼|\s1/4(?![\d/]))", ".25", text))
    text = re.sub(r"(?<![\d/])([1-9])/(\d+)(?![\d/])", _part, text)
    for sign, name in _SIGNS.items():
        text = text.replace(sign, name)
    words = _with_halves(_with_figures([_in_one_form(word) for word in _WORD.findall(text)]))
    parts = {*_PARTS.values(), *_PLACES.values()}
    # "One third" and "a third".
    after = [*words[1:], ""][: len(words)]
    return ["a" if word == "1" and one in parts else word for word, one in zip(words, after, strict=True)]


_AND_A = {"half": Decimal("0.5"), "quarter": Decimal("0.25")}


def _with_halves(words: Sequence[str]) -> list[str]:
    """ "5 and a half" as the one figure that a transcriber writes for it: "5.5"."""
    found: list[str] = []
    at = 0
    while at < len(words):
        joins = at + 3 < len(words) and list(words[at + 1 : at + 3]) in (["and", "a"], ["and", "1"])
        more = _AND_A.get(words[at + 3]) if joins else None
        if more is not None and words[at].isdigit():
            found.append(f"{(Decimal(words[at]) + more).normalize():f}")
            at += 4
        else:
            found.append(words[at])
            at += 1
    return found


def _part(match: re.Match[str]) -> str:
    """ "2/3" as it is said."""
    name = _PARTS.get(match[2])
    return match[0] if name is None else f" {match[1]} {name}{'s' if match[1] != '1' else ''} "


def _in_one_form(word: str) -> str:
    """ "5th" and "fifth" as the same word."""
    place = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", word)
    return f"{place[1]}th" if place else _PLACES.get(word, word)


def _with_figures(words: Sequence[str]) -> list[str]:
    """The same words with every number as one figure: "two thousand and five" becomes "2005"."""
    found: list[str] = []
    whole, part = Decimal(0), None  # "two thousand", and the "five" that is still open
    joined = False  # an "and" was passed over that may belong to the number

    def end() -> None:
        nonlocal whole, part, joined
        if part is not None or whole:
            found.append(f"{(whole + (part or 0)).normalize():f}")
        if joined:
            found.append("and")
        whole, part, joined = Decimal(0), None, False

    for word in words:
        is_figure = word[0].isdigit() and not word.endswith("th")
        value = Decimal(_SMALL[word]) if word in _SMALL else Decimal(word) if is_figure else None
        if value is not None:
            fits = part is None or (part % 100 == 0 and value < 100) or (part % 10 == 0 and part % 100 and value < 10)
            if not fits or (joined and part is None and not whole):
                end()
            part, joined = (part or Decimal(0)) + value, False
        elif word in _SCALES and (part is not None or whole):
            scaled = (Decimal(1) if part is None else part) * _SCALES[word]
            if word == "hundred":
                part = scaled
            else:
                whole, part = whole + scaled, None
        elif word == "and" and (whole or (part is not None and part >= 100)) and not joined:
            joined = True
        else:
            end()
            found.append(word)
    end()
    return found
