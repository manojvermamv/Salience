"""Whether a sentence names who or what it is about.

"The company said profits rose" can be said of any company, and any other article seems to bear it out. A capital letter
shows a name, except where every word has one: at the start of a sentence, and on a German noun.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from functools import lru_cache
from typing import NamedTuple

from salience.research.reserve_marks import SMALL_WORDS
from salience.research.word_lists import COMMON_WORDS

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
# Words that open a sentence and are no name: the small ones, the common ones up to five letters, and these.
_OPENERS = (
    frozenset(word.casefold() for word in COMMON_WORDS)
    | frozenset(word for listed in SMALL_WORDS.values() for word in listed.split())
    | frozenset(
        (
            "yesterday although because despite another several people everybody everyone nobody nothing everything "
            "somebody someone perhaps sometimes almost nearly around since until without within earlier recently finally "
            "elsewhere however moreover instead according together whether critics experts officials researchers "
            "scientists workers eleven twelve twenty thirty forty fifty sixty seventy eighty ninety hundreds thousands "
            "millions dozens "
            "gestern nachdem obwohl wegen trotz jetzt damals beide einige mehrere allein etwa rund knapp insgesamt "
            "inzwischen zuletzt zudem laut jeder jede niemand jemand kein keine man zwei drei vier fünf sechs sieben "
            "neun zehn elf zwölf zwanzig hunderte tausende "
            "pendant malgré selon plusieurs quelques certains chaque lors dès parmi enfin quatre onze douze vingt "
            "durante según algunos varios cada aunque mientras tras además casi unos cuatro once doce veinte "
            "secondo alcuni molti ogni mentre quasi circa intanto quattro cinque undici dodici venti "
            "segundo alguns vários embora enquanto após quase cerca quatro cinco onze doze vinte"
        ).split()
    )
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
_BEFORE_A_NOUN = re.compile(r"(?!(?:mit|laut)$)(?:das|im|am|zum|zur|beim|vom|ins|ans|mehr|viel|\d.*|\w+(?:e|en|er|es|em|t))")

_GERMAN_ARTICLE = re.compile(r"d(?:er|ie|as|en|em|es)|k?ein\w*|im|am|zum|zur|beim|vom|ins|ans")


class _Word(NamedTuple):
    text: str
    before: str  # the word before it, in small letters; empty for the first
    is_apart: bool  # from that word, by a comma or the like
    is_first: bool  # of its sentence, or of a quotation in it

    @property
    def is_capital(self) -> bool:
        return self.text[0].isupper()

    @property
    def names_nobody(self) -> bool:
        return self.text.casefold() in _NAMES_NOBODY or self.text.removesuffix("s").casefold() in _NAMES_NOBODY

    @property
    def is_opener(self) -> bool:
        return re.split(r"['’]", self.text)[0].casefold() in _OPENERS

    @property
    def has_inner_capital(self) -> bool:
        """BASF, OpenChip: a name wherever it stands."""
        return not self.names_nobody and any(letter.isupper() for letter in self.text[1:])


def names_someone(sentence: str, article: Sequence[str], language: str) -> bool:
    """Whether at least one name in the sentence says who or what it is about.

    Days, months and nationalities do not, nor does a place in "in Ghent". A first word may be a name unless it is a
    common one or the article also uses it as an ordinary word. Where letters have no capitals nobody can tell, so the
    answer is yes.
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
        word.has_inner_capital
        or (word.text not in ordinary and not word.is_opener if word.is_first else word.text in names)
        for word in words
        if word.is_capital and not word.names_nobody and word not in places
    )


def _words(sentence: str) -> Iterator[_Word]:
    before, end = "", 0
    for found in _WORD.finditer(sentence):
        between = sentence[end : found.start()]
        text = re.sub(r"['’]s?$", "", found[0].rstrip(".-&"))
        yield _Word(text or found[0], before, not between.isspace(), not before or bool(_OPENS.search(between)))
        before, end = found[0].casefold(), found.end()


@lru_cache(maxsize=4)
def _names(article: tuple[str, ...], language: str) -> tuple[frozenset[str], frozenset[str]]:
    """The words that the article uses as names inside a sentence, and those that it uses as ordinary words."""
    sentences = [list(_words(sentence)) for sentence in article]
    words = [word for sentence in sentences for word in sentence]
    ordinary = {word.text.capitalize() for word in words if word.text.islower()}
    if language != "de":
        return frozenset(word.text for word in words if word.is_capital and not word.is_first), frozenset(ordinary)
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
    nouns = {word.text for word in words if not word.is_first and _BEFORE_A_NOUN.fullmatch(word.before)} - names
    used: dict[str, int] = {}
    for word in words:
        used[word.text] = used.get(word.text, 0) + 1
    names |= {word.text for word in words if word.is_capital and used[word.text] > 1 and word.text not in nouns}
    # A verb can stand before a name too, so only what stands behind an article is surely no name.
    ordinary |= {word.text for word in words if not word.is_first and _GERMAN_ARTICLE.fullmatch(word.before)} - names
    return frozenset(names), frozenset(ordinary)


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
            is_place = (is_place or before in says_where) and not word.is_apart
            if is_place:
                places.add(word)
        else:
            is_place = False
    return places
