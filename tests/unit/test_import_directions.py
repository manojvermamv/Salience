"""Which package may use which. A package uses only those before it, so each can be read, tested and moved without the
ones that stand on it."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "src/salience"
# From the ground up. The modules beside `shared` hold no package, and count as part of it.
ORDER = ("shared", "governance", "research", "minds", "intelligence", "agents", "studio", "posting", "base")
GROUND = ("shared", "told", "programs", "config")
# What still goes another way, each with what it uses there.
EXCEPTIONS = {
    ("posting/ledger.py", "base"),  # a post may only go out while its cycle and the yes for it stand
    ("posting/postgres.py", "base"),  # the same, asked in the very step that begins a send
    ("posting/records.py", "base"),  # the twin in memory reads the goals and cycles of the base's own twin
    ("intelligence/repository.py", "agents"),  # it keeps the record of each agent's run, in the agents' own shapes
}


def imported(file: Path) -> Iterator[str]:
    """The packages, or modules beside them, that a file imports, also inside its functions."""
    for node in ast.walk(ast.parse(file.read_text())):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{file} imports by a relative path"
            names = [f"salience.{one.name}" for one in node.names] if node.module == "salience" else [node.module or ""]
        elif isinstance(node, ast.Import):
            names = [one.name for one in node.names]
        else:
            continue
        yield from (name.split(".")[1] for name in names if name.startswith("salience."))


def test_a_package_uses_only_those_before_it() -> None:
    files = [(package, file) for package in ORDER for file in (SOURCE / package).rglob("*.py")]
    files += [("shared", SOURCE / f"{name}.py") for name in GROUND if name != "shared"]
    against = {
        (str(file.relative_to(SOURCE)), used)
        for package, file in files
        for used in imported(file)
        if used not in (*GROUND, *ORDER[: ORDER.index(package) + 1])
    }
    new, gone = sorted(against - EXCEPTIONS), sorted(EXCEPTIONS - against)
    assert not new, (
        f"These files use a package that stands on their own: {new}. Move the code into the lower package, or let the "
        "upper one hand in what is needed. Do not add an exception."
    )
    assert not gone, f"These exceptions are not needed any more. Remove them from EXCEPTIONS: {gone}"


# The ways in stand on everything above. Among themselves: what serves (api, workflows) and what asks it (sdk, mcp, the
# command lines) do not use each other, so that a client never starts a server's code.
WAYS_IN = {
    "workflows": (),
    "sdk": (),
    "api": ("workflows",),
    "mcp": ("sdk",),
    "base_cli_commands": (),
    "base_cli": ("base_cli_commands", "mcp", "sdk"),
    "cli": ("base_cli",),
}


def test_a_way_in_uses_only_the_ways_in_that_it_may() -> None:
    against = set()
    for way, may in WAYS_IN.items():
        folder = SOURCE / way
        for file in folder.rglob("*.py") if folder.is_dir() else [SOURCE / f"{way}.py"]:
            against |= {(str(file.relative_to(SOURCE)), used) for used in imported(file) if used in WAYS_IN and used not in (way, *may)}
    assert not against, (
        f"These ways in use another way in that they may not: {sorted(against)}. Put what both need into a package "
        "below them, such as `base` or `shared`."
    )


def test_every_package_has_its_place_in_the_order() -> None:
    there = {path.name for path in SOURCE.iterdir() if path.is_dir() and path.name != "__pycache__"}
    there |= {path.stem for path in SOURCE.glob("*.py") if path.stem != "__init__"}
    unknown = sorted(there - {*ORDER, *GROUND, *WAYS_IN})
    assert not unknown, f"{unknown} is in no list of this test. Add it to ORDER, GROUND or WAYS_IN, where it belongs."
