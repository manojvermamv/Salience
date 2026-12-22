"""Clips, sounds and pretend programs for the edit room's tests. Everything is made on the spot, nothing is stored."""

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


def numbered(
    path: Path, *, size: str = "64x64", fps: str = "30", frames: int = 60, codec: tuple[str, ...] = H264
) -> Path:
    """A clip whose pictures can be told apart: `numbers` reads back which ones are in a video."""
    level = "40+2*mod(N\\,90)"
    source = f"nullsrc=s=16x16:r={fps},geq=lum={level}:cb=128:cr=128,scale={size.replace('x', ':')}:flags=neighbor"
    ffmpeg("-f", "lavfi", "-i", source, "-frames:v", frames, *codec, path)
    return path


def grey_levels(path: Path, *more: object) -> bytes:
    """The average brightness of each picture, 0 to 255."""
    # In two steps, because the scaler loses half the brightness when it shrinks more than 200 times at once.
    shrink = "scale=32:32:flags=area,scale=1:1:flags=area,format=gray"
    done = subprocess.run(
        [str(FFMPEG), "-v", "error", "-nostdin", "-i", f"file:{path}", *map(str, more), "-map", "0:V:0"]
        + ["-fps_mode", "passthrough", "-vf", shrink, "-f", "rawvideo", "-"],
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def numbers(path: Path, *more: object) -> list[int]:
    """Which pictures of a `numbered` clip a video shows, one by one."""
    return [round((level * 219 / 255 + 16 - 40) / 2) for level in grey_levels(path, *more)]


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
