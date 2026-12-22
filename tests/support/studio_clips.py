"""Clips, sounds and pretend programs for the edit room's tests. Everything is made on the spot, nothing is stored."""

import hashlib
import os
import shutil
import struct
import subprocess
import sys
import textwrap
import zlib
from pathlib import Path

import pytest

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="FFmpeg is not installed")


def ffmpeg(*arguments: object) -> str:
    """Runs FFmpeg for a test, and gives back what it said."""
    done = subprocess.run(
        [str(FFMPEG), "-hide_banner", "-nostdin", "-y", *map(str, arguments)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stderr


def ffprobe(path: Path, entries: str, *more: str) -> list[str]:
    done = subprocess.run(
        [str(FFPROBE), "-v", "error", "-show_entries", entries, *more, "-of", "default=nw=1:nk=1", f"file:{path}"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


def pretend_program(path: Path, body: str) -> Path:
    """A program that behaves the way a test needs FFmpeg to misbehave. It finds what it was given in `sys.argv`."""
    path.write_text(
        f"#!{sys.executable} -IS\nimport json, os, subprocess, sys, time\n" + textwrap.dedent(body), encoding="utf-8"
    )
    path.chmod(0o755)
    return path


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def png(
    path: Path, width: int, height: int, pixel: tuple[int, ...], *, box: tuple[int, int, int, int] | None = None
) -> Path:
    """A PNG of one colour: 3 numbers give a solid picture, 4 a see-through one. With `box`, only that part has it."""
    left, top, right, bottom = box or (0, 0, width, height)
    clear = bytes(len(pixel))
    inside = bytes(pixel)
    blank_row = b"\0" + clear * width
    box_row = b"\0" + clear * left + inside * (right - left) + clear * (width - right)
    rows = b"".join(box_row if top <= y < bottom else blank_row for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 6 if len(pixel) == 4 else 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
    )
    return path


H264 = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p")


def moving(
    path: Path, *, size: str = "640x480", fps: str = "30", seconds: float = 2, codec: tuple[str, ...] = H264
) -> Path:
    """A clip in which something always moves."""
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s={size}:r={fps}:d={seconds}", *codec, path)
    return path


BANDS = 7
MIXED = -1


def numbered(
    path: Path, *, size: str = "64x64", fps: str = "30", frames: int = 60, codec: tuple[str, ...] = H264
) -> Path:
    """A clip whose pictures, up to 128, can be told apart: `numbers` reads back which ones are in a video.

    Each picture's number is written as light and dark bands from top to bottom, in Gray code. So only one band
    changes from one picture to the next, and that never looks like another scene.
    """
    number = "mod(floor((N+pow(2,floor(Y/2)))/pow(2,floor(Y/2)+1)),2)"
    source = f"nullsrc=s=16x{2 * BANDS}:r={fps},geq=lum='60+130*{number}':cb=128:cr=128"
    grown = f"{source},scale={size.replace('x', ':')}:flags=neighbor"
    ffmpeg("-f", "lavfi", "-i", grown, "-frames:v", frames, *codec, path)
    return path


def seen_as(at: int) -> int:
    """The number that `numbers` reads from picture `at` of a `numbered` clip of any length: it counts up and down."""
    return min(at % 256, 255 - at % 256)


def small_greys(path: Path, width: int, height: int, *more: object) -> list[bytes]:
    # In two steps, because the scaler loses half the brightness when it shrinks more than 200 times at once.
    shrink = f"scale={32 * width}:{16 * height}:flags=area,scale={width}:{height}:flags=area,format=gray"
    done = subprocess.run(
        [str(FFMPEG), "-v", "error", "-nostdin", "-i", f"file:{path}", *map(str, more), "-map", "0:V:0"]
        + ["-fps_mode", "passthrough", "-vf", shrink, "-f", "rawvideo", "-"],
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    size = width * height
    return [done.stdout[at : at + size] for at in range(0, len(done.stdout), size)]


def grey_levels(path: Path, *more: object) -> list[int]:
    """The average brightness of each picture, 0 to 255."""
    return [picture[0] for picture in small_greys(path, 1, 1, *more)]


def numbers(path: Path, *more: object) -> list[int]:
    """Which pictures of a `numbered` clip a video shows, one by one, or MIXED where one shines through another."""
    found = []
    for bands in small_greys(path, 1, BANDS, *more):
        number = 0
        for at in reversed(range(BANDS)):
            number |= ((bands[at] > 126) ^ (number >> (at + 1) & 1)) << at
        clear = all(abs(level - (202 if level > 126 else 51)) < 14 for level in bands)
        found.append(number if clear else MIXED)
    return found


def moving_bar(path: Path, *, fields: str | None, codec: tuple[str, ...] = H264, tag: str = "prog") -> Path:
    """Two seconds of a white bar that moves over grey, 30 a second. With `fields`, "tff" or "bff", the even and the
    odd lines of each picture show different moments, as in old television. `tag` is what the file says about that.
    """
    bar = "color=white:s=40x160:r=60[bar];[0][bar]overlay=x='mod(n*5,280)':y=40:shortest=1"
    fold = f"interlace=scan={fields}:lowpass=0" if fields else "fps=30"
    grey = ("-f", "lavfi", "-i", "color=0x505050:s=320x240:r=60:d=2")
    ffmpeg(*grey, "-filter_complex", f"{bar},{fold},setfield={tag},format=yuv420p", *codec, path)
    return path


def combs(path: Path) -> float:
    """How much neighbouring lines differ where every second line is alike: 0 for whole pictures."""
    done = subprocess.run(
        [str(FFMPEG), "-v", "error", "-nostdin", "-ss", "0.5", "-i", f"file:{path}", "-map", "0:V:0"]
        + ["-frames:v", "5", "-vf", "format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
        timeout=60,
    )
    width = int(ffprobe(path, "stream=width", "-select_streams", "v")[0])
    lines = [done.stdout[at : at + width] for at in range(0, len(done.stdout), width)]
    apart = 0
    for one, two, three in zip(lines, lines[1:], lines[2:], strict=False):
        apart += sum(max(0, abs(a - b) - abs(a - c)) for a, b, c in zip(one, two, three, strict=True))
    return apart / len(done.stdout)


def colour_at(path: Path, x: float, y: float, seconds: float = 0) -> tuple[int, int, int]:
    """The red, green and blue at one place of one picture. `x` and `y` run from 0 to 1."""
    done = subprocess.run(
        [str(FFMPEG), "-v", "error", "-nostdin", "-ss", str(seconds), "-i", f"file:{path}", "-map", "0:V:0"]
        + ["-frames:v", "1", "-vf", f"crop=8:8:(iw-8)*{x}:(ih-8)*{y},scale=1:1:flags=area", "-pix_fmt", "rgb24"]
        + ["-f", "rawvideo", "-"],
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 0 and len(done.stdout) == 3, done.stderr
    red, green, blue = done.stdout
    return red, green, blue


def sound(path: Path, seconds: float, *, hz: int = 1000, db: float = -12, rate: int = 48_000) -> Path:
    """One steady tone."""
    ffmpeg("-f", "lavfi", "-i", f"sine=f={hz}:d={seconds}:r={rate}", "-af", f"volume={db + 18}dB", path)
    return path


def level(path: Path, start: float, end: float, *, below_hz: int | None = None) -> float:
    """The average level in dB between two moments, of all sound or only of what lies well below a pitch."""
    low = f",lowpass=f={below_hz},lowpass=f={below_hz},lowpass=f={below_hz}" if below_hz else ""
    said = ffmpeg("-i", path, "-map", "0:a:0", "-af", f"atrim={start}:{end}{low},volumedetect", "-f", "null", "-")
    return float(said.split("mean_volume: ")[1].split(" dB")[0])


def loud(path: Path) -> tuple[float, float]:
    """The loudness in LUFS and the true peak in dB, as FFmpeg measures them."""
    said = ffmpeg("-i", path, "-map", "0:a:0", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-")
    summary = said.split("Integrated loudness:")[1]
    return float(summary.split("I:")[1].split("LUFS")[0]), float(summary.split("Peak:")[1].split("dBFS")[0])


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def two_colours(path: Path, *, size: str = "640x360", stacked: bool = False, seconds: float = 1) -> Path:
    """Red on the left and blue on the right, or red above blue."""
    half = "drawbox=x=0:y=ih/2:w=iw:h=ih/2" if stacked else "drawbox=x=iw/2:y=0:w=iw/2:h=ih"
    ffmpeg("-f", "lavfi", "-i", f"color=red:s={size}:r=30:d={seconds},{half}:c=blue:t=fill", *H264, path)
    return path
