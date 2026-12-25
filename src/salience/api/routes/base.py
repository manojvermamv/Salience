import functools
import hashlib
import logging
import secrets
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, replace
from datetime import datetime
from typing import Annotated, Any, Literal, ParamSpec, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError
from pydantic_core import ErrorDetails

from salience.api.sessions import KEY_HEADER, cookie_name, has_the_key, require_the_page
from salience.base.channel import in_each_form
from salience.base.contracts import (
    Actor,
    Approval,
    ApprovalStatus,
    Cycle,
    Gate,
    Goal,
    GoalSpec,
    Mode,
    Reviewer,
    RunRequest,
    check_agent_name,
    check_new_goal,
)
from salience.base.cycle_words import (
    GOAL_STOPPED_SENTENCE,
    REPLIES_NOT_DROPPED,
    advice_on,
    plain_sentence,
    replies_being_sent,
)
from salience.base.panic import UnknownWorkspace, error_text
from salience.base.permissions import ended_sentence
from salience.base.plain import without_commands
from salience.base.policy import last_stage
from salience.base.runtime import BaseRuntime
from salience.base.store import timetable_says
from salience.base.videos import about
from salience.told import Conflict, NotFound, Refused, kind_and_place, stopped, words_of

router = APIRouter(prefix="/v1/base", tags=["base"])
logger = logging.getLogger("salience.api.base")
AGENT_HEADER = "X-Salience-Agent"
_STOP_AGAIN = "Stop the goal again to try once more."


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
    may_spend: bool = False  # whether their yes counts for what costs money
    may_publish: bool = False  # and for what goes outside this computer


class RemoveReviewerRequest(BaseModel):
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


def bearer_hash(request: Request) -> str:
    """The hash of the token in the request's header, or a 401."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "A bearer token is required.")
    return hashlib.sha256(token.encode()).hexdigest()


def _with_its_agent(request: Request, who: Actor) -> Actor:
    """An agent says that it is one, with its name. That only ever takes rights away."""
    name = request.headers.get(AGENT_HEADER)
    if name is None:
        return who
    try:
        return replace(who, agent=check_agent_name(name))
    except Refused as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None


async def _reviewer(request: Request, token_sha256: str) -> Actor:
    found = await _runtime(request).store.find_member(token_sha256)
    if found is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown token.")
    return Actor("reviewer", found.name, found.may_spend, found.may_publish)


async def bearer(request: Request) -> Actor:
    """Whoever holds the token in the header. The page's cookie does not count here."""
    given = bearer_hash(request)
    is_owner = secrets.compare_digest(given, hashlib.sha256(request.app.state.control_token.encode()).hexdigest())
    return _with_its_agent(request, Actor("owner") if is_owner else await _reviewer(request, given))


async def by_the_page(request: Request, *, needs_key: bool = True) -> Actor:
    """Whoever has opened the page, by its cookie and the key that only the page has."""
    cookie = request.cookies.get(cookie_name(request))
    kept = request.app.state.sessions.holder(cookie) if cookie else None
    if kept is None or (needs_key and not has_the_key(request, kept)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This browser is not signed in.")
    require_the_page(request)
    return _with_its_agent(request, Actor("owner") if kept.whose is None else await _reviewer(request, kept.whose))


async def actor(request: Request) -> Actor:
    """Whoever holds the token, or has opened the page with it."""
    is_page = "authorization" not in request.headers and KEY_HEADER in request.headers
    return await (by_the_page(request) if is_page else bearer(request))


async def viewer(request: Request) -> Actor:
    """For films, pictures and captions, which a page asks for without being able to send more than its cookie."""
    is_page = "authorization" not in request.headers and cookie_name(request) in request.cookies
    return await (by_the_page(request, needs_key=False) if is_page else bearer(request))


async def owner_only(who: Actor = Depends(actor)) -> Actor:
    if who.kind != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can do this.")
    return who


async def owner_in_person(who: Actor = Depends(owner_only)) -> Actor:
    """For what decides who is asked, or stands for a person's own word. An agent with the owner's token may not."""
    if not who.is_person:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner in person can do this, and no agent. Ask them to.")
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
        for form in in_each_form(spec):
            problems = runtime.posting.expected_problems(Goal(goal_id="", spec=form, stopped=False, revision=0))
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


def in_words(text: str, commands: bool) -> str:
    """A sentence of the base as it is, or without the terminal's commands."""
    return text if commands else without_commands(text)


async def _cycle_view(runtime: BaseRuntime, cycle: Cycle, *, commands: bool = True) -> dict[str, Any]:
    events = await runtime.store.list_events(cycle.cycle_id)
    timeline = [
        {"at": e.at.isoformat(), "kind": e.kind, "summary": in_words(e.summary, commands), "detail": e.detail}
        for e in events
    ]
    return {**_cycle_summary(cycle), "words": cycle.data.get("words"), "timeline": timeline}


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
async def create_goal(spec: GoalSpec, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    _check_goal(_runtime(request), spec)
    return _goal_view(await _runtime(request).store.create_goal(spec, who=who.label))


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def start_run(body: RunRequest, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """A one-off run: a goal limited to one cycle, started and advanced at once. The body is a goal without max_cycles."""
    runtime = _runtime(request)
    spec = body.to_spec()
    _check_goal(runtime, spec)
    goal, cycle = await begin_run(runtime, spec, who)
    return {"goal": _goal_view(goal), "cycle": await _cycle_view(runtime, cycle)}


async def begin_run(runtime: BaseRuntime, spec: GoalSpec, who: Actor) -> tuple[Goal, Cycle]:
    """A new goal and its first cycle, as far as that goes at once."""
    goal = await runtime.store.create_goal(spec, who=who.label)
    cycle = await runtime.orchestrator.start_cycle(goal.goal_id, who)
    return goal, await _advance_saved(runtime, cycle.cycle_id) or await runtime.store.get_cycle(cycle.cycle_id)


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
async def set_mode(goal_id: str, body: ModeRequest, request: Request, _: Actor = Depends(owner_in_person)) -> dict[str, Any]:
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
    """Stop the goal and every unfinished cycle of it, held ones included, as stop-all does for a workspace. One cycle
    that cannot be ended keeps none of the others going; `failures` tells of it."""
    goal_id = _id(goal_id)
    runtime = _runtime(request)
    goal = await runtime.orchestrator.stop_goal(goal_id, who)
    failures: list[str] = []
    if runtime.posting is not None:
        try:
            told = replies_being_sent(await runtime.posting.drop_replies(goal.spec.workspace_id, goal_id))
        except Exception as error:
            logger.error("Dropping the replies of stopped goal %s failed: %s", goal_id, kind_and_place(error))
            told = REPLIES_NOT_DROPPED
        failures += [told] if told else []
    try:
        cycles = await runtime.store.list_cycles(goal_id)
    except Exception as error:
        logger.error("Listing the cycles of stopped goal %s failed: %s", goal_id, kind_and_place(error))
        failures.append(f"{plain_sentence('What it is making could not be read', error_text(error))} {_STOP_AGAIN}")
        cycles = []
    for cycle in cycles:
        if cycle.state in ("running", "waiting"):
            if await _advance_saved(runtime, cycle.cycle_id) is None:
                failures.append(f"{about(goal.spec, 'One of its videos could not be ended')} yet. That is tried again by itself.")
        elif cycle.state == "held" or runtime.orchestrator.may_be_asked_again(cycle):
            # The runner never steps a held cycle, so it is ended here. Ending a stopped one asks its run again.
            try:
                await runtime.orchestrator.end(cycle.cycle_id, who, summary=GOAL_STOPPED_SENTENCE)
            except Exception as error:
                logger.error("Ending cycle %s failed: %s", cycle.cycle_id, kind_and_place(error))
                not_ended = about(goal.spec, "One of its videos could not be ended")
                failures.append(f"{plain_sentence(not_ended, error_text(error))} {_STOP_AGAIN}")
    try:
        # Closed now rather than on the next tick, so the stopped cycles' budgets refuse reservations at once.
        await runtime.budgets.close_finished()
    except Exception:
        logger.exception("Closing the budgets of stopped goal %s failed; the runner will close them", goal_id)
    return {**_goal_view(goal), "permissions_ended": ended_sentence(goal.ended_permissions), "failures": failures}


@router.post("/goals/{goal_id}/start")
@_errors
async def start_goal(goal_id: str, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Let a stopped goal start cycles again. Its stopped cycles stay stopped; nothing restarts on its own. An agent
    cannot do this."""
    goal_id = _id(goal_id)
    return _goal_view(await _runtime(request).store.reactivate_goal(goal_id, who=who.label))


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
    spec = (await runtime.store.get_goal(goal_id)).spec
    if spec.every is not None or spec.month_limit_micros is not None:
        # Only the timetable looks at the owner's pause and at what a month may cost, so nobody else goes past it.
        await owner_in_person(who)
    cycle = await runtime.orchestrator.start_cycle(goal_id, who)
    cycle = await _advance_saved(runtime, cycle.cycle_id) or await runtime.store.get_cycle(cycle.cycle_id)
    return await _cycle_view(runtime, cycle)


@router.get("/cycles/{cycle_id}")
@_errors
async def get_cycle(
    cycle_id: str, request: Request, commands: bool = True, _: Actor = Depends(actor)
) -> dict[str, Any]:
    """With `commands=false` its sentences come without the terminal's commands, for whoever has buttons for them."""
    cycle_id = _id(cycle_id)
    runtime = _runtime(request)
    return await _cycle_view(runtime, await runtime.store.get_cycle(cycle_id), commands=commands)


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
async def get_approval(
    approval_id: str, request: Request, commands: bool = True, _: Actor = Depends(actor)
) -> dict[str, Any]:
    """With `commands=false` what goes with the request comes without the terminal's commands. What is asked about never
    changes."""
    view = await _with_advice(_runtime(request), _id(approval_id))
    if not commands and "notes" in view["subject"]:
        notes = [one for note in view["subject"]["notes"] if (one := without_commands(note))]
        view["subject"] = view["subject"] | {"notes": notes}
    return view


async def _with_advice(runtime: BaseRuntime, approval_id: str) -> dict[str, Any]:
    """A request with what agents said of it, for the person who decides."""
    approval = await runtime.store.get_approval(approval_id)
    events = await runtime.store.list_events(approval.cycle_id)
    return {**_approval_view(approval), "advice": advice_on(approval_id, events)}


@router.post("/approvals/{approval_id}/decision")
@_errors
async def decide(approval_id: str, body: DecisionRequest, request: Request, who: Actor = Depends(actor)) -> dict[str, Any]:
    """A person's answer. What an agent says is only written down beside the request, for the person who decides."""
    approval_id = _id(approval_id)
    runtime = _runtime(request)
    if not who.is_person:
        asked = await runtime.approvals.can_be_answered(approval_id, body.action, body.reason, body.subject_sha256)
        await runtime.orchestrator.advise(asked, who, body.action, body.reason)
        return await _with_advice(runtime, approval_id)
    approval = await runtime.approvals.decide(
        approval_id,
        actor=who,
        action=body.action,
        reason=body.reason,
        subject_sha256=body.subject_sha256,
        rejected_claim_ids=body.rejected_claim_ids,
    )
    await _advance_saved(runtime, approval.cycle_id)
    return await _with_advice(runtime, approval_id)


@router.post("/reviewers", status_code=status.HTTP_201_CREATED)
@_errors
async def create_reviewer(body: ReviewerRequest, request: Request, _: Actor = Depends(owner_in_person)) -> dict[str, Any]:
    name = body.name.strip()
    if not name:
        raise Refused("A reviewer name is required.")
    token = secrets.token_urlsafe(32)
    invited = await _runtime(request).store.add_member(
        name, hashlib.sha256(token.encode()).hexdigest(), may_spend=body.may_spend, may_publish=body.may_publish
    )
    return {**_reviewer_view(invited), "token": token}


def _reviewer_view(reviewer: Reviewer) -> dict[str, Any]:
    return {
        "name": reviewer.name, "may_spend": reviewer.may_spend, "may_publish": reviewer.may_publish,
        "invited_at": _iso(reviewer.invited_at),
    }


@router.get("/reviewers")
@_errors
async def list_reviewers(request: Request, _: Actor = Depends(owner_only)) -> list[dict[str, Any]]:
    return [_reviewer_view(one) for one in await _runtime(request).store.list_members()]


@router.post("/reviewers/remove")
@_errors
async def remove_reviewer(
    body: RemoveReviewerRequest, request: Request, _: Actor = Depends(owner_in_person)
) -> list[dict[str, Any]]:
    """End a reviewer's token at once. What they have decided stays. Answers with those who are left."""
    store = _runtime(request).store
    try:
        await store.remove_member(body.name.strip())
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no reviewer by that name.") from None
    return [_reviewer_view(one) for one in await store.list_members()]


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
            "next_try_at": _iso(n.next_try_at),
        }
        for n in await _runtime(request).store.list_notifications()
    ]
