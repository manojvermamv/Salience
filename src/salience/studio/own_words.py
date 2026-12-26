"""How a checked claim is told: in its own words, with who says it, and whole or not at all.

A claim that holds something back is a plan, a fear, hearsay, or says that somebody did wrong. A small model takes that
for the plain fact, so such a claim is told in no words but its own, and nothing else in the video may speak of it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from pydantic import Field

from salience.research.blame import names_a_wrong
from salience.research.reserve import has_reserve
from salience.research.reserve_marks import SMALL_WORDS
from salience.studio.figures import dates
from salience.studio.writing import ScriptClaim, holds_its_source, is_said_by, source_sentence, without_month

LONGEST_LINE = 600  # letters, as `Line.text`

# The words around a claim that needs its source, and before one that sources disagree about. The colon keeps the
# claim's sentence as it is, where a comma would change the order of its words or need a small first letter.
_TOLD: dict[str, tuple[str, str]] = {
    "en": ("According to {who}: {text}", "Sources disagree about this: {text}"),
    "de": ("Laut {who}: {text}", "Darüber sind sich die Quellen nicht einig: {text}"),
    "fr": ("Selon {who} : {text}", "Les sources ne sont pas d'accord sur ce point : {text}"),
    "es": ("Según {who}: {text}", "Las fuentes no coinciden en esto: {text}"),
    "it": ("Secondo {who}: {text}", "Le fonti non sono d'accordo su questo: {text}"),
    "pt": ("Segundo {who}: {text}", "As fontes não concordam sobre isto: {text}"),
}
# How an English sentence can begin with a word that is no name, so that it loses its capital after a comma. After any
# but the first three a capital means that a name begins there: "One Direction".
_PLAIN_OPENING = re.compile(
    r"(?:The|An?)\b|(?:It|Its|This|These|Those|That|They|Their|There|He|His|She|Her|We|Our|You|Your|Some|Many|Most|More"
    r"|Few|Fewer|Less|All|Both|Each|Every|No|None|Nobody|Several|Another|Any|Only|Just|About|Around|Almost|Nearly|In|On"
    r"|At|By|For|From|With|Without|Within|Between|Before|After|During|Since|Until|While|When|Where|If|Because|Although"
    r"|As|Through|Across|Despite|Instead|One|Two|Three|Four|Five|Six|Seven|Eight|Nine|Ten|Half|People|Researchers"
    r"|Scientists|Engineers|Workers|Experts|Officials|Companies|Prices)\b(?!\s+[A-Z])"
)
# In front of a claim that needs a month and names no source. "In May 2026: ..." could be the date of what happened.
_REPORTED = {
    "en": "As reported {when}: {text}",
    "de": "Wie {when} berichtet: {text}",
    "fr": "Comme rapporté {when} : {text}",
    "es": "Según se informó {when}: {text}",
    "it": "Come riportato {when}: {text}",
    "pt": "Como noticiado {when}: {text}",
}
# How a month is said in each language.
_IN = {"en": "in", "de": "im", "fr": "en", "es": "en", "it": "a", "pt": "em"}
_WORD = re.compile(r"\w+")
_SMALL = frozenset(word for listed in SMALL_WORDS.values() for word in listed.split())
_STEM = 4  # letters that "replace", "replaced" and "replacing" share
# What speaks of the claim before it, and takes something away from that: "The company denies this."
_POINTS_BACK = re.compile(
    r"^(?:this|that|these|those|such|neither|either|so|but|however|yet|still|instead|it|they|he|she)\b"
    r"|\b(?:this|that|these|those|it|them)(?=\s*[.,;:!?]|$)"
    r"|\b(?:den(?:y|ies|ied)|reject\w*|disput\w+|contest\w*|refut\w+|contradict\w*)"
    r" the (?:claims?|accusations?|allegations?|charges?|reports?|findings?)\b",
    re.IGNORECASE,
)
_TAKES_BACK = re.compile(
    r"\b(?:not|never|no|only|cannot|\w+n['’]t|wrong|false|untrue|mistaken|but|however|den(?:y|ies|ied)|reject\w*"
    r"|disput\w+|contest\w*|refut\w+|contradict\w*|doubt\w*|unclear|withdr\w+)\b",
    re.IGNORECASE,
)


class BriefClaim(ScriptClaim):
    """A checked claim, with what the maker has to know to tell it rightly. The writer is not told these."""

    holds_back: bool = False  # it may only be said in its own words
    is_disputed: bool = False  # sources disagree about it, and a person kept it all the same
    is_compared: bool = True  # False when nobody compared it with other sources, and a person kept it all the same
    # The month that has to be said with it, such as "March 2025", in the video's language and without "in".
    said_when: str = Field(default="", max_length=60)
    said_at: str = Field(default="", max_length=200)  # the source's name in full, where `said_by` is a shorter one


def brief_claim(
    claim_id: str,
    text: str,
    language: str,
    *,
    said_by: str = "",
    said_when: str = "",
    said_at: str = "",
    is_disputed: bool = False,
    blames: bool = False,
    is_compared: bool = True,
) -> BriefClaim:
    """Whether it holds something back is worked out here, once for all who tell it. `blames` is what the claim check
    found: that somebody is said to have done wrong, in words that no list has."""
    return BriefClaim(
        claim_id=claim_id,
        text=text,
        said_by=said_by,
        said_when=said_when,
        said_at=said_at,
        holds_back=is_disputed or blames or has_reserve(text) or names_a_wrong(text, language),
        is_disputed=is_disputed,
        is_compared=is_compared,
    )


def can_be_told_in(language: str) -> bool:
    """Whether it is known how to say in this language whose word something is."""
    return _plain(language) in _TOLD


def is_told_as_disputed(text: str, language: str) -> bool:
    """Whether a line says of itself that sources disagree."""
    begins = _TOLD.get(_plain(language), _TOLD["en"])[1].partition("{text}")[0]
    return text.startswith(begins)


def in_english(language: str) -> bool:
    return _plain(language) == "en"


def own_words(claim: ScriptClaim, language: str, after: Sequence[ScriptClaim] = ()) -> str:
    """The claim as a line, with who says it and from when it is where that has to be said. It can be longer than a
    line may be.

    `after` are the claims of the line that is spoken right before. Without them the words are right in any place.
    """
    return fronted(claim.text, claim, language, after)


# One question that opens a text, and what follows it. People stay for a question and leave at a footnote.
_OPENING_QUESTION = re.compile(r"([^.!?…]{2,160}\?)\s+(\S.*)", re.DOTALL)
_ANOTHER_QUESTION = re.compile(r"[^.!?…]*\?")


def _behind_a_question(text: str) -> tuple[str, str] | None:
    """A text's one opening question and the rest, which states something. None for any other text."""
    found = _OPENING_QUESTION.fullmatch(text)
    return None if found is None or _ANOTHER_QUESTION.match(found[2]) else (found[1], found[2])


def fronted(text: str, claim: ScriptClaim, language: str, after: Sequence[ScriptClaim] = ()) -> str:
    """A text about the claim, with who says it and from when it is in front, where that has to be said. Behind one
    opening question, which states nothing, and in front of what answers it. That sources disagree is said first."""
    parts = None if isinstance(claim, BriefClaim) and claim.is_disputed else _behind_a_question(text)
    if parts is None:
        return _front_first(text, claim, language, after)
    told = fronted(parts[1], claim, language, after)
    return text if told == parts[1] else f"{parts[0]} {told}"


def _front_first(text: str, claim: ScriptClaim, language: str, after: Sequence[ScriptClaim]) -> str:
    plain = _plain(language)
    told_by, disagree = _TOLD.get(plain, _TOLD["en"])
    when = "" if _is_known_from(after, claim) else _month_to_say(claim, text, language)
    follows = plain == "en" and _PLAIN_OPENING.match(text) is not None  # after a comma, with a small first letter
    in_when = _in(when, language)
    if claim.said_by and not holds_its_source(claim.said_by, text):
        if when:
            text = told_by.format(who=f"{claim.said_by} {in_when}", text=text)
        elif follows:
            text = f"According to {claim.said_by}, {text[0].lower()}{text[1:]}"
        else:
            text = told_by.format(who=claim.said_by, text=text)
    elif when:
        text = _REPORTED.get(plain, _REPORTED["en"]).format(when=in_when, text=text)
    return disagree.format(text=text) if isinstance(claim, BriefClaim) and claim.is_disputed else text


def without_front(line: str, claims: Sequence[ScriptClaim], language: str) -> str | None:
    """What a line says behind the words that code put in front of it, with the month or without. None when its front is
    another one. A line about claims that need no front is all of it."""
    if not have_one_front(claims):
        return None
    claim = claims[0]
    parts = _behind_a_question(line)
    behind = without_front(parts[1], claims, language) if parts is not None else None
    if parts is not None and behind is not None:
        whole = f"{parts[0]} {behind}"
        if any(fronted(whole, claim, language, after) == line for after in ((), claims[:1])):
            return whole
    for after in ((), claims[:1]):
        for sample in ("§", "The §"):  # the front depends on how the text begins
            whole = fronted(sample, claim, language, after)
            opening = sample.partition("§")[0]
            front = whole[: whole.index("§") - len(opening)]
            rest = line.removeprefix(front)
            for text in (rest, rest[:1].upper() + rest[1:]):
                # A line from before a question came first has its front before the question.
                told = (fronted(text, claim, language, after), _front_first(text, claim, language, after))
                if text and line.startswith(front) and line in told:
                    return text
        opening = _own_sentence(claim, language, after)
        if opening and line.startswith(opening) and line != opening:
            return line.removeprefix(opening)
    return None


def with_its_source_first(text: str, claim: BriefClaim, language: str, after: Sequence[ScriptClaim] = ()) -> str | None:
    """A text about the claim with who says it, and from when it is, in a sentence of its own. None where that cannot
    be said."""
    opening = _own_sentence(claim, language, after)
    return f"{opening}{text}" if opening and not holds_its_source(claim.said_by, text) else None


def _own_sentence(claim: ScriptClaim, language: str, after: Sequence[ScriptClaim]) -> str:
    if not claim.said_by or _plain(language) != "en" or (isinstance(claim, BriefClaim) and claim.is_disputed):
        return ""
    when = "" if not isinstance(claim, BriefClaim) or _is_known_from(after, claim) else claim.said_when
    return source_sentence(claim.said_by, _in(when, language) if when else "")


def have_one_front(claims: Sequence[ScriptClaim]) -> bool:
    """Whether the same words can stand in front of all of them."""
    return len({(one.said_by, one.said_when if isinstance(one, BriefClaim) else "") for one in claims}) == 1


def names_the_source(text: str, claim: ScriptClaim) -> bool:
    """Whether a text has the name of who says it, and not from the claim."""
    words = _WORD.findall(re.sub(r"^the\s+", "", claim.said_by.strip(), flags=re.IGNORECASE))
    name = re.compile(rf"(?<!\w){r'\W+'.join(map(re.escape, words))}(?!\w)", re.IGNORECASE)
    return bool(words) and name.search(text) is not None and name.search(claim.text) is None


def bare(claims: Iterable[BriefClaim]) -> list[BriefClaim]:
    """The claims as a text behind the front is compared with them."""
    return [claim.model_copy(update={"said_by": "", "said_when": ""}) for claim in claims]


def _month_to_say(claim: ScriptClaim, text: str, language: str) -> str:
    """The month that a text about this claim has to say and does not."""
    when = claim.said_when if isinstance(claim, BriefClaim) else ""
    return "" if when and _after_the_month(claim, text, language) is not None else when


def _after_the_month(claim: ScriptClaim, text: str, language: str) -> str | None:
    """The text without the month it was said in, or None when it does not say that. The front that says it can stand
    behind one opening question, where `fronted` puts it."""
    when = claim.said_when if isinstance(claim, BriefClaim) else ""
    if not when:
        return None
    parts = _behind_a_question(text)
    behind = _after_the_month(claim, parts[1], language) if parts is not None else None
    if parts is not None and behind is not None:
        return f"{parts[0]} {behind}"
    plain, in_when = _plain(language), _in(when, language)
    text = text.removeprefix(_TOLD.get(plain, _TOLD["en"])[1].format(text=""))
    reported = _REPORTED.get(plain, _REPORTED["en"]).format(when=in_when, text="")
    if text.startswith(reported):
        return text.removeprefix(reported)
    return without_month(claim.said_by, in_when, text)


def without_months(text: str, claims: Iterable[ScriptClaim], language: str) -> str:
    """The text without the months from which its sources' words are."""
    for claim in claims:
        rest = _after_the_month(claim, text, language)
        text = text if rest is None else rest
    return text


def _in(when: str, language: str) -> str:
    return f"{_IN.get(_plain(language), 'in')} {when}"


def _is_known_from(after: Sequence[ScriptClaim], claim: ScriptClaim) -> bool:
    """Whether the line before has just said the month of this one: it told nothing but this source's words from it."""
    if not isinstance(claim, BriefClaim) or not claim.said_by or not claim.said_when or not after:
        return False
    return all(
        isinstance(one, BriefClaim) and (one.said_by, one.said_when) == (claim.said_by, claim.said_when)
        for one in after
    )


def month_left_out(
    text: str, claims: Iterable[ScriptClaim], language: str, after: Sequence[ScriptClaim] = ()
) -> str:
    """The first month that a text leaves out though the line before does not say it either, or nothing."""
    needed = (claim for claim in claims if not _is_known_from(after, claim) and not _has_its_month(claim, text))
    return next(filter(None, (_month_to_say(claim, text, language) for claim in needed)), "")


def _has_its_month(claim: ScriptClaim, text: str) -> bool:
    """Whether a text gives the claim's own date, and that is from the month in which the source said it: then it is
    clear how new this is. A date that the claim does not have can be anything's."""
    when = dates(claim.said_when) if isinstance(claim, BriefClaim) else []
    if len(when) != 1:
        return False
    same = [one for one in dates(claim.text) if one.is_whole and when[0].fits(one)]
    return any(one.is_whole and one.fits(other) for one in dates(text) for other in same)


def source_left_out(text: str, claims: Iterable[ScriptClaim]) -> str:
    """The first source that a text does not name, or nothing."""
    return next((one.said_by for one in claims if one.said_by and not is_said_by(one.said_by, text)), "")


def speaks_of(text: str, claim: ScriptClaim) -> bool:
    """Whether at least half of what a claim is about is in a text, in whatever form its words have there. Or whether at
    least half of the text, and two words of it, is about the claim: a short line can tell the heart of a long one."""
    about, told = _content(claim.text), _content(text)
    shared = len(about & told)
    return bool(shared) and (2 * shared >= len(about) or (shared > 1 and 2 * shared >= len(told)))


def told_beside(
    text: str, mine: Sequence[BriefClaim], claims: Sequence[BriefClaim]
) -> BriefClaim | None:
    """A claim that needs a front, that this text says too, and that is none of the text's own. The one that it says
    most of. What its own claims have in common with that one does not count, nor does a claim with the same front."""
    known = {one.claim_id for one in mine}
    fronts = {(one.said_by, one.said_when) for one in mine}
    told, own = _content(text), {word for one in mine for word in _content(one.text)}
    found = [
        one
        for one in claims
        if (one.said_by or one.said_when)
        and one.claim_id not in known
        and (one.said_by, one.said_when) not in fronts
        and speaks_of(text, one)
        and (_content(one.text) & told) - own
    ]
    return max(found, key=lambda one: len(_content(one.text) & told), default=None)


def _content(text: str) -> set[str]:
    """The words that say what a text is about. Its numbers only count beside too few of them: whoever tells a plan as
    done leaves the numbers out first."""
    found = {word for word in _WORD.findall(unicodedata.normalize("NFC", text).casefold()) if word not in _SMALL}
    numbers = {word for word in found if word.isdigit()}
    words = {word.removesuffix("s")[:_STEM] for word in found - numbers if len(word) > 2}
    return words if len(words) > 2 else words | numbers


def told_together(claims: Sequence[ScriptClaim]) -> list[tuple[str, ...]]:
    """The ids of claims that are only fair together: one, and what is said against it right after it."""
    groups: list[tuple[str, ...]] = []
    for before, claim in zip(claims, claims[1:], strict=False):
        if _POINTS_BACK.search(claim.text) and _TAKES_BACK.search(claim.text):
            if groups and groups[-1][-1] == before.claim_id:
                groups[-1] += (claim.claim_id,)
            else:
                groups.append((before.claim_id, claim.claim_id))
    return groups


def unfair_alone(told: Iterable[str], claims: Sequence[ScriptClaim]) -> frozenset[str]:
    """The claims among those told that must not be, since what belongs to them is missing."""
    there = set(told)
    return frozenset(one for group in told_together(claims) if not set(group) <= there for one in group)


def _plain(language: str) -> str:
    return re.split(r"[-_]", language)[0].casefold()
