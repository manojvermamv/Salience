"""What every step of making a video works with: the store, the tools, FFmpeg and a folder, and how to ask a tool that
answers for free.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import uuid4
from weakref import WeakValueDictionary

from salience.shared.clock import utcnow
from salience.shared.wording import dollars
from salience.studio.approval import Approval
from salience.studio.contracts import Ability, Job, Option, Order, Tool, ToolBroken, ToolCard
from salience.studio.edit.ffmpeg import Media
from salience.studio.files import StudioFiles
from salience.studio.money import DRY_RUN, NOT_APPROVED, spent_micros
from salience.studio.own_words import BriefClaim
from salience.studio.production import Production, Take, VideoSettings, is_unchanged
from salience.studio.pulse import Pulse, heard_by
from salience.studio.router import Choice, PassedOver, Router, ToolRests, ToolRules
from salience.studio.slides import SlideDrawer
from salience.studio.store import StudioStore
from salience.studio.toolbox import Toolbox
from salience.told import Conflict

_LONGEST_START_SECONDS = 600.0
_START_ROOM_SECONDS = 15.0  # a tool's own limit comes first, since it can say more
_LEFT_OVER_SECONDS = 86_400  # no step is ever a day long
_ASKED_AT_MOST = 2
_LONGEST_TURN_SECONDS = 1800.0  # to wait for others that ask the eye, who are watched by pulses of their own
_WORK_SECONDS = 60.0  # of a step's time that no wait may use up
_CANCEL_SECONDS = 60.0
# How long to wait for a tool that is busy or resting, and how often.
_BUSY_PAUSES = (15.0, 30.0, 60.0, 60.0, 60.0)
CAN: dict[Ability, str] = {
    "shot": "make shots",
    "voice": "speak",
    "music": "find or make music",
    "titles": "letter captions",
    "motion": "move lettering",
    "eye": "look at pictures",
    "ear": "write down what is said",
    "writer": "write",
}

logger = logging.getLogger(__name__)


CHANGED = (
    "The video was changed while it was being made, so this was stopped. "
    "Start it again to make what is wanted now."
)


class Held(RuntimeError):
    """The video cannot go on until somebody changes something. `str()` is a sentence for a person."""


class NotMade(Held):
    """One part of the video cannot be made as it is wished for. That says nothing of the others, so they are made all
    the same. `asks` when only a person's word is missing."""

    def __init__(self, says: str, *, asks: bool = False) -> None:
        super().__init__(says)
        self.asks = asks


class WaitsForOthers(NotMade):
    """It could only be paid for, and nothing is while another shot is missing."""


class Trouble(RuntimeError):
    """Something broke on the way, and trying again may help. `str()` is a sentence for a person."""


class SaysNo(Trouble):
    """A tool was asked and cannot do this one thing. Asking the same again gives the same answer."""


class BriefClaims(Protocol):
    async def of(self, video: Production) -> tuple[BriefClaim, ...]:
        """The checked claims of the video's brief, in the brief's order. `said_by` is set only where a line that uses
        the claim has to say who says it."""
        ...

    async def under(self, video: Production) -> Mapping[str, Mapping[str, Any]]:
        """The claims of the brief that the video's lines rest on, by their ids, as they are stored now, whether they may
        still be said or not."""
        ...


@dataclass(frozen=True)
class Waits:
    """How long the maker waits for tools. Tests make it short."""

    look_first: float = 1.0
    look_at_most: float = 10.0
    no_answer: float = 120.0  # how long a service may say nothing of an old job before that is given up
    # Before each further start with the same key, after an answer was lost.
    start_again: tuple[float, ...] = (20.0, 60.0, 120.0)
    busy: tuple[float, ...] = _BUSY_PAUSES
    # For a tool on this machine that has too much to do: another program can keep the machine busy for a while.
    busy_here: tuple[float, ...] = (15.0, 30.0, 60.0, 120.0, 300.0, 300.0)
    file: tuple[float, ...] = (0.2, 1.0, 3.0, 10.0)  # for a file that another worker's tool is still writing


@dataclass(frozen=True)
class Bench:
    """One for as long as the worker runs, since it knows what this process is doing with each take."""

    store: StudioStore
    files: StudioFiles
    toolbox: Toolbox
    router: Router
    rests: ToolRests
    media: Media
    claims: BriefClaims
    folder: Path  # for work in progress and kept cuts; never for the only copy of anything
    clock: Callable[[], datetime] = utcnow  # wall time, as the store's times are
    waits: Waits = Waits()
    slides: SlideDrawer | None = None  # what draws slides; None where nothing here can
    # By take, so that no two in this process follow one at once. They go with the last one who needs them.
    locks: WeakValueDictionary[str, asyncio.Lock] = field(default_factory=WeakValueDictionary)
    eye: asyncio.Lock = field(default_factory=asyncio.Lock)  # held while the eye is asked something
    # Footage that a shot has picked and not claimed yet: by production, which part has which item.
    picked: dict[str, dict[str, str]] = field(default_factory=dict)
    # When the first shot of a video was begun in a run, by both, on the clock of `time.monotonic`.
    began: dict[tuple[str, str | None], float] = field(default_factory=dict)


@dataclass
class Step:
    """One step of making one video, and what its run may do."""

    bench: Bench
    production_id: str
    pulse: Pulse = field(default_factory=Pulse)
    run_job_id: str | None = None  # the canonical job of the run, which paid takes are booked on
    revision: int | None = None  # the one that the run works on; None for whatever there is
    is_planning: bool = False  # only then does the run change the video itself
    is_dry: bool = False  # nothing is paid for in a dry run
    approval: Approval | None = None  # what somebody said yes to; None for no limit but the budget
    a_person_decides: bool = False  # whether somebody is there to look at what no tool can judge
    may_ask_anew: int | None = None  # pictures that nobody was asked about yet; None for no limit but the others
    looked: dict[str, int] = field(default_factory=dict)  # how many pictures of films were looked at for a part
    ends: float | None = None  # when its time is over, by `time.monotonic`; None for no limit
    footage_ends: float | None = None  # and when no more footage is looked at, since something else can be shown
    pictures_end: float | None = None  # and no more pictures

    @cached_property
    def media(self) -> Media:
        return heard_by(self.bench.media, self.pulse)

    @property
    def store(self) -> StudioStore:
        return self.bench.store

    async def video(self) -> Production:
        """The video as this run may work on it. Raises Held when a person has changed it since."""
        video = await self.store.get(self.production_id)
        if self.revision is not None and video.revision != self.revision:
            changes = await self.store.changes(self.production_id) if self.is_planning else ()
            # What no person changed was saved by an earlier try of this very step.
            if not self.is_planning or any(change.revision > self.revision for change in changes):
                raise Held(video.about(CHANGED))
            self.revision = video.revision
        return video

    async def save(self, video: Production) -> Production:
        """Keep what the plan needs, as a new revision that this run goes on with. Without a change there is none."""
        if is_unchanged(video, there := await self.video()):
            return there
        try:
            # Copies are not validated, so what goes into the store is.
            saved = await self.store.save(Production.model_validate(video.model_dump()))
        except Conflict:
            raise Held(video.about(CHANGED)) from None
        if self.revision is not None:
            self.revision = saved.revision
        return saved

    async def pays_no_more(self, part: str) -> bool:
        """Whether nothing more is paid for this part, since another one could not be made in this run. That saves
        planning what the store would refuse: it asks the same again when the money is claimed."""
        if self.run_job_id is None:
            return False
        return bool(await self.store.given_up(self.production_id, self.run_job_id) - {part})

    async def give_up(self, part: str) -> None:
        if self.run_job_id is not None:
            await self.store.give_up(self.production_id, part, self.run_job_id)

    async def made_after_all(self, part: str) -> None:
        if self.run_job_id is not None:
            await self.store.made_after_all(self.production_id, part, self.run_job_id)

    async def can_pay(self) -> bool:
        """Whether anything at all could be paid for in this run, or could before its money was spent."""
        if self.is_dry or self.most_micros == 0:
            return False
        return await self.budget_micros() > 0 or spent_micros(await self.takes()) > 0

    @property
    def most_micros(self) -> int | None:
        """What all takes of the video may cost together, or None for no limit but the budget."""
        if self.is_dry:
            return 0
        return None if self.approval is None else self.approval.most_micros

    async def budget_micros(self) -> int:
        """What is left of the money for this video, whatever was said yes to."""
        return 0 if self.is_dry else await self.store.left_micros(self.production_id)

    async def left_micros(self) -> int:
        """What may still be paid for."""
        left = await self.budget_micros()
        if self.most_micros is None or not left:
            return left
        return max(0, min(left, self.most_micros - spent_micros(await self.takes())))

    async def what_was_approved(self) -> str:
        """A sentence about the yes, when that and not the budget is what allows no more. Otherwise nothing."""
        if self.is_dry:
            return DRY_RUN
        if self.approval is None or await self.left_micros() == await self.budget_micros():
            return ""
        most = self.approval.most_micros
        return f"Up to {dollars(most)} was approved for this video in all." if most else NOT_APPROVED

    async def takes(self) -> tuple[Take, ...]:
        return await self.store.takes(self.production_id)

    async def kept_file(self, sha256: str) -> Path:
        # It reads the whole file the first time, which would hold up everything else.
        return await asyncio.to_thread(self.bench.files.path, sha256)

    def take_folder(self, take_id: str) -> Path:
        """The same for every call about one take, as the tool contract asks."""
        folder = self.bench.folder / "takes" / take_id
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            raise Trouble(
                "A folder could not be made on this computer's disk. Look whether the disk is full, then try again."
            ) from None
        return folder

    @asynccontextmanager
    async def scratch(self) -> AsyncIterator[Path]:
        """A folder that is gone when the block ends."""
        root = self.bench.folder / "scratch"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        await asyncio.to_thread(clear_left_overs, root, _LEFT_OVER_SECONDS)
        folder = Path(tempfile.mkdtemp(prefix="step-", dir=root))
        try:
            yield folder
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    @property
    def may_look_on(self) -> bool:
        """Whether there is still time to look for footage."""
        return self.footage_ends is None or time.monotonic() < self.footage_ends

    @property
    def may_look_for_pictures(self) -> bool:
        return self.pictures_end is None or time.monotonic() < self.pictures_end

    def has_time_for(self, seconds: float) -> bool:
        """Whether so long a wait still leaves some time for work. A step that waits beyond its end is called hung,
        though it could have said what it waited for."""
        return self.ends is None or time.monotonic() + seconds + _WORK_SECONDS <= self.ends

    @asynccontextmanager
    async def _turn(self, ability: Ability) -> AsyncIterator[None]:
        """One question at a time to the eye in a worker: the model on this machine is one, and two at once are both
        answered late."""
        if ability != "eye":
            yield
            return
        left = _LONGEST_TURN_SECONDS
        if self.ends is not None:
            left = min(left, max(0.0, self.ends - _WORK_SECONDS - time.monotonic()))
        try:
            with self.pulse.patience(left + 60):
                await asyncio.wait_for(self.bench.eye.acquire(), left)
        except TimeoutError:
            raise Trouble("The tool that looks at pictures is busy with another video.") from None
        try:
            yield
        finally:
            self.bench.eye.release()

    # --- Choosing and asking

    async def choose(
        self,
        order: Order,
        rules: ToolRules,
        folder: Path,
        *,
        left_micros: int = 0,
        only: str | None = None,
        waits: bool = True,
    ) -> Choice:
        """A tool for an order. Waits a while when the only thing in the way may pass."""
        for pause in (*(self.bench.waits.busy if waits else ()), None):
            # The router limits each tool by itself: once for its check and once for its plan.
            with self.pulse.patience(500 * max(1, len(self.bench.toolbox.with_ability(order.ability)))):
                choice = await self.bench.router.choose(
                    order, rules, left_micros=left_micros, out_dir=folder, only=only
                )
            may_pass = any(tool.ask_again for tool in choice.passed_over)
            if choice.tool is not None or pause is None or not may_pass or not self.has_time_for(pause):
                return choice
            with self.pulse.patience(pause + 60):
                await asyncio.sleep(pause)
        raise AssertionError("the last round always answers")

    async def ask(
        self, order: Order, settings: VideoSettings, folder: Path, *, is_patient: bool = True
    ) -> Job:
        """The finished job of a tool that answers for free: an eye, an ear, a writer or lettering.

        Nothing is recorded, since it costs the video nothing. An ear by key counts what it takes itself, and sees to it that
        no sound is paid for twice (`ConnectedTool`). One that is only busy is waited for, and not counted as
        broken: it would rest for up to half an hour then, and nothing else could go on. Meanwhile others may ask it.
        Raises SaysNo when the tool cannot do this one thing, Held when there is no tool for it, and Trouble when it may
        work another time. One who `is_patient` waits for a tool that is busy; whoever can do without is not.
        """
        rules = self._free_only(order.ability, settings)
        why, broke, pauses = "", 0, iter(self.bench.waits.busy_here if is_patient else ())
        while broke < _ASKED_AT_MOST:
            asked = folder / f"ask-{uuid4().hex}"
            asked.mkdir(mode=0o700, parents=True)
            choice = await self.choose(order, rules, asked, waits=is_patient)
            if choice.tool is None or choice.plan is None:
                raise nobody_can(order.ability, choice.passed_over)
            tool, option = choice.tool, choice.plan.options[0]
            try:
                async with self._turn(order.ability):
                    job = await self._asked(tool, order, option, asked)
            except ToolBroken as error:
                await self.bench.rests.failed(tool.card.tool_id, None)
                why = str(error)
                broke += 1
                continue
            if job.state == "done":
                await self.bench.rests.worked(tool.card.tool_id)
                return job
            why = job.reason or f"{tool.card.name} gave no answer."
            if job.state == "failed" and job.again == "never":
                raise SaysNo(why)
            if job.state == "failed" and job.again == "later" and job.wait_seconds is None:
                pause = next(pauses, None)
                if pause is None or not self.has_time_for(pause):
                    raise Trouble(why)
                with self.pulse.patience(pause + 60):
                    await asyncio.sleep(pause)
                continue
            broke += 1
            await self.bench.rests.failed(tool.card.tool_id, job.wait_seconds)
        raise Trouble(why)

    async def _asked(self, tool: Tool, order: Order, option: Option, folder: Path) -> Job:
        """What a job comes to. One that nobody waits for any more is cancelled."""
        with self.pulse.patience(start_seconds(tool.card) + 60):
            job = await within(tool.card, tool.start(order, option, folder.name, folder))
        pause = self.bench.waits.look_first
        until = time.monotonic() + tool.card.quiet_seconds
        try:
            with self.pulse.patience(tool.card.quiet_seconds + 60):
                while job.state == "working":
                    if time.monotonic() > until:
                        raise ToolBroken(f"{tool.card.name} took too long to answer.")
                    await asyncio.sleep(pause)
                    pause = min(pause * 1.5, self.bench.waits.look_at_most)
                    job = await within(tool.card, tool.look(job.job_id, folder))
            return job
        finally:
            if job.state == "working":
                await told_to_stop(tool, job.job_id)

    def _free_only(self, ability: Ability, settings: VideoSettings) -> ToolRules:
        """The goal's tools for this, without those that cost money: only shots, speech and music are booked."""
        listed = settings.tools.get(ability)
        if listed is None:
            return ToolRules()
        paid = {tool.card.tool_id for tool in self.bench.toolbox.with_ability(ability) if not tool.card.free}
        free = tuple(tool_id for tool_id in listed if tool_id not in paid)
        if not free:
            raise Held(
                f"The goal names only tools that cost money to {CAN[ability]}. "
                "Only shots, speech and music can be paid for, so name a free one."
            )
        return ToolRules({ability: free})


def start_seconds(card: ToolCard) -> float:
    """How long one start may take, and one look, which may fetch the finished file."""
    return min(card.quiet_seconds, _LONGEST_START_SECONDS) + _START_ROOM_SECONDS


async def within(card: ToolCard, call: Awaitable[Job]) -> Job:
    """The answer to a start or a look, or ToolBroken. A start that was cut off may have done its work all the same."""
    limit = asyncio.timeout(start_seconds(card))
    try:
        async with limit:
            return await call
    except ToolBroken:
        raise
    except TimeoutError:
        raise ToolBroken(f"{card.name} took too long to answer.", may_have_started=True) from None
    except Exception as error:
        # Only its kind goes to the log: the message can hold an address or a key.
        logger.warning("tool %s broke: %s", card.tool_id, type(error).__name__)
        raise ToolBroken(f"{card.name} stopped with an error.", may_have_started=True) from None


async def told_to_stop(
    tool: Tool, job_id: str
) -> Literal["cancelled", "asked", "still_running", "too_late", "not_known"]:
    """What a tool says when it is told to cancel a job. However that goes wrong, other jobs have to be stopped too, so
    it is only an answer that nobody knows."""
    try:
        async with asyncio.timeout(_CANCEL_SECONDS):
            return (await tool.cancel(job_id)).result
    except Exception as error:
        logger.warning("tool %s could not cancel a job: %s", tool.card.tool_id, type(error).__name__)
        return "not_known"


def nobody_can(ability: Ability, passed_over: Sequence[PassedOver]) -> Held | Trouble:
    """Why no tool was chosen. A Trouble when it could go differently later with nothing changed."""
    if not passed_over:
        return Held(f"This installation has no tool that can {CAN[ability]}.")
    why = " ".join(f"{tool.name}: {tool.why}" for tool in passed_over[:3])
    sentence = f"No tool could {CAN[ability]}. {why}"
    return Trouble(sentence) if any(tool.ask_again for tool in passed_over) else Held(sentence)


def clear_left_overs(root: Path, older_than_seconds: float) -> None:
    """Remove the folders that a killed worker left."""
    for folder in root.glob("*"):
        with suppress(OSError):
            if time.time() - folder.stat().st_mtime > older_than_seconds:
                shutil.rmtree(folder)
