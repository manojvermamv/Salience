"""What still goes on after its cycle is over: runs that have not ended, and paid jobs whose cost nobody knows yet.

It is asked of the work and not of what the cycle says, since a cycle can complete, be turned down or fail while a paid
job of it is still open.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from salience.api.dependencies import ControlPlane
from salience.base.contracts import TERMINAL_STATES, Stage
from salience.base.payloads import JobKey
from salience.base.postgres import Conn, _Postgres
from salience.base.store import BaseStore
from salience.studio.postgres import _TAKE_ROW, _read
from salience.studio.production import Take
from salience.studio.store import StudioStore

ENDED = frozenset({"succeeded", "denied", "failed", "cancelled"})
_STAGES: dict[JobKey, Stage] = {
    "research_job_id": "research",
    "plan_job_id": "brief",
    "creative_job_id": "creative",
    "publication_job_id": "publication",
}


@dataclass(frozen=True)
class OpenRun:
    cycle_id: str
    stage: Stage
    job_id: str


@dataclass(frozen=True)
class OpenTake:
    """A paid job without an end. `cycle_id` is None for a video that belongs to no cycle."""

    cycle_id: str | None
    take: Take


class OpenWork(Protocol):
    async def runs(self, workspace_id: str) -> list[OpenRun]:
        """The runs that go on of cycles that are over."""
        ...

    async def takes(self, workspace_id: str) -> list[OpenTake]:
        """The paid jobs of the workspace whose cost is not known, whatever their cycle's state."""
        ...


class StoresOpenWork:
    """Asks each store in turn, for tests and a stack without a database."""

    def __init__(self, store: BaseStore, control: ControlPlane, videos: StudioStore | None) -> None:
        self._store, self._control, self._videos = store, control, videos

    async def runs(self, workspace_id: str) -> list[OpenRun]:
        found = []
        for goal in await self._store.list_goals(workspace_id):
            for cycle in await self._store.list_cycles(goal.goal_id):
                if cycle.state not in TERMINAL_STATES:
                    continue
                for key, stage in _STAGES.items():
                    job_id = cycle.data.get(key)
                    if job_id is not None and await self._goes_on(stage, job_id):
                        found.append(OpenRun(cycle.cycle_id, stage, job_id))
        return found

    async def _goes_on(self, stage: Stage, job_id: str) -> bool:
        if stage == "research":
            research = await self._control.get_intelligence(job_id)
            return research is not None and research.state not in ENDED
        if stage == "publication":
            publication = await self._control.get_publication(job_id)
            return publication is not None and publication.state not in ENDED
        creative = await self._control.get_creative(job_id)
        return creative is not None and creative.state not in ENDED

    async def takes(self, workspace_id: str) -> list[OpenTake]:
        found = []
        for goal in await self._store.list_goals(workspace_id):
            for cycle in await self._store.list_cycles(goal.goal_id):
                production_id = cycle.data.get("production_id")
                if self._videos is None or production_id is None:
                    continue
                takes = await self._videos.takes(production_id)
                found += [OpenTake(cycle.cycle_id, take) for take in takes if is_open(take)]
        return found


def is_open(take: Take) -> bool:
    return take.paid and take.charged_micros is None


class PostgresOpenWork(_Postgres):
    """One question to the database for each, however many cycles there are."""

    async def runs(self, workspace_id: str) -> list[OpenRun]:
        def work(connection: Conn) -> list[OpenRun]:
            rows = connection.execute(
                """
                SELECT c.id::text AS cycle_id, k.key AS key, j.id::text AS job_id
                FROM base_cycles c
                CROSS JOIN LATERAL jsonb_each_text(c.data) AS k(key, value)
                JOIN jobs j ON j.id::text = k.value AND NOT j.state = ANY(%(ended)s)
                WHERE c.workspace_id = %(workspace)s AND c.state = ANY(%(over)s) AND k.key = ANY(%(keys)s)
                  AND j.workspace_id = %(workspace)s
                ORDER BY c.created_at, c.id
                """,
                {
                    "ended": sorted(ENDED), "workspace": workspace_id, "over": sorted(TERMINAL_STATES),
                    "keys": list(_STAGES),
                },
            )
            return [OpenRun(row["cycle_id"], _STAGES[row["key"]], row["job_id"]) for row in rows]

        return await self._run(work)

    async def takes(self, workspace_id: str) -> list[OpenTake]:
        def work(connection: Conn) -> list[OpenTake]:
            rows = connection.execute(
                f"""
                WITH open AS (
                    SELECT t.* FROM base_takes t JOIN base_productions p ON p.id = t.production_id
                    WHERE p.workspace_id = %s AND t.budget_id IS NOT NULL AND t.charged_micros IS NULL
                )
                SELECT {_TAKE_ROW}, (SELECT p.cycle_id::text FROM base_productions p WHERE p.id = open.production_id) AS of_cycle
                FROM open ORDER BY made_at, id
                """,
                (workspace_id,),
            ).fetchall()
            return [OpenTake(row.pop("of_cycle"), _read(Take, row)) for row in rows]

        return await self._run(work)
