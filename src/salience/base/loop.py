"""The parts of running social media around a video: what people say, what is planned when, and posting what is finished.

Everything is worked out from the records each time. What comes from outside is marked as such by whose it is.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from salience.base.contracts import GoalSpec, PlaceWish, timetable_of
from salience.base.ideas import Idea
from salience.base.posting import Posting
from salience.base.store import BaseStore
from salience.base.timetable import next_start
from salience.posting.ledger import Row
from salience.posting.talk import Reply, Talked, counted, waits
from salience.told import Refused

_MOST_STARTS = 200  # of one series that a calendar shows


# --- What people say


def reply_view(reply: Reply) -> dict[str, Any]:
    says = {
        "proposed": reply.reason or "It waits for your yes.",
        "approved": reply.reason or "It is sent in a moment.",
        "sending": "It is being sent.",
        "sent": "It is there.",
        "unknown": reply.reason or "",
        "refused": reply.reason or "It was not sent.",
        "dropped": reply.reason or "It was dropped.",
    }[reply.state]
    return {
        "reply_id": reply.reply_id,
        "text": reply.text,
        "state": reply.state,
        "says": says,
        "written_by": reply.written_by,
        "yes_by": reply.yes_by,
        "made_at": reply.made_at.isoformat(),
        "sent_at": reply.sent_at.isoformat() if reply.sent_at else None,
    }


def comment_view(posting: Posting, talked: Talked) -> dict[str, Any]:
    """`text` and `author` are somebody else's words."""
    comment, row = talked.heard.comment, talked.post
    return {
        "comment_id": talked.heard.heard_id,
        "state": talked.state,
        "author": comment.author,
        "text": comment.text,
        "written_at": comment.written_at.isoformat() if comment.written_at else None,
        "address": comment.address,
        "answers_another": comment.answers is not None,
        "post_id": row.row_id,
        "cycle_id": row.cycle_id,
        "post_title": row.post.title,
        "place_id": row.place_id,
        "place": posting.name(row.place_id),
        "set_aside_by": talked.heard.set_aside_by,
        "replies": [reply_view(reply) for reply in talked.replies],
    }


async def comments_view(posting: Posting, *, which: str, post_id: str | None, most: int) -> dict[str, Any]:
    """`which`: `new` waits for an answer, `waiting` has a reply that waits for a yes or a look, or `all`."""
    everything = await posting.talk.store.talked(post_id=post_id)
    found = [one for one in everything if which == "all" or (waits(one) if which == "waiting" else one.state == "new")]
    counts = counted(everything)
    trouble = await posting.talk.store.trouble()
    troubles = []
    for of, says in trouble.items():
        if post_id in (None, of):
            row = await posting.ledger.get(of)
            troubles.append(f"“{row.post.title}” on {posting.name(row.place_id)}: {says}")
    return {
        "says": _says(counts),
        **counts,
        "comments": [comment_view(posting, one) for one in found[:most]],
        "more": len(found) > most,
        "not_read": troubles,
    }


def _says(counts: dict[str, int]) -> str:
    new, waiting = counts["new"], counts["waiting"]
    first = f"{new} comment{'' if new == 1 else 's'} without an answer." if new else "No comment waits for an answer."
    return f"{first} {waiting} repl{'y needs' if waiting == 1 else 'ies need'} you." if waiting else first


async def talk_line(posting: Posting) -> tuple[dict[str, int], str]:
    """How many comments and replies wait, and the same in a sentence that is empty when none do."""
    counts = await posting.talk.store.counts()
    return counts, _says(counts) if any(counts.values()) else ""


# --- Ideas


def idea_view(idea: Idea) -> dict[str, Any]:
    return {
        "idea_id": idea.idea_id,
        "text": idea.text,
        "note": idea.note,
        "state": idea.state,
        "added_by": idea.added_by,
        "added_at": idea.added_at.isoformat(),
        "from_comment": idea.heard_id,
        "goal_id": idea.goal_id,
        "source": idea.source,
        "seen": idea.seen,
        "cycle_id": idea.cycle_id,
    }


async def only_channel(store: BaseStore) -> str | None:
    """The one channel that runs here, which gets what is added without naming one; None when there are none or more."""
    running = [goal.goal_id for goal in await store.goals_with_timetable() if goal.spec.channel and not goal.stopped]
    return running[0] if len(running) == 1 else None


# --- The calendar


async def calendar_view(
    store: BaseStore, posting: Posting | None, *, now: datetime, days: int, back: int, time_zone: str
) -> dict[str, Any]:
    """What went out in the last `back` days and what is to come in the next `days`, by day, and the days with nothing."""
    try:
        zone = ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise Refused(f"This computer does not know the time zone {time_zone}.") from None
    today = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    start, end = today - timedelta(days=back), today + timedelta(days=days)
    entries: list[tuple[datetime, dict[str, Any]]] = []
    if posting is not None:
        for row in await posting.records.between(start, end):
            entries.append(_post_entry(posting, row, now))
    for goal in await store.goals_with_timetable():
        timetable = timetable_of(goal.spec)
        if timetable is None or goal.stopped or goal.timetable_paused_reason is not None:
            continue
        # The runner writes the next start down in its first round, a moment after the series was ordered.
        at = goal.next_start_at or next_start(timetable, now, None)
        for _ in range(_MOST_STARTS):
            if at >= end:
                break
            places = [posting.name(wish.place_id) if posting else wish.place_id for wish in goal.spec.places]
            entries.append((at, {"kind": "start", "title": goal.spec.niche, "goal_id": goal.goal_id, "places": places}))
            at = next_start(timetable, at, at)
    entries.sort(key=lambda one: one[0])
    by_day = []
    for number in range(-back, days):
        day = (today + timedelta(days=number)).date()
        its = [{"at": at.astimezone(zone).isoformat(), **told} for at, told in entries if at.astimezone(zone).date() == day]
        by_day.append({"day": day.isoformat(), "entries": its})
    free = [one["day"] for one in by_day[back:] if not one["entries"]]
    return {
        "says": f"{len(free)} of the next {days} days have nothing planned." if free else f"Each of the next {days} days has something.",
        "time_zone": time_zone,
        "days": by_day,
        "free_days": free,
    }


def _post_entry(posting: Posting, row: Row, now: datetime) -> tuple[datetime, dict[str, Any]]:
    is_planned = row.state == "planned"
    at = (row.send_at if is_planned else row.live_at) or now
    return at, {
        "kind": "post" if is_planned else "posted",
        "title": row.post.title,
        "place": posting.name(row.place_id),
        "post_id": row.row_id,
        "cycle_id": row.cycle_id,
        "address": row.address,
    }


# --- Posting what is finished


def to_post(spec: GoalSpec, wishes: Sequence[PlaceWish]) -> GoalSpec:
    """The goal under which a finished video of another goal is posted: it makes nothing, costs nothing, and a person is
    asked before anything goes out."""
    return GoalSpec.model_validate(
        {
            **dict(spec), "channel": None, "places": tuple(wishes), "publish": None, "mode": "approval", "overrides": {},
            "every": None, "at": None, "time_zone": None, "month_limit_micros": None, "max_cycles": 1,
            "max_cycle_spend_micros": 0, "creative_budget_id": None,
        }
    )
