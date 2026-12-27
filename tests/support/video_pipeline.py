"""The base with a studio that makes nothing real: its runs write a plan and a finished file into the studio's store."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from salience.api.dependencies import ControlCreativeRun, VideoOrder
from salience.base.approvals import ApprovalService, NoChecksReviewer
from salience.base.budgets import InMemoryBudgets
from salience.base.contracts import Actor, Approval, Cycle, GoalSpec, PublishTarget
from salience.base.orchestrator import Orchestrator
from salience.base.panic import PanicService
from salience.base.store_memory import InMemoryBaseStore, InMemoryEvidence
from salience.studio.contracts import Check
from salience.studio.accepting import ALWAYS, required
from salience.studio.money import InMemoryTakeMoney
from salience.studio.production import Line, Production, Shot, VideoSettings, post_id
from salience.studio.store import InMemoryStudioStore
from support.base_fakes import FakePipeline
from support.studio_productions import intent

OWNER = Actor("owner")
WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
BUDGET = "00000000-0000-4000-8000-000000000003"
PUBLISH = PublishTarget(
    publisher_account_id="00000000-0000-4000-8000-000000000004", budget_id="00000000-0000-4000-8000-000000000005"
)
LINES = (
    Line(line_id="line-1", shot_id="shot-1", text="This arm learned to weld in 40 hours.", claim_ids=("c1",)),
    Line(line_id="line-2", shot_id="shot-2", text="A person checks every seam."),
)
SHOTS = (
    Shot(shot_id="shot-1", wanted="A robot arm welds a car door", action=0, seconds=6),
    Shot(shot_id="shot-2", wanted="A person checks the weld", action=1, seconds=6),
)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 24, 9, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def pass_minutes(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)


class VideoPipeline(FakePipeline):
    """`answers` are what the next runs come to, first one first: a change of the run's output with its `state`. A run
    whose answer is "running" goes on until the test ends it with `finish`."""

    def __init__(self, evidence: InMemoryEvidence, videos: InMemoryStudioStore) -> None:
        super().__init__(evidence)
        self.videos = videos
        self.answers: list[dict[str, Any]] = []
        self.orders: list[tuple[str, VideoOrder]] = []
        self.shot_micros = 0  # what one take of a shot costs
        self.failed: dict[str, str] = {}  # checks that the finished file does not pass, and what they say
        self.notes: list[str] = []  # what the finished video comes with
        self.plan_changes: dict[str, Any] = {}
        self.picture_sha256: str | None = None  # of the picture that stands for it before it plays
        self.headline = ""  # that the script gives the video
        self.lines, self.shots = LINES, SHOTS
        self.away = False  # Temporal cannot be reached: a run is booked, and then its start fails

    async def start_video(self, order: VideoOrder, phase: str) -> ControlCreativeRun:
        await self._record(f"start_video_{phase}", order.idempotency_key)
        booked = await self.find_video(order.idempotency_key)
        if booked is not None and booked.state != "queued":
            return booked
        run = ControlCreativeRun(
            job_id=booked.job_id if booked is not None else str(uuid4()),
            state="queued" if self.away else "running",
            dry_run=order.dry_run,
            trace_id="t",
            output={"idempotency_key": order.idempotency_key},
        )
        self._creative_runs[run.job_id] = run
        if self.away:
            raise RuntimeError("Temporal is away")
        self.orders.append((phase, order))
        answer = self.answers.pop(0) if self.answers else {}
        if answer.get("state") == "running":
            return run
        return await self.finish(run.job_id, phase, order, **answer)

    async def finish(self, job_id: str, phase: str, order: VideoOrder, **answer: Any) -> ControlCreativeRun:
        video = await self.videos.get(order.production_id)
        output: dict[str, Any] = {
            **self._creative_runs[job_id].output,
            "contract_version": "VideoRun@v1",
            "phase": phase,
            "production_id": video.production_id,
            "notes": [],
            "denial_reason": None,
        }
        state = answer.pop("state", "succeeded")
        if phase == "plan":
            self._keep_claims(video)
            if not video.lines and video.text is not None:
                told: dict[str, Any] = {"lines": self.lines_of_a_text(video.text.posts - video.text.slides)}
                if video.text.slides:
                    told["headline"] = self.headline  # which stands on the cover
                video = await self.videos.save(video.model_copy(update=told))
            if not video.lines:
                script = {"lines": self.lines, "shots": self.shots, "headline": self.headline}
                video = await self.videos.save(video.model_copy(update=script))
            output |= {"revision": video.revision, "plan": self._plan(video) if state == "succeeded" else None}
        elif state == "succeeded":
            sha, more = await self.made_file()
            render = await self.videos.add_render(video, file_sha256=sha, seconds=12.0, takes={}, **more)
            await self.videos.render_checked(render.render_id, self.findings(video))
            output |= {"revision": video.revision, "video_sha256": sha, "seconds": 12.0, "notes": self.notes}
            output |= {"picture_sha256": self.picture_sha256}
        run = replace(self._creative_runs[job_id], state=state, output=output | answer)
        self._creative_runs[job_id] = run
        return run

    def lines_of_a_text(self, posts: int) -> tuple[Line, ...]:
        """The same lines, each in a post of its own while there may be one more for the sources."""
        room = max(1, posts - 1)
        return tuple(
            line.model_copy(update={"shot_id": post_id(min(number, room))}) for number, line in enumerate(self.lines, 1)
        )

    def _keep_claims(self, video: Production) -> None:
        """The claims that the lines rest on are in the program, and were kept by a check, as real ones are."""
        for claim_id in {one for line in self.lines for one in line.claim_ids} - set(self.evidence._claims):
            self.evidence._claims[claim_id] = {
                "workspace_id": video.workspace_id, "program_id": video.content_program_id, "claim_id": claim_id,
                "text": "This arm learned to weld in 40 hours.", "supporting": 1, "contradicting": 0, "proof": None,
            }
            self.evidence.verified.add(claim_id)

    def findings(self, video: Production) -> tuple[Check, ...]:
        """What looking at the finished file found: all is well, but for what `failed` names."""
        names = dict.fromkeys((*ALWAYS, *required(video), "rights_known"))
        return tuple(
            Check(name=name, status="fail" if name in self.failed else "pass", says=self.failed.get(name, f"All is well with {name}."), by="stand-in")
            for name in names
        )

    async def made_file(self) -> tuple[str, dict[str, Any]]:
        """The hash of the finished file, and what else a render has. Here there is no file behind it."""
        return f"{len(self.orders):064x}", {}

    def _plan(self, video: Production) -> dict[str, Any]:
        if video.text is not None:
            lines = [
                {"line_id": one.line_id, "post": one.shot_id, "text": one.text, "claim_ids": list(one.claim_ids)}
                for one in video.lines
            ]
            return {
                "contract_version": "TextPlan@v1", "production_id": video.production_id, "revision": video.revision,
                "headline": video.headline, "lines": lines, "notes": [], "not_told": [], **self.plan_changes,
            }
        return {
            "contract_version": "VideoPlan@v1",
            "production_id": video.production_id,
            "revision": video.revision,
            "headline": "Robots that weld",
            "seconds": 12,
            "speech_speed": 1.0,
            "notes": [],
            "lines": [
                {
                    "line_id": line.line_id, "shot_id": line.shot_id, "speaker": line.speaker, "text": line.text,
                    "claim_ids": list(line.claim_ids), "start_ms": 0, "end_ms": 3000, "tool": "Stand-in voice",
                    "price_micros": 0, "differs": [], "kept_take_id": None, "may_step_in": [],
                }
                for line in video.lines
            ],
            "shots": [
                {
                    "shot_id": shot.shot_id, "wanted": shot.wanted, "seconds": shot.seconds, "tool": "Stand-in shot",
                    "price_micros": self.shot_micros, "differs": [], "kept_take_id": None, "may_step_in": [],
                }
                for shot in video.shots
            ],
            "music": None,
            "spent_micros": 0,
            "price_micros": self.shot_micros * len(video.shots),
            "most_micros": 3 * self.shot_micros * len(video.shots),
            "limit_micros": 3 * self.shot_micros * len(video.shots),
            "not_told": [],
            **self.plan_changes,
        }


@dataclass
class Env:
    clock: Clock
    store: InMemoryBaseStore
    videos: InMemoryStudioStore
    pipeline: VideoPipeline
    approvals: ApprovalService
    budgets: InMemoryBudgets
    orch: Orchestrator
    panic: PanicService
    goal_id: str

    async def start(self) -> Cycle:
        cycle = await self.orch.start_cycle(self.goal_id, OWNER)
        return await self.orch.run_until_blocked(cycle.cycle_id)

    async def go_on(self, cycle: Cycle) -> Cycle:
        return await self.orch.run_until_blocked(cycle.cycle_id)

    async def summaries(self, cycle: Cycle) -> list[str]:
        return [event.summary for event in await self.store.list_events(cycle.cycle_id)]

    async def request(self, cycle: Cycle) -> Approval:
        assert cycle.state == "waiting" and cycle.pending_approval_id is not None
        return await self.store.get_approval(cycle.pending_approval_id)

    async def answer(self, cycle: Cycle, action: str = "approve") -> Cycle:
        request = await self.request(cycle)
        await self.approvals.decide(
            request.approval_id,
            actor=OWNER,
            action=action,  # type: ignore[arg-type]
            reason="Looked at it",
            subject_sha256=request.subject_sha256,
        )
        return await self.go_on(cycle)

    async def video(self, cycle: Cycle) -> Production:
        return await self.videos.get(cycle.data["production_id"])

    async def change(self, cycle: Cycle, *changes: Any) -> Cycle:
        video = await self.video(cycle)
        await self.orch.change_video(
            video.production_id, OWNER, expected_revision=video.revision, changes=list(changes)
        )
        return await self.go_on(cycle)

    def phases(self) -> list[str]:
        return [phase for phase, _ in self.pipeline.orders]


def video_settings(**changes: Any) -> VideoSettings:
    return VideoSettings(**{"aspect": "1:1", **changes})


async def build(
    mode: str = "draft",
    *,
    studio: bool = True,
    goal_limit: int = 100_000_000,
    store_cls: Callable[..., InMemoryBaseStore] = InMemoryBaseStore,
    **spec: Any,
) -> Env:
    clock = Clock()
    store = store_cls(clock=clock)
    evidence = InMemoryEvidence()
    claim = evidence.add(WS, PROG, "The arm learned to weld in 40 hours.", supporting=2)
    videos = InMemoryStudioStore(money=InMemoryTakeMoney(), clock=clock)
    pipeline = VideoPipeline(evidence, videos)
    pipeline.register(WS, PROG, "Robots that weld")
    pipeline.stable_claims.add(claim)  # every cycle finds it again
    approvals = ApprovalService(store, ai=NoChecksReviewer(), evidence=evidence, clock=clock)
    budgets = InMemoryBudgets({BUDGET: goal_limit}, store=store, clock=clock)
    orch = Orchestrator(
        store=store,
        control=pipeline,
        approvals=approvals,
        evidence=evidence,
        budgets=budgets,
        videos=videos if studio else None,
        clock=clock,
    )
    panic = PanicService(
        store=store,
        orchestrator=orch,
        control=pipeline,
        budgets=budgets,
        videos=videos if studio else None,
        clock=clock,
    )
    fields: dict[str, Any] = {"video_intent": intent(), **spec}
    goal = await store.create_goal(
        GoalSpec(workspace_id=WS, content_program_id=PROG, niche="Robots that weld", mode=mode, **fields)
    )
    return Env(clock, store, videos, pipeline, approvals, budgets, orch, panic, goal.goal_id)
