"""Control-plane commands for existing, consent-controlled avatar inventory."""

import argparse
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from uuid import UUID

_ROLES = ("likeness", "voice")
_PURPOSES = ("select", "generate", "reuse", "retry", "deliver")


def _revision(value: str) -> int:
    revision = int(value)
    if not 1 <= revision <= 2_147_483_647:
        raise argparse.ArgumentTypeError("revision must be between 1 and 2147483647")
    return revision


def add_avatar_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="avatar_action", required=True)
    for action in ("list", "inspect", "create", "revise", "revoke", "authorize", "media"):
        command = actions.add_parser(action)
        command.add_argument("--program-id", type=UUID, required=True)
        if action not in {"list", "create"}:
            command.add_argument("artifact_id", type=UUID)
        if action in {"inspect", "revoke", "authorize", "media"}:
            command.add_argument("--revision", type=_revision, required=action != "inspect")
        if action in {"create", "revise"}:
            command.add_argument("--label", required=True)
            for role in _ROLES:
                command.add_argument(f"--{role}-asset-id", type=UUID)
                command.add_argument(f"--{role}-identity-id", type=UUID)
        if action == "revise":
            command.add_argument("--expected-revision", type=_revision, required=True)
        if action in {"revoke", "authorize", "media"}:
            command.add_argument("--role", choices=_ROLES, required=True)
        if action in {"authorize", "media"}:
            command.add_argument("--channel", required=True)
            command.add_argument("--territory", required=True)
            command.add_argument("--commercial-use", action=argparse.BooleanOptionalAction, required=True)
        if action == "authorize":
            command.add_argument("--purpose", choices=_PURPOSES, required=True)
        if action == "media":
            command.add_argument("--output", type=Path, required=True)


def _revision_payload(args: argparse.Namespace) -> dict:
    payload = {"label": args.label}
    for role in _ROLES:
        asset = getattr(args, f"{role}_asset_id")
        identity = getattr(args, f"{role}_identity_id")
        if (asset is None) != (identity is None):
            raise ValueError(f"supply both the {role} asset ID and identity ID")
        if asset is not None:
            payload[role] = {"asset_id": str(asset), "identity_id": str(identity)}
    if len(payload) == 1:
        raise ValueError("supply at least one avatar role")
    return payload


def _download_media(path: str, output: Path, params: dict) -> dict:
    from salience.cli import _v4_response

    with _v4_response(method="GET", path=path, params=params) as response:
        response.raise_for_status()
        with NamedTemporaryFile(prefix=".salience-avatar-", dir=output.parent, delete_on_close=False) as target:
            for chunk in response.iter_bytes():
                target.write(chunk)
            target.close()
            os.link(target.name, output)
    return {"output": str(output)}


def run_avatar_command(args: argparse.Namespace) -> dict:
    from salience.cli import _v4_request

    action = args.avatar_action
    path = f"/v1/programs/{args.program_id}/avatars"
    if action == "list":
        return _v4_request(method="GET", path=path)
    if action == "create":
        return _v4_request(method="POST", path=path, payload=_revision_payload(args))
    path += f"/{args.artifact_id}"
    if action == "inspect":
        if args.revision is not None:
            path += "?" + urlencode({"revision": args.revision})
        return _v4_request(method="GET", path=path)
    if action == "revise":
        payload = _revision_payload(args) | {"expected_revision": args.expected_revision}
        return _v4_request(method="POST", path=path + "/revisions", payload=payload)
    if action == "revoke":
        return _v4_request(
            method="POST", path=path + "/revoke",
            payload={"revision": args.revision, "role": args.role},
        )
    path += f"/revisions/{args.revision}/{args.role}"
    use_context = {
        "channel": args.channel,
        "territory": args.territory,
        "commercial_use": args.commercial_use,
    }
    if action == "authorize":
        return _v4_request(
            method="POST", path=path + "/authorize", payload=use_context | {"purpose": args.purpose},
        )
    return _download_media(path + "/media", args.output, use_context | {"purpose": "retrieve"})
