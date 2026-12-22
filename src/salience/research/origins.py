"""Who the words of an article come from: whom it credits, and which outlet's report it retells.

Many articles retell one report in their own words. They are then one source, however different they read. No list of
newspapers is kept. An outlet is known by what is said of it: things are "first reported by" it, people "told" it. Only
agencies and release wires, which are named in many more ways, are listed. When it is not clear, a name counts as an
outlet: to count too few independent sources is the safe mistake.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Sequence
from urllib.parse import urlsplit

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
# "Jo Doe with Reuters, AP", "With Agence France-Presse and Associated Press" and "jd/rc (AFP, dpa)". Before the agencies
# only names may stand, so that "Acme partners with Reuters" is not one of them.
_WITH_AGENCIES = re.compile(
    r"(?:(?:[A-Z][\w.'’-]*,? (?:and )?){0,8}with|With(?: (?:inputs?|files|reporting|material) (?:from|by))?"
    r"|(?:[Aa]dditional )?[Rr]eporting (?:by|from)|[\w/ ]{0,20}(?=\()) ?\(?(?P<names>[^()]{2,100})\)?"
)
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
    nearby = (*before[-_LINES_BEFORE:], *among, *after[:_LINES_AFTER])
    for line in nearby:
        if len(line) <= _LONGEST_BYLINE and (several := _WITH_AGENCIES.fullmatch(line)):
            parts = [part.strip().lower() for part in re.split(r",|/|;|&|\band\b", several["names"])]
            names = [_AGENCIES.get(part.removeprefix("the "), "") for part in parts if part]
            if names and all(names):
                return ", ".join(dict.fromkeys(names))
    # "AP" alone is also the label of an Indian state.
    for text in (*(line for line in before[-_LINES_BEFORE:] if line != "AP"), *authors):
        if len(text) <= _LONGEST_BYLINE and (byline := _BYLINE.fullmatch(text)):
            return _AGENCIES[byline.group(1).lower()]
    return ""


# --- Which outlet's report an article retells ------------------------------------------------------------------------

# Letters that also stand for a state, a party, a payment system or a police force: only a mention as an agency counts.
_LETTERS = "AP|AFP|PTI|ANI|UPI|IANS|EFE|ANSA|dpa|CNW"
# The other names mean little else: a mention counts, unless it is of the company or its people.
_CLEAR_NAMES = sorted(_AGENCIES.keys() - {*_LETTERS.lower().split("|"), "thomson reuters"}, key=len, reverse=True)
_CLEAR = re.compile(rf"\b(?-i:(?=[A-Z]))(?:{'|'.join(map(re.escape, _CLEAR_NAMES))})(?!\w)", re.IGNORECASE)
_SAME = {
    "ap": "associatedpress", "agencefrancepresse": "afp", "presstrustofindia": "pti", "pressassociation": "pamedia",
    "ft": "financialtimes", "wsj": "wallstreetjournal", "nyt": "newyorktimes", "accesswire": "accessnewswire",
}  # fmt: skip
# Broadcasters, whose letters do not show what they are.
_BROADCASTERS = frozenset("bbc cnn cnbc nbc cbs abc npr pbs nhk msnbc".split())

_NOT_THE_AGENCY_BEFORE = re.compile(r"\b(?:Thomson|Michael|Mike|Mayor|Mr\.?|Emma) $")
_NOT_THE_AGENCY_AFTER = re.compile(
    r"(?:'s?)? (?:\w+ )?(?:journalist|reporter|photographer|photojournalist|correspondent|cameraman|editor|columnist"
    r"|staff|employee|worker|crew|office|building|bureau|headquarters|newsroom|executive|chief|ceo|president|owner|parent"
    r"|founder|shares|stock|institute|foundation|philanthropies|terminal|lp|inc)s?\b",
    re.IGNORECASE,
)
_TO_ITS_PEOPLE = re.compile(r"\b(?:told|spoke to|spoke with|speaking to|reported by|according to) (?:an? |the |two )?$")
_BY_LETTERS = re.compile(
    rf"\((?P<a>{_LETTERS})\)(?=\s*(?:[-–—:]|$))"
    rf"|\b(?:told|[Aa]ccording to|[Vv]ia|reported by|inputs from|statement to|interview with|spoke to) (?:the )?"
    rf"(?P<b>{_LETTERS})\b"
    rf"|\b(?P<c>{_LETTERS}) (?:news agency|reported|reports|quoted|cited)\b"
    r"|\b[Tt]he (?P<d>AP) (?:said|says|has|found|obtained|reviewed)\b",
    re.MULTILINE,
)

_WORD = r"(?:[A-Z]|\d{1,2}[a-z])[\w&'-]{0,30}"
_NAME = rf"(?<![\w&'-])(?P<name>(?:[Tt]he )?{_WORD}(?:(?: of| and| &)? {_WORD}){{0,4}})"
_PEOPLE = r"(?:\w+ ){0,3}(?:people|persons?|sources?|officials|documents)\b"
_OWN_FIGURES = r"(?! (?:an? |its )?(?:\w+ )?(?:loss|profit|revenue|earnings|sales|results|growth)\b)"
# What only an outlet does or is done to, so any name counts.
_SURELY = tuple(
    re.compile(shape)
    for shape in (
        rf"\b(?:[Ff]irst|[Ee]arlier|[Pp]reviously|[Oo]riginally|[Aa]s) reported (?:on [A-Z]\w+ )?(?:by|in) {_NAME}",
        rf"{_NAME} (?:first|exclusively) reported\b{_OWN_FIGURES}",
        rf"\b[Aa]ccording to (?:an?|the) (?:\w+ )?(?:report|story|article|investigation) (?:by|in|from|on) {_NAME}",
        r"\b(?:memos?|documents?|e?mails?|letters?|records|recording|copy|slides|messages) (?:(?:was|were) )?"
        rf"(?:seen|reviewed|viewed|obtained) by {_NAME}",
        rf"{_NAME} (?:reported|reports)[^.,]{{0,40}}, citing {_PEOPLE}",
    )
)
# What outlets do, and sometimes others.
_LIKELY = tuple(
    re.compile(shape)
    for shape in (
        r"\b(?:told|tells|telling|(?:statements?|interviews?|comments?|remarks|e?mails?) (?:to|with)"
        rf"|(?:spoke|speaking|spoken|talked|talking) (?:to|with)) {_NAME}",
        rf"{_NAME}(?: (?:also|has|had|earlier|previously))? (?:reported|reports|revealed|broke)\b{_OWN_FIGURES}"
        r"(?= that\b| on [A-Z]| earlier| last| this| in [A-Z]| the (?:news|story|deal)|[.,:])",
        rf"\b(?:report|story|article|investigation|scoop) (?:by|in) {_NAME}",
        rf"\b(?:an?|[Tt]he) {_NAME} (?:report|story|scoop|investigation)\b",
        rf"{_NAME} (?:said|says|wrote)[^.,]{{0,40}}, citing {_PEOPLE}",
        rf"{_NAME} (?:cited|quoted) {_PEOPLE}",
    )
)
# What is said of everybody who is quoted. It counts for a name that is an outlet's by itself.
_ACCORDING = re.compile(rf"\b(?:[Aa]ccording to|(?:cited|quoted|reported|published) by) {_NAME}")
_OF_ANYBODY = tuple(
    re.compile(shape)
    for shape in (
        rf"{_NAME} (?:reported|reports|revealed|broke|said|says|writes|wrote|found|cited)\b",
        rf"\ban? {_NAME} (?:report|survey|poll|investigation|analysis|request)\b",
    )
)
_VIA = re.compile(r"\(?(?:via|Via|VIA) (?P<name>[\w&'. -]{2,40}?)\)?")

_OUTLET_WORDS = frozenset(
    "times post journal news herald tribune gazette telegraph guardian press magazine chronicle observer courier "
    "dispatch inquirer broadcasting tv radio insider newswire newspaper bulletin review zeitung".split()
)
_OFFICES = frozenset(
    "congress parliament senate house court commission committee council ministry department minister president police "
    "government board union nations treasury pentagon office university secretary lawmakers officials investigators "
    "researchers scientists authorities analysts sources he she they it we i who".split()
)
_NOT_OF_A_NAME = frozenset(
    "yet but and in on at by for from while as however meanwhile earlier last when after since if although though then "
    "now still also separately according monday tuesday wednesday thursday friday saturday sunday january february "
    "march april may june july august september october november december".split()
)
# Places whose name begins with "The", as the names of many outlets do.
_THE_PLACES = frozenset("hague bahamas gambia bronx".split())
_ENDINGS = frozenset("news agency online com".split())
_SECOND_LEVELS = frozenset("co com org net gov ac edu or ne go".split())


def outlets_named(
    text: str, *, title: str = "", credit: str = "", publishers: frozenset[str] = frozenset()
) -> frozenset[str]:
    """The outlets whose report this article retells, each by one short name.

    `publishers` are the names of those that published the articles it is compared with, as `names_of_publisher` gives
    them: "according to Chipworld" names an outlet when Chipworld wrote one of them.
    """
    text = text.replace("’", "'")
    found = {*_agencies(text), *_agencies(title.replace("’", "'"))}
    found.update(_key(name) for name in credit.split(", ") if name in _AGENCIES.values())
    for shape in _SURELY:
        found.update(_key(match["name"]) for match in shape.finditer(text))
    for line in text.split("\n"):
        if via := _VIA.fullmatch(line.strip()):
            found.add(_key(via["name"]))
    likely = [match for shape in _LIKELY for match in shape.finditer(text)]
    according = list(_ACCORDING.finditer(text))
    # Counted once for the whole text, which can hold very many names.
    as_outlet = Counter(word for match in (*likely, *according) for word in _bare(match["name"]).split())
    in_all = Counter(word.removesuffix("'s") for word in re.findall(r"[\w&'-]+", text))
    for match in likely:
        name = _bare(match["name"])
        # A name the text also uses in other ways is part of the story: a person or a company.
        does_more = not name or in_all[name.split()[-1]] > as_outlet[name.split()[-1]]
        if _is_outlets(match, publishers) or not (_is_office(name) or does_more):
            found.add(_key(name))
    for match in (*according, *(match for shape in _OF_ANYBODY for match in shape.finditer(text))):
        if _is_outlets(match, publishers):
            found.add(_key(match["name"]))
    return frozenset(found - {""})


def names_of_publisher(publisher: str, address: str) -> frozenset[str]:
    """The short names a publisher goes by: its own, and its site's with and without "the" and "news"."""
    names = {_key(re.split(r"\s[|–—-]\s", publisher)[0])}
    try:
        host = urlsplit(address).hostname or ""
    except ValueError:
        host = ""
    labels = host.split(".")
    if len(labels) > 1 and not labels[-1].isdigit():
        # "bbc" of "www.bbc.co.uk".
        is_second_level = len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVELS
        site = labels[-3 if is_second_level else -2].replace("-", "")
        if site == "apnews":
            site = "ap"
        short = site.removeprefix("the") if len(site) > 6 else site
        names |= {_SAME.get(name, name) for name in (site, short, site.removesuffix("news") or site)}
    else:
        names.add(host)
    return frozenset(names - {""})


def _agencies(text: str) -> Iterator[str]:
    for match in _CLEAR.finditer(text):
        before, after = text[max(0, match.start() - 30) : match.start()], text[match.end() : match.end() + 40]
        is_of_company = _NOT_THE_AGENCY_BEFORE.search(before) or _NOT_THE_AGENCY_AFTER.match(after)
        if not is_of_company or _TO_ITS_PEOPLE.search(before):
            yield _key(_AGENCIES[match.group().lower()])
    for match in _BY_LETTERS.finditer(text):
        letters = next(group for group in match.groups() if group).lower()
        yield _SAME.get(letters, letters)


def _bare(name: str) -> str:
    """The name alone, out of "Yet The Example Post" or "CNBC's Jo Doe"."""
    words = re.split(r"'s?(?:\s|$)", name)[0].split()
    if "The" in words[1:]:
        words = words[words.index("The", 1) :]
    while words and words[0].lower() in _NOT_OF_A_NAME:
        words.pop(0)
    while words and words[-1].lower() in _NOT_OF_A_NAME:
        words.pop()
    return " ".join(words)


def _key(name: str) -> str:
    words = re.findall(r"[^\W_]+", _bare(name).casefold())
    if words and words[0] == "the":
        words.pop(0)
    while len(words) > 1 and words[-1] in _ENDINGS:
        words.pop()
    key = "".join(words)
    return _SAME.get(key, key)


def _is_outlets(match: re.Match[str], publishers: frozenset[str]) -> bool:
    """Whether the name is an outlet's by itself: "Example Post", "Times of Example", "Daily Example"."""
    name = _bare(match["name"])
    words = [word.lower() for word in name.removeprefix("The ").removeprefix("the ").split()]
    if not words:
        return False
    # In the middle of a sentence, as after "according to", a capital "The" is part of a name.
    has_the = name.startswith("The ") and match.start("name") > match.start() and words[0] not in _THE_PLACES
    return (
        has_the
        or _key(name) in publishers | _BROADCASTERS | set(_SAME.values())
        or words[-1] in _OUTLET_WORDS
        or words[0] in ("daily", "weekly")
        or (len(words) > 2 and words[0] in _OUTLET_WORDS and words[1] == "of")
    )


def _is_office(name: str) -> bool:
    return not _OFFICES.isdisjoint(name.lower().split())
