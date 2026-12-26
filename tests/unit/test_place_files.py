"""What places have to know about the files of a post."""

from __future__ import annotations

from pathlib import Path

import pytest

from salience.posting.places.files import cover_milliseconds
from tests.support.place_services import a_post


@pytest.mark.parametrize(("seconds", "moment"), [(42.0, 1_000), (2.0, 1_000), (1.5, 750), (0.001, 0)])
def test_the_cover_is_a_moment_when_the_headline_stands_and_always_inside_the_video(
    tmp_path: Path, seconds: float, moment: int
) -> None:
    assert cover_milliseconds(a_post(tmp_path, seconds=seconds)) == moment
