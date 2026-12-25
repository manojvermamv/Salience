"""The Chrome that is installed on this computer, without a window and with a profile of its own, for tests of the page."""

from __future__ import annotations

import asyncio
import base64
import fcntl
import itertools
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

import pytest

CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
_KEYS = {"Tab": 9, "Enter": 13, "Escape": 27}

_ONE_AT_A_TIME = Path(tempfile.gettempdir()) / "salience-one-browser.lock"
# A program of its own that has the browser in its process group and ends all of it as soon as its stdin closes. That
# happens however the test ends, also when it is killed. Whatever left the group is found by its profile, at last.
_KEEPER = """
profile=$1; shift
"$@" &
read -r _
pkill -KILL -g $$ "Google Chrome"
pkill -KILL -f -- "user-data-dir=$profile"
"""


def still_running(profile: Path) -> bool:
    return subprocess.run(["pgrep", "-f", "--", f"user-data-dir={profile}"], stdout=subprocess.DEVNULL).returncode == 0


needs_chrome = pytest.mark.skipif(not CHROME.exists(), reason="Google Chrome is not installed here")


class Chrome:
    """`async with Chrome(folder) as page`. It speaks to the browser over its debugging socket. Only one runs at a time
    on this computer, whoever starts it."""

    def __init__(self, folder: Path) -> None:
        self._profile = folder / "chrome"
        self._ids, self._waiting = itertools.count(1), dict[int, asyncio.Future[Any]]()
        self._run: subprocess.Popen[str] | None = None
        self._reading: asyncio.Task[None] | None = None
        self.errors: list[str] = []

    async def __aenter__(self) -> Chrome:
        self._lock = os.open(_ONE_AT_A_TIME, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            async with asyncio.timeout(120):
                while not self._is_mine():
                    await asyncio.sleep(0.2)
            await self._start()
        except BaseException:
            self._end()
            raise
        return self

    def _is_mine(self) -> bool:
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    async def _start(self) -> None:
        from websockets.asyncio.client import connect

        self._run = subprocess.Popen(
            ["/bin/sh", "-c", _KEEPER, "keeper", str(self._profile), str(CHROME), "--headless=new",
             "--remote-debugging-port=0", f"--user-data-dir={self._profile}", "--no-first-run", "--disable-gpu",
             "--disable-extensions", "--disable-sync", "--disable-background-networking", "--disable-breakpad",
             "about:blank"],
            stdin=subprocess.PIPE, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, start_new_session=True,
        )
        assert self._run.stderr is not None
        port = next(found[1] for line in self._run.stderr if (found := re.search(r"127\.0\.0\.1:(\d+)/", line)))
        page = None
        while page is None:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json") as answer:
                page = next((one for one in json.load(answer) if one["type"] == "page"), None)
            await asyncio.sleep(0.05)
        self._socket = await connect(page["webSocketDebuggerUrl"], max_size=None)
        self._reading = asyncio.create_task(self._read())
        await self.do("Page.enable")
        await self.do("Runtime.enable")

    async def __aexit__(self, *_: object) -> None:
        self._end()

    def _end(self) -> None:
        """End the browser with all its processes. It waits for nothing that the test could cut off."""
        if self._reading is not None:
            self._reading.cancel()
        if self._run is not None:
            assert self._run.stdin is not None and self._run.stderr is not None
            self._run.stdin.close()
            self._run.stderr.close()
            self._run.wait(10)
        os.close(self._lock)
        shutil.rmtree(self._profile, ignore_errors=True)
        assert not still_running(self._profile)

    async def _read(self) -> None:
        async for raw in self._socket:
            message = json.loads(raw)
            if "id" in message:
                self._waiting.pop(message["id"]).set_result(message)
            elif message["method"] == "Runtime.exceptionThrown":
                self.errors.append(json.dumps(message["params"])[:500])

    async def do(self, method: str, **parameters: Any) -> Any:
        number = next(self._ids)
        self._waiting[number] = answer = asyncio.get_running_loop().create_future()
        await self._socket.send(json.dumps({"id": number, "method": method, "params": parameters}))
        async with asyncio.timeout(30):
            message = await answer
        assert "error" not in message, message
        return message["result"]

    async def js(self, code: str) -> Any:
        """What an expression of the page's JavaScript gives."""
        done = await self.do(
            "Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True, userGesture=True
        )
        assert "exceptionDetails" not in done, done
        return done["result"].get("value")

    async def until(self, code: str, seconds: float = 12) -> Any:
        """Wait until an expression is true, and give it."""
        try:
            async with asyncio.timeout(seconds):
                while not (found := await self.js(code)):
                    await asyncio.sleep(0.05)
        except TimeoutError:
            seen = await self.js("document.body.innerText")
            raise AssertionError(f"never came true: {code}\n{self.errors}\n{seen}") from None
        return found

    async def go(self, address: str) -> None:
        await self.do("Page.navigate", url=address)

    async def press(self, key: str) -> None:
        for kind in ("rawKeyDown", "char", "keyUp"):
            text = {"text": "\r"} if key == "Enter" and kind == "char" else {}
            if kind != "char" or text:
                await self.do(
                    "Input.dispatchKeyEvent", type=kind, key=key, code=key, windowsVirtualKeyCode=_KEYS[key], **text
                )

    async def type(self, text: str) -> None:
        await self.do("Input.insertText", text=text)

    async def click(self, text: str, within: str = "main") -> None:
        """A button, a link or a summary, by its words, once it is there. It gets the focus, as with a mouse."""
        await self.until(
            f"""(() => {{
              const one = [...document.querySelectorAll("{within} button, {within} a, {within} summary")]
                .find((each) => each.textContent.trim() === {json.dumps(text)} && each.checkVisibility() && !each.disabled);
              if (!one) return false;
              one.focus(); one.click();
              return true;
            }})()"""
        )

    async def picture(self, to: Path, *, whole: bool = True) -> None:
        shot = await self.do("Page.captureScreenshot", format="png", captureBeyondViewport=whole)
        to.write_bytes(base64.b64decode(shot["data"]))
