"""Questions that an agent answers in place of a provider's model.

Each lies as a file in `questions` until its answer is there or nobody waits any more. So whoever works on this computer
can be the model: Claude Code in a terminal, or a person who tries something out.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

_LOOK_SECONDS = 0.2
_HERE_SECONDS = 120  # an agent that looked so lately may be busy with an answer


class NotAnAnswer(ValueError):
    """`str()` says what is wrong with it, for whoever gave it."""


class Questions:
    def __init__(self, folder: Path) -> None:
        self._folder = folder / "questions"
        self._here = folder / "agent-is-here"

    def is_an_agent_here(self) -> bool:
        """Whether one looked for questions lately. Without one nobody should wait for an answer."""
        try:
            return time.time() - self._here.stat().st_mtime < _HERE_SECONDS
        except FileNotFoundError:
            return False

    async def ask(
        self, role: str, instructions: str, question: str, schema: dict[str, Any], pictures: list[bytes], seconds: float
    ) -> str:
        """The answer, once somebody gave it. Raises TimeoutError when nobody did."""
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        name = uuid4().hex[:12]
        shown = [self._folder / f"{name}-{number}.jpg" for number in range(1, len(pictures) + 1)]
        asked, answer = self._folder / f"{name}.json", self._folder / f"{name}.answer"
        told = {
            "id": name, "role": role, "until": time.time() + seconds, "instructions": instructions,
            "question": question, "answer_shape": schema, "pictures": [str(path) for path in shown],
        }  # fmt: skip
        try:
            for path, picture in zip(shown, pictures, strict=True):
                path.write_bytes(picture)
            _whole(asked, json.dumps(told, ensure_ascii=False))
            async with asyncio.timeout(seconds):
                while not answer.is_file():
                    await asyncio.sleep(_LOOK_SECONDS)
            return answer.read_text(encoding="utf-8")
        finally:
            for path in (asked, answer, *shown):
                path.unlink(missing_ok=True)

    def waiting(self) -> list[dict[str, Any]]:
        """What nobody has answered yet, the oldest first, with the seconds that are left. Whoever looks is there."""
        self._here.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._here.touch()
        found = []
        for path in self._folder.glob("*.json"):
            try:
                told = json.loads(path.read_bytes())
            except (OSError, ValueError):
                continue
            left = told.pop("until", 0) - time.time()
            if left > 0 and not path.with_suffix(".answer").exists():
                found.append(told | {"seconds_left": round(left)})
        return sorted(found, key=lambda one: one["seconds_left"])

    def answer(self, name: str, answer: str) -> None:
        """Raises NotAnAnswer when nobody waits for it, or it has not the shape that was asked for."""
        asked = self._folder / f"{name}.json"
        if not re.fullmatch(r"[0-9a-f]{12}", name) or not asked.is_file():
            raise NotAnAnswer(f"No question {name[:40]} is waiting for an answer.")
        shape = json.loads(asked.read_bytes())["answer_shape"]
        try:
            given = json.loads(answer)
        except ValueError:
            raise NotAnAnswer("The answer is not JSON.") from None
        wrong = next(iter(Draft202012Validator(shape).iter_errors(given)), None)
        if wrong is not None:
            raise NotAnAnswer(f"The answer has not the shape that was asked for: {wrong.json_path}: {wrong.message}")
        _whole(asked.with_suffix(".answer"), json.dumps(given, ensure_ascii=False))


def _whole(path: Path, text: str) -> None:
    half = path.with_suffix(f".{os.getpid()}.half")
    half.write_text(text, encoding="utf-8")
    os.replace(half, path)
