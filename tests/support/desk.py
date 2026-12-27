"""A sender at work on one post, for tests: one place, a clock that stands still, and one goal with one cycle."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from salience.base.contracts import GoalSpec
from salience.base.store_memory import InMemoryBaseStore
from salience.posting.contracts import PlaceBroken, Post
from salience.posting.ledger import InMemoryLedger, Row
from salience.posting.sender import Sender
from support.places import ACCOUNT, LIVE, UNKNOWN, Clock, ScriptedPlace, make_post

CUT_OFF = PlaceBroken("Paper stopped answering.", may_have_sent=True)
NOT_SENT = PlaceBroken("Paper could not be reached.")


class Desk:
    def __init__(self, folder: Path, place: Any, clock: Any = None, **settings: Any) -> None:
        self.folder = folder
        self.place = place
        self.clock = clock or Clock()
        self.store = InMemoryBaseStore(self.clock)
        self.ledger = InMemoryLedger(self.store, self.clock)
        self.sender = Sender({"paper": place}, self.ledger, self.clock, **settings)
        self.goal_id = self.cycle_id = self.row_id = ""

    async def plan(self, post: Post | None = None, **changes: Any) -> Row:
        if not self.goal_id:
            spec = GoalSpec(workspace_id=str(uuid4()), content_program_id=str(uuid4()), niche="Bees")
            self.goal_id = (await self.store.create_goal(spec)).goal_id
            self.cycle_id = await self.new_cycle()
        fields: dict[str, Any] = {
            "goal_id": self.goal_id,
            "cycle_id": self.cycle_id,
            "place_id": "paper",
            "account": ACCOUNT,
            "post": post or make_post(self.folder),
        }
        row = await self.ledger.plan(**{**fields, **changes})
        self.row_id = row.row_id
        return row

    async def new_cycle(self) -> str:
        """Another cycle of the goal, at the step in which posts are sent."""
        cycle = await self.store.create_cycle(self.goal_id, [])
        return (await self.store.save_cycle(replace(cycle, stage="publication"), [])).cycle_id

    async def row(self) -> Row:
        return await self.ledger.get(self.row_id)

    async def after(self, **time: float) -> Row:
        """Move the clock on, let the sender do what is due, and give the row."""
        self.clock.forward(**time)
        await self.sender.send_due()
        await self.sender.look_due()
        return await self.row()

    async def notices(self) -> list[tuple[str, str]]:
        return [(n.kind, n.summary) for n in await self.store.list_notifications()]


async def sent(folder: Path, place: ScriptedPlace, **changes: Any) -> tuple[Desk, Row]:
    desk = Desk(folder, place)
    await desk.plan(**changes)
    return desk, await desk.after()


async def unknown_desk(folder: Path, **place: Any) -> Desk:
    desk, _ = await sent(folder, ScriptedPlace(**{"send": [CUT_OFF, LIVE], "look": UNKNOWN, **place}))
    assert (await desk.after(seconds=5)).state == "unknown"
    return desk
