"""Render a structured plan with an operator-selected local executable."""

import hashlib
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile

from salience.creative.media import MediaEngine
from salience.creative.production_plan import VideoProductionPlan, validate_video_production_plan
from salience.creative.production_review import plan_digest


def render_local_video(
    plan_path: Path, renderer: Path, output: Path, *, timeout_seconds: int,
) -> dict[str, object]:
    if timeout_seconds <= 0:
        raise ValueError("render timeout must be positive")
    if output.suffix.lower() != ".mp4":
        raise ValueError("render output must end in .mp4")
    if output.exists() or output.is_symlink():
        raise ValueError("render output already exists")

    plan_bytes = plan_path.read_bytes()
    plan = VideoProductionPlan.model_validate_json(plan_bytes)
    validate_video_production_plan(plan)
    renderer = renderer.resolve(strict=True)
    media = MediaEngine(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe", temporary_root=output.parent)

    with tempfile.TemporaryDirectory(prefix=".salience-render-", dir=output.parent) as directory:
        staging = Path(directory).resolve()
        staged_plan = staging / "plan.json"
        staged_plan.write_bytes(plan_bytes)
        candidate = staging / "candidate.mp4"
        with subprocess.Popen(
            [str(renderer), str(staged_plan), str(candidate)],
            cwd=staging, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            start_new_session=True,
        ) as process:
            try:
                if process.wait(timeout=timeout_seconds) != 0:
                    raise ValueError(f"local renderer exited with status {process.returncode}")
            except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if isinstance(error, KeyboardInterrupt):
                    raise
                raise ValueError("local renderer timed out") from error

        if not candidate.is_file() or candidate.is_symlink():
            raise ValueError("local renderer must create an MP4 file at the supplied path")
        try:
            inspection = media.inspect(candidate)
        except subprocess.TimeoutExpired as error:
            raise ValueError("candidate media inspection timed out") from error
        if inspection.status != "valid":
            raise ValueError(f"candidate media inspection failed: {inspection.reason}")
        properties = inspection.properties
        container = str(properties["container"]).split(",")
        duration = properties["duration_seconds"]
        if "mp4" not in container or not properties["video_codec"] or not properties["audio_codec"]:
            raise ValueError("candidate must contain MP4 video and audio")
        if not isinstance(duration, float) or not math.isfinite(duration) or abs(
            duration - plan.video_intent.duration_seconds
        ) > 0.25:
            raise ValueError("candidate duration differs from the production plan")
        with candidate.open("rb") as handle:
            asset_sha256 = hashlib.file_digest(handle, "sha256").hexdigest()
        os.link(candidate, output)

    return {
        "status": "review_pending",
        "output": str(output),
        "plan_sha256": plan_digest(plan),
        "asset_sha256": asset_sha256,
        "required_review_checks": list(plan.review_requirements),
        "media": dict(properties),
    }
