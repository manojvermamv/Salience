"""Which model does which work, and how it is reached.

A model is named `provider/model`, as in `anthropic/claude-opus-5-6`. All of it lies in one folder that only the owner
can read: `connections.json` with the choices, `keys.json` with the keys, and what was spent on each day. A key can also
come from the environment. Nothing here prints one.
"""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

Role = Literal["checks", "writer", "eye"]
Speaks = Literal["claude", "openai", "agent"]
ModelName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]*/\S{1,200}$")]

SETTING = "MODEL_CONNECTIONS_DIR"


class NotConnected(RuntimeError):
    """`str()` is a sentence for a person."""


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


class Connections:
    """The folder with all this. It is read anew each time, so a change counts without a restart."""

    def __init__(self, folder: Path, environment: Mapping[str, str] = os.environ) -> None:
        self.folder = folder
        self._environment = environment

    @classmethod
    def usual(cls, environment: Mapping[str, str] = os.environ) -> Connections:
        chosen = environment.get(SETTING, "").strip()
        return cls(Path(chosen) if chosen else Path.home() / ".local/share/salience/connections", environment)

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

    def keep_key(self, provider: str, key: str | None) -> None:
        """Keep it, or with None forget it."""
        with self._locked():
            keys = {name: one for name, one in self._keys().items() if name != provider}
            self._write("keys.json", json.dumps(keys | ({provider: key} if key else {})))

    def _keys(self) -> dict[str, str]:
        try:
            keys = json.loads((self.folder / "keys.json").read_bytes())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise NotConnected("The file with the keys cannot be read, so no model can be asked.") from None
        return keys if isinstance(keys, dict) else {}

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

    # --- Files

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.folder / ".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def _write(self, name: str, text: str) -> None:
        half = self.folder / f".{name}.{os.getpid()}"
        descriptor = os.open(half, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(half, self.folder / name)
