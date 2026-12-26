from __future__ import annotations

import asyncio
import os
import time
from dataclasses import replace
from pathlib import Path

import pytest

from salience.studio.edit.ffmpeg import EditFailed, Media
from salience.studio.edit.master import (
    CutShot,
    EditList,
    Frame,
    Lettering,
    MasterFacts,
    Music,
    Speech,
    _Progress,
    clear_unused,
    frame_for,
    render_master,
)
from support.studio_clips import (
    FFMPEG,
    FFPROBE,
    H264,
    MIXED,
    colour_at,
    combs,
    ffmpeg,
    ffprobe,
    grey_levels,
    level,
    loud,
    moving,
    moving_bar,
    needs_ffmpeg,
    numbered,
    numbers,
    png,
    sha256,
    sound,
    two_colours,
)

pytestmark = needs_ffmpeg
MEDIA = Media(Path(str(FFMPEG)), Path(str(FFPROBE)))
SMALL = Frame(108, 192)


def shot(clip: Path, start: float = 0, frames: int = 30, **more: object) -> CutShot:
    return CutShot(clip, sha256(clip), start, frames, **more)  # type: ignore[arg-type]


async def render(tmp_path: Path, *shots: CutShot, media: Media = MEDIA, **more: object) -> MasterFacts:
    edit = EditList(SMALL, shots, **more)  # type: ignore[arg-type]
    return await render_master(media, edit, tmp_path / "out.mp4", tmp_path / "cache", on_progress=None)


def cache_of(tmp_path: Path) -> dict[str, tuple[str, int]]:
    """Every file kept for later, with its hash and when it was made."""
    return {path.name: (sha256(path), path.stat().st_mtime_ns) for path in (tmp_path / "cache").iterdir()}


def nothing_half_done(tmp_path: Path) -> bool:
    return not [path for path in tmp_path.rglob(".*")]


def test_the_frames_of_each_shape() -> None:
    assert frame_for("9:16") == Frame(1080, 1920, 30)
    assert frame_for("16:9") == Frame(1920, 1080, 30)
    assert frame_for("1:1") == Frame(1080, 1080, 30)
    assert frame_for("4:5") == Frame(1080, 1350, 30)


# --- Every picture in its place


@pytest.mark.asyncio
async def test_shots_follow_each_other_picture_by_picture(tmp_path: Path) -> None:
    one, two = numbered(tmp_path / "one.mp4", frames=80), numbered(tmp_path / "two.mp4", frames=80)

    made = await render(tmp_path, shot(one, 0.5, 31), shot(two, 1.0, 20), shot(one, 0, 14))

    out = tmp_path / "out.mp4"
    assert numbers(out) == [*range(15, 46), *range(30, 50), *range(14)]
    assert made.sha256 == sha256(out)
    assert made.seconds == pytest.approx(65 / 30)
    assert (made.reused_shots, made.notes) == (0, ())
    assert nothing_half_done(tmp_path)


@pytest.mark.asyncio
async def test_the_file_is_what_players_and_sites_expect(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=1", "-metadata", "title=private note", *H264, clip)

    await render(tmp_path, shot(clip, 0, 30))

    out = tmp_path / "out.mp4"
    entries = "stream=codec_name,profile,width,height,pix_fmt,color_range,color_space,r_frame_rate"
    picture = ["h264", "High", "108", "192", "yuv420p", "tv", "bt709", "30/1"]
    assert ffprobe(out, entries, "-select_streams", "v") == picture
    tone = ["aac", "48000", "2"]
    assert ffprobe(out, "stream=codec_name,sample_rate,channels", "-select_streams", "a") == tone
    assert [float(length) for length in ffprobe(out, "stream=duration:format=duration")] == pytest.approx([1, 1, 1])
    data = out.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")
    assert b"private note" not in data


@pytest.mark.asyncio
@pytest.mark.parametrize("sound_seconds", [1.2, 0.8])
async def test_a_clip_whose_picture_is_a_little_short_moves_nothing_after_it(
    tmp_path: Path, sound_seconds: float
) -> None:
    # 27 pictures for a shot of 30, beside a sound that is longer or shorter still.
    silent, following = numbered(tmp_path / "silent.mp4", frames=27), numbered(tmp_path / "two.mp4", frames=60)
    clip = tmp_path / "clip.mp4"
    tone = ("-f", "lavfi", "-i", f"sine=d={sound_seconds}")
    ffmpeg("-i", silent, *tone, "-map", "0", "-map", "1", "-c:v", "copy", clip)

    await render(tmp_path, shot(clip, 0, 30), shot(following, 0.5, 20))

    assert numbers(tmp_path / "out.mp4") == [*range(27), 26, 26, 26, *range(15, 35)]


@pytest.mark.asyncio
async def test_a_clip_that_is_much_too_short_is_refused(tmp_path: Path) -> None:
    good, short = numbered(tmp_path / "good.mp4", frames=60), numbered(tmp_path / "short.mp4", frames=20)

    with pytest.raises(EditFailed) as refused:
        await render(tmp_path, shot(good), shot(short, 0, 35))

    assert str(refused.value) == "Shot 2 could not be cut. Its clip ends 0.5 seconds before the shot does."
    assert not (tmp_path / "out.mp4").exists()


SOURCES = {
    "landscape": (("-i", "testsrc2=s=640x360:r=30:d=1.5"), ()),
    "portrait": (("-i", "testsrc2=s=360x640:r=30:d=1.5"), ()),
    "square": (("-i", "testsrc2=s=480x480:r=30:d=1.5"), ()),
    "4K": (("-i", "testsrc2=s=3840x2160:r=30:d=1.5"), ()),
    "25 a second": (("-i", "testsrc2=s=640x360:r=25:d=1.5"), ()),
    "59.94 a second": (("-i", "testsrc2=s=640x360:r=60000/1001:d=1.5"), ()),
    "two sound tracks": (
        ("-i", "testsrc2=s=640x360:r=30:d=1.5", "-f", "lavfi", "-i", "sine=d=2", "-f", "lavfi", "-i", "sine=d=1"),
        ("-map", "0", "-map", "1", "-map", "2"),
    ),
    "odd size": (("-i", "testsrc2=s=641x359:r=30:d=1.5"), ("-pix_fmt", "yuv444p")),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", SOURCES)
async def test_any_source_ends_in_the_right_shape_and_rate(tmp_path: Path, name: str) -> None:
    given, more = SOURCES[name]
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", *given, *H264, *more, clip)

    await render(tmp_path, shot(clip, 0.2, 35))

    entries = "stream=width,height,sample_aspect_ratio,r_frame_rate,nb_frames"
    assert ffprobe(tmp_path / "out.mp4", entries, "-select_streams", "v") == ["108", "192", "1:1", "30/1", "35"]


@pytest.mark.asyncio
async def test_a_clip_turned_by_a_tag_stands_upright(tmp_path: Path) -> None:
    # Stored lying down with red on the left. Turned a quarter to the right, red is on top.
    two_colours(tmp_path / "flat.mp4")
    ffmpeg("-display_rotation", "-90", "-i", tmp_path / "flat.mp4", "-c", "copy", tmp_path / "turned.mp4")

    await render(tmp_path, shot(tmp_path / "turned.mp4"))

    assert colour_at(tmp_path / "out.mp4", 0.5, 0.1) == pytest.approx((255, 0, 0), abs=12)
    assert colour_at(tmp_path / "out.mp4", 0.5, 0.9) == pytest.approx((0, 0, 255), abs=12)


@pytest.mark.asyncio
@pytest.mark.parametrize(("focus", "colour"), [((0.1, 0.5), (255, 0, 0)), ((0.95, 0.5), (0, 0, 255))])
async def test_the_cut_out_part_follows_what_matters(
    tmp_path: Path, focus: tuple[float, float], colour: tuple[int, int, int]
) -> None:
    await render(tmp_path, shot(two_colours(tmp_path / "clip.mp4"), focus=focus))

    for x in (0, 1):
        assert colour_at(tmp_path / "out.mp4", x, 0.5) == pytest.approx(colour, abs=12)


@pytest.mark.asyncio
async def test_a_clip_that_changes_its_size_on_the_way_is_cut_exactly(tmp_path: Path) -> None:
    # As a recorded call does when the line gets worse.
    vp9 = ("-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "1M")
    for name, size in (("a", "320x240"), ("b", "160x120")):
        numbered(tmp_path / f"{name}.webm", size=size, frames=30, codec=vp9)
    (tmp_path / "list.txt").write_text("file a.webm\nfile b.webm\n")
    clip = tmp_path / "clip.webm"
    ffmpeg("-f", "concat", "-i", tmp_path / "list.txt", "-c", "copy", clip)

    await render(tmp_path, shot(clip, 0.5, 30))

    assert numbers(tmp_path / "out.mp4") == [*range(15, 30), *range(15)]


@pytest.mark.asyncio
async def test_a_fault_after_the_part_that_is_used_does_no_harm(tmp_path: Path) -> None:
    whole = numbered(tmp_path / "whole.mp4", frames=89, codec=(*H264, "-g", "10", "-movflags", "+faststart"))
    broken = int(ffprobe(whole, "packet=pos")[81])
    data = bytearray(whole.read_bytes())
    data[broken:] = bytes(at % 251 for at in range(len(data) - broken))
    (tmp_path / "clip.mp4").write_bytes(data)

    await render(tmp_path, shot(tmp_path / "clip.mp4", 0, 75))

    assert numbers(tmp_path / "out.mp4") == list(range(75))


@pytest.mark.asyncio
async def test_a_clip_from_a_phone_in_high_dynamic_range_keeps_its_colours(tmp_path: Path) -> None:
    bright = "color=0xC04020:s=640x360:r=30:d=1,format=gbrp"
    high = "in_transfer=bt709:in_primaries=bt709:out_transfer=arib-std-b67:out_primaries=bt2020"
    look = f"{bright},scale={high}:out_color_matrix=bt2020nc:out_range=tv,format=yuv420p10le"
    marks = ("-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67")
    ffmpeg("-f", "lavfi", "-i", look, "-c:v", "libx264", "-pix_fmt", "yuv420p10le", *marks, tmp_path / "clip.mp4")
    assert ffprobe(tmp_path / "clip.mp4", "stream=color_transfer") == ["arib-std-b67"]

    await render(tmp_path, shot(tmp_path / "clip.mp4"))

    assert colour_at(tmp_path / "out.mp4", 0.5, 0.5, 0.5) == pytest.approx((0xC0, 0x40, 0x20), abs=20)


@pytest.mark.asyncio
async def test_a_transport_stream_is_cut_at_the_asked_picture(tmp_path: Path) -> None:
    clip = numbered(tmp_path / "clip.ts", frames=85, codec=(*H264, "-g", "48"))

    await render(tmp_path, shot(clip, 1.0, 40))

    assert numbers(tmp_path / "out.mp4") == list(range(30, 70))


INTERLACED = (*H264, "-flags", "+ildct+ilme", "-x264opts")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "fields", "codec", "tag"),
    [
        ("mp4", "tff", (*INTERLACED, "tff=1"), "tff"),
        ("mp4", "bff", (*INTERLACED, "bff=1"), "bff"),
        ("ts", "tff", ("-c:v", "mpeg2video", "-flags", "+ildct+ilme", "-b:v", "8M"), "tff"),
        ("mp4", "tff", H264, "prog"),
        ("mp4", "bff", (*INTERLACED, "tff=1"), "tff"),
    ],
    ids=["even lines first", "odd lines first", "broadcast", "not marked", "marked the wrong way round"],
)
async def test_old_television_pictures_come_out_whole(
    tmp_path: Path, kind: str, fields: str, codec: tuple[str, ...], tag: str
) -> None:
    clip = moving_bar(tmp_path / f"clip.{kind}", fields=fields, codec=codec, tag=tag)
    assert combs(clip) > 1

    edit = EditList(Frame(320, 240), (shot(clip, 0.2, 45),))
    await render_master(MEDIA, edit, tmp_path / "out.mp4", tmp_path / "cache", on_progress=None)

    assert combs(tmp_path / "out.mp4") < 0.1
    assert len(grey_levels(tmp_path / "out.mp4")) == 45


# --- Joins


@pytest.mark.asyncio
async def test_a_crossfade_takes_nothing_away_from_the_shots(tmp_path: Path) -> None:
    one, two = numbered(tmp_path / "one.mp4", frames=60), numbered(tmp_path / "two.mp4", frames=89)

    made = await render(tmp_path, shot(one, 0.5, 30), shot(two, 2.0, 25, join="crossfade", join_frames=10))

    seen = numbers(tmp_path / "out.mp4")
    assert made.notes == ()
    assert len(seen) == 55
    # Five pictures on each side of the join are mixed. All others are exactly the shots' own.
    assert seen[:25] == list(range(15, 40))
    assert seen[35:] == list(range(65, 85))
    assert set(seen[27:33]) == {MIXED}


@pytest.mark.asyncio
async def test_a_crossfade_uses_the_side_that_has_extra_picture(tmp_path: Path) -> None:
    one, two = numbered(tmp_path / "one.mp4", frames=60), numbered(tmp_path / "two.mp4", frames=89)

    # The second clip starts at its first picture, so the first one has to stay on for longer.
    made = await render(tmp_path, shot(one, 0, 30), shot(two, 0, 60, join="crossfade", join_frames=10))

    seen = numbers(tmp_path / "out.mp4")
    assert made.notes == ()
    assert seen[:30] == list(range(30))
    assert set(seen[33:37]) == {MIXED}
    assert seen[40:] == list(range(10, 60))


@pytest.mark.asyncio
async def test_a_crossfade_can_end_at_the_join_when_only_the_next_clip_has_extra_picture(tmp_path: Path) -> None:
    one, two = numbered(tmp_path / "one.mp4", frames=30), numbered(tmp_path / "two.mp4", frames=100)

    made = await render(tmp_path, shot(one, 0, 30), shot(two, 2.0, 40, join="crossfade", join_frames=10))

    seen = numbers(tmp_path / "out.mp4")
    assert made.notes == ()
    assert seen[:20] == list(range(20))
    assert set(seen[23:27]) == {MIXED}
    assert seen[30:] == list(range(60, 100))


@pytest.mark.asyncio
async def test_a_crossfade_without_extra_picture_becomes_a_cut_and_says_so(tmp_path: Path) -> None:
    one, two = numbered(tmp_path / "one.mp4", frames=30), numbered(tmp_path / "two.mp4", frames=60)

    made = await render(tmp_path, shot(one, 0, 30), shot(two, 0, 40, join="crossfade", join_frames=10))

    assert numbers(tmp_path / "out.mp4") == [*range(30), *range(40)]
    assert made.notes == (
        "Shot 2 follows with a plain cut: the clips have no extra picture for a crossfade of 0.3 seconds.",
    )


@pytest.mark.asyncio
async def test_a_crossfade_shows_nothing_beyond_what_was_proved(tmp_path: Path) -> None:
    """What lies beyond can be the very pictures that were found wrong."""
    one, two = numbered(tmp_path / "one.mp4", frames=89), numbered(tmp_path / "two.mp4", frames=89)
    join: dict[str, object] = {"join": "crossfade", "join_frames": 10}

    # Both clips go on, but the first was only looked at to its end here, and the second from its beginning.
    made = await render(tmp_path, shot(one, 1, 30, proved=(1, 2)), shot(two, 1, 30, proved=(1, 2), **join))
    assert numbers(tmp_path / "out.mp4") == [*range(30, 60), *range(30, 60)] and "plain cut" in made.notes[0]

    # Half a second more of the first one was looked at, and that is enough.
    made = await render(tmp_path, shot(one, 1, 30, proved=(1, 2.5)), shot(two, 1, 30, proved=(1, 2), **join))
    seen = numbers(tmp_path / "out.mp4")
    assert made.notes == () and seen[:30] == list(range(30, 60)) and set(seen[33:37]) == {MIXED}


@pytest.mark.asyncio
@pytest.mark.parametrize("side", ["before", "after"])
async def test_a_crossfade_never_shows_another_scene_of_the_clip(tmp_path: Path, side: str) -> None:
    # The scene changes to or from white right where the part that is used ends or begins.
    when = "gte(n,30)" if side == "after" else "lt(n,30)"
    white = f"drawbox=c=white:t=fill:enable='{when}'"
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=320x240:r=30:d=3,{white}", *H264, clip)
    # The other clip alone has too few spare pictures: none before it starts, and 15 after it ends.
    other = shot(numbered(tmp_path / "other.mp4", frames=60), 0, 30, join="crossfade", join_frames=10)
    ending, beginning = shot(clip, 0, 30), shot(clip, 1.0, 30, join="crossfade", join_frames=20)

    made = await render(tmp_path, *([ending, other] if side == "after" else [other, beginning]))

    assert "plain cut" in made.notes[0]
    assert max(grey_levels(tmp_path / "out.mp4")) < 200


MOVES = ["slide", "wipe", "zoom"]


@pytest.mark.asyncio
@pytest.mark.parametrize("join", MOVES)
async def test_a_moving_join_takes_nothing_away_from_the_shots(tmp_path: Path, join: str) -> None:
    one, two = numbered(tmp_path / "one.mp4", frames=60), numbered(tmp_path / "two.mp4", frames=89)

    made = await render(tmp_path, shot(one, 0.5, 30), shot(two, 2.0, 25, join=join, join_frames=10))

    seen = numbers(tmp_path / "out.mp4")
    assert made.notes == () and len(seen) == 55
    # Five pictures on each side of the join are shared. All others are exactly the shots' own.
    assert seen[:25] == list(range(15, 40))
    assert seen[35:] == list(range(65, 85))


@pytest.mark.asyncio
@pytest.mark.parametrize("join", MOVES)
async def test_a_moving_join_without_extra_picture_becomes_a_cut_and_says_so(tmp_path: Path, join: str) -> None:
    one, two = numbered(tmp_path / "one.mp4", frames=30), numbered(tmp_path / "two.mp4", frames=60)

    made = await render(tmp_path, shot(one, 0, 30), shot(two, 0, 40, join=join, join_frames=12))

    assert numbers(tmp_path / "out.mp4") == [*range(30), *range(40)]
    assert made.notes == (
        f"Shot 2 follows with a plain cut: the clips have no extra picture for a {join} of 0.4 seconds.",
    )


@pytest.mark.asyncio
async def test_the_new_shot_comes_from_the_right_and_slows_down(tmp_path: Path) -> None:
    red, blue = (tmp_path / f"{name}.mp4" for name in ("red", "blue"))
    for path in (red, blue):
        ffmpeg("-f", "lavfi", "-i", f"color={path.stem}:s=108x192:r=30:d=3", *H264, path)

    async def edges(join: str) -> list[float]:
        """How much of the picture is still red, in each of the shared ones."""
        await render(tmp_path, shot(red, 1, 30), shot(blue, 1, 30, join=join, join_frames=12))
        spots = [at / 10 for at in range(11)]
        out = tmp_path / "out.mp4"
        return [
            sum(colour_at(out, x, 0.5, number / 30 + 0.001)[0] > 128 for x in spots) / 11 for number in range(24, 36)
        ]

    for join in ("slide", "wipe"):
        left = await edges(join)
        assert left == sorted(left, reverse=True) and left[0] > 0.8 and left[-1] < 0.2
        if join == "slide":  # it begins and ends slowly
            assert left[2] - left[8] > 2 * (left[0] - left[2])


@pytest.mark.asyncio
async def test_a_dip_goes_through_black_and_keeps_the_length(tmp_path: Path) -> None:
    clip = numbered(tmp_path / "clip.mp4", frames=89)

    made = await render(tmp_path, shot(clip, 1.0, 30), shot(clip, 1.5, 30, join="dip", join_frames=12))

    levels, seen = grey_levels(tmp_path / "out.mp4"), numbers(tmp_path / "out.mp4")
    assert made.notes == ()
    assert len(seen) == 60
    assert min(levels[29:31]) < 20
    assert (seen[:24], seen[36:]) == (list(range(30, 54)), list(range(51, 75)))


@pytest.mark.asyncio
async def test_joins_that_do_not_fit_into_a_short_shot_become_cuts(tmp_path: Path) -> None:
    clip = numbered(tmp_path / "clip.mp4", frames=89)

    made = await render(
        tmp_path,
        shot(clip, 0.5, 20),
        shot(clip, 0.5, 6, join="crossfade", join_frames=20),
        shot(clip, 0.5, 20, join="crossfade", join_frames=20),
    )

    assert len(numbers(tmp_path / "out.mp4")) == 46
    assert len(made.notes) == 1 and made.notes[0].startswith("Shot 3 follows with a plain cut")


@pytest.mark.asyncio
async def test_many_joins_of_every_kind_keep_every_picture_in_place(tmp_path: Path) -> None:
    clip = numbered(tmp_path / "clip.mp4", frames=89)
    joins = ["cut", "crossfade", "crossfade", "dip", "crossfade", "cut", "dip", "crossfade"]
    joins += ["slide", "slide", "wipe", "crossfade", "zoom", "slide", "dip", "zoom", "cut", "wipe"]

    await render(tmp_path, *(shot(clip, 0.7, 30, join=join, join_frames=6) for join in joins))

    seen = numbers(tmp_path / "out.mp4")
    assert len(seen) == 30 * len(joins)
    for at in range(len(joins)):  # the middle of each shot, away from its joins
        assert seen[30 * at + 4 : 30 * at + 26] == list(range(25, 47))


# --- What is kept for later


@pytest.mark.asyncio
async def test_one_changed_shot_leaves_the_others_files_untouched(tmp_path: Path) -> None:
    clips = [moving(tmp_path / f"{at}.mp4", size="320x240", fps=str(24 + at), seconds=2) for at in range(4)]
    shots = [shot(clip, 0.5, 30, join="crossfade", join_frames=8) for clip in clips]
    first = await render(tmp_path, *shots)
    before = cache_of(tmp_path)

    new = numbered(tmp_path / "new.mp4", frames=30)
    second = await render(tmp_path, shots[0], shot(new, 0, 25, join="dip", join_frames=8), *shots[2:])

    after = cache_of(tmp_path)
    assert (first.reused_shots, second.reused_shots) == (0, 3)
    assert len(before) == 4 and len(after) == 5
    assert {name: after[name] for name in before} == before


@pytest.mark.asyncio
async def test_the_same_edit_gives_the_same_file_and_cuts_nothing_again(tmp_path: Path) -> None:
    shots = [shot(moving(tmp_path / f"{at}.mp4", size="320x240", seconds=1.5)) for at in range(2)]

    first = await render(tmp_path, *shots)
    kept = cache_of(tmp_path)
    second = await render(tmp_path, *reversed(shots))
    third = await render(tmp_path, *shots)

    assert (second.reused_shots, third.reused_shots) == (2, 2)
    assert third.sha256 == first.sha256
    assert cache_of(tmp_path) == kept


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change", [{"start_seconds": 0.1}, {"frames": 29}, {"focus": (0.2, 0.5)}], ids=["start", "length", "focus"]
)
async def test_whatever_decides_a_cut_makes_a_new_one(tmp_path: Path, change: dict[str, object]) -> None:
    one = shot(moving(tmp_path / "clip.mp4", size="320x240"))
    await render(tmp_path, one)

    made = await render(tmp_path, replace(one, **change))  # type: ignore[arg-type]

    assert made.reused_shots == 0


@pytest.mark.asyncio
async def test_a_kept_cut_that_was_damaged_is_made_again(tmp_path: Path) -> None:
    one = shot(numbered(tmp_path / "clip.mp4"), 0, 30)
    await render(tmp_path, one)
    (kept,) = (tmp_path / "cache").iterdir()
    kept.write_bytes(kept.read_bytes()[:-500])

    made = await render(tmp_path, one)

    assert made.reused_shots == 0
    assert numbers(tmp_path / "out.mp4") == list(range(30))


@pytest.mark.asyncio
async def test_a_clip_that_is_not_the_chosen_file_is_refused(tmp_path: Path) -> None:
    clip = moving(tmp_path / "clip.mp4", size="320x240")

    with pytest.raises(EditFailed) as refused:
        await render(tmp_path, replace(shot(clip), clip_sha256="0" * 64))

    assert str(refused.value) == "Shot 1 could not be cut. Its clip is not the file that was chosen."


@pytest.mark.asyncio
async def test_finished_cuts_survive_a_failure(tmp_path: Path) -> None:
    good = shot(moving(tmp_path / "good.mp4", size="320x240"))
    (tmp_path / "bad.mp4").write_text("not a video")

    with pytest.raises(EditFailed, match="Shot 2 could not be cut. This file could not be read as a video."):
        await render(tmp_path, good, shot(tmp_path / "bad.mp4"))
    kept = cache_of(tmp_path)
    made = await render(tmp_path, good)

    assert made.reused_shots == 1
    assert cache_of(tmp_path) == kept


@pytest.mark.asyncio
async def test_a_stop_in_the_middle_leaves_the_finished_cuts_and_nothing_else(tmp_path: Path) -> None:
    shots = [shot(moving(tmp_path / f"{at}.mp4", size="320x240", seconds=1.5)) for at in range(3)]
    out, cache = tmp_path / "out.mp4", tmp_path / "cache"
    out.write_bytes(b"older")
    edit = EditList(SMALL, tuple(shots))
    task = asyncio.create_task(render_master(MEDIA, edit, out, cache, on_progress=None))
    while not (cache.exists() and list(cache.glob("[!.]*"))):
        await asyncio.sleep(0.005)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert out.read_bytes() == b"older"
    assert nothing_half_done(tmp_path)
    assert (await render(tmp_path, *shots)).reused_shots >= 1


@pytest.mark.asyncio
async def test_two_workers_can_make_the_same_video_at_once(tmp_path: Path) -> None:
    shots = [shot(moving(tmp_path / f"{at}.mp4", size="320x240", seconds=1.5)) for at in range(2)]

    one, two = await asyncio.gather(render(tmp_path, *shots), render(tmp_path, *shots))

    assert one.sha256 == two.sha256 == sha256(tmp_path / "out.mp4")
    assert nothing_half_done(tmp_path)


@pytest.mark.asyncio
async def test_a_nearly_full_disk_is_said_before_anything_is_made(tmp_path: Path) -> None:
    clip = moving(tmp_path / "clip.mp4", size="320x240")
    media = Media(MEDIA.ffmpeg, MEDIA.ffprobe, disk_usage=lambda _: (10**12, 10**12 - 10**8, 10**8))

    with pytest.raises(EditFailed, match="The disk is nearly full: 0.1 GB is free and "):
        await render(tmp_path, shot(clip), media=media)

    assert not (tmp_path / "out.mp4").exists()
    assert cache_of(tmp_path) == {}


@pytest.mark.asyncio
async def test_a_disk_that_fills_up_half_way_keeps_what_is_finished(tmp_path: Path) -> None:
    shots = [shot(moving(tmp_path / f"{at}.mp4", size="320x240", seconds=1.5)) for at in range(2)]
    cache = tmp_path / "cache"

    def usage(_: Path) -> tuple[int, int, int]:
        full = cache.exists() and any(cache.glob("[!.]*"))
        return (10**12, 0, 0 if full else 10**11)

    with pytest.raises(EditFailed) as refused:
        await render(tmp_path, *shots, media=Media(MEDIA.ffmpeg, MEDIA.ffprobe, disk_usage=usage))

    assert str(refused.value).startswith("The disk is nearly full")
    assert len(cache_of(tmp_path)) == 1
    assert not (tmp_path / "out.mp4").exists()
    assert nothing_half_done(tmp_path)


def make_old(path: Path, days: float) -> None:
    then = time.time() - days * 24 * 3600
    os.utime(path, (then, then))


@pytest.mark.asyncio
async def test_cuts_that_nobody_used_for_a_month_can_be_cleared(tmp_path: Path) -> None:
    used, unused = (shot(moving(tmp_path / f"{fps}.mp4", size="320x240", fps=fps)) for fps in ("30", "25"))
    await render(tmp_path, used, unused)
    for kept in (tmp_path / "cache").iterdir():
        make_old(kept, 40)
    notes = tmp_path / "cache" / "notes.txt"
    notes.write_text("not a cut")
    make_old(notes, 40)
    await render(tmp_path, used)
    fresh = await render(tmp_path, used, shot(numbered(tmp_path / "new.mp4")))

    assert clear_unused(tmp_path / "cache") == 1

    assert (fresh.reused_shots, notes.exists()) == (1, True)
    assert (await render(tmp_path, used, unused)).reused_shots == 1


@pytest.mark.asyncio
async def test_a_cut_is_kept_as_long_as_was_asked(tmp_path: Path) -> None:
    await render(tmp_path, shot(moving(tmp_path / "clip.mp4", size="320x240")))
    (kept,) = (tmp_path / "cache").iterdir()
    make_old(kept, 5)

    assert clear_unused(tmp_path / "cache", older_than_days=6) == 0
    assert clear_unused(tmp_path / "cache", older_than_days=4) == 1
    assert clear_unused(tmp_path / "never-made") == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("one", "same"), [((0, 1), (0.0, 1.0)), ((0.3, 0.5), (0.1 + 0.2, 0.5))], ids=["whole numbers", "rounding"]
)
async def test_the_same_focus_written_in_two_ways_is_one_cut(
    tmp_path: Path, one: tuple[float, float], same: tuple[float, float]
) -> None:
    clip = moving(tmp_path / "clip.mp4", size="320x240")
    await render(tmp_path, shot(clip, focus=one))

    assert (await render(tmp_path, shot(clip, focus=same))).reused_shots == 1


@pytest.mark.asyncio
async def test_what_a_killed_worker_left_is_removed_after_a_day(tmp_path: Path) -> None:
    cache, out = tmp_path / "cache", tmp_path / "out"
    old, new, others = "0123456789abcdef", "fedcba9876543210", "someone-elses"
    ours = [cache / f".cut-{old}.mp4", cache / f".part-{old}.wav", out / f".master-{old}.mp4", out / f".part-{old}.mp4"]
    kept = [cache / f".cut-{new}.mp4", cache / f".cut-{others}.mp4"]
    kept += [out / f".part-{others}", out / ".work-plan" / "a.txt"]
    for path in [*ours, *kept, cache / ".work-old" / "mixed.wav", cache / ".work-new" / "mixed.wav"]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"half")
    for path in [*ours, *kept[1:], out / ".work-plan", cache / ".work-old"]:
        make_old(path, 2)
    edit = EditList(SMALL, (shot(moving(tmp_path / "clip.mp4", size="320x240")),))

    await render_master(MEDIA, edit, out / "out.mp4", cache, on_progress=None)

    assert not [path for path in [*ours, cache / ".work-old"] if path.exists()]
    assert not [path for path in [*kept, cache / ".work-new"] if not path.exists()]


@pytest.mark.asyncio
async def test_progress_goes_from_nothing_to_all_and_never_back(tmp_path: Path) -> None:
    shots = tuple(shot(moving(tmp_path / f"{at}.mp4", size="320x240", seconds=1.5)) for at in range(2))
    heard: list[float] = []

    await render_master(
        MEDIA, EditList(SMALL, shots), tmp_path / "out.mp4", tmp_path / "cache", on_progress=heard.append
    )

    assert heard == sorted(heard)
    assert 0 < heard[0] < 0.6 and heard[-1] == 1
    assert len(set(heard)) >= 4


def test_a_step_fills_its_whole_share_by_the_end_of_its_work() -> None:
    heard: list[float] = []
    progress = _Progress(heard.append, 4)

    first = progress.step(1, seconds=10)
    first(5)
    first(10)
    second = progress.step(3, seconds=10)
    second(5)
    second(4)
    second(99)

    assert heard == [0.125, 0.25, 0.625, 1.0]


# --- Lettering


@pytest.mark.asyncio
async def test_lettering_is_there_for_exactly_its_pictures(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=black:s=108x192:r=30:d=2", *H264, clip)
    greys = [png(tmp_path / f"{grey}.png", 108, 192, (grey, grey, grey, 255)) for grey in (80, 160, 240)]
    times = [(200, 500), (500, 1033), (1500, 9000)]
    lettering = tuple(Lettering(picture, start, end) for picture, (start, end) in zip(greys, times, strict=True))

    await render(tmp_path, shot(clip, 0, 60), lettering=lettering)

    seen = [round(level / 80) for level in grey_levels(tmp_path / "out.mp4")]
    assert seen == [0] * 6 + [1] * 9 + [2] * 16 + [0] * 14 + [3] * 15


@pytest.mark.asyncio
async def test_lettering_is_see_through_in_its_own_colours(tmp_path: Path) -> None:
    clip = two_colours(tmp_path / "clip.mp4", size="216x384", stacked=True)
    card = png(tmp_path / "card.png", 108, 192, (240, 200, 20, 255), box=(30, 20, 78, 60))

    await render(tmp_path, shot(clip, 0, 30), lettering=(Lettering(card, 0, 2000),))

    out = tmp_path / "out.mp4"
    assert colour_at(out, 0.5, 0.2, 0.5) == pytest.approx((240, 200, 20), abs=10)
    assert colour_at(out, 0.05, 0.2, 0.5) == pytest.approx((255, 0, 0), abs=12)
    assert colour_at(out, 0.5, 0.9, 0.5) == pytest.approx((0, 0, 255), abs=12)


@pytest.mark.asyncio
async def test_lettering_named_later_lies_on_top(tmp_path: Path) -> None:
    clip = moving(tmp_path / "clip.mp4", size="216x384")
    red, green, blue = (
        png(tmp_path / f"{at}.png", 108, 192, (*colour, 255))
        for at, colour in enumerate([(255, 0, 0), (0, 200, 0), (0, 0, 255)])
    )
    lettering = (Lettering(red, 0, 600), Lettering(green, 300, 1500), Lettering(blue, 800, 1200))

    await render(tmp_path, shot(clip, 0, 60), lettering=lettering)

    out = tmp_path / "out.mp4"
    seen = [colour_at(out, 0.5, 0.5, at) for at in (0.1, 0.5, 1.0, 1.3)]
    expected = [(255, 0, 0), (0, 200, 0), (0, 0, 255), (0, 200, 0)]
    for one, other in zip(seen, expected, strict=True):
        assert one == pytest.approx(other, abs=12)


@pytest.mark.asyncio
async def test_pictures_of_lettering_may_be_stored_in_different_ways(tmp_path: Path) -> None:
    # One card in colour and the next in greys: a change of format in the middle must not disturb the pictures.
    clip = numbered(tmp_path / "clip.mp4", frames=60)
    colour = png(tmp_path / "colour.png", 108, 192, (255, 255, 255, 255), box=(0, 0, 8, 8))
    ffmpeg("-i", colour, "-pix_fmt", "ya8", tmp_path / "grey.png")
    lettering = (Lettering(colour, 0, 600), Lettering(tmp_path / "grey.png", 600, 1200), Lettering(colour, 1200, 1500))

    await render(tmp_path, shot(clip, 0, 60), lettering=lettering)

    seen = numbers(tmp_path / "out.mp4")
    assert len(seen) == 60
    assert seen[45:] == list(range(45, 60))
    assert colour_at(tmp_path / "out.mp4", 0, 0, 1.0) == pytest.approx((255, 255, 255), abs=6)


@pytest.mark.asyncio
async def test_lettering_that_moves_is_shown_at_its_times_and_under_no_other(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=black:s=108x192:r=30:d=2", *H264, clip)
    # Three pictures, each of which stays until the next one: dark, light, and one that nobody asked for.
    steps = "color=c=0x505050:s=108x192:r=30:d=2,format=rgba,lutrgb=r='if(1,val)',select='eq(n,0)+eq(n,20)+eq(n,40)'"
    light = "drawbox=c=0xa0a0a0:t=fill:enable='between(t,0.6,1.3)',drawbox=c=0xf0f0f0:t=fill:enable='gt(t,1.3)'"
    moves = tmp_path / "moves.nut"
    ffmpeg("-f", "lavfi", "-i", f"{steps},{light},format=yuva420p", "-fps_mode", "passthrough", "-c:v", "ffv1", moves)
    still = png(tmp_path / "still.png", 108, 192, (80, 80, 80, 255))
    lettering = (Lettering(still, 1700, 1800), Lettering(still, 200, 500, moves), Lettering(still, 600, 1000, moves))

    await render(tmp_path, shot(clip, 0, 60), lettering=lettering)

    seen = [round(level / 80) for level in grey_levels(tmp_path / "out.mp4")]
    assert seen == [0] * 6 + [1] * 9 + [0] * 3 + [1] * 2 + [2] * 10 + [0] * 21 + [1] * 3 + [0] * 6


@pytest.mark.asyncio
async def test_a_hundred_letterings(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=black:s=108x192:r=30:d=4", *H264, clip)
    white = png(tmp_path / "white.png", 108, 192, (255, 255, 255, 255))

    cards = tuple(Lettering(white, at * 40, at * 40 + 20) for at in range(100))
    await render(tmp_path, shot(clip, 0, 120), lettering=cards)

    assert len(grey_levels(tmp_path / "out.mp4")) == 120


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("size", "pixel", "sentence"),
    [
        ((200, 100), (255, 255, 255, 255), "Lettering 1 is 200 by 100, but the video is 108 by 192."),
        ((108, 192), (255, 255, 255), "Lettering 1 is not see-through, so it would hide the video."),
    ],
)
async def test_lettering_that_does_not_fit_is_refused(
    tmp_path: Path, size: tuple[int, int], pixel: tuple[int, ...], sentence: str
) -> None:
    card = png(tmp_path / "card.png", *size, pixel)

    with pytest.raises(EditFailed) as refused:
        await render(tmp_path, shot(moving(tmp_path / "clip.mp4")), lettering=(Lettering(card, 0, 500),))

    assert str(refused.value) == sentence


@pytest.mark.asyncio
async def test_lettering_after_the_end_is_noted(tmp_path: Path) -> None:
    card = png(tmp_path / "card.png", 108, 192, (255, 255, 255, 255))

    made = await render(tmp_path, shot(moving(tmp_path / "clip.mp4")), lettering=(Lettering(card, 1000, 2000),))

    assert made.notes == ("Lettering 1 comes after the video has ended, so it is not shown.",)


# --- Sound and picture together, and odd names


@pytest.mark.asyncio
async def test_sound_and_picture_meet_at_the_same_moment(tmp_path: Path) -> None:
    # White from picture 75 on, a tone from 2.5 seconds on.
    white = "drawbox=c=white:t=fill:enable='gte(n,75)'"
    ffmpeg("-f", "lavfi", "-i", f"color=black:s=216x384:r=30:d=4,{white}", *H264, tmp_path / "clip.mp4")
    speech = Speech(sound(tmp_path / "speech.wav", 1), 2500)

    await render(tmp_path, shot(tmp_path / "clip.mp4", 0, 120), speech=(speech,))

    out = tmp_path / "out.mp4"
    assert [level > 128 for level in grey_levels(out)].index(True) == 75
    assert level(out, 2.4, 2.49) < -50
    assert level(out, 2.51, 2.6) > -25


SNARE = "0.7*(random(0)-0.5)*exp(-18*mod(t+0.5,1))"
HAT = "0.25*(random(1)-0.5)*exp(-60*mod(t,0.125))"
PAD = "0.04*(sin(2*PI*330*t)+sin(2*PI*415*t)+sin(2*PI*494*t))"
KICK = "0.8*sin(2*PI*(50+60*exp(-30*mod(t,0.5)))*mod(t,0.5))*exp(-7*mod(t,0.5))"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tune",
    [SNARE, f"{SNARE}+{HAT}", f"{SNARE}*1.3+{PAD}", f"{KICK}+{SNARE}+{HAT}"],
    ids=["snare", "snare and hat", "clap over pad", "drums"],
)
async def test_music_with_hard_beats_keeps_to_the_limits_in_the_finished_file(tmp_path: Path, tune: str) -> None:
    # Coding the sound makes such beats higher than they were.
    ffmpeg("-f", "lavfi", "-i", f"aevalsrc='{tune}':d=8:s=44100", "-ac", "2", tmp_path / "tune.wav")
    clip = moving(tmp_path / "clip.mp4", size="128x128", seconds=8)

    await render(tmp_path, shot(clip, 0, 240), music=Music(tmp_path / "tune.wav"))

    loudness, peak = loud(tmp_path / "out.mp4")
    assert peak <= -1
    assert loudness == pytest.approx(-14, abs=1)


@pytest.mark.asyncio
async def test_odd_names_work_everywhere(tmp_path: Path) -> None:
    folder = tmp_path / "it's a \"100%\" %03d, [odd]; #1? שלום 🎬"
    folder.mkdir()
    clip = numbered(folder / "-clip %d.mp4", frames=60)
    card = png(folder / "-card, 'x' %d.png", 108, 192, (255, 255, 255, 0))
    edit = EditList(
        SMALL,
        (shot(clip), shot(clip, 0.5, 30, join="crossfade", join_frames=6)),
        speech=(Speech(sound(folder / "-voice 'é'.wav", 1), 500),),
        music=Music(sound(folder / "-tune: 5%.mp3", 1, hz=300)),
        lettering=(Lettering(card, 0, 900), Lettering(card, 900, 1500)),
    )

    await render_master(MEDIA, edit, folder / "-out %d.mp4", folder / "-cache", on_progress=None)

    assert len(numbers(folder / "-out %d.mp4")) == 60


def test_impossible_edits_are_not_accepted() -> None:
    clip = Path("clip.mp4")
    with pytest.raises(ValueError):
        CutShot(clip, "0" * 64, 0, 0)
    with pytest.raises(ValueError):
        CutShot(clip, "0" * 64, -1, 10)
    with pytest.raises(ValueError):
        Lettering(clip, 500, 500)
    with pytest.raises(ValueError):
        EditList(SMALL, ())
    with pytest.raises(ValueError):
        Frame(1081, 1920)
