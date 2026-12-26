"""A folder that only the owner can read, with what was chosen, the keys, and what was spent.

It is read anew each time, so a change counts without a restart. A file is there whole or not at all. Nothing here
prints a key.
"""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Self

SETTING = "MODEL_CONNECTIONS_DIR"


class NotConnected(RuntimeError):
    """`str()` is a sentence for a person."""


class OwnersFolder:
    def __init__(self, folder: Path, environment: Mapping[str, str] = os.environ) -> None:
        self.folder = folder
        self._environment = environment

    @classmethod
    def usual(cls, environment: Mapping[str, str] = os.environ) -> Self:
        chosen = environment.get(SETTING, "").strip()
        return cls(Path(chosen) if chosen else Path.home() / ".local/share/salience/connections", environment)

    def keep_key(self, name: str, key: str | None) -> None:
        """Keep it, or with None forget it."""
        with self._locked():
            keys = {other: one for other, one in self._keys().items() if other != name}
            self._write("keys.json", json.dumps(keys | ({name: key} if key else {})))

    def _keys(self) -> dict[str, str]:
        try:
            keys = json.loads((self.folder / "keys.json").read_bytes())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise NotConnected("The file with the keys cannot be read, so nobody can be asked.") from None
        return keys if isinstance(keys, dict) else {}

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.folder / ".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def _write(self, name: str, text: str) -> None:
        half = self.folder / f".{name}.{os.getpid()}"
        descriptor = os.open(half, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(half, self.folder / name)
