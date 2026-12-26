"""Which model does which work, and how it is reached.

A model is named `provider/model`, as in `anthropic/claude-opus-5-6`. All of it lies in one folder that only the owner
can read: `connections.json` with the choices, `keys.json` with the keys, and what was spent on each day. A key can also
come from the environment. Nothing here prints one.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from salience.minds.keeping import SETTING, NotConnected, OwnersFolder

__all__ = ["PROVIDERS", "SETTING", "Choices", "Connections", "NotConnected", "Price", "Provider", "Role"]

Role = Literal["checks", "writer", "eye"]
Speaks = Literal["claude", "openai", "agent"]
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
}


class Choices(_Model):
    model: ModelName | None = None  # for all work that has none of its own
    roles: dict[Role, ModelName] = {}
    most_usd_a_day: float = Field(default=1.0, ge=0)
    providers: dict[str, Provider] = {}  # the owner's own, or in place of one above
    prices: dict[ModelName, Price] = {}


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
        choices = self.choices()
        return choices.roles.get(role) or choices.model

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
        if self.provider(model.split("/", 1)[0]).speaks == "agent":
            return Price(asked=0, answered=0)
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
