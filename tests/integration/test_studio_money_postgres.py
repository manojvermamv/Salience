"""The money of paid takes, in the same ledger the base counts its spending with."""

from __future__ import annotations

import asyncio
import random
from contextlib import suppress
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
import pytest_asyncio

pytest.register_assert_rewrite("support.studio_store_cases")

from salience.base.contracts import GoalSpec  # noqa: E402
from salience.base.postgres import PostgresBaseStore  # noqa: E402
from salience.base.postgres_budgets import PostgresBudgets  # noqa: E402
from salience.base.store import Conflict  # noqa: E402
from salience.governance.cost_repository import CostReservationRepository  # noqa: E402
from salience.observability.tracing import TraceContext  # noqa: E402
from salience.studio import postgres  # noqa: E402
from salience.studio.money import NotEnoughLeft  # noqa: E402
from salience.studio.postgres import PostgresStudioStore  # noqa: E402
from salience.studio.production import (  # noqa: E402
    Production,
    RedoShot,
    SettleUnknown,
    Take,
    recipe,
    shot_part,
)
from salience.workflows.persistence import CanonicalJobStore, CanonicalRun  # noqa: E402
from support.studio_postgres import (  # noqa: E402
    DATABASE_URL,
    PostgresWorld,
    ledger,
    new_budget,
    new_run,
    sql,
    wait_until_blocked,
    wait_until_idle,
)
from support.studio_productions import DOLLAR  # noqa: E402
from support.studio_store_cases import ARM, CHECK, MoneyCases, claim, end, failed, ready  # noqa: E402


@pytest_asyncio.fixture
async def world() -> PostgresWorld:
    return await PostgresWorld.make()


class TestPostgresMoney(MoneyCases):
    pass


# --- What the ledger holds


@pytest.mark.asyncio
async def test_the_ledger_tells_the_same_story_as_the_take(world: PostgresWorld) -> None:
    video = await world.video(limit_micros=DOLLAR)
    take, _ = await claim(world, video, micros=300_000)
    held = {"status": "reserved", "held": 300_000, "entries": [("estimated", None)], "provider": "paid-maker"}
    assert ledger(take) == held | {"effect": "submitting", "reference": None}

    await world.store.job_started(take.take_id, "job-1")
    await world.store.take_outcome_unknown(take.take_id, "The service forgot it.", job_id="job-1")
    assert ledger(take) == held | {"effect": "unknown", "reference": None}

    done = await world.store.take_ended(take.take_id, ready(120_000), job_id="job-1")
    assert ledger(done) == held | {
        "status": "settled",
        "entries": [("estimated", None), ("settlement", 120_000)],
        "effect": "completed",
        "reference": "job-1",
    }


@pytest.mark.asyncio
async def test_a_hold_that_is_given_back_is_released_and_an_overage_waits_for_approval(world: PostgresWorld) -> None:
    video = await world.video(limit_micros=2 * DOLLAR)
    unused, _ = await claim(world, video, ARM, micros=300_000)
    dear, _ = await claim(world, video, CHECK, micros=300_000)
    unused = await world.store.take_not_started(unused.take_id, "The service refused it.")
    dear = await end(world, dear, ready(900_000))

    row = ledger(unused)
    assert (row["status"], row["entries"], row["effect"]) == (
        "released",
        [("estimated", None), ("released", None)],
        "failed",
    )
    row = ledger(dear)
    assert (row["status"], row["entries"][-1]) == ("overage_pending_approval", ("settlement", 900_000))


@pytest.mark.asyncio
async def test_a_very_long_job_number_does_not_lose_a_charge(world: PostgresWorld) -> None:
    video = await world.video(limit_micros=DOLLAR)
    take, _ = await claim(world, video, micros=300_000)
    number = "j" * 1000
    done = await end(world, take, ready(1), job_id=number)
    assert done.job_id == number
    assert len(ledger(done)["reference"]) <= 255


@pytest.mark.asyncio
async def test_the_base_counts_what_a_video_holds_and_spends(world: PostgresWorld) -> None:
    """Through the base's own budget, from the goal's allowance down to one take."""
    goal_budget = new_budget(world.workspace_id, world.program_id, 3 * DOLLAR)
    base, budgets = PostgresBaseStore(DATABASE_URL), PostgresBudgets(DATABASE_URL)
    goal = await base.create_goal(
        GoalSpec(
            workspace_id=world.workspace_id,
            content_program_id=world.program_id,
            niche="n",
            max_cycle_spend_micros=DOLLAR,
            creative_budget_id=goal_budget,
        )
    )
    cycle = await base.create_cycle(goal.goal_id, [])
    budget = await budgets.open_cycle_budget(goal=goal, cycle_id=cycle.cycle_id)
    video = await world.video(cycle_id=cycle.cycle_id, budget_id=budget.budget_id)

    async def counted() -> int:
        spend = await budgets.cycle_spend(cycle.cycle_id)
        assert spend is not None and spend.limit_micros == DOLLAR
        return spend.committed_micros

    take, _ = await claim(world, video, micros=700_000)
    assert await counted() == 700_000
    with pytest.raises(NotEnoughLeft):
        await claim(world, video, CHECK, micros=300_001)
    await world.store.take_outcome_unknown(take.take_id, "No answer.")
    assert await counted() == 700_000
    await world.store.job_started(take.take_id, "job-1")
    await world.store.take_ended(take.take_id, ready(450_000), job_id="job-1")
    assert await counted() == 450_000


# --- Both or neither


@pytest.mark.asyncio
@pytest.mark.parametrize("last", ["hold_in_transaction", "_record_lineage"])
async def test_a_crash_while_claiming_leaves_neither_a_take_nor_a_hold(
    world: PostgresWorld, monkeypatch: pytest.MonkeyPatch, last: str
) -> None:
    video = await world.video(limit_micros=DOLLAR)
    real = getattr(CostReservationRepository, last)

    def crash(*given: Any, **named: Any) -> Any:
        real(*given, **named)  # everything is written, and then the worker dies before it is kept
        raise ConnectionAbortedError

    with monkeypatch.context() as broken:
        broken.setattr(CostReservationRepository, last, staticmethod(crash))
        with pytest.raises(ConnectionAbortedError):
            await claim(world, video, micros=300_000)

    assert await world.store.takes(video.production_id) == ()
    assert sql("SELECT 1 FROM budget_reservations WHERE budget_id = %s", (video.budget_id,)) == []
    assert sql("SELECT 1 FROM external_effects WHERE job_id = %s", (world.run_job_id,)) == []
    # So the next worker may start it.
    _, mine = await claim(world, video, micros=300_000)
    assert mine


@pytest.mark.asyncio
async def test_a_connection_that_dies_while_claiming_leaves_nothing_and_blocks_nobody(world: PostgresWorld) -> None:
    video = await world.video(limit_micros=DOLLAR)
    with psycopg.connect(DATABASE_URL) as blocker:
        blocker.execute("SELECT 1 FROM budgets WHERE id = %s FOR UPDATE", (video.budget_id,))
        dying = asyncio.create_task(claim(world, video, micros=300_000))
        await asyncio.to_thread(wait_until_blocked, 1)
        sql(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock'"
        )
        with pytest.raises(psycopg.OperationalError):
            await dying
    assert await world.store.takes(video.production_id) == ()
    _, mine = await claim(world, video, micros=300_000)
    assert mine and await world.committed(video) == 300_000


@pytest.mark.asyncio
@pytest.mark.parametrize("stops", [1, 3])
@pytest.mark.parametrize("limit_micros", [DOLLAR, 1], ids=["enough money", "too little money"])
async def test_a_claim_that_is_stopped_before_it_answers_leaves_no_money_held(
    world: PostgresWorld, limit_micros: int, stops: int
) -> None:
    """The database finishes what it was asked, but nobody was told, so nobody will start the tool."""
    video = await world.video(limit_micros=limit_micros)
    with psycopg.connect(DATABASE_URL) as blocker:
        blocker.execute("SELECT 1 FROM budgets WHERE id = %s FOR UPDATE", (video.budget_id,))
        claiming = asyncio.create_task(claim(world, video, micros=300_000))
        await asyncio.to_thread(wait_until_blocked, 1)
        for _ in range(stops):
            claiming.cancel()
            await asyncio.sleep(0.02)
    with pytest.raises(asyncio.CancelledError):
        await claiming
    await until_nothing_is_starting(world, video)

    takes = await world.store.takes(video.production_id)
    assert [(take.state, take.charged_micros) for take in takes] == ([("cancelled", 0)] if limit_micros > 1 else [])
    assert await world.committed(video) == 0


async def until_nothing_is_starting(world: PostgresWorld, video: Production) -> None:
    """Until what a stop left to be put right has been, or for two seconds."""
    await asyncio.to_thread(wait_until_idle)
    for _ in range(100):
        if not any(take.state == "starting" for take in await world.store.takes(video.production_id)):
            return
        await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_a_stopped_claim_that_another_worker_has_begun_is_left_to_it(
    world: PostgresWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await world.video(limit_micros=DOLLAR)
    give_back = PostgresStudioStore.take_not_started

    async def much_later(store: PostgresStudioStore, take_id: str, reason: str) -> Take:
        await world.store.start_begun(take_id)  # this process slept, and another worker took over
        return await give_back(store, take_id, reason)

    with psycopg.connect(DATABASE_URL) as blocker:
        blocker.execute("SELECT 1 FROM budgets WHERE id = %s FOR UPDATE", (video.budget_id,))
        claiming = asyncio.create_task(claim(world, video, micros=300_000))
        await asyncio.to_thread(wait_until_blocked, 1)
        monkeypatch.setattr(PostgresStudioStore, "take_not_started", much_later)
        claiming.cancel()
    with pytest.raises(asyncio.CancelledError):
        await claiming
    (take,) = await world.store.takes(video.production_id)
    assert (take.state, take.starts_begun, await world.committed(video)) == ("starting", 1, 300_000)


@pytest.mark.asyncio
async def test_a_stopped_claim_does_not_touch_the_take_of_another_worker(world: PostgresWorld) -> None:
    video = await world.video(limit_micros=DOLLAR)
    take, _ = await claim(world, video, micros=300_000)
    with psycopg.connect(DATABASE_URL) as blocker:
        blocker.execute("SELECT 1 FROM budgets WHERE id = %s FOR UPDATE", (video.budget_id,))
        claiming = asyncio.create_task(claim(world, video, micros=300_000))
        await asyncio.to_thread(wait_until_blocked, 1)
        claiming.cancel()
    with pytest.raises(asyncio.CancelledError):
        await claiming
    await asyncio.to_thread(wait_until_idle)
    assert await world.store.takes(video.production_id) == (take,)


@pytest.mark.asyncio
async def test_a_crash_while_settling_leaves_the_take_unfinished_and_its_money_held(
    world: PostgresWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await world.video(limit_micros=DOLLAR)
    take, _ = await claim(world, video, micros=300_000)
    take = await world.store.job_started(take.take_id, "job-1")
    real = CostReservationRepository.settle_in_transaction

    def crash(*given: Any, **named: Any) -> Any:
        real(*given, **named)
        raise ConnectionAbortedError

    with monkeypatch.context() as broken:
        broken.setattr(CostReservationRepository, "settle_in_transaction", staticmethod(crash))
        with pytest.raises(ConnectionAbortedError):
            await world.store.take_ended(take.take_id, ready(120_000), job_id="job-1")

    assert await world.store.takes(video.production_id) == (take,)
    assert await world.committed(video) == 300_000
    await world.store.take_ended(take.take_id, ready(120_000), job_id="job-1")
    assert await world.committed(video) == 120_000


# --- At the same moment


@pytest.mark.asyncio
@pytest.mark.parametrize("isolation", ["read committed", "repeatable read", "serializable"])
async def test_two_connections_cannot_both_hold_the_last_of_the_money(isolation: str) -> None:
    """Both wait for the budget at once. The second sees what the first one held, whatever the database's default."""
    world = await PostgresWorld.make(isolation=isolation)
    video = await world.video(limit_micros=500_000)
    with psycopg.connect(DATABASE_URL) as blocker:
        blocker.execute("SELECT 1 FROM budgets WHERE id = %s FOR UPDATE", (video.budget_id,))
        claims = [asyncio.create_task(claim(world, video, part, micros=300_000)) for part in (ARM, CHECK)]
        await asyncio.to_thread(wait_until_blocked, 2)
    results = await asyncio.gather(*claims, return_exceptions=True)
    assert sorted(type(result).__name__ for result in results) == ["NotEnoughLeft", "tuple"]
    assert await world.committed(video) == 300_000
    assert len(await world.store.takes(video.production_id)) == 1


@pytest.mark.asyncio
async def test_two_connections_that_claim_one_paid_part_hold_its_price_once(world: PostgresWorld) -> None:
    video = await world.video(limit_micros=DOLLAR)
    with psycopg.connect(DATABASE_URL) as blocker:
        blocker.execute("SELECT 1 FROM budgets WHERE id = %s FOR UPDATE", (video.budget_id,))
        claims = [asyncio.create_task(claim(world, video, micros=300_000)) for _ in range(2)]
        await asyncio.to_thread(wait_until_blocked, 2)
    (one, first), (other, second) = await asyncio.gather(*claims)
    assert one == other and sorted((first, second)) == [False, True]
    assert ledger(one)["held"] == await world.committed(video) == 300_000


@pytest.mark.asyncio
@pytest.mark.parametrize("micros", [0, 300_000], ids=["free", "paid"])
async def test_a_take_that_two_connections_end_at_once_is_settled_once(world: PostgresWorld, micros: int) -> None:
    video = await world.video(limit_micros=DOLLAR)
    take, _ = await claim(world, video, micros=micros)
    await world.store.job_started(take.take_id, "job-1")
    with psycopg.connect(DATABASE_URL) as blocker:
        blocker.execute("SELECT 1 FROM base_takes WHERE id = %s FOR UPDATE", (take.take_id,))
        endings = [
            asyncio.create_task(world.store.take_ended(take.take_id, ending, job_id="job-1"))
            for ending in (ready(120_000), failed(0))
        ]
        await asyncio.to_thread(wait_until_blocked, 2)
    one, other = await asyncio.gather(*endings)
    assert one == other and await world.store.takes(video.production_id) == (one,)
    if micros:
        assert [kind for kind, _ in ledger(one)["entries"]] == ["estimated", "settlement"]
        assert await world.committed(video) == one.charged_micros


@pytest.mark.asyncio
async def test_a_person_and_a_job_number_at_the_same_moment_do_not_settle_a_running_job(world: PostgresWorld) -> None:
    """The person says that it did not run just when its number turns up. One of the two is told that it is too late."""
    for _ in range(6):
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        await world.store.take_outcome_unknown(take.take_id, "No answer.")
        told = SettleUnknown(take_id=take.take_id, charged_micros=None)
        results = await asyncio.gather(
            world.store.job_started(take.take_id, "job-1"),
            world.store.change(video.production_id, expected_revision=1, changes=(told,), changed_by="owner"),
            return_exceptions=True,
        )
        assert sorted(isinstance(result, Exception) for result in results) == [False, True]
        (now,) = await world.store.takes(video.production_id)
        assert (now.state, await world.committed(video)) in (("working", 300_000), ("failed", 0))


@pytest.mark.asyncio
async def test_a_change_waits_for_a_paid_claim_that_has_already_looked_at_the_wish(world: PostgresWorld) -> None:
    video = await world.video(limit_micros=DOLLAR)
    with psycopg.connect(DATABASE_URL) as blocker:
        blocker.execute("SELECT 1 FROM budgets WHERE id = %s FOR UPDATE", (video.budget_id,))
        claiming = asyncio.create_task(claim(world, video, micros=300_000))
        await asyncio.to_thread(wait_until_blocked, 1)
        changing = asyncio.create_task(
            world.store.change(
                video.production_id, expected_revision=1, changes=(RedoShot(shot_id="arm"),), changed_by="owner"
            )
        )
        # If it did not wait, the claim would go on to pay for what is no longer wanted.
        await asyncio.to_thread(wait_until_blocked, 2)
    take, mine = await claiming
    assert mine and take.recipe == recipe(video, ARM) != recipe(await changing, ARM)


@pytest.mark.asyncio
async def test_ending_one_try_while_the_next_is_claimed_does_not_deadlock(
    world: PostgresWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(postgres, "_TRIES", 1)
    for number in range(8):
        video = await world.video(limit_micros=10 * DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        await world.store.job_started(take.take_id, "job-1")
        done, claimed = await asyncio.gather(
            world.store.take_ended(take.take_id, failed(number), job_id="job-1"),
            claim(world, video, micros=300_000, try_number=2),
        )
        assert done.charged_micros == number
        assert claimed[1] == (claimed[0].take_id != take.take_id)


@pytest.mark.asyncio
async def test_many_workers_on_one_video_leave_the_books_right(world: PostgresWorld) -> None:
    video = await world.video(limit_micros=2 * DOLLAR)
    dice = random.Random(3)
    parts = [shot_part(name) for name in ("arm", "check", "street")]

    async def worker(part: str, seed: int) -> None:
        for try_number in (1, 2, 3):
            try:
                take, mine = await claim(world, video, part, micros=100_000, try_number=try_number)
            except NotEnoughLeft:
                return
            # Whoever is faster notes the number, and both end the same job.
            await world.store.progress(video.production_id, f"Making try {try_number}.")
            with suppress(Conflict):
                await world.store.job_started(take.take_id, f"{part}-{try_number}")
            await world.store.take_ended(take.take_id, failed(seed * 1000), job_id=f"{part}-{try_number}")

    await asyncio.gather(*(worker(part, dice.randint(0, 90)) for part in parts for _ in range(3)))

    takes = await world.store.takes(video.production_id)
    assert len(takes) == 9 and not any(take.unfinished for take in takes)
    assert await world.committed(video) == sum(take.charged_micros or 0 for take in takes)


@pytest.mark.asyncio
async def test_a_step_that_ends_a_deadlock_is_made_again(world: PostgresWorld) -> None:
    """Some other transaction holds the run's job and then wants the budget, which is the other way round."""
    video = await world.video(limit_micros=DOLLAR)
    with psycopg.connect(DATABASE_URL) as other:
        other.execute("SELECT 1 FROM jobs WHERE id = %s FOR UPDATE", (world.run_job_id,))
        claiming = asyncio.create_task(claim(world, video, micros=300_000))
        await asyncio.to_thread(wait_until_blocked, 1)
        await asyncio.to_thread(
            other.execute, "SELECT 1 FROM budgets WHERE id = %s FOR UPDATE", (video.budget_id,)
        )
    take, mine = await claiming
    assert mine and await world.store.takes(video.production_id) == (take,)
    assert ledger(take)["held"] == await world.committed(video) == 300_000


@pytest.mark.asyncio
async def test_checkpoints_of_the_run_do_not_get_in_the_way_of_its_takes(
    world: PostgresWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(postgres, "_TRIES", 1)
    video = await world.video(limit_micros=DOLLAR)
    jobs = CanonicalJobStore(DATABASE_URL)
    ((workflow_run_id, trace_id),) = sql(
        "SELECT workflow_run_id, trace_id FROM jobs WHERE id = %s", (world.run_job_id,)
    )
    run = CanonicalRun(
        UUID(world.workspace_id),
        UUID(world.program_id),
        UUID(world.run_job_id),
        workflow_run_id,
        TraceContext(trace_id=trace_id, span_id="0" * 16),
    )

    async def checkpoints() -> None:
        # One at a time: two at once take the same number, and one of them fails.
        for _ in range(40):
            await jobs.checkpoint(run, "studio.shot")

    await asyncio.gather(checkpoints(), *(start_and_end(world, video, part, 12) for part in (ARM, CHECK)))
    assert await world.committed(video) == 0
    assert len(await world.store.takes(video.production_id)) == 24


@pytest.mark.asyncio
async def test_two_videos_with_budgets_of_their_own_can_be_made_in_one_run(
    world: PostgresWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(postgres, "_TRIES", 1)
    videos = [await world.video(limit_micros=DOLLAR) for _ in range(3)]
    await asyncio.gather(*(start_and_end(world, video, ARM, 12) for video in videos))
    assert [await world.committed(video) for video in videos] == [0, 0, 0]


async def start_and_end(world: PostgresWorld, video: Production, part: str, tries: int) -> None:
    """Go through every step that writes to the ledger, again and again."""
    for number in range(1, tries + 1):
        take, mine = await claim(world, video, part, micros=10, try_number=number)
        assert mine
        if number % 3:
            await end(world, take, failed(0))
        else:
            await world.store.take_not_started(take.take_id, "It was not needed.")


@pytest.mark.asyncio
async def test_settling_two_takes_while_one_of_them_ends_does_not_deadlock(
    world: PostgresWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(postgres, "_TRIES", 1)  # so that a deadlock is seen and not just tried again
    video = await world.video(limit_micros=DOLLAR)
    lost = []
    for part in (ARM, CHECK):
        take, _ = await claim(world, video, part, micros=300_000)
        await world.store.job_started(take.take_id, f"job-of-{part}")
        lost.append(await world.store.take_outcome_unknown(take.take_id, "No answer.", job_id=f"job-of-{part}"))
    told = tuple(SettleUnknown(take_id=take.take_id, charged_micros=None) for take in lost)

    with psycopg.connect(DATABASE_URL) as blocker:
        # The change has the budget and the first take, and waits for the run's job.
        blocker.execute("SELECT 1 FROM jobs WHERE id = %s FOR UPDATE", (world.run_job_id,))
        changing = asyncio.create_task(
            world.store.change(video.production_id, expected_revision=1, changes=told, changed_by="owner")
        )
        await asyncio.to_thread(wait_until_blocked, 1)
        ending = asyncio.create_task(world.store.take_ended(lost[1].take_id, ready(5), job_id=lost[1].job_id))
        await asyncio.to_thread(wait_until_blocked, 2)
    await changing
    assert (await ending).reason == "It did not run."
    assert await world.committed(video) == 0


# --- Only with a budget and a run of its own workspace


@pytest.mark.asyncio
async def test_a_video_cannot_be_given_a_budget_or_place_that_is_not_its_own(world: PostgresWorld) -> None:
    stranger = await PostgresWorld.make()
    other_program = await CanonicalJobStore(DATABASE_URL).create_content_program(
        workspace_id=world.workspace_id, slug="other", name="Other", niche="n"
    )
    theirs = new_budget(stranger.workspace_id, None, DOLLAR)
    of_another_program = new_budget(world.workspace_id, other_program.content_program_id, DOLLAR)
    video = await world.video()

    for budget_id in (theirs, of_another_program):
        with pytest.raises(ValueError, match="its own workspace and program"):
            await world.video(budget_id=budget_id)
        with pytest.raises(ValueError, match="its own workspace and program"):
            await world.store.save(video.model_copy(update={"budget_id": budget_id}))
    for missing in (str(uuid4()), "not-an-id"):
        with pytest.raises(ValueError, match="must exist"):
            await world.store.save(video.model_copy(update={"budget_id": missing}))
    with pytest.raises(ValueError, match="its own workspace"):
        await world.video(content_program_id=stranger.program_id)
    assert await world.store.get(video.production_id) == video

    # A budget of the whole workspace is fine for any of its programs.
    ours = new_budget(world.workspace_id, None, DOLLAR)
    _, mine = await claim(world, await world.video(budget_id=ours), micros=1)
    assert mine


@pytest.mark.asyncio
async def test_the_ledger_itself_holds_nothing_across_workspaces_or_for_a_run_that_is_not_there(
    world: PostgresWorld,
) -> None:
    stranger = await PostgresWorld.make()
    other_program = await CanonicalJobStore(DATABASE_URL).create_content_program(
        workspace_id=world.workspace_id, slug="other", name="Other", niche="n"
    )
    theirs = new_budget(stranger.workspace_id, None, DOLLAR)
    of_another_program = new_budget(world.workspace_id, other_program.content_program_id, DOLLAR)
    ours = new_budget(world.workspace_id, None, DOLLAR)
    cases = (
        (theirs, world.run_job_id),
        (theirs, stranger.run_job_id),
        (of_another_program, world.run_job_id),
        (ours, stranger.run_job_id),
        (ours, str(uuid4())),
    )
    for budget_id, run_job_id in cases:
        video = await world.video()
        # Past the store's own check, as if a budget had been moved.
        sql("UPDATE base_productions SET budget_id = %s WHERE id = %s", (budget_id, video.production_id))
        video = await world.store.get(video.production_id)
        run = PostgresWorld(PostgresStudioStore(DATABASE_URL), world.workspace_id, world.program_id, run_job_id)
        with pytest.raises(ValueError, match="same workspace"):
            await claim(run, video, micros=1)
        assert await world.store.takes(video.production_id) == ()
        assert await world.committed(video) == 0


@pytest.mark.asyncio
async def test_a_later_run_can_end_what_an_earlier_one_started(world: PostgresWorld) -> None:
    video = await world.video(limit_micros=DOLLAR)
    take, _ = await claim(world, video, micros=300_000)
    second_run = new_run(world.workspace_id, world.program_id)
    again = PostgresWorld(PostgresStudioStore(DATABASE_URL), world.workspace_id, world.program_id, second_run)
    found, mine = await claim(again, video, micros=300_000)
    assert (found, mine, found.run_job_id) == (take, False, world.run_job_id)
    done = await end(again, take, ready(5))
    assert ledger(done)["entries"][-1] == ("settlement", 5)
