import shutil
import subprocess

import pytest

from salience.creative.contracts import CreativeCapabilityRequest


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="local media tools unavailable")
async def test_local_provider_renders_timed_distinct_moving_shots(tmp_path):
    from salience.creative.local_storyboard import LocalStoryboardProvider

    provider = LocalStoryboardProvider()
    request = CreativeCapabilityRequest(
        request_key="desk-plant-care", content_program_id="program", brief_id="brief",
        script_id="script", capability="text_to_video", expected_modality="video",
        aspect_ratio="9:16", resolution="720x1280", duration_seconds=3, max_variants=1,
        provider_extension={"shots": [
            {"sequence_no": i + 1, "start_seconds": i, "end_seconds": i + 1,
             "visual_direction": f"Desk Plant Care. Scene {i + 1}.", "camera_direction": camera,
             "narration": narration}
            for i, (camera, narration) in enumerate([
                ("Slow push-in", "Check the soil."), ("Track across", "Look for drainage."),
                ("Pull back", "Match the light to the plant."),
            ])
        ]},
    )
    job = await provider.submit(request)
    await provider.get_status(job.external_job_id)
    await provider.get_status(job.external_job_id)
    video = tmp_path / "render.mp4"
    video.write_bytes(await provider.download(job.external_job_id))
    duration = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video),
    ], text=True)
    assert float(duration) == pytest.approx(3, abs=.05)
    def frame(at):
        return subprocess.check_output([
            "ffmpeg", "-v", "error", "-ss", str(at), "-i", str(video),
            "-frames:v", "1", "-f", "md5", "-",
        ])
    assert len({frame(.1), frame(.7), frame(1.2), frame(2.2)}) == 4
