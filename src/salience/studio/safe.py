"""Where in a picture something can be read, whatever app shows it.

TikTok, Reels and Shorts lay a column of buttons over the right side of an upright video, and the name and the words of
its post over the bottom. All that has to be read keeps to what is left: captions, headline, credits and the words of
graphics. The lettering and the scenes both ask here, so that they cannot drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass

# What stays free on a phone's screen of 1080 by 1920, for all three apps: x 120 to 888 and y 288 to 1248, and x at most
# 780 below y 840, where the buttons are. The numbers are those of HyperFrames (heygen-com/hyperframes, Apache-2.0,
# `references/types/vertical.md`), as noted in docs/research/2026-12-26-video-projects.md, section 2.1.
_SCREEN = (1080, 1920)
_LEFT, _RIGHT = 120, 888
_TOP, _BOTTOM = 288, 1248
_BUTTONS_FROM, _BUTTONS_LEFT = 840, 780
_EDGE = 0.05  # what is kept free of every other picture, on all sides; at the least also of an upright one
_UPRIGHT = 1.2  # times as high as wide; 4:5 is, and a square is not


@dataclass(frozen=True)
class SafeArea:
    """In pixels from the top left. From the line `low` on there is less room: up to `low_right`, and not to `right`."""

    top: int
    bottom: int
    left: int
    right: int
    low: int
    low_right: int


def is_upright(width: int, height: int) -> bool:
    return height >= _UPRIGHT * width


def safe_area(width: int, height: int) -> SafeArea:
    """One that is less narrow than a phone stands in the middle of its screen, as wide as that is. So the same buttons
    lie over another part of it."""
    above, side = round(height * _EDGE), round(width * _EDGE)
    if not is_upright(width, height):
        return SafeArea(above, height - above, side, width - side, height - above, width - side)
    scale = width / _SCREEN[0]
    beyond = (_SCREEN[1] * scale - height) / 2  # what the phone shows above it

    def line(at: int) -> int:
        return min(max(round(at * scale - beyond), above), height - above)

    left, right, low_right = (round(at * scale) for at in (_LEFT, _RIGHT, _BUTTONS_LEFT))
    return SafeArea(line(_TOP), line(_BOTTOM), left, right, line(_BUTTONS_FROM), low_right)
