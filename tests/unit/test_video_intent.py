import pytest

from salience.agents.execution import AgentInvocation
from salience.agents.fixtures import fixture_agent_service
from salience.api.schemas import IntelligenceRunRequest
from salience.intelligence.briefs import ContentBriefAssembler
from salience.intelligence.contracts import OpportunityInput
from salience.intelligence.packages import StrategicPackageGenerator


@pytest.mark.asyncio
@pytest.mark.parametrize("style,action", [
    ("live_action_style", "Maya pours water and shows drainage"),
    ("screen_capture", "Open the settings panel and change the option"),
    ("documentary", "Show licensed footage of a moving train"),
    ("animation", "A fictional character crosses a bridge"),
])
async def test_video_intent_survives_research_strategy_and_brief(style, action):
    intent = {
        "contract_version": "VideoIntent@v1",
        "objective": "Teach by showing the action",
        "visual_style": style,
        "audience": "beginners",
        "language": "en",
        "region": "GB",
        "duration_seconds": 35,
        "required_actions": [action],
        "requires_subject_motion": True,
        "allow_still_fallback": False,
    }
    request = IntelligenceRunRequest(
        workspace_id="workspace", content_program_id="program", niche="Practical demonstration",
        idempotency_key="test", video_intent=intent,
    )
    assert request.model_dump(mode="json")["video_intent"] == intent
    service = fixture_agent_service()
    research = await service.invoke(AgentInvocation(
        "research_agent", {"niche": request.niche, "video_intent": intent},
    ))
    assert research.output["research_plan"]["topic"] == request.niche
    assert research.output["research_plan"]["region"] == "GB"
    assert research.output["research_plan"]["status"] == "topic_only"
    opportunity = OpportunityInput(
        fingerprint="test", topic="Ranked topic", score=70, signal_ids=[],
        explanation="test",
    )
    candidates = StrategicPackageGenerator().generate(
        opportunity, {}, count=3, video_intent=request.video_intent,
        observations=[{"title": "Relevant observation", "evidence_id": "evidence"}],
    )
    assert len(candidates) == 1
    for candidate in candidates:
        assert candidate.content["format"] == style
        assert candidate.content["expected_duration_or_size"] == "35 seconds"
        assert action in candidate.content["opening_visual_concept"]
        brief = ContentBriefAssembler().create(
            program_id="program", opportunity_id="opportunity", opportunity=opportunity,
            package_id="package", package=candidate, strategy_version_id=None,
            claims=[], video_intent=request.video_intent,
        )
        assert brief.content["video_intent"] == intent


@pytest.mark.asyncio
async def test_research_connector_receives_locale_and_questions():
    class Connector:
        async def research(self, niche):
            pytest.fail("a structured connector must receive the research plan")

        async def research_video(self, request):
            assert request.topic == "Desk Plant Care"
            assert request.language == "pt-BR"
            assert request.region == "BR"
            assert request.questions
            return []

    service = fixture_agent_service(research_connector=Connector())
    research = await service.invoke(AgentInvocation("research_agent", {
        "niche": "Desk Plant Care",
        "video_intent": {
            "objective": "Demonstrate a soil check",
            "visual_style": "live_action_style",
            "audience": "office workers",
            "language": "pt-BR",
            "region": "BR",
            "duration_seconds": 35,
            "required_actions": ["Check the soil"],
            "requires_subject_motion": True,
            "allow_still_fallback": False,
        },
    }))
    assert research.output["research_plan"]["status"] == "no_findings"
    assert research.output["findings"] == []


def test_video_packages_follow_research_observations_instead_of_fixed_angles():
    from salience.intelligence.video_intent import VideoIntent

    intent = VideoIntent(
        objective="Show a craft technique", visual_style="documentary",
        audience="beginners", language="en", region="IE", duration_seconds=60,
        required_actions=("Show the artisan working",), requires_subject_motion=True,
        allow_still_fallback=False,
    )
    opportunity = OpportunityInput(
        fingerprint="craft", topic="Hand weaving", score=70,
        signal_ids=["signal"], explanation="Test input",
    )
    observations = [
        {"title": "How shuttle tension affects the weave", "evidence_id": "evidence-a"},
        {"title": "Treadle patterns on a floor loom", "evidence_id": "evidence-b"},
        {"title": "How shuttle tension affects the weave", "evidence_id": "duplicate"},
    ]
    packages = StrategicPackageGenerator().generate(
        opportunity, {}, count=3, video_intent=intent, observations=observations,
    )
    assert [p.content["research_focus"] for p in packages] == [r["title"] for r in observations[:2]]
    assert [p.content["research_evidence_ids"] for p in packages] == [["evidence-a"], ["evidence-b"]]
    assert all(p.content["opening_visual_concept"] == "Show the artisan working" for p in packages)
    assert all(p.content["research_review_status"] == "unverified" for p in packages)


@pytest.mark.asyncio
async def test_video_observations_follow_selected_signal_lineage():
    from salience.workflows.intelligence import IntelligenceActivities

    class Repository:
        async def evidence_ids_for_signals(self, *, workspace_id, program_id, signal_ids):
            assert (workspace_id, program_id, signal_ids) == ("workspace", "program", ["signal-a"])
            return {"evidence-a"}

    from types import SimpleNamespace

    activities = IntelligenceActivities(SimpleNamespace(repository=Repository()))
    run = SimpleNamespace(workspace_id="workspace", content_program_id="program")
    observations = [{"evidence_id": "evidence-b"}, {"evidence_id": "evidence-a"}]
    assert await activities._video_observations(run, ["signal-a"], observations) == [observations[1]]


def test_source_claim_proposals_require_exact_selected_evidence():
    from salience.intelligence.claims import propose_excerpt_claims

    observations = [
        {"evidence_id": "a", "content": {"summary": "   Allow excess water to drain.  "}},
        {"evidence_id": "b", "content": {"summary": "Out of scope."}},
        {"evidence_id": "c", "content": {"title": "A title without supporting text"}},
        {"evidence_id": "d", "content": {"summary": "Allow excess water to drain."}},
    ]
    proposals = propose_excerpt_claims(observations, {"a", "c", "d"})
    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.claim.text == "Allow excess water to drain."
    assert proposal.claim.verification_status == "unverified"
    assert proposal.links == (("a", "supporting"), ("d", "supporting"))
    assert proposal.claim.provenance["source_excerpts"] == [
        {"evidence_id": "a", "field": "summary", "text": "   Allow excess water to drain.  "},
        {"evidence_id": "d", "field": "summary", "text": "Allow excess water to drain."},
    ]


def test_production_review_binds_plan_and_asset_and_requires_all_checks(tmp_path):
    import hashlib

    from salience.creative.production_plan import build_video_production_plan
    from salience.creative.production_review import plan_digest, verify_video_review
    from salience.intelligence.video_intent import VideoIntent

    intent = VideoIntent(
        objective="Document a craft", visual_style="documentary", audience="beginners",
        language="en", region="IE", duration_seconds=30,
        required_actions=("Show the artisan working",), requires_subject_motion=True,
        allow_still_fallback=False,
    )
    plan = build_video_production_plan(
        brief_id="brief", brief_version=1, target_profile_key="preview",
        target_profile_version=1, intent=intent,
    )
    asset = tmp_path / "output.mp4"
    asset.write_bytes(b"test asset bytes")
    review = {
        "contract_version": "VideoReview@v1",
        "plan_sha256": plan_digest(plan),
        "asset_sha256": hashlib.sha256(asset.read_bytes()).hexdigest(),
        "checks": {check: {"status": "pass", "evidence": "test://review"} for check in plan.review_requirements},
    }
    assert verify_video_review(plan, asset, review)["status"] == "complete"
    malformed = plan.model_copy(update={"shots": (), "review_requirements": ()})
    with pytest.raises(ValueError, match="production plan"):
        verify_video_review(malformed, asset, {
            **review, "plan_sha256": plan_digest(malformed), "checks": {},
        })
    review["checks"].pop("subject_motion")
    assert verify_video_review(plan, asset, review)["status"] == "incomplete"
    asset.write_bytes(b"different test asset bytes")
    with pytest.raises(ValueError, match="asset digest"):
        verify_video_review(plan, asset, review)
