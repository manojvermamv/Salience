"""Real footage and music from Wikimedia Commons, each file under its own licence.

One question to the API brings the finds and all about them. It goes to en.wikipedia.org, which knows every file of
Commons, because commons.wikimedia.org refuses connections from some networks.
"""

from __future__ import annotations

import asyncio
import html
import re
from collections.abc import Mapping
from typing import Any, Literal

from salience.studio.contracts import Charge, Limits, ToolCard
from salience.studio.tools import http
from salience.studio.tools.http import IDENTITY, Manners, WebProblem, busy
from salience.studio.tools.recorded import (
    LONGEST_SECONDS,
    MOST_BYTES,
    Candidate,
    RecordedTool,
    Rendition,
    best_first,
    licence_of,
)

_SERVICE = "Wikimedia Commons"
# What Wikimedia asks of programs, read on 2026-12-23. The ten a minute are for one that gives no contact details, as
# this one does unless the installation names itself; 200 would be allowed with them.
# https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits and https://wikitech.wikimedia.org/wiki/Robot_policy
_QUESTIONS = Manners(at_once=1, a_minute=10, rest_after_slow=5.0)
_FILES = Manners(at_once=2, bytes_a_second=25_000_000 / 8)
_HOSTS = {"en.wikipedia.org": _QUESTIONS, "upload.wikimedia.org": _FILES, "thumb.wikimedia.org": _FILES}
_FINDS = 40
_PARTS = 5
_TRIES = 3
_PREVIEW_WIDTH = 500  # one of the widths that Wikimedia keeps ready
_MOMENTS = (0.15, 0.5, 0.85)
_LARGE_SOUND = 30_000_000

_WARNINGS = {
    "personality": "People in it may have rights of their own, such as to their likeness.",
    "trademark": "It shows a trademark, which its owner may protect.",
}
_OTHER_WARNING = "Its source warns that its use is restricted in some other way."
# Categories that say the licence itself is in doubt.
_DOUBTFUL = re.compile(r"license review needed|possibly unfree|deletion request|(?:no|missing) permission", re.I)
# What stands in the place of an author when nobody is named.
_NO_NAME = re.compile(
    r"\b(?:null|none|unknown|unspecified|unidentified|anonymous|uncredited|not provided|see (?:description|source)"
    r"|own work|author|artist|photographer|creator|courtesy|n/a)\b|[\W_]+",
    re.I,
)
# Commons has far more recorded speech, birds and streets than music, and its search does not tell them apart.
_MUSIC = re.compile(
    r"\b(?:music\w*|melod\w+|soundtracks?|instrumentals?|sonatas?|symphon\w+|orchestra\w*|concertos?|waltz(?:es)?"
    r"|jazz|ragtime|piano\w*|guitars?|violins?|cellos?|synth\w*)\b",
    re.I,
)
_NOT_MUSIC = re.compile(
    r"\b(?:pronunciations?|spoken|speech(?:es)?|interviews?|podcasts?|audiobooks?|lectures?|sounds? of|noise"
    r"|(?:field|sound) recordings?|sound effects?|ambiences?|birds?)\b",
    re.I,
)


def _card(tool_id: str, name: str, ability: Literal["shot", "music"]) -> ToolCard:
    return ToolCard(
        tool_id=tool_id,
        version="1",
        name=name,
        ability=ability,
        origin="recorded",
        limits=Limits(max_seconds=LONGEST_SECONDS),
        charge=Charge(kind="free"),
        cancel="never",
        same_key_same_job=True,
        quiet_seconds=600,  # a large file on a slow line
        hosts=tuple(_HOSTS),
    )


class _Wikimedia(RecordedTool):
    _kind: Literal["video", "audio"]

    def __init__(self, card: ToolCard, base_url: str | None, identity: str) -> None:
        super().__init__(card, _SERVICE, base_url=base_url, identity=identity, manners=_HOSTS)
        self._api = (base_url or "https://en.wikipedia.org") + "/w/api.php"

    async def _ask_anything(self) -> None:
        await self._listing({"action": "query", "format": "json"})

    async def _search(self, words: str) -> list[Candidate]:
        pages = await self._pages(
            {
                "action": "query",
                "format": "json",
                "formatversion": "2",
                "generator": "search",
                "gsrnamespace": "6",
                "gsrlimit": str(_FINDS),
                "gsrsearch": f"{words} filetype:{self._kind}",
                "prop": "videoinfo",  # says all that imageinfo does, and which renditions there are
                "viprop": "url|size|mime|extmetadata|derivatives",
                "viextmetadatalanguage": "en",
                "viurlwidth": str(_PREVIEW_WIDTH),
            }
        )
        found = [self._candidate(page) for page in sorted(pages, key=lambda page: _number(page.get("index")))]
        return [candidate for candidate in found if candidate is not None]

    async def _pages(self, question: dict[str, str]) -> list[dict[str, Any]]:
        """The found files. A listing that takes Wikimedia long comes in parts, each with the rest of some files."""
        whole: dict[object, dict[str, Any]] = {}
        rest: dict[str, str] = {}
        for _ in range(_PARTS):
            listing = await self._listing({**question, **rest})
            pages = _dict(listing.get("query")).get("pages")
            for page in pages if isinstance(pages, list) else []:
                if isinstance(page, dict):
                    whole.setdefault(page.get("title"), {}).update(page)
            rest = {name: str(value) for name, value in _dict(listing.get("continue")).items()}
            if "batchcomplete" in listing or not rest:
                break  # what else there is would be further finds
        return list(whole.values())

    async def _listing(self, question: dict[str, str]) -> dict[str, Any]:
        for attempt in range(_TRIES):
            listing = (await self._web.read(self._api, params=question)).json()
            if not isinstance(listing, dict):
                raise WebProblem(f"{_SERVICE} did not give a usable answer.", "status", status=200)
            if "error" not in listing:
                return listing
            # Its own trouble, such as a search that is too busy, comes with status 200.
            if attempt < _TRIES - 1:
                await asyncio.sleep(http.BUSY_SECONDS)
        raise busy(_SERVICE, None)

    def _candidate(self, page: dict[str, Any]) -> Candidate | None:
        """What the listing says of one file, or None when its licence or owner is not clear."""
        infos = page.get("videoinfo")
        info = _dict(infos[0]) if isinstance(infos, list) and infos else {}
        about = _dict(info.get("extmetadata"))
        title, page_url = page.get("title"), info.get("descriptionurl")
        licence = licence_of(_said(about, "LicenseShortName"))
        if not isinstance(title, str) or not isinstance(page_url, str) or not 0 < len(title) <= 400 or licence is None:
            return None
        categories = tuple(filter(None, _said(about, "Categories").split("|")))
        restrictions = [word for word in re.split(r"[|,\s]+", _said(about, "Restrictions").lower()) if word]
        doubtful = any(_DOUBTFUL.search(category) for category in categories)
        if doubtful or _said(about, "NonFree").lower() == "true" or "2257" in restrictions:
            return None
        author = next((name for name in (_said(about, "Attribution"), _said(about, "Artist")) if _is_name(name)), "")
        if not author:
            if licence not in ("public-domain", "cc0"):
                return None  # it must be credited, and nobody is named
            author = "Unknown"
        licence_url = _said(about, "LicenseUrl")
        seconds = _number(info.get("duration"))
        return Candidate(
            item=title,
            page_url=page_url,
            title=title.removeprefix("File:").rsplit(".", 1)[0],
            author=author,
            licence=licence,
            licence_url=licence_url if licence_url.startswith("http") else None,
            text=_said(about, "ImageDescription"),
            labels=categories,
            warnings=tuple(dict.fromkeys(_WARNINGS.get(word, _OTHER_WARNING) for word in restrictions)),
            seconds=seconds,
            renditions=self._renditions(info, seconds),
            stills=_stills(info.get("thumburl"), seconds),
        )

    def _renditions(self, info: dict[str, Any], seconds: float) -> tuple[Rendition, ...]:
        raise NotImplementedError


class WikimediaFootage(_Wikimedia):
    _kind = "video"

    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        super().__init__(_card("wikimedia-footage", "Footage from Wikimedia Commons", "shot"), base_url, identity)

    def _renditions(self, info: dict[str, Any], seconds: float) -> tuple[Rendition, ...]:
        return best_first([_original(info), *_converted(info, seconds)])


class WikimediaMusic(_Wikimedia):
    _kind = "audio"

    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        super().__init__(_card("wikimedia-music", "Music from Wikimedia Commons", "music"), base_url, identity)

    def _candidate(self, page: dict[str, Any]) -> Candidate | None:
        found = super()._candidate(page)
        if found is None:
            return None
        return found if _MUSIC.search(found.all_text) and not _NOT_MUSIC.search(found.all_text) else None

    def _renditions(self, info: dict[str, Any], seconds: float) -> tuple[Rendition, ...]:
        if "midi" in str(info.get("mime")):
            return ()  # notes for an instrument, not a recording
        original, converted = _original(info), _converted(info, seconds)
        small = original.size is not None and original.size <= _LARGE_SOUND
        every = [original, *converted] if small else [*converted, original]
        return tuple(r for r in every if r.size is not None and 0 < r.size <= MOST_BYTES)


def _original(info: dict[str, Any]) -> Rendition:
    lines = min(_number(info.get("width")), _number(info.get("height")))
    return Rendition(_plain(info.get("url")), int(lines), int(_number(info.get("size"))), size_known=True)


def _converted(info: dict[str, Any], seconds: float) -> list[Rendition]:
    """The copies that Wikimedia made in other sizes. How many bytes they have is worked out from their rate."""
    converted = []
    derivatives = info.get("derivatives")
    for one in derivatives if isinstance(derivatives, list) else []:
        one = _dict(one)
        rate = _number(one.get("bandwidth"))
        # Without a key it is the original again. Without a rate it is a playlist, or was never made.
        if not one.get("transcodekey") or rate <= 0:
            continue
        lines = min(_number(one.get("width")), _number(one.get("height")))
        converted.append(Rendition(_plain(one.get("src")), int(lines), int(rate * seconds / 8)))
    return converted


def _is_name(author: str) -> bool:
    return bool(_NO_NAME.sub("", author)) and not author.lower().startswith("no machine-readable author")


def _stills(picture: object, seconds: float) -> tuple[str, ...]:
    """Addresses of small pictures from three moments. The listing gives one, and a moment can be put in its name."""
    if not isinstance(picture, str) or seconds <= 0:
        return ()
    folder, _, name = _plain(picture).rpartition("/")
    width = re.match(r"\d+px-", name)
    if width is None:
        return ()
    rest = name[width.end() :].removeprefix("-")
    return tuple(f"{folder}/{width[0]}seek%3D{int(seconds * moment)}-{rest}" for moment in _MOMENTS)


def _plain(url: object) -> str:
    """An address without the part that only counts visits."""
    return url.partition("?")[0] if isinstance(url, str) else ""


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _number(value: object) -> float:
    return float(value) if isinstance(value, int | float) else 0.0


def _said(about: dict[str, Any], name: str) -> str:
    """One field as plain text. The source gives it as HTML, with parts that a browser would not show."""
    value = _dict(about.get(name)).get("value")
    text = re.sub(r"<(\w+)[^>]*display:\s*none[^>]*>.*?</\1>", "", str(value or ""), flags=re.S)
    text = re.sub(r"</?(?:br|p|div|li|ul|ol|dd|dt|dl|td|tr|table)\b[^>]*>", " ", text)
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", text)).split())
