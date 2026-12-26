"""The tools this installation has, by id."""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path

from salience.studio.contracts import Ability, Tool
from salience.studio.program import ProgramTool

ARTISTS = "connected-artists"  # stands for the tools of every service that the owner connects, now or later
_BUILT_IN_MODULE = "salience.studio.tools"

logger = logging.getLogger(__name__)


class Toolbox:
    """Holds tools in the order they were listed, which is the order they are chosen in unless a goal says other."""

    def __init__(self, tools: Sequence[Tool], when_connected: Collection[str] = ()) -> None:
        """The tools `when_connected` are here only while the keys of their service are."""
        self._tools: dict[str, Tool] = {}
        self._when_connected = frozenset(when_connected)
        for tool in tools:
            tool_id = tool.card.tool_id
            if tool_id in self._tools:
                raise ValueError(f"two tools are called {tool_id}")
            self._tools[tool_id] = tool

    def get(self, tool_id: str) -> Tool:
        """The tool, or KeyError."""
        if not self._is_here(self._tools[tool_id]):
            raise KeyError(tool_id)
        return self._tools[tool_id]

    def with_ability(self, ability: Ability) -> tuple[Tool, ...]:
        """In the order they were listed, but for an ear that the owner chose, which comes before the others."""
        here = [tool for tool in self._tools.values() if tool.card.ability == ability and self._is_here(tool)]
        return tuple(sorted(here, key=lambda tool: not getattr(tool, "goes_first", False)))

    def _is_here(self, tool: Tool) -> bool:
        return tool.card.tool_id not in self._when_connected or bool(getattr(tool, "is_connected", True))

    async def aclose(self) -> None:
        await _close(self._tools.values())


async def load_toolbox(entries: Sequence[str], environment: Mapping[str, str]) -> Toolbox:
    """Opens every tool listed: the full path of a program, the name of a built-in tool, or `connected-artists`.

    One that is unknown or gives no proper card stops the loading, so that a wrong setting is seen at once and not
    when a video needs the tool. A tool that only lacks a key is loaded, and says so when it is checked.
    """
    built_in = _built_in()
    tools: list[Tool] = []
    try:
        for entry in entries:
            if entry in built_in:
                tools.append(_opened(entry, built_in[entry], environment))
            elif entry == ARTISTS:
                continue
            elif Path(entry).is_absolute():
                tools.append(await ProgramTool.open(Path(entry), environment=environment))
            else:
                known = ", ".join(sorted(built_in)) or "none"
                raise ValueError(
                    f"{entry!r} is neither a built-in tool nor the full path of a program; built in: {known}"
                )
        listed = {tool.card.tool_id for tool in tools}
        others = [name for name in built_in if name not in listed and _is_an_artists(name)] if ARTISTS in entries else []
        tools += [_opened(name, built_in[name], environment) for name in others]
        return Toolbox(tools, others)
    except BaseException:
        await _close(tools)
        raise


def _opened(name: str, make: Callable[[Mapping[str, str]], Tool], environment: Mapping[str, str]) -> Tool:
    if not _is_an_artists(name):
        return make(environment)
    from salience.studio.connected_tool import ConnectedTool
    from salience.studio.services import SERVICE_OF, Artists

    return ConnectedTool(make, SERVICE_OF[name], Artists.usual(environment))


def _is_an_artists(name: str) -> bool:
    from salience.studio.services import SERVICE_OF

    return name in SERVICE_OF


def _built_in() -> Mapping[str, Callable[[Mapping[str, str]], Tool]]:
    # Imported only here, since the built-in tools themselves import from this package.
    try:
        found: Mapping[str, Callable[[Mapping[str, str]], Tool]] = importlib.import_module(_BUILT_IN_MODULE).BUILT_IN
    except ModuleNotFoundError as error:
        if error.name != _BUILT_IN_MODULE:
            raise
        return {}
    return found


async def _close(tools: Iterable[Tool]) -> None:
    for tool in tools:
        try:
            await tool.aclose()
        except Exception as error:
            # Only its kind: the message can hold an address or worse.
            logger.warning("tool %s could not be closed: %s", tool.card.tool_id, type(error).__name__)
