"""The PostgreSQL store does what the in-memory one does, and what only a database can prove."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
import pytest_asyncio

pytest.register_assert_rewrite("support.studio_store_cases")

from salience.base.store import Conflict  # noqa: E402
from salience.studio import postgres  # noqa: E402
from salience.studio.postgres import PostgresStudioStore  # noqa: E402
from salience.studio.postgres_rests import PostgresRests  # noqa: E402
from salience.studio.production import Production, RedoShot, SetLook, Take, recipe  # noqa: E402
from salience.studio.store import CannotRead  # noqa: E402
from support.studio_productions import production  # noqa: E402
from support.studio_postgres import DATABASE_URL, PostgresWorld, sql, wait_until_blocked  # noqa: E402
from support.studio_store_cases import ARM, CHECK, RestCases, StoreCases, claim, ready  # noqa: E402
from support.studio_worlds import Clock  # noqa: E402


@pytest_asyncio.fixture
async def world() -> PostgresWorld:
    return await PostgresWorld.make()


class TestPostgresStore(StoreCases):
    pass


class TestPostgresRests(RestCases):
    @pytest.fixture
    def clock(self) -> Clock:
        sql("DELETE FROM base_tool_rests")
        return Clock()

    @pytest.fixture
    def rests(self, clock: Clock) -> PostgresRests:
        return PostgresRests(DATABASE_URL, clock)


@pytest.mark.asyncio
async def test_a_rest_is_remembered_by_every_worker(world: PostgresWorld) -> None:
    sql("DELETE FROM base_tool_rests")
    clock = Clock()
    for _ in range(3):
        await PostgresRests(DATABASE_URL, clock).failed("maker", None)
    assert await PostgresRests(DATABASE_URL, clock).resting_until("maker") is not None


@pytest.mark.asyncio
async def test_two_connections_that_claim_at_the_same_moment_get_one_take(world: PostgresWorld) -> None:
    """Both have found nothing and are past every check when they meet, since a third connection holds them up."""
    video = await world.video()
    with psycopg.connect(DATABASE_URL) as blocker:
        # A free claim has nothing to wait for but the unique index, so its insert is held up there.
        blocker.execute(
            """
            INSERT INTO base_takes (id, production_id, part, recipe, try_number, state, price_micros, document)
            VALUES (gen_random_uuid(), %s, %s, %s, 1, 'starting', 0, '{}')
            """,
            (video.production_id, ARM, recipe(video, ARM)),
        )
        claims = [asyncio.create_task(claim(world, video)) for _ in range(2)]
        await asyncio.to_thread(wait_until_blocked, 2)
        blocker.rollback()
    (one, first), (other, second) = await asyncio.gather(*claims)
    assert sorted((first, second)) == [False, True]
    assert one == other
    assert await world.store.takes(video.production_id) == (one,)


@pytest.mark.asyncio
async def test_a_change_and_a_claim_at_the_same_moment_come_one_after_the_other(world: PostgresWorld) -> None:
    """Whichever is first, no take is started for a wish that was already replaced."""
    for _ in range(8):
        video = await world.video()
        change = world.store.change(
            video.production_id, expected_revision=1, changes=(RedoShot(shot_id="arm"),), changed_by="owner"
        )
        changed, claimed = await asyncio.gather(change, claim(world, video), return_exceptions=True)
        assert not isinstance(changed, BaseException)
        takes = await world.store.takes(video.production_id)
        if isinstance(claimed, BaseException):
            assert isinstance(claimed, Conflict) and takes == ()
        else:
            assert takes == (claimed[0],)


@pytest.mark.asyncio
async def test_two_changes_of_the_same_revision_cannot_both_be_made(world: PostgresWorld) -> None:
    video = await world.video()

    def change(look: str) -> Any:
        return world.store.change(
            video.production_id, expected_revision=1, changes=(SetLook(look=look),), changed_by="owner"
        )

    results = await asyncio.gather(*(change(f"look {n}") for n in range(5)), return_exceptions=True)
    assert sorted(isinstance(result, Conflict) for result in results) == [False] + [True] * 4
    assert (await world.store.get(video.production_id)).revision == 2
    assert len(await world.store.changes(video.production_id)) == 1


@pytest.mark.asyncio
async def test_what_was_changed_cannot_be_rewritten(world: PostgresWorld) -> None:
    video = await world.video()
    await world.store.change(
        video.production_id, expected_revision=1, changes=(SetLook(look="neon"),), changed_by="owner"
    )
    for statement in (
        "UPDATE base_production_changes SET changed_by = 'nobody' WHERE production_id = %s",
        "DELETE FROM base_production_changes WHERE production_id = %s",
    ):
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            sql(statement, (video.production_id,))


@pytest.mark.asyncio
async def test_the_database_itself_refuses_a_second_unfinished_take(world: PostgresWorld) -> None:
    video = await world.video()
    take, _ = await claim(world, video)
    with pytest.raises(psycopg.errors.UniqueViolation, match="uq_base_takes_unfinished"):
        sql(
            """
            INSERT INTO base_takes (id, production_id, part, recipe, try_number, state, price_micros, document)
            SELECT gen_random_uuid(), production_id, part, recipe, 2, 'unknown', 0, document FROM base_takes
            WHERE id = %s
            """,
            (take.take_id,),
        )
    with pytest.raises(psycopg.errors.CheckViolation, match="ck_base_takes_ended_is_settled"):
        sql("UPDATE base_takes SET state = 'failed' WHERE id = %s", (take.take_id,))


NEWER = "This was saved by a newer version of the program, so this version cannot read it."


@pytest.mark.asyncio
@pytest.mark.parametrize("table", ["base_productions", "base_takes", "base_production_changes", "base_renders"])
async def test_what_a_newer_version_saved_is_refused_with_a_sentence(world: PostgresWorld, table: str) -> None:
    video = await world.video()
    await claim(world, video)
    after = await world.store.change(
        video.production_id, expected_revision=1, changes=(SetLook(look="neon"),), changed_by="owner"
    )
    await world.store.add_render(after, file_sha256="a" * 64, seconds=12, takes={})
    read: dict[str, Callable[[str], Any]] = {
        "base_productions": world.store.get,
        "base_takes": world.store.takes,
        "base_production_changes": world.store.changes,
        "base_renders": world.store.renders,
    }
    await read[table](video.production_id)

    column = "id" if table == "base_productions" else "production_id"
    if table == "base_production_changes":
        sql("ALTER TABLE base_production_changes DISABLE TRIGGER USER")
    try:
        sql(
            f"""
            UPDATE {table} SET document = document || jsonb_build_object(
                'contract_version', replace(document->>'contract_version', '@v1', '@v2'), 'added_later', 1)
            WHERE {column} = %s
            """,
            (video.production_id,),
        )
    finally:
        if table == "base_production_changes":
            sql("ALTER TABLE base_production_changes ENABLE TRIGGER USER")

    with pytest.raises(CannotRead) as raised:
        await read[table](video.production_id)
    assert str(raised.value) == NEWER


@pytest.mark.asyncio
async def test_text_the_database_cannot_hold_does_not_lose_a_result(world: PostgresWorld) -> None:
    video = await world.video(headline="One\x00two \\u0000 three")
    assert (await world.store.get(video.production_id)).headline == "Onetwo \\u0000 three"
    take, _ = await claim(world, video)
    # A service that cuts its message in the middle of an emoji leaves half a letter.
    lost = await world.store.take_outcome_unknown(take.take_id, "It\x00 broke \ud83d")
    assert lost.reason == "It broke ?"
    # A number that cannot be kept as it is still names the same job every time.
    number = "job\x00-\ud83d"
    working = await world.store.job_started(take.take_id, number)
    assert await world.store.job_started(take.take_id, number) == working
    done = await world.store.take_ended(take.take_id, ready(reason="It\x00ended."), job_id=number)
    assert (done.state, done.reason) == ("ready", "Itended.")


@pytest.mark.asyncio
async def test_a_production_can_belong_to_a_cycle_and_names_only_what_exists(world: PostgresWorld) -> None:
    # A goal as the base keeps one, since whoever lists all goals has to be able to read it.
    spec = json.dumps({"workspace_id": world.workspace_id, "content_program_id": world.program_id, "niche": "n"})
    ((goal_id,),) = sql(
        "INSERT INTO base_goals (workspace_id, spec) VALUES (%s, %s) RETURNING id::text", (world.workspace_id, spec)
    )
    ((cycle_id,),) = sql(
        "INSERT INTO base_cycles (workspace_id, goal_id, state, stage) VALUES (%s, %s, 'running', 'brief') "
        "RETURNING id::text",
        (world.workspace_id, goal_id),
    )
    video = await world.video(cycle_id=cycle_id)
    assert (await world.store.get(video.production_id)).cycle_id == cycle_id
    for wrong in ("11111111-2222-3333-4444-555555555555", "not-an-id"):
        with pytest.raises(ValueError, match="must exist"):
            await world.video(cycle_id=wrong)


@pytest.mark.asyncio
async def test_a_budget_can_be_given_to_a_production_later(world: PostgresWorld) -> None:
    funded = await world.video(limit_micros=500)
    video = await world.video()
    saved = await world.store.save(video.model_copy(update={"budget_id": funded.budget_id}))
    assert saved.budget_id == funded.budget_id
    assert await world.store.left_micros(video.production_id) == 500


@pytest.mark.asyncio
async def test_times_come_from_the_database_and_takes_keep_their_order(world: PostgresWorld) -> None:
    video = await world.video()
    first, _ = await claim(world, video, ARM)
    second, _ = await claim(world, video, CHECK)
    ((now,),) = sql("SELECT clock_timestamp()")
    assert isinstance(first.made_at, datetime) and first.made_at < second.made_at < now
    takes: tuple[Take, ...] = await PostgresStudioStore(DATABASE_URL).takes(video.production_id)
    assert takes == (first, second)


@pytest.mark.asyncio
async def test_the_way_back_to_older_code_that_the_docs_tell_works() -> None:
    """Older code reads the whole document, and refuses what it does not know in it."""
    docs = (Path(__file__).parents[2] / "docs/dev/upgrading.md").read_text(encoding="utf-8")
    (statements,) = re.findall(r"^```sql\n(UPDATE base_productions .*?)```$", docs, re.MULTILINE | re.DOTALL)
    world = await PostgresWorld.make()
    shots = [shot.model_copy(update={"is_graphic": at == 1}) for at, shot in enumerate(production().shots)]
    video = await world.video(shots=tuple(shots))
    untouched = await world.video(shots=(), lines=())
    await claim(world, video)
    await world.store.give_up(video.production_id, "shot:arm", world.run_job_id)
    await world.store.keep_preview(video.production_id, video.revision, "a" * 64)

    def documents() -> tuple[dict[str, Any], dict[str, Any]]:
        ((of_video,),) = sql("SELECT document FROM base_productions WHERE id = %s", (video.production_id,))
        ((of_take,),) = sql("SELECT document FROM base_takes WHERE production_id = %s", (video.production_id,))
        return of_video, of_take

    of_video, of_take = documents()
    assert {"given_up", "preview"} <= of_video.keys() and "words" in of_take["order"]
    assert all("is_graphic" in shot for shot in of_video["shots"])
    with psycopg.connect(DATABASE_URL) as connection:
        # In one transaction that is undone, since it is about all videos that there are.
        connection.execute(statements)
        ((of_video,),) = connection.execute(
            "SELECT document FROM base_productions WHERE id = %s", (video.production_id,)
        ).fetchall()
        ((of_take,),) = connection.execute(
            "SELECT document FROM base_takes WHERE production_id = %s", (video.production_id,)
        ).fetchall()
        ((other,),) = connection.execute(
            "SELECT document FROM base_productions WHERE id = %s", (untouched.production_id,)
        ).fetchall()
        connection.rollback()
    assert not {"captions", "titles", "sound"} & of_video["settings"].keys()
    assert not {"given_up", "preview"} & of_video.keys() and "words" not in of_take["order"]
    assert not any("is_graphic" in shot for shot in of_video["shots"]) and other["shots"] == []
    columns = video.model_dump(include=set(postgres._PRODUCTION))
    read = Production.model_validate(columns | of_video)
    assert [shot.shot_id for shot in read.shots] == [shot.shot_id for shot in video.shots]
    assert read.lines == video.lines and not read.shots[1].is_graphic
