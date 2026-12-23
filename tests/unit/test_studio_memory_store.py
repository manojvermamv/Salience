"""The in-memory store, which tests of the maker use in place of PostgreSQL."""

from __future__ import annotations

import asyncio
import random
from collections import Counter
from contextlib import suppress

import pytest

pytest.register_assert_rewrite("support.studio_store_cases")

from salience.base.store import Conflict  # noqa: E402
from salience.studio.contracts import ToolCard  # noqa: E402
from salience.studio.money import spent_micros  # noqa: E402
from salience.studio.router import InMemoryRests  # noqa: E402
from salience.studio.store import CannotRead, InMemoryStudioStore, read_as  # noqa: E402
from salience.studio.production import Production  # noqa: E402
from support.studio_productions import DOLLAR, PAID_CARD, SAME_KEY_CARD, production  # noqa: E402
from support.studio_store_cases import RestCases, StoreCases, World, claim, failed  # noqa: E402
from support.studio_worlds import Clock, InMemoryWorld  # noqa: E402


class TestInMemoryStore(StoreCases):
    @pytest.fixture
    def world(self) -> World:
        return InMemoryWorld(InMemoryStudioStore())


class TestInMemoryRests(RestCases):
    @pytest.fixture
    def clock(self) -> Clock:
        return Clock()

    @pytest.fixture
    def rests(self, clock: Clock) -> InMemoryRests:
        return InMemoryRests(clock)


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", [PAID_CARD, SAME_KEY_CARD], ids=["could make it twice", "same key, same job"])
async def test_what_a_service_accepted_is_never_given_back_whoever_dies_or_sleeps(tool: ToolCard) -> None:
    """Workers follow the rules of the store around a service that alone knows what it accepted."""
    ends: Counter[str] = Counter()
    for seed in range(300):
        dice = random.Random(seed)
        world = InMemoryWorld(InMemoryStudioStore())
        video = await world.video(limit_micros=DOLLAR)
        started: list[str] = []
        accepted: set[str] = set()
        numbered: set[str] = set()

        async def worker() -> None:
            async def goes_on() -> bool:
                for _ in range(dice.randrange(6)):
                    await asyncio.sleep(0)
                return dice.random() < 0.85

            store = world.store
            take, mine = await claim(world, video, tool=tool, micros=300_000)
            if not await goes_on() or take.state != "starting":
                return
            if mine and dice.random() < 0.2:
                with suppress(Conflict):
                    await store.take_not_started(take.take_id, "It was not started in time.")
                return
            try:
                await store.start_begun(take.take_id)
            except Conflict:
                await store.take_outcome_unknown(take.take_id, "It may have been started.")
                return
            if not await goes_on():
                return
            started.append(take.take_id)
            answer = dice.choice(("a number", "refused", "a failed job", "accepted, but the answer is lost"))
            if answer not in ("refused", "a failed job"):
                accepted.add(take.take_id)
            if not await goes_on():
                return
            if answer == "refused":
                await store.take_start_refused(take.take_id, "It could not be reached.")
            elif answer == "a failed job":
                await store.take_start_refused(take.take_id, "It is busy.", charged_micros=dice.choice((0, None)))
                with suppress(Conflict):
                    # A worker that does not know better must not do harm either.
                    await store.take_ended(take.take_id, failed(0))
            elif answer == "a number":
                numbered.add(take.take_id)
                await store.job_started(take.take_id, f"job-of-{take.take_id}")
            else:
                await store.take_outcome_unknown(take.take_id, "The answer was lost.")

        await asyncio.gather(*(worker() for _ in range(4)))
        for take in await world.store.takes(video.production_id):
            ends[take.state] += 1
            if take.take_id in accepted:
                assert take.unfinished, (seed, take.state)
            if take.take_id in numbered:
                # The job runs, and nobody has said yet that it ended.
                assert take.state == "working", (seed, take.state)
            if not tool.same_key_same_job:
                assert started.count(take.take_id) <= 1, seed
        assert await world.committed(video) == spent_micros(await world.store.takes(video.production_id))
    ends["failed"] += ends["cancelled"]  # refused, or never started
    assert all(ends[state] > 20 for state in ("working", "unknown", "failed")), ends


def test_a_document_of_a_newer_version_is_refused_with_a_sentence() -> None:
    document = production().model_dump(mode="json") | {"contract_version": "Production@v2", "new": 1}
    with pytest.raises(CannotRead) as raised:
        read_as(Production, document)
    assert str(raised.value) == "This was saved by a newer version of the program, so this version cannot read it."


@pytest.mark.parametrize("broken", [{"contract_version": "Take@v1"}, {"contract_version": None}, {"topic": ""}])
def test_a_document_that_is_something_else_is_refused_with_a_sentence(broken: dict[str, object]) -> None:
    with pytest.raises(CannotRead) as raised:
        read_as(Production, production().model_dump(mode="json") | broken)
    assert str(raised.value) == "What was saved is damaged, so it cannot be read."
