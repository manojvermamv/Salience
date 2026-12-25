"""Pieces of sentences that every part of the program says alike."""

from collections.abc import Sequence


def dollars(micros: int) -> str:
    """An exact amount: more than two digits are shown when cents alone would not be true."""
    whole, rest = divmod(micros, 1_000_000)
    digits = f"{rest:06d}".rstrip("0").ljust(2, "0")
    return f"${whole:,}.{digits}"


def listed(names: Sequence[str]) -> str:
    """At least one name: "a", "a and b", or "a, b and c"."""
    *others, last = names
    return f"{', '.join(others)} and {last}" if others else last


# A longer phrase stands before a shorter one that is in it.
_OF_A_TEXT = {
    "The plan of the video is ready": "The text is written and checked",
    "Planning the video": "Writing the text",
    "planning the video": "writing the text",
    "Making the video": "Writing the text",
    "making the video": "writing the text",
    "made the video": "wrote the text",
    "What is made already is kept: start it again, and it goes on where it was.": "Start it again.",
    "is planned again": "is checked again",
    "have it planned again": "have it checked again",
    "is planned now": "is written now",
    "the video tools": "a writer",
    "video": "text",
}


def of_a_text(sentence: str) -> str:
    """One of our own sentences about a video, as it is said of a text. Not for a sentence that quotes anything, since the
    words in it could be about videos themselves."""
    for old, new in _OF_A_TEXT.items():
        sentence = sentence.replace(old, new)
    return sentence
