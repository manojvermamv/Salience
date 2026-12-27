"""Whole cycles that end at the places a goal names. PostgreSQL is real, the owner's own page is real, and in the first
test so are Temporal and FFmpeg. Nothing is sent anywhere else."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from psycopg.types.json import Jsonb

from salience.api.routes.watch import watch_router
from salience.base.contracts import Actor, Approval, Cycle, GoalSpec
from salience.base.postgres_evidence import PostgresEvidence
from salience.base.runtime import BaseRuntime, posting_loop, postgres_runtime, run_forever
from salience.base.store_memory import InMemoryEvidence
from salience.intelligence.claims import has_fallen
from salience.posting.contracts import Place, PlaceBroken, Usable
from salience.posting.ledger import Row
from salience.posting.places.own_page import OwnPage
from salience.posting.runtime import run_posting
from salience.shared.clock import utcnow
from salience.studio.board import Studio, ToolBoard
from salience.studio.files import StudioFiles
from salience.studio.postgres import PostgresStudioStore
from salience.studio.production import Line, RedoShot
from salience.told import Conflict
from salience.workflows.persistence import CanonicalJobStore
from support.places import LIVE, NOT_THERE, ScriptedPlace, refused
from support.posting_pipeline import CLAIM, SOURCE, PostingPipeline, proof
from support.studio_clips import needs_ffmpeg
from support.studio_productions import intent
from support.studio_whole import moving_clips

from integration.test_base_video_cycle import making

pytestmark = pytest.mark.asyncio
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
OWNER = Actor("owner")
OWN: dict[str, Any] = {"place_id": "own-page"}


def own_page(folder: Path) -> OwnPage:
    return OwnPage({"OWN_PAGE_DIR": str(folder), "OWN_PAGE_ADDRESS": "http://127.0.0.1"})


async def until(what: Callable[[], Awaitable[bool]], seconds: float = 20.0) -> None:
    async with asyncio.timeout(seconds):
        while not await what():
            await asyncio.sleep(0.05)


@asynccontextmanager
async def beside(*loops: Any) -> AsyncIterator[None]:
    """The program's own loops, until the block ends. Ending it is what a killed program looks like to the database."""
    tasks = [asyncio.create_task(loop) for loop in loops]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@needs_ffmpeg
async def test_an_unattended_goal_ends_with_its_video_on_the_own_page(tmp_path: Path) -> None:
    folder = tmp_path / "page"
    clips = moving_clips(tmp_path)
    # The stand-in tools make the same file in every run, and a database that is kept knows that it was posted. So each
    # run has a place of its own.
    place_id = f"page-{uuid4().hex[:8]}"
    async with making(tmp_path / "studio", clips, places={place_id: own_page(folder)}) as here:
        posting = here.stack.runtime.posting
        assert posting is not None
        cycle_id = await here.start(mode="autonomous", places=[{"place_id": place_id}])
        async with beside(posting_loop(posting, 0.1)):
            cycle = await here.go_on(cycle_id)
            for _ in range(100):
                if cycle["state"] != "running":
                    break
                await asyncio.sleep(0.1)
                cycle = await here.go_on(cycle_id)
            summaries = [entry["summary"] for entry in cycle["timeline"]]
            assert (cycle["state"], summaries[-1]) == ("completed", "On your own page."), summaries
            assert "The video goes to your own page now." in summaries
            await asyncio.sleep(0.5)  # a few more rounds
        assert len(list((folder / "videos").iterdir())) == 1
        (post,) = (await here.stack.http.get(f"/v1/base/goals/{cycle['goal_id']}/posts")).json()
        assert (post["state"], post["video_sha256"], post["made_with_ai"]) == (
            "live", cycle["outputs"]["video_sha256"], True
        )
        page = FastAPI()
        page.state.control_token = "t"
        page.include_router(watch_router(folder))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=page), base_url="http://127.0.0.1") as browser:
            shown = await browser.get(post["address"])
            assert shown.status_code == 200 and "Made with AI" in shown.text and "by Ada Example" in shown.text
            assert (await browser.get(f"{post['address']}/video.mp4")).content[4:8] == b"ftyp"


# --- Without Temporal: only what posting and the base have in the database


class BothClaims(InMemoryEvidence):
    """The claims that the stand-in research finds, also in the database, where the ledger looks at them."""

    def keep(self, claim_id: str) -> None:
        claim = self._claims[claim_id]
        with psycopg.connect(DATABASE_URL) as connection:
            connection.execute(
                """
                INSERT INTO claims (id, workspace_id, content_program_id, fingerprint, claim_text, provenance)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (claim_id, claim["workspace_id"], claim["program_id"], uuid4().hex, claim["text"],
                 Jsonb({"proof": claim["proof"]})),
            )

    async def stored_claims(self, *args: Any) -> Any:
        return await PostgresEvidence(DATABASE_URL).stored_claims(*args)

    async def verify_claims(self, *args: Any) -> int:
        await PostgresEvidence(DATABASE_URL).verify_claims(*args)
        return await super().verify_claims(*args)

    async def reject_claims(self, *args: Any) -> int:
        await PostgresEvidence(DATABASE_URL).reject_claims(*args)
        return await super().reject_claims(*args)


class Installation:
    """One database, one studio's folder and one own page, and as many programs over them as a test starts."""

    def __init__(self, folder: Path, workspace: str, program: str) -> None:
        self.folder, self.workspace, self.program = folder, workspace, program
        self.evidence = BothClaims()
        claim = self.claim = self.evidence.add(workspace, program, CLAIM, supporting=1, proof=proof())
        self.evidence.keep(claim)
        self.videos, self.files = PostgresStudioStore(DATABASE_URL), StudioFiles(folder / "files")
        self.pipeline = PostingPipeline(self.evidence, self.videos, self.files, folder)
        self.pipeline.register(workspace, program, "Robots that weld")
        self.pipeline.stable_claims.add(claim)
        self.pipeline.lines = (
            Line(line_id="line-1", shot_id="shot-1", text="This arm learned to weld in 40 hours.", claim_ids=(claim,)),
        )
        self.places: dict[str, Place] = {"own-page": own_page(folder / "page")}

    def program_starts(self) -> BaseRuntime:
        runtime = postgres_runtime(
            self.pipeline, DATABASE_URL, studio=Studio(self.videos, self.files, ToolBoard(self.folder / "t.json")),
            places=self.places,
        )
        # The stand-in research knows only its own claims. The database has the same ones.
        assert runtime.posting is not None and runtime.posting._said is not None
        for one in (runtime.orchestrator, runtime.approvals, runtime.posting, runtime.posting._said):
            one._evidence = self.evidence  # type: ignore[attr-defined]
        return runtime

    async def start(self, runtime: BaseRuntime, *places: Any, mode: Any = "autonomous") -> Cycle:
        goal = await runtime.store.create_goal(
            GoalSpec(
                workspace_id=self.workspace, content_program_id=self.program, niche="Robots that weld", mode=mode,
                video_intent=intent(), places=places or (OWN,),
            )
        )
        cycle = await runtime.orchestrator.start_cycle(goal.goal_id, OWNER)
        return await runtime.orchestrator.run_until_blocked(cycle.cycle_id)

    def pages(self) -> list[Path]:
        videos = self.folder / "page" / "videos"
        return list(videos.iterdir()) if videos.exists() else []


@pytest.fixture
def installation(tmp_path: Path) -> Installation:
    async def make() -> Installation:
        jobs = CanonicalJobStore(DATABASE_URL)
        workspace = await jobs.create_workspace(slug=f"posting-{uuid4().hex}", display_name="Posting")
        program = await jobs.create_content_program(
            workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="Robots that weld"
        )
        return Installation(tmp_path, workspace.workspace_id, program.content_program_id)

    return asyncio.run(make())


async def rows(runtime: BaseRuntime, cycle: Cycle) -> list[Row]:
    assert runtime.posting is not None
    return await runtime.posting.ledger.of_cycle(cycle.cycle_id)


async def state(runtime: BaseRuntime, cycle: Cycle) -> str:
    return (await runtime.store.get_cycle(cycle.cycle_id)).state


async def yes(runtime: BaseRuntime, cycle: Cycle) -> Approval:
    request = await runtime.store.get_approval((await runtime.store.get_cycle(cycle.cycle_id)).pending_approval_id or "")
    return await runtime.approvals.decide(
        request.approval_id, actor=OWNER, action="approve", reason="Fine", subject_sha256=request.subject_sha256
    )


async def allowed(runtime: BaseRuntime, cycle: Cycle) -> Cycle:
    while cycle.state == "waiting":
        await yes(runtime, cycle)
        cycle = await runtime.orchestrator.run_until_blocked(cycle.cycle_id)
    return cycle


async def test_the_api_starts_again_between_planning_and_sending(installation: Installation) -> None:
    first = installation.program_starts()
    cycle = await installation.start(first)
    assert (cycle.state, cycle.stage) == ("running", "publication")
    assert [row.state for row in await rows(first, cycle)] == ["planned"] and installation.pages() == []
    # The first program ends here, and another one goes on with what is in the database.
    second = installation.program_starts()
    assert second.posting is not None

    async def is_done() -> bool:
        return await state(second, cycle) == "completed"

    async with beside(run_forever(second, 0.05), posting_loop(second.posting, 0.05)):
        await until(is_done)
        await asyncio.sleep(0.3)
    (row,) = await rows(second, cycle)
    assert row.state == "live" and SOURCE in row.post.text and len(installation.pages()) == 1
    assert (await second.store.list_events(cycle.cycle_id))[-1].summary == "On your own page."


async def test_two_programs_at_once_make_one_post(installation: Installation) -> None:
    programs = [installation.program_starts() for _ in range(2)]
    cycle = await installation.start(programs[0])

    async def is_done() -> bool:
        return await state(programs[0], cycle) == "completed"

    loops = [loop for one in programs if one.posting for loop in (run_forever(one, 0.03), posting_loop(one.posting, 0.02))]
    async with beside(*loops):
        await until(is_done)
        await asyncio.sleep(0.3)
    assert len(await rows(programs[0], cycle)) == len(installation.pages()) == 1


async def test_a_goal_stopped_after_the_yes_and_before_the_send_posts_nothing(installation: Installation) -> None:
    paper = ScriptedPlace()
    installation.places["paper"] = paper
    runtime = installation.program_starts()
    assert runtime.posting is not None
    cycle = await allowed(runtime, await installation.start(runtime, OWN, {"place_id": "paper"}, mode="approval"))
    assert [row.state for row in await rows(runtime, cycle)] == ["planned", "planned"]
    await runtime.panic.stop_all(installation.workspace, OWNER, "Trying the stop")
    async with beside(run_forever(runtime, 0.05), posting_loop(runtime.posting, 0.05)):
        await asyncio.sleep(0.5)
    assert [row.state for row in await rows(runtime, cycle)] == ["cancelled", "cancelled"]
    assert paper.count("send") == 0 and installation.pages() == []
    status = await runtime.panic.status(installation.workspace)
    assert status.all_quiet and status.posts == []


async def test_a_stop_at_the_moment_of_the_yes_leaves_no_post_that_nobody_knows_of(installation: Installation) -> None:
    """Whoever comes first, the stop or the send: what is there is told, and nothing is sent after the stop."""
    runtime = installation.program_starts()
    assert runtime.posting is not None
    cycles = []
    async with beside(posting_loop(runtime.posting, 0.01)):
        for turn in range(6):
            cycle = await installation.start(runtime)
            await asyncio.sleep(turn * 0.004)
            await runtime.store.stop_goal(cycle.goal_id)
            await runtime.orchestrator.run_until_blocked(cycle.cycle_id)
            cycles.append(cycle)
        pages = len(installation.pages())
        await asyncio.sleep(0.5)
    found = [(await rows(runtime, cycle))[0].state for cycle in cycles]
    assert set(found) <= {"cancelled", "live"}
    assert len(installation.pages()) == found.count("live") >= pages
    posts = (await runtime.panic.status(installation.workspace)).posts
    assert len(posts) == found.count("live") and all(post.address for post in posts)


async def test_a_request_about_posts_is_kept_and_read_as_it_was_shown(installation: Installation) -> None:
    installation.places["paper"] = ScriptedPlace(send=[refused(), LIVE])
    runtime = installation.program_starts()
    assert runtime.posting is not None
    cycle = await installation.start(runtime, OWN, {"place_id": "paper", "who_can_see": "everyone"})
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    request = await yes(runtime, cycle)
    with psycopg.connect(DATABASE_URL) as connection:
        found = connection.execute("SELECT effect_type FROM approval_requests WHERE id = %s", (request.approval_id,))
        assert found.fetchone() == ("base.publish",)  # no code of the frozen publication takes it for its own

    async def is_done() -> bool:
        return await state(runtime, cycle) == "completed"

    async with beside(run_forever(runtime, 0.05), posting_loop(runtime.posting, 0.05)):
        await until(is_done)
        last = (await runtime.store.list_events(cycle.cycle_id))[-1].summary
        assert last == "On your own page. Paper refused it: Paper does not take videos of bees."
    assert [one.gate for one in await runtime.store.list_approvals(cycle_id=cycle.cycle_id)].count("publish") == 1


# --- The last check, in the transaction that begins a send


async def due_now(runtime: BaseRuntime, row: Row) -> None:
    """As if the row's time had come."""
    assert runtime.posting is not None
    now = utcnow()
    await runtime.posting.ledger.change(
        row.row_id, ("planned",), lambda one: replace(one, send_at=now, next_look_at=now)
    )


async def paper_to_come(installation: Installation, paper: ScriptedPlace) -> tuple[BaseRuntime, Cycle, Row]:
    """A person allowed Paper for later. The cycle is held, and remembers nothing of its posts."""
    # A place of its own, since a database that is kept can have posts of earlier runs that are due by now.
    place_id = f"paper-{uuid4().hex[:8]}"
    installation.places[place_id] = paper
    runtime = installation.program_starts()
    at = f"{utcnow() + timedelta(hours=12):%H:%M}"
    wish = {"place_id": place_id, "who_can_see": "everyone", "at": at, "time_zone": "UTC"}
    cycle = await allowed(runtime, await installation.start(runtime, wish))
    (row,) = await rows(runtime, cycle)
    data = {key: value for key, value in cycle.data.items() if key != "post_ids"}
    held = await runtime.store.save_cycle(replace(cycle, state="held", data=data), [])  # type: ignore[arg-type]
    return runtime, held, row


@pytest.mark.parametrize("mode", ["sandbox_publish", "research_only"])
async def test_the_database_lets_no_forbidden_post_begin(installation: Installation, mode: Any) -> None:
    paper = ScriptedPlace()
    runtime, cycle, row = await paper_to_come(installation, paper)
    assert runtime.posting is not None
    await runtime.store.set_mode(cycle.goal_id, mode, {})
    await due_now(runtime, row)
    await runtime.posting.sender.send_due()
    assert paper.count("send") == 0 and (await rows(runtime, cycle))[0].state == "planned"
    # The runner then finds the cycle by the ledger's rows.
    await runtime.orchestrator.posts_moved(cycle.cycle_id)
    after = await runtime.store.get_cycle(cycle.cycle_id)
    assert (after.state, after.stage) == (
        ("running", "publish_gate") if mode == "sandbox_publish" else ("ended_at_ceiling", "publication")
    )


async def test_the_database_lets_an_allowed_post_begin(installation: Installation) -> None:
    paper = ScriptedPlace()
    runtime, _, row = await paper_to_come(installation, paper)
    assert runtime.posting is not None
    await due_now(runtime, row)
    await runtime.posting.sender.send_due()
    assert paper.count("send") == 1


async def test_a_mode_that_changes_while_a_place_is_checked_stops_the_send(installation: Installation) -> None:
    paper = ScriptedPlace()
    runtime, cycle, row = await paper_to_come(installation, paper)
    assert runtime.posting is not None
    check = paper.check

    async def and_the_owner_changes_it() -> Usable:
        await runtime.store.set_mode(cycle.goal_id, "sandbox_publish", {})
        return await check()

    paper.check = and_the_owner_changes_it  # type: ignore[method-assign]
    await due_now(runtime, row)
    await runtime.posting.sender.send_due()
    assert paper.count("check") >= 1 and paper.count("send") == 0


async def test_a_change_of_the_video_and_a_send_at_once_leave_one_of_them(installation: Installation) -> None:
    for turn in range(6):
        paper = ScriptedPlace()
        runtime, cycle, row = await paper_to_come(installation, paper)
        assert runtime.posting is not None
        video = await installation.videos.get(cycle.data["production_id"])
        await due_now(runtime, row)

        async def later(seconds: float, work: Any) -> Any:
            await asyncio.sleep(seconds)
            return await work

        change = runtime.orchestrator.change_video(
            video.production_id, OWNER, expected_revision=video.revision, changes=[RedoShot(shot_id="shot-1")]
        )
        changed, _ = await asyncio.gather(
            later(0.0, change), later(turn * 0.006, runtime.posting.sender.send_due()), return_exceptions=True
        )
        sent = paper.count("send")
        refused_it = isinstance(changed, Conflict)
        assert (sent, refused_it) in ((0, False), (1, True)), (turn, sent, changed)


async def test_an_answer_never_sends_what_is_no_longer_allowed(installation: Installation) -> None:
    paper = ScriptedPlace()
    runtime, cycle, row = await paper_to_come(installation, paper)
    posting = runtime.posting
    assert posting is not None
    sent_at = utcnow()
    unknown = await posting.ledger.change(
        row.row_id, ("planned",), lambda one: replace(one, state="unknown", sent_at=sent_at, next_look_at=None)
    )
    assert unknown is not None
    await runtime.store.set_mode(cycle.goal_id, "sandbox_publish", {})

    async def answer() -> None:
        await posting.sender.settle_unknown(row.row_id, address=None, sent_at=unknown.sent_at)

    async with beside(posting_loop(posting, 0.01)):
        await runtime.orchestrator.send_again(unknown, OWNER, answer, is_answer=True)
        await asyncio.sleep(0.5)
    assert paper.count("send") == 0 and (await rows(runtime, cycle))[0].state == "planned"
    assert (await runtime.store.get_cycle(cycle.cycle_id)).stage == "publish_gate"


async def test_a_post_that_a_later_yes_does_not_name_is_asked_about(installation: Installation) -> None:
    first, second = f"first-{uuid4().hex[:8]}", f"second-{uuid4().hex[:8]}"
    cut_off = PlaceBroken("First did not answer.", may_have_sent=True)
    place = ScriptedPlace(outside=False, send=[cut_off, LIVE], look=PlaceBroken("First did not answer."))
    installation.places |= {first: place, second: ScriptedPlace(outside=False)}
    runtime = installation.program_starts()
    posting = runtime.posting
    assert posting is not None
    at = f"{utcnow() + timedelta(hours=12):%H:%M}"
    cycle = await installation.start(runtime, {"place_id": first}, {"place_id": second, "at": at, "time_zone": "UTC"})
    await posting.sender.send_due()
    await runtime.store.set_mode(cycle.goal_id, "approval", {})
    cycle = await allowed(runtime, await runtime.orchestrator.run_until_blocked(cycle.cycle_id))
    assert (cycle.state, cycle.stage) == ("running", "publication")
    place.now_look(NOT_THERE)

    async def is_asked() -> bool:
        return await state(runtime, cycle) == "waiting"

    row = (await rows(runtime, cycle))[0]
    async with beside(run_forever(runtime, 0.05), posting_loop(posting, 0.05)):
        await until(is_asked)
        assert place.count("send") == 1
        request = (await runtime.store.list_approvals("pending", cycle_id=cycle.cycle_id))[0]
        assert first in [post["place_id"] for post in request.subject["posts"]]  # type: ignore[typeddict-item]
        place.now_look(LIVE)
        await yes(runtime, cycle)

        async def is_live() -> bool:
            return (await posting.ledger.get(row.row_id)).state == "live"

        await until(is_live)
    assert place.count("send") == 2


# --- What may not be said any more, and a stop at the last moment


async def test_a_claim_that_is_turned_down_stops_a_planned_post_in_the_database_itself(installation: Installation) -> None:
    runtime = installation.program_starts()
    assert runtime.posting is not None
    cycle = await installation.start(runtime)
    (row,) = await rows(runtime, cycle)
    ledger = runtime.posting.ledger
    assert row.state == "planned" and await ledger.may_be_sent(row)
    lent = await ledger.take(row.row_id, 60)
    assert lent is not None
    # The no comes after the row was lent, and is seen by the step that begins the send.
    await installation.evidence.reject_claims(installation.workspace, installation.program, [installation.claim])
    assert await ledger.start(replace(lent, state="sending"), 60) is None
    async with beside(run_forever(runtime, 0.05), posting_loop(runtime.posting, 0.05)):
        await until(lambda: _is(runtime, cycle, "held"))
        await asyncio.sleep(0.3)
    assert "turned this down" in (await runtime.store.list_events(cycle.cycle_id))[-1].summary
    assert installation.pages() == [] and [one.state for one in await rows(runtime, cycle)] == ["planned"]


async def _is(runtime: BaseRuntime, cycle: Cycle, wanted: str) -> bool:
    return await state(runtime, cycle) == wanted


async def test_who_said_no_is_told_for_a_post_that_is_there(installation: Installation) -> None:
    runtime = installation.program_starts()
    assert runtime.posting is not None
    cycle = await installation.start(runtime)
    async with beside(run_forever(runtime, 0.05), posting_loop(runtime.posting, 0.05)):
        await until(lambda: _is(runtime, cycle, "completed"))
    # Another goal of the program asks about the claim, and a person says no to it.
    other = await installation.start(runtime, mode="approval")
    request = await runtime.store.get_approval(other.pending_approval_id or "")
    await runtime.approvals.decide(
        request.approval_id, actor=OWNER, action="reject", reason="This is false.",
        subject_sha256=request.subject_sha256, rejected_claim_ids=[installation.claim],
    )
    (row,) = await rows(runtime, cycle)
    records = runtime.posting.records

    async def found() -> bool:  # others may be in a database that is kept
        return row.row_id in [one.row_id for one in await records.live_with_fallen_claims()]

    assert await found()
    for _ in range(2):  # told once
        await runtime.posting.tell_of_claims()
        assert not await found()
    told = [
        one.summary for one in await runtime.store.list_notifications() if one.workspace_id == installation.workspace
    ]
    (says,) = [one for one in told if "may not be said any more" in one]
    assert "The owner turned this down" in says and "content base post take-down" in says
    assert len(installation.pages()) == 1


async def test_a_stop_during_an_upload_is_seen_by_the_ledger_before_the_post_is_made(installation: Installation) -> None:
    begun, go_on = asyncio.Event(), asyncio.Event()

    class Uploads(ScriptedPlace):
        async def send(self, post: Any, key: str, notes: Any) -> Any:
            begun.set()
            await go_on.wait()
            return await super().send(post, key, notes)

    paper = installation.places["paper"] = Uploads()
    runtime = installation.program_starts()
    assert runtime.posting is not None
    cycle = await allowed(runtime, await installation.start(runtime, {"place_id": "paper"}, mode="approval"))
    sending = asyncio.create_task(runtime.posting.sender.send_due())
    await begun.wait()
    await runtime.panic.stop_all(installation.workspace, OWNER, "Trying the stop")
    go_on.set()
    await sending
    (row,) = await rows(runtime, cycle)
    assert paper.count("send") == 0 and row.state == "cancelled" and "on its way" in (row.reason or "")
    assert (await runtime.panic.status(installation.workspace)).all_quiet


@pytest.mark.parametrize(
    ("change", "is_found"),
    [
        (None, False),
        ("verification_status = 'rejected'", True),
        ("verification_status = 'contradicted'", True),
        ("provenance = jsonb_set(provenance, '{proof,label}', '\"disputed\"')", True),
        ("provenance = jsonb_set(provenance, '{proof,partly_compared}', 'true')", False),
    ],
)
async def test_the_look_at_posts_starts_from_claims_that_fell(
    installation: Installation, change: str | None, is_found: bool
) -> None:
    """The database finds the same posts as the rule in memory does."""
    runtime = installation.program_starts()
    assert runtime.posting is not None
    cycle = await installation.start(runtime)
    async with beside(run_forever(runtime, 0.05), run_posting(runtime.posting.sender, runtime.posting.readings, 0.05)):
        await until(lambda: _is(runtime, cycle, "completed"))
    (row,) = await rows(runtime, cycle)
    # Another claim of the program fell. No post says it.
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(
            "INSERT INTO claims (workspace_id, content_program_id, fingerprint, claim_text, verification_status)"
            " VALUES (%s, %s, %s, 'Another one.', 'rejected')",
            (installation.workspace, installation.program, uuid4().hex),
        )
        if change is not None:
            connection.execute(f"UPDATE claims SET {change} WHERE id = %s", (installation.claim,))
    in_the_database = [one.row_id for one in await runtime.posting.records.live_with_fallen_claims()]
    (stored,) = (
        await installation.evidence.stored_claims(installation.workspace, installation.program, [installation.claim])
    ).values()
    assert has_fallen(stored["verification_status"], stored["provenance"]["proof"]["label"]) is is_found
    assert (row.row_id in in_the_database) is is_found
