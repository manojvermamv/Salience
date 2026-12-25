"""What every studio store must do. The in-memory one and the PostgreSQL one run the same cases."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol
from uuid import uuid4

import pytest

from salience.base.store import Conflict, NotFound
from salience.studio.contracts import Check, Option, Source, ToolCard, WordTime
from salience.studio.library import made_of
from salience.studio.money import NotEnoughLeft, OthersMissing, spent_micros
from salience.studio.production import (
    ChangeRefused,
    ChooseTake,
    LockShot,
    Production,
    RedoShot,
    SetLine,
    SetLook,
    SetShot,
    SettleUnknown,
    Take,
    current_take,
    recipe,
    shot_part,
)
from salience.studio.router import ToolRests
from salience.studio.store import Ending, StudioStore
from support.studio_productions import (
    CLIP,
    DOLLAR,
    ORDER,
    PAID_CARD,
    SAME_KEY_CARD,
    START,
    card,
    option,
    production,
)

ARM, CHECK = shot_part("arm"), shot_part("check")
UNKNOWN_ID = "11111111-2222-3333-4444-555555555555"


FILM = {
    "page_url": "https://footage.example/film", "title": "A film", "author": "Ada Example", "licence": "cc0",
    "licence_url": None, "read_at": START,
}  # fmt: skip


class World(Protocol):
    """One store with what a video needs around it."""

    store: StudioStore
    run_job_id: str

    async def video(self, limit_micros: int | None = None, **changes: Any) -> Production:
        """A production in the store, with a budget of its own when a limit is given."""
        ...

    async def committed(self, video: Production) -> int:
        """What the base counts as spent from the video's budget."""
        ...

    async def close_budget(self, video: Production) -> None: ...

    async def end_run(self, *, dry: bool = False) -> None:
        """The run's job is no longer going, or with `dry` it was a dry run all along."""
        ...


async def claim(
    world: World,
    video: Production,
    part: str = ARM,
    *,
    tool: ToolCard | None = None,
    micros: int = 0,
    try_number: int = 1,
    store: StudioStore | None = None,
    most_micros: int | None = None,
    run_job_id: str | None = None,
) -> tuple[Take, bool]:
    tool = tool or (PAID_CARD if micros else card())
    return await (store or world.store).claim_take(
        video.production_id,
        part,
        recipe(video, part),
        try_number=try_number,
        card=tool,
        order=ORDER,
        option=option(micros),
        run_job_id=run_job_id or (None if tool.free else world.run_job_id),
        most_micros=most_micros,
    )


def ready(charged_micros: int | None = None, **changes: Any) -> Ending:
    fields: dict[str, Any] = {"state": "ready", "charged_micros": charged_micros, "file_sha256": CLIP, "seconds": 4.5}
    return Ending.model_validate(fields | changes)


def failed(charged_micros: int | None = None, **changes: Any) -> Ending:
    fields: dict[str, Any] = {"state": "failed", "charged_micros": charged_micros, "reason": "The maker gave up."}
    return Ending.model_validate(fields | changes)


async def end(world: World, take: Take, ending: Ending, *, job_id: str | None = None) -> Take:
    """Start a claimed take, note its job's number, and end it when that job has ended."""
    job_id = job_id or f"job-of-{take.take_id}"
    await world.store.start_begun(take.take_id)
    await world.store.job_started(take.take_id, job_id)
    return await world.store.take_ended(take.take_id, ending, job_id=job_id)


class StoreCases:
    """A test class with a `world` fixture gets all of these."""

    # --- The production

    @pytest.mark.asyncio
    async def test_a_production_comes_back_as_it_was_saved(self, world: World) -> None:
        video = await world.video()
        assert video.revision == 1
        assert await world.store.get(video.production_id) == video

    @pytest.mark.asyncio
    async def test_making_the_same_production_again_gives_the_first_one_back(self, world: World) -> None:
        video = await world.video()
        assert await world.store.create(video.model_copy(update={"headline": "Another"})) == video

    @pytest.mark.asyncio
    async def test_what_is_not_there_is_said_to_be_missing(self, world: World) -> None:
        store = world.store
        for unknown in (UNKNOWN_ID, "not-an-id"):
            for asked in (
                store.get(unknown),
                store.save(production(production_id=unknown)),
                store.progress(unknown, "Working."),
                store.takes(unknown),
                store.changes(unknown),
                store.renders(unknown),
                store.left_micros(unknown),
                store.start_begun(unknown),
                store.take_start_refused(unknown, "No."),
                store.job_started(unknown, "job-1"),
                store.take_ended(unknown, ready()),
                store.render_checked(unknown, ()),
                store.change(unknown, expected_revision=1, changes=(SetLook(look="x"),), changed_by="owner"),
            ):
                with pytest.raises(NotFound):
                    await asked

    @pytest.mark.asyncio
    async def test_saving_makes_a_new_revision_and_refuses_an_old_one(self, world: World) -> None:
        video = await world.video()
        saved = await world.store.save(video.model_copy(update={"headline": "Robots learn to weld"}))
        assert (saved.revision, saved.headline) == (2, "Robots learn to weld")

        with pytest.raises(Conflict):
            await world.store.save(video.model_copy(update={"headline": "Too late"}))
        assert await world.store.get(video.production_id) == saved

    @pytest.mark.asyncio
    async def test_progress_is_written_without_a_new_revision_and_saving_does_not_take_it_back(
        self, world: World
    ) -> None:
        video = await world.video()
        assert (video.doing, video.progress_at) == ("", None)
        await world.store.progress(video.production_id, "Making shot 1 of 3.")
        first = await world.store.get(video.production_id)
        await world.store.progress(video.production_id, "Making shot 2 of 3.")

        saved = await world.store.save(video)
        assert (saved.doing, saved.revision) == ("Making shot 2 of 3.", 2)
        assert first.progress_at is not None and saved.progress_at is not None
        assert first.progress_at <= saved.progress_at

    # --- Changes

    @pytest.mark.asyncio
    async def test_every_change_makes_a_revision_and_is_recorded_with_who_made_it(self, world: World) -> None:
        video = await world.video()
        changes = (SetShot(shot_id="arm", wanted="Sparks fly"), SetLine(line_id="one", text="Watch this."))

        after = await world.store.change(
            video.production_id, expected_revision=1, changes=changes, changed_by="reviewer:anna"
        )
        after = await world.store.change(
            video.production_id, expected_revision=3, changes=(RedoShot(shot_id="arm"),), changed_by="owner"
        )

        assert (after.revision, after.shots[0].wanted, after.lines[0].text) == (4, "Sparks fly", "Watch this.")
        assert await world.store.get(video.production_id) == after
        records = await world.store.changes(video.production_id)
        assert [(record.revision, record.change, record.changed_by) for record in records] == [
            (2, changes[0], "reviewer:anna"),
            (3, changes[1], "reviewer:anna"),
            (4, RedoShot(shot_id="arm"), "owner"),
        ]

    @pytest.mark.asyncio
    async def test_one_refused_change_refuses_all_that_came_with_it(self, world: World) -> None:
        video = await world.video()
        with pytest.raises(ChangeRefused, match="no such shot"):
            await world.store.change(
                video.production_id,
                expected_revision=1,
                changes=(SetLook(look="neon"), RedoShot(shot_id="gone")),
                changed_by="owner",
            )
        with pytest.raises(ChangeRefused, match="nothing to change"):
            await world.store.change(video.production_id, expected_revision=1, changes=(), changed_by="owner")
        assert await world.store.get(video.production_id) == video
        assert await world.store.changes(video.production_id) == ()

    @pytest.mark.asyncio
    async def test_a_change_of_something_that_was_changed_in_the_meantime_is_refused(self, world: World) -> None:
        video = await world.video()
        await world.store.save(video)
        with pytest.raises(Conflict) as raised:
            await world.store.change(
                video.production_id, expected_revision=1, changes=(SetLook(look="neon"),), changed_by="owner"
            )
        assert str(raised.value) == "The video was changed in the meantime. Look at it again before you change it."

    @pytest.mark.asyncio
    async def test_a_chosen_and_a_locked_take_survive_a_change_of_style(self, world: World) -> None:
        video = await world.video()
        kept = {}
        for part in (ARM, CHECK):
            started, _ = await claim(world, video, part)
            kept[part] = await end(world, started, ready())
        changes = (ChooseTake(take_id=kept[ARM].take_id), LockShot(shot_id="check"), SetLook(look="neon night"))

        after = await world.store.change(video.production_id, expected_revision=1, changes=changes, changed_by="owner")

        takes = await world.store.takes(video.production_id)
        assert [current_take(after, part, takes) for part in (ARM, CHECK)] == [kept[ARM], kept[CHECK]]

    @pytest.mark.asyncio
    async def test_a_result_that_comes_late_is_kept_but_does_not_replace_a_newer_choice(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        first, _ = await claim(world, video, micros=100_000)
        first = await end(world, first, ready(100_000))

        async def change(change: Any) -> Production:
            now = await world.store.get(video.production_id)
            return await world.store.change(
                video.production_id, expected_revision=now.revision, changes=(change,), changed_by="owner"
            )

        redone = await change(RedoShot(shot_id="arm", note="Closer."))
        late, _ = await claim(world, redone, micros=100_000)
        await world.store.start_begun(late.take_id)
        await world.store.job_started(late.take_id, "job-2")
        chosen = await change(ChooseTake(take_id=first.take_id))
        late = await world.store.take_ended(late.take_id, ready(90_000, file_sha256="d" * 64), job_id="job-2")

        takes = await world.store.takes(video.production_id)
        assert takes == (first, late) and late.state == "ready"
        assert current_take(chosen, ARM, takes) == first
        # What was paid for is there when the person changes their mind.
        assert current_take(await change(ChooseTake(take_id=late.take_id)), ARM, takes) == late
        assert await world.committed(video) == 190_000

    # --- After a shot could not be made

    @pytest.mark.asyncio
    async def test_nothing_is_paid_for_the_others_once_a_shot_was_given_up(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        begun, _ = await claim(world, video, CHECK, micros=100_000)
        await world.store.give_up(video.production_id, ARM, world.run_job_id)
        await world.store.give_up(video.production_id, ARM, world.run_job_id)
        assert await world.store.given_up(video.production_id, world.run_job_id) == {ARM}
        # What is being made already is followed to its end.
        assert await claim(world, video, CHECK, micros=100_000) == (begun, False)
        await end(world, begun, failed(0))
        with pytest.raises(OthersMissing, match="nothing more is paid for"):
            await claim(world, video, CHECK, micros=100_000, try_number=2)
        assert await world.store.takes(video.production_id) != () and await world.committed(video) == 0
        assert (await claim(world, video, CHECK, try_number=2, run_job_id=world.run_job_id))[1]  # a free one goes on
        # The shot itself is not kept from anything, and it is not news for the video.
        assert (await claim(world, video, ARM, micros=100_000))[1]
        assert await world.store.get(video.production_id) == video

    @pytest.mark.asyncio
    async def test_a_shot_that_was_made_after_all_keeps_no_other_from_being_paid(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        for part in (ARM, CHECK):
            await world.store.give_up(video.production_id, part, world.run_job_id)
        for _ in range(2):
            await world.store.made_after_all(video.production_id, ARM, world.run_job_id)
        assert await world.store.given_up(video.production_id, world.run_job_id) == {CHECK}
        with pytest.raises(OthersMissing):
            await claim(world, video, ARM, micros=100_000)
        await world.store.made_after_all(video.production_id, CHECK, world.run_job_id)
        assert (await claim(world, video, ARM, micros=100_000))[1]
        assert await world.store.get(video.production_id) == video

    @pytest.mark.asyncio
    async def test_that_a_shot_was_given_up_counts_for_its_run_only(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        await world.store.give_up(video.production_id, ARM, str(uuid4()))
        assert await world.store.given_up(video.production_id, world.run_job_id) == frozenset()
        assert (await claim(world, video, CHECK, micros=100_000))[1]
        with pytest.raises(NotFound):
            await world.store.give_up(UNKNOWN_ID, ARM, world.run_job_id)

    # --- Its preview, and films of other videos

    @pytest.mark.asyncio
    async def test_a_preview_is_kept_until_something_else_is_wanted(self, world: World) -> None:
        store, video = world.store, await world.video()
        assert await store.preview(video.production_id) is None
        await store.keep_preview(video.production_id, 1, "a" * 64)
        await store.keep_preview(video.production_id, 1, "b" * 64)
        await store.progress(video.production_id, "Making shot 1 of 3.")
        await store.give_up(video.production_id, ARM, world.run_job_id)
        assert await store.preview(video.production_id) == "b" * 64
        # It is no part of what the video is, and changes nothing about it.
        assert (await store.get(video.production_id)).revision == video.revision
        assert await store.given_up(video.production_id, world.run_job_id) == {ARM}
        await store.change(
            video.production_id, expected_revision=1, changes=[SetLook(look="grey rain")], changed_by="Ada"
        )
        assert await store.preview(video.production_id) is None
        # One that was drawn of the video as it was comes too late.
        await store.keep_preview(video.production_id, 1, "c" * 64)
        assert await store.preview(video.production_id) is None
        await store.keep_preview(video.production_id, 2, "d" * 64)
        assert await store.preview(video.production_id) == "d" * 64

    @pytest.mark.asyncio
    async def test_a_video_that_is_not_there_has_no_preview(self, world: World) -> None:
        with pytest.raises(NotFound):
            await world.store.preview(UNKNOWN_ID)

    @pytest.mark.asyncio
    async def test_the_films_of_every_video_of_a_workspace_are_found_the_newest_first(self, world: World) -> None:
        store, one, other = world.store, await world.video(), await world.video()

        async def fetched(video: Production, part: str, item: str, sha256: str | None, **how: Any) -> Take:
            film = option().model_copy(update={"source": Source.model_validate(FILM | {"item": item})})
            take, _ = await store.claim_take(
                video.production_id, part, recipe(video, part), try_number=1, card=card(), order=ORDER, option=film
            )
            return await end(world, take, ready(file_sha256=sha256, **how) if sha256 else failed())

        before = await store.films(limit=100_000)  # others may use the same database
        first = await fetched(one, ARM, "film-1", "1" * 64)
        await fetched(one, CHECK, "film-2", None)  # it was never fetched
        second = await fetched(other, ARM, "film-3", "3" * 64)
        again = await fetched(other, CHECK, "film-1", "1" * 64)  # the same file, in another video
        made, _ = await claim(world, other, shot_part("street"))
        await end(world, made, ready())  # a tool made it, so it is no film
        found = [film for film in await store.films() if film not in before]
        assert [take.take_id for take in found] == [again.take_id, second.take_id] and first.source == again.source
        assert [take.take_id for take in await store.films(limit=1)] == [again.take_id]

    @pytest.mark.asyncio
    async def test_a_change_takes_away_what_the_video_was_said_to_do(self, world: World) -> None:
        """Else a hold for older words would be taken for one of the words that are there now."""
        video = await world.video()
        await world.store.progress(video.production_id, "Line 1 cannot be said as it was changed.")
        changed = await world.store.change(
            video.production_id, expected_revision=1, changes=[RedoShot(shot_id="arm")], changed_by="Ada"
        )
        assert changed.doing == "" == (await world.store.get(video.production_id)).doing
        assert changed.progress_at is not None

    # --- One try at a part

    @pytest.mark.asyncio
    async def test_a_claimed_take_holds_everything_it_was_started_with(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        source = Source(
            item="clip-7", page_url="https://example.org/7", title="Robot", author="Ann", licence="cc0", read_at=START
        )
        offered = Option(settings={"model": "small", "size": [1, 2]}, price_micros=200_000, source=source)

        take, mine = await world.store.claim_take(
            video.production_id,
            ARM,
            recipe(video, ARM),
            try_number=1,
            card=PAID_CARD,
            order=ORDER,
            option=offered,
            run_job_id=world.run_job_id,
        )

        assert mine
        assert (take.state, take.job_id, take.try_number, take.price_micros) == ("starting", None, 1, 200_000)
        assert (take.tool_id, take.tool_version, take.tool_name) == ("paid-maker", "1", "Paid maker")
        assert (take.order, take.option, take.source) == (ORDER, offered, source)
        assert (take.paid, take.budget_id, take.charged_micros) == (True, video.budget_id, None)
        assert await world.store.takes(video.production_id) == (take,)

    @pytest.mark.asyncio
    async def test_workers_that_claim_one_part_get_one_take(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)

        claims = await asyncio.gather(*(claim(world, video, micros=200_000) for _ in range(6)))

        assert sorted(mine for _, mine in claims) == [False] * 5 + [True]
        assert len({take.take_id for take, _ in claims}) == 1
        assert len(await world.store.takes(video.production_id)) == 1
        assert await world.committed(video) == 200_000

    @pytest.mark.asyncio
    async def test_a_worker_that_comes_after_the_end_does_not_start_the_same_try_again(self, world: World) -> None:
        """It looked before the other worker claimed, and claims after that one had already finished."""
        video = await world.video(limit_micros=DOLLAR)
        first, _ = await claim(world, video, micros=200_000)
        done = await end(world, first, ready(150_000))

        assert await claim(world, video, micros=200_000) == (done, False)
        second, mine = await claim(world, video, micros=200_000, try_number=2)
        assert mine and second.take_id != first.take_id

    @pytest.mark.asyncio
    async def test_no_other_try_starts_while_one_is_unfinished_or_unknown(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        first, _ = await claim(world, video, micros=200_000)

        async def next_try() -> tuple[str, bool]:
            take, mine = await claim(world, video, micros=200_000, try_number=2)
            return take.take_id, mine

        assert await next_try() == (first.take_id, False)
        await world.store.job_started(first.take_id, "job-1")
        assert await next_try() == (first.take_id, False)
        await world.store.take_outcome_unknown(first.take_id, "The service did not answer.", job_id="job-1")
        assert await next_try() == (first.take_id, False)
        await world.store.take_ended(first.take_id, failed(0), job_id="job-1")
        _, mine = await next_try()
        assert mine

    @pytest.mark.asyncio
    async def test_parts_and_wishes_are_claimed_apart_from_each_other(self, world: World) -> None:
        video = await world.video()
        one, _ = await claim(world, video, ARM)
        other, mine = await claim(world, video, CHECK)
        assert mine and other.take_id != one.take_id

        again = await world.store.change(
            video.production_id, expected_revision=1, changes=(RedoShot(shot_id="arm"),), changed_by="owner"
        )
        newest, mine = await claim(world, again, ARM)
        assert mine and newest.recipe != one.recipe

    @pytest.mark.asyncio
    async def test_what_nobody_wants_any_more_is_not_started(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        await world.store.change(
            video.production_id, expected_revision=1, changes=(RedoShot(shot_id="arm"),), changed_by="owner"
        )
        with pytest.raises(Conflict):
            await claim(world, video, micros=200_000)
        assert await world.committed(video) == 0

    @pytest.mark.asyncio
    async def test_after_a_crash_a_claimed_take_is_told_apart_from_one_that_never_was(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        # Before the claim there is nothing, so whoever comes first may start.
        assert await world.store.takes(video.production_id) == ()
        started, mine = await claim(world, video, micros=200_000)
        assert mine

        # After it, and before a job number, the tool may have heard of it. The next worker is told so.
        found, mine = await claim(world, video, micros=200_000)
        assert (found, mine) == (started, False)
        assert (found.state, found.job_id) == ("starting", None)

        # With a job number there is only something to look at.
        await world.store.job_started(started.take_id, "job-1")
        found, mine = await claim(world, video, micros=200_000)
        assert (found.state, found.job_id, mine) == ("working", "job-1", False)

    @pytest.mark.asyncio
    async def test_the_first_job_number_is_kept_and_another_is_refused(self, world: World) -> None:
        video = await world.video()
        take, _ = await claim(world, video)
        working = await world.store.job_started(take.take_id, "job-1")
        assert await world.store.job_started(take.take_id, "job-1") == working
        with pytest.raises(Conflict):
            await world.store.job_started(take.take_id, "job-2")
        done = await world.store.take_ended(take.take_id, ready(), job_id="job-1")
        assert done.job_id == "job-1"
        assert await world.store.job_started(take.take_id, "job-1") == done

    @pytest.mark.asyncio
    async def test_a_job_number_that_turns_up_ends_the_doubt(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=200_000)
        lost = await world.store.take_outcome_unknown(take.take_id, "The service did not answer.")
        assert (lost.state, lost.reason) == ("unknown", "The service did not answer.")

        working = await world.store.job_started(take.take_id, "job-1")
        assert (working.state, working.reason) == ("working", None)
        assert await world.committed(video) == 200_000

    @pytest.mark.asyncio
    async def test_a_job_that_was_lost_and_is_found_again_goes_on(self, world: World) -> None:
        video = await world.video()
        take, _ = await claim(world, video)
        working = await world.store.job_started(take.take_id, "job-1")
        await world.store.take_outcome_unknown(take.take_id, "The service forgot it.", job_id="job-1")
        assert await world.store.job_started(take.take_id, "job-1") == working

    @pytest.mark.asyncio
    @pytest.mark.parametrize("reason, kept", [("Why. " * 200, ("Why. " * 200)[:399] + "…"), ("  ", None)])
    async def test_a_reason_of_any_length_never_stands_in_the_way_of_a_step(
        self, world: World, reason: str, kept: str | None
    ) -> None:
        """It comes from a tool, and what became of the take matters more than how it is told."""
        video = await world.video()
        for part, step in ((ARM, world.store.take_outcome_unknown), (CHECK, world.store.take_not_started)):
            take, _ = await claim(world, video, part)
            assert (await step(take.take_id, reason)).reason == kept
        assert [take.reason for take in await world.store.takes(video.production_id)] == [kept, kept]

    @pytest.mark.asyncio
    async def test_a_finished_take_keeps_everything_that_was_found_out(self, world: World) -> None:
        video = await world.video()
        take, _ = await claim(world, video)
        check = Check(name="not_black", status="pass", says="No part of it is black.", by="ffmpeg")
        ending = ready(
            words=(WordTime(text="Hello", start_ms=0, end_ms=400),),
            checks=(check,),
            start_seconds=1.5,
            focus=(0.4, 0.6),
        )

        done = await end(world, take, ending)

        assert (done.state, done.file_sha256, done.seconds, done.start_seconds) == ("ready", CLIP, 4.5, 1.5)
        assert (done.words, done.checks, done.focus) == (ending.words, ending.checks, (0.4, 0.6))
        assert await world.store.takes(video.production_id) == (done,)
        assert current_take(video, ARM, (done,)) == done

    @pytest.mark.asyncio
    async def test_how_a_take_ended_is_said_once(self, world: World) -> None:
        video = await world.video()
        take, _ = await claim(world, video)
        done = await end(world, take, ready())
        store = world.store
        assert done.job_id is not None
        for job_id in (None, done.job_id, "another-job"):
            assert await store.take_ended(take.take_id, failed(), job_id=job_id) == done
        assert await store.take_outcome_unknown(take.take_id, "It is lost.") == done
        assert await store.take_not_started(take.take_id, "It never ran.") == done

    @pytest.mark.asyncio
    async def test_a_take_with_a_job_number_did_start(self, world: World) -> None:
        video = await world.video()
        take, _ = await claim(world, video)
        await world.store.job_started(take.take_id, "job-1")
        with pytest.raises(Conflict):
            await world.store.take_not_started(take.take_id, "It never ran.")

    @pytest.mark.asyncio
    async def test_a_number_that_turns_up_later_replaces_one_nobody_could_follow(self, world: World) -> None:
        """A tool may answer a repeated start with the key itself while the first start is still being made."""
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=200_000)
        await world.store.job_started(take.take_id, take.take_id)
        await world.store.take_outcome_unknown(
            take.take_id, "Another try may have been accepted.", job_id=take.take_id
        )
        found = await world.store.job_started(take.take_id, "the-real-number")
        assert (found.state, found.job_id) == ("working", "the-real-number")

    # --- Starting

    @pytest.mark.asyncio
    async def test_every_start_is_counted_before_the_tool_is_called(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, tool=SAME_KEY_CARD, micros=200_000)
        assert take.starts_begun == 0
        assert (await world.store.start_begun(take.take_id)).starts_begun == 1
        again = await world.store.start_begun(take.take_id)
        assert (again.starts_begun, again.state) == (2, "starting")
        found, mine = await claim(world, video, tool=SAME_KEY_CARD, micros=200_000)
        assert (found, mine) == (again, False)
        # A job that its service has lost is asked for again with the same key.
        await world.store.job_started(take.take_id, "job-1")
        assert (await world.store.start_begun(take.take_id)).starts_begun == 3

    @pytest.mark.asyncio
    async def test_a_paid_tool_that_could_make_it_twice_is_started_once_whoever_asks(self, world: World) -> None:
        """The one who claimed it may have slept, and another worker may have begun it meanwhile, or the reverse."""
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=200_000)
        begun = await asyncio.gather(
            *(world.store.start_begun(take.take_id) for _ in range(4)), return_exceptions=True
        )
        assert sorted(isinstance(answer, Conflict) for answer in begun) == [False, True, True, True]
        (now,) = await world.store.takes(video.production_id)
        assert (now.starts_begun, now.state) == (1, "starting")

    @pytest.mark.asyncio
    async def test_a_free_tool_can_be_started_again(self, world: World) -> None:
        video = await world.video()
        take, _ = await claim(world, video, tool=card(same_key_same_job=False))
        await world.store.start_begun(take.take_id)
        assert (await world.store.start_begun(take.take_id)).starts_begun == 2

    @pytest.mark.asyncio
    async def test_nothing_is_started_for_a_take_that_ended_or_that_nobody_can_place(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        lost, _ = await claim(world, video, ARM, tool=SAME_KEY_CARD, micros=1)
        await world.store.take_outcome_unknown(lost.take_id, "No answer.")
        ended, _ = await claim(world, video, CHECK, tool=SAME_KEY_CARD, micros=1)
        await end(world, ended, failed(0))
        for take in (lost, ended):
            with pytest.raises(Conflict):
                await world.store.start_begun(take.take_id)
        assert [take.starts_begun for take in await world.store.takes(video.production_id)] == [0, 1]

    # --- Only the take's own job says how it ended

    @pytest.mark.asyncio
    async def test_the_end_of_another_job_changes_nothing(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, tool=SAME_KEY_CARD, micros=300_000)
        await world.store.start_begun(take.take_id)
        await world.store.start_begun(take.take_id)
        running = await world.store.job_started(take.take_id, "job-2")
        for ending in (failed(0), ready(5), failed(state="cancelled")):
            assert await world.store.take_ended(take.take_id, ending, job_id="job-1") == running
        assert await world.committed(video) == 300_000
        done = await world.store.take_ended(take.take_id, ready(5), job_id="job-2")
        assert (done.state, done.job_id, done.charged_micros) == ("ready", "job-2", 5)

    @pytest.mark.asyncio
    async def test_an_end_whose_job_is_not_named_counts_while_there_can_be_only_one(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        once, _ = await claim(world, video, ARM, tool=SAME_KEY_CARD, micros=300_000)
        await world.store.start_begun(once.take_id)
        await world.store.job_started(once.take_id, "job-1")
        assert (await world.store.take_ended(once.take_id, ready(5))).state == "ready"

        twice, _ = await claim(world, video, CHECK, tool=SAME_KEY_CARD, micros=300_000)
        await world.store.start_begun(twice.take_id)
        await world.store.start_begun(twice.take_id)
        running = await world.store.job_started(twice.take_id, "job-2")
        with pytest.raises(Conflict):
            await world.store.take_ended(twice.take_id, failed(0))
        assert (await world.store.takes(video.production_id))[1] == running
        assert await world.committed(video) == 300_005

    @pytest.mark.asyncio
    @pytest.mark.parametrize("state", ["starting", "unknown"])
    async def test_a_take_whose_job_has_no_number_cannot_have_ended(self, world: World, state: str) -> None:
        """A tool that answers a start with a failed job has refused that start, and says nothing of another one."""
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, tool=SAME_KEY_CARD, micros=300_000)
        await world.store.start_begun(take.take_id)
        if state == "unknown":
            await world.store.take_outcome_unknown(take.take_id, "No answer.")
        for job_id in (None, "job-1"):
            with pytest.raises(Conflict):
                await world.store.take_ended(take.take_id, failed(0), job_id=job_id)
        assert (await world.store.takes(video.production_id))[0].state == state
        assert await world.committed(video) == 300_000

    @pytest.mark.asyncio
    async def test_a_free_start_that_nobody_waits_for_can_be_given_up(self, world: World) -> None:
        video = await world.video()
        take, _ = await claim(world, video)
        with pytest.raises(Conflict):
            await world.store.take_ended(take.take_id, ready())
        with pytest.raises(Conflict):
            await world.store.take_ended(take.take_id, failed(0), job_id="job-1")
        gone = failed(0, state="cancelled", reason="What began it was gone.")
        ended = await world.store.take_ended(take.take_id, gone)
        assert (ended.state, ended.charged_micros) == ("cancelled", 0)

    @pytest.mark.asyncio
    async def test_a_late_doubt_or_refusal_does_not_touch_a_job_with_a_number(self, world: World) -> None:
        """Another worker waited for this start, or began one of its own, before the number was saved."""
        video = await world.video(limit_micros=DOLLAR)
        for part, tool, micros in ((ARM, SAME_KEY_CARD, 300_000), (CHECK, card(), 0)):
            take, _ = await claim(world, video, part, tool=tool, micros=micros)
            await world.store.start_begun(take.take_id)
            await world.store.start_begun(take.take_id)
            running = await world.store.job_started(take.take_id, "job-1")
            assert await world.store.take_outcome_unknown(take.take_id, "It may have been started.") == running
            assert await world.store.take_start_refused(take.take_id, "It is busy.") == running
            assert await world.store.take_start_refused(take.take_id, "It is busy.", charged_micros=None) == running
            done = await world.store.take_ended(take.take_id, ready(0), job_id="job-1")
            assert done.state == "ready"

    @pytest.mark.asyncio
    async def test_only_the_job_that_its_service_has_lost_makes_a_take_unknown(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        await world.store.start_begun(take.take_id)
        running = await world.store.job_started(take.take_id, "job-1")
        said = "The service does not know this job."
        assert await world.store.take_outcome_unknown(take.take_id, said, job_id="job-0") == running
        lost = await world.store.take_outcome_unknown(take.take_id, said, job_id="job-1")
        assert (lost.state, lost.job_id, lost.reason) == ("unknown", "job-1", said)
        assert await world.committed(video) == 300_000

    # --- Finished files of the whole video

    @pytest.mark.asyncio
    async def test_the_shelf_has_what_passed_and_every_finished_file(self, world: World) -> None:
        video = await world.video()
        take, _ = await claim(world, video)
        film = Source.model_validate(FILM | {"item": "film-1"})
        passed = await end(world, take, ready(source=film.model_dump(), start_seconds=2.0))
        refused, _ = await claim(world, video, CHECK)
        await end(world, refused, ready(state="refused", reason="It shows something else."))
        for sha256 in ("a" * 64, "b" * 64):
            await world.store.add_render(video, file_sha256=sha256, seconds=12.0, takes={ARM: take.take_id})
        shelf = await world.store.shelf()
        # A database may hold other videos too.
        made = [one for one in shelf.made if one.production_id == video.production_id]
        renders = [(of, one) for of, one in shelf.renders if one.production_id == video.production_id]
        assert made == [made_of(passed)]
        assert (made[0].source, made[0].start_seconds, made[0].wanted) == (film, 2.0, ORDER.wanted)
        assert [(of.headline, one.file_sha256, one.takes) for of, one in renders] == [
            (video.headline, "a" * 64, {ARM: take.take_id}), (video.headline, "b" * 64, {ARM: take.take_id})
        ]

    @pytest.mark.asyncio
    async def test_a_finished_video_is_kept_once_and_its_checks_come_later(self, world: World) -> None:
        video = await world.video()

        async def render(sha256: str) -> str:
            kept = await world.store.add_render(
                video, file_sha256=sha256, seconds=12, takes={ARM: "t1"}, credits=("Robot by Ann",)
            )
            return kept.render_id

        first = await render("a" * 64)
        assert await render("a" * 64) == first
        second = await render("b" * 64)

        check = Check(name="plays", status="pass", says="It plays to the end.", by="ffmpeg")
        checked = await world.store.render_checked(first, (check,))
        renders = await world.store.renders(video.production_id)
        assert [one.render_id for one in renders] == [first, second]
        assert (renders[0], renders[0].checks, renders[1].checks) == (checked, (check,), ())
        assert (renders[0].takes, renders[0].credits, renders[0].revision) == ({ARM: "t1"}, ("Robot by Ann",), 1)


class MoneyCases:
    """What every studio store must do with money. A test class with a `world` fixture gets all of these."""

    @pytest.mark.asyncio
    async def test_a_free_tool_holds_nothing_and_needs_no_budget(self, world: World) -> None:
        video = await world.video()
        take, mine = await claim(world, video)
        assert mine and not take.paid
        done = await end(world, take, ready())
        assert (done.charged_micros, done.charge_is_estimate) == (0, False)
        assert await world.store.left_micros(video.production_id) == 0

    @pytest.mark.asyncio
    async def test_the_price_is_held_before_the_start_and_replaced_by_the_charge(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        assert await world.committed(video) == 300_000
        assert await world.store.left_micros(video.production_id) == 700_000

        done = await end(world, take, ready(120_000))

        assert (done.charged_micros, done.charge_is_estimate, done.above_hold_micros) == (120_000, False, 0)
        assert await world.committed(video) == 120_000
        assert await world.store.left_micros(video.production_id) == 880_000

    @pytest.mark.asyncio
    @pytest.mark.parametrize("ending", [ready(), failed(), ready(state="refused"), failed(state="cancelled")])
    async def test_a_service_that_never_says_what_it_took_is_settled_at_the_held_price(
        self, world: World, ending: Ending
    ) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        done = await end(world, take, ending)
        assert (done.state, done.charged_micros, done.charge_is_estimate) == (ending.state, 300_000, True)
        assert await world.committed(video) == 300_000

    @pytest.mark.asyncio
    async def test_a_job_that_cost_nothing_gives_everything_back(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        done = await end(world, take, failed(0))
        assert (done.charged_micros, done.charge_is_estimate) == (0, False)
        assert await world.committed(video) == 0

    @pytest.mark.asyncio
    async def test_a_start_that_never_happened_gives_everything_back(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        given_back = await world.store.take_not_started(take.take_id, "The service refused the request.")
        # Not a failure: nothing was tried, so it uses up none of the tries of its part.
        assert (given_back.state, given_back.charged_micros) == ("cancelled", 0)
        assert given_back.reason == "The service refused the request."
        assert await world.store.take_not_started(take.take_id, "Again.") == given_back
        assert await world.committed(video) == 0

    @pytest.mark.asyncio
    async def test_a_refused_first_start_gives_everything_back(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        await world.store.start_begun(take.take_id)
        refused = await world.store.take_start_refused(take.take_id, "The service refused the request.")
        assert (refused.state, refused.charged_micros) == ("failed", 0)
        assert refused.reason == "The service refused the request."
        assert await world.store.take_start_refused(take.take_id, "Again.") == refused
        assert await world.committed(video) == 0
        _, mine = await claim(world, video, micros=300_000, try_number=2)
        assert mine

    @pytest.mark.asyncio
    async def test_a_refused_repeat_says_nothing_about_the_start_before_it(self, world: World) -> None:
        """The first worker's start was accepted and its answer lost. The next worker cannot even connect."""
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, tool=SAME_KEY_CARD, micros=300_000)
        for _ in range(2):
            await world.store.start_begun(take.take_id)

        refused = await world.store.take_start_refused(take.take_id, "It could not be reached.")

        assert (refused.state, refused.charged_micros, refused.reason) == ("unknown", None, "It could not be reached.")
        assert await world.store.take_start_refused(take.take_id, "Again.") == refused
        assert await world.committed(video) == 300_000
        assert await claim(world, video, tool=SAME_KEY_CARD, micros=300_000, try_number=2) == (refused, False)
        # The first job's number can still turn up.
        assert (await world.store.job_started(take.take_id, "job-1")).state == "working"

    @pytest.mark.asyncio
    async def test_a_refused_repeat_of_a_job_with_a_number_does_not_give_its_money_back(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, tool=SAME_KEY_CARD, micros=300_000)
        await world.store.start_begun(take.take_id)
        await world.store.job_started(take.take_id, "job-1")
        await world.store.start_begun(take.take_id)
        refused = await world.store.take_start_refused(take.take_id, "It could not be reached.")
        assert (refused.state, refused.job_id) == ("working", "job-1")
        assert await world.committed(video) == 300_000

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "charged, settled, estimate", [(0, 0, False), (40_000, 40_000, False), (None, 300_000, True)]
    )
    async def test_a_first_start_answered_with_a_failed_job_costs_what_the_tool_says(
        self, world: World, charged: int | None, settled: int, estimate: bool
    ) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        await world.store.start_begun(take.take_id)
        refused = await world.store.take_start_refused(take.take_id, "It does not allow this.", charged_micros=charged)
        assert (refused.state, refused.charged_micros, refused.charge_is_estimate) == ("failed", settled, estimate)
        assert await world.committed(video) == settled

    @pytest.mark.asyncio
    @pytest.mark.parametrize("charged", [0, 40_000, None])
    async def test_a_repeated_start_answered_with_a_failed_job_keeps_the_money_held(
        self, world: World, charged: int | None
    ) -> None:
        """The first one was accepted and its worker died. What the second is told says nothing of it."""
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, tool=SAME_KEY_CARD, micros=300_000)
        await world.store.start_begun(take.take_id)
        await world.store.start_begun(take.take_id)
        refused = await world.store.take_start_refused(take.take_id, "It is busy.", charged_micros=charged)
        assert (refused.state, refused.charged_micros) == ("unknown", None)
        assert await world.committed(video) == 300_000
        assert (await claim(world, video, tool=SAME_KEY_CARD, micros=300_000, try_number=2))[1] is False

    @pytest.mark.asyncio
    async def test_the_only_start_that_was_refused_ends_a_doubt_that_another_worker_had(self, world: World) -> None:
        """The other worker could not know that the start it found was about to be refused."""
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        await world.store.start_begun(take.take_id)
        await world.store.take_outcome_unknown(take.take_id, "It is not known whether it was reached.")
        refused = await world.store.take_start_refused(take.take_id, "The service refused the request.")
        assert (refused.state, refused.charged_micros) == ("failed", 0)
        assert await world.committed(video) == 0

    @pytest.mark.asyncio
    async def test_a_free_start_that_is_refused_is_over_and_nobody_is_asked(self, world: World) -> None:
        video = await world.video()
        take, _ = await claim(world, video)
        for _ in range(2):
            await world.store.start_begun(take.take_id)
        refused = await world.store.take_start_refused(take.take_id, "It could not be run.")
        assert (refused.state, refused.charged_micros) == ("failed", 0)

    @pytest.mark.asyncio
    async def test_money_is_not_given_back_as_never_started_once_a_start_was_begun(self, world: World) -> None:
        """Whoever says so may have slept while another worker began it."""
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        await world.store.start_begun(take.take_id)
        with pytest.raises(Conflict):
            await world.store.take_not_started(take.take_id, "It was not started in time.")
        assert (await world.store.takes(video.production_id))[0].state == "starting"
        assert await world.committed(video) == 300_000

    @pytest.mark.asyncio
    async def test_a_refusal_without_a_counted_start_is_a_mistake(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        with pytest.raises(ValueError, match="counted"):
            await world.store.take_start_refused(take.take_id, "The service refused the request.")
        assert await world.committed(video) == 300_000

    @pytest.mark.asyncio
    async def test_a_charge_above_the_hold_shows_on_the_take_and_counts_as_an_overage(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        done = await end(world, take, ready(450_000))
        assert (done.charged_micros, done.above_hold_micros) == (450_000, 150_000)
        # The ledger counts the hold of an overage as well as its charge, and nothing takes the hold back.
        assert await world.committed(video) == 750_000
        assert spent_micros((done,)) == 450_000

    @pytest.mark.asyncio
    async def test_a_finished_take_is_settled_once_whoever_repeats_it(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)

        await world.store.start_begun(take.take_id)
        await world.store.job_started(take.take_id, "job-1")
        endings = (ready(120_000), ready(120_000), ready(200_000), failed(), ready(120_000), failed(0))
        ended = await asyncio.gather(
            *(world.store.take_ended(take.take_id, ending, job_id="job-1") for ending in endings)
        )

        assert len({(done.state, done.charged_micros) for done in ended}) == 1
        assert await world.committed(video) == ended[0].charged_micros
        # Said once more with the same or another charge, much later.
        assert await world.store.take_ended(take.take_id, ready(1), job_id="job-1") == ended[0]
        assert await world.committed(video) == ended[0].charged_micros

    @pytest.mark.asyncio
    async def test_the_money_of_every_unfinished_and_unknown_take_counts_as_spent(self, world: World) -> None:
        video = await world.video(limit_micros=2 * DOLLAR)
        states = ("starting", "working", "unknown", "ready")
        for number, _ in enumerate(states):
            video = await world.store.change(
                video.production_id,
                expected_revision=video.revision,
                changes=(RedoShot(shot_id="arm"),),
                changed_by="owner",
            )
            take, _ = await claim(world, video, micros=100_000 * (number + 1))
            if number in (1, 2):
                await world.store.job_started(take.take_id, f"job-{number}")
            if number == 2:
                await world.store.take_outcome_unknown(take.take_id, "It is forgotten.", job_id="job-2")
            if number == 3:
                await end(world, take, ready(50_000))

        takes = await world.store.takes(video.production_id)
        assert tuple(take.state for take in takes) == states
        assert spent_micros(takes) == await world.committed(video) == 100_000 + 200_000 + 300_000 + 50_000

    @pytest.mark.asyncio
    async def test_more_than_is_left_is_not_started(self, world: World) -> None:
        video = await world.video(limit_micros=500_000)
        await claim(world, video, ARM, micros=300_000)
        with pytest.raises(NotEnoughLeft) as raised:
            await claim(world, video, CHECK, micros=200_001)
        assert str(raised.value) == "This could cost up to $0.200001, but only $0.20 of this video's money is left."
        assert len(await world.store.takes(video.production_id)) == 1
        assert await world.committed(video) == 300_000

        # The very last of it can be used.
        _, mine = await claim(world, video, CHECK, micros=200_000)
        assert mine and await world.store.left_micros(video.production_id) == 0

    @pytest.mark.asyncio
    async def test_two_parts_at_once_cannot_both_have_the_last_of_the_money(self, world: World) -> None:
        video = await world.video(limit_micros=500_000)
        claims = await asyncio.gather(
            *(claim(world, video, part, micros=300_000) for part in (ARM, CHECK)), return_exceptions=True
        )
        assert sorted(isinstance(claimed, NotEnoughLeft) for claimed in claims) == [False, True]
        assert await world.committed(video) == 300_000

    @pytest.mark.asyncio
    async def test_a_paid_tool_needs_a_budget_that_is_open(self, world: World) -> None:
        without = await world.video()
        with pytest.raises(NotEnoughLeft) as raised:
            await claim(world, without, micros=1)
        assert str(raised.value) == "This video has no money of its own, so only free tools can be used."

        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, ARM, micros=100_000)
        await world.close_budget(video)
        assert await world.store.left_micros(video.production_id) == 0
        with pytest.raises(NotEnoughLeft) as raised:
            await claim(world, video, CHECK, micros=1)
        assert str(raised.value) == "This video's budget is closed, so nothing more can be paid for."
        # A job that was paid for before can still end, and its charge still counts.
        done = await end(world, take, ready(60_000))
        assert done.charged_micros == await world.committed(video) == 60_000

    @pytest.mark.asyncio
    async def test_a_paid_tool_that_says_it_costs_nothing_is_still_on_the_books(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, tool=PAID_CARD, micros=0)
        assert take.paid
        done = await end(world, take, ready(40_000))
        assert (done.above_hold_micros, await world.committed(video)) == (40_000, 40_000)

    @pytest.mark.asyncio
    async def test_a_start_without_a_price_or_a_free_tool_with_one_is_a_mistake(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        for tool, price in ((PAID_CARD, None), (card(), 5)):
            with pytest.raises(ValueError, match="price"):
                await world.store.claim_take(
                    video.production_id,
                    ARM,
                    recipe(video, ARM),
                    try_number=1,
                    card=tool,
                    order=ORDER,
                    option=Option(settings={}, price_micros=price),
                    run_job_id=world.run_job_id,
                )
        assert await world.store.takes(video.production_id) == ()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("charged", [None, 0, 250_000, 400_000])
    async def test_a_person_settles_what_nobody_knew(self, world: World, charged: int | None) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        await world.store.take_outcome_unknown(take.take_id, "The service did not answer.")
        assert await world.committed(video) == 300_000

        told = SettleUnknown(take_id=take.take_id, charged_micros=charged)
        after = await world.store.change(video.production_id, expected_revision=1, changes=(told,), changed_by="owner")

        (settled,) = await world.store.takes(video.production_id)
        assert (settled.state, settled.charged_micros, settled.charge_is_estimate) == ("failed", charged or 0, False)
        assert settled.reason == ("It did not run." if charged is None else "It ran, but its result was lost.")
        overage = 300_000 if charged == 400_000 else 0
        assert await world.committed(video) == (charged or 0) + overage
        assert (await world.store.changes(video.production_id))[0].change == told

        with pytest.raises(ChangeRefused):
            await world.store.change(video.production_id, expected_revision=2, changes=(told,), changed_by="owner")
        # Now the part can be tried again.
        _, mine = await claim(world, after, micros=300_000, try_number=2)
        assert mine

    @pytest.mark.asyncio
    async def test_settling_and_what_comes_with_it_happen_together_or_not_at_all(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        lost = await world.store.take_outcome_unknown(take.take_id, "The service did not answer.")
        told = SettleUnknown(take_id=take.take_id, charged_micros=100_000)
        for second in (RedoShot(shot_id="gone"), told):
            with pytest.raises(ChangeRefused):
                await world.store.change(
                    video.production_id, expected_revision=1, changes=(told, second), changed_by="owner"
                )
        assert await world.store.takes(video.production_id) == (lost,)
        assert await world.committed(video) == 300_000


    @pytest.mark.asyncio
    @pytest.mark.parametrize("dry", [False, True], ids=["over", "dry"])
    async def test_a_run_that_is_over_or_dry_pays_for_nothing(self, world: World, dry: bool) -> None:
        """A worker that lost only its server can still reach the store, and would go on ordering."""
        video = await world.video(limit_micros=DOLLAR)
        first, _ = await claim(world, video, micros=300_000)
        await world.end_run(dry=dry)
        with pytest.raises(NotEnoughLeft, match="may spend nothing" if dry else "has been stopped"):
            await claim(world, video, CHECK, micros=300_000)
        assert await world.store.takes(video.production_id) == (first,)
        assert await world.committed(video) == 300_000
        # What it began is still settled, and what is free can still be made.
        assert (await end(world, first, ready(100_000))).charged_micros == 100_000
        assert (await claim(world, video, CHECK))[1]
        # But not by the run that is over: whoever stopped it wants no more of it, also where it is free.
        free = claim(world, video, shot_part("street"), run_job_id=world.run_job_id)
        if dry:
            assert (await free)[1]
        else:
            with pytest.raises(NotEnoughLeft, match="has been stopped"):
                await free

    @pytest.mark.asyncio
    async def test_nothing_is_paid_for_above_what_was_approved(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        first, _ = await claim(world, video, micros=300_000, most_micros=500_000)
        with pytest.raises(NotEnoughLeft) as refused:
            await claim(world, video, CHECK, micros=300_000, most_micros=500_000)
        assert str(refused.value) == (
            "This could cost up to $0.30, but only $0.20 is left of the $0.50 that was approved for this video."
        )
        assert await world.store.takes(video.production_id) == (first,)
        assert await world.committed(video) == 300_000
        # It counts what was charged, once that is known.
        await end(world, first, ready(100_000))
        assert (await claim(world, video, CHECK, micros=300_000, most_micros=500_000))[1]
        with pytest.raises(NotEnoughLeft, match="No money was approved for this video"):
            await claim(world, video, shot_part("street"), micros=1, most_micros=0)

    @pytest.mark.asyncio
    async def test_two_shots_at_once_do_not_go_above_what_was_approved(self, world: World) -> None:
        video = await world.video(limit_micros=DOLLAR)
        both = [claim(world, video, part, micros=300_000, most_micros=500_000) for part in (ARM, CHECK)]
        made = await asyncio.gather(*both, return_exceptions=True)
        assert sorted(type(one).__name__ for one in made) == ["NotEnoughLeft", "tuple"]
        assert await world.committed(video) == 300_000


class RestCases:
    """What every memory of failing tools must do. A test class with `rests` and `clock` fixtures gets these."""

    @pytest.mark.asyncio
    async def test_a_tool_rests_after_three_failures_and_longer_each_time(self, rests: ToolRests, clock: Any) -> None:
        for minutes in (1, 5, 30, 30):
            while await rests.resting_until("maker") is None:
                await rests.failed("maker", None)
            until = await rests.resting_until("maker")
            assert until is not None and (until - clock()).total_seconds() == minutes * 60
            assert await rests.resting_until("other") is None
            clock.pass_by(minutes=minutes)
        await rests.worked("maker")
        await rests.failed("maker", None)
        assert await rests.resting_until("maker") is None

    @pytest.mark.asyncio
    async def test_failures_during_a_rest_do_not_make_it_longer(self, rests: ToolRests, clock: Any) -> None:
        for _ in range(3):
            await rests.failed("maker", None)
        until = await rests.resting_until("maker")
        clock.pass_by(seconds=20)
        await asyncio.gather(*(rests.failed("maker", None) for _ in range(5)))
        assert await rests.resting_until("maker") == until

    @pytest.mark.asyncio
    async def test_a_wait_the_service_asked_for_holds_even_when_a_job_ends_well(
        self, rests: ToolRests, clock: Any
    ) -> None:
        await rests.failed("maker", 600)
        await rests.failed("maker", 60)
        await rests.worked("maker")
        until = await rests.resting_until("maker")
        assert until is not None and (until - clock()).total_seconds() == 600
        clock.pass_by(seconds=600)
        assert await rests.resting_until("maker") is None

        await rests.failed("maker", 10**9)
        until = await rests.resting_until("maker")
        assert until is not None and (until - clock()).total_seconds() == 86_400
        await rests.failed("other", float("nan"))
        assert await rests.resting_until("other") is None


def new_id() -> str:
    return str(uuid4())
