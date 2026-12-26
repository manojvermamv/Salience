"""Videos of the base: the tools that make them, what was made, and a person's changes."""

import asyncio
import logging
import os
import tempfile
from collections.abc import Awaitable, Callable
from functools import wraps
from pathlib import Path
from typing import Annotated, Any, ParamSpec, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from salience.api.routes.base import _advance_saved, _cycle_view, _errors, _id, _runtime, actor, owner_only, viewer
from salience.base.contracts import Actor
from salience.base.home import posts_of
from salience.base.library_view import library_view
from salience.base.payloads import CycleData, SlideShown, is_about_posts
from salience.base.pictures import picture_size
from salience.base.runtime import BaseRuntime
from salience.base.video_view import facts_of, file_of, for_buttons, render_of, video_view
from salience.shared.clock import utcnow
from salience.studio.board import Studio, ToolsUnavailable
from salience.studio.contracts import Sha256
from salience.studio.files import HALF_WRITTEN, FileLost, FileTrouble
from salience.studio.library import Kind
from salience.studio.production import (
    AcceptVideo,
    Change,
    ChangeRefused,
    ChooseTake,
    ConfirmCharacters,
    ConfirmWords,
    Production,
    Render,
    SettleUnknown,
)
from salience.studio.scenes import scene_from, scenes_listed
from salience.studio.store import CannotRead
from salience.told import NotFound

router = APIRouter(prefix="/v1/base", tags=["base"])

NO_STUDIO = "This installation has no tools to make videos."
STUDIO_FOLDER = "The studio's folder cannot be read or written here."
NOTHING_MADE = "This video has no finished file yet."
NOT_ITS_FILE = "This video has no such file."
NOT_A_PICTURE = "Send a picture as PNG, JPEG or WebP."
_LARGEST_PICTURE = 20_000_000  # bytes
TOO_LARGE = f"A picture can have {_LARGEST_PICTURE // 1_000_000} MB at most."

# With these a person takes on themselves what a check could not say.
_IN_PERSON = (AcceptVideo, ChooseTake, ConfirmCharacters, ConfirmWords, SettleUnknown)
ONLY_IN_PERSON = "Only a person can answer for that, and no agent. Ask the owner to."

logger = logging.getLogger("salience.api.videos")

P = ParamSpec("P")
R = TypeVar("R")


class ChangesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    changes: list[Change] = Field(max_length=100)

    @field_validator("changes", mode="before")
    @classmethod
    def scenes_that_there_are(cls, changes: Any) -> Any:
        """A scene with a wrong name or other parameters is told in a sentence, as in the terminal."""
        for one in changes if isinstance(changes, list) else []:
            scene = one.get("scene") if isinstance(one, dict) and one.get("kind") == "set_scene" else None
            if isinstance(scene, dict):
                try:
                    scene_from(str(scene.get("scene", "")), {k: v for k, v in scene.items() if k != "scene"})
                except ValueError as error:
                    raise HTTPException(422, str(error)) from None
        return changes


def _studio_errors(handler: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """What only the studio raises, as answers. Each of these is already a sentence for a person."""

    @wraps(handler)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await handler(*args, **kwargs)
        except ChangeRefused as error:
            raise HTTPException(422, str(error)) from error
        except FileLost as error:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
        except FileTrouble as error:
            raise HTTPException(status.HTTP_507_INSUFFICIENT_STORAGE, str(error)) from error
        except (CannotRead, ToolsUnavailable) as error:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from error
        except OSError as error:
            if error.errno is None or isinstance(error, (ConnectionError, TimeoutError)):
                raise  # not about a file
            # Without the path, which is nobody's business: a wrong setting could make it that of a secret.
            logger.error("the studio's folder: %s, %s", type(error).__name__, os.strerror(error.errno))
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STUDIO_FOLDER) from None

    return wrapper


def _studio(request: Request) -> Studio:
    studio = _runtime(request).studio
    if studio is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_STUDIO)
    return studio


@router.get("/tools")
@_errors
@_studio_errors
async def list_tools(request: Request, _: Actor = Depends(actor)) -> list[dict[str, Any]]:
    """The worker's tools and whether each can be used, as it found out last. None on a stack without a studio."""
    studio = _runtime(request).studio
    return [] if studio is None else await studio.tools.states()


@router.get("/scenes")
async def list_scenes(_: Actor = Depends(actor)) -> list[dict[str, Any]]:
    """The scenes that can be drawn for a shot, each with what it is told, when the words allow it, and an example."""
    return scenes_listed()


@router.get("/library")
@_errors
@_studio_errors
async def library(
    request: Request,
    kind: Kind | None = None,
    words: Annotated[str, Query(max_length=200)] = "",
    most: Annotated[int, Query(ge=1, le=500)] = 24,
    _: Actor = Depends(actor),
) -> dict[str, Any]:
    """Everything that videos here were made of and what came out, newest first: whose it is, and which videos use it."""
    studio = _runtime(request).studio
    if studio is None:
        return {"says": NO_STUDIO, "kinds": {}, "items": [], "more": False}
    return await library_view(studio.videos, kind=kind, words=words, most=most)


@router.get("/videos/{production_id}")
@_errors
@_studio_errors
async def get_video(
    production_id: str, request: Request, commands: bool = True, _: Actor = Depends(actor)
) -> dict[str, Any]:
    """With `commands=false` its sentences come without the terminal's commands, for whoever has buttons for them."""
    view = await _view(_runtime(request), _studio(request), _id(production_id))
    return view if commands else for_buttons(view)


@router.get("/videos/{production_id}/file")
@_errors
@_studio_errors
async def get_file(
    production_id: str, request: Request, sha256: Sha256 | None = None, _: Actor = Depends(viewer)
) -> FileResponse:
    """The newest finished file, whether it passed its checks or not, or with `sha256` an earlier one or the file of a
    take, to look at before choosing, or the picture that is shown before it plays, or one of its slides. Whether a file passed is in the video's own view."""
    studio, production_id = _studio(request), _id(production_id)
    known = await file_of(studio.videos, production_id, sha256)
    if known is None and sha256 is not None and await _is_picture(_runtime(request), studio, production_id, sha256):
        known = sha256
    if known is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOTHING_MADE if sha256 is None else NOT_ITS_FILE)
    path, media_type = await asyncio.to_thread(_found, studio, known)
    return FileResponse(path, media_type=media_type, headers={"X-Content-Type-Options": "nosniff"})


@router.get("/videos/{production_id}/captions")
@_errors
@_studio_errors
async def get_captions(
    production_id: str, request: Request, sha256: Sha256 | None = None, _: Actor = Depends(viewer)
) -> Response:
    """Of the newest finished file, or of the one with this hash."""
    studio = _studio(request)
    render = await _render(studio, _id(production_id), sha256)
    if render.captions_sha256 is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This video has no captions, since nothing is said in it.")
    path, _media = await asyncio.to_thread(_found, studio, render.captions_sha256)
    return Response(await asyncio.to_thread(path.read_bytes), media_type="text/vtt")


@router.get("/videos/{production_id}/credits")
@_errors
@_studio_errors
async def get_credits(
    production_id: str, request: Request, sha256: Sha256 | None = None, _: Actor = Depends(actor)
) -> PlainTextResponse:
    """Who made what is in the video, one sentence or more on each line. They belong wherever it is shown."""
    render = await _render(_studio(request), _id(production_id), sha256)
    return PlainTextResponse("".join(f"{line}\n" for line in render.credits))


async def _render(studio: Studio, production_id: str, sha256: str | None) -> Render:
    render = await render_of(studio.videos, production_id, sha256)
    if render is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOTHING_MADE if sha256 is None else NOT_ITS_FILE)
    return render


async def _view(runtime: BaseRuntime, studio: Studio, production_id: str) -> dict[str, Any]:
    view = await video_view(studio.videos, production_id, await _pictures(runtime, studio, production_id))
    video, posts, slides = await studio.videos.get(production_id), [], []
    if video.cycle_id is not None:
        cycle = await runtime.store.get_cycle(video.cycle_id)
        posts = await posts_of(runtime, await runtime.store.get_goal(cycle.goal_id), cycle)
        slides = slides_of(cycle.data)
    return view | {"facts": await _facts(runtime, video), "posts": posts, "slides": slides}


async def _facts(runtime: BaseRuntime, video: Production) -> list[dict[str, Any]]:
    if runtime.evidence is None or not video.claim_ids:
        return []
    claims = await runtime.evidence.claims_for(video.workspace_id, video.content_program_id, video.claim_ids)
    return facts_of(video, claims, utcnow())


async def _pictures(runtime: BaseRuntime, studio: Studio, production_id: str) -> dict[str, str]:
    """The picture that is shown before it plays, by the finished file that it was made of: the one of now, and each that
    somebody was asked about."""
    cycle_id = (await studio.videos.get(production_id)).cycle_id
    if cycle_id is None:
        return {}
    cycle = await runtime.store.get_cycle(cycle_id)
    requests = await runtime.store.list_approvals(cycle_id=cycle_id)
    asked = [one.subject for one in requests if is_about_posts(one.subject)]
    named = [(one.get("video_sha256", ""), one.get("picture_sha256")) for one in asked]
    named.append((cycle.data.get("video_sha256", ""), cycle.data.get("picture_sha256")))
    return {file: picture for file, picture in named if picture is not None}


async def _is_picture(runtime: BaseRuntime, studio: Studio, production_id: str, sha256: str) -> bool:
    """Whether it is a picture that goes with the video, or a slide: of now, or one that somebody was asked about."""
    if sha256 in (await _pictures(runtime, studio, production_id)).values():
        return True
    cycle_id = (await studio.videos.get(production_id)).cycle_id
    if cycle_id is None:
        return False
    cycle = await runtime.store.get_cycle(cycle_id)
    asked = [one.subject for one in await runtime.store.list_approvals(cycle_id=cycle_id) if is_about_posts(one.subject)]
    shown = [*slides_of(cycle.data), *(slide for one in asked for slide in one.get("slides", []))]
    return any(slide["sha256"] == sha256 for slide in shown)


def slides_of(data: CycleData) -> list[SlideShown]:
    """The slides that a cycle has drawn; none where it made something else."""
    return data["words"].get("slides", []) if "words" in data else []


def _found(studio: Studio, sha256: str) -> tuple[Path, str]:
    """A kept file and what it is. The first look at a file reads all of it."""
    path = studio.files.path(sha256)
    return path, _media_type(path)


@router.post("/videos/{production_id}/changes", status_code=status.HTTP_202_ACCEPTED)
@_errors
@_studio_errors
async def change_video(
    production_id: str, body: ChangesRequest, request: Request, who: Actor = Depends(owner_only)
) -> dict[str, Any]:
    """Make all of these changes or none, and have the cycle plan the video again. Answers with both."""
    if not who.is_person and any(isinstance(change, _IN_PERSON) for change in body.changes):
        raise HTTPException(status.HTTP_403_FORBIDDEN, ONLY_IN_PERSON)
    studio, runtime, production_id = _studio(request), _runtime(request), _id(production_id)
    changed = await runtime.orchestrator.change_video(
        production_id, who, expected_revision=body.expected_revision, changes=body.changes
    )
    if changed.cycle_id is None:
        raise NotFound(production_id)
    cycle = await _advance_saved(runtime, changed.cycle_id) or await runtime.store.get_cycle(changed.cycle_id)
    return {"video": await _view(runtime, studio, production_id), "cycle": await _cycle_view(runtime, cycle)}


@router.post("/files", status_code=status.HTTP_201_CREATED)
@_errors
@_studio_errors
async def add_file(request: Request, _: Actor = Depends(owner_only)) -> dict[str, str]:
    """Keep a character's picture, sent as the body. Its hash is what a goal's cast names."""
    studio = _studio(request)
    # In the studio's own folder, and by a name that is tidied up there after a crash.
    studio.files.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=HALF_WRITTEN, dir=studio.files.root)
    path = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as file:
            size = 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > _LARGEST_PICTURE:
                    raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, TOO_LARGE)
                file.write(chunk)
        if await asyncio.to_thread(picture_size, path) is None:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, NOT_A_PICTURE)
        return {"sha256": await studio.files.keep(path)}
    finally:
        path.unlink(missing_ok=True)


def _media_type(path: Path) -> str:
    """What a kept file is, by how it begins: its name is only a hash."""
    with path.open("rb") as file:
        start = file.read(16)
    if start[4:8] == b"ftyp":
        return "video/mp4"
    if start.startswith(b"RIFF"):
        return {b"WAVE": "audio/wav", b"WEBP": "image/webp"}.get(start[8:12], "application/octet-stream")
    kinds = {
        b"\x1aE\xdf\xa3": "video/webm",
        b"OggS": "application/ogg",
        b"ID3": "audio/mpeg",
        b"\xff\xfb": "audio/mpeg",
        b"\x89PNG\r\n\x1a\n": "image/png",
        b"\xff\xd8\xff": "image/jpeg",
    }
    return next((kind for sign, kind in kinds.items() if start.startswith(sign)), "application/octet-stream")
