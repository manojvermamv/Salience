"""The research tools that the owner connected: where each is, which are on, in which order, and how often each may be
asked in a day.

They lie in the same folder as the models and the artists. What the tools are and how they are asked is in
`salience.research.tool_profiles` and `salience.research.tools`.
"""

from __future__ import annotations

import json
from datetime import date

from pydantic import BaseModel, ConfigDict, ValidationError

from salience.minds.keeping import NotConnected, OwnersFolder
from salience.research.tool_profiles import PROFILES, ResearchTool

_FILE = "research-tools.json"
_USED = "research-tools-used.json"
_DAYS_KEPT = 60


class ToolChoices(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tools: dict[str, ResearchTool] = {}
    on: tuple[str, ...] = ()


class KeptTools(OwnersFolder):
    """What `salience.research.tools` asks of the owner's folder."""

    def choices(self) -> ToolChoices:
        try:
            return ToolChoices.model_validate_json((self.folder / _FILE).read_bytes())
        except FileNotFoundError:
            return ToolChoices()
        except (OSError, ValidationError):
            raise NotConnected(f"{self.folder / _FILE} cannot be read, so no research tool can be asked.") from None

    def tools(self) -> dict[str, ResearchTool]:
        return {name: _whole(tool) for name, tool in self.choices().tools.items()}

    def on(self) -> tuple[ResearchTool, ...]:
        choices = self.choices()
        return tuple(_whole(choices.tools[name]) for name in choices.on if name in choices.tools)

    def connect(self, tool: ResearchTool, key: str | None) -> ResearchTool:
        """Keep it and switch it on, after those that are on. Connected anew, it keeps its place and its limit."""
        self.keep_key(_key_name(tool.name), key)
        with self._locked():
            choices = self.choices()
            if (before := choices.tools.get(tool.name)) is not None:
                tool = tool.model_copy(update={"most_a_day": before.most_a_day})
            on = choices.on if tool.name in choices.on else (*choices.on, tool.name)
            self._keep(ToolChoices(tools={**choices.tools, tool.name: tool}, on=on))
        return _whole(tool)

    def disconnect(self, name: str) -> None:
        self._known(name)
        self.keep_key(_key_name(name), None)
        with self._locked():
            choices = self.choices()
            kept = {other: tool for other, tool in choices.tools.items() if other != name}
            self._keep(ToolChoices(tools=kept, on=tuple(other for other in choices.on if other != name)))

    def use(self, names: tuple[str, ...]) -> None:
        """These are on, in this order, and no others."""
        for name in names:
            self._known(name)
        with self._locked():
            self._keep(ToolChoices(tools=self.choices().tools, on=tuple(dict.fromkeys(names))))

    def limit(self, name: str, calls: int) -> None:
        self._known(name)
        with self._locked():
            choices = self.choices()
            changed = ResearchTool.model_validate(choices.tools[name].model_dump() | {"most_a_day": calls})
            self._keep(ToolChoices(tools={**choices.tools, name: changed}, on=choices.on))

    def key_of(self, name: str) -> str | None:
        return self._keys().get(_key_name(name))

    # --- How often each was asked

    def used_today(self, name: str) -> int:
        return self._days().get(date.today().isoformat(), {}).get(name, 0)

    def take(self, name: str) -> bool:
        """Count a call before it is made, or say that the day's calls are used up. One that fails counts too."""
        most = self._known(name).most_a_day
        with self._locked():
            days, today = self._days(), date.today().isoformat()
            used = days.get(today, {}).get(name, 0)
            if used >= most:
                return False
            days[today] = {**days.get(today, {}), name: used + 1}
            self._write(_USED, json.dumps(dict(sorted(days.items())[-_DAYS_KEPT:])))
        return True

    def _days(self) -> dict[str, dict[str, int]]:
        try:
            days = json.loads((self.folder / _USED).read_bytes())
            return {str(day): {str(name): int(calls) for name, calls in tools.items()} for day, tools in days.items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, AttributeError, TypeError):
            # Not taken for none: then the limit would not hold.
            raise NotConnected("How often research tools were asked cannot be read, so no research tool is asked.") from None

    def _known(self, name: str) -> ResearchTool:
        tools = self.choices().tools
        if name not in tools:
            connected = f"Connected are {', '.join(sorted(tools))}." if tools else "None is connected yet."
            raise NotConnected(f"No research tool called {name} is connected. {connected} Look with `content research list`.")
        return tools[name]

    def _keep(self, choices: ToolChoices) -> None:
        self._write(_FILE, choices.model_dump_json(indent=2, exclude_defaults=True))


def _key_name(name: str) -> str:
    """A model's provider can have the same name, and its key lies in the same file."""
    return f"research-tool/{name}"


def _whole(tool: ResearchTool) -> ResearchTool:
    """With the jobs from the table where the owner named none, so that a table that was put right counts at once."""
    profile = PROFILES.get(tool.name)
    if profile is None or tool.does:
        return tool
    return tool.model_copy(update={"search": profile.search, "fetch": profile.fetch})
