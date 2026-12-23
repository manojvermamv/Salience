"""The maker from a brief to a finished file, with real FFmpeg and stand-in tools."""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Step
from salience.studio.contracts import Character, Check, Source
from salience.studio.inspect import why_not_ready
from salience.studio.maker import Maker
from salience.studio.production import (
    MUSIC,
    ConfirmCharacters,
    RedoShot,
    Render,
    SetLook,
    SetMusic,
    SetShot,
    Shot,
    Take,
    VideoSettings,
)
from salience.studio.rights import credits_of, why_not_usable
from support.studio_bench import bench
from support.studio_clips import colour_at, ffprobe, needs_ffmpeg
from support.studio_productions import intent, production, take
from support.studio_standins import READ_AT
from support.studio_whole import CLAIMS, Studio, make_all, moving_clips, wanted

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
        assert ffprobe(path, "stream=width,height,nb_frames", "-select_streams", "v") == ["1080", "1080", "360"]
        assert (render.seconds, render.revision) == (12.0, video.revision)
        failing = [check for check in render.checks if check.status != "pass"]
        assert failing == [] and why_not_ready(video, render.checks) is None
        assert set(render.takes) == {"shot:shot-1", "shot:shot-2", "line:line-1", "line:line-2", MUSIC}

    asyncio.run(look())


def test_each_thing_the_goal_requires_has_a_finding_with_evidence(finished: World) -> None:
    checks = by_name(asyncio.run(finished.render()).checks)
    required = "action_coverage subject_motion no_still_fallback continuity audio_and_language rights".split()
    assert [checks[name].status for name in required] == ["pass"] * 6
    assert checks["action_coverage"].says == "Every required action is seen in it, in order."
    assert "LUFS" in checks["audio_and_language"].says and "measured as 40.0%" in checks["subject_motion"].says
    assert checks["same_characters"].says == "This video has no cast that has to look the same."
    # Everything that the design names is looked at.
    assert {
        "plays", "exact_length", "loudness", "not_black", "clean_joins", "has_speech", "actions_in_order",
        "moves_by_itself", "clips_are_not_still", "nobody_is_harmed", "same_characters", "speech_is_the_script",
        "captions_match", "rights_known", "music",
    } <= checks.keys()  # fmt: skip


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


def test_making_it_again_makes_nothing_and_leaves_nothing_behind(finished: World) -> None:
    async def again() -> None:
        before, takes = await finished.render(), await finished.step.takes()
        asked = [len(tool.orders) for tool in (finished.studio.titles, finished.studio.eye, finished.studio.voice)]
        await make_all(finished.maker, finished.production_id)
        # Nothing was lettered, looked at or spoken again.
        assert asked == [
            len(tool.orders) for tool in (finished.studio.titles, finished.studio.eye, finished.studio.voice)
        ]
        assert await finished.step.takes() == takes
        assert len(await finished.step.store.renders(finished.production_id)) == 1
        assert (await finished.render()).file_sha256 == before.file_sha256
        work = finished.maker.bench.folder
        assert list((work / "scratch").iterdir()) == [] and list((work / "takes").iterdir()) == []

    asyncio.run(again())


# --- What inspection finds, each on the same finished file


Spoil = Callable[[World, pytest.MonkeyPatch], None]


def _hears_other_words(world: World, patch: pytest.MonkeyPatch) -> None:
    patch.setattr(world.studio.ear, "hears", "something else entirely is said here")


def _hears_nothing_usable(world: World, patch: pytest.MonkeyPatch) -> None:
    patch.setattr(world.studio.ear, "hears", 5)


def _sees_one_action_only(world: World, patch: pytest.MonkeyPatch) -> None:
    patch.setattr(world.studio.eye, "sees", lambda wanted, _: "person" not in wanted)


def _judges_no_picture(world: World, patch: pytest.MonkeyPatch) -> None:
    patch.setattr(world.studio.eye, "judges", lambda _: False)


@pytest.mark.parametrize(
    ("spoil", "check", "requirement", "status", "says"),
    [
        (_hears_other_words, "speech_is_the_script", "audio_and_language", "fail", "of the words are heard otherwise"),
        (_hears_nothing_usable, "speech_is_the_script", "audio_and_language", "not_checked", "could not be written"),
        (_judges_no_picture, "actions_in_order", "action_coverage", "not_checked", "could not be judged"),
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
    finished.forget()

    async def look() -> None:
        checks = by_name((await finished.maker.inspect(finished.step)).checks)
        assert checks["nobody_is_harmed"].status == "fail"
        assert "may show someone being hurt" in str(why_not_ready(await finished.step.video(), checks.values()))

    asyncio.run(look())
    monkeypatch.undo()
    finished.forget()
    asyncio.run(finished.maker.inspect(finished.step))


def test_a_video_that_was_never_looked_at_is_not_ready() -> None:
    assert why_not_ready(production(), ()) == "The video is not ready. Not everything in it was checked."


# --- One change leaves the rest alone


def test_one_changed_shot_leaves_the_others_takes_and_cuts_untouched(finished: World) -> None:
    async def redo() -> None:
        before, cuts, first = await finished.step.takes(), finished.cuts(), await finished.render()
        assert len(cuts) == 2
        await finished.change(RedoShot(shot_id="shot-2", note="closer"))
        await make_all(finished.maker, finished.production_id)
        after = await finished.step.takes()
        assert after[: len(before)] == before
        assert [one.part for one in after[len(before) :]] == ["shot:shot-2"]
        # Both old cuts are there as they were, and there is one new one.
        now = finished.cuts()
        assert {name: now[name] for name in cuts} == cuts and len(now) == 3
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
        dark = colour_at(await finished.step.kept_file(render.file_sha256), 0.05, 0.5, seconds=6)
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
            "No music was found that may be used, so the video has none.",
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
        ({"warnings": ("It shows a trademark, which its owner may protect.",)}, None),
        (
            {"warnings": ("People in it may have rights of their own, such as to their likeness.",)},
            "comes with a warning about the rights of a person in it",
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
    studio.eye.same = same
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
