"""Where the headline, the captions and a picture that is shown whole stand, so that none of them hides another."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from salience.studio.contracts import Aspect
from salience.studio.edit.editlist import CutShot, EditList, Lettering, frame_for
from salience.studio.edit.master import render_master
from salience.studio.edit.shots import file_sha256
from salience.studio.finish import assembled, edit
from salience.studio.lettering import DRAWN, Shown
from salience.studio.placing import arranged, drawn_rows, layout_for, safe_lines
from salience.studio.production import Piece, Shot, VideoSettings, recipe
from support.studio_bench import bench, media, step
from support.studio_clips import H264, ffmpeg, needs_ffmpeg, png
from support.studio_productions import intent, production, take
from support.studio_standins import Eye, Motion, Titles

WHITE = (255, 255, 255, 255)
# As tall as the Mac's own lettering draws a headline of two lines and a caption of three.
HEADLINE, CAPTION = 220, 218


@pytest.mark.parametrize(("aspect", "top", "bottom"), [("9:16", 288, 1248), ("4:5", 67, 963), ("1:1", 54, 1026)])
def test_text_and_picture_have_places_of_their_own(aspect: Aspect, top: int, bottom: int) -> None:
    layout = layout_for(frame_for(aspect), (1080, 608), HEADLINE, CAPTION)
    assert layout is not None and 0.7 < layout.scale <= 1 and layout.top % 2 == 0
    assert top <= layout.headline_bottom - HEADLINE * layout.scale and layout.headline_bottom < layout.top
    assert layout.top + 608 * layout.share < layout.caption_top and layout.caption_top + CAPTION * layout.scale <= bottom


def test_the_picture_moves_no_further_than_the_text_needs() -> None:
    upright = layout_for(frame_for("9:16"), (1080, 608), 0, 100)
    assert upright is not None and upright.scale == 1 and 1240 <= upright.caption_top + 100 <= 1248
    # In a square one there is room below it, so it stays in the middle.
    middle = layout_for(frame_for("1:1"), (1080, 608), 0, 100)
    assert middle is not None and abs(middle.top - (1080 - 608) / 2) <= 2


@pytest.mark.parametrize("size", [(1080, 720), (1080, 810), (1080, 864)])  # films in 3:2, 4:3 and 5:4
def test_a_higher_picture_is_made_as_much_smaller_as_the_text_needs(size: tuple[int, int]) -> None:
    layout = layout_for(frame_for("9:16"), size, HEADLINE, CAPTION)
    assert layout is not None and 0.7 <= layout.share < 1 and layout.scale >= 0.69
    height = size[1] * layout.share
    assert 268 <= layout.headline_bottom - HEADLINE * layout.scale and layout.headline_bottom < layout.top
    assert layout.top + height < layout.caption_top and layout.caption_top + CAPTION * layout.scale <= 1248
    # Without a headline there is more room for both.
    alone = layout_for(frame_for("9:16"), size, 0, CAPTION)
    assert alone is not None and alone.share > layout.share


@pytest.mark.parametrize("size", [(1080, 1080), (608, 1080)])
def test_where_even_that_does_not_help_everything_stays_in_its_place(size: tuple[int, int]) -> None:
    assert layout_for(frame_for("9:16"), size, HEADLINE, CAPTION) is None
    assert layout_for(frame_for("9:16"), size, 0, CAPTION) is not None  # a caption alone has room beside it


def lettered(folder: Path) -> tuple[Path, Path]:
    return (
        png(folder / "headline.png", 1080, 1920, WHITE, box=(100, 550, 980, 550 + HEADLINE)),
        png(folder / "caption.png", 1080, 1920, WHITE, box=(100, 1030, 980, 1030 + CAPTION)),
    )


def cuts(folder: Path, *framings: str) -> tuple[CutShot, ...]:
    clip = folder / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=green:s=1280x720:r=30:d=3", *H264, clip)
    sha256 = file_sha256(clip)
    return tuple(CutShot(clip, sha256, 0, 30, framing=one) for one in framings)  # type: ignore[arg-type]


@needs_ffmpeg
@pytest.mark.asyncio
async def test_no_text_lies_on_a_picture_that_is_shown_whole(tmp_path: Path) -> None:
    headline, caption = lettered(tmp_path)
    shown = (
        Shown("Headline", Lettering(headline, 0, 1500), "headline"),
        Shown("A caption", Lettering(caption, 0, 2000)),
    )
    plain = EditList(frame_for("9:16"), cuts(tmp_path, "whole", "whole"))
    placed_edit, placed = await arranged(media(), plain, shown, tmp_path)
    (top,) = {one.top for one in placed_edit.shots}
    assert top is not None and placed_edit.lettering == tuple(one.piece for one in placed) and len(placed) == 2
    above, below = [await drawn_rows(media(), one.piece.picture, tmp_path) for one in placed]
    assert 268 <= above[0] < above[1] <= top and top + 608 <= below[0] < below[1] <= 1248
    # And so it is in the video: green all over the middle, with nothing white in it.
    out = tmp_path / "out.mp4"
    await render_master(media(), placed_edit, out, tmp_path / "cache")
    look = f"crop=1080:600:0:{top + 4},scale=54:30:flags=area,format=rgb24"
    ffmpeg("-i", out, "-vf", look, "-frames:v", 1, "-f", "rawvideo", tmp_path / "middle.raw")
    assert max((tmp_path / "middle.raw").read_bytes()[::3]) < 60


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_caption_moves_only_at_the_cut_between_two_framings(tmp_path: Path) -> None:
    _, caption = lettered(tmp_path)
    shown = (Shown("Over both", Lettering(caption, 500, 2500)),)
    plain = EditList(frame_for("9:16"), cuts(tmp_path, "fill", "whole", "whole"))
    placed_edit, placed = await arranged(media(), plain, shown, tmp_path)
    assert [placed_edit.shown(one.piece) for one in placed] == [(15, 30), (30, 75)]
    assert placed[0].piece.picture == caption and placed[1].piece.picture != caption
    assert {one.text for one in placed} == {"Over both"} and placed_edit.shots[0].top is None
    # It can be read in both: it is as large as it was, or not much smaller.
    rows = await drawn_rows(media(), placed[1].piece.picture, tmp_path)
    assert rows[1] - rows[0] > 0.7 * CAPTION


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_headline_takes_room_only_in_the_shots_in_which_it_shows(tmp_path: Path) -> None:
    headline, caption = lettered(tmp_path)
    shown = (
        Shown("Headline", Lettering(headline, 0, 900), "headline"),
        Shown("First", Lettering(caption, 0, 2000)),
        Shown("Second", Lettering(caption, 2000, 3000)),
    )
    first, second, third = cuts(tmp_path, "whole", "whole", "whole")
    # The first two are pieces of one shot, so the picture keeps its place from one to the other.
    shots = (replace(first, number=1), replace(second, number=1), replace(third, number=2))
    placed_edit, placed = await arranged(media(), EditList(frame_for("9:16"), shots), shown, tmp_path)
    tops = [one.top for one in placed_edit.shots]
    assert tops[0] == tops[1] and None not in tops and len(placed) == 3
    rows = [await drawn_rows(media(), one.piece.picture, tmp_path) for one in placed]
    # All captions have one size, though only the first shot needs it to be smaller.
    assert rows[2][1] - rows[2][0] == rows[1][1] - rows[1][0] < 0.9 * CAPTION


@needs_ffmpeg
@pytest.mark.asyncio
async def test_captions_have_one_size_beside_pictures_of_every_shape(tmp_path: Path) -> None:
    _, caption = lettered(tmp_path)
    wide, tall = tmp_path / "wide.mp4", tmp_path / "tall.mp4"
    for clip, size in ((wide, "1280x720"), (tall, "640x512")):
        ffmpeg("-f", "lavfi", "-i", f"color=green:s={size}:r=30:d=2", *H264, clip)
    shots = tuple(CutShot(clip, file_sha256(clip), 0, 30, framing="whole") for clip in (wide, tall, wide))
    shown = tuple(Shown(f"{at}", Lettering(caption, at * 1000, at * 1000 + 1000)) for at in range(3))
    _, placed = await arranged(media(), EditList(frame_for("9:16"), shots), shown, tmp_path)
    rows = [await drawn_rows(media(), one.piece.picture, tmp_path) for one in placed]
    (height,) = {last - first for first, last in rows}
    assert 0.69 * CAPTION < height < 0.95 * CAPTION


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_smaller_picture_is_shown_as_small_as_it_was_placed(tmp_path: Path) -> None:
    headline, caption = lettered(tmp_path)
    clip = tmp_path / "old.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=green:s=640x480:r=30:d=2", *H264, clip)
    shown = (
        Shown("Headline", Lettering(headline, 0, 1000), "headline"),
        Shown("A caption", Lettering(caption, 0, 1000)),
    )
    plain = EditList(frame_for("9:16"), (CutShot(clip, file_sha256(clip), 0, 30, framing="whole"),))
    placed_edit, placed = await arranged(media(), plain, shown, tmp_path)
    (shot,) = placed_edit.shots
    assert shot.top is not None and 0.7 <= shot.share < 1
    above, below = [await drawn_rows(media(), one.piece.picture, tmp_path) for one in placed]
    assert above[1] <= shot.top and shot.top + 810 * shot.share <= below[0]
    out = tmp_path / "out.mp4"
    await render_master(media(), placed_edit, out, tmp_path / "cache")
    ffmpeg("-i", out, "-vf", "scale=108:192:flags=area,format=gray", "-frames:v", 1, "-f", "rawvideo", tmp_path / "g")
    grey = (tmp_path / "g").read_bytes()
    line = grey[108 * round(shot.top / 10 + 30) :][:108]
    # Bright green in the middle, and its dark copy on both sides.
    left = round(108 * (1 - shot.share) / 2)
    assert min(line[left + 2 : 108 - left - 2]) > 1.3 * max(*line[: left - 2], *line[108 - left + 2 :])


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("framings", "span", "expected"),
    [
        (("whole", "fill"), (0, 1200), [(0, 36)]),  # it keeps its place over the shot that fills the frame
        (("fill", "whole"), (0, 1200), [(0, 30)]),  # there it would lie on the picture, so it ends at the cut
        (("whole", "fill"), (800, 2000), [(30, 60)]),  # or its first place would be on the picture
        (("whole", "fill"), (0, 1400), [(0, 30), (30, 42)]),  # long enough to be read in its other place
    ],
)
async def test_a_text_does_not_flicker_at_a_cut(
    tmp_path: Path, framings: tuple[str, str], span: tuple[int, int], expected: list[tuple[int, int]]
) -> None:
    # Its own place is one in which it lies on a whole picture.
    caption = png(tmp_path / "caption.png", 1080, 1920, WHITE, box=(100, 940, 980, 940 + CAPTION))
    plain = EditList(frame_for("9:16"), cuts(tmp_path, *framings))
    shown = (Shown("A caption", Lettering(caption, *span)),)
    placed_edit, placed = await arranged(media(), plain, shown, tmp_path)
    assert [placed_edit.shown(one.piece) for one in placed] == expected


@needs_ffmpeg
@pytest.mark.asyncio
async def test_over_what_fills_the_frame_text_stays_as_it_was(tmp_path: Path) -> None:
    headline, caption = lettered(tmp_path)
    shown = (
        Shown("Headline", Lettering(headline, 0, 900), "headline"),
        Shown("A caption", Lettering(caption, 0, 900)),
    )
    plain = EditList(frame_for("9:16"), cuts(tmp_path, "fill", "whole"))
    placed_edit, placed = await arranged(media(), plain, shown, tmp_path)
    assert placed == shown and placed_edit.shots == plain.shots  # both are gone before the whole one comes


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize("keeps_places", [None, True, False])
async def test_a_video_with_a_whole_shot_is_put_together_with_its_text_beside_it(
    keeps_places: bool | None, tmp_path: Path
) -> None:
    """Whether it stands still, moves in the place that it was given, or was moved to another by a careless tool."""
    motion = Motion()
    motion.keeps_places = bool(keeps_places)
    on = bench(tmp_path, [Titles(), Eye(), *([motion] if keeps_places is not None else [])])
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=6", *H264, clip)
    sha256 = await on.files.keep(clip)
    settings = VideoSettings(music="none", aspect="9:16")
    shots = tuple(Shot(shot_id=name, wanted=f"A {name} thing", search=("a thing",), seconds=4) for name in "abc")
    video = await on.store.create(
        production(
            lines=(), music=None, headline="A headline", settings=settings, shots=shots, intent=intent(duration_seconds=12)
        )
    )
    whole = (Piece(start_seconds=0, seconds=4.5, framing="whole"),)
    for shot in video.shots:
        part = f"shot:{shot.shot_id}"
        one = take(video, part, recipe(video, part), file_sha256=sha256, seconds=4.5, pieces=whole)
        on.store._takes[one.take_id] = one  # type: ignore[attr-defined]
    at = step(on, video)
    render = await edit(at)
    assert next(check.status for check in render.checks if check.name == DRAWN) == "pass"
    if keeps_places is not None:
        place = motion.orders[0].texts[0].place
        top, bottom = safe_lines(frame_for("9:16"))
        assert place is not None and top <= place.top < place.bottom < (top + bottom) / 2
    over = "The tool that moves lettering put “A headline” over the picture, and not beside it."
    assert any(over in check.says for check in render.checks) == (keeps_places is False)
    assert (await edit(at)).render_id == render.render_id
    assert assembled(video, await at.takes()).takes
