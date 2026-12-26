"""The tool that draws scenes with the browser of this computer: what comes out, how long and large it is, that it is
the same each time, and that nothing gets out."""

from __future__ import annotations

import asyncio
import base64
import http.server
import os
import signal
import subprocess
import sys
import threading
import time
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from salience.studio import browser
from salience.studio.browser import BrowserFailed, BrowserMissing, find_browser, open_page
from salience.studio.contracts import Aspect, Camera, GraphicWords, ShotOrder
from salience.studio.edit.editlist import frame_for
from salience.studio.scenes import SCENES, CannotBeShown, Scene, scene_from, scene_from_pairs
from salience.studio.tools import BUILT_IN
from salience.studio.tools import three_scene as drawing
from salience.studio.tools.three_scene import LABEL, ThreeScene, prepared, stage_order
from support.studio_clips import ffmpeg, ffprobe, needs_ffmpeg
from support.tool_contract import ToolCases, check_tool

SOURCE = "According to CIO in December 2026"
STAGE = Path(drawing.__file__).parent.parent / "stage"


def has_browser() -> bool:
    try:
        return find_browser(os.environ).is_file()
    except BrowserMissing:
        return False


needs_browser = pytest.mark.skipif(not has_browser(), reason="Google Chrome is not installed here")


def example(name: str) -> tuple[Scene, GraphicWords]:
    card = next(one for one in SCENES if one.scene == name)
    parameters = {key: value for key, value in card.example.items() if key != "scene"}
    return scene_from(name, parameters), GraphicWords(text=card.example_words, source=SOURCE)


def order(name: str = "number", *, seconds: float = 0.5, aspect: Aspect = "9:16", **changes: Any) -> ShotOrder:
    scene, words = example(name)
    fields: dict[str, Any] = {"scene": scene, "words": words}
    return ShotOrder(wanted="A chip", seconds=seconds, aspect=aspect, **fields | changes)


async def made(tool: ThreeScene, of: ShotOrder, folder: Path, key: str = "one") -> Path:
    folder.mkdir(exist_ok=True)
    plan = await tool.plan(of, folder)
    job = await tool.start(of, plan.options[0], key, folder)
    assert job.state == "done", job.reason
    return job.files[0].path


# --- What lies beside it


def test_three_js_is_the_pinned_file_with_its_licence_and_nothing_names_another_place() -> None:
    three = (STAGE / "three-0.188.0.min.js").read_bytes()
    assert sha256(three).hexdigest() == "2d8b792073a74366bc475c8d57c9c3c5caaf2f33abc6949fd91ed2fe1e26297d"
    assert "MIT License" in (STAGE / "three-LICENSE.txt").read_text()
    for name in ("stage.js", "scenes.js", "titles.js", "moving.js"):
        text = (STAGE / name).read_text()
        for word in "http fetch( import( Math.random Date( Date. performance. setTimeout requestAnimation".split():
            assert word not in text, f"{name} has {word}"


# --- Before anything is drawn


def test_it_is_free_and_draws_only_scenes() -> None:
    card = BUILT_IN["three-scene"]({}).card
    assert (card.ability, card.origin, card.free, card.hosts, card.secrets) == ("shot", "graphic", True, (), ())
    assert card.limits.scenes == tuple(one.scene for one in SCENES)


@pytest.mark.asyncio
async def test_what_the_words_do_not_say_cannot_be_ordered(tmp_path: Path) -> None:
    tool = ThreeScene(os.environ)
    other = GraphicWords(text="It learned to weld in 40 hours.")
    for one in SCENES:
        wrong = order(one.scene, words=other)
        plan = await tool.plan(wrong, tmp_path)
        assert plan.options == () and plan.why_not is not None
        right = await tool.plan(order(one.scene), tmp_path)
        job = await tool.start(wrong, right.options[0], "one", tmp_path)  # also with a plan for other words
        assert (job.state, job.again, job.reason) == ("failed", "never", plan.why_not)
        with pytest.raises(CannotBeShown):
            stage_order(example(one.scene)[0], other, frame_for("9:16"), 5)
    assert (await tool.plan(order(scene=None), tmp_path)).why_not == "No scene was chosen for this shot."
    assert "Nothing is said" in str((await tool.plan(order(words=None), tmp_path)).why_not)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_what_it_needs_and_does_not_have_it_says(tmp_path: Path) -> None:
    assert await ThreeScene({"PATH": "/nowhere"}).check() == (
        "FFmpeg was not found. Install it, or set STUDIO_FFMPEG to where it is."
    )
    without = ThreeScene({**os.environ, "STUDIO_BROWSER": "/nowhere/chrome"})
    says = "STUDIO_BROWSER does not name a program that can be run."
    assert await without.check() == says
    plan = await without.plan(order(), tmp_path)
    job = await without.start(order(), plan.options[0], "one", tmp_path)
    assert (job.state, job.again, job.reason) == ("failed", "later", says)
    # One that starts and is no browser.
    job = await ThreeScene({**os.environ, "STUDIO_BROWSER": "/usr/bin/false"}).start(
        order(), plan.options[0], "two", tmp_path
    )
    assert job.state == "failed" and job.reason == "The browser ended before its work was done."


# --- Finding the browser


@pytest.mark.parametrize("name", ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"])
def test_on_linux_the_browser_is_found_by_its_name(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser, "_USUAL", ())
    with pytest.raises(BrowserMissing):
        find_browser({"PATH": str(tmp_path)})
    (tmp_path / name).write_text("#!/bin/sh\n")
    (tmp_path / name).chmod(0o755)
    assert find_browser({"PATH": str(tmp_path)}) == tmp_path / name


@needs_browser
@pytest.mark.asyncio
async def test_it_draws_without_a_graphics_card_as_on_a_linux_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser, "_FLAGS", browser.flags_for("linux"))
    _, (one, again) = await pictures("orbit", 40, 40, seconds=5)
    assert one == again and len(one) > 50_000


# --- The clip


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
async def test_it_keeps_the_rules_for_every_tool(tmp_path: Path) -> None:
    cases = ToolCases(
        order=order(), out_dir=tmp_path, started=lambda: len(list(tmp_path.rglob("scene-*.mp4"))), wait_seconds=90
    )
    await check_tool(lambda: ThreeScene(os.environ), cases)


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("aspect", "seconds", "frames"), [("9:16", 1.0, 30), ("16:9", 0.85, 26), ("1:1", 0.5, 15), ("4:5", 0.5, 15)]
)
async def test_a_clip_is_as_long_and_as_large_as_ordered(
    tmp_path: Path, aspect: Aspect, seconds: float, frames: int
) -> None:
    clip = await made(ThreeScene(os.environ), order(seconds=seconds, aspect=aspect), tmp_path)
    frame = frame_for(aspect)
    fields = "stream=width,height,r_frame_rate,pix_fmt,color_space,nb_read_frames"
    width, height, pixels, colours, rate, count = ffprobe(clip, fields, "-select_streams", "v", "-count_frames")
    assert (int(width), int(height), rate, int(count)) == (frame.width, frame.height, "30/1", frames)
    assert (pixels, colours) == ("yuv420p", "bt709")
    assert sorted(path.suffix for path in tmp_path.iterdir()) == [".json", ".mp4"]  # none of the single pictures


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
async def test_the_same_order_gives_the_same_file(tmp_path: Path) -> None:
    files = [await made(ThreeScene(os.environ), order("orbit"), tmp_path / name) for name in ("a", "b")]
    assert files[0].read_bytes() == files[1].read_bytes()


# --- What is seen


async def pictures(name: str, *numbers: int, aspect: Aspect = "9:16", seconds: float = 5) -> tuple[Any, list[bytes]]:
    scene, words = example(name)
    told = stage_order(scene, words, frame_for(aspect), seconds)
    async with open_page(find_browser(os.environ), seconds=60) as page:
        await prepared(page, told)
        return told, [base64.b64decode(await page.js(f"picture({number})")) for number in numbers]


@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize("card", SCENES, ids=lambda card: card.scene)
async def test_a_picture_depends_on_its_number_alone(card: Any) -> None:
    """Whatever was drawn before it, so there is no clock and no chance in it."""
    _, (one, _, _, again) = await pictures(card.scene, 40, 149, 3, 40)
    assert one == again and one.startswith(b"\xff\xd8")


@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize("card", SCENES, ids=lambda card: card.scene)
async def test_every_scene_says_that_it_is_a_graphic_with_the_whole_words_and_who_says_them(card: Any) -> None:
    scene, words = example(card.scene)
    for aspect in ("9:16", "16:9"):
        told = stage_order(scene, words, frame_for(aspect), 5)
        async with open_page(find_browser(os.environ), seconds=60) as page:
            await prepared(page, told)
            written = await page.js("stage.written")
            label = {
                "object": f"{LABEL} · SIMPLE MODEL", "orbit": f"{LABEL} · NOT TO SCALE", "timeline": f"{LABEL} · NOT TO SCALE",
            }.get(card.scene, LABEL)
            assert {label, words.text, SOURCE} <= set(written)
            assert all(one in words.text for one in written if one not in (label, SOURCE))
            # All lettering stands inside the picture, where no app lays its own buttons.
            await page.js("stage.draw(120)")
            for left, top, right, bottom in await page.js("stage.quiet.map((one) => one.toArray())"):
                assert told["safe"]["left"] - 8 <= left < right <= told["safe"]["right"] + 8
                assert told["safe"]["top"] - 8 <= top < bottom <= told["safe"]["bottom"] + 8


@needs_browser
@pytest.mark.asyncio
async def test_a_page_that_writes_something_else_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    real, more = drawing.stage_script, (
        "\nconst own = SCENES.number;"
        "\nSCENES.number = (stage, told) => { stage.letter('70 billion', { size: 50 }); return own(stage, told); };"
    )
    monkeypatch.setattr(drawing, "stage_script", lambda name: real(name) + (more if name == "scenes.js" else ""))
    with pytest.raises(BrowserFailed, match="did not come out with the words"):
        await pictures("number", 0)


AMOUNTS = {"Acme": 50, "Birch": 20, "Cedar": 5, "Delta": 1}
YEARS = {"2019": 25, "2020": 50, "2023": 5, "2025": 10}
PLACES = {"India": 50, "Kenya": 30, "Peru": 20, "Chile": 5, "Ghana": 1}


def places_of(form: str, free: list[float]) -> list[float]:
    """Where each amount is measured: across for columns and a line, and down for bars."""
    left, top, wide, high = free
    if form == "bars":
        return [top + high * (at + 0.5) / len(PLACES) for at in range(len(PLACES))]
    if form == "columns":
        return [left + wide * (at + 0.5) / len(AMOUNTS) for at in range(len(AMOUNTS))]
    apart = 1 / 6  # the two years that are nearest to each other, of all six
    edge = wide * apart / (1 + apart) / 2
    # The last one a little sooner, since what is filled ends right there.
    return [left + edge + (wide - 2 * edge) * (int(year) - 2019) / 6 - (year == "2025") for year in YEARS]


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize("form", ["columns", "line", "bars"])
@pytest.mark.parametrize("aspect", ["9:16", "16:9"])
async def test_forms_are_as_large_as_their_numbers_in_every_picture(tmp_path: Path, aspect: Aspect, form: str) -> None:
    """Measured in the picture, against the same one without them, also while they grow."""
    if form == "columns":
        amounts, text = AMOUNTS, " and ".join(f"{name} sold {count} million cars" for name, count in AMOUNTS.items())
    else:
        amounts = YEARS if form == "line" else PLACES
        text = "Acme sold " + ", ".join(f"{count} million cars in {name}" for name, count in amounts.items())
    scene = scene_from_pairs(
        "comparison" if form == "columns" else "chart", [f"{name}={count} million cars" for name, count in amounts.items()]
    )
    told = stage_order(scene, GraphicWords(text=f"{text}.", source=SOURCE), frame_for(aspect), 5)
    hide = "stage.world.traverse((one) => { if (one.material?.vertexColors) one.material.visible = false; })"

    def pixels(name: str, picture: str) -> bytes:
        (tmp_path / name).write_bytes(base64.b64decode(picture))
        ffmpeg("-i", tmp_path / name, "-pix_fmt", "rgb24", "-f", "rawvideo", tmp_path / f"{name}.raw")
        return (tmp_path / f"{name}.raw").read_bytes()

    async with open_page(find_browser(os.environ), seconds=60) as page:
        await prepared(page, told)
        numbers = (16, 30, 149)
        if form == "line":  # its points lie on top of what is measured
            await page.js("stage.world.traverse((one) => { if (one.isMesh && !one.material.vertexColors) one.visible = false; })")
        shown = [pixels(f"{number}.jpg", await page.js(f"picture({number})")) for number in numbers]
        await page.js(hide)
        empty = [pixels(f"{number}-empty.jpg", await page.js(f"picture({number})")) for number in numbers]
        free = await page.js("[stage.free.left, stage.free.top, stage.free.width, stage.free.height]")
    for full, bare in zip(shown, empty, strict=True):
        tall = []
        row = 3 * told["width"]
        for place in map(round, places_of(form, free)):
            column = range(row * place, row * (place + 1), 3) if form == "bars" else range(3 * place, len(full), row)
            unlike = (max(abs(full[spot + n] - bare[spot + n]) for n in range(3)) for spot in column)
            tall.append(sum(one > 8 for one in unlike))
        assert max(tall) > 100
        assert [one / max(tall) for one in tall] == pytest.approx([one / 50 for one in amounts.values()], abs=0.02)


# --- Nothing gets out, and nothing is left


@needs_browser
@pytest.mark.asyncio
async def test_the_page_reaches_nobody_not_even_this_computer() -> None:
    asked: list[str] = []

    class Answers(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: Any) -> None: ...

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answers)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        async with open_page(find_browser(os.environ), seconds=60) as page:
            address = f"http://127.0.0.1:{server.server_address[1]}"
            for code in (
                f"fetch('{address}/fetch', {{mode: 'no-cors'}}).then(() => 'got out', () => 'no')",
                f"new Promise((done) => {{ const one = new Image(); one.onload = one.onerror = () => done('no');"
                f" one.src = '{address}/image'; }})",
                "fetch('https://example.com/', {mode: 'no-cors'}).then(() => 'got out', () => 'no')",
            ):
                assert await page.js(code) == "no"
            for pid in _browsers():
                # It listens nowhere, so nobody else on this computer can tell it what to do.
                heard = subprocess.run(["lsof", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"], capture_output=True)
                assert heard.stdout == b""
    finally:
        server.shutdown()
        server.server_close()
    assert asked == []


def _browsers() -> list[int]:
    found = subprocess.run(["pgrep", "-f", "user-data-dir=.*salience-browser-"], capture_output=True, text=True).stdout
    return [int(one) for one in found.split()]


async def _gone(before: set[int]) -> bool:
    for _ in range(100):
        if not set(_browsers()) - before:
            return True
        await asyncio.sleep(0.05)
    return False


@needs_browser
def _stand_in(folder: Path, script: str) -> Path:
    program = folder / "chrome"
    program.write_text("#!/bin/sh\n" + script)
    program.chmod(0o755)
    return program


@pytest.mark.asyncio
async def test_a_linux_that_keeps_the_sandbox_from_the_browser_is_named_with_what_to_do(tmp_path: Path) -> None:
    refused = _stand_in(tmp_path, "echo 'FATAL:zygote_host_impl_linux.cc:145] No usable sandbox! If you are' >&2\nexit 133\n")
    with pytest.raises(BrowserFailed) as said:
        async with open_page(refused, seconds=20):
            pass
    assert "sandbox" in str(said.value) and "STUDIO_BROWSER_SANDBOX=off" in str(said.value)
    assert "Google Chrome from its own package" in str(said.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(("setting", "without"), [(None, False), ("on", False), ("off", True), (" OFF ", True)])
async def test_the_sandbox_is_left_out_only_when_the_owner_says_so(
    setting: str | None, without: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    told = tmp_path / "told"
    records = _stand_in(tmp_path, f"echo \"$@\" > {told}\nexit 1\n")
    monkeypatch.delenv("STUDIO_BROWSER_SANDBOX", raising=False)
    if setting is not None:
        monkeypatch.setenv("STUDIO_BROWSER_SANDBOX", setting)
    with pytest.raises(BrowserFailed):
        async with open_page(records, seconds=20):
            pass
    assert ("--no-sandbox" in told.read_text().split()) is without


@pytest.mark.asyncio
async def test_no_browser_is_left_after_a_script_that_hangs_or_fails() -> None:
    before = set(_browsers())
    with pytest.raises(BrowserFailed, match="took longer than the 3 seconds"):
        async with open_page(find_browser(os.environ), seconds=3) as page:
            await page.js("(() => { while (true); })()")
    with pytest.raises(BrowserFailed, match="could not draw this"):
        async with open_page(find_browser(os.environ), seconds=30) as page:
            await page.js("nothing.like.this")
    task = asyncio.create_task(pictures("number", *range(100)))
    await asyncio.sleep(1.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _gone(before)


@needs_browser
@pytest.mark.asyncio
async def test_the_browser_ends_with_the_program_that_started_it() -> None:
    before = set(_browsers())
    code = (
        "import asyncio, os\n"
        "from salience.studio.browser import *\n"
        "async def main():\n"
        "    async with open_page(find_browser(os.environ), seconds=60) as page:\n"
        "        print(await page.js('1 + 1'), flush=True)\n"
        "        await asyncio.sleep(60)\n"
        "asyncio.run(main())\n"
    )
    paths = os.pathsep.join(sys.path)
    program = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, env={**os.environ, "PYTHONPATH": paths}
    )
    assert program.stdout is not None and program.stdout.readline() == b"2\n"
    assert set(_browsers()) - before
    began = time.monotonic()
    program.send_signal(signal.SIGKILL)
    program.wait()
    program.stdout.close()
    assert await _gone(before) and time.monotonic() - began < 5


def test_the_profiles_of_dead_programs_are_removed_and_no_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser.tempfile, "gettempdir", lambda: str(tmp_path))
    names = [*(f"salience-browser-{one}" for one in ("held", "dead", "old", "young")), "somebody-elses"]
    folders = {name: tmp_path / name for name in names}
    for folder in folders.values():
        (folder / "profile").mkdir(parents=True)
    (tmp_path / "salience-browser-link").symlink_to(folders["somebody-elses"])
    (folders["salience-browser-dead"] / "in-use.lock").touch()
    for name in ("salience-browser-old", "somebody-elses"):  # from before there were locks
        os.utime(folders[name], (time.time() - 3600,) * 2)
    with browser._held(folders["salience-browser-held"]):
        browser.remove_what_was_left()
        left = {path.name for path in tmp_path.iterdir()}
    assert left == {"salience-browser-held", "salience-browser-young", "salience-browser-link", "somebody-elses"}
    assert (folders["somebody-elses"] / "profile").is_dir()
    browser.remove_what_was_left()
    assert not folders["salience-browser-held"].exists()
