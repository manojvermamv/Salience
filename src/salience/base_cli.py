"""`content base ...`: drive the base contract by hand through the typed SDK client."""

from __future__ import annotations

import argparse
import json
import os
import unicodedata
from pathlib import Path
from collections.abc import Callable
from typing import Any, NoReturn, get_args

from pydantic import BaseModel

from salience.base.contracts import ApprovalStatus, Gate, Mode, PublishTarget
from salience.intelligence.video_intent import VideoIntent
from salience.sdk.base import BaseApiError, BaseClient

MODES = list(get_args(Mode))
APPROVAL_STATUSES = list(get_args(ApprovalStatus))
GATES = list(get_args(Gate))
DEFAULT_URL = "http://127.0.0.1:8000"
Fail = Callable[[str], NoReturn]
MISSING_TOKEN = "Set CONTROL_PLANE_TOKEN to the owner or reviewer token."


def _spec_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--program-id", required=True)
    parser.add_argument("--niche", required=True)
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--max-cycle-spend-micros", type=int)
    parser.add_argument("--creative-budget-id")
    parser.add_argument("--video-intent-json", type=Path)
    parser.add_argument("--publish-json", type=Path, help="a PublishTarget: publisher account, budget, destination")
    parser.add_argument(
        "--person-gate", action="append", choices=GATES, default=[], dest="person_gates",
        help="a gate a person must answer whatever the mode (repeatable)",
    )
    parser.add_argument("--approval-ttl-seconds", type=int)


def add_base_parser(parser: argparse.ArgumentParser) -> None:
    parser.set_defaults(base_parser=parser)
    commands = parser.add_subparsers(dest="base_command", required=True)

    goal = commands.add_parser("goal")
    goal_commands = goal.add_subparsers(dest="goal_command", required=True)
    create = goal_commands.add_parser("create")
    _spec_flags(create)
    create.add_argument("--max-cycles", type=int)
    for name in ("show", "cycles", "stop", "start"):
        goal_commands.add_parser(name).add_argument("goal_id")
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

    stop_all = commands.add_parser("stop-all")
    stop_all.add_argument("--workspace-id", required=True)
    stop_all.add_argument("--reason", required=True)
    commands.add_parser("status").add_argument("--workspace-id", required=True)
    commands.add_parser("notifications")
    reviewer = commands.add_parser("reviewer")
    reviewer_commands = reviewer.add_subparsers(dest="reviewer_command", required=True)
    reviewer_commands.add_parser("add").add_argument("name")


# What a timeline line's detail says about research's sources: the topic's meaning, and each source left out.
# Titles and subjects come from outside.
_SOURCE_DETAIL = ("topic_meaning", "judge_id", "left_out")
# The direction codes that make text read in another order than it is written.
_REORDERING = frozenset({"LRE", "RLE", "LRO", "RLO", "PDF", "LRI", "RLI", "FSI", "PDI"})


def _plain(value: object) -> object:
    if isinstance(value, BaseModel):
        reply = value.model_dump(mode="json")
        # A one-off run's reply holds its cycle; any other reply with a timeline is the cycle.
        cycle = reply.get("cycle", reply)
        for entry in cycle.get("timeline", ()):
            detail = entry["detail"]
            detail.update({key: _printable(detail[key]) for key in _SOURCE_DETAIL if key in detail})
        return reply
    if isinstance(value, list):
        return [_plain(item) for item in value]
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
        "max_cycles": getattr(parsed, "max_cycles", None),
    }
    spec.update({key: value for key, value in optional.items() if value is not None})
    if parsed.person_gates:
        spec["overrides"] = {gate: "person" for gate in parsed.person_gates}
    if parsed.video_intent_json is not None:
        spec["video_intent"] = _json_file(parsed.video_intent_json, VideoIntent, "video intent", fail)
    if parsed.publish_json is not None:
        spec["publish"] = _json_file(parsed.publish_json, PublishTarget, "publish", fail)
    return spec


def _json_file(path: Path, model: type[BaseModel], what: str, fail: Fail) -> dict[str, Any]:
    """Read a JSON file as `model`, in its JSON form; a missing, broken or invalid file fails the command."""
    try:
        return model.model_validate(json.loads(path.read_text(encoding="utf-8"))).model_dump(mode="json")
    except (OSError, ValueError) as error:  # pydantic's ValidationError is a ValueError
        fail(f"cannot use {what} JSON: {error}")


def _fail(parsed: argparse.Namespace) -> Fail:
    parser: argparse.ArgumentParser = parsed.base_parser

    def fail(message: str) -> NoReturn:
        parser.error(message)

    return fail


def run_base_command(parsed: argparse.Namespace, client: BaseClient | None = None) -> object:
    fail = _fail(parsed)
    if client is None:
        token = os.environ.get("CONTROL_PLANE_TOKEN")
        if not token:
            fail(MISSING_TOKEN)
        client = BaseClient(os.environ.get("SALIENCE_CONTROL_URL", DEFAULT_URL), token)
    try:
        return _plain(_dispatch(parsed, client, fail))
    except BaseApiError as error:
        # A refusal shows its status; an unreachable API (0) or an unreadable success reply does not.
        fail(f"{error.status_code}: {error.message}" if error.status_code >= 300 else error.message)


def _dispatch(parsed: argparse.Namespace, client: BaseClient, fail: Fail) -> object:
    command = parsed.base_command
    if command == "goals":
        return client.list_goals(parsed.workspace_id)
    if command == "run":
        return client.run(_spec(parsed, fail))
    if command == "approvals":
        return client.list_approvals(parsed.status)
    if command == "stop-all":
        return client.stop_all(parsed.workspace_id, parsed.reason)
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
    return client.add_reviewer(parsed.name)
