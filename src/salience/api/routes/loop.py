"""Running social media around the videos: comments and answers, ideas, the calendar, and posting what is finished."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from salience.api.routes.base import (
    _advance_saved,
    _check_goal,
    _cycle_view,
    _errors,
    _goal_view,
    _id,
    _runtime,
    actor,
    owner_in_person,
    owner_only,
)
from salience.api.routes.home import (
    ANSWER_WITHIN_SECONDS,
    StartTextRequest,
    StartVideoRequest,
    one_place_for_all,
    order_text,
    order_video,
)
from salience.api.routes.posts import _after, _posting, _require, _view
from salience.base.channel import for_cycle
from salience.base.contracts import Actor, GoalSpec, PlaceWish, check_times
from salience.base.ideas import IdeaState
from salience.base.loop import calendar_view, comment_view, comments_view, idea_view, only_channel, reply_view, to_post
from salience.base.payloads import WordsOrder
from salience.base.post_words import in_a_sentence
from salience.base.posting import words_of
from salience.posting.contracts import MOST_PARTS
from salience.posting.ledger import ACTIVE
from salience.posting.letters import unseen
from salience.told import Conflict, Refused

router = APIRouter(prefix="/v1/base", tags=["base"])

_LONGEST_PART = 10_000
NOT_FINISHED = "This video is not finished, so it cannot be posted yet."
NOT_WRITTEN_HERE = "Only a finished text that was written here can go to one more place like this. Order other words anew."


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReplyRequest(_Body):
    text: str = Field(max_length=20_000)


class SetAsideRequest(_Body):
    needs_no_answer: bool = True


class IdeaRequest(_Body):
    text: str = Field(max_length=2000)
    note: str = Field(default="", max_length=5000)
    from_comment: str | None = None
    channel: str | None = None  # the id of its goal. Left out, it is for the only one that runs here, if there is one


class MakeRequest(_Body):
    """How the video of an idea is made: all that a new video can be told but what it is about. Or its text."""

    as_text: bool = False  # a post or a thread instead of a video
    posts: int = 1  # of a text, at most
    seconds: int = 30
    ask_first: bool = False
    post_to: str | None = None
    post_at: str | None = None
    time_zone: str | None = None


class WordsRequest(_Body):
    """A post without a video. Several parts are a thread: each hangs under the one before."""

    parts: list[str] = Field(min_length=1, max_length=MOST_PARTS)
    places: list[PlaceWish] = Field(min_length=1, max_length=20)
    language: str = Field(default="en", min_length=2, max_length=35)
    made_with_ai: bool = False  # what an agent writes always is


class MoveRequest(_Body):
    send_at: AwareDatetime | None  # null: at once


# --- Posts


@router.get("/posts")
@_errors
async def newest_posts(
    request: Request, most: Annotated[int, Query(ge=1, le=200)] = 20, _: Actor = Depends(actor)
) -> list[dict[str, Any]]:
    """The newest posts of all goals, each with its numbers."""
    if _runtime(request).posting is None:
        return []
    return [await _view(request, row) for row in await _posting(request).records.newest(most)]


@router.post("/posts/{post_id}/move")
@_errors
async def move_post(
    post_id: str, body: MoveRequest, request: Request, who: Actor = Depends(owner_in_person)
) -> dict[str, Any]:
    """Give a planned post another time. What is posted stays exactly what the yes was for."""
    posting = _posting(request)
    row = await posting.ledger.get(_id(post_id))
    _require(row, ("planned",), {})
    if await posting.sender.move(row.row_id, body.send_at, by=who.label) is None:
        raise Conflict("This post is being sent already.")
    return await _after(request, row)


@router.post("/cycles/{cycle_id}/post", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def post_finished(
    cycle_id: str, wish: PlaceWish, request: Request, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """Post a finished video, or a text that was written here, to one more place. A person is asked first, with exactly
    what would be posted."""
    runtime, posting = _runtime(request), _posting(request)
    cycle = await runtime.store.get_cycle(_id(cycle_id))
    words, is_done = cycle.data.get("words"), cycle.state in ("completed", "ended_at_ceiling")
    made = cycle.data.get("video_sha256") if words is None else words_of(words, "only_me").content_sha256
    if not is_done or made is None or "production_id" not in cycle.data:
        raise Conflict(NOT_FINISHED if words is None else NOT_WRITTEN_HERE)
    if any(row.post.content_sha256 == made and row.state in ACTIVE for row in await posting.ledger.there_in(wish.place_id)):
        what = "video" if words is None else "text"
        raise Conflict(f"This {what} is on {in_a_sentence(posting.name(wish.place_id))} already, or on its way there.")
    spec = to_post(for_cycle(await runtime.store.get_goal(cycle.goal_id), cycle).spec, [wish])
    why_not = posting.why_not_words(words, [wish]) if words is not None else None
    if why_not is not None:
        raise Refused(why_not)
    _check_goal(runtime, spec)
    goal = await runtime.store.create_goal(spec, who=who.label)
    new = await runtime.orchestrator.post_finished(cycle, goal.goal_id, who)
    new = await _advance_saved(runtime, new.cycle_id) or new
    return {"goal": _goal_view(goal), "cycle": await _cycle_view(runtime, new)}


@router.post("/words", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def post_words(body: WordsRequest, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Post a text, or a thread, to one or more places. A person is asked first, with exactly what would be posted."""
    runtime, posting = _runtime(request), _posting(request)
    parts = [part.replace("\r\n", "\n").strip() for part in body.parts]
    if not all(parts):
        raise Refused("Every part of a post needs words.")
    for at, part in enumerate(parts, 1):
        letter = unseen(part)
        if letter is not None:
            which = f"Part {at}" if len(parts) > 1 else "The text"
            raise Refused(f"{which} has a character that a reader cannot see ({letter}). Leave it out.")
    if any(len(part) > _LONGEST_PART for part in parts):
        raise Refused(f"A part can have {_LONGEST_PART:,} characters at most.")
    order = WordsOrder(
        parts=parts, language=body.language, made_with_ai=body.made_with_ai or not who.is_person, written_by=who.label
    )
    why_not = posting.why_not_words(order, body.places)
    if why_not is not None:
        raise Refused(why_not)
    words = words_of(order, "only_me")
    for wish in body.places:
        there = await posting.ledger.there_in(wish.place_id)
        if any(row.post.content_sha256 == words.content_sha256 and row.state in ACTIVE for row in there):
            raise Conflict(f"These words are on {in_a_sentence(posting.name(wish.place_id))} already, or on their way there.")
    workspace_id, program_id = await one_place_for_all(request)
    spec = GoalSpec(
        workspace_id=workspace_id, content_program_id=program_id, niche=words.title, mode="approval",
        approval_ttl_seconds=ANSWER_WITHIN_SECONDS, places=tuple(body.places), max_cycles=1,
    )
    check_times(spec)
    goal = await runtime.store.create_goal(spec, who=who.label)
    new = await runtime.orchestrator.post_text(goal.goal_id, order, who)
    new = await _advance_saved(runtime, new.cycle_id) or new
    return {"goal": _goal_view(goal), "cycle": await _cycle_view(runtime, new)}


# --- What people say


@router.get("/comments")
@_errors
async def list_comments(
    request: Request,
    which: Literal["new", "waiting", "all"] = "new",
    post_id: str | None = None,
    most: Annotated[int, Query(ge=1, le=200)] = 20,
    _: Actor = Depends(actor),
) -> dict[str, Any]:
    """What others wrote under the posts, newest first. `new` has no answer yet; `waiting` has a reply that needs you."""
    return await comments_view(
        _posting(request), which=which, post_id=_id(post_id) if post_id is not None else None, most=most
    )


@router.post("/posts/{post_id}/read-comments")
@_errors
async def read_comments(post_id: str, request: Request, _: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Look under one post now, without waiting for the next time that it is looked at."""
    posting = _posting(request)
    row = await posting.ledger.get(_id(post_id))
    _require(row, ("live",), {})
    why_not = await posting.talk.read(row)
    if why_not is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, why_not)
    return await comments_view(posting, which="all", post_id=row.row_id, most=200)


async def _comment(request: Request, comment_id: str) -> dict[str, Any]:
    posting = _posting(request)
    (talked,) = await posting.talk.store.talked(heard_id=_id(comment_id))
    return comment_view(posting, talked)


@router.post("/comments/{comment_id}/reply", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def reply(
    comment_id: str, body: ReplyRequest, request: Request, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """Answer a comment. The owner's own words are sent. An agent's words wait for the owner, unless replies were allowed
    ahead of time."""
    talk = _posting(request).talk
    await talk.write(_id(comment_id), body.text, who=who.label, is_person=who.is_person)
    return await _comment(request, comment_id)


@router.post("/comments/{comment_id}/set-aside")
@_errors
async def set_aside(
    comment_id: str, body: SetAsideRequest, request: Request, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """Say that a comment needs no answer, or that it does after all."""
    await _posting(request).talk.store.set_aside(_id(comment_id), who.label if body.needs_no_answer else None)
    return await _comment(request, comment_id)


@router.post("/replies/{reply_id}/yes")
@_errors
async def say_yes(reply_id: str, request: Request, who: Actor = Depends(owner_in_person)) -> dict[str, Any]:
    """The owner's yes to a reply exactly as it is written."""
    return reply_view(await _posting(request).talk.say_yes(_id(reply_id), who=who.label))


@router.post("/replies/{reply_id}/drop")
@_errors
async def drop_reply(reply_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Do not send a reply. One that may be there already is given up only by the owner in person."""
    return reply_view(await _posting(request).talk.drop(_id(reply_id), is_person=who.is_person))


@router.post("/replies/{reply_id}/again")
@_errors
async def send_reply_again(reply_id: str, request: Request, who: Actor = Depends(owner_in_person)) -> dict[str, Any]:
    """Send a refused reply once more, or a lost one after a person has looked that it is not there."""
    return reply_view(await _posting(request).talk.send_again(_id(reply_id), who=who.label))


# --- Ideas


@router.get("/ideas")
@_errors
async def list_ideas(
    request: Request, state: IdeaState | None = "open", channel: str | None = None, _: Actor = Depends(actor)
) -> list[dict[str, Any]]:
    """Newest first; with `channel`, the id of its goal, only what that one may take up."""
    goal_id = _id(channel) if channel is not None else None
    return [idea_view(idea) for idea in await _runtime(request).ideas.all(state, goal_id=goal_id)]


@router.post("/ideas", status_code=status.HTTP_201_CREATED)
@_errors
async def add_idea(body: IdeaRequest, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Keep an idea, also one that came from a comment. A channel takes up what it is given before all that it finds."""
    runtime, comment = _runtime(request), None
    if body.from_comment is not None:
        comment = (await _comment(request, body.from_comment))["comment_id"]
    if body.channel is None:
        goal_id = await only_channel(runtime.store)
    else:
        goal_id = (await runtime.store.get_goal(_id(body.channel))).goal_id
        if (await runtime.store.get_goal(goal_id)).spec.channel is None:
            raise Refused("This goal has one topic of its own, and takes no ideas.")
    return idea_view(
        await runtime.ideas.add(body.text, note=body.note, heard_id=comment, who=who.label, goal_id=goal_id)
    )


@router.post("/ideas/{idea_id}/make", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def make_idea(
    idea_id: str, body: MakeRequest, request: Request, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """Start a video of an idea, or a text. It is the same order as any from a few words."""
    ideas = _runtime(request).ideas
    idea = await ideas.claim(_id(idea_id))
    try:
        if body.as_text:
            wish = PlaceWish(place_id=body.post_to, at=body.post_at, time_zone=body.time_zone) if body.post_to else None
            order = StartTextRequest(
                about=idea.text, posts=body.posts, ask_first=body.ask_first, places=[wish] if wish else []
            )
            started = await order_text(request, order, who)
        else:
            given = body.model_dump(exclude={"as_text", "posts"})
            started = await order_video(request, StartVideoRequest(about=idea.text, **given), who)
    except Exception:
        await ideas.settle(idea.idea_id, "open")
        raise
    idea = await ideas.settle(idea.idea_id, "used", started["cycle"]["cycle_id"])
    return {"idea": idea_view(idea), **started}


@router.post("/ideas/{idea_id}/drop")
@_errors
async def drop_idea(idea_id: str, request: Request, _: Actor = Depends(owner_only)) -> dict[str, Any]:
    return idea_view(await _runtime(request).ideas.settle(_id(idea_id), "dropped"))


# --- The calendar


@router.get("/calendar")
@_errors
async def calendar(
    request: Request,
    days: Annotated[int, Query(ge=1, le=60)] = 14,
    back: Annotated[int, Query(ge=0, le=60)] = 7,
    time_zone: Annotated[str, Query(max_length=100)] = "UTC",
    _: Actor = Depends(actor),
) -> dict[str, Any]:
    """What went out, what is to come, and the days with nothing."""
    runtime = _runtime(request)
    now: datetime = runtime.panic.now()
    return await calendar_view(
        runtime.store, runtime.posting, now=now, days=days, back=back, time_zone=time_zone
    )
