from __future__ import annotations

import asyncio
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from salience.studio.edit.ffmpeg import EditFailed, FileRefused, Media, MediaMissing, find_media, reading
from support.studio_clips import FFMPEG, FFPROBE, alive, ffmpeg, ffprobe, needs_ffmpeg, pretend_program

ODD_NAMES = [
    "-starts with a dash.mp4",
    "100% done %03d.mp4",
    """it's "quoted".mp4""",
    "colon: comma, [bracket]; back\\slash.mp4",
    "🎬 فيديو עברית.mp4",
    "n" * 246 + ".mp4",
]
SMALL = ["-f", "lavfi", "-i", "testsrc2=s=64x64:r=30:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p"]


def real_media() -> Media:
    return Media(Path(str(FFMPEG)), Path(str(FFPROBE)))


def pretend_media(tmp_path: Path, *bodies: str) -> Media:
    program = pretend_program(tmp_path / "ffmpeg", "\n".join(map(textwrap.dedent, bodies)))
    return Media(program, program)


async def pid_from(path: Path) -> int:
    for _ in range(500):
        if path.exists() and path.read_text():
            return int(path.read_text())
        await asyncio.sleep(0.01)
    raise AssertionError("the pretend program did not start")


async def gone(pid: int) -> bool:
    for _ in range(200):
        if not alive(pid):
            return True
        await asyncio.sleep(0.01)
    return False


def names_in(folder: Path) -> list[str]:
    return sorted(entry.name for entry in folder.iterdir())


# --- Finding the programs


def test_finds_both_programs_on_the_given_path(tmp_path: Path) -> None:
    for name in ("ffmpeg", "ffprobe"):
        pretend_program(tmp_path / name, "")

    media = find_media({"PATH": str(tmp_path)})

    assert (media.ffmpeg, media.ffprobe) == (tmp_path / "ffmpeg", tmp_path / "ffprobe")


def test_a_named_program_is_used_before_the_path(tmp_path: Path) -> None:
    for name in ("ffmpeg", "ffprobe", "my-ffmpeg"):
        pretend_program(tmp_path / name, "")

    media = find_media({"PATH": str(tmp_path), "STUDIO_FFMPEG": str(tmp_path / "my-ffmpeg")})

    assert media.ffmpeg == tmp_path / "my-ffmpeg"


@pytest.mark.parametrize("environment", [{"PATH": "/nonexistent"}, {}])
def test_missing_programs_are_named_in_a_sentence(environment: dict[str, str]) -> None:
    with pytest.raises(MediaMissing) as missing:
        find_media(environment)

    assert str(missing.value) == "FFmpeg was not found. Install it, or set STUDIO_FFMPEG to where it is."


def test_a_named_program_that_cannot_run_is_not_replaced_by_another(tmp_path: Path) -> None:
    for name in ("ffmpeg", "ffprobe"):
        pretend_program(tmp_path / name, "")
    (tmp_path / "plain.txt").write_text("not a program")

    with pytest.raises(MediaMissing, match="STUDIO_FFPROBE does not name a program that can be run."):
        find_media({"PATH": str(tmp_path), "STUDIO_FFPROBE": str(tmp_path / "plain.txt")})


# --- Making a file


@needs_ffmpeg
@pytest.mark.asyncio
async def test_makes_a_file_and_leaves_nothing_else(tmp_path: Path) -> None:
    out = tmp_path / "clip.mp4"
    heard: list[float] = []

    ran = await real_media().run([*SMALL, out], hard_seconds=30, on_progress=heard.append)

    assert ffprobe(out, "stream=nb_frames") == ["30"]
    assert ran.frames == 30
    assert names_in(tmp_path) == ["clip.mp4"]
    assert heard == sorted(heard) and heard[-1] == pytest.approx(1.0, abs=0.1)


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize("name", ODD_NAMES)
async def test_any_file_name_works_for_reading_and_writing(tmp_path: Path, name: str) -> None:
    media = real_media()
    first, second = tmp_path / name, tmp_path / "copy" / name
    second.parent.mkdir()

    await media.run([*SMALL, first], hard_seconds=30)
    ran = await media.run([*reading(first), "-c", "copy", second], hard_seconds=30)

    assert first.is_file() and second.is_file()
    assert ran.frames == 30


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_relative_name_that_starts_with_a_dash_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    await real_media().run([*SMALL, Path("-y.mp4")], hard_seconds=30)
    ran = await real_media().run([*reading(Path("-y.mp4")), "-f", "null", "-"], hard_seconds=30)

    assert ran.frames == 30


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_failure_leaves_the_older_file_as_it_was(tmp_path: Path) -> None:
    out = tmp_path / "clip.mp4"
    out.write_bytes(b"older")
    (tmp_path / "bad.mp4").write_text("this is not a video")

    with pytest.raises(EditFailed) as failed:
        await real_media().run([*reading(tmp_path / "bad.mp4"), out], hard_seconds=30)

    assert str(failed.value) == "FFmpeg could not finish this step."
    assert out.read_bytes() == b"older"
    assert names_in(tmp_path) == ["bad.mp4", "clip.mp4"]


@pytest.mark.asyncio
async def test_an_end_without_a_file_is_a_failure(tmp_path: Path) -> None:
    out = tmp_path / "out" / "clip.mp4"
    out.parent.mkdir()

    with pytest.raises(EditFailed, match="made no file"):
        await pretend_media(tmp_path, "print('progress=end')").run(["-i", "x", out], hard_seconds=5)

    assert names_in(out.parent) == []


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_list_that_points_at_other_files_is_not_read_as_a_clip(tmp_path: Path) -> None:
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=64x64:r=30:d=1", "-c:v", "libx264", tmp_path / "private.ts")
    playlist = tmp_path / "clip.mp4"
    playlist.write_text("#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nprivate.ts\n#EXT-X-ENDLIST\n")

    with pytest.raises(EditFailed):
        await real_media().run([*reading(playlist), "-f", "null", "-"], hard_seconds=10)


# --- Hanging, stopping and limits
# Every limit leaves room for starting Python on a busy machine.

HANGS = """
open(os.path.join(os.path.dirname(sys.argv[0]), "pid"), "w").write(str(os.getpid()))
target = sys.argv[-1].removeprefix("file:")
if target != "-": open(target, "w").write("half")
"""


@pytest.mark.asyncio
async def test_a_program_that_says_nothing_is_ended(tmp_path: Path) -> None:
    out = tmp_path / "out" / "clip.mp4"
    out.parent.mkdir()
    media = pretend_media(tmp_path, HANGS, "time.sleep(60)")
    began = time.monotonic()

    with pytest.raises(EditFailed) as failed:
        await media.run(["-i", "x", out], hard_seconds=30, idle_seconds=2.5)

    assert str(failed.value) == "FFmpeg made no progress for 2.5 seconds, so it was stopped."
    assert time.monotonic() - began < 15
    assert await gone(await pid_from(tmp_path / "pid"))
    assert names_in(out.parent) == []


@pytest.mark.asyncio
async def test_repeating_the_same_progress_is_not_progress(tmp_path: Path) -> None:
    # A stuck FFmpeg goes on printing the same numbers, with a speed that keeps changing.
    media = pretend_media(
        tmp_path,
        HANGS,
        """
        for turn in range(600):
            print("frame=12\\nout_time_us=400000\\ntotal_size=100")
            print(f"speed={1 / (turn + 1)}x\\nprogress=continue", flush=True)
            time.sleep(0.05)
        """,
    )

    with pytest.raises(EditFailed, match="made no progress"):
        await media.run(["-i", "x", "-"], hard_seconds=30, idle_seconds=2.5)

    assert await gone(await pid_from(tmp_path / "pid"))


@pytest.mark.asyncio
async def test_slow_work_that_moves_is_left_alone(tmp_path: Path) -> None:
    media = pretend_media(
        tmp_path,
        """
        for turn in range(1, 9):
            print(f"frame={turn}\\nout_time_us={turn * 33333}\\nprogress=continue", flush=True)
            time.sleep(0.4)
        print("progress=end")
        """,
    )

    ran = await media.run(["-i", "x", "-"], hard_seconds=30, idle_seconds=2.5)

    assert ran.frames == 8


@pytest.mark.asyncio
async def test_the_hard_limit_ends_even_work_that_moves(tmp_path: Path) -> None:
    media = pretend_media(
        tmp_path,
        HANGS,
        """
        for turn in range(1, 900):
            print(f"frame={turn}\\nprogress=continue", flush=True)
            time.sleep(0.05)
        """,
    )

    with pytest.raises(EditFailed) as failed:
        await media.run(["-i", "x", "-"], hard_seconds=2.5, idle_seconds=10)

    assert str(failed.value) == "FFmpeg took longer than the 2.5 seconds it was given, so it was stopped."
    assert await gone(await pid_from(tmp_path / "pid"))


@pytest.mark.asyncio
async def test_a_cancel_ends_the_program_and_all_it_started(tmp_path: Path) -> None:
    out = tmp_path / "out" / "clip.mp4"
    out.parent.mkdir()
    media = pretend_media(
        tmp_path,
        """
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open(sys.argv[-1].removeprefix("file:"), "w").write("half")
        open(os.path.join(os.path.dirname(sys.argv[0]), "pid"), "w").write(str(child.pid))
        time.sleep(60)
        """,
    )
    task = asyncio.create_task(media.run(["-i", "x", out], hard_seconds=60))
    child = await pid_from(tmp_path / "pid")

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert await gone(child)
    assert names_in(out.parent) == []


WORKER = """
import asyncio, sys
from pathlib import Path
from salience.studio.edit import ffmpeg

ffmpeg._ALARM_ROOM_SECONDS = 1
program = Path(sys.argv[1])
asyncio.run(ffmpeg.Media(program, program).run(["-i", "x", "-"], hard_seconds=2, idle_seconds=60))
"""


@pytest.mark.asyncio
async def test_the_time_limit_holds_when_the_worker_is_killed(tmp_path: Path) -> None:
    program = pretend_program(tmp_path / "ffmpeg", HANGS + "time.sleep(60)")
    sources = Path(__file__).parents[2] / "src"
    worker = subprocess.Popen([sys.executable, "-c", WORKER, program], env={"PYTHONPATH": str(sources)})
    hung = await pid_from(tmp_path / "pid")

    worker.kill()
    worker.wait()

    assert alive(hung)
    await asyncio.sleep(3)
    assert await gone(hung)


@pytest.mark.asyncio
async def test_a_program_that_is_not_there_is_not_the_files_fault(tmp_path: Path) -> None:
    broken = tmp_path / "broken"
    broken.write_bytes(b"\x00 not a program")
    broken.chmod(0o755)

    for program in (tmp_path / "missing", broken):
        with pytest.raises(EditFailed) as failed:
            await Media(program, program).run(["-i", "x", "-"], hard_seconds=5)
        assert str(failed.value) == "FFmpeg could not be started."
        assert not isinstance(failed.value, FileRefused)


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_failing_listener_ends_the_program(tmp_path: Path) -> None:
    def refuse(_: float) -> None:
        raise LookupError("nobody is listening")

    with pytest.raises(LookupError):
        await real_media().run(
            ["-re", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=30:d=30", tmp_path / "clip.mp4"],
            hard_seconds=30,
            on_progress=refuse,
        )

    assert names_in(tmp_path) == []


# --- The disk, and what the program is told


@pytest.mark.asyncio
async def test_nothing_is_started_on_a_nearly_full_disk(tmp_path: Path) -> None:
    out = tmp_path / "out" / "clip.mp4"
    out.parent.mkdir()
    program = pretend_program(tmp_path / "ffmpeg", HANGS)
    media = Media(program, program, disk_usage=lambda _: (10**12, 10**12 - 60_000_000, 60_000_000))

    with pytest.raises(EditFailed) as failed:
        await media.run(["-i", "x", out], hard_seconds=5)

    assert str(failed.value) == "The disk is nearly full: 0.06 GB is free and 0.2 GB is needed."
    assert not (tmp_path / "pid").exists()
    assert names_in(out.parent) == []


@pytest.mark.asyncio
async def test_a_disk_that_fills_up_on_the_way_is_said_plainly(tmp_path: Path) -> None:
    out = tmp_path / "out" / "clip.mp4"
    out.parent.mkdir()
    media = pretend_media(
        tmp_path,
        HANGS, 'print("Error writing trailer: No space left on device", file=sys.stderr); sys.exit(228)',
    )

    with pytest.raises(EditFailed) as failed:
        await media.run(["-i", "x", out], hard_seconds=5)

    assert str(failed.value) == "The disk is full, so the file could not be finished."
    assert names_in(out.parent) == []


@pytest.mark.asyncio
async def test_the_program_is_not_given_the_workers_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_SERVICE_KEY", "hidden")
    media = pretend_media(tmp_path, "print(' '.join(sorted(os.environ)), file=sys.stderr)")

    ran = await media.run(["-i", "x", "-"], hard_seconds=5)

    given = set(" ".join(ran.said).split())
    assert "PATH" in given
    assert "SOME_SERVICE_KEY" not in given


@pytest.mark.asyncio
async def test_endless_messages_are_not_kept_and_not_trusted(tmp_path: Path) -> None:
    media = pretend_media(tmp_path, "for _ in range(200): print('x' * 100_000, file=sys.stderr)")

    with pytest.raises(EditFailed, match="too much"):
        await media.run(["-i", "x", "-"], hard_seconds=20)


@needs_ffmpeg
@pytest.mark.asyncio
async def test_what_the_filters_report_comes_back(tmp_path: Path) -> None:
    ran = await real_media().run(
        ["-f", "lavfi", "-i", "color=black:s=64x64:r=30:d=1", "-vf", "blackdetect=d=0.1", "-f", "null", "-"],
        hard_seconds=10,
    )

    assert any("black_start:0 " in line for line in ran.said)


@pytest.mark.asyncio
async def test_a_probe_is_limited_too(tmp_path: Path) -> None:
    media = pretend_media(tmp_path, HANGS, "time.sleep(60)")

    with pytest.raises(EditFailed, match="took longer"):
        await media.probe(["-"], hard_seconds=0.5)

    assert await gone(await pid_from(tmp_path / "pid"))


