"""Posts and places as a person reads them."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any, get_args

from salience.base.channel import lessons as of_a_channel
from salience.base.choices import lessons, tries
from salience.base.contracts import Goal, PlaceWish
from salience.base.post_words import CyclePosts, became, doing, in_a_sentence, so_far
from salience.base.posting import Posting, seen_by
from salience.posting import kinds
from salience.posting.contracts import Place, PlaceBroken, Post
from salience.posting.learning import Opening
from salience.posting.ledger import Row
from salience.posting.readings import left_out_ages
from salience.posting.records import KeptChoice, KeptPlan, Reading
from salience.shared.wording import listed

_CHECK_SECONDS = 20.0


async def places_view(posting: Posting) -> list[dict[str, Any]]:
    """Every place of this installation, as whom it posts, and why one cannot be used now. Asking is free."""
    return list(await asyncio.gather(*(_place(posting, place) for place in posting.places.values())))


async def _place(posting: Posting, place: Place) -> dict[str, Any]:
    card = place.card
    account, why_not = None, None
    try:
        usable = await posting.asking.ask(place.card, place.check, _CHECK_SECONDS)
        account, why_not = usable.account, usable.problem
    except PlaceBroken as broken:
        why_not = str(broken)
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
        "takes_text": card.takes_text,
        "takes_video": card.takes_video,
        "takes_threads": card.takes_threads,
        "takes_slides": card.takes_slides,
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
    text = kinds.reads_as(place, row.post) if place is not None else row.post.text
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
        "kind": row.post.called,
        "video_sha256": row.post.video_sha256 if isinstance(row.post, Post) else None,
        "state": row.state,
        "sentence": (f"{row.reason}{so_far(row)}" if row.reason else doing(posts, row))
        if going_on or row.held
        else became(posts, row),
        "address": row.address,
        "meant_for": row.post.who_can_see,
        "who_can_see": row.who_can_see,
        "again": row.again,
        "send_at": _iso(row.send_at),
        "sent_at": _iso(row.sent_at),
        "live_at": _iso(row.live_at),
        "numbers": [_reading(reading) for reading in readings],
        "numbers_note": _left_out(row) if place is None or place.card.gives_numbers else None,
    }


def _left_out(row: Row) -> str | None:
    """Which numbers are not read because the post was found late; None when all are."""
    ages = [f"{hours} hours" if hours < 100 else f"{hours // 24} days" for hours in left_out_ages(row)]
    if not ages:
        return None
    late = listed(["1 hour" if age == "1 hours" else age for age in ages])
    return f"It is not known closely enough since when this post is there, so its numbers at {late} are not read."


def learned_view(
    posting: Posting, goal: Goal, history: list[KeptChoice], openings: tuple[Opening, ...] | None,
    plans: Sequence[KeptPlan] = (),
) -> dict[str, Any]:
    """`openings` are those that the writer can be asked for, or None when nobody has said lately. Then it is taken to be
    as it was for the last video."""
    if openings is None:
        openings = get_args(Opening) if not history or history[-1].opening is not None else ()
    channel = goal.spec.channel
    about = tries(goal.spec, openings) if channel is None or "video" in channel.forms else ()
    judge = next(
        (wish for wish in goal.spec.places if (place := posting.places.get(wish.place_id)) and place.card.judged_by), None
    )
    return {
        "note": _what_counts(posting, goal, judge, bool(about) or channel is not None),
        "lessons": [
            {"kind": one.kind, "winner": one.winner, "says": one.says}
            for one in (*of_a_channel(goal.spec, plans), *(lessons(history, about=about, can_open=openings) if about else ()))
        ],
        "plans": [
            {
                "number": one.number,
                "cycle_id": one.cycle_id,
                **asdict(one.plan),
                "made_at": _iso(one.made_at),
                "made": one.made,
                "on_time": one.on_time,
                "post_id": one.post_id,
                "times_the_usual": one.standing,
                "known_since": _iso(one.standing_at),
            }
            for one in plans
        ],
        "choices": [
            {
                "number": one.number,
                "cycle_id": one.cycle_id,
                "opening": one.opening,
                "pace": one.pace,
                "why": one.why,
                "made_at": _iso(one.made_at),
                "post_id": one.post_id,
                "times_the_usual": one.standing,
                "known_since": _iso(one.standing_at),
            }
            for one in history
        ],
    }


def _what_counts(posting: Posting, goal: Goal, judge: PlaceWish | None, tries_something: bool) -> str:
    """What a video is judged by, or why there is nothing to learn from."""
    if not tries_something:
        return "This goal tries nothing: it posts nowhere, or what could be tried is fixed."
    if judge is None:
        return "None of this goal's places gives a number that is fair to compare, so nothing can be learned."
    place = posting.places[judge.place_id]
    name = in_a_sentence(place.card.name)
    number = {"views": "views", "watched_share": "how much of it is watched", "likes": "likes"}[
        place.card.judged_by or "views"
    ]
    if seen_by(judge, place) == "only_me":
        return f"Only you can see this goal's posts on {name}, so there is nothing to learn from yet."
    what = "post" if goal.spec.channel is not None else "video"
    return f"Each {what} is judged by its {number} on {name} 3 days after it was posted, against the goal's last 10 there."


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
