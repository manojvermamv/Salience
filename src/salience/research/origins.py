"""Who the words of an article come from."""

from __future__ import annotations

import re
from collections.abc import Sequence

_AGENCIES = {
    "reuters": "Reuters", "thomson reuters": "Reuters", "ap": "Associated Press", "ap news": "Associated Press",
    "associated press": "Associated Press", "afp": "AFP", "agence france-presse": "AFP", "dpa": "dpa",
    "pa media": "PA Media", "press association": "PA Media", "bloomberg": "Bloomberg", "bloomberg news": "Bloomberg",
    "xinhua": "Xinhua", "ians": "IANS", "ani": "ANI", "pti": "PTI", "press trust of india": "PTI", "upi": "UPI",
    "kyodo": "Kyodo News", "kyodo news": "Kyodo News", "yonhap": "Yonhap", "ansa": "ANSA", "efe": "EFE",
    "canadian press": "The Canadian Press", "prnewswire": "PR Newswire", "pr newswire": "PR Newswire",
    "business wire": "Business Wire", "businesswire": "Business Wire", "globe newswire": "GlobeNewswire",
    "globenewswire": "GlobeNewswire", "accesswire": "ACCESS Newswire", "access newswire": "ACCESS Newswire",
    "newsfile corp.": "Newsfile", "cnw": "CNW", "ein presswire": "EIN Presswire",
}  # fmt: skip
_AGENCY = "|".join(re.escape(name) for name in sorted(_AGENCIES, key=len, reverse=True))
# "TOKYO, Dec. 23, 2026 /PRNewswire/ -- Acme" and "TOKYO (Reuters) - Acme".
_DATELINE = re.compile(rf".{{0,120}}?[/(]\s?({_AGENCY})(?:[-/][^/)]{{1,30}})?\s?[/)]\s*[-–—]", re.IGNORECASE)
_BYLINE = re.compile(rf"(?:(?:by|from|via)\b\W*(?:.{{0,80}}[,/|&]\s*)?)?(?:the )?({_AGENCY})", re.IGNORECASE)
_SOURCE_LINE = re.compile(r"(?:SOURCE:?|[Ss]ource:) (?:[Tt]he )?(\S.{0,80})")
_MOST_WORDS_IN_A_NAME = 8
_LONGEST_BYLINE = 120
_LINES_BEFORE = 12
_LINES_AFTER = 4


def source_line(text: str) -> str:
    """Who a line such as "SOURCE Acme Corp" names, or nothing."""
    found = _SOURCE_LINE.fullmatch(text)
    return found.group(1) if found and len(found.group(1).split()) <= _MOST_WORDS_IN_A_NAME else ""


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
    for line in reversed((*among, *after[:_LINES_AFTER])):
        if source := source_line(line):
            return _AGENCIES.get(source.lower(), source)
    for text in paragraphs[:3]:
        if dateline := _DATELINE.match(text):
            return _AGENCIES[dateline.group(1).lower()]
    # "AP" alone is also the label of an Indian state.
    for text in (*(line for line in before[-_LINES_BEFORE:] if line != "AP"), *authors):
        if len(text) <= _LONGEST_BYLINE and (byline := _BYLINE.fullmatch(text)):
            return _AGENCIES[byline.group(1).lower()]
    return ""
