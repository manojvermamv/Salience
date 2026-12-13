from hashlib import sha256
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from salience.creative.production_plan import build_video_production_plan
from salience.creative.production_review import plan_digest
from salience.intelligence.video_intent import VideoIntent


def test_loopback_review_app_ranges_captions_and_exact_review(tmp_path):
    from salience.creative.project_review import create_review_app, record_review
    from salience.creative.project_store import revision_digest

    intent = VideoIntent(
        objective="Test review", visual_style="live_action_style", audience="operator",
        language="en", region="GB", duration_seconds=5, required_actions=("Move",),
        requires_subject_motion=True, allow_still_fallback=False,
    )
    plan = build_video_production_plan(
        brief_id="test", brief_version=1, target_profile_key="fixture", target_profile_version=1,
        intent=intent,
    )
    project = SimpleNamespace(
        root=tmp_path, plan_for=lambda manifest: plan, editable_plan=lambda manifest: None,
        load=lambda revision: {"revision": revision, "plan_sha256": "1" * 64},
    )
    export = tmp_path / "exports/2"
    export.mkdir(parents=True)
    (export / "master.mp4").write_bytes(b"media bytes")
    (export / "captions.vtt").write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nTest\n")
    receipt = {
        "revision": 2, "plan_sha256": plan_digest(plan), "original_plan_sha256": "1" * 64,
        "asset_sha256": sha256((export / "master.mp4").read_bytes()).hexdigest(),
        "captions_sha256": sha256((export / "captions.vtt").read_bytes()).hexdigest(),
    }
    receipt["revision_sha256"] = revision_digest(project.load(2))
    (export / "receipt.json").write_text(json.dumps(receipt))
    prefix = "/review/test-access"
    client = TestClient(create_review_app(project, 2, "test-access"), base_url="http://127.0.0.1")
    assert '<track' in client.get(prefix + "/").text
    assert client.get("/master.mp4").status_code == 404
    assert client.get(prefix + "/master.mp4", headers={"host": "foreign.example"}).status_code == 403
    partial = client.get(prefix + "/master.mp4", headers={"range": "bytes=0-4"})
    assert partial.status_code == 206 and partial.content == b"media"
    assert partial.headers["content-range"] == "bytes 0-4/11"
    assert client.get(prefix + "/captions.vtt").headers["content-type"].startswith("text/vtt")

    review = {
        "contract_version": "VideoReview@v1", "plan_sha256": receipt["plan_sha256"],
        "asset_sha256": receipt["asset_sha256"], "captions_sha256": receipt["captions_sha256"],
        "revision_sha256": receipt["revision_sha256"],
        "checks": {check: {"status": "pass", "evidence": "Manually checked"}
                   for check in plan.review_requirements},
        "action_timestamps_ms": {"1": 500}, "claims_and_labels_evidence": "No claims or simulated UI",
    }
    request = tmp_path / "review.json"
    request.write_text(json.dumps(review))
    result = record_review(project, 2, request, reviewer="test reviewer")
    assert result["status"] == "complete"
    assert result["captions_sha256"] == receipt["captions_sha256"]
    original = json.loads(request.read_text())
    request.write_text(json.dumps({**original, "revision_sha256": "0" * 64}))
    with pytest.raises(ValueError, match="revision digest"):
        record_review(project, 2, request, reviewer="test reviewer")
    request.write_text(json.dumps(original))
    (export / "captions.vtt").write_text("WEBVTT\n")
    with pytest.raises(ValueError, match="captions"):
        record_review(project, 2, request, reviewer="test reviewer")
    assert client.get(prefix + "/captions.vtt").status_code == 409
