"""What tools for recorded footage and music share: which finds may be used, which come first, and fetching one.

A source's own file only has to search and to say what it found, as `Candidate`s.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from salience.studio.contracts import (
    Camera,
    Cancelled,
    Job,
    Licence,
    MadeFile,
    MusicOrder,
    Option,
    Order,
    Plan,
    ShotOrder,
    Source,
    ToolCard,
)
from salience.studio.tools.http import Manners, Web, WebProblem, file_tag, kind_of, save_first

LONGEST_SECONDS = 900.0
MOST_BYTES = 150_000_000
FEWEST_LINES = 480
SHARP_LINES = 720

_OPTIONS = 8
_PREVIEWS_AT_ONCE = 4  # unless the source allows fewer
_PREVIEW_BYTES = 2_000_000
_PREVIEW_SECONDS = 45.0  # some sources cut the picture out of the film only when it is asked for
_ASKING_SECONDS = 75.0  # longer than a source that counts by the minute may make a question wait
_CHECK_SECONDS = 75.0
_STILL_WORKS_SECONDS = 300.0
_ENOUGH = 16  # finds that may be used; no further words are searched for once there are so many
_SUFFIXES = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/ogg": ".ogv",
    "video/mpeg": ".mpg",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".oga",
    "audio/wav": ".wav",
    "audio/flac": ".flac",
}

# --- Licences and words

_LICENCES: tuple[tuple[str, Licence], ...] = (
    (r"public domain|public domain mark( 1\.0)?|cc pdm( 1\.0)?|pd", "public-domain"),
    (r"cc0|cc0 1\.0|cc[- ]zero", "cc0"),
    (r"cc by( \d\.\d)?( [a-z]{2,3})?", "cc-by"),
    (r"cc by-sa( \d\.\d)?( [a-z]{2,3})?", "cc-by-sa"),
)

# A find that names any of these in its title, description or categories is left out. English only.
_HARM = re.compile(
    r"\b(?:"
    # death and injury
    r"deaths?|dead|died|dies (?:in|of|from|after)|fatal(?:ly|ity|ities)?|kill(?:s|ed|ers?|ings?)?|suicid\w+|corpses?"
    r"|autops\w+|funerals?|injur(?:y|ies|ed|es|ing)|wounded|mangled|maimed|accidents?|victims?"
    # crime and violence
    r"|murder\w*|homicides?|crimes?|criminals?|robber\w*|burglar\w*|arrest(?:s|ed|ing)?|suspects?|body ?cam(?:era)?s?"
    r"|(?:police|mass|school) shooting|shootings|shoot-?outs?|shooting (?:in|at|death|spree)|assault(?:s|ed)?"
    r"|stabb(?:ed|ings?)|rap(?:es?|ed|ists?)|terroris\w+|hostages?|kidnap\w*|tortur\w+|abus(?:e|ed|ive)|trafficking"
    r"|prison(?:s|ers?)?|inmates?|jail\w*|riots?"
    # war casualties
    r"|casualt(?:y|ies)|massacres?|genocide|holocaust|lynch(?:ed|ings?)|air ?strikes?"
    # courts
    r"|courtrooms?|courts? of appeals?|(?:supreme|district|circuit|criminal|federal|high) court"
    r"|court (?:case|hearing|trial)s?|lawsuits?|plaintiffs?|defendants?|on trial|(?-i:v\. (?!Chr)[A-Z]\w+)"
    # nudity
    r"|nud(?:e|es|ity|ists?)|naked|topless|porn\w*|erotic\w*|sex(?:ual|ually)?|genital\w*|penis|vagina\w*"
    r"|masturbat\w+|striptease"
    r")\b",
    re.IGNORECASE,
)

_SMALL_WORDS = frozenset(
    "a an and are as at be by for from how in into is it its of on or over that the their them they this to up with "
    "while who shown shows showing seen video footage clip shot".split()
)
_ENDINGS = ("ings", "ing", "ers", "ics", "ic", "er", "ed", "es", "e", "s")


def licence_of(said: str) -> Licence | None:
    """The licence a source names in its short form, or None when it is not one we know to be free to use."""
    name = " ".join(said.lower().split())
    return next((licence for pattern, licence in _LICENCES if re.fullmatch(pattern, name)), None)


def names_harm(text: str) -> bool:
    return _HARM.search(text) is not None


def significant(text: str) -> list[str]:
    """The words that carry meaning, in order and in lower case."""
    return [word for word in re.findall(r"[^\W_]+", text.lower()) if len(word) > 1 and word not in _SMALL_WORDS]


def _searchable(phrase: str) -> str:
    """A phrase without the signs that a search would take for a command."""
    return " ".join(filter(None, (word.strip("-_") for word in re.sub(r"[^\w-]", " ", phrase.lower()).split())))


def _root(word: str) -> str:
    """A word without its ending, so that "robots" and "robotic" count as "robot"."""
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3 and not (ending == "s" and word.endswith("ss")):
            return word[: -len(ending)]
    return word


class Words:
    """The words that were asked for."""

    def __init__(self, phrases: Iterable[str]) -> None:
        self._roots = {_root(word) for phrase in phrases for word in significant(phrase)}

    def found_in(self, text: str) -> int:
        """How many of them are in a text, each counted once."""
        return len(self._roots & {_root(word) for word in significant(text)})


# --- What a source found


@dataclass(frozen=True)
class Rendition:
    """One file of a find. `lines` is its shorter side, since a portrait clip is only as sharp as it is wide."""

    url: str
    lines: int = 0
    size: int | None = None


@dataclass(frozen=True)
class Candidate:
    item: str
    page_url: str
    title: str
    author: str
    licence: Licence
    licence_url: str | None
    text: str  # description and categories, to find words in
    warnings: tuple[str, ...] = ()
    seconds: float = 0.0
    renditions: tuple[Rendition, ...] = ()  # best first
    stills: tuple[str, ...] = ()  # addresses of up to three pictures, in the order of time


def best_first(renditions: Iterable[Rendition]) -> tuple[Rendition, ...]:
    """The smallest that is sharp enough, then larger ones, then the best of the less sharp ones."""
    usable = [r for r in renditions if r.lines >= FEWEST_LINES and (r.size is None or r.size <= MOST_BYTES)]
    sharp = sorted((r for r in usable if r.lines >= SHARP_LINES), key=lambda r: (r.lines, r.size or 0))
    return (*sharp, *sorted((r for r in usable if r.lines < SHARP_LINES), key=lambda r: -r.lines))


class RecordedTool(ABC):
    """A free source of footage or music. One call to `start` fetches the file, so its jobs are finished at once."""

    _details_at_most = 1000  # how many finds are worth a further question each

    def __init__(
        self,
        card: ToolCard,
        service: str,
        *,
        base_url: str | None,
        identity: str,
        manners: Mapping[str, Manners] | None = None,
    ) -> None:
        self._card = card
        self._service = service
        self._web = Web(service, card.hosts, test_url=base_url, identity=identity, manners=manners)
        self._worked_at: float | None = None

    # What a source adds

    @abstractmethod
    async def _ask_anything(self) -> None:
        """Ask something small, to learn whether the source answers."""

    @abstractmethod
    async def _search(self, words: str) -> list[Candidate]: ...

    async def _complete(self, found: Candidate) -> Candidate | None:
        """Add what the search did not say, or None when the find may not be used after all."""
        return found

    def _terms_not_allowed(self, licences: Sequence[Licence]) -> str | None:
        return None

    # What the studio calls

    @property
    def card(self) -> ToolCard:
        return self._card

    async def check(self) -> str | None:
        if self._worked_at is not None and time.monotonic() - self._worked_at < _STILL_WORKS_SECONDS:
            return None  # a question less for a source that counts them
        try:
            async with asyncio.timeout(_CHECK_SECONDS):
                await self._ask_anything()
        except WebProblem as problem:
            return str(problem)
        except TimeoutError:
            return str(self._too_slow())
        self._worked_at = time.monotonic()
        return None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, ShotOrder | MusicOrder) or order.ability != self._card.ability:
            return Plan(why_not=f"{self._card.name} cannot do this kind of work.")
        why_not = _beyond_recorded(order) or self._terms_not_allowed(order.licences)
        if why_not is not None:
            return Plan(why_not=why_not)
        wish = order.wanted if isinstance(order, ShotOrder) else order.mood
        phrases = [_searchable(phrase) for phrase in order.search] or [" ".join(significant(wish)[:3])]
        words = Words([*order.search, wish])
        found: dict[str, Candidate] = {}
        problem: WebProblem | None = None
        try:
            async with asyncio.timeout(_ASKING_SECONDS):
                for phrase in filter(None, dict.fromkeys(phrases)):
                    for candidate in await self._search(phrase):
                        if _may_be_used(candidate, order, words):
                            found.setdefault(candidate.item, candidate)
                    if len(found) >= _ENOUGH:
                        break
            self._worked_at = time.monotonic()
        except WebProblem as raised:
            problem, self._worked_at = raised, None
        except TimeoutError:
            problem, self._worked_at = self._too_slow(), None
        likely = sorted(found.values(), key=lambda c: _place(c, words))[: self._details_at_most]
        complete = await self._in_time([self._complete(candidate) for candidate in likely], _ASKING_SECONDS)
        fitting = [c for c in complete if isinstance(c, Candidate) and _fits(c, order)]
        if not fitting:
            passing = (c for c in complete if isinstance(c, WebProblem) and _passing(c))
            problem = problem or next(passing, None)
            if problem is not None:
                return Plan(why_not=str(problem), ask_again=_passing(problem))
            return Plan(why_not=f"{self._service} has nothing for these words that fits and may be used.")
        chosen = sorted(fitting, key=lambda c: _place(c, words))[:_OPTIONS]
        previews = await self._previews(chosen, out_dir)
        read_at = datetime.now(UTC)
        return Plan(
            options=tuple(
                _option(candidate, _differs(order), previews[candidate.item], read_at) for candidate in chosen
            )
        )

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        # The first choice for a key is the one that counts, so a repeat cannot end in another file.
        note = out_dir / f"fetch-{file_tag(key)}.json"
        save_first(note, json.dumps({"files": option.settings.get("files")}).encode())
        return await self._finish(key, note.read_bytes(), out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        note = out_dir / f"fetch-{file_tag(job_id)}.json"
        if not note.is_file():
            return _failed(job_id, "This file has not been fetched yet.", "now")
        return await self._finish(job_id, note.read_bytes(), out_dir)

    async def cancel(self, job_id: str) -> Cancelled:
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        await self._web.aclose()

    # Parts of these

    async def _previews(self, chosen: Sequence[Candidate], out_dir: Path) -> dict[str, tuple[Path, ...]]:
        """Fetch small pictures of each find. One that does not come in time is left out."""
        few_at_once = asyncio.Semaphore(_PREVIEWS_AT_ONCE)

        async def fetch(item: str, number: int, url: str) -> tuple[str, Path] | None:
            to = out_dir / f"preview-{file_tag(item)}-{number}.jpg"
            async with few_at_once:
                if not to.exists():
                    await self._web.fetch(url, to, limit=_PREVIEW_BYTES, seconds=_PREVIEW_SECONDS)
            return (item, to) if kind_of(to) in ("image/jpeg", "image/png") else None

        # The middle of every find comes before more of any, in case time runs out.
        wanted = [
            fetch(candidate.item, number, candidate.stills[number])
            for number in (1, 0, 2)
            for candidate in chosen
            if number < len(candidate.stills)
        ]
        previews: dict[str, list[Path]] = {candidate.item: [] for candidate in chosen}
        for fetched in await self._in_time(wanted, _PREVIEW_SECONDS):
            if isinstance(fetched, tuple):
                previews[fetched[0]].append(fetched[1])
        return {item: tuple(sorted(paths)) for item, paths in previews.items()}

    async def _in_time[T](self, work: Sequence[Coroutine[Any, Any, T]], seconds: float) -> list[T | WebProblem]:
        """The results in order, or for each what went wrong, being too slow included."""
        if not work:
            return []
        tasks = [asyncio.create_task(one) for one in work]
        try:
            await asyncio.wait(tasks, timeout=seconds)
        finally:
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        kept: list[T | WebProblem] = []
        for result in results:
            if isinstance(result, asyncio.CancelledError):
                kept.append(self._too_slow())
            elif isinstance(result, BaseException) and not isinstance(result, WebProblem):
                raise result
            else:
                kept.append(result)
        return kept

    def _too_slow(self) -> WebProblem:
        return WebProblem(f"The answer from {self._service} did not arrive.", "lost")

    async def _finish(self, key: str, note: bytes, out_dir: Path) -> Job:
        """The file of a job, fetched now unless it is there already."""
        name = f"clip-{file_tag(key)}"
        for media_type, suffix in _SUFFIXES.items():
            if (out_dir / (name + suffix)).is_file():
                return _done(key, out_dir / (name + suffix), media_type)
        wanted = "video" if self._card.ability == "shot" else "audio"
        problem: WebProblem | None = None
        # A name of its own, in case another worker is fetching the same file.
        part = out_dir / f"fetched-{uuid4().hex}"
        for url in _addresses(note):
            try:
                await self._web.fetch(url, part, limit=MOST_BYTES)
            except WebProblem as raised:
                problem = raised
                if raised.kind in ("status", "too_big", "not_allowed"):
                    continue  # this rendition is no good, but the next may be
                break
            media_type = kind_of(part) or ""
            if media_type.startswith(wanted):
                path = out_dir / (name + _SUFFIXES[media_type])
                os.replace(part, path)
                return _done(key, path, media_type)
            part.unlink()
            problem = None
        if problem is None:
            what = "a video" if wanted == "video" else "a piece of music"
            return _failed(key, f"What {self._service} sent is not {what}.", "never")
        if problem.status in (403, 404, 410):
            return _failed(key, f"{self._service} no longer has this file.", "never")
        return Job(
            job_id=key,
            state="failed",
            charged_micros=0,
            reason=str(problem),
            again=_again(problem),
            wait_seconds=problem.wait_seconds,
        )


# --- Deciding


def _beyond_recorded(order: ShotOrder | MusicOrder) -> str | None:
    if isinstance(order, MusicOrder):
        return None
    if order.characters or order.pictures:
        return "Recorded footage cannot show the characters of this video."
    if order.first_frame is not None or order.last_frame is not None:
        return "Recorded footage cannot start or end on a given picture."
    return None


def _differs(order: ShotOrder | MusicOrder) -> tuple[str, ...]:
    if isinstance(order, ShotOrder) and order.camera != Camera():
        return ("Recorded footage is as it was filmed, so the camera wish may not be met.",)
    return ()


def _may_be_used(candidate: Candidate, order: ShotOrder | MusicOrder, words: Words) -> bool:
    text = f"{candidate.title}\n{candidate.text}"
    return (
        candidate.licence in order.licences
        and candidate.item not in order.already_refused
        and words.found_in(text) > 0
        and not names_harm(text)
    )


def _fits(candidate: Candidate, order: ShotOrder | MusicOrder) -> bool:
    return bool(candidate.renditions) and order.seconds <= candidate.seconds <= LONGEST_SECONDS


def _place(candidate: Candidate, words: Words) -> tuple[bool, int, bool, int]:
    """Where a find comes among the others; lower is better."""
    lines = candidate.renditions[0].lines if candidate.renditions else 0
    sound = lines == 0
    good_shape = 10 <= candidate.seconds <= (600 if sound else 180) and (sound or lines >= SHARP_LINES)
    in_title = words.found_in(candidate.title)
    return (
        bool(candidate.warnings),
        -words.found_in(f"{candidate.title}\n{candidate.text}"),
        not good_shape,
        -in_title,
    )


def _option(candidate: Candidate, differs: tuple[str, ...], previews: tuple[Path, ...], read_at: datetime) -> Option:
    return Option(
        settings={
            "item": candidate.item,
            "files": [{"url": r.url, "lines": r.lines, "bytes": r.size} for r in candidate.renditions],
        },
        price_micros=0,
        differs=differs,
        source=Source(
            item=candidate.item,
            page_url=candidate.page_url,
            title=candidate.title[:400],
            author=candidate.author[:400],
            licence=candidate.licence,
            licence_url=candidate.licence_url,
            warnings=candidate.warnings,
            read_at=read_at,
        ),
        previews=previews,
        seconds=candidate.seconds,
    )


# --- Jobs



def _addresses(note: bytes) -> list[str]:
    files = json.loads(note).get("files")
    if not isinstance(files, list):
        return []
    return [file["url"] for file in files if isinstance(file, dict) and isinstance(file.get("url"), str)]


def _done(key: str, path: Path, media_type: str) -> Job:
    return Job(job_id=key, state="done", files=(MadeFile(path=path, media_type=media_type),), charged_micros=0)


def _failed(key: str, reason: str, again: str) -> Job:
    return Job.model_validate(
        {"job_id": key, "state": "failed", "charged_micros": 0, "reason": reason, "again": again}
    )


def _passing(problem: WebProblem) -> bool:
    """Whether the trouble may be over later, without anyone changing anything."""
    return problem.kind in ("unreachable", "lost", "busy", "cut_short") or (problem.status or 0) >= 500


def _again(problem: WebProblem) -> str:
    if problem.kind in ("cut_short", "lost"):
        return "now"
    return "later" if problem.kind == "no_room" or _passing(problem) else "never"
