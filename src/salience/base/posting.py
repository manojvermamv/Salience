"""What the base's steps ask of posting: what would be posted, to plan it after the yes, and where it stands.

A yes covers exactly what was shown: the file, the words as each place will show them, the places and accounts, who can
see it and when. So a post is put together the same way before and after the yes, and planned only when it comes out as
the very same one. Nothing here sends anything: the ledger's rows are sent by the runner beside the base's own steps.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from salience.base import store_memory, texts
from salience.base.choices import next_choice, openings_of, tries, why_not_counted
from salience.base.contracts import Cycle, Goal, PlaceWish
from salience.base.holds import Hold, cause_of
from salience.base.payloads import ClaimRecord, PostSubject, PostView, SlideShown, WordsOrder
from salience.base.post_words import NO_TITLE, CyclePosts, already_there, in_a_sentence, so_far, sources_of, still_there, title_of, when
from salience.base.store import EvidencePort
from salience.base.said import StillSaid
from salience.base.timetable import Timetable, next_start
from salience.posting import kinds, rules
from salience.posting.checks import Problem
from salience.posting.contracts import Anything, Picture, Place, PlaceBroken, Post, Shown, ShownWords, Slides, WhoCanSee, Words
from salience.posting.digests import post_digest
from salience.posting.learning import Form, Opening
from salience.posting.ledger import InMemoryLedger, InTheWay, Ledger, Notice, Row, State, is_replaced
from salience.posting.loans import Asking, once
from salience.posting.outcomes import capital
from salience.posting.readings import Readings
from salience.posting.records import TAKE_DOWN, KeptChoice, PostRecords
from salience.posting.sender import Sender
from salience.posting.talk import InMemoryTalk, Talk, TalkStore
from salience.shared.clock import utcnow
from salience.shared.wording import listed
from salience.studio.board import Studio, ToolsUnavailable
from salience.studio.files import FileTrouble
from salience.studio.production import FEWEST_SLIDES, SHORTEST_POST, Production, Render, TextSettings
from salience.studio.texts import PARAGRAPH

logger = logging.getLogger("salience.base.posting")

NO_STUDIO = "This installation has no studio any more, so the finished video cannot be read."
NOBODY_CHECKED_WORDS = "Nobody checked whether what these words say is true."
NO_FILE = "The finished file of this video is not known any more. Change the video to have it made again."
CHECK_AGAIN = "Let it go on to check again."
GOES_ON_BY_ITSELF = "This is looked at every 5 minutes, and once it is mended it goes on by itself."
# What of a place's limits is known before there is a file.
_KNOWN_BEFORE = frozenset({"min_seconds", "max_seconds", "aspects", "who_can_see"})
# And of its limits for slides.
_KNOWN_BEFORE_SLIDES = frozenset({"slides", "slides_characters", "who_can_see"})
_NO_PICTURE = Path("none")
_CALL_SECONDS = 60.0
# Where the ways on begin in what is said of a line. A post that is there has one of its own.
_WAYS_ON = re.compile(r" (?:If you answer for|That somebody answers for|Change the line|Otherwise change)")


@dataclass(frozen=True)
class Problems:
    """What keeps a video from being posted, as sentences. `passing`: all of it may be over by itself in a while."""

    sentences: tuple[str, ...]
    passing: bool = False
    part: str | None = None  # what the owner has to set up: `places`, or `place:<its id>`
    wait_seconds: float | None = None  # how long a place asked to be left alone

    def __str__(self) -> str:
        return " ".join(dict.fromkeys(self.sentences))

    def hold(self, where: str | None = None) -> Hold:
        """Why the cycle cannot go on. `where` is where its video is by now, when that is known."""
        says = [str(self), *([where] if where else [])]
        if self.passing:
            return Hold(cause_of("publish_gate", "place_busy"), " ".join(says), wait_seconds=self.wait_seconds)
        if self.part is not None:
            says.append(GOES_ON_BY_ITSELF)
            return Hold(cause_of("publish_gate", "place_not_ready"), " ".join(says), part=self.part)
        return Hold("needs_owner", " ".join([*says, *([CHECK_AGAIN] if where else [])]))


class CannotPost(RuntimeError):
    """`str()` is a sentence for a person."""

    def __init__(self, sentence: str, *, passing: bool = False) -> None:
        super().__init__(sentence)
        self.passing = passing


class NotAsAllowed(RuntimeError):
    """What would be posted now is no longer what the yes was for."""


@dataclass(frozen=True)
class LivePost:
    """A post that is there, may be there or is on its way. No stop takes one down."""

    post_id: str
    cycle_id: str
    place: str
    title: str
    state: State
    address: str | None
    sentence: str
    what_to_do: str | None  # the command for it


class PostingPort(Protocol):
    def expected_problems(self, goal: Goal) -> Problems | None:
        """What is known to keep the goal's video from being posted before it is even planned."""
        ...

    def room_for_text(self, goal: Goal) -> int | None:
        """How many characters a post of the goal's text may have for all of its places to take it."""
        ...

    def room_for_slides(self, goal: Goal) -> int | None:
        """How many slides the goal's posts may have for all of its places to take them."""
        ...

    async def has_words(self, goal: Goal, cycle: Cycle) -> list[str]:
        """The goal's places where the very words of this cycle are already because of another one."""
        ...

    async def is_set_up(self, goal: Goal, part: str) -> bool:
        """Whether a place that had to be set up can be used now, or with `places` whether all of the goal's are here."""
        ...

    async def openings(self, goal: Goal) -> tuple[Opening, ...] | None:
        """The openings that the goal's writer can be asked for, or None when that is not known now."""
        ...

    async def choice(self, goal: Goal, cycle_id: str) -> KeptChoice | None:
        """How the cycle's video opens and at what pace, chosen on the first call and the same ever after. None when the
        goal leaves nothing to be tried."""
        ...

    async def prepare(self, goal: Goal, cycle: Cycle, video: Production | None) -> PostSubject | Problems:
        """Exactly what would be posted, for whoever says yes, or everything known that stands in its way. Without a video
        it is the words that the cycle was ordered with."""
        ...

    async def plan(self, goal: Goal, cycle: Cycle, subject: PostSubject, *, again: bool = False) -> list[str]:
        """Plan the posts that `subject` was shown with, and give their ids. Safe to repeat.

        With `again`, those that were refused are sent once more. Raises NotAsAllowed when a post would not be the one
        that was shown, and CannotPost when something else stands in the way. Then nothing new is planned.
        """
        ...

    async def fits(self, goal: Goal, cycle: Cycle, subject: PostSubject) -> bool:
        """Whether the posts would still be the very ones that `subject` was shown with, also when an older version of
        this program showed them."""
        ...

    async def why_not_counted(self, cycle_id: str, video: Production) -> str | None:
        """Why the results of this video say nothing about what was chosen for it; None when they do, or nothing was."""
        ...

    async def standing(self, goal: Goal, cycle_id: str) -> CyclePosts: ...

    async def left_by(self, goal: Goal, cycle_id: str) -> str:
        """What a stop of this cycle leaves as it is, as sentences; empty when there is nothing."""
        ...

    async def held_cycles(self) -> list[str]:
        """The cycles that are held at the step that posts."""
        ...

    async def drop_replies(self, workspace_id: str, goal_id: str | None = None, cycle_id: str | None = None) -> int:
        """Drop every reply of a workspace, or of one of its goals or cycles, that was not begun to be sent. Gives how many
        are being sent at this moment, which may still appear."""
        ...

    async def after_stop(self, workspace_id: str) -> list[LivePost]:
        """What of the workspace's posts is on its way, live or unknown, with what to do about each. What needs an
        answer comes first, then the newest."""
        ...


@dataclass(frozen=True)
class _Material:
    """All that the posts of a cycle's video have in common."""

    video: Production
    file: Path
    render: Render
    captions: Path | None
    picture: Path | None
    title: str
    sources: tuple[str, ...]
    is_ai_made: bool

    def post(self, wish: PlaceWish, place: Place, sources: int) -> Post:
        """The same each time for the same video, so that it can be compared with the one that was shown."""
        return Post(
            video=self.file,
            video_sha256=self.render.file_sha256,
            seconds=self.render.seconds,
            aspect=self.video.settings.aspect,
            captions=self.captions,
            # The studio letters every caption of a video into its picture.
            captions_in_picture=self.captions is not None,
            picture=self.picture if place.card.takes_picture else None,
            title=self.title,
            text="\n".join(self.sources[:sources]),
            credits="\n".join(self.render.credits),
            language=self.video.intent.language,
            made_with_ai=self.is_ai_made,
            who_can_see=seen_by(wish, place),
        )

    def subject(self, posts: list[PostView], already_there: list[str]) -> PostSubject:
        return PostSubject(
            production_id=self.video.production_id,
            video_sha256=self.render.file_sha256,
            title=self.title,
            captions_sha256=self.render.captions_sha256,
            made_with_ai=self.is_ai_made,
            posts=posts,
            already_there=already_there,
            notes=[],
        )


@dataclass(frozen=True)
class _Ordered:
    """Words that are posted as they are: somebody ordered them, or they were written here, and then `video` is their
    production and `claims` is what they rest on."""

    order: WordsOrder
    sources: tuple[str, ...] = ()  # theirs stand in them already
    video: Production | None = None
    claims: tuple[ClaimRecord, ...] = ()
    pictures: tuple[Path, ...] = ()  # the files of its slides

    def post(self, wish: PlaceWish, place: Place, sources: int) -> Words | Slides:
        return words_of(self.order, seen_by(wish, place), self.pictures)

    def subject(self, posts: list[PostView], already_there: list[str]) -> PostSubject:
        count = len(self.order["parts"])
        joined = [post["name"] for post in posts if count > 1 and "parts" not in post]
        notes = [NOBODY_CHECKED_WORDS] if self.video is None else []
        if joined:
            has = "has" if len(joined) == 1 else "have"
            notes.append(f"{capital(listed(joined))} {has} no threads, so all parts are one post there.")
        subject = PostSubject(
            title=words_of(self.order, "only_me").title,
            made_with_ai=self.order["made_with_ai"],
            language=self.order["language"],
            posts=posts,
            already_there=already_there,
            notes=notes,
        )
        if self.video is None:
            subject["written_by"] = self.order["written_by"]
            return subject
        subject["production_id"] = self.video.production_id
        subject["title"] = self.video.headline or subject["title"]  # a post begins with who says it, which names no topic
        if "slides" in self.order:
            subject["slides"] = self.order["slides"]
            subject["to_see_the_slides"] = f"content base video slides {self.video.production_id} --to slides"
        subject["facts"] = texts.facts_under(self.video, self.claims)
        missing = texts.without_room(self.video, self.claims, self.order)
        if missing is not None:
            notes.append(missing)
        return subject


def _sample(language: str, who_can_see: WhoCanSee, text: TextSettings | None = None) -> Words | Slides:
    """A short text, or slides with one, to ask what a place does with any."""
    if text is not None and text.slides:
        order = WordsOrder(
            parts=["Words"], language=language, made_with_ai=True, written_by=texts.WRITTEN_HERE, headline="Words",
            slides=[SlideShown(sha256="0" * 64, says="Words")] * FEWEST_SLIDES,
        )
        return words_of(order, who_can_see)
    return Words(parts=("Words",), language=language, made_with_ai=True, who_can_see=who_can_see)


def words_of(order: WordsOrder, who_can_see: WhoCanSee, pictures: Sequence[Path] = ()) -> Words | Slides:
    """The post that was ordered. Without `pictures` slides are not there to be sent, and only to be spoken of."""
    if "slides" in order:
        files = pictures or [_NO_PICTURE] * len(order["slides"])
        return Slides(
            slides=tuple(
                Picture(file=file, sha256=one["sha256"], says=one["says"])
                for file, one in zip(files, order["slides"], strict=True)
            ),
            title=order.get("headline") or "Slides",
            text=order["parts"][0],
            language=order["language"],
            made_with_ai=order["made_with_ai"],
            who_can_see=who_can_see,
        )
    return Words(
        parts=tuple(order["parts"]),
        language=order["language"],
        made_with_ai=order["made_with_ai"],
        who_can_see=who_can_see,
    )


class Posting:
    """Over any ledger and records: with the in-memory ones it is the twin for tests and for a stack without a
    database."""

    def __init__(
        self,
        *,
        places: Mapping[str, Place],
        ledger: Ledger,
        sender: Sender,
        records: PostRecords,
        evidence: EvidencePort,
        studio: Studio | None,
        said: StillSaid | None = None,
        talk: Talk | None = None,
        asking: Asking | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.places = places
        self.ledger = ledger
        self.sender = sender
        self.records = records
        self.asking = asking or Asking(clock)  # the one that `sender` and `talk` have too
        # Without one of its own nothing is read or answered, as in tests of something else.
        self.talk = talk if talk is not None else Talk({}, _no_talk(ledger), clock)
        self.readings = Readings(ledger, places, records, clock, look=sender.look, asking=self.asking)
        self._evidence = evidence
        self._studio = studio
        self._said = said
        self._clock = clock

    def name(self, place_id: str) -> str:
        place = self.places.get(place_id)
        return place.card.name if place is not None else place_id

    # --- Before the yes

    def expected_problems(self, goal: Goal) -> Problems | None:
        found = list(self._not_allowed(goal, goal.spec.places))
        part = self._missing(goal.spec.places)
        lasting = len(found) - sum(wish.place_id not in self.places for wish in goal.spec.places)
        intent, spec = goal.spec.video_intent, goal.spec
        for wish in spec.places:
            place = self.places.get(wish.place_id)
            if place is None or intent is None:
                continue
            card = place.card
            if spec.text is not None:
                sample = _sample(intent.language, seen_by(wish, place), spec.text)
                if isinstance(sample, Slides):
                    most = card.limit("slides")
                    if isinstance(most, int) and most < FEWEST_SLIDES:
                        found.append(f"{capital(card.name)} takes {most} pictures in one post, and slides need at least {FEWEST_SLIDES}.")
                        lasting += 1
                        continue
                    kept = tuple(limit for limit in card.limits if limit.name in _KNOWN_BEFORE_SLIDES)
                    card = card.model_copy(update={"limits": kept})
                broken = rules.problems(card, sample, sent_last_day=0, shown=kinds.shown(place, sample))
                found += broken
                lasting += len(broken)
                continue
            known = card.model_copy(
                update={"limits": tuple(limit for limit in card.limits if limit.name in _KNOWN_BEFORE)}
            )
            settings = spec.video
            post = Post(
                video=Path("none"),
                video_sha256="0" * 64,
                seconds=intent.duration_seconds,
                aspect=settings.aspect if settings is not None else "9:16",
                title="None yet",
                language=intent.language,
                made_with_ai=True,
                who_can_see=seen_by(wish, place),
            )
            broken = rules.problems(known, post, sent_last_day=0)
            found += broken
            lasting += len(broken)
        room = self.room_for_text(goal)
        if not found and room is not None and room < SHORTEST_POST and spec.text is not None:
            lasting += 1
            found.append(
                f"{spec.text.posts} posts do not fit there: each could have {max(room, 0)} characters, and {SHORTEST_POST} "
                "are needed. Ask for fewer posts, or leave out the place that takes the least."
                if spec.text.posts > 1 and not spec.text.slides
                else f"There is room for {max(room, 0)} characters only, and a text from facts needs {SHORTEST_POST}."
            )
        # What no setting mends is the owner's to decide, whatever else is missing.
        return Problems(tuple(found), part=None if lasting else part) if found else None

    def room_for_text(self, goal: Goal) -> int | None:
        """How long a post of the goal's text may be for all of its places to take it. Where a place has no threads, all
        posts of one stand in a single one there. None when no place says so."""
        if goal.spec.text is None or goal.spec.video_intent is None:
            return None
        text, room = goal.spec.text, list[int]()
        posts = 1 if text.slides else text.posts
        for wish in goal.spec.places:
            place = self.places.get(wish.place_id)
            most = place.card.limit("slides_characters" if text.slides else "post_characters") if place is not None else None
            if place is None or not isinstance(most, int) or not (place.card.takes_slides if text.slides else place.card.takes_text):
                continue
            sample = _sample(goal.spec.video_intent.language, seen_by(wish, place), text)
            shown = kinds.shown(place, sample)
            # What the place itself adds, such as that AI made it.
            label = shown.lengths[0] - len(sample.text) if isinstance(shown, ShownWords) else 0
            if place.card.takes_threads and not text.slides:
                room.append(most - label)
            else:
                # Such places count some signs twice, as many an address has.
                room.append((most - label) * 9 // 10 // posts - (0 if text.slides else len(PARAGRAPH)))
        return min(room, default=None)

    def room_for_slides(self, goal: Goal) -> int | None:
        places = [self.places[wish.place_id] for wish in goal.spec.places if wish.place_id in self.places]
        limits = [place.card.limit("slides") for place in places if place.card.takes_slides]
        return min((limit for limit in limits if isinstance(limit, int)), default=None)

    async def is_set_up(self, goal: Goal, part: str) -> bool:
        if part == "places":
            return self._missing(goal.spec.places) is None
        place = self.places.get(part.removeprefix("place:"))
        if place is None:
            return False
        try:
            return (await self.asking.ask(place.card, place.check, _CALL_SECONDS)).problem is None
        except PlaceBroken:
            return False

    def _missing(self, wishes: Sequence[PlaceWish]) -> str | None:
        """The part that has to be set up when one of these places is not here."""
        return None if all(wish.place_id in self.places for wish in wishes) else "places"

    def _not_allowed(self, goal: Goal, wishes: Sequence[PlaceWish]) -> list[str]:
        """Which of these places are not here, or not allowed by the goal's mode."""
        found = []
        for wish in wishes:
            place = self.places.get(wish.place_id)
            if place is None:
                found.append(
                    f"The place “{wish.place_id}” is not set up on this installation. Add it to POSTING_PLACES, or "
                    "start a goal without it."
                )
            elif goal.spec.mode == "sandbox_publish" and place.card.outside:
                found.append(
                    f"Sandbox mode posts only to places on this computer, and {in_a_sentence(place.card.name)} is not "
                    "one."
                )
        return found

    async def choice(self, goal: Goal, cycle_id: str) -> KeptChoice | None:
        can_open = await self.openings(goal)
        if can_open is None:
            return None
        about = tries(goal.spec, can_open)
        if not about:
            return None
        return await self.records.choose(
            goal.goal_id,
            cycle_id,
            lambda history, number: next_choice(history, number, about=about, can_open=can_open),
            self._clock(),
            tries=about,
        )

    async def openings(self, goal: Goal) -> tuple[Opening, ...] | None:
        """The openings that the goal's writer can be asked for. None when no worker has said lately which writer it
        has, and then nothing is chosen."""
        if self._studio is None:
            return None
        try:
            tools = await self._studio.tools.states()
        except ToolsUnavailable:
            return None
        named = goal.spec.video.tools.get("writer") if goal.spec.video is not None else None
        writers = [
            str(tool["tool_id"])
            for tool in tools
            if tool["ability"] == "writer" and (tool["free"] if named is None else tool["tool_id"] in named)
        ]
        return openings_of(writers) if writers else None

    async def why_not_counted(self, cycle_id: str, video: Production) -> str | None:
        choice = await self.records.choice_of(cycle_id)
        if choice is None or self._studio is None:
            return None
        return why_not_counted(choice, video, await self._studio.videos.takes(video.production_id))

    def why_not_words(self, order: WordsOrder, wishes: Sequence[PlaceWish]) -> str | None:
        """What is known at once to keep words from being posted, before anything is ordered; None when nothing is."""
        found = []
        for wish in wishes:
            place = self.places.get(wish.place_id)
            if place is None:
                found.append("There is no such place to post to here.")
                continue
            words = words_of(order, seen_by(wish, place))
            card = place.card
            if isinstance(words, Slides):  # their files are not at hand here, and are looked at before anybody is asked
                kept = tuple(limit for limit in card.limits if limit.name != "slide_bytes")
                card = card.model_copy(update={"limits": kept})
            found += rules.problems(card, words, sent_last_day=0, shown=kinds.shown(place, words))
        return " ".join(dict.fromkeys(found)) or None

    async def prepare(self, goal: Goal, cycle: Cycle, video: Production | None) -> PostSubject | Problems:
        over = await self._over_and_done(cycle)
        wishes = [wish for wish in goal.spec.places if wish.place_id not in over]
        blocked = self._not_allowed(goal, wishes)
        if blocked:
            missing = sum(wish.place_id not in self.places for wish in wishes)
            return Problems(tuple(blocked), part=self._missing(wishes) if missing == len(blocked) else None)
        try:
            material = await self._material(goal, cycle, video)
        except CannotPost as cannot:
            return Problems((str(cannot),))
        if there := await self.has_words(goal, cycle):
            return Problems((f"These words are on {listed(there)} already, or on their way there.",))
        ready = await asyncio.gather(*(self._ready(wish, material) for wish in wishes))
        problems = [one for one in ready if isinstance(one, Problems)]
        if problems:
            sentences = tuple(sentence for one in problems for sentence in one.sentences)
            to_set_up = [one.part for one in problems if one.part is not None]
            is_final = any(not one.passing and one.part is None for one in problems)
            return Problems(
                sentences,
                passing=all(one.passing for one in problems),
                part=to_set_up[0] if to_set_up and not is_final else None,
                wait_seconds=max((one.wait_seconds or 0 for one in problems), default=0) or None,
            )
        posts = [one for one in ready if not isinstance(one, Problems)]
        subject = material.subject(posts, already_there(over.values(), lambda row: self.name(row.place_id)))
        if video is not None and any(post.get("has_picture") for post in posts):
            subject["picture_sha256"] = cycle.data["picture_sha256"]
            subject["to_see_the_picture"] = (
                f"content base video save {video.production_id} --file {subject['video_sha256']} --to video.mp4"
            )
        return subject

    async def _over_and_done(self, cycle: Cycle) -> dict[str, Row]:
        """The places that are not asked about any more: the video is there, or may be, or it was taken down or cancelled
        by the owner."""
        words = cycle.data.get("words")
        now = cycle.data.get("video_sha256") if words is None else words_of(words, "only_me").content_sha256
        rows = await self._versions(cycle.cycle_id)
        if words is not None:
            # A text can be changed and changed back, and what was taken down is not posted anew by the same cycle.
            rows = [*(row for row in await self.ledger.of_cycle(cycle.cycle_id) if row.state in _TAKEN_AWAY), *rows]
        return {
            row.place_id: row
            for row in rows
            if row.state in ON_THEIR_WAY_OR_THERE or (row.state in _TAKEN_AWAY and row.post.content_sha256 == now)
        }

    async def has_words(self, goal: Goal, cycle: Cycle) -> list[str]:
        """The goal's places where the very words of this cycle are, or are on their way, because of another cycle."""
        order = cycle.data.get("words")
        if order is None:
            return []
        now, found = words_of(order, "only_me").content_sha256, []
        for wish in goal.spec.places:
            there = await self.ledger.there_in(wish.place_id)
            if any(row.post.content_sha256 == now and row.cycle_id != cycle.cycle_id for row in there):
                found.append(in_a_sentence(self.name(wish.place_id)))
        return found

    async def _versions(self, cycle_id: str) -> list[Row]:
        """The version for each place that counts, and every older one that may still be there. One that was replaced
        never counts: another took its place."""
        rows = [row for row in await self.ledger.of_cycle(cycle_id) if not is_replaced(row)]
        newest = {row.place_id: row.row_id for row in rows}
        return [row for row in rows if row.row_id == newest[row.place_id] or row.state in ON_THEIR_WAY_OR_THERE]

    async def _ready(self, wish: PlaceWish, material: _Material | _Ordered) -> PostView | Problems:
        """The post for one place with as many of its sources as fit there, looked over by the place and the sender."""
        place = self.places[wish.place_id]
        name = capital(place.card.name)
        try:
            post = await self._that_fits(wish, place, material)
            found: tuple[Problem, ...] = await self.sender.preflight(post, [wish.place_id])
            if found:
                # What waiting cannot help is told alone, since that is what somebody has to do.
                lasting = [one for one in found if not one.passing]
                return Problems(
                    tuple(one.sentence for one in lasting or found),
                    passing=not lasting,
                    part=f"place:{wish.place_id}" if lasting and all(one.needs_setup for one in lasting) else None,
                    wait_seconds=max((one.wait_seconds or 0 for one in found), default=0) or None,
                )
            usable = await self.asking.ask(place.card, place.check, _CALL_SECONDS)
        except ValidationError:
            return Problems((f"The words of this post are too long to be kept, so it cannot go to {name}.",))
        except PlaceBroken as broken:
            return Problems((str(broken),), passing=True, wait_seconds=broken.wait_seconds)
        except Exception as error:
            # Only the type: the text of an error can hold an address or a key.
            logger.error("Looking at a post for a place had a fault of its own (%s).", type(error).__name__)
            return Problems((f"{name} could not be checked because of a fault in this system.",))
        if usable.problem is not None or usable.account is None:
            return Problems(
                (usable.problem or f"{name} does not say as whom it posts.",),
                passing=usable.cause == "passing",
                part=f"place:{wish.place_id}" if usable.cause == "needs_setup" else None,
                wait_seconds=usable.wait_seconds,
            )
        return await asyncio.to_thread(_view, wish, place, post, usable.account)

    async def _that_fits(self, wish: PlaceWish, place: Place, material: _Material | _Ordered) -> Anything:
        """The post with all sources, or without the last ones when only so it keeps the place's rules. The credits
        always stay, so what is too long without any source is still told."""

        async def broken(sources: int) -> int:
            post = material.post(wish, place, sources)
            shown = kinds.shown(place, post)
            theirs = await self.asking.ask(place.card, lambda: kinds.problems(place, post), _CALL_SECONDS)
            return len(theirs) + len(rules.problems(place.card, post, sent_last_day=0, shown=shown))

        count = len(material.sources)
        if count and await broken(count):
            # What is wrong without any source is not the sources' fault, and no post comes of it.
            count = 0 if await broken(0) else count - 1
            while count and await broken(count):
                count -= 1
        return material.post(wish, place, count)

    async def _material(self, goal: Goal, cycle: Cycle, video: Production | None) -> _Material | _Ordered:
        if "words" in cycle.data:
            claims = await self._claims_under(goal, video) if video is not None else ()
            order = cycle.data["words"]
            return _Ordered(order, video=video, claims=claims, pictures=await self._pictures_of(order))
        if self._studio is None or video is None:
            raise CannotPost(NO_STUDIO)
        sha256 = cycle.data.get("video_sha256")
        renders = await self._studio.videos.renders(video.production_id)
        render = next((one for one in reversed(renders) if one.file_sha256 == sha256), None)
        if render is None:
            raise CannotPost(NO_FILE)
        title = title_of(video)
        if title is None:
            raise CannotPost(NO_TITLE)
        files = self._studio.files
        try:
            file = await asyncio.to_thread(files.path, render.file_sha256)
            captions = (
                await asyncio.to_thread(files.path, render.captions_sha256) if render.captions_sha256 else None
            )
        except FileTrouble as trouble:
            raise CannotPost(f"{trouble} Change the video to have it made again.") from None
        still = cycle.data.get("picture_sha256")
        picture = None
        if still:
            try:
                picture = await asyncio.to_thread(files.path, still)
            except FileTrouble:
                # The video is as good without it. It is another post then, so it is asked about as one.
                logger.warning("the picture of cycle %s is lost, so its posts go without one", cycle.cycle_id)
        takes = {take.take_id: take for take in await self._studio.videos.takes(video.production_id)}
        used = [takes.get(take_id) for take_id in render.takes.values()]
        claims = await self._claims_under(goal, video)
        return _Material(
            video=video,
            file=file,
            render=render,
            captions=captions,
            picture=picture,
            title=title,
            sources=tuple(sources_of(video, claims)),
            # What has no source of its own was made by a tool, and so was every voice. What is not known counts too.
            is_ai_made=bool(video.lines) or any(take is None or take.source is None for take in used),
        )

    async def _pictures_of(self, order: WordsOrder) -> tuple[Path, ...]:
        """Where the files of slides are, each looked at whether it is still the one that was drawn."""
        if "slides" not in order:
            return ()
        if self._studio is None:
            raise CannotPost(NO_STUDIO)
        files = self._studio.files
        try:
            return tuple([await asyncio.to_thread(files.path, one["sha256"]) for one in order["slides"]])
        except FileTrouble as trouble:
            raise CannotPost(f"{trouble} Change a line to have the slides drawn again.") from None

    async def _claims_under(self, goal: Goal, video: Production) -> tuple[ClaimRecord, ...]:
        spec = goal.spec
        ids = video.claim_ids
        return tuple(await self._evidence.claims_for(spec.workspace_id, spec.content_program_id, ids)) if ids else ()

    # --- After the yes

    async def fits(self, goal: Goal, cycle: Cycle, subject: PostSubject) -> bool:
        try:
            await self._as_allowed(goal, cycle, subject)
        except (NotAsAllowed, CannotPost):
            return False
        return True

    async def _as_allowed(
        self, goal: Goal, cycle: Cycle, subject: PostSubject
    ) -> tuple[Production | None, dict[str, Row], list[tuple[PlaceWish, Anything, PostView]]]:
        """The very posts that were shown, but for the places that are done with. Raises NotAsAllowed when one would be
        another, and CannotPost when something else stands in the way."""
        over = await self._over_and_done(cycle)
        wishes = [wish for wish in goal.spec.places if wish.place_id not in over]
        blocked = self._not_allowed(goal, wishes)
        if blocked:
            raise CannotPost(" ".join(blocked))
        video = None
        if "production_id" in subject:
            if self._studio is None:
                raise CannotPost(NO_STUDIO)
            video = await self._studio.videos.get(subject["production_id"])
        material = await self._material(goal, cycle, video)
        views = {view["place_id"]: view for view in subject["posts"]}
        if not set(views) <= {wish.place_id for wish in goal.spec.places}:
            raise NotAsAllowed
        if any(wish.place_id not in views for wish in wishes):
            raise NotAsAllowed
        posts = []
        for wish in wishes:
            view = views[wish.place_id]
            posts.append((wish, await asyncio.to_thread(self._as_shown, wish, view, material), view))
        return video, over, posts

    async def plan(self, goal: Goal, cycle: Cycle, subject: PostSubject, *, again: bool = False) -> list[str]:
        # All of them are put together before the first is planned, so that a change stops every one.
        video, over, posts = await self._as_allowed(goal, cycle, subject)
        since = datetime.fromisoformat(cycle.data["post_from"]) if "post_from" in cycle.data else self._clock()
        ids = {place_id: row.row_id for place_id, row in over.items()}
        for wish, post, view in posts:
            row = await self._planned(goal, cycle, wish, post, view["account"], since, again)
            ids[wish.place_id] = row.row_id
        if video is not None:
            await self._say_who_decides(goal, cycle, video, ids)
        return [ids[wish.place_id] for wish in goal.spec.places]

    async def _say_who_decides(self, goal: Goal, cycle: Cycle, video: Production, ids: Mapping[str, str]) -> None:
        """The first of the goal's places that has a fair number says how the video or text did."""
        judges = [
            ids[wish.place_id]
            for wish in goal.spec.places
            if (place := self.places.get(wish.place_id)) is not None and place.card.judged_by is not None
        ]
        is_as_chosen = await self.why_not_counted(cycle.cycle_id, video) is None
        words = cycle.data.get("words")
        made: Form = "video" if words is None else "thread" if len(words["parts"]) > 1 else "post"
        await self.records.decided_by(cycle.cycle_id, judges[0] if judges else None, is_as_chosen=is_as_chosen, made=made)

    def _as_shown(self, wish: PlaceWish, view: PostView, material: _Material | _Ordered) -> Anything:
        """The very post that was shown. How many sources fitted is found by trying, so no place is asked again."""
        place = self.places[wish.place_id]
        for sources in range(len(material.sources), -1, -1):
            post = material.post(wish, place, sources)
            same: list[Anything] = [post]
            if isinstance(post, Post) and post.captions_in_picture is not None:
                # What was shown before a place was told of the captions in the picture is still the same post.
                same.append(post.model_copy(update={"captions_in_picture": None}))
            for one in same:
                if post_digest(one) != view["post_sha256"]:
                    continue
                made = _view(wish, place, one, view["account"])
                if "has_picture" not in view:
                    made.pop("has_picture", None)
                if made == view:
                    return one
        raise NotAsAllowed

    async def _planned(
        self, goal: Goal, cycle: Cycle, wish: PlaceWish, post: Anything, account: str, since: datetime, again: bool
    ) -> Row:
        async def plan() -> Row:
            return await self.ledger.plan(
                goal_id=goal.goal_id,
                cycle_id=cycle.cycle_id,
                place_id=wish.place_id,
                account=account,
                post=post,
                send_at=send_at(wish, since),
            )

        try:
            row = await plan()
            if again and row.state == "refused":
                await self.sender.try_again(row.row_id)
                row = await plan()  # The yes may be for another account by now, and a time of day counts anew.
        except InTheWay as in_the_way:
            raise CannotPost(f"{capital(self.name(wish.place_id))}: {in_the_way}") from None
        return row

    async def standing(self, goal: Goal, cycle_id: str) -> CyclePosts:
        rows = await self._versions(cycle_id)
        order = {wish.place_id: at for at, wish in enumerate(goal.spec.places)}
        return CyclePosts(
            rows=tuple(sorted(rows, key=lambda row: order.get(row.place_id, len(order)))),
            names={row.place_id: self.name(row.place_id) for row in rows},
            zones={wish.place_id: wish.time_zone for wish in goal.spec.places if wish.time_zone},
        )

    async def held_cycles(self) -> list[str]:
        return await self.records.held_cycles()

    async def leave(self, goal_id: str, places: Collection[str], *, who: str) -> set[str]:
        """Do not send what is planned for these places, which the goal has no more. Gives the cycles that it was from."""
        left = [row for row in await self.records.of_goal(goal_id) if row.state == "planned" and row.place_id in places]
        for row in left:
            await self.sender.cancel(row.row_id, by=who)
        return {row.cycle_id for row in left}

    async def renew_addresses(self) -> None:
        """Give posts on this computer their address of now, after a start at another port. Only those are looked at whose
        address is no longer one of the place's."""
        for row in await self.records.live_since(datetime.min.replace(tzinfo=UTC)):
            place = self.places.get(row.place_id)
            if place is None or place.card.outside or row.address is None or place.handle_at(row.address) is not None:
                continue
            await self.sender.look(row.row_id)

    async def tell_of_claims(self) -> int:
        """Tell the owner, once for each post that is there, that it says what somebody turned down or a source
        contradicts by now. Nothing is taken down. Gives how many were told."""
        told = 0
        for row in await self.records.live_with_fallen_claims():
            try:
                told += await self._tell_of_claims_in(row)
            except Exception as error:
                # One post that cannot be looked at keeps none of the others from being told.
                logger.error("Looking at what a post says failed (%s).", type(error).__name__)
        return told

    async def _tell_of_claims_in(self, row: Row) -> bool:
        if self._said is None:
            return False
        doubts = await self._said.of_cycle(row.goal_id, row.cycle_id)
        doubt = next((one for one in doubts if one.why in ("turned_down", "disputed")), None)
        taken = await self.ledger.take(row.row_id, _CALL_SECONDS, to="look") if doubt is not None else None
        if doubt is None or taken is None:
            return False  # nothing to tell, or somebody has it just now and the next round comes to it
        says = (
            f"“{row.post.title}” is on {in_a_sentence(self.name(row.place_id))}, and it says what may not be said any "
            f"more. {_WAYS_ON.split(doubt.says)[0]} It stays there until you take it down: `{TAKE_DOWN}{row.row_id}`."
        )
        is_there = taken.state == "live"
        await self.ledger.save(*once(taken, Notice("post_says_doubtful", says) if is_there else None))
        return is_there

    # --- After a stop

    async def drop_replies(self, workspace_id: str, goal_id: str | None = None, cycle_id: str | None = None) -> int:
        return await self.talk.store.drop_unsent(workspace_id, goal_id, cycle_id)

    async def after_stop(self, workspace_id: str) -> list[LivePost]:
        rows = await self.records.of_workspace(workspace_id, ON_THEIR_WAY_OR_THERE)
        return [self._live_post(row) for row in sorted(rows, key=lambda row: _FIRST.index(row.state))]

    def _live_post(self, row: Row) -> LivePost:
        name = in_a_sentence(self.name(row.place_id))
        said: dict[State, str] = {
            "live": f"“{row.post.title}” is on {name}. It stays there until you take it down.",
            "delivered": f"{capital(name)} has “{row.post.title}” and is working on it. Taking it down is possible.",
            "sending": f"“{row.post.title}” is being sent to {name} just now, and that still goes on. Right before the "
            "post is made it is asked once more whether it may be."
            if row.under_way
            else f"“{row.post.title}” was being sent to {name}. Whether it is there is asked until it is known.{so_far(row)}",
            "removing": f"“{row.post.title}” is being taken down from {name}.",
            "unknown": row.reason or f"It is not known whether “{row.post.title}” is on {name}.",
        }
        commands: dict[State, str] = {
            "live": f"content base post take-down {row.row_id}",
            "delivered": f"content base post take-down {row.row_id}",
            "sending": f"content base post look {row.row_id}",
            "unknown": f"content base post settle {row.row_id} --asked-about {row.sent_at.isoformat()} --there ADDRESS "
            "(or --not-there)" if row.sent_at is not None else f"content base post look {row.row_id}",
        }
        return LivePost(
            post_id=row.row_id,
            cycle_id=row.cycle_id,
            place=self.name(row.place_id),
            title=row.post.title,
            state=row.state,
            address=row.address,
            sentence=said[row.state],
            what_to_do=commands.get(row.state),
        )

    async def left_by(self, goal: Goal, cycle_id: str) -> str:
        """What a stop of this cycle leaves as it is, as sentences; empty when there is nothing."""
        posts = await self.standing(goal, cycle_id)
        return still_there(posts.rows, posts.name)


def _no_talk(ledger: Ledger) -> TalkStore:
    async def nowhere(_: str) -> str:
        return ""

    return InMemoryTalk(ledger if isinstance(ledger, InMemoryLedger) else InMemoryLedger(store_memory.InMemoryBaseStore()), nowhere)


_TAKEN_AWAY: tuple[State, ...] = ("removed", "cancelled")
_FIRST: tuple[State, ...] = ("unknown", "sending", "delivered", "removing", "live")
ON_THEIR_WAY_OR_THERE: tuple[State, ...] = _FIRST


def seen_by(wish: PlaceWish, place: Place) -> WhoCanSee:
    """Nothing is public by default, except on the owner's own page, which nobody outside this machine can reach."""
    return wish.who_can_see or ("only_me" if place.card.outside else "everyone")


def send_at(wish: PlaceWish, since: datetime) -> datetime | None:
    """The next time of day after `since`, or None for at once. Clocks that change that night are taken care of."""
    if wish.at is None or wish.time_zone is None:
        return None
    try:
        return next_start(Timetable("1d", wish.at, wish.time_zone), since, None)
    except ValueError:
        raise CannotPost(f"This computer does not know the time zone {wish.time_zone}.") from None


def _view(wish: PlaceWish, place: Place, post: Anything, account: str) -> PostView:
    shown = kinds.shown(place, post)
    view = PostView(
        place_id=wish.place_id,
        name=place.card.name,
        account=account,
        title=shown.title if isinstance(shown, Shown) else None,
        text=kinds.reads_as(place, post),
        who_can_see=post.who_can_see,
        send_at=when(wish),
        outside=place.card.outside,
        post_sha256=post_digest(post),
    )
    if isinstance(shown, ShownWords) and len(shown.parts) > 1:
        view["parts"] = list(shown.parts)
    if isinstance(post, Post) and place.card.takes_picture:
        view["has_picture"] = post.picture is not None
    return view
