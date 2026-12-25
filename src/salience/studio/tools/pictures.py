"""Real pictures from free sources, for shots that no footage was found for: NASA's image library, WordPress's
directory of photographs, and Openverse.

Openverse lists the free pictures of many archives. Only those whose author and licence are stated are used, and only
from a few hosts. Without an account it may be asked ten times a day (read from its answers on 2026-12-25), so it is
asked once for an order, only when the others have too little, and its answers are kept.
"""

from __future__ import annotations

import asyncio
import html
import json
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from salience.studio.contracts import (
    Camera,
    Cancelled,
    Charge,
    Job,
    Licence,
    Limits,
    Option,
    Order,
    Plan,
    ShotOrder,
    Source,
    TitleCard,
    TitlesOrder,
    Tool,
    ToolBroken,
    ToolCard,
)
from salience.studio.edit.editlist import Frame, frame_for
from salience.studio.edit.ffmpeg import EditFailed, FileRefused, Media, MediaMissing, find_media
from salience.studio.lettering import opened
from salience.studio.placing import drawn_rows
from salience.studio.program import ProgramTool
from salience.studio.search import shortened
from salience.studio.stills import (
    MOST_ENLARGED,
    MOST_PIXELS,
    credit_room,
    enlarged,
    moving_picture,
    picture_size,
)
from salience.studio.tools.http import (
    IDENTITY,
    Manners,
    Web,
    WebProblem,
    busy,
    file_tag,
    kind_of,
    save_first,
)
from salience.studio.tools.nasa import encrypted, items_in, nasas_own, says_nasas
from salience.studio.tools.recorded import (
    Candidate,
    Words,
    in_time,
    job_done,
    job_failed,
    may_pass,
    names_harm,
    says_it_is_drawn,
    searchable,
    significant,
    when_again,
)
from salience.studio.tools.shelf import MOST_BYTES, About, Kept, Look, OfNoUse, Shelf, ShelfFull
from salience.studio.tools.wikimedia import FILES as WIKIMEDIA_FILES
from salience.studio.tools.wikimedia import is_name

LONGEST_SECONDS = 30.0  # nobody looks at one picture for longer

_NASA, _WORDPRESS, _OPENVERSE = "NASA", "WordPress", "Openverse"
_NASA_API, _OPENVERSE_API = "https://images-api.nasa.gov", "https://api.openverse.org"
_WORDPRESS_API, _WORDPRESS_PHOTOS = "https://wordpress.org", "/photos/wp-json/wp/v2/photos"
# It says "All photos are CC0 licensed" (read on 2026-12-25).
_WORDPRESS_LICENCE = "https://wordpress.org/photos/license/"
# Where Openverse's finds are fetched from. Finds on other hosts are left out. pd.w.org has WordPress's directory of
# photographs and StockSnap has nothing but CC0; the last two are museums that state it for what Openverse lists.
_COMMONS_HOST = "upload.wikimedia.org"
_ORIGINALS = (
    "live.staticflickr.com", _COMMONS_HOST, "pd.w.org", "cdn.stocksnap.io", "images.metmuseum.org", "ids.si.edu"
)
_THEIR_HOST = "The host of the picture"
_NASA_HOSTS = ("images-api.nasa.gov", "images-assets.nasa.gov")
_WORDPRESS_HOSTS = ("wordpress.org",)
_OPENVERSE_HOSTS = ("api.openverse.org",)
# WordPress names no limits, so it is asked for little at a time.
_MANNERS = {
    "api.openverse.org": Manners(at_once=5, a_minute=90),
    "wordpress.org": Manners(at_once=3, a_minute=30),
    _COMMONS_HOST: WIKIMEDIA_FILES,
}

_OPTIONS = 6
_ENOUGH = 3  # with fewer than this that can be fetched, the finds after the best are looked into as well
_OF_ONE_TITLE = 2  # a series of the same thing would leave no room for anything else
_RESTS = "openverse, left alone until"  # the name under which that moment is kept
_PHRASES, _NASA_FINDS, _OTHER_FINDS = 3, 60, 20
_SEARCH_SECONDS, _LOOK_SECONDS, _FETCH_SECONDS = 12.0, 12.0, 90.0
_CHECK_SECONDS = 20.0
_FEWEST = 600  # pixels on the short side; what is shown of a picture is measured apart
_FETCHES, _PATIENCE_SECONDS = 3, 12.0  # a host that asks for a short wait gets it, and is then asked again
_STILL_WORKS_SECONDS = 300.0
# Widths that Wikimedia keeps ready of every picture: for a preview, and instead of an original that is too large.
_COMMONS_PREVIEW, _COMMONS_LARGE = 500, 1920
_PREVIEW_BYTES, _PREVIEW_WIDTH = 2_000_000, 640
# Of the words searched for so many have to be in all that is said of a picture, and in its title.
_MOST_OF_WORDS, _IN_TITLE = 3 / 4, 1 / 2
_WORDS_KEPT = 1000  # letters of what is said of a picture
_AUTHOR_LETTERS = (60, 44, 32, 22, 14)  # tried in turn until the credit fits its place

# What Openverse calls the licences that may be used, how a credit names them, and what is in their address.
_OPEN_LICENCES: Mapping[str, tuple[Licence, str, str]] = {
    "pdm": ("public-domain", "public domain", "/publicdomain/mark/"),
    "cc0": ("cc0", "CC0", "/publicdomain/zero/"),
    "by": ("cc-by", "CC BY", "/licenses/by/"),
}
_NOT_PHOTOGRAPHS = frozenset({"illustration", "digitized_artwork"})
# How a title says that nobody photographed what is seen.
_DRAWN_TITLE = re.compile(
    r"\b(?:illustrat\w+|drawings?|drawn|diagrams?|infographics?|charts?|graphs?|maps?|logos?|icons?|clip ?art|vectors?"
    r"|paintings?|painted|engravings?|sketch(?:es)?|cartoons?|comics?|posters?|artworks?|(?:3d )?render(?:s|ed|ings?)?"
    r"|3d model|concepts?|impressions?|screenshots?|schematics?|blueprints?|stereo|anaglyph|collage"
    r"|ai[- ]generated|generated (?:by|with)|midjourney|stable diffusion|dall[-·. ]?e)\b",
    re.IGNORECASE,
)
_FILE_NAME = re.compile(r"^File:|\.(?:jpe?g|png)$", re.IGNORECASE)
_NARROWER = re.compile(r"/(\d{3,4})w/")  # in an address of StockSnap, whose listed size is that of the original
_PICTURE = re.compile(r"\.(?:jpe?g|png)$", re.IGNORECASE)


@dataclass(frozen=True)
class _Find:
    about: About
    width: int
    height: int
    size: int | None  # in bytes, where the source says it
    preview: str
    said_words: int = 0  # so many of the words are in a description that its source does not pass on
    preview_tells: bool = False  # the preview is from the same host, so with it the host gives out the picture too


@dataclass(frozen=True)
class _Ready:
    """A find that can be fetched, with its preview."""

    find: _Find
    preview: Path


class FreePictures:
    """`folder` is where fetched pictures are kept, and `letters` the tool that draws the credit. Without them, they
    are taken from the installation's settings."""

    def __init__(
        self,
        environment: Mapping[str, str],
        *,
        base_url: str | None = None,
        identity: str = IDENTITY,
        folder: Path | None = None,
        letters: Tool | None = None,
    ) -> None:
        self._environment = environment
        self._base_url = base_url
        self._webs = {
            _NASA: Web(_NASA, _NASA_HOSTS, test_url=base_url, identity=identity),
            _WORDPRESS: Web(_WORDPRESS, _WORDPRESS_HOSTS, test_url=base_url, identity=identity, manners=_MANNERS),
            _OPENVERSE: Web(_OPENVERSE, _OPENVERSE_HOSTS, test_url=base_url, identity=identity, manners=_MANNERS),
            _THEIR_HOST: Web(_THEIR_HOST, _ORIGINALS, test_url=base_url, identity=identity, manners=_MANNERS),
        }
        folder = folder or _folder(environment)
        self._shelf = None if folder is None else Shelf(folder)
        self._letters = letters
        self._own_letters: ProgramTool | None = None
        self._worked_at: float | None = None

    @property
    def card(self) -> ToolCard:
        return ToolCard(
            tool_id="free-pictures",
            version="1",
            name="Free pictures",
            ability="shot",
            origin="picture",
            limits=Limits(max_seconds=LONGEST_SECONDS),
            charge=Charge(kind="free"),
            cancel="never",
            same_key_same_job=True,
            quiet_seconds=600,
            hosts=(*_NASA_HOSTS, *_WORDPRESS_HOSTS, *_OPENVERSE_HOSTS, *_ORIGINALS),
        )

    # --- What the studio calls

    async def check(self) -> str | None:
        try:
            find_media(self._environment)
        except MediaMissing as missing:
            return str(missing)
        if self._shelf is None:
            return "It has no folder to keep pictures in."
        if await self._lettering() is None:
            return "Nothing here can letter the credit that a picture has to carry."
        if self._worked_at is not None and time.monotonic() - self._worked_at < _STILL_WORKS_SECONDS:
            return None
        problem = _late(_NASA)
        # One of them is enough. Openverse is asked for something that does not count as a search.
        moon = {"q": "moon", "media_type": "image", "page_size": "1"}
        for source, url, params in (
            (_NASA, self._nasa + "/search", moon),
            (_WORDPRESS, self._wordpress + _WORDPRESS_PHOTOS, {"search": "moon", "per_page": "1"}),
            (_OPENVERSE, self._openverse + "/v1/images/stats/", None),
        ):
            try:
                async with asyncio.timeout(_CHECK_SECONDS):
                    await self._webs[source].read(url, params=params)
            except WebProblem as found:
                problem = found
            except TimeoutError:
                continue
            else:
                self._worked_at = time.monotonic()
                return None
        return str(problem)

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, ShotOrder):
            return Plan(why_not=f"{self.card.name} cannot do this kind of work.")
        why_not = _beyond_pictures(order)
        if why_not is not None:
            return Plan(why_not=why_not)
        if self._shelf is None:
            return Plan(why_not="It has no folder to keep pictures in.")
        phrases = [searchable(phrase) for phrase in order.search] or [" ".join(significant(order.wanted)[:3])]
        phrases = list(filter(None, dict.fromkeys(phrases)))
        if not phrases:
            return Plan(why_not="There are no words to search pictures with.")
        full = self._shelf.full()
        if full is not None:
            return await self._from_the_shelf(self._shelf, order, phrases, full, out_dir)

        kept, room, frame = self._shelf.kept(), self._shelf.room(), frame_for(order.aspect)

        def usable(find: _Find) -> bool:
            fits = _may_be_used(find.about, order) and _is_sharp(find.width, find.height, frame)
            return fits and (find.about.item in kept or find.size is None or find.size <= room)

        found, problems = await self._search(order, phrases, usable)
        wish = Words([order.wanted, phrases[0]])
        likely = _varied(sorted(found, key=lambda find: _place(find, frame, wish)))
        ready: list[_Ready] = []
        for some in (likely[:_OPTIONS], likely[_OPTIONS : 2 * _OPTIONS]):
            if len(ready) >= _ENOUGH:
                break
            work = [self._look_into(find, find.about.item in kept, out_dir) for find in some]
            looked = await in_time(work, _LOOK_SECONDS, _late("the archives"))
            ready += [one for one in looked if isinstance(one, _Ready)]
            problems += [one for one in looked if isinstance(one, WebProblem)]
        if not ready:
            passing = next((problem for problem in problems if may_pass(problem)), None)
            if passing is not None:
                return Plan(why_not=str(passing), ask_again=True)
            return Plan(why_not="No free source has a picture for these words that fits and may be used.")
        read_at = datetime.now(UTC)
        return Plan(options=tuple(_option(one.find.about, order, (one.preview,), read_at) for one in ready[:_OPTIONS]))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not isinstance(order, ShotOrder):
            return job_failed(key, f"{self.card.name} cannot do this kind of work.", "never")
        outward = order.camera.move == "pull_out"
        if order.camera.move is None:  # not every shot in a row moves the same way
            outward = int(file_tag(str(option.settings.get("item"))), 16) % 2 == 1
        wish = {"seconds": order.seconds, "aspect": order.aspect, "outward": outward}
        # The first choice for a key is the one that counts, so a repeat cannot end in another clip.
        save_first(_note(key, out_dir), json.dumps({"about": option.settings, **wish}).encode())
        return await self._finish(key, out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if not _note(job_id, out_dir).is_file():
            return job_failed(job_id, "This picture has not been fetched yet.", "now")
        return await self._finish(job_id, out_dir)

    async def cancel(self, job_id: str) -> Cancelled:
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        for web in self._webs.values():
            await web.aclose()
        if self._own_letters is not None:
            await self._own_letters.aclose()

    # --- Searching

    @property
    def _nasa(self) -> str:
        return self._base_url or _NASA_API

    @property
    def _wordpress(self) -> str:
        return self._base_url or _WORDPRESS_API

    @property
    def _openverse(self) -> str:
        return self._base_url or _OPENVERSE_API

    async def _search(
        self, order: ShotOrder, phrases: Sequence[str], usable: Callable[[_Find], bool]
    ) -> tuple[list[_Find], list[WebProblem]]:
        """The finds that can be used, and what went wrong. NASA and WordPress are asked at the same time, and Openverse
        only when they have too little for the first phrase, which is the best one."""
        first: list[Coroutine[Any, Any, list[_Find]]] = []
        if "nasa-media" in order.licences:
            first += [self._search_nasa(phrase, order) for phrase in phrases[:_PHRASES]]
        if "cc0" in order.licences:
            first += [self._search_wordpress(phrase) for phrase in phrases[:_PHRASES]]
        found: dict[str, _Find] = {}  # by page, since Openverse lists photographs of WordPress too
        problems: list[WebProblem] = []

        async def ask(asking: Sequence[Coroutine[Any, Any, list[_Find]]]) -> None:
            for answer in await in_time(asking, _SEARCH_SECONDS, _late("the archives")):
                if isinstance(answer, WebProblem):
                    problems.append(answer)
                    continue
                self._worked_at = time.monotonic()
                for find in filter(usable, answer):
                    found.setdefault(find.about.page_url, find)

        await ask(first)
        if not found and "cc0" in order.licences:
            # "Ordinary phone" is in no description, but what it ends with is what is meant. The eye sees which one fits.
            ends = dict.fromkeys(words[-1] for phrase in phrases[:_PHRASES] if len(words := significant(phrase)) > 1)
            await ask([self._search_wordpress(word) for word in list(ends)[:2]])
        best = Words([phrases[0]])
        close = [find for find in found.values() if _is_about(best, find.about.title, find.about.words)]
        if len(_varied(close)) < _ENOUGH:
            if any(licence in order.licences for licence, _, _ in _OPEN_LICENCES.values()):
                await ask([self._search_openverse(phrases[0], order)])
        return list(found.values()), problems

    async def _search_nasa(self, phrase: str, order: ShotOrder) -> list[_Find]:
        question = {"q": phrase, "media_type": "image", "page_size": str(_NASA_FINDS)}
        items = items_in((await self._webs[_NASA].read(self._nasa + "/search", params=question)).json())
        words = Words([phrase])
        found = []
        for item in items:
            own = nasas_own(item)
            if own is None or not _is_about(words, own.title, own.all_text):
                continue
            find = _of_nasa(own, item.get("links"))
            if find is not None and not says_it_is_drawn(own.title, order, text=own.text):
                found.append(find)
        return found

    async def _search_wordpress(self, phrase: str) -> list[_Find]:
        assert self._shelf is not None
        # All words have to be in a description, letter by letter, so small words and an "s" at the end are left out.
        asked = " ".join(re.sub(r"(?<=[^s])s$", "", word) for word in significant(phrase))
        if not asked:
            return []
        answer = self._shelf.remembered(f"wordpress {asked}")
        if answer is None:
            question = {"search": asked, "per_page": str(_OTHER_FINDS), "orderby": "relevance"}
            question["_embed"] = "author,wp:featuredmedia"
            answer = (await self._webs[_WORDPRESS].read(self._wordpress + _WORDPRESS_PHOTOS, params=question)).json()
            if not isinstance(answer, list):
                raise WebProblem(f"{_WORDPRESS} did not give a usable answer.", "status", status=200)
            self._shelf.remember(f"wordpress {asked}", answer)
        words = Words([phrase])
        finds = (self._of_wordpress(one, words) for one in answer if isinstance(one, dict))
        return [find for find in finds if find is not None]

    def _of_wordpress(self, said: dict[str, Any], words: Words) -> _Find | None:
        """What WordPress says of one photograph, or None when something that is needed is not stated."""
        embedded = _dict(said.get("_embedded"))
        maker, media = _first(embedded.get("author")), _first(embedded.get("wp:featuredmedia"))
        slug, page_url, author = str(said.get("slug")), str(said.get("link")), _plain(maker.get("name"))
        if not is_name(author) or not page_url.startswith("https://") or not re.fullmatch(r"[\w-]{1,100}", slug):
            return None
        title, text = (_plain(_dict(said.get(name)).get("rendered")) for name in ("title", "content"))
        labels = re.findall(r"photo_(?:tag|category)-([\w-]+)", " ".join(map(str, said.get("class_list") or ())))
        every = "\n".join([text or title, *labels])
        if not _is_about(words, title, every):
            return None
        details = _dict(media.get("media_details"))
        sizes = _dict(details.get("sizes"))
        whole = {**details, "source_url": media.get("source_url"), "mime_type": media.get("mime_type")}
        files = [file for one in (sizes.get("2048x2048"), whole) if (file := _file(one)) and self._may_fetch(file[3])]
        small = _file(sizes.get("medium_large"))
        fetchable = [file for file in files if file[2] <= MOST_BYTES]
        if not fetchable or small is None or _file(whole) is None:
            return None
        width, height, size, url = fetchable[0]
        about = About(
            item=f"wordpress-{slug}",
            source=_WORDPRESS,
            title=title,
            words=every[:_WORDS_KEPT],
            author=author,
            licence="cc0",
            licence_url=_WORDPRESS_LICENCE,
            credit="CC0",
            page_url=page_url,
            url=url,
        )
        return _Find(about, width, height, size, small[3], preview_tells=True)

    async def _search_openverse(self, phrase: str, order: ShotOrder) -> list[_Find]:
        assert self._shelf is not None
        question = f"openverse {phrase}"
        answer = self._shelf.remembered(question)
        if answer is None:
            asked = {
                "q": phrase,
                "license": ",".join(_OPEN_LICENCES),
                "extension": "jpg,jpeg,png",
                "size": "large,medium",  # the smaller ones would not be sharp
                "excluded_source": "rawpixel",  # its files are small copies, and it mostly names no author
                "mature": "false",
                "page_size": str(_OTHER_FINDS),
            }
            until = self._shelf.remembered(_RESTS)
            if isinstance(until, float) and until > time.time():
                raise busy(_OPENVERSE, until - time.time())
            try:
                answer = (await self._webs[_OPENVERSE].read(self._openverse + "/v1/images/", params=asked)).json()
            except WebProblem as problem:
                if problem.wait_seconds is not None:  # as long as most of a day, and for every process here
                    self._shelf.remember(_RESTS, time.time() + problem.wait_seconds)
                raise
            if not isinstance(answer, dict) or not isinstance(answer.get("results"), list):
                raise WebProblem("Openverse did not give a usable answer.", "status", status=200)
            self._shelf.remember(question, answer)
        words = Words([phrase])
        finds = (self._of_openverse(one, words) for one in answer["results"] if isinstance(one, dict))
        return [find for find in finds if find is not None]

    def _of_openverse(self, said: dict[str, Any], words: Words) -> _Find | None:
        """What Openverse says of one picture, or None when something that is needed is not stated."""

        def text(name: str) -> str:
            value = said.get(name)
            return " ".join(value.split()) if isinstance(value, str) else ""

        item, url, page_url, author = text("id"), text("url"), text("foreign_landing_url"), text("creator")
        width, height, size = (said.get(name) for name in ("width", "height", "filesize"))
        licence_url = text("license_url")
        if text("license") not in _OPEN_LICENCES or not is_name(author) or not page_url.startswith("https://"):
            return None
        licence, named, address = _OPEN_LICENCES[text("license")]
        if address not in licence_url or not re.fullmatch(r"[0-9a-f-]{36}", item):
            return None
        if not self._may_fetch(url) or not isinstance(width, int) or not isinstance(height, int):
            return None
        if said.get("mature") or said.get("unstable__sensitivity") or said.get("category") in _NOT_PHOTOGRAPHS:
            return None
        title = _FILE_NAME.sub("", _FILE_NAME.sub("", text("title"))).strip()
        tags = [str(tag.get("name", "")) for tag in said.get("tags") or [] if isinstance(tag, dict)]
        version = text("license_version")
        size = size if isinstance(size, int) else None
        small, copy = _commons_copy(url, _COMMONS_PREVIEW), _commons_copy(url, _COMMONS_LARGE)
        preview = small or f"{self._openverse}/v1/images/{item}/thumb/"
        if copy is not None and width > _COMMONS_LARGE and (size is None or size > MOST_BYTES):
            url, width, height, size = copy, _COMMONS_LARGE, round(height * _COMMONS_LARGE / width), None
        if (narrow := _NARROWER.search(url)) and int(narrow[1]) < width:
            width, height = int(narrow[1]), round(height * int(narrow[1]) / width)
        about = About(
            item=item,
            source=_OPENVERSE,
            title=title,
            words="\n".join([title, *tags])[:_WORDS_KEPT],
            author=author,
            licence=licence,
            licence_url=licence_url,
            credit=f"{named} {version}".strip() if licence == "cc-by" else named,
            page_url=page_url,
            url=url,
        )
        # It only finds what has all the words, some of them in a description that it does not pass on.
        return _Find(about, width, height, size, preview, len(words), small is not None)

    def _may_fetch(self, url: str) -> bool:
        if not _PICTURE.search(urlsplit(url).path):
            return False
        if self._base_url is not None and url.startswith(self._base_url + "/"):
            return True
        return urlsplit(url).scheme == "https" and urlsplit(url).hostname in _ORIGINALS

    async def _look_into(self, find: _Find, is_here: bool, out_dir: Path) -> _Ready | None:
        """Its preview, once it is known that it may be used and that its host gives it out."""
        nasa, originals = self._webs[_NASA], self._webs[_THEIR_HOST]

        async def may_be_had() -> bool:
            if is_here:
                return True
            if find.about.source == _NASA:
                data = f"{find.about.url.rpartition('/')[0]}/metadata.json"
                said = (await nasa.read(data)).json()
                return isinstance(said, dict) and says_nasas(said)
            if find.preview_tells:
                return True
            size = await originals.size(find.about.url)
            assert self._shelf is not None
            return size is None or size <= self._shelf.room()

        async def preview() -> Path | None:
            to = out_dir / f"preview-{file_tag(find.about.item)}.jpg"
            web = originals if find.preview_tells else self._webs[find.about.source]
            if not to.exists():
                await web.fetch(find.preview, to, limit=_PREVIEW_BYTES, seconds=_LOOK_SECONDS)
            return to if kind_of(to) in ("image/jpeg", "image/png") else None

        usable, picture = await asyncio.gather(may_be_had(), preview())
        return _Ready(find, picture) if usable and picture is not None else None

    async def _from_the_shelf(
        self, shelf: Shelf, order: ShotOrder, phrases: Sequence[str], full: str, out_dir: Path
    ) -> Plan:
        """Without room for more, a picture that is here already has to do."""
        frame, asked, chosen = frame_for(order.aspect), [Words([phrase]) for phrase in phrases], []
        for kept in shelf.kept().values():
            fits = _may_be_used(kept.about, order) and _is_sharp(kept.width, kept.height, frame)
            share = max(words.found_in(kept.about.words) / max(1, len(words)) for words in asked)
            if fits and share >= _MOST_OF_WORDS:
                chosen.append((share, kept))
        if not chosen:
            return Plan(why_not=f"{full} None of those that are here fits.")
        media, read_at = find_media(self._environment), datetime.now(UTC)
        best = [kept for _, kept in sorted(chosen, key=lambda one: -one[0])[:_OPTIONS]]
        small = [await _small(media, kept, out_dir) for kept in best]
        return Plan(
            options=tuple(
                _option(kept.about, order, (preview,), read_at, full) for kept, preview in zip(best, small, strict=True)
            )
        )

    # --- The clip

    async def _finish(self, key: str, out_dir: Path) -> Job:
        """The clip of a job, made now unless it is there already."""
        clip = out_dir / f"clip-{file_tag(key)}.mp4"
        if clip.is_file():
            return job_done(key, clip, "video/mp4")
        try:
            note = json.loads(_note(key, out_dir).read_bytes())
            about, frame = About(**note["about"]), frame_for(note["aspect"])
            media, letters = find_media(self._environment), await self._lettering()
            if self._shelf is None or letters is None:
                return job_failed(key, await self.check() or "It cannot be used now.", "later")
            picture = await self._shelf.bring(about, lambda to, room: self._fetch(about, to, room), _seen_by(media))
            seen = self._shelf.kept()[about.item]
            if not _is_sharp(seen.width, seen.height, frame):  # its source can have said otherwise
                return job_failed(key, _not_sharp(seen.width, seen.height), "never")
            credit = await self._credit(media, letters, about, frame, key, out_dir)
            await moving_picture(media, picture, credit, frame, note["seconds"], clip, outward=note["outward"])
        except WebProblem as problem:
            again, wait = when_again(problem), problem.wait_seconds
            return job_failed(key, str(problem), again).model_copy(update={"wait_seconds": wait})
        except (ShelfFull, FileRefused) as problem:
            return job_failed(key, str(problem), "never")
        except MediaMissing as problem:
            return job_failed(key, str(problem), "later")
        except (EditFailed, ToolBroken) as problem:
            return job_failed(key, str(problem), "never" if isinstance(problem, OfNoUse) else "later")
        return job_done(key, clip, "video/mp4")

    async def _fetch(self, about: About, to: Path, room: int) -> None:
        web = self._webs[_NASA if about.source == _NASA else _THEIR_HOST]
        for left in reversed(range(_FETCHES)):
            try:
                return await web.fetch(about.url, to, limit=room, seconds=_FETCH_SECONDS)
            except WebProblem as problem:
                if not left or problem.wait_seconds is None or problem.wait_seconds > _PATIENCE_SECONDS:
                    raise
                await asyncio.sleep(problem.wait_seconds)

    async def _credit(
        self, media: Media, letters: Tool, about: About, frame: Frame, key: str, out_dir: Path
    ) -> Path:
        """The credit as lettering. The author's name is shortened until it fits. The video's credits have all of it."""
        for most in _AUTHOR_LETTERS:
            author = shortened(about.author, most)
            said = f"Picture: {author}{'' if author == about.author else '…'}, {about.credit}"
            order = TitlesOrder(cards=(TitleCard(text=said, role="credit"),), width=frame.width, height=frame.height)
            plan = await letters.plan(order, out_dir)
            if plan.why_not is not None:
                raise ToolBroken(plan.why_not)
            job = await letters.start(order, plan.options[0], f"{key}-credit-{most}", out_dir)
            if job.state != "done" or len(job.files) != 1:
                raise ToolBroken(job.reason or "The credit of the picture was not lettered.")
            first, last = await drawn_rows(media, job.files[0].path, out_dir)
            if last - first <= credit_room(frame):
                break
        return job.files[0].path

    async def _lettering(self) -> Tool | None:
        """The installation's own lettering tool, which is one of the programs in its settings."""
        if self._letters is None and self._own_letters is None:
            listed = [entry.strip() for entry in self._environment.get("STUDIO_TOOLS", "").split(",")]
            programs = [Path(entry) for entry in listed if Path(entry).is_absolute()]
            for program in sorted(programs, key=lambda path: "titles" not in path.name):
                try:
                    tool = await ProgramTool.open(program, environment=self._environment)
                except ToolBroken:
                    continue
                if tool.card.ability == "titles" and tool.card.free:
                    self._own_letters = tool
                    break
                await tool.aclose()
        return self._letters or self._own_letters


# --- Deciding


def _folder(environment: Mapping[str, str]) -> Path | None:
    own, studio = environment.get("STUDIO_PICTURES_DIR", "").strip(), environment.get("STUDIO_FILES_DIR", "").strip()
    folder = Path(own) if own else Path(studio) / "pictures"
    return folder if folder.is_absolute() else None


def _beyond_pictures(order: ShotOrder) -> str | None:
    if order.characters or order.pictures:
        return "A found picture cannot show the characters of this video."
    if order.first_frame is not None or order.last_frame is not None:
        return "A found picture cannot start or end on a given one."
    if order.seconds > LONGEST_SECONDS:
        return f"A picture can stand for at most {LONGEST_SECONDS:g} seconds."
    if not {"nasa-media", *(licence for licence, _, _ in _OPEN_LICENCES.values())} & set(order.licences):
        return "No picture comes under a licence that this video allows."
    return None


def _is_about(words: Words, title: str, every: str) -> bool:
    """Whether the words are said of a picture as a whole. A long description names much that is only at its edge."""
    in_all, in_title = words.found_in(every), words.found_in(title)
    return in_all >= math.ceil(_MOST_OF_WORDS * len(words)) and in_title >= math.ceil(_IN_TITLE * len(words))


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first(value: object) -> dict[str, Any]:
    return _dict(value[0]) if isinstance(value, list) and value else {}


def _plain(value: object) -> str:
    """A text without the marks of a web page."""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", value)).split()) if isinstance(value, str) else ""


def _file(said: object) -> tuple[int, int, int, str] | None:
    """Width, height, bytes and address of one file that WordPress lists, or None when it is no picture."""
    said = _dict(said)
    width, height, size, url = (said.get(name) for name in ("width", "height", "filesize", "source_url"))
    if not isinstance(width, int) or not isinstance(height, int) or not isinstance(size, int):
        return None
    if not isinstance(url, str) or said.get("mime_type") not in ("image/jpeg", "image/png"):
        return None
    return width, height, size, url


def _of_nasa(own: Candidate, links: object) -> _Find | None:
    """The largest file of a picture that is not too large to be fetched, and a small one to judge it by."""
    files: list[tuple[int, int, int, str]] = []
    for link in links if isinstance(links, list) else []:
        said = link if isinstance(link, dict) else {}
        width, height, size = (said.get(name) for name in ("width", "height", "size"))
        if not isinstance(width, int) or not isinstance(height, int) or not isinstance(size, int):
            continue
        if _PICTURE.search(url := encrypted(said.get("href"))):
            files.append((width, height, size, url))
    small = [file for file in files if file[2] <= _PREVIEW_BYTES and max(file[:2]) <= 1280]
    fetchable = [file for file in files if file[2] <= MOST_BYTES]
    if not small or not fetchable:
        return None
    width, height, size, url = max(fetchable, key=lambda file: file[0] * file[1])
    about = About(
        item=own.item,
        source=_NASA,
        title=own.title,
        words=own.all_text[:_WORDS_KEPT],
        author=own.author,
        licence=own.licence,
        licence_url=own.licence_url,
        credit="NASA media guidelines",
        page_url=own.page_url,
        url=url,
    )
    preview = max(small, key=lambda file: file[0] if "~small" in file[3] or "~thumb" in file[3] else 0)[3]
    return _Find(about, width, height, size, preview)


def _commons_copy(url: str, width: int) -> str | None:
    """Wikimedia's own copy of a picture in another width. Its originals can be far too large."""
    folder, commons, name = url.partition("/wikipedia/commons/")
    if not commons or not re.fullmatch(r"\w/\w\w/[^/]+", name):
        return None
    return f"{folder}{commons}thumb/{name}/{width}px-{name.rpartition('/')[2]}"


def _may_be_used(about: About, order: ShotOrder) -> bool:
    asked = _DRAWN_TITLE.search(f"{order.wanted} {order.style}") is not None
    return (
        about.licence in order.licences
        and about.item not in order.already_refused
        and not names_harm(about.words)
        and not says_it_is_drawn(about.title, order)
        and (asked or _DRAWN_TITLE.search(about.title) is None)
    )


def _is_sharp(width: int, height: int, frame: Frame) -> bool:
    return 0 < width * height <= MOST_PIXELS and enlarged(width, height, frame) <= MOST_ENLARGED


def _place(find: _Find, frame: Frame, wish: Words) -> tuple[float, ...]:
    """Where a find comes among the others; lower is better. Else they stay as their source gave them."""
    # A long title names much that is only somewhere in the picture.
    in_title, in_all = wish.found_in(find.about.title), max(find.said_words, wish.found_in(find.about.words))
    rest = max(0, len(set(significant(find.about.title))) - in_title)
    lies = (find.width > find.height) != (frame.width > frame.height)
    # Wikimedia lets programs without contact details have only a few files, so of two alike its own comes last.
    is_commons = "/wikipedia/commons/" in find.about.url
    return -(2 * in_title + in_all) + min(3.0, rest / 4), lies, is_commons


def _varied(finds: Iterable[_Find]) -> list[_Find]:
    seen: Counter[str] = Counter()
    kept = []
    for find in finds:
        seen[find.about.title] += 1
        if seen[find.about.title] <= _OF_ONE_TITLE:
            kept.append(find)
    return kept


def _option(
    about: About, order: ShotOrder, previews: tuple[Path, ...], read_at: datetime, *differs: str
) -> Option:
    if order.camera not in (Camera(), Camera(move="push_in"), Camera(move="pull_out")):
        differs += ("A picture is only pushed in on slowly, so the camera wish may not be met.",)
    source = Source(
        item=about.item,
        page_url=about.page_url,
        title=about.title[:400],
        author=about.author[:400],
        licence=about.licence,
        licence_url=about.licence_url,
        read_at=read_at,
    )
    settings = {name: getattr(about, name) for name in About.__dataclass_fields__}
    return Option(
        settings=settings, price_micros=0, differs=differs, source=source, previews=previews, seconds=order.seconds
    )


def _note(key: str, out_dir: Path) -> Path:
    return out_dir / f"fetch-{file_tag(key)}.json"


def _seen_by(media: Media) -> Look:
    async def look(picture: Path) -> tuple[int, int] | str:
        """The size it really has, since a source can be wrong about that."""
        try:
            width, height = await picture_size(media, picture)
        except FileRefused as refused:
            return str(refused)
        if width * height > MOST_PIXELS:
            return f"The picture has {width} by {height} pixels, which is too much to open."
        if min(width, height) < _FEWEST:
            return _not_sharp(width, height)
        return width, height

    return look


async def _small(media: Media, kept: Kept, out_dir: Path) -> Path:
    """A preview of a picture that is here."""
    out = out_dir / f"preview-{file_tag(kept.about.item)}.jpg"
    if not out.exists():
        look = ["-vf", f"scale={_PREVIEW_WIDTH}:-2:flags=area", "-frames:v", "1", "-f", "image2", "-update", "1"]
        await media.run([*opened(kept.path), *look, out], hard_seconds=60)
    return out


def _not_sharp(width: int, height: int) -> str:
    return f"The picture is only {width} by {height} pixels, which would not be sharp."


def _late(service: str) -> WebProblem:
    return WebProblem(f"The answer from {service} did not arrive.", "lost")
