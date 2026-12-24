"""A stop on Temporal really stops research: the judge program that is reading ends, and nothing it read is kept."""

import asyncio
import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from temporalio.api.enums.v1 import PendingActivityState
from temporalio.client import Client, WorkflowExecutionStatus, WorkflowHandle
from temporalio.worker import Replayer
from test_base_video_intent import (
    ADVANTAGE,
    COMPUTING,
    NICHE,
    _fixed_feed,
    _stored,
)

from salience.research.relevance import (
    CommandRelevanceJudge,
    RelevanceReport,
    RelevanceTopic,
    SourceText,
    SourceVerdict,
)
from salience.workflows.intelligence import FETCH_HEARTBEAT_SECONDS, IntelligenceLoopWorkflow
from salience.workflows.persistence import CanonicalJobStore
from support.base_stack import BaseStack, base_stack, drive, start_run
from support.video_fixtures import VIDEO_INTENT, judge_program


def _endless_judge(directory: Path) -> tuple[CommandRelevanceJudge, Path]:
    """A program that has been given the sources and reads on and on, and the file it writes its process id to."""
    note = directory / "judge.pid"
    program = judge_program(directory, f"""
        import time
        with open({str(note)!r}, "w") as file:
            file.write(f"{{os.getpid()}}\\n")
        time.sleep(600)
        result = None
    """)
    return CommandRelevanceJudge(program), note


def _is_running(process_id: int) -> bool:
    try:
        os.kill(process_id, 0)
    except ProcessLookupError:
        return False
    return True


class _WaitingJudge:
    """A judge that answers when told to, that every source is about the topic."""

    def __init__(self) -> None:
        self.reading = asyncio.Event()
        self.answer = asyncio.Event()

    async def judge(self, topic: RelevanceTopic, sources: Sequence[SourceText]) -> RelevanceReport:
        self.reading.set()
        await self.answer.wait()
        return RelevanceReport("waiting", "Anything at all", tuple(SourceVerdict("about") for _ in sources))


async def _research_run(job_id: str) -> WorkflowHandle[Any, Any]:
    """The Temporal workflow behind a research job."""
    temporal = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    workflow_id = await CanonicalJobStore(os.environ["TEST_DATABASE_URL"]).workflow_run_id_for_job(job_id)
    assert workflow_id is not None
    return temporal.get_workflow_handle(workflow_id)


async def _stop_all(stack: BaseStack) -> dict[str, Any]:
    response = await stack.http.post(
        "/v1/base/stop-all", json={"workspace_id": stack.workspace_id, "reason": "the reading took too long"}
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _status(stack: BaseStack) -> dict[str, Any]:
    response = await stack.http.get("/v1/base/status", params={"workspace_id": stack.workspace_id})
    assert response.status_code == 200, response.text
    return dict(response.json())


@pytest.mark.asyncio
@pytest.mark.parametrize("video", [False, True], ids=["standard", "video"])
async def test_stop_all_while_a_judge_reads_ends_it_and_keeps_nothing(video: bool, tmp_path: Path) -> None:
    judge, note = _endless_judge(tmp_path)
    async with base_stack(NICHE, _fixed_feed(COMPUTING, ADVANTAGE), judge) as stack:
        intent = {"video_intent": VIDEO_INTENT} if video else {}
        cycle_id = await start_run(stack, NICHE, mode="draft", max_cycle_spend_micros=0, **intent)
        runner = asyncio.create_task(drive(stack.runtime, cycle_id))
        async with asyncio.timeout(20):
            while not (note.exists() and note.read_text().endswith("\n")):
                await asyncio.sleep(0.05)
        process_id = int(note.read_text())
        assert _is_running(process_id)

        pressed = time.monotonic()
        reply = await _stop_all(stack)
        (work,) = reply["stopped"].pop("work")
        assert work["state"] == "cannot_stop" and "has not said yet that it stopped" in work["says"]
        assert reply["stopped"] == {"goals_stopped": 1, "cycles_stopped": 1, "failures": [], "permissions_ended": ""}
        assert reply["status"]["all_quiet"] is False
        assert [entry["sentence"] for entry in reply["status"]["working"]] == ["Researching; asked to stop just now."]

        while not (status := await _status(stack))["all_quiet"]:
            # The stop reaches the judge with the fetch's next heartbeat, long before the judge's own time is up.
            assert time.monotonic() - pressed < FETCH_HEARTBEAT_SECONDS + 3.5, status["working"]
            await asyncio.sleep(0.2)
        # Quiet means that the program is gone, not only told to go.
        assert not _is_running(process_id)
        assert (status["working"], status["counts"]) == ([], {"stopped": 1})
        await asyncio.wait_for(runner, timeout=10)

        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        assert cycle["state"] == "stopped"
        assert [entry["summary"] for entry in cycle["timeline"]] == [
            "A new cycle started.",
            "The research step started.",
            "The owner stopped everything in this workspace: the reading took too long.",
            "The research step was asked to stop.",
        ]
        job_id = cycle["outputs"]["research_job_id"]
        research = (await stack.http.get(f"/v1/intelligence/runs/{job_id}")).json()
        assert research["state"] == "cancelled"

        # The run is over in Temporal too, so nothing can be stored later.
        run = await _research_run(job_id)
        async with asyncio.timeout(10):
            while (description := await run.describe()).status == WorkflowExecutionStatus.RUNNING:
                await asyncio.sleep(0.05)
        assert description.status == WorkflowExecutionStatus.COMPLETED
        assert await asyncio.to_thread(_stored, stack.program_id) == ([], [])
        await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(await run.fetch_history())


@pytest.mark.asyncio
async def test_an_answer_that_comes_after_the_stop_is_not_kept() -> None:
    # The stop reaches the fetch only with its next heartbeat, seconds later; the judge can answer before that.
    judge = _WaitingJudge()
    async with base_stack(NICHE, _fixed_feed(COMPUTING), judge) as stack:
        cycle_id = await start_run(stack, NICHE, mode="draft", max_cycle_spend_micros=0)
        runner = asyncio.create_task(drive(stack.runtime, cycle_id))
        await asyncio.wait_for(judge.reading.wait(), timeout=20)
        await _stop_all(stack)
        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        run = await _research_run(cycle["outputs"]["research_job_id"])
        async with asyncio.timeout(10):
            while not any(
                pending.state == PendingActivityState.PENDING_ACTIVITY_STATE_CANCEL_REQUESTED
                for pending in (await run.describe()).raw_description.pending_activities
            ):
                await asyncio.sleep(0.01)
        judge.answer.set()

        assert (await asyncio.wait_for(run.result(), timeout=10))["state"] == "cancelled"
        await asyncio.wait_for(runner, timeout=10)
        assert await asyncio.to_thread(_stored, stack.program_id) == ([], [])
        assert (await _status(stack))["all_quiet"] is True


@pytest.mark.asyncio
async def test_pressing_stop_again_reaches_a_run_the_first_stop_could_not(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    judge, note = _endless_judge(tmp_path)
    async with base_stack(NICHE, _fixed_feed(COMPUTING), judge) as stack:
        cycle_id = await start_run(stack, NICHE, mode="draft", max_cycle_spend_micros=0)
        runner = asyncio.create_task(drive(stack.runtime, cycle_id))
        async with asyncio.timeout(20):
            while not (note.exists() and note.read_text().endswith("\n")):
                await asyncio.sleep(0.05)
        process_id = int(note.read_text())

        with monkeypatch.context() as broken:
            # The API cannot reach Temporal; the worker still can.
            broken.setattr(Client, "connect", AsyncMock(side_effect=RuntimeError("temporal is unreachable")))
            reply = await _stop_all(stack)
        assert [entry["sentence"] for entry in reply["status"]["working"]] == [
            "Researching; asking it to stop failed just now."
        ]
        await asyncio.wait_for(runner, timeout=10)
        assert _is_running(process_id)

        reply = await _stop_all(stack)
        (work,) = reply["stopped"].pop("work")
        assert work["state"] == "cannot_stop" and "has not said yet that it stopped" in work["says"]
        assert reply["stopped"] == {"goals_stopped": 0, "cycles_stopped": 0, "failures": [], "permissions_ended": ""}
        # The stop can reach the run before its status is read. The timeline below shows that it was asked again.
        working = [entry["sentence"] for entry in reply["status"]["working"]]
        assert working in ([], ["Researching; asked to stop just now."])
        async with asyncio.timeout(15):
            while not (await _status(stack))["all_quiet"]:
                await asyncio.sleep(0.2)
        assert not _is_running(process_id)
        assert await asyncio.to_thread(_stored, stack.program_id) == ([], [])

        # Nothing is left to stop, so another press adds nothing.
        await _stop_all(stack)
        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        assert [entry["summary"] for entry in cycle["timeline"]] == [
            "A new cycle started.",
            "The research step started.",
            "The owner stopped everything in this workspace: the reading took too long.",
            "The research step could not be asked to stop; it may still be running.",
            "The research step was asked to stop.",
        ]
