"""The in-memory store, which tests of the maker use in place of PostgreSQL."""

from __future__ import annotations

import pytest

pytest.register_assert_rewrite("support.studio_store_cases")

from salience.studio.router import InMemoryRests  # noqa: E402
from salience.studio.store import CannotRead, InMemoryStudioStore, read_as  # noqa: E402
from salience.studio.production import Production  # noqa: E402
from support.studio_productions import production  # noqa: E402
from support.studio_store_cases import RestCases, StoreCases, World  # noqa: E402
from support.studio_worlds import Clock, InMemoryWorld  # noqa: E402


class TestInMemoryStore(StoreCases):
    @pytest.fixture
    def world(self) -> World:
        return InMemoryWorld(InMemoryStudioStore())


class TestInMemoryRests(RestCases):
    @pytest.fixture
    def clock(self) -> Clock:
        return Clock()

    @pytest.fixture
    def rests(self, clock: Clock) -> InMemoryRests:
        return InMemoryRests(clock)


def test_a_document_of_a_newer_version_is_refused_with_a_sentence() -> None:
    document = production().model_dump(mode="json") | {"contract_version": "Production@v2", "new": 1}
    with pytest.raises(CannotRead) as raised:
        read_as(Production, document)
    assert str(raised.value) == "This was saved by a newer version of the program, so this version cannot read it."


@pytest.mark.parametrize("broken", [{"contract_version": "Take@v1"}, {"contract_version": None}, {"topic": ""}])
def test_a_document_that_is_something_else_is_refused_with_a_sentence(broken: dict[str, object]) -> None:
    with pytest.raises(CannotRead) as raised:
        read_as(Production, production().model_dump(mode="json") | broken)
    assert str(raised.value) == "What was saved is damaged, so it cannot be read."
