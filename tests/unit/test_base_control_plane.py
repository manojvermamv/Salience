"""The brief run keeps the goal's video intent; a checked brief is re-issued from a research run."""

from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from salience.api.dependencies import (
    ControlContentBrief,
    ControlIntelligenceRun,
    InMemoryControlPlane,
    TemporalControlPlane,
    research_claim_ids,
    research_plan_status,
    research_relevance,
)
from salience.base.store import InMemoryEvidence
from salience.intelligence.checked_brief import CLAIM_NOT_FOUND, CheckedBriefUnavailable
from support.base_fakes import FakePipeline

INTENT: dict[str, object] = {"contract_version": "VideoIntent@v1", "objective": "o"}


@pytest.mark.asyncio
async def test_in_memory_brief_run_carries_video_intent() -> None:
    plane = InMemoryControlPlane()
    workspace = await plane.create_workspace(slug="w", display_name="W")
    program = await plane.create_content_program(
        workspace_id=workspace.workspace_id, slug="p", name="P", niche="tea"
    )
    run = await plane.start_content_brief(
        opportunity_id="opp-1",
        content_program_id=program.content_program_id,
        idempotency_key="k1",
        dry_run=True,
        video_intent=INTENT,
    )
    assert run.output["video_intent"] == INTENT
    plain = await plane.start_content_brief(
        opportunity_id="opp-1", content_program_id=program.content_program_id, idempotency_key="k2", dry_run=True
    )
    assert "video_intent" not in plain.output


@pytest.mark.asyncio
@pytest.mark.parametrize("intent", [INTENT, None])
async def test_temporal_brief_run_forwards_video_intent(intent: dict[str, object] | None) -> None:
    plane = TemporalControlPlane(database_url="postgresql://unused", temporal_target="unused", task_queue="q")
    plane._intelligence = AsyncMock()  # type: ignore[assignment]
    plane._intelligence.opportunity_details = AsyncMock(return_value={"workspace_id": "w1", "niche": "tea"})
    seen: dict[str, Any] = {}

    async def start_intelligence(**kwargs: Any) -> ControlIntelligenceRun:
        seen.update(kwargs)
        return ControlIntelligenceRun(job_id="j1", state="running", dry_run=True, trace_id="t")

    plane.start_intelligence = start_intelligence  # type: ignore[method-assign]
    await plane.start_content_brief(
        opportunity_id="opp-1", content_program_id="p1", idempotency_key="k", dry_run=True, video_intent=intent
    )
    assert seen == {
        "workspace_id": "w1",
        "content_program_id": "p1",
        "niche": "tea",
        "dry_run": True,
        "idempotency_key": "k",
        "selected_opportunity_id": "opp-1",
        "video_intent": intent,
    }


PRE_UPDATE = "This cycle's research ran before an update; end the cycle and start a new one."


def _research_run(output: dict[str, object]) -> ControlIntelligenceRun:
    return ControlIntelligenceRun(job_id="job-1", state="succeeded", dry_run=True, trace_id="t", output=output)


@pytest.mark.asyncio
async def test_in_memory_checked_brief_is_the_research_brief() -> None:
    plane = InMemoryControlPlane()
    research = ControlContentBrief(
        brief_id="brief-1", content_program_id="p1", opportunity_id="opp-1", package_id="pkg-1",
        content={"topic": "tea"}, claim_ids=["c1", "c2"],
    )
    plane._briefs[research.brief_id] = research
    plane._intelligence_runs["job-1"] = _research_run({"content_brief_id": "brief-1", "claim_ids": ["c1", "c2"]})

    checked = await plane.issue_checked_brief(research_job_id="job-1")

    # No claim statuses here, so the claims are unchanged and, as on the real plane, the research brief is returned.
    assert checked == research
    assert plane._briefs == {research.brief_id: research}
    # Issuing again (a re-run after a lost save) gives the same brief.
    assert await plane.issue_checked_brief(research_job_id="job-1") == research


@pytest.mark.asyncio
async def test_in_memory_research_run_always_records_claim_ids() -> None:
    plane = InMemoryControlPlane()
    workspace = await plane.create_workspace(slug="w", display_name="W")
    program = await plane.create_content_program(
        workspace_id=workspace.workspace_id, slug="p", name="P", niche="tea"
    )
    run = await plane.start_intelligence(
        workspace_id=workspace.workspace_id, content_program_id=program.content_program_id,
        niche="tea", dry_run=True, idempotency_key="k",
    )
    assert run.output["claim_ids"] == []
    with pytest.raises(CheckedBriefUnavailable, match="^The research run wrote no brief.$"):
        await plane.issue_checked_brief(research_job_id=run.job_id)


@pytest.mark.asyncio
async def test_in_memory_video_research_run_is_refused_for_finding_nothing() -> None:
    # Its claim list is empty, so, like the workflow, it is refused saying no source was found.
    plane = InMemoryControlPlane()
    workspace = await plane.create_workspace(slug="w", display_name="W")
    program = await plane.create_content_program(
        workspace_id=workspace.workspace_id, slug="p", name="P", niche="tea"
    )
    request: dict[str, Any] = {
        "workspace_id": workspace.workspace_id, "content_program_id": program.content_program_id,
        "niche": "tea", "dry_run": True,
    }
    video = await plane.start_intelligence(**request, idempotency_key="k1", video_intent=INTENT)
    assert (video.state, video.output["denial_reason"]) == ("denied", "video_research_no_findings")
    assert (video.output["claim_ids"], video.output["research_plan_status"]) == ([], "no_findings")
    plain = await plane.start_intelligence(**request, idempotency_key="k2")
    assert plain.state == "succeeded"
    assert "research_plan_status" not in plain.output and "denial_reason" not in plain.output


@pytest.mark.asyncio
async def test_fake_video_research_status_matches_its_claims() -> None:
    # Like the real plane: a video run that proposes claims found sources; one that proposes none found no source
    # and is refused for it.
    evidence = InMemoryEvidence()
    plane = FakePipeline(evidence)
    plane.register("w", "p", "tea")
    request: dict[str, Any] = {"workspace_id": "w", "content_program_id": "p", "niche": "tea", "dry_run": True}
    plane.propose_next(evidence.add("w", "p", "a claim"))
    found = await plane.start_intelligence(**request, idempotency_key="k1", video_intent=INTENT)
    assert (found.state, found.output["research_plan_status"]) == ("succeeded", "findings_unreviewed")
    assert "denial_reason" not in found.output
    plane.propose_next()
    empty = await plane.start_intelligence(**request, idempotency_key="k2", video_intent=INTENT)
    assert (empty.state, empty.output["research_plan_status"]) == ("denied", "no_findings")
    assert empty.output["denial_reason"] == "video_research_no_findings"
    plane.propose_next(evidence.add("w", "p", "another claim"))
    plain = await plane.start_intelligence(**request, idempotency_key="k3")
    assert "research_plan_status" not in plain.output


def _temporal_plane(run: ControlIntelligenceRun | None) -> TemporalControlPlane:
    plane = TemporalControlPlane(database_url="postgresql://unused", temporal_target="unused", task_queue="q")
    plane.get_intelligence = AsyncMock(return_value=run)  # type: ignore[method-assign]
    return plane


def _in_memory_plane(run: ControlIntelligenceRun | None) -> InMemoryControlPlane:
    plane = InMemoryControlPlane()
    if run is not None:
        plane._intelligence_runs[run.job_id] = run
    return plane


def _fake_plane(run: ControlIntelligenceRun | None) -> FakePipeline:
    plane = FakePipeline(InMemoryEvidence())
    if run is not None:
        plane._intelligence_runs[run.job_id] = run
    return plane


PLANES = pytest.mark.parametrize(
    "plane_for", [_in_memory_plane, _fake_plane, _temporal_plane], ids=["memory", "fake", "temporal"]
)


@PLANES
@pytest.mark.asyncio
async def test_unknown_research_run_is_a_key_error(plane_for: Any) -> None:
    with pytest.raises(KeyError, match="job-1"):
        await plane_for(None).issue_checked_brief(research_job_id="job-1")


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ({}, None),
        ({"claim_ids": None}, None),
        ({"claim_ids": "c1"}, None),
        ({"claim_ids": [1]}, None),
        ({"claim_ids": ["c1", None]}, None),
        ({"claim_ids": []}, []),
        ({"claim_ids": ["c1", "c2"]}, ["c1", "c2"]),
    ],
)
def test_research_claim_ids_reads_only_a_list_of_strings(
    output: dict[str, object], expected: list[str] | None
) -> None:
    assert research_claim_ids(output) == expected


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ({"research_plan_status": "topic_only"}, "topic_only"),
        ({"research_plan_status": "no_findings"}, "no_findings"),
        ({"research_plan_status": "findings_unreviewed"}, "findings_unreviewed"),
        ({}, None),
        ({"research_plan_status": "other"}, None),
        ({"research_plan_status": 3}, None),
        ({"research_plan_status": None}, None),
    ],
    ids=["topic-only", "no-findings", "findings-unreviewed", "absent", "other", "number", "none"],
)
def test_research_plan_status_reads_only_a_known_status(output: dict[str, object], expected: str | None) -> None:
    assert research_plan_status(output) == expected


LEFT_OUT = {
    "title": "The new hiring edge",
    "source_uri": "https://news.example/hiring",
    "verdict": "not_about",
    "subject": "job skills",
}
RELEVANCE: dict[str, object] = {
    "outcome": "kept",
    "judge_id": "test-judge",
    "topic_meaning": "Running AI models on devices near where data is made.",
    "found": 15,
    "about": 5,
    "not_about": 5,
    "unchecked": 2,
    "not_considered": 3,
    "left_out": [LEFT_OUT, {**LEFT_OUT, "verdict": "unchecked", "subject": ""}],
}


def test_research_relevance_reads_the_whole_record() -> None:
    relevance = research_relevance({"research_relevance": RELEVANCE})
    assert relevance is not None
    assert (relevance.outcome, relevance.judge_id) == ("kept", "test-judge")
    assert relevance.topic_meaning == "Running AI models on devices near where data is made."
    assert (relevance.found, relevance.about, relevance.not_about, relevance.unchecked) == (15, 5, 5, 2)
    assert relevance.not_considered == 3
    first, second = relevance.left_out
    assert (first.title, first.source_uri) == ("The new hiring edge", "https://news.example/hiring")
    assert (first.verdict, first.subject) == ("not_about", "job skills")
    assert (second.verdict, second.subject) == ("unchecked", "")
    with pytest.raises((AttributeError, ValueError)):
        relevance.found = 1  # type: ignore[misc]


@pytest.mark.parametrize(
    "change",
    [
        {"outcome": "none_about_topic", "about": 0, "not_about": 10},
        {"outcome": "undecided", "about": 0, "not_about": 0, "unchecked": 12},
        {
            "outcome": "check_unavailable", "judge_id": "", "topic_meaning": "", "about": 0, "not_about": 0,
            "unchecked": 12,
        },
        {
            "outcome": "no_judge", "judge_id": "", "topic_meaning": "", "about": 0, "not_about": 0,
            "unchecked": 12,
        },
        {
            "outcome": "no_text", "judge_id": "", "topic_meaning": "", "about": 0, "not_about": 0, "unchecked": 15,
            "not_considered": 0,
        },
        {"a_later_field": 1},
    ],
    ids=["none-about", "undecided", "check-unavailable", "no-judge", "no-text", "later-field"],
)
def test_research_relevance_reads_every_outcome(change: dict[str, object]) -> None:
    relevance = research_relevance({"research_relevance": {**RELEVANCE, **change}})
    assert relevance is not None
    assert relevance.outcome == change.get("outcome", "kept")


@pytest.mark.parametrize(
    "recorded",
    [
        None,
        "kept",
        [RELEVANCE],
        {},
        *({key: value for key, value in RELEVANCE.items() if key != missing} for missing in RELEVANCE),
        {**RELEVANCE, "outcome": "other"},
        {**RELEVANCE, "outcome": ["kept"]},
        {**RELEVANCE, "judge_id": 3},
        {**RELEVANCE, "topic_meaning": None},
        {**RELEVANCE, "found": "12"},
        {**RELEVANCE, "found": 12.0},
        {**RELEVANCE, "not_considered": True},
        {**RELEVANCE, "not_considered": -1},
        # Counts that contradict one another or the outcome would make an untrue sentence.
        {**RELEVANCE, "found": 12},
        {**RELEVANCE, "found": 16},
        {**RELEVANCE, "about": 0, "not_about": 10},
        {**RELEVANCE, "outcome": "none_about_topic"},
        {**RELEVANCE, "outcome": "none_about_topic", "about": 0, "not_about": 0, "unchecked": 12},
        *(
            {**RELEVANCE, "outcome": outcome, **counts}
            for outcome in ("undecided", "no_judge", "check_unavailable", "no_text")
            for counts in (
                {},
                {"about": 0, "not_about": 10},
                {"about": 0, "not_about": 0, "unchecked": 11},
                {"about": 0, "not_about": 0, "unchecked": 0, "not_considered": 15},
                {"found": 0, "about": 0, "not_about": 0, "unchecked": 0, "not_considered": 0},
            )
        ),
        # The first version of this record.
        {**RELEVANCE, "outcome": "not_checked", "about": 0, "not_about": 0, "unchecked": 12},
        {**RELEVANCE, "left_out": None},
        {**RELEVANCE, "left_out": "The new hiring edge"},
        {**RELEVANCE, "left_out": ["The new hiring edge"]},
        *({**RELEVANCE, "left_out": [{k: v for k, v in LEFT_OUT.items() if k != missing}]} for missing in LEFT_OUT),
        {**RELEVANCE, "left_out": [{**LEFT_OUT, "verdict": "about"}]},
        {**RELEVANCE, "left_out": [{**LEFT_OUT, "subject": 3}]},
    ],
)
def test_research_relevance_reads_nothing_from_a_malformed_record(recorded: object) -> None:
    assert research_relevance({"research_relevance": recorded}) is None


def test_research_relevance_of_a_run_recorded_without_it_is_none() -> None:
    assert research_relevance({"claim_ids": [], "research_plan_status": "no_findings"}) is None


# Each output the evidence gate reads as a pre-update run is one the brief step refuses the same way.
PRE_UPDATE_OUTPUTS = pytest.mark.parametrize(
    "claim_ids", [{}, {"claim_ids": None}, {"claim_ids": "c1"}, {"claim_ids": [1]}], ids=["missing", "none", "text", "ints"]
)


@PLANES
@PRE_UPDATE_OUTPUTS
@pytest.mark.asyncio
async def test_pre_update_research_run_is_refused(plane_for: Any, claim_ids: dict[str, object]) -> None:
    plane = plane_for(_research_run({"content_brief_id": "brief-1", **claim_ids}))
    with pytest.raises(ValueError) as error:
        await plane.issue_checked_brief(research_job_id="job-1")
    assert str(error.value) == PRE_UPDATE


@PLANES
@pytest.mark.asyncio
@pytest.mark.parametrize("output", [{"claim_ids": []}, {"claim_ids": [], "content_brief_id": None}])
async def test_research_run_without_a_brief_is_refused(plane_for: Any, output: dict[str, object]) -> None:
    with pytest.raises(CheckedBriefUnavailable) as error:
        await plane_for(_research_run(output)).issue_checked_brief(research_job_id="job-1")
    assert str(error.value) == "The research run wrote no brief."


def _temporal_plane_with_job_program(lookup: AsyncMock) -> TemporalControlPlane:
    """A plane whose research run and brief are found; `lookup` answers which program the run's job was for."""
    plane = _temporal_plane(_research_run({"content_brief_id": "brief-1", "claim_ids": []}))
    brief = ControlContentBrief(
        brief_id="brief-1", content_program_id="p1", opportunity_id="opp-1", package_id="pkg-1",
        content={}, claim_ids=[],
    )
    plane.get_content_brief = AsyncMock(return_value=brief)  # type: ignore[method-assign]
    plane._store = AsyncMock()  # type: ignore[assignment]
    plane._store.content_program_id_for_job = lookup
    return plane


@pytest.mark.asyncio
async def test_temporal_research_job_without_a_program_is_refused_plainly() -> None:
    plane = _temporal_plane_with_job_program(AsyncMock(return_value=None))
    with pytest.raises(CheckedBriefUnavailable) as error:
        await plane.issue_checked_brief(research_job_id="job-1")
    assert str(error.value) == "the research run has no program"


@pytest.mark.asyncio
async def test_temporal_research_job_gone_before_its_program_is_read_is_a_key_error() -> None:
    plane = _temporal_plane_with_job_program(AsyncMock(side_effect=KeyError("job-1")))
    with pytest.raises(KeyError, match="job-1"):
        await plane.issue_checked_brief(research_job_id="job-1")


async def _fake_research(plane: FakePipeline) -> ControlIntelligenceRun:
    plane.register("w1", "p1")
    return await plane.start_intelligence(
        workspace_id="w1", content_program_id="p1", niche="tea", dry_run=True, idempotency_key="k"
    )


@pytest.mark.asyncio
async def test_fake_checked_brief_uses_the_research_claims_as_checked_now() -> None:
    evidence = InMemoryEvidence()
    plane = FakePipeline(evidence)
    keep = evidence.add("w1", "p1", "kept")
    drop = evidence.add("w1", "p1", "rejected")
    pending = evidence.add("w1", "p1", "unchecked")
    evidence.add("w1", "other", "another program's")
    run = await _fake_research(plane)
    assert run.output["claim_ids"] == [keep, drop, pending]

    later = evidence.add("w1", "p1", "proposed after research")
    await evidence.verify_claims("w1", "p1", [keep, drop, later], "owner")
    await evidence.reject_claims("w1", "p1", [drop])
    checked = await plane.issue_checked_brief(research_job_id=run.job_id)

    assert checked.claim_ids == [keep]
    assert checked.brief_id != run.output["content_brief_id"]
    assert await plane.get_content_brief(checked.brief_id) == checked
    assert await plane.issue_checked_brief(research_job_id=run.job_id) == checked
    assert plane.calls[-1] == ("issue_checked_brief", run.job_id)
    # One brief row for the run: the re-run with the same claims recorded none.
    assert plane.checked_brief_rows == {run.job_id: 1}


@pytest.mark.asyncio
async def test_fake_checked_brief_with_unchanged_verified_claims_is_the_research_brief() -> None:
    evidence = InMemoryEvidence()
    plane = FakePipeline(evidence)
    keep = evidence.add("w1", "p1", "checked before research")
    evidence.add("w1", "p1", "unchecked")
    await evidence.verify_claims("w1", "p1", [keep], "owner")
    run = await _fake_research(plane)
    research = await plane.get_content_brief(str(run.output["content_brief_id"]))
    assert research is not None and research.claim_ids == [keep]

    checked = await plane.issue_checked_brief(research_job_id=run.job_id)

    assert checked == research
    assert set(plane._briefs) == {research.brief_id}
    assert plane.checked_brief_rows == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("foreign", ["other-program", "unknown"])
async def test_fake_checked_brief_refuses_a_claim_outside_the_program(foreign: str) -> None:
    evidence = InMemoryEvidence()
    plane = FakePipeline(evidence)
    mine = evidence.add("w1", "p1", "this program's")
    theirs = evidence.add("w1", "other", "another program's") if foreign == "other-program" else str(uuid4())
    await evidence.verify_claims("w1", "p1", [mine], "owner")
    await evidence.verify_claims("w1", "other", [theirs], "owner")
    plane.propose_next(mine, theirs)
    run = await _fake_research(plane)
    before = dict(plane._briefs)

    with pytest.raises(CheckedBriefUnavailable) as error:
        await plane.issue_checked_brief(research_job_id=run.job_id)

    assert str(error.value) == CLAIM_NOT_FOUND
    assert plane._briefs == before


@pytest.mark.asyncio
async def test_claim_verified_then_contradicted_reads_as_in_postgres() -> None:
    evidence = InMemoryEvidence()
    plane = FakePipeline(evidence)
    contradicted = evidence.add("w1", "p1", "verified, then its sources contradicted it")
    kept = evidence.add("w1", "p1", "verified")
    await evidence.verify_claims("w1", "p1", [contradicted, kept], "owner")

    assert await evidence.contradict_claims("w1", "p1", [contradicted]) == 1

    (record,) = await evidence.claims_for("w1", "p1", [contradicted])
    assert (record["verification_status"], record["reviewed_by"]) == ("contradicted", None)
    assert await evidence.unverify_claims("w1", "p1", [contradicted]) == 0
    assert await evidence.verify_claims("w1", "p1", [contradicted], "owner") == 0
    # The research brief requires only the claim still verified, so the checked brief is the research brief.
    run = await _fake_research(plane)
    research = await plane.get_content_brief(str(run.output["content_brief_id"]))
    assert research is not None and research.claim_ids == [kept]
    assert await plane.issue_checked_brief(research_job_id=run.job_id) == research


@pytest.mark.asyncio
async def test_contradicting_a_rejected_or_foreign_claim_changes_nothing() -> None:
    evidence = InMemoryEvidence()
    rejected = evidence.add("w1", "p1", "turned down")
    foreign = evidence.add("w1", "other", "another program's")
    await evidence.reject_claims("w1", "p1", [rejected])

    assert await evidence.contradict_claims("w1", "p1", [rejected, foreign]) == 0

    (record,) = await evidence.claims_for("w1", "p1", [rejected])
    assert record["verification_status"] == "rejected"
    (other,) = await evidence.claims_for("w1", "other", [foreign])
    assert other["verification_status"] == "unverified"


@pytest.mark.asyncio
async def test_fake_checked_brief_honours_start_errors() -> None:
    plane = FakePipeline(InMemoryEvidence())
    run = await _fake_research(plane)
    plane.start_errors["issue_checked_brief"] = RuntimeError("down")
    with pytest.raises(RuntimeError, match="down"):
        await plane.issue_checked_brief(research_job_id=run.job_id)
    assert plane.calls[-1] == ("issue_checked_brief", run.job_id)
