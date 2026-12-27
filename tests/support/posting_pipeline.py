"""The base with a studio that makes nothing real, a folder with real files, and places that are only stand-ins."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from salience.base import posting as posting_module
from salience.base.contracts import Actor, Approval, Cycle, GoalSpec
from salience.base.runtime import BaseRuntime, in_memory_runtime
from salience.base.store_memory import InMemoryEvidence
from salience.posting.contracts import Place
from salience.posting.ledger import Row
from salience.studio.board import Studio, ToolBoard, ToolsUnavailable
from salience.studio.files import StudioFiles
from salience.studio.production import Line
from salience.studio.store import InMemoryStudioStore
from support.places import Clock, ScriptedPlace
from support.studio_productions import intent
from support.video_pipeline import PROG, WS, VideoPipeline

OWNER = Actor("owner")
CLAIM = "The arm learned to weld in 40 hours."
SOURCE = "Source: Weld News, 2026-12-21, https://weld.example/arm"
VTT = b"WEBVTT\n\n00:00.000 --> 00:03.000\nThis arm learned to weld in 40 hours.\n"


def proof(said_by: str = "Weld News", address: str = "https://weld.example/arm") -> dict[str, Any]:
    return {
        "label": "one_source", "quote": CLAIM, "said_by": said_by, "published_at": "2026-12-21T08:00:00+00:00",
        "address": address, "sources": [],
    }


class Writers(ToolBoard):
    """What a worker says of its tools, as a test wants it."""

    def __init__(self, *writers: str) -> None:
        self.writers = writers

    async def states(self) -> list[dict[str, object]]:
        if not self.writers:
            raise ToolsUnavailable("No worker has said anything.")
        return [{"tool_id": one, "ability": "writer", "free": True} for one in self.writers]


class OwnPaper(ScriptedPlace):
    """A place on this computer."""

    def __init__(self, **changes: Any) -> None:
        super().__init__(
            **{"place_id": "own-page", "name": "Your own page", "outside": False, "judged_by": "views", **changes}
        )


class PostingPipeline(VideoPipeline):
    """Its finished videos are real files, each another one."""

    def __init__(self, evidence: InMemoryEvidence, videos: InMemoryStudioStore, files: StudioFiles, folder: Path) -> None:
        super().__init__(evidence, videos)
        self.files, self.folder = files, folder
        self.credits: tuple[str, ...] = ("Shot 1: “Welding” by Ada Example. Licence: CC BY.",)
        self.headline = "Robots that weld"

    async def made_file(self) -> tuple[str, dict[str, Any]]:
        video, words = self.folder / "made.mp4", self.folder / "made.vtt"
        # Unique in every run, since a database that is kept knows each video that it has posted.
        video.write_bytes(b"\0\0\0\x18ftypmp42" + uuid4().bytes * 20)
        words.write_bytes(VTT)
        more = {"captions_sha256": await self.files.keep(words), "credits": self.credits}
        return await self.files.keep(video), more


class PostingEnv:
    def __init__(
        self, folder: Path, places: Mapping[str, Place], *, goal_budgets: Mapping[str, int] | None = None
    ) -> None:
        self.clock = Clock()
        self.places = places
        self.evidence = InMemoryEvidence()
        claim = self.evidence.add(WS, PROG, CLAIM, supporting=1, proof=proof())
        self.videos = InMemoryStudioStore(clock=self.clock)
        self.files = StudioFiles(folder / "files")
        self.pipeline = PostingPipeline(self.evidence, self.videos, self.files, folder)
        self.pipeline.register(WS, PROG, "Robots that weld")
        self.pipeline.stable_claims.add(claim)  # every cycle finds it again
        self.pipeline.lines = (
            Line(line_id="line-1", shot_id="shot-1", text="This arm learned to weld in 40 hours.", claim_ids=(claim,)),
            Line(line_id="line-2", shot_id="shot-2", text="A person checks every seam."),
        )
        self.writers = Writers("stand-in-writer")
        studio = Studio(self.videos, self.files, self.writers)
        self.runtime: BaseRuntime = in_memory_runtime(
            self.pipeline, evidence=self.evidence, studio=studio, places=places, clock=self.clock,
            goal_budgets=goal_budgets,
        )
        self.store, self.orch, self.panic = self.runtime.store, self.runtime.orchestrator, self.runtime.panic
        assert self.runtime.posting is not None
        self.posting = self.runtime.posting
        self.goal_id = ""

    async def goal(self, mode: str = "autonomous", places: Any = ("own-page",), **fields: Any) -> str:
        wishes = [{"place_id": one} if isinstance(one, str) else one for one in places]
        spec = GoalSpec(
            workspace_id=WS, content_program_id=PROG, niche="Robots that weld", mode=mode,  # type: ignore[arg-type]
            **{"video_intent": intent(), "places": wishes, **fields},
        )
        self.goal_id = (await self.store.create_goal(spec)).goal_id
        return self.goal_id

    async def start(self, *args: Any, **fields: Any) -> Cycle:
        """A new goal's first cycle, as far as it goes by itself."""
        await self.goal(*args, **fields)
        return await self.again()

    def find_more(self) -> None:
        """The next research finds one more fact, and the writer tells it."""
        number = len(self.evidence._claims)
        fresh = self.evidence.add(WS, PROG, f"{CLAIM} That is number {number}.", supporting=1, proof=proof())
        self.pipeline.stable_claims.add(fresh)
        first, *rest = self.pipeline.lines
        self.pipeline.lines = (first.model_copy(update={"claim_ids": (fresh,)}), *rest)

    async def again(self, *, finds_more: bool = True) -> Cycle:
        """One more cycle. From the second on there is something new to tell, since a goal tells nothing twice."""
        if finds_more and await self.store.list_cycles(self.goal_id):
            self.find_more()
        cycle = await self.orch.start_cycle(self.goal_id, OWNER)
        return await self.orch.run_until_blocked(cycle.cycle_id)

    async def go_on(self, cycle: Cycle, **time: float) -> Cycle:
        """What the two runners do in one round, after this time."""
        self.clock.forward(**time)
        await self.posting.sender.send_due()
        await self.posting.sender.look_due()
        await self.orch.tick()
        return await self.store.get_cycle(cycle.cycle_id)

    async def request(self, cycle: Cycle) -> Approval:
        assert cycle.state == "waiting" and cycle.pending_approval_id is not None, await self.last(cycle)
        return await self.store.get_approval(cycle.pending_approval_id)

    async def answer(self, cycle: Cycle, action: Any = "approve") -> Cycle:
        request = await self.request(cycle)
        await self.runtime.approvals.decide(
            request.approval_id, actor=OWNER, action=action, reason="Looked at it", subject_sha256=request.subject_sha256
        )
        return await self.orch.run_until_blocked(cycle.cycle_id)

    async def allowed(self, *args: Any, **fields: Any) -> Cycle:
        """A new goal's first cycle with a person's yes at every gate that asks one."""
        cycle = await self.start(*args, **fields)
        while cycle.state == "waiting":
            cycle = await self.answer(cycle)
        return cycle

    async def rows(self, cycle: Cycle) -> list[Row]:
        return await self.posting.ledger.of_cycle(cycle.cycle_id)

    async def row(self, cycle: Cycle) -> Row:
        (row,) = await self.rows(cycle)
        return row

    async def summaries(self, cycle: Cycle) -> list[str]:
        return [event.summary for event in await self.store.list_events(cycle.cycle_id)]

    async def last(self, cycle: Cycle) -> str:
        return (await self.summaries(cycle))[-1]

    async def requests(self, cycle: Cycle, gate: str = "publish") -> list[Approval]:
        return [one for one in await self.store.list_approvals(cycle_id=cycle.cycle_id) if one.gate == gate]

    async def notices(self) -> list[str]:
        return [one.summary for one in await self.store.list_notifications()]


def as_before(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """The code as it was: it told a place nothing of the captions in the picture, and had no picture."""
    post, view = posting_module._Material.post, posting_module._view

    def older_post(*args: Any) -> Any:
        return post(*args).model_copy(update={"captions_in_picture": None, "picture": None})

    def older_view(*args: Any) -> Any:
        return {key: value for key, value in view(*args).items() if key != "has_picture"}

    monkeypatch.setattr(posting_module._Material, "post", older_post)
    monkeypatch.setattr(posting_module, "_view", older_view)
    return monkeypatch
