"""What the base's steps ask of posting: the interface, and the shapes that it speaks in."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from salience.base.contracts import Cycle, Goal
from salience.base.holds import Hold, cause_of
from salience.base.payloads import PostSubject
from salience.base.post_words import CyclePosts
from salience.posting.learning import Opening
from salience.posting.ledger import State
from salience.posting.records import KeptChoice
from salience.studio.production import Production

CHECK_AGAIN = "Let it go on to check again."
GOES_ON_BY_ITSELF = "This is looked at every 5 minutes, and once it is mended it goes on by itself."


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
