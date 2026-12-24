"""Runs posting beside the base's own steps, and opens the places that an installation names."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress

from salience.config import ConfigurationError, Settings
from salience.posting.contracts import Place
from salience.posting.places import BUILT_IN
from salience.posting.readings import Readings
from salience.posting.sender import Sender

logger = logging.getLogger(__name__)

MOST_AT_ONCE = 16  # rounds of sending that go on beside each other. Only one with a slow upload lasts
_READ_EVERY = 15  # intervals: numbers are due in minutes, and the first of them is fair for only six


def open_places(settings: Settings, environment: Mapping[str, str]) -> dict[str, Place]:
    """The places that this installation names. Each takes only its own settings from the environment."""
    unknown = [name for name in settings.posting_places if name not in BUILT_IN]
    if unknown:
        raise ConfigurationError(
            f"POSTING_PLACES names {', '.join(unknown)}, which is no place that can be used here. "
            f"There are {', '.join(BUILT_IN)}."
        )
    if "own-page" in settings.posting_places and settings.own_page_dir is None:
        raise ConfigurationError("OWN_PAGE_DIR must name the folder of your own page when POSTING_PLACES has own-page.")
    return {name: BUILT_IN[name](environment) for name in settings.posting_places}


async def run_posting(sender: Sender, readings: Readings, interval_seconds: float = 2.0) -> None:
    """Send, look and read until cancelled.

    Each goes on by itself, so a slow upload or a place that hangs holds up nothing else. A round of sending ends only
    with its uploads, so the next one begins beside it.
    """
    sending: set[asyncio.Task[None]] = set()

    async def send() -> int:
        if len(sending) < MOST_AT_ONCE:
            task = asyncio.create_task(_guarded("Sending posts", sender.send_due))
            sending.add(task)
            task.add_done_callback(sending.discard)
        return 0

    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(_again_and_again("Sending posts", send, interval_seconds))
            group.create_task(_again_and_again("Looking after posts", sender.look_due, interval_seconds))
            group.create_task(
                _again_and_again("Reading numbers", readings.read_due, interval_seconds * _READ_EVERY)
            )
    finally:
        left = list(sending)
        for task in left:
            task.cancel()
        await asyncio.gather(*left, return_exceptions=True)


async def close_places(places: Mapping[str, Place]) -> None:
    for place in places.values():
        with suppress(Exception):
            await place.aclose()


async def _again_and_again(what: str, work: Callable[[], Awaitable[int]], seconds: float) -> None:
    while True:
        await _guarded(what, work)
        await asyncio.sleep(seconds)


async def _guarded(what: str, work: Callable[[], Awaitable[int]]) -> None:
    try:
        await work()
    except Exception as error:
        # Only the type: the text of an error can hold an address or a key.
        logger.error("%s failed (%s); it goes on.", what, type(error).__name__)
