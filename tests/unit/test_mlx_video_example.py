import importlib.util
import os
import shutil
import sys
from pathlib import Path

import pytest

from salience.creative.media import MediaEngine
from salience.creative.production_plan import build_video_production_plan
from salience.intelligence.video_intent import VideoIntent


def test_mlx_adapter_generates_ordered_motion_clips_and_trims_to_plan(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[2] / "examples" / "render-ltx-mlx.py"
    spec = importlib.util.spec_from_file_location("render_ltx_mlx", script)
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    intent = VideoIntent(
        objective="Explain a craft", visual_style="live_action_style",
        audience="beginners", language="en", region="GB", duration_seconds=35,
        required_actions=("Introduce the craft", "Demonstrate the craft"),
        requires_subject_motion=True, allow_still_fallback=False,
    )
    plan = build_video_production_plan(
        brief_id="brief", brief_version=1, target_profile_key="preview",
        target_profile_version=1, intent=intent,
    )
    calls = []
    monkeypatch.setattr(adapter.subprocess, "run", lambda args, **kwargs: calls.append(args))
    monkeypatch.chdir(tmp_path)
    adapter.render(plan, tmp_path / "final.mp4", tmp_path / "weights", {})
    generate_calls = [args for args in calls if args[:2] == ["ltx-2-mlx", "generate"]]
    assert len(generate_calls) == 2
    for index, args in enumerate(generate_calls):
        assert intent.required_actions[index] in args[args.index("--prompt") + 1]
        assert int(args[args.index("-f") + 1]) == 425
        assert args[args.index("--model") + 1] == str(tmp_path / "weights")
    trim_calls = [args for args in calls if "-t" in args]
    assert [args[args.index("-t") + 1] for args in trim_calls] == ["17.500", "17.500"]
    assert all("0:a:0" in args for args in trim_calls)
    assert calls[-1][-1] == str(tmp_path / "final.mp4")


def test_mlx_adapter_assembles_four_shots_with_real_media_tools(tmp_path, monkeypatch):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("media tools unavailable")

    script = Path(__file__).resolve().parents[2] / "examples" / "render-ltx-mlx.py"
    spec = importlib.util.spec_from_file_location("render_ltx_mlx", script)
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    intent = VideoIntent(
        objective="Show a four-step craft", visual_style="live_action_style",
        audience="beginners", language="en", region="GB", duration_seconds=35,
        required_actions=("Introduce the task", "Prepare the tools", "Do the task", "Show the result"),
        requires_subject_motion=True, allow_still_fallback=False,
    )
    plan = build_video_production_plan(
        brief_id="synthetic", brief_version=1, target_profile_key="preview",
        target_profile_version=1, intent=intent,
    )

    generator = tmp_path / "ltx-2-mlx"
    generator.write_text(f"""#!{sys.executable}
import subprocess
import sys

args = sys.argv
frames = int(args[args.index("-f") + 1])
subprocess.run([
    "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x96:rate=24",
    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", str(frames / 24),
    "-c:v", "mpeg4", "-c:a", "aac", args[args.index("-o") + 1],
], check=True)
""", encoding="utf-8")
    generator.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.chdir(tmp_path)

    output = tmp_path / "synthetic.mp4"
    adapter.render(plan, output, tmp_path / "weights", {})
    media = MediaEngine(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe", temporary_root=tmp_path)
    inspected = media.inspect(output)
    assert inspected.status == "valid"
    assert inspected.properties["duration_seconds"] == pytest.approx(35, abs=0.25)
    assert inspected.properties["audio_codec"] == "aac"
    assert (tmp_path / "shots.ffconcat").read_text().splitlines()[1:] == [
        "file shot-1.mp4", "file shot-2.mp4", "file shot-3.mp4", "file shot-4.mp4",
    ]
