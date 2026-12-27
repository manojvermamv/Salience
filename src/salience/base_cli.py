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
from typing import Any, NoReturn
from urllib.parse import urlsplit

from pydantic import BaseModel, TypeAdapter

from salience.base.contracts import PlaceWish, PublishTarget
from salience.base_cli_commands import add_commands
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
from salience.studio.production import AcceptVideo, Change, ChooseTake, ConfirmWords, RedoShot, SetLine, SetScene, SetShot, VideoSettings
from salience.studio.scenes import scene_from_pairs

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


def add_base_parser(parser: argparse.ArgumentParser) -> None:
    parser.set_defaults(base_parser=parser)
    parser.epilog = FIRST
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    commands = parser.add_subparsers(dest="base_command", required=True)
    add_commands(commands)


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
    if command in ("open", "make", "story", "write", "slides", "channel"):
        return _make(parsed, client, fail)
    if command in ("goals", "run", "goal"):
        return _goal(parsed, client, fail)
    if command == "cycle":
        return _cycle(parsed, client)
    if command in ("approvals", "approval"):
        return _approval(parsed, client)
    if command in ("allow", "allowed", "take-back", "record"):
        return _permission(parsed, client, fail)
    if command == "video":
        return _video(parsed, client, fail)
    if command in ("places", "posts", "post", "post-text"):
        return _posting(parsed, client, fail)
    if command in ("comments", "comment", "reply", "ideas", "idea"):
        return _talk(parsed, client)
    if command == "stop-all" and parsed.workspace_id is None:
        return client.stop_everything(parsed.reason)
    if command == "stop-all":
        return client.stop_all(parsed.workspace_id, parsed.reason)
    if command == "reviewer":
        return _reviewer(parsed, client)
    return _look(parsed, client)


def _make(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> object:
    command = parsed.base_command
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
    return _channel(parsed, client, fail)


def _goal(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> object:
    if parsed.base_command == "goals":
        return client.list_goals(parsed.workspace_id)
    if parsed.base_command == "run":
        return client.run(_spec(parsed, fail))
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


def _cycle(parsed: argparse.Namespace, client: BaseClient) -> object:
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


def _approval(parsed: argparse.Namespace, client: BaseClient) -> object:
    if parsed.base_command == "approvals":
        return client.list_approvals(parsed.status)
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


def _permission(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> object:
    command = parsed.base_command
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
    return client.check_record(parsed.workspace_id, seq=parsed.seq, sha256=parsed.sha256)


def _posting(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> object:
    command = parsed.base_command
    if command == "places":
        return client.places()
    if command == "posts":
        return client.posts() if parsed.goal_id is None else client.goal_posts(parsed.goal_id)
    if command == "post":
        return _post(parsed, client)
    return client.post_text(
        _parts(parsed, fail), parsed.to, at=parsed.at, time_zone=parsed.time_zone, who_can_see=parsed.who_can_see,
        language=parsed.language, made_with_ai=parsed.made_with_ai,
    )


def _look(parsed: argparse.Namespace, client: BaseClient) -> object:
    """What only shows something."""
    command = parsed.base_command
    if command == "report":
        return client.report(days=parsed.days, time_zone=parsed.time_zone)
    if command == "library":
        return client.library(" ".join(parsed.words), kind=parsed.kind, most=parsed.most)
    if command == "status" and parsed.workspace_id is None:
        return client.home()
    if command == "status":
        return client.status(parsed.workspace_id)
    if command == "notifications":
        return client.notifications()
    if command == "tools":
        return client.tools()
    if command == "scenes":
        return client.scenes()
    if command == "calendar":
        return client.calendar(days=parsed.days, back=parsed.back, time_zone=parsed.time_zone)
    return client.goal_learned(parsed.goal_id)


def _reviewer(parsed: argparse.Namespace, client: BaseClient) -> object:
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
