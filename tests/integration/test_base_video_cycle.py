"""Whole cycles that make videos: the API, Temporal, PostgreSQL and FFmpeg are real, and the tools are stand-ins."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy

from salience.workflows import control_plane
from salience.base.contracts import Actor
from salience.base.runtime import postgres_runtime
from salience.intelligence.repository import IntelligenceRepository
from salience.posting.contracts import Place
from salience.shared.clock import utcnow
from salience.studio.claims import StoredClaims
from salience.studio.maker import Maker
from salience.studio.postgres import PostgresStudioStore
from salience.studio.production import SetLine, VideoSettings
from salience.workflows.persistence import CanonicalJobStore
from salience.workflows.video import VideoRequest
from salience.workflows.video_steps import VideoWorkflowState
from support.base_stack import BaseStack, approve, base_stack, drive, start_run
from support.studio_bench import bench
from support.studio_clips import ffprobe, needs_ffmpeg
from support.studio_postgres import DATABASE_URL, new_budget, sql
from support.studio_productions import DOLLAR, intent
from support.studio_runs import TEMPORAL_TARGET, PaidMaker, until
from support.studio_standins import Ear
from support.studio_whole import Studio, moving_clips
from support.video_fixtures import desk_plant_judge, desk_plant_rss_connector

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]
NICHE = "Desk Plant Care"
WISH = intent(required_actions=("Water drains from the pot", "Light falls on the desk")).model_dump(mode="json")
TARGET = {
    "publisher_account_id": "00000000-0000-4000-8000-000000000004",
    "budget_id": "00000000-0000-4000-8000-000000000005",
}


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    return moving_clips(tmp_path_factory.mktemp("clips"))


def script(given: dict[str, Any]) -> dict[str, Any]:
    """Every claim in its own words, over two shots."""
    claims = given["claims"]
    return {
        "headline": "",
        "lines": [
            {"text": claim["text"], "claims": [number], "shot": 1 + number % 2}
            for number, claim in enumerate(claims, 1)
        ],
        "shots": [
            {"action": number, "wanted": action, "search": ["plant"]}
            for number, action in enumerate(given["actions"], 1)
        ],
    }


class Listener(Ear):
    """Hears in the finished video every line that was spoken, or only the last ones."""

    voice: Any = None
    last: int | None = None

    @property
    def hears(self) -> str:
        spoken = list(dict.fromkeys(order.text for order in self.voice.orders))
        return " ".join(spoken if self.last is None else spoken[-self.last :])

    @hears.setter
    def hears(self, _: str) -> None:
        pass


class Making:
    def __init__(self, stack: BaseStack, tools: Studio, maker: Maker) -> None:
        self.stack, self.tools, self.maker = stack, tools, maker
        self.before_the_brief: Callable[[], None] = lambda: None

    async def cycle(self, cycle_id: str) -> dict[str, Any]:
        view: dict[str, Any] = (await self.stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        return view

    async def start(self, **body: Any) -> str:
        """A cycle whose claims a person has checked: nothing compares them on this stack."""
        fields = {"mode": "draft", "video_intent": WISH, "video": {"aspect": "1:1"}, **body}
        cycle_id = await start_run(self.stack, NICHE, **fields)
        await drive(self.stack.runtime, cycle_id)
        self.before_the_brief()
        await approve(self.stack, cycle_id, "evidence")
        return cycle_id

    async def go_on(self, cycle_id: str) -> dict[str, Any]:
        await drive(self.stack.runtime, cycle_id)
        return await self.cycle(cycle_id)

    async def video(self, cycle: dict[str, Any]) -> dict[str, Any]:
        address = f"/v1/base/videos/{cycle['outputs']['production_id']}"
        view: dict[str, Any] = (await self.stack.http.get(address)).json()
        return view

    async def change(self, video: dict[str, Any], *changes: dict[str, Any]) -> dict[str, Any]:
        answer = await self.stack.http.post(
            f"/v1/base/videos/{video['production_id']}/changes",
            json={"expected_revision": video["revision"], "changes": list(changes)},
        )
        assert answer.status_code == 202, answer.text
        cycle: dict[str, Any] = answer.json()["cycle"]
        return cycle


@asynccontextmanager
async def making(
    folder: Path,
    clips: list[Path],
    change: Callable[[Studio], None] = lambda _: None,
    places: Mapping[str, Place] | None = None,
) -> AsyncIterator[Making]:
    tools = Studio(clips)
    tools.writer.answers["script"] = script
    tools.eye.tells = lambda _: "water drains from a pot, and light falls on a desk"
    tools.ear = Listener()
    tools.ear.voice = tools.voice
    change(tools)
    # The clock is real, as the times of the database are.
    here = bench(folder, tools.tools, store=PostgresStudioStore(DATABASE_URL), clock=utcnow)
    maker = Maker(replace(here, claims=StoredClaims(IntelligenceRepository(DATABASE_URL))))
    state = VideoWorkflowState(CanonicalJobStore(DATABASE_URL), maker, beat_seconds=0.2)
    async with base_stack(NICHE, desk_plant_rss_connector(), desk_plant_judge(), video_state=state, places=places) as stack:
        yield Making(stack, tools, maker)


def video_jobs(production_id: str) -> list[tuple[str, str, str]]:
    return [
        tuple(row)
        for row in sql(
            "SELECT id::text, input_payload->>'phase', state FROM jobs "
            "WHERE input_payload->>'production_id' = %s ORDER BY created_at",
            (production_id,),
        )
    ]


async def quiet(here: Making) -> bool:
    status = (await here.stack.http.get("/v1/base/status", params={"workspace_id": here.stack.workspace_id})).json()
    return bool(status["all_quiet"])


async def test_a_goal_ends_in_a_real_video_and_one_shot_is_made_again(tmp_path: Path, clips: list[Path]) -> None:
    async with making(tmp_path, clips) as here:
        cycle = await here.go_on(await here.start())
        summaries = [entry["summary"] for entry in cycle["timeline"]]
        assert cycle["state"] == "ended_at_ceiling", summaries[-1]
        assert summaries[-1] == "The video was made. This goal posts nothing."
        planned = next(one for one in summaries if one.startswith("The video is planned: 2 shots in "))
        seconds = int(planned.removeprefix("The video is planned: 2 shots in ").split()[0])
        assert 1 <= seconds <= 12 and planned.endswith(" seconds. It costs nothing.")
        video = await here.video(cycle)
        assert video["file"]["is_ready"] and video["file"]["is_current"], video["file"]["why_not"]
        assert video["file"]["file_sha256"] == cycle["outputs"]["video_sha256"]
        file = await here.stack.http.get(f"/v1/base/videos/{video['production_id']}/file")
        out = tmp_path / "out.mp4"
        out.write_bytes(file.content)
        assert ffprobe(out, "stream=codec_name,width,height", "-select_streams", "v") == ["h264", "1080", "1080"]
        credits = (await here.stack.http.get(f"/v1/base/videos/{video['production_id']}/credits")).text
        assert "by Ada Example" in credits
        assert len({job for job, _, _ in video_jobs(video["production_id"])}) == 2

        shot = video["shots"][0]
        await here.change(video, {"kind": "redo_shot", "shot_id": shot["shot_id"]})
        after = await here.go_on(cycle["cycle_id"])
        assert after["state"] == "ended_at_ceiling", after["timeline"][-1]["summary"]
        again = await here.video(after)
        assert again["file"]["file_sha256"] != video["file"]["file_sha256"]
        assert [one["file_sha256"] for one in again["earlier_files"]] == [video["file"]["file_sha256"]]
        # Only that shot was made again.
        assert len(again["shots"][0]["takes"]) == 2
        for part, old in (*zip(again["shots"][1:], video["shots"][1:]), *zip(again["lines"], video["lines"])):
            assert part["takes"] == old["takes"]
        assert [phase for _, phase, _ in video_jobs(video["production_id"])] == ["plan", "make"] * 2


async def test_a_person_allows_the_plan_and_the_file(tmp_path: Path, clips: list[Path]) -> None:
    async with making(tmp_path, clips) as here:
        cycle_id = await here.start(mode="approval", publish=TARGET)
        await here.go_on(cycle_id)
        first = await approve_later(here, cycle_id, {"kind": "set_look", "pace": "brisk"})
        request = await approve(here.stack, cycle_id, "create")
        assert request["subject"]["revision"] > first["subject"]["revision"]
        assert [line["text"] for line in request["subject"]["lines"]]
        assert {shot["tool"] for shot in request["subject"]["shots"]} == {"Stand-in shot"}
        await here.go_on(cycle_id)
        request = await approve(here.stack, cycle_id, "publish")
        cycle = await here.go_on(cycle_id)
        assert request["subject"]["video_sha256"] == cycle["outputs"]["video_sha256"]
        assert (cycle["state"], cycle["timeline"][-1]["summary"]) == (
            "completed", "Posting is not connected yet; the video is saved."
        )


async def approve_later(here: Making, cycle_id: str, change: dict[str, Any]) -> dict[str, Any]:
    """The person changes something instead of answering the first request, which is given back."""
    cycle = await here.cycle(cycle_id)
    old: dict[str, Any] = (await here.stack.http.get(f"/v1/base/approvals/{cycle['pending_approval_id']}")).json()
    await here.change(await here.video(cycle), change)
    await here.go_on(cycle_id)
    now = (await here.stack.http.get(f"/v1/base/approvals/{old['approval_id']}")).json()
    assert now["status"] == "cancelled"
    return old


@pytest.mark.parametrize("phase", ["plan", "make"])
async def test_a_stop_ends_a_run_and_leaves_nothing_going(tmp_path: Path, clips: list[Path], phase: str) -> None:
    async with making(tmp_path, clips) as here:
        reached = asyncio.Event()

        async def hangs(_: Any) -> None:
            reached.set()
            await asyncio.sleep(600)

        (here.tools.writer if phase == "plan" else here.tools.footage).hook = hangs
        cycle_id = await here.start()
        driving = asyncio.create_task(here.go_on(cycle_id))
        await asyncio.wait_for(reached.wait(), 60)
        status = (
            await here.stack.http.get("/v1/base/status", params={"workspace_id": here.stack.workspace_id})
        ).json()
        assert status["working"][0]["stage"] == ("brief" if phase == "plan" else "creative")
        ended = await here.stack.http.post(f"/v1/base/cycles/{cycle_id}/end")
        assert ended.json()["state"] == "stopped"
        await driving
        await until(lambda: quiet(here), 30)
        production_id = ended.json()["outputs"]["production_id"]
        assert video_jobs(production_id)[-1][1:] == (phase, "cancelled")
        takes = await here.maker.bench.store.takes(production_id)
        assert not any(take.unfinished for take in takes)


async def running(here: Making, phase: str) -> tuple[str, asyncio.Event]:
    """A cycle that is about to start this run, whose tool then hangs."""
    reached = asyncio.Event()

    async def hangs(_: Any) -> None:
        reached.set()
        await asyncio.sleep(600)

    (here.tools.writer if phase == "plan" else here.tools.footage).hook = hangs
    return await start_run(here.stack, NICHE, mode="draft", video_intent=WISH, video={"aspect": "1:1"}), reached


@pytest.mark.parametrize("phase", ["plan", "make"])
@pytest.mark.parametrize("how", ["the save fails", "another process stops it"])
async def test_a_stop_finds_a_real_run_whose_id_was_never_saved(
    tmp_path: Path, clips: list[Path], monkeypatch: pytest.MonkeyPatch, phase: str, how: str
) -> None:
    key = {"plan": "plan_job_id", "make": "creative_job_id"}[phase]
    async with making(tmp_path, clips) as here:
        cycle_id, reached = await running(here, phase)
        runtime, stack = here.stack.runtime, here.stack
        await drive(runtime, cycle_id)
        save, start = runtime.store.save_cycle, stack.plane.start_video
        other = postgres_runtime(stack.plane, DATABASE_URL, studio=runtime.studio)

        async def failing(cycle: Any, events: Any) -> Any:
            if key in cycle.data:
                raise RuntimeError("the database is away")
            return await save(cycle, events)

        async def stopped_meanwhile(order: Any, now: str) -> Any:
            run = await start(order, now)
            if now == phase:
                await other.orchestrator.end(cycle_id, Actor("owner"))
            return run

        if how == "the save fails":
            monkeypatch.setattr(runtime.store, "save_cycle", failing)
        else:
            monkeypatch.setattr(stack.plane, "start_video", stopped_meanwhile)
        await approve(stack, cycle_id, "evidence")
        try:
            await drive(runtime, cycle_id)
        except RuntimeError:
            assert how == "the save fails"
        if how == "the save fails":
            await asyncio.wait_for(reached.wait(), 60)
        monkeypatch.setattr(runtime.store, "save_cycle", save)
        answer = await stack.http.post(
            "/v1/base/stop-all", json={"workspace_id": stack.workspace_id, "reason": "Enough"}
        )
        assert answer.json()["stopped"]["failures"] == []
        await until(lambda: quiet(here), 30)
        production_id = (await here.cycle(cycle_id))["outputs"]["production_id"]
        assert video_jobs(production_id)[-1][1:] == (phase, "cancelled")


async def test_a_no_wins_against_a_change_on_the_real_store(
    tmp_path: Path, clips: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with making(tmp_path, clips) as here:
        cycle_id = await here.start(mode="approval")
        cycle = await here.go_on(cycle_id)
        video, runtime = await here.video(cycle), here.stack.runtime
        address = f"/v1/base/approvals/{cycle['pending_approval_id']}"
        request, save = (await here.stack.http.get(address)).json(), runtime.store.save_cycle

        async def turned_down_after(saved: Any, events: Any) -> Any:
            monkeypatch.setattr(runtime.store, "save_cycle", save)
            done = await save(saved, events)
            await runtime.approvals.decide(
                request["approval_id"], actor=Actor("reviewer", "Ann"), action="reject", reason="Make nothing",
                subject_sha256=request["subject_sha256"],
            )
            return done

        monkeypatch.setattr(runtime.store, "save_cycle", turned_down_after)
        answer = await here.stack.http.post(
            f"/v1/base/videos/{video['production_id']}/changes",
            json={"expected_revision": video["revision"], "changes": [{"kind": "set_look", "pace": "brisk"}]},
        )
        assert answer.status_code == 409 and "just turned down" in answer.json()["detail"]
        cycle = await here.go_on(cycle_id)
        assert cycle["state"] == "rejected" and (await here.video(cycle))["revision"] == video["revision"]
        assert cycle["timeline"][-1]["summary"].endswith("was turned down: Make nothing.")


async def test_a_change_of_an_ended_cycle_is_finished_by_the_next_tick(
    tmp_path: Path, clips: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with making(tmp_path, clips) as here:
        cycle_id = await here.start()
        video = await here.video(await here.go_on(cycle_id))
        runtime = here.stack.runtime
        save = runtime.store.save_cycle

        async def failing(cycle: Any, events: Any) -> Any:
            if "change" not in cycle.data:
                raise RuntimeError("the database is away")
            return await save(cycle, events)

        monkeypatch.setattr(runtime.store, "save_cycle", failing)
        order: dict[str, Any] = {
            "expected_revision": video["revision"],
            "changes": [{"kind": "redo_shot", "shot_id": video["shots"][0]["shot_id"]}],
        }
        address = f"/v1/base/videos/{video['production_id']}/changes"
        with pytest.raises(RuntimeError):
            await here.stack.http.post(address, json=order)
        monkeypatch.setattr(runtime.store, "save_cycle", save)
        cycle = await here.go_on(cycle_id)
        assert cycle["state"] == "ended_at_ceiling", cycle["timeline"][-1]["summary"]
        assert (await here.stack.http.post(address, json=order)).status_code == 202
        after = await here.video(cycle)
        assert len(after["changes"]) == 1 and len(after["shots"][0]["takes"]) == 2
        assert [phase for _, phase, _ in video_jobs(video["production_id"])] == ["plan", "make"] * 2


@pytest.mark.parametrize("gone", [True, False])
async def test_a_job_that_is_stopping_is_ended_only_when_its_workflow_is_gone(
    tmp_path: Path, clips: list[Path], gone: bool
) -> None:
    async with making(tmp_path, clips) as here:
        cycle_id, reached = await running(here, "make")
        await drive(here.stack.runtime, cycle_id)
        await approve(here.stack, cycle_id, "evidence")
        driving = asyncio.create_task(here.go_on(cycle_id))
        await asyncio.wait_for(reached.wait(), 60)
        jobs, plane = CanonicalJobStore(DATABASE_URL), here.stack.plane
        job_id = (await here.cycle(cycle_id))["outputs"]["creative_job_id"]
        workflow_id = await jobs.workflow_run_id_for_job(job_id)
        assert workflow_id is not None
        await jobs.mark_video_run_ending(await jobs.run_for_workflow(workflow_id))
        client = await Client.connect(TEMPORAL_TARGET)
        if gone:
            await client.get_workflow_handle(workflow_id).terminate("by hand")
        # The base takes no word for it that the run is over.
        run = await plane.cancel_creative(job_id)
        assert run is not None and run.state == ("cancelled" if gone else "stopping")
        await here.stack.http.post(f"/v1/base/cycles/{cycle_id}/end")
        await driving
        await until(lambda: quiet(here), 30)


async def test_a_run_that_was_booked_and_never_begun_is_begun_the_next_time(
    tmp_path: Path, clips: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with making(tmp_path, clips) as here:

        async def away(*_: Any, **__: Any) -> Any:
            raise RuntimeError("Temporal is away")

        connect: Callable[..., Awaitable[Any]] = Client.connect
        here.before_the_brief = lambda: monkeypatch.setattr(control_plane.Client, "connect", away)
        cycle_id = await here.start()
        with pytest.raises(RuntimeError):
            await here.stack.runtime.orchestrator.run_until_blocked(cycle_id)
        production_id = (await here.cycle(cycle_id))["outputs"]["production_id"]
        assert [state for _, _, state in video_jobs(production_id)] == ["queued"]
        monkeypatch.setattr(control_plane.Client, "connect", connect)
        cycle = await here.go_on(cycle_id)
        assert cycle["state"] == "ended_at_ceiling", cycle["timeline"][-1]["summary"]
        assert len(video_jobs(production_id)) == 2


class Outage:
    """The control plane's own way to Temporal, which can be cut. The worker and the server know nothing of it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.away = False
        connect: Callable[..., Awaitable[Any]] = Client.connect

        async def reach(*args: Any, **kwargs: Any) -> Any:
            if self.away:
                raise RuntimeError("Temporal is away")
            return await connect(*args, **kwargs)

        monkeypatch.setattr(control_plane.Client, "connect", reach)


async def parked(here: Making, outage: Outage) -> str:
    """A cycle that was parked while its planning run was being started. Temporal is back."""
    here.before_the_brief = lambda: setattr(outage, "away", True)
    cycle_id = await here.start()
    for _ in range(3):
        await here.stack.runtime.orchestrator._count_failure(cycle_id, await failed_tick(here, cycle_id))
    outage.away = False
    cycle = await here.cycle(cycle_id)
    assert cycle["state"] == "held", cycle["timeline"][-1]["summary"]
    return cycle_id


async def failed_tick(here: Making, cycle_id: str) -> Exception:
    """One look of the runner at this cycle alone, since other tests' cycles are in the same database."""
    with pytest.raises(RuntimeError) as error:
        await here.stack.runtime.orchestrator.run_until_blocked(cycle_id)
    return error.value


async def test_a_cycle_that_was_parked_in_an_outage_goes_on_with_one_run(
    tmp_path: Path, clips: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with making(tmp_path, clips) as here:
        cycle_id = await parked(here, Outage(monkeypatch))
        production_id = (await here.cycle(cycle_id))["outputs"]["production_id"]
        (booked,) = video_jobs(production_id)
        assert booked[1:] == ("plan", "queued")
        assert (await here.stack.http.post(f"/v1/base/cycles/{cycle_id}/resume")).status_code == 200
        cycle = await here.go_on(cycle_id)
        assert cycle["state"] == "ended_at_ceiling", cycle["timeline"][-1]["summary"]
        assert (await here.video(cycle))["file"]["is_ready"]
        jobs = video_jobs(production_id)
        assert [job[1:] for job in jobs] == [("plan", "succeeded"), ("make", "succeeded")] and jobs[0][0] == booked[0]


@pytest.mark.parametrize("late", ["after it was given up", "beside a resume"])
async def test_a_start_that_was_only_slow_neither_goes_on_nor_runs_twice(
    tmp_path: Path, clips: list[Path], monkeypatch: pytest.MonkeyPatch, late: str
) -> None:
    async with making(tmp_path, clips) as here:
        cycle_id = await parked(here, Outage(monkeypatch))
        production_id = (await here.cycle(cycle_id))["outputs"]["production_id"]
        ((job_id, _, _),) = video_jobs(production_id)
        workflow_id = await CanonicalJobStore(DATABASE_URL).workflow_run_id_for_job(job_id)
        assert workflow_id is not None
        client = await Client.connect(TEMPORAL_TARGET)

        async def the_slow_start() -> Any:
            """What the first process had sent, arriving only now."""
            return await client.start_workflow(
                "VideoWorkflow",
                VideoRequest(production_id, "plan", 1),
                id=workflow_id,
                task_queue=here.stack.plane._task_queue,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )

        if late == "after it was given up":
            await here.stack.http.post(f"/v1/base/cycles/{cycle_id}/end")
            assert video_jobs(production_id)[0][2] == "cancelled"
            handle = await the_slow_start()
            await asyncio.wait_for(handle.result(), 30)
            assert here.tools.writer.orders == []
            assert await quiet(here)
        else:
            await the_slow_start()
            await here.stack.http.post(f"/v1/base/cycles/{cycle_id}/resume")
            cycle = await here.go_on(cycle_id)
            assert cycle["state"] == "ended_at_ceiling", cycle["timeline"][-1]["summary"]
            assert len(video_jobs(production_id)) == 2
            assert len([order for order in here.tools.writer.orders if order.task == "script"]) == 1


async def test_a_run_that_was_never_begun_can_be_stopped_for_good(tmp_path: Path, clips: list[Path]) -> None:
    async with making(tmp_path, clips) as here:
        cycle_id = await here.start()
        cycle = await here.go_on(cycle_id)
        video = await here.maker.bench.store.get(cycle["outputs"]["production_id"])
        run = await book(here, video)
        stopped = await here.stack.plane.cancel_creative(str(run.job_id))
        assert stopped is not None and stopped.state == "cancelled"


async def book(here: Making, video: Any) -> Any:
    return await CanonicalJobStore(DATABASE_URL).create_video_run(
        workflow_run_id=f"control-video-{video.production_id}-never",
        task_queue="nobody",
        workspace_id=video.workspace_id,
        content_program_id=video.content_program_id,
        production_id=video.production_id,
        phase="plan",
        revision=video.revision,
        idempotency_key=f"never-{video.production_id}",
        dry_run=True,
    )


async def test_an_unattended_goal_waits_for_a_person_before_it_pays(tmp_path: Path, clips: list[Path]) -> None:
    service = PaidMaker(clips)
    service.finished.set()

    def paid(tools: Studio) -> None:
        tools.footage = service

    async with making(tmp_path, clips, paid) as here:
        settings = VideoSettings(aspect="1:1", tools={"shot": ("paid-maker",)}, item_limit_micros=DOLLAR)
        cycle_id = await here.start(
            max_cycle_spend_micros=DOLLAR,
            creative_budget_id=new_budget(here.stack.workspace_id, here.stack.program_id, 2 * DOLLAR),
            video=settings.model_dump(mode="json"),
        )
        cycle = await here.go_on(cycle_id)
        assert (cycle["state"], cycle["stage"]) == ("waiting", "create_gate")
        assert (await here.video(cycle))["spent_micros"] == 0 and service.orders == []
        assert [phase for _, phase, _ in video_jobs(cycle["outputs"]["production_id"])] == ["plan"]
        await approve(here.stack, cycle_id, "create")
        cycle = await here.go_on(cycle_id)
        assert cycle["state"] == "ended_at_ceiling", cycle["timeline"][-1]["summary"]
        assert len(service.orders) == 2 and (await here.video(cycle))["spent_micros"] == DOLLAR // 10


async def test_money_is_spent_only_within_the_yes_and_from_the_cycles_budget(tmp_path: Path, clips: list[Path]) -> None:
    service = PaidMaker(clips)
    service.finished.set()

    def paid(tools: Studio) -> None:
        tools.footage = service

    async with making(tmp_path, clips, paid) as here:
        budget = new_budget(here.stack.workspace_id, here.stack.program_id, 2 * DOLLAR)
        settings = VideoSettings(aspect="1:1", tools={"shot": ("paid-maker",)}, item_limit_micros=DOLLAR)
        cycle_id = await here.start(
            mode="approval",
            max_cycle_spend_micros=DOLLAR,
            creative_budget_id=budget,
            video=settings.model_dump(mode="json"),
        )
        await here.go_on(cycle_id)
        assert service.orders == []
        request = await approve(here.stack, cycle_id, "create")
        subject = request["subject"]
        assert (subject["price_micros"], subject["most_micros"], subject["cycle_limit_micros"]) == (
            2 * DOLLAR // 10, 6 * DOLLAR // 10, DOLLAR
        )
        assert "It costs $0.20, and at most $0.60." in request["summary"]
        cycle = await here.go_on(cycle_id)
        assert cycle["state"] == "completed", cycle["timeline"][-1]["summary"]
        assert cycle["timeline"][-1]["summary"].endswith("Spent $0.10 of $1.00.")
        assert len(service.orders) == 2
        video = await here.video(cycle)
        assert video["spent_micros"] == DOLLAR // 10

        # The cycle is over and its money closed. Doing a shot again for money asks once more, with what is left.
        await here.stack.runtime.budgets.close_finished()
        shot_id = video["shots"][0]["shot_id"]
        await here.go_on((await here.change(video, {"kind": "redo_shot", "shot_id": shot_id}))["cycle_id"])
        assert len(service.orders) == 2
        request = await approve(here.stack, cycle_id, "create")
        assert (request["subject"]["price_micros"], request["subject"]["spent_micros"]) == (DOLLAR // 10, DOLLAR // 10)
        cycle = await here.go_on(cycle_id)
        assert cycle["timeline"][-1]["summary"].endswith("Spent $0.15 of $1.00.")
        assert len(service.orders) == 3


async def test_words_that_a_person_wrote_are_what_is_said(tmp_path: Path, clips: list[Path]) -> None:
    async with making(tmp_path, clips) as here:
        cycle = await here.go_on(await here.start())
        video = await here.video(cycle)
        line = video["lines"][0]
        here.tools.ear.last = len(video["lines"])
        change = SetLine(line_id=line["line_id"], text="Look at this little plant.", claim_ids=())
        await here.change(video, change.model_dump(mode="json", exclude_none=True))
        cycle = await here.go_on(cycle["cycle_id"])
        assert cycle["state"] == "ended_at_ceiling", cycle["timeline"][-1]["summary"]
        assert "Look at this little plant." in [order.text for order in here.tools.voice.orders]
