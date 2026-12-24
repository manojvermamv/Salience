"""Which errors speak to a person.

An error reaches a person in its own words only when it is marked as written for one. Every other error can hold an
address, a key or somebody's text, so a person reads one plain sentence, and the log gets its kind and place. An error
that nobody has thought of is one of these by itself.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from traceback import extract_tb


class ForAPerson(Exception):
    """An error of ours whose `str()` was written for a person, with nothing in it that others wrote."""


class Refused(ForAPerson, ValueError):
    """What was asked for makes no sense, or not now."""


class NotAllowed(ForAPerson, PermissionError):
    """Whoever asked may not do this, or it is switched off."""


def chain(error: BaseException) -> Iterator[BaseException]:
    """The error and what it came from, the outermost first."""
    seen: set[int] = set()
    cause: BaseException | None = error
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        yield cause
        cause = cause.__cause__ or (None if cause.__suppress_context__ else cause.__context__)


def ours(error: BaseException) -> ForAPerson | None:
    """What of an error, or of what it came from, was written for a person."""
    return next((one for one in chain(error) if isinstance(one, ForAPerson)), None)


def words_of(error: BaseException) -> str | None:
    """What may be told of an error in its own words, or None."""
    found = ours(error)
    return (str(found) or None) if found is not None else None


def kind_and_place(error: BaseException) -> str:
    """For the log: what kind of error it was and where it was raised, for each that led to it. Never its words."""
    return ", from ".join(f"{type(one).__name__} at {_place(one)}" for one in chain(error))


def _place(error: BaseException) -> str:
    frames = extract_tb(error.__traceback__)
    return f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "an unknown place"


def stopped(step: str, error: BaseException, logger: logging.Logger) -> str:
    """Log an error that is not for a person, and give the sentence for one. The time is the one of this computer, as in
    its log."""
    at = f"{datetime.now().astimezone():%H:%M}"
    logger.error("%s: the %s stopped with %s", at, step, kind_and_place(error))
    return f"The {step} stopped with an error. It is in the log at {at}."
