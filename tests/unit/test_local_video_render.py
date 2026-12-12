import hashlib
import json
import shutil

import pytest

from salience import cli
from salience.creative.production_plan import build_video_production_plan
from salience.creative.production_review import plan_digest
from salience.intelligence.video_intent import VideoIntent


def test_render_local_uses_exact_plan_and_records_review_pending(tmp_path, capsys):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("media tools unavailable")
    intent = VideoIntent(
        objective="Show a person teaching a craft", visual_style="live_action_style",
        audience="beginners", language="en", region="GB", duration_seconds=5,
        required_actions=("Show the artisan working",), requires_subject_motion=True,
        allow_still_fallback=False,
    )
    plan = build_video_production_plan(
        brief_id="brief", brief_version=1, target_profile_key="preview",
        target_profile_version=1, intent=intent,
    )
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(plan.model_dump_json(), encoding="utf-8")
    asset = tmp_path / "output.mp4"
    renderer = tmp_path / "fixture-renderer"
    renderer.write_text(
        '#!/bin/sh\n'
        f'cmp "$1" "{plan_path}" || exit 3\n'
        'exec ffmpeg -nostdin -v error -f lavfi -i testsrc2=size=80x64:rate=10 '
        '-f lavfi -i sine=frequency=440 -t 5 -c:v mpeg4 -c:a aac "$2"\n',
        encoding="utf-8",
    )
    renderer.chmod(0o700)
    args = [
        "creative", "render-local", "--plan", str(plan_path),
        "--renderer", str(renderer), "--output", str(asset),
    ]
    cli.main(args)
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["status"] == "review_pending"
    assert receipt["plan_sha256"] == plan_digest(plan)
    assert receipt["asset_sha256"] == hashlib.sha256(asset.read_bytes()).hexdigest()
    assert receipt["required_review_checks"] == list(plan.review_requirements)
    assert receipt["media"]["audio_codec"] == "aac"

    renderer.write_text('#!/bin/sh\nprintf invalid > "$2"\n', encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        cli.main([*args[:-1], str(tmp_path / "invalid.mp4")])
    assert error.value.code == 2
    assert not (tmp_path / "invalid.mp4").exists()

    renderer.write_text('#!/bin/sh\nsleep 30\n', encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        cli.main([*args[:-1], str(tmp_path / "timeout.mp4"), "--timeout-seconds", "1"])
    assert error.value.code == 2
    assert "local renderer timed out" in capsys.readouterr().err
    assert not (tmp_path / "timeout.mp4").exists()

    original_bytes = asset.read_bytes()
    with pytest.raises(SystemExit):
        cli.main(args)
    assert asset.read_bytes() == original_bytes

    plan_path.write_text(plan.model_copy(update={"shots": ()}).model_dump_json(), encoding="utf-8")
    with pytest.raises(SystemExit):
        cli.main([*args[:-1], str(tmp_path / "bad-plan.mp4")])
    assert "invalid production plan" in capsys.readouterr().err
