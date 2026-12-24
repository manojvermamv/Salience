import functools
import hashlib
import logging
import secrets
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any, Literal, ParamSpec, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError
from pydantic_core import ErrorDetails

from salience.base.contracts import (
    Actor,
    Approval,
    ApprovalStatus,
    Cycle,
    Gate,
    Goal,
    GoalSpec,
    Mode,
    RunRequest,
    check_new_goal,
)
from salience.base.orchestrator import GOAL_STOPPED_SENTENCE
from salience.base.panic import UnknownWorkspace
from salience.base.permissions import ended_sentence
from salience.base.policy import last_stage
from salience.base.runtime import BaseRuntime
from salience.base.store import Conflict, NotFound, timetable_says
from salience.told import Refused, stopped, words_of

router = APIRouter(prefix="/v1/base", tags=["base"])
logger = logging.getLogger("salience.api.base")


class ModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Mode
    overrides: dict[Gate, Literal["person"]] | None = None


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject"]
    reason: str
    subject_sha256: str
    rejected_claim_ids: list[str] = []


class ReviewerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


class StopAllRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: UUID
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


P = ParamSpec("P")
R = TypeVar("R")


def _errors(handler: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    @functools.wraps(handler)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await handler(*args, **kwargs)
        except UnknownWorkspace as error:
            raise HTTPException(status.HTTP_404_NOT_FOUND, error.message) from error
        except NotFound as error:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.") from error
        except Conflict as error:
            raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
        except PermissionError as error:
            raise HTTPException(status.HTTP_403_FORBIDDEN, _said(error)) from error
        except ValueError as error:
            raise HTTPException(422, _said(error)) from error

    return wrapper


def _what_is_wrong(item: ErrorDetails) -> str:
    """One thing that does not fit, with the name of its field, as a sentence."""
    says = item["msg"]
    if item["type"] == "value_error":
        says = words_of(item.get("ctx", {}).get("error", ValueError())) or "This is not right"
    where = ".".join(map(str, item["loc"]))
    return f"{f'{where}: ' if where else ''}{says.rstrip('.')}."


def _said(error: Exception) -> str:
    """What the answer says of an error: its own words only when they are ours, or what does not fit in what was sent."""
    if isinstance(error, ValidationError):
        return " ".join(map(_what_is_wrong, error.errors()))
    return words_of(error) or stopped("request", error, logger)


def _id(value: str) -> str:
    """A path id; a malformed one is treated like an unknown one."""
    try:
        return str(UUID(value))
    except ValueError:
        raise NotFound(value) from None


def _runtime(request: Request) -> BaseRuntime:
    runtime: BaseRuntime = request.app.state.base
    return runtime


async def actor(request: Request) -> Actor:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "A bearer token is required.")
    if secrets.compare_digest(token.encode(), request.app.state.control_token.encode()):
        return Actor("owner")
    name = await _runtime(request).store.find_member(hashlib.sha256(token.encode()).hexdigest())
    if name is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown token.")
    return Actor("reviewer", name)


async def owner_only(who: Actor = Depends(actor)) -> Actor:
    if who.kind != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can do this.")
    return who


async def _advance_saved(runtime: BaseRuntime, cycle_id: str) -> Cycle | None:
    """Advance a cycle after a change that is already saved; a failure here is logged, not reported.

    The background runner retries the cycle. Returns None when advancing failed.
    """
    try:
        return await runtime.orchestrator.run_until_blocked(cycle_id)
    except Exception:
        logger.exception("Advancing cycle %s after a saved change failed", cycle_id)
        return None


async def _look_at_posts(runtime: BaseRuntime, cycle_id: str) -> None:
    """Have a cycle take note of its posts after a change that is already saved. The runner does it otherwise."""
    try:
        await runtime.orchestrator.posts_moved(cycle_id)
    except Exception:
        logger.exception("Looking at the posts of cycle %s after a saved change failed", cycle_id)
    await _advance_saved(runtime, cycle_id)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _check_goal(runtime: BaseRuntime, spec: GoalSpec) -> None:
    """What a new goal has to pass. Places that can never take its videos are told now, and not after the research."""
    check_new_goal(spec)
    if spec.places and runtime.posting is not None and last_stage(spec.mode) == "publication":
        problems = runtime.posting.expected_problems(Goal(goal_id="", spec=spec, stopped=False, revision=0))
        if problems is not None:
            raise Refused(str(problems))


def _goal_view(goal: Goal) -> dict[str, Any]:
    return {
        "goal_id": goal.goal_id,
        "spec": goal.spec.model_dump(mode="json"),
        "stopped": goal.stopped,
        "next_start_at": _iso(goal.next_start_at),
        "timetable_paused_reason": goal.timetable_paused_reason,
        "timetable": timetable_says(goal.spec),
        "last_starts": [
            {"due_at": _iso(one.due_at), "result": one.result, "says": one.says, "cycle_id": one.cycle_id}
            for one in goal.last_starts
        ],
    }


def _answers(cycle: Cycle) -> list[str]:
    """The commands that a held cycle waits for, when it waits for its owner."""
    if cycle.state != "held" or cycle.hold_cause in ("passing", "needs_setup"):
        return []
    return [f"content base cycle {answer} {cycle.cycle_id}" for answer in ("resume", "end")]


# Output name -> the cycle data key it is read from, in the order the cycle records them.
_OUTPUT_KEYS = {
    "research_job_id": "research_job_id",
    "research_brief_id": "first_brief_id",
    "opportunity_id": "opportunity_id",
    "brief_id": "brief_id",
    "production_id": "production_id",
    "plan_job_id": "plan_job_id",
    "creative_job_id": "creative_job_id",
    "video_sha256": "video_sha256",
    "ready_package_id": "ready_package_id",
    "publication_job_id": "publication_job_id",
}


def _cycle_summary(cycle: Cycle) -> dict[str, Any]:
    data: Mapping[str, Any] = cycle.data
    return {
        "cycle_id": cycle.cycle_id,
        "goal_id": cycle.goal_id,
        "state": cycle.state,
        "stage": cycle.stage,
        "pending_approval_id": cycle.pending_approval_id,
        "hold_cause": cycle.hold_cause,
        "retry_at": _iso(cycle.retry_at),
        "answers": _answers(cycle),
        "outputs": {name: data[key] for name, key in _OUTPUT_KEYS.items() if isinstance(data.get(key), str)},
    }


async def _cycle_view(runtime: BaseRuntime, cycle: Cycle) -> dict[str, Any]:
    events = await runtime.store.list_events(cycle.cycle_id)
    timeline = [{"at": e.at.isoformat(), "kind": e.kind, "summary": e.summary, "detail": e.detail} for e in events]
    return {**_cycle_summary(cycle), "timeline": timeline}


def _approval_view(approval: Approval) -> dict[str, Any]:
    return {
        "approval_id": approval.approval_id,
        "cycle_id": approval.cycle_id,
        "gate": approval.gate,
        "status": approval.status,
        "approver_kind": approval.approver_kind,
        "summary": approval.summary,
        "subject": approval.subject,
        "subject_sha256": approval.subject_sha256,
        "expires_at": _iso(approval.expires_at),
        "decided_by": approval.decided_by,
        "reason": approval.reason,
    }


@router.post("/goals", status_code=status.HTTP_201_CREATED)
@_errors
async def create_goal(spec: GoalSpec, request: Request, _: Actor = Depends(owner_only)) -> dict[str, Any]:
    _check_goal(_runtime(request), spec)
    return _goal_view(await _runtime(request).store.create_goal(spec))


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def start_run(body: RunRequest, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """A one-off run: a goal limited to one cycle, started and advanced at once. The body is a goal without max_cycles."""
    runtime = _runtime(request)
    spec = body.to_spec()
    _check_goal(runtime, spec)
    goal = await runtime.store.create_goal(spec)
    cycle = await runtime.orchestrator.start_cycle(goal.goal_id, who)
    cycle = await _advance_saved(runtime, cycle.cycle_id) or await runtime.store.get_cycle(cycle.cycle_id)
    return {"goal": _goal_view(goal), "cycle": await _cycle_view(runtime, cycle)}


@router.get("/goals")
@_errors
async def list_goals(workspace_id: UUID, request: Request, _: Actor = Depends(actor)) -> list[dict[str, Any]]:
    goals = await _runtime(request).store.list_goals(str(workspace_id))
    return [_goal_view(goal) for goal in reversed(goals)]


@router.get("/goals/{goal_id}/cycles")
@_errors
async def list_goal_cycles(goal_id: str, request: Request, _: Actor = Depends(actor)) -> list[dict[str, Any]]:
    goal_id = _id(goal_id)
    store = _runtime(request).store
    await store.get_goal(goal_id)
    return [_cycle_summary(cycle) for cycle in reversed(await store.list_cycles(goal_id))]


@router.get("/goals/{goal_id}")
@_errors
async def get_goal(goal_id: str, request: Request, _: Actor = Depends(actor)) -> dict[str, Any]:
    goal_id = _id(goal_id)
    return _goal_view(await _runtime(request).store.get_goal(goal_id))


@router.post("/goals/{goal_id}/mode")
@_errors
async def set_mode(goal_id: str, body: ModeRequest, request: Request, _: Actor = Depends(owner_only)) -> dict[str, Any]:
    goal_id = _id(goal_id)
    runtime = _runtime(request)
    store = runtime.store
    overrides = body.overrides
    if overrides is None:
        overrides = dict((await store.get_goal(goal_id)).spec.overrides)
    goal = await store.set_mode(goal_id, body.mode, overrides)
    if goal.spec.places:
        # A post that waits for its time may not be sent any more, or needs a person's yes now. That is settled at once,
        # and not left to who comes first, the runner or the post's time.
        for cycle in await store.list_cycles(goal_id):
            if cycle.stage == "publication" and cycle.state in ("running", "held"):
                await _look_at_posts(runtime, cycle.cycle_id)
    return _goal_view(goal)


@router.post("/goals/{goal_id}/stop")
@_errors
async def stop_goal(goal_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Stop the goal and every unfinished cycle of it, held ones included, as stop-all does for a workspace."""
    goal_id = _id(goal_id)
    runtime = _runtime(request)
    goal = await runtime.orchestrator.stop_goal(goal_id, who)
    for cycle in await runtime.store.list_cycles(goal_id):
        if cycle.state in ("running", "waiting"):
            await _advance_saved(runtime, cycle.cycle_id)
        elif cycle.state == "held" or runtime.orchestrator.may_be_asked_again(cycle):
            # The runner never steps a held cycle, so it is ended here. Ending a stopped one asks its run again.
            await runtime.orchestrator.end(cycle.cycle_id, who, summary=GOAL_STOPPED_SENTENCE)
    try:
        # Closed now rather than on the next tick, so the stopped cycles' budgets refuse reservations at once.
        await runtime.budgets.close_finished()
    except Exception:
        logger.exception("Closing the budgets of stopped goal %s failed; the runner will close them", goal_id)
    return {**_goal_view(goal), "permissions_ended": ended_sentence(goal.ended_permissions)}


@router.post("/goals/{goal_id}/start")
@_errors
async def start_goal(goal_id: str, request: Request, _: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Let a stopped goal start cycles again. Its stopped cycles stay stopped; nothing restarts on its own."""
    goal_id = _id(goal_id)
    return _goal_view(await _runtime(request).store.reactivate_goal(goal_id))


@router.post("/stop-all")
@_errors
async def stop_all(body: StopAllRequest, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    panic = _runtime(request).panic
    workspace_id = str(body.workspace_id)
    stopped = await panic.stop_all(workspace_id, who, body.reason)
    return {"stopped": asdict(stopped), "status": asdict(await panic.status(workspace_id))}


@router.get("/status")
@_errors
async def workspace_status(workspace_id: UUID, request: Request, _: Actor = Depends(actor)) -> dict[str, Any]:
    return asdict(await _runtime(request).panic.status(str(workspace_id)))


@router.post("/goals/{goal_id}/cycles", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def start_cycle(goal_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    goal_id = _id(goal_id)
    runtime = _runtime(request)
    cycle = await runtime.orchestrator.start_cycle(goal_id, who)
    cycle = await _advance_saved(runtime, cycle.cycle_id) or await runtime.store.get_cycle(cycle.cycle_id)
    return await _cycle_view(runtime, cycle)


@router.get("/cycles/{cycle_id}")
@_errors
async def get_cycle(cycle_id: str, request: Request, _: Actor = Depends(actor)) -> dict[str, Any]:
    cycle_id = _id(cycle_id)
    runtime = _runtime(request)
    return await _cycle_view(runtime, await runtime.store.get_cycle(cycle_id))


@router.post("/cycles/{cycle_id}/resume")
@_errors
async def resume_cycle(cycle_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    cycle_id = _id(cycle_id)
    runtime = _runtime(request)
    return await _cycle_view(runtime, await runtime.orchestrator.resume(cycle_id, who))


@router.post("/cycles/{cycle_id}/end")
@_errors
async def end_cycle(cycle_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    cycle_id = _id(cycle_id)
    runtime = _runtime(request)
    return await _cycle_view(runtime, await runtime.orchestrator.end(cycle_id, who))


@router.get("/approvals")
@_errors
async def list_approvals(
    request: Request, status: ApprovalStatus | None = None, _: Actor = Depends(actor)
) -> list[dict[str, Any]]:
    return [_approval_view(a) for a in await _runtime(request).store.list_approvals(status)]


@router.get("/approvals/{approval_id}")
@_errors
async def get_approval(approval_id: str, request: Request, _: Actor = Depends(actor)) -> dict[str, Any]:
    approval_id = _id(approval_id)
    return _approval_view(await _runtime(request).store.get_approval(approval_id))


@router.post("/approvals/{approval_id}/decision")
@_errors
async def decide(approval_id: str, body: DecisionRequest, request: Request, who: Actor = Depends(actor)) -> dict[str, Any]:
    approval_id = _id(approval_id)
    runtime = _runtime(request)
    approval = await runtime.approvals.decide(
        approval_id,
        actor=who,
        action=body.action,
        reason=body.reason,
        subject_sha256=body.subject_sha256,
        rejected_claim_ids=body.rejected_claim_ids,
    )
    await _advance_saved(runtime, approval.cycle_id)
    return _approval_view(approval)


@router.post("/reviewers", status_code=status.HTTP_201_CREATED)
@_errors
async def create_reviewer(body: ReviewerRequest, request: Request, _: Actor = Depends(owner_only)) -> dict[str, Any]:
    name = body.name.strip()
    if not name:
        raise Refused("A reviewer name is required.")
    token = secrets.token_urlsafe(32)
    await _runtime(request).store.add_member(name, hashlib.sha256(token.encode()).hexdigest())
    return {"name": name, "token": token}


@router.get("/notifications")
@_errors
async def list_notifications(request: Request, _: Actor = Depends(owner_only)) -> list[dict[str, Any]]:
    return [
        {
            "notification_id": n.notification_id,
            "cycle_id": n.cycle_id,
            "kind": n.kind,
            "summary": n.summary,
            "created_at": _iso(n.created_at),
            "delivered_at": _iso(n.delivered_at),
            "attempts": n.attempts,
        }
        for n in await _runtime(request).store.list_notifications()
    ]
