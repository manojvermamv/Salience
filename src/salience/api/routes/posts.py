"""Posts of the base: the places, what is there and how it does, and the owner's commands about a post."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from salience.api.routes.base import _errors, _id, _look_at_posts, _runtime, actor, owner_in_person, owner_only
from salience.base.channel import for_cycle
from salience.base.contracts import Actor
from salience.base.post_view import learned_view, places_view, post_view
from salience.base.posting import Posting
from salience.posting.ledger import InTheWay, Row, State
from salience.told import Conflict, Refused

router = APIRouter(prefix="/v1/base", tags=["base"])

NO_POSTING = "This installation cannot post anything."

P = ParamSpec("P")
R = TypeVar("R")


class SettleRequest(BaseModel):
    """The owner's answer about a post of which nobody can tell whether it is there. `asked_about` is the `sent_at` that
    the post showed, so that an answer about an earlier send changes nothing."""

    model_config = ConfigDict(extra="forbid")

    there: bool
    address: str | None = Field(default=None, max_length=2000)
    asked_about: AwareDatetime


def _in_the_way(handler: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    @wraps(handler)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await handler(*args, **kwargs)
        except InTheWay as error:
            raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error

    return wrapper


def _posting(request: Request) -> Posting:
    posting = _runtime(request).posting
    if posting is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_POSTING)
    return posting


async def _view(request: Request, row: Row) -> dict[str, Any]:
    posting = _posting(request)
    store = _runtime(request).store
    goal = await store.get_goal(row.goal_id)
    if goal.spec.channel is not None:
        goal = for_cycle(goal, await store.get_cycle(row.cycle_id))
    return post_view(posting, goal, row, await posting.records.readings(row.row_id))


async def _after(request: Request, row: Row) -> dict[str, Any]:
    """The post after a command, once its cycle has taken note of it."""
    await _look_at_posts(_runtime(request), row.cycle_id)
    return await _view(request, await _posting(request).ledger.get(row.row_id))


@router.get("/places")
@_errors
async def list_places(request: Request, _: Actor = Depends(actor)) -> list[dict[str, Any]]:
    """The places of this installation, as whom each posts, and why one cannot be used now."""
    posting = _runtime(request).posting
    return [] if posting is None else await places_view(posting)


@router.get("/goals/{goal_id}/posts")
@_errors
async def list_posts(goal_id: str, request: Request, _: Actor = Depends(actor)) -> list[dict[str, Any]]:
    """The goal's posts, newest first, each with its numbers."""
    goal_id = _id(goal_id)
    await _runtime(request).store.get_goal(goal_id)
    return [await _view(request, row) for row in await _posting(request).records.of_goal(goal_id)]


@router.get("/goals/{goal_id}/learned")
@_errors
async def learned(goal_id: str, request: Request, _: Actor = Depends(actor)) -> dict[str, Any]:
    """What the goal's results have shown so far, which is mostly that they do not say much yet, and every choice."""
    goal = await _runtime(request).store.get_goal(_id(goal_id))
    posting = _posting(request)
    records = posting.records
    return learned_view(
        posting, goal, await records.choices(goal.goal_id), await posting.openings(goal), await records.plans(goal.goal_id)
    )


@router.get("/posts/{post_id}")
@_errors
async def get_post(post_id: str, request: Request, _: Actor = Depends(actor)) -> dict[str, Any]:
    return await _view(request, await _posting(request).ledger.get(_id(post_id)))


@router.post("/posts/{post_id}/take-down")
@_errors
async def take_down(post_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Take a post down. It is `removed` only once its place no longer has it; until then the place is asked again."""
    posting = _posting(request)
    row = await posting.ledger.get(_id(post_id))
    if row.state not in ("removing", "removed"):
        _require(row, ("live", "delivered"), _NOT_TAKEN_DOWN)
    return await _after(request, await posting.sender.take_down(row.row_id, by=who.label))


@router.post("/posts/{post_id}/look")
@_errors
async def look(post_id: str, request: Request, _: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Ask the place now where the post stands. This never sends it."""
    return await _after(request, await _posting(request).sender.look(_id(post_id)))


@router.post("/posts/{post_id}/try-again")
@_errors
@_in_the_way
async def try_again(post_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Send a refused post once more, now, after its cause was mended."""
    posting = _posting(request)
    row = await posting.ledger.get(_id(post_id))
    _require(row, ("refused",), {})

    async def send() -> None:
        await posting.sender.try_again(row.row_id, by=who.label)

    await _runtime(request).orchestrator.send_again(row, who, send)
    return await _after(request, row)


@router.post("/posts/{post_id}/cancel")
@_errors
async def cancel(post_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Do not send a planned post."""
    posting = _posting(request)
    row = await posting.ledger.get(_id(post_id))
    if row.state != "cancelled":
        _require(row, ("planned",), _NOT_CANCELLED)
    row = await posting.sender.cancel(row.row_id, by=who.label)
    _require(row, ("cancelled",), _NOT_CANCELLED)  # It can have been sent at this very moment.
    return await _after(request, row)


@router.post("/posts/{post_id}/settle")
@_errors
async def settle(
    post_id: str, body: SettleRequest, request: Request, who: Actor = Depends(owner_in_person)
) -> dict[str, Any]:
    """Say whether an unknown post is there. When it is not, it is sent once more."""
    posting = _posting(request)
    row = await posting.ledger.get(_id(post_id))
    if body.there and not body.address:
        raise Refused("Give the address of the post, as you see it there.")
    if not body.there and body.address:
        raise Refused("A post that is not there has no address.")
    _require_open_question(row, body.asked_about)

    async def answer() -> None:
        # The sender looks at the time once more in the step that writes the answer down.
        address = body.address if body.there else None
        await posting.sender.settle_unknown(row.row_id, address=address, sent_at=body.asked_about)

    if body.there:
        await answer()
    else:
        await _runtime(request).orchestrator.send_again(row, who, answer, is_answer=True)
    return await _after(request, row)


_NOT_TAKEN_DOWN: dict[State, str] = {
    "planned": "This post was not sent yet. Cancel it instead.",
    "sending": "This post is being sent. Take it down when it is there.",
    "unknown": "It is not known whether this post is there. Say first whether it is.",
}
_NOT_CANCELLED: dict[State, str] = {
    "sending": "This post is being sent already. Take it down when it is there.",
    "delivered": "This post was sent already. Take it down instead.",
    "live": "This post is there already. Take it down instead.",
    "unknown": "This post was sent, and it is not known whether it is there. Say first whether it is.",
}
_IS_NOW: dict[State, str] = {
    "planned": "This post was not sent yet, or is about to be sent.",
    "sending": "This post is being sent.",
    "delivered": "The place has this post and is not done with it.",
    "live": "This post is there.",
    "refused": "This post was refused, so it is not there. Try it again instead.",
    "removing": "This post is being taken down.",
    "removed": "This post was taken down.",
    "cancelled": "This post was cancelled, so it was not sent.",
    "unknown": "It is not known whether this post is there. Say first whether it is.",
}


def _require(row: Row, states: tuple[State, ...], why_not: dict[State, str]) -> None:
    if row.state not in states:
        raise Conflict(why_not.get(row.state) or _IS_NOW[row.state])


def _require_open_question(row: Row, asked_about: datetime) -> None:
    _require(row, ("unknown",), {})
    if row.sent_at != asked_about:
        raise Conflict("This answer is about an earlier try to send it. Look at the post again.")


