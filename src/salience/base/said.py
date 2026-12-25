"""Whether what a finished video says may still be said, from what its claims are now.

A claim can be turned down or contradicted while a video is made of it, while a person is asked about the video, and
while its post waits for a time. So this is asked at the publish gate, before the posts are planned, in the very step
that begins each send, right before a post is made, and now and then about posts that are there. The rule itself is
`why_not_said`, and `doubts` says what it means for the lines of a video.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from salience.base.contracts import Gate, GoalSpec
from salience.base.policy import approver_for
from salience.base.postgres import PostgresEvidence
from salience.base.store import BaseStore, EvidencePort
from salience.shared.postgres import Conn
from salience.studio.line_checks import Doubt, doubts
from salience.studio.production import Production
from salience.studio.store import StudioStore


def a_person_decides(spec: GoalSpec) -> bool:
    """Whether somebody looks at a video of this goal, at its plan or when it is finished."""
    gates: tuple[Gate, Gate] = ("create", "publish")
    return any(approver_for(spec.mode, gate, spec.overrides) == "person" for gate in gates)


def _under(video: Production) -> list[str]:
    return list(dict.fromkeys(claim_id for line in video.lines for claim_id in line.claim_ids))


def _name(decided_by: str) -> str:
    """Who that was, to begin a sentence."""
    return "The owner" if decided_by.startswith("owner") else f"Reviewer {decided_by.removeprefix('reviewer:')}"


class StillSaid:
    def __init__(self, videos: StudioStore, evidence: EvidencePort, store: BaseStore) -> None:
        self._videos, self._evidence, self._store = videos, evidence, store

    async def doubts(self, spec: GoalSpec, production_id: str) -> tuple[Doubt, ...]:
        video = await self._videos.get(production_id)
        ids = _under(video)
        if not ids:
            return ()
        stored = await self._evidence.stored_claims(spec.workspace_id, spec.content_program_id, ids)
        down = [claim_id for claim_id, claim in stored.items() if claim["verification_status"] == "rejected"]
        return doubts(
            video,
            await self._videos.changes(production_id),
            stored,
            a_person_decides=a_person_decides(spec),
            who={one: _name(by) for one, by in (await self._store.who_turned_down(down)).items()} if down else {},
        )

    async def of_cycle(self, goal_id: str, cycle_id: str) -> tuple[Doubt, ...]:
        """For the video that a cycle made; nothing when it made none."""
        production_id = (await self._store.get_cycle(cycle_id)).data.get("production_id")
        if production_id is None:
            return ()
        return await self.doubts((await self._store.get_goal(goal_id)).spec, production_id)


def may_be_said_in(connection: Conn, spec: GoalSpec, production_id: str) -> bool:
    """The same inside a transaction. Whoever turns one of the claims down waits until this step is done, or was there
    first and is seen."""
    from salience.studio.postgres import PostgresStudioStore

    video = PostgresStudioStore._load(connection, production_id)
    ids = _under(video)
    if not ids:
        return True
    stored: Mapping[str, Mapping[str, Any]] = PostgresEvidence.stored_in(
        connection, spec.workspace_id, spec.content_program_id, ids, " FOR SHARE"
    )
    changes = PostgresStudioStore._changes(connection, production_id)
    return not doubts(video, changes, stored, a_person_decides=a_person_decides(spec))
