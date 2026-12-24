"""Saving files on a person's disk: whole or not at all, and never over or instead of something of theirs."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import time
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from uuid import uuid4


_LEFT_OVER_SECONDS = 86_400
_NAME = re.compile(r"\.saving-([0-9a-f]{32})-([0-9a-f]{16})")


def _fresh_name() -> str:
    """A name that nobody else has, and that this module knows again as its own."""
    number = uuid4().hex
    return f".saving-{number}-{_sign(number)}"


def _sign(number: str) -> str:
    return hashlib.sha256(f"half a file that was being saved: {number}".encode()).hexdigest()[:16]


def _tidy_up(folder: Path) -> None:
    """Remove what a save that was killed left here: by its own names only, and after a day, when none still writes."""
    try:
        left = [path for path in folder.iterdir() if path.name.startswith(".saving-")]
    except OSError:
        return
    for path in left:
        named = _NAME.fullmatch(path.name)
        if named is None or named[2] != _sign(named[1]):
            continue
        try:
            found = path.lstat()
            is_old = time.time() - found.st_mtime > _LEFT_OVER_SECONDS
            if stat.S_ISREG(found.st_mode) and found.st_uid == os.getuid() and is_old:
                path.unlink()
        except OSError:
            continue  # it is no reason not to save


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
        if to.parent not in {path.parent for path in self._files}:
            _tidy_up(to.parent)
        half = to.parent / _fresh_name()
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
        held = {to: _which(to)}
        try:
            os.replace(half, to)
        except BaseException:
            _take_back(held)
            raise
    return made
