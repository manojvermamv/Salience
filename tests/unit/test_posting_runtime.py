"""The runner that sends, looks and reads beside the base's own steps, and the places an installation names."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from salience.config import ConfigurationError, Settings
from salience.posting.runtime import MOST_AT_ONCE, open_places, run_posting


class FakeSender:
    """`send_due` hangs while `slow`, as a long upload does."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.slow = False
        self.faults: set[str] = set()
        self.cancelled = 0

    async def _do(self, name: str) -> int:
        self.calls.append(name)
        if name in self.faults:
            raise RuntimeError("a fault")
        return 0

    async def send_due(self) -> int:
        await self._do("send")
        if self.slow:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled += 1
                raise
        return 0

    async def look_due(self) -> int:
        return await self._do("look")

    async def read_due(self) -> int:
        return await self._do("read")


async def ran(fake: FakeSender, seconds: float = 0.2) -> list[str]:
    task = asyncio.create_task(run_posting(fake, fake, interval_seconds=0.005))  # type: ignore[arg-type]
    await asyncio.sleep(seconds)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    return list(fake.calls)


@pytest.mark.asyncio
async def test_everything_is_done_again_and_again() -> None:
    calls = await ran(FakeSender())
    assert calls.count("send") > 3 and calls.count("look") > 3 and calls.count("read") >= 1
    assert calls.count("read") < calls.count("look")  # numbers are due in minutes and not in seconds


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["send", "look", "read"])
async def test_a_fault_in_one_keeps_none_of_them_from_going_on(fault: str) -> None:
    fake = FakeSender()
    fake.faults.add(fault)
    calls = await ran(fake, 0.4)
    assert all(calls.count(name) >= 2 for name in ("send", "look", "read"))


@pytest.mark.asyncio
async def test_a_slow_upload_holds_up_nothing_and_ends_with_the_program() -> None:
    fake = FakeSender()
    fake.slow = True
    calls = await ran(fake)
    assert calls.count("look") > 3
    # Another round of sending begins beside it, but not without end.
    assert calls.count("send") == fake.cancelled == MOST_AT_ONCE


# --- Which places


def settings(**values: str) -> Settings:
    return Settings.from_mapping({"CONTROL_PLANE_TOKEN": "t", **values})


def test_an_installation_names_its_places() -> None:
    assert settings().posting_places == ()
    assert settings(POSTING_PLACES=" ").posting_places == settings(POSTING_PLACES="none").posting_places == ()
    named = settings(POSTING_PLACES="own-page, youtube", OWN_PAGE_DIR="/tmp/page")
    assert named.posting_places == ("own-page", "youtube") and str(named.own_page_dir) == "/tmp/page"
    assert named.own_page_address == "http://127.0.0.1:8000"
    assert settings(OWN_PAGE_ADDRESS="http://localhost:9000/").own_page_address == "http://localhost:9000"


@pytest.mark.parametrize(
    ("values", "why"),
    [
        ({"POSTING_PLACES": "own-page,carrier-pigeon"}, "POSTING_PLACES names carrier-pigeon, which is no place that can be used here"),
        ({"POSTING_PLACES": "own-page"}, "OWN_PAGE_DIR must name the folder"),
        ({"POSTING_PLACES": "own-page", "OWN_PAGE_DIR": "page"}, "OWN_PAGE_DIR must be an absolute path"),
        ({"OWN_PAGE_ADDRESS": "example.com"}, "OWN_PAGE_ADDRESS must"),
    ],
)
def test_a_wrong_setting_stops_the_start_with_a_sentence(values: dict[str, str], why: str) -> None:
    with pytest.raises(ConfigurationError, match=why):
        open_places(settings(**values), values)


def test_only_the_named_places_are_opened_each_with_its_own_settings() -> None:
    environment: dict[str, Any] = {"POSTING_PLACES": "own-page,mastodon", "OWN_PAGE_DIR": "/tmp/page"}
    places = open_places(settings(**environment), environment)
    assert list(places) == ["own-page", "mastodon"]
    assert not places["own-page"].card.outside and places["mastodon"].card.outside
    assert open_places(settings(), {}) == {}
