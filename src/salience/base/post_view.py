"""Posts and places as a person reads them."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from salience.base.contracts import Goal
from salience.base.post_words import CyclePosts, became, doing
from salience.base.posting import Posting
from salience.posting.contracts import Place, PlaceBroken
from salience.posting.ledger import Row
from salience.posting.records import Reading

_CHECK_SECONDS = 20.0


async def places_view(posting: Posting) -> list[dict[str, Any]]:
    """Every place of this installation, as whom it posts, and why one cannot be used now. Asking is free."""
    return list(await asyncio.gather(*(_place(place) for place in posting.places.values())))


async def _place(place: Place) -> dict[str, Any]:
    card = place.card
    account, why_not = None, None
    try:
        async with asyncio.timeout(_CHECK_SECONDS):
            usable = await place.check()
        account, why_not = usable.account, usable.problem
    except PlaceBroken as broken:
        why_not = str(broken)
    except TimeoutError:
        why_not = f"{card.name} did not answer in time."
    except Exception:
        why_not = f"{card.name} could not be checked because of a fault in this system."
    return {
        "place_id": card.place_id,
        "name": card.name,
        "outside": card.outside,
        "account": account,
        "works": why_not is None,
        "why_not": why_not,
        "can_take_down": card.can_take_down,
        "judged_by": card.judged_by,
        "limits": [
            {
                "name": limit.name,
                "value": list(limit.value) if isinstance(limit.value, tuple) else limit.value,
                "source_url": limit.source_url,
                "checked_on": limit.checked_on.isoformat(),
            }
            for limit in card.limits
        ],
    }


def post_view(posting: Posting, goal: Goal, row: Row, readings: list[Reading]) -> dict[str, Any]:
    """`sent_at` is what an answer about an unknown post has to name, so that a late one changes nothing."""
    zones = {wish.place_id: wish.time_zone for wish in goal.spec.places if wish.time_zone}
    posts = CyclePosts((row,), {row.place_id: posting.name(row.place_id)}, zones)
    going_on = row.state in ("planned", "sending", "delivered", "removing", "unknown") and not row.held
    place = posting.places.get(row.place_id)
    text = place.shown(row.post).text if place is not None else row.post.text
    return {
        "post_id": row.row_id,
        "goal_id": row.goal_id,
        "cycle_id": row.cycle_id,
        "place_id": row.place_id,
        "place": posting.name(row.place_id),
        "account": row.account,
        "title": row.post.title,
        "text": text,
        "made_with_ai": row.post.made_with_ai,
        "video_sha256": row.post.video_sha256,
        "state": row.state,
        "sentence": (row.reason or doing(posts, row)) if going_on or row.held else became(posts, row),
        "address": row.address,
        "meant_for": row.post.who_can_see,
        "who_can_see": row.who_can_see,
        "again": row.again,
        "send_at": _iso(row.send_at),
        "sent_at": _iso(row.sent_at),
        "live_at": _iso(row.live_at),
        "numbers": [_reading(reading) for reading in readings],
    }


def _reading(reading: Reading) -> dict[str, Any]:
    """Numbers that a place does not say are left out, and never shown as zero."""
    numbers = reading.numbers
    return {
        "age_hours": reading.age_hours,
        "read_at": _iso(reading.read_at),
        "counted_until": _iso(numbers.counted_until) if numbers is not None else None,
        "numbers": None
        if numbers is None
        else numbers.model_dump(mode="json", exclude={"read_at", "counted_until"}, exclude_none=True),
        "failed_tries": reading.failures,
    }




def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None
