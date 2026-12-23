"""Whom a page credits for its words: the company of a release, or an agency."""

from __future__ import annotations

import re
from collections.abc import Sequence

AGENCIES = {
    "reuters": "Reuters", "thomson reuters": "Reuters", "ap": "Associated Press", "ap news": "Associated Press",
    "associated press": "Associated Press", "afp": "AFP", "agence france-presse": "AFP", "dpa": "dpa",
    "deutsche presse-agentur": "dpa", "deutschen presse-agentur": "dpa", "tass": "TASS",
    "pa media": "PA Media", "press association": "PA Media", "bloomberg": "Bloomberg", "bloomberg news": "Bloomberg",
    "xinhua": "Xinhua", "ians": "IANS", "ani": "ANI", "pti": "PTI", "press trust of india": "PTI", "upi": "UPI",
    "kyodo": "Kyodo News", "kyodo news": "Kyodo News", "yonhap": "Yonhap", "ansa": "ANSA", "efe": "EFE",
    "canadian press": "The Canadian Press", "prnewswire": "PR Newswire", "pr newswire": "PR Newswire",
    "business wire": "Business Wire", "businesswire": "Business Wire", "globe newswire": "GlobeNewswire",
    "globenewswire": "GlobeNewswire", "accesswire": "ACCESS Newswire", "access newswire": "ACCESS Newswire",
    "newsfile corp.": "Newsfile", "cnw": "CNW", "ein presswire": "EIN Presswire",
    "einpresswire": "EIN Presswire", "einpresswire.com": "EIN Presswire",
}  # fmt: skip
# These print what a company gives them, as it is.
_RELEASE_WIRES = frozenset(
    {"PR Newswire", "Business Wire", "GlobeNewswire", "ACCESS Newswire", "Newsfile", "CNW", "EIN Presswire"}
)
_PICTURES = frozenset(
    {
        "getty", "getty images", "shutterstock", "istock", "istockphoto", "unsplash", "pexels", "pixabay", "alamy",
        "adobe stock", "depositphotos", "epa", "epa-efe", "imago", "picture alliance", "wikimedia commons",
        "ap photo", "zuma press",
    }
)  # fmt: skip
_AGENCY = "|".join(re.escape(name) for name in sorted(AGENCIES, key=len, reverse=True))
# "TOKYO, Dec. 23, 2026 /PRNewswire/ -- Acme" and "TOKYO (Reuters) - Acme".
_DATELINE = re.compile(rf".{{0,120}}?[/(]\s?({_AGENCY})(?:[-/][^/)]{{1,30}})?\s?[/)]\s*[-–—]", re.IGNORECASE)
_BYLINE = re.compile(rf"(?:(?:by|from|via)\b\W*(?:.{{0,80}}[,/|&]\s*)?)?(?:the )?({_AGENCY})", re.IGNORECASE)
# "Jo Doe with Reuters, AP", "With Agence France-Presse and Associated Press" and "jd/rc (AFP, dpa)". Before the
# agencies only names may stand, so that "Acme partners with Reuters" is not one of them.
_WITH_AGENCIES = re.compile(
    r"(?:(?:[A-Z][\w.'’-]*,? (?:and )?){0,8}with|With(?: (?:inputs?|files|reporting|material) (?:from|by))?"
    r"|(?:[Aa]dditional )?[Rr]eporting (?:by|from)|[\w/ ]{0,20}(?=\()) ?\(?(?P<names>[^()]{2,100})\)?"
)
_SOURCE_LINE = re.compile(r"(?:SOURCE:?|[Ss]ource:) (?:[Tt]he )?(\S.{0,80})")
_MOST_WORDS_IN_A_NAME = 8
_LONGEST_BYLINE = 120
_LINES_BEFORE = 12
_LINES_AFTER = 4
_LINES_OF_A_CONTACT = 20


def source_line(text: str) -> str:
    """Who a line such as "SOURCE Acme Corp" names, or nothing."""
    found = _SOURCE_LINE.fullmatch(text)
    return found.group(1) if found and len(found.group(1).split()) <= _MOST_WORDS_IN_A_NAME else ""


def _is_a_company(name: str) -> bool:
    """Whether the name is there and is no news or picture agency's."""
    parts = [part.strip(" .").lower().removeprefix("the ") for part in re.split(r"[/|,;&]| via ", name)]
    reporting = {short for short, agency in AGENCIES.items() if agency not in _RELEASE_WIRES}
    return bool(name) and (reporting | _PICTURES).isdisjoint(parts)


def names_a_release_wire(
    paragraphs: Sequence[str],
    *,
    before: Sequence[str],
    among: Sequence[str],
    after: Sequence[str],
    authors: Sequence[str],
) -> bool:
    """Whether the text has the mark of a wire that sends out companies' releases, or ends with "SOURCE Acme Corp".

    So the wires write it. "SOURCE: Reuters" is where a report or a picture is from.
    """
    end = (*among[-_LINES_AFTER:], *after[:_LINES_OF_A_CONTACT])
    if any(line.startswith("SOURCE ") and _is_a_company(source_line(line)) for line in end):
        return True
    datelines = [_DATELINE.match(text) for text in paragraphs[:3]]
    lines = (*before[-_LINES_BEFORE:], *among[:_LINES_BEFORE], *authors)
    bylines = [_BYLINE.fullmatch(line) for line in lines if len(line) <= _LONGEST_BYLINE]
    return any(mark and AGENCIES[mark.group(1).lower()] in _RELEASE_WIRES for mark in (*datelines, *bylines))


def credit_of(
    paragraphs: Sequence[str],
    *,
    before: Sequence[str],
    among: Sequence[str],
    after: Sequence[str],
    authors: Sequence[str],
) -> str:
    """The company at the end of a release, or else the agency that the page names at its beginning.

    `before`, `among` and `after` are the page's lines from before the first paragraph to after the last.
    """
    # "SOURCE Acme" ends a release, often after a contact. "Source: Acme" elsewhere is of a picture or a drawing.
    end = (*among[-_LINES_AFTER:], *after[:_LINES_AFTER])
    others = (line for line in (*after[:_LINES_OF_A_CONTACT], *among) if line.startswith("SOURCE"))
    for line in (*reversed(end), *others):
        if source := source_line(line):
            return AGENCIES.get(source.lower(), source)
    for text in paragraphs[:3]:
        if dateline := _DATELINE.match(text):
            return AGENCIES[dateline.group(1).lower()]
    nearby = (*before[-_LINES_BEFORE:], *among, *after[:_LINES_AFTER])
    for line in nearby:
        if len(line) <= _LONGEST_BYLINE and (several := _WITH_AGENCIES.fullmatch(line)):
            parts = [part.strip().lower() for part in re.split(r",|/|;|&|\band\b", several["names"])]
            names = [AGENCIES.get(part.removeprefix("the "), "") for part in parts if part]
            if names and all(names):
                return ", ".join(dict.fromkeys(names))
    # The writer can stand after the lines that sum up the story. "AP" alone is also the label of an Indian state.
    beginning = (*before[-_LINES_BEFORE:], *among[:_LINES_BEFORE])
    for text in (*(line for line in beginning if line != "AP" and line not in paragraphs), *authors):
        if len(text) <= _LONGEST_BYLINE and (byline := _BYLINE.fullmatch(text)):
            return AGENCIES[byline.group(1).lower()]
    return ""
