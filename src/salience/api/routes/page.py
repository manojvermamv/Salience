"""The page on which a person runs the base, and how it signs in (`sessions`). Everything it shows and does goes through
the routes that everybody else uses."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, StringConstraints

from salience.api.routes.base import bearer, bearer_hash, by_the_page
from salience.api.sessions import COOKIE_PATH, SESSION_DAYS, Sessions, cookie_name, is_here, require_the_page
from salience.base.contracts import Actor

router = APIRouter()

CODE_NOT_GOOD = (
    "This way in was used already or is older than a minute. Type `content base open` in the terminal once more."
)
ONLY_A_PERSON_OPENS = "Only a person can open the page."
_FOLDER = Path(__file__).resolve().parents[1] / "page"
_FILES = {"page.css": "text/css", "page.js": "text/javascript", "icon.svg": "image/svg+xml"}
_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-cache",
}


class CodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Annotated[str, StringConstraints(max_length=200)]


def _sessions(request: Request) -> Sessions:
    sessions: Sessions = request.app.state.sessions
    return sessions


def _file(request: Request, name: str, media_type: str) -> FileResponse:
    if not is_here(request):  # such as through a tunnel that shows only the owner's videos to others
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    return FileResponse(_FOLDER / name, media_type=media_type, headers=_HEADERS)


@router.get("/", include_in_schema=False)
async def show_page(request: Request) -> FileResponse:
    return _file(request, "page.html", "text/html")


@router.get("/page/{name}", include_in_schema=False)
async def page_file(name: str, request: Request) -> FileResponse:
    if name not in _FILES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    return _file(request, name, _FILES[name])


@router.post("/v1/base/session/code", status_code=status.HTTP_201_CREATED, tags=["base"])
async def new_code(request: Request, who: Actor = Depends(bearer)) -> dict[str, str]:
    """A code that opens the page once, within a minute. Only for the token itself, and only for a person."""
    if not who.is_person:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ONLY_A_PERSON_OPENS)
    return {"code": _sessions(request).new_code(None if who.kind == "owner" else bearer_hash(request))}


@router.post("/v1/base/session", tags=["base"])
async def open_session(body: CodeRequest, request: Request) -> Response:
    """Swap a code for the page's cookie and the key that goes with it. Neither is worth anything alone."""
    require_the_page(request)
    opened = _sessions(request).open_with(body.code)
    if opened is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, CODE_NOT_GOOD)
    cookie, key = opened
    answer = JSONResponse({"key": key}, headers={"Cache-Control": "no-store"})
    answer.set_cookie(
        cookie_name(request), cookie, max_age=SESSION_DAYS * 86_400, path=COOKIE_PATH, httponly=True, samesite="strict"
    )
    return answer


@router.delete("/v1/base/session", status_code=status.HTTP_204_NO_CONTENT, tags=["base"])
async def end_session(request: Request, _: Actor = Depends(by_the_page)) -> Response:
    name = cookie_name(request)
    _sessions(request).end(request.cookies.get(name, ""))
    answer = Response(status_code=status.HTTP_204_NO_CONTENT)
    answer.delete_cookie(name, path=COOKIE_PATH, httponly=True, samesite="strict")
    return answer
