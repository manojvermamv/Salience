"""Saving files on a person's disk: whole or not at all, and never over or instead of something of theirs."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from uuid import uuid4


class Saving:
    """Files that belong together. Each is written under a fresh name, and all get their own names at the end.

    When one of the names is taken by then, those given before it are taken back. What this block did not make itself
    is never written to, replaced or removed.
    """

    def __init__(self) -> None:
        self._files: dict[Path, Path] = {}  # by the final name, what it is written as

    def __enter__(self) -> Saving:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        for half in self._files.values():
            half.unlink(missing_ok=True)

    def new(self, to: Path) -> Path:
        """A new empty file beside `to`, to write its content in."""
        half = to.parent / f".saving-{uuid4().hex}"
        os.close(os.open(half, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
        self._files[to] = half
        return half

    def give_names(self) -> None:
        """Raises FileExistsError when a name is taken. Then none of the files is there."""
        given: dict[Path, tuple[int, int]] = {}
        try:
            for to, half in self._files.items():
                given[to] = _name_it(half, to)
        except BaseException:
            _take_back(given)
            raise


def _take_back(given: Mapping[Path, tuple[int, int]]) -> None:
    for to, made in given.items():
        try:
            if _which(to) == made:
                to.unlink()
        except FileNotFoundError:
            continue


def _which(path: Path) -> tuple[int, int]:
    found = path.lstat()
    return found.st_dev, found.st_ino


def _name_it(half: Path, to: Path) -> tuple[int, int]:
    """Give a whole file its name, unless that is taken. Tells which file has it now."""
    made = _which(half)
    try:
        to.hardlink_to(half)
    except FileExistsError:
        raise
    except OSError:
        # Some disks have no links. An empty file of our own holds the name until the whole one takes its place.
        os.close(os.open(to, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
        os.replace(half, to)
    return made
