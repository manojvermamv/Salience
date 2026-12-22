"""Proves that words are really in a text, and cuts a text into the sentences a claim can be made of.

A claim is one of the text's own sentences. Half of one can say the opposite: "It is false that Gen. Smith left." So
when it is not clear whether a full stop ends a sentence, what stands on both sides of it is left together.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator
from typing import Literal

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

# Case matters in all of these. They stand before a name, so none of them ends a sentence.
_TITLES = frozenset(
    "Mr Mrs Ms Mx Dr Prof Gen Maj Adm Col Lt Sgt Capt Cmdr Cpl Pvt Brig Supt Insp Sen Sens Rep Reps Gov "
    "Govs Sec Asst Messrs Rev Hon Pres Cllr St Ste Mt Ft Hr Hrn Fr Dipl Sr Sra Srta Dra Gral Lic Ing Arq "
    "Mme MM Mlle Mgr Exmo Exma Eng Sig Sigg Dott Avv On Geom Rag Mons".split()
)
# These can also end one.
_SHORT_FORMS = frozenset(
    "Jr Inc Corp Co Cos Ltd Bros Univ Dept Ave Blvd Rd Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec "
    "Mon Tue Tues Wed Thu Thurs Fri Sat Sun Ala Ariz Ark Calif Colo Conn Del Fla Ga Ill Ind Kan Ky La "
    "Mass Md Mich Minn Miss Mo Mont Neb Nev Okla Ore Pa Tenn Tex Va Vt Wash Wis Wyo al approx cf dept est "
    "etc excl govt incl pp vs Abt Hrsg Mio Mrd Tsd Std bspw bzw ca evtl exkl ggf inkl lt sog usw vgl zzgl "
    "Avda Cía EE UU aprox etcétera Cie env tél Cia Ltda ecc".split()
)
# These only before a number: "art. 5", but not "modern art. The museum".
_BEFORE_A_NUMBER = frozenset(
    "No no Nos nos Nr nr Nº nº Art art Arts arts Abs Abb Kap Ziff Rn Tab Vol vol Chap chap Cap cap Fig "
    "fig Figs figs Pág pág págs Pag pag pagg Núm núm núms Sec sec Ch ch Bd".split()
)
# Names that end in a mark.
_NAMES_WITH_MARK = frozenset("Yahoo Yum Jeopardy Joomla Kahoot".split())
# A capitalised word of so few letters may be a short form that is not listed, but these are none.
_LONGEST_SHORT_FORM = 4
_SHORT_WORDS = frozenset(
    "AI EU UK US UN USA NASA NATO TV PC CEO CFO CTO IPO GPU CPU App Web May June July Iran Iraq Asia Ohio "
    "Iowa Utah York Rome Oslo Bonn Meta Intel Sony Arm Ford Mars Euro Jahr Welt Land Yes Now War Law Act "
    "China Japan KI UE OMS".split()
)
# After a short form, only one of these surely begins a new sentence: "Acme Inc. The price" but not "Dr. Ruiz".
_STARTERS = frozenset(
    "The A An It He She They We This That These Those There In On At By For From With If When While As But And Its "
    "Their His Her However Meanwhile".split()
)
_SPEAKING = re.compile(r"\s+(?:\S{1,30}\s+){1,4}?(?:said|says|asked|asks|added|adds|told|wrote|writes)\b")

# What only says who spoke: "Ruiz wrote on Monday." It belongs to the quotation before it, also after a full stop.
_ONLY_SPEAKING = re.compile(
    r"\s+(?:[^\s.,;:]{1,30}\s+){1,9}?(?:said|says|wrote|writes|added|explained|replied|concluded)"
    r"(?:\s+(?:to|on|in|at|via|during|late|last|earlier)\s[^.,;:]{1,40})?\.(?=\s|$)"
)
_NEXT_WORD = re.compile(r"\s*(\S{1,30})")

_FEWEST_WORDS = 6
_MOST_WORDS = 45
# By language, first words (or first two, joined by "_") that need the sentence before them, or one who speaks.
_POINTS_BACK = {
    language: frozenset(words.replace("_", " ") for words in listed.split())
    for language, listed in {
        "en": "it its it's this that that's these those he he's his she she's her hers they they're their "
        "theirs them such i we we're our ours us my you your both another others and or but nor so yet "
        "also then thus hence therefore however meanwhile instead still moreover furthermore additionally "
        "besides otherwise nevertheless nonetheless similarly likewise consequently accordingly here "
        "neither there, the_latter the_former one_of_them one_of_these one_of_those some_of_them "
        "both_of_them because_of_this because_of_that if_so if_not even_so not_only the_same_is "
        "the_same_was the_same_goes as_a_result for_example for_instance in_contrast by_contrast "
        "in_addition in_response at_the_time on_the_contrary",
        "es": "él ella ello ellos ellas esto esta este estos estas eso esa ese esos esas aquel aquella aquello "
        "aquellos aquellas su sus suyo le les yo nosotros nosotras nuestro nuestra nuestros nuestras mi "
        "mis tú usted ustedes ambos ambas otro otra otros otras tal tales dicho dicha dichos dichas y e o "
        "u ni pero sino también tampoco además entonces así asimismo pues aquí allí por_eso por_ello "
        "por_tanto por_lo sin_embargo no_obstante en_cambio mientras_tanto es son era eran fue fueron "
        "por_ejemplo como_resultado en_consecuencia uno_de_ellos una_de_ellas ninguno_de_ellos si_es_así "
        "lo_mismo a_pesar_de_ello",
        "fr": "il ils elle elles lui eux ce c' cet cette ces cela ceci ça celui celle ceux celles son sa ses "
        "leur leurs je j' nous notre nos mon ma mes tu vous votre vos autre autres d'autres tel telle "
        "tels telles et ou mais donc or ni car cependant toutefois pourtant néanmoins ainsi aussi alors "
        "ensuite puis également d'ailleurs ici là en_revanche en_effet en_outre de_plus du_coup "
        "par_ailleurs par_conséquent au_contraire par_exemple l'un_d'eux l'un_d'entre l'une_d'elles "
        "aucun_d'eux ce_dernier cette_dernière",
        "de": "er sie es ihm ihn ihr ihre ihrem ihren ihrer ihnen sein seine seinem seinen seiner dies diese "
        "diesem diesen dieser dieses jene jener jenes solche solcher solches beide andere ich wir unser "
        "unsere unseren mein meine du und oder aber doch jedoch sondern denn auch so somit dann danach "
        "außerdem zudem dabei dadurch dafür dagegen daher damit darum davon dazu deshalb deswegen "
        "trotzdem dennoch allerdings hingegen stattdessen ebenso gleichzeitig hier dort letzterer "
        "letztere letzteres ersterer erstere ersteres dasselbe derselbe dieselbe infolgedessen "
        "zum_beispiel im_gegensatz einer_von_ihnen eine_von_ihnen keiner_von_ihnen das_gleiche "
        # "Das" alone is also "the".
        "das_ist das_sind das_war das_waren das_wird das_hat das_hatte das_kann das_soll das_sei "
        "das_bedeutet das_heißt das_zeigt das_macht das_gilt das_liegt das_sagte das_teilte",
        "pt": "ele ela eles elas isto isso aquilo este esta estes estas esse essa esses essas aquele aquela aqueles "
        "aquelas seu sua seus suas dele dela eu nós nosso nossa nossos nossas meu minha você vocês ambos ambas outro "
        "outra outros outras tal tais e ou nem mas porém contudo todavia entretanto também então assim portanto pois "
        "aqui ali além_disso no_entanto por_isso enquanto_isso é são era eram foi foram por_exemplo como_resultado "
        "um_deles uma_delas nenhum_deles o_mesmo a_mesma",
        "it": "lui lei egli ella esso essa essi esse loro questo questa questi queste quest' quello quella "
        "quelli quelle quell' ciò suo sua suoi sue io noi nostro nostra nostri nostre mio mia voi "
        "entrambi entrambe altro altra altri altre tale tali e ed o oppure né ma però tuttavia anche "
        "inoltre quindi dunque così allora poi infatti perciò pertanto qui lì è sono era erano "
        "per_esempio ad_esempio di_conseguenza uno_di_loro una_di_loro nessuno_di_loro "
        "lo_stesso la_stessa",
    }.items()
}

# English only. Words that are a sentence's verb wherever they stand.
_VERBS = frozenset(
    "is are was were am has have had does did do will would can cannot could may might must should shall said says "
    "told rose fell grew took gave became began won lost got went came saw kept met spent ran wrote brought thought "
    "knew drew drove flew broke chose spoke stood sought taught caught fought threw wore froze stole swore sank "
    "shrank sprang makes sells buys builds allows provides includes unveils announces introduces expects lets keeps "
    "brings comes goes holds means remains becomes rises falls grows reaches requires argues warns believes thinks "
    "knows wants gives takes gets begins continues delivers relies depends creates develops joins follows competes "
    "adds helps tells contains contain involves involve seeks seek represents represent maintains maintain carries "
    "wears remembers explains describes suggests believe expect allow provide include require announce continue "
    "become remain".split()
)
# These are also said of a thing ("a chip built for phones"), so what follows them counts.
_VERBS_OR_DESCRIPTIONS = frozenset(
    "made built bought sold led held found left paid sent seen given known shown".split()
)
# These are also names of things ("a report", "the use"), so what comes before them counts.
_VERBS_OR_NAMES = frozenset(
    "run runs make use uses need needs plan plans offer offers support supports help show shows showed give take get "
    "keep work works cost costs sell buy build hold mean report reports launch launches release releases claim claims "
    "hope hopes aim aims call calls mark marks move moves turn turns start starts end ends open opens close closes "
    "face faces cover covers power powers process processes design designs combine combines perform performs handle "
    "handles cut cuts hit hits set sets put puts beat beats lead leads read reads draw draws bring come go let want "
    "say think know see tell reach rise fall grow join follow compete add rely depend create develop deliver treat "
    "treats target targets matter matters account accounts extend extends highlight highlights feature features track "
    "tracks block blocks generate generates live lives stay stays".split()
)
_BEFORE_A_NAME = frozenset(
    "a an the to of for in on at by with from its their his her our your my this that these those which who new no "
    "any each every some more".split()
)
# "Called for" is said of someone who does it; "designed for" of a thing.
_DONE_FOR = frozenset("called asked paid applied opted looked waited searched voted pushed accounted".split())
_NOT_PAST = frozenset(
    "need speed seed feed breed bleed deed weed indeed hundred red bed shed sacred based limited advanced aged "
    "related so-called exceed proceed succeed embed".split()
)

# Words too common to say what a sentence is about.
_SMALL_WORDS = frozenset(
    "a an the and or but nor of for in on to with at by from as than then so if when while that this these those it "
    "its he his she her they their them we our us i my you your who whom whose which what where why how is are was "
    "were be been being am has have had do does did will would can could may might must should shall not no said say "
    "says also more most very just into over under about after before between during through up down out off there "
    "here all any each every some such only own same other new".split()
)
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

    One is left out when it is not sure that the sentence before it has ended, as after "Beta Inc. The price", or when
    it may itself be two.
    """
    return tuple(text[start:end] for start, end, is_sure in _places(text) if is_sure)


def ends_in_a_short_form(text: str) -> bool:
    """Whether the last stop may belong to a word such as "Gen." or "Inc.", and not end a sentence."""
    word = re.split(r"[\s(/'’-]", text[-20:].rstrip())[-1]
    short = word.removesuffix(".")
    return short != word and (short in _TITLES | _SHORT_FORMS or _is_dotted(short))


def _is_dotted(word: str) -> bool:
    """Whether a word, without its last stop, is an initial or like "U.S"."""
    return re.fullmatch(r"(?:[^\W\d_]{1,3}\.)*[^\W\d_]", word) is not None or (
        re.fullmatch(r"(?:[^\W\d_]{1,3}\.)+[^\W\d_]{1,3}", word) is not None
    )


def after_first_sentence(text: str) -> str:
    """The text from its second sentence on."""
    begins = [start for start, _, is_sure in _places(text) if is_sure]
    return text[begins[1] :] if len(begins) > 1 else ""


def stands_alone(sentence: str, language: str = "en") -> bool:
    """Whether the sentence is whole and can be understood without the one before it.

    `language` is a code such as "en" or "pt-BR". Only in English is a verb looked for. First words that point back are
    known for the languages in `_POINTS_BACK`; in any other, only the length and the end of a sentence can tell.
    """
    language = re.split(r"[-_]", language)[0].lower() or "en"
    words = [word for word in sentence.translate(_PLAIN).split() if any(map(str.isalnum, word))]
    if not _FEWEST_WORDS <= len(words) <= _MOST_WORDS:
        return False
    bare = [re.sub(r"^\W+|\W+$", "", word) for word in words]
    if bare[0].islower() or _points_back(words, bare, _POINTS_BACK.get(language, frozenset())):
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
        if word not in _SMALL_WORDS and (len(word) > 1 or word.isdigit()):
            found.add(word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word)
    return found


_KindOfEnd = Literal["end", "doubt", "none", "unknown"]


def _places(text: str) -> Iterator[tuple[int, int, bool]]:
    """Where each sentence begins and ends, and whether it is sure that it begins there."""
    # A word that the text also uses without a stop, or at the end of a paragraph, is no short form.
    words = frozenset(re.findall(rf"(?<![\w.])([^\W\d_]{{1,{_LONGEST_SHORT_FORM}}})(?!\w|\.(?!\s*(?:\n|$)))", text))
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
            yield offset + begin, offset + start + len(piece.rstrip()), is_sure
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
    if stop[0] in "!?." and mark.group()[-1] in "\"'”’»“":
        # “It works!” Smith said.
        says_who = _SPEAKING if stop[0] in "!?" else _ONLY_SPEAKING
        if says_who.match(paragraph, end):
            return "none"
        if stop[0] in "!?":
            return "end"
    # The word before the stop. No short form is long, so only a little of the paragraph is looked at.
    word = re.split(r"[\s(\[“\"«„]", paragraph[max(0, mark.start() - 30) : mark.start()])[-1].lstrip("'‘’")
    # "Gen" of "Lt.-Gen", but "Covid-19" and "didn't" are words of their own.
    last_part = re.split(r"[/'’-]", word)[-1]
    if stop == "!" and word in _NAMES_WITH_MARK:
        return "none"
    if stop[0] == "…" or stop.startswith(".."):
        # Words are left out, or the sentence goes on after a pause.
        return "doubt"
    if stop != ".":
        return "end"
    if last_part in _TITLES or (last_part in _BEFORE_A_NUMBER and next_word[0].isdigit()):
        return "none"
    may_be_short = (
        last_part in _SHORT_FORMS
        or _is_dotted(word)
        # A day in "23. Dezember", or a number in a list.
        or (word.isdigit() and len(word) <= 2)
    )
    if may_be_short:
        return "doubt" if next_word in _STARTERS else "none"
    is_unknown = word.isalpha() and word[0].isupper() and len(word) <= _LONGEST_SHORT_FORM and word not in words
    if is_unknown and word not in _SHORT_WORDS:
        return "doubt" if next_word in _STARTERS else "unknown"
    return "end"


def _points_back(words: list[str], bare: list[str], pointing: frozenset[str]) -> bool:
    first, second, third = (word.lower() for word in bare[:3])
    # "C'est" begins with a word that lost its last letter. "There," is a place, "There are" is not.
    shortened, with_comma = first.split("'", 1)[0] + "'", words[0].lower().lstrip("\"'(")
    # "They" of "they've".
    alone = re.sub(r"'(?:ll|ve|d|s|re|m)$", "", first)
    return not pointing.isdisjoint((first, alone, shortened, with_comma, f"{first} {second}", f"{first} {second} {third}"))


def _is_finished(sentence: str) -> bool:
    end = sentence.rstrip().rstrip("\"'”’»“)]」』）")
    if re.split(r"[\s(/'’-]", end)[-1].removesuffix(".") in _TITLES:
        return False
    return end.endswith((".", "!", "?", "。", "！", "？")) and not end.endswith("..")


def _is_one(sentence: str) -> bool:
    """Whether no other sentence begins right after a stop, without a space: "of research.Acme builds"."""
    return re.search(r"[^\W\d_]{3}[.!?][^\W\d_a-zß-ÿ][^\W\d_]", sentence) is None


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
        describes = lower not in _DONE_FOR and re.match(r"for\b|by\b(?! \d)", after) is not None
        if lower in _VERBS or lower == "there's" or re.search(r"(?:n't|'ll|'re|'ve)$", lower):
            return True
        if lower in _VERBS_OR_DESCRIPTIONS and not describes:
            return True
        if at and lower in _VERBS_OR_NAMES and before not in _BEFORE_A_NAME:
            return True
        # A capital letter inside a sentence is a name's: "United".
        is_past = at > 0 and word.islower() and word.endswith("ed") and len(word) > 3 and word not in _NOT_PAST
        if is_past and not describes and before not in _BEFORE_A_NAME:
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
        # A minus sign, a range or a compound word. A long dash stands between two parts of a sentence.
        return text[places[start - 1]] not in "—―" and (first.isdigit() or further.isalnum())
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
        return last.isdigit() and _is_group_of_three(plain[end + 1 : end + 5])
    if last in ".,":
        return after.isdigit() and plain[end - 2 : end - 1].isdigit()
    if not last.isalnum():
        return False
    if after == "-":
        return text[places[end]] not in "—―" and further.isalnum()
    if after == "'":
        return further.isalpha()
    return after.isalnum() or (last.isdigit() and (after == "%" or (after in ".,/:" and further.isdigit())))


def _is_group_of_three(text: str) -> bool:
    return len(text) >= 3 and text[:3].isdigit() and not text[3:4].isdigit()
