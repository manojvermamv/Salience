"""How the pieces of a film that make up a shot share its time."""

from __future__ import annotations

from itertools import accumulate, pairwise

from salience.studio.orders import TOLERANCE_SECONDS
from salience.studio.production import Piece, Take


def shared_out(take: Take, frames: int, fps: int) -> list[tuple[Piece, int]]:
    """How many pictures of a shot each piece of its take shows, in the order of the film. All have the same share of
    their length. No more of them are used than the shot needs, so that none flashes by: the longest ones."""
    pieces = take.stretches
    needed = frames / fps - TOLERANCE_SECONDS
    longest = sorted(pieces, key=lambda piece: -piece.seconds)
    lengths = accumulate(piece.seconds for piece in longest)
    enough = next((count for count, seconds in enumerate(lengths, 1) if seconds >= needed), len(pieces))
    used = [piece for piece in pieces if piece in longest[:enough]]
    whole = sum(piece.seconds for piece in used)
    ends = [round(frames * seconds / whole) for seconds in accumulate(piece.seconds for piece in used)]
    return [(piece, end - begin) for piece, (begin, end) in zip(used, pairwise([0, *ends]), strict=True)]
