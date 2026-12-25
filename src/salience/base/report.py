"""What happened in the last days, for the owner: what went out and how it does, what was learned, what comes next, and
what needs them. It is worked out from the records each time, and told once a week by itself."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from salience.base.channel import lessons
from salience.base.home import home_view
from salience.base.loop import calendar_view
from salience.base.runtime import BaseRuntime
from salience.posting.ledger import Row
from salience.posting.records import KeptChoice, KeptPlan, Reading
from salience.told import kind_and_place

logger = logging.getLogger("salience.base.report")

WEEK = timedelta(days=7)
_COMMENTS_EVERY = timedelta(hours=3)
_SHOWN = 100  # posts, newest first
_NUMBERS = ("views", "likes", "comments", "shares")  # the first of these that a place tells is the one that is said


async def report_view(runtime: BaseRuntime, *, days: int, time_zone: str = "UTC") -> dict[str, Any]:
    now, posting = runtime.panic.now(), runtime.posting
    home = await home_view(runtime, finished=0)
    # Its own days begin at midnight, and here only what is ahead counts.
    ahead = await calendar_view(runtime.store, posting, now=now, days=days, back=0, time_zone=time_zone)
    coming = [
        entry for day in ahead["days"] for entry in day["entries"]
        if entry["kind"] != "posted" and datetime.fromisoformat(entry["at"]) >= now
    ]
    posts: list[dict[str, Any]] = []
    learned: list[dict[str, Any]] = []
    if posting is not None:
        rows = [row for row in await posting.records.between(now - timedelta(days=days), now) if row.state == "live"]
        rows.sort(key=lambda row: row.live_at or now, reverse=True)
        standings: dict[str, float] = {}
        for goal_id in dict.fromkeys(row.goal_id for row in rows):
            goal, plans = await runtime.store.get_goal(goal_id), await posting.records.plans(goal_id)
            kept: list[KeptPlan | KeptChoice] = [*plans, *await posting.records.choices(goal_id)]
            standings |= {one.post_id: one.standing for one in kept if one.post_id and one.standing is not None}
            says = [one.says for one in lessons(goal.spec, plans)]
            if says:
                learned.append({"goal_id": goal_id, "title": goal.spec.niche, "says": says})
        for row in rows[:_SHOWN]:
            posts.append(_post(row, posting.name(row.place_id), await posting.records.readings(row.row_id), standings))
        count = len(rows)
    else:
        count = 0
    view = {
        "days": days, "posts": posts, "learned": learned, "coming": coming, "needs_you": home["needs_you"],
        "comments": home["talk"], "trouble": home["trouble"],
    }
    return {"says": _says(view, count), **view}


def _post(row: Row, place: str, readings: Sequence[Reading], standings: dict[str, float]) -> dict[str, Any]:
    newest = next((one for one in reversed(readings) if one.numbers is not None), None)
    numbers = newest.numbers if newest is not None else None
    return {
        "post_id": row.row_id,
        "cycle_id": row.cycle_id,
        "goal_id": row.goal_id,
        "title": row.post.title,
        "kind": row.post.called,
        "place": place,
        "address": row.address,
        "at": row.live_at.isoformat() if row.live_at is not None else None,
        "numbers": None
        if numbers is None
        else numbers.model_dump(mode="json", exclude={"read_at", "counted_until"}, exclude_none=True),
        "numbers_at_hours": newest.age_hours if newest is not None else None,
        "times_the_usual": standings.get(row.row_id),
    }


def _says(view: dict[str, Any], count: int) -> str:
    days = "day" if view["days"] == 1 else f"{view['days']} days"
    told = [f"In the last {days} {_count(count, 'post')} went out."]
    judged = [one for one in view["posts"] if one["times_the_usual"] is not None]
    if judged:
        best = max(judged, key=lambda one: float(one["times_the_usual"]))
        told.append(f"“{best['title']}” on {best['place']} did best, at {best['times_the_usual']:.1f} times the usual.")
    else:
        counted = [(name, one) for name in _NUMBERS for one in view["posts"] if (one["numbers"] or {}).get(name)]
        if counted:
            name = counted[0][0]
            best = max((one for its, one in counted if its == name), key=lambda one: int(one["numbers"][name]))
            told.append(f"“{best['title']}” on {best['place']} has the most {name}: {best['numbers'][name]:,}.")
    told.append(f"{_count(len(view['coming']), 'thing').capitalize()} {'is' if len(view['coming']) == 1 else 'are'} planned.")
    waits = len(view["needs_you"])
    told.append(f"{_count(waits, 'thing').capitalize()} {'needs' if waits == 1 else 'need'} you." if waits else "Nothing needs you.")
    new = view["comments"]["new"] if view["comments"] else 0
    if new:
        told.append(f"{_count(new, 'comment').capitalize()} {'waits' if new == 1 else 'wait'} for an answer.")
    return " ".join(told)


def _count(count: int, thing: str) -> str:
    return f"{count or 'no'} {thing}{'' if count == 1 else 's'}"


async def tell_what_is_due(runtime: BaseRuntime) -> int:
    """Tell the owner once a week how it goes, and of new comments a few times a day at most. Gives how many were told."""
    return await _tell_the_week(runtime) + await _tell_of_comments(runtime)


async def tell_forever(runtime: BaseRuntime, interval_seconds: float = 300.0) -> None:
    """Looks every few minutes whether there is something to tell. It works beside the base's own loop."""
    while True:
        try:
            await tell_what_is_due(runtime)
        except Exception as error:
            logger.error("Telling the owner how it goes failed: %s", kind_and_place(error))
        await asyncio.sleep(interval_seconds)


async def _tell_the_week(runtime: BaseRuntime) -> int:
    """Also when nothing went out, as long as something is meant to: a channel that waits for its owner is not silent."""
    now, store = runtime.panic.now(), runtime.store
    before = await store.last_notification("report")
    since = before.created_at if before is not None else await store.told_since()
    if since is None or now - since < WEEK:
        return 0  # the first comes when there was a week to tell of
    view = await report_view(runtime, days=WEEK.days)
    goal_ids = [goal.goal_id for goal in await store.goals_with_timetable() if not goal.stopped]
    goal_ids += [one["goal_id"] for one in (*view["posts"], *view["needs_you"])]
    if not goal_ids:
        return 0
    workspace_id = (await store.get_goal(goal_ids[0])).spec.workspace_id
    says = f"{view['says']} `content base report` tells more."
    return int(await store.tell_once(workspace_id, "report", says, now - WEEK))


async def _tell_of_comments(runtime: BaseRuntime) -> int:
    now, posting, store = runtime.panic.now(), runtime.posting, runtime.store
    if posting is None or not (await posting.talk.store.counts())["new"]:
        return 0
    before = await store.last_notification("comments")
    if before is not None and now - before.created_at < _COMMENTS_EVERY:
        return 0
    new = [one for one in await posting.talk.store.talked() if one.state == "new"]
    unheard = [one for one in new if before is None or one.heard.seen_at > before.created_at]
    if not unheard:
        return 0
    workspace_id = (await store.get_goal(unheard[0].post.goal_id)).spec.workspace_id
    says = f"{_count(len(new), 'comment').capitalize()} {'waits' if len(new) == 1 else 'wait'} for an answer. `content base comments` shows them."
    return int(await store.tell_once(workspace_id, "comments", says, now - _COMMENTS_EVERY))
