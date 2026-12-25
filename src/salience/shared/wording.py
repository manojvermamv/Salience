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
