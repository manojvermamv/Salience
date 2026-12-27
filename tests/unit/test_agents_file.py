"""AGENTS.md is read by every coding agent first, so what it names has to be there."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
# A path of this repository, in backticks or in plain words. One with <a part to fill in> is checked up to that part.
PATH = re.compile(r"(?<![\w./-])((?:docs|scripts|tests|src|tools|migrations|examples)/[\w./<>-]*[\w>])")


def test_every_path_it_names_is_there() -> None:
    named = {found.split("<")[0].rstrip("/") for found in PATH.findall(TEXT)}
    assert named, "AGENTS.md names no paths any more, so this test checks nothing"
    missing = sorted(
        path for path in named if not ((ROOT / path).exists() or list((ROOT / path).parent.glob(f"{Path(path).name}*")))
    )
    assert not missing, f"AGENTS.md names what is not there: {', '.join(missing)}. Correct the file or the path."


def test_every_command_it_names_is_installed_by_the_project() -> None:
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    commands = set(re.findall(r"\.venv/bin/([a-z][\w-]*)", TEXT)) - {"python"}
    assert commands <= set(scripts), f"AGENTS.md names commands that pyproject.toml does not install: {commands - set(scripts)}"


def test_it_stays_short_enough_to_be_read_whole() -> None:
    assert len(TEXT.splitlines()) <= 120, "AGENTS.md has grown. Move details into docs/dev and link them."
