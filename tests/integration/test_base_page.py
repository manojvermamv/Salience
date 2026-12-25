"""The page itself, in a real browser on a real address: what a person sees and what their keys do."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from support.chrome import Chrome, needs_chrome, still_running
from support.places import TakesWords
from support.home_page import House

pytestmark = needs_chrome
VISIBLE_STOP = "document.getElementById('stop-all').checkVisibility()"
MAIN = "document.getElementById('main').innerText"


@pytest.fixture
def house(tmp_path: Path) -> Iterator[House]:
    house = House(tmp_path)
    server = uvicorn.Server(uvicorn.Config(house.app, host="127.0.0.1", port=0, log_level="error", lifespan="off", ws="none"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    house.address = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"  # type: ignore[attr-defined]
    yield house
    server.should_exit = True
    server.force_exit = True
    thread.join(5)


@asynccontextmanager
async def signed_in(house: House, tmp_path: Path, before: str = "") -> AsyncIterator[Chrome]:
    """`before` runs in each page before its own script does."""
    async with Chrome(tmp_path) as page:
        if before:
            await page.do("Page.addScriptToEvaluateOnNewDocument", source=before)
        code = await asyncio.to_thread(house.code)
        await page.go(f"{house.address}/#code={code}")  # type: ignore[attr-defined]
        await page.until("localStorage.length === 1")
        yield page
        assert page.errors == []


async def there(what: Callable[..., Any], *args: Any, **more: Any) -> Any:
    """Something that asks the API, beside the loop that drives the browser."""
    return await asyncio.to_thread(lambda: what(*args, **more))


def test_a_browser_ends_with_its_test_also_when_that_is_killed(tmp_path: Path) -> None:
    profile = tmp_path / "chrome"
    test = (
        "import asyncio, os, signal, sys\n"
        "from pathlib import Path\n"
        "from support.chrome import Chrome\n"
        "async def main():\n"
        "    async with Chrome(Path(sys.argv[1])):\n"
        "        print('open', flush=True)\n"
        "        os.kill(os.getpid(), signal.SIGKILL)\n"
        "asyncio.run(main())\n"
    )
    ended = subprocess.run(
        [sys.executable, "-c", test, str(tmp_path)], capture_output=True, text=True, timeout=60,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])},
    )
    assert (ended.returncode, ended.stdout) == (-signal.SIGKILL, "open\n"), ended.stderr
    until = time.monotonic() + 10
    while still_running(profile) and time.monotonic() < until:
        time.sleep(0.1)
    assert not still_running(profile)


@pytest.mark.asyncio
async def test_what_is_shown_while_signed_in_and_nothing_afterwards(house: House, tmp_path: Path) -> None:
    says = "Shot 2 has no footage that shows “The life cycle of a bee”."
    house.env.pipeline.answers = [{}, {"state": "denied", "denial_reason": says}, {}, {"state": "running"}]
    held = (await there(house.start))["cycle"]["cycle_id"]
    making = (await there(house.start, about="Wasps"))["cycle"]
    film = tmp_path / "preview.mp4"
    film.write_bytes(b"\0\0\0\x18ftypmp42" + b"p" * 100)

    async def keep() -> str:
        sha = await house.env.files.keep(film)
        video = await house.env.videos.get(making["outputs"]["production_id"])
        await house.env.videos.keep_preview(video.production_id, video.revision, sha)
        return sha

    sha = await there(lambda: asyncio.run(keep()))
    async with signed_in(house, tmp_path) as page:
        # Words are shown as they are, also "cycle" where somebody is quoted.
        await page.until(f"{MAIN}.includes({json.dumps(says)})")
        assert await page.js("location.href") == f"{house.address}/"  # type: ignore[attr-defined]
        assert await page.js("document.cookie") == ""
        await page.do("Page.reload")
        await page.click("Look at the preview")
        await page.until(f"{MAIN}.includes('Preview, not checked yet')")
        assert sha in await page.js("document.querySelector('[data-box=preview] video').src")
        assert "Ready" not in await page.js(MAIN)
        await page.js(f"location.hash = '#/video/{held}'")
        await page.until(f"{MAIN}.includes({json.dumps(says)})")
        await page.click("← All videos")
        await page.click("Sign out in this browser")
        await page.until("document.getElementById('gate').checkVisibility()")
        assert await page.js("localStorage.length") == 0 and not await page.js(VISIBLE_STOP)


@pytest.mark.asyncio
async def test_everything_can_be_stopped_while_nothing_else_answers(
    house: House, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await there(house.start, ask_first=True)

    async def hangs(*_: Any) -> Any:
        await asyncio.sleep(3600)

    monkeypatch.setattr(house.env.store, "see_cycles", hangs)
    # Thirty times as fast as a clock, and it is noted what was asked for.
    faster = (
        "window.limits = []; const real = AbortSignal.timeout.bind(AbortSignal);"
        "AbortSignal.timeout = (ms) => { window.limits.push(ms); return real(ms / 30); };"
    )
    async with signed_in(house, tmp_path, faster) as page:
        await page.until(VISIBLE_STOP)
        says = await page.until(
            "document.getElementById('away').checkVisibility() && document.getElementById('away').textContent"
        )
        assert says == (
            "Salience has not answered for 15 seconds. Look whether it still runs on this computer. This page asks again "
            "by itself."
        )
        assert 15_000 in await page.js("window.limits") and await page.js(VISIBLE_STOP)
        await page.click("Stop everything", "header")
        await page.click("Stop everything", "dialog")
        await page.until("document.getElementById('dialog-title').textContent === 'Everything is stopped'")
    assert await there(lambda: asyncio.run(house.env.store.workspaces_going_on())) == []


@pytest.mark.asyncio
async def test_what_somebody_types_and_presses_does_no_harm(house: House, tmp_path: Path) -> None:
    first = (await there(house.start, about="Bees", every="1d"))["goal"]["goal_id"]
    await there(house.start, about="Ants", ask_first=True)
    field = f"document.getElementById('at-{first}')"
    async with signed_in(house, tmp_path) as page:
        # A field that is half filled keeps only its own card as it is.
        await page.click("Change the time")
        await page.until(f"{field} && ({field}.value = '07:15')")
        await there(house.start, about="Wasps", every="1d")
        await page.js("refresh()")
        await page.until(f"{MAIN}.includes('Wasps')")
        assert await page.js(f"{field}.value") == "07:15"
        # Two presses of Enter confirm nothing that cannot be undone.
        for within in ("#needs", "#planned"):
            button = f"[...document.querySelectorAll('{within} button')].find((one) => one.textContent === 'Stop')"
            await page.js(f"{button}.focus()")
            await page.press("Enter")
            await page.until("document.getElementById('dialog').open")
            assert await page.js("document.activeElement.textContent") == "No, go back"
            await page.press("Enter")
            await page.until("!document.getElementById('dialog').open")
        assert len((await there(house.home))["needs_you"]) == 1
        # Stopping everything is for a hurry, and two presses do it. Nothing old stays, whatever was begun.
        await page.js("document.getElementById('stop-all').focus()")
        await page.press("Enter")
        await page.until("document.getElementById('dialog').open")
        await page.press("Enter")
        await page.click("Close", "dialog")
        await page.until(f"{MAIN}.split('Stopped. No video of it starts.').length === 3")
        assert not await page.js(f"Boolean({field})")
    assert (await there(house.home))["needs_you"] == []


@pytest.mark.asyncio
async def test_an_old_video_can_still_be_taken_down(house: House, tmp_path: Path) -> None:
    def posted() -> tuple[str, str]:
        started = house.start(post_to="own-page")
        house.answer(house.home()["needs_you"][0]["approval_id"])
        house.tick(seconds=5)
        house.tick(seconds=5)
        for number in range(13):
            house.env.clock.forward(minutes=1)
            house.start(about=f"Topic {number}")
        return started["cycle"]["cycle_id"], started["goal"]["goal_id"]

    cycle_id, goal_id = await there(posted)
    assert cycle_id not in [one["cycle_id"] for one in (await there(house.home))["done"]]
    async with signed_in(house, tmp_path) as page:
        await page.js(f"location.hash = '#/video/{cycle_id}'")
        await page.click("Take it down")
        await page.click("Take it down", "dialog")
        await page.until("!document.getElementById('dialog').open")
    (post,) = (await there(house.by_token.get, f"/v1/base/goals/{goal_id}/posts")).json()
    assert post["state"] in ("removing", "removed")


@pytest.mark.asyncio
async def test_the_library_is_looked_through_and_says_whose_things_are(house: House, tmp_path: Path) -> None:
    started = await there(house.start)
    await there(house.film, started["cycle"]["outputs"]["production_id"])
    tiles = "[...document.querySelectorAll('#items article')].filter((one) => one.checkVisibility())"
    async with signed_in(house, tmp_path) as page:
        await page.click("Library", "nav")
        await page.until(f"{tiles}.length > 1")
        everything = await page.js(f"{tiles}.length")
        said = await page.js("document.getElementById('items').innerText")
        assert "Licence:" in said and "Made here." in said
        await page.js("document.querySelector('[data-focus=kind-video]').click()")
        await page.until(f"{tiles}.length === 1")
        assert await page.js("document.querySelector('[data-focus=kind-video]').getAttribute('aria-pressed')") == "true"
        await page.js("document.querySelector('#items .plain').click()")
        await page.until("Boolean(document.querySelector('#dialog[open] video'))")
        await page.js("document.querySelector('#dialog a[href^=\"#/video/\"]').click()")
        await page.until("location.hash.startsWith('#/video/') && !document.getElementById('dialog').open")
        await page.until("!document.querySelector('#dialog video')")  # it does not go on speaking
        await page.js("location.hash = '#/library'")
        await page.until(f"{tiles}.length === 1")
        await page.js("document.querySelector('[data-focus=\"kind-\"]').click()")
        await page.until(f"{tiles}.length === {everything}")
        await page.js("document.getElementById('words').focus()")
        await page.type("no such thing")
        await page.until("document.getElementById('found').textContent === 'No thing has all these words.'")
        await page.js("location.hash = '#/'")
        await page.click("Sign out in this browser")
        await page.until("document.getElementById('gate').checkVisibility()")
        assert not await page.js("document.getElementById('items').childElementCount")


@pytest.mark.asyncio
async def test_words_without_a_video_are_asked_about_and_shown_as_words(house: House, tmp_path: Path) -> None:
    words = TakesWords(place_id="board", name="Board", outside=False)
    house.env.posting.places["board"] = words  # type: ignore[index]
    body = {"parts": ["Bees <b>dance</b>.", "They tell the way."], "places": [{"place_id": "board"}]}
    agent = {"X-Salience-Agent": "scout"}
    ordered = await there(lambda: house.by_token.post("/v1/base/words", json=body, headers=agent).json())
    async with signed_in(house, tmp_path) as page:
        await page.until(f"{MAIN}.includes('Shall these words be posted?')")
        assert "The video is finished" not in await page.js(MAIN)
        await page.click("Look at it before it is posted")
        await page.until(f"{MAIN}.includes('Nobody checked whether what these words say is true.')")
        assert "Bees <b>dance</b>." in await page.js(MAIN) and "An agent (scout) wrote this." in await page.js(MAIN)
        assert await page.js("document.querySelectorAll('article.card ol.numbered li').length") == 2
        await page.click("Yes, post it")
        await page.until("location.hash !== '' && !location.hash.startsWith('#/ask/') || " + f"{MAIN}.includes('answered with yes')")
        await page.js(f"location.hash = '#/video/{ordered['cycle']['cycle_id']}'")
        await page.until(f"{MAIN}.includes('They tell the way.')")
        for _ in range(2):
            await there(lambda: house.tick(seconds=5))
        await page.do("Page.reload")
        await page.until(f"{MAIN}.includes('It is on Board.')")
        await page.click("Take it down")


@pytest.mark.asyncio
async def test_a_text_is_asked_about_with_its_facts_and_can_be_changed(house: House, tmp_path: Path) -> None:
    house.env.posting.places["paper"] = TakesWords()  # type: ignore[index]
    order = {"about": "Robots that weld", "posts": 4, "places": [{"place_id": "paper", "who_can_see": "everyone"}]}
    started = (await there(house.by_token.post, "/v1/base/texts", json=order)).json()
    async with signed_in(house, tmp_path) as page:
        await page.until(f"{MAIN}.includes('Shall these words be posted?')")
        await page.click("Look at it before it is posted")
        await page.until(f"{MAIN}.includes('The facts it rests on')")
        seen = await page.js(MAIN)
        assert "The arm learned to weld in 40 hours." in seen and "Weld News says this." in seen
        assert "Made with AI" in seen and not await page.js("Boolean(document.querySelector('video'))")
        await page.js(f"location.hash = '#/video/{started['cycle']['cycle_id']}'")
        await page.until(f"{MAIN}.includes('Its lines')")
        seen = await page.js(MAIN)
        assert "Change this line" in seen and "What is seen" not in seen and "Preview" not in seen
