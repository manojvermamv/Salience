"""The first picture of a finished video, which is all that many people ever see of it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio.accepting import can_be_accepted, in_the_way
from salience.studio.contracts import Check
from salience.studio.finish import assembled, edit_list
from salience.studio.inspect import notes, why_not_ready
from salience.studio.opening import FIRST_PICTURE, what_is_in
from salience.studio.orders import SETTLED_SECONDS
from salience.studio.production import AcceptVideo, VideoSettings
from support.studio_bench import media
from support.studio_clips import H264, ffmpeg, needs_ffmpeg
from support.studio_productions import intent, production
from support.studio_standins import Graphics
from support.studio_whole import make_all
from test_studio_maker import by_name, change, small

pytestmark = needs_ffmpeg

BLURRED = "testsrc2=s=1080x1920,eq=contrast=0.4,gblur=sigma=54,lutyuv=y=16+(val-16)*0.42"  # as the copy behind a whole picture is


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("color=black:s=1080x1920", "black"),
        ("color=black:s=1080x1920,noise=alls=12:all_seed=3", "black"),
        ("color=0x3060a0:s=1080x1920", "empty"),
        ("color=white:s=1080x1920", "empty"),
        (BLURRED, "blurred"),
        ("gradients=s=1080x1920:c0=0x102040:c1=0x4070b0:seed=1", "blurred"),
        ("testsrc2=s=1080x1920", "clear"),
        ("testsrc2=s=1080x1920,gblur=sigma=54", "doubtful"),
        # A small thing on an empty ground is something to look at.
        ("color=0x3060a0:s=1080x1920,drawbox=x=400:y=700:w=260:h=300:c=white:t=fill", "clear"),
    ],
)
async def test_it_is_measured_whether_there_is_anything_to_see(tmp_path: Path, source: str, expected: str) -> None:
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", f"{source},setsar=1", "-frames:v", 3, "-r", 30, *H264, clip)
    assert (await what_is_in(media(), clip, 0.0, tmp_path))[0] == expected


async def finished(folder: Path, opens: str | None = None, prepare: Any = None) -> tuple[Any, Any]:
    """A video whose first shot shows a film from its very beginning on, where something else can stand for a moment."""
    studio, maker, step = await small(folder)
    if prepare is not None:
        prepare(studio.eye)
    step.a_person_decides = True
    await maker.speak(step)
    for shot_id in await maker.shots_to_make(step):
        await maker.shoot(step, shot_id)
    if opens is not None:
        clip = folder / "opens.mp4"
        graph = f"testsrc2=s=854x480:r=30:d=10[all];{opens},scale=854:480,setsar=1[first];[all][first]overlay=enable='lt(n,2)'"
        ffmpeg("-f", "lavfi", "-i", graph, *H264, clip)
        sha256 = await step.bench.files.keep(clip)
        kept = step.store._takes
        first = next(take for take in kept.values() if take.part == "shot:shot-1" and take.state == "ready")
        # That it was found to show what was wanted stays on it. The eye looks at it again, since these are other pictures.
        kept[first.take_id] = first.model_copy(update={"file_sha256": sha256, "start_seconds": 0.0, "pieces": ()})
    await maker.edit(step)
    await maker.inspect(step)
    return maker, step


@pytest.mark.asyncio
async def test_a_video_that_begins_with_something_to_see_asks_nobody(tmp_path: Path) -> None:
    eyes: list[Any] = []
    _, step = await finished(tmp_path, prepare=eyes.append)
    (render,) = await step.store.renders(step.production_id)
    first = by_name(render.checks)[FIRST_PICTURE]
    assert first.status == "pass" and first.by == "ffmpeg"
    assert why_not_ready(await step.video(), render.checks) is None
    assert not any("at once" in order.wanted for order in eyes[0].orders)


@pytest.mark.asyncio
async def test_a_video_that_begins_black_is_not_ready_until_a_person_takes_it_so(tmp_path: Path) -> None:
    maker, step = await finished(tmp_path, "color=black:s=854x480:r=30:d=10")
    (render,) = await step.store.renders(step.production_id)
    video, checks = await step.video(), render.checks
    says = "The video begins with a black picture, and that is the first thing anybody sees of it."
    assert by_name(checks)[FIRST_PICTURE].says.startswith(says)
    assert says in str(why_not_ready(video, checks)) and can_be_accepted(video, checks)
    await change(step, AcceptVideo(file_sha256=render.file_sha256, reason="It fades in, as I want it."))
    at = maker.step(step.production_id, run_job_id="another")
    at.a_person_decides = True
    await maker.edit(at)
    taken = await maker.inspect(at)
    assert why_not_ready(await step.video(), taken.checks) is None
    assert any(says in note for note in notes(await step.video(), taken.checks))


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "status"), [("yes", "pass"), ("no", "fail"), ("neither", "not_checked")])
async def test_only_of_a_doubtful_one_the_eye_is_asked_and_only_once(tmp_path: Path, answer: str, status: str) -> None:
    eyes: list[Any] = []

    def prepare(eye: Any) -> None:
        eyes.append(eye)
        eye.sees = lambda wanted, _: "at once" not in wanted or answer == "yes"
        eye.judges = lambda picture: answer != "neither" or "first-picture" not in str(picture)

    _, step = await finished(tmp_path, "testsrc2=s=1080x1920:r=30:d=10,gblur=sigma=54", prepare)
    (render,) = await step.store.renders(step.production_id)
    assert by_name(render.checks)[FIRST_PICTURE].status == status
    asked = [order for order in eyes[0].orders if "at once" in order.wanted]
    assert len(asked) == 1 and len(asked[0].pictures) == 1
    video = await step.video()
    assert (why_not_ready(video, render.checks) is None) == (status != "fail")
    if status == "not_checked":  # whoever says yes is told
        assert any("first picture" in note for note in notes(video, render.checks))


def test_a_file_from_before_this_was_looked_at_stays_ready() -> None:
    video = production()
    names = {check.name for check in in_the_way(video, [])}
    assert FIRST_PICTURE not in names
    unknown = Check(name=FIRST_PICTURE, status="not_checked", says="Nobody could tell.", by="eye")
    assert FIRST_PICTURE not in {check.name for check in in_the_way(video, [unknown])}


@pytest.mark.asyncio
async def test_a_graphic_that_opens_a_video_has_its_words_from_the_first_picture_on(tmp_path: Path) -> None:
    """They come up one after the other, so its own first picture is an empty ground."""
    stills = intent(requires_subject_motion=False, allow_still_fallback=True)
    settings = VideoSettings(aspect="1:1", music="none")
    studio, maker, step = await small(tmp_path, tools=[Graphics()], intent=stills, settings=settings)
    studio.footage.clips = []
    await make_all(maker, step.production_id)
    assembly = assembled(await step.video(), await step.takes())
    cuts = (await edit_list(step, assembly, tmp_path)).shots
    assert cuts[0].start_seconds == SETTLED_SECONDS and {cut.start_seconds for cut in cuts[1:]} <= {0, SETTLED_SECONDS}
