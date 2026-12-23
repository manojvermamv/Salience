"""A studio store with everything a test video needs around it."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from salience.studio.production import Production
from salience.studio.store import InMemoryStudioStore, StudioStore
from support.studio_productions import START, production


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def pass_by(self, **time: float) -> None:
        self.now += timedelta(**time)


class InMemoryWorld:
    def __init__(self, store: InMemoryStudioStore) -> None:
        self.store: StudioStore = store
        self._money = store.money
        self.run_job_id = str(uuid4())

    async def video(self, limit_micros: int | None = None, **changes: Any) -> Production:
        if limit_micros is not None:
            changes["budget_id"] = str(uuid4())
            self._money.limits[changes["budget_id"]] = limit_micros
        return await self.store.create(production(**changes))

    async def committed(self, video: Production) -> int:
        assert video.budget_id is not None
        return self._money.committed(video.budget_id)

    async def close_budget(self, video: Production) -> None:
        assert video.budget_id is not None
        self._money.closed.add(video.budget_id)

    async def end_run(self, *, dry: bool = False) -> None:
        (self._money.dry_runs if dry else self._money.over_runs).add(self.run_job_id)
