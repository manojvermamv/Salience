"""Which outlet's report an article retells.

Many articles retell one report in their own words. They are then one source, however different they read. An outlet is
known by where its name stands: things are so "according to" it, people "told" it, it "reported" them. So does the name
of anybody who is quoted, and it is not always clear. Then the name counts: to count too few independent sources is the
safe mistake. It does not count when it is a person's or an office's, or when the text also speaks of it in other ways:
then the article is about it. The names of those who published the articles that are compared always count there.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from itertools import islice
from urllib.parse import urlsplit

from salience.research.page_credit import AGENCIES

# --- Agencies --------------------------------------------------------------------------------------------------------

# Any mention of an agency counts, unless it is of the company or its people. These letters also stand for something
# else, and count for the agency only when nothing in the text speaks of that.
_OTHER_MEANINGS = {
    "AFP": re.compile(r"Australian Federal Police"),
    "PTI": re.compile(r"Tehreek|Imran Khan"),
    "UPI": re.compile(r"\b[Pp]a(?:id|y|yments?|ying)\b"),
    "ANI": None, "IANS": None, "EFE": None, "ANSA": None, "dpa": None, "CNW": None, "TASS": None,
}  # fmt: skip
# "AP" is also a state of India, so it counts only where it is used as the agency.
_AP = re.compile(
    r"\(AP\)(?=\s*(?:[-–—:]|$))"
    r"|\b(?:told|[Aa]ccording to|[Vv]ia|[Pp]er|reported by|inputs from|statement to|interview with|spoke to|agency) "
    r"(?:[Tt]he )?AP\b"
    r"|\bAP (?:news agency|reported|reports|quoted|cited|sources)\b"
    r"|\b[Tt]he AP(?:'s)? (?:said|says|has|found|obtained|review(?:ed)?|reported|poll|analysis|investigation)\b",
    re.MULTILINE,
)
_LETTERS = re.compile(rf"\b(?:{'|'.join(_OTHER_MEANINGS)})\b")
_NOT_CLEAR = {*map(str.lower, _OTHER_MEANINGS), "ap", "thomson reuters"} - {"tass"}
_NAMES = sorted(AGENCIES.keys() - _NOT_CLEAR, key=len, reverse=True)
_NAMED = re.compile(rf"\b(?-i:(?=[A-Z]))(?:{'|'.join(map(re.escape, _NAMES))})(?!\w)", re.IGNORECASE)
_NOT_THE_AGENCY_BEFORE = re.compile(
    r"(?:\b(?:Thomson|Michael|Mike|Mayor|Mr\.?|Emma|left|joined|(?:work(?:s|ed|ing)?|years) (?:for|at)"
    r"|(?:formerly|once) (?:of|at|with)"
    r"|sued|bought|owns?) (?:[Tt]he )?|\bex-)$"
)
_NOT_THE_AGENCY_AFTER = re.compile(
    r"(?:'s?)? (?:\w+ )?(?:journalist|reporter|photographer|photojournalist|correspondent|cameraman|editor|columnist"
    r"|staff|employee|worker|crew|office|building|bureau|headquarters|newsroom|executive|chief|ceo|president"
    r"|owner|parent"
    r"|founder|shares|stock|institute|foundation|philanthropies|terminal|lp|inc)s?\b(?P<then> \w+)?",
    re.IGNORECASE,
)
# "A Reuters reporter saw it" is Reuters' own report, and so is what somebody told one.
_WITNESSED = frozenset("saw heard counted witnessed reported watched visited said".split())
_TO_ITS_PEOPLE = re.compile(r"\b(?:told|spoke to|spoke with|speaking to|reported by|according to) (?:an? |the |two )?$")

# --- Names where a source of news stands -----------------------------------------------------------------------------

_BIG = "A-ZÀ-ÖØ-ÞŒŠŽ"
_WORD = rf"(?:[{_BIG}]|\d{{1,2}}[a-z])[\w&'-]{{0,30}}"
_JOINING = r"(?: (?:of|and|&|de|du|des|della|del|der|für|di|da|do))?"
# "24" of "Il Sole 24 Ore" and "France 24", but not of "according to Chipworld 24 people".
_NEXT_WORD = rf"(?:{_WORD}|\d{{1,2}}(?= [{_BIG}]|[.,\n]|$))"
# "404 Media" and "20 Minuten", but not "5" of "On May 5 Chipworld reported".
_NUMBER_FIRST = r"(?:\d{2,3} (?=Media\b|Minut|Heures))?"
_NAME = (
    rf"(?<![\w&-])(?P<name>(?:[Tt]he )?{_NUMBER_FIRST}{_WORD}(?:{_JOINING} {_NEXT_WORD}){{0,4}}"
    rf"(?:\.(?=[{_BIG}])\w+)?)(?![\w&'-])"
)
_PEOPLE = r"(?:\w+ ){0,3}(?:people|persons?|sources?|officials|documents)\b"
_OWN_FIGURES = (
    r"(?! (?:on [A-Z]\w+ )?(?:that )?(?:an? |its )?(?:\w+ )?"
    r"(?:loss|profit|revenue|earnings|sales|results|growth)\b)"
)
_NOT_ASKED = r"(?! to \w)(?! (?:employees|staff|workers|investors|shareholders|customers|executives|engineers|users)\b)"
_AGENCY_OF = (
    r"(?:[Nn]ews agency|[Nn]achrichtenagentur|[Aa]gence de presse|[Aa]gencia(?: de noticias)?"
    r"|[Aa]gência(?: de notícias)?"
    r"|[Aa]genzia(?: di stampa)?)"
)
_A_REPORT = r"(?:report|story|article|investigation|scoop)"
_THE = (
    r"(?:[Tt]he |[Dd](?:er|ie|as|em|en) |[Ll]es? |[Ll]a |[Ll]'"
    r"|[Ee]l |[Ll]os |[Oo]s? |[Aa]s? |[Ii]l |[Ll]o |all'|al )?"
)


def _shapes(*shapes: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(shape) for shape in shapes)


# What only an outlet does or is done to: here the article may also speak of it.
_SURELY = _shapes(
    rf"\b(?:[Ff]irst|[Ee]arlier|[Pp]reviously|[Oo]riginally|[Aa]s) (?:reported"
    rf"|published) (?:on [A-Z]\w+ )?(?:by|in) {_NAME}",
    rf"{_NAME} (?:(?:first|exclusively) reported\b{_OWN_FIGURES}|was (?:the )?first to report\b|has learned\b)",
    rf"\b[Aa]ccording to (?:an?|the) (?:\w+ )?{_A_REPORT} (?:by|in|from|on) {_NAME}",
    r"\b(?:memos?|documents?|e?mails?|letters?|records|recording|copy|slides|messages) (?:(?:was|were) )?"
    rf"(?:seen|reviewed|viewed|obtained) by {_NAME}",
    rf"{_NAME} (?:reported|reports)[^.,]{{0,40}}, citing {_PEOPLE}",
    rf"\b(?:news|story) was broken by {_NAME}",
    rf"\b{_AGENCY_OF} {_NAME}",
    rf"{_NAME} [Nn]ews agency\b",
)
# What outlets do, and sometimes others.
_LIKELY = _shapes(
    rf"\b(?:[Aa]ccording to|[Cc]iting|(?:cited|quoted|reported|published) by) {_NAME}",
    rf", per {_NAME}(?=[.,]|$)",
    r"\b(?:told|tells|telling|(?:statements?|interviews?|comments?|remarks|e?mails?) (?:to|with)"
    rf"|(?:spoke|speaking|spoken|talked|talking) (?:to|with)) {_NAME}{_NOT_ASKED}",
    rf"{_NAME}(?: (?:also|has|had|earlier|previously))? (?:reported|reports|revealed|broke)\b{_OWN_FIGURES}"
    r"(?= that\b| on [A-Z]| earlier| last| this| in [A-Z]| the (?:news|story|deal)|[.,:])",
    rf", (?:reports|reported|writes) {_NAME}(?=[.,]|$)",
    rf"\b{_A_REPORT} (?:by|in) {_NAME}",
    rf"\b(?:[Aa]n?|[Tt]he) {_NAME} {_A_REPORT}\b",
    rf"{_NAME} (?:said|says|wrote)[^.,]{{0,40}}, citing {_PEOPLE}",
    rf"{_NAME} (?:cited|quoted) {_PEOPLE}",
    # German: "laut", "berichtet das", "sagte sie der".
    rf"\b(?:[Ll]aut|berichtete?|gegenüber|Bericht) {_THE}{_NAME}",
    rf"\b(?:sagte|sagten|erklärte|bestätigte|teilte)\b[^.,]{{0,40}}? d(?:em|er) {_NAME}",
    # French, Spanish, Portuguese and Italian, where only names have capitals.
    rf"\b(?:[Ss]elon|d'après|[Ss]egún|[Ss]egundo|[Ss]econdo|[Dd]e acuerdo con|[Dd]e acordo com|rapporte"
    rf"|riporta|scrive) {_THE}{_NAME}",
    rf"\b(?:informó|informa|reportó|publicó|reveló|informou|noticiou|revelou|publicou) {_THE}{_NAME}",
    rf"\b(?:déclaré|confié|dit|indiqué|expliqué|affirmé)(?: \w+){{0,2}} (?:à (?:la |l'|les )?|au |aux ){_NAME}",
    rf"\b(?:dijo|declaró|afirmó|explicó|aseguró) (?:a (?:la |el )?|al ){_NAME}",
    rf"\b(?:disse|declarou|afirmou) (?:ao|à|a) {_NAME}",
    rf"\b(?:detto|dichiarato|spiegato) (?:al |alla |all'|a ){_NAME}",
)
# What is said of everybody who is quoted. It counts only for a name that is an outlet's by itself.
_OF_ANYBODY = _shapes(
    rf"{_NAME} (?:reported|reports|revealed|broke|said|says|writes|wrote|found|cited)\b",
    rf"\ban? {_NAME} (?:survey|poll|analysis|request)\b",
)
# A company's own release. That it is quoted is not enough: every article about it does that.
_RELEASE = r"(?:blog post|press release|news release|newsroom post)"
_RELEASED = _shapes(
    rf"{_NAME} (?:said|says|announced|wrote|writes)[^.]{{0,60}}? in an? (?:\w+ )?{_RELEASE}\b",
    rf"\b{_RELEASE} (?:by|from|on) {_NAME}",
    rf"{_NAME}'s (?:\w+ )?{_RELEASE}\b",
)
_VIA = re.compile(r"\(?(?:via|Via|VIA) (?P<name>[\w&'. -]{2,40}?)\)?")
# „Handelsblatt“ and « Les Echos » are the same names as without the marks. The spaces inside « » go too.
_QUOTATION_MARKS = re.compile(r"(?<![^\s('])[«‹][^\S\n]|[^\S\n][»›](?!\w)|[«»‹›„“”\"‚]")
_SINGLE_MARKS = re.compile(r"(?<!\w)['‘](?=\w)([^'‘\n]{1,40})['‘](?!\w)|(?<=\w)‘(?!\w)")
# More names in one text are not an article's.
_MOST_NAMES = 300

# Who speaks or owns something in the text. "Goldman said" is also of "Goldman Sachs", and "Ruiz's" of "Ana Ruiz".
_ACTS = re.compile(r"(?<![\w&-])([\w&-]{1,40})(?: (?:said|says|added)\b|'s\b)")

# Words that end or begin the names of newspapers and broadcasters.
_OUTLET_WORDS = frozenset(
    "times post journal news herald tribune gazette telegraph guardian press magazine chronicle observer courier "
    "dispatch inquirer broadcasting tv radio insider newswire newspaper bulletin review zeitung".split()
)
# Outlets whose name does not show what they are: broadcasters, and those that news about technology cites most.
_OUTLETS = frozenset(
    "bbc cnn cnbc nbc cbs abc npr pbs nhk msnbc axios politico semafor nikkei nikkeiasia digitimes techcrunch "
    "information verge wired engadget arstechnica cnet zdnet gizmodo mashable venturebeat economist forbes barrons "
    "marketwatch quartz vox newsweek usatoday independent caixin scmp yicai handelsblatt spiegel faz heise golem "
    "monde figaro echos liberation mediapart pais expansion corrieredellasera corriere repubblica stampa sole24ore "
    "folhadespaulo folha globo valoreconomico estadao financialtimes wallstreetjournal newyorktimes tomshardware "
    "tomsguide".split()
)
_OFFICES = frozenset(
    "congress parliament senate house court commission committee council ministry department minister president police "
    "government board union nations treasury pentagon office university secretary lawmakers officials investigators "
    "researchers scientists authorities analysts sources he she they it we i who beijing moscow washington brussels "
    "london berlin paris tokyo delhi seoul "
    # German nouns have capitals too.
    "hague nachrichtenagentur polizei ministerium gericht behörde behörden regierung angaben bericht "
    "berichten medienberichten medien konzern unternehmen unternehmens hersteller studie umfrage sprecher "
    "sprecherin firma experten gesetz vertrag anklage staatsanwaltschaft statistik bundesamt "
    "bundesregierung kommission plan insidern kreisen mitteilung".split()
)
_PERSONS = frozenset(
    "judge dr mr mrs ms mx prof professor sen rep gov gen chancellor king queen prince pope sir "
    "lady".split()
)
_GIVEN_NAMES = frozenset(
    "adam alan alex alexander alice amy ana andrea andreas andrew andy angela anna anne anthony antonio "
    "ben benjamin bill bob brian bruce carl carlos caroline charles chris christian christine claire "
    "daniel dave david diana diego donald elena elizabeth elon emily emma eric eva felix francesco frank "
    "fred gary george greg hans helen henry ian isabel jack jacob james jan jane jason javier jean jeff "
    "jennifer jensen jessica jim joe johannes john jon jonathan jorge jose josé joseph juan julia julie "
    "karen kate kevin kim klaus larry laura lee linda lisa louis lucas luis luke marc marco maria marie "
    "mark marta martin mary matt matthew max michael michel miguel mike nancy nicolas nick oliver olivia "
    "pablo pat patrick paul pedro peter philip pierre rachel richard rob robert roberto roger ryan sam "
    "sandra sara sarah satya scott simon sophie stefan stephen steve sue sundar susan thomas tim tom tony "
    "victor walter wei wolfgang xi yann".split()
)
_MONTHS = frozenset(
    "january february march april may june july august september october november december jan feb mar apr jun jul aug "
    "sep sept oct nov dec".split()
)
_NOT_OF_A_NAME = frozenset(
    "yet but and in on at by for from while as however meanwhile earlier last when after since if "
    "although though then now still also separately according state official monday tuesday wednesday "
    "thursday friday saturday sunday".split()
) | _MONTHS
_ARTICLES = frozenset("the le la les el los der die das dem den il lo o a".split())
_ENDINGS = frozenset("news agency online com blog newsroom inc corp corporation ltd llc plc gmbh ag".split())
# Places whose name begins with "The", as the names of many outlets do.
_THE_PLACES = frozenset("hague bahamas gambia bronx".split())
_SAME = {
    "ap": "associatedpress", "agencefrancepresse": "afp", "presstrustofindia": "pti", "pressassociation": "pamedia",
    "deutschepresseagentur": "dpa", "deutschenpresseagentur": "dpa", "ft": "financialtimes", "wsj": "wallstreetjournal",
    "nyt": "newyorktimes", "accesswire": "accessnewswire", "suddeutschenzeitung": "suddeutschezeitung",
}  # fmt: skip
_SECOND_LEVELS = frozenset("co com org net gov ac edu or ne go".split())


def outlets_named(
    text: str, *, title: str = "", credit: str = "", publishers: frozenset[str] = frozenset()
) -> frozenset[str]:
    """The outlets whose report this article retells, each by one short name.

    `publishers` are the short names of those who published the articles that this one is compared with. One of them is
    a source of news also when the text speaks of it in other ways: "according to ETNews. ETNews said".
    """
    text, title = _without_marks(text), _without_marks(title)
    found = _agencies(text) | _agencies(title)
    found.update(_key(name) for name in credit.split(", ") if name in AGENCIES.values())
    known = publishers | _OUTLETS
    for line in text.split("\n"):
        if via := _VIA.fullmatch(line.strip()):
            found.add(_listed(via["name"], known) or _key(via["name"]))
    for match in _all(_RELEASED, text):
        found.add(_listed(match["name"], known) or _key(match["name"]))
    for match in _all(_SURELY, text):
        listed = _listed(match["name"], known)
        if listed or not _is_person(_bare(match["name"])):
            found.add(listed or _key(match["name"]))
    likely = list(_all(_LIKELY, text))
    as_source = Counter(_bare(match["name"]) for match in (*likely, *_all(_SURELY, text)))
    # Counted once for the whole text, which can hold very many names.
    words = Counter(re.findall(r"[\w&-]+", text))
    acting = frozenset(_ACTS.findall(text))
    checked: dict[str, bool] = {}
    for match in likely:
        if listed := _listed(match["name"], known):
            found.add(listed)
            continue
        name = _bare(match["name"])
        if name not in checked:
            mentions = text.count(name) if " " in name else words[name]
            is_subject = mentions > as_source[name] or name in title or not acting.isdisjoint(name.split())
            checked[name] = bool(name) and not (is_subject or _is_office(name) or _is_person(name))
        if checked[name] or _is_outlets(match):
            found.add(_key(name))
    for match in _all(_OF_ANYBODY, text):
        if _is_outlets(match):
            found.add(_listed(match["name"], _OUTLETS) or _key(match["name"]))
    return frozenset(found - {""})


def _without_marks(text: str) -> str:
    """The text without quotation marks, but with its apostrophes."""
    return _SINGLE_MARKS.sub(lambda match: match[1] or "", _QUOTATION_MARKS.sub("", text.replace("’", "'")))


def names_of_publisher(publisher: str, address: str) -> frozenset[str]:
    """The short names a publisher goes by: its own, and its site's with and without an article and "news"."""
    names = {_short(_trimmed(re.split(r"\s[|–—-]\s", publisher.replace("’", "'"))[0]))}
    try:
        host = (urlsplit(address).hostname or "").removeprefix("www.")
    except ValueError:
        host = ""
    labels = registered_labels(host)
    if len(labels) == 1:
        names.add(host)
    else:
        site = labels[0].replace("-", "")
        site = "ap" if site == "apnews" else site
        article = re.match(r"(?:the|les?|la|el|der|die|das|il)(?=\w{4})", site)
        short = site[article.end() :] if article else site
        names |= {_SAME.get(name, name) for name in (site, short, site.removesuffix("news") or site)}
    return frozenset(names - {""})


def registered_labels(host: str) -> list[str]:
    """The parts of the address that the site had to register: "bbc", "co" and "uk" of "news.bbc.co.uk". The whole host
    as one when it has no such parts."""
    labels = host.split(".")
    is_second_level = len(labels[-1]) == 2 and len(labels) > 1 and labels[-2] in _SECOND_LEVELS
    if len(labels) == 1 or labels[-1].isdigit() or (is_second_level and len(labels) == 2):
        return [host]
    return labels[-3 if is_second_level else -2 :]


def company_credited(credit: str) -> str:
    """The short name of the company that a release is credited to, or nothing."""
    if all(name in AGENCIES.values() for name in credit.split(", ")):
        return ""
    return _short(_trimmed(credit.replace("’", "'")))


def _all(shapes: tuple[re.Pattern[str], ...], text: str) -> Iterator[re.Match[str]]:
    for shape in shapes:
        yield from islice(shape.finditer(text), _MOST_NAMES)


def _agencies(text: str) -> set[str]:
    # Once for the whole text, which can hold very many names.
    found = {"associatedpress"} if _AP.search(text) else set()
    taken = {letters for letters, other in _OTHER_MEANINGS.items() if other is not None and other.search(text)}
    for match in _NAMED.finditer(text):
        key = _key(AGENCIES[match.group().lower()])
        if key not in found and not _is_of_the_company(match, text):
            found.add(key)
    for match in _LETTERS.finditer(text):
        key = match.group().lower()
        if key not in found and match.group() not in taken and not _is_of_the_company(match, text):
            found.add(key)
    return found


def _is_of_the_company(match: re.Match[str], text: str) -> bool:
    before, after = text[max(0, match.start() - 30) : match.start()], text[match.end() : match.end() + 50]
    people = _NOT_THE_AGENCY_AFTER.match(after)
    if people and ((people["then"] or "").strip() in _WITNESSED or _TO_ITS_PEOPLE.search(before)):
        return False
    return people is not None or _NOT_THE_AGENCY_BEFORE.search(before) is not None


def _bare(name: str) -> str:
    """The name alone, out of "Yet The Example Post" or "CNBC's Jo Doe"."""
    return _trimmed(re.split(r"'s?(?:\s|$)", name)[0])


def _trimmed(name: str) -> str:
    words = name.split()
    if "The" in words[1:]:
        words = words[words.index("The", 1) :]
    is_date = False
    while words and (words[0].lower() in _NOT_OF_A_NAME or (is_date and words[0].isdigit())):
        # "On May 5 The Example Post reported".
        is_date = words.pop(0).lower() in _MONTHS
    while words and (words[-1].lower() in _NOT_OF_A_NAME or words[-1].endswith("-based")):
        words.pop()
    return " ".join(words)


def _listed(name: str, known: frozenset[str]) -> str:
    """The short form of a known name, or nothing. Only a known one can hold an "'s" itself: "Tom's Hardware"."""
    ends = [len(name), *(match.start() for match in re.finditer(r"'s?(?=\s|$)", name))]
    keys = (_short(_trimmed(name[:end])) for end in sorted(ends, reverse=True))
    return next((key for key in keys if key in known), "")


def _key(name: str) -> str:
    """One short form for "The Verge" and "Verge", "El País" and "Pais", "Acme Corp." and "ACME"."""
    return _short(_bare(name))


def _short(name: str) -> str:
    letters = unicodedata.normalize("NFKD", name.casefold())
    words = re.findall(r"[^\W_]+", "".join(letter for letter in letters if not unicodedata.combining(letter)))
    if len(words) > 1 and words[0] in _ARTICLES:
        words.pop(0)
    while len(words) > 1 and words[-1] in _ENDINGS:
        words.pop()
    key = "".join(words)
    return "" if key in _ARTICLES else _SAME.get(key, key)


def _is_outlets(match: re.Match[str]) -> bool:
    """Whether the name is an outlet's by itself: "Example Post", "Times of Example", "Daily Example"."""
    name = _bare(match["name"])
    words = [word.lower() for word in name.removeprefix("The ").removeprefix("the ").split()]
    if not words:
        return False
    # In the middle of a sentence, as after "according to", a capital "The" is part of a name.
    has_the = name.startswith("The ") and match.start("name") > match.start() and words[0] not in _THE_PLACES
    return (
        has_the
        or _listed(match["name"], _OUTLETS) != ""
        or words[-1] in _OUTLET_WORDS
        or words[0] in ("daily", "weekly")
        or (len(words) > 2 and words[0] in _OUTLET_WORDS and words[1] == "of")
    )


def _is_office(name: str) -> bool:
    return not _OFFICES.isdisjoint(name.lower().split())


def _is_person(name: str) -> bool:
    words = name.lower().split()
    return not _PERSONS.isdisjoint(words) or (len(words) > 1 and words[0] in _GIVEN_NAMES)
