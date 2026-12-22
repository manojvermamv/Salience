"""Stand-in tools for the studio: programs written on the spot, one free tool, one paid one, and the bad ones."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path


def write_program(folder: Path, body: str, name: str = "tool") -> Path:
    """An executable that runs `body` as Python. It starts quickly, since it loads no installed packages."""
    path = folder / name
    path.write_text(
        f"#!{sys.executable} -IS\nimport json, os, subprocess, sys, time\n" + textwrap.dedent(body), encoding="utf-8"
    )
    path.chmod(0o755)
    return path
