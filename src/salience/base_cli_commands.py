"""The commands of `content base ...` with their options and help. What each one does is in base_cli.py."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import get_args

from salience.base.contracts import ApprovalStatus, Gate, Mode
from salience.studio.library import KINDS

MODES = list(get_args(Mode))
APPROVAL_STATUSES = list(get_args(ApprovalStatus))
GATES = list(get_args(Gate))


def add_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """All of them, in the order in which the help names them."""
    _making_commands(commands)
    _writing_commands(commands)
    _channel_commands(commands)
    _goal_commands(commands)
    _cycle_commands(commands)
    _approval_commands(commands)
    commands.add_parser("scenes", help="what can be drawn in space for a shot, each with an example")
    commands.add_parser("tools", help="the tools that make videos here, and whether each works")
    _video_commands(commands.add_parser("video"))
    _posting_commands(commands)
    _talk_commands(commands)
    _result_commands(commands)
    _permission_commands(commands)
    _overview_commands(commands)
    commands.add_parser("notifications")
    _reviewer_commands(commands.add_parser("reviewer"))


def _making_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """The page, and videos from a few words or a script."""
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


def _writing_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Posts, threads and slides from checked facts."""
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


def _channel_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Channels, which choose their own topics."""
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


def _goal_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Goals with their timetables, and a single run."""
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


def _timetable_flags(parser: argparse.ArgumentParser) -> argparse._MutuallyExclusiveGroup:
    """Gives the group that the limit for a month is in."""
    parser.add_argument("--at", help="with days: the time of day, such as 09:00")
    parser.add_argument("--time-zone", help="such as Europe/Berlin; without one it is UTC")
    limit = parser.add_mutually_exclusive_group()
    limit.add_argument("--month-limit-micros", type=int, help="the most that its cycles may cost in a month")
    return limit


def _cycle_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """The cycles of a goal."""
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


def _approval_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """The requests that wait for a person."""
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


def _posting_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """The places, and what is posted there."""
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


def _result_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """What went out, what is to come, and what was learned."""
    calendar = commands.add_parser("calendar", help="what went out, what is to come, and the days with nothing")
    calendar.add_argument("--days", type=int, default=14)
    calendar.add_argument("--back", type=int, default=7, help="how many past days (default 7)")
    calendar.add_argument("--time-zone", default="UTC", help="such as Europe/Berlin")
    report = commands.add_parser("report", help="what went out, how it does, what was learned, and what needs you")
    report.add_argument("--days", type=int, default=7)
    report.add_argument("--time-zone", default="UTC", help="such as Europe/Berlin")
    commands.add_parser("learned", help="what a goal's results have shown so far").add_argument("goal_id")


def _permission_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """What is allowed ahead of time, and the record of it all."""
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


def _overview_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Everything at once, for a person or an agent."""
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


def _reviewer_commands(reviewer: argparse.ArgumentParser) -> None:
    reviewer_commands = reviewer.add_subparsers(dest="reviewer_command", required=True)
    add = reviewer_commands.add_parser("add", help="invite somebody to answer requests")
    add.add_argument("name")
    add.add_argument("--may-spend", action="store_true", help="their yes also counts for what costs money")
    add.add_argument("--may-publish", action="store_true", help="their yes also counts for what goes outside")
    reviewer_commands.add_parser("list", help="who can review, and what their yes counts for")
    reviewer_commands.add_parser("remove", help="end their token now; what they decided stays").add_argument("name")
