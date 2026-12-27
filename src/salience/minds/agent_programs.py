"""Agent programs that answer in place of a provider's model: each is run once for one question.

Where the owner chose no model, the first of these that is installed and answers is the brain. The owner signs in to each
with the program itself, so no key is kept here. A new one is an entry in `PROGRAMS`.

A question can hold words from web pages, so a program gets no tools where it can be told so, works in an empty folder
that is gone afterwards, and is told nothing of this installation's settings.

How each is called was read from its own `--help` on 2026-12-27. Tried with an answer: opencode and agy. claude and codex
were installed but not signed in where this was written, so only their refusals were seen.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROVIDER = "cli"  # a model is named cli/claude, cli/codex and so on
REST_SECONDS = 600  # one that did not answer is left alone so long, where another can stand in
_LONGEST_ARGUMENT = 100_000  # bytes; Linux takes 131072 for one argument
_END_SECONDS = 5
# Of the environment, a program is given only what it needs to find its own sign-in.
_TOLD = ("HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "TMPDIR", "TERM", "SSL_CERT_FILE", "SSL_CERT_DIR")
_TOLD_STARTS = ("LC_", "XDG_", "CLAUDE_", "CODEX_", "OPENCODE_", "ANTIGRAVITY_", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")
_INSTALLED_IN = (".local/bin", ".opencode/bin", ".bun/bin", ".npm-global/bin")  # of the home folder


class ProgramAway(RuntimeError):
    """It could not be asked now. `str()` is a sentence for a person."""


@dataclass(frozen=True)
class Asked:
    instructions: str
    question: str
    schema: dict[str, Any]
    pictures: tuple[Path, ...]
    folder: Path  # empty but for the pictures, and the program works in it

    @property
    def in_words(self) -> str:
        """All of it as one text, for a program that takes no shape."""
        shape = json.dumps(self.schema, ensure_ascii=False)
        return f"{self.instructions}\n\nAnswer with JSON of this schema and nothing else:\n{shape}\n\n{self.question}"


@dataclass(frozen=True)
class AgentProgram:
    program: str
    sign_in: str  # what the owner types to sign in
    sees: bool  # whether it can be shown pictures
    arguments: Callable[[Asked], Sequence[str]]
    answer: Callable[[bytes, Asked], str | None]  # from what it printed; None when that holds no answer
    typed: Callable[[Asked], bytes] = lambda asked: b""  # what it reads as its input


# --- claude


def _claude_arguments(asked: Asked) -> list[str]:
    return [
        "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
        "--json-schema", json.dumps(asked.schema), "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
        "--no-session-persistence", "--system-prompt", asked.instructions,
    ]  # fmt: skip


def _claude_typed(asked: Asked) -> bytes:
    shown = [
        {"type": "image", "source": {"type": "base64", "media_type": _kind(path), "data": _letters(path)}}
        for path in asked.pictures
    ]
    content = [*shown, {"type": "text", "text": asked.question}]
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}}).encode() + b"\n"


def _claude_answer(printed: bytes, asked: Asked) -> str | None:
    result = next((one for one in reversed(_lines(printed)) if one.get("type") == "result"), None)
    if result is None or result.get("is_error"):
        return None
    if isinstance(result.get("structured_output"), dict):
        return json.dumps(result["structured_output"], ensure_ascii=False)
    return _json_in(result.get("result"))


# --- codex


def _codex_arguments(asked: Asked) -> list[str]:
    shape = asked.folder / "shape.json"
    shape.write_text(json.dumps(asked.schema), encoding="utf-8")
    shown = [word for path in asked.pictures for word in ("-i", str(path))]
    return [
        "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--ignore-rules", "--color", "never",
        "-C", str(asked.folder), "--output-schema", str(shape), "-o", str(asked.folder / "answer.txt"), *shown, "-",
    ]  # fmt: skip


def _codex_answer(printed: bytes, asked: Asked) -> str | None:
    try:
        return _json_in((asked.folder / "answer.txt").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --- agy


def _agy_arguments(asked: Asked) -> list[str]:
    shape = asked.folder / "shape.json"
    shape.write_text(json.dumps(asked.schema), encoding="utf-8")
    question = f"{asked.instructions}\n\n{asked.question}"
    return ["--print", question, "--output-format", "json", "--json-schema", str(shape), "--disable-slash-commands", "--sandbox"]


def _agy_answer(printed: bytes, asked: Asked) -> str | None:
    try:
        told = json.loads(printed)
    except ValueError:
        return None
    if not isinstance(told, dict) or told.get("status") != "SUCCESS":
        return None
    if isinstance(told.get("structured_output"), dict):
        return json.dumps(told["structured_output"], ensure_ascii=False)
    return _json_in(told.get("response"))


# --- opencode


def _opencode_arguments(asked: Asked) -> list[str]:
    shown = [word for path in asked.pictures for word in ("--file", str(path))]
    # Its agent "plan" changes no files. `--archived` keeps the question out of the owner's list of sessions.
    return ["run", "--format", "json", "--agent", "plan", "--archived", *shown, "--", asked.in_words]


def _opencode_answer(printed: bytes, asked: Asked) -> str | None:
    parts = [one.get("part") for one in _lines(printed) if one.get("type") == "text"]
    texts = [part["text"] for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)]
    return _json_in("".join(texts))


# In the order in which they stand in, unless the owner sets another.
PROGRAMS: Mapping[str, AgentProgram] = {
    "claude": AgentProgram("claude", "claude, and then /login", True, _claude_arguments, _claude_answer, _claude_typed),
    "codex": AgentProgram(
        "codex", "codex login", True, _codex_arguments, _codex_answer,
        lambda asked: f"{asked.instructions}\n\n{asked.question}".encode(),
    ),  # fmt: skip
    "agy": AgentProgram("agy", "agy login", False, _agy_arguments, _agy_answer),
    "opencode": AgentProgram("opencode", "opencode auth login", True, _opencode_arguments, _opencode_answer),
}


def path_of(name: str, environment: Mapping[str, str]) -> str | None:
    """Where the program is, on the path that was given and where such programs install themselves."""
    known = PROGRAMS.get(name)
    if known is None:
        return None
    home = environment.get("HOME", "")
    places = [environment.get("PATH", ""), *(f"{home}/{place}" for place in _INSTALLED_IN if home)]
    return shutil.which(known.program, path=os.pathsep.join(place for place in places if place) or os.devnull)


def found(environment: Mapping[str, str]) -> list[str]:
    """Those that are installed, in their order."""
    return [name for name in PROGRAMS if path_of(name, environment)]


async def ask(
    name: str, instructions: str, question: str, schema: dict[str, Any], pictures: Sequence[bytes], seconds: float,
    environment: Mapping[str, str],
) -> str:  # fmt: skip
    """The program's answer as JSON text. Raises ProgramAway when it gave none, and TimeoutError never."""
    known = PROGRAMS.get(name)
    if known is None:
        raise ProgramAway(f"No agent program is called {name}. Known are {', '.join(PROGRAMS)}.")
    path = path_of(name, environment)
    if path is None:
        raise ProgramAway(f"{name} is not installed on this computer.")
    with tempfile.TemporaryDirectory(prefix="salience-asks-") as made:
        folder = Path(made)
        shown = []
        for number, picture in enumerate(pictures, 1):
            shown.append(folder / f"picture-{number}.{'png' if picture.startswith(b'\x89PNG') else 'jpg'}")
            shown[-1].write_bytes(picture)
        asked = Asked(instructions, question, schema, tuple(shown), folder)
        arguments = list(known.arguments(asked))
        if any(len(one.encode()) > _LONGEST_ARGUMENT for one in arguments):
            raise ProgramAway(f"The question is too long for {name}.")
        printed = await _run(name, [path, *arguments], known.typed(asked), folder, seconds, environment)
        answer = None if printed is None else known.answer(printed, asked)
    if answer is None:
        raise ProgramAway(f"{name} did not answer. If nobody is signed in to it, sign in with: {known.sign_in}")
    return answer


async def _run(
    name: str, command: list[str], typed: bytes, folder: Path, seconds: float, environment: Mapping[str, str]
) -> bytes | None:
    """What it printed, or None when it ended badly."""
    told = {key: one for key, one in environment.items() if key in _TOLD or key.startswith(_TOLD_STARTS)}
    try:
        running = await asyncio.create_subprocess_exec(
            *command, cwd=folder, env=told, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, start_new_session=True,
        )  # fmt: skip
    except OSError:
        return None
    try:
        async with asyncio.timeout(seconds):
            printed, _ = await running.communicate(typed)
    except TimeoutError:
        raise ProgramAway(f"{name} did not answer in time.") from None
    finally:
        if running.returncode is None:
            await _end(running)
    return printed if running.returncode == 0 else None


async def _end(running: asyncio.subprocess.Process) -> None:
    """It and what it started, since such a program runs others."""
    for signal in (15, 9):
        try:
            os.killpg(running.pid, signal)
        except (ProcessLookupError, PermissionError):
            return
        try:
            async with asyncio.timeout(_END_SECONDS):
                await running.wait()
            return
        except TimeoutError:
            continue


def _lines(printed: bytes) -> list[dict[str, Any]]:
    """The JSON objects, one to a line, that it printed among whatever else."""
    found_here = []
    for line in printed.decode("utf-8", "replace").splitlines():
        try:
            one = json.loads(line)
        except ValueError:
            continue
        if isinstance(one, dict):
            found_here.append(one)
    return found_here


def _json_in(text: object) -> str | None:
    """The JSON object in a text that may have other words around it."""
    if not isinstance(text, str):
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        return json.dumps(json.loads(text[start : end + 1]), ensure_ascii=False)
    except ValueError:
        return None


def _kind(path: Path) -> str:
    return "image/png" if path.suffix == ".png" else "image/jpeg"


def _letters(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode()
