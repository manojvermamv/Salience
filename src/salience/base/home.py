"""Everything at a glance, for whoever opens the page or asks as an agent: what needs a person, what is being made,
what is planned, and what is done. It is worked out from the records each time and keeps nothing."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from salience.base.channel import for_cycle
from salience.base.contracts import TERMINAL_STATES, Approval, Cycle, Goal
from salience.base.cycle_words import waiting_sentence
from salience.base.loop import talk_line
from salience.base.plain import without_commands
from salience.base.post_view import post_view
from salience.base.runtime import BaseRuntime
from salience.base.store import SeenCycle, paused_by_somebody, timetable_says
from salience.posting.ledger import Row
from salience.studio.board import ToolsUnavailable
from salience.told import kind_and_place

logger = logging.getLogger("salience.base.home")

NO_TOOLS = "This installation has no tools to make videos."

Item = dict[str, Any]


@dataclass
class _Home:
    needs_you: list[Item] = field(default_factory=list[Item])
    now: list[Item] = field(default_factory=list[Item])
    planned: list[Item] = field(default_factory=list[Item])
    done: list[Item] = field(default_factory=list[Item])


async def home_view(runtime: BaseRuntime, *, finished: int) -> dict[str, Any]:
    now = runtime.panic.now()
    seen = await runtime.store.see_cycles(finished + 1)
    pending = {one.approval_id: one for one in await runtime.store.list_approvals("pending")}
    home, over = _Home(), 0
    for one in seen:
        is_over = one.cycle.state in TERMINAL_STATES
        over += is_over
        if not is_over or over <= finished:
            await _place(runtime, home, one, pending, now)
    for goal in await runtime.store.goals_with_timetable():
        (home.needs_you if _asks(goal) else home.planned).append(_timetable(goal))
    talk, talk_says = await _talk(runtime)
    # What ends first comes first, and then what has waited longest.
    home.needs_you.sort(key=lambda item: (item.get("ends_at") or "9", item.get("since") or ""))
    home.planned.sort(key=lambda item: item["at"] or "9")
    return {
        "needs_you": home.needs_you,
        "now": home.now,
        "planned": home.planned,
        "done": home.done,
        "more_done": over > finished,
        "trouble": await _trouble(runtime),
        "talk": talk,
        "says": " ".join(filter(None, [_says(len(home.needs_you), sum(not one["is_text"] for one in home.now), sum(one["is_text"] for one in home.now)), talk_says])),
        "now_at": now.isoformat(),
    }


async def _place(
    runtime: BaseRuntime, home: _Home, seen: SeenCycle, pending: dict[str, Approval], now: datetime
) -> None:
    """Put one cycle, and each of its posts that is on its way, where it belongs."""
    cycle, goal = seen.cycle, for_cycle(seen.goal, seen.cycle)
    posts = await posts_of(runtime, goal, cycle)
    item: Item = {
        "title": await _title(runtime, seen),
        "cycle_id": cycle.cycle_id,
        "goal_id": cycle.goal_id,
        "production_id": cycle.data.get("production_id"),
        "is_text": goal.spec.text is not None or "words" in cycle.data,
        "since": seen.started_at.isoformat(),
    }
    unknown = [post for post in posts if post["state"] == "unknown"]
    home.needs_you += [_of_post(item, post) for post in unknown]
    waiting = pending.get(cycle.pending_approval_id or "") if cycle.state == "waiting" else None
    sentence = await runtime.panic.doing(goal, cycle, pending, now)
    if waiting is not None and waiting.approver_kind == "person":
        home.needs_you.append(
            item
            | {
                "kind": "request",
                "says": waiting_sentence(waiting),
                "approval_id": waiting.approval_id,
                "gate": waiting.gate,
                "ends_at": waiting.expires_at.isoformat(),
            }
        )
    elif cycle.state == "held" and cycle.hold_cause != "passing":
        if not unknown:
            reason = without_commands(cycle.data.get("held_reason") or "") or "It cannot go on by itself."
            home.needs_you.append(item | {"kind": "held", "says": reason, "cause": cycle.hold_cause or "needs_owner"})
    elif cycle.state in TERMINAL_STATES:
        if sentence is not None:  # it was stopped, and its run has not said yet that it has
            home.now.append(item | {"says": without_commands(sentence), "is_stopping": True, "preview_sha256": None})
        home.done.append(
            item
            | {
                "says": without_commands(seen.last_said),
                "state": cycle.state,
                "at": seen.moved_at.isoformat(),
                "video_sha256": cycle.data.get("video_sha256"),
                "picture_sha256": cycle.data.get("picture_sha256"),
                "posts": posts,
            }
        )
    else:
        planned = [post for post in posts if post["state"] == "planned" and post["send_at"] is not None]
        home.planned += [_of_post(item, post) for post in planned]
        if len(planned) < len(posts) or not posts:
            preview = await _preview(runtime, cycle)
            home.now.append(
                item | {"says": without_commands(sentence or ""), "is_stopping": False, "preview_sha256": preview}
            )


def _of_post(item: Item, post: Item) -> Item:
    return item | {
        "kind": "post",
        "title": post["title"] or item["title"],
        "says": without_commands(post["sentence"]),
        "post_id": post["post_id"],
        "place": post["place"],
        "sent_at": post["sent_at"],
        "at": post["send_at"],
    }


async def posts_of(runtime: BaseRuntime, goal: Goal, cycle: Cycle) -> list[Item]:
    """Where a cycle's video is posted or is going to be, with what can be told about each post."""
    if runtime.posting is None or "post_ids" not in cycle.data:
        return []
    goal = for_cycle(goal, cycle)
    try:
        rows: list[Row] = await runtime.posting.ledger.of_cycle(cycle.cycle_id)
        shown = [post_view(runtime.posting, goal, row, []) for row in rows]
    except Exception as error:
        logger.error("Reading the posts of cycle %s failed: %s", cycle.cycle_id, kind_and_place(error))
        return []
    return [
        {name: post[name] for name in ("post_id", "place", "title", "state", "sentence", "address", "send_at", "sent_at")}
        for post in shown
    ]


async def _preview(runtime: BaseRuntime, cycle: Cycle) -> str | None:
    """The video as far as it is, which nobody has checked yet."""
    production_id = cycle.data.get("production_id")
    if runtime.studio is None or production_id is None:
        return None
    try:
        return await runtime.studio.videos.preview(production_id)
    except Exception as error:
        logger.error("Reading the preview of cycle %s failed: %s", cycle.cycle_id, kind_and_place(error))
        return None


async def _title(runtime: BaseRuntime, seen: SeenCycle) -> str:
    """The video's headline, or what it is about while it has none."""
    production_id = seen.cycle.data.get("production_id")
    if runtime.studio is not None and production_id is not None:
        try:
            return (await runtime.studio.videos.get(production_id)).headline or for_cycle(seen.goal, seen.cycle).spec.niche
        except Exception as error:
            # One video that cannot be read hides nothing else.
            logger.error("Reading the video of cycle %s failed: %s", seen.cycle.cycle_id, kind_and_place(error))
    return for_cycle(seen.goal, seen.cycle).spec.niche


def _asks(goal: Goal) -> bool:
    """Whether a timetable was paused by the program, and not by the owner or an agent."""
    reason = goal.timetable_paused_reason
    return not goal.stopped and reason is not None and not paused_by_somebody(reason)


def _timetable(goal: Goal) -> Item:
    reason = goal.timetable_paused_reason
    return {
        "kind": "timetable",
        "title": goal.spec.niche,
        "goal_id": goal.goal_id,
        "says": without_commands(reason) if reason and _asks(goal) else timetable_says(goal.spec),
        "at": goal.next_start_at.isoformat() if goal.next_start_at else None,
        "every": goal.spec.every,
        "time": goal.spec.at,
        "time_zone": goal.spec.time_zone,
        "is_paused": reason is not None,
        "is_stopped": goal.stopped,
    }


async def _trouble(runtime: BaseRuntime) -> list[str]:
    """What keeps every video from being made just now, as sentences."""
    if runtime.studio is None:
        return [NO_TOOLS]
    try:
        await runtime.studio.tools.states()
    except ToolsUnavailable:
        return ["The worker has not said which tools it has. Look whether it is running."]
    return []


async def _talk(runtime: BaseRuntime) -> tuple[dict[str, int], str]:
    """How many comments and replies wait for somebody."""
    if runtime.posting is None:
        return {"new": 0, "waiting": 0}, ""
    try:
        return await talk_line(runtime.posting)
    except Exception as error:
        logger.error("Reading the comments failed: %s", kind_and_place(error))
        return {"new": 0, "waiting": 0}, "The comments could not be read."


def _says(needs: int, videos: int, texts: int) -> str:
    asks = f"{needs} thing{' needs' if needs == 1 else 's need'} you. " if needs else ""
    making = f"{videos} video{' is' if videos == 1 else 's are'} being made." if videos else "Nothing is being made."
    posting = f" {texts} text{' is' if texts == 1 else 's are'} being written or posted." if texts else ""
    return f"{asks}{making}{posting}"
