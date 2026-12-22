"""Stand-in tools for the studio: programs written on the spot, one free tool, one paid one, and the bad ones."""

from __future__ import annotations

import asyncio
import sys
import textwrap
from datetime import date
from pathlib import Path

from salience.studio.contracts import (
    Ability,
    Cancelled,
    Charge,
    Job,
    Option,
    Order,
    Plan,
    ToolBroken,
    ToolCard,
)

FREE = Charge(kind="free")
PAID = Charge(
    kind="per_second", micros=50_000, source_url="https://maker.example/prices", checked_on=date(2026, 12, 23)
)


def write_program(folder: Path, body: str, name: str = "tool") -> Path:
    """An executable that runs `body` as Python. It starts quickly, since it loads no installed packages."""
    path = folder / name
    path.write_text(
        f"#!{sys.executable} -IS\nimport json, os, subprocess, sys, time\n" + textwrap.dedent(body), encoding="utf-8"
    )
    path.chmod(0o755)
    return path


class ScriptedTool:
    """Answers `check` and `plan` as a test scripts them, and records every call. An exception is raised; a number is
    how many seconds it takes before it says that all is well."""

    def __init__(
        self,
        tool_id: str,
        *,
        ability: Ability = "shot",
        charge: Charge = FREE,
        check: str | Exception | float | None = None,
        plan: Plan | Exception | float | None = None,
    ) -> None:
        self.card = ToolCard(
            tool_id=tool_id,
            version="1",
            name=tool_id.replace("-", " ").capitalize(),
            ability=ability,
            origin="recorded" if ability in ("shot", "music") else None,
            charge=charge,
            cancel="never",
            same_key_same_job=True,
        )
        self._check = check
        self._plan = plan
        self.calls: list[str] = []
        self.closed = False

    async def check(self) -> str | None:
        self.calls.append("check")
        if isinstance(self._check, Exception):
            raise self._check
        if isinstance(self._check, float):
            await asyncio.sleep(self._check)
            return None
        return self._check

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        self.calls.append("plan")
        if isinstance(self._plan, Exception):
            raise self._plan
        if isinstance(self._plan, float):
            await asyncio.sleep(self._plan)
        if isinstance(self._plan, Plan):
            return self._plan
        return Plan(options=(Option(settings={}, price_micros=0),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        self.calls.append("start")
        raise ToolBroken("It is only for planning.")

    async def look(self, job_id: str, out_dir: Path) -> Job:
        self.calls.append("look")
        raise ToolBroken("It is only for planning.")

    async def cancel(self, job_id: str) -> Cancelled:
        self.calls.append("cancel")
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        self.closed = True
