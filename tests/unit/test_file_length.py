"""A file has one job, and a long file is mostly one that took on a second. So no new file grows long, and the long
ones that are here may only shrink."""

from __future__ import annotations

from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "src/salience"
MOST_LINES = 800
# The files that were longer when this test was written, each with its lines then. Split one along the jobs it holds
# and lower or remove its number. Never raise a number and never add a file.
LONG_ALREADY = {
    "studio/tools/pictures.py": 808,
    "base/store.py": 843,
    "mcp/base_server.py": 851,
    "studio/postgres.py": 926,
    "workflows/persistence.py": 939,
    "base/posting.py": 944,
    "posting/places/youtube.py": 950,
    "posting/places/bluesky.py": 995,
    "intelligence/repository.py": 1006,
    "posting/places/mastodon.py": 1021,
    "base_cli.py": 1031,
    "base/postgres.py": 1053,
    "sdk/base.py": 1109,
    "workflows/intelligence.py": 1355,
    "studio/production.py": 1442,
}


def lines_of(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def test_no_file_grows_long() -> None:
    lengths = {str(path.relative_to(SOURCE)): lines_of(path) for path in SOURCE.rglob("*.py")}
    too_long = {name: lines for name, lines in lengths.items() if lines > LONG_ALREADY.get(name, MOST_LINES)}
    assert not too_long, (
        f"These files are longer than they may be: {too_long}. A file has one job: move the second job into a file "
        "of its own, beside this one. Do not raise a number in LONG_ALREADY."
    )


def test_the_list_of_long_files_stays_true() -> None:
    lengths = {str(path.relative_to(SOURCE)): lines_of(path) for path in SOURCE.rglob("*.py")}
    gone = sorted(name for name in LONG_ALREADY if lengths.get(name, 0) <= MOST_LINES)
    assert not gone, f"These files are short enough now, or gone. Remove them from LONG_ALREADY: {gone}"
