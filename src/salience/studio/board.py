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

from salience.shared.clock import utcnow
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
# A tool with a service on the internet is asked with the owner's key or address, so not more often than it is of use.
_ASK_A_SERVICE = timedelta(hours=6)
_ASK_AGAIN = timedelta(minutes=30)  # one that said no: an outage would be told for hours otherwise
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
    checked_at: str  # when the tool was asked


@dataclass(frozen=True)
class _Answer:
    """What a tool said last, and with which settings it was asked."""

    why_not: str | None
    asked_at: datetime
    settings: tuple[str | None, ...]  # kept in memory only


class _Told(BaseModel):
    model_config = ConfigDict(extra="ignore")

    told_at: datetime
    tools: list[ToolState]


class ToolBoard:
    """What a worker wrote down of its tools."""

    def __init__(self, path: Path, *, clock: Callable[[], datetime] = utcnow) -> None:
        self._path = path
        self._clock = clock

    async def states(self) -> list[dict[str, object]]:
        """Every tool of the worker, whether it can be used, and when it was asked. Raises ToolsUnavailable when no
        worker has said anything lately."""
        try:
            told = _Told.model_validate_json(await asyncio.to_thread(self._path.read_bytes))
            is_fresh = abs(self._clock() - told.told_at) <= _FRESH
        except (FileNotFoundError, ValidationError, TypeError):  # a time without a zone cannot be compared
            is_fresh = False
        if not is_fresh:
            raise ToolsUnavailable(NO_WORD)
        return [asdict(tool) for tool in told.tools]


class ToolsTold:
    """Writes down once a minute what each tool says of itself, for as long as the block lasts.

    A tool on this machine is asked each time. One that talks to a service on the internet is asked at the start, and
    then again after 6 hours, after it failed at its work, or when its settings are others. In between its last answer
    is repeated with the time it was given.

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
        self._answers: dict[str, _Answer] = {}
        self._failed: set[str] = set()  # tools that were resting when they were last looked at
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
        told = {"told_at": self._clock().isoformat(), "tools": [asdict(state) for state in states]}
        content = json.dumps(told, ensure_ascii=False).encode()
        await asyncio.to_thread(_write, self._path, content)
        self._mine = content

    async def _state(self, tool: Tool) -> ToolState:
        card = tool.card
        why_not, asked_at = await self._last_answer(tool)
        if why_not is not None and self._shows_a_key(tool, why_not):
            why_not = "It gave an answer that cannot be shown."
        name = card.tool_id if self._shows_a_key(tool, card.name) else card.name
        return ToolState(card.tool_id, name, card.ability, card.free, why_not is None, why_not, asked_at.isoformat())

    def _shows_a_key(self, tool: Tool, text: str) -> bool:
        for setting in tool.card.secrets:
            key = self._environment.get(setting, "")
            parts = {key[at : at + _PART_OF_A_KEY] for at in range(max(1, len(key) - _PART_OF_A_KEY + 1))}
            if key and any(part in text for part in parts):
                return True
        return False

    async def _last_answer(self, tool: Tool) -> tuple[str | None, datetime]:
        """Why a tool cannot be used, or None, and when that was found out. Asks it only when it is time to."""
        card, now = tool.card, self._clock()
        resting = await self._rests.resting_until(card.tool_id)
        if resting is not None and resting > now:
            self._failed.add(card.tool_id)
            return f"It has been failing, so it is left alone until {resting.astimezone(UTC):%H:%M} UTC.", now
        settings = tuple(self._environment.get(name) for name in card.secrets)
        last = self._answers.get(card.tool_id)
        if card.hosts and last is not None and last.settings == settings and card.tool_id not in self._failed:
            if now - last.asked_at < (_ASK_A_SERVICE if last.why_not is None else _ASK_AGAIN):
                return last.why_not, last.asked_at
        self._failed.discard(card.tool_id)
        self._answers[card.tool_id] = _Answer(await self._why_not(tool), now, settings)
        return self._answers[card.tool_id].why_not, now

    async def _why_not(self, tool: Tool) -> str | None:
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
