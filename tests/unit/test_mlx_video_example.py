import importlib.util
from pathlib import Path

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
