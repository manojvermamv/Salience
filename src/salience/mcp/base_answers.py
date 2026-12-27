"""What an agent is shown: the views of the client in few words, with the names that the tools take."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from salience.base.plain import without_commands
from salience.sdk.views import CommentView, CycleView, PostedView, StartedView, VideoChangedView, VideoView

_MOST_TEXT = 300

Answer = dict[str, Any]


def _short(text: str) -> str:
    return text if len(text) <= _MOST_TEXT else f"{text[:_MOST_TEXT].rstrip()} …"


def _names(item: Mapping[str, Any], **names: str) -> Answer:
    """Some fields of an item under names that a tool takes, without what is not there."""
    return {name: item[field] for name, field in names.items() if item.get(field) is not None}


def _needs(item: Mapping[str, Any]) -> Answer:
    named = _names(item, title="title", says="says", video_id="cycle_id", request_id="approval_id", answer_by="ends_at")
    return named | (_names(item, series_id="goal_id") if item["kind"] == "timetable" else {})


def _planned(item: Mapping[str, Any]) -> Answer:
    if item["kind"] == "post":
        return _names(item, title="title", says="says", video_id="cycle_id", at="at")
    return _names(
        item, title="title", says="says", series_id="goal_id", at="at", is_paused="is_paused", is_stopped="is_stopped"
    )


def _done(item: Mapping[str, Any]) -> Answer:
    posts = [_names(post, place="place", state="state", address="address") for post in item["posts"]]
    named = _names(item, video_id="cycle_id", title="title", state="state", says="says", at="at")
    return named | {"has_video": item["video_sha256"] is not None} | ({"posts": posts} if posts else {})


def _of_library(item: Mapping[str, Any]) -> Answer:
    named = _names(item, kind="kind", title="title", whose="whose", seconds="seconds")
    source = _names(item["rights"] or {}, source="page_url", licence_address="licence_url")
    videos = [_names(video, video_id="cycle_id", title="title") for video in item["used_in"]]
    return named | source | {"used_in": videos}


def _posted(post: PostedView) -> Answer:
    read = [one for one in post.numbers if one.numbers]
    return {
        "post_id": post.post_id, "video_id": post.cycle_id, "title": post.title, "place": post.place, "state": post.state,
        "says": without_commands(post.sentence), "address": post.address, "goes_out_at": post.send_at, "since": post.live_at,
        "numbers": {"after_hours": read[-1].age_hours, **(read[-1].numbers or {})} if read else None,
    }


def _comment(comment: CommentView) -> Answer:
    replies = [_names(one, reply_id="reply_id", text="text", state="state", says="says") for one in comment.replies]
    return {
        "comment_id": comment.comment_id, "state": comment.state, "they_wrote": comment.text, "who": comment.author,
        "at": comment.written_at, "under": comment.post_title, "place": comment.place, "post_id": comment.post_id,
        "video_id": comment.cycle_id, **({"replies": replies} if replies else {}),
    }


def _video(video: VideoView) -> Answer:
    if video.text is not None:
        return {
            "headline": video.headline or video.topic,
            "lines": [{"line": line["number"], "says": line["text"]} for line in video.lines],
            "facts": _facts(video),
            **({"slides": [slide["says"] for slide in video.slides]} if video.slides else {}),
        }
    file = video.file
    return {
        "headline": video.headline or video.topic,
        "is_ready": file is not None and file.is_ready and file.is_current,
        "lines": [{"line": line["number"], "says": line["text"]} for line in video.lines],
        "shots": [
            {"shot": shot["number"], "shows": _short(shot["what"]), "from": _from(shot["takes"])} for shot in video.shots
        ],
        "facts": _facts(video),
        "credits": file.credits if file is not None else [],
        "not_certain": [*file.notes, *([file.why_not] if file.why_not else [])] if file is not None else [],
    }


def _facts(video: VideoView) -> list[Answer]:
    return [
        _names(fact, text="text", says="says", address="address", in_lines="lines", may_be_said="may_be_said")
        for fact in video.facts
    ]


def _from(takes: Sequence[Mapping[str, Any]]) -> str:
    """Where the picture of a shot comes from, or that it is not there yet."""
    take = next((one for one in takes if one["counts"]), None)
    if take is None:
        return "not made yet"
    source = take["source"]
    return _short(f"{source['title']}, by {source['author']}" if source else str(take["tool"]))


def _next_of(cycle: CycleView) -> list[str]:
    if cycle.state == "waiting":
        return ["A person has to answer. Look at it with `show_request`, and give your advice with `answer_request`."]
    if cycle.state == "held":
        return ["`start_again` tries it again, `change_line` or `change_shot` changes it, and `stop` ends it."]
    if cycle.state == "running":
        return ["It goes on by itself. Look again in a minute. `stop` ends it."]
    if cycle.state in ("ended_at_ceiling", "completed") and "production_id" in cycle.outputs and cycle.words:
        return ["`change_line` changes a line, and it is checked again. `post_video` posts it to one more place."]
    if cycle.state in ("ended_at_ceiling", "completed") and "production_id" in cycle.outputs:
        return ["`change_line`, `change_shot` and `make_shot_again` change it, and it is made again."]
    return ["It is over. `start_video` makes another one."]


def _of_cycle(cycle: CycleView) -> Answer:
    said = cycle.timeline[-1].summary if cycle.timeline else ""
    return {"video_id": cycle.cycle_id, "state": cycle.state, "says": without_commands(said), "next": _next_of(cycle)}


def _began(started: StartedView) -> Answer:
    if started.cycle is None:
        return {
            "video_id": None,
            "series_id": started.goal.goal_id,
            "says": started.goal.timetable,
            "next": ["`schedule` changes when, `pause` pauses it, and `stop` stops it."],
        }
    return _of_cycle(started.cycle)


def _changed(answer: VideoChangedView) -> Answer:
    again = [line.summary for line in answer.cycle.timeline if line.kind == "video_changed"]
    return _of_cycle(answer.cycle) | {"says": again[-1] if again else "It was changed."}


def _asks_about(subject: Mapping[str, Any]) -> Answer:
    """What a yes would allow, without the hashes and ids that only the program needs."""
    if "claims" in subject:
        kept = ("text", "sources_say", "address")
        claims = [{name: claim[name] for name in kept if claim.get(name)} for claim in subject["claims"]]
        return {"claims": claims, "disputed": [claim["text"] for claim in subject.get("disputed", [])]}
    if "posts" in subject:
        shown = ("name", "account", "title", "text", "parts", "who_can_see", "send_at")
        posts = [_names(post, **{name: name for name in shown}) for post in subject["posts"]]
        rests_on = {"facts": subject["facts"]} if "facts" in subject else {}
        if "slides" in subject:
            rests_on["slides"] = [slide["says"] for slide in subject["slides"]]
        return {"posts": posts, **rests_on, "notes": subject["notes"]}
    if "production_id" in subject and "lines" in subject:
        return {
            "headline": subject["headline"],
            "seconds": subject["seconds"],
            "lines": [line["text"] for line in subject["lines"]],
            "shots": [_short(shot["what"]) for shot in subject["shots"]],
            "costs_at_most_dollars": subject["most_micros"] / 1_000_000,
            "notes": subject["notes"],
        }
    return {name: value for name, value in subject.items() if isinstance(value, (str, int, float, bool)) and "id" not in name}
