"""A film that is only told: its scenes, how long they last, and what the eye says of each. FFmpeg and the eye are
stand-ins, so a whole film is judged in a moment."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from salience.studio import clips, eyes, film, proving
from salience.studio.contracts import Check, ShotOrder
from salience.studio.edit.measure import ClipFacts
from salience.studio.eyes import Look, Seen
from salience.studio.takes import Verdict
from support.studio_bench import bench, step
from support.studio_productions import intent, production
from support.studio_standins import Eye, Footage

GOOD = {"shows": "a robot", "matches": True, "harm": "none", "focus": (0.5, 0.5), "overlay": "none", "made": "filmed"}
NO = {"matches": False, "shows": "a map"}


@dataclass
class Film:
    """Its scenes, each with how long it lasts and what the eye says of it."""

    scenes: list[tuple[float, dict[str, Any]]]
    still: frozenset[int] = frozenset()  # the scenes that stand still
    asked: list[float] = field(default_factory=list)
    with_clip: int = 0
    size: tuple[int, int] = (1080, 1920)  # of its pictures; the video is upright, so nothing of these is cut off
    crops: list[tuple[float, float]] = field(default_factory=list)  # the moment and the place across of each crop
    not_judged: int | None = None  # which crop of the first scene the eye will not judge, counted from 1
    dissolves: tuple[tuple[float, float], ...] = ()  # from when to when one scene comes slowly out of another
    refused: list[float] = field(default_factory=list)  # and when that was
    clips: list[float | None] = field(default_factory=list)  # where each piece that the eye was given lies across

    @property
    def ends(self) -> list[float]:
        return [sum(seconds for seconds, _ in self.scenes[: at + 1]) for at in range(len(self.scenes))]

    def scene(self, moment: float) -> int:
        return next(at for at, end in enumerate(self.ends) if moment < end)


async def judged(
    folder: Path, patch: pytest.MonkeyPatch, one: Film, *, seconds: float = 11.1, origin: str = "recorded", **more: Any
) -> Verdict:
    async def cuts(*_: Any) -> tuple[float, ...]:
        return tuple(one.ends[:-1])

    async def facts(*_: Any) -> Any:
        return ClipFacts(one.ends[-1], *one.size, 30.0, True, "h264")

    async def check_clip(*_: Any, start_seconds: float, seconds: float, needs_motion: bool) -> list[Check]:
        assert one.scene(start_seconds) == one.scene(start_seconds + seconds - 0.01), "a piece has a cut in it"
        status = "fail" if one.scene(start_seconds) in one.still else "pass"
        return [Check(name="not_frozen", status=status, says="It was measured.", by="ffmpeg")]

    async def cut_out(wish: Any, start: float, seconds: float, focus: tuple[float, float] | None = None) -> Path:
        return Path("/part") if focus is None else Path(f"/crop/{start}/{focus[0]}")

    async def pictures(_: Any, path: Path, moments: list[float], to: Path, part: Any = None) -> list[Path]:
        assert part is None, "only a finished file is judged by a part of its picture"
        if path.parts[1] != "crop":
            return [Path(f"/{to.name}/{moment:.3f}") for moment in moments]
        return [Path(f"/cropped/{path.parts[3]}/{float(path.parts[2]) + moment:.3f}") for moment in moments]

    async def look(_: Any, video: Any, picture: Path, wanted: str, to: Path, clip: Path | None = None) -> Look:
        moment = float(picture.name)
        across = float(picture.parts[2]) if picture.parts[1] == "cropped" else None
        if across is None:
            assert moment not in one.asked, "a picture is asked about twice"
            one.asked.append(moment)
        else:
            assert (moment, across) not in one.crops, "a crop is asked about twice"
            one.crops.append((moment, across))
        one.with_clip += clip is not None
        if clip is not None:
            one.clips.append(across)
        says = one.scenes[one.scene(moment)][1]
        begins = one.ends[one.scene(moment)] - one.scenes[one.scene(moment)][0]
        # A scene can come out of the one before slowly, which no cut tells.
        into = moment - begins
        is_early = into < says.get("fades_in", 0) or into > says.get("is_shown_until", 99)
        is_early = is_early or any(from_ <= into < to for from_, to in says.get("wrong_at", ()))
        ours = {"names", "after_the_first", "wrong_at", "fades_in", "is_shown_until", "look", "by_itself"}
        ours |= {"stands_at", "in_crop"}
        told = NO if is_early else {name: value for name, value in says.items() if name not in ours}
        if across is not None and not is_early:
            place = says.get("stands_at", across)
            place = place(into) if callable(place) else place
            told = {**(told if abs(place - across) < 0.158 else NO), **says.get("in_crop", {})}
        if across is None and "names" in says:
            told["focus"] = (says["names"](into), 0.5)
        if across is None and "after_the_first" in says and sum(one.scene(at) == one.scene(moment) for at in one.asked) > 1:
            told |= says["after_the_first"]
        if across is not None and one.scene(moment) == 0:
            if sum(one.scene(at) == 0 for at, _ in one.crops) == one.not_judged:
                one.refused.append(moment)
                told = {"judged": False, "matches": False, "harm": "unclear"}
        seen = Seen.model_validate(GOOD | told)
        by_itself = says.get("by_itself", 0.4)
        return Look(seen, SimpleNamespace(by_itself=by_itself, camera=0) if clip else None)  # type: ignore[arg-type]

    async def looks(_: Any, path: Path, moments: list[float]) -> list[bytes]:
        """White where a scene shows it and blue where it does not, or as the scene says."""
        found = []
        for moment in moments:
            says = one.scenes[one.scene(moment)][1]
            look = says.get("look", 40 if says.get("matches") is False else 230)
            found.append(bytes([look(moment) if callable(look) else look] * 12))
        return found

    async def dissolves(*_: Any) -> tuple[tuple[float, float], ...]:
        return one.dissolves

    patch.setattr(film, "looks", looks)
    patch.setattr(clips, "dissolves", dissolves)
    for name, stand_in in (("cuts", cuts), ("facts", facts), ("check_clip", check_clip)):
        patch.setattr(clips, name, stand_in)
    patch.setattr(proving, "_cut_out", cut_out)
    patch.setattr(film, "check_clip", check_clip)
    for module in (eyes, proving):
        patch.setattr(module, "pictures", pictures)
        patch.setattr(module, "look_at", look)
    video = production(intent=intent(**more.pop("goal", {})))
    at = step(bench(folder, [Footage([], origin=origin), Eye()]), video)
    at.a_person_decides = more.pop("decides", False)
    if (looked := more.pop("looked", None)) is not None:
        at.looked = looked
    title = more.pop("title", None)
    source = SimpleNamespace(title=title) if title else None
    order = ShotOrder(wanted="A robot arm welds", seconds=seconds + 0.25, aspect="9:16")
    take: Any = SimpleNamespace(
        order=order, tool_id="stand-in-shot", source=source, tool_name="Library", part="shot:arm"
    )
    return await clips._judged(at, video, take, Path("/film"), folder, **more)


def check(found: Verdict, name: str) -> Check:
    (one,) = [check for check in found.checks if check.name == name]
    return one
