"""Whether a plan would look like a slideshow, told before anything is paid. It is a note and holds nothing up: whoever
says yes may want just that."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby

from salience.studio.contracts import Camera

# Our own rule, with numbers that were chosen and not measured. More than half is what anybody would call most, and two
# shots are too few to speak of. Four alike in a row are about 20 seconds at the steady pace of 5 seconds for a shot.
_MOST = 0.5
_FEWEST = 3
_IN_A_ROW = 4


@dataclass(frozen=True)
class Seen:
    """What kind of shot is planned: where it comes from, as its tool's card says, and how it is taken or drawn."""

    origin: str | None
    camera: Camera = Camera()
    scene: str | None = None

    @property
    def is_still(self) -> bool:
        """A drawn scene moves all the time, so it is none of these."""
        return self.origin in ("picture", "graphic") and self.scene is None

    @property
    def kind(self) -> object | None:
        """Two shots of one kind look alike. None where nobody said how it is taken, since it can look like anything."""
        if self.scene is not None:
            return self.scene
        return None if self.is_still or self.camera == Camera() else (self.camera.framing, self.camera.move)


def slideshow_note(shots: Sequence[Seen]) -> str | None:
    """One sentence for the plan, with how many of how many, and what would help. None when enough is different."""
    still = sum(shot.is_still for shot in shots)
    if len(shots) >= _FEWEST and still > _MOST * len(shots):
        counted = f"All {still} shots" if still == len(shots) else f"{still} of {len(shots)} shots"
        return (
            f"{counted} are still pictures or graphics, so this may look like a slideshow. Footage or a drawn scene in "
            "the place of some would bring it to life."
        )
    rows = [list(row) for kind, row in groupby(enumerate(shots, 1), key=lambda one: one[1].kind) if kind is not None]
    longest = max(rows, key=len, default=[])
    if len(longest) < _IN_A_ROW:
        return None
    return (
        f"{len(longest)} of {len(shots)} shots follow each other in the same way, from shot {longest[0][0]} to shot "
        f"{longest[-1][0]}, so this may look like a slideshow. Another framing or movement in between would change that."
    )
