#!/usr/bin/env python
"""Drive two real base cycles (approval, then autonomous) through the local API."""
import argparse
import sys
import time
import uuid
from pathlib import Path

import httpx

TERMINAL_WAIT = {"running", "waiting"}
POLL_SECONDS = 2
TIMEOUT_SECONDS = 180


def main() -> int:
    default_state = Path.home() / ".local/share/salience/dev"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "state_dir", nargs="?", default=str(default_state),
        help="state directory used by dev-local-stack.sh (holds the token file)",
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--token-file", default=None)
    args = parser.parse_args()
    token_file = Path(args.token_file) if args.token_file else Path(args.state_dir) / "token"
    try:
        token = token_file.read_text().strip()
    except FileNotFoundError:
        print(f"No token file at {token_file}. Run scripts/dev-local-stack.sh up first.", file=sys.stderr)
        return 1
    bearer = {"Authorization": f"Bearer {token}"}
    fixture = {**bearer, "X-Salience-Scopes": "control:read,control:write"}
    try:
        with httpx.Client(base_url=args.base_url, timeout=60) as http:
            return run(http, bearer, fixture)
    except httpx.HTTPStatusError as error:
        print(f"HTTP error: {error.response.status_code} {error.request.url}: {error.response.text}", file=sys.stderr)
    except httpx.HTTPError as error:
        print(f"HTTP failure: {error!r}", file=sys.stderr)
    except TimeoutError as error:
        print(str(error), file=sys.stderr)
    return 1


def call(http, method, path, headers, **kwargs):
    response = http.request(method, path, headers=headers, **kwargs)
    response.raise_for_status()
    return response.json()


def run(http, bearer, fixture) -> int:
    slug = f"drive-{uuid.uuid4().hex[:10]}"
    workspace = call(http, "POST", "/v1/workspaces", fixture, json={"slug": slug, "display_name": f"Drive {slug}"})
    workspace_id = workspace["workspace_id"]
    program = call(
        http, "POST", f"/v1/workspaces/{workspace_id}/programs", fixture,
        json={"slug": slug, "name": f"Drive {slug}", "niche": "home coffee brewing"},
    )
    program_id = program["content_program_id"]
    print(f"workspace {workspace_id}, program {program_id}")

    unfinished = []
    for mode in ("approval", "autonomous"):
        goal = call(
            http, "POST", "/v1/base/goals", bearer,
            json={
                "workspace_id": workspace_id,
                "content_program_id": program_id,
                "niche": "home coffee brewing",
                "mode": mode,
                "max_cycle_spend_micros": 0,
            },
        )
        cycle = call(http, "POST", f"/v1/base/goals/{goal['goal_id']}/cycles", bearer)
        print(f"\n== {mode} goal {goal['goal_id']}, cycle {cycle['cycle_id']}")
        cycle = follow(http, bearer, cycle["cycle_id"], approve=(mode == "approval"))
        print(f"final state: {cycle['state']}")
        for event in cycle["timeline"]:
            print(f"  {event['at'][11:19]}  {event['summary']}")
        if cycle["state"] != "completed":
            last = cycle["timeline"][-1]["summary"] if cycle["timeline"] else "(no timeline)"
            unfinished.append(f"{mode} cycle {cycle['cycle_id']} ended {cycle['state']}: {last}")

    notes = call(http, "GET", "/v1/base/notifications", bearer)
    print(f"\nnotifications: {len(notes)}")
    if unfinished:
        for line in unfinished:
            print(f"NOT COMPLETED: {line}", file=sys.stderr)
        return 1
    return 0


def follow(http, bearer, cycle_id, approve) -> dict:
    deadline = time.monotonic() + TIMEOUT_SECONDS
    handled = set()
    while True:
        cycle = call(http, "GET", f"/v1/base/cycles/{cycle_id}", bearer)
        if cycle["state"] not in TERMINAL_WAIT:
            return cycle
        approval_id = cycle.get("pending_approval_id")
        if approve and cycle["state"] == "waiting" and approval_id and approval_id not in handled:
            approval = call(http, "GET", f"/v1/base/approvals/{approval_id}", bearer)
            print(f"  approval needed at the {approval['gate']} gate: {approval['summary']}")
            call(
                http, "POST", f"/v1/base/approvals/{approval_id}/decision", bearer,
                json={
                    "action": "approve",
                    "reason": "Approved by the drive script.",
                    "subject_sha256": approval["subject_sha256"],
                },
            )
            handled.add(approval_id)
            continue
        if time.monotonic() >= deadline:
            raise TimeoutError(f"cycle {cycle_id} still {cycle['state']} after {TIMEOUT_SECONDS}s")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    sys.exit(main())
