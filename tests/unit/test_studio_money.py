"""The money rules, with the in-memory ledger."""

from __future__ import annotations

import pytest

pytest.register_assert_rewrite("support.studio_store_cases")

from salience.studio.money import spent_micros  # noqa: E402
from salience.studio.production import MUSIC, recipe, shot_part  # noqa: E402
from salience.studio.store import InMemoryStudioStore  # noqa: E402
from support.studio_productions import production, take  # noqa: E402
from support.studio_store_cases import MoneyCases, World  # noqa: E402
from support.studio_worlds import InMemoryWorld  # noqa: E402


class TestInMemoryMoney(MoneyCases):
    @pytest.fixture
    def world(self) -> World:
        return InMemoryWorld(InMemoryStudioStore())


def test_a_video_has_spent_what_was_charged_and_what_may_still_be() -> None:
    video = production()
    arm = recipe(video, shot_part("arm"))
    takes = (
        take(video, shot_part("arm"), arm, price_micros=500, charged_micros=200),
        take(video, shot_part("arm"), arm, price_micros=500, charged_micros=700),
        take(video, shot_part("arm"), arm, state="unknown", price_micros=30),
        take(video, MUSIC, recipe(video, MUSIC), state="working", price_micros=4),
    )
    assert spent_micros(takes) == 934
    assert spent_micros(()) == 0
