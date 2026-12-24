"""The studio as the base reaches it: the videos, their files, and which tools this installation has.

Only the worker makes anything. What is here shows, changes and gives out what was made.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

from salience.base.store import utcnow
from salience.studio.contracts import Ability, Tool, ToolBroken
from salience.studio.files import StudioFiles
from salience.studio.router import ToolRests
from salience.studio.store import StudioStore
from salience.studio.toolbox import Toolbox

_CHECK_SECONDS = 20.0

logger = logging.getLogger("salience.base.studio")


def _all(toolbox: Toolbox) -> list[Tool]:
    return [tool for ability in get_args(Ability) for tool in toolbox.with_ability(ability)]


class ToolsUnavailable(RuntimeError):
    """The tools that are set up cannot be opened. `str()` is a sentence for a person."""


@dataclass(frozen=True)
class ToolState:
    tool_id: str
    name: str
    ability: Ability
    free: bool
    works: bool
    why_not: str | None  # as a sentence


class ToolShelf:
    """The tools in STUDIO_TOOLS, opened when they are first asked for and kept from then on.

    They are not opened with the API, so that a tool which cannot be opened keeps nobody from stopping a goal.
    """

    def __init__(
        self,
        load: Callable[[], Awaitable[Toolbox]],
        rests: ToolRests,
        *,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._load = load
        self._rests = rests
        self._clock = clock
        self._opening = asyncio.Lock()
        self._toolbox: Toolbox | None = None

    async def states(self) -> list[ToolState]:
        """Every tool, and whether it can be used now. Free, and starts nothing. Raises ToolsUnavailable."""
        async with self._opening:
            if self._toolbox is None:
                try:
                    self._toolbox = await self._load()
                except (ToolBroken, ValueError) as error:
                    raise ToolsUnavailable(str(error)) from None
        return list(await asyncio.gather(*(self._state(tool) for tool in _all(self._toolbox))))

    async def _state(self, tool: Tool) -> ToolState:
        card = tool.card
        why_not = await self._why_not(tool)
        return ToolState(card.tool_id, card.name, card.ability, card.free, why_not is None, why_not)

    async def _why_not(self, tool: Tool) -> str | None:
        resting = await self._rests.resting_until(tool.card.tool_id)
        if resting is not None and resting > self._clock():
            return f"It has been failing, so it is left alone until {resting.astimezone(UTC):%H:%M} UTC."
        try:
            async with asyncio.timeout(_CHECK_SECONDS):
                return await tool.check()
        except TimeoutError:
            return "It took too long to answer."
        except ToolBroken as error:
            return str(error)
        except Exception as error:
            # Only its kind: the message can hold an address or a key.
            logger.warning("tool %s broke while it was checked: %s", tool.card.tool_id, type(error).__name__)
            return "It stopped with an error when it was asked."

    async def aclose(self) -> None:
        if self._toolbox is not None:
            await self._toolbox.aclose()


@dataclass(frozen=True)
class Studio:
    videos: StudioStore
    files: StudioFiles
    tools: ToolShelf


def configured_studio(
    database_url: str, entries: tuple[str, ...], files_dir: Path | None, environment: Mapping[str, str]
) -> Studio | None:
    """The studio of an installation with STUDIO_TOOLS and STUDIO_FILES_DIR, or None when it has none."""
    if not entries or files_dir is None:
        return None
    # Only here, so that a program without a studio loads nothing of it.
    from salience.studio.postgres import PostgresRests, PostgresStudioStore
    from salience.studio.toolbox import load_toolbox

    return Studio(
        videos=PostgresStudioStore(database_url),
        files=StudioFiles(files_dir / "files"),
        tools=ToolShelf(lambda: load_toolbox(entries, environment), PostgresRests(database_url)),
    )
