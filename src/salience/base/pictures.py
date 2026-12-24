"""How large a picture says it is. A file that only begins like one has no size, and is no picture."""

from __future__ import annotations

from pathlib import Path

_HEAD_BYTES = 1 << 20  # what stands before the size in a photograph, such as a preview, is shorter
_JPEG_SIZES = {*range(0xC0, 0xD0)} - {0xC4, 0xC8, 0xCC}


def picture_size(path: Path) -> tuple[int, int] | None:
    """Width and height of a PNG, JPEG or WebP, or None."""
    with path.open("rb") as file:
        head = file.read(_HEAD_BYTES)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        size = (_big(head[16:20]), _big(head[20:24])) if head[12:16] == b"IHDR" else (0, 0)
    elif head.startswith(b"\xff\xd8\xff"):
        size = _jpeg(head)
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        size = _webp(head)
    else:
        return None
    return size if min(size) > 0 else None


def _big(number: bytes) -> int:
    return int.from_bytes(number, "big")


def _little(number: bytes) -> int:
    return int.from_bytes(number, "little")


def _jpeg(head: bytes) -> tuple[int, int]:
    """From one marked part to the next, until the one that has the size."""
    at = 2
    while at + 9 <= len(head) and head[at] == 0xFF:
        kind = head[at + 1]
        if kind == 0xFF:  # filling
            at += 1
        elif kind in _JPEG_SIZES:
            return _big(head[at + 7 : at + 9]), _big(head[at + 5 : at + 7])
        else:
            at += 2 + _big(head[at + 2 : at + 4])
    return 0, 0


def _webp(head: bytes) -> tuple[int, int]:
    kind, body = head[12:16], head[20:30]
    if kind == b"VP8X" and len(body) == 10:
        return _little(body[4:7]) + 1, _little(body[7:10]) + 1
    if kind == b"VP8L" and body[:1] == b"\x2f" and len(body) >= 5:
        both = _little(body[1:5])
        return (both & 0x3FFF) + 1, (both >> 14 & 0x3FFF) + 1
    if kind == b"VP8 " and body[3:6] == b"\x9d\x01\x2a" and len(body) == 10:
        return _little(body[6:8]) & 0x3FFF, _little(body[8:10]) & 0x3FFF
    return 0, 0
