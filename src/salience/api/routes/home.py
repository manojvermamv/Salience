"""Everything at a glance, a video from a few words, and one stop for all of it."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints

from salience.api.routes.base import _check_goal, _cycle_view, _errors, _goal_view, _runtime, actor, begin_run, in_words, owner_only
from salience.base.contracts import Actor, Gate, GoalSpec, PlaceWish
from salience.base.home import NO_TOOLS, home_view
from salience.base.runtime import BaseRuntime
from salience.intelligence.video_intent import VideoIntent
from salience.told import Refused

router = APIRouter(prefix="/v1/base", tags=["base"])

# All videos that are started with a few words are made in one place, so what was turned down for one is known for the
# next. Its name says nothing on purpose: a telling one would change what a topic is taken to mean.
_SLUG, _NAME = "my-videos", "My videos"
_LONGEST = 160
_SHORTEST_SECONDS, _LONGEST_SECONDS = 10, 180
ANSWER_WITHIN_SECONDS = 7 * 86_400  # nobody has to look every day


class StartVideoRequest(BaseModel):
    """Only `about` has to be said. Then the video is 30 seconds long, costs nothing and is posted nowhere."""

    model_config = ConfigDict(extra="forbid")

    about: str
    seconds: int = 30
    ask_first: bool = False  # a person looks at the facts and at the plan before it is made
    post_to: str | None = None  # a place's id. A person is asked before it is posted
    post_at: str | None = None  # a time of day such as 18:00, the next one after the yes
    every: str | None = None  # `1h` to `720h` or `1d` to `31d`: one starts each time, and none now
    at: str | None = None  # a time of day for that
    time_zone: str | None = None  # for both times, such as Europe/Berlin


class StopEverythingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


@router.get("/home")
@_errors
async def home(
    request: Request, done: Annotated[int, Query(ge=0, le=200)] = 12, who: Actor = Depends(actor)
) -> dict[str, Any]:
    """What needs a person, what is being made, what is planned, and the newest of what is done, in all workspaces."""
    view = await home_view(_runtime(request), finished=done)
    return {"you": {"is_owner": who.kind == "owner", "name": who.name}, **view}


@router.post("/videos", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def start_video(
    body: StartVideoRequest, request: Request, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """Start a video from a few words, or with `every` have one started again and again."""
    return await order_video(request, body, who)


async def order_video(request: Request, body: StartVideoRequest, who: Actor) -> dict[str, Any]:
    runtime = _runtime(request)
    if runtime.studio is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{NO_TOOLS[:-1]}, so nothing was started. Give the stack its tools and start it again.",
        )
    about = " ".join(body.about.split())
    _look_at_the_order(runtime, body, about)
    spec = _spec(body, about, *await one_place_for_all(request))
    _check_goal(runtime, spec)
    if spec.every is not None:
        return {"goal": _goal_view(await runtime.store.create_goal(spec, who=who.label)), "cycle": None}
    goal, cycle = await begin_run(runtime, spec, who)
    return {"goal": _goal_view(goal), "cycle": await _cycle_view(runtime, cycle)}


async def one_place_for_all(request: Request) -> tuple[str, str]:
    """The workspace and the program of everything that is ordered with a few words."""
    plane = request.app.state.control_plane
    workspace = await plane.create_workspace(slug=_SLUG, display_name=_NAME)
    program = await plane.create_content_program(
        workspace_id=workspace.workspace_id, slug=_SLUG, name=_NAME, niche=_NAME
    )
    return workspace.workspace_id, program.content_program_id


def _look_at_the_order(runtime: BaseRuntime, body: StartVideoRequest, about: str) -> None:
    if not about:
        raise Refused("Say in a few words what the video should be about.")
    if len(about) > _LONGEST:
        raise Refused(f"Say it in {_LONGEST} letters at most. Yours has {len(about)}.")
    if not _SHORTEST_SECONDS <= body.seconds <= _LONGEST_SECONDS:
        raise Refused(f"A video can have {_SHORTEST_SECONDS} to {_LONGEST_SECONDS} seconds.")
    if body.post_to is None and body.post_at is not None:
        raise Refused("A time for the post goes only with a place to post to.")
    if body.post_to is not None and (runtime.posting is None or body.post_to not in runtime.posting.places):
        raise Refused("There is no such place to post to here.")


def _spec(body: StartVideoRequest, about: str, workspace_id: str, program_id: str) -> GoalSpec:
    """The goal that such an order stands for. Nothing is ever paid for it, and nothing is posted without a person."""
    asked: tuple[Gate, ...] = ()
    if body.post_to is not None:
        asked = ("evidence", "create", "publish") if body.ask_first else ("publish",)
    elif body.ask_first:
        asked = ("evidence", "create")
    mode = "draft" if body.post_to is None else "approval" if body.ask_first else "autonomous"
    zone = body.time_zone
    places: tuple[PlaceWish, ...] = ()
    if body.post_to is not None:
        places = (PlaceWish(place_id=body.post_to, at=body.post_at, time_zone=zone if body.post_at else None),)
    return GoalSpec(
        workspace_id=workspace_id,
        content_program_id=program_id,
        niche=about,
        mode=mode,
        overrides={} if mode == "approval" else {gate: "person" for gate in asked},
        approval_ttl_seconds=ANSWER_WITHIN_SECONDS,
        places=places,
        every=body.every,
        at=body.at,
        time_zone=zone if body.at is not None else None,
        max_cycles=None if body.every is not None else 1,
        video_intent=VideoIntent(
            objective=about,
            visual_style="documentary",
            audience="people who are new to this",
            language="en",
            region="US",
            duration_seconds=body.seconds,
            required_actions=(),
            requires_subject_motion=False,
            allow_still_fallback=True,
        ),
    )


@router.post("/stop-everything")
@_errors
async def stop_everything(
    body: StopEverythingRequest, request: Request, commands: bool = True, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """`stop-all` for every workspace of this installation at once, for whoever does not know which one it is. It looks
    again at the end, since something can be ordered meanwhile, and tells what is left."""
    done = asdict(await _runtime(request).panic.stop_everything(who, body.reason))
    for work in done["work"]:
        work["says"] = in_words(work["says"], commands)
    return done
