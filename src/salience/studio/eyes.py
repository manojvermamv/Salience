"""Asking the eye what pictures show."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from salience.studio.bench import Step, Trouble
from salience.studio.contracts import EyeOrder, PictureFile
from salience.studio.edit.shots import file_sha256
from salience.studio.production import Production

# How many pictures are asked about at once. A model on the machine itself takes seconds for each, and has a time limit.
AT_ONCE = 4
# What must not be in any clip. One question covers all of it, since every question costs seconds.
HARM = "people being hurt, blood, surgery, a weapon being fired, or nudity"

_Share = Annotated[float, Field(ge=0, le=1)]


class _Model(BaseModel):
    # An eye may say more than is asked of it.
    model_config = ConfigDict(frozen=True, extra="ignore")


class Seen(_Model):
    shows: str
    matches: bool
    focus: tuple[_Share, _Share]  # what matters in the picture, across and down
    same: bool | None = None  # whether it is the same someone; None when the eye cannot tell


class Motion(_Model):
    by_itself: float = Field(ge=0)  # the share of the picture that moves apart from the camera
    camera: float


class EyeAnswer(_Model):
    pictures: tuple[Seen, ...]
    motion: Motion | None = None


async def look_at(
    step: Step,
    video: Production,
    pictures: Sequence[Path],
    wanted: str,
    folder: Path,
    *,
    clip: Path | None = None,
    same_as: Sequence[Path] = (),
) -> EyeAnswer:
    """What each picture shows, in order, and with `clip` how much moves in it. Raises Trouble when it cannot be told."""
    seen: list[Seen] = []
    motion = None
    known = await _files(same_as)
    for at in range(0, len(pictures), AT_ONCE):
        files = await _files(pictures[at : at + AT_ONCE])
        order = EyeOrder(pictures=files, wanted=wanted[:400], clip=None if at else clip, same_as=known)
        job = await step.ask(order, video.settings, folder)
        try:
            answer = EyeAnswer.model_validate(job.answer)
        except ValidationError:
            answer = EyeAnswer(pictures=())
        if len(answer.pictures) != len(files):
            raise Trouble("The tool that looks at pictures gave an answer that could not be understood.")
        seen += answer.pictures
        motion = motion or answer.motion
        step.pulse.moved()
    return EyeAnswer(pictures=tuple(seen), motion=motion)


async def _files(paths: Sequence[Path]) -> tuple[PictureFile, ...]:
    return tuple([PictureFile(sha256=await asyncio.to_thread(file_sha256, path), path=path) for path in paths])
