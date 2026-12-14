#!/usr/bin/env python3
"""Local Apple Silicon renderer for Salience's two-argument render contract."""

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from salience.creative.production_plan import VideoProductionPlan, validate_video_production_plan


FPS = 24


def render(
    plan: VideoProductionPlan, output: Path, weights: Path, dialogue: dict[str, str],
    reference: Path | None = None,
) -> None:
    intent = plan.video_intent
    known_shots = {str(shot.sequence) for shot in plan.shots}
    if dialogue.keys() - known_shots:
        raise ValueError("dialogue refers to a shot outside the production plan")

    playlist = Path("shots.ffconcat")
    entries = ["ffconcat version 1.0"]
    for shot in plan.shots:
        duration_ms = shot.end_ms - shot.start_ms
        frames = ((duration_ms * FPS + 7999) // 8000) * 8 + 1
        prompt = [
            f"Objective and continuity context: {intent.objective}",
            f"Visual style: {intent.visual_style}. Audience: {intent.audience}.",
            f"Shot {shot.sequence} must show: {'; '.join(shot.required_actions) or intent.objective}",
            "Show the action in continuous moving footage. Keep recurring people and objects consistent.",
            "Use generic unbranded equipment. No captions, added text, figures or performance claims.",
        ]
        line = dialogue.get(str(shot.sequence))
        if line:
            prompt.append(f"Speak only this approved dialogue in {intent.language} ({intent.region}): {line}")
        else:
            prompt.append("Use natural ambient sound without speech.")
        raw = f"raw-{shot.sequence}.mp4"
        clip = f"shot-{shot.sequence}.mp4"
        command = [
            "ltx-2-mlx", "generate", "--distilled", "--model", str(weights),
            "--prompt", "\n".join(prompt), "-f", str(frames), "--frame-rate", str(FPS),
            "-W", "768", "-H", "448", "-o", raw,
        ]
        if reference is not None:
            command.extend(["--image", str(reference), "0", "0.65"])
        subprocess.run(command, check=True)
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-i", raw,
            "-t", f"{duration_ms / 1000:.3f}", "-map", "0:v:0", "-map", "0:a:0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-ar", "48000", clip,
        ], check=True)
        entries.append(f"file {clip}")
    playlist.write_text("\n".join(entries) + "\n", encoding="utf-8")
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "concat", "-safe", "1",
        "-i", str(playlist), "-c", "copy", "-movflags", "+faststart", str(output),
    ], check=True)


def main() -> None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise SystemExit("This renderer requires an Apple Silicon Mac.")
    if len(sys.argv) != 3:
        raise SystemExit("Usage: render-ltx-mlx.py PLAN.json OUTPUT.mp4")
    try:
        weights = Path(os.environ["SALIENCE_LTX_WEIGHTS"]).expanduser()
        if not weights.is_absolute() or not weights.is_dir():
            raise ValueError("SALIENCE_LTX_WEIGHTS must be an absolute local weights directory")
        dialogue_path = os.environ.get("SALIENCE_LTX_DIALOGUE")
        dialogue = json.loads(Path(dialogue_path).read_text()) if dialogue_path else {}
        if not isinstance(dialogue, dict) or not all(
            isinstance(line, str) and line.strip() for line in dialogue.values()
        ):
            raise ValueError("dialogue must map shot numbers to approved speech")
        reference_path = os.environ.get("SALIENCE_LTX_REFERENCE")
        reference = Path(reference_path).expanduser().resolve(strict=True) if reference_path else None
        os.environ["HF_HUB_OFFLINE"] = "1"
        plan = VideoProductionPlan.model_validate_json(Path(sys.argv[1]).read_bytes())
        validate_video_production_plan(plan)
        render(plan, Path(sys.argv[2]), weights, dialogue, reference)
    except (KeyError, ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Local motion rendering failed: {error}") from error


if __name__ == "__main__":
    main()
