"""The words of a post, and of what is told about posts. Nothing here asks or sends anything."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from salience.base.contracts import PlaceWish, called
from salience.base.payloads import ClaimRecord, PostSubject, is_about_words, nobody_checked
from salience.posting import kinds
from salience.posting.checks import is_address
from salience.posting.ledger import Row, State
from salience.posting.outcomes import capital
from salience.posting.rules import SEEN_BY
from salience.shared.types import Detail
from salience.shared.wording import listed
from salience.studio.production import Line, Production

LONGEST_TITLE_FROM_A_LINE = 100
NO_TITLE = (
    "The video has no headline, because its topic may say that someone did something wrong, and its first line is too "
    "long for a title. So it has nothing to be posted under."
)
# How a source is introduced, by the video's language. Any other language has the English word.
_SOURCE = {"de": "Quelle", "fr": "Source", "es": "Fuente", "it": "Fonte", "pt": "Fonte"}


# --- What a post says


def title_of(video: Production) -> str | None:
    """The video's headline. A video without one takes its first line, which was checked, whole or not at all."""
    if video.headline.strip():
        return video.headline.strip()
    first = video.lines[0].text if video.lines else ""
    return first if 0 < len(first) <= LONGEST_TITLE_FROM_A_LINE else None


def sources_of(video: Production, claims: Iterable[ClaimRecord]) -> list[str]:
    return sources_under(video.lines, video.intent.language, claims)


def sources_under(lines: Iterable[Line], language: str, claims: Iterable[ClaimRecord]) -> list[str]:
    """Where what is said comes from, one line for each article, in the order in which it is said."""
    known = {claim["claim_id"]: claim for claim in claims}
    word = _SOURCE.get(language.split("-")[0].lower(), "Source")
    told: dict[str, str] = {}
    for line in lines:
        for claim_id in line.claim_ids:
            claim = known.get(claim_id)
            address = claim.get("address", "") if claim is not None else ""
            if claim is None or not is_address(address):
                continue
            who = ", ".join(part for part in (claim.get("said_by", ""), _day(claim.get("published"))) if part)
            # The address stands last, without a full stop that a service could take for a part of it.
            told.setdefault(address, f"{word}: {who + ', ' if who else ''}{address}")
    return list(told.values())


def _day(published: str | None) -> str:
    try:
        return datetime.fromisoformat(published or "").date().isoformat()
    except ValueError:
        return ""


AT_ONCE = "At once after the yes."


def when(wish: PlaceWish) -> str:
    """When a post is sent, as whoever says yes reads it."""
    if wish.at is None:
        return AT_ONCE
    return f"At the next {wish.at} in {wish.time_zone} after the yes."


# --- What is told about posts


@dataclass(frozen=True)
class CyclePosts:
    """The posts of one cycle, in the order of the goal's places, and the places' names."""

    rows: tuple[Row, ...]
    names: Mapping[str, str]
    zones: Mapping[str, str]  # the time zone that the goal gives for a place

    def name(self, row: Row) -> str:
        return self.names.get(row.place_id, row.place_id)

    @property
    def there(self) -> tuple[Row, ...]:
        """The video is in these places now, or may be."""
        return tuple(row for row in self.rows if row.state in _MAY_BE_THERE)

    @property
    def some_planned(self) -> bool:
        """Whether some post was not sent yet, so that a yes is still needed for it."""
        return any(row.state == "planned" for row in self.rows)


@dataclass(frozen=True)
class Verdict:
    """Where a cycle stands because of its posts. `wait`: something is still going on, and the sentence says what."""

    now: Literal["wait", "held", "done"]
    sentence: str
    # Whether the ledger has told the owner already, so that they are not told twice.
    is_told: bool = False


_MAY_BE_THERE: tuple[State, ...] = ("sending", "delivered", "live", "unknown", "removing")
_GOING_ON: tuple[State, ...] = ("planned", "sending", "delivered", "removing")
TRY_AGAIN = "Let it go on to try again, or end it."


def verdict(posts: CyclePosts) -> Verdict:
    """A question to the owner comes first, then what still goes on. It is over when every post has its final state."""
    unknown = [row for row in posts.rows if row.state == "unknown"]
    if unknown:
        return Verdict("held", " ".join(row.reason or not_known(row.post.called, posts.name(row)) for row in unknown), True)
    held = [row for row in posts.rows if row.held]
    if held:
        reasons = " ".join(row.reason or f"The {row.post.called} was not sent to {posts.name(row)}." for row in held)
        return Verdict("held", f"{reasons} Letting it go on gives it the next one; ending it drops it.", True)
    going_on = [row for row in posts.rows if row.state in _GOING_ON]
    if going_on:
        return Verdict("wait", " ".join(doing(posts, row) for row in going_on))
    told = " ".join(became(posts, row) for row in posts.rows)
    refused = any(row.state == "refused" for row in posts.rows)
    if refused and not any(row.state in ("live", "removed") for row in posts.rows):
        return Verdict("held", f"{told} {TRY_AGAIN}")
    return Verdict("done", told or "Nothing was posted.")


def not_known(what: str, name: str) -> str:
    return f"It is not known whether the {what} is on {name}. Please look there and say whether it is."


def became(posts: CyclePosts, row: Row) -> str:
    """What became of a post that has its final state."""
    name = posts.name(row)
    if row.state == "live":
        return " ".join(part for part in (f"On {in_a_sentence(name)}.", row.reason) if part)
    if row.state == "refused":
        return f"{capital(name)} refused it: {row.reason or 'it did not say why.'}"
    if row.state == "removed":
        return row.reason or f"Taken down from {in_a_sentence(name)}."
    return f"Not sent to {in_a_sentence(name)}: {row.reason or 'it was cancelled.'}"


def doing(posts: CyclePosts, row: Row) -> str:
    """What is going on with a post now."""
    name = in_a_sentence(posts.name(row))
    if row.state == "planned" and row.send_at is not None and row.sent_at is None:
        waits = f"Waiting to post to {name} at {_moment(row.send_at, posts.zones.get(row.place_id, 'UTC'))}."
        return f"{waits} {row.reason}" if row.reason else waits
    if row.state == "planned":
        return f"Not on {name} yet: {row.reason} It is tried again." if row.reason else f"Posting to {name}."
    said: dict[State, str] = {
        "sending": f"Sending the {row.post.called} to {name}.{so_far(row)}",
        "delivered": row.reason or f"{capital(name)} has the {row.post.called} and is not done with it yet.",
        "removing": row.reason or f"Taking the {row.post.called} down from {name}.",
    }
    return said.get(row.state) or became(posts, row)


def so_far(row: Row) -> str:
    """How much of a thread is there while it is on its way; empty when nothing of it is known to be."""
    count = kinds.parts_there(row.post, row.notes) if row.state == "sending" else 0
    return f" {count} of its {kinds.parts_of(row.post)} posts {'is' if count == 1 else 'are'} there by now." if count else ""


def planned(posts: CyclePosts) -> str:
    """The timeline's line when the posts are planned. After a resume some can be there already."""
    parts = []
    for row in posts.rows:
        if row.state not in _GOING_ON:
            continue
        at = row.send_at if row.state == "planned" else None
        zone = posts.zones.get(row.place_id, "UTC")
        name = in_a_sentence(posts.name(row))
        parts.append(f"to {name} at {_moment(at, zone)}" if at is not None else f"to {name} now")
    if not parts:
        return " ".join(became(posts, row) for row in posts.rows)
    return f"The {posts.rows[0].post.called} goes {listed(parts)}."


def asks(subject: PostSubject) -> str:
    """What is asked at the publish gate, in one sentence."""
    where = [
        f"{in_a_sentence(post['name'])} for {SEEN_BY[post['who_can_see']]}"
        + (f" as {post['account']}" if post["outside"] else "")
        + ("" if post["send_at"] == AT_ONCE else f", a{post['send_at'][1:].removesuffix(' after the yes.')}")
        for post in subject["posts"]
    ]
    names = {has: [in_a_sentence(post["name"]) for post in subject["posts"] if post.get("has_picture") is has] for has in (True, False)}
    picture = ""
    if names[True]:
        picture = (
            f" On {listed(names[True])} a picture from its first shot is shown before it plays. To see it: "
            "`content base video save` writes it beside the video."
        )
    if names[False]:
        picture += f" No picture goes with it, so {listed(names[False])} may show none before it plays."
    already = " ".join(["", *subject["already_there"]])
    if is_about_words(subject):
        most = max((len(post["parts"]) for post in subject["posts"] if "parts" in post), default=1)
        what = f"a thread of {most} posts" if most > 1 else "a post without a video"
        if "slides" in subject:
            what = f"a post of {len(subject['slides'])} slides"
        if nobody_checked(subject):
            whose = f"{called(subject['written_by'])} wrote it."
        else:
            count = len(subject.get("facts", []))
            whose = f"It was written here from {count} checked fact{'' if count == 1 else 's'}."
        return f"Allow {what} to go out, “{subject['title']}”: {'; '.join(where)}. {whose}{already}"
    return f"Allow “{subject['title']}” to be posted: {'; '.join(where)}.{picture}{already}"


def not_there(posts: CyclePosts, rows: Iterable[Row]) -> str:
    """Why it is asked anew about posts that may have been there when the last yes was given."""
    rows = list(rows)
    where = " or ".join(in_a_sentence(posts.name(row)) for row in rows)
    return (
        f"It turned out that the {rows[0].post.called if rows else 'video'} is not on {where}, so it is asked about again, together with what was not sent "
        "yet."
    )


def told_of(posts: CyclePosts) -> Detail:
    """What of the posts goes into the detail of a line in the timeline."""
    return {
        "posts": [
            {"place": posts.name(row), "state": row.state, "address": row.address, "reason": row.reason}
            for row in posts.rows
        ]
    }


def already_there(rows: Iterable[Row], name: Callable[[Row], str]) -> list[str]:
    """Where the video is now, or may be, one sentence for each place."""
    return [
        f"{'It is on' if row.state == 'live' else 'It may be on, or on its way to,'} {in_a_sentence(name(row))}"
        + (f" ({row.address})." if row.address else ".")
        for row in rows
        if row.state in _MAY_BE_THERE
    ]


def still_there(rows: Iterable[Row], name: Callable[[Row], str]) -> str:
    """What the end of a cycle leaves as it is; empty when there is nothing."""
    told = already_there(rows, name)
    return " ".join([*told, "Nothing is taken down by this."]) if told else ""


def and_where_it_is(posts: CyclePosts) -> str:
    """To end a sentence about something that keeps posts from being sent."""
    return " ".join(already_there(posts.rows, posts.name)) or "Nothing was posted."


def and_what_goes_on(posts: CyclePosts) -> str:
    """The same while the cycle is held at the step that posts, from where its other posts still go out."""
    goes_out = [doing(posts, row) for row in posts.rows if row.state == "planned" and not row.held]
    there = already_there(posts.rows, posts.name)
    return " ".join([*there, *goes_out]) or "Nothing was posted."


def in_a_sentence(name: str) -> str:
    """"Your own page" inside a sentence. Every other name keeps its capital."""
    return f"your{name[4:]}" if name.startswith("Your ") else name


def _moment(at: datetime, zone: str) -> str:
    try:
        local = at.astimezone(ZoneInfo(zone))
    except (ZoneInfoNotFoundError, ValueError):
        local, zone = at, "UTC"
    return f"{local:%H:%M} on {local.day} {local:%B} ({zone})"
