from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from salience.studio.contracts import Check
from salience.studio.edit.ffmpeg import EditFailed, Media
from salience.studio.edit.master import (
    CutShot,
    EditList,
    Frame,
    Lettering,
    Music,
    Speech,
    check_master,
    render_master,
)
from support.studio_clips import FFMPEG, FFPROBE, H264, ffmpeg, moving, needs_ffmpeg, png, sha256, sound

pytestmark = [needs_ffmpeg, pytest.mark.asyncio]
MEDIA = Media(Path(str(FFMPEG)), Path(str(FFPROBE)))
NAMES = ("plays", "exact_length", "loudness", "not_black", "clean_joins", "has_speech")
MASTER = (*H264, "-c:a", "aac", "-b:a", "192k")


async def check(path: Path, edit: EditList) -> dict[str, Check]:
    found = await check_master(MEDIA, path, edit)
    assert tuple(item.name for item in found) == NAMES
    assert all(item.by == "ffmpeg" for item in found)
    return {item.name: item for item in found}


def failed(found: dict[str, Check]) -> dict[str, str]:
    return {name: item.says for name, item in found.items() if item.status != "pass"}


def an_edit(tmp_path: Path, **more: object) -> EditList:
    """Two different scenes of two seconds, speech over the change, and quiet music."""
    clips = [moving(tmp_path / "one.mp4", size="216x384", seconds=2.5), tmp_path / "two.mp4"]
    ffmpeg("-f", "lavfi", "-i", "mandelbrot=s=216x384:r=30", "-t", "2.5", *H264, clips[1])
    parts: dict[str, object] = {
        "speech": (Speech(sound(tmp_path / "speech.wav", 2, hz=900), 1000),),
        "music": Music(sound(tmp_path / "music.wav", 5, hz=250)),
    }
    shots = tuple(CutShot(clip, sha256(clip), 0, 60) for clip in clips)
    return EditList(Frame(216, 384), shots, **(parts | more))  # type: ignore[arg-type]


async def made(tmp_path: Path, edit: EditList) -> Path:
    await render_master(MEDIA, edit, tmp_path / "out.mp4", tmp_path / "cache", on_progress=None)
    return tmp_path / "out.mp4"


@dataclass(frozen=True)
class Good:
    """A finished video that passes, made once for all the tests that spoil it."""

    edit: EditList
    video: Path


@pytest.fixture(scope="module")
def good(tmp_path_factory: pytest.TempPathFactory) -> Good:
    folder = tmp_path_factory.mktemp("good")
    edit = an_edit(folder)
    return Good(edit, asyncio.run(made(folder, edit)))


def spoiled(good: Good, tmp_path: Path, *arguments: str) -> Path:
    """The finished video with one thing gone wrong."""
    out = tmp_path / "spoiled.mp4"
    ffmpeg("-i", good.video, *arguments, *MASTER, out)
    return out


async def test_a_good_video_passes_every_check(good: Good) -> None:
    found = await check(good.video, good.edit)

    assert failed(found) == {}
    assert found["exact_length"].says == "It is 4.0 seconds long, with all of its 120 pictures."


@pytest.mark.parametrize("join", ["cut", "crossfade", "dip", "slide", "wipe", "zoom"])
@pytest.mark.parametrize("frames", [2, 12])
async def test_planned_joins_are_clean(tmp_path: Path, join: str, frames: int) -> None:
    edit = an_edit(tmp_path)
    edit = replace(edit, shots=(edit.shots[0], replace(edit.shots[1], join=join, join_frames=frames)))

    assert failed(await check(await made(tmp_path, edit), edit)) == {}


async def test_a_long_dip_to_black_is_not_a_fault(tmp_path: Path) -> None:
    edit = an_edit(tmp_path)
    edit = replace(edit, shots=(edit.shots[0], replace(edit.shots[1], join="dip", join_frames=50)))

    assert failed(await check(await made(tmp_path, edit), edit)) == {}


async def test_more_black_than_the_dip_needs_is_found(tmp_path: Path) -> None:
    edit = an_edit(tmp_path)
    edit = replace(edit, shots=(edit.shots[0], replace(edit.shots[1], join="dip", join_frames=20)))
    video = await made(tmp_path, edit)
    longer = "drawbox=c=black:t=fill:enable='between(n,42,78)'"
    ffmpeg("-i", video, "-vf", longer, *MASTER, tmp_path / "longer.mp4")

    assert "not_black" in failed(await check(tmp_path / "longer.mp4", edit))


async def test_lettering_near_a_join_is_not_a_flash(tmp_path: Path) -> None:
    card = png(tmp_path / "card.png", 216, 384, (255, 255, 255, 255), box=(8, 60, 208, 320))
    edit = an_edit(tmp_path, lettering=(Lettering(card, 2100, 3000),))

    video = await made(tmp_path, edit)
    assert failed(await check(video, edit)) == {}

    flash = "drawbox=c=green:t=fill:enable='eq(n,61)'"
    ffmpeg("-i", video, "-vf", flash, *MASTER, tmp_path / "flash.mp4")
    assert "clean_joins" in failed(await check(tmp_path / "flash.mp4", edit))


async def test_a_missing_picture_is_found(good: Good, tmp_path: Path) -> None:
    video = spoiled(good, tmp_path, "-frames:v", "119")

    assert failed(await check(video, good.edit)) == {"exact_length": "It has 119 pictures instead of 120."}


async def test_sound_that_ends_early_is_found(good: Good, tmp_path: Path) -> None:
    video = spoiled(good, tmp_path, "-af", "atrim=end=3.5")

    assert failed(await check(video, good.edit)) == {
        "exact_length": "Its sound is 3.5 seconds long and its picture 4.0."
    }


async def test_the_wrong_shape_or_rate_is_found(good: Good, tmp_path: Path) -> None:
    video = spoiled(good, tmp_path, "-vf", "scale=384:216,setsar=1")

    assert failed(await check(video, good.edit)) == {
        "plays": "It is 384 by 216 at 30 pictures a second, instead of 216 by 384 at 30."
    }


@pytest.mark.parametrize(("change", "says"), [("-4dB", "LUFS"), ("3dB", "LUFS")])
async def test_the_wrong_loudness_is_found(good: Good, tmp_path: Path, change: str, says: str) -> None:
    video = spoiled(good, tmp_path, "-af", f"volume={change}")

    assert says in failed(await check(video, good.edit))["loudness"]


async def test_peaks_that_are_too_high_are_found(good: Good, tmp_path: Path) -> None:
    click = "volume='if(between(t,0.5,0.502),30,1)':eval=frame"
    video = spoiled(good, tmp_path, "-af", f"asetnsamples=n=48,{click},alimiter=limit=1:level=0:latency=1")

    assert list(failed(await check(video, good.edit))) == ["loudness"]


async def test_black_in_the_middle_is_found(good: Good, tmp_path: Path) -> None:
    black = "drawbox=c=black:t=fill:enable='between(n,30,34)'"
    video = spoiled(good, tmp_path, "-vf", black)

    assert failed(await check(video, good.edit)) == {
        "not_black": "It is black for 0.2 seconds, first after 1.0 seconds."
    }


@pytest.mark.parametrize("colour", ["black", "white", "green"])
@pytest.mark.parametrize("pictures", [(59, 59), (60, 60), (60, 61)])
async def test_a_flash_at_a_join_is_found(good: Good, tmp_path: Path, colour: str, pictures: tuple[int, int]) -> None:
    flash = f"drawbox=c={colour}:t=fill:enable='between(n,{pictures[0]},{pictures[1]})'"
    video = spoiled(good, tmp_path, "-vf", flash)

    assert failed(await check(video, good.edit)) == {
        "clean_joins": "The picture flashes where shot 2 begins, after 2.0 seconds."
    }


async def test_a_join_at_the_wrong_picture_is_found(tmp_path: Path) -> None:
    edit = an_edit(tmp_path)
    moved = replace(edit, shots=(replace(edit.shots[0], frames=58), replace(edit.shots[1], frames=62)))

    assert "clean_joins" in failed(await check(await made(tmp_path, moved), edit))


async def test_music_does_not_pass_for_speech(tmp_path: Path) -> None:
    edit = an_edit(tmp_path)
    silent = replace(edit, speech=())

    found = failed(await check(await made(tmp_path, silent), replace(edit, loudness=-14)))

    assert found["has_speech"] == "Nobody is heard after 1.0 seconds, where speech is planned."


async def test_each_missing_line_is_named(tmp_path: Path) -> None:
    lines = tuple(Speech(sound(tmp_path / f"{at}.wav", 0.8, hz=900), at) for at in (200, 1500, 3000))
    edit = an_edit(tmp_path, speech=lines)
    video = await made(tmp_path, replace(edit, speech=(lines[0], lines[2])))

    assert failed(await check(video, edit))["has_speech"] == (
        "Nobody is heard after 1.5 seconds, where speech is planned."
    )


async def test_a_line_that_breaks_off_is_found(good: Good, tmp_path: Path) -> None:
    video = spoiled(good, tmp_path, "-af", "volume=0:enable='between(t,1.9,3)'")

    assert failed(await check(video, good.edit))["has_speech"] == (
        "Nobody is heard after 2.0 seconds, where speech is planned."
    )


async def test_a_pause_in_a_line_is_not_a_fault(tmp_path: Path) -> None:
    pause = "volume=0:enable='between(t,0.8,2.2)'"
    ffmpeg("-f", "lavfi", "-i", "sine=f=900:d=3", "-af", f"volume=6dB,{pause}", tmp_path / "speech.wav")
    edit = an_edit(tmp_path, speech=(Speech(tmp_path / "speech.wav", 500),))

    assert failed(await check(await made(tmp_path, edit), edit)) == {}


async def test_a_full_sound_with_effects_under_the_words_passes_every_check(tmp_path: Path) -> None:
    edit = an_edit(tmp_path, sound="full")
    edit = replace(edit, shots=(edit.shots[0], replace(edit.shots[1], join="slide", join_frames=14)))

    assert failed(await check(await made(tmp_path, edit), edit)) == {}


async def test_a_very_deep_voice_is_found_in_a_full_sound(tmp_path: Path) -> None:
    """Making it clearer changes the lowest tones most, so what is looked for has to be the voice as it was changed."""
    deep = "0.3*sin(2*PI*82*t)+0.05*sin(2*PI*164*t)+0.02*sin(2*PI*246*t)"
    ffmpeg("-f", "lavfi", "-i", f"aevalsrc='({deep})*(0.6+0.4*sin(2*PI*3*t))':d=2:s=48000", tmp_path / "deep.wav")
    edit = an_edit(tmp_path, speech=(Speech(tmp_path / "deep.wav", 1000),), sound="full")

    video = await made(tmp_path, edit)

    assert failed(await check(video, edit)) == {}
    silent = await made(tmp_path, replace(edit, speech=()))
    assert "has_speech" in failed(await check(silent, edit))


async def test_a_video_planned_without_sound(tmp_path: Path) -> None:
    edit = an_edit(tmp_path, speech=(), music=None)

    found = await check(await made(tmp_path, edit), edit)

    assert failed(found) == {}
    assert found["has_speech"].says == "No speech is planned."


async def test_a_video_without_a_sound_track_fails(good: Good, tmp_path: Path) -> None:
    ffmpeg("-i", good.video, "-an", "-c:v", "copy", tmp_path / "silent.mp4")

    found = await check(tmp_path / "silent.mp4", good.edit)

    assert found["plays"].says == "It has no sound track."
    assert (found["loudness"].status, found["has_speech"].status) == ("not_checked", "not_checked")
    assert found["not_black"].status == "pass"


def cut_short(data: bytes) -> bytes:
    return data[: len(data) * 2 // 3]


def torn(data: bytes) -> bytes:
    middle = len(data) // 2
    return data[:middle] + bytes(range(256)) * 16 + data[middle + 4096 :]


@pytest.mark.parametrize("damage", [cut_short, torn, lambda _: b"", lambda _: b"<html>"])
async def test_a_damaged_file_never_passes(good: Good, tmp_path: Path, damage: Callable[[bytes], bytes]) -> None:
    video = tmp_path / "damaged.mp4"
    video.write_bytes(damage(good.video.read_bytes()))

    found = await check(video, good.edit)

    assert found["plays"].status == "fail"
    assert {item.status for name, item in found.items() if name != "plays"} == {"not_checked"}


async def test_a_full_disk_is_not_the_videos_fault(good: Good) -> None:
    full = Media(MEDIA.ffmpeg, MEDIA.ffprobe, disk_usage=lambda _: (9, 9, 0))

    with pytest.raises(EditFailed, match="disk"):
        await check_master(full, good.video, good.edit)
