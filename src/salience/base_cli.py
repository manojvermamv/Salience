"""`content base ...`: run the base by hand through the typed SDK client."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shlex
import sys
import unicodedata
import webbrowser
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn, get_args
from urllib.parse import urlsplit

from pydantic import BaseModel, TypeAdapter

from salience.base.contracts import ApprovalStatus, Gate, Mode, PlaceWish, PublishTarget
from salience.config import API_ADDRESS
from salience.intelligence.video_intent import VideoIntent
from salience.sdk.base import BaseApiError, BaseClient
from salience.sdk.saving import Saving
from salience.sdk.views import (
    HomeView,
    PlaceView,
    PostedView,
    StatusView,
    StopAllResult,
    StopAllView,
    ToolView,
    VideoChangedView,
    VideoView,
    words_to_confirm,
)
from salience.studio.library import KINDS
from salience.studio.production import AcceptVideo, Change, ChooseTake, ConfirmWords, RedoShot, SetLine, SetScene, SetShot, VideoSettings
from salience.studio.scenes import scene_from_pairs

MODES = list(get_args(Mode))
APPROVAL_STATUSES = list(get_args(ApprovalStatus))
GATES = list(get_args(Gate))
DEFAULT_URL = API_ADDRESS
Fail = Callable[[str], NoReturn]
MISSING_TOKEN = (
    "Set CONTROL_PLANE_TOKEN to the owner or reviewer token. With the local stack: "
    "export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)"
)
FIRST = """\
What to do first:
  export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)   the owner's token, with the local stack
  content base open                         the page: everything below with a mouse, on this computer
  content base make "how bees find home"    a video from a few words; it costs nothing and is posted nowhere
  content base channel start "beekeeping" --to own-page   posts again and again, on topics that it finds itself
  content base status                       what needs you, what is being made, planned and done
  content base library bees                 clips, pictures and videos about bees, with whose they are
  content base comments                     what people wrote under your posts, and `comment reply` answers
  content base calendar                     what went out, what is to come, and the days with nothing
  content base report                       how the last week went
  content base stop-all                     stop everything at once
  content base mcp                          for an AI agent: the same actions, and its answers are only advice
"""
_LOCAL = ("127.0.0.1", "localhost")


def _spec_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--program-id", required=True)
    parser.add_argument("--niche", required=True)
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--max-cycle-spend-micros", type=int)
    parser.add_argument("--creative-budget-id")
    parser.add_argument("--video-intent-json", type=Path)
    parser.add_argument(
        "--video-json", type=Path,
        help="VideoSettings: aspect, look, pace, voices, cast, music, captions, titles, sound, tools and limits",
    )
    parser.add_argument(
        "--places-json", type=Path,
        help="a list of places to post to, each with place_id, and if wished who_can_see, at and time_zone",
    )
    parser.add_argument("--publish-json", type=Path, help="a PublishTarget: publisher account, budget, destination")
    parser.add_argument(
        "--person-gate", action="append", choices=GATES, default=[], dest="person_gates",
        help="a gate a person must answer whatever the mode (repeatable)",
    )
    parser.add_argument("--approval-ttl-seconds", type=int)


def add_base_parser(parser: argparse.ArgumentParser) -> None:
    parser.set_defaults(base_parser=parser)
    parser.epilog = FIRST
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    commands = parser.add_subparsers(dest="base_command", required=True)

    commands.add_parser("open", help="open the page in your browser, signed in")
    make = commands.add_parser("make", help="make a video from a few words")
    make.add_argument("about", help="what it should be about, 160 letters at most")
    make.add_argument("--seconds", type=int, default=30, help="how long it should be, 10 to 180")
    make.add_argument("--ask-first", action="store_true", help="look at the facts and the plan before it is made")
    make.add_argument("--post-to", metavar="PLACE", help="post it there, such as own-page, after you said yes")
    make.add_argument("--post-at", metavar="TIME", help="with --post-to: at the next such time, such as 18:00")
    make.add_argument("--every", help="make one again and again: 1h to 720h, or 1d to 31d")
    make.add_argument("--at", help="with days: the time of day, such as 09:00")
    make.add_argument("--time-zone", help="of these times, such as Europe/Berlin")
    make.add_argument(
        "--spend", type=float, metavar="DOLLARS",
        help="the most that it may cost, by the artists that you chose with `content artist use`; you are asked at its price",
    )

    story = commands.add_parser("story", help="film your own script, with people who speak; `--example` shows one")
    story.add_argument("script", nargs="?", type=Path, help="a text file; pictures that it names lie beside it")
    story.add_argument("--spend", type=float, metavar="DOLLARS", help="the most that it may cost; you are asked at its price")
    story.add_argument("--post-to", metavar="PLACE", help="post it there, such as own-page, after you said yes")
    story.add_argument("--example", action="store_true", help="show how a script is written, and start nothing")
    story.add_argument("--write", metavar="IDEA", help="have your model write the script into the file, and start nothing")
    story.add_argument("--language", default="en", help="with --write: the language that is spoken, such as hi (default en)")
    story.add_argument("--seconds", type=int, default=30, help="with --write: about how long it should be")

    write = commands.add_parser("write", help="have a post or a thread written from checked facts")
    write.add_argument("about", help="what it should be about, 160 letters at most")
    write.add_argument("--posts", type=int, default=1, help="more than one is a thread: at most so many posts, up to 10")
    write.add_argument("--characters", type=int, default=500, help="the most in one post; a place that takes less decides")
    write.add_argument("--ask-first", action="store_true", help="look at the facts before it is written")
    write.add_argument("--to", action="append", default=[], metavar="PLACE", help="post it there after your yes; can be given again")
    write.add_argument("--post-at", metavar="TIME", help="with --to: at the next such time, such as 18:00")
    write.add_argument("--who-can-see", choices=("only_me", "with_link", "everyone"))
    write.add_argument("--every", help="have one written again and again: 1h to 720h, or 1d to 31d")
    write.add_argument("--at", help="with days: the time of day, such as 09:00")
    write.add_argument("--time-zone", help="of these times, such as Europe/Berlin")

    slides = commands.add_parser("slides", help="have slides made from checked facts: a cover, one fact on each, the sources last")
    slides.add_argument("about", help="what they should be about, 10 words at most, since it may stand on the cover")
    slides.add_argument("--slides", type=int, default=7, help="at most so many, 3 to 10; a place that takes fewer decides")
    slides.add_argument("--ask-first", action="store_true", help="look at the facts before they are written")
    slides.add_argument("--to", action="append", default=[], metavar="PLACE", help="post them there after your yes; can be given again")
    slides.add_argument("--post-at", metavar="TIME", help="with --to: at the next such time, such as 18:00")
    slides.add_argument("--who-can-see", choices=("only_me", "with_link", "everyone"))
    slides.add_argument("--every", help="have some made again and again: 1h to 720h, or 1d to 31d")
    slides.add_argument("--at", help="with days: the time of day, such as 09:00")
    slides.add_argument("--time-zone", help="of these times, such as Europe/Berlin")

    channel = commands.add_parser("channel", help="have posts made again and again, on topics that it finds itself")
    channel_commands = channel.add_subparsers(dest="channel_command", required=True)
    begin = channel_commands.add_parser("start", help="begin one; you are asked before each post goes out")
    begin.add_argument("about", help="the field that its topics are from, 100 letters at most")
    begin.add_argument("--to", action="append", required=True, metavar="PLACE", help="a place to post to; can be given again")
    begin.add_argument("--who-can-see", choices=("only_me", "with_link", "everyone"))
    begin.add_argument("--seconds", type=int, default=30, help="how long a video should be, 10 to 180")
    begin.add_argument("--ask-first", action="store_true", help="look at the facts, and at the plan of a video, too")
    begin.add_argument("--every", default="1d", help="how often one is made: 1h to 720h, or 1d to 31d (default 1d)")
    begin.add_argument("--at", help="with days: the time of day at which one is begun; without it the first begins now")
    change = channel_commands.add_parser("change", help="what is not given stays; what you allowed ahead of time ends")
    change.add_argument("goal_id")
    change.add_argument("--about")
    change.add_argument("--no-times", action="store_true", help="let each post go out right after your yes")
    for one in (begin, change):
        one.add_argument("--form", action="append", choices=("video", "post", "thread"), help="can be given again; all by itself")
        one.add_argument("--post-at", action="append", metavar="TIME", help="a time of day to try, such as 18:00; up to four")
        one.add_argument("--time-zone", help="of these times, such as Europe/Berlin")
        one.add_argument("--posts", type=int, help="of a thread at most, 2 to 10")
        one.add_argument("--characters", type=int, help="the most in one post; a place that takes less decides")

    goal = commands.add_parser("goal")
    goal_commands = goal.add_subparsers(dest="goal_command", required=True)
    create = goal_commands.add_parser("create")
    _spec_flags(create)
    create.add_argument("--max-cycles", type=int)
    create.add_argument("--every", help="start a cycle by itself: 1h to 720h, or 1d to 31d")
    _timetable_flags(create)
    for name in ("show", "cycles", "stop", "start"):
        goal_commands.add_parser(name).add_argument("goal_id")
    every = goal_commands.add_parser("every", help="have a cycle start by itself every so many hours or days; what is not given stays as it is")
    every.add_argument("goal_id")
    every.add_argument("every", help="1h to 720h, 1d to 31d, or never")
    limit = _timetable_flags(every)
    limit.add_argument("--no-month-limit", action="store_true", help="take the limit for a month away")
    for name, help in (
        ("pause", "start no cycle by the timetable for now; what has started goes on"),
        ("unpause", "let the timetable go on from now"),
    ):
        goal_commands.add_parser(name, help=help).add_argument("goal_id")
    mode = goal_commands.add_parser("mode")
    mode.add_argument("goal_id")
    mode.add_argument("mode", choices=MODES)

    goals = commands.add_parser("goals")
    goals.add_argument("--workspace-id", required=True)

    _spec_flags(commands.add_parser("run"))

    cycle = commands.add_parser("cycle")
    cycle_commands = cycle.add_subparsers(dest="cycle_command", required=True)
    cycle_commands.add_parser("start").add_argument("goal_id")
    for name in ("show", "resume", "end"):
        cycle_commands.add_parser(name).add_argument("cycle_id")
    post_it = cycle_commands.add_parser("post", help="post its finished video to one more place, after your yes")
    post_it.add_argument("cycle_id")
    post_it.add_argument("place", help="its id, from `places`")
    post_it.add_argument("--at", metavar="TIME", help="at the next such time, such as 18:00")
    post_it.add_argument("--time-zone", help="of that time, such as Europe/Berlin")
    post_it.add_argument("--who-can-see", choices=("only_me", "with_link", "everyone"))

    approvals = commands.add_parser("approvals")
    approvals.add_argument("--status", choices=APPROVAL_STATUSES)
    approval = commands.add_parser("approval")
    approval_commands = approval.add_subparsers(dest="approval_command", required=True)
    approval_commands.add_parser("show").add_argument("approval_id")
    decide = approval_commands.add_parser("decide")
    decide.add_argument("approval_id")
    choice = decide.add_mutually_exclusive_group(required=True)
    choice.add_argument("--approve", action="store_true")
    choice.add_argument("--reject", action="store_true")
    decide.add_argument("--reason", required=True)
    decide.add_argument("--reject-claim", action="append", default=[], dest="reject_claim")

    commands.add_parser("scenes", help="what can be drawn in space for a shot, each with an example")
    commands.add_parser("tools", help="the tools that make videos here, and whether each works")
    _video_commands(commands.add_parser("video"))

    commands.add_parser("places", help="where this installation can post, as whom, and whether each place works")
    posts = commands.add_parser("posts", help="the newest posts and their numbers, of one goal or of all")
    posts.add_argument("goal_id", nargs="?")
    _post_commands(commands.add_parser("post"))
    text = commands.add_parser("post-text", help="post words without a video, after your yes; several are a thread")
    text.add_argument("parts", nargs="*", metavar="TEXT", help="each is one post, and each after the first hangs under it")
    text.add_argument("--file", type=Path, help="read them from a file, with a line of three dashes between two posts")
    text.add_argument("--to", action="append", required=True, metavar="PLACE", help="its id, from `places`; can be given again")
    text.add_argument("--at", metavar="TIME", help="at the next such time, such as 18:00")
    text.add_argument("--time-zone", help="of that time, such as Europe/Berlin")
    text.add_argument("--who-can-see", choices=("only_me", "with_link", "everyone"))
    text.add_argument("--language", default="en", help="of the words, such as en or de")
    text.add_argument("--made-with-ai", action="store_true", help="say that a program wrote them")
    _talk_commands(commands)
    calendar = commands.add_parser("calendar", help="what went out, what is to come, and the days with nothing")
    calendar.add_argument("--days", type=int, default=14)
    calendar.add_argument("--back", type=int, default=7, help="how many past days (default 7)")
    calendar.add_argument("--time-zone", default="UTC", help="such as Europe/Berlin")
    report = commands.add_parser("report", help="what went out, how it does, what was learned, and what needs you")
    report.add_argument("--days", type=int, default=7)
    report.add_argument("--time-zone", default="UTC", help="such as Europe/Berlin")
    commands.add_parser("learned", help="what a goal's results have shown so far").add_argument("goal_id")

    allow = commands.add_parser("allow", help="allow a step of a goal ahead of time, within limits")
    allow.add_argument("goal_id")
    allow.add_argument("gate", choices=("create", "publish", "reply"))
    allow.add_argument("--most-micros", type=int, help="the most that one cycle may cost, in millionths of a dollar")
    allow.add_argument("--times", type=int, required=True, help="how often it may be used")
    allow.add_argument("--days", type=float, required=True, help="for how long it counts, 90 at most")
    allow.add_argument("--place", action="append", default=[], dest="places", help="where may be posted or answered (repeatable)")
    commands.add_parser("allowed", help="what was allowed ahead of time for a goal").add_argument("goal_id")
    commands.add_parser("take-back", help="end a permission now").add_argument("permission_id")
    record = commands.add_parser("record")
    check = record.add_subparsers(dest="record_command", required=True).add_parser(
        "check", help="whether the record of decisions, payments and posts is as it was written"
    )
    check.add_argument("--workspace-id", required=True)
    check.add_argument("--seq", type=int, help="the number of an entry that you noted, from the log or a notification")
    check.add_argument("--sha256", help="its hash")

    stop_all = commands.add_parser("stop-all", help="stop everything at once; what is posted stays")
    stop_all.add_argument("--workspace-id", help="only this workspace, with its status")
    stop_all.add_argument("--reason", default="Stopped from the command line")
    status = commands.add_parser("status", help="what needs you, what is being made, planned and done")
    status.add_argument("--workspace-id", help="all details of what still runs or spends in this workspace")
    library = commands.add_parser("library", help="what your videos are made of, whose it is, and which videos use it")
    library.add_argument("words", nargs="*", help="only what has all these words")
    library.add_argument("--kind", choices=KINDS)
    library.add_argument("--most", type=int, default=24, help="how many, newest first (default 24)")
    mcp = commands.add_parser("mcp", help="serve an AI agent over stdin and stdout (MCP). Its answers are advice, never your yes")
    mcp.add_argument("--name", default="agent", help="what the agent is called in the timeline and the record")
    commands.add_parser("notifications")
    reviewer = commands.add_parser("reviewer")
    reviewer_commands = reviewer.add_subparsers(dest="reviewer_command", required=True)
    add = reviewer_commands.add_parser("add", help="invite somebody to answer requests")
    add.add_argument("name")
    add.add_argument("--may-spend", action="store_true", help="their yes also counts for what costs money")
    add.add_argument("--may-publish", action="store_true", help="their yes also counts for what goes outside")
    reviewer_commands.add_parser("list", help="who can review, and what their yes counts for")
    reviewer_commands.add_parser("remove", help="end their token now; what they decided stays").add_argument("name")


def _timetable_flags(parser: argparse.ArgumentParser) -> argparse._MutuallyExclusiveGroup:
    """Gives the group that the limit for a month is in."""
    parser.add_argument("--at", help="with days: the time of day, such as 09:00")
    parser.add_argument("--time-zone", help="such as Europe/Berlin; without one it is UTC")
    limit = parser.add_mutually_exclusive_group()
    limit.add_argument("--month-limit-micros", type=int, help="the most that its cycles may cost in a month")
    return limit


def _post_commands(post: argparse.ArgumentParser) -> None:
    commands = post.add_subparsers(dest="post_command", required=True)
    for name, help in (
        ("show", "where it stands, what it says and every reading of its numbers"),
        ("take-down", "take it down; it says removed only once it is gone"),
        ("look", "ask the place now where it stands"),
        ("try-again", "send a refused post once more"),
        ("cancel", "do not send a planned post"),
        ("move", "give a planned post another time"),
        ("comments", "look under it now, and show everything that was said there"),
        ("settle", "say whether a post is there of which nobody can tell"),
    ):
        command = commands.add_parser(name, help=help)
        command.add_argument("post_id")
        if name == "move":
            when = command.add_mutually_exclusive_group(required=True)
            when.add_argument("--to", metavar="TIME", help="such as 2027-01-15T18:00+01:00")
            when.add_argument("--now", action="store_true", help="as soon as possible")
        if name == "settle":
            answer = command.add_mutually_exclusive_group(required=True)
            answer.add_argument("--there", metavar="ADDRESS", help="it is there, at this address")
            answer.add_argument("--not-there", action="store_true", help="it is not there, so send it once more")
            command.add_argument(
                "--asked-about", required=True, help="the sent_at that `post show` gave when you looked"
            )


def _talk_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Comments with their replies, and ideas."""
    listed = commands.add_parser("comments", help="what people wrote under your posts")
    which = listed.add_mutually_exclusive_group()
    which.add_argument("--waiting", action="store_true", help="only those with a reply that needs you")
    which.add_argument("--all", action="store_true", help="also those that were answered or set aside")
    listed.add_argument("--most", type=int, default=20)
    comment = commands.add_parser("comment").add_subparsers(dest="comment_command", required=True)
    answer = comment.add_parser("reply", help="answer a comment; what you write here is sent")
    answer.add_argument("comment_id")
    answer.add_argument("text")
    aside = comment.add_parser("set-aside", help="it needs no answer")
    aside.add_argument("comment_id")
    aside.add_argument("--undo", action="store_true", help="it does after all")
    reply = commands.add_parser("reply").add_subparsers(dest="reply_command", required=True)
    for name, help in (
        ("yes", "send a reply that an agent wrote, exactly as it is"),
        ("drop", "do not send it"),
        ("again", "send it once more, after you looked that it is not there"),
    ):
        reply.add_parser(name, help=help).add_argument("reply_id")
    ideas = commands.add_parser("ideas", help="what videos and posts could be about")
    ideas.add_argument("--state", choices=("open", "used", "dropped", "past"), default="open")
    ideas.add_argument("--channel", metavar="GOAL_ID", help="only those that this channel may take up")
    idea = commands.add_parser("idea").add_subparsers(dest="idea_command", required=True)
    add = idea.add_parser("add", help="keep an idea for a video")
    add.add_argument("text", help="what it should be about, 160 letters at most")
    add.add_argument("--note", default="", help="more about it, for yourself")
    add.add_argument("--from-comment", metavar="COMMENT_ID")
    add.add_argument("--channel", metavar="GOAL_ID", help="the channel that makes it next; the only one by itself")
    make = idea.add_parser("make", help="make a video of it, as `make` does, or a text, as `write` does")
    make.add_argument("idea_id")
    make.add_argument("--as-text", action="store_true", help="a post or a thread instead of a video")
    make.add_argument("--posts", type=int, default=1, help="with --as-text: at most so many posts")
    make.add_argument("--seconds", type=int, default=30)
    make.add_argument("--ask-first", action="store_true")
    make.add_argument("--post-to", metavar="PLACE")
    make.add_argument("--post-at", metavar="TIME")
    make.add_argument("--time-zone")
    idea.add_parser("drop", help="nothing comes of it").add_argument("idea_id")


def _talk(parsed: argparse.Namespace, client: BaseClient) -> object:
    command = parsed.base_command
    if command == "comments":
        return client.comments("waiting" if parsed.waiting else "all" if parsed.all else "new", most=parsed.most)
    if command == "comment" and parsed.comment_command == "reply":
        return client.reply(parsed.comment_id, parsed.text)
    if command == "comment":
        return client.set_aside(parsed.comment_id, needs_no_answer=not parsed.undo)
    if command == "reply":
        return client.settle_reply(parsed.reply_id, parsed.reply_command)
    if command == "ideas":
        return client.ideas(parsed.state, channel=parsed.channel)
    if parsed.idea_command == "add":
        return client.add_idea(parsed.text, note=parsed.note, from_comment=parsed.from_comment, channel=parsed.channel)
    if parsed.idea_command == "make":
        return client.make_idea(
            parsed.idea_id, seconds=parsed.seconds, ask_first=parsed.ask_first, post_to=parsed.post_to,
            post_at=parsed.post_at, time_zone=parsed.time_zone, as_text=parsed.as_text, posts=parsed.posts,
        )
    return client.drop_idea(parsed.idea_id)


def _video_commands(video: argparse.ArgumentParser) -> None:
    commands = video.add_subparsers(dest="video_command", required=True)

    def add(name: str, help: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help)
        command.add_argument("production_id")
        return command

    add("show", "its words, shots, takes, checks and spend")
    save = add("save", "save the finished file with its captions, credits and picture, or the file of one take")
    save.add_argument("--to", type=Path, required=True)
    which = save.add_mutually_exclusive_group()
    which.add_argument("--take", help="save the file of this take, to look at it before it is chosen")
    which.add_argument("--file", help="save the finished file with this hash, such as an earlier one")
    save.add_argument("--anyway", action="store_true", help="also when it did not pass its checks or is out of date")
    slides = add("slides", "save its slides as pictures in a folder, to look at them")
    slides.add_argument("--to", type=Path, required=True, metavar="FOLDER")
    change = add("change", "make the changes in a file, all of them or none")
    change.add_argument("--changes-json", type=Path, required=True, help="a list of changes")
    for name, what in (("set-line", "says"), ("set-shot", "shows")):
        part = add(name, f"change what one {name.removeprefix('set-')} {what}")
        part.add_argument("number", type=int, help="its number, from `video show`")
        part.add_argument("text", help=f"what it {what} instead")
    scene = add("set-scene", "have a scene in space drawn for a shot; `scenes` shows which there are")
    scene.add_argument("shot", help="its number or its id")
    scene.add_argument("scene", help="its name, or none to go back to how the shot was made before")
    scene.add_argument("told", nargs="*", metavar="NAME=TEXT", help="quoted from the words over the shot")
    redo = add("redo-shot", "have one shot made again; all the others stay as they are")
    redo.add_argument("shot", help="its number or its id")
    redo.add_argument("--note", default="", help="what should be different")
    add("choose-take", "use this take of a shot, a line or the music").add_argument("take_id")
    confirm = add("confirm-words", "answer for the words of lines, whatever the check says against them")
    confirm.add_argument("line", type=int, nargs="*", help="its number; without one, every line that is objected to")
    confirm.add_argument("--yes", action="store_true", help="without being asked, for scripts")
    accept = add("accept", "take the finished video as it is, though the eye did not find all that was wished for in it")
    accept.add_argument("--reason", required=True, help="why; it is told to whoever publishes it")
    picture = commands.add_parser("add-picture", help="keep a character's picture; its hash is for the goal's cast")
    picture.add_argument("file", type=Path)


# What a timeline line's detail says about research's sources: the topic's meaning, and each source left out.
# Titles and subjects come from outside.
_SOURCE_DETAIL = ("topic_meaning", "judge_id", "left_out")
# The direction codes that make text read in another order than it is written.
_REORDERING = frozenset({"LRE", "RLE", "LRO", "RLO", "PDF", "LRI", "RLI", "FSI", "PDI"})


_FROM_OUTSIDE = (HomeView, StopAllResult, VideoView, VideoChangedView, ToolView, PlaceView, StatusView, StopAllView)


def _plain(value: object) -> object:
    if isinstance(value, BaseModel):
        reply = value.model_dump(mode="json")
        if isinstance(value, PostedView):
            # Its text is shown line by line, as it reads at the place and in the request.
            lines = [str(_printable(line)) for line in value.text.splitlines()]
            return {**_fields(_printable(reply)), "text": "\n".join(lines)}
        if isinstance(value, _FROM_OUTSIDE):
            # Titles and authors of footage, and what a tool or a place says, come from outside.
            return _printable(reply)
        # A one-off run's reply holds its cycle; any other reply with a timeline is the cycle.
        cycle = reply.get("cycle") or reply
        for entry in cycle.get("timeline", ()):
            detail = entry["detail"]
            detail.update({key: _printable(detail[key]) for key in _SOURCE_DETAIL if key in detail})
        return reply
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _fields(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return value


def _printable(value: object) -> object:
    """Outside text as one line a terminal only shows: no control characters, and nothing that reorders it."""
    if isinstance(value, str):
        kept = (
            c for c in value
            if c.isspace() or not (unicodedata.category(c) == "Cc" or unicodedata.bidirectional(c) in _REORDERING)
        )
        return " ".join("".join(kept).split())
    if isinstance(value, list):
        return [_printable(item) for item in value]
    if isinstance(value, dict):
        return {key: _printable(item) for key, item in value.items()}
    return value


def _spec(parsed: argparse.Namespace, fail: Fail) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "workspace_id": parsed.workspace_id,
        "content_program_id": parsed.program_id,
        "niche": parsed.niche,
    }
    optional = {
        "mode": parsed.mode,
        "max_cycle_spend_micros": parsed.max_cycle_spend_micros,
        "creative_budget_id": parsed.creative_budget_id,
        "approval_ttl_seconds": parsed.approval_ttl_seconds,
        **{
            name: getattr(parsed, name, None)
            for name in ("max_cycles", "every", "at", "time_zone", "month_limit_micros")
        },
    }
    spec.update({key: value for key, value in optional.items() if value is not None})
    if parsed.person_gates:
        spec["overrides"] = {gate: "person" for gate in parsed.person_gates}
    if parsed.video_intent_json is not None:
        spec["video_intent"] = _json_file(parsed.video_intent_json, VideoIntent, "video intent", fail)
    if parsed.video_json is not None:
        spec["video"] = _json_file(parsed.video_json, VideoSettings, "video", fail)
    if parsed.places_json is not None:
        spec["places"] = _places(parsed.places_json, fail)
    if parsed.publish_json is not None:
        spec["publish"] = _json_file(parsed.publish_json, PublishTarget, "publish", fail)
    return spec


def _why(error: OSError | ValueError) -> str:
    """With the file, and without the number that the system has for it."""
    if isinstance(error, OSError) and error.strerror:
        return f"{error.filename}: {error.strerror}" if error.filename else error.strerror
    return str(error)


def _places(path: Path, fail: Fail) -> list[dict[str, Any]]:
    known: TypeAdapter[list[PlaceWish]] = TypeAdapter(list[PlaceWish])
    try:
        wishes = known.validate_python(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        fail(f"cannot use places JSON: {_why(error)}")
    return [wish.model_dump(mode="json", exclude_none=True) for wish in wishes]


def _json_file(path: Path, model: type[BaseModel], what: str, fail: Fail) -> dict[str, Any]:
    """Read a JSON file as `model`, in its JSON form; a missing, broken or invalid file fails the command."""
    try:
        read = model.model_validate(json.loads(path.read_text(encoding="utf-8")))
        # What a file leaves open stays open: the pace of a video, for one, may be chosen from results.
        return read.model_dump(mode="json", exclude_unset=isinstance(read, VideoSettings))
    except (OSError, ValueError) as error:  # pydantic's ValidationError is a ValueError
        fail(f"cannot use {what} JSON: {_why(error)}")


def _fail(parsed: argparse.Namespace) -> Fail:
    parser: argparse.ArgumentParser = parsed.base_parser

    def fail(message: str) -> NoReturn:
        parser.error(message)

    return fail


def run_base_command(parsed: argparse.Namespace, client: BaseClient | None = None) -> object:
    fail = _fail(parsed)
    if parsed.base_command == "story" and parsed.example:
        from salience.studio.story import EXAMPLE

        print(EXAMPLE)
        return None
    if parsed.base_command == "story" and parsed.write:
        return _written(parsed, fail)
    if client is None:
        token = os.environ.get("CONTROL_PLANE_TOKEN")
        if not token:
            fail(MISSING_TOKEN)
        client = BaseClient(os.environ.get("SALIENCE_CONTROL_URL", DEFAULT_URL), token)
    if parsed.base_command == "mcp":
        from salience.mcp.base_server import run_server

        try:
            client = BaseClient(client.base_url, client.token, parsed.name)
        except ValueError as error:
            fail(str(error))
        run_server(client)
        return None
    try:
        return _plain(_dispatch(parsed, client, fail))
    except BaseApiError as error:
        # A refusal shows its status; an unreachable API (0) or an unreadable success reply does not.
        fail(f"{error.status_code}: {error.message}" if error.status_code >= 300 else error.message)


def _written(parsed: argparse.Namespace, fail: Fail) -> object:
    """A script from an idea, by the model that the owner connected. It is only a file, to be read and changed."""
    from salience.minds.connections import Connections, NotConnected
    from salience.minds.mind import Mind, MindAway, NoAnswer
    from salience.studio.story_writer import write_story

    if parsed.script is None:
        fail("name the file that the script is written into")
    if parsed.script.exists():
        fail(f"{parsed.script} is there already; name another file")
    try:
        writing = write_story(Mind(Connections.usual()), parsed.write, language=parsed.language, seconds=parsed.seconds)
        script, story = asyncio.run(writing)
        parsed.script.write_text(script, "utf-8")
    except (ValueError, NotConnected, MindAway, NoAnswer, OSError) as why:
        fail(str(why))
    return {
        "script": str(parsed.script), "title": story.title, "people": [person.name for person in story.cast],
        "shots": len(story.shots), "next": f"Read it and change what you like. Then: content base story {parsed.script} --spend DOLLARS",
    }


def _story(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> object:
    from salience.studio.story import read_story

    if parsed.script is None or parsed.spend is None:
        fail("name the script and with --spend the most that it may cost, or look at --example")
    try:
        script = parsed.script.read_text("utf-8")
        named = [one.picture for one in read_story(script).cast if one.picture]
        pictures = {name: (parsed.script.parent / name).read_bytes() for name in named}
    except (OSError, UnicodeDecodeError) as error:
        fail(f"{getattr(error, 'filename', None) or parsed.script} cannot be read")
    except ValueError as wrong:
        fail(str(wrong))
    return client.start_story(script, spend_usd=parsed.spend, pictures=pictures, post_to=parsed.post_to)


def _dispatch(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> object:
    command = parsed.base_command
    if command == "goals":
        return client.list_goals(parsed.workspace_id)
    if command == "run":
        return client.run(_spec(parsed, fail))
    if command == "approvals":
        return client.list_approvals(parsed.status)
    if command == "open":
        return _open(client, fail)
    if command == "make":
        return client.start_video(
            parsed.about, seconds=parsed.seconds, ask_first=parsed.ask_first, post_to=parsed.post_to,
            post_at=parsed.post_at, every=parsed.every, at=parsed.at, time_zone=parsed.time_zone, spend_usd=parsed.spend,
        )
    if command == "story":
        return _story(parsed, client, fail)
    if command == "write":
        if not parsed.to and (parsed.post_at or parsed.who_can_see):
            fail("--post-at and --who-can-see go only with --to")
        return client.start_text(
            parsed.about, posts=parsed.posts, characters=parsed.characters, ask_first=parsed.ask_first, places=parsed.to,
            post_at=parsed.post_at, who_can_see=parsed.who_can_see, every=parsed.every, at=parsed.at,
            time_zone=parsed.time_zone,
        )
    if command == "slides":
        if not parsed.to and (parsed.post_at or parsed.who_can_see):
            fail("--post-at and --who-can-see go only with --to")
        return client.start_slides(
            parsed.about, slides=parsed.slides, ask_first=parsed.ask_first, places=parsed.to, post_at=parsed.post_at,
            who_can_see=parsed.who_can_see, every=parsed.every, at=parsed.at, time_zone=parsed.time_zone,
        )
    if command == "channel":
        return _channel(parsed, client, fail)
    if command == "report":
        return client.report(days=parsed.days, time_zone=parsed.time_zone)
    if command == "stop-all" and parsed.workspace_id is None:
        return client.stop_everything(parsed.reason)
    if command == "stop-all":
        return client.stop_all(parsed.workspace_id, parsed.reason)
    if command == "library":
        return client.library(" ".join(parsed.words), kind=parsed.kind, most=parsed.most)
    if command == "status" and parsed.workspace_id is None:
        return client.home()
    if command == "status":
        return client.status(parsed.workspace_id)
    if command == "notifications":
        return client.notifications()
    if command == "goal":
        sub = parsed.goal_command
        if sub == "create":
            return client.create_goal(_spec(parsed, fail))
        if sub == "show":
            return client.get_goal(parsed.goal_id)
        if sub == "cycles":
            return client.goal_cycles(parsed.goal_id)
        if sub == "mode":
            return client.set_mode(parsed.goal_id, parsed.mode)
        if sub == "every":
            return client.set_timetable(
                parsed.goal_id,
                None if parsed.every == "never" else parsed.every,
                at=parsed.at,
                time_zone=parsed.time_zone,
                month_limit_micros=parsed.month_limit_micros,
                no_month_limit=parsed.no_month_limit,
            )
        if sub == "pause":
            return client.pause_timetable(parsed.goal_id)
        if sub == "unpause":
            return client.unpause_timetable(parsed.goal_id)
        if sub == "stop":
            return client.stop_goal(parsed.goal_id)
        return client.start_goal(parsed.goal_id)
    if command == "cycle":
        sub = parsed.cycle_command
        if sub == "start":
            return client.start_cycle(parsed.goal_id)
        if sub == "show":
            return client.get_cycle(parsed.cycle_id)
        if sub == "resume":
            return client.resume_cycle(parsed.cycle_id)
        if sub == "post":
            return client.post_video(
                parsed.cycle_id, parsed.place, at=parsed.at, time_zone=parsed.time_zone, who_can_see=parsed.who_can_see
            )
        return client.end_cycle(parsed.cycle_id)
    if command == "approval":
        if parsed.approval_command == "show":
            return client.get_approval(parsed.approval_id)
        current = client.get_approval(parsed.approval_id)
        return client.decide(
            parsed.approval_id,
            action="approve" if parsed.approve else "reject",
            reason=parsed.reason,
            subject_sha256=current.subject_sha256,
            rejected_claim_ids=parsed.reject_claim,
        )
    if command == "allow":
        if not 0 < parsed.days <= 90:  # also not for `nan`
            fail("--days: this can be allowed for more than 0 and 90 days at most")
        return client.allow(
            parsed.goal_id,
            parsed.gate,
            uses=parsed.times,
            until=datetime.now(UTC) + timedelta(days=parsed.days),
            most_micros=parsed.most_micros,
            places=parsed.places,
        )
    if command == "allowed":
        return client.allowed(parsed.goal_id)
    if command == "take-back":
        return client.take_back(parsed.permission_id)
    if command == "record":
        return client.check_record(parsed.workspace_id, seq=parsed.seq, sha256=parsed.sha256)
    if command == "tools":
        return client.tools()
    if command == "scenes":
        return client.scenes()
    if command == "video":
        return _video(parsed, client, fail)
    if command == "places":
        return client.places()
    if command == "posts":
        return client.posts() if parsed.goal_id is None else client.goal_posts(parsed.goal_id)
    if command in ("comments", "comment", "reply", "ideas", "idea"):
        return _talk(parsed, client)
    if command == "calendar":
        return client.calendar(days=parsed.days, back=parsed.back, time_zone=parsed.time_zone)
    if command == "post":
        return _post(parsed, client)
    if command == "post-text":
        return client.post_text(
            _parts(parsed, fail), parsed.to, at=parsed.at, time_zone=parsed.time_zone, who_can_see=parsed.who_can_see,
            language=parsed.language, made_with_ai=parsed.made_with_ai,
        )
    if command == "learned":
        return client.goal_learned(parsed.goal_id)
    if parsed.reviewer_command == "list":
        return client.reviewers()
    if parsed.reviewer_command == "remove":
        return client.remove_reviewer(parsed.name)
    return client.add_reviewer(parsed.name, may_spend=parsed.may_spend, may_publish=parsed.may_publish)


def _channel(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> object:
    given = {
        "forms": parsed.form, "times": parsed.post_at, "time_zone": parsed.time_zone, "posts": parsed.posts,
        "characters": parsed.characters,
    }
    changes = {name: value for name, value in given.items() if value is not None}
    if parsed.channel_command == "start":
        return client.start_channel(
            parsed.about, parsed.to, who_can_see=parsed.who_can_see, seconds=parsed.seconds, ask_first=parsed.ask_first,
            every=parsed.every, at=parsed.at, **changes,
        )
    if parsed.no_times and parsed.post_at:
        fail("Give --post-at or --no-times, not both")
    if parsed.no_times:
        changes["times"] = []
    if parsed.about is not None:
        changes["about"] = parsed.about
    if not changes:
        fail("Say what is to be changed")
    return client.change_channel(parsed.goal_id, **changes)


def _open(client: BaseClient, fail: Fail) -> object:
    """Open the page with a code that works once and for a minute. The token itself never leaves this program."""
    where = urlsplit(client.base_url)
    if where.scheme != "http" or where.hostname not in _LOCAL:
        fail("The page opens only on the computer on which the API runs, at http://127.0.0.1 or http://localhost")
    page = f"http://{where.netloc}/"
    # What stands after a # is sent to no server, so it gets into no log.
    address = f"{page}#code={client.page_code()}"
    if webbrowser.open(address):
        return {"opened": page, "says": "The page is open in your browser. It stays signed in there for 30 days."}
    return {"address": address, "says": "No browser could be opened. Open this address within a minute; it works once."}


def _parts(parsed: argparse.Namespace, fail: Fail) -> list[str]:
    """The posts of `post-text`, as they were typed or as they stand in a file."""
    if (parsed.file is None) == (not parsed.parts):
        fail("Give the words, or --file with a file that has them")
    if parsed.file is None:
        return list(parsed.parts)
    try:
        text = parsed.file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        fail(f"--file: {parsed.file} cannot be read as text")
    return [part.strip() for part in re.split(r"(?m)^---[ \t]*$", text)]


def _post(parsed: argparse.Namespace, client: BaseClient) -> object:
    sub, post_id = parsed.post_command, parsed.post_id
    if sub == "move":
        return client.move_post(post_id, parsed.to)
    if sub == "comments":
        return client.read_comments(post_id)
    if sub == "settle":
        return client.settle_post(post_id, asked_about=parsed.asked_about, address=parsed.there)
    commands = {
        "show": client.get_post,
        "take-down": client.take_down_post,
        "look": client.look_at_post,
        "try-again": client.try_post_again,
        "cancel": client.cancel_post,
    }
    return commands[sub](post_id)


def _video(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> object:
    sub = parsed.video_command
    if sub == "add-picture":
        try:
            content = parsed.file.read_bytes()
        except OSError as error:
            fail(f"cannot read the picture: {_why(error)}")
        return client.add_file(content)
    production_id = parsed.production_id
    if sub == "save":
        return _save(parsed, client, fail)
    if sub == "slides":
        return _save_slides(parsed, client, fail)
    if sub == "change":
        changes = _changes(parsed.changes_json, fail)
        return _changed(client, client.get_video(production_id), changes)
    video = client.get_video(production_id)
    if sub in ("set-line", "set-shot"):
        return _changed(client, video, [_reworded(video, sub.removeprefix("set-"), parsed, fail)])
    if sub in ("redo-shot", "set-scene"):
        named = [shot["shot_id"] for shot in video.shots if parsed.shot in (shot["shot_id"], str(shot["number"]))]
        if not named:
            fail(f"this video has no shot {parsed.shot}")
        if sub == "redo-shot":
            return _changed(client, video, [RedoShot(shot_id=named[0], note=parsed.note)])
        try:
            scene = None if parsed.scene == "none" else scene_from_pairs(parsed.scene, parsed.told)
        except ValueError as error:
            fail(str(error))
        return _changed(client, video, [SetScene(shot_id=named[0], scene=scene)])
    if sub == "choose-take":
        return _changed(client, video, [ChooseTake(take_id=parsed.take_id)])
    if sub == "accept":
        return _changed(client, video, [_accepted(video, parsed, fail)])
    if sub == "confirm-words":
        return _changed(client, video, [*_confirmed(video, parsed, fail)])
    return video


def _reworded(video: VideoView, part: str, parsed: argparse.Namespace, fail: Fail) -> SetLine | SetShot:
    """A line that says something else, or a shot that shows something else."""
    if not parsed.text.strip():
        fail("say what it should be instead")
    among = video.lines if part == "line" else video.shots
    found = next((one for one in among if one["number"] == parsed.number), None)
    if found is None:
        fail(f"this video has no {part} {parsed.number}")
    try:
        if part == "line":
            return SetLine(line_id=found["line_id"], text=parsed.text)
        return SetShot(shot_id=found["shot_id"], wanted=parsed.text)
    except ValueError:
        fail(f"that is too long for a {part}")


def _accepted(video: VideoView, parsed: argparse.Namespace, fail: Fail) -> AcceptVideo:
    """The newest finished file, taken as it is. What was found in it is shown, since that is what is taken on oneself."""
    file = video.file
    if file is None:
        fail("this video has no finished file yet")
    if file.is_ready:
        fail("this video passed its checks, so there is nothing to take on yourself")
    if not file.is_current:
        fail("the video was changed after this file was made, so wait for the new one")
    print(_printable(file.why_not or ""), file=sys.stderr)
    return AcceptVideo(file_sha256=file.file_sha256, reason=parsed.reason)


def _confirmed(video: VideoView, parsed: argparse.Namespace, fail: Fail) -> list[ConfirmWords]:
    """The words of lines and all that is said against them, once a person has read both and said yes. They go in one
    change, since a change takes back what was said about the others."""
    there = [line["number"] for line in video.lines]
    asked = {number: words_to_confirm(video, number) for number in parsed.line or there}
    for number, words in asked.items():
        if number not in there:
            fail(f"this video has no line {number}")
        if words is None and parsed.line:
            fail(_NOTHING_AGAINST.format(f"line {number}"))
    held = {number: words for number, words in asked.items() if words is not None}
    if not held:
        fail(_NOTHING_AGAINST.format("any line"))
    for number, words in held.items():
        # Beside the answer, which a script reads.
        for says in (f"Line {number}: “{words.text}”", words.objection):
            print(_printable(says), file=sys.stderr)
    if not parsed.yes:
        print("Do you answer for these words? [y/N] ", end="", file=sys.stderr, flush=True)
        if sys.stdin.readline().strip().casefold() not in ("y", "yes"):
            fail("nothing was confirmed")
    return list(held.values())


_NOTHING_AGAINST = (
    "nothing is said against {} just now, so there is nothing to confirm. If its cycle is held, resume it, and it says "
    "what is wrong"
)


def _changed(client: BaseClient, video: VideoView, changes: list[Change]) -> VideoChangedView:
    return client.change_video(video.production_id, expected_revision=video.revision, changes=changes)


def _changes(path: Path, fail: Fail) -> list[Change]:
    known: TypeAdapter[list[Change]] = TypeAdapter(list[Change])
    try:
        return known.validate_python(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        fail(f"cannot use changes JSON: {_why(error)}")


def _save(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> dict[str, object]:
    """Save the video with its captions, credits and picture beside it, or one take. All of it or nothing, and nothing that is
    there is replaced."""
    to: Path = parsed.to
    if not to.name or to.is_dir():
        fail(f"{to} is a folder; name the file to save")
    video = client.get_video(parsed.production_id)
    if parsed.take:
        take = _take(video, parsed.take)
        if take is None:
            fail("this video has no such take with a file")
        _write_all(client, video.production_id, {to: take["file_sha256"]}, {}, fail)
        return {"saved": [str(to)], "state": take["state"], "reason": take["reason"]}
    file = _file(video, parsed.file, fail)
    if not parsed.anyway:
        _refuse_unfit(video, file, parsed, fail)
    texts: dict[Path, Callable[[], str]] = {}
    if file["has_captions"]:
        texts[to.with_suffix(".vtt")] = lambda: client.video_captions(video.production_id, sha256=file["file_sha256"])
    texts[to.with_suffix(".credits.txt")] = lambda: client.video_credits(
        video.production_id, sha256=file["file_sha256"]
    )
    # Many disks take two names for one that differ only in capitals.
    picture = to.with_suffix(".jpg")
    beside = [*texts, *([picture] if file.get("picture_sha256") else [])]
    if to.name.casefold() in {path.name.casefold() for path in beside}:
        fail(f"{to.name} is the name for the captions, the credits or the picture; choose another one, such as video.mp4")
    files = {to: file["file_sha256"], **({picture: file["picture_sha256"]} if file.get("picture_sha256") else {})}
    _write_all(client, video.production_id, files, texts, fail)
    told = {key: file[key] for key in ("is_ready", "why_not", "is_current", "notes")}
    return {"saved": [str(path) for path in (*files, *texts)], **told}


def _save_slides(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> dict[str, object]:
    video, folder = client.get_video(parsed.production_id), parsed.to
    if not video.slides:
        fail("no slides are drawn for this")
    files = {folder / f"slide-{number}.jpg": slide["sha256"] for number, slide in enumerate(video.slides, 1)}
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        fail(f"cannot make the folder: {_why(error)}")
    _write_all(client, video.production_id, files, {}, fail)
    return {"saved": [str(path) for path in files], "says": [slide["says"] for slide in video.slides]}


def _take(video: VideoView, take_id: str) -> dict[str, Any] | None:
    parts = [*video.lines, *video.shots, *([video.music] if video.music else [])]
    takes = [*(take for part in parts for take in part["takes"]), *video.other_takes]
    return next((take for take in takes if take["take_id"] == take_id and take["file_sha256"]), None)


def _file(video: VideoView, sha256: str | None, fail: Fail) -> dict[str, Any]:
    """The newest finished file, or the one with this hash."""
    if video.file is None:
        fail("this video has no finished file yet")
    newest = video.file.model_dump(mode="json")
    if sha256 in (None, newest["file_sha256"]):
        return newest
    found = next((one for one in reversed(video.earlier_files) if one["file_sha256"] == sha256), None)
    if found is None:
        fail("this video has no such finished file")
    return {**found, "is_current": False}


def _refuse_unfit(video: VideoView, file: dict[str, Any], parsed: argparse.Namespace, fail: Fail) -> None:
    """Hand over no file that did not pass, and none that the video has left behind, unless that very one was named."""
    why = []
    if not file["is_ready"]:
        why.append(str(file["why_not"]))
    elif not file["is_current"] and not parsed.file:
        why.append("The video was changed after this file was made, and the new one is not finished.")
    if not why:
        return
    good = next((one for one in reversed(video.earlier_files) if one["is_ready"]), None)
    if good is not None and not file["is_ready"]:
        name = shlex.quote(str(parsed.to))
        command = f"content base video save {video.production_id} --file {good['file_sha256']} --to {name}"
        why.append(f"An earlier file, of {good['made_at']}, passed its checks. To save that one: {command}")
    fail(" ".join([*why, "Add --anyway to save this one as it is."]))


def _write_all(
    client: BaseClient, production_id: str, files: dict[Path, str], texts: dict[Path, Callable[[], str]], fail: Fail
) -> None:
    """The texts first: a video without its credits may not be shown."""
    for path in (*files, *texts):
        if os.path.lexists(path):
            fail(f"{path} is already there; choose another name")
    try:
        with Saving() as saving:
            for path, text in texts.items():
                saving.new(path).write_text(text(), encoding="utf-8")
            for path, sha256 in files.items():
                client.fetch_video_file(production_id, sha256, saving.new(path))
            saving.give_names()
    except FileExistsError as error:
        fail(f"a name was taken meanwhile, so nothing was saved: {error.filename2 or error.filename}")
    except OSError as error:
        fail(f"cannot save the file: {error.strerror or error}")
