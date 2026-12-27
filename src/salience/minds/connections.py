"""Which model does which work, and how it is reached.

A model is named `provider/model`, as in `anthropic/claude-opus-5-6`. All of it lies in one folder that only the owner
can read: `connections.json` with the choices, `keys.json` with the keys, and what was spent on each day. A key can also
come from the environment. Nothing here prints one.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator

from salience.minds import agent_programs
from salience.minds.keeping import SETTING, NotConnected, OwnersFolder

__all__ = ["PROVIDERS", "SETTING", "Choices", "Connections", "NotConnected", "Price", "Provider", "Role"]

Role = Literal["checks", "writer", "eye"]
Speaks = Literal["claude", "openai", "agent", "program"]
ModelName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]*/\S{1,200}$")]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Provider(_Model):
    speaks: Speaks = "openai"  # chat completions, which nearly every provider has
    url: str | None = None  # None where its own package knows it
    key_names: tuple[str, ...] = ()  # of the environment, the first that is set counts


class Price(_Model):
    """US dollars for a million tokens."""

    asked: float = Field(ge=0)
    answered: float = Field(ge=0)
    sees: bool = True  # whether it can be shown pictures


# Addresses and names of keys as each provider's own pages give them, and as the open catalogue models.dev lists them.
PROVIDERS: Mapping[str, Provider] = {
    "anthropic": Provider(speaks="claude", key_names=("ANTHROPIC_API_KEY",)),
    "openai": Provider(url="https://api.openai.com/v1", key_names=("OPENAI_API_KEY",)),
    "google": Provider(
        url="https://generativelanguage.googleapis.com/v1beta/openai", key_names=("GEMINI_API_KEY", "GOOGLE_API_KEY")
    ),
    "openrouter": Provider(url="https://openrouter.ai/api/v1", key_names=("OPENROUTER_API_KEY",)),
    "xai": Provider(url="https://api.x.ai/v1", key_names=("XAI_API_KEY",)),
    "mistral": Provider(url="https://api.mistral.ai/v1", key_names=("MISTRAL_API_KEY",)),
    "deepseek": Provider(url="https://api.deepseek.com", key_names=("DEEPSEEK_API_KEY",)),
    "groq": Provider(url="https://api.groq.com/openai/v1", key_names=("GROQ_API_KEY",)),
    "moonshotai": Provider(url="https://api.moonshot.ai/v1", key_names=("MOONSHOT_API_KEY",)),
    "alibaba": Provider(
        url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1", key_names=("DASHSCOPE_API_KEY",)
    ),
    # Nobody's service: the questions wait in a folder until an agent, such as Claude Code, answers them.
    "agent": Provider(speaks="agent"),
    # Nobody's service either: an agent program on this computer, such as cli/claude, is run once for each question.
    agent_programs.PROVIDER: Provider(speaks="program"),
}


class Choices(_Model):
    model: ModelName | None = None  # for all work that has none of its own
    roles: dict[Role, ModelName] = {}
    most_usd_a_day: float = Field(default=1.0, ge=0)
    providers: dict[str, Provider] = {}  # the owner's own, or in place of one above
    prices: dict[ModelName, Price] = {}
    # Agent programs that stand in where no model is chosen, the first that answers. None of them: no stand-in.
    agents: tuple[str, ...] = tuple(agent_programs.PROGRAMS)

    @field_validator("agents")
    @classmethod
    def _are_known(cls, agents: tuple[str, ...]) -> tuple[str, ...]:
        unknown = [name for name in agents if name not in agent_programs.PROGRAMS]
        if unknown:
            raise ValueError(f"agents may be {', '.join(agent_programs.PROGRAMS)}, and not {', '.join(unknown)}")
        return tuple(dict.fromkeys(agents))


class Connections(OwnersFolder):
    """Which model does which work."""

    # --- What was chosen

    def choices(self) -> Choices:
        try:
            return Choices.model_validate_json((self.folder / "connections.json").read_bytes())
        except FileNotFoundError:
            return Choices()
        except (OSError, ValidationError):
            raise NotConnected(f"{self.folder / 'connections.json'} cannot be read, so no model can be asked.") from None

    def change(self, **changes: object) -> Choices:
        with self._locked():
            changed = Choices.model_validate(self.choices().model_dump() | changes)
            self._write("connections.json", changed.model_dump_json(indent=2, exclude_defaults=True))
        return changed

    def model_for(self, role: Role) -> str | None:
        """What the owner chose for this work, else the first agent program that stands in."""
        return next(iter(self.models_for(role)), None)

    def chosen_for(self, role: Role) -> str | None:
        choices = self.choices()
        return choices.roles.get(role) or choices.model

    def models_for(self, role: Role) -> list[str]:
        """The chosen model alone. Without one, the agent programs that are installed and not resting, in their order."""
        chosen = self.chosen_for(role)
        if chosen is not None:
            return [chosen]
        resting, now = self._resting(), time.time()
        return [
            f"{agent_programs.PROVIDER}/{name}" for name in self.choices().agents
            if resting.get(name, 0) <= now and agent_programs.path_of(name, self._environment)
        ]  # fmt: skip

    def rest(self, program: str) -> None:
        """It did not answer, so for a while the next one stands in."""
        with self._locked():
            until = {name: when for name, when in self._resting().items() if when > time.time()}
            self._write("agents-resting.json", json.dumps(until | {program: time.time() + agent_programs.REST_SECONDS}))

    def _resting(self) -> dict[str, float]:
        try:
            found = json.loads((self.folder / "agents-resting.json").read_bytes())
            return {str(name): float(when) for name, when in found.items()}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}  # nothing depends on it but which program is asked first

    @property
    def environment(self) -> Mapping[str, str]:
        return self._environment

    def provider(self, name: str) -> Provider:
        found = self.choices().providers.get(name) or PROVIDERS.get(name)
        if found is None:
            known = ", ".join(sorted(PROVIDERS))
            raise NotConnected(f"No provider is called {name}. Known are {known}; connect another with its address.")
        return found

    # --- Keys

    def key(self, provider: str) -> str | None:
        kept = self._keys().get(provider)
        names = self.provider(provider).key_names
        return kept or next((self._environment[name] for name in names if self._environment.get(name)), None)

    # --- Money

    def spent_today(self) -> float:
        return self._spent().get(date.today().isoformat(), 0.0)

    def price(self, model: str) -> Price:
        provider, _, name = model.partition("/")
        speaks = self.provider(provider).speaks
        if speaks == "agent":
            return Price(asked=0, answered=0)
        if speaks == "program":  # the owner pays its maker, and not by the question
            known = agent_programs.PROGRAMS.get(name)
            if known is None:
                raise NotConnected(f"No agent program is called {name}. Known are {', '.join(agent_programs.PROGRAMS)}.")
            return Price(asked=0, answered=0, sees=known.sees)
        found = self.choices().prices.get(model)
        if found is None:
            raise NotConnected(f"What {model} costs is not known, so it is not asked. Choose it again with its prices.")
        return found

    def require_money(self) -> None:
        most = self.choices().most_usd_a_day
        if self.spent_today() >= most:
            raise NotConnected(f"The limit of ${most:g} a day for models is reached. It goes on tomorrow.")

    def paid(self, model: str, asked: int, answered: int) -> float:
        """Write down what an answer cost, from its tokens."""
        price = self.price(model)
        dollars = (asked * price.asked + answered * price.answered) / 1_000_000
        with self._locked():
            today = date.today().isoformat()
            days = dict(sorted(self._spent().items())[-60:])
            days[today] = days.get(today, 0.0) + dollars
            self._write("spent.json", json.dumps(days))
        return dollars

    def _spent(self) -> dict[str, float]:
        try:
            days = json.loads((self.folder / "spent.json").read_bytes())
            return {str(day): float(dollars) for day, dollars in days.items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, AttributeError, TypeError):
            # Not taken for nothing: then the limit would not hold.
            raise NotConnected("What was spent on models cannot be read, so no model is asked.") from None
