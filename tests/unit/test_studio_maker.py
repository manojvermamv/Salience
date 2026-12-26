"""The maker from a brief to a finished file, with real FFmpeg and stand-in tools."""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from salience.studio.edit.ffmpeg import EditFailed
from salience.workflows import video_steps
from salience.workflows.video_steps import picture_for
from salience.studio import inspect as inspecting
from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import Character, Check, Job, MadeFile, Source
from salience.studio.edit.editlist import Frame
from salience.studio.finish import assembled
from salience.studio.inspect import inspect, notes, why_not_ready
from salience.studio.shoot import may_be_taken
from salience.studio.lettering import Shown, drawn_in, letter
from salience.studio.maker import Maker
from salience.studio.production import (
    MUSIC,
    ChangeRefused,
    ChooseTake,
    ConfirmCharacters,
    ConfirmWords,
    MoveShot,
    RedoShot,
    Render,
    SetLine,
    SetLook,
    SetMusic,
    SetShot,
    Shot,
    Take,
    VideoSettings,
)
from salience.studio.pulse import Pulse
from salience.studio.rights import credits_of, why_not_usable
from salience.studio.writing import ScriptClaim
from support.studio_bench import bench
from support.studio_clips import colour_at, ffmpeg, ffprobe, needs_ffmpeg, png
from support.studio_productions import intent, production, take
from support.studio_standins import READ_AT, says_no
from support.studio_whole import CLAIMS, HEARD, SCRIPT, Studio, make_all, moving_clips, wanted

pytestmark = needs_ffmpeg


class World:
    """One finished video. Square, since that is half the pixels of an upright one."""

    def __init__(self, folder: Path) -> None:
        (folder / "clips").mkdir()
        self.studio = Studio(moving_clips(folder / "clips"))
        self.maker = Maker(bench(folder, self.studio.tools, claims=CLAIMS))
        self.production_id = ""

    async def make(self) -> None:
        store = self.maker.bench.store
        self.production_id = (await store.create(wanted(settings=VideoSettings(aspect="1:1")))).production_id
        await self.maker.write(self.step)
        await self.maker.price(self.step)
        await make_all(self.maker, self.production_id)

    @property
    def step(self) -> Step:
        return self.maker.step(self.production_id, run_job_id="run")

    async def change(self, *changes: Any) -> None:
        video = await self.step.video()
        await self.step.store.change(
            video.production_id, expected_revision=video.revision, changes=changes, changed_by="owner"
        )

    async def render(self) -> Render:
        return (await self.step.store.renders(self.production_id))[-1]

    def forget(self) -> None:
        """Forget what the eye said, which is kept so that it is never asked twice."""
        shutil.rmtree(self.maker.bench.folder / "seen", ignore_errors=True)

    def cuts(self) -> dict[str, float]:
        folder = self.maker.bench.folder / "cuts"
        return {path.name: path.stat().st_mtime for path in folder.glob("*.mp4")}


@pytest.fixture(scope="module")
def finished(tmp_path_factory: pytest.TempPathFactory) -> World:
    world = World(tmp_path_factory.mktemp("studio"))
    asyncio.run(world.make())
    return world


def by_name(checks: Any) -> dict[str, Check]:
    return {check.name: check for check in checks}


def test_a_brief_ends_in_a_real_checked_file(finished: World) -> None:
    async def look() -> None:
        video, render = await finished.step.video(), await finished.render()
        path = await finished.step.kept_file(render.file_sha256)
        width, height, frames = ffprobe(path, "stream=width,height,nb_frames", "-select_streams", "v")
        places = assembled(video, await finished.step.takes()).laid.places
        assert (width, height, int(frames) / 30) == ("1080", "1080", render.seconds)
        # It ends soon after its last word, though the goal allows 12 seconds.
        assert render.seconds == places.seconds < 12 and places.lines[-1].end_ms / 1000 < render.seconds
        assert render.revision == video.revision
        failing = [check for check in render.checks if check.status != "pass"]
        assert failing == [] and why_not_ready(video, render.checks) is None
        assert set(render.takes) == {"shot:shot-1", "shot:shot-2", "line:line-1", "line:line-2", MUSIC}

    asyncio.run(look())


def test_each_thing_the_goal_requires_has_a_finding_with_evidence(finished: World) -> None:
    render = asyncio.run(finished.render())
    checks = by_name(render.checks)
    assert render.captions_sha256 is not None
    captions = finished.maker.bench.files.path(render.captions_sha256).read_text("utf-8").count(" --> ")
    required = "action_coverage subject_motion no_still_fallback continuity audio_and_language rights".split()
    assert [checks[name].status for name in required] == ["pass"] * 6
    assert checks["action_coverage"].says == "Every required action is seen in it, in order."
    assert "LUFS" in checks["audio_and_language"].says and "measured as 40.0%" in checks["subject_motion"].says
    assert checks["same_characters"].says == "This video has no cast that has to look the same."
    # Everything that the design names is looked at.
    assert {
        "plays", "exact_length", "loudness", "not_black", "clean_joins", "has_speech", "actions_in_order",
        "moves_by_itself", "clips_are_not_still", "nobody_is_harmed", "same_characters", "speech_is_the_script",
        "captions_match", "rights_known", "music", "shots_show_it", "first_picture", "no_foreign_lettering",
        "is_filmed", "lettering_is_drawn",
    } <= checks.keys()  # fmt: skip
    # The captions are claimed for what was measured, and not for what nobody read.
    assert checks["captions_match"].says == (
        "The captions were made from the words of the script. Lettering was measured in the picture in the middle of "
        f"its time, for each of {captions + 1} pieces."
    )


def test_captions_and_credits_stand_beside_the_video(finished: World) -> None:
    async def look() -> None:
        render = await finished.render()
        assert render.captions_sha256 is not None
        captions = (await finished.step.kept_file(render.captions_sha256)).read_text("utf-8")
        assert captions.startswith("WEBVTT") and "This arm learned to\nweld in 40 hours." in captions
        licence = "https://creativecommons.org/licenses/by/4.0/"
        assert render.credits == (
            f"Shot 1: “The clip red” by Ada Example. Licence: CC BY, {licence}. "
            "Source: https://footage.example/red. It was cut to fit this video.",
            f"Shot 2: “The clip green” by Ada Example. Licence: CC BY, {licence}. "
            "Source: https://footage.example/green. It was cut to fit this video.",
            f"Music: “A calm tune” by Bo Example. Licence: CC BY, {licence}. "
            "Source: https://tunes.example/tune. It was cut to fit this video.",
            "Speech: made with Stand-in voice.",
        )

    asyncio.run(look())


def test_the_finished_file_gives_a_picture_of_its_first_shot(finished: World, monkeypatch: pytest.MonkeyPatch) -> None:
    async def look() -> None:
        render = await finished.render()
        sha256 = await picture_for(finished.step, render)
        assert sha256 is not None and sha256 == await picture_for(finished.step, render)
        path = await finished.step.kept_file(sha256)
        assert path.read_bytes()[:3] == b"\xff\xd8\xff" and ffprobe(path, "stream=width,height") == ["1080", "1080"]

        # A video is finished all the same without one, whatever goes wrong.
        for error in (EditFailed("The disk is full."), ValueError("x"), RuntimeError("x"), KeyError("x")):

            async def broken(*_: Any, fault: Exception = error, **__: Any) -> None:
                raise fault

            monkeypatch.setattr(video_steps, "still_of", broken)
            assert await picture_for(finished.step, render) is None

    asyncio.run(look())


def test_a_claim_that_fell_while_the_video_was_made_is_seen_by_its_last_check(finished: World) -> None:
    async def look() -> None:
        given = finished.maker.bench.claims
        before = await given.under(await finished.step.video())
        (first, claim), *_ = before.items()

        async def under(_: Any) -> Any:
            return {**before, first: {**claim, "verification_status": "rejected"}}

        given.under = under  # type: ignore[method-assign]
        try:
            with pytest.raises(Held, match="that is final"):
                await inspect(finished.step)
        finally:
            del given.under  # type: ignore[attr-defined]

    asyncio.run(look())


def test_making_it_again_makes_nothing_and_leaves_nothing_behind(finished: World) -> None:
    async def again() -> None:
        before, takes = await finished.render(), await finished.step.takes()
        asked = [len(tool.orders) for tool in (finished.studio.eye, finished.studio.voice)]
        await make_all(finished.maker, finished.production_id)
        # Nothing was looked at or spoken again.
        assert asked == [len(tool.orders) for tool in (finished.studio.eye, finished.studio.voice)]
        assert await finished.step.takes() == takes
        assert len(await finished.step.store.renders(finished.production_id)) == 1
        assert (await finished.render()).file_sha256 == before.file_sha256
        work = finished.maker.bench.folder
        assert list((work / "scratch").iterdir()) == [] and list((work / "takes").iterdir()) == []

    asyncio.run(again())


# --- What inspection finds, each on the same finished file


def looks_otherwise(patch: pytest.MonkeyPatch) -> None:
    """As when the finished file shows other pictures than were judged in the clips, so that the eye looks at them."""

    async def is_another(*_: Any) -> bool:
        return False

    patch.setattr(inspecting, "_is_as_judged", is_another)


Spoil = Callable[[World, pytest.MonkeyPatch], None]


def _hears_other_words(world: World, patch: pytest.MonkeyPatch) -> None:
    patch.setattr(world.studio.ear, "hears", "something else entirely is said here")


def _hears_another_number(world: World, patch: pytest.MonkeyPatch) -> None:
    patch.setattr(world.studio.ear, "hears", world.studio.ear.hears.replace("forty", "fourteen"))


def _sees_nothing(world: World, patch: pytest.MonkeyPatch) -> None:
    looks_otherwise(patch)
    patch.setattr(world.studio.eye, "sees", lambda *_: False)


def _hears_nothing_usable(world: World, patch: pytest.MonkeyPatch) -> None:
    patch.setattr(world.studio.ear, "hears", 5)


def _sees_one_action_only(world: World, patch: pytest.MonkeyPatch) -> None:
    looks_otherwise(patch)
    patch.setattr(world.studio.eye, "sees", lambda wanted, _: "person" not in wanted)


def _judges_no_picture(world: World, patch: pytest.MonkeyPatch) -> None:
    looks_otherwise(patch)
    patch.setattr(world.studio.eye, "judges", lambda _: False)


@pytest.mark.parametrize(
    ("spoil", "check", "requirement", "status", "says"),
    [
        (_hears_other_words, "speech_is_the_script", "audio_and_language", "fail", "is heard as “something else"),
        (_hears_nothing_usable, "speech_is_the_script", "audio_and_language", "not_checked", "could not be written"),
        (
            _hears_another_number,
            "speech_is_the_script",
            "audio_and_language",
            "fail",
            "“in 40” is heard as “in 14”: another number",
        ),
        (_sees_nothing, "shots_show_it", "action_coverage", "fail", "A robot arm welds a car door"),
        (_judges_no_picture, "actions_in_order", "action_coverage", "not_checked", "could not be told"),
        (_sees_one_action_only, "actions_in_order", "action_coverage", "fail", "A person checks the weld"),
    ],
)
def test_one_thing_that_is_wrong_or_unchecked_keeps_it_from_being_ready(
    finished: World, monkeypatch: pytest.MonkeyPatch, spoil: Spoil, check: str, requirement: str, status: str, says: str
) -> None:
    spoil(finished, monkeypatch)
    finished.forget()

    async def look() -> None:
        checks = by_name((await finished.maker.inspect(finished.step)).checks)
        assert (checks[check].status, checks[requirement].status) == (status, status)
        assert says in checks[requirement].says
        why = why_not_ready(await finished.step.video(), checks.values())
        assert why is not None and why.startswith("The video is not ready. ") and says in why

    asyncio.run(look())
    monkeypatch.undo()
    finished.forget()
    asyncio.run(finished.maker.inspect(finished.step))


def test_harm_in_the_finished_file_keeps_it_from_being_ready(
    finished: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(finished.studio.eye, "harm", lambda _: "seen")
    looks_otherwise(monkeypatch)
    finished.forget()

    async def look() -> None:
        checks = by_name((await finished.maker.inspect(finished.step)).checks)
        assert checks["nobody_is_harmed"].status == "fail"
        assert "may show someone being hurt" in str(why_not_ready(await finished.step.video(), checks.values()))

    asyncio.run(look())
    monkeypatch.undo()
    finished.forget()
    asyncio.run(finished.maker.inspect(finished.step))


@pytest.mark.asyncio
async def test_a_clip_that_a_person_took_does_not_stop_the_video_and_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    studio, maker, step = await small(tmp_path)
    step.a_person_decides = True
    studio.eye.harm = lambda _: "unclear"
    for number in (1, 2):
        with pytest.raises(Held, match="Look at it, then take it"):
            await maker.shoot(step, f"shot-{number}")
        takes = [one for one in await step.takes() if one.part == f"shot:shot-{number}" and one.state == "refused"]
        offered = may_be_taken(await step.video(), takes)
        assert offered and {one["shot"] for one in offered} == {number}
        take = next(one for one in takes if one.take_id == offered[-1]["take_id"])
        await change(step, ChooseTake(take_id=take.take_id))
    assert may_be_taken(await step.video(), await step.takes()) == []
    await make_all(maker, step.production_id)
    video, checks = await step.video(), (await maker.inspect(step)).checks
    assert why_not_ready(video, checks) is None
    says = "It could not be ruled out that someone is hurt in shot 1. A person looked at that clip and took it."
    assert says in notes(video, checks)
    # What is clearly seen is no question for anyone.
    looks_otherwise(monkeypatch)
    studio.eye.harm = lambda _: "seen"
    shutil.rmtree(maker.bench.folder / "seen")
    assert "may show someone being hurt" in str(why_not_ready(video, (await maker.inspect(step)).checks))


def test_what_was_judged_in_the_clips_is_not_judged_again(finished: World) -> None:
    async def look() -> None:
        finished.forget()
        asked = len(finished.studio.eye.orders)
        render = await finished.maker.inspect(finished.step)
        assert why_not_ready(await finished.step.video(), render.checks) is None
        assert by_name(render.checks)["shots_show_it"].status == "pass" and len(finished.studio.eye.orders) == asked

    asyncio.run(look())


@pytest.mark.parametrize("what", ["nothing", "harm", "another thing"])
def test_the_eye_looks_where_the_finished_file_shows_something_else(
    finished: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, what: str
) -> None:
    """As by a fault in the edit: the second shot is covered in the finished file, and the first one is as it was."""
    eye = finished.studio.eye
    if what == "harm":
        monkeypatch.setattr(eye, "harm", lambda _: "seen")
    elif what == "another thing":
        monkeypatch.setattr(eye, "sees", lambda *_: False)

    async def look() -> None:
        render, step = await finished.render(), finished.step
        second = assembled(await step.video(), await step.takes()).laid.places.shots[1]
        cover = f"negate=enable='gte(n,{second.start_frame})'"
        ffmpeg("-i", await step.kept_file(render.file_sha256), "-vf", cover, "-c:a", "copy", tmp_path / "other.mp4")
        sha256 = await finished.maker.bench.files.keep(tmp_path / "other.mp4")
        renders = step.store._renders  # type: ignore[attr-defined]
        renders[render.render_id] = render.model_copy(update={"file_sha256": sha256})
        try:
            finished.forget()
            asked = len(eye.orders)
            checks = by_name((await finished.maker.inspect(step)).checks)
        finally:
            renders[render.render_id] = render
        # Four pictures of each piece of the second shot, and none of the first.
        moments = [int(path.stem.removeprefix("at-")) / 1000 for order in eye.orders[asked:] for path in paths(order)]
        assert moments and len(moments) % 4 == 0 and min(moments) >= second.start_frame / 30
        assert (checks["nobody_is_harmed"].status == "fail") == (what == "harm")
        assert (checks["shots_show_it"].status == "fail") == (what == "another thing")

    asyncio.run(look())
    monkeypatch.undo()
    finished.forget()


def paths(order: Any) -> list[Path]:
    return [picture.path for picture in order.pictures]


def test_a_video_that_was_never_looked_at_is_not_ready() -> None:
    assert why_not_ready(production(), ()) == "The video is not ready. Not everything in it was checked."


# --- One change leaves the rest alone


def test_one_changed_shot_leaves_the_others_takes_and_cuts_untouched(finished: World) -> None:
    async def redo() -> None:
        before, cuts, first = await finished.step.takes(), finished.cuts(), await finished.render()
        await finished.change(RedoShot(shot_id="shot-2", note="closer"))
        await make_all(finished.maker, finished.production_id)
        after = await finished.step.takes()
        assert after[: len(before)] == before
        assert [one.part for one in after[len(before) :]] == ["shot:shot-2"]
        # Both old cuts are there as they were, and only the shot's own are new.
        now = finished.cuts()
        assert {name: now[name] for name in cuts} == cuts and len(now) > len(cuts)
        again = await finished.render()
        assert again.file_sha256 != first.file_sha256
        changed = {part for part in again.takes if again.takes[part] != first.takes[part]}
        assert changed == {"shot:shot-2"}
        files = {one.take_id: one.file_sha256 for one in after}
        assert files[again.takes["shot:shot-1"]] == files[first.takes["shot:shot-1"]]

    asyncio.run(redo())


def test_old_cuts_are_cleared_at_most_once_a_day(finished: World) -> None:
    folder = finished.maker.bench.folder / "cuts"
    old = folder / f"{'a' * 64}-0-0-60-0-{'b' * 64}.mp4"

    def is_there_after_speaking() -> bool:
        old.write_bytes(b"cut")
        left = finished.maker.bench.folder / "takes" / "a-take-of-last-year"
        left.mkdir(parents=True, exist_ok=True)
        for path in (old, left):
            os.utime(path, (0, 0))
        asyncio.run(finished.maker.speak(finished.step))
        assert left.exists() == old.exists()
        return old.exists()

    assert is_there_after_speaking()  # it was looked at today already, when the video was made
    os.utime(folder / ".cleared", (0, 0))
    assert not is_there_after_speaking()
    assert finished.cuts()


def test_a_new_place_or_join_makes_no_new_take(finished: World) -> None:
    async def join() -> None:
        before, video = await finished.step.takes(), await finished.step.video()
        await finished.change(SetShot(shot_id=video.shots[1].shot_id, join="dip"), SetLook(pace="calm"))
        # The takes are the same, but the file that is there was joined otherwise.
        with pytest.raises(Held, match="there is no file of it to look at"):
            await finished.maker.inspect(finished.step)
        await make_all(finished.maker, finished.production_id)
        render = await finished.render()
        assert await finished.step.takes() == before
        assert by_name(render.checks)["clean_joins"].status == "pass"
        second = assembled(await finished.step.video(), before).laid.places.shots[1].start_frame / 30
        dark = colour_at(await finished.step.kept_file(render.file_sha256), 0.05, 0.5, seconds=second)
        assert max(dark) < 60

    asyncio.run(join())


def test_music_that_cannot_be_found_is_left_out_and_reported(finished: World, monkeypatch: pytest.MonkeyPatch) -> None:
    async def without() -> None:
        await finished.change(SetMusic(mood="sad trombone"))
        monkeypatch.setattr(finished.studio.tunes, "nothing", True)
        await make_all(finished.maker, finished.production_id)
        render = await finished.render()
        checks = by_name(render.checks)
        assert MUSIC not in render.takes
        assert (checks["music"].status, checks["music"].says) == (
            "not_checked",
            "It has no music, though it was wished for. None could be had when it was made.",
        )
        assert why_not_ready(await finished.step.video(), render.checks) is None

    asyncio.run(without())


def test_a_missing_part_or_file_is_named(finished: World) -> None:
    async def lose() -> None:
        video = await finished.step.video()
        await finished.change(SetShot(shot_id="shot-1", wanted="A robot arm paints a door"))
        with pytest.raises(Held, match=r"Shot 1 \(A robot arm paints a door\) has no take that can be used yet."):
            await finished.maker.edit(finished.step)
        with pytest.raises(Held, match="has no take that can be used yet"):
            await finished.maker.inspect(finished.step)
        await finished.change(
            SetShot(shot_id="shot-1", wanted=video.shots[0].wanted, search=video.shots[0].search), SetMusic(mood="calm")
        )
        # The same wish again brings its takes back, but the file of this revision has not been made.
        with pytest.raises(Held, match="there is no file of it to look at"):
            await finished.maker.inspect(finished.step)
        first = next(one for one in await finished.step.takes() if one.part == "shot:shot-1")
        assert first.file_sha256 is not None
        kept = finished.maker.bench.files.path(first.file_sha256)
        kept.rename(kept.with_name("lost"))
        with pytest.raises(Held, match="Shot 1 .* has to be made again. A file of this video is missing"):
            await finished.maker.edit(finished.step)
        kept.with_name("lost").rename(kept)

    asyncio.run(lose())


# --- Rights and the cast


def source(**changes: Any) -> Source:
    fields = {
        "item": "i",
        "page_url": "https://footage.example/i",
        "title": "A clip",
        "author": "Ada",
        "licence": "cc-by",
        "licence_url": "https://licence.example/by",
        "read_at": READ_AT,
    }
    return Source.model_validate(fields | changes)


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({}, None),
        ({"licence": "cc-by-sa"}, "has a licence that is not allowed: CC BY-SA"),
        ({"author": " "}, "has no author to name"),
        ({"licence_url": None}, "has a licence without an address"),
        ({"licence": "cc0", "licence_url": None}, None),
        (
            {"warnings": ("It shows a trademark, which its owner may protect.",)},
            "comes with a warning: It shows a trademark, which its owner may protect",
        ),
    ],
)
def test_what_stands_against_using_a_find(changes: dict[str, Any], why: str | None) -> None:
    assert why_not_usable(source(**changes), VideoSettings().licences) == why


def test_generated_parts_are_credited_to_their_tool() -> None:
    video = production()
    found = source(title="", licence="public-domain", licence_url=None)
    used: dict[str, Take] = {
        "shot:arm": take(video, "shot:arm", "a" * 64, tool_name="Paid maker"),
        "shot:street": take(video, "shot:street", "a" * 64, tool_name="Paid maker"),
        "shot:check": take(video, "shot:check", "a" * 64, source=found),
    }
    assert credits_of(video, used) == (
        "Shot 2: “Untitled” by Ada. Licence: public domain. Source: https://footage.example/i. "
        "It was cut to fit this video.",
        "Shot 1, Shot 3: made with Paid maker.",
    )


@pytest.mark.parametrize(("same", "status"), [(True, "pass"), (False, "fail"), (None, "not_checked")])
def test_a_cast_is_compared_across_its_shots(tmp_path: Path, same: bool | None, status: str) -> None:
    (tmp_path / "clips").mkdir()
    studio = Studio(moving_clips(tmp_path / "clips", "red green"))
    studio.eye.same, studio.eye.tells = same, lambda _: "Maya at a bench"
    maker = Maker(bench(tmp_path, studio.tools, claims=CLAIMS))
    cast = (Character(character_id="maya", name="Maya", looks="a welder in a blue jacket"),)
    shots = tuple(
        Shot(shot_id=name, wanted=f"Maya {name}", search=(name,), characters=("maya",), seconds=2) for name in "ab"
    )
    video = wanted(
        shots=shots,
        settings=VideoSettings(aspect="1:1", cast=cast, music="none"),
        intent=intent(duration_seconds=4, required_actions=()),
    )

    async def confirm(production_id: str, file_sha256: str) -> dict[str, Check]:
        """A person looked at a file and says that she is the same in it."""
        store = maker.bench.store
        await store.change(
            production_id,
            expected_revision=(await store.get(production_id)).revision,
            changes=[ConfirmCharacters(file_sha256=file_sha256)],
            changed_by="owner",
        )
        await make_all(maker, production_id)
        return by_name((await store.renders(production_id))[-1].checks)

    async def look() -> None:
        made = await maker.bench.store.create(video)
        await make_all(maker, made.production_id)
        (render,) = await maker.bench.store.renders(made.production_id)
        checks = by_name(render.checks)
        assert (checks["same_characters"].status, checks["continuity"].status) == (status, status)
        assert checks["speech_is_the_script"].says == "Nobody speaks in this video."
        assert (why_not_ready(made, render.checks) is None) == (same is True)
        if same is not True:
            assert "Maya" in str(why_not_ready(made, render.checks))
            # A person's word counts for what no tool can tell, for the clips they saw, and not against what is seen.
            assert (await confirm(made.production_id, "f" * 64))["same_characters"].status == status
            told = (await confirm(made.production_id, render.file_sha256))["same_characters"]
            assert (told.status, told.by) == (("pass", "owner") if same is None else ("fail", "eye"))
        # The first shot is what the others are compared with, since she has no picture of her own.
        compared = next(order for order in studio.eye.orders if order.same_as)
        assert (len(compared.pictures), len(compared.same_as)) == (1, 1)

    asyncio.run(look())


# --- Smaller videos of their own


async def small(
    folder: Path, *, claims: Sequence[ScriptClaim] = CLAIMS, prices: bool = True, **changes: Any
) -> tuple[Studio, Maker, Step]:
    """A video that is written and planned, with small square pictures."""
    (folder / "clips").mkdir(parents=True)
    studio = Studio(moving_clips(folder / "clips"))
    studio.more = list(changes.pop("tools", ()))
    script = changes.pop("script", {})
    studio.writer.answers["script"] = SCRIPT | script
    maker = Maker(bench(folder, studio.tools, claims=claims))
    settings = VideoSettings(aspect="1:1", music="none")
    video = await maker.bench.store.create(wanted(**{"settings": settings} | changes))
    step = maker.step(video.production_id, run_job_id="run")
    await maker.write(step)
    if prices:
        await maker.price(step)
    return studio, maker, step


async def change(step: Step, *changes: Any) -> None:
    video = await step.video()
    await step.store.change(
        video.production_id, expected_revision=video.revision, changes=changes, changed_by="owner"
    )


FREE_ORDER = {
    "script": {
        "shots": [
            {"action": 1, "wanted": "A robot arm welds a car door", "search": ["robot welding"]},
            {"action": 1, "wanted": "A person checks the weld", "search": ["weld inspection"]},
        ]
    },
    "intent": intent(required_actions=()),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("stills", [False, True])
async def test_the_notes_name_the_clips_that_a_tool_made(tmp_path: Path, stills: bool) -> None:
    goal = intent(requires_subject_motion=not stills, allow_still_fallback=stills)
    studio, maker, step = await small(tmp_path, intent=goal)
    studio.footage.card = studio.footage.card.model_copy(update={"origin": "generated", "name": "Clip maker"})
    await make_all(maker, step.production_id)
    video, checks = await step.video(), (await maker.inspect(step)).checks
    says = "Shots 1 and 2 were made by Clip maker and are no real footage."
    assert why_not_ready(video, checks) is None and says in notes(video, checks)
    assert not any("is real footage" in check.says for check in checks)


@pytest.mark.asyncio
async def test_without_required_actions_every_shot_is_still_looked_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    studio, maker, step = await small(tmp_path, **FREE_ORDER)
    await make_all(maker, step.production_id)
    video, (render,) = await step.video(), await step.store.renders(step.production_id)
    assert why_not_ready(video, render.checks) is None and "actions_in_order" not in by_name(render.checks)
    looks_otherwise(monkeypatch)
    # Its own captions are no lettering of somebody else.
    studio.eye.overlay = lambda _: "seen"
    shutil.rmtree(maker.bench.folder / "seen")
    assert why_not_ready(video, (await maker.inspect(step)).checks) is None
    shutil.rmtree(maker.bench.folder / "seen")
    second = video.shots[1].wanted  # what its line is about, since the goal asks for no action
    studio.eye.sees = lambda wanted, _: wanted != second
    checks = by_name((await maker.inspect(step)).checks)
    assert checks["shots_show_it"].says == (
        f"This is not clearly seen in it: Shot 2 ({second}). "
        "Have it made again, and another clip is looked for."
    )
    assert "Shot 2" in str(why_not_ready(video, checks.values()))
    shutil.rmtree(maker.bench.folder / "seen")
    studio.eye.sees, studio.eye.harm = None, lambda _: "seen"
    checks = by_name((await maker.inspect(step)).checks)
    assert "someone being hurt" in str(why_not_ready(video, checks.values()))


@pytest.mark.asyncio
async def test_a_moved_shot_takes_its_words_along(tmp_path: Path) -> None:
    """The lines are spoken in the order of the shots, whatever order they were written in."""
    studio, maker, step = await small(tmp_path, **FREE_ORDER)
    await change(step, MoveShot(shot_id="shot-2", to=1))
    first, second = HEARD.split(" according to ")
    studio.ear.hears = f"according to {second} {first}"
    await make_all(maker, step.production_id)
    (render,) = await step.store.renders(step.production_id)
    assert by_name(render.checks)["speech_is_the_script"].status == "pass"
    assert why_not_ready(await step.video(), render.checks) is None


@pytest.mark.asyncio
async def test_lettering_that_is_empty_or_missing_is_never_called_captions(tmp_path: Path) -> None:
    studio, maker, step = await small(tmp_path)
    draw = studio.titles.make

    async def nothing(order: Any, option: Any, key: str, out_dir: Path) -> Job:
        empty = png(out_dir / "empty.png", order.width, order.height, (0, 0, 0, 0))
        return Job(job_id=key, state="done", files=(MadeFile(path=empty, media_type="image/png"),) * len(order.cards))

    studio.titles.make = nothing  # type: ignore[method-assign]
    with pytest.raises(Trouble, match="The tool that letters captions drew nothing for “Robots that weld”."):
        await make_all(maker, step.production_id)
    studio.titles.make = draw  # type: ignore[method-assign]
    await make_all(maker, step.production_id)
    (render,) = await step.store.renders(step.production_id)
    # The file as it was made is measured for the lettering of another place in the picture.
    assembly = assembled(await step.video(), await step.takes())
    async with step.scratch() as folder:
        shown = await letter(step, assembly.video, assembly.captions, Frame(1080, 1080), folder)
        elsewhere = png(folder / "elsewhere.png", 1080, 1080, (255, 0, 0, 255), box=(100, 900, 900, 1000))
        moved = Shown("Elsewhere", replace(shown[1].piece, picture=elsewhere))
        path = await step.kept_file(render.file_sha256)
        assert (await drawn_in(step, path, shown, folder)).status == "pass"
        missing = await drawn_in(step, path, [shown[0], moved], folder)
    assert missing.status == "fail" and "not in the picture when it should be: “Elsewhere” at" in missing.says
    # Without that measure nobody knows, and then it is not ready.
    left = [check for check in render.checks if check.name != "lettering_is_drawn"]
    await step.store.render_checked(render.render_id, left)
    checks = by_name((await maker.inspect(step)).checks)
    assert (checks["captions_match"].status, checks["audio_and_language"].status) == ("not_checked", "not_checked")
    # Putting it together again measures the file that is there, and makes no other one.
    await make_all(maker, step.production_id)
    (again,) = await step.store.renders(step.production_id)
    assert again.file_sha256 == render.file_sha256 and why_not_ready(await step.video(), again.checks) is None


@pytest.mark.asyncio
async def test_an_older_take_with_other_words_never_reaches_the_video(tmp_path: Path) -> None:
    """The claim was corrected and the line with it. Its first take still says the old number."""
    _, maker, step = await small(tmp_path)
    await maker.speak(step)
    older = next(take for take in await step.takes() if take.part == "line:line-1")
    corrected = ScriptClaim(claim_id="c1", text="The arm learned to weld in 14 hours.")
    maker.bench.claims.claims = (corrected, CLAIMS[1])  # type: ignore[attr-defined]
    await change(step, SetLine(line_id="line-1", text=corrected.text))
    await maker.speak(step)
    with pytest.raises(ChangeRefused, match="That take says other words than the line does now"):
        await change(step, ChooseTake(take_id=older.take_id))


# --- What a person took on themselves


async def with_chosen_line(folder: Path, *, hears: Any = None, slip: str = "") -> tuple[Studio, Maker, Step]:
    """A video whose first line has a take that a person chose. `slip` is what was heard of the first try alone."""
    studio, maker, step = await small(folder, prices=False)
    if hears is not None:
        studio.ear.hook = hears
    elif slip:
        first = iter([slip])
        studio.ear.mishears = lambda said: next(first, said) if said.startswith("This arm") else said
    await maker.price(step)
    await maker.speak(step)
    studio.ear.hook = None
    chosen = next(take for take in await step.takes() if take.part == "line:line-1")
    await change(step, ChooseTake(take_id=chosen.take_id))
    if slip:
        studio.ear.mishears = lambda said: slip if said.startswith("This arm") else said
    return studio, maker, step


async def speech_of(maker: Maker, step: Step) -> tuple[dict[str, Check], str | None]:
    await make_all(maker, step.production_id)
    render = (await step.store.renders(step.production_id))[-1]
    return by_name(render.checks), why_not_ready(await step.video(), render.checks)


OTHER_NUMBER = HEARD.replace("forty", "fourteen")


@pytest.mark.asyncio
async def test_a_choice_does_not_cover_what_nobody_was_told_of(tmp_path: Path) -> None:
    """The take was heard rightly when it was chosen, or nobody had listened to it at all."""

    async def is_out(order: Any) -> Job | None:
        return says_no("It cannot listen now.") if order.sound.stem.startswith("take-") else None

    for number, hears in enumerate((None, is_out)):
        studio, maker, step = await with_chosen_line(tmp_path / str(number), hears=hears)
        studio.ear.hears = OTHER_NUMBER
        checks, why = await speech_of(maker, step)
        assert checks["speech_is_the_script"].status == "fail" and "“in 40” is heard as “in 14”" in str(why)


@pytest.mark.asyncio
async def test_a_choice_covers_only_what_was_misheard_before_it(tmp_path: Path) -> None:
    slip = "This arm learned to weld in 14 hours."
    studio, maker, step = await with_chosen_line(tmp_path, slip=slip)
    studio.ear.hears = OTHER_NUMBER
    checks, why = await speech_of(maker, step)
    assert why is None and checks["speech_is_the_script"].status == "pass"
    told = checks["a_persons_word"]
    assert told.status == "not_checked" and told.says == (
        "Line 1: “in 40” is heard as “in 14”: "
        "another number is heard. A person who had been told so chose this take."
    )
    # Something else in the same line was never told to anybody.
    studio.ear.hears = OTHER_NUMBER.replace("this arm learned", "this arm never learned")
    checks = by_name((await maker.inspect(step)).checks)
    assert checks["speech_is_the_script"].status == "fail"


@pytest.mark.asyncio
async def test_a_line_in_a_persons_own_words_is_told_as_such(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = ScriptClaim(claim_id="c1", text="Acme expects to replace 40 welders.", said_by="Weld News")
    _, maker, step = await small(tmp_path, claims=(plan, CLAIMS[1]))
    mine = "Weld News writes: Acme expects to replace 40 welders."
    await change(step, SetLine(line_id="line-1", text=mine))
    begins = maker.step

    def with_a_person(*args: Any, **more: Any) -> Step:
        begun = begins(*args, **more)
        begun.a_person_decides = True
        return begun

    monkeypatch.setattr(maker, "step", with_a_person)
    with pytest.raises(Held) as held:
        await maker.write(with_a_person(step.production_id))
    await change(step, ConfirmWords(line_id="line-1", text=mine, objection=str(held.value)))
    checks, _ = await speech_of(maker, step)
    assert checks["a_persons_word"].says == (
        "Line 1 is said because a person answers for it. This is said against it: It is about something that is not "
        f"settled. The line: “{mine}”"
    )


@pytest.mark.asyncio
async def test_a_status_is_no_change_to_the_video(tmp_path: Path) -> None:
    """Checking a person's line tells how far the step is. That must not look as if somebody had changed the video."""
    _, maker, step = await small(tmp_path)
    await change(step, SetLine(line_id="line-1", text="This arm learned to weld in just 40 hours."))
    approved = (await step.video()).revision
    store = maker.bench.store

    async def tell(sentence: str) -> None:
        await store.progress(step.production_id, sentence)

    def run() -> Step:  # as the worker does it: each step tells its status, and works on the revision of the run
        return replace(maker.step(step.production_id, Pulse(tell), "run"), revision=approved)

    await maker.speak(run())
    assert (await step.video()).revision == approved and (await step.video()).doing
    for shot_id in await maker.shots_to_make(run()):
        await maker.shoot(run(), shot_id)
    await maker.edit(run())
    render = await maker.inspect(run())
    assert render.revision == (await step.video()).revision == approved


@pytest.mark.asyncio
async def test_it_is_told_when_harm_was_seen_in_the_film_of_a_shot(tmp_path: Path) -> None:
    """The clip stays, also one that a person chose. But whoever says yes to the video has to know."""
    _, maker, step = await small(tmp_path)
    await make_all(maker, step.production_id)
    clips = [take for take in await step.takes() if take.part.startswith("shot:")]
    await change(step, ChooseTake(take_id=clips[0].take_id))
    says = "Harm was seen in the film that shot {} is from. Look at the shot again before you say yes."
    assert not [note for note in (await maker.price(step))["notes"] if "Harm" in note]
    harm = Check(name="nobody_is_harmed", status="fail", says="It may show someone being hurt.", by="eye")
    for number, clip in enumerate(clips):
        seen = {"take_id": f"seen-{number}", "state": "refused", "part": clips[1 - number].part, "checks": (harm,)}
        step.store._takes[f"seen-{number}"] = clip.model_copy(update=seen)  # type: ignore[attr-defined]
    plan = await maker.price(step)
    assert [note for note in plan["notes"] if "Harm" in note] == [says.format(1), says.format(2)]
    await make_all(maker, step.production_id)
    render = (await step.store.renders(step.production_id))[-1]
    told = notes(await step.video(), render.checks)
    assert says.format(1) in told and says.format(2) in told
    assert (await step.video()).shots[0].chosen == clips[0].take_id


@pytest.mark.asyncio
async def test_saving_what_is_there_makes_no_revision(tmp_path: Path) -> None:
    store = bench(tmp_path, []).store
    at = Step(bench(tmp_path, [], store=store), (await store.create(production())).production_id)
    video = await at.video()
    await store.progress(video.production_id, "Speaking line 1 of 2.")
    assert (await at.save(video)).revision == video.revision
    changed = video.model_copy(update={"headline": "Another headline"})
    saved = await at.save(changed)
    assert (saved.revision, saved.headline) == (video.revision + 1, "Another headline")


def test_the_notes_are_what_did_not_stop_the_video() -> None:
    video = production()

    def check(name: str, status: str) -> Check:
        return Check.model_validate({"name": name, "status": status, "says": f"{name} is told.", "by": "studio"})

    found = [
        check("made_as_planned", "fail"),
        check("no_foreign_lettering", "not_checked"),
        check("every_source_answered", "pass"),
        check("rights_known", "fail"),  # this stops it, and is in the reason
        check("nobody_is_harmed", "not_checked"),
        check("is_filmed", "not_checked"),
        check("edited", "pass"),  # how something came out otherwise than wished
    ]
    told = ("made_as_planned", "no_foreign_lettering", "is_filmed", "edited")
    assert notes(video, found) == [f"{name} is told." for name in told]
