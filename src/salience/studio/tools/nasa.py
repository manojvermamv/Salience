"""Real footage from NASA's image and video library.

NASA's own films are free to use with credit to NASA. The library also holds films of others, and says so only in
words, so an item that names another owner anywhere is left out.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any
from urllib.parse import quote

from salience.studio.contracts import Charge, Licence, Limits, ToolCard
from salience.studio.tools.http import IDENTITY, WebProblem
from salience.studio.tools.recorded import (
    LONGEST_SECONDS,
    MOST_BYTES,
    Candidate,
    RecordedTool,
    Rendition,
    best_first,
)

_SERVICE = "NASA"
_TERMS = "https://www.nasa.gov/nasa-brand-center/images-and-media/"
_FINDS = 40
# The most lines a rendition has. NASA does not publish this; it follows from the rate of the files.
_LINES = {"medium": 720, "large": 1080}

# NASA under its own names and those of its centres. Whoever else is named as the maker or owner of a film may hold
# rights to it, a photographer who works for NASA included, since a name does not say who that is.
_CENTRES = (
    r"jpl(?:-caltech)?|jet propulsion lab(?:oratory)?|gsfc|jsc|ksc|msfc|larc|lrc|grc|arc|afrc|dfrc|ssc|maf|wff|hq"
    r"|headquarters|johnson|kennedy|goddard|marshall|langley|glenn|ames|armstrong|dryden|stennis|michoud|wallops"
)
_PLACE = r"(?: (?:space|flight|research|assembly|center|centre|facility|scientific|visualization|studio|tv))*"
_NASA = re.compile(
    rf"nasa(?:['’]s)?(?: (?:tv|{_CENTRES}))?{_PLACE}"
    rf"|(?:{_CENTRES}){_PLACE}|scientific visualization studio",
    re.IGNORECASE,
)
_FULL_NAME = re.compile("national aeronautics and space administration", re.IGNORECASE)
# How NASA credits its own photographers: "NASA/Sam Lott". Its rules say that what belongs to somebody else is marked with
# a copyright and the holder's name, which `_names_an_owner` finds. Companies and institutes are credited in the same way,
# so none of their words may be in the name.
_BY_ITS_OWN = re.compile(
    r"(?i:nasa)\s*[/\\]\s*([A-Z][\w'’.-]+(?: [A-Z]\.?)?(?: [A-Z][\w'’-]+){1,2})(?=\s*(?:$|[.,;)\n]|\band\b|&))",
)
_NO_PERSON = re.compile(
    r"\b(?:aero\w*|agency|air|alliance|associat\w*|astro\w*|ball|blue|boeing|cent(?:er|re)|college|company|corp\w*|council"
    r"|department|dynamics|engineering|enterprises?|firefly|force|foundation|galactic|group|grumman|hopkins|images?|inc|industries"
    r"|institut\w*|instruments?|international|intuitive|journal|lab\w*|launch|limited|llc|lockheed|ltd|machines?|magazine|media"
    r"|mellon|motors|museum|national|navy|network|news\w*|northrop|observatory|orbit\w*|origin|partners?|photo\w*|pictures?"
    r"|press|productions?|relativity|research|rocket\w*|science\w*|sierra|society|solutions?|space\w*|state|studios?|survey"
    r"|systems?|tech\w*|telescope|times|tv|union|united|universit\w*|virgin|works?)\b",
    re.IGNORECASE,
)
_BETWEEN_NAMES = re.compile(r"\s*(?:[/,;&|]|\band\b|\bor\b)\s*", re.IGNORECASE)
_BEFORE_NAMES = re.compile(
    r"(?:\W+|\d{4}|(?:image|video|photo|footage|animation|credits?|courtesy|copyright|provided|by|of|to|the)\b)+", re.I
)
# Where running text names an owner, up to the end of its sentence.
_OWNER = re.compile(
    r"(?:\bcredits?\s*:|\bcourtesy\b|\bprovided by\b|\bcopyright\b|©|\b(?:footage|video|animation|photos?) by\b)"
    r"(?:(?!\.\s)[^\n]){0,200}",
    re.IGNORECASE,
)
# Signs of somebody else's rights, whoever it is. Music in a NASA film is as a rule licensed for that film alone.
_RIGHTS = re.compile(
    r"\b(?:music|getty|associated press|reuters|shutterstock|pond5|licen[sc]ed|used with permission"
    r"|all rights reserved)\b",
    re.IGNORECASE,
)
# Where the data kept with a film or a picture says whose it is.
_RIGHTS_NAMED = (
    "XMP:Rights", "XMP:Credit", "QuickTime:Copyright", "EXIF:Copyright", "IPTC:CopyrightNotice", "IPTC:Credit"
)
_OWN_NOTICE = re.compile(r"for copyright and restrictions refer to https?://(?:www\.)?nasa\.gov/\S*", re.IGNORECASE)


class NasaFootage(RecordedTool):
    _details_at_most = 16

    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        card = ToolCard(
            tool_id="nasa-footage",
            version="1",
            name="Footage from NASA",
            ability="shot",
            origin="recorded",
            limits=Limits(max_seconds=LONGEST_SECONDS),
            charge=Charge(kind="free"),
            cancel="never",
            same_key_same_job=True,
            quiet_seconds=600,  # a large file on a slow line
            hosts=("images-api.nasa.gov", "images-assets.nasa.gov"),
        )
        super().__init__(card, _SERVICE, base_url=base_url, identity=identity)
        self._api = base_url or "https://images-api.nasa.gov"
        self._few_at_once = asyncio.Semaphore(4)

    def _terms_not_allowed(self, licences: Sequence[Licence]) -> str | None:
        if "nasa-media" in licences:
            return None
        return "NASA's footage comes under NASA's own terms, which this video does not allow."

    async def _ask_anything(self) -> None:
        await self._collection("/search", {"q": "moon", "media_type": "video", "page_size": "1"})

    async def _search(self, words: str) -> list[Candidate]:
        items = await self._collection("/search", {"q": words, "media_type": "video", "page_size": str(_FINDS)})
        return [found for item in items if (found := nasas_own(item)) is not None]

    async def _complete(self, found: Candidate) -> Candidate | None:
        """Learn how long and how sharp it is, whose it is, and how large its files are."""
        async with self._few_at_once:
            items = await self._collection("/asset/" + quote(found.item, safe=""), {})
            files = [encrypted(item.get("href")) for item in items]
            data = next((file for file in files if file.endswith("/metadata.json")), None)
            if data is None:
                return None
            about = (await self._web.read(data)).json()
            if not isinstance(about, dict) or not says_nasas(about):
                return None
            seconds = _seconds(_text(about, "QuickTime:Duration"))
            sides = [about.get("QuickTime:ImageWidth"), about.get("QuickTime:ImageHeight")]
            lines = min((side if isinstance(side, int) else 0) for side in sides)
            return replace(
                found,
                seconds=seconds,
                renditions=await self._renditions(files, lines) if 0 < seconds <= LONGEST_SECONDS else (),
                stills=_stills(files),
            )

    async def _renditions(self, files: Sequence[str], lines: int) -> tuple[Rendition, ...]:
        by_name = {name: file for file in files if (name := _rendition_name(file))}
        ordered = best_first(
            Rendition(by_name[name], min(lines, most))
            for name, most in (*_LINES.items(), ("orig", lines))
            if name in by_name
        )
        # The size of the one to use is asked for. The later ones only stand in if it cannot be fetched.
        for number, rendition in enumerate(ordered):
            try:
                size = await self._web.size(rendition.url)
            except WebProblem as problem:
                if problem.kind != "status":
                    raise
                continue
            if size is not None and size <= MOST_BYTES:
                return (replace(rendition, size=size, size_known=True), *ordered[number + 1 :])
        return ()

    async def _collection(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        return items_in((await self._web.read(self._api + path, params=params)).json())


def items_in(answer: object) -> list[dict[str, Any]]:
    """The items of a listing. Raises WebProblem for what is none."""
    collection = answer.get("collection") if isinstance(answer, dict) else None
    items = collection.get("items") if isinstance(collection, dict) else None
    if not isinstance(items, list):
        raise WebProblem(f"{_SERVICE} did not give a usable answer.", "status", status=200)
    return [item for item in items if isinstance(item, dict)]


def nasas_own(item: dict[str, Any]) -> Candidate | None:
    """What a search says of a film or a picture, or None when it may not be NASA's own."""
    data = item.get("data")
    about = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
    name = _text(about, "nasa_id")
    if not 0 < len(name) <= 400 or not _is_nasas(about):
        return None
    return Candidate(
        item=name,
        page_url="https://images.nasa.gov/details/" + quote(name, safe=""),
        title=_text(about, "title"),
        author=_credit(_text(about, "photographer") or _text(about, "secondary_creator")),
        licence="nasa-media",
        licence_url=_TERMS,
        text=_text(about, "description"),
        labels=_texts(about, "keywords"),
    )


def _is_nasas(about: dict[str, Any]) -> bool:
    """Whether the search's entry for an item says that it is NASA's, and names nobody else as holding rights."""
    makers = [_text(about, name) for name in ("photographer", "secondary_creator")]
    if not _names_only_nasa(_text(about, "center")) or any(maker and not _names_only_nasa(maker) for maker in makers):
        return False
    return not _names_an_owner(f"{_text(about, 'title')}\n{_text(about, 'description')}", _texts(about, "keywords"))


def says_nasas(about: dict[str, Any]) -> bool:
    """The same of the data kept with an item's files, which can say more."""
    makers = [_text(about, "AVAIL:" + name) for name in ("Photographer", "SecondaryCreator")]
    # The owner is as a rule the short name of an account, which says nothing.
    owner = _text(about, "AVAIL:Owner")
    makers += [owner] if re.search(r"[\s/]", owner) else []
    rights = [_text(about, name) for name in _RIGHTS_NAMED]
    makers += [said for said in rights if not _OWN_NOTICE.fullmatch(said)]
    if any(maker and not _names_only_nasa(maker) for maker in makers):
        return False
    return not _names_an_owner(_text(about, "AVAIL:Description"), _texts(about, "AVAIL:Keywords"))


def _names_only_nasa(said: str) -> bool:
    said = _FULL_NAME.sub("NASA", said)
    if not re.search("copyright|©", said, re.IGNORECASE):
        said = _BY_ITS_OWN.sub(lambda found: found[0] if _NO_PERSON.search(found[1]) else "NASA", said)
    before = _BEFORE_NAMES.match(said)
    names = [name for name in _BETWEEN_NAMES.split(said[before.end() if before else 0 :].rstrip(" .")) if name]
    return bool(names) and all(_NASA.fullmatch(name) for name in names)


def _names_an_owner(text: str, keywords: Sequence[str]) -> bool:
    """Whether anybody but NASA is named as holding rights. A company that is only shown or spoken of is not."""
    if _RIGHTS.search("\n".join([text, *keywords])):
        return True
    credits = [credit[0] for credit in _OWNER.finditer("\n".join([text, *keywords]))]
    credits += [keyword for keyword in keywords if "/" in keyword and "nasa" in keyword.lower()]
    return any(not _names_only_nasa(credit) for credit in credits)


def _credit(maker: str) -> str:
    """How to credit an item whose maker is NASA or one of its centres."""
    if not maker or maker.startswith("NASA or National"):
        return "NASA"
    return maker if maker.upper().startswith("NASA") else f"NASA/{maker}"


def _rendition_name(file: str) -> str | None:
    match = re.search(r"~(orig|large|medium)\.(?:mp4|mov|m4v)$", file)
    return match[1] if match else None


def _stills(files: Sequence[str]) -> tuple[str, ...]:
    """Three of the pictures NASA keeps of an item, which are numbered by their moment."""
    numbered = sorted(file for file in files if re.search(r"~medium_\d\.jpg$", file))
    return tuple(dict.fromkeys(numbered[place] for place in (0, len(numbered) // 2, -1))) if numbered else ()


def encrypted(url: object) -> str:
    """The listing gives addresses with plain http and with spaces in them."""
    if not isinstance(url, str):
        return ""
    if url.startswith("http://images-"):
        url = "https" + url.removeprefix("http")
    return quote(url, safe=":/%~")


def _seconds(said: str) -> float:
    """A length such as "14.63 s" or "0:03:39"."""
    if match := re.fullmatch(r"(\d+(?:\.\d+)?) s", said):
        return float(match[1])
    if match := re.fullmatch(r"(\d+):(\d\d):(\d\d)", said):
        return float(int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3]))
    return 0.0


def _text(about: dict[str, Any], name: str) -> str:
    value = about.get(name)
    return " ".join(value.split()) if isinstance(value, str) else ""


def _texts(about: dict[str, Any], name: str) -> tuple[str, ...]:
    value = about.get(name)
    return tuple(str(one) for one in value) if isinstance(value, list) else ()
