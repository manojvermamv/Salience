"""What the eye is shown of a finished file, and a person who takes a finished file as it is."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio.accepting import TAKEN, can_be_accepted, required, what_was_taken, why_not_acceptable
from salience.studio.contracts import Check
from salience.studio.edit.measure import pictures
from salience.studio.inspect import notes, why_not_ready
from salience.studio.lettering import grey, opened
from salience.studio.production import AcceptVideo, ChooseTake, RedoShot, SetLook, SetShot, VideoSettings
from support.studio_bench import media
from support.studio_clips import H264, ffmpeg, ffprobe, needs_ffmpeg
from support.studio_whole import make_all, wanted
from test_studio_maker import by_name, change, looks_otherwise, small

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]
NOT_SEEN = "This is not clearly seen in it: Shot 1 (A robot arm welds a car door)."


async def test_a_picture_can_be_a_part_of_the_frame(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    boxes = "drawbox=0:200:360:240:white:fill"
    ffmpeg("-f", "lavfi", "-i", f"color=black:s=360x640:r=30:d=2,{boxes}", *H264, clip)
    (whole,) = await pictures(media(), clip, [1.0], tmp_path / "whole")
    (part,) = await pictures(media(), clip, [1.0], tmp_path / "part", part=(0, 200, 360, 240))
    small = "[0:V:0]scale=8:8:flags=area,format=gray"
    dark = [min(await grey(media(), opened(one), small, tmp_path)) for one in (whole, part)]
    assert dark[0] < 20 and dark[1] > 230


async def test_the_eye_is_shown_the_sharp_part_of_a_shot_that_is_framed_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks_otherwise(monkeypatch)
    studio, maker, step = await small(tmp_path, settings=VideoSettings(aspect="9:16", music="none"))
    at = maker.step(step.production_id, run_job_id="run")
    await maker.speak(at)
    for shot_id in await maker.shots_to_make(at):
        await maker.shoot(at, shot_id)
    # The first shot is shown whole over a dark copy of itself, and the second one fills the frame.
    first = next(take for take in await at.takes() if take.part == "shot:shot-1")
    whole = tuple(piece.model_copy(update={"framing": "whole"}) for piece in first.stretches)
    at.store._takes[first.take_id] = first.model_copy(update={"pieces": whole})  # type: ignore[attr-defined]
    await maker.edit(at)
    shapes: dict[str, set[float]] = {}
    greys: list[bytes] = []

    async def looks(order: Any) -> None:
        picture = order.pictures[0].path
        wide, high = ffprobe(picture, "stream=width,height")
        shapes.setdefault(picture.parent.parent.name, set()).add(round(int(wide) / int(high), 1))
        if picture.parent.parent.name.startswith("shot-1"):
            greys.append(await grey(media(), opened(picture), "[0:V:0]scale=1:16:flags=area,format=gray", tmp_path))

    studio.eye.hook = looks
    await maker.inspect(at)
    assert shapes == {"shot-1": {1.8}, "shot-2": {0.6}}
    # There is no dark band of the copy at its edges: what is first and last is as bright as the pattern is.
    assert greys and all(min(one) > 40 for one in greys)


async def refused(folder: Path, patch: pytest.MonkeyPatch) -> tuple[Any, Any, Any, str]:
    """A finished video in which the eye does not find the first shot, as it was put together otherwise than judged."""
    looks_otherwise(patch)
    studio, maker, step = await small(folder)
    step.a_person_decides = True
    studio.eye.sees = lambda wanted, picture: (
        "robot" not in wanted or not picture.parent.parent.name.startswith("shot-")
    )
    await make_all(maker, step.production_id)
    render = (await step.store.renders(step.production_id))[-1]
    assert NOT_SEEN in str(why_not_ready(await step.video(), render.checks))
    return studio, maker, step, render.file_sha256


async def accepted(step: Any, sha256: str) -> Any:
    await change(step, AcceptVideo(file_sha256=sha256, reason="I see them at their work."))


async def run_again(maker: Any, step: Any, decides: bool = True) -> Any:
    at = maker.step(step.production_id, run_job_id="another")
    at.a_person_decides = decides
    await maker.speak(at)
    assert await maker.shots_to_make(at) == ()
    await maker.find_music(at)
    await maker.edit(at)
    return await maker.inspect(at)


async def test_a_person_takes_the_very_file_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    studio, maker, step, sha256 = await refused(tmp_path, monkeypatch)
    await accepted(step, sha256)
    looked, heard = len(studio.eye.orders), len(studio.ear.orders)
    render = await run_again(maker, step)
    video = await step.video()
    assert (render.file_sha256, render.revision) == (sha256, video.revision)
    assert why_not_ready(video, render.checks) is None
    # Nothing is looked at or listened to again.
    assert (len(studio.eye.orders), len(studio.ear.orders)) == (looked, heard)
    told = " ".join(notes(video, render.checks))
    assert NOT_SEEN in told and "A person looked at this file and took it as it is: “I see them at their work.”" in told
    assert "Have it made again" not in told
    # What the eye had said stays on the record.
    assert by_name(render.checks)["shots_show_it"].status == "fail"


async def test_it_counts_for_no_other_file_and_not_without_a_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, maker, step, sha256 = await refused(tmp_path, monkeypatch)
    await accepted(step, "f" * 64)
    render = await run_again(maker, step)
    assert NOT_SEEN in str(why_not_ready(await step.video(), render.checks))
    await accepted(step, sha256)
    render = await run_again(maker, step, decides=False)
    assert NOT_SEEN in str(why_not_ready(await step.video(), render.checks))
    # Nor after the video was changed.
    await accepted(step, sha256)
    await change(step, RedoShot(shot_id="shot-2"))
    at = maker.step(step.production_id, run_job_id="another")
    at.a_person_decides = True
    await make_all_of(maker, at)
    render = (await step.store.renders(step.production_id))[-1]
    assert render.file_sha256 != sha256 and why_not_ready(await step.video(), render.checks) is not None


async def make_all_of(maker: Any, at: Any) -> None:
    await maker.speak(at)
    for shot_id in await maker.shots_to_make(at):
        await maker.shoot(at, shot_id)
    await maker.edit(at)
    await maker.inspect(at)


def found(**failed: str) -> list[Check]:
    names = ("plays", "exact_length", "nobody_is_harmed", "shots_show_it", "continuity", "audio_and_language", "rights")
    names = (*names, "action_coverage", "actions_in_order", "subject_motion", "no_still_fallback", "is_filmed")
    return [
        Check.model_validate({"name": name, "status": failed.get(name, "pass"), "says": f"About {name}.", "by": "eye"})
        for name in names
    ]


@pytest.mark.parametrize(
    ("failed", "may"),
    [
        ({"shots_show_it": "fail"}, True),
        ({"shots_show_it": "not_checked", "is_filmed": "not_checked"}, True),
        ({"action_coverage": "fail", "actions_in_order": "fail", "shots_show_it": "fail"}, True),
        ({"shots_show_it": "fail", "nobody_is_harmed": "fail"}, False),
        ({"shots_show_it": "fail", "nobody_is_harmed": "not_checked"}, False),
        ({"shots_show_it": "fail", "plays": "fail"}, False),
        ({"shots_show_it": "fail", "exact_length": "fail"}, False),
        ({"shots_show_it": "fail", "audio_and_language": "fail"}, False),
        ({"shots_show_it": "fail", "rights": "not_checked"}, False),
        ({"shots_show_it": "fail", "subject_motion": "fail"}, False),
        ({"nobody_is_harmed": "fail"}, False),
        ({}, False),  # it is ready, so there is nothing to take
    ],
)
async def test_only_what_the_eye_did_not_find_can_be_taken(failed: dict[str, str], may: bool) -> None:
    video = wanted()
    assert can_be_accepted(video, found(**failed)) is may
    assert (why_not_acceptable(video, found(**failed)) is None) is may


async def test_how_the_words_were_heard_is_said_for_a_person(tmp_path: Path) -> None:
    studio, maker, step = await small(tmp_path)
    studio.ear.hears = studio.ear.hears.replace("well news", "world muse").replace("leeds", "leads")
    await make_all(maker, step.production_id)
    render = (await step.store.renders(step.production_id))[-1]
    says = by_name(render.checks)["speech_is_the_script"].says
    assert says.startswith("Every line is heard as it is written. The tool that listened wrote 3 of its ")
    assert "in another way, such as “weld” as “world”. That is usual for names." in says and "%" not in says


async def test_a_resume_shows_the_eye_no_picture_of_the_same_file_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    studio, maker, step, sha256 = await refused(tmp_path, monkeypatch)
    looked = len(studio.eye.orders)
    render = await run_again(maker, step)
    assert render.file_sha256 == sha256 and len(studio.eye.orders) == looked


async def test_an_accept_does_not_come_back_after_a_change_that_ends_in_the_same_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    studio, maker, step, sha256 = await refused(tmp_path, monkeypatch)
    await accepted(step, sha256)
    render = await run_again(maker, step)
    assert why_not_ready(await step.video(), render.checks) is None
    # Another wish for the second shot, with the very clip that it had.
    await change(step, SetShot(shot_id="shot-2", wanted="A cat sleeps on a sofa"))
    await change(step, ChooseTake(take_id=render.takes["shot:shot-2"]))
    studio.eye.sees = lambda wanted, picture: (
        not {"robot", "cat"} & set(wanted.split()) or not picture.parent.parent.name.startswith("shot-")
    )
    for _ in range(2):  # the first look at it, and a resume
        render = await run_again(maker, step)
        assert render.file_sha256 == sha256
        assert "Shot 2 (A cat sleeps on a sofa)" in str(why_not_ready(await step.video(), render.checks))
        assert "took it as it is" not in " ".join(notes(await step.video(), render.checks))


async def test_a_clip_that_was_judged_for_another_wish_is_judged_for_this_one(tmp_path: Path) -> None:
    """A person says that a shot shows a cat, and then takes the clip that it had."""
    studio, maker, step = await small(tmp_path)
    await make_all(maker, step.production_id)
    render = (await step.store.renders(step.production_id))[-1]
    await change(step, SetShot(shot_id="shot-2", wanted="A cat sleeps on a sofa"))
    await change(step, ChooseTake(take_id=render.takes["shot:shot-2"]))
    studio.eye.sees = lambda wanted, _: "cat" not in wanted
    render = await run_again(maker, step)
    assert "Shot 2 (A cat sleeps on a sofa)" in str(why_not_ready(await step.video(), render.checks))


async def test_footage_that_a_person_chose_is_looked_at_again_in_another_shape(tmp_path: Path) -> None:
    """The clip stays, but what was judged is what the old shape showed of it."""
    studio, maker, step = await small(tmp_path)
    await make_all(maker, step.production_id)
    render = (await step.store.renders(step.production_id))[-1]
    await change(step, ChooseTake(take_id=render.takes["shot:shot-1"]), SetLook(aspect="9:16"))
    studio.eye.sees = lambda _, picture: not picture.parent.parent.name.startswith("shot-1")
    again = await run_again_from_here(maker, step)
    assert again.takes["shot:shot-1"] == render.takes["shot:shot-1"]
    why = str(why_not_ready(await step.video(), again.checks))
    assert "Shot 1 (" in why and "Shot 2 (" not in why  # the second one was made and judged for this shape


async def test_a_preview_cannot_be_taken_as_the_video(tmp_path: Path) -> None:
    studio, maker, step = await small(tmp_path)
    await maker.speak(step)
    await step.store.keep_preview(step.production_id, (await step.video()).revision, "e" * 64)
    await accepted(step, "e" * 64)
    render = await run_again_from_here(maker, step)
    assert render.file_sha256 != "e" * 64 and why_not_ready(await step.video(), ()) is not None
    assert "took it as it is" not in " ".join(notes(await step.video(), render.checks))


async def run_again_from_here(maker: Any, step: Any) -> Any:
    at = maker.step(step.production_id, run_job_id="another")
    at.a_person_decides = True
    await make_all_of(maker, at)
    return (await step.store.renders(step.production_id))[-1]


async def test_whether_somebody_looks_the_same_is_for_a_person_to_say_too(tmp_path: Path) -> None:
    _, _, step = await small(tmp_path)
    video = await step.video()

    def found(**status: str) -> list[Check]:
        names = ("plays", "exact_length", "nobody_is_harmed", "shots_show_it", *required(video), *_PARTS)
        says = {"same_characters": "Maya does not look the same in every shot.", "not_black": "It is black."}
        checks = {name: Check(name=name, status="pass", says="Good.", by="eye") for name in names}
        for name, value in status.items():
            checks[name] = Check.model_validate({"name": name, "status": value, "says": says.get(name, "No."), "by": "eye"})
        parts = [checks[name] for name in _PARTS if checks[name].status != "pass"]
        if parts and "continuity" in checks:
            whole = " ".join(one.says for one in parts)
            checks["continuity"] = Check(name="continuity", status="fail", says=whole, by="studio")
        return list(checks.values())

    assert can_be_accepted(video, found(same_characters="fail"))
    assert can_be_accepted(video, found(same_characters="fail", shots_show_it="fail"))
    assert not can_be_accepted(video, found(same_characters="fail", not_black="fail"))
    assert not can_be_accepted(video, found(same_characters="fail", nobody_is_harmed="not_checked"))
    taken = Check(name=TAKEN, status="not_checked", says="A person took it.", by="owner")
    checks = [*found(same_characters="fail"), taken]
    assert why_not_ready(video, checks) is None
    assert what_was_taken(checks) == "Maya does not look the same in every shot. A person took it."


_PARTS = ("clean_joins", "not_black", "same_characters")
