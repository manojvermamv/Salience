"""Goals that go on by themselves: their timetable, what their owner allowed ahead of time, and the record."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from salience.api.routes.base import _errors, _goal_view, _id, _runtime, actor, owner_in_person, owner_only
from salience.base.contracts import Actor
from salience.base.permissions import Permission, PermissionStore, PermittedGate, goal_digest
from salience.base.panic import UnknownWorkspace
from salience.base.store import TimetableChanges, paused_by
from salience.shared.clock import utcnow
from salience.shared.record import Broken, Head, check_all
from salience.told import Refused

router = APIRouter(prefix="/v1/base", tags=["base"])


class TimetableRequest(BaseModel):
    """Only what is given is changed. `every` is `1h` to `720h` or `1d` to `31d`; null ends the timetable and keeps the
    rest for later. Another setting that is null is taken away."""

    model_config = ConfigDict(extra="forbid")

    every: str | None = None
    at: str | None = None
    time_zone: str | None = Field(default=None, max_length=100)
    month_limit_micros: int | None = Field(default=None, ge=0)


class PermissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate: PermittedGate
    most_micros: int | None = None  # for one cycle; has to be said for `create`
    uses: int
    until: AwareDatetime
    places: list[str] = Field(default=[], max_length=20)


def _permissions(request: Request) -> PermissionStore:
    permissions = _runtime(request).permissions
    if permissions is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nothing can be allowed ahead of time on this installation.")
    return permissions


def _permission_view(permission: Permission) -> dict[str, Any]:
    return {
        "permission_id": permission.permission_id,
        "goal_id": permission.goal_id,
        "gate": permission.gate,
        "most_micros": permission.most_micros,
        "uses": permission.uses,
        "used": permission.used,
        "until": permission.until.isoformat(),
        "places": list(permission.places),
        "given_by": permission.given_by,
        "given_at": permission.given_at.isoformat(),
        "taken_back_at": permission.taken_back_at.isoformat() if permission.taken_back_at else None,
        "stands": permission.stands(utcnow()) and permission.used < permission.uses,
    }


@router.post("/goals/{goal_id}/timetable")
@_errors
async def set_timetable(
    goal_id: str, body: TimetableRequest, request: Request, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """The first cycle starts one step from now, or at the next `at`."""
    given = TimetableChanges(**body.model_dump(exclude_unset=True))  # type: ignore[typeddict-item]
    if not given:
        raise Refused("Say what is to be changed of the timetable.")
    return _goal_view(await _runtime(request).store.set_timetable(_id(goal_id), given, who=who.label))


@router.post("/goals/{goal_id}/timetable/pause")
@_errors
async def pause_timetable(goal_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """No new cycle starts by itself. Cycles that have started go on."""
    store = _runtime(request).store
    return _goal_view(await store.pause_timetable(_id(goal_id), paused_by(who.label), who=who.label))


@router.post("/goals/{goal_id}/timetable/unpause")
@_errors
async def unpause_timetable(goal_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    return _goal_view(await _runtime(request).store.unpause_timetable(_id(goal_id), who=who.label))


@router.post("/goals/{goal_id}/permissions", status_code=status.HTTP_201_CREATED)
@_errors
async def allow(
    goal_id: str, body: PermissionRequest, request: Request, who: Actor = Depends(owner_in_person)
) -> dict[str, Any]:
    """Allow a kind of step from now on, for this goal as it is now. It ends the earlier permission for the same gate."""
    permissions = _permissions(request)
    goal = await _runtime(request).store.get_goal(_id(goal_id))
    if body.gate == "create" and body.most_micros is None:
        raise Refused("Say the most that one may cost.")
    known = {wish.place_id for wish in goal.spec.places}
    for place in body.places:
        if place not in known:
            raise Refused(f"This goal does not post to {place}.")
    given = await permissions.give(
        goal_id=goal.goal_id,
        gate=body.gate,
        most_micros=body.most_micros or 0,
        uses=body.uses,
        until=body.until,
        places=body.places,
        goal_sha256=goal_digest(goal.spec),
        given_by=who.label,
    )
    return _permission_view(given)


@router.get("/goals/{goal_id}/permissions")
@_errors
async def list_permissions(goal_id: str, request: Request, _: Actor = Depends(actor)) -> list[dict[str, Any]]:
    """All that this goal ever had, newest first."""
    goal = await _runtime(request).store.get_goal(_id(goal_id))
    return [_permission_view(one) for one in reversed(await _permissions(request).of_goal(goal.goal_id))]


@router.post("/permissions/{permission_id}/take-back")
@_errors
async def take_back(permission_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """From now on it answers nothing. What it has started already goes on; stop the cycle to end that."""
    return _permission_view(await _permissions(request).take_back(_id(permission_id), who=who.label))


@router.get("/record/check")
@_errors
async def check_record(
    workspace_id: UUID,
    request: Request,
    seq: Annotated[int | None, Field(ge=1)] = None,
    sha256: Annotated[str | None, StringConstraints(pattern="^[0-9a-f]{64}$")] = None,
    _: Actor = Depends(actor),
) -> dict[str, Any]:
    """Whether the workspace's record is as it was written. `seq` and `sha256` are an entry as it was noted somewhere
    else, such as in the log or a notification. Only they show that the whole record was written anew."""
    runtime = _runtime(request)
    record = runtime.record
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This installation keeps no record.")
    if not await runtime.store.list_goals(str(workspace_id)):
        raise UnknownWorkspace()  # a mistyped id must not read as a record that fits
    if (seq is None) != (sha256 is None):
        raise Refused("Give both the number and the hash of the entry that you noted.")
    outside = Head(seq, sha256) if seq is not None and sha256 is not None else None
    broken = await check_all(record, str(workspace_id), outside)
    newest = await record.latest(str(workspace_id))
    if broken is None and newest is None and await runtime.store.was_recorded(str(workspace_id)):
        broken = Broken(1, "missing", "Decisions were made in this workspace, and the whole record of them is missing.")
    if broken is not None:
        says = broken.sentence
    elif newest is None:
        says = "Nothing is in the record yet."
    else:
        says = f"The record fits together, up to entry {newest.seq}."
    return {
        "fits": broken is None,
        "says": says,
        "newest": {"seq": newest.seq, "sha256": newest.sha256} if newest is not None else None,
        "broken": {"seq": broken.seq, "what": broken.what} if broken is not None else None,
    }
