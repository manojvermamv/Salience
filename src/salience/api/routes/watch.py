"""The owner's own page as people see it: one page for each video, each text and each set of slides, a
list, a feed, and a count of plays.

Everything is made from the files that `posting/places/own_page.py` keeps. A page brings nothing from anywhere else,
sets no cookies, and nothing about a visitor is written down: a play is a one-time number and the seconds
watched, and a text counts as read when it was open for as long. The
API has to be started without an access log for that, because one would hold visitors' and pages' addresses.
"""

from __future__ import annotations

import base64
import re
import secrets
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from salience.posting.places.files import picture_type
from salience.posting.places.own_page import (
    AI_LABEL,
    AnyPage,
    CREDITS,
    SHORTEST_PLAY_SECONDS,
    Page,
    Pages,
    SlidePage,
    TextPage,
    below_the_title,
    is_shown_at,
    slide_file,
)

_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",  # or a link in the credits would give away an address meant for few
    "Cross-Origin-Resource-Policy": "same-origin",
}
_FEED_LENGTH = 50
_PLAY_LIMIT = 1_000  # bytes
_NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


class _Play(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    number: str = Field(max_length=200)
    seconds: float = Field(ge=0, allow_inf_nan=False)


class _PlainRoute(APIRoute):
    """Gives every answer the same careful headers, and a refusal as a page a person can read."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def careful(request: Request) -> Response:
            try:
                response = await handler(request)
            except HTTPException as error:
                response = _html(error.detail, f"<h1>{escape(error.detail)}</h1>", status=error.status_code)
                response.headers.update(error.headers or {})
            response.headers.update(_HEADERS)
            return response

        return careful


def watch_router(folder: Path, address: str = "") -> APIRouter:
    """The pages in `folder`. The app's `control_token` is the owner's; without one, nobody is the owner.

    `address` is where the site can be reached; empty is this computer. At a public one, a page that was not allowed for
    it is only for the owner.
    """
    address = address.rstrip("/") or "http://127.0.0.1"
    router = APIRouter(prefix="/watch", tags=["watch"], route_class=_PlainRoute, include_in_schema=False)
    pages = Pages(folder)

    async def allowed(slug: str, request: Request) -> AnyPage:
        page = await run_in_threadpool(pages.find, slug)
        if page is None:
            raise HTTPException(404, "There is no such page.")
        is_for_owner = page.who_can_see == "only_me" or not is_shown_at(page, address)
        if is_for_owner and not _is_owner(request):
            # Basic as well as a bearer token, because that is how a browser can ask its user without a cookie.
            how = {"WWW-Authenticate": 'Basic realm="Your own page", charset="UTF-8"'}
            raise HTTPException(401, "Only the owner can see this.", how)
        return page

    async def file(slug: str, name: str, request: Request, kind: str | None = None) -> Response:
        page = await allowed(slug, request)
        path = pages.file(slug, name)
        media_type = kind or await run_in_threadpool(picture_type, path)
        if media_type is None or not path.is_file():
            raise HTTPException(404, "There is no such file.")
        is_for_owner = page.who_can_see == "only_me" or not is_shown_at(page, address)
        keeping = "private, no-store" if is_for_owner else "no-cache"
        return FileResponse(path, media_type=media_type, headers={"Cache-Control": keeping})

    async def public() -> list[tuple[str, AnyPage]]:
        every = await run_in_threadpool(pages.every)
        return [(slug, page) for slug, page in every if page.who_can_see == "everyone" and is_shown_at(page, address)]

    @router.get("")
    async def all_videos() -> Response:
        return _list(await public())

    @router.get("/feed.xml")
    async def feed(request: Request) -> Response:
        return _feed((await public())[:_FEED_LENGTH], f"{str(request.base_url).rstrip('/')}/watch")

    @router.get("/{slug}")
    async def one_page(slug: str, request: Request) -> Response:
        page = await allowed(slug, request)
        number = pages.new_number(slug, page)
        if isinstance(page, SlidePage):
            return _slides(slug, page, number)
        return _video(slug, page, number) if isinstance(page, Page) else _text(slug, page, number)

    @router.get("/{slug}/video.mp4")
    async def video(slug: str, request: Request) -> Response:
        return await file(slug, "video.mp4", request, "video/mp4")

    @router.get("/{slug}/captions.vtt")
    async def captions(slug: str, request: Request) -> Response:
        return await file(slug, "captions.vtt", request, "text/vtt")

    @router.get("/{slug}/picture.jpg")
    async def picture(slug: str, request: Request) -> Response:
        return await file(slug, "picture.jpg", request)

    @router.get("/{slug}/slide-{number}.jpg")
    async def slide(slug: str, number: int, request: Request) -> Response:
        return await file(slug, slide_file(number), request)

    @router.post("/{slug}/plays")
    async def played(slug: str, request: Request) -> Response:
        page = await allowed(slug, request)
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > _PLAY_LIMIT:
                raise HTTPException(413, "That is too long.")
        try:
            play = _Play.model_validate_json(body)
        except ValidationError:
            raise HTTPException(400, "That is not a play.") from None
        if not await run_in_threadpool(pages.count_play, slug, page, play.number, play.seconds):
            raise HTTPException(400, "That number is not from this page.")
        return Response(status_code=204)

    return router


def _is_owner(request: Request) -> bool:
    token = str(getattr(request.app.state, "control_token", "") or "")
    if not token.strip():
        return False
    scheme, _, given = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "basic":
        try:
            given = base64.b64decode(given, validate=True).decode().partition(":")[2]
        except ValueError:
            return False
    elif scheme.lower() != "bearer":
        return False
    return secrets.compare_digest(given.encode(), token.encode())


# --- What it looks like

_STYLE = """
:root { color-scheme: light dark; --ink: #1b1b1b; --soft: #595959; --paper: #fff; --line: #dcdcdc; --link: #0a55c4 }
@media (prefers-color-scheme: dark) {
  :root { --ink: #ececec; --soft: #a9a9a9; --paper: #151515; --line: #3a3a3a; --link: #8ab4f8 }
}
* { box-sizing: border-box }
body { margin: 0; background: var(--paper); color: var(--ink); font: 1.0625rem/1.6 system-ui, sans-serif;
  overflow-wrap: anywhere }
main { max-width: 68rem; margin: 0 auto; padding: 1rem 1rem 3rem }
nav { margin-bottom: .75rem }
a { color: var(--link) }
a:focus-visible, video:focus-visible { outline: 3px solid var(--link); outline-offset: 2px }
h1 { margin: 1.25rem 0 .25rem; font-size: clamp(1.4rem, 5vw, 2rem); line-height: 1.25 }
h2 { margin: 0; font-size: 1rem }
video { display: block; margin: 0 auto; background: #000; border-radius: .5rem;
  width: min(100%, calc(85vh * var(--w) / var(--h))); aspect-ratio: var(--w) / var(--h) }
.a9x16 { --w: 9; --h: 16 } .a16x9 { --w: 16; --h: 9 } .a1x1 { --w: 1; --h: 1 } .a4x5 { --w: 4; --h: 5 }
article > :not(video) { max-width: 44rem }
.facts { margin: 0; color: var(--soft) }
.label { margin-left: .5rem; padding: .1rem .5rem; border: 1px solid var(--line); border-radius: 1rem;
  font-size: .9rem; white-space: nowrap }
.words { margin: 1.25rem 0; white-space: pre-wrap }
.unseen { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%) }
.start { display: -webkit-box; -webkit-line-clamp: 6; -webkit-box-orient: vertical; overflow: hidden;
  margin-bottom: .5rem; font-weight: 400; color: var(--ink); white-space: pre-wrap }
.slides { display: flex; gap: .75rem; margin: 0; padding: 0 0 .5rem; overflow-x: auto; scroll-snap-type: x mandatory }
.slides li { flex: 0 0 min(100%, calc(80vh * 4 / 5)); scroll-snap-align: start }
.slides img { height: auto; aspect-ratio: 4 / 5; margin: 0 }
.slides:focus-visible { outline: 3px solid var(--link); outline-offset: 2px }
article > .slides { max-width: none }
.credits { padding-top: 1rem; border-top: 1px solid var(--line); color: var(--soft); font-size: .95rem }
.credits .words { margin: .25rem 0 0 }
ul, ol { list-style: none; margin: 1.5rem 0; padding: 0; display: grid; gap: 1.5rem;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 16rem), 1fr)) }
li a { display: block; font-weight: 600; text-decoration: none }
li a:hover { text-decoration: underline }
li img, li .blank { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: contain; margin-bottom: .5rem;
  background: #000; border-radius: .5rem }
"""

# `played` holds the parts that were really played, so dragging the slider does not count as watching.
_SCRIPT = f"""
const video = document.querySelector("video");
let told = 0;
function tell() {{
  let seconds = 0;
  for (let part = 0; part < video.played.length; part++) {{
    seconds += video.played.end(part) - video.played.start(part);
  }}
  if (seconds < {SHORTEST_PLAY_SECONDS} || seconds <= told) return;
  told = seconds;
  navigator.sendBeacon(video.dataset.plays, JSON.stringify({{ number: video.dataset.number, seconds }}));
}}
video.addEventListener("ended", tell);
addEventListener("pagehide", tell);
document.addEventListener("visibilitychange", () => {{ if (document.hidden) tell(); }});
"""


# A text counts as read once, when it was open and in front for as long as a video has to be watched.
_READ = f"""
const text = document.querySelector("[data-plays]");
let left = {SHORTEST_PLAY_SECONDS} * 1000, since = 0, waiting = 0;
function look() {{
  clearTimeout(waiting);
  if (since) left -= performance.now() - since;
  since = document.hidden ? 0 : performance.now();
  if (since && left > 0) waiting = setTimeout(tell, left);
}}
function tell() {{
  left = 0;
  document.removeEventListener("visibilitychange", look);
  navigator.sendBeacon(text.dataset.plays, JSON.stringify({{ number: text.dataset.number, seconds: {SHORTEST_PLAY_SECONDS} }}));
}}
document.addEventListener("visibilitychange", look);
look();
"""


def _html(title: str, body: str, *, head: str = "", script: str = "", status: int = 200) -> HTMLResponse:
    nonce = secrets.token_urlsafe(16)
    scripts = f'<script nonce="{nonce}">{script}</script>' if script else ""
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
{head}<style nonce="{nonce}">{_STYLE}</style>
</head>
<body>
<main>
{body}
</main>
{scripts}</body>
</html>
"""
    policy = (
        f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; img-src 'self'; "
        "media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    return HTMLResponse(page, status, {"Content-Security-Policy": policy, "Cache-Control": "no-store"})


def _video(slug: str, page: Page, number: str) -> Response:
    language = escape(page.language)
    poster = f' poster="{slug}/picture.jpg"' if page.picture else ""
    # What is in the picture is offered, and not shown a second time. Older pages do not say it, and all of them are
    # videos of the studio, which letters every caption.
    shown = " default" if page.captions_in_picture is False else ""
    track = (
        f'<track kind="captions" src="{slug}/captions.vtt" srclang="{language}" label="Captions"{shown}>\n'
        if page.captions
        else ""
    )
    label = f' <span class="label">{AI_LABEL}</span>' if page.made_with_ai else ""
    text = f'<div class="words" dir="auto" lang="{language}">{escape(page.text)}</div>\n' if page.text else ""
    thanks = (
        f'<section class="credits">\n<h2>{CREDITS}</h2>\n<div class="words" dir="auto">{escape(page.credits)}</div>\n'
        "</section>\n"
        if page.credits
        else ""
    )
    body = f"""<nav><a href="../watch">All videos</a></nav>
<article>
<video class="a{page.aspect.replace(":", "x")}" controls playsinline preload="metadata"{poster} \
data-plays="{slug}/plays" data-number="{number}">
<source src="{slug}/video.mp4" type="video/mp4">
{track}<a href="{slug}/video.mp4">Open the video</a>
</video>
<h1 dir="auto" lang="{language}">{escape(page.title)}</h1>
<p class="facts">{_date(page.posted_at)}{label}</p>
{text}{thanks}</article>"""
    return _html(page.title, body, head=_hidden(page), script=_SCRIPT)


def _hidden(page: AnyPage) -> str:
    return "" if page.who_can_see == "everyone" else '<meta name="robots" content="noindex">\n'


def _text(slug: str, page: TextPage, number: str) -> Response:
    language = escape(page.language)
    label = f' <span class="label">{AI_LABEL}</span>' if page.made_with_ai else ""
    body = f"""<nav><a href="../watch">All posts</a></nav>
<article data-plays="{slug}/plays" data-number="{number}">
<h1 class="unseen" dir="auto" lang="{language}">{escape(page.title)}</h1>
<div class="words" dir="auto" lang="{language}">{escape(page.text)}</div>
<p class="facts">{_date(page.posted_at)}{label}</p>
</article>"""
    return _html(page.title, body, head=_hidden(page), script=_READ)


def _slides(slug: str, page: SlidePage, number: str) -> Response:
    language = escape(page.language)
    label = f' <span class="label">{AI_LABEL}</span>' if page.made_with_ai else ""
    pictures = "\n".join(
        f'<li><img src="{slug}/{slide_file(at)}" alt="{escape(says)}" width="1080" height="1350"></li>'
        for at, says in enumerate(page.slides, 1)
    )
    # With the keyboard they can only be moved when the list itself can be reached.
    body = f"""<nav><a href="../watch">All posts</a></nav>
<article data-plays="{slug}/plays" data-number="{number}">
<ol class="slides" tabindex="0" role="list" aria-label="{len(page.slides)} slides" lang="{language}">
{pictures}
</ol>
<h1 dir="auto" lang="{language}">{escape(page.title)}</h1>
<p class="facts">{_date(page.posted_at)}{label}</p>
<div class="words" dir="auto" lang="{language}">{escape(page.text)}</div>
</article>"""
    return _html(page.title, body, head=_hidden(page), script=_READ)


def _list(shown: list[tuple[str, AnyPage]]) -> Response:
    entries = []
    for slug, page in shown:
        begins = f'<li><a href="watch/{slug}" dir="auto" lang="{escape(page.language)}">'
        if isinstance(page, TextPage):
            start = f'<span class="start">{escape(page.text[:600])}</span>'
            entries.append(f'{begins}{start}</a>\n<p class="facts">{_date(page.posted_at)}</p></li>')
            continue
        if isinstance(page, SlidePage):
            cover = f'<img src="watch/{slug}/{slide_file(1)}" alt="" loading="lazy">'
            entries.append(f'{begins}{cover}{escape(page.title)}</a>\n<p class="facts">{_date(page.posted_at)}</p></li>')
            continue
        picture = (
            f'<img src="watch/{slug}/picture.jpg" alt="" loading="lazy">'
            if page.picture
            else '<span class="blank"></span>'
        )
        entries.append(
            f'{begins}{picture}{escape(page.title)}</a>\n'
            f'<p class="facts">{_date(page.posted_at)} · {_length(page.seconds)}</p></li>'
        )
    videos = "<ul>\n" + "\n".join(entries) + "\n</ul>" if entries else "<p>Nothing has been posted yet.</p>"
    title = "Posts" if any(not isinstance(page, Page) for _, page in shown) else "Videos"
    feed = f'<link rel="alternate" type="application/atom+xml" title="{title}" href="watch/feed.xml">\n'
    return _html(title, f'<h1>{title}</h1>\n{videos}\n<p><a href="watch/feed.xml">Feed</a></p>', head=feed)


def _date(when: datetime) -> str:
    when = when.astimezone()  # this machine's own time zone, which is the owner's
    return f'<time datetime="{when.isoformat(timespec="seconds")}">{when.day} {when:%B %Y}</time>'


def _length(seconds: float) -> str:
    whole = max(1, round(seconds))
    return f"{whole // 60}:{whole % 60:02}"


def _feed(shown: list[tuple[str, AnyPage]], address: str) -> Response:
    feed = ElementTree.Element("feed", xmlns="http://www.w3.org/2005/Atom")

    def add(parent: ElementTree.Element, name: str, text: str | None = None, **attributes: str) -> ElementTree.Element:
        element = ElementTree.SubElement(parent, name, attributes)
        # XML has no way to write some characters, not even escaped.
        element.text = None if text is None else _NOT_XML.sub("", text)
        return element

    newest = shown[0][1].posted_at if shown else datetime.now(UTC)
    add(feed, "id", uuid5(NAMESPACE_URL, address).urn)
    title = "Posts" if any(not isinstance(page, Page) for _, page in shown) else "Videos"
    add(feed, "title", title)
    add(feed, "updated", newest.isoformat())
    add(add(feed, "author"), "name", title)
    add(feed, "link", rel="self", type="application/atom+xml", href=f"{address}/feed.xml")
    add(feed, "link", rel="alternate", type="text/html", href=address)
    for slug, page in shown:
        entry = add(feed, "entry")
        add(entry, "id", uuid5(NAMESPACE_URL, slug).urn)
        add(entry, "title", page.title)
        add(entry, "updated", page.posted_at.isoformat())
        add(entry, "published", page.posted_at.isoformat())
        told = "\n\n".join(page.slides) + "\n\n" if isinstance(page, SlidePage) else ""
        add(entry, "summary", told + below_the_title(page))
        add(entry, "link", rel="alternate", type="text/html", href=f"{address}/{slug}")
        if isinstance(page, Page):
            add(
                entry, "link", rel="enclosure", type="video/mp4", href=f"{address}/{slug}/video.mp4",
                length=str(page.size),
            )
    content = ElementTree.tostring(feed, encoding="utf-8", xml_declaration=True)
    return Response(content, media_type="application/atom+xml; charset=utf-8", headers={"Cache-Control": "no-cache"})
