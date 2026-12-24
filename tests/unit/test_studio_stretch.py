"""What the search saw inside a stretch counts for it, whatever it was. FFmpeg and the eye are stand-ins here, and the
clip is one that a tool made, which is always one stretch."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from salience.studio import clips, eyes, proving
from salience.studio.contracts import Check, ShotOrder
from salience.studio.edit.measure import ClipFacts
from salience.studio.eyes import Look, Seen
from salience.studio.takes import Verdict
from support.studio_bench import bench, step
from support.studio_productions import production
from support.studio_standins import Eye, Footage

pytestmark = pytest.mark.asyncio

Says = Callable[[str, float], dict[str, Any]]
GOOD = {"shows": "x", "matches": True, "harm": "none", "focus": (0.5, 0.5), "overlay": "none", "made": "filmed"}


async def judged(
    folder: Path, patch: pytest.MonkeyPatch, says: Says, *, seconds: float = 20.0, decides: bool = False
) -> tuple[Verdict, list[tuple[str, float]]]:
    """A film of one scene, and the pictures that were asked about. `says` tells what one of them is unlike `GOOD`."""
    asked: list[tuple[str, float]] = []

    async def pictures(_: Any, path: Path, moments: list[float], to: Path, part: Any = None) -> list[Path]:
        assert part is None, "only a finished file is judged by a part of its picture"
        return [Path(f"/{to.name}/{moment:.3f}") for moment in moments]

    async def look(_: Any, video: Any, picture: Path, wanted: str, to: Path, clip: Path | None = None) -> Look:
        asked.append((picture.parent.name, float(picture.name)))
        seen = Seen.model_validate(GOOD | says(*asked[-1]))
        return Look(seen, SimpleNamespace(by_itself=0.4, camera=0) if clip else None)  # type: ignore[arg-type]

    def always(answer: Any) -> Callable[..., Any]:
        async def given(*_: Any, **__: Any) -> Any:
            return answer

        return given

    well = Check(name="plays", status="pass", says="It plays.", by="ffmpeg")
    stand_ins = {"cuts": [], "dissolves": (), "facts": ClipFacts(seconds, 1080, 1920, 30.0, True, "h264"), "check_clip": [well]}
    for name, answer in stand_ins.items():
        patch.setattr(clips, name, always(answer))
    patch.setattr(proving, "_cut_out", always(Path("/part")))
    for module in (eyes, proving):
        patch.setattr(module, "pictures", pictures)
        patch.setattr(module, "look_at", look)
    video = production()
    at = step(bench(folder, [Footage([], origin="generated"), Eye()]), video)
    at.a_person_decides = decides
    order = ShotOrder(wanted="A robot arm welds", seconds=6.25, aspect="9:16")
    take: Any = SimpleNamespace(order=order, tool_id="stand-in-shot", source=None, tool_name="Library", part="shot:arm")
    return await clips._judged(at, video, take, Path("/film"), folder), asked


@pytest.mark.parametrize(
    "bad", [{"made": "drawn"}, {"overlay": "seen"}, {"harm": "unclear"}, {"matches": False}], ids=str
)
async def test_what_the_search_saw_wrong_inside_a_stretch_is_not_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any]
) -> None:
    """The fresh pictures of the proof lie between those, and look right."""
    shown = {6.25, 11.25}  # on both sides of the one in the middle, which looks right
    found, asked = await judged(
        tmp_path, monkeypatch, lambda where, at: bad if where == "search" and at in shown else {}
    )
    assert {("search", at) for at in shown} <= set(asked)
    # Another stretch of the film has none of them.
    assert found.good and found.seconds is not None
    assert not [at for at in shown if found.start_seconds <= at <= found.start_seconds + found.seconds]


async def test_when_every_stretch_has_something_wrong_the_clip_is_refused_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrong = {3.75, 6.25, 11.25, 13.75, 16.25}
    found, _ = await judged(
        tmp_path, monkeypatch, lambda where, at: {"made": "drawn"} if where == "search" and at in wrong else {}
    )
    assert not found.good and "drawn" in found.reason


async def test_a_picture_that_does_not_show_it_is_counted_in_the_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # In a film of 8 seconds this one lies inside whatever stretch is taken.
    def says_no(where: str, at: float) -> dict[str, Any]:
        return {"matches": False} if where == "search" and at == 4.5 else {}

    found, _ = await judged(tmp_path, monkeypatch, says_no, seconds=8)
    says = next(check.says for check in found.checks if check.name == "shows_what_was_asked")
    assert found.good and says == "5 of 6 pictures from it show what was asked for."


async def test_the_clip_itself_is_shown_once_however_much_is_known(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found, asked = await judged(tmp_path, monkeypatch, lambda where, at: {}, seconds=8.0)
    assert found.good and [where for where, _ in asked].count("proof") >= 1
    assert "motion" not in found.reason and any(check.name == "moves_by_itself" for check in found.checks)
