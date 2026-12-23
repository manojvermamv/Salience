"""What makes a claim the same claim in every run, and in every article that prints it."""

from __future__ import annotations

import re
import unicodedata

_DOUBLE_MARKS = str.maketrans(dict.fromkeys("“”„‟«»〝〞＂″\"", " "))
_ONE_KIND = str.maketrans(dict.fromkeys("‘’‚‛＇′`´", "'") | dict.fromkeys("‐‑‒–—―−﹘﹣－", "-"))


def words_of(text: str) -> str:
    """What makes a claim the same claim, whoever prints it: its words, whatever the marks, spaces and capitals."""
    text = unicodedata.normalize("NFC", text).translate(_DOUBLE_MARKS).translate(_ONE_KIND)
    # A single mark around words is a quotation mark; one inside a word is its apostrophe.
    text = re.sub(r"(?<![^\W_])'|'(?![^\W_])", " ", text)
    # Not seen on a page, such as a soft hyphen.
    seen = "".join(letter for letter in text if letter.isspace() or unicodedata.category(letter) not in ("Cc", "Cf"))
    # A space is left where a mark stood before a comma or a stop.
    return re.sub(r" (?=[.,;:!?])", "", " ".join(seen.casefold().split())).rstrip(". ")
