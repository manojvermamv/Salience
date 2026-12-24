"""A research run's output records the ids of the claims it proposed, which of its sources were about its topic
and, for a video run, its research plan's status. A run with nothing on topic is refused after its fetch; one
whose stage fails is recorded failed, with the failure's own words as its reason. The fetch stage says it is alive
while it works, and runs recorded before that replay. A run asked to stop gives up the stage in progress."""

from __future__ import annotations

import asyncio
import base64
import builtins
import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from temporalio.api.enums.v1 import PendingActivityState
from temporalio.api.failure.v1 import Failure
from temporalio.client import WorkflowHistory
from temporalio.converter import DataConverter
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    CancelledError,
    RetryState,
    TimeoutError,
    TimeoutType,
)
from temporalio.testing import ActivityEnvironment
from temporalio.worker import Replayer
from temporalio.workflow import ActivityCancellationType

from salience.agents.execution import AgentInvocation
from salience.workflows import intelligence
from salience.workflows.intelligence import (
    IntelligenceActivities,
    IntelligenceLoopRequest,
    IntelligenceLoopResult,
    IntelligenceLoopWorkflow,
    _failure_reason,
    _found_source,
    _result_payload,
)
from support.claim_fixtures import ScriptedClaimJudge, ScriptedReader, article

RELEVANCE: dict[str, Any] = {
    "outcome": "kept",
    "judge_id": "test-judge",
    "topic_meaning": "Growing plants on a desk.",
    "found": 2,
    "about": 1,
    "not_about": 1,
    "unchecked": 0,
    "not_considered": 0,
    "left_out": [
        {"title": "Desk jobs", "source_uri": "https://news.example/jobs", "verdict": "not_about", "subject": "hiring"}
    ],
}
NONE_ABOUT: dict[str, Any] = {**RELEVANCE, "outcome": "none_about_topic", "about": 0, "not_about": 2}
UNDECIDED: dict[str, Any] = {
    **RELEVANCE, "outcome": "undecided", "about": 0, "not_about": 0, "unchecked": 2, "left_out": [],
}
CHECK_UNAVAILABLE: dict[str, Any] = {**UNDECIDED, "outcome": "check_unavailable", "judge_id": "", "topic_meaning": ""}
NO_JUDGE: dict[str, Any] = {**CHECK_UNAVAILABLE, "outcome": "no_judge"}
NO_TEXT: dict[str, Any] = {**CHECK_UNAVAILABLE, "outcome": "no_text"}


def test_result_payload_always_has_claim_ids() -> None:
    result = IntelligenceLoopResult(state="completed", job_id="j", trace_id="t")

    assert _result_payload(result)["claim_ids"] == []


def test_result_payload_keeps_claim_order() -> None:
    result = IntelligenceLoopResult(state="completed", job_id="j", trace_id="t", claim_ids=("b", "a"))

    assert _result_payload(result)["claim_ids"] == ["b", "a"]


def _complete(payload: dict[str, Any]) -> tuple[IntelligenceLoopResult, dict[str, object]]:
    stored: dict[str, object] = {}

    class Store:
        async def complete_with_output(self, run: object, *, status: str, output: dict[str, object]) -> None:
            stored.update(output)

    activities = IntelligenceActivities(SimpleNamespace(store=Store()))  # type: ignore[arg-type]

    async def run() -> SimpleNamespace:
        return SimpleNamespace(job_id="j", trace_context=SimpleNamespace(trace_id="t"))

    activities._run = run  # type: ignore[assignment, method-assign]
    payload = {"lead_agent_run_id": "lead", "research_agent_run_id": "research", **payload}
    return asyncio.run(activities.complete(payload)), stored


def test_complete_collects_claim_ids() -> None:
    result, output = _complete({"claims": [{"id": "c1"}, {"id": "c2"}]})

    assert result.claim_ids == ("c1", "c2")
    assert output["claim_ids"] == ["c1", "c2"]


def test_complete_of_a_denied_run_without_claims_records_an_empty_list() -> None:
    result, output = _complete({"denial_reason": "policy"})

    assert result.claim_ids == ()
    assert output["claim_ids"] == []


def test_result_payload_has_the_research_plan_status_of_a_video_run() -> None:
    result = IntelligenceLoopResult(state="completed", job_id="j", trace_id="t", research_plan_status="topic_only")

    assert _result_payload(result)["research_plan_status"] == "topic_only"


def test_result_payload_of_a_standard_run_has_no_research_plan_status() -> None:
    result = IntelligenceLoopResult(state="completed", job_id="j", trace_id="t")

    assert "research_plan_status" not in _result_payload(result)


def test_complete_records_the_research_plan_status() -> None:
    plan = {"topic": "tea", "status": "findings_unreviewed"}
    result, output = _complete({"research_plan": plan, "claims": [{"id": "c1"}]})

    assert result.research_plan_status == "findings_unreviewed"
    assert output["research_plan_status"] == "findings_unreviewed"


def test_complete_of_a_denied_video_run_records_that_it_found_nothing() -> None:
    _, output = _complete(
        {"denial_reason": "video_research_no_findings", "research_plan": {"topic": "tea", "status": "no_findings"}}
    )

    assert (output["claim_ids"], output["research_plan_status"]) == ([], "no_findings")


def test_complete_of_a_standard_run_records_no_research_plan_status() -> None:
    result, output = _complete({"claims": [{"id": "c1"}]})

    assert result.research_plan_status is None
    assert "research_plan_status" not in output


def test_complete_records_which_sources_were_about_the_topic() -> None:
    result, output = _complete({"research_relevance": RELEVANCE, "claims": [{"id": "c1"}]})

    assert result.research_relevance == RELEVANCE
    assert output["research_relevance"] == RELEVANCE


def test_complete_of_a_run_whose_sources_were_not_judged_records_nothing_about_them() -> None:
    result, output = _complete({"claims": [{"id": "c1"}]})

    assert result.research_relevance is None
    assert "research_relevance" not in output


def test_complete_records_what_was_read_of_the_articles() -> None:
    reading = {"read": 1, "not_read": 1}
    result, output = _complete({"research_reading": reading})

    assert result.research_reading == output["research_reading"] == reading
    assert "research_reading" not in _complete({})[1]


def test_fail_records_the_run_failed_with_its_cause() -> None:
    stored: list[tuple[str, dict[str, object]]] = []

    class Store:
        async def complete_with_output(self, run: object, *, status: str, output: dict[str, object]) -> None:
            stored.append((status, output))

    activities = IntelligenceActivities(SimpleNamespace(store=Store()))  # type: ignore[arg-type]

    async def run() -> SimpleNamespace:
        return SimpleNamespace(job_id="j", trace_context=SimpleNamespace(trace_id="t"))

    activities._run = run  # type: ignore[assignment, method-assign]
    result = asyncio.run(activities.fail("source request failed with HTTP 403"))

    assert stored == [("failed", {"denial_reason": "source request failed with HTTP 403"})]
    assert result == IntelligenceLoopResult(
        state="failed", job_id="j", trace_id="t", denial_reason="source request failed with HTTP 403"
    )


def _activity_error(*causes: BaseException) -> ActivityError:
    """An activity failure as the workflow sees it: each cause wraps the next."""
    error = ActivityError(
        "Activity task failed",
        scheduled_event_id=1,
        started_event_id=2,
        identity="worker",
        activity_type="salience.intelligence.fetch",
        activity_id="1",
        retry_state=RetryState.MAXIMUM_ATTEMPTS_REACHED,
    )
    outer: BaseException = error
    for cause in causes:
        outer.__cause__ = cause
        outer = cause
    return error


def test_failure_reason_is_the_activity_errors_own_words() -> None:
    error = _activity_error(ApplicationError("source request failed with HTTP 403", type="SourceFetchError"))

    assert _failure_reason(error) == "source request failed with HTTP 403"


def test_failure_reason_is_the_innermost_application_error() -> None:
    error = _activity_error(
        ApplicationError("research failed", type="RuntimeError"),
        ApplicationError("source request failed with HTTP 429", type="SourceFetchError"),
    )

    assert _failure_reason(error) == "source request failed with HTTP 429"


def test_failure_reason_skips_an_inner_error_without_words() -> None:
    # A time budget that ran out wraps Python's TimeoutError, which has no message.
    error = _activity_error(
        ApplicationError("structured RSS search exceeded its total time budget", type="SourceFetchError"),
        ApplicationError("", type="TimeoutError"),
    )

    assert _failure_reason(error) == "structured RSS search exceeded its total time budget"


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        (TimeoutType.START_TO_CLOSE, "it took too long"),
        (TimeoutType.SCHEDULE_TO_CLOSE, "it took too long"),
        # Only a worker that is gone or stuck stops sending heartbeats, however long the stage may take.
        (TimeoutType.HEARTBEAT, "its worker stopped responding"),
        (None, "it took too long"),
    ],
)
def test_failure_reason_of_a_stage_temporal_gave_up_waiting_for_is_plain(
    kind: TimeoutType | None, reason: str
) -> None:
    error = _activity_error(TimeoutError("activity timeout", type=kind, last_heartbeat_details=[]))

    assert _failure_reason(error) == reason


def test_failure_reason_without_an_application_error_names_no_type() -> None:
    assert _failure_reason(_activity_error()) == "it met an error of its own"


async def _run_out_of_time() -> None:
    """Fail as an agent that uses up its own time does."""
    async with asyncio.timeout(0):
        await asyncio.sleep(1)


async def _run_out_of_time_with_words() -> None:
    try:
        await _run_out_of_time()
    except builtins.TimeoutError as error:
        raise RuntimeError("structured RSS search exceeded its total time budget") from error


async def _fail_without_words() -> None:
    raise AssertionError


@pytest.mark.parametrize(
    ("fail", "reason"),
    [
        (_run_out_of_time, "it took too long"),
        (_run_out_of_time_with_words, "structured RSS search exceeded its total time budget"),
        (_fail_without_words, "it met an error of its own"),
    ],
)
def test_failure_reason_of_what_an_activity_raised_as_temporal_hands_it_over(
    fail: Callable[[], Awaitable[None]], reason: str
) -> None:
    # Temporal's SDK gives a failure that had no message one of its own, "Application error".
    converter = DataConverter.default
    failure = Failure()
    try:
        asyncio.run(fail())  # type: ignore[arg-type]
    except Exception as raised:
        converter.failure_converter.to_failure(raised, converter.payload_converter, failure)
    handed_over = converter.failure_converter.from_failure(failure, converter.payload_converter)

    assert _failure_reason(_activity_error(handed_over)) == reason


def test_failure_reason_without_any_words_names_no_type() -> None:
    # A bare assert reaches the workflow as an ApplicationError with no message and the raised type's name.
    error = _activity_error(
        ApplicationError("", type="RuntimeError"),
        ApplicationError("", type="AssertionError"),
    )

    assert _failure_reason(error) == "it met an error of its own"


@pytest.mark.parametrize(
    ("text", "kind", "reason"),
    [
        ("[Errno 8] nodename nor servname provided", "ConnectError", "something that it needs could not be reached"),
        ("connection to 10.0.0.5 failed", "OperationalError", "something that it needs could not be reached"),
        ("", "ReadTimeout", "something that it needs could not be reached"),
        ("[Errno 28] No space left on device: '/x'", "OSError", "a file that it needs could not be used"),
    ],
)
def test_failure_reason_never_has_the_words_of_the_system(text: str, kind: str, reason: str) -> None:
    assert _failure_reason(_activity_error(ApplicationError(text, type=kind))) == reason


def test_failure_reason_quotes_a_url_without_its_query_or_fragment() -> None:
    error = _activity_error(
        ApplicationError(
            "research URL is outside the configured network scope: "
            "https://user:secret@consent.example/agree?key=secret#secret",
            type="NetworkScopeDenied",
        )
    )

    assert _failure_reason(error) == (
        "research URL is outside the configured network scope: https://consent.example/agree"
    )


FINDING: dict[str, Any] = {
    "source_uri": "https://news.example/plants",
    "content": {"title": "Desk plants", "summary": "Water less in winter."},
}


def _request(video: bool = False) -> IntelligenceLoopRequest:
    return IntelligenceLoopRequest(
        workspace_id="w",
        content_program_id="p",
        niche="Desk plants",
        idempotency_key="k",
        video_intent={"objective": "o"} if video else None,
    )


def _fetching(
    research: Callable[[], Awaitable[dict[str, Any]]], asked: list[dict[str, Any]] | None = None
) -> IntelligenceActivities:
    """The activities over stand-in stores, whose research agent answers with `research` and keeps what it is `asked`."""
    asked = [] if asked is None else asked

    async def invoke_from_parent(parent: str, invocation: AgentInvocation) -> SimpleNamespace:
        asked.append(invocation.input)
        return SimpleNamespace(output=await research())

    agents = SimpleNamespace(
        invoke=AsyncMock(return_value=SimpleNamespace(output={})),
        invoke_from_parent=invoke_from_parent,
        describe_agent=lambda agent_id: {"agent_id": agent_id},
    )
    repository = AsyncMock()
    repository.program_name.return_value = "Small gardens"
    repository.record_source.return_value = "source-1"
    repository.record_fetch.return_value = "fetch-1"
    repository.record_evidence.return_value = "evidence-1"
    activities = IntelligenceActivities(
        SimpleNamespace(store=AsyncMock(), repository=repository, agents=agents, crash_at=None)  # type: ignore[arg-type]
    )
    activities._run = AsyncMock(  # type: ignore[method-assign]
        return_value=SimpleNamespace(job_id="j", trace_context=SimpleNamespace(trace_id="t", span_id="s"))
    )
    return activities


def _fetch(output: dict[str, Any]) -> dict[str, Any]:
    async def research() -> dict[str, Any]:
        return output

    # Outside a Temporal activity, as tests and tools may call it.
    return asyncio.run(_fetching(research).fetch(_request()))


def test_fetch_gives_the_research_agent_the_name_of_the_program() -> None:
    asked: list[dict[str, Any]] = []

    async def research() -> dict[str, Any]:
        return {"findings": []}

    activities = _fetching(research, asked)
    asyncio.run(activities.fetch(_request()))

    assert [item["program_name"] for item in asked] == ["Small gardens"]
    activities._state.repository.program_name.assert_awaited_once_with(_request().content_program_id)  # type: ignore[attr-defined]


def test_fetch_copies_which_sources_were_about_the_topic() -> None:
    payload = _fetch({"findings": [FINDING], "relevance": RELEVANCE})

    assert payload["research_relevance"] == RELEVANCE
    assert [item["evidence_id"] for item in payload["observations"]] == ["evidence-1"]


def test_fetch_passes_on_when_a_source_came_out() -> None:
    day = "2026-09-12T03:15:00+00:00"
    dated = {**FINDING, "provenance": {**FINDING.get("provenance", {}), "published_at": day}}
    payload = _fetch({"findings": [dated, FINDING]})

    assert [item.get("published_at") for item in payload["observations"]] == [day, None]
    assert "published_at" not in payload["observations"][1]
    assert _found_source(payload["observations"][0]).published_at == datetime.fromisoformat(day)
    assert _found_source(payload["observations"][1]).published_at is None


@pytest.mark.parametrize("output", [{}, {"relevance": None}, {"relevance": "kept"}], ids=["absent", "none", "text"])
def test_fetch_without_a_relevance_record_adds_no_key(output: dict[str, Any]) -> None:
    assert "research_relevance" not in _fetch({"findings": [FINDING], **output})


def _environment(*pending: tuple[str, PendingActivityState.ValueType]) -> ActivityEnvironment:
    """An activity's surroundings, whose Temporal server knows its run's `pending` activities and their states."""
    known = [SimpleNamespace(activity_id=activity_id, state=state) for activity_id, state in pending]
    description = SimpleNamespace(raw_description=SimpleNamespace(pending_activities=known))
    handle = SimpleNamespace(describe=AsyncMock(return_value=description))
    return ActivityEnvironment(client=SimpleNamespace(get_workflow_handle=lambda *_, **__: handle))  # type: ignore[arg-type]


async def _wait_for(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.001)


async def _no_more(beats: list[int]) -> bool:
    before = len(beats)
    await asyncio.sleep(0.05)
    return len(beats) == before


@pytest.mark.asyncio
async def test_fetch_says_it_is_alive_until_it_returns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(intelligence, "FETCH_HEARTBEAT_SECONDS", 0.001)
    beats: list[int] = []
    answer = asyncio.Event()

    async def research() -> dict[str, Any]:
        await answer.wait()
        return {"findings": []}

    environment = _environment()
    environment.on_heartbeat = lambda *details: beats.append(1)
    running = asyncio.ensure_future(environment.run(_fetching(research).fetch, _request()))
    await _wait_for(lambda: len(beats) >= 3)
    answer.set()

    assert (await running)["observations"] == []
    assert await _no_more(beats)


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["cancelled", "failed"])
async def test_fetch_goes_quiet_when_it_is_cancelled_or_fails(monkeypatch: pytest.MonkeyPatch, ending: str) -> None:
    # A worker that shuts down cancels its activities; a heartbeat left behind would hide that it is gone.
    monkeypatch.setattr(intelligence, "FETCH_HEARTBEAT_SECONDS", 0.001)
    beats: list[int] = []
    fail = asyncio.Event()

    async def research() -> dict[str, Any]:
        await fail.wait()
        raise RuntimeError("refused")

    environment = _environment()
    environment.on_heartbeat = lambda *details: beats.append(1)
    running = asyncio.ensure_future(environment.run(_fetching(research).fetch, _request()))
    await _wait_for(lambda: len(beats) >= 3)
    if ending == "cancelled":
        environment.cancel()
    else:
        fail.set()

    with pytest.raises(asyncio.CancelledError if ending == "cancelled" else RuntimeError):
        await running
    assert await _no_more(beats)


STARTED = PendingActivityState.PENDING_ACTIVITY_STATE_STARTED
CANCEL_REQUESTED = PendingActivityState.PENDING_ACTIVITY_STATE_CANCEL_REQUESTED


@pytest.mark.asyncio
async def test_fetch_that_was_asked_to_stop_stores_nothing_it_read() -> None:
    # The request reaches the activity with its next heartbeat; the reading can end before that.
    async def research() -> dict[str, Any]:
        return {"findings": [FINDING]}

    activities = _fetching(research)
    environment = _environment(("another", STARTED), ("test", CANCEL_REQUESTED))
    with pytest.raises(ApplicationError) as stopped:
        await environment.run(activities.fetch, _request())

    assert stopped.value.non_retryable
    assert [name for name, *_ in activities._state.repository.mock_calls] == ["program_name"]  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_fetch_that_was_not_asked_to_stop_stores_what_it_read() -> None:
    async def research() -> dict[str, Any]:
        return {"findings": [FINDING]}

    environment = _environment(("another", CANCEL_REQUESTED), ("test", STARTED))
    payload = await environment.run(_fetching(research).fetch, _request())

    assert [item["evidence_id"] for item in payload["observations"]] == ["evidence-1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", [True, False], ids=["asked", "not-asked"])
async def test_proving_that_was_asked_to_stop_stores_nothing_it_found(asked: bool) -> None:
    async def research() -> dict[str, Any]:
        raise AssertionError("nothing is researched again")

    claim = "Acme opened a chip plant in Ghent in 2026."
    paper = article("The Verge", claim)
    observation = {
        "source_id": "s", "fetch_id": "f", "evidence_id": "e", "canonical_url": paper.address, "title": "Chips",
        "content": {}, "features": {},
    }
    activities = _fetching(research)
    state = activities._state
    state.claim_judge, state.article_reader = ScriptedClaimJudge("Ghent"), ScriptedReader(paper)
    state.repository.turned_down_texts.return_value = []
    state.repository.claim_status.return_value = ("unverified", 0.5)
    state.repository.record_proof.side_effect = lambda claim_id, provenance, compared_with: ("unverified", provenance)
    run = activities._run.return_value  # type: ignore[attr-defined]
    run.workspace_id, run.content_program_id = "w", "p"

    environment = _environment(("test", CANCEL_REQUESTED if asked else STARTED))
    proving = environment.run(activities.prove, {"niche": "Chips", "observations": [observation]})
    if asked:
        with pytest.raises(ApplicationError):
            await proving
    else:
        assert [stored["text"] for stored in (await proving)["claims"]] == [claim]
    assert state.repository.record_evidence.called is not asked
    assert state.repository.record_claim.called is not asked


class _Stages:
    """Runs the workflow's own code with stand-in activities, recording each stage it schedules."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, fetched: dict[str, Any]) -> None:
        self.fetched = {"niche": "Desk plants", "observations": [], **fetched}
        self.scheduled: list[str] = []
        self.options: dict[str, dict[str, Any]] = {}
        self.completed_with: dict[str, Any] = {}
        self.patches: list[str] = []
        # Patches a run being replayed was recorded without.
        self.recorded_without: set[str] = set()
        # What happens while a stage is in progress, by stage.
        self.during: dict[str, Callable[[IntelligenceLoopWorkflow], Awaitable[None]]] = {}
        self.workflow = IntelligenceLoopWorkflow()
        monkeypatch.setattr(intelligence.workflow, "execute_activity", self._execute)
        monkeypatch.setattr(intelligence.workflow, "patched", self._patched)

    def _patched(self, patch: str) -> bool:
        self.patches.append(patch)
        return patch not in self.recorded_without

    async def _execute(self, name: str, argument: Any = None, **options: Any) -> Any:
        stage = name.removeprefix("salience.intelligence.")
        self.scheduled.append(stage)
        self.options[stage] = options
        if stage in self.during:
            try:
                await self.during[stage](self.workflow)
            except asyncio.CancelledError:
                # What the workflow gets when an activity it waited for says it was cancelled.
                raise _activity_error(CancelledError("Cancelled")) from None
        if stage == "fetch":
            return dict(self.fetched)
        if stage == "complete":
            self.completed_with = argument
            return IntelligenceLoopResult(state="completed", job_id="j", trace_id="t")
        if stage == "cancel":
            return IntelligenceLoopResult(state="cancelled", job_id="j", trace_id="t")
        return argument

    def run(self, *, video: bool = False) -> IntelligenceLoopResult:
        return asyncio.run(self.workflow.run(_request(video)))


FETCH_TIME_BUDGET = "structured-rss-fetch-time-budget-v1"
RELEVANCE_REFUSAL = "research-relevance-refusal-v1"
RESEARCH_STOP = "research-stop-v1"
PROVEN_CLAIMS = "research-proven-claims-v1"
ALL_STAGES = ["fetch", "normalize", "rank", "strategy", "queue", "packages", "claims", "brief", "complete"]
# Those of a run whose sources were judged: its claims are proven, and not taken from the feed's excerpts.
JUDGED_STAGES = ["prove" if stage == "claims" else stage for stage in ALL_STAGES]


@pytest.mark.parametrize("video", [False, True], ids=["standard", "video"])
@pytest.mark.parametrize(
    ("relevance", "reason"),
    [
        (NONE_ABOUT, "research_none_about_topic"),
        (UNDECIDED, "research_relevance_not_checked"),
        (NO_JUDGE, "research_relevance_not_checked"),
        (CHECK_UNAVAILABLE, "research_relevance_not_checked"),
        (NO_TEXT, "research_relevance_not_checked"),
    ],
    ids=["none-about", "undecided", "no-judge", "check-unavailable", "no-text"],
)
def test_a_run_with_nothing_on_topic_is_refused_after_its_fetch(
    monkeypatch: pytest.MonkeyPatch, video: bool, relevance: dict[str, Any], reason: str
) -> None:
    stages = _Stages(monkeypatch, {"research_relevance": relevance})
    stages.run(video=video)

    assert stages.scheduled == ["fetch", "complete"]
    assert stages.completed_with["denial_reason"] == reason
    assert stages.completed_with["research_relevance"] == relevance
    # Older code refused such a video run too, so only a standard run needs a marker to replay as it was recorded.
    assert stages.patches == [RESEARCH_STOP, FETCH_TIME_BUDGET if video else RELEVANCE_REFUSAL]


def test_a_standard_run_recorded_without_the_refusal_goes_on_as_it_did(monkeypatch: pytest.MonkeyPatch) -> None:
    # Older code handled the workflow while newer code ran its fetch, as in an upgrade one worker at a time.
    stages = _Stages(monkeypatch, {"research_relevance": NONE_ABOUT})
    stages.recorded_without = {RELEVANCE_REFUSAL, PROVEN_CLAIMS}
    stages.run()

    assert stages.scheduled == ALL_STAGES
    assert "denial_reason" not in stages.completed_with


@pytest.mark.parametrize("video", [False, True], ids=["standard", "video"])
def test_an_unreadable_relevance_record_with_no_sources_counts_as_not_checked(
    monkeypatch: pytest.MonkeyPatch, video: bool
) -> None:
    stages = _Stages(monkeypatch, {"research_relevance": {"outcome": ["none_about_topic"]}})
    stages.run(video=video)

    assert stages.scheduled == ["fetch", "complete"]
    assert stages.completed_with["denial_reason"] == "research_relevance_not_checked"


@pytest.mark.parametrize("video", [False, True], ids=["standard", "video"])
def test_a_run_with_a_source_goes_on_whatever_was_left_out(monkeypatch: pytest.MonkeyPatch, video: bool) -> None:
    # The refusal is only for a run left with no source, whatever its record says.
    for relevance in (RELEVANCE, NONE_ABOUT):
        stages = _Stages(monkeypatch, {"observations": [{"evidence_id": "e"}], "research_relevance": relevance})
        stages.run(video=video)

        assert stages.scheduled == JUDGED_STAGES
        assert "denial_reason" not in stages.completed_with
        assert RELEVANCE_REFUSAL not in stages.patches
        assert stages.patches[-1] == PROVEN_CLAIMS


def test_proving_may_take_six_minutes_but_never_goes_quiet_for_ten_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    stages = _Stages(monkeypatch, {**A_SOURCE, "research_relevance": RELEVANCE})
    stages.run(video=True)

    assert stages.options["prove"]["start_to_close_timeout"] == timedelta(minutes=6)
    assert stages.options["prove"]["heartbeat_timeout"] == timedelta(seconds=10)


def test_a_judged_run_recorded_before_claims_were_proven_goes_on_as_it_did(monkeypatch: pytest.MonkeyPatch) -> None:
    stages = _Stages(monkeypatch, {**A_SOURCE, "research_relevance": RELEVANCE})
    stages.recorded_without = {PROVEN_CLAIMS}
    stages.run()

    assert stages.scheduled == ALL_STAGES


def test_a_run_whose_sources_nobody_judged_asks_for_no_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    stages = _Stages(monkeypatch, A_SOURCE)
    stages.run()

    assert (stages.scheduled, stages.patches) == (ALL_STAGES, [RESEARCH_STOP])


def test_a_run_asked_to_stop_gives_up_proving(monkeypatch: pytest.MonkeyPatch) -> None:
    async def stop(workflow: IntelligenceLoopWorkflow) -> None:
        asyncio.get_running_loop().call_soon(workflow.request_cancellation)
        async with asyncio.timeout(5):
            await asyncio.Event().wait()

    stages = _Stages(monkeypatch, {**A_SOURCE, "research_relevance": RELEVANCE})
    stages.during = {"prove": stop}

    assert stages.run().state == "cancelled"
    assert stages.scheduled == [*JUDGED_STAGES[: JUDGED_STAGES.index("prove") + 1], "cancel"]
    assert stages.options["prove"]["cancellation_type"] == ActivityCancellationType.WAIT_CANCELLATION_COMPLETED


def test_a_run_without_a_relevance_record_takes_the_old_path(monkeypatch: pytest.MonkeyPatch) -> None:
    video = _Stages(monkeypatch, {})
    video.run(video=True)
    assert video.scheduled == ["fetch", "complete"]
    assert video.completed_with["denial_reason"] == "video_research_no_findings"

    standard = _Stages(monkeypatch, {})
    standard.run()
    assert standard.scheduled == ALL_STAGES
    assert "denial_reason" not in standard.completed_with
    assert RELEVANCE_REFUSAL not in video.patches + standard.patches


@pytest.mark.parametrize("video", [False, True], ids=["standard", "video"])
def test_fetch_may_take_four_and_a_half_minutes_but_never_goes_quiet_for_ten_seconds(
    monkeypatch: pytest.MonkeyPatch, video: bool
) -> None:
    stages = _Stages(monkeypatch, {"observations": [{"evidence_id": "e"}]})
    stages.run(video=video)

    fetch = stages.options["fetch"]
    assert fetch["start_to_close_timeout"] == timedelta(seconds=270)
    assert fetch["heartbeat_timeout"] == timedelta(seconds=10)
    assert intelligence.FETCH_HEARTBEAT_SECONDS == 3
    # The other stages do not send heartbeats, so none is expected of them.
    for stage in ("normalize", "rank", "strategy", "queue", "packages", "claims", "brief"):
        assert stages.options[stage]["start_to_close_timeout"] == timedelta(seconds=10)
        assert stages.options[stage].get("heartbeat_timeout") is None


A_SOURCE = {"observations": [{"evidence_id": "e"}]}
STOPPABLE_STAGES = ALL_STAGES[:-1]


@pytest.mark.parametrize("stage", STOPPABLE_STAGES)
def test_a_run_asked_to_stop_gives_up_the_stage_in_progress(monkeypatch: pytest.MonkeyPatch, stage: str) -> None:
    async def stop(workflow: IntelligenceLoopWorkflow) -> None:
        asyncio.get_running_loop().call_soon(workflow.request_cancellation)
        async with asyncio.timeout(5):
            await asyncio.Event().wait()

    stages = _Stages(monkeypatch, A_SOURCE)
    stages.during = {stage: stop}

    assert stages.run().state == "cancelled"
    assert stages.scheduled == [*STOPPABLE_STAGES[: STOPPABLE_STAGES.index(stage) + 1], "cancel"]
    # The run waits until the stage has really ended, so it is not called cancelled while the judge still reads.
    assert stages.options[stage]["cancellation_type"] == ActivityCancellationType.WAIT_CANCELLATION_COMPLETED


@pytest.mark.parametrize("stage", STOPPABLE_STAGES)
def test_a_stage_that_ended_just_before_the_stop_is_the_last(monkeypatch: pytest.MonkeyPatch, stage: str) -> None:
    async def stop(workflow: IntelligenceLoopWorkflow) -> None:
        workflow.request_cancellation()

    stages = _Stages(monkeypatch, A_SOURCE)
    stages.during = {stage: stop}

    assert stages.run().state == "cancelled"
    assert stages.scheduled == [*STOPPABLE_STAGES[: STOPPABLE_STAGES.index(stage) + 1], "cancel"]


def test_a_stage_that_fails_after_the_stop_leaves_the_run_cancelled(monkeypatch: pytest.MonkeyPatch) -> None:
    # Its worker died, or the fetch saw the request before its cancellation arrived.
    async def stop_and_fail(workflow: IntelligenceLoopWorkflow) -> None:
        workflow.request_cancellation()
        raise _activity_error(ApplicationError("source request failed with HTTP 403"))

    stages = _Stages(monkeypatch, A_SOURCE)
    stages.during = {"fetch": stop_and_fail}

    assert stages.run().state == "cancelled"
    assert stages.scheduled == ["fetch", "cancel"]


def test_a_second_request_to_stop_changes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    # A stage held after 15 minutes is asked to stop, and asked again when its cycle is ended.
    cancelled = []

    async def stop_twice(workflow: IntelligenceLoopWorkflow) -> None:
        loop = asyncio.get_running_loop()
        for delay in (0, 0.01):
            loop.call_later(delay, workflow.request_cancellation)
        while len(cancelled) < 2:
            try:
                async with asyncio.timeout(0.1):
                    await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(True)
            except builtins.TimeoutError:
                break
        raise asyncio.CancelledError

    stages = _Stages(monkeypatch, A_SOURCE)
    stages.during = {"fetch": stop_twice}

    assert stages.run().state == "cancelled"
    assert (stages.scheduled, cancelled) == (["fetch", "cancel"], [True])


def test_a_run_asked_to_stop_before_its_first_stage_starts_none(monkeypatch: pytest.MonkeyPatch) -> None:
    stages = _Stages(monkeypatch, A_SOURCE)
    stages.workflow.request_cancellation()

    assert stages.run().state == "cancelled"
    assert stages.scheduled == ["cancel"]


def test_a_run_recorded_before_the_stop_reached_its_stage_lets_the_stage_finish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    finished = []

    async def stop(workflow: IntelligenceLoopWorkflow) -> None:
        asyncio.get_running_loop().call_soon(workflow.request_cancellation)
        await asyncio.sleep(0.01)
        finished.append(True)

    stages = _Stages(monkeypatch, A_SOURCE)
    stages.recorded_without = {RESEARCH_STOP}
    stages.during = {"fetch": stop}

    assert stages.run().state == "cancelled"
    assert (stages.scheduled, finished) == (["fetch", "cancel"], [True])
    assert stages.options["fetch"]["cancellation_type"] == ActivityCancellationType.TRY_CANCEL


def _payloads(*values: Any) -> dict[str, Any]:
    encoding = base64.b64encode(b"json/plain").decode()
    return {
        "payloads": [
            {"metadata": {"encoding": encoding}, "data": base64.b64encode(json.dumps(value).encode()).decode()}
            for value in values
        ]
    }


PATCHED = "patched"
SIGNALLED = "signalled"
CANCELLED = object()


def _recorded_history(
    request: IntelligenceLoopRequest, steps: list[tuple[str, Any]], *, fetch_seconds: int = 10
) -> WorkflowHistory:
    """A finished research run's history as Temporal keeps it: each stage it scheduled, with that stage's result.

    A `(PATCHED, name)` step is the marker the workflow left there for that patch. After `(SIGNALLED, None)` the
    run is asked to stop while the next stage is in progress; a stage whose result is `CANCELLED` was given up.
    """
    events: list[dict[str, Any]] = []

    def add(kind: str, attributes: dict[str, Any]) -> str:
        words = "".join(word.title() for word in kind.split("_"))
        events.append(
            {
                "eventId": str(len(events) + 1),
                "eventTime": "2026-12-01T00:00:00Z",
                "eventType": f"EVENT_TYPE_{kind}",
                f"{words[0].lower()}{words[1:]}EventAttributes": attributes,
            }
        )
        return str(len(events))

    def workflow_turn() -> str:
        scheduled = add("WORKFLOW_TASK_SCHEDULED", {"taskQueue": {"name": "q"}, "startToCloseTimeout": "10s"})
        started = add("WORKFLOW_TASK_STARTED", {"scheduledEventId": scheduled})
        # The flags the SDK records: activities are compared by id and type, and a patch also sets an attribute.
        return add(
            "WORKFLOW_TASK_COMPLETED",
            {"scheduledEventId": scheduled, "startedEventId": started, "sdkMetadata": {"coreUsedFlags": [1, 2, 3]}},
        )

    add(
        "WORKFLOW_EXECUTION_STARTED",
        {
            "workflowType": {"name": intelligence.INTELLIGENCE_WORKFLOW_TYPE},
            "taskQueue": {"name": "q"},
            "input": _payloads(request.__dict__),
            "originalExecutionRunId": "00000000-0000-4000-8000-000000000001",
            "firstExecutionRunId": "00000000-0000-4000-8000-000000000001",
            "attempt": 1,
            "workflowId": "recorded",
        },
    )
    turn = workflow_turn()
    scheduled_stages = 0
    signalled = False
    for stage, result in steps:
        if stage == SIGNALLED:
            signalled = True
            continue
        if stage == PATCHED:
            marker = {"patch-data": _payloads({"id": result, "deprecated": False})}
            add(
                "MARKER_RECORDED",
                {"markerName": "core_patch", "details": marker, "workflowTaskCompletedEventId": turn},
            )
            add("UPSERT_WORKFLOW_SEARCH_ATTRIBUTES", {"workflowTaskCompletedEventId": turn, "searchAttributes": {}})
            continue
        scheduled_stages += 1
        scheduled = add(
            "ACTIVITY_TASK_SCHEDULED",
            {
                "activityId": str(scheduled_stages),
                "activityType": {"name": f"salience.intelligence.{stage}"},
                "taskQueue": {"name": "q"},
                "startToCloseTimeout": f"{fetch_seconds if stage == 'fetch' else 10}s",
                "workflowTaskCompletedEventId": turn,
            },
        )
        asked = ""
        if signalled:
            signalled = False
            add("WORKFLOW_EXECUTION_SIGNALED", {"signalName": "request_cancellation", "input": {}})
            turn = workflow_turn()
            if result is CANCELLED:
                asked = add(
                    "ACTIVITY_TASK_CANCEL_REQUESTED",
                    {"scheduledEventId": scheduled, "workflowTaskCompletedEventId": turn},
                )
        started = add("ACTIVITY_TASK_STARTED", {"scheduledEventId": scheduled, "attempt": 1})
        ended = {"scheduledEventId": scheduled, "startedEventId": started}
        if result is CANCELLED:
            add("ACTIVITY_TASK_CANCELED", {**ended, "latestCancelRequestedEventId": asked})
        else:
            add("ACTIVITY_TASK_COMPLETED", {**ended, "result": _payloads(result)})
        turn = workflow_turn()
    add("WORKFLOW_EXECUTION_COMPLETED", {"result": _payloads(steps[-1][1]), "workflowTaskCompletedEventId": turn})
    return WorkflowHistory.from_json("recorded", {"events": events})


# What a run recorded before sources were checked holds: no payload has `research_relevance`.
OLD_RESULT = {"state": "completed", "job_id": "j", "trace_id": "t"}


@pytest.mark.asyncio
@pytest.mark.parametrize("patches", [[], [(PATCHED, FETCH_TIME_BUDGET)]], ids=["before-time-budget", "with-time-budget"])
async def test_a_refused_video_run_from_before_this_record_still_replays(patches: list[tuple[str, Any]]) -> None:
    history = _recorded_history(
        _request(video=True), [*patches, ("fetch", {"observations": []}), ("complete", OLD_RESULT)]
    )

    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(history)


@pytest.mark.asyncio
@pytest.mark.parametrize("observations", [[], [{"evidence_id": "e"}]], ids=["no-source", "a-source"])
async def test_a_standard_run_from_before_this_record_still_replays(observations: list[dict[str, Any]]) -> None:
    # Such a run went through every stage whatever its fetch found.
    stages = [(stage, {"observations": observations}) for stage in ALL_STAGES[:-1]]
    history = _recorded_history(_request(), [*stages, ("complete", OLD_RESULT)])

    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(history)


@pytest.mark.asyncio
async def test_a_run_whose_fetch_had_two_minutes_still_replays() -> None:
    stages = [(stage, A_SOURCE) for stage in ALL_STAGES[:-1]]
    history = _recorded_history(
        _request(), [(PATCHED, intelligence.RESEARCH_STOP_PATCH), *stages, ("complete", OLD_RESULT)], fetch_seconds=120
    )
    recorded = [e.activity_task_scheduled_event_attributes for e in history.events if e.event_type == 10]
    assert recorded[0].start_to_close_timeout.seconds == 120 != intelligence.FETCH_TIMEOUT_SECONDS

    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(history)


FETCHED_NONE_ABOUT = {"observations": [], "research_relevance": NONE_ABOUT}


@pytest.mark.asyncio
async def test_a_standard_run_that_went_on_with_nothing_on_topic_still_replays() -> None:
    # Recorded without the refusal's marker: newer code ran the fetch, older code went on after it.
    stages = [(stage, FETCHED_NONE_ABOUT) for stage in ALL_STAGES[:-1]]
    history = _recorded_history(_request(), [*stages, ("complete", OLD_RESULT)])

    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(history)


@pytest.mark.asyncio
@pytest.mark.parametrize("video", [False, True], ids=["standard", "video"])
async def test_a_run_refused_with_nothing_on_topic_replays(video: bool) -> None:
    fetched = ("fetch", FETCHED_NONE_ABOUT)
    steps = [(PATCHED, FETCH_TIME_BUDGET), fetched] if video else [fetched, (PATCHED, RELEVANCE_REFUSAL)]
    history = _recorded_history(_request(video=video), [*steps, ("complete", OLD_RESULT)])

    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(history)


FETCHED_JUDGED = {**A_SOURCE, "research_relevance": RELEVANCE}


@pytest.mark.asyncio
@pytest.mark.parametrize("video", [False, True], ids=["standard", "video"])
async def test_a_judged_run_from_before_claims_were_proven_still_replays(video: bool) -> None:
    before = [(PATCHED, RESEARCH_STOP), *([(PATCHED, FETCH_TIME_BUDGET)] if video else [])]
    stages = [(stage, FETCHED_JUDGED) for stage in ALL_STAGES[:-1]]
    history = _recorded_history(_request(video=video), [*before, *stages, ("complete", OLD_RESULT)])

    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(history)


@pytest.mark.asyncio
async def test_a_run_that_proved_its_claims_replays() -> None:
    steps: list[tuple[str, Any]] = [(PATCHED, RESEARCH_STOP)]
    for stage in JUDGED_STAGES[:-1]:
        steps += [(PATCHED, PROVEN_CLAIMS)] if stage == "prove" else []
        steps.append((stage, FETCHED_JUDGED))
    history = _recorded_history(_request(), [*steps, ("complete", OLD_RESULT)])

    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(history)


STOPPED_RESULT = {"state": "cancelled", "job_id": "j", "trace_id": "t"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "steps",
    [
        # Before stops reached the stage in progress, it finished first.
        [(SIGNALLED, None), ("fetch", A_SOURCE)],
        [(PATCHED, RESEARCH_STOP), (SIGNALLED, None), ("fetch", CANCELLED)],
        [(PATCHED, RESEARCH_STOP), ("fetch", A_SOURCE), (SIGNALLED, None), ("normalize", CANCELLED)],
    ],
    ids=["before-stops-reached-it", "in-its-fetch", "later"],
)
async def test_a_run_that_was_asked_to_stop_replays(steps: list[tuple[str, Any]]) -> None:
    history = _recorded_history(_request(), [*steps, ("cancel", STOPPED_RESULT)])

    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(history)


def test_a_failed_feed_is_recorded_with_its_code() -> None:
    from salience.workflows.intelligence import _failure_code

    unreachable = _activity_error(
        ApplicationError("research failed", type="RuntimeError"),
        ApplicationError("source request failed with HTTP 503", type="FeedsUnreachable"),
    )
    assert _failure_code(unreachable) == "feeds_unreachable"
    assert _failure_code(_activity_error(ApplicationError("no", type="SourceFetchError"))) is None

    stored: list[tuple[str, dict]] = []

    class Store:
        async def complete_with_output(self, run, *, status, output):
            stored.append((status, output))

    class State:
        store = Store()

    activities = IntelligenceActivities(State())  # type: ignore[arg-type]

    async def run() -> object:
        return SimpleNamespace(job_id="j", trace_context=SimpleNamespace(trace_id="t"))

    activities._run = run  # type: ignore[assignment, method-assign]
    asyncio.run(activities.fail("source request failed with HTTP 503", "feeds_unreachable"))
    assert stored == [
        ("failed", {"denial_reason": "source request failed with HTTP 503", "failure_code": "feeds_unreachable"})
    ]
