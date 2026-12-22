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

_OTHERS = re.compile(
    r"\b(?:spacex|boeing|lockheed|northrop|grumman|blue origin|sierra (?:space|nevada)|rocket lab|axiom|ula"
    r"|united launch alliance|virgin|getty|associated press|reuters|shutterstock|pond5|esa|jaxa|csa|roscosmos"
    r"|(?:european|canadian|japanese|russian)[\w ]* space agency|all rights reserved)\b",
    re.IGNORECASE,
)
# A credit in running text, up to the end of its sentence.
_CREDIT = re.compile(r"(?:\bcredits?\s*:|\bcourtesy\b|©|\bcopyright\b)(?:(?!\.\s).){0,200}", re.IGNORECASE | re.S)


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
        found = []
        for item in items:
            data = item.get("data")
            about = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
            name, title = _text(about, "nasa_id"), _text(about, "title")
            if not 0 < len(name) <= 400 or _is_anothers(about, ("photographer", "secondary_creator")):
                continue
            description = _text(about, "description")
            if any(not _is_nasas(credit[0]) for credit in _CREDIT.finditer(f"{title}\n{description}")):
                continue
            keywords = about.get("keywords")
            found.append(
                Candidate(
                    item=name,
                    page_url="https://images.nasa.gov/details/" + quote(name, safe=""),
                    title=title,
                    author=_credit(_text(about, "photographer") or _text(about, "secondary_creator")),
                    licence="nasa-media",
                    licence_url=_TERMS,
                    text="\n".join([description, *map(str, keywords if isinstance(keywords, list) else [])]),
                )
            )
        return found

    async def _complete(self, found: Candidate) -> Candidate | None:
        """Learn how long and how sharp it is, whose it is, and how large its files are."""
        async with self._few_at_once:
            items = await self._collection("/asset/" + quote(found.item, safe=""), {})
            files = [_encrypted(item.get("href")) for item in items]
            data = next((file for file in files if file.endswith("/metadata.json")), None)
            if data is None:
                return None
            about = (await self._web.read(data)).json()
            if not isinstance(about, dict) or _is_anothers(about, ("AVAIL:Photographer", "AVAIL:SecondaryCreator")):
                return None
            rights = [_text(about, name) for name in ("XMP:Rights", "XMP:Credit", "QuickTime:Copyright")]
            if any(said and not _is_nasas(said) for said in rights):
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
                return (replace(rendition, size=size), *ordered[number + 1 :])
        return ()

    async def _collection(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        answer = (await self._web.read(self._api + path, params=params)).json()
        collection = answer.get("collection") if isinstance(answer, dict) else None
        items = collection.get("items") if isinstance(collection, dict) else None
        if not isinstance(items, list):
            raise WebProblem(f"{_SERVICE} did not give a usable answer.", "status", status=200)
        return [item for item in items if isinstance(item, dict)]


def _is_nasas(said: str) -> bool:
    return re.search(r"\bnasa\b|public domain", said, re.IGNORECASE) is not None and not _OTHERS.search(said)


def _is_anothers(about: dict[str, Any], names: Sequence[str]) -> bool:
    return any(_OTHERS.search(_text(about, name)) for name in names)


def _credit(maker: str) -> str:
    if not maker or maker.startswith("NASA or National"):
        return "NASA"
    return maker if "NASA" in maker else f"NASA/{maker}"


def _rendition_name(file: str) -> str | None:
    match = re.search(r"~(orig|large|medium)\.(?:mp4|mov|m4v)$", file)
    return match[1] if match else None


def _stills(files: Sequence[str]) -> tuple[str, ...]:
    """Three of the pictures NASA keeps of an item, which are numbered by their moment."""
    numbered = sorted(file for file in files if re.search(r"~medium_\d\.jpg$", file))
    return tuple(dict.fromkeys(numbered[place] for place in (0, len(numbered) // 2, -1))) if numbered else ()


def _encrypted(url: object) -> str:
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
