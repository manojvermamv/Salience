"""The base in memory for goals that go on by themselves: a clock that a test moves, runs whose end it chooses, and an
outage that only this process sees."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from salience.base.contracts import Actor, Approval, Cycle, GoalSpec
from salience.base.runtime import BaseRuntime, in_memory_runtime
from salience.base.store_memory import InMemoryEvidence
from support.allowed import allow_paying
from support.base_fakes import FakePipeline

OWNER = Actor("owner")
WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
BUDGET = "00000000-0000-4000-8000-000000000003"
FEED_DOWN = {"state": "failed", "denial_reason": "source request failed with HTTP 503", "failure_code": "feeds_unreachable"}


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 24, 9, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def forward(self, **time: float) -> None:
        self.now += timedelta(**time)


class Pipeline(FakePipeline):
    """`research` are the ends of the next research runs, first one first; after the last one all goes well."""

    def __init__(self, evidence: InMemoryEvidence) -> None:
        super().__init__(evidence)
        self.research: list[dict[str, Any]] = []
        self.research_keys: list[str] = []
        self.lost: set[str] = set()  # jobs whose workflow Temporal does not know any more

    async def start_intelligence(self, **asked: Any) -> Any:
        known = {run.job_id for run in self._intelligence_runs.values()}
        run = await super().start_intelligence(**asked)
        if run.job_id in known:
            return run
        self.research_keys.append(asked["idempotency_key"])
        if self.research:
            end = dict(self.research.pop(0))
            run = replace(run, state=end.pop("state"), output={**run.output, **end})
            self._intelligence_runs[run.job_id] = run
        return run


    async def cancel_intelligence(self, job_id: str) -> Any:
        if job_id not in self.lost:
            return await super().cancel_intelligence(job_id)
        run = replace(self._intelligence_runs[job_id], state="cancelled")
        self._intelligence_runs[job_id] = run
        return replace(run, output={**run.output, "lost": True})


class Away:
    """Makes calls of an object fail as they do while the database is away. Only this test's objects notice."""

    def __init__(self, monkeypatch: Any) -> None:
        self._monkeypatch = monkeypatch

    def begin(self, thing: Any, *names: str, error: Exception | None = None) -> None:
        async def refused(*args: Any, **kwargs: Any) -> Any:
            raise error or psycopg.OperationalError("connection refused")

        for name in names:
            self._monkeypatch.setattr(thing, name, refused)

    def end(self) -> None:
        self._monkeypatch.undo()


class Env:
    def __init__(self, *, claims: int = 1, goal_budgets: Mapping[str, int] | None = None, **runtime: Any) -> None:
        self.clock = Clock()
        self.evidence = InMemoryEvidence()
        self.pipeline = Pipeline(self.evidence)
        self.pipeline.register(WS, PROG, "n")
        for number in range(claims):
            self.pipeline.stable_claims.add(self.evidence.add(WS, PROG, f"claim {number}"))
        self.runtime: BaseRuntime = in_memory_runtime(
            self.pipeline, evidence=self.evidence, clock=self.clock, goal_budgets=goal_budgets, **runtime
        )
        self.store, self.orch = self.runtime.store, self.runtime.orchestrator
        self.approvals, self.panic = self.runtime.approvals, self.runtime.panic
        self.goal_id = ""

    async def goal(self, mode: str = "draft", *, may_pay: bool = True, **fields: Any) -> str:
        spec = GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", mode=mode, **fields)  # type: ignore[arg-type]
        goal = await self.store.create_goal(spec)
        self.goal_id = goal.goal_id
        if spec.max_cycle_spend_micros and may_pay and mode != "approval":
            await allow_paying(self.runtime.permissions, goal, self.clock)
        return self.goal_id

    async def start(self, mode: str = "draft", **fields: Any) -> Cycle:
        await self.goal(mode, **fields)
        cycle = await self.orch.start_cycle(self.goal_id, OWNER)
        return await self.orch.run_until_blocked(cycle.cycle_id)

    async def tick(self, cycle: Cycle, times: int = 1, **time: float) -> Cycle:
        """This much later, what the runner does in so many rounds, two seconds apart."""
        self.clock.forward(**time)
        for _ in range(times):
            await self.orch.tick()
            self.clock.forward(seconds=2)
        return await self.store.get_cycle(cycle.cycle_id)

    async def lines(self, cycle: Cycle) -> list[str]:
        return [event.summary for event in await self.store.list_events(cycle.cycle_id)]

    async def notices(self) -> list[str]:
        return [one.summary for one in await self.store.list_notifications()]

    async def request(self, cycle: Cycle) -> Approval:
        assert cycle.pending_approval_id is not None
        return await self.store.get_approval(cycle.pending_approval_id)

    async def decide(self, cycle: Cycle, action: Any = "approve") -> None:
        request = await self.request(cycle)
        await self.approvals.decide(
            request.approval_id, actor=OWNER, action=action, reason="Looked at it", subject_sha256=request.subject_sha256
        )
