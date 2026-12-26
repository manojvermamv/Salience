"""A tool of a service that the owner connects. It is opened anew when a key or the choice of a model has changed, and
orders nothing above what artists may cost in a day.

An ear is another matter than who films, speaks or plays. It makes no part of a video but checks one, and costs a hundredth
of a cent for it. So it listens only when the owner chose it for that, and then without being asked about: for the video it
is free, and what it costs is counted here, against the artists' limit of the day. The service's own tool still says what it
takes; only what the studio is told of it is changed."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from pathlib import Path

from salience.minds.keeping import NotConnected
from salience.studio.contracts import Cancelled, Charge, Job, Option, Order, Plan, Tool, ToolBroken, ToolCard
from salience.studio.services import Artists

_LEFT_ALONE_SECONDS = 60.0  # an ear that turned a sound away and did not say for how long

logger = logging.getLogger(__name__)


class ConnectedTool:
    def __init__(self, make: Callable[[Mapping[str, str]], Tool], service: str, artists: Artists) -> None:
        self._make, self._service, self._artists = make, service, artists
        self._looked_like = artists.looks_like()
        self._tool = make(self._settings())
        self._is_ear = self._tool.card.ability == "ear"
        self._older: list[Tool] = []  # they may still be asked something, so they are closed with this one

    def _settings(self) -> dict[str, str]:
        try:
            return self._artists.settings_for(self._service)
        except NotConnected as broken:
            logger.warning("%s", broken)
            return {}

    @property
    def tool(self) -> Tool:
        now = self._artists.looks_like()
        if now != self._looked_like:
            self._looked_like = now
            self._older.append(self._tool)
            self._tool = self._make(self._settings())
        return self._tool

    @property
    def is_connected(self) -> bool:
        """Whether its keys are there, and for an ear whether it was chosen. Whether they are right only the service can
        say."""
        try:
            return self._artists.is_connected(self._service) and (not self._is_ear or self._is_chosen)
        except NotConnected:
            return False

    @property
    def goes_first(self) -> bool:
        """Whether it is asked before every other tool of its kind that is free."""
        return self._is_ear and self._is_chosen

    @property
    def _is_chosen(self) -> bool:
        try:
            return self._tool.card.tool_id in self._artists.tools().values()
        except NotConnected:
            return False

    @property
    def card(self) -> ToolCard:
        card = self.tool.card
        return card.model_copy(update={"charge": Charge(kind="free")}) if self._is_ear else card

    async def check(self) -> str | None:
        return self._not_chosen() or await self.tool.check()

    def _not_chosen(self) -> str | None:
        if not self._is_ear or self._is_chosen:
            return None
        return f"It listens only once you choose it: `content artist use {self._service}/hearing`."

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if (why_not := self._not_chosen()) is not None:
            return Plan(why_not=why_not)
        plan = await self.tool.plan(order, out_dir)
        if not self._is_ear or plan.why_not is not None:
            return plan
        (option, *_) = plan.options
        if option.price_micros is None:
            return Plan(why_not="It could not say what this would cost.")
        try:
            why_not = self._artists.lacks(option.price_micros)
        except NotConnected as broken:
            why_not = str(broken)
        if why_not is not None:
            return Plan(why_not=why_not)  # said now, so that the next ear is asked
        counted = {"counted_micros": option.price_micros, "of_its_own": option.settings}
        return Plan(options=(option.model_copy(update={"settings": counted, "price_micros": 0}),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not self._is_ear:
            return await self._ordered(order, option, key, out_dir)
        settings = {"settings": option.settings["of_its_own"], "price_micros": option.settings["counted_micros"]}
        try:
            job = await self._ordered(order, option.model_copy(update=settings), key, out_dir)
        except ToolBroken as broken:
            if not broken.may_have_started:
                raise
            # The studio would ask again, and pay again. The finished video is listened to in any case.
            reason = f"{str(broken)[:300]} It may have been paid for, so it is not sent again."
            return Job(job_id=key, state="failed", reason=reason, again="never")
        # With a time to be left alone the studio goes on to the next ear, instead of waiting for this one.
        if job.state == "failed" and job.again == "later" and job.wait_seconds is None:
            job = job.model_copy(update={"wait_seconds": _LEFT_ALONE_SECONDS})
        return job.model_copy(update={"charged_micros": 0})

    async def _ordered(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        try:
            why_not = self._artists.take(key, option.price_micros or 0)
        except NotConnected as broken:
            why_not = str(broken)
        if why_not is not None:
            return Job(job_id=key, state="failed", charged_micros=0, reason=why_not, again="later")
        try:
            job = await self.tool.start(order, option, key, out_dir)
        except ToolBroken as broken:
            if not broken.may_have_started:
                self._artists.settle(key, 0)
            raise
        self._artists.known_as(key, job.job_id)
        return self._told(job)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        return self._told(await self.tool.look(job_id, out_dir))

    async def cancel(self, job_id: str) -> Cancelled:
        return await self.tool.cancel(job_id)

    async def aclose(self) -> None:
        for tool in (*self._older, self._tool):
            await tool.aclose()

    def _told(self, job: Job) -> Job:
        """The job, with its real cost counted. Until a service says one, the most that it can cost stays counted."""
        if job.state in ("done", "failed", "cancelled") and job.charged_micros is not None:
            self._artists.settle(job.job_id, job.charged_micros)
        return job
