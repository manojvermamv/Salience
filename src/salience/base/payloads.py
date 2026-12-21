"""Shared payload types for the base contract."""

from typing import Any, NotRequired, TypedDict


class ClaimView(TypedDict):
    """A claim awaiting review, with its evidence counts."""

    claim_id: str
    text: str
    supporting: int
    contradicting: int
    previously_reviewed_by: NotRequired[str | None]


class VerifiedClaim(TypedDict):
    """A verified claim and who reviewed it, if known."""

    claim_id: str
    text: str
    reviewed_by: str | None


CycleData = dict[str, Any]
Subject = dict[str, Any]
Detail = dict[str, Any]
