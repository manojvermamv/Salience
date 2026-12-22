"""Proves that words are really in a text, and cuts a text into the sentences a claim can be made of.

A claim is one of the text's own sentences. So when it is not clear where a sentence ends, two are left together:
a long piece is turned down later, while half a sentence could say something its author never said.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator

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

# Case matters: "Art." may be a short form, "art." ends a sentence.
_SHORT_FORMS = frozenset(
    "Mr Mrs Ms Mx Dr Prof Sr Jr St Gen Sen Rep Gov Lt Col Sgt Capt Cmdr Rev Hon Pres Mt Ft Inc Corp Co Cos Ltd Bros "
    "Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec Mon Tue Tues Wed Thu Thurs Fri Sat Sun "
    "Fig Figs Vol Dept Univ Ave Blvd Rd vs etc approx pp ca cf Nos".split()
)
# After a short form, only one of these surely begins a new sentence: "Acme Inc. The price" but not "Dr. Ruiz".
_STARTERS = frozenset(
    "The A An It He She They We This That These Those There In On At By For From With If When While As But And Its "
    "Their His Her However Meanwhile".split()
)
_SPEAKING = re.compile(r"\s+(?:\S{1,30}\s+){1,4}?(?:said|says|asked|asks|added|adds|told|wrote|writes)\b")

_NEXT_WORD = re.compile(r"\s*(\S{1,30})")

_FEWEST_WORDS = 6
_MOST_WORDS = 45
_POINTS_BACK = frozenset(
    "it its it's this that that's these those he he's his she she's her hers they they're their theirs them such "
    "i we we're our ours us my you your both another others and or but nor so yet also then thus hence therefore "
    "however meanwhile instead still moreover furthermore additionally besides otherwise nevertheless nonetheless "
    "similarly likewise consequently accordingly here".split()
)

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
    """The text's sentences, each exactly as it stands there."""
    return tuple(text[start:end] for start, end in _places(text))


def stands_alone(sentence: str) -> bool:
    """Whether the sentence is whole and can be understood without the one before it."""
    words = [word for word in sentence.translate(_PLAIN).split() if any(map(str.isalnum, word))]
    if not _FEWEST_WORDS <= len(words) <= _MOST_WORDS:
        return False
    bare = [re.sub(r"^\W+|\W+$", "", word) for word in words]
    first = bare[0]
    if first.islower() or first.lower() in _POINTS_BACK:
        return False
    return _is_finished(sentence) and _quotations_are_closed(sentence) and _has_verb(bare)


def find(quote: str, text: str) -> tuple[int, int] | None:
    """Where the quote's exact words are in the text, or None.

    Only the kind of space, quotation mark and hyphen may differ. Part of a word or of a number is not a match:
    "5 million" is not in "1.5 million".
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
    places = list(_places(text))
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


def _places(text: str) -> Iterator[tuple[int, int]]:
    """Where each sentence begins and ends."""
    start = 0
    for mark in _PARAGRAPH_END.finditer(text):
        yield from _places_in_paragraph(text[start : mark.start()], start)
        start = mark.end()
    yield from _places_in_paragraph(text[start:], start)


def _places_in_paragraph(paragraph: str, offset: int) -> Iterator[tuple[int, int]]:
    held = _held_together(paragraph)
    begins = [begin for begin, _ in held]
    start = 0
    ends = [mark.end() for mark in _SENTENCE_END.finditer(paragraph) if _ends_sentence(paragraph, mark)]
    for end in [*ends, len(paragraph)]:
        around = bisect_right(begins, end) - 1
        if around >= 0 and end < held[around][1] and end < len(paragraph):
            continue
        piece = paragraph[start:end]
        if piece.strip():
            begin = start + len(piece) - len(piece.lstrip())
            yield offset + begin, offset + start + len(piece.rstrip())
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


def _ends_sentence(paragraph: str, mark: re.Match[str]) -> bool:
    end = mark.end()
    following = _NEXT_WORD.match(paragraph, end)
    if following is None:
        return True
    next_word = following.group(1)
    if next_word[0].islower():
        return False
    stop = mark.group()
    if stop[0] in "!?" and len(stop) > 1 and stop[-1] in "\"'”’»“":
        # “It works!” Smith said.
        return _SPEAKING.match(paragraph, end) is None
    if stop != ".":
        return True
    # The word before the stop. No short form is long, so only a little of the paragraph is looked at.
    word = re.split(r"[\s(\[“\"‘'«„-]", paragraph[max(0, mark.start() - 30) : mark.start()])[-1]
    if word in ("No", "no"):
        return not next_word[0].isdigit()
    is_short = (
        word in _SHORT_FORMS
        or (len(word) == 1 and word.isalpha())
        or re.fullmatch(r"(?:[^\W\d_]{1,3}\.)+[^\W\d_]{1,3}", word) is not None
        # A day in "23. Dezember", or a number in a list.
        or (word.isdigit() and len(word) <= 2)
    )
    return not is_short or next_word in _STARTERS


def _is_finished(sentence: str) -> bool:
    end = sentence.rstrip().rstrip("\"'”’»“)]」』）")
    return end.endswith((".", "!", "?", "。", "！", "？")) and not end.endswith("..")


def _quotations_are_closed(sentence: str) -> bool:
    # A straight mark after a number is taken for inches.
    if len(re.findall(r'(?<!\d)"', sentence)) % 2:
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
    """The text with one kind of space, quotation mark and hyphen, and where each of its characters came from."""
    plain: list[str] = []
    places: list[int] = []
    for place, character in enumerate(text.translate(_PLAIN)):
        if character in _UNSEEN:
            continue
        if character.isspace():
            if plain and plain[-1] == " ":
                continue
            character = " "
        plain.append(character)
        places.append(place)
    return "".join(plain), places


def _cuts_before(plain: str, start: int, text: str, places: list[int]) -> bool:
    """Whether a match that begins here leaves out the beginning of a word or number."""
    if start == 0:
        return False
    before, first = plain[start - 1], plain[start]
    further = plain[start - 2] if start > 1 else " "
    if first in ".,":
        return before.isdigit() and plain[start + 1 : start + 2].isdigit()
    if not first.isalnum():
        return False
    if before == "-":
        # A minus sign, a range or a compound word. A long dash stands between two parts of a sentence.
        return text[places[start - 1]] not in "—―" and (first.isdigit() or further.isalnum())
    return before.isalnum() or (before in ".," and first.isdigit() and further.isdigit())


def _cuts_after(plain: str, end: int, text: str, places: list[int]) -> bool:
    """Whether a match that ends here leaves out the end of a word or number."""
    if end == len(plain):
        return False
    last, after = plain[end - 1], plain[end]
    further = plain[end + 1 : end + 2]
    if last in ".,":
        return after.isdigit() and plain[end - 2 : end - 1].isdigit()
    if not last.isalnum():
        return False
    if after == "-":
        return text[places[end]] not in "—―" and further.isalnum()
    if after == "'":
        return further.isalpha()
    return after.isalnum() or (last.isdigit() and (after == "%" or (after in ".," and further.isdigit())))
