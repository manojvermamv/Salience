"""The studio's own folder of made files, each named by the hash of its content.

A maker's service forgets its files, and does not make the same thing twice. So a file that was made or paid for is
copied here before anything is said about it, and what is here is the only truth about what a take looks like.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import os
import re
import shutil
import stat
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

HALF_WRITTEN = ".new-"  # how the name of a file starts until it is whole
_LEFT_OVER_SECONDS = 86_400
_FREE_BYTES = 500_000_000  # never fill the disk further than this
_CHUNK_BYTES = 1 << 20
_SHA256 = re.compile(r"[0-9a-f]{64}")

# Changes whenever a file is written to or replaced. The last of them cannot be set back by a program.
_Mark = tuple[int, int, int, int]


class FileTrouble(RuntimeError):
    """A file could not be kept or given out. `str()` is a sentence for a person."""


class NoRoom(FileTrouble):
    """The disk is full or nearly full. The same file can be kept once there is room."""


class FileLost(FileTrouble):
    """What was kept is gone or damaged, so whatever used it has to be made again."""


class StudioFiles:
    """Keeps files under `root`, which only this user can open. The same content is kept once."""

    def __init__(self, root: Path, *, disk_usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage) -> None:
        if not root.is_absolute():
            raise ValueError("the studio's folder is named by its full path")
        self.root = root
        self._disk_usage = disk_usage
        self._checked: dict[str, _Mark] = {}

    async def keep(self, path: Path) -> str:
        """Copy a file in and return the hash that names it. Safe to repeat.

        It is there whole or not at all, also after a crash. The file at `path` is left alone.
        """
        return await asyncio.to_thread(self._keep, path)

    def path(self, sha256: str) -> Path:
        """Where a kept file is. Raises FileLost when it is missing, or when its content is not what its name says.

        The first call for a file reads all of it. Later calls only look whether it was touched since.
        """
        if _SHA256.fullmatch(sha256) is None:
            raise FileLost("That is not the name of a kept file.")
        path = self._place(sha256)
        mark = _mark(path)
        if mark is None:
            raise FileLost("A file of this video is missing from the studio's folder.")
        if self._checked.get(sha256) != mark:
            if _hash_of(path) != sha256:
                raise FileLost("A file of this video is no longer what was kept, so it cannot be used.")
            self._checked[sha256] = mark
        return path

    def _place(self, sha256: str) -> Path:
        return self.root / sha256[:2] / sha256

    def _keep(self, path: Path) -> str:
        try:
            if path.is_file() and path.stat().st_size > 0:
                return self._keep_found(path)
        except FileNotFoundError:
            if path.exists():
                raise
            # Another worker ended the same take meanwhile, and removed what the tool had left.
        raise FileTrouble("A tool said that it made a file, but there is nothing in it.")

    def _keep_found(self, path: Path) -> str:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root.chmod(0o700)
        self._clear_left_overs()
        try:
            self._require_room(path.stat().st_size)
        except NoRoom:
            # Nothing new is needed for a file that is here already.
            sha256 = _hash_of(path)
            with suppress(FileLost):
                self.path(sha256)
                return sha256
            raise
        half = self.root / f"{HALF_WRITTEN}{uuid4().hex}"
        try:
            sha256 = _copy(path, half)
            self._settle_in(half, sha256)
        except OSError as error:
            if error.errno in (errno.ENOSPC, errno.EDQUOT):
                raise NoRoom("The disk became full while a file was being kept.") from None
            raise
        finally:
            half.unlink(missing_ok=True)
        return sha256

    def _settle_in(self, half: Path, sha256: str) -> None:
        try:
            self.path(sha256)
        except FileLost:
            place = self._place(sha256)
            place.parent.mkdir(mode=0o700, exist_ok=True)
            os.replace(half, place)
            # Without this a power cut could forget the new name, though the content is on the disk.
            for folder in (place.parent, self.root):
                _sync_folder(folder)

    def _require_room(self, needed_bytes: int) -> None:
        free, needed = self._disk_usage(self.root)[2], needed_bytes + _FREE_BYTES
        if free < needed:
            raise NoRoom(f"The disk is nearly full: {free / 1e9:.1f} GB is free and {needed / 1e9:.1f} GB is needed.")

    def _clear_left_overs(self) -> None:
        """Remove what a killed worker left half written. A day is longer than any copy takes."""
        for half in self.root.glob(f"{HALF_WRITTEN}*"):
            try:
                if time.time() - half.stat().st_mtime > _LEFT_OVER_SECONDS:
                    half.unlink()
            except FileNotFoundError:
                continue


def _copy(path: Path, to: Path) -> str:
    """Copy a file and return the hash of exactly what was written."""
    digest = hashlib.sha256()
    descriptor = os.open(to, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with path.open("rb") as source, os.fdopen(descriptor, "wb") as target:
        while chunk := source.read(_CHUNK_BYTES):
            digest.update(chunk)
            target.write(chunk)
        target.flush()
        os.fsync(target.fileno())
    return digest.hexdigest()


def _hash_of(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _mark(path: Path) -> _Mark | None:
    """What changes when a file does, or None when there is no plain file. A link is not one."""
    try:
        found = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(found.st_mode):
        return None
    return found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns


def _sync_folder(folder: Path) -> None:
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
