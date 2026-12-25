"""What a stop did, for each piece of work: stopped, not to be stopped, or already out."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from salience.base.contracts import Actor
from salience.base.panic import Work
from salience.studio.money import InMemoryTakeMoney
from salience.studio.production import Take, recipe, shot_part
from salience.studio.store import Ending
from support.places import ScriptedPlace
from support.posting_pipeline import PostingEnv
from support.steady import Env as Plain
from support.studio_productions import ORDER, PAID, card, option
from support.video_pipeline import BUDGET, WS, Env, build

OWNER = Actor("owner")
SPENDING: dict[str, Any] = {"max_cycle_spend_micros": 5_000_000, "creative_budget_id": BUDGET}


async def making_with_a_paid_job(env: Env) -> tuple[Any, Take]:
    """A video that is being made, with a paid job of a service in it."""
    env.pipeline.answers = [{}, {"state": "running"}]
    cycle = await env.start()
    cycle = await env.answer(cycle)
    assert cycle.stage == "creative" and cycle.state == "running"
    video = await env.video(cycle)
    money = env.videos.money
    assert isinstance(money, InMemoryTakeMoney) and video.budget_id is not None
    money.limits[video.budget_id] = 5_000_000
    part = shot_part("shot-1")
    take, _ = await env.videos.claim_take(
        video.production_id, part, recipe(video, part), try_number=1, card=card(charge=PAID), order=ORDER,
        option=option(micros=400_000), run_job_id=cycle.data["creative_job_id"], most_micros=2_400_000,
    )
    await env.videos.start_begun(take.take_id)
    return cycle, await env.videos.job_started(take.take_id, "job-1")


def of(work: list[Work], state: str) -> list[Work]:
    return [one for one in work if one.state == state]


@pytest.mark.asyncio
async def test_a_paid_job_that_cannot_be_stopped_is_listed_and_later_what_it_cost() -> None:
    env = await build("draft", **SPENDING)
    env.pipeline.shot_micros = 400_000
    env.pipeline.slow_cancel = True
    cycle, take = await making_with_a_paid_job(env)
    result = await env.panic.stop_all(WS, OWNER, "Enough")
    (run,), (paid,) = of(result.work, "asked"), of(result.work, "cannot_stop")
    assert "asked to stop just now" in run.says and "has not said yet that it stopped" in run.says
    assert paid.may_cost_micros == 400_000 and paid.says.endswith("may still cost up to $0.40.")
    status = await env.panic.status(WS)
    assert status.all_quiet is False and status.work == [paid, run]

    # The service finishes its job all the same, and the run confirms its stop.
    await env.videos.take_ended(
        take.take_id, Ending(state="cancelled", charged_micros=300_000, reason="It was stopped."), job_id="job-1"
    )
    env.pipeline.slow_cancel = False
    await env.pipeline.cancel_creative(cycle.data["creative_job_id"])
    status = await env.panic.status(WS)
    assert status.all_quiet is True
    (done,) = status.work
    assert (done.state, done.may_cost_micros) == ("stopped", 0) and "It has cost $0.30." in done.says


@pytest.mark.asyncio
async def test_a_paid_job_of_which_nobody_knows_is_not_quiet_until_somebody_says() -> None:
    env = await build("draft", **SPENDING)
    env.pipeline.shot_micros = 400_000
    cycle, take = await making_with_a_paid_job(env)
    await env.videos.take_outcome_unknown(take.take_id, "The service forgot it.", job_id="job-1")
    result = await env.panic.stop_all(WS, OWNER, "Enough")
    (unknown,) = of(result.work, "cannot_stop")
    assert "Nobody knows" in unknown.says and unknown.may_cost_micros == 400_000
    assert (await env.panic.status(WS)).all_quiet is False
    from salience.studio.production import SettleUnknown

    video = await env.video(cycle)
    await env.orch.change_video(
        video.production_id, OWNER, expected_revision=video.revision,
        changes=[SettleUnknown(take_id=take.take_id, charged_micros=0)],
    )
    assert (await env.panic.status(WS)).all_quiet is True


@pytest.mark.asyncio
async def test_a_stop_is_confirmed_only_by_the_worker_however_long_that_takes() -> None:
    env = Plain()
    env.pipeline.stall.add("research")
    env.pipeline.slow_cancel = True
    await env.start()
    result = await env.panic.stop_all(WS, OWNER, "Enough")
    # Whether it can be stopped is not known yet.
    assert [one.state for one in result.work] == ["asked"] and result.work[0].may_cost_micros == 0
    assert (await env.panic.status(WS)).all_quiet is False
    env.clock.forward(days=3)
    status = await env.panic.status(WS)
    assert status.all_quiet is False and [one.state for one in status.work] == ["cannot_stop"]
    env.pipeline.slow_cancel = False
    (job_id,) = env.pipeline._intelligence_runs
    await env.pipeline.cancel_intelligence(job_id)
    status = await env.panic.status(WS)
    assert status.all_quiet is True and status.work == []


@pytest.mark.asyncio
async def test_what_did_stop_is_said_for_each_cycle() -> None:
    env = Plain()
    await env.start("approval")
    await env.start("approval")
    result = await env.panic.stop_all(WS, OWNER, "Enough")
    assert [(one.state, one.says) for one in result.work] == [("stopped", "“n” was stopped.")] * 2
    assert (await env.panic.stop_all(WS, OWNER, "Enough")).work == []


@pytest.mark.asyncio
async def test_a_live_post_is_already_out_with_its_address_and_how_to_take_it_down(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {"paper": ScriptedPlace()})
    cycle = await env.allowed("autonomous", ["paper"])
    for _ in range(4):
        cycle = await env.go_on(cycle, minutes=2)
    row = await env.row(cycle)
    assert row.state == "live", row
    result = await env.panic.stop_all(WS, OWNER, "Enough")
    (out,) = of(result.work, "already_out")
    assert out.address == row.address and f"content base post take-down {row.row_id}" in out.says
    assert (await env.panic.status(WS)).all_quiet is True


@pytest.mark.asyncio
async def test_a_status_that_cannot_read_the_takes_is_not_quiet(monkeypatch: Any) -> None:
    env = await build("draft", **SPENDING)
    env.pipeline.shot_micros = 400_000
    await making_with_a_paid_job(env)

    async def broken(production_id: str) -> Any:
        raise RuntimeError("away")

    monkeypatch.setattr(env.videos, "takes", broken)
    await env.panic.stop_all(WS, OWNER, "Enough")
    status = await env.panic.status(WS)
    assert status.all_quiet is False and "could not be read" in status.work[0].says


@pytest.mark.asyncio
async def test_a_run_whose_cycle_was_over_before_is_asked_too() -> None:
    env = Plain()
    env.pipeline.stall.add("research")
    env.pipeline.slow_cancel = True
    cycle = await env.start()
    await env.store.save_cycle(replace(await env.store.get_cycle(cycle.cycle_id), state="failed"), [])
    (before,) = (await env.panic.status(WS)).work
    assert before.state == "cannot_stop" and "this goes on although it was to be over" in before.says
    (asked,) = (await env.panic.stop_all(WS, OWNER, "Enough")).work
    assert asked.state == "asked" and "asked to stop just now. It has not said yet that it stopped." in asked.says
    env.clock.forward(minutes=11)
    (late,) = (await env.panic.status(WS)).work
    assert late.state == "cannot_stop" and "asked to stop 11 minutes ago" in late.says and "Stop it again" in late.says
    (again,) = (await env.panic.stop_all(WS, OWNER, "Enough")).work
    assert again.state == "cannot_stop"  # it was told so before, and did not stop
