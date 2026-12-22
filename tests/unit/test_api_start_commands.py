"""The API keeps no log of visitors: its access log would hold their addresses and those of pages meant for few."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_api_in_containers_is_started_without_an_access_log() -> None:
    commands = re.findall(r"^ *command: (\[.*uvicorn.*\])$", (ROOT / "compose.yaml").read_text(), re.MULTILINE)
    assert commands and all('"--no-access-log"' in command for command in commands)


def test_the_local_api_is_started_without_an_access_log() -> None:
    script = (ROOT / "scripts" / "dev-local-stack.sh").read_text().replace("\\\n", " ")
    commands = [line for line in script.splitlines() if "-m uvicorn salience.api" in line]
    assert commands and all("--no-access-log" in command for command in commands)
