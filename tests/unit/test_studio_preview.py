"""A first look at a video, and a whole one with pictures and graphics where there is no footage."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import Check, Tool
from salience.studio.edit.editlist import EditList
from salience.studio.edit.ffmpeg import Media
from salience.studio.edit.master import MasterFacts, render_master
from salience.studio.finish import assembled, edit_list, graphics_in
from salience.studio.inspect import notes, why_not_ready
from salience.studio.maker import Maker
from salience.studio.orders import SETTLED_SECONDS
from salience.studio.production import SetLine, SetLook, VideoSettings
from support.studio_bench import bench
from support.studio_clips import ffprobe, needs_ffmpeg
from support.studio_productions import intent
from support.studio_standins import Graphics, Pictures
from support.studio_tools import PAID
from support.studio_whole import CLAIMS, Studio, make_all, moving_clips, wanted
from test_studio_maker import change

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]


async def planned(
    folder: Path, *more: Tool, clips: str = "red green", stills: bool = True, **changes: Any
) -> tuple[Studio, Maker, Step]:
    """A video that is written, planned and spoken, and whose shots are still to be made."""
    (folder / "clips").mkdir(parents=True)
    studio = Studio(moving_clips(folder / "clips", clips) if clips else [])
    studio.more = [*more]
    maker = Maker(bench(folder, studio.tools, claims=CLAIMS))
    goal = intent(requires_subject_motion=not stills, allow_still_fallback=stills)
    fields = {"settings": VideoSettings(aspect="1:1", music="none"), "intent": goal}
    video = await maker.bench.store.create(wanted(**fields | changes))
    step = maker.step(video.production_id, run_job_id="run")
    await maker.write(step)
    await maker.price(step)
    await maker.speak(step)
    return studio, maker, step


def by_name(checks: Sequence[Check]) -> dict[str, Check]:
    return {check.name: check for check in checks}


# --- The preview


async def test_a_preview_is_there_before_any_shot(tmp_path: Path) -> None:
    graphics = Graphics()
    studio, maker, step = await planned(tmp_path, graphics)
    sha256 = await maker.preview(step)
    assert sha256 is not None and await step.store.preview(step.production_id) == sha256
    path = await step.kept_file(sha256)
    width, height, frames = ffprobe(path, "stream=width,height,nb_frames", "-select_streams", "v")
    video = await step.video()
    # Small, with a graphic for each shot that says what is heard over it.
    assert int(width) == int(height) < 600 and len(graphics.orders) == len(video.shots)
    assert {order.words.text for order in graphics.orders} <= {line.text for line in video.lines} | {
        "The plant in Leeds uses twelve arms."
    }
    assert 5 < int(frames) / 30 < 12
    # It says itself what it is.
    assert "Preview, not checked yet" in [card.text for order in studio.titles.orders for card in order.cards]


async def test_a_preview_is_never_the_finished_video(tmp_path: Path) -> None:
    _, maker, step = await planned(tmp_path, Graphics())
    sha256, takes = await maker.preview(step), await step.takes()
    assert await step.store.renders(step.production_id) == ()
    assert not [take for take in takes if take.part.startswith("shot:")]  # its graphics are no takes either
    assert await maker.shots_to_make(step) != ()
    await make_all(maker, step.production_id)
    (render,) = await step.store.renders(step.production_id)
    assert render.file_sha256 != sha256 and not any("Preview" in check.says for check in render.checks)


async def test_a_preview_shows_the_shots_that_are_there(tmp_path: Path) -> None:
    graphics = Graphics()
    _, maker, step = await planned(tmp_path, graphics)
    first, *_ = await maker.shots_to_make(step)
    await maker.shoot(step, first)
    await maker.preview(step)
    assert len(graphics.orders) == len((await step.video()).shots) - 1


async def test_a_preview_has_a_plain_sound_and_the_finished_video_the_one_that_was_wished_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first look is there to see soon what is said over what."""
    sounds: list[str] = []

    async def looked_at(media: Media, edit: EditList, *more: Any, **named: Any) -> MasterFacts:
        sounds.append(edit.sound)
        return await render_master(media, edit, *more, **named)

    monkeypatch.setattr("salience.studio.finish.render_master", looked_at)
    _, maker, step = await planned(tmp_path, Graphics())
    await maker.preview(step)
    await make_all(maker, step.production_id)
    assert sounds == ["plain", "full"]
    await change(step, SetLook(sound="plain"))
    await maker.edit(maker.step(step.production_id, run_job_id="run"))
    assert sounds == ["plain", "full", "plain"]


async def test_without_a_tool_for_graphics_there_is_none(tmp_path: Path) -> None:
    _, maker, step = await planned(tmp_path)
    assert await maker.preview(step) is None and await step.store.preview(step.production_id) is None


async def test_nothing_is_paid_for_a_preview(tmp_path: Path) -> None:
    """Nobody is asked about it, and no plan has it."""
    dear = Graphics("dear-graphic", charge=PAID)
    _, maker, step = await planned(tmp_path, dear)
    assert await maker.preview(step) is None and dear.orders == []


async def test_a_change_forgets_the_preview(tmp_path: Path) -> None:
    _, maker, step = await planned(tmp_path, Graphics())
    await maker.preview(step)
    await step.store.progress(step.production_id, "Making shot 1 of 2.")
    assert await step.store.preview(step.production_id) is not None  # what is being done is no change
    await changed(step)
    assert await step.store.preview(step.production_id) is None


async def changed(step: Step) -> None:
    video = await step.store.get(step.production_id)
    await step.store.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[SetLine(line_id="line-1", text="The arm learned to weld in 40 hours.")],
        changed_by="Ada",
    )


async def test_a_preview_of_what_was_wanted_before_is_not_kept_for_the_new_wish(tmp_path: Path) -> None:
    graphics = Graphics()
    _, maker, step = await planned(tmp_path, graphics)

    async def a_person_changes_it(_: Any) -> None:
        graphics.hook = None
        await changed(step)

    graphics.hook = a_person_changes_it
    step.revision = (await step.video()).revision  # as every step of a run has it
    with pytest.raises(Held, match="was changed while it was being made"):
        await maker.preview(step)
    assert await step.store.preview(step.production_id) is None


async def test_a_graphic_that_cannot_be_drawn_is_trouble_and_nothing_is_kept(tmp_path: Path) -> None:
    graphics = Graphics()
    _, maker, step = await planned(tmp_path, graphics)

    async def breaks(_: Any) -> None:
        raise OSError("disk")

    graphics.hook = breaks
    with pytest.raises((Trouble, RuntimeError)):
        await maker.preview(step)
    assert await step.store.preview(step.production_id) is None


# --- A whole video without any footage


async def test_a_video_of_pictures_and_graphics_is_ready_and_says_what_it_is(tmp_path: Path) -> None:
    pictures = Pictures([])
    studio, maker, step = await planned(tmp_path, pictures, Graphics(), clips="red")
    pictures.clips, studio.footage.clips = studio.footage.clips, []
    await make_all(maker, step.production_id)
    video, takes = await step.video(), await step.takes()
    (render,) = await step.store.renders(step.production_id)
    checks = by_name(render.checks)
    assert why_not_ready(video, render.checks) is None
    used = {assembled(video, takes).takes[f"shot:{shot.shot_id}"].tool_id for shot in video.shots}
    assert used == {"free-pictures", "mac-graphic"}
    # Nothing in it is told or counted as real footage.
    told = " ".join(check.says for check in render.checks)
    assert "is real footage" not in told and "is_filmed" not in checks and "moves_by_itself" not in checks
    said = notes(video, render.checks)
    assert any("made by Free pictures and is no real footage" in one for one in said)
    assert any("made by Graphic and " in one for one in said)
    # A graphic has no source to name, and a picture has.
    assert any("“The clip red” by Ada Example" in line for line in render.credits)


async def test_an_action_that_only_a_graphic_stands_for_is_told(tmp_path: Path) -> None:
    _, maker, step = await planned(tmp_path, Graphics(), clips="")
    await make_all(maker, step.production_id)
    (render,) = await step.store.renders(step.production_id)
    video = await step.video()
    (told,) = [one for one in notes(video, render.checks) if "a graphic stands for it" in one]
    assert all(action in told for action in video.intent.required_actions)


async def test_a_picture_whose_tool_is_gone_is_not_called_footage(tmp_path: Path) -> None:
    pictures = Pictures([])
    studio, maker, step = await planned(tmp_path, pictures, clips="red green")
    pictures.clips, studio.footage.clips = studio.footage.clips, []
    await make_all(maker, step.production_id)
    # The worker was started anew, on a Mac without that tool.
    studio.more = []
    other = Maker(bench(tmp_path, studio.tools, claims=CLAIMS, store=step.store))
    render = await other.inspect(other.step(step.production_id, run_job_id="run"))
    assert not any(check.says == "Every clip is real footage, and not drawn or animated." for check in render.checks)
    assert any("no real footage" in one for one in notes(await step.video(), render.checks))


async def test_a_graphic_with_the_same_words_as_the_one_before_stays_and_does_not_come_up_again(tmp_path: Path) -> None:
    # The shot before the first word shows the first line too.
    opens = VideoSettings(aspect="1:1", music="none", opening="scene")
    _, maker, step = await planned(tmp_path, Graphics(), clips="", settings=opens)
    await make_all(maker, step.production_id)
    assembly = assembled(await step.video(), await step.takes())
    said = [graphic.words for graphic in graphics_in(step, assembly)]
    again = [False, *(one == before for before, one in pairwise(said))]
    assert len(said) == len(assembly.video.shots) and True in again and False in again[1:]
    cuts = (await edit_list(step, assembly, tmp_path)).shots
    # Nor does the video open on the empty ground on which the first one comes up.
    assert [cut.start_seconds for cut in cuts] == [SETTLED_SECONDS if one or not at else 0 for at, one in enumerate(again)]
