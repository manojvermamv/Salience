"""Whether a sentence names who or what it is about.

"The company said profits rose" can be said of any company, and any other article seems to bear it out. A capital letter
shows a name, except where every word has one: at the start of a sentence, and on a German noun.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from functools import lru_cache
from typing import NamedTuple

# Capitals that name nobody in particular. First days and amounts, of which German puts some beside another noun.
_DAYS_AND_AMOUNTS = frozenset(
    (
        "monday tuesday wednesday thursday friday saturday sunday january february march april may june july august "
        "september october november december christmas easter montag dienstag mittwoch donnerstag freitag samstag "
        "sonnabend sonntag januar februar märz mai juni juli oktober dezember weihnachten ostern "
        "million millionen milliarde milliarden prozent euro dollar franken pfund kilo kilogramm gramm liter meter "
        "kilometer tonne tonnen hektar grad uhr stunde stunden tag tage tagen woche wochen monat monate monaten jahr "
        "jahre jahren stück ende anfang mitte"
    ).split()
)
_NAMES_NOBODY = _DAYS_AND_AMOUNTS | frozenset(
    (
        # Nationalities: "the German company".
        "american african asian european british english scottish welsh irish french german austrian swiss italian "
        "spanish portuguese dutch belgian danish swedish norwegian finnish polish czech slovak hungarian romanian "
        "bulgarian greek turkish russian ukrainian chinese japanese korean indian pakistani indonesian vietnamese thai "
        "israeli iranian iraqi egyptian nigerian kenyan canadian mexican brazilian argentine chilean colombian "
        "australian arab latin western eastern northern southern "
        # Offices and bodies, when nothing else is said.
        "mr mrs ms dr prof president prime minister chancellor king queen prince princess senator governor mayor judge "
        "justice chairman chairwoman director company group board bank court council government ministry parliament "
        "congress senate state city police army church internet web covid i i'm i'd i've i'll "
        "ai ki ia it ceo cfo cto coo tv pc pr hr gdp bip pib pil dna dns pdf cctv gps usb led cd dvd sms app co2 id ok"
    ).split()
)
# "In Ghent" says where, not who. By language, or for one that is not here all of them.
_IN = {
    "en": "in",
    "de": "in im",
    "fr": "à en au aux dans",
    "es": "en",
    "it": "a ad in nel nella nell'",
    "pt": "em no na nos nas",
}
# What can stand between "in" and the place.
_BEFORE_A_PLACE = frozenset("the la le les el los las der den central northern southern eastern western nearby".split())
_WORD = re.compile(r"[^\W_][\w'’&.-]*")
_OPENS = re.compile(r"[\"“”„«»‘:(\[.!?…]")
# Before a German noun that is no name: an article, a number or anything else that ends as an adjective or a verb does.
_BEFORE_A_NOUN = re.compile(r"(?!(?:mit|laut)$)(?:d(?:er|ie|as|en|em|es)|im|am|zum|zur|beim|vom|ins|ans|mehr|viel|\d.*|\w+(?:e|en|er|es|em|t))")


class _Word(NamedTuple):
    text: str
    before: str  # the word before it, in small letters; empty for the first
    is_first: bool  # of its sentence, or of a quotation in it

    @property
    def is_capital(self) -> bool:
        return self.text[0].isupper()

    @property
    def names_nobody(self) -> bool:
        return self.text.casefold() in _NAMES_NOBODY or self.text.removesuffix("s").casefold() in _NAMES_NOBODY

    @property
    def has_inner_capital(self) -> bool:
        """BASF, OpenChip: a name wherever it stands."""
        return not self.names_nobody and any(letter.isupper() for letter in self.text[1:])


def names_someone(sentence: str, article: Sequence[str], language: str) -> bool:
    """Whether at least one name in the sentence says who or what it is about.

    Days, months and nationalities do not, nor does a place in "in Ghent". A first word only counts when the article
    uses it as a name elsewhere. Where letters have no capitals nobody can tell, so the answer is yes.
    """
    language = re.split(r"[-_]", language)[0].casefold()
    letters = [letter for letter in sentence if letter.isalpha()]
    if letters and sum(letter.isupper() or letter.islower() for letter in letters) * 2 < len(letters):
        return True
    words = list(_words(sentence))
    if not any(word.text.islower() and len(word.text) > 3 for word in words):
        return False  # A headline, or nothing at all.
    names, ordinary = _names(tuple(article) if sentence in article else (*article, sentence), language)
    places = _places(words, language)
    return any(
        word.has_inner_capital or (word.text in names and not (word.is_first and word.text.casefold() in ordinary))
        for word in words
        if word.is_capital and not word.names_nobody and word not in places
    )


def _words(sentence: str) -> Iterator[_Word]:
    before, end = "", 0
    for found in _WORD.finditer(sentence):
        is_first = not before or _OPENS.search(sentence, end, found.start()) is not None
        text = re.sub(r"['’]s?$", "", found[0].rstrip(".-&"))
        yield _Word(text or found[0], before, is_first)
        before, end = found[0].casefold(), found.end()


@lru_cache(maxsize=4)
def _names(article: tuple[str, ...], language: str) -> tuple[frozenset[str], frozenset[str]]:
    """The words that the article uses as names, and those it also uses without a capital."""
    sentences = [list(_words(sentence)) for sentence in article]
    words = [word for sentence in sentences for word in sentence]
    ordinary = frozenset(word.text for word in words if word.text.islower())
    if language != "de":
        return frozenset(word.text for word in words if word.is_capital and not word.is_first), ordinary
    # Two in a row are a name: "Fennel Bank", "Bürgermeister Huber".
    names = {
        name
        for sentence in sentences
        for one, two in zip(sentence, sentence[1:], strict=False)
        if all(word.is_capital and not word.is_first for word in (one, two))
        and not {one.text.casefold(), two.text.casefold()} & _DAYS_AND_AMOUNTS
        for name in (one.text, two.text)
    }
    # So is a word that is used more than once, and never as a noun is.
    nouns = {word.text for word in words if not word.is_first and _BEFORE_A_NOUN.fullmatch(word.before)}
    used: dict[str, int] = {}
    for word in words:
        used[word.text] = used.get(word.text, 0) + 1
    names |= {word.text for word in words if word.is_capital and used[word.text] > 1 and word.text not in nouns}
    return frozenset(names), ordinary


def _places(words: list[_Word], language: str) -> set[_Word]:
    """The capitalised words that follow an "in"."""
    says_where = set((_IN.get(language) or " ".join(_IN.values())).split())
    places: set[_Word] = set()
    is_place = False
    for number, word in enumerate(words):
        if word.is_capital and word.text.casefold() not in says_where:
            before = word.before
            if before in _BEFORE_A_PLACE and number > 1:
                before = words[number - 1].before
            is_place = is_place or before in says_where
            if is_place:
                places.add(word)
        else:
            is_place = False
    return places
