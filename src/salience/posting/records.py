"""What is remembered about posts beside the ledger's own rows: their numbers over time, and what each video tried or was
planned as.

A reading is kept once for each age and never changed, and so is a choice. How a video did is written down in the same
step as the reading that it comes from, once, because a comparison that was told must not change afterwards.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol

from salience.base.store import EvidencePort
from salience.base.store_memory import InMemoryBaseStore
from salience.intelligence.claims import has_fallen
from salience.posting.contracts import Numbers
from salience.posting.learning import Choice, Form, Opening, Pace
from salience.posting.ledger import PUBLISHING, InMemoryLedger, Row, State
from salience.studio.store import StudioStore

WAS_THERE: tuple[State, ...] = ("live", "removing", "removed")


@dataclass(frozen=True)
class Reading:
    """A post's numbers at one age, or the tries to read them that failed so far."""

    age_hours: int
    read_at: datetime | None = None
    numbers: Numbers | None = None
    failures: int = 0  # in a row, for this age only
    last_failed_at: datetime | None = None


@dataclass(frozen=True)
class KeptChoice:
    """How the video of one cycle opens and at what pace, and how it did."""

    cycle_id: str
    number: int  # of the goal's videos, from 1
    opening: Opening | None  # None when nothing was tried about it
    pace: Pace | None  # None when the goal fixed it, so that nothing was tried
    why: str
    made_at: datetime
    post_id: str | None = None  # the post whose numbers decide; None while nothing counts
    standing: float | None = None
    standing_at: datetime | None = None


@dataclass(frozen=True)
class Planned:
    """What one cycle of a channel makes: about what, in which form, and at which time of day it goes out."""

    about: str  # the channel's field at that time
    topic: str
    is_owners: bool  # whether the topic is in words of the owner's own
    idea_id: str | None
    form: Form
    send_at: str | None
    time_zone: str | None
    why: str


@dataclass(frozen=True)
class KeptPlan:
    """A plan as it was made, and how what came of it did."""

    cycle_id: str
    number: int  # of the channel's cycles, from 1
    plan: Planned
    made_at: datetime
    topics_before: int = 0  # that gave nothing to tell, in this cycle
    made: Form | None = None  # what came of it, once its posts were planned: with one fact a thread is a post
    on_time: bool = True  # False when its post went out at another time than was planned
    post_id: str | None = None  # the post whose numbers decide
    standing: float | None = None
    standing_at: datetime | None = None


MakePlan = Callable[[Sequence[KeptPlan], int], Planned]
# What a choice is about. The rest of it is not kept, since nothing was tried there.
Tries = tuple[Literal["opening", "pace"], ...]
Choose = Callable[[Sequence[KeptChoice], int], Choice]


class PostRecords(Protocol):
    async def of_goal(self, goal_id: str) -> list[Row]:
        """The goal's posts, newest first."""
        ...

    async def of_workspace(self, workspace_id: str, states: Sequence[State]) -> list[Row]:
        """The workspace's posts in these states, newest first."""
        ...

    async def held_cycles(self) -> list[str]:
        """The cycles with posts that are held at the step in which posts are sent."""
        ...

    async def live_since(self, since: datetime) -> list[Row]:
        """Posts that are there, and came there after this moment. Oldest first."""
        ...

    async def between(self, start: datetime, end: datetime) -> list[Row]:
        """Posts that are planned for a time in between, or went live then and are still there."""
        ...

    async def newest(self, most: int) -> list[Row]:
        """Of all goals, newest first."""
        ...

    async def live_with_fallen_claims(self) -> list[Row]:
        """Posts that are there, whose video rests on a claim that was turned down or contradicted by now, and whose
        owner was not told so yet. Oldest first. What it means for the words is for `doubts` to say."""
        ...

    async def readings(self, post_id: str) -> list[Reading]:
        """Every age that was read or tried, youngest first."""
        ...

    async def keep(
        self, post_id: str, age_hours: int, read_at: datetime, numbers: Numbers, standing: float | None = None,
        *, on_time: bool = True,
    ) -> None:
        """Keep a reading, and with it how the video did, and whether its post went out at the time that was planned. What
        is there already stays as it is."""
        ...

    async def failed(self, post_id: str, age_hours: int, at: datetime) -> None:
        """Count one more try for this age that gave no numbers."""
        ...

    async def earlier(self, row: Row, age_hours: int) -> list[Numbers]:
        """The numbers at this age of the goal's posts that were in the same place before this one, oldest first.
        Those that only the owner can see are left out."""
        ...

    async def choose(
        self, goal_id: str, cycle_id: str, choose: Choose, now: datetime, *, tries: Tries = ("opening", "pace")
    ) -> KeptChoice:
        """The choice for a cycle's video, made on the first call and the same ever after."""
        ...

    async def choices(self, goal_id: str) -> list[KeptChoice]:
        """In the order they were made."""
        ...

    async def choice_of(self, cycle_id: str) -> KeptChoice | None: ...

    async def plan(
        self, goal_id: str, cycle_id: str, make: MakePlan, now: datetime, *, topics_before: int = 0
    ) -> KeptPlan:
        """The plan for a cycle of a channel, made on the first call and the same ever after. It is made anew when more
        topics gave nothing than before. `make` gets those of the goal's other cycles."""
        ...

    async def plans(self, goal_id: str) -> list[KeptPlan]:
        """In the order they were made."""
        ...

    async def decided_by(
        self, cycle_id: str, post_id: str | None, *, is_as_chosen: bool = True, made: Form | None = None
    ) -> None:
        """Whose numbers say how what the cycle made did. Changes nothing once that is known. Its plan is judged by them
        in any case, and its choice only when the video turned out as it was chosen. `made`: in which form it is posted."""
        ...

    async def decides(self, row: Row) -> bool:
        """Whether this post's numbers say how what its cycle made did."""
        ...


TAKE_DOWN = "content base post take-down "  # with the post's id: the end of what the owner is told of a fallen claim


def was_told_of_claims(row: Row) -> bool:
    return row.told is not None and f"{TAKE_DOWN}{row.row_id}" in row.told


def seen_only_by_owner(row: Row) -> bool:
    return (row.who_can_see or row.post.who_can_see) == "only_me"


class InMemoryPostRecords:
    """Over the in-memory ledger and base store, whose rows and cycles it reads."""

    def __init__(
        self,
        store: InMemoryBaseStore,
        ledger: InMemoryLedger,
        *,
        evidence: EvidencePort | None = None,
        videos: StudioStore | None = None,
    ) -> None:
        self._evidence, self._videos = evidence, videos
        self._store = store
        self._ledger = ledger
        self._readings: dict[tuple[str, int], Reading] = {}
        self._choices: dict[str, tuple[str, KeptChoice]] = {}  # cycle -> its goal and its choice
        self._plans: dict[str, tuple[str, KeptPlan]] = {}

    def _rows(self) -> list[Row]:
        return list(self._ledger._rows.values())

    async def of_goal(self, goal_id: str) -> list[Row]:
        return [row for row in reversed(self._rows()) if row.goal_id == goal_id]

    async def of_workspace(self, workspace_id: str, states: Sequence[State]) -> list[Row]:
        goals = {goal.goal_id for goal in await self._store.list_goals(workspace_id)}
        return [row for row in reversed(self._rows()) if row.goal_id in goals and row.state in states]

    async def held_cycles(self) -> list[str]:
        ids = dict.fromkeys(row.cycle_id for row in self._rows())
        cycles = [await self._store.get_cycle(cycle_id) for cycle_id in ids]
        return [cycle.cycle_id for cycle in cycles if (cycle.state, cycle.stage) == ("held", PUBLISHING)]

    async def live_since(self, since: datetime) -> list[Row]:
        there = [(row.live_at, row) for row in self._rows() if row.state == "live" and row.live_at is not None]
        return [row for at, row in sorted(there, key=lambda one: one[0]) if at > since]

    async def between(self, start: datetime, end: datetime) -> list[Row]:
        at = {"planned": lambda row: row.send_at, "live": lambda row: row.live_at}
        timed = [(at[row.state](row), row) for row in self._rows() if row.state in at]
        return [row for when, row in timed if when is not None and start <= when < end]

    async def newest(self, most: int) -> list[Row]:
        return self._rows()[::-1][:most]

    async def live_with_fallen_claims(self) -> list[Row]:
        if self._evidence is None or self._videos is None:
            return []
        found = []
        for row in await self.live_since(datetime.min.replace(tzinfo=UTC)):
            production_id = (await self._store.get_cycle(row.cycle_id)).data.get("production_id")
            if production_id is None or was_told_of_claims(row):
                continue
            video = await self._videos.get(production_id)
            claims = await self._evidence.stored_claims(video.workspace_id, video.content_program_id, video.claim_ids)
            if any(
                has_fallen(claim["verification_status"], (claim["provenance"].get("proof") or {}).get("label"))
                for claim in claims.values()
            ):
                found.append(row)
        return found

    async def readings(self, post_id: str) -> list[Reading]:
        mine = [reading for (post, _), reading in self._readings.items() if post == post_id]
        return sorted(mine, key=lambda reading: reading.age_hours)

    async def keep(
        self, post_id: str, age_hours: int, read_at: datetime, numbers: Numbers, standing: float | None = None,
        *, on_time: bool = True,
    ) -> None:
        before = self._readings.get((post_id, age_hours), Reading(age_hours))
        if before.numbers is not None:
            return
        self._readings[post_id, age_hours] = replace(before, read_at=read_at, numbers=numbers)
        for cycle_id, (goal_id, choice) in self._choices.items():
            if standing is not None and choice.post_id == post_id and choice.standing_at is None:
                self._choices[cycle_id] = goal_id, replace(choice, standing=standing, standing_at=read_at)
        for cycle_id, (goal_id, plan) in self._plans.items():
            if standing is not None and plan.post_id == post_id and plan.standing_at is None:
                self._plans[cycle_id] = goal_id, replace(plan, standing=standing, standing_at=read_at, on_time=on_time)

    async def failed(self, post_id: str, age_hours: int, at: datetime) -> None:
        before = self._readings.get((post_id, age_hours), Reading(age_hours))
        if before.numbers is None:
            self._readings[post_id, age_hours] = replace(before, failures=before.failures + 1, last_failed_at=at)

    async def earlier(self, row: Row, age_hours: int) -> list[Numbers]:
        found = [
            (other.live_at, reading.numbers)
            for other in self._rows()
            if (other.goal_id, other.place_id) == (row.goal_id, row.place_id)
            and other.live_at is not None
            and row.live_at is not None
            and other.live_at < row.live_at
            and other.state in WAS_THERE
            and not seen_only_by_owner(other)
            and (reading := self._readings.get((other.row_id, age_hours))) is not None
            and reading.numbers is not None
        ]
        return [numbers for _, numbers in sorted(found, key=lambda one: one[0])]

    async def choose(
        self, goal_id: str, cycle_id: str, choose: Choose, now: datetime, *, tries: Tries = ("opening", "pace")
    ) -> KeptChoice:
        if cycle_id not in self._choices:
            history = [choice for goal, choice in self._choices.values() if goal == goal_id]
            number = len(history) + 1
            made = choose(history, number)
            opening = made.opening if "opening" in tries else None
            pace = made.pace if "pace" in tries else None
            self._choices[cycle_id] = goal_id, KeptChoice(cycle_id, number, opening, pace, made.why, now)
        return self._choices[cycle_id][1]

    async def choices(self, goal_id: str) -> list[KeptChoice]:
        return [choice for goal, choice in self._choices.values() if goal == goal_id]

    async def choice_of(self, cycle_id: str) -> KeptChoice | None:
        return self._choices[cycle_id][1] if cycle_id in self._choices else None

    async def plan(
        self, goal_id: str, cycle_id: str, make: MakePlan, now: datetime, *, topics_before: int = 0
    ) -> KeptPlan:
        _, there = self._plans.get(cycle_id, ("", None))
        if there is None or there.topics_before < topics_before:
            history = [plan for plan in await self.plans(goal_id) if plan.cycle_id != cycle_id]
            number = len(history) + 1 if there is None else there.number
            made = KeptPlan(cycle_id, number, make(history, number), now, topics_before)
            self._plans[cycle_id] = goal_id, made
        return self._plans[cycle_id][1]

    async def plans(self, goal_id: str) -> list[KeptPlan]:
        return sorted((plan for goal, plan in self._plans.values() if goal == goal_id), key=lambda one: one.number)

    async def decided_by(
        self, cycle_id: str, post_id: str | None, *, is_as_chosen: bool = True, made: Form | None = None
    ) -> None:
        goal_id, choice = self._choices.get(cycle_id, ("", None))
        if choice is not None and choice.standing_at is None:
            self._choices[cycle_id] = goal_id, replace(choice, post_id=post_id if is_as_chosen else None)
        goal_id, plan = self._plans.get(cycle_id, ("", None))
        if plan is not None and plan.standing_at is None:
            self._plans[cycle_id] = goal_id, replace(plan, post_id=post_id, made=made)

    async def decides(self, row: Row) -> bool:
        kept = [kept[row.cycle_id][1] for kept in (self._choices, self._plans) if row.cycle_id in kept]
        return any(one.post_id == row.row_id for one in kept)
