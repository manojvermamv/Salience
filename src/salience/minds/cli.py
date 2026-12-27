"""`content model ...`: connect a provider, choose the model that thinks for Salience, or answer in its place."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import sys
import time
from typing import Any, NoReturn

from pydantic import BaseModel, ValidationError

from salience.minds import agent_programs, catalog
from salience.minds.by_agent import NotAnAnswer, Questions
from salience.minds.connections import PROVIDERS, Connections, NotConnected, Price, Provider
from salience.minds.mind import Mind, MindAway, NoAnswer

FIRST = """\
What to do first:
  content model connect anthropic            give a provider's key; it is typed in and never shown
  content model list anthropic               its models, with what they cost
  content model use anthropic/claude-opus-5-6     it checks facts, writes and looks at pictures from now on
  content model use openai/MODEL --for eye   another model for one kind of work: checks, writer or eye
  content model limit 2                      dollars a day at most, for all models together
  content model test                         asks it one small question
  content model use agent/NAME               no provider: an agent answers, with `questions` and `answer`

Without a model, an agent program that you are signed in to answers: claude, codex, agy or opencode, the first that does.
  content model agents opencode claude       which of them stand in, and in which order; `none` turns that off
  content model use cli/codex                only this one, also for --for one kind of work

With Claude, `ant auth login` signs you in with the browser, and then no key is needed.
"""


def add_model_parser(parser: argparse.ArgumentParser) -> None:
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    parser.epilog = FIRST
    commands = parser.add_subparsers(dest="model_command", required=True)
    commands.add_parser("status", help="which model does what, and what was spent today")
    connect = commands.add_parser("connect", help="give the key of a provider, or its address when it is not known here")
    connect.add_argument("provider")
    connect.add_argument("--url", help="of a provider that is not known here and speaks chat completions")
    connect.add_argument("--no-key", action="store_true", help="it needs none")
    forget = commands.add_parser("disconnect", help="forget the key of a provider")
    forget.add_argument("provider")
    listed = commands.add_parser("list", help="the providers, or the models of one with their prices")
    listed.add_argument("provider", nargs="?")
    use = commands.add_parser("use", help="choose the model: PROVIDER/MODEL, or none")
    use.add_argument("model")
    use.add_argument("--for", dest="role", choices=("checks", "writer", "eye"), help="only this kind of work")
    use.add_argument("--asked", type=float, help="dollars for a million tokens in, when the list does not have it")
    use.add_argument("--answered", type=float, help="the same for tokens out")
    limit = commands.add_parser("limit", help="the most dollars a day")
    limit.add_argument("dollars", type=float)
    commands.add_parser("test", help="ask the model one small question")
    agents = commands.add_parser("agents", help="the agent programs that answer without a model, in their order, or none")
    agents.add_argument("programs", nargs="+", metavar="PROGRAM")
    waiting = commands.add_parser("questions", help="for an agent: what waits for an answer")
    waiting.add_argument("--wait", type=float, default=0, help="seconds to wait for one")
    answer = commands.add_parser("answer", help="for an agent: answer one, with JSON of the shape that was asked for")
    answer.add_argument("question_id")
    answer.add_argument("answer", nargs="?", help="left out, it is read from the input")


def run_model_command(parsed: argparse.Namespace, connections: Connections | None = None) -> object:
    connections = connections or Connections.usual()
    try:
        return _dispatch(parsed, connections)
    except (NotConnected, NotAnAnswer, MindAway, NoAnswer) as why:
        _fail(str(why))
    except ValidationError as error:
        _fail(f"That cannot be kept: {error.errors()[0]['msg'].removeprefix('Value error, ')}")


def _dispatch(parsed: argparse.Namespace, connections: Connections) -> object:
    match parsed.model_command:
        case "status":
            return _status(connections)
        case "connect":
            return _connect(parsed, connections)
        case "disconnect":
            connections.keep_key(parsed.provider, None)
            return _status(connections)
        case "list" if parsed.provider is None:
            return {name: _reached(connections, name) for name in sorted({*PROVIDERS, *connections.choices().providers})}
        case "list":
            found = catalog.models(catalog.fetched(), parsed.provider)
            return {f"{parsed.provider}/{name}": _costs(price) for name, price in found.items()}
        case "use":
            return _use(parsed, connections)
        case "limit":
            connections.change(most_usd_a_day=parsed.dollars)
            return _status(connections)
        case "test":
            return asyncio.run(_test(connections))
        case "agents":
            connections.change(agents=() if parsed.programs == ["none"] else tuple(parsed.programs))
            return _status(connections)
        case "questions":
            return _questions(Questions(connections.folder), parsed.wait)
        case _:
            Questions(connections.folder).answer(parsed.question_id, parsed.answer or sys.stdin.read())
            return {"answered": parsed.question_id}


def _status(connections: Connections) -> dict[str, Any]:
    choices = connections.choices()
    work = {role: connections.model_for(role) or "none, so this computer's own tools do it" for role in ("checks", "writer", "eye")}
    providers = {model.split("/", 1)[0] for model in work.values() if "/" in model}
    return {
        "work": work, "providers": {name: _reached(connections, name) for name in sorted(providers)},
        "agents": {"order": list(choices.agents), "installed": agent_programs.found(connections.environment)},
        "spent_today_usd": round(connections.spent_today(), 4), "most_a_day_usd": choices.most_usd_a_day,
        "folder": str(connections.folder),
    }  # fmt: skip


def _reached(connections: Connections, name: str) -> str:
    provider = connections.provider(name)
    if provider.speaks == "agent":
        return "an agent answers"
    if provider.speaks == "program":
        return "an agent program that you are signed in to answers"
    if connections.key(name):
        return "has a key"
    if provider.speaks == "claude":
        return "no key; a sign-in with `ant auth login` is used when there is one"
    return "no key yet" if provider.key_names else "needs no key"


def _connect(parsed: argparse.Namespace, connections: Connections) -> object:
    name = parsed.provider
    if parsed.url:
        kept = {} if parsed.no_key else {"key_names": (f"{name.upper().replace('-', '_')}_API_KEY",)}
        provider = Provider(url=parsed.url, **kept)
        connections.change(providers={**connections.choices().providers, name: provider})
    provider = connections.provider(name)
    if provider.speaks not in ("agent", "program") and not parsed.no_key:
        if not sys.stdin.isatty():
            _fail("A key is typed in by you in a terminal, so that it stands in no command and no history.")
        key = getpass.getpass(f"Key for {name} (it is not shown): ").strip()
        if not key:
            _fail("Nothing was typed, so nothing was changed.")
        connections.keep_key(name, key)
    return {"connected": name, "next": f"content model list {name}, then: content model use {name}/MODEL"}


def _use(parsed: argparse.Namespace, connections: Connections) -> object:
    choices, model = connections.choices(), None if parsed.model == "none" else parsed.model
    if model is not None:
        provider, _, name = model.partition("/")
        speaks = connections.provider(provider).speaks
        if not name:
            _fail("Name it as PROVIDER/MODEL.")
        if speaks == "program":
            connections.price(model)  # says which programs are known
        elif speaks != "agent":
            if parsed.asked is not None and parsed.answered is not None:
                price = Price(asked=parsed.asked, answered=parsed.answered)
            else:
                found = catalog.models(catalog.fetched(), provider).get(name)
                if found is None:
                    _fail(f"{model} is not in the list of models. Look with `list {provider}`, or give --asked and --answered.")
                price = found
            choices = connections.change(prices={**choices.prices, model: price})
    if parsed.role is None:
        connections.change(model=model)
    else:
        roles = {role: one for role, one in choices.roles.items() if role != parsed.role}
        connections.change(roles=roles | ({parsed.role: model} if model else {}))
    return _status(connections)


class _Greeting(BaseModel):
    says: str


async def _test(connections: Connections) -> object:
    mind = Mind(connections)
    began = time.monotonic()
    answer = await mind.ask("writer", "You are tried out.", "Say in five words that you are ready.", _Greeting, seconds=120)
    seconds = round(time.monotonic() - began, 1)
    return {"model": mind.name("writer"), "says": answer.says, "seconds": seconds, "spent_today_usd": round(connections.spent_today(), 4)}


def _questions(questions: Questions, wait: float) -> object:
    end = time.monotonic() + wait
    while not (found := questions.waiting()) and time.monotonic() < end:
        time.sleep(0.3)
    return found


def _costs(price: Price) -> str:
    return f"${price.asked:g} in, ${price.answered:g} out for a million tokens{', sees pictures' if price.sees else ''}"


def _fail(says: str) -> NoReturn:
    print(says, file=sys.stderr)
    raise SystemExit(1)


def printed(result: object) -> None:
    print(json.dumps(result, indent=2, ensure_ascii=False))
