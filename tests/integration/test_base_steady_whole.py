"""Whole video cycles that go on by themselves, on real Temporal, PostgreSQL and FFmpeg. The tools are stand-ins, and an
outage is only one of the test's own client."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from temporalio.client import Client

from salience.shared.record import check_all
from salience.workflows import control_plane
from salience.base.postgres_record import PostgresRecord
from salience.shared.clock import utcnow
from salience.studio.production import VideoSettings
from support.studio_clips import needs_ffmpeg
from support.studio_postgres import DATABASE_URL, new_budget
from support.studio_productions import DOLLAR
from support.studio_runs import PaidMaker, until
from support.studio_whole import Studio, moving_clips

from integration.test_base_video_cycle import Making, making, video_jobs

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    return moving_clips(tmp_path_factory.mktemp("clips"))


class Outage:
    """The control plane's way to Temporal, cut as Temporal's own client tells it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.away = False
        connect: Callable[..., Awaitable[Any]] = Client.connect

        async def reach(*args: Any, **kwargs: Any) -> Any:
            if self.away:
                raise RuntimeError("Failed client connect: Server connection error")
            return await connect(*args, **kwargs)

        monkeypatch.setattr(control_plane.Client, "connect", reach)


async def fails_three_rounds(here: Making, cycle_id: str) -> None:
    """Looks at this cycle alone, since other tests' cycles may be in the same database."""
    orchestrator = here.stack.runtime.orchestrator
    for _ in range(3):
        with pytest.raises(RuntimeError) as error:
            await orchestrator.run_until_blocked(cycle_id)
        await orchestrator._count_failure(cycle_id, error.value)


async def its_time_comes(here: Making, cycle_id: str) -> None:
    orchestrator = here.stack.runtime.orchestrator
    clock, orchestrator._clock = orchestrator._clock, lambda: utcnow() + timedelta(minutes=2)
    assert await orchestrator._try_again(cycle_id) == 1
    orchestrator._clock = clock


@pytest.mark.parametrize("phase", ["plan", "make"])
async def test_an_outage_while_a_run_is_ordered_ends_by_itself_with_one_run(
    tmp_path: Path, clips: list[Path], monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    async with making(tmp_path, clips) as here:
        outage = Outage(monkeypatch)
        orchestrator = here.stack.runtime.orchestrator
        if phase == "plan":
            here.before_the_brief = lambda: setattr(outage, "away", True)
            cycle_id = await here.start()
        else:
            cycle_id = await here.start()
            async with asyncio.timeout(60):
                while (await here.stack.runtime.store.get_cycle(cycle_id)).stage != "creative":
                    await orchestrator.advance(cycle_id)
                    await asyncio.sleep(0.1)
            outage.away = True
        await fails_three_rounds(here, cycle_id)
        outage.away = False
        cycle = await here.cycle(cycle_id)
        assert (cycle["state"], cycle["hold_cause"]) == ("held", "passing"), cycle["timeline"][-1]["summary"]
        await its_time_comes(here, cycle_id)
        cycle = await here.go_on(cycle_id)
        assert cycle["state"] == "ended_at_ceiling", cycle["timeline"][-1]["summary"]
        jobs = video_jobs(cycle["outputs"]["production_id"])
        assert [job[1:] for job in jobs] == [("plan", "succeeded"), ("make", "succeeded")]


async def paid_goal(here: Making, *, uses: int = 1) -> dict[str, Any]:
    settings = VideoSettings(aspect="1:1", tools={"shot": ("paid-maker",)}, item_limit_micros=DOLLAR)
    cycle_id = await here.start(
        max_cycle_spend_micros=DOLLAR,
        creative_budget_id=new_budget(here.stack.workspace_id, here.stack.program_id, 2 * DOLLAR),
        video=settings.model_dump(mode="json"),
    )
    cycle = await here.cycle(cycle_id)
    allowed = await here.stack.http.post(
        f"/v1/base/goals/{cycle['goal_id']}/permissions",
        json={
            "gate": "create", "most_micros": 6 * DOLLAR // 10, "uses": uses,
            "until": (utcnow() + timedelta(days=1)).isoformat(),
        },
    )
    assert allowed.status_code == 201, allowed.text
    return cycle


async def test_a_paid_video_is_made_on_what_was_allowed_ahead_and_all_of_it_is_on_record(
    tmp_path: Path, clips: list[Path]
) -> None:
    service = PaidMaker(clips)
    service.finished.set()

    def paid(tools: Studio) -> None:
        tools.footage = service

    async with making(tmp_path, clips, paid) as here:
        cycle = await here.go_on((await paid_goal(here))["cycle_id"])
        assert cycle["state"] == "ended_at_ceiling", cycle["timeline"][-1]["summary"]
        assert len(service.orders) == 2 and (await here.video(cycle))["spent_micros"] == DOLLAR // 10
        (used,) = (await here.stack.http.get(f"/v1/base/goals/{cycle['goal_id']}/permissions")).json()
        assert used["used"] == 1
        record = PostgresRecord(DATABASE_URL)
        assert await check_all(record, here.stack.workspace_id) is None
        found = [(one.kind, one.who) for one in await record.entries(here.stack.workspace_id)]
        assert ("decision", "allowed ahead by owner") in found
        assert found.count(("paid_start", "studio")) == found.count(("paid_outcome", "studio")) == 2
        assert found.index(("decision", "allowed ahead by owner")) < found.index(("paid_start", "studio"))


async def test_a_stop_lists_the_paid_job_that_goes_on_and_later_what_it_cost(tmp_path: Path, clips: list[Path]) -> None:
    service = PaidMaker(clips)

    def paid(tools: Studio) -> None:
        tools.footage = service

    async with making(tmp_path, clips, paid) as here:
        cycle_id = (await paid_goal(here))["cycle_id"]
        driving = asyncio.create_task(here.go_on(cycle_id))
        await asyncio.wait_for(service.reached.wait(), 60)
        answer = await here.stack.http.post(
            "/v1/base/stop-all", json={"workspace_id": here.stack.workspace_id, "reason": "Enough"}
        )
        await driving
        work = [one for one in answer.json()["stopped"]["work"] if one["state"] == "cannot_stop"]
        dear = [one for one in work if one["may_cost_micros"]]
        assert dear and all(one["may_cost_micros"] == DOLLAR // 10 for one in dear), work
        assert "Paid maker has it, and it cannot be stopped from here." in dear[0]["says"]
        assert answer.json()["status"]["all_quiet"] is False

        service.finished.set()

        async def status() -> dict[str, Any]:
            told = await here.stack.http.get("/v1/base/status", params={"workspace_id": here.stack.workspace_id})
            view: dict[str, Any] = told.json()
            return view

        async def is_quiet() -> bool:
            return bool((await status())["all_quiet"])

        await until(is_quiet, 90)
        (stopped,) = (await status())["work"]
        assert stopped["state"] == "stopped" and "It has cost $0." in stopped["says"]
