"""A brief re-issued from a research run's own claims, with their status as checked at the evidence gate."""

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from temporalio.client import Client

from salience.agents.fixtures import fixture_agent_service
from salience.api.dependencies import TemporalControlPlane
from salience.base.postgres_evidence import PostgresEvidence
from salience.intelligence.briefs import ContentBriefAssembler
from salience.intelligence.checked_brief import CheckedBriefUnavailable, issue_checked_brief
from salience.intelligence.contracts import (
    ClaimInput,
    FetchInput,
    OpportunityInput,
    PackageInput,
    SignalInput,
    SourceInput,
)
from salience.intelligence.packages import StrategicPackageGenerator
from salience.intelligence.repository import IntelligenceRepository
from salience.intelligence.video_intent import VideoIntent
from salience.workflows.intelligence import (
    IntelligenceLoopWorkflow,
    IntelligenceWorkflowState,
    build_intelligence_worker,
)
from salience.workflows.intelligence_outcome import IntelligenceLoopRequest
from salience.workflows.persistence import CanonicalJobStore
from support.video_fixtures import VIDEO_INTENT, desk_plant_judge, desk_plant_rss_connector

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
CLAIM_FIELDS = {"required_claims", "supported_claims", "prohibited_claims", "claim_review_queue"}


@dataclass(frozen=True)
class ResearchRun:
    workspace_id: str
    program_id: str
    brief_id: str
    claim_ids: list[str]
    job_id: str = ""  # only a run of the real workflow has one


async def new_program(niche: str = "Desk plants") -> tuple[str, str]:
    store = CanonicalJobStore(DATABASE_URL)
    workspace = await store.create_workspace(slug=f"checked-{uuid4().hex}", display_name="Checked brief")
    program = await store.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche=niche
    )
    return workspace.workspace_id, program.content_program_id


async def second_program(workspace_id: str) -> tuple[str, str]:
    program = await CanonicalJobStore(DATABASE_URL).create_content_program(
        workspace_id=workspace_id, slug=f"other-{uuid4().hex[:8]}", name="Other", niche="Other"
    )
    return workspace_id, program.content_program_id


async def research_records(
    *texts: str,
    video_intent: dict[str, object] | None = None,
    research_plan: dict[str, object] | None = None,
    program: tuple[str, str] | None = None,
) -> ResearchRun:
    """Persist what a research run persists, and write its first brief the way its brief step does."""
    workspace_id, program_id = program or await new_program()
    repository = IntelligenceRepository(DATABASE_URL)
    source_id = await repository.record_source(
        workspace_id=workspace_id, program_id=program_id,
        source=SourceInput(
            source_key="rss", version="v1", connector="rss_atom", trust_level="untrusted_external",
            configuration={"url": "https://feeds.example/plants.xml"},
        ),
        trace_id="trace-research",
    )
    fetch_id = await repository.record_fetch(
        workspace_id=workspace_id, program_id=program_id,
        fetch=FetchInput(
            source_id=source_id, resource_identity="guid-1", window_key="2026-12-22",
            request_fingerprint="fp", canonical_url="https://feeds.example/plants/1", raw_hash="a" * 64,
        ),
        trace_id="trace-research",
    )
    evidence_id = await repository.record_evidence(
        workspace_id=workspace_id, program_id=program_id, source_id=source_id, fetch_id=fetch_id,
        source_uri="https://feeds.example/plants/1", content={"title": "Desk plant care"},
        content_hash="a" * 64, idempotency_key="evidence-1", trace_id="trace-research",
        source_identity="guid-1", fetched_at=datetime(2026, 12, 22, tzinfo=UTC),
    )
    signal_id = await repository.record_signal(
        workspace_id=workspace_id, program_id=program_id,
        signal=SignalInput(
            fingerprint="desk-plant-care", topic="Desk plant care",
            features={"freshness": 0.8}, availability={"present": ["freshness"], "missing": []},
        ),
        trace_id="trace-research",
    )
    await repository.link_signal_support(
        signal_id=signal_id, evidence_id=evidence_id, fetch_id=fetch_id, source_id=source_id,
        trace_id="trace-research",
    )
    other_signal_id = await repository.record_signal(
        workspace_id=workspace_id, program_id=program_id,
        signal=SignalInput(
            fingerprint="office-light", topic="Office light",
            features={"freshness": 0.4}, availability={"present": ["freshness"], "missing": []},
        ),
        trace_id="trace-research",
    )
    opportunity_id = await repository.record_opportunity(
        workspace_id=workspace_id, program_id=program_id,
        opportunity=OpportunityInput(
            fingerprint="desk-plant-care-opportunity", topic="Desk plant care", score=72.5,
            signal_ids=[signal_id], explanation="Ranked from fresh desk plant interest.",
        ),
        trace_id="trace-research",
    )
    strategy_version_id = await repository.record_strategy(
        workspace_id=workspace_id, program_id=program_id, strategy={"positioning": "evidence-grounded"},
        evidence_ids=[evidence_id], idempotency_key=f"{uuid4()}:strategy", trace_id="trace-research",
    )
    # The research run's view of the opportunity: the ranked output carries no fingerprint, and
    # only a video run's carries the opportunity's own signals; an ordinary run cites all of its signals.
    opportunity = OpportunityInput(
        fingerprint=hashlib.sha256(
            json.dumps({"opportunity_id": opportunity_id}, sort_keys=True).encode()
        ).hexdigest(),
        topic="Desk plant care",
        score=72.5,
        signal_ids=[signal_id] if video_intent is not None else [signal_id, other_signal_id],
        explanation="Selected from the deterministic source-grounded opportunity ranking.",
        risks=["untrusted_external_support"],
    )
    package = StrategicPackageGenerator().generate(
        opportunity, {"positioning": "evidence-grounded guidance"}, count=3
    )[0]
    package_id = await repository.record_package(
        workspace_id=workspace_id, program_id=program_id, opportunity_id=opportunity_id,
        package=package, trace_id="trace-research",
    )
    await repository.select_package(package_id=package_id, reason="best", trace_id="trace-research")
    proposed: list[tuple[str, ClaimInput]] = []
    for index, text in enumerate(texts):
        claim = ClaimInput(
            fingerprint=f"claim-{index}-{uuid4().hex}",
            text=text,
            provenance=(
                {"source_excerpts": [{"evidence_id": evidence_id, "field": "summary", "text": text}]}
                if video_intent is not None else {}
            ),
        )
        claim_id = await repository.record_claim(
            workspace_id=workspace_id, program_id=program_id, claim=claim, trace_id="trace-research",
        )
        await repository.link_claim_evidence(
            claim_id=claim_id, evidence_id=evidence_id, relation="supporting", trace_id="trace-research",
        )
        proposed.append((claim_id, claim))
    brief = ContentBriefAssembler().create(
        program_id=program_id,
        opportunity_id=opportunity_id,
        opportunity=opportunity,
        package_id=package_id,
        package=PackageInput(
            diversity_fingerprint=package.diversity_fingerprint, content=package.content, status="selected"
        ),
        strategy_version_id=strategy_version_id,
        claims=proposed,
        video_intent=VideoIntent.model_validate(video_intent) if video_intent is not None else None,
        research_plan=research_plan,
    )
    brief_id = await repository.record_content_brief(
        workspace_id=workspace_id, program_id=program_id, brief=brief, trace_id="trace-research",
    )
    return ResearchRun(workspace_id, program_id, brief_id, [claim_id for claim_id, _ in proposed])


async def read_brief(run: ResearchRun, brief_id: str) -> dict[str, object]:
    return await IntelligenceRepository(DATABASE_URL).exact_content_brief(
        brief_id=brief_id, workspace_id=run.workspace_id, program_id=run.program_id
    )


async def checked(run: ResearchRun, claim_ids: list[str] | None = None) -> dict[str, object]:
    brief_id = await issue_checked_brief(
        IntelligenceRepository(DATABASE_URL),
        research_brief_id=run.brief_id,
        claim_ids=run.claim_ids if claim_ids is None else claim_ids,
    )
    return await read_brief(run, brief_id)


def brief_rows(program_id: str) -> int:
    with psycopg.connect(DATABASE_URL) as connection:
        row = connection.execute(
            "SELECT count(*) FROM content_brief_versions WHERE content_program_id = %s", (program_id,)
        ).fetchone()
    assert row is not None
    return int(row[0])


@pytest.mark.asyncio
async def test_a_brief_from_before_topics_were_the_goals_own_loses_its_headline() -> None:
    # Its opportunity is called what a source's headline said.
    run = await research_records("Drainage stops root rot.", program=await new_program("Plants at work"))
    await PostgresEvidence(DATABASE_URL).verify_claims(run.workspace_id, run.program_id, run.claim_ids, "owner")
    old = await checked(run)
    repository = IntelligenceRepository(DATABASE_URL)
    arguments = {"research_brief_id": run.brief_id, "claim_ids": run.claim_ids, "sources_were_judged": True}
    new = await read_brief(run, await issue_checked_brief(repository, **arguments))

    assert "Desk plant care" in json.dumps(old["content"])
    assert "Desk plant care" not in json.dumps(new["content"])
    assert new["content"]["topic"] == "Plants at work"
    assert "Plants at work" in new["content"]["strategic_package"]["hook"]
    assert await issue_checked_brief(repository, **arguments) == new["brief_id"]


@pytest.mark.asyncio
async def test_verified_claims_become_required() -> None:
    run = await research_records("Drainage stops root rot.", "Light decides watering.")
    await PostgresEvidence(DATABASE_URL).verify_claims(run.workspace_id, run.program_id, run.claim_ids, "owner")

    brief = await checked(run)

    content = brief["content"]
    assert content["required_claims"] == ["Drainage stops root rot.", "Light decides watering."]
    assert content["prohibited_claims"] == []
    assert brief["claim_ids"] == run.claim_ids


@pytest.mark.asyncio
async def test_rejected_claim_is_never_required() -> None:
    run = await research_records("Drainage stops root rot.", "Plants never need light.")
    keep, drop = run.claim_ids
    evidence = PostgresEvidence(DATABASE_URL)
    # An automated reviewer verified both; then a person rejected one, and that decision is final.
    await evidence.verify_claims(run.workspace_id, run.program_id, [keep, drop], "fixture-ai")
    await evidence.reject_claims(run.workspace_id, run.program_id, [drop])

    brief = await checked(run)

    content = brief["content"]
    assert content["required_claims"] == ["Drainage stops root rot."]
    assert content["prohibited_claims"] == ["Plants never need light."]
    assert brief["claim_ids"] == [keep]


@pytest.mark.asyncio
async def test_contradicted_claim_is_never_required() -> None:
    run = await research_records("Drainage stops root rot.", "Plants never need light.")
    keep, contradicted = run.claim_ids
    evidence = PostgresEvidence(DATABASE_URL)
    await evidence.verify_claims(run.workspace_id, run.program_id, [keep, contradicted], "fixture-ai")
    # Later research found the claim's sources contradict it; that status sticks and nobody can verify it again.
    await IntelligenceRepository(DATABASE_URL).update_claim_status(contradicted, "contradicted", 0.0)
    await evidence.verify_claims(run.workspace_id, run.program_id, [contradicted], "owner")

    brief = await checked(run)

    content = brief["content"]
    assert content["required_claims"] == ["Drainage stops root rot."]
    assert content["prohibited_claims"] == ["Plants never need light."]
    assert brief["claim_ids"] == [keep]


@pytest.mark.asyncio
@pytest.mark.parametrize(("kept_by", "is_used"), [("ai:reviewer", False), ("owner", True), ("reviewer:ana", True)])
@pytest.mark.parametrize("found_since", ["an article nobody compared", "no date", "no date, stored as confirmed"])
async def test_a_claim_marked_after_it_was_kept_is_used_only_when_a_person_kept_it(
    kept_by: str, is_used: bool, found_since: str
) -> None:
    run = await research_records("Drainage stops root rot.", "Plants never need light.")
    keep, marked = run.claim_ids
    await PostgresEvidence(DATABASE_URL).verify_claims(run.workspace_id, run.program_id, run.claim_ids, kept_by)
    # Another cycle met it since, with an article close to it that nobody could compare.
    proof = {
        "label": "confirmed" if "confirmed" in found_since else "one_source",
        "sources": [], "partly_compared": "no date" not in found_since,
        "published_at": None if "no date" in found_since else "2026-12-21T09:00:00+00:00",
        "not_compared_with": [{"publisher": "Herald", "address": "https://herald.example/a"}],
    }
    await IntelligenceRepository(DATABASE_URL).record_proof(marked, {"proof": proof})

    brief = await checked(run)

    assert brief["claim_ids"] == ([keep, marked] if is_used else [keep])
    assert ("Plants never need light." in brief["content"]["prohibited_claims"]) is not is_used


class RejectingWhileRecording(IntelligenceRepository):
    """A person turns `claim_id` down after the checked brief read the claims' statuses and before it records the
    brief, once. Keeps the id of every brief recorded."""

    def __init__(self, run: ResearchRun, claim_id: str | None) -> None:
        super().__init__(DATABASE_URL)
        self._run = run
        self._claim_id = claim_id
        self.recorded: list[str] = []

    async def record_content_brief(self, **kwargs: Any) -> str:
        if self._claim_id is not None:
            claim_id, self._claim_id = self._claim_id, None
            await PostgresEvidence(DATABASE_URL).reject_claims(self._run.workspace_id, self._run.program_id, [claim_id])
        brief_id = await super().record_content_brief(**kwargs)
        self.recorded.append(brief_id)
        return brief_id


@pytest.mark.asyncio
async def test_claim_turned_down_while_the_brief_is_recorded_is_not_required() -> None:
    run = await research_records("Drainage stops root rot.", "Plants never need light.")
    keep, drop = run.claim_ids
    await PostgresEvidence(DATABASE_URL).verify_claims(run.workspace_id, run.program_id, [keep, drop], "owner")
    repository = RejectingWhileRecording(run, drop)

    brief_id = await issue_checked_brief(repository, research_brief_id=run.brief_id, claim_ids=run.claim_ids)

    brief = await read_brief(run, brief_id)
    assert brief["claim_ids"] == [keep]
    assert brief["content"]["required_claims"] == ["Drainage stops root rot."]
    assert brief["content"]["prohibited_claims"] == ["Plants never need light."]
    # The brief recorded before the rejection was seen is never returned.
    stale, fresh = repository.recorded
    assert fresh == brief_id != stale
    assert (await read_brief(run, stale))["claim_ids"] == [keep, drop]


@pytest.mark.asyncio
async def test_brief_is_recorded_once_when_no_claim_changes_meanwhile() -> None:
    run = await research_records("Drainage stops root rot.")
    await PostgresEvidence(DATABASE_URL).verify_claims(run.workspace_id, run.program_id, run.claim_ids, "owner")
    repository = RejectingWhileRecording(run, None)

    brief_id = await issue_checked_brief(repository, research_brief_id=run.brief_id, claim_ids=run.claim_ids)

    assert repository.recorded == [brief_id]


@pytest.mark.asyncio
async def test_unverified_claims_are_prohibited() -> None:
    run = await research_records("Drainage stops root rot.", "Light decides watering.")

    brief = await checked(run)

    content = brief["content"]
    assert content["required_claims"] == []
    assert content["prohibited_claims"] == ["Drainage stops root rot.", "Light decides watering."]
    assert brief["claim_ids"] == []


@pytest.mark.asyncio
async def test_source_references_are_the_research_brief_s() -> None:
    run = await research_records("Drainage stops root rot.")
    research = await read_brief(run, run.brief_id)
    await PostgresEvidence(DATABASE_URL).verify_claims(run.workspace_id, run.program_id, run.claim_ids, "owner")

    brief = await checked(run)

    # Every signal of the run, as the research brief cites them, not only the opportunity's own.
    assert len(research["content"]["source_references"]) == 2
    assert brief["content"]["source_references"] == research["content"]["source_references"]


@pytest.mark.asyncio
async def test_issue_checked_brief_is_idempotent() -> None:
    run = await research_records("Drainage stops root rot.", "Light decides watering.")
    await PostgresEvidence(DATABASE_URL).verify_claims(
        run.workspace_id, run.program_id, run.claim_ids[:1], "owner"
    )
    repository = IntelligenceRepository(DATABASE_URL)

    first = await issue_checked_brief(repository, research_brief_id=run.brief_id, claim_ids=run.claim_ids)
    rows = brief_rows(run.program_id)
    again = await issue_checked_brief(repository, research_brief_id=run.brief_id, claim_ids=run.claim_ids)

    assert again == first
    assert brief_rows(run.program_id) == rows == 2  # the research brief and the checked brief


@pytest.mark.asyncio
async def test_video_intent_and_research_plan_carry_over() -> None:
    plan = {"topic": "Desk plant care", "questions": ["Which sources disagree?"]}
    run = await research_records(
        "Allow excess water to drain.", "Observe the light.", video_intent=VIDEO_INTENT, research_plan=plan
    )
    keep, pending = run.claim_ids
    await PostgresEvidence(DATABASE_URL).verify_claims(run.workspace_id, run.program_id, [keep], "owner")

    content = (await checked(run))["content"]

    assert content["video_intent"] == VideoIntent.model_validate(VIDEO_INTENT).model_dump(mode="json")
    assert content["research_plan"] == plan
    assert content["required_claims"] == ["Allow excess water to drain."]
    assert [item["claim_id"] for item in content["claim_review_queue"]] == [pending]
    assert content["claim_review_queue"][0]["source_excerpts"][0]["text"] == "Observe the light."


@pytest.mark.asyncio
async def test_foreign_claim_id_is_refused() -> None:
    run = await research_records("Drainage stops root rot.")
    other = await research_records("Another program's claim.", program=await second_program(run.workspace_id))
    evidence = PostgresEvidence(DATABASE_URL)
    await evidence.verify_claims(other.workspace_id, other.program_id, other.claim_ids, "owner")
    before = (brief_rows(run.program_id), brief_rows(other.program_id))

    with pytest.raises(CheckedBriefUnavailable):
        await checked(run, [*run.claim_ids, *other.claim_ids])

    assert (brief_rows(run.program_id), brief_rows(other.program_id)) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("column", ["topic_opportunity_id", "strategic_package_id"])
async def test_first_brief_pointing_outside_its_program_is_refused(column: str) -> None:
    run = await research_records("Drainage stops root rot.")
    other = await research_records("Another program's claim.", program=await second_program(run.workspace_id))
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(
            f"UPDATE content_brief_versions SET {column} = (SELECT {column} FROM content_brief_versions WHERE id = %s)"
            " WHERE id = %s",
            (other.brief_id, run.brief_id),
        )

    with pytest.raises(CheckedBriefUnavailable):
        await checked(run)


@pytest.mark.asyncio
@pytest.mark.parametrize("brief_id", [str(uuid4()), "not-a-uuid"])
async def test_missing_first_brief_is_refused(brief_id: str) -> None:
    with pytest.raises(CheckedBriefUnavailable):
        await issue_checked_brief(IntelligenceRepository(DATABASE_URL), research_brief_id=brief_id, claim_ids=[])


@pytest.mark.asyncio
async def test_package_row_is_read_for_its_fingerprint_and_program_only() -> None:
    run = await research_records("Drainage stops root rot.")
    other = await second_program(run.workspace_id)
    repository = IntelligenceRepository(DATABASE_URL)
    record = await repository.content_brief_record(run.brief_id)
    assert record is not None
    research = await read_brief(run, run.brief_id)

    package = await repository.package_details(package_id=record["package_id"], program_id=run.program_id)

    fingerprint = research["provenance"]["package_fingerprint"]
    assert package == {"id": record["package_id"], "diversity_fingerprint": fingerprint}
    assert await repository.package_details(package_id=record["package_id"], program_id=other[1]) is None


def edit_first_brief(run: ResearchRun, assignment: str, *values: object) -> None:
    """Change the stored first brief's content, as a damaged or hand-edited row would be."""
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(
            f"UPDATE content_brief_versions SET content = {assignment} WHERE id = %s", (*values, run.brief_id)
        )


@pytest.mark.asyncio
async def test_unreadable_video_intent_is_refused_plainly() -> None:
    run = await research_records("Allow excess water to drain.", video_intent=VIDEO_INTENT)
    edit_first_brief(run, "jsonb_set(content, '{video_intent,objective}', '42'::jsonb)")
    rows = brief_rows(run.program_id)

    with pytest.raises(CheckedBriefUnavailable) as error:
        await checked(run)

    assert str(error.value) == "the research run's video intent could not be read"
    assert brief_rows(run.program_id) == rows


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "assignment",
    [
        "content - 'topic'",
        "content - 'source_references'",
        "content - 'strategic_package'",
        "jsonb_set(content, '{source_references}', 'null'::jsonb)",
        "content #- '{strategic_package,promise}'",
    ],
    ids=["no-topic", "no-sources", "no-package", "null-sources", "package-without-promise"],
)
async def test_incomplete_first_brief_is_refused_plainly(assignment: str) -> None:
    run = await research_records("Drainage stops root rot.")
    edit_first_brief(run, assignment)
    rows = brief_rows(run.program_id)

    with pytest.raises(CheckedBriefUnavailable) as error:
        await checked(run)

    assert str(error.value) == "the research run's brief is incomplete"
    assert brief_rows(run.program_id) == rows


# Each strategic-package field the brief is assembled from, with a value of the wrong kind.
PACKAGE_FIELDS = {
    "target_audience": "42",
    "audience_problem_or_desire": "42",
    "promise": "42",
    "format": "null",
    "opening_visual_concept": "[]",
    "risk_notes": '"a note, not a list"',
}


@pytest.mark.asyncio
@pytest.mark.parametrize("field", sorted(PACKAGE_FIELDS))
@pytest.mark.parametrize("damage", ["missing", "wrong-kind"])
async def test_strategic_package_field_missing_or_of_the_wrong_kind_is_refused(field: str, damage: str) -> None:
    run = await research_records("Drainage stops root rot.")
    if damage == "missing":
        edit_first_brief(run, "content #- %s::text[]", ["strategic_package", field])
    else:
        edit_first_brief(
            run, "jsonb_set(content, %s::text[], %s::jsonb)", ["strategic_package", field], PACKAGE_FIELDS[field]
        )
    rows = brief_rows(run.program_id)

    with pytest.raises(CheckedBriefUnavailable) as error:
        await checked(run)

    assert str(error.value) == "the research run's brief is incomplete"
    assert brief_rows(run.program_id) == rows


@pytest.mark.asyncio
async def test_damaged_claim_data_is_a_real_error_not_an_incomplete_brief() -> None:
    run = await research_records("Drainage stops root rot.")
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute("UPDATE claims SET provenance = '42'::jsonb WHERE id = %s", (run.claim_ids[0],))

    with pytest.raises(TypeError):
        await checked(run)


async def real_research_run(*, video: bool) -> ResearchRun:
    """Run the intelligence workflow itself, so the first brief is exactly what research writes."""
    niche = "Desk Plant Care" if video else "Urban gardening"
    workspace_id, program_id = await new_program(niche)
    store = CanonicalJobStore(DATABASE_URL)
    client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    queue = f"checked-brief-{uuid4()}"
    workflow_id = f"checked-brief-{uuid4()}"
    intent = dict(VIDEO_INTENT) if video else None
    await store.create_intelligence_run(
        workflow_run_id=workflow_id, task_queue=queue, workspace_id=workspace_id,
        content_program_id=program_id, niche=niche, idempotency_key=workflow_id, dry_run=True,
        video_intent=intent,
    )
    agents = fixture_agent_service(
        research_connector=desk_plant_rss_connector() if video else None,
        relevance_judge=desk_plant_judge() if video else None,
    )
    worker = build_intelligence_worker(
        client, task_queue=queue,
        state=IntelligenceWorkflowState(store=store, repository=IntelligenceRepository(DATABASE_URL), agents=agents),
    )
    async with worker:
        result = await client.execute_workflow(
            IntelligenceLoopWorkflow.run,
            IntelligenceLoopRequest(
                workspace_id=workspace_id, content_program_id=program_id, niche=niche,
                idempotency_key=workflow_id, dry_run=True, video_intent=intent,
            ),
            id=workflow_id, task_queue=queue,
        )
    assert result.state == "completed" and result.content_brief_id and result.claim_ids
    return ResearchRun(
        workspace_id, program_id, result.content_brief_id, list(result.claim_ids), job_id=result.job_id
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("video", [False, True], ids=["ordinary", "video"])
async def test_only_claim_fields_differ_from_a_real_research_brief(video: bool) -> None:
    run = await real_research_run(video=video)
    research = await read_brief(run, run.brief_id)

    # Nothing checked yet: the checked brief is the research brief itself.
    unchanged = await issue_checked_brief(
        IntelligenceRepository(DATABASE_URL), research_brief_id=run.brief_id, claim_ids=run.claim_ids
    )
    assert unchanged == run.brief_id

    await PostgresEvidence(DATABASE_URL).verify_claims(run.workspace_id, run.program_id, run.claim_ids, "owner")
    brief = await checked(run)

    assert brief["brief_id"] != run.brief_id
    assert brief["claim_ids"] == run.claim_ids
    assert brief["content"]["required_claims"] == research["content"]["prohibited_claims"]
    assert {k: v for k, v in brief["content"].items() if k not in CLAIM_FIELDS} == {
        k: v for k, v in research["content"].items() if k not in CLAIM_FIELDS
    }
    assert brief["provenance"]["package_fingerprint"] == research["provenance"]["package_fingerprint"]
    assert brief["provenance"]["supersedes_brief_key"] == research["brief_key"]
    assert brief["trace_id"] == research["trace_id"]


def control_plane() -> TemporalControlPlane:
    return TemporalControlPlane(
        database_url=DATABASE_URL, temporal_target=os.environ["TEST_TEMPORAL_TARGET"], task_queue="unused"
    )


@pytest.mark.asyncio
async def test_control_plane_issues_the_checked_brief_of_a_research_job() -> None:
    run = await real_research_run(video=True)
    await PostgresEvidence(DATABASE_URL).verify_claims(run.workspace_id, run.program_id, run.claim_ids, "owner")

    brief = await control_plane().issue_checked_brief(research_job_id=run.job_id)

    assert brief.brief_id != run.brief_id
    assert brief.content_program_id == run.program_id
    assert brief.claim_ids == run.claim_ids
    assert brief.content["required_claims"] and brief.content["prohibited_claims"] == []
    assert await control_plane().issue_checked_brief(research_job_id=run.job_id) == brief
    with pytest.raises(KeyError):
        await control_plane().issue_checked_brief(research_job_id=str(uuid4()))


@pytest.mark.asyncio
async def test_job_store_reads_the_program_a_job_was_for() -> None:
    run = await real_research_run(video=False)
    store = CanonicalJobStore(DATABASE_URL)
    assert await store.content_program_id_for_job(run.job_id) == run.program_id
    with pytest.raises(KeyError):
        await store.content_program_id_for_job(str(uuid4()))


@pytest.mark.asyncio
async def test_job_store_tells_a_job_without_a_program_from_an_unknown_job() -> None:
    workspace_id, program_id = await new_program()
    store = CanonicalJobStore(DATABASE_URL)
    key = f"no-program-{uuid4()}"
    job = await store.create_intelligence_run(
        workflow_run_id=key, task_queue="unused", workspace_id=workspace_id, content_program_id=program_id,
        niche="Desk plants", idempotency_key=key, dry_run=True,
    )
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute("UPDATE jobs SET content_program_id = NULL WHERE id = %s", (str(job.job_id),))

    assert await store.content_program_id_for_job(str(job.job_id)) is None


@pytest.mark.asyncio
async def test_control_plane_refuses_a_brief_of_another_program() -> None:
    run = await real_research_run(video=False)
    other = await research_records("Another program's claim.", program=await second_program(run.workspace_id))
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(
            "UPDATE jobs SET output_payload = output_payload || jsonb_build_object('content_brief_id', %s::text)"
            " WHERE id = %s",
            (other.brief_id, run.job_id),
        )
    before = (brief_rows(run.program_id), brief_rows(other.program_id))

    with pytest.raises(CheckedBriefUnavailable) as error:
        await control_plane().issue_checked_brief(research_job_id=run.job_id)

    assert str(error.value) == "The research run's brief belongs to another program."
    assert (brief_rows(run.program_id), brief_rows(other.program_id)) == before
