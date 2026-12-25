"""The time, always in UTC."""

from datetime import UTC, datetime

from salience.told import Refused


def utcnow() -> datetime:
    return datetime.now(UTC)


def in_utc(moment: datetime) -> datetime:
    """The same moment in UTC, because hours added in a local time are wrong on days when the clocks change."""
    if moment.utcoffset() is None:
        raise Refused("A moment needs a time zone.")
    return moment.astimezone(UTC)
