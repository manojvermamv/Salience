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
