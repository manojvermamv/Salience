"""A shot that is made of a few pieces of one film: what a take says of them, and how the edit cuts them."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from salience.studio import inspect
from salience.studio.finish import assembled, edit_list
from salience.studio.pieces import shared_out
from salience.studio.production import Piece, Take, recipe
from salience.studio.rights import credits_of
from support.studio_bench import bench, step
from support.studio_clips import needs_ffmpeg, two_colours
from support.studio_productions import intent, production, take
from support.studio_standins import Titles


def piece(start: float, seconds: float, across: float = 0.5) -> Piece:
    return Piece(start_seconds=start, seconds=seconds, focus=(across, 0.5))


def shot_take(*pieces: Piece, **fields: Any) -> Take:
    video = production()
    whole = {"seconds": sum(one.seconds for one in pieces), "start_seconds": pieces[0].start_seconds}
    return take(video, "shot:arm", recipe(video, "shot:arm"), pieces=pieces, **whole | fields)


def test_a_take_from_before_there_were_pieces_is_one_stretch() -> None:
    old = take(production(), "shot:arm", "a" * 64, seconds=4.5, start_seconds=2, focus=(0.2, 0.6))
    document = old.model_dump(mode="json")
    del document["pieces"]
    read = Take.model_validate(document)
    assert read == old and read.stretches == (Piece(start_seconds=2, seconds=4.5, focus=(0.2, 0.6)),)


@pytest.mark.parametrize(
    ("lengths", "frames", "shares"),
    [
        ((4, 4, 4), 360, [(0, 120), (1, 120), (2, 120)]),
        ((4, 3, 5), 333, [(0, 111), (1, 83), (2, 139)]),  # each a little shorter than it could be
        ((4, 3, 5), 150, [(2, 150)]),  # the shot became shorter: no more pieces than it needs, and the longest ones
        ((4, 3, 5), 240, [(0, 107), (2, 133)]),
        ((3, 3), 182, [(0, 91), (1, 91)]),  # a picture more than there is, as for a clip that is a little short
    ],
)
def test_the_time_of_a_shot_is_shared_out_among_its_pieces(
    lengths: tuple[int, ...], frames: int, shares: list[tuple[int, int]]
) -> None:
    pieces = [piece(10 * number, seconds) for number, seconds in enumerate(lengths)]
    assert shared_out(shot_take(*pieces), frames, 30) == [(pieces[number], share) for number, share in shares]


async def pieces_world(folder: Path) -> tuple[Any, Any, list[Take]]:
    on = bench(folder, [Titles()])
    video = await on.store.create(production(lines=(), music=None, intent=intent(duration_seconds=12)))
    pieces, sha256 = (piece(0, 2.2), piece(3, 2.2)), await on.files.keep(two_colours(folder / "one.mp4"))
    takes = [
        take(video, "shot:arm", recipe(video, "shot:arm"), file_sha256=sha256, seconds=4.4, pieces=pieces),
        *(
            take(video, part, recipe(video, part), file_sha256=sha256, seconds=4.5)
            for part in ("shot:check", "shot:street")
        ),
    ]
    return step(on, video), video, takes


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize(("second", "status"), [(True, "pass"), (False, "fail"), (None, "not_checked")])
async def test_every_piece_is_looked_at_in_the_finished_video(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second: bool | None, status: str
) -> None:
    at, video, takes = await pieces_world(tmp_path)
    looked: list[tuple[float, float]] = []

    async def prove(_: Any, __: Any, path: Path, start: float, length: float, *___: Any, **____: Any) -> Any:
        looked.append((start, length))
        return SimpleNamespace(shows=second if start == 2 else True, seen=())

    monkeypatch.setattr(inspect, "prove", prove)
    assembly = assembled(video, takes)
    whole, _ = await inspect.laid_over(at, assembly, tmp_path)
    checks, _ = await inspect._shots(at, assembly, whole, tmp_path / "v.mp4", tmp_path)
    assert looked[:4] == [(0, 2), (2, 2), (4, 4), (8, 4)]
    assert next(check.status for check in checks if check.name == "shots_show_it") == status


def test_a_film_is_credited_once_however_often_it_is_shown() -> None:
    source = {
        "item": "a", "page_url": "https://x.example/a", "title": "A film", "author": "Ada", "licence": "cc0",
        "licence_url": None, "read_at": "2026-12-01T00:00:00Z",
    }  # fmt: skip
    video = production()
    used = {part: take(video, part, "a" * 64, source=source) for part in ("shot:arm", "shot:street")}
    (line,) = credits_of(video, used)
    assert line.startswith("Shot 1, Shot 3: “A film” by Ada.")


@needs_ffmpeg
@pytest.mark.asyncio
async def test_the_edit_cuts_the_pieces_itself(tmp_path: Path) -> None:
    clip = two_colours(tmp_path / "one.mp4")
    on = bench(tmp_path / "studio", [Titles()])
    video = await on.store.create(production(lines=(), music=None, headline="", intent=intent(duration_seconds=12)))
    sha256 = await on.files.keep(clip)
    pieces = (piece(0, 2.2), piece(3, 2.2, 0.2))
    takes = [
        take(video, "shot:arm", recipe(video, "shot:arm"), file_sha256=sha256, seconds=4.4, pieces=pieces),
        *(
            take(video, part, recipe(video, part), file_sha256=sha256, seconds=4.5)
            for part in ("shot:check", "shot:street")
        ),
    ]
    at = step(on, video)
    made = await edit_list(at, assembled(video, takes), tmp_path)
    cut = [(one.start_seconds, one.frames, one.focus, one.join) for one in made.shots]
    assert cut[:2] == [(0, 60, (0.5, 0.5), "cut"), (3, 60, (0.2, 0.5), "cut")]
    assert len(made.shots) == 4 and made.frames == 360
    # What goes wrong with the fourth cut is told of the third shot, which is what a person knows.
    assert [made.number_of(at) for at in range(4)] == [1, 1, 2, 3]
