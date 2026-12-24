"""A whole video with the Mac's own voice, eye, ear, writer and lettering.

The footage is made here from the pictures that macOS ships, each moving by itself over another one, so nothing is
downloaded. The eye asks a model on this Mac about every picture, which takes minutes. Set STUDIO_MAC_TOOLS to a
folder with the built tools to spare the time of building them, and STUDIO_KEEP_VIDEO to a path to keep the video.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path

import pytest

from salience.studio.contracts import Option
from salience.studio.edit.checks import check_master
from salience.studio.finish import assembled, edit_list
from salience.studio.inspect import why_not_ready
from salience.studio.maker import Maker
from salience.studio.program import ProgramTool
from salience.studio.writing import ScriptClaim
from support.studio_bench import bench
from support.studio_clips import H264, ffmpeg, needs_ffmpeg
from support.studio_productions import intent
from support.studio_standins import Footage, Tunes
from support.studio_whole import make_all, wanted

pytestmark = [pytest.mark.live, needs_ffmpeg]

ROOT = Path(__file__).resolve().parents[2]
PICTURES = Path("/Library/User Pictures")
CLAIMS = (
    ScriptClaim(claim_id="c1", text="Many parrots can copy the sounds that they hear."),
    ScriptClaim(claim_id="c2", text="Penguins are birds that cannot fly.", said_by="Bird Weekly"),
)


@pytest.fixture(scope="module")
def programs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if platform.system() != "Darwin" or int(platform.mac_ver()[0].split(".")[0]) < 27:
        pytest.skip("the tools need macOS 27 or later")
    if given := os.environ.get("STUDIO_MAC_TOOLS"):
        return Path(given)
    if shutil.which("swiftc") is None:
        pytest.skip("the Swift compiler (swiftc) is not installed")
    folder = tmp_path_factory.mktemp("programs")
    subprocess.run([ROOT / "tools/studio-mac/build.sh", folder], check=True, capture_output=True, timeout=600)
    return folder


class MovingPictures(Footage):
    """Offers each clip with a real small picture of it, for an eye that really looks."""

    def _option(self, clip: Path, out_dir: Path) -> Option:
        option = super()._option(clip, out_dir)
        for at, preview in enumerate(option.previews):
            ffmpeg("-ss", 1 + 2 * at, "-i", clip, "-frames:v", 1, "-update", 1, preview)
        return option


def moving_picture(folder: Path, name: str, behind: str) -> Path:
    """Six seconds in which one picture wanders over another one that stands still."""
    loops: list[object] = []
    for one in (name, behind):
        png = folder / f"{Path(one).stem}.png"
        subprocess.run(["sips", "-s", "format", "png", PICTURES / f"{one}.heic", "--out", png], check=True, timeout=60)
        loops += ["-loop", 1, "-framerate", 30, "-t", 6, "-i", png]
    out = folder / f"{Path(name).stem.lower()}-clip.mp4"
    wander = "overlay=x='(W-w)/2+110*sin(2*t)':y='(H-h)/2+30*cos(3*t)':shortest=1"
    still = "[1]scale=960:540:force_original_aspect_ratio=increase,crop=960:540[still]"
    ffmpeg(*loops, "-filter_complex", f"{still};[0]scale=400:400[one];[still][one]{wander}", "-t", 6, *H264, out)
    return out


@pytest.mark.asyncio
async def test_the_macs_own_tools_make_a_checked_video(programs: Path, tmp_path: Path) -> None:
    clips = [
        moving_picture(tmp_path, "Animals/Penguin", "Nature/Zen"),
        moving_picture(tmp_path, "Animals/Parrot", "Nature/Leaf"),
    ]
    mac = [
        await ProgramTool.open(programs / f"mac-{name}", environment={})
        for name in ("writer", "voice", "eye", "ear", "titles")
    ]
    for tool in mac:
        if (why := await tool.check()) is not None:
            pytest.skip(why)
    maker = Maker(bench(tmp_path / "studio", [*mac, MovingPictures(clips), Tunes(seconds=12)], claims=CLAIMS))
    goal = intent(duration_seconds=10, required_actions=("A parrot", "A penguin"))
    video = await maker.bench.store.create(wanted(topic="Parrots and penguins", intent=goal))
    step = maker.step(video.production_id, run_job_id="run")
    await maker.write(step)
    plan = await maker.price(step)
    print("\n", *(f"{line['start_ms']:>6} {line['text']}\n" for line in plan["lines"]))
    await make_all(maker, video.production_id)
    takes = await step.takes()
    print(*(f"{take.part:<14}{take.state:<9}{take.reason or ''}\n" for take in takes))
    (render,) = await step.store.renders(video.production_id)
    print(*(f"{check.status:<12}{check.name:<24}{check.says}\n" for check in render.checks))
    shown = {take.part: take.source.item for take in takes if take.part.startswith("shot:") and take.source}
    assert shown == {"shot:shot-1": "parrot-clip", "shot:shot-2": "penguin-clip"}
    assert why_not_ready(await step.video(), render.checks) is None
    path = maker.bench.files.path(render.file_sha256)
    async with step.scratch() as folder:
        whole = assembled(await step.video(), takes)
        checks = await check_master(step.media, path, await edit_list(step, whole, folder))
    assert {check.status for check in checks} == {"pass"}
    if keep := os.environ.get("STUDIO_KEEP_VIDEO"):
        shutil.copy(path, keep)
