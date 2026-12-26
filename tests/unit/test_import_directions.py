"""Which package may use which. A package uses only those before it, so each can be read, tested and moved without the
ones that stand on it."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "src/salience"
# From the ground up. The modules beside `shared` hold no package, and count as part of it.
ORDER = ("shared", "research", "minds", "intelligence", "studio", "posting", "base")
GROUND = ("shared", "told", "programs", "config")
# What still goes another way, each with what it uses there. The V4 packages stand beside this order.
EXCEPTIONS = {
    ("posting/ledger.py", "base"),  # a post may only go out while its cycle and the yes for it stand
    ("posting/postgres.py", "base"),  # the same, asked in the very step that begins a send
    ("posting/records.py", "base"),  # the twin in memory reads the goals and cycles of the base's own twin
    ("intelligence/repository.py", "agents"),
    ("studio/accepting.py", "creative"),
    ("studio/postgres.py", "governance"),
    ("base/postgres_budgets.py", "governance"),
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
    assert against == EXCEPTIONS
