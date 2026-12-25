"""Letters that nobody can see. A person says yes to what they read, so words may hold nothing that is not to be read."""

from __future__ import annotations

import re
import unicodedata

# Part of how some scripts and pictures are written: joiners between two letters, and marks for the direction of a text.
_JOINERS = "\u200c\u200d"
_MARKS = "\u200e\u200f\u061c"
# Letters to Unicode, and empty to the eye.
_BLANK = "\u115f\u1160\u3164\uffa0\u2800"
# Variation selectors from 17 on. None is needed to write anything, and text can be hidden in them.
_SELECTORS = range(0xE0100, 0xE01F0)
_DOUBLED = re.compile(f"[{_JOINERS}{_MARKS}]{{2}}")


def unseen(text: str) -> str | None:
    """What is in the text that a reader would not see, or that would turn what they see around. None when nothing is."""
    for letter in text:
        kind = unicodedata.category(letter)
        if letter in "\n\t" or letter in _JOINERS or letter in _MARKS:
            continue
        if kind in ("Cc", "Cf", "Cs", "Zl", "Zp") or letter in _BLANK or ord(letter) in _SELECTORS:
            return f"U+{ord(letter):04X}"
    doubled = _DOUBLED.search(text)
    return f"U+{ord(doubled[0][0]):04X}" if doubled else None
