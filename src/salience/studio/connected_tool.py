"""A tool of a service that the owner connects. It is opened anew when a key or the choice of a model has changed, and
orders nothing above what artists may cost in a day."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from pathlib import Path

from salience.minds.keeping import NotConnected
from salience.studio.contracts import Cancelled, Job, Option, Order, Plan, Tool, ToolBroken, ToolCard
from salience.studio.services import Artists

logger = logging.getLogger(__name__)


class ConnectedTool:
    def __init__(self, make: Callable[[Mapping[str, str]], Tool], service: str, artists: Artists) -> None:
        self._make, self._service, self._artists = make, service, artists
        self._looked_like = artists.looks_like()
        self._tool = make(self._settings())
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
        """Whether its keys are there. Whether they are right only the service can say."""
        try:
            return self._artists.is_connected(self._service)
        except NotConnected:
            return False

    @property
    def card(self) -> ToolCard:
        return self.tool.card

    async def check(self) -> str | None:
        return await self.tool.check()

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        return await self.tool.plan(order, out_dir)

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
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
