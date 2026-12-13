import asyncio
from hashlib import sha256
import json
from pathlib import Path

import httpx
import pytest

from salience import cli
from salience.creative.editable_plan import (
    EditablePlanBrief,
    EditableProductionPlan,
    draft_editable_plan,
    parse_editable_plan,
    read_editable_plan,
)
from salience.creative.production_plan import validate_video_production_plan
from salience.creative.production_review import plan_digest, verify_video_review
from salience.models.contracts import ModelResult
from salience.models.gateway import ModelOutputInvalidError
from salience.models.openai_compatible import OpenAICompatibleAdapter
from salience.models.recording import InMemoryModelInvocationRepository, RecordedModelGateway


FIXTURES = Path(__file__).parents[1] / "fixtures" / "editable_plans"


def _document():
    return json.loads((FIXTURES / "seed-short.json").read_bytes())


def _brief(document):
    return EditablePlanBrief(
        brief_id=document["brief_id"], brief_version=document["brief_version"],
        target_profile_key=document["target_profile_key"], target_profile_version=document["target_profile_version"],
        format=document["format"], video_intent=document["video_intent"],
        brief_text="Use concise instructions for novice growers.",
    )


def test_draft_uses_existing_recorded_gateway_with_a_mock_model_endpoint():
    document = _document()
    document["video_intent"]["contract_version"] = "VideoIntent@v1"

    def response(request):
        payload = json.loads(request.content)
        prompt = payload["messages"][0]["content"]
        assert "Use concise instructions for novice growers." in prompt
        assert "EditableProductionPlan@v1" in prompt
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps(document)}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8},
        })

    repository = InMemoryModelInvocationRepository()
    gateway = RecordedModelGateway(
        gateway=OpenAICompatibleAdapter(
            runtime_id="editable-plan-fixture", base_url="https://model.fixture.invalid/v1",
            model="fixture", api_key="fixture-only",
            http_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(response)),
        ),
        repository=repository,
    )

    async def run():
        return await draft_editable_plan(_brief(document), gateway=gateway), await repository.latest()

    draft, invocation = asyncio.run(run())

    assert draft.narrative == "Follow the seed from the open hand to damp soil next to the window."
    assert invocation.capability == "creative.plan.editable"
    assert invocation.status == "succeeded"
    assert len(invocation.output_hash) == 64


@pytest.mark.parametrize(
    ("key", "replacement"),
    [("brief_id", "other"), ("brief_version", 9), ("target_profile_key", "other"),
     ("target_profile_version", 3), ("format", "full"), ("video_intent", {"audience": "different"}),
     ("provider", "forbidden"), ("approval", "forbidden")],
)
def test_draft_rejects_model_mutation_of_pinned_context_and_authority(key, replacement):
    document = _document()
    brief = _brief(document)
    if key == "video_intent":
        document[key].update(replacement)
    else:
        document[key] = replacement

    class FixtureGateway:
        async def complete(self, request):
            return ModelResult(runtime_id="fixture", output=document, usage={}, latency_ms=0)

    with pytest.raises(ModelOutputInvalidError):
        asyncio.run(draft_editable_plan(brief, gateway=FixtureGateway()))


@pytest.mark.parametrize(
    ("filename", "usage", "duration", "shots", "lines"),
    [("seed-short.json", "short", 17_000, 3, 1), ("library-audio.json", "audio", 28_000, 0, 3)],
)
def test_cli_validates_materially_different_fixture_plans(filename, usage, duration, shots, lines, capsys):
    fixture = FIXTURES / filename
    cli.main(["creative", "project", "validate-plan", "--plan", str(fixture)])
    receipt = json.loads(capsys.readouterr().out)

    assert receipt == {
        "status": "valid", "format": usage, "duration_ms": duration, "shot_count": shots,
        "spoken_line_count": lines, "caption_count": lines,
        "plan_sha256": sha256(fixture.read_bytes()).hexdigest(), "generation": "not_run",
    }


def test_cli_publishes_provider_neutral_json_schema(capsys):
    cli.main(["creative", "project", "plan-schema"])
    schema = json.loads(capsys.readouterr().out)

    assert schema["properties"]["format"]["enum"] == ["full", "short", "shot", "audio"]
    assert schema["properties"]["contract_version"]["const"] == "EditableProductionPlan@v1"
    assert schema["additionalProperties"] is False


def test_projection_keeps_non_uniform_shot_timing_and_actions():
    plan = read_editable_plan(FIXTURES / "seed-short.json")
    video = plan.as_video_plan()

    assert [(s.sequence, s.start_ms, s.end_ms, s.required_actions) for s in video.shots] == [
        (1, 0, 2750, ()), (2, 2750, 11000, ("Press seed into soil",)),
        (3, 11000, 17000, ("Mist the soil gently",)),
    ]
    assert "action_coverage" in video.review_requirements
    with pytest.raises(ValueError, match="invalid production plan"):
        validate_video_production_plan(video)


def test_audio_projection_has_no_visual_slots_or_checks():
    plan = read_editable_plan(FIXTURES / "library-audio.json")
    projected = plan.as_video_plan()

    assert projected.shots == ()
    assert projected.review_requirements == ("audio_and_language", "rights")
    assert projected.video_intent.language == "es-ES"


@pytest.mark.parametrize("key", ["presenter", "voice_id", "model", "provider", "budget", "rights", "actor", "approval"])
def test_rejects_planner_control_over_provider_identity_and_authority(key):
    raw = _document()
    raw[key] = "untrusted planner value"

    with pytest.raises(ValueError, match=key):
        EditableProductionPlan.model_validate(raw)


def test_submitted_bytes_cannot_repeat_a_field():
    payload = (FIXTURES / "seed-short.json").read_bytes().replace(
        b'"format": "short",', b'"format": "full", "format": "short",',
    )

    with pytest.raises(ValueError, match="repeated field"):
        parse_editable_plan(payload)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda doc: doc["shots"][1].update(start_ms=2800), "contiguous"),
        (lambda doc: doc["shots"][2].update(sequence=2), "ordered"),
        (lambda doc: doc["shots"][2].update(end_ms=18000), "duration"),
        (lambda doc: doc["shots"][2].update(required_actions=[]), "intent actions"),
        (lambda doc: doc["spoken_lines"][0].update(end_ms=18000), "spoken lines"),
        (lambda doc: doc["captions"].append({"start_ms": 4000, "end_ms": 9000, "text": "Overlap"}), "captions"),
        (lambda doc: doc["captions"][0].update(text="<b>Markup</b>"), "plain text"),
        (lambda doc: doc.update(format="shot"), "exactly one"),
        (lambda doc: doc.update(format="audio"), "visual shots"),
    ],
)
def test_rejects_inconsistent_timeline_and_format(change, message):
    raw = _document()
    change(raw)

    with pytest.raises(ValueError, match=message):
        EditableProductionPlan.model_validate(raw)


def test_review_accepts_only_matching_editable_projection(tmp_path):
    editable = read_editable_plan(FIXTURES / "seed-short.json")
    plan = editable.as_video_plan()
    asset = tmp_path / "fixture.mp4"
    asset.write_bytes(b"fixture review bytes")
    review = {
        "contract_version": "VideoReview@v1", "plan_sha256": plan_digest(plan),
        "asset_sha256": sha256(asset.read_bytes()).hexdigest(),
        "checks": {name: {"status": "pass", "evidence": "Fixture only"} for name in plan.review_requirements},
    }

    result = verify_video_review(plan, asset, review, editable_plan=editable)

    assert result["status"] == "complete"
    with pytest.raises(ValueError, match="editable plan projection"):
        verify_video_review(plan.model_copy(update={"shots": ()}), asset, review, editable_plan=editable)
    with pytest.raises(ValueError, match="invalid production plan"):
        verify_video_review(plan, asset, review)
