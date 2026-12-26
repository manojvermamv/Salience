"""The artists that can be connected: who makes the video and the audio (voice and music), the ear that checks, and
what they may take in a day.

An artist is a service with an account of the owner's. Some make one thing, some have the models of many makers behind
one key. What each can do and costs is here, so that connecting one is a key and a choice, as with the models that
think (`salience.minds.connections`), whose folder this shares.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from salience.minds.keeping import NotConnected, OwnersFolder
from salience.shared.wording import dollars
from salience.studio.contracts import Ability
from salience.studio.tools import elevenlabs, higgsfield, kling, omni, runway, sarvam, seedance
from salience.studio.tools.filming import Model

_DAYS_KEPT = 60


class NotChosen(NotConnected):
    """`str()` is a sentence for a person."""


@dataclass(frozen=True)
class Offer:
    """One thing that can be chosen at a service."""

    name: str
    ability: Ability
    says: str  # what it does and costs, in a few words


@dataclass(frozen=True)
class Service:
    label: str
    page: str  # where its key is made
    keys: tuple[tuple[str, str], ...]  # the name of each, and what to call it when it is asked for
    tools: Mapping[Ability, str]
    models: tuple[Offer, ...]
    model_setting: str | None = None  # by which its tool that films is told the model
    proves_keys: bool = True  # whether something free can be asked that shows if a key is right


def _films(model: Model[Any]) -> str:
    best, *others = [f"{_dollars(one.dollars)}{' a second' if not at else ''} at {one.lines}{' lines' if not at else ''}" for at, one in enumerate(model.qualities)]
    lengths = f"{model.seconds[0]} to {model.seconds[-1]} seconds"
    besides = [f"and up to {_dollars(model.besides)} for each clip"] if model.besides else []
    return ", ".join([lengths, best, *others[-1:], *besides])


def _dollars(price: Decimal) -> str:
    """With a tenth of a cent where there is one, and never lower than it is."""
    said = f"{price.quantize(Decimal('0.001'), ROUND_CEILING)}"
    return f"${said.removesuffix('0')}"


SERVICES: Mapping[str, Service] = {
    "runway": Service(
        label="Runway",
        page="https://dev.runway.com",
        keys=((runway.KEY_NAME, "API key"),),
        tools={"shot": "runway-video"},
        models=tuple(Offer(model.name, "shot", _films(model)) for model in runway.MODELS),
        model_setting=runway.MODEL_NAME,
    ),
    "kling": Service(
        label="Kling",
        page="https://kling.ai/dev/api-key",
        keys=((kling.KEY_NAME, "API key"),),
        tools={"shot": "kling-video"},
        models=tuple(Offer(model.name, "shot", _films(model)) for model in kling.MODELS),
        model_setting=kling.MODEL_NAME,
    ),
    "google": Service(
        label="Google",
        page="https://aistudio.google.com/apikey",
        keys=((omni.KEY_NAME, "Gemini API key"),),
        tools={"shot": "omni-video", "voice": "gemini-voice", "ear": "gemini-ear"},
        models=(
            *(Offer(model.name, "shot", _films(model)) for model in omni.MODELS),
            Offer("voice", "voice", "voices in many languages, for about two cents a minute, and twice that from 2027-01-01"),
            Offer("hearing", "ear", "many languages, also mixed, for a third of a cent a minute"),
        ),
        model_setting=omni.MODEL_NAME,
    ),
    "seedance": Service(
        label="Seedance at BytePlus",
        page="https://ai.byteplus.com/ark/region:ap-southeast-1/apikey",
        keys=((seedance.KEY_NAME, "API key"),),
        tools={"shot": "seedance-video"},
        models=tuple(Offer(model.name, "shot", _films(model)) for model in seedance.MODELS),
        model_setting=seedance.MODEL_NAME,
    ),
    "higgsfield": Service(
        label="Higgsfield",
        page="https://cloud.higgsfield.ai",
        keys=(("HIGGSFIELD_KEY_ID", "key ID"), ("HIGGSFIELD_KEY_SECRET", "key secret")),
        tools={"shot": "higgsfield-video"},
        models=tuple(
            Offer(model.name, "shot", f"{model.seconds[0]} to {model.seconds[1]} seconds, at the price it gives for each clip")
            for model in higgsfield.MODELS
        ),
    ),
    "elevenlabs": Service(
        label="ElevenLabs",
        page="https://elevenlabs.io/app/settings/api-keys",
        keys=((elevenlabs.KEY_NAME, "API key"),),
        tools={"voice": "elevenlabs-voice", "music": "elevenlabs-music", "ear": "elevenlabs-ear"},
        models=(
            Offer("voice", "voice", "voices in many languages, by the letters spoken"),
            Offer("music", "music", "music made for the video, by its length"),
            Offer("hearing", "ear", "many languages, for a third of a cent a minute"),
        ),
    ),
    "sarvam": Service(
        label="Sarvam",
        page="https://dashboard.sarvam.ai",
        keys=((sarvam.KEY_NAME, "API key"),),
        tools={"voice": "sarvam-voice", "ear": "sarvam-ear"},
        models=(
            Offer("voice", "voice", "voices for Hindi, for Hindi with English and for nine more, 2 rupees for 1,000 letters"),
            Offer("hearing", "ear", "the languages of India, also with English in them, for half a rupee a minute"),
        ),
        proves_keys=False,
    ),
}
SERVICE_OF: Mapping[str, str] = {tool_id: name for name, one in SERVICES.items() for tool_id in one.tools.values()}


class ArtistChoices(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    chosen: dict[Ability, str] = {}  # SERVICE/MODEL for each kind of work
    most_usd_a_day: float = Field(default=5.0, ge=0)


def service(name: str) -> Service:
    if name not in SERVICES:
        raise NotChosen(f"No artist is called {name}. Known are {', '.join(sorted(SERVICES))}.")
    return SERVICES[name]


class Artists(OwnersFolder):
    """What the owner connected and chose, and what artists have cost today."""

    def choices(self) -> ArtistChoices:
        try:
            return ArtistChoices.model_validate_json((self.folder / "artists.json").read_bytes())
        except FileNotFoundError:
            return ArtistChoices()
        except (OSError, ValidationError):
            raise NotChosen(f"{self.folder / 'artists.json'} cannot be read, so no artist can be asked.") from None

    def _change(self, **changes: object) -> ArtistChoices:
        with self._locked():
            changed = ArtistChoices.model_validate(self.choices().model_dump() | changes)
            self._write("artists.json", changed.model_dump_json(indent=2))
        return changed

    def use(self, choice: str) -> ArtistChoices:
        name, _, model = choice.partition("/")
        found = service(name)
        if not model:
            raise NotChosen("Name it as PROVIDER/MODEL.")
        offer = next((one for one in found.models if one.name == model), None)
        if offer is None:
            raise NotChosen(f"{found.label} has no model {model} that is known here. Look with `content artist list {name}`.")
        return self._change(chosen=self.choices().chosen | {offer.ability: choice})

    def use_all(self, name: str, work: Collection[Ability], *, only_where_nobody_is: bool = False) -> ArtistChoices:
        """One service for each of these kinds of work that it can do, with the first of its models for it."""
        found, chosen = service(name), dict(self.choices().chosen)
        for ability in work:
            offer = next((one for one in found.models if one.ability == ability), None)
            if offer is not None and not (only_where_nobody_is and ability in chosen):
                chosen[ability] = f"{name}/{offer.name}"
        return self._change(chosen=chosen)

    def leave(self, ability: Ability | None = None) -> ArtistChoices:
        kept = {one: choice for one, choice in self.choices().chosen.items() if ability is not None and one != ability}
        return self._change(chosen=kept)

    def limit(self, usd: float) -> ArtistChoices:
        return self._change(most_usd_a_day=usd)

    def tools(self) -> dict[Ability, str]:
        """The tool that does each kind of work that an artist was chosen for."""
        return {ability: service(choice.split("/", 1)[0]).tools[ability] for ability, choice in self.choices().chosen.items()}

    def is_connected(self, name: str) -> bool:
        settings = self.settings_for(name)
        return all(settings.get(key, "").strip() for key, _ in service(name).keys)

    def settings_for(self, name: str) -> dict[str, str]:
        """What the tools of a service are told: the installation's settings, with the keys that were typed in and the
        model that was chosen in the place of theirs."""
        found, kept = service(name), self._keys()
        settings = dict(self._environment) | {key: kept[key] for key, _ in found.keys if key in kept}
        films, _, model = self.choices().chosen.get("shot", "").partition("/")
        if found.model_setting is not None and films == name:
            settings[found.model_setting] = model
        return settings

    def looks_like(self) -> tuple[tuple[int, int] | None, ...]:
        """Something that is another one as soon as a key or a choice was changed."""
        states: list[tuple[int, int] | None] = []
        for name in ("keys.json", "artists.json"):
            try:
                known = (self.folder / name).stat()
                states.append((known.st_ino, known.st_mtime_ns))
            except OSError:
                states.append(None)
        return tuple(states)

    # --- Money

    def spent_today(self) -> int:
        """Millionths of a dollar. What is under way counts with the most that it can cost."""
        return sum(one["micros"] for one in self._days().get(date.today().isoformat(), {}).values())

    def lacks(self, micros: int) -> str | None:
        """Why an order of so much may not be sent today, or None when it may."""
        most = round(self.choices().most_usd_a_day * 1_000_000)
        left = max(0, most - self.spent_today())
        if micros <= left:
            return None
        return (
            f"This would cost {dollars(micros)}, and {dollars(left)} is left of the {dollars(most)} a day "
            "for artists. It goes on tomorrow."
        )

    def take(self, order: str, micros: int) -> str | None:
        """Count an order before it is sent, or say why it may not be. The same order again counts once."""
        with self._locked():
            days = self._days()
            if any(order in orders for orders in days.values()):
                return None
            if (why_not := self.lacks(micros)) is not None:
                return why_not
            days.setdefault(date.today().isoformat(), {})[order] = {"micros": micros, "job": None}
            self._keep(days)
        return None

    def known_as(self, order: str, job_id: str) -> None:
        """The number that the service gave to an order, by which its end will be told."""
        with self._locked():
            days = self._days()
            for orders in days.values():
                if order in orders:
                    orders[order]["job"] = job_id
            self._keep(days)

    def settle(self, name: str, micros: int) -> None:
        """What an order did cost, by its own name or the service's number for it."""
        with self._locked():
            days, changed = self._days(), False
            for orders in days.values():
                for order in [one for one, about in orders.items() if name in (one, about["job"])]:
                    changed = changed or orders[order]["micros"] != micros
                    orders[order]["micros"] = micros
                    if not micros:  # so that the same order counts again when it is sent anew
                        del orders[order]
            if changed:
                self._keep(days)

    def _days(self) -> dict[str, dict[str, dict[str, Any]]]:
        try:
            days = json.loads((self.folder / "artists-spent.json").read_bytes())
            return {
                str(day): {str(name): {"micros": int(one["micros"]), "job": one["job"]} for name, one in orders.items()}
                for day, orders in days.items()
            }
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, AttributeError, TypeError, KeyError):
            # Not taken for nothing: then the limit would not hold.
            raise NotChosen("What was spent on artists cannot be read, so nothing is ordered from them.") from None

    def _keep(self, days: Mapping[str, object]) -> None:
        first = date.fromordinal(date.today().toordinal() - _DAYS_KEPT).isoformat()
        self._write("artists-spent.json", json.dumps({day: orders for day, orders in sorted(days.items()) if day >= first and orders}))
