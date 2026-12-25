"""Where videos, their takes and their changes are kept: what every store promises, and one that lives in memory.

The steps of a take are the heart of it. A tool is started outside the database, so a worker can die between any two
of them. What the next worker finds tells it what it may do:

- no take: nothing was started and no money is held. Claim it.
- `starting`: `claim_take` went through. While `made_at` is younger than a start may take, another worker may still be
  at it, so wait. After that call `start_begun`, and start it with the same `take_id`, `order` and `option`. When
  `start_begun` refuses, the tool may have heard of it and could make it twice: call `take_outcome_unknown`.
- `working`: `job_started` went through. Look at the job by its number: from now on only that job can end the take, or
  be the one that is lost. When its service has lost it, the same key may be asked for again if `start_begun` allows it.
- `unknown`: only a job number that turns up, or a person, can say more.
- anything else: it has ended, and its money is settled.
"""

from __future__ import annotations

import copy
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from salience.base.store import Conflict, NotFound, utcnow
from salience.studio.contracts import Check, Option, Order, Sentence, Sha256, Source, ToolCard, WordTime
from salience.studio.library import Shelf, finished_of, made_of
from salience.studio.money import (
    NO_BUDGET,
    InMemoryTakeMoney,
    NotEnoughLeft,
    TakeMoney,
    require_approved,
    require_going,
    require_nobody_missing,
    with_charge,
)
from salience.studio.production import (
    Change,
    ChangeRecord,
    ChangeRefused,
    Piece,
    Production,
    Render,
    SettleUnknown,
    Take,
    TakeState,
    apply,
    recipe,
)

_REASON_LIMIT = 400  # as `contracts.Sentence`
CHANGED_MEANWHILE = "The video was changed in the meantime. Look at it again before you change it."


Again = Literal["now", "later", "never"] | None


class CannotRead(RuntimeError):
    """A stored document is not one that this version knows. `str()` is a sentence for a person."""


class Ending(BaseModel):
    """How a take ended, and what was found out about its file.

    `ready` passed its checks, and `refused` did not: both have a kept file. `cancelled` is only for a job that will
    not finish any more. One that was merely asked to stop is still `working`, and is looked at until it ends.
    `charged_micros` is what the tool said. None means that it did not say, and then the held price counts. So a job
    that certainly cost nothing, such as one that was cancelled, needs a 0 here.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    state: Literal["ready", "refused", "failed", "cancelled"]
    charged_micros: int | None = Field(ge=0)
    file_sha256: Sha256 | None = None
    seconds: float | None = Field(default=None, ge=0)
    start_seconds: float = Field(default=0, ge=0)
    focus: tuple[float, float] | None = None
    pieces: tuple[Piece, ...] = ()
    words: tuple[WordTime, ...] = ()
    source: Source | None = None  # when it differs from the option's
    checks: tuple[Check, ...] = ()
    reason: Sentence | None = None
    again: Again = None  # as the job said, after a failure

    @model_validator(mode="after")
    def says_enough(self) -> Ending:
        if self.state in ("ready", "refused") and self.file_sha256 is None:
            raise ValueError("a take that was made has a file")
        if self.state == "failed" and self.reason is None:
            raise ValueError("a failed take says why")
        return self


class StudioStore(Protocol):
    """Every call is one transaction. Raises NotFound for an id that is not there.

    Each step of a take is safe to repeat: when it has already happened, the take comes back as it is. Only
    `start_begun` counts every time.
    """

    async def create(self, production: Production) -> Production:
        """Keep a new production as revision 1. One whose id is already there comes back as it is stored."""
        ...

    async def get(self, production_id: str) -> Production: ...

    async def save(self, production: Production) -> Production:
        """Keep what the maker wrote, as a new revision. Raises Conflict when `production` is not the newest one.

        Its workspace, its program and its progress are not written. Raises ValueError for a cycle or budget that is
        not there or not its own.
        """
        ...

    async def progress(self, production_id: str, doing: str) -> None:
        """Say what is being done now, as a sentence. This makes no revision."""
        ...

    async def change(
        self, production_id: str, *, expected_revision: int, changes: Sequence[Change], changed_by: str
    ) -> Production:
        """Make a person's changes, all or none. Each makes a revision and is recorded. What the video was said to be
        doing is taken away, since it was about the video as it was.

        Raises Conflict when the video was changed since `expected_revision`, and ChangeRefused with a sentence.
        """
        ...

    async def changes(self, production_id: str) -> tuple[ChangeRecord, ...]:
        """Every change, oldest first."""
        ...

    async def takes(self, production_id: str) -> tuple[Take, ...]:
        """Every take, in the order they were claimed."""
        ...

    async def films(self, limit: int = 60) -> tuple[Take, ...]:
        """The newest take of each file with a source that any video has, the newest first. They are public, so it does not
        matter for whom one was fetched."""
        ...

    async def shelf(self) -> Shelf:
        """What the library lists, of all videos: every take that passed its checks but speech, and the newest finished
        file of each video."""
        ...

    async def claim_take(
        self,
        production_id: str,
        part: str,
        recipe: str,
        *,
        try_number: int,
        card: ToolCard,
        order: Order,
        option: Option,
        run_job_id: str | None = None,
        most_micros: int | None = None,
        instead_of: str | None = None,
    ) -> tuple[Take, bool]:
        """Win the right to start one try at a part, and hold its price. True only for the one who may start it.

        `try_number` is one more than the takes the caller has seen for this part and recipe. When that try was
        already claimed, or another one is unfinished, that take comes back with False. `run_job_id` is the canonical
        job of the run, which a tool that is not free needs. `most_micros` is the most that all takes of the video may
        cost together, as somebody said yes to; None for no limit but its budget. `instead_of` says why the tools that
        come before this one did not make it. Raises Conflict when the recipe is no longer the part's, and
        NotEnoughLeft, also when the run is dry, and for a free tool too when it is over. Then nothing was written. A
        claim that is cancelled before it answers is given back, unless the whole program ends first.
        """
        ...

    async def give_up(self, production_id: str, part: str, run_job_id: str) -> None:
        """Note that this shot cannot be made in this run. From then on `claim_take` pays for no other part of it, and
        raises OthersMissing. This makes no revision, and a claim comes either wholly before it or after it."""
        ...

    async def made_after_all(self, production_id: str, part: str, run_job_id: str) -> None:
        """Take back that this shot was given up in this run. It keeps no other part from being paid for any more."""
        ...

    async def given_up(self, production_id: str, run_job_id: str) -> frozenset[str]:
        """The parts that were given up in this run."""
        ...

    async def keep_preview(self, production_id: str, revision: int, file_sha256: str) -> None:
        """Note which file is the first look at this revision of the video. This makes no revision, every change of what
        is wanted forgets it, and nothing is noted when there was one meanwhile."""
        ...

    async def preview(self, production_id: str) -> str | None:
        """The hash of that file, if there is one."""
        ...

    async def job_started(self, take_id: str, job_id: str) -> Take:
        """The tool answered a start with a job that is working or done. From now on the job is only looked at.

        A start that is answered with a failed or cancelled job was refused: that is for `take_start_refused`.

        A number that turns up for an `unknown` take takes the place of an older one. Otherwise raises Conflict for a
        second number, and for a take that has ended: then there is a job that nobody follows.
        """
        ...

    async def start_begun(self, take_id: str) -> Take:
        """Count a start, right before every call of the tool's `start`, the first one included.

        Raises Conflict when the tool must not be called: the take has ended or is `unknown`, or a start of it was
        already begun and its paid tool could make it twice. So of all workers only one ever starts such a take.
        """
        ...

    async def take_not_started(self, take_id: str, reason: str) -> Take:
        """The tool was never called for it, so it is cancelled and its money given back. Raises Conflict when a start
        was begun."""
        ...

    async def take_start_refused(
        self, take_id: str, reason: str, *, charged_micros: int | None = 0, again: Again = None
    ) -> Take:
        """The start that the caller had just begun came to nothing: the tool said that it certainly did not happen, or
        answered it with a failed or cancelled job. `charged_micros` is what that job cost; None when it did not say.
        `again` is what it said about trying once more.

        If it was the only one ever begun, the take has failed and its money is settled. Otherwise another one may have
        been accepted, so a paid take becomes `unknown`. A take that has a job number stays as it is: another start was
        accepted, and its job goes on. To ask the tool once more, begin another start first.
        """
        ...

    async def take_outcome_unknown(self, take_id: str, reason: str, *, job_id: str | None = None) -> Take:
        """Nobody can tell whether it ran. Its money stays held, and no other try can be claimed.

        Without `job_id` this is about a start, and a take that has got a job number since stays as it is. With it, it
        is about a job that its service has lost, and changes nothing when the take follows another one.
        """
        ...

    async def take_ended(self, take_id: str, ending: Ending, *, job_id: str | None = None) -> Take:
        """Its job ended this way. The charge replaces the hold. The first ending that is told is the one that counts.

        `job_id` names the job that ended. When the take follows another one, nothing changes, and it comes back
        unfinished. Without a name it is taken for the take's own job only while no second start was begun. Raises
        Conflict when that is not so, and for a take that has no job number yet. Only a free take can be given up as
        `failed` or `cancelled` before it has one.
        """
        ...

    async def left_micros(self, production_id: str) -> int:
        """What the video can still spend; 0 without a budget."""
        ...

    async def add_render(
        self,
        production: Production,
        *,
        file_sha256: str,
        seconds: float,
        takes: Mapping[str, str],
        captions_sha256: str | None = None,
        credits: Sequence[str] = (),
    ) -> Render:
        """Keep a finished file of this revision. The same file again gives back the one that is there."""
        ...

    async def render_checked(self, render_id: str, checks: Sequence[Check]) -> Render: ...

    async def renders(self, production_id: str) -> tuple[Render, ...]:
        """Every finished file, oldest first."""
        ...


# --- What both stores share


def read_as[Kind: BaseModel](kind: type[Kind], document: Mapping[str, Any]) -> Kind:
    """A stored document as the type it was stored from. Raises CannotRead."""
    name, _, known = str(kind.model_fields["contract_version"].default).partition("@v")
    said, _, version = str(document.get("contract_version")).partition("@v")
    if said == name and version.isdecimal() and int(version) > int(known):
        raise CannotRead("This was saved by a newer version of the program, so this version cannot read it.")
    try:
        return kind.model_validate(document)
    except ValidationError:
        # The error quotes what was saved, so it is not chained.
        raise CannotRead("What was saved is damaged, so it cannot be read.") from None


def new_take(
    production: Production,
    part: str,
    wanted: str,
    *,
    try_number: int,
    card: ToolCard,
    order: Order,
    option: Option,
    run_job_id: str | None,
    instead_of: str | None,
    made_at: datetime,
) -> Take:
    """The take a claim would write, or why it may not be written."""
    if option.price_micros is None or (card.free and option.price_micros > 0):
        raise ValueError("a paid option needs a price, and a free tool cannot have one")
    try:
        current = recipe(production, part)
    except KeyError:
        current = None
    if current != wanted:
        raise Conflict("The video was changed in the meantime, so this is no longer what is wanted.")
    if not card.free:
        if production.budget_id is None:
            raise NotEnoughLeft(NO_BUDGET)
        if run_job_id is None:
            raise ValueError("a paid take needs the job of the run that starts it")
    return Take(
        take_id=str(uuid4()),
        production_id=production.production_id,
        part=part,
        recipe=wanted,
        try_number=try_number,
        tool_id=card.tool_id,
        tool_version=card.version,
        tool_name=card.name,
        order=order,
        option=option,
        budget_id=None if card.free else production.budget_id,
        run_job_id=run_job_id,
        same_key_same_job=card.same_key_same_job,
        state="starting",
        price_micros=option.price_micros,
        source=option.source,
        instead_of=_told(instead_of or ""),
        made_at=made_at,
    )


def make_changes(
    production: Production,
    changes: Sequence[Change],
    takes: Sequence[Take],
    settle: Callable[[SettleUnknown], Take],
) -> list[Production]:
    """The production after each change in turn, the next one built on the one before."""
    if not changes:
        raise ChangeRefused("There is nothing to change.")
    made: list[Production] = []
    for change in changes:
        production = apply(production, change, takes)
        if isinstance(change, SettleUnknown):
            told = settle(change)
            takes = [told if take.take_id == told.take_id else take for take in takes]
        made.append(production.model_copy(update={"revision": production.revision + 1}))
        production = made[-1]
    return made


Step = Callable[[Take, TakeMoney], Take]


def settle_unknown(change: SettleUnknown) -> Step:
    """What a person says became of a take whose outcome was unknown."""

    def step(take: Take, money: TakeMoney) -> Take:
        if take.state != "unknown":
            raise ChangeRefused("What became of that take is already known.")
        if change.charged_micros is None:
            return _ended(_given_back(take, money), "failed", "It did not run.")
        return _ended(_settled(take, change.charged_micros, money), "failed", "It ran, but its result was lost.")

    return step


def _ended(take: Take, state: TakeState, reason: str) -> Take:
    return take.model_copy(update={"state": state, "reason": _told(reason)})


def storable(text: str) -> str:
    """The text without what a database cannot keep: a zero character, and half of a letter, which is what is left when
    a service cuts its message in the middle of an emoji."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode()


def _told(reason: str) -> str | None:
    """A tool's reason as a take can hold it. What became of the take must be kept however long the reason is."""
    reason = storable(reason).strip()
    return (reason if len(reason) <= _REASON_LIMIT else f"{reason[: _REASON_LIMIT - 1]}…") or None


def _lost(take: Take, reason: str, money: TakeMoney) -> Take:
    """An unfinished take of which nobody can tell whether it ran. The first reason stays."""
    if take.state == "unknown":
        return take
    if take.paid:
        money.keep_unknown(take)
    return _ended(take, "unknown", reason)


def _settled(take: Take, micros: int | None, money: TakeMoney) -> Take:
    return money.settle(take, micros) if take.paid else with_charge(take, micros)


def _given_back(take: Take, money: TakeMoney) -> Take:
    return money.give_back(take) if take.paid else with_charge(take, 0)


class TakeSteps(ABC):
    """The steps of a take, the same in every store. A store only says how one step is made in one transaction."""

    @abstractmethod
    async def _step(self, take_id: str, step: Step) -> Take:
        """Give the newest state of a take to `step`, alone, and keep what it returns."""

    async def job_started(self, take_id: str, job_id: str) -> Take:
        job_id = storable(job_id)

        def step(take: Take, money: TakeMoney) -> Take:
            if take.job_id == job_id and take.state != "unknown":
                return take
            if not take.unfinished:
                raise Conflict("This part had already ended when a job for it was reported.")
            if take.state != "unknown" and take.job_id not in (None, job_id):
                raise Conflict("Another job is already making this part.")
            return take.model_copy(update={"state": "working", "job_id": job_id, "reason": None})

        return await self._step(take_id, step)

    async def start_begun(self, take_id: str) -> Take:
        def step(take: Take, money: TakeMoney) -> Take:
            if not take.unfinished:
                raise Conflict("This part has already ended, so nothing is started for it.")
            if take.state == "unknown":
                raise Conflict("It is not known whether this part was started, so it is not started again.")
            if take.starts_begun and take.paid and not take.same_key_same_job:
                raise Conflict("This part was already started once, and starting it again could be paid for twice.")
            return take.model_copy(update={"starts_begun": take.starts_begun + 1})

        return await self._step(take_id, step)

    async def take_not_started(self, take_id: str, reason: str) -> Take:
        def step(take: Take, money: TakeMoney) -> Take:
            if not take.unfinished:
                return take
            if take.starts_begun or take.job_id is not None:
                raise Conflict("A start of this part was begun, so it may have happened.")
            return _ended(_given_back(take, money), "cancelled", reason)

        return await self._step(take_id, step)

    async def take_start_refused(
        self, take_id: str, reason: str, *, charged_micros: int | None = 0, again: Again = None
    ) -> Take:
        def step(take: Take, money: TakeMoney) -> Take:
            if not take.starts_begun:
                raise ValueError("a start is counted with start_begun before the tool is called")
            if not take.unfinished or take.job_id is not None:
                return take
            # The caller's own start is counted, so with a count of one there was no other that could have happened.
            if take.paid and take.starts_begun > 1:
                return _lost(take, reason, money)
            nothing = charged_micros == 0
            settled = _given_back(take, money) if nothing else _settled(take, charged_micros, money)
            return _ended(settled, "failed", reason).model_copy(update={"again": again})

        return await self._step(take_id, step)

    async def take_outcome_unknown(self, take_id: str, reason: str, *, job_id: str | None = None) -> Take:
        lost = None if job_id is None else storable(job_id)

        def step(take: Take, money: TakeMoney) -> Take:
            return _lost(take, reason, money) if take.unfinished and take.job_id == lost else take

        return await self._step(take_id, step)

    async def take_ended(self, take_id: str, ending: Ending, *, job_id: str | None = None) -> Take:
        ended = None if job_id is None else storable(job_id)

        def step(take: Take, money: TakeMoney) -> Take:
            if not take.unfinished:
                return take
            if take.job_id is None:
                given_up = ended is None and not take.paid and ending.state in ("failed", "cancelled")
                if not given_up:
                    raise Conflict("No job of this part is known yet, so none can have ended.")
            elif ended is None and take.starts_begun > 1:
                raise Conflict("This part was started more than once, so it has to be said which job ended.")
            elif ended not in (None, take.job_id):
                return take
            found = {name: getattr(ending, name) for name in Ending.model_fields if name != "charged_micros"}
            found["source"] = ending.source or take.source
            return _settled(take, ending.charged_micros, money).model_copy(update=found)

        return await self._step(take_id, step)


# --- In memory


class InMemoryStudioStore(TakeSteps):
    """Keeps everything until the program ends. `money.limits` holds the budgets by id."""

    def __init__(
        self, *, money: InMemoryTakeMoney | None = None, clock: Callable[[], datetime] = utcnow
    ) -> None:
        self.money = money or InMemoryTakeMoney()
        self._clock = clock
        self._productions: dict[str, Production] = {}
        self._changes: dict[str, list[ChangeRecord]] = {}
        self._takes: dict[str, Take] = {}
        self._renders: dict[str, Render] = {}
        self._given_up: dict[tuple[str, str], set[str]] = {}
        self._previews: dict[str, tuple[int, str]] = {}  # the revision that it is of, and its file

    def _get(self, production_id: str) -> Production:
        try:
            return self._productions[production_id]
        except KeyError:
            raise NotFound(production_id) from None

    async def create(self, production: Production) -> Production:
        new = production.model_copy(update={"revision": 1, "doing": "", "progress_at": None})
        return self._productions.setdefault(production.production_id, new)

    async def get(self, production_id: str) -> Production:
        return self._get(production_id)

    async def save(self, production: Production) -> Production:
        stored = self._get(production.production_id)
        if stored.revision != production.revision:
            raise Conflict(CHANGED_MEANWHILE)
        kept = ("workspace_id", "content_program_id", "doing", "progress_at")
        new = {name: getattr(stored, name) for name in kept} | {"revision": stored.revision + 1}
        self._productions[production.production_id] = saved = production.model_copy(update=new)
        return saved

    async def progress(self, production_id: str, doing: str) -> None:
        new = {"doing": doing, "progress_at": self._clock()}
        self._productions[production_id] = self._get(production_id).model_copy(update=new)

    async def change(
        self, production_id: str, *, expected_revision: int, changes: Sequence[Change], changed_by: str
    ) -> Production:
        production = self._get(production_id).model_copy(update={"doing": ""})
        if production.revision != expected_revision:
            raise Conflict(CHANGED_MEANWHILE)
        takes, money = dict(self._takes), copy.deepcopy(vars(self.money))
        try:
            made = make_changes(
                production,
                changes,
                await self.takes(production_id),
                lambda change: self._step_now(change.take_id, settle_unknown(change)),
            )
        except BaseException:
            self._takes = takes
            vars(self.money).update(money)
            raise
        for change, after in zip(changes, made, strict=True):
            self._changes.setdefault(production_id, []).append(
                ChangeRecord(
                    production_id=production_id,
                    revision=after.revision,
                    change=change,
                    changed_by=changed_by,
                    changed_at=self._clock(),
                )
            )
        self._productions[production_id] = made[-1]
        return made[-1]

    async def changes(self, production_id: str) -> tuple[ChangeRecord, ...]:
        self._get(production_id)
        return tuple(self._changes.get(production_id, ()))

    async def takes(self, production_id: str) -> tuple[Take, ...]:
        self._get(production_id)
        return tuple(take for take in self._takes.values() if take.production_id == production_id)

    async def films(self, limit: int = 60) -> tuple[Take, ...]:
        found: dict[str, Take] = {}
        for take in reversed(self._takes.values()):
            if take.source is not None and take.file_sha256 is not None:
                found.setdefault(take.file_sha256, take)
        return tuple(found.values())[:limit]

    async def shelf(self) -> Shelf:
        newest = {render.production_id: render for render in self._renders.values()}
        return Shelf(
            made=tuple(made for take in self._takes.values() if (made := made_of(take)) is not None),
            videos=tuple(finished_of(self._productions[of], render) for of, render in newest.items()),
        )

    async def claim_take(
        self,
        production_id: str,
        part: str,
        recipe: str,
        *,
        try_number: int,
        card: ToolCard,
        order: Order,
        option: Option,
        run_job_id: str | None = None,
        most_micros: int | None = None,
        instead_of: str | None = None,
    ) -> tuple[Take, bool]:
        # No await in here, so two claims cannot come between each other.
        take = new_take(
            self._get(production_id),
            part,
            recipe,
            try_number=try_number,
            card=card,
            order=order,
            option=option,
            run_job_id=run_job_id,
            instead_of=instead_of,
            made_at=self._clock(),
        )
        tries = [
            other
            for other in self._takes.values()
            if (other.production_id, other.part, other.recipe) == (production_id, part, recipe)
        ]
        for other in tries:
            if other.unfinished or (other.try_number == try_number and not any(one.unfinished for one in tries)):
                return other, False
        require_going(is_over=run_job_id in self.money.over_runs, is_dry=False)
        if take.paid:
            require_nobody_missing(part, self._given_up.get((production_id, take.run_job_id or ""), ()))
            if most_micros is not None:
                others = [other for other in self._takes.values() if other.production_id == production_id]
                require_approved(take.price_micros, others, most_micros)
            self.money.hold(take, take.price_micros)
        self._takes[take.take_id] = take
        return take, True

    async def give_up(self, production_id: str, part: str, run_job_id: str) -> None:
        self._get(production_id)
        self._given_up.setdefault((production_id, run_job_id), set()).add(part)

    async def made_after_all(self, production_id: str, part: str, run_job_id: str) -> None:
        self._get(production_id)
        self._given_up.get((production_id, run_job_id), set()).discard(part)

    async def given_up(self, production_id: str, run_job_id: str) -> frozenset[str]:
        self._get(production_id)
        return frozenset(self._given_up.get((production_id, run_job_id), ()))

    async def keep_preview(self, production_id: str, revision: int, file_sha256: str) -> None:
        if self._get(production_id).revision == revision:
            self._previews[production_id] = (revision, file_sha256)

    async def preview(self, production_id: str) -> str | None:
        revision, file_sha256 = self._previews.get(production_id, (0, None))
        return file_sha256 if revision == self._get(production_id).revision else None

    async def _step(self, take_id: str, step: Step) -> Take:
        return self._step_now(take_id, step)

    def _step_now(self, take_id: str, step: Step) -> Take:
        if take_id not in self._takes:
            raise NotFound(take_id)
        self._takes[take_id] = after = step(self._takes[take_id], self.money)
        return after

    async def left_micros(self, production_id: str) -> int:
        budget_id = self._get(production_id).budget_id
        return 0 if budget_id is None else self.money.left(budget_id) or 0

    async def add_render(
        self,
        production: Production,
        *,
        file_sha256: str,
        seconds: float,
        takes: Mapping[str, str],
        captions_sha256: str | None = None,
        credits: Sequence[str] = (),
    ) -> Render:
        self._get(production.production_id)
        new = Render(
            render_id=str(uuid4()),
            production_id=production.production_id,
            revision=production.revision,
            file_sha256=file_sha256,
            seconds=seconds,
            takes=dict(takes),
            captions_sha256=captions_sha256,
            credits=tuple(credits),
            made_at=self._clock(),
        )
        for render in self._renders.values():
            if (render.production_id, render.revision, render.file_sha256) == (
                new.production_id,
                new.revision,
                new.file_sha256,
            ):
                return render
        self._renders[new.render_id] = new
        return new

    async def render_checked(self, render_id: str, checks: Sequence[Check]) -> Render:
        if render_id not in self._renders:
            raise NotFound(render_id)
        self._renders[render_id] = after = self._renders[render_id].model_copy(update={"checks": tuple(checks)})
        return after

    async def renders(self, production_id: str) -> tuple[Render, ...]:
        self._get(production_id)
        return tuple(render for render in self._renders.values() if render.production_id == production_id)
