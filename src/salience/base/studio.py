"""The studio as the base reaches it: the videos, their files, and what a worker says of its tools.

Only the worker makes anything, and only the worker has the tools and their keys. So it writes down what each tool says
of itself, in the studio's folder, and the API shows that. The API never asks a tool: its answer would be about the
API's own surroundings.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import get_args
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, ValidationError

from salience.base.store import utcnow
from salience.studio.contracts import Ability, Tool, ToolBroken
from salience.studio.files import StudioFiles
from salience.studio.router import ToolRests
from salience.studio.store import StudioStore
from salience.studio.toolbox import Toolbox

BOARD = "tools.json"  # in the studio's folder
NO_WORD = (
    "No worker has said in the last 5 minutes which tools it has. "
    "Look whether the worker is running and has STUDIO_TOOLS set."
)
_FRESH = timedelta(minutes=5)
_EVERY_SECONDS = 60.0
_CHECK_SECONDS = 20.0
_PART_OF_A_KEY = 6  # letters in a row that are taken for a part of a key

logger = logging.getLogger("salience.base.studio")


class ToolsUnavailable(RuntimeError):
    """Nobody can say now which tools there are. `str()` is a sentence for a person."""


@dataclass(frozen=True)
class ToolState:
    tool_id: str
    name: str
    ability: Ability
    free: bool
    works: bool
    why_not: str | None  # as a sentence


class _Told(BaseModel):
    model_config = ConfigDict(extra="ignore")

    checked_at: datetime
    tools: list[ToolState]


class ToolBoard:
    """What a worker wrote down of its tools."""

    def __init__(self, path: Path, *, clock: Callable[[], datetime] = utcnow) -> None:
        self._path = path
        self._clock = clock

    async def states(self) -> list[dict[str, object]]:
        """Every tool of the worker, whether it can be used, and when that was found out. Raises ToolsUnavailable when
        no worker has said so lately."""
        try:
            told = _Told.model_validate_json(await asyncio.to_thread(self._path.read_bytes))
            is_fresh = abs(self._clock() - told.checked_at) <= _FRESH
        except (FileNotFoundError, ValidationError, TypeError):  # a time without a zone cannot be compared
            is_fresh = False
        if not is_fresh:
            raise ToolsUnavailable(NO_WORD)
        return [{**asdict(tool), "checked_at": told.checked_at.isoformat()} for tool in told.tools]


class ToolsTold:
    """Writes down once a minute what each tool says of itself, for as long as the block lasts.

    No key is ever written, and no part of one: a sentence with six letters in a row of a key of its tool is replaced.
    """

    def __init__(
        self,
        toolbox: Toolbox,
        rests: ToolRests,
        path: Path,
        environment: Mapping[str, str],
        *,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._toolbox = toolbox
        self._rests = rests
        self._path = path
        self._environment = environment
        self._clock = clock
        self._mine: bytes | None = None
        self._telling: asyncio.Task[None] | None = None

    async def __aenter__(self) -> ToolsTold:
        self._telling = asyncio.create_task(self._go_on_telling())
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        if self._telling is not None:
            self._telling.cancel()
            await asyncio.gather(self._telling, return_exceptions=True)
        try:
            # Another worker may have written since. Its word stays.
            if self._mine is not None and self._path.read_bytes() == self._mine:
                self._path.unlink()
        except OSError:
            pass  # it is out of date in a few minutes anyway

    async def _go_on_telling(self) -> None:
        while True:
            try:
                await self.tell()
            except Exception as error:
                # The worker makes videos all the same.
                logger.warning("what the tools say could not be written down: %s", type(error).__name__)
            await asyncio.sleep(_EVERY_SECONDS)

    async def tell(self) -> None:
        tools = [tool for ability in get_args(Ability) for tool in self._toolbox.with_ability(ability)]
        states = await asyncio.gather(*(self._state(tool) for tool in tools))
        told = {"checked_at": self._clock().isoformat(), "tools": [asdict(state) for state in states]}
        content = json.dumps(told, ensure_ascii=False).encode()
        await asyncio.to_thread(_write, self._path, content)
        self._mine = content

    async def _state(self, tool: Tool) -> ToolState:
        card = tool.card
        why_not = await self._why_not(tool)
        if why_not is not None and self._shows_a_key(tool, why_not):
            why_not = "It gave an answer that cannot be shown."
        name = card.tool_id if self._shows_a_key(tool, card.name) else card.name
        return ToolState(card.tool_id, name, card.ability, card.free, why_not is None, why_not)

    def _shows_a_key(self, tool: Tool, text: str) -> bool:
        for setting in tool.card.secrets:
            key = self._environment.get(setting, "")
            parts = {key[at : at + _PART_OF_A_KEY] for at in range(max(1, len(key) - _PART_OF_A_KEY + 1))}
            if key and any(part in text for part in parts):
                return True
        return False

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


def _write(path: Path, content: bytes) -> None:
    """There whole or not at all, and only for this user."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    half = path.with_name(f".{path.name}-{uuid4().hex}")
    try:
        with os.fdopen(os.open(half, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            file.write(content)
        os.replace(half, path)
    finally:
        half.unlink(missing_ok=True)


@dataclass(frozen=True)
class Studio:
    videos: StudioStore
    files: StudioFiles
    tools: ToolBoard


def configured_studio(database_url: str, entries: tuple[str, ...], files_dir: Path | None) -> Studio | None:
    """The studio of an installation with STUDIO_TOOLS and STUDIO_FILES_DIR, or None when it has none."""
    if not entries or files_dir is None:
        return None
    # Only here, so that a program without a studio loads nothing of it.
    from salience.studio.postgres import PostgresStudioStore

    return Studio(PostgresStudioStore(database_url), StudioFiles(files_dir / "files"), ToolBoard(files_dir / BOARD))
