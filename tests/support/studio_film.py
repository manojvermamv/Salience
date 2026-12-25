"""A film that is only told: its scenes, how long they last, and what the eye says of each. FFmpeg and the eye are
stand-ins, so a whole film is described, and its likely scenes are proved, in a moment."""

from __future__ import annotations

from collections.abc import Sequence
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
from support.studio_standins import Eye, Footage, Writer

GOOD = {"shows": "a robot", "matches": True, "harm": "none", "focus": (0.5, 0.5), "overlay": "none", "made": "filmed"}
NO = {"matches": False, "shows": "a map"}


@dataclass
class Film:
    """Its scenes, each with how long it lasts and what the eye says of it."""

    scenes: list[tuple[float, dict[str, Any]]]
    still: frozenset[int] = frozenset()  # the scenes that stand still
    described: list[float] = field(default_factory=list)  # the moments that were only described
    asked: list[float] = field(default_factory=list)  # and those of the proofs
    crops: list[tuple[float, float]] = field(default_factory=list)  # the moment and the place across of each crop
    clips: list[float | None] = field(default_factory=list)  # where each piece that the eye was given lies across
    calls: list[int] = field(default_factory=list)  # how many pictures each question of a proof was about
    size: tuple[int, int] = (1080, 1920)  # of its pictures; the video is upright, so nothing of these is cut off
    dissolves: tuple[tuple[float, float], ...] = ()  # from when to when one scene comes slowly out of another

    @property
    def ends(self) -> list[float]:
        return [sum(seconds for seconds, _ in self.scenes[: at + 1]) for at in range(len(self.scenes))]

    def scene(self, moment: float) -> int:
        return next(at for at, end in enumerate(self.ends) if moment < end)

    def proved(self, number: int) -> int:
        """How many pictures of a scene were looked at to prove it, whole or in part."""
        moments = [*self.asked, *(at for at, _ in self.crops)]
        return sum(self.scene(moment) == number for moment in moments)


# What a scene says of itself for the stand-ins, and not what the eye says of it.
_OURS = {"as_described", "in_proof", "wrong_at", "stands_at", "names", "in_crop", "by_itself"}


def _says(one: Film, moment: float, *, across: float | None, is_described: bool) -> dict[str, Any]:
    """What the eye says of one picture. `across` is where the middle of a crop lies."""
    says, number = one.scenes[one.scene(moment)][1], one.scene(moment)
    into = moment - (one.ends[number] - one.scenes[number][0])
    told = {name: value for name, value in says.items() if name not in _OURS}
    if "names" in says and across is None:
        told["focus"] = (says["names"](into), 0.5)
    if is_described:
        # The eye was told of no wish, so it only says what is there.
        return GOOD | told | {"matches": False, "judged": False} | says.get("as_described", {})
    if any(from_ <= into < to for from_, to in says.get("wrong_at", ())):
        return GOOD | NO
    if across is None:
        return GOOD | told | says.get("in_proof", {})
    place = says.get("stands_at", across)
    place = place(into) if callable(place) else place
    return GOOD | (told if abs(place - across) < 0.158 else NO) | says.get("in_crop", {})


async def judged(
    folder: Path, patch: pytest.MonkeyPatch, one: Film, *, seconds: float = 11.1, origin: str = "recorded", **more: Any
) -> Verdict:
    """The film as it is judged for a shot. In the same folder it was looked through before."""
    folder.mkdir(exist_ok=True)
    path = folder / "film"
    path.write_text(repr([(lasts, sorted(says)) for lasts, says in one.scenes]))

    async def cuts(*_: Any) -> tuple[float, ...]:
        return tuple(one.ends[:-1])

    async def dissolves(*_: Any) -> tuple[tuple[float, float], ...]:
        return one.dissolves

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

    async def look(
        _: Any, video: Any, shown: Sequence[Path], wanted: str, to: Path, *, clip: Path | None = None, **asking: Any
    ) -> list[Look]:
        told = []
        for picture in shown:
            moment = float(picture.name)
            across = float(picture.parts[2]) if picture.parts[1] == "cropped" else None
            if not wanted:
                one.described.append(moment)
            elif across is None:
                assert moment not in one.asked, "a picture is asked about twice"
                one.asked.append(moment)
            else:
                assert (moment, across) not in one.crops, "a crop is asked about twice"
                one.crops.append((moment, across))
            told.append(_says(one, moment, across=across, is_described=not wanted))
        if wanted:
            one.calls.append(len(shown))
        by_itself = one.scenes[one.scene(float(shown[0].name))][1].get("by_itself", 0.4)
        if clip is not None:
            one.clips.append(float(shown[0].parts[2]) if shown[0].parts[1] == "cropped" else None)
        overlay = max((picture["overlay"] for picture in told), key=("none", "unclear", "seen").index)
        motion: Any = SimpleNamespace(by_itself=by_itself, camera=0) if clip else None
        return [Look(Seen.model_validate(picture | {"overlay": overlay}), motion) for picture in told]

    for module in (clips, film):
        for name, stand_in in (("cuts", cuts), ("facts", facts), ("check_clip", check_clip)):
            patch.setattr(module, name, stand_in)
    patch.setattr(film, "dissolves", dissolves)
    patch.setattr(proving, "_cut_out", cut_out)
    for module in (eyes, film):
        patch.setattr(module, "pictures", pictures)
        patch.setattr(module, "look_at_all", look)
    video = production(intent=intent(**more.pop("goal", {})))
    writer = Writer()
    writer.answers["pick"] = more.pop("picks", None) or (
        lambda given: {"numbers": [at for at, one in enumerate(given["descriptions"], 1) if "robot" in one]}
    )
    at = step(bench(folder, [Footage([], origin=origin), Eye(), writer]), video)
    at.a_person_decides = more.pop("decides", False)
    if (looked := more.pop("looked", None)) is not None:
        at.looked = looked
    order = ShotOrder(wanted=more.pop("wanted", "A robot arm welds"), seconds=seconds + 0.25, aspect="9:16")
    source = SimpleNamespace(title="A film", item="film") if origin == "recorded" else None
    take: Any = SimpleNamespace(
        order=order, tool_id="stand-in-shot", source=source, tool_name="Library", part="shot:arm"
    )
    return await clips._judged(at, video, take, path, folder, **more)


def check(found: Verdict, name: str) -> Check:
    (one,) = [check for check in found.checks if check.name == name]
    return one
