"""Comments under a post on Instagram and on a Facebook Page, and answers to them.

https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-media/comments, .../ig-comment
and .../ig-comment/replies; https://developers.facebook.com/docs/graph-api/reference/object/comments
"""

from __future__ import annotations

from datetime import datetime

from salience.posting.contracts import Comment, PlaceBroken
from salience.posting.places.meta import Graph, error_code, may_tag
from salience.posting.places.outside import Trouble, entries, found, word

# No official page gives the most characters of a comment, so this is kept well under what a caption may have.
REPLY_CHARACTERS = 1_000
_MOST = 200
_INSTAGRAM = "id,text,timestamp,username,from,hidden"
_FACEBOOK = "id,message,from,created_time,parent,is_hidden,permalink_url"


async def instagram_comments(graph: Graph, media: str, ours: str) -> tuple[Comment, ...]:
    """The newest comments under a post with their answers. `ours` is the connected account's username."""
    said: list[Comment] = []
    cursor: str | None = None
    while len(said) < _MOST:
        after = {} if cursor is None else {"after": cursor}
        fields = f"{_INSTAGRAM},replies{{{_INSTAGRAM}}}"
        items, cursor = await graph.page(f"/{media}/comments", fields=fields, limit="50", **after)
        for item in items:
            said += await _thread(graph, item, ours)
        if cursor is None:
            break
    return tuple(said[:_MOST])


async def _thread(graph: Graph, item: object, ours: str) -> list[Comment]:
    """A comment and the answers under it. Its own list of answers may be a part, and then the rest is asked for."""
    top = word(item, "id")
    if top is None:
        raise graph.web.unreadable()
    answers = entries(found(item, "replies", "data"))
    more = found(item, "replies", "paging", "next") is not None
    cursor = word(item, "replies", "paging", "cursors", "after") if more else None
    while cursor is not None and len(answers) < _MOST:
        items, cursor = await graph.page(f"/{top}/replies", fields=_INSTAGRAM, limit="50", after=cursor)
        answers = [*answers, *items]
    said = [_instagram(graph, item, None, ours)]
    said += [_instagram(graph, each, top, ours) for each in answers]
    return [one for one in said if one is not None]


def _instagram(graph: Graph, item: object, top: str | None, ours: str) -> Comment | None:
    number = word(item, "id")
    if number is None:
        raise graph.web.unreadable()
    if found(item, "hidden") is True:
        return None
    author = word(item, "username") or word(item, "from", "username")
    return Comment(
        comment_id=number if top is None else f"{top}/{number}",  # an answer goes to the top comment
        answers=top,
        author=(author or "Somebody")[:300],
        text=(word(item, "text") or "")[:10_000],
        is_ours=author == ours,
        written_at=_time(word(item, "timestamp")),
    )


async def facebook_comments(graph: Graph, video: str, page: str) -> tuple[Comment, ...]:
    said: list[Comment] = []
    cursor: str | None = None
    while len(said) < _MOST:
        after = {} if cursor is None else {"after": cursor}
        items, cursor = await graph.page(
            f"/{video}/comments", filter="stream", order="reverse_chronological", fields=_FACEBOOK, limit="100", **after
        )
        for item in items:
            number = word(item, "id")
            if number is None:
                raise graph.web.unreadable()
            if found(item, "is_hidden") is True:
                continue
            said.append(
                Comment(
                    comment_id=number,
                    answers=word(item, "parent", "id"),
                    author=(word(item, "from", "name") or "Somebody")[:300],
                    text=(word(item, "message") or "")[:10_000],
                    is_ours=word(item, "from", "id") == page,
                    written_at=_time(word(item, "created_time")),
                    address=word(item, "permalink_url"),
                )
            )
        if cursor is None:
            break
    return tuple(said[:_MOST])


def refuse_words(service: str, text: str) -> None:
    if not text.strip() or len(text) > REPLY_CHARACTERS:
        raise PlaceBroken(f"An answer on {service} has to have 1 to {REPLY_CHARACTERS:,} characters.")
    if may_tag(text):
        raise PlaceBroken(f"An @ in this answer would tag somebody on {service}. Take it out.")


async def say(graph: Graph, service: str, path: str, text: str) -> str:
    """Send one answer, once; gives the new comment's number."""
    try:
        answer = await graph.ask("POST", path, form={"message": text})
        if error_code(answer) == 100:
            raise PlaceBroken(f"{service} did not take the answer. The comment may be gone or hidden.")
        number = word(graph.data(answer), "id")
        if number is None:
            raise graph.web.unreadable()
    except Trouble as trouble:
        trouble.may_have_sent = trouble.sent
        raise
    return number


def _time(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value or "")
    except ValueError:
        return None
