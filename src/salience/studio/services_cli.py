"""`content artist ...`: connect who films, speaks, plays and hears, choose the model, and say what they may cost in a day."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from pathlib import Path
from typing import Any, NoReturn
from uuid import uuid4

from pydantic import ValidationError

from salience.minds.keeping import NotConnected
from salience.shared.wording import dollars, listed
from salience.studio.connected_tool import ConnectedTool
from salience.studio.contracts import Ability, ToolBroken
from salience.studio.services import SERVICES, Artists, service
from salience.studio.services_words import WORK, add_artist_parser
from salience.studio.tools import BUILT_IN, runway

__all__ = ["add_artist_parser", "run_artist_command"]

_NOBODY = "nobody chosen, so only what is free"


def run_artist_command(parsed: argparse.Namespace, artists: Artists | None = None) -> object:
    artists = artists or Artists.usual()
    try:
        return _dispatch(parsed, artists)
    except NotConnected as why:
        _fail(str(why))
    except ValidationError as error:
        _fail(f"That cannot be kept: {error.errors()[0]['msg']}")


def _dispatch(parsed: argparse.Namespace, artists: Artists) -> object:
    match parsed.artist_command:
        case "status":
            return _status(artists)
        case "connect":
            return _connect(parsed.service, artists)
        case "disconnect":
            for key, _ in service(parsed.service).keys:
                artists.keep_key(key, None)
            return _status(artists)
        case "list" if parsed.service is None:
            return {name: _in_a_line(artists, name) for name in SERVICES}
        case "list":
            offers = service(parsed.service).models
            return {f"{parsed.service}/{one.name}": f"{_word(one.ability)}: {one.says}" for one in offers}
        case "use" if parsed.model == "none":
            artists.leave(WORK[parsed.work] if parsed.work else None)
            return _status(artists)
        case "use":
            artists.use(parsed.model)
            return _status(artists)
        case "limit":
            artists.limit(parsed.dollars)
            return _status(artists)
        case "portrait":
            return asyncio.run(_portrait(parsed.looks, parsed.to, artists))
        case _:
            return asyncio.run(_test(artists))


def _word(ability: Ability) -> str:
    return next(word for word, one in WORK.items() if one == ability)


def _in_a_line(artists: Artists, name: str) -> str:
    found = service(name)
    does = listed([_word(ability) for ability in found.tools])
    if artists.is_connected(name):
        return f"connected: {does}"
    return f"{does}; make a key at {found.page}, then: content artist connect {name}"


def _status(artists: Artists) -> dict[str, Any]:
    choices = artists.choices()
    return {
        **{word: choices.chosen.get(ability, _NOBODY) for word, ability in WORK.items()},
        "connected": [name for name in SERVICES if artists.is_connected(name)],
        "spent_today_usd": round(artists.spent_today() / 1_000_000, 4),
        "most_a_day_usd": choices.most_usd_a_day,
        "folder": str(artists.folder),
    }


def _connect(name: str, artists: Artists) -> object:
    found = service(name)
    if not sys.stdin.isatty():
        _fail("A key is typed in by you in a terminal, so that it stands in no command and no history.")
    typed = {key: getpass.getpass(f"{found.label} {called} (it is not shown): ").strip() for key, called in found.keys}
    if not all(typed.values()):
        _fail("Nothing was typed, so nothing was changed.")
    for key, value in typed.items():
        artists.keep_key(key, value)
    return {"connected": name, "next": f"content artist list {name}, then: content artist use {name}/MODEL"}


async def _portrait(looks: str, to: Path, artists: Artists) -> object:
    """It costs a few cents, so it is asked for here and in no other way."""
    if to.exists():
        _fail(f"{to} is there already. Name another file.")
    if not artists.is_connected("runway"):
        _fail("Runway makes these pictures, and it is not connected: `content artist connect runway`.")
    if not sys.stdin.isatty() or input(f"It costs {dollars(runway.PORTRAIT_MICROS)} at Runway. Make it? [y/N] ").strip().casefold() not in ("y", "yes"):
        _fail("Nothing was made, and nothing was paid.")
    order = f"portrait-{uuid4()}"
    if (why_not := artists.take(order, runway.PORTRAIT_MICROS)) is not None:
        _fail(why_not)
    tool = runway.RunwayVideo(artists.settings_for("runway"))
    try:
        paid = await tool.portrait(looks, to)
    except ToolBroken as broken:
        if not broken.may_have_started:
            artists.settle(order, 0)
        _fail(str(broken))
    finally:
        await tool.aclose()
    artists.settle(order, paid)
    return {"picture": str(to), "it_cost_usd": paid / 1_000_000, "next": f"name it in your script: Priya ({to.name}): {looks[:60]}"}


async def _test(artists: Artists) -> object:
    tools = [(tool_id, name) for name, one in SERVICES.items() if artists.is_connected(name) for tool_id in one.tools.values()]
    if not tools:
        _fail("No artist is connected yet. Look with `content artist list`.")
    said: dict[str, str] = {}
    for tool_id, name in tools:
        tool = ConnectedTool(BUILT_IN[tool_id], name, artists)
        try:
            # Its own tool, since an ear that nobody chose has a key to try as well.
            said[tool_id] = await tool.tool.check() or ("works" if SERVICES[name].proves_keys else _not_proven(name))
        except ToolBroken as broken:
            said[tool_id] = str(broken)
        finally:
            await tool.aclose()
    return said | {"it cost": "nothing"}


def _not_proven(name: str) -> str:
    return f"its key is here, and the first order shows whether it is right, since {SERVICES[name].label} has no free question"


def _fail(says: str) -> NoReturn:
    print(says, file=sys.stderr)
    raise SystemExit(1)
