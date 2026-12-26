"""What stands in the way of a post in a place, asked at the publish gate, an hour before its time and at sending."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, NamedTuple
from urllib.parse import urlsplit

from salience.posting import kinds, rules
from salience.posting.contracts import Anything, Place, PlaceBroken, PlaceCard, Post, Slides
from salience.posting.digests import file_digest, post_digest
from salience.posting.ledger import Ledger, Row
from salience.posting.loans import Ask, Asking

logger = logging.getLogger(__name__)

NOT_SET_UP = "This place is not set up here."
DAY = timedelta(days=1)


@dataclass(frozen=True)
class Problem:
    """Why a post cannot go to a place now. `passing`: it may be over by itself in a while. `needs_setup`: the owner has
    something to do at the place. Neither: this post does not fit there."""

    place_id: str
    sentence: str
    passing: bool = False
    needs_setup: bool = False
    wait_seconds: float | None = field(default=None, compare=False)  # how long the place asked to be left alone


class Obstacle(NamedTuple):
    sentence: str
    # `final`: this post is not sent there. `setup`: the owner has something to do. `passing`: wait.
    kind: Literal["final", "setup", "passing"]
    wait_seconds: float | None = None


class Checks:
    def __init__(
        self,
        places: Mapping[str, Place],
        ledger: Ledger,
        clock: Callable[[], datetime],
        asking: Asking,
        call_seconds: float,
    ) -> None:
        self._places = places
        self._ledger = ledger
        self._clock = clock
        self._asking = asking
        self._call_seconds = call_seconds

    async def problems(self, post: Anything, place_ids: Iterable[str]) -> tuple[Problem, ...]:
        found = await asyncio.gather(*(self._problems(post, place_id) for place_id in dict.fromkeys(place_ids)))
        return tuple(problem for problems in found for problem in problems)

    async def _problems(self, post: Anything, place_id: str) -> list[Problem]:
        place = self._places.get(place_id)
        if place is None:
            return [Problem(place_id, NOT_SET_UP)]
        try:
            found = await self.obstacles(place, post, self._asking.ask)
        except Exception as error:
            logger.error("Checking a place had a fault of its own (%s).", type(error).__name__)
            return [Problem(place_id, f"{place.card.name} could not be checked because of a fault in this system.")]
        return [
            Problem(place_id, one.sentence, one.kind == "passing", one.kind == "setup", one.wait_seconds)
            for one in found
        ]

    async def obstacles(self, place: Place, post: Anything, ask: Ask, row: Row | None = None) -> list[Obstacle]:
        """Everything that is known now. With a row, also whether the yes it holds still fits."""
        card = place.card
        found = [
            Obstacle(sentence, "final")
            for sentence in (_price_problem(card), await asyncio.to_thread(_file_problem, post, row))
            if sentence is not None
        ]
        shown = kinds.shown(place, post)
        broken = rules.problems(card, post, sent_last_day=0, shown=shown)
        found += [Obstacle(sentence, "final") for sentence in broken]
        sent = await self._sent_lately(card, row)
        for sentence in rules.problems(card, post, sent_last_day=len(sent), shown=shown):
            if sentence not in broken:
                found.append(Obstacle(sentence, "passing", self._until_room(card, sent)))
        try:
            usable = await ask(card, place.check, self._call_seconds)
            if usable.problem is not None:
                kind: Literal["setup", "passing"] = "setup" if usable.cause == "needs_setup" else "passing"
                found.append(Obstacle(usable.problem, kind, usable.wait_seconds))
            elif row is not None and usable.account != row.account:
                sentence = f"{card.name} is connected as {usable.account} now, but the yes was for {row.account}."
                found.append(Obstacle(sentence, "final"))
            else:
                says = await ask(card, lambda: kinds.problems(place, post), self._call_seconds)
                found += [Obstacle(sentence, "final") for sentence in says]
        except PlaceBroken as broken_place:
            found.append(Obstacle(str(broken_place), "passing", broken_place.wait_seconds))
        return found

    async def _sent_lately(self, card: PlaceCard, row: Row | None) -> list[datetime]:
        """Sends to the place in the last day, without the row's own."""
        start = self._clock() - DAY
        sent = [at for at in await self._ledger.sent_since(card.place_id, start) if at > start]
        if row is not None and row.sent_at in sent:
            sent.remove(row.sent_at)
        return sent

    def _until_room(self, card: PlaceCard, sent: list[datetime]) -> float | None:
        most = card.limit("posts_a_day")
        if not isinstance(most, int) or not 0 < most <= len(sent):
            return None
        return (sent[-most] + DAY - self._clock()).total_seconds()


def _price_problem(card: PlaceCard) -> str | None:
    if card.price_micros is None:
        return f"What a post on {card.name} costs is not known, so it is not used."
    if card.price_micros > 0:
        return f"A post on {card.name} costs money, and posting has no budget, so it is not used."
    return None


def _file_problem(post: Anything, row: Row | None) -> str | None:
    """Whether the files are still the ones that were agreed to."""
    try:
        if isinstance(post, Post) and file_digest(post.video, "video") != post.video_sha256:
            return "The video file was changed after it was finished."
        for number, slide in enumerate(post.slides if isinstance(post, Slides) else (), 1):
            if file_digest(slide.file, "picture") != slide.sha256:
                return f"The picture of slide {number} was changed after it was made."
        digest = post_digest(post)
    except ValueError as missing:
        return str(missing)
    if row is not None and digest != row.post_sha256:
        what = "captions or the picture" if isinstance(post, Post) else "words"
        return f"The {what} were changed after the yes."
    return None


def is_address(text: str) -> bool:
    try:
        parts = urlsplit(text)
        host = parts.hostname
    except ValueError:
        return False
    return parts.scheme in ("https", "http") and bool(host) and not any(c.isspace() for c in text)
