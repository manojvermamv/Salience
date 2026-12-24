"""For tests about a step that pays, and not about who allows it."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from salience.base.contracts import Goal
from salience.base.permissions import InMemoryPermissions, Permission, PermittedGate, goal_digest


class PaysAsItLikes(InMemoryPermissions):
    """The owner has allowed every goal ahead of time to pay, unless its mode or an override asks a person."""

    async def use_on(
        self, goal: Goal, gate: PermittedGate, request_id: str, *, price_micros: int, places: Sequence[str]
    ) -> Permission | str | None:
        asks = goal.spec.mode == "approval" or goal.spec.overrides.get(gate) == "person"
        if gate == "create" and not asks:
            given = [one for one in await self.of_goal(goal.goal_id) if one.stands(self._clock())]
            if not any(one.goal_sha256 == goal_digest(goal.spec) for one in given):
                await allow_paying(self, goal, self._clock)
        return await super().use_on(goal, gate, request_id, price_micros=price_micros, places=places)


async def allow_paying(permissions: Any, goal: Goal, clock: Any) -> None:
    await permissions.give(
        goal_id=goal.goal_id, gate="create", most_micros=10**12, uses=1000, until=clock() + timedelta(days=80),
        places=(), goal_sha256=goal_digest(goal.spec), given_by="owner",
    )
