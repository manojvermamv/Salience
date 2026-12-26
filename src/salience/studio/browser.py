"""The Chrome of this computer, without a window, to draw pictures with. It is given a script and reaches nothing else.

It has a profile of its own that is thrown away, and speaks only over two pipes, so no port is opened that somebody
else on this computer could use. It ends when its work ends, when its time is up, and when this program is gone.
"""

from __future__ import annotations

import asyncio
import fcntl
import itertools
import json
import logging
import os
import shutil
import signal
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager, suppress
from math import ceil
from pathlib import Path
from typing import Any

_USUAL = (
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
)
_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")  # on PATH, as on Linux
_PASSED_ENVIRONMENT = ("PATH", "TMPDIR", "LANG")
_LONGEST_ANSWER = 64_000_000
_PREFIX, _LOCK, _YOUNG_SECONDS = "salience-browser-", "in-use.lock", 900.0
_START_SECONDS, _END_SECONDS, _ALARM_ROOM_SECONDS = 30.0, 5.0, 10
# Chrome reads its orders from 3 and answers on 4, and ends when 3 is closed, so also when this program was killed. The
# alarm stays set when Chrome takes the place of these lines, and ends one that hangs.
_LAUNCH = """
import fcntl, os, signal, sys
signal.alarm(int(sys.argv[1]))
ends = [fcntl.fcntl(int(one), fcntl.F_DUPFD, 10) for one in sys.argv[2:4]]
for to, end in zip((3, 4), ends):
    os.dup2(end, to)
os.closerange(5, 64)
os.execv(sys.argv[4], sys.argv[4:])
"""
_SAME_EVERYWHERE = (
    "--headless=new --remote-debugging-pipe --no-first-run --no-default-browser-check --use-mock-keychain "
    "--password-store=basic --force-color-profile=srgb --hide-scrollbars --mute-audio "
    "--disable-extensions --disable-sync --disable-background-networking --disable-component-update --disable-breakpad "
    "--disable-crash-reporter --disable-domain-reliability --disable-client-side-phishing-detection "
    "--disable-default-apps --metrics-recording-only --no-pings "
    # Whatever it still asks for goes to a place where nobody answers, addresses of this computer included.
    "--proxy-server=127.0.0.1:1 --proxy-bypass-list=<-loopback> --dns-prefetch-disable"
).split()


def flags_for(system: str) -> list[str]:
    """A Mac draws with its graphics card. A Linux server mostly has none, so there the processor draws; the shared
    memory of a container is often too small for a picture."""
    if system == "darwin":
        return [*_SAME_EVERYWHERE, "--use-angle=metal"]
    return [*_SAME_EVERYWHERE, "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-dev-shm-usage"]


_FLAGS = flags_for(sys.platform)

logger = logging.getLogger(__name__)


class BrowserMissing(RuntimeError):
    """There is none here. `str()` is a sentence for a person."""


class BrowserFailed(RuntimeError):
    """It did not do its work. `str()` is a sentence for a person."""


def find_browser(environment: Mapping[str, str]) -> Path:
    """The one that STUDIO_BROWSER names, or the one in its usual place."""
    chosen = environment.get("STUDIO_BROWSER", "").strip()
    if chosen:
        if Path(chosen).is_absolute() and os.access(chosen, os.X_OK) and Path(chosen).is_file():
            return Path(chosen)
        raise BrowserMissing("STUDIO_BROWSER does not name a program that can be run.")
    for one in _USUAL:
        if one.is_file():
            return one
    for name in _NAMES:
        if found := shutil.which(name, path=environment.get("PATH")):
            return Path(found)
    raise BrowserMissing("Google Chrome was not found. Install it, or set STUDIO_BROWSER to where it is.")


class Page:
    """One empty page."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.WriteTransport) -> None:
        self._reader, self._writer = reader, writer
        self._session: str | None = None
        self._ids = itertools.count(1)
        self._waiting: dict[int, asyncio.Future[Any]] = {}
        self._listening = asyncio.create_task(self._listen())

    async def open(self) -> None:
        target = await self._do("Target.createTarget", url="about:blank")
        attached = await self._do("Target.attachToTarget", targetId=target["targetId"], flatten=True)
        self._session = attached["sessionId"]
        # A second lock beside the dead proxy.
        await self._do("Network.enable")
        await self._do(
            "Network.emulateNetworkConditions", offline=True, latency=0, downloadThroughput=0, uploadThroughput=0
        )

    async def js(self, code: str) -> Any:
        """What an expression gives, once it is there. Several can be asked for at the same time."""
        done = await self._do("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in done:
            # The script's own words are for the operator's log only.
            logger.warning("the page's script stopped: %.600s", json.dumps(done["exceptionDetails"]))
            raise BrowserFailed("The browser could not draw this.")
        return done["result"].get("value")

    async def _do(self, method: str, **parameters: Any) -> Any:
        number = next(self._ids)
        answer: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._waiting[number] = answer
        order: dict[str, Any] = {"id": number, "method": method, "params": parameters}
        if self._session is not None:
            order["sessionId"] = self._session
        if self._listening.done():
            raise BrowserFailed("The browser ended before its work was done.")
        self._writer.write(json.dumps(order).encode() + b"\0")
        message = await answer
        if "error" in message:
            logger.warning("the browser refused %s: %.300s", method, json.dumps(message["error"]))
            raise BrowserFailed("The browser could not draw this.")
        return message["result"]

    async def _listen(self) -> None:
        try:
            while True:
                message = json.loads((await self._reader.readuntil(b"\0"))[:-1])
                waits = self._waiting.pop(message.get("id", 0), None)
                if waits is not None and not waits.done():
                    waits.set_result(message)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError, ValueError):
            pass
        finally:
            for waits in self._waiting.values():
                if not waits.done():
                    waits.set_exception(BrowserFailed("The browser ended before its work was done."))
            self._waiting.clear()

    def close(self) -> None:
        self._listening.cancel()
        if not self._writer.is_closing():  # as it is when the browser ended first
            self._writer.abort()


@asynccontextmanager
async def open_page(browser: Path, *, seconds: float) -> AsyncIterator[Page]:
    """An empty page of a browser of its own, for at most so long. Then BrowserFailed is raised."""
    await asyncio.to_thread(remove_what_was_left)
    # Not in the job's own folder: a profile is hundreds of files, and none of them is a result.
    with tempfile.TemporaryDirectory(prefix=_PREFIX, ignore_cleanup_errors=True) as folder, _held(Path(folder)):
        process, reader, writer = await _start(browser, Path(folder), seconds)
        page = Page(reader, writer)
        try:
            async with asyncio.timeout(seconds) as limit:
                async with asyncio.timeout(min(_START_SECONDS, seconds)):
                    try:
                        await page.open()
                    except BrowserFailed:
                        raise _why_it_ended(Path(folder)) from None
                yield page
        except TimeoutError:
            says = f"The browser took longer than the {seconds:g} seconds it was given."
            raise BrowserFailed(says if limit.expired() else "The browser did not start.") from None
        finally:
            page.close()
            await _end(process)


_ERRORS = "errors"
_NO_SANDBOX = (
    "This Linux keeps this copy of Chrome from using its sandbox. Install Google Chrome from its own package, which "
    "may use it. Or set STUDIO_BROWSER_SANDBOX=off: the pages that are drawn are made here and reach nobody."
)


def _why_it_ended(folder: Path) -> BrowserFailed:
    """What the browser wrote as it ended, where that says something a person can act on."""
    try:
        wrote = (folder / _ERRORS).read_text(errors="replace")[-4000:]
    except OSError:
        wrote = ""
    return BrowserFailed(_NO_SANDBOX if "No usable sandbox" in wrote else "The browser ended before its work was done.")


def _sandbox_flags() -> list[str]:
    """Only the owner leaves the sandbox out, by a setting."""
    return ["--no-sandbox"] if os.environ.get("STUDIO_BROWSER_SANDBOX", "").strip().casefold() == "off" else []


@contextmanager
def _held(folder: Path) -> Iterator[None]:
    """Shows that somebody works in it. The end of this program lets go of it too."""
    with (folder / _LOCK).open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def remove_what_was_left() -> None:
    """The profiles of programs that were killed. One that somebody holds stays, and so does a young one without a lock,
    which may be just being made."""
    for folder in Path(tempfile.gettempdir()).glob(f"{_PREFIX}*"):
        with suppress(OSError):
            if folder.is_symlink() or folder.stat().st_uid != os.getuid():
                continue
            if not (folder / _LOCK).is_file() and time.time() - folder.stat().st_mtime < _YOUNG_SECONDS:
                continue
            with (folder / _LOCK).open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises when it is held
                shutil.rmtree(folder, ignore_errors=True)


async def _start(
    browser: Path, folder: Path, seconds: float
) -> tuple[asyncio.subprocess.Process, asyncio.StreamReader, asyncio.WriteTransport]:
    loop = asyncio.get_running_loop()
    orders_end, orders = os.pipe()
    answers, answers_end = os.pipe()
    reader = asyncio.StreamReader(limit=_LONGEST_ANSWER)
    reading, _ = await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(answers, "rb", 0)
    )
    writing, _ = await loop.connect_write_pipe(asyncio.BaseProtocol, os.fdopen(orders, "wb", 0))
    passed = {name: os.environ[name] for name in _PASSED_ENVIRONMENT if name in os.environ}
    errors = (folder / _ERRORS).open("wb")
    try:
        process = await asyncio.create_subprocess_exec(
            *(sys.executable, "-IS", "-c", _LAUNCH, str(ceil(seconds + _ALARM_ROOM_SECONDS))),
            *(str(orders_end), str(answers_end), str(browser), *_FLAGS, *_sandbox_flags(), f"--user-data-dir={folder / 'profile'}"),
            "about:blank",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=errors,  # read when it ends at once, so that a person is told why
            # Nothing of the person's own Chrome is near it.
            env=passed | {"HOME": str(folder)},
            pass_fds=(orders_end, answers_end),
            start_new_session=True,
        )
    except BaseException as error:
        reading.close()
        writing.abort()
        if isinstance(error, OSError):
            raise BrowserFailed("The browser could not be started.") from None
        raise
    finally:
        errors.close()
        os.close(orders_end)
        os.close(answers_end)
    return process, reader, writing


async def _end(process: asyncio.subprocess.Process) -> None:
    """End it with all that it started."""
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    with suppress(TimeoutError):
        async with asyncio.timeout(_END_SECONDS):
            await process.wait()
