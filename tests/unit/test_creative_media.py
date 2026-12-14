import shutil
import subprocess

import pytest

from salience.creative.media import C2paTool, MediaEngine, StorageCapacityGuard
from salience.storage.memory import MemoryObjectStore


@pytest.fixture
def ffmpeg_media_engine(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg and ffprobe are required for real media composition")
    return MediaEngine(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe", temporary_root=tmp_path)


def _make_clip(path, *, color, size="64x64"):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s={size}:d=1:r=1",
         "-c:v", "mpeg4", str(path)],
        check=True,
        capture_output=True,
        timeout=15,
    )


def test_compose_concatenates_clips_in_order(tmp_path, ffmpeg_media_engine):
    first = tmp_path / "first red.mp4"
    second = tmp_path / "second's blue.mp4"
    output = tmp_path / "joined.mp4"
    _make_clip(first, color="red")
    _make_clip(second, color="blue")

    result = ffmpeg_media_engine.compose([first, second], output)

    assert result.status == "completed"
    assert ffmpeg_media_engine.inspect(output).properties["duration_seconds"] == pytest.approx(2.0)
    frames = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(output), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True,
        capture_output=True,
        timeout=15,
    ).stdout
    frame_size = 64 * 64 * 3
    assert len(frames) == 2 * frame_size
    assert frames[0] > 200 and frames[2] < 50
    assert frames[frame_size] < 50 and frames[frame_size + 2] > 200


@pytest.mark.parametrize("invalid_clip", [False, True])
def test_compose_rejects_an_incompatible_or_invalid_clip(tmp_path, ffmpeg_media_engine, invalid_clip):
    first = tmp_path / "first.mp4"
    second = tmp_path / "second.mp4"
    output = tmp_path / "joined.mp4"
    _make_clip(first, color="red")
    if invalid_clip:
        second.write_bytes(b"not media")
    else:
        _make_clip(second, color="blue", size="80x64")
    output.write_bytes(b"previous output")

    result = ffmpeg_media_engine.compose([first, second], output)

    assert result.status == "invalid"
    assert result.reason == ("invalid_input_media" if invalid_clip else "incompatible_input_streams")
    assert output.read_bytes() == b"previous output"


@pytest.mark.asyncio
async def test_store_download_reuses_owned_bytes_by_sha256(tmp_path) -> None:
    engine = MediaEngine(
        object_store=MemoryObjectStore(),
        capacity_guard=StorageCapacityGuard(minimum_free_bytes=0),
        ffmpeg_path="missing-ffmpeg",
        ffprobe_path="missing-ffprobe",
        temporary_root=tmp_path,
    )

    first = await engine.store_download(b"fixture-media", media_type="video/mp4")
    second = await engine.store_download(b"fixture-media", media_type="video/mp4")

    assert first.content_hash == second.content_hash
    assert first.storage_key == second.storage_key
    assert first.byte_size == len(b"fixture-media")


def test_inspection_marks_missing_ffprobe_not_run(tmp_path) -> None:
    engine = MediaEngine(
        object_store=MemoryObjectStore(),
        capacity_guard=StorageCapacityGuard(minimum_free_bytes=0),
        ffmpeg_path="missing-ffmpeg",
        ffprobe_path="missing-ffprobe",
        temporary_root=tmp_path,
    )

    result = engine.inspect(tmp_path / "asset.mp4")

    assert (result.status, result.reason) == ("not_run", "ffprobe_unavailable")


def test_caption_rendering_and_c2pa_status_are_explicit(tmp_path) -> None:
    engine = MediaEngine(
        object_store=MemoryObjectStore(),
        capacity_guard=StorageCapacityGuard(minimum_free_bytes=0),
        ffmpeg_path="missing-ffmpeg",
        ffprobe_path="missing-ffprobe",
        temporary_root=tmp_path,
    )

    captions = engine.render_caption_track(
        [{"start_seconds": 0, "end_seconds": 1.2, "text": "Evidence linked."}]
    )
    c2pa = C2paTool().inspect(tmp_path / "asset.mp4")

    assert "WEBVTT" in captions
    assert (c2pa.status, c2pa.reason) == ("not_configured", "c2pa_tool_unconfigured")
