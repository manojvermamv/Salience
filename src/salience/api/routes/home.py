"""Everything at a glance, a video from a few words, and one stop for all of it."""

from __future__ import annotations

import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import Base64Bytes, BaseModel, ConfigDict, Field, StringConstraints

from salience.api.routes.base import _check_goal, _cycle_view, _errors, _goal_view, _id, _look_at_posts, _runtime, actor, begin_run, in_words, owner_only
from salience.base.contracts import Actor, ChannelSettings, Gate, GoalSpec, PlaceWish
from salience.base.home import NO_TOOLS, home_view
from salience.base.paid import A_MONTH, NOBODY_FILMS, micros_of, with_artists
from salience.base.pictures import picture_size
from salience.base.report import report_view
from salience.base.runtime import BaseRuntime
from salience.intelligence.video_intent import VideoIntent
from salience.minds.connections import NotConnected
from salience.posting.learning import Form
from salience.studio.board import Studio, ToolsUnavailable
from salience.studio.contracts import Ability
from salience.studio.production import FEWEST_SLIDES, LONGEST_POST, MOST_POSTS, MOST_SLIDES, SHORTEST_POST, TextSettings
from salience.studio.story import LONGEST_SCRIPT, Story, intent_of, read_story, settings_of
from salience.told import Refused

router = APIRouter(prefix="/v1/base", tags=["base"])

# All videos that are started with a few words are made in one place, so what was turned down for one is known for the
# next. Its name says nothing on purpose: a telling one would change what a topic is taken to mean.
_SLUG, _NAME = "my-videos", "My videos"
_LONGEST = 160
NO_SUCH_PLACE = "There is no such place to post to here."
NO_WRITER = "This installation has no tools to write with."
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
    # The most that it may cost, by the artists that the owner chose. A person still says yes to its price. None: nothing.
    spend_usd: float | None = None


class StartTextRequest(BaseModel):
    """Only `about` has to be said. Then it is one post, and it is posted nowhere."""

    model_config = ConfigDict(extra="forbid")

    about: str
    posts: int = 1  # at most; more than one is a thread
    characters: int = 500  # of one post at most. A place that takes less decides
    ask_first: bool = False  # a person looks at the facts before it is written
    places: list[PlaceWish] = Field(default=[], max_length=20)  # a person is asked before it is posted there
    every: str | None = None  # `1h` to `720h` or `1d` to `31d`: one starts each time, and none now
    at: str | None = None  # a time of day for that
    time_zone: str | None = None


class StartSlidesRequest(BaseModel):
    """Only `about` has to be said. Then they are drawn, and posted nowhere."""

    model_config = ConfigDict(extra="forbid")

    about: str
    slides: int = 7  # at most, the cover and the sources counted. A place that takes fewer decides
    ask_first: bool = False  # a person looks at the facts before they are written
    places: list[PlaceWish] = Field(default=[], max_length=20)  # a person is asked before they are posted there
    every: str | None = None  # `1h` to `720h` or `1d` to `31d`: some start each time, and none now
    at: str | None = None  # a time of day for that
    time_zone: str | None = None


class StartChannelRequest(BaseModel):
    """A channel chooses by itself what each post is about, within `about`, and learns from the results which form and
    time do well. Only `about` and one place have to be said."""

    model_config = ConfigDict(extra="forbid")

    about: str
    places: list[PlaceWish] = Field(min_length=1, max_length=20)  # a person is asked before anything is posted
    forms: tuple[Form, ...] = ("video", "post", "thread")
    times: tuple[str, ...] = ()  # of day at which its posts may go out, up to four; none is right after the yes
    seconds: int = 30  # of a video
    posts: int = 5  # of a thread, at most
    characters: int = 500  # of one post at most. A place that takes less decides
    ask_first: bool = False  # a person looks at the facts too, and at the plan of a video
    every: str = "1d"  # how often one is made: `1h` to `720h` or `1d` to `31d`
    at: str | None = None  # with days: the time of day at which one is begun. Without it the first begins now
    time_zone: str | None = None  # for all these times


class ChangeChannelRequest(BaseModel):
    """What is left out stays as it is. `times: []` lets each post go out right after the yes."""

    model_config = ConfigDict(extra="forbid")

    about: str | None = None
    places: list[PlaceWish] | None = Field(default=None, min_length=1, max_length=20)
    forms: tuple[Form, ...] | None = None
    times: tuple[str, ...] | None = None
    time_zone: str | None = None
    posts: int | None = None
    characters: int | None = None


class StartStoryRequest(BaseModel):
    """A video from the owner's own script (`salience.studio.story`), filmed by the artist that they chose."""

    model_config = ConfigDict(extra="forbid")

    script: str = Field(max_length=LONGEST_SCRIPT)
    spend_usd: float  # the most that it may cost. A person still says yes to its price
    pictures: dict[str, Base64Bytes] = Field(default={}, max_length=9)  # of its people, by the names in the script
    post_to: str | None = None
    post_at: str | None = None
    time_zone: str | None = None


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
    _need_a_studio(runtime, NO_TOOLS)
    about = _in_few_words(body.about, "video")
    _look_at_the_order(runtime, body)
    zone = body.time_zone
    places: tuple[PlaceWish, ...] = ()
    if body.post_to is not None:
        places = (PlaceWish(place_id=body.post_to, at=body.post_at, time_zone=zone if body.post_at else None),)
    workspace_id, program_id = await one_place_for_all(request)
    spec = _spec(body, about, places, workspace_id, program_id, seconds=body.seconds)
    if body.spend_usd is not None:
        spec = await _that_may_cost(runtime, spec, micros_of(body.spend_usd))
    return await _begin(runtime, spec, who)


async def _that_may_cost(runtime: BaseRuntime, spec: GoalSpec, most_micros: int) -> GoalSpec:
    """The same goal with an allowance and the owner's artists. It is opened last, when nothing speaks against it."""
    video = with_artists(*await _artists_and_tools(runtime), most_micros)
    return await _with_allowance(runtime, spec, most_micros, {"video": video})


async def _artists_and_tools(runtime: BaseRuntime) -> tuple[dict[Ability, str], list[dict[str, Any]]]:
    """The tools of whom the owner chose, and what the worker says of all its tools."""
    assert runtime.studio is not None
    try:
        return runtime.artists.tools(), await runtime.studio.tools.states()
    except (NotConnected, ToolsUnavailable) as why:
        raise Refused(str(why)) from None


async def _with_allowance(
    runtime: BaseRuntime, spec: GoalSpec, most_micros: int, changes: dict[str, Any]
) -> GoalSpec:
    budget_id = await runtime.budgets.open_goal_budget(
        workspace_id=spec.workspace_id, program_id=spec.content_program_id,
        limit_micros=most_micros * (1 if spec.every is None else A_MONTH),
    )
    return GoalSpec.model_validate(
        spec.model_dump() | changes | {"creative_budget_id": budget_id, "max_cycle_spend_micros": most_micros}
    )


@router.post("/stories", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def start_story(body: StartStoryRequest, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Start a video from the owner's own script. Nothing is researched, and nothing is filmed before a person's yes."""
    runtime = _runtime(request)
    _need_a_studio(runtime, NO_TOOLS)
    assert runtime.studio is not None
    story, most = read_story(body.script), micros_of(body.spend_usd)
    order = StartVideoRequest(about=story.title, post_to=body.post_to, post_at=body.post_at, time_zone=body.time_zone)
    _look_at_the_order(runtime, order)
    chosen, states = await _artists_and_tools(runtime)
    artist = with_artists(chosen, states, most).first.get("shot")
    if artist is None:
        raise Refused(NOBODY_FILMS)
    story = story.with_pictures(await _kept_pictures(runtime.studio, story, body.pictures))
    speaks = chosen.get("voice") or next((one["tool_id"] for one in states if one["ability"] == "voice" and one["free"] and one["works"]), None)
    places = () if body.post_to is None else (
        PlaceWish(place_id=body.post_to, at=body.post_at, time_zone=body.time_zone if body.post_at else None),
    )
    spec = _spec(order, story.title, places, *await one_place_for_all(request), seconds=story.seconds)
    video = settings_of(story, artist, most, speaks=speaks)
    if "voice" in chosen:
        video = video.model_copy(update={"first": {"voice": chosen["voice"]}})
    spec = await _with_allowance(runtime, spec, most, {"video": video, "video_intent": intent_of(story), "story": story})
    return await _begin(runtime, spec, who)


async def _kept_pictures(studio: Studio, story: Story, given: dict[str, bytes]) -> dict[str, str]:
    """The hashes of the pictures that the script names. One that is named and was not given stops it."""
    kept = {}
    with tempfile.TemporaryDirectory() as folder:
        for name in (one.picture for one in story.cast if one.picture):
            if name not in given:
                raise Refused(f"The script names the picture {name}, which was not given with it.")
            file = Path(folder) / "picture"
            file.write_bytes(given[name])
            if picture_size(file) is None:
                raise Refused(f"{name} is no picture that can be used. Give a PNG, JPEG or WebP.")
            kept[name] = await studio.files.keep(file)
    return kept


@router.post("/texts", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def start_text(body: StartTextRequest, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Have a post or a thread written from facts that are looked up and checked, or with `every` one again and again."""
    return await order_text(request, body, who)


async def order_text(request: Request, body: StartTextRequest, who: Actor) -> dict[str, Any]:
    runtime = _runtime(request)
    _need_a_studio(runtime, NO_WRITER)
    about = _in_few_words(body.about, "text")
    if not 1 <= body.posts <= MOST_POSTS:
        raise Refused(f"A text can have 1 to {MOST_POSTS} posts.")
    if not SHORTEST_POST <= body.characters <= LONGEST_POST:
        raise Refused(f"A post can have {SHORTEST_POST} to {LONGEST_POST:,} characters.")
    if any(runtime.posting is None or wish.place_id not in runtime.posting.places for wish in body.places):
        raise Refused(NO_SUCH_PLACE)
    text = TextSettings(posts=body.posts, characters=body.characters)
    # Research looks for as many facts as a video of this length tells, about one in ten seconds.
    seconds = max(30, 10 * body.posts)
    spec = _spec(body, about, tuple(body.places), *await one_place_for_all(request), seconds=seconds, text=text)
    return await _begin(runtime, spec, who)


@router.post("/slides", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def start_slides(body: StartSlidesRequest, request: Request, who: Actor = Depends(owner_only)) -> dict[str, Any]:
    """Have slides made from facts that are looked up and checked: a cover, one fact on each, and the sources last. With
    `every` again and again."""
    runtime = _runtime(request)
    _need_a_studio(runtime, NO_WRITER)
    about = _in_few_words(body.about, "text")
    if not FEWEST_SLIDES <= body.slides <= MOST_SLIDES:
        raise Refused(f"There can be {FEWEST_SLIDES} to {MOST_SLIDES} slides, with the cover and the sources.")
    if any(runtime.posting is None or wish.place_id not in runtime.posting.places for wish in body.places):
        raise Refused(NO_SUCH_PLACE)
    text = TextSettings(posts=body.slides, slides=True)
    # Research looks for as many facts as a video of this length tells, about one in ten seconds.
    seconds = max(30, 10 * text.most_told)
    spec = _spec(body, about, tuple(body.places), *await one_place_for_all(request), seconds=seconds, text=text)
    return await _begin(runtime, spec, who)


@router.post("/channels", status_code=status.HTTP_202_ACCEPTED)
@_errors
async def start_channel(
    body: StartChannelRequest, request: Request, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """Begin a channel: from now on it makes one post after another by itself, and asks a person before each goes out."""
    runtime = _runtime(request)
    _need_a_studio(runtime, NO_TOOLS)
    about = _in_few_words(body.about, "channel")
    _look_at_seconds(body.seconds)
    if any(runtime.posting is None or wish.place_id not in runtime.posting.places for wish in body.places):
        raise Refused(NO_SUCH_PLACE)
    channel = ChannelSettings(
        forms=body.forms, posts=body.posts, characters=body.characters, times=body.times,
        time_zone=body.time_zone if body.times else None,
    )
    spec = _spec(
        body, about, tuple(body.places), *await one_place_for_all(request), seconds=body.seconds, channel=channel
    )
    _check_goal(runtime, spec)
    if spec.at is not None:
        return {"goal": _goal_view(await runtime.store.create_goal(spec, who=who.label)), "cycle": None}
    goal, cycle = await begin_run(runtime, spec, who)
    return {"goal": _goal_view(goal), "cycle": await _cycle_view(runtime, cycle)}


@router.post("/goals/{goal_id}/channel")
@_errors
async def change_channel(
    goal_id: str, body: ChangeChannelRequest, request: Request, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """Change what a channel is about, its places, forms or times. What was learned stays. What was allowed ahead of time
    ends, since that was for the channel as it was."""
    runtime = _runtime(request)
    goal = await runtime.store.get_goal(_id(goal_id))
    if goal.spec.channel is None or goal.spec.video_intent is None:
        raise Refused("This goal has one topic of its own and is no channel.")
    if not body.model_fields_set:
        raise Refused("Say what is to be changed of the channel.")
    given = body.model_dump(include={"forms", "times", "time_zone", "posts", "characters"}, exclude_none=True)
    kept = goal.spec.channel.model_dump() | given
    if body.times == ():
        kept["time_zone"] = None
    changes: dict[str, object] = {"channel": ChannelSettings.model_validate(kept)}
    if body.places is not None:
        changes["places"] = tuple(body.places)
    if body.about is not None:
        about = _in_few_words(body.about, "channel")
        changes |= {"niche": about, "video_intent": goal.spec.video_intent.model_copy(update={"objective": about})}
    _check_goal(runtime, goal.spec.model_copy(update=changes))
    changed = await runtime.store.set_fields(goal.goal_id, changes, who=who.label)
    if changed.spec.niche != goal.spec.niche:  # what it found was about the other field
        await runtime.ideas.let_go(goal.goal_id, runtime.panic.now(), ("news", "question"))
    gone = {wish.place_id for wish in goal.spec.places} - {wish.place_id for wish in changed.spec.places}
    if gone and runtime.posting is not None:
        for cycle_id in await runtime.posting.leave(goal.goal_id, gone, who=who.label):
            await _look_at_posts(runtime, cycle_id)
    return _goal_view(changed)


@router.get("/report")
@_errors
async def report(
    request: Request,
    days: Annotated[int, Query(ge=1, le=60)] = 7,
    time_zone: Annotated[str, Query(max_length=100)] = "UTC",
    _: Actor = Depends(actor),
) -> dict[str, Any]:
    """What went out in the last days and how it does, what was learned, what comes next, and what needs the owner."""
    return await report_view(_runtime(request), days=days, time_zone=time_zone)


def _need_a_studio(runtime: BaseRuntime, without: str) -> None:
    if runtime.studio is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{without[:-1]}, so nothing was started. Give the stack its tools and start it again.",
        )


async def _begin(runtime: BaseRuntime, spec: GoalSpec, who: Actor) -> dict[str, Any]:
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


def _in_few_words(about: str, what: str) -> str:
    about = " ".join(about.split())
    if not about:
        raise Refused(f"Say in a few words what the {what} should be about.")
    if len(about) > _LONGEST:
        raise Refused(f"Say it in {_LONGEST} letters at most. Yours has {len(about)}.")
    return about


def _look_at_seconds(seconds: int) -> None:
    if not _SHORTEST_SECONDS <= seconds <= _LONGEST_SECONDS:
        raise Refused(f"A video can have {_SHORTEST_SECONDS} to {_LONGEST_SECONDS} seconds.")


def _look_at_the_order(runtime: BaseRuntime, body: StartVideoRequest) -> None:
    _look_at_seconds(body.seconds)
    if body.post_to is None and body.post_at is not None:
        raise Refused("A time for the post goes only with a place to post to.")
    if body.post_to is not None and (runtime.posting is None or body.post_to not in runtime.posting.places):
        raise Refused(NO_SUCH_PLACE)


def _spec(
    body: StartVideoRequest | StartTextRequest | StartSlidesRequest | StartChannelRequest,
    about: str,
    places: tuple[PlaceWish, ...],
    workspace_id: str,
    program_id: str,
    *,
    seconds: int = 30,
    text: TextSettings | None = None,
    channel: ChannelSettings | None = None,
) -> GoalSpec:
    """The goal that such an order stands for. Nothing is ever paid for it, and nothing is posted without a person."""
    asked: tuple[Gate, ...] = ()
    if places:
        asked = ("evidence", "create", "publish") if body.ask_first else ("publish",)
    elif body.ask_first:
        asked = ("evidence", "create")
    mode = "draft" if not places else "approval" if body.ask_first else "autonomous"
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
        time_zone=body.time_zone if body.at is not None else None,
        max_cycles=None if body.every is not None else 1,
        text=text,
        channel=channel,
        video_intent=VideoIntent(
            objective=about,
            visual_style="documentary",
            audience="people who are new to this",
            language="en",
            region="US",
            duration_seconds=seconds,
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
