"""The owner's own page: a folder on this machine, with one page for each video, each text and each set of
slides.

`videos/<slug>/` holds all of one page. It is made under `unfinished/` and appears by one rename, so half a page is
never seen, and it leaves the same way. `keys.sqlite3` holds which page each key stands for, so that one key never
makes two pages. `api/routes/watch.py` shows what is here.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import hmac
import os
import re
import shutil
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from secrets import token_hex
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, ValidationError

from salience.config import OWN_PAGE_ADDRESS
from salience.posting.contracts import (
    Anything,
    Limit,
    Notes,
    Numbers,
    PlaceBroken,
    PlaceCard,
    Post,
    Shown,
    ShownWords,
    Slides,
    Standing,
    Usable,
    WhoCanSee,
    Words,
)
from salience.posting.places.files import captions_problem, picture_problem, slides_problem, unreadable
from salience.studio.contracts import Aspect

AI_LABEL = "Made with AI"
CREDITS = "Credits"
SHORTEST_PLAY_SECONDS = 3.0

HERE = "Your own page on this computer"
ELSEWHERE = "Your own page at "
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
_NUMBER_HALF = 32  # letters of a one-time number that are chance; as many again show that this page gave it out
_LEFTOVER_SECONDS = 86_400
_DATABASE_WAIT_SECONDS = 10.0
_RULES = "docs/dev/posting-places.md"
_NO_FOLDER = "No folder has been chosen for your own page."


class _AnyPage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    title: str
    text: str
    language: str
    made_with_ai: bool
    who_can_see: WhoCanSee
    posted_at: datetime
    address: str = ""  # the public address that it was allowed for; empty when it was for this computer
    number_secret: str  # proves that a one-time number was given out by this page


class TextPage(_AnyPage):
    """Words without a video, as they are shown. Kept as `text.json`. The title is only how they begin."""


class SlidePage(_AnyPage):
    """Pictures with words beside them, as they are shown. Kept as `slides.json` beside `slide-1.jpg` and the others."""

    slides: tuple[str, ...]  # what each picture says, in their order


class Page(_AnyPage):
    """One video as it is shown. Kept as `post.json` beside its files."""

    credits: str
    seconds: float
    size: int  # of the video, in bytes
    aspect: Aspect
    captions: bool
    captions_in_picture: bool | None = None  # None: from before this was told
    picture: bool


AnyPage = Page | TextPage | SlidePage


def slide_file(number: int) -> str:
    return f"slide-{number}.jpg"


def is_on_this_computer(address: str) -> bool:
    """An address of any other name means that the owner has put the page where others can reach it."""
    try:
        return urlsplit(address).hostname in ("127.0.0.1", "localhost", "::1")
    except ValueError:
        return False


def is_shown_at(page: AnyPage, address: str) -> bool:
    """Whether a page may be shown to others at this address of the site. A yes for this computer, or for another public
    address, is none for this one."""
    return is_on_this_computer(address) or page.address == address


class Plays(NamedTuple):
    views: int
    seconds: float  # watched in all of them together


class Pages:
    """The pages in a folder, and who watched how much. Safe to use from several processes at once."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.videos = folder / "videos"

    def find(self, slug: str) -> AnyPage | None:
        """The page, or None when it is not there. Without its video, its pictures or its text there is no page."""
        if _SLUG.fullmatch(slug) is None:
            return None
        try:
            if self.file(slug, "slides.json").is_file():
                page = SlidePage.model_validate_json(self.file(slug, "slides.json").read_bytes())
                files = [self.file(slug, slide_file(number)) for number in range(1, len(page.slides) + 1)]
                return page if all(file.is_file() for file in files) else None
            if not self.file(slug, "video.mp4").is_file():
                return TextPage.model_validate_json(self.file(slug, "text.json").read_bytes())
            return Page.model_validate_json((self.videos / slug / "post.json").read_bytes())
        except (OSError, ValidationError):
            return None

    def every(self) -> list[tuple[str, AnyPage]]:
        """All pages that can be read, the newest first."""
        try:
            slugs = [entry.name for entry in self.videos.iterdir()]
        except OSError:
            return []
        found = [(slug, page) for slug in slugs if (page := self.find(slug)) is not None]
        return sorted(found, key=lambda each: (each[1].posted_at, each[0]), reverse=True)

    def file(self, slug: str, name: str) -> Path:
        return self.videos / slug / name

    @staticmethod
    def new_number(slug: str, page: AnyPage) -> str:
        """A one-time number for one view of a page. Nothing is written down until it is played."""
        chance = token_hex(_NUMBER_HALF // 2)
        return chance + _proof(slug, page, chance)

    def count_play(self, slug: str, page: AnyPage, number: str, seconds: float) -> bool:
        """Count a view once, however often it is told. False when this page never gave out the number."""
        chance, proof = number[:_NUMBER_HALF], number[_NUMBER_HALF:]
        if not hmac.compare_digest(proof.encode(), _proof(slug, page, chance).encode()):
            return False
        if seconds < SHORTEST_PLAY_SECONDS:
            return True
        with closing(_open(self.file(slug, "plays.sqlite3"))) as database, database:
            # The page tells again when the same view goes on, so the longest time is the one that is kept.
            database.execute(
                "INSERT INTO plays VALUES (?, ?) "
                "ON CONFLICT (number) DO UPDATE SET seconds = max(seconds, excluded.seconds)",
                (chance, min(seconds, page.seconds) if isinstance(page, Page) else seconds),
            )
        return True

    def plays(self, slug: str) -> Plays:
        with closing(_open(self.file(slug, "plays.sqlite3"))) as database:
            views, seconds = database.execute("SELECT count(*), coalesce(sum(seconds), 0.0) FROM plays").fetchone()
        return Plays(views, seconds)


class OwnPage:
    """Needs `OWN_PAGE_DIR`. `OWN_PAGE_ADDRESS` is where the API answers, when that is not its usual address."""

    def __init__(
        self, settings: Mapping[str, str], *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        folder = settings.get("OWN_PAGE_DIR", "").strip()
        self._pages = Pages(Path(folder).expanduser()) if folder else None
        self._address = (settings.get("OWN_PAGE_ADDRESS", "").strip() or OWN_PAGE_ADDRESS).rstrip("/") + "/watch"
        self._clock = clock

    @property
    def card(self) -> PlaceCard:
        return PlaceCard(
            place_id="own-page",
            version="1",
            name="Your own page",
            same_key_seconds=365 * 86_400,  # the key is kept beside the pages for as long as they are there
            can_take_down=True,
            gives_numbers=True,
            judged_by="views",
            has_ai_label=True,
            takes_picture=True,
            takes_text=True,
            takes_slides=True,
            # More than any words or slides here can have: the page itself has no limit.
            limits=(
                Limit(name="post_characters", value=300_000, source_url=_RULES, checked_on=date(2026, 12, 25)),
                Limit(name="slides", value=20, source_url=_RULES, checked_on=date(2026, 12, 26)),
                Limit(name="slides_characters", value=300_000, source_url=_RULES, checked_on=date(2026, 12, 26)),
            ),
            price_micros=0,
            outside=not is_on_this_computer(self._address),
        )

    def is_also(self, account: str) -> bool:
        """It is the same folder at every address, so what is in it can always be looked at and taken down."""
        return account == HERE or account.startswith(ELSEWHERE)

    async def check(self) -> Usable:
        problem = await asyncio.to_thread(self._folder_problem)
        if problem is not None:
            return Usable(problem=problem, cause="needs_setup")
        if is_on_this_computer(self._address):
            # The same page at whatever port, so what was allowed for it still is, and it can still be taken down.
            return Usable(account=HERE)
        return Usable(account=f"{ELSEWHERE}{self._address}")

    def shown(self, post: Post) -> Shown:
        text = below_the_title(post)
        return Shown(title=post.title, text=text, title_length=len(post.title), text_length=len(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        return (*captions_problem(post), *picture_problem(post))

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        return await self._send(post, key, notes)

    async def _send(self, post: Anything, key: str, notes: Notes) -> Standing:
        made = await asyncio.to_thread(self._prepare, post, key)
        if isinstance(made, Standing):
            return made
        try:
            await notes.may_post()
            return await asyncio.to_thread(self._show, post, key, made)
        finally:
            await asyncio.to_thread(shutil.rmtree, made, ignore_errors=True)

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return await asyncio.to_thread(self._look, post, key, handle, since)

    # What is shown of words, of slides and of a video differs, and not how a page is made, found, counted and taken down.

    def shown_words(self, words: Words) -> ShownWords:
        text = below_the_title(words)
        return ShownWords(parts=(text,), lengths=(len(text),))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        return ()

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        return await self._send(words, key, notes)

    async def look_words(self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return await asyncio.to_thread(self._look, words, key, handle, since)

    def shown_slides(self, slides: Slides) -> ShownWords:
        text = below_the_title(slides)
        return ShownWords(parts=(text,), lengths=(len(text),))

    async def slides_problems(self, slides: Slides) -> tuple[str, ...]:
        return slides_problem(slides)

    async def send_slides(self, slides: Slides, key: str, notes: Notes) -> Standing:
        return await self._send(slides, key, notes)

    async def look_slides(self, slides: Slides, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return await asyncio.to_thread(self._look, slides, key, handle, since)

    def handle_at(self, address: str) -> str | None:
        start, slug = address.partition("/watch/")[::2]
        slug = re.split("[?#]", slug, maxsplit=1)[0].removesuffix("/")
        # Two names for this machine, and a browser may show either.
        mine = self._address.removesuffix("/watch")
        same = start.replace("//localhost", "//127.0.0.1", 1) == mine.replace("//localhost", "//127.0.0.1", 1)
        return slug if same and _SLUG.fullmatch(slug) else None

    async def remove(self, handle: str) -> Standing:
        return await asyncio.to_thread(self._remove, handle)

    async def numbers(self, handle: str) -> Numbers:
        return await asyncio.to_thread(self._numbers, handle)

    async def there_since(self, handle: str) -> datetime | None:
        """When the page was put there."""
        page = await asyncio.to_thread(self._usable_pages().find, handle)
        return None if page is None else page.posted_at

    async def aclose(self) -> None:
        pass

    def _folder_problem(self) -> str | None:
        if self._pages is None:
            return _NO_FOLDER
        folder = self._pages.folder
        if not folder.is_absolute():
            return "The folder for your own page has to be given as a full path."
        # A folder that is not there yet is made by the first post, so its nearest parent has to allow that.
        nearest = next(path for path in (folder, *folder.parents) if path.exists())
        if not nearest.is_dir() or not os.access(nearest, os.W_OK | os.X_OK):
            return "The folder for your own page cannot be written to."
        return None

    def _usable_pages(self) -> Pages:
        problem = self._folder_problem()
        if problem is not None or self._pages is None:
            raise PlaceBroken(problem or _NO_FOLDER)
        return self._pages

    def _prepare(self, post: Anything, key: str) -> Standing | Path:
        """Make the whole page where nobody sees it yet, and give its folder; or what is there already."""
        pages = self._usable_pages()
        there = self._page_of_key(pages, key)
        if there is not None:
            return there
        making: Path | None = None
        try:
            unfinished = pages.folder / "unfinished"
            for folder in (pages.folder, pages.videos, unfinished):
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            _clear_leftovers(unfinished)
            making = unfinished / token_hex(16)
            refusal = self._make(post, making)
        except BaseException as error:
            if making is not None:
                shutil.rmtree(making, ignore_errors=True)
            if isinstance(error, (OSError, sqlite3.Error)):
                raise PlaceBroken(_not_written(error)) from None
            raise
        if refusal is None:
            return making
        shutil.rmtree(making, ignore_errors=True)
        return refusal

    def _show(self, post: Anything, key: str, making: Path) -> Standing:
        """Put a page that is made where it is seen."""
        pages = self._usable_pages()
        try:
            slug = _claim(pages.folder / "keys.sqlite3", key, _new_slug(post))
            try:
                os.rename(making, pages.videos / slug)
                _sync(pages.videos)
            except OSError as error:
                # Another worker with the same key was first, and its page is the same.
                if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                    raise
        except (OSError, sqlite3.Error) as error:
            raise PlaceBroken(_not_written(error)) from None
        return self._standing(pages, slug)

    def _make(self, post: Anything, making: Path) -> Standing | None:
        """Make all of a page in a folder nobody sees yet, or say why this post is refused."""
        making.mkdir(mode=0o700)
        if isinstance(post, Words):
            _write_down(making, "text.json", TextPage(text=post.text, **self._of_any(post)))
            return None
        if isinstance(post, Slides):
            return self._lay_out(post, making)
        parts = {
            "video.mp4": ("video", post.video),
            "captions.vtt": ("captions", post.captions),
            "picture.jpg": ("picture", post.picture),
        }
        for name, (kind, source) in parts.items():
            if source is None:
                continue
            _copied(source, making / name, kind)
        with (making / "video.mp4").open("rb") as video:
            if hashlib.file_digest(video, "sha256").hexdigest() != post.video_sha256:
                return Standing(
                    state="refused", reason="The video file is not the one that was approved.", again="never"
                )
        page = Page(
            text=post.text,
            credits=post.credits,
            seconds=post.seconds,
            size=(making / "video.mp4").stat().st_size,
            aspect=post.aspect,
            captions=post.captions is not None,
            captions_in_picture=post.captions_in_picture,
            picture=post.picture is not None,
            **self._of_any(post),
        )
        _write_down(making, "post.json", page)
        return None

    def _lay_out(self, slides: Slides, making: Path) -> Standing | None:
        for number, slide in enumerate(slides.slides, 1):
            to = making / slide_file(number)
            _copied(slide.file, to, "picture")
            with to.open("rb") as picture:
                if hashlib.file_digest(picture, "sha256").hexdigest() != slide.sha256:
                    reason = f"The picture of slide {number} is not the one that was approved."
                    return Standing(state="refused", reason=reason, again="never")
        says = tuple(slide.says for slide in slides.slides)
        _write_down(making, "slides.json", SlidePage(text=slides.text, slides=says, **self._of_any(slides)))
        return None

    def _of_any(self, post: Anything) -> dict[str, Any]:
        return {
            "title": post.title,
            "language": post.language,
            "made_with_ai": post.made_with_ai,
            "who_can_see": post.who_can_see,
            "posted_at": self._clock(),
            "address": "" if is_on_this_computer(self._address) else self._address.removesuffix("/watch"),
            "number_secret": token_hex(32),
        }

    def _look(self, post: Anything, key: str, handle: str | None, since: datetime) -> Standing:
        pages = self._usable_pages()
        if handle is not None:
            return self._standing(pages, handle)
        there = self._page_of_key(pages, key)
        if there is not None:
            return there
        alike = [slug for slug, page in pages.every() if page.title == post.title and page.posted_at >= since]
        if alike:
            return Standing(state="unknown", could_be=tuple(f"{self._address}/{slug}" for slug in alike[:5]))
        return Standing(state="not_there")

    def _page_of_key(self, pages: Pages, key: str) -> Standing | None:
        try:
            slug = _claimed(pages.folder / "keys.sqlite3", key)
        except sqlite3.Error:
            raise PlaceBroken("Your own page could not be read just now.") from None
        if slug is None:
            return None
        standing = self._standing(pages, slug)
        return standing if standing.state == "live" else None

    def _standing(self, pages: Pages, slug: str) -> Standing:
        page = pages.find(slug)
        if page is None:
            return Standing(state="not_there")
        shown = is_shown_at(page, self._address.removesuffix("/watch"))
        return Standing(
            state="live",
            handle=slug,
            address=f"{self._address}/{slug}" if shown else None,
            who_can_see=page.who_can_see,
        )

    def _remove(self, slug: str) -> Standing:
        pages = self._usable_pages()
        if _SLUG.fullmatch(slug) is None:
            return Standing(state="not_there")
        unfinished = pages.folder / "unfinished"
        leaving = unfinished / token_hex(16)
        try:
            unfinished.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.rename(pages.videos / slug, leaving)
            _sync(pages.videos)
        except FileNotFoundError:
            pass
        except OSError:
            raise PlaceBroken("The page could not be taken down, so it is still there.") from None
        shutil.rmtree(leaving, ignore_errors=True)
        standing = self._standing(pages, slug)
        return standing if standing.state == "live" else Standing(state="removed")

    def _numbers(self, slug: str) -> Numbers:
        pages = self._usable_pages()
        now = self._clock()
        page = pages.find(slug)
        if page is None:
            return Numbers(read_at=now)
        try:
            plays = pages.plays(slug)
        except sqlite3.Error:
            raise PlaceBroken("The plays of this page could not be read just now.") from None
        share = None
        if plays.views and isinstance(page, Page):  # of a text nobody can say how much was read
            share = min(1.0, plays.seconds / (plays.views * page.seconds))
        return Numbers(read_at=now, counted_until=now, views=plays.views, watched_share=share)


def _copied(source: Path, to: Path, kind: str) -> None:
    try:
        source.open("rb").close()
    except OSError:
        raise unreadable(kind) from None
    shutil.copyfile(source, to)
    _sync(to)


def _write_down(making: Path, name: str, page: AnyPage) -> None:
    """What the page says and where its views are counted, on the disk before anybody sees it."""
    (making / name).write_text(page.model_dump_json(), encoding="utf-8")
    _sync(making / name)
    with closing(sqlite3.connect(making / "plays.sqlite3")) as database, database:
        database.execute("CREATE TABLE plays (number TEXT PRIMARY KEY, seconds REAL NOT NULL) WITHOUT ROWID")
    _sync(making)


def below_the_title(post: Anything | AnyPage) -> str:
    """Everything a page says below its title."""
    credits = f"{CREDITS}\n{post.credits}" if isinstance(post, (Post, Page)) and post.credits else ""
    return "\n\n".join(part for part in (post.text, AI_LABEL if post.made_with_ai else "", credits) if part)


def _new_slug(post: Anything) -> str:
    if post.who_can_see != "everyone":
        return token_hex(16)  # the address is all that keeps others out, so it cannot be guessed or read as a title
    plain = unicodedata.normalize("NFKD", post.title).encode("ascii", "ignore").decode().lower()
    words = "-".join(re.findall(r"[a-z0-9]+", plain))[:60].strip("-")
    return f"{words}-{token_hex(4)}".lstrip("-")


def _proof(slug: str, page: AnyPage, chance: str) -> str:
    return hmac.new(page.number_secret.encode(), f"{slug}/{chance}".encode(), "sha256").hexdigest()[:_NUMBER_HALF]


def _open(path: Path) -> sqlite3.Connection:
    """Open a database that is there; a missing one is an error, so that a page that left does not come back."""
    return sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, timeout=_DATABASE_WAIT_SECONDS)


def _key_name(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _claimed(path: Path, key: str) -> str | None:
    if not path.exists():
        return None
    with closing(_open(path)) as database:
        if database.execute("SELECT 1 FROM sqlite_master WHERE name = 'keys'").fetchone() is None:
            return None  # another worker is just beginning to keep keys
        row = database.execute("SELECT slug FROM keys WHERE key = ?", (_key_name(key),)).fetchone()
    return None if row is None else str(row[0])


def _claim(path: Path, key: str, slug: str) -> str:
    """The page this key stands for: `slug`, unless another worker was first."""
    with closing(sqlite3.connect(path, timeout=_DATABASE_WAIT_SECONDS)) as database, database:
        database.execute("CREATE TABLE IF NOT EXISTS keys (key TEXT PRIMARY KEY, slug TEXT NOT NULL) WITHOUT ROWID")
        database.execute("INSERT OR IGNORE INTO keys VALUES (?, ?)", (_key_name(key), slug))
        row = database.execute("SELECT slug FROM keys WHERE key = ?", (_key_name(key),)).fetchone()
    return str(row[0])


def _clear_leftovers(unfinished: Path) -> None:
    """Remove what a crash left behind, but nothing that another worker may still be making."""
    for left in unfinished.iterdir():
        try:
            if left.stat().st_mtime < time.time() - _LEFTOVER_SECONDS:
                shutil.rmtree(left, ignore_errors=True)
        except FileNotFoundError:
            continue


def _sync(path: Path) -> None:
    """Make sure that a file or a folder's list of names is on the disk before the next step relies on it."""
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _not_written(error: Exception) -> str:
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT):
        return "There is not enough room left on the disk for your own page."
    return "The page could not be written to its folder."
