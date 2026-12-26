"""Moving lettering in a finished video: what is asked for, what is seen, and what happens when no tool can do it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio.contracts import Job
from salience.studio.edit.sound import build_sound
from salience.studio.finish import NOTE
from salience.studio.lettering import DRAWN
from salience.studio.moving import look_of
from salience.studio.production import Line, Render, SetLook, VideoSettings
from support.studio_clips import colour_at, needs_ffmpeg
from support.studio_productions import production
from support.studio_standins import Motion
from support.studio_whole import make_all
from test_studio_maker import by_name, small, why_not_ready

pytestmark = needs_ffmpeg
CAPTIONS_STAY = "The captions show whole lines, and do not light the word that is spoken."
SHORT_ONES_STAY = "The captions show a few words at a time, and do not light the one that is spoken."
HEADLINE_STAYS = "The headline stands still."


async def finished(folder: Path, tool: Motion | None = None, **settings: Any) -> tuple[Any, Any, Render]:
    given = VideoSettings(**{"aspect": "1:1", "music": "none"} | settings)
    studio, maker, step = await small(folder, settings=given, tools=[tool] if tool else [])
    await make_all(maker, step.production_id)
    render = (await step.store.renders(step.production_id))[-1]
    assert why_not_ready(await step.video(), render.checks) is None, render.checks
    return maker, step, render


def notes(render: Render) -> list[str]:
    """What is told of the lettering."""
    says = [check.says for check in render.checks if check.name == NOTE]
    return [one for one in says if one.startswith((CAPTIONS_STAY, SHORT_ONES_STAY, HEADLINE_STAYS))]


async def colours(step: Any, render: Render) -> list[tuple[int, int, int]]:
    """Where the headline is, and where the first caption is."""
    path = await step.kept_file(render.file_sha256)
    return [colour_at(path, 0.5, 0.225, 1.0), colour_at(path, 0.5, 0.525, 1.0)]


@pytest.mark.asyncio
async def test_the_words_and_the_headline_move(tmp_path: Path) -> None:
    tool = Motion()
    _, step, render = await finished(tmp_path, tool)

    captions, headline = tool.orders
    assert (captions.role, captions.look, headline.role) == ("caption", "lit", "headline")
    assert (captions.width, captions.height, captions.fps) == (1080, 1080, 30)
    assert captions.seconds == headline.seconds == pytest.approx(render.seconds)
    said = [word for text in captions.texts for word in text.words]
    script = " ".join(line.text for line in (await step.video()).lines)
    assert [word.text for word in said] == script.split()
    assert all(one.start_ms < other.start_ms for one, other in zip(said, said[1:]))
    assert [text.text for text in headline.texts] == ["Robots that weld"]
    assert headline.look in ("rise", "slide", "grow")
    pink, yellow = await colours(step, render)
    assert pink == pytest.approx((255, 0, 255), abs=16) and yellow == pytest.approx((255, 255, 0), abs=16)
    assert not notes(render) and by_name(render.checks)[DRAWN].status == "pass"


@pytest.mark.asyncio
@pytest.mark.parametrize("titles", ["moving", "still"])
async def test_a_headline_is_heard_when_it_comes_in_with_a_movement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, titles: str
) -> None:
    heard: list[Any] = []

    async def listened(*given: Any, effects: Any, **named: Any) -> Path:
        heard.append([(one.kind, one.at) for one in effects])
        return await build_sound(*given, effects=effects, **named)

    monkeypatch.setattr("salience.studio.edit.master.build_sound", listened)
    await finished(tmp_path, Motion(), titles=titles)
    assert heard == [[("pop", 0.05)] if titles == "moving" else []]


@pytest.mark.asyncio
async def test_without_a_tool_for_it_the_lettering_stands_still_and_the_video_says_so(tmp_path: Path) -> None:
    _, step, render = await finished(tmp_path)

    why = "This installation has no tool that can move lettering."
    assert notes(render) == [f"{CAPTIONS_STAY} {why}", f"{HEADLINE_STAYS} {why}"]
    assert all(colour == pytest.approx((255, 255, 255), abs=16) for colour in await colours(step, render))


@pytest.mark.asyncio
async def test_an_upright_video_has_a_few_large_words_at_a_time(tmp_path: Path) -> None:
    tool = Motion()
    _, step, render = await finished(tmp_path, tool, aspect="9:16", titles="still")
    (captions,) = tool.orders
    script = " ".join(line.text for line in (await step.video()).lines).split()
    assert captions.look == "pop" and [word.text for text in captions.texts for word in text.words] == script
    assert all(2 <= len(text.words) <= 5 for text in captions.texts) and not notes(render)
    assert by_name(render.checks)[DRAWN].status == by_name(render.checks)["captions_match"].status == "pass"
    # Beside the video they stand in whole lines, for a player and for whoever reads them.
    beside = (await step.kept_file(render.captions_sha256)).read_text("utf-8")
    assert beside.count(" --> ") < len(captions.texts)


@pytest.mark.asyncio
async def test_short_captions_that_no_tool_can_move_stand_still_and_the_video_says_so(tmp_path: Path) -> None:
    _, _, render = await finished(tmp_path, aspect="9:16", titles="still")
    assert notes(render) == [f"{SHORT_ONES_STAY} This installation has no tool that can move lettering."]


def test_a_script_without_spaces_keeps_its_usual_captions() -> None:
    video = production(settings=VideoSettings(aspect="9:16"), lines=(), shots=())
    line = Line(line_id="one", shot_id="arm", text="小さなカメラがすべての部品を確認しています。")
    looks = [look_of(video.model_copy(update={"lines": lines}), "caption") for lines in ((), (line,))]
    assert looks == ["pop", "lit"]


async def breaks(order: Any) -> Job:
    return Job(job_id="no", state="failed", reason="The browser did not start.", again="later")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("spoiled", "why"),
    [
        ({"hook": breaks}, "The browser did not start."),
        ({"filters": "colorchannelmixer=aa=0"}, "The tool that moves lettering drew nothing for “"),
        ({"filters": "format=rgb24"}, "The tool that moves lettering made a clip that hides the video."),
        ({"filters": "scale=540:540"}, "The tool that moves lettering made a clip of another size."),
    ],
)
async def test_a_tool_that_does_not_do_it_leaves_the_still_lettering(
    tmp_path: Path, spoiled: dict[str, Any], why: str
) -> None:
    tool = Motion()
    for name, value in spoiled.items():
        setattr(tool, name, value)
    _, step, render = await finished(tmp_path, tool)
    assert len(tool.orders) == 2  # nobody waits for something that can be done without
    captions, headline = notes(render)
    assert captions.startswith(f"{CAPTIONS_STAY} {why}") and headline.startswith(f"{HEADLINE_STAYS} {why}")
    assert all(colour == pytest.approx((255, 255, 255), abs=16) for colour in await colours(step, render))


@pytest.mark.asyncio
async def test_whoever_wants_still_lettering_gets_it_and_nothing_is_said(tmp_path: Path) -> None:
    tool = Motion()
    _, step, render = await finished(tmp_path, tool, captions="lines", titles="still")
    assert not tool.orders and not notes(render)
    assert all(colour == pytest.approx((255, 255, 255), abs=16) for colour in await colours(step, render))


@pytest.mark.asyncio
async def test_one_of_both_can_be_chosen_and_changed_later(tmp_path: Path) -> None:
    tool = Motion()
    maker, step, before = await finished(tmp_path, tool, captions="lines")
    assert [order.role for order in tool.orders] == ["headline"]
    video = await step.video()
    await step.store.change(
        video.production_id, expected_revision=video.revision, changes=[SetLook(captions="words")], changed_by="owner"
    )
    after = await maker.edit(maker.step(step.production_id, run_job_id="run"))
    assert [order.role for order in tool.orders] == ["headline", "caption", "headline"]
    assert after.file_sha256 != before.file_sha256 and after.takes == before.takes


@pytest.mark.asyncio
async def test_a_file_that_nobody_measured_is_only_kept_when_it_was_lettered_the_same_way(tmp_path: Path) -> None:
    """A worker can be killed between making a file and measuring it, and the tool can fail the one time only."""
    tool = Motion()
    maker, step, render = await finished(tmp_path, tool)
    unmeasured = [check for check in render.checks if check.name == NOTE]

    await step.store.render_checked(render.render_id, unmeasured)
    assert (await maker.edit(step)).file_sha256 == render.file_sha256

    await step.store.render_checked(render.render_id, unmeasured)
    tool.hook = breaks
    again = await maker.edit(step)
    assert len(notes(again)) == 2 and by_name(again.checks)[DRAWN].status == "pass"
    assert again.file_sha256 != render.file_sha256
