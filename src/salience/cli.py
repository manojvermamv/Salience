"""Salience control-plane and local creative project commands."""

import argparse
import json
import os
from pathlib import Path
from typing import Sequence

import httpx

CONTROL_TIMEOUT_SECONDS = 10


def _control_url(path: str) -> str:
    base_url = os.environ.get("SALIENCE_CONTROL_URL", "http://127.0.0.1:8000")
    return f"{base_url.rstrip('/')}{path}"


def _request(
    *, method: str, path: str, payload: dict[str, object] | None = None
) -> dict[str, object]:
    token = os.environ["CONTROL_PLANE_TOKEN"]
    scopes = os.environ.get("SALIENCE_CONTROL_SCOPES", "control:read,control:write")
    response = httpx.request(
        method,
        _control_url(path),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Salience-Scopes": scopes,
        },
        json=payload,
        timeout=CONTROL_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json()


def _v4_endpoint(path: str) -> tuple[str, dict[str, str]]:
    token = os.environ["SALIENCE_CONTROL_JWT"]
    return _control_url(path), {"Authorization": f"Bearer {token}"}


def _v4_request(
    *, method: str, path: str, payload: dict[str, object] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, object]:
    url, headers = _v4_endpoint(path)
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    response = httpx.request(
        method,
        url,
        headers=headers,
        json=payload,
        timeout=CONTROL_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json()


def _v4_response(*, method: str, path: str, params: dict | None = None):
    url, headers = _v4_endpoint(path)
    return httpx.stream(method, url, headers=headers, params=params, timeout=CONTROL_TIMEOUT_SECONDS)


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="content")
    subcommands = parser.add_subparsers(dest="command", required=True)
    jobs = subcommands.add_parser("jobs")
    job_commands = jobs.add_subparsers(dest="job_command", required=True)
    start = job_commands.add_parser("start-dummy")
    start.add_argument("--idempotency-key", required=True)
    start.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=True)
    inspect = job_commands.add_parser("inspect")
    inspect.add_argument("job_id")
    intelligence = subcommands.add_parser("intelligence")
    intelligence_commands = intelligence.add_subparsers(dest="intelligence_command", required=True)
    intelligence_start = intelligence_commands.add_parser("start")
    intelligence_start.add_argument("--workspace-id", required=True)
    intelligence_start.add_argument("--program-id", required=True)
    intelligence_start.add_argument("--niche", required=True)
    intelligence_start.add_argument("--idempotency-key", required=True)
    intelligence_start.add_argument("--video-intent-json", type=Path)
    intelligence_start.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=True)
    intelligence_inspect = intelligence_commands.add_parser("inspect")
    intelligence_inspect.add_argument("job_id")
    intelligence_schedule = intelligence_commands.add_parser("schedule")
    intelligence_schedule.add_argument("--workspace-id", required=True)
    intelligence_schedule.add_argument("--program-id", required=True)
    intelligence_schedule.add_argument("--name", required=True)
    intelligence_schedule.add_argument("--every-seconds", required=True, type=int)
    intelligence_schedule.add_argument("--niche", required=True)
    intelligence_brief = intelligence_commands.add_parser("brief")
    intelligence_brief.add_argument("--program-id", required=True)
    intelligence_brief.add_argument("--opportunity-id", required=True)
    intelligence_brief.add_argument("--idempotency-key", required=True)
    intelligence_brief.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=True)
    intelligence_inspect_brief = intelligence_commands.add_parser("inspect-brief")
    intelligence_inspect_brief.add_argument("brief_id")
    intelligence_resume_brief = intelligence_commands.add_parser("resume-brief")
    intelligence_resume_brief.add_argument("job_id")
    creative = subcommands.add_parser("creative")
    creative_commands = creative.add_subparsers(dest="creative_command", required=True)
    creative_start = creative_commands.add_parser("start")
    creative_start.add_argument("--workspace-id", required=True)
    creative_start.add_argument("--program-id", required=True)
    creative_start.add_argument("--brief-id", required=True)
    creative_start.add_argument("--idempotency-key", required=True)
    creative_start.add_argument("--profile-key", required=True)
    creative_start.add_argument("--profile-version", type=int, default=1)
    creative_start.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=True)
    creative_inspect = creative_commands.add_parser("inspect")
    creative_inspect.add_argument("job_id")
    creative_lineage = creative_commands.add_parser("package-lineage")
    creative_lineage.add_argument("ready_package_id")
    creative_render = creative_commands.add_parser("render-local")
    creative_render.add_argument("--plan", type=Path, required=True)
    creative_render.add_argument("--renderer", type=Path, required=True)
    creative_render.add_argument("--output", type=Path, required=True)
    creative_render.add_argument("--timeout-seconds", type=int, default=3600)
    from salience.creative.avatar_cli import add_avatar_parser
    from salience.creative.project_cli import add_project_parser

    add_avatar_parser(creative_commands.add_parser("avatar"))
    add_project_parser(creative_commands.add_parser("project"))
    creative_review = creative_commands.add_parser("verify-review")
    creative_review.add_argument("--plan", type=Path, required=True)
    creative_review.add_argument("--asset", type=Path, required=True)
    creative_review.add_argument("--review", type=Path, required=True)
    publication = subcommands.add_parser("publication")
    publication_commands = publication.add_subparsers(dest="publication_command", required=True)
    publication_start = publication_commands.add_parser("start")
    publication_start.add_argument("--workspace-id", required=True)
    publication_start.add_argument("--program-id", required=True)
    publication_start.add_argument("--ready-package-id", required=True)
    publication_start.add_argument("--publisher-account-id", required=True)
    publication_start.add_argument("--publication-approval-request-id", required=True)
    publication_start.add_argument("--budget-id", required=True)
    publication_start.add_argument("--idempotency-key", required=True)
    publication_inspect = publication_commands.add_parser("inspect")
    publication_inspect.add_argument("job_id")
    publication_cancel = publication_commands.add_parser("cancel")
    publication_cancel.add_argument("job_id")
    publication_schedule = publication_commands.add_parser("schedule")
    publication_schedule.add_argument("--workspace-id", required=True)
    publication_schedule.add_argument("--program-id", required=True)
    publication_schedule.add_argument("--publication-request-id", required=True)
    publication_schedule.add_argument("--publication-plan-id", required=True)
    publication_schedule.add_argument("--schedule-version", required=True, type=int)
    publication_schedule.add_argument("--name", required=True)
    publication_schedule.add_argument("--every-seconds", required=True, type=int)
    publication_schedule.add_argument("--budget-id", required=True)
    agents = subcommands.add_parser("agents")
    agent_commands = agents.add_subparsers(dest="agent_command", required=True)
    agent_commands.add_parser("list")
    describe = agent_commands.add_parser("describe")
    describe.add_argument("agent_id")
    run = agent_commands.add_parser("run")
    run.add_argument("agent_id")
    run.add_argument("--niche", required=True)
    run.add_argument("--mode", choices=("sync", "async"), default="async")
    cycles = subcommands.add_parser("cycles")
    cycle_commands = cycles.add_subparsers(dest="cycle_command", required=True)
    goal_create = cycle_commands.add_parser("goal-create")
    goal_create.add_argument("--workspace-id", required=True)
    goal_create.add_argument("--spec-json", required=True)
    goal_create.add_argument("--idempotency-key", required=True)
    goal_revise = cycle_commands.add_parser("goal-revise")
    goal_revise.add_argument("--goal-id", required=True)
    goal_revise.add_argument("--spec-json", required=True)
    goal_revise.add_argument("--expected-revision", type=int, required=True)
    goal_revise.add_argument("--idempotency-key", required=True)
    goal_revise.add_argument("--reason", required=True)
    goal_state = cycle_commands.add_parser("goal-state")
    goal_state.add_argument("--goal-id", required=True)
    goal_state.add_argument("--state", choices=("draft", "active", "paused", "completed", "cancelled"), required=True)
    goal_state.add_argument("--expected-revision", type=int, required=True)
    goal_state.add_argument("--expected-state-revision", type=int, required=True)
    goal_state.add_argument("--idempotency-key", required=True)
    goal_state.add_argument("--reason", required=True)
    goal_inspect = cycle_commands.add_parser("goal-inspect")
    goal_inspect.add_argument("--goal-id", required=True)
    baseline = cycle_commands.add_parser("baseline-approve")
    baseline.add_argument("--goal-id", required=True)
    baseline.add_argument("--expected-revision", type=int, required=True)
    baseline.add_argument("--expires-at", required=True)
    baseline.add_argument("--reason", required=True)
    baseline_revoke = cycle_commands.add_parser("baseline-revoke")
    baseline_revoke.add_argument("--goal-id", required=True)
    baseline_revoke.add_argument("--approval-id", required=True)
    baseline_revoke.add_argument("--reason", required=True)
    cycle_request = cycle_commands.add_parser("request")
    cycle_request.add_argument("--goal-id", required=True)
    cycle_request.add_argument("--request-json", required=True)
    cutover_prepare = cycle_commands.add_parser("cutover-prepare")
    cutover_prepare.add_argument("--goal-id", required=True)
    cutover_prepare.add_argument("--legacy-schedule-id", required=True)
    cutover_prepare.add_argument("--expected-revision", type=int, required=True)
    cutover_prepare.add_argument("--first-v4-slot", required=True)
    cutover_prepare.add_argument("--idempotency-key", required=True)
    cutover_inspect = cycle_commands.add_parser("cutover-inspect")
    cutover_inspect.add_argument("--goal-id", required=True)
    for action in ("activate", "rollback"):
        transition = cycle_commands.add_parser(f"cutover-{action}")
        transition.add_argument("--goal-id", required=True)
        transition.add_argument("--idempotency-key", required=True)
    cutover_poll = cycle_commands.add_parser("cutover-poll")
    cutover_poll.add_argument("--goal-id", required=True)
    cutover_poll.add_argument("--expected-revision", type=int, required=True)
    cutover_poll.add_argument("--idempotency-key", required=True)
    intent_inspect = cycle_commands.add_parser("intent-inspect")
    intent_inspect.add_argument("--intent-id", required=True)
    cycle_admit = cycle_commands.add_parser("admit")
    cycle_admit.add_argument("--intent-id", required=True)
    cycle_inspect = cycle_commands.add_parser("inspect")
    cycle_inspect.add_argument("--cycle-id", required=True)
    cycle_cancel = cycle_commands.add_parser("cancel")
    cycle_cancel.add_argument("--cycle-id", required=True)
    cycle_cancel.add_argument("--reason", required=True)
    cycle_events = cycle_commands.add_parser("events")
    cycle_events.add_argument("--cycle-id", required=True)
    cycle_events.add_argument("--limit", type=int, default=50)
    cycle_events.add_argument("--after")
    for name in ("stop-workspace", "stop-goal"):
        stop = cycle_commands.add_parser(name)
        stop.add_argument("--workspace-id" if name == "stop-workspace" else "--goal-id", required=True)
        stop.add_argument("--state", choices=("stopped", "running"), required=True)
        stop.add_argument("--expected-revision", type=int, required=True)
        stop.add_argument("--idempotency-key", required=True)
        stop.add_argument("--reason", required=True)
    case_open = cycle_commands.add_parser("case-open")
    case_open.add_argument("--target", choices=("intents", "cycles"), required=True)
    case_open.add_argument("--target-id", required=True)
    case_open.add_argument("--case-json", required=True)
    case_inspect = cycle_commands.add_parser("case-inspect")
    case_inspect.add_argument("--case-id", required=True)
    case_review = cycle_commands.add_parser("case-review")
    case_review.add_argument("--case-id", required=True)
    case_review.add_argument("--review-json", required=True)
    case_review.add_argument("--idempotency-key", required=True)
    for name in ("case-resume", "case-terminalize"):
        case_transition = cycle_commands.add_parser(name)
        case_transition.add_argument("--case-id", required=True)
        case_transition.add_argument("--expected-revision", type=int, required=True)
        case_transition.add_argument("--idempotency-key", required=True)
    case_archive = cycle_commands.add_parser("case-archive")
    case_archive.add_argument("--case-id", required=True)
    case_archive.add_argument("--archive-json", required=True)
    notification_ack = cycle_commands.add_parser("notification-ack")
    notification_ack.add_argument("--notification-id", required=True)

    legacy = subcommands.add_parser('legacy-intelligence')
    legacy_commands = legacy.add_subparsers(dest='legacy_command', required=True)
    legacy_submit = legacy_commands.add_parser('submit')
    legacy_submit.add_argument('--command-json',required=True)
    legacy_brief = legacy_commands.add_parser('brief')
    legacy_brief.add_argument('--command-json',required=True)
    legacy_inspect = legacy_commands.add_parser('inspect')
    legacy_inspect.add_argument('job_id')
    legacy_cancel = legacy_commands.add_parser('cancel')
    legacy_cancel.add_argument('job_id')
    legacy_cancel.add_argument('--reason',required=True)
    legacy_bind = legacy_commands.add_parser('bind-schedule')
    legacy_bind.add_argument('goal_id')
    legacy_bind.add_argument('--expected-revision',required=True,type=int)
    legacy_bind.add_argument('--niche',required=True)
    legacy_adopt = legacy_commands.add_parser('adopt-native-schedule')
    legacy_adopt.add_argument('goal_id')
    legacy_adopt.add_argument('--command-json',required=True)
    legacy_jobs = subcommands.add_parser('legacy-jobs')
    legacy_job_commands = legacy_jobs.add_subparsers(dest='legacy_job_command', required=True)
    legacy_dummy = legacy_job_commands.add_parser('dummy')
    legacy_dummy.add_argument('--command-json', required=True)
    legacy_inspect = legacy_job_commands.add_parser('inspect')
    legacy_inspect.add_argument('job_id')
    legacy_cancel_job = legacy_job_commands.add_parser('cancel')
    legacy_cancel_job.add_argument('job_id')
    legacy_cancel_job.add_argument('--reason',required=True)
    creative_legacy = subcommands.add_parser('legacy-creative')
    creative_commands = creative_legacy.add_subparsers(dest='legacy_creative_command', required=True)
    creative_submit = creative_commands.add_parser('submit')
    creative_submit.add_argument('--command-json', required=True)
    creative_inspect = creative_commands.add_parser('inspect')
    creative_inspect.add_argument('job_id')
    creative_cancel = creative_commands.add_parser('cancel')
    creative_cancel.add_argument('job_id')
    creative_cancel.add_argument('--reason',required=True)
    publication_legacy = subcommands.add_parser('legacy-publication')
    publication_legacy_commands = publication_legacy.add_subparsers(
        dest='legacy_publication_command', required=True
    )
    publication_submit = publication_legacy_commands.add_parser('submit')
    publication_submit.add_argument('--command-json', required=True)
    publication_inspect = publication_legacy_commands.add_parser('inspect')
    publication_inspect.add_argument('job_id')
    publication_cancel = publication_legacy_commands.add_parser('cancel')
    publication_cancel.add_argument('job_id')
    publication_cancel.add_argument('--reason', required=True)
    publication_bind_account = publication_legacy_commands.add_parser('bind-account')
    publication_bind_account.add_argument('goal_id')
    publication_bind_account.add_argument('--expected-revision', required=True, type=int)
    publication_bind_account.add_argument('--publisher-account-id', required=True)
    publication_bind_schedule = publication_legacy_commands.add_parser('bind-schedule')
    publication_bind_schedule.add_argument('goal_id')
    publication_bind_schedule.add_argument('--expected-revision', required=True, type=int)
    publication_adopt_schedule = publication_legacy_commands.add_parser('adopt-native-schedule')
    publication_adopt_schedule.add_argument('goal_id')
    publication_adopt_schedule.add_argument('--command-json', required=True)
    teams = subcommands.add_parser('agent-teams')
    team_commands = teams.add_subparsers(dest='team_command', required=True)
    for action in ('submit', 'inspect', 'cancel'):
        team_command = team_commands.add_parser(action)
        team_command.add_argument('--workspace-id', required=True)
        if action == 'submit':
            team_command.add_argument('--plan-json', required=True)
            team_command.add_argument('--idempotency-key', required=True)
        else:
            team_command.add_argument('--run-id', required=True)

    from salience.base_cli import add_base_parser

    add_base_parser(subcommands.add_parser("base"))
    parsed = parser.parse_args(arguments)
    if parsed.command == 'legacy-creative':
        if parsed.legacy_creative_command == 'submit':
            result = _v4_request(method='POST',path='/v1/creative/runs',payload=json.loads(parsed.command_json))
        elif parsed.legacy_creative_command == 'inspect':
            result = _v4_request(method='GET',path=f'/v1/creative/runs/{parsed.job_id}')
        else:
            result = _v4_request(method='POST',path=f'/v1/creative/runs/{parsed.job_id}/cancel',payload={'reason':parsed.reason})
        print(json.dumps(result))
        return
    if parsed.command == 'legacy-publication':
        if parsed.legacy_publication_command == 'submit':
            result = _v4_request(
                method='POST', path='/v1/publications/requests',
                payload=json.loads(parsed.command_json),
            )
        elif parsed.legacy_publication_command == 'inspect':
            result = _v4_request(
                method='GET', path=f'/v1/publications/runs/{parsed.job_id}'
            )
        elif parsed.legacy_publication_command == 'cancel':
            result = _v4_request(
                method='POST', path=f'/v1/publications/runs/{parsed.job_id}/cancel',
                payload={'reason': parsed.reason},
            )
        elif parsed.legacy_publication_command == 'bind-account':
            result = _v4_request(
                method='POST', path=f'/v1/publications/goals/{parsed.goal_id}/account-binding',
                payload={
                    'expected_revision': parsed.expected_revision,
                    'publisher_account_id': parsed.publisher_account_id,
                },
            )
        elif parsed.legacy_publication_command == 'bind-schedule':
            result = _v4_request(
                method='POST', path=f'/v1/publications/schedules/{parsed.goal_id}/bind',
                payload={'expected_revision': parsed.expected_revision},
            )
        else:
            result = _v4_request(
                method='POST', path=f'/v1/publications/schedules/{parsed.goal_id}/adopt-native',
                payload=json.loads(parsed.command_json),
            )
        print(json.dumps(result))
        return
    if parsed.command == 'legacy-jobs':
        if parsed.legacy_job_command == 'dummy':
            result = _v4_request(method='POST',path='/v1/jobs/dummy',payload=json.loads(parsed.command_json))
        elif parsed.legacy_job_command == 'inspect':
            result = _v4_request(method='GET',path=f'/v1/jobs/{parsed.job_id}')
        else:
            result = _v4_request(method='POST',path=f'/v1/jobs/{parsed.job_id}/cancel',payload={'reason':parsed.reason})
        print(json.dumps(result))
        return
    if parsed.command == 'legacy-intelligence':
        if parsed.legacy_command == 'submit':
            result = _v4_request(method='POST',path='/v1/intelligence/runs',payload=json.loads(parsed.command_json))
        elif parsed.legacy_command == 'brief':
            payload = json.loads(parsed.command_json)
            result = _v4_request(method='POST',path=f"/v1/intelligence/opportunities/{payload['selected_opportunity_id']}/briefs",payload=payload)
        elif parsed.legacy_command == 'adopt-native-schedule':
            result = _v4_request(method='POST',path=f'/v1/intelligence/schedules/{parsed.goal_id}/adopt-native',payload=json.loads(parsed.command_json))
        elif parsed.legacy_command == 'inspect':
            result = _v4_request(method='GET',path=f'/v1/intelligence/runs/{parsed.job_id}')
        elif parsed.legacy_command == 'cancel':
            result = _v4_request(method='POST',path=f'/v1/intelligence/runs/{parsed.job_id}/cancel',payload={'reason':parsed.reason})
        else:
            result = _v4_request(method='POST',path=f'/v1/intelligence/schedules/{parsed.goal_id}/bind',payload={'expected_revision':parsed.expected_revision,'niche':parsed.niche})
        print(json.dumps(result))
        return
    elif parsed.command == 'agent-teams':
        path = f'/v1/workspaces/{parsed.workspace_id}/agent-teams'
        if parsed.team_command == 'submit':
            result = _v4_request(method='POST', path=path, payload=json.loads(parsed.plan_json),
                                 idempotency_key=parsed.idempotency_key)
        else:
            path += f'/{parsed.run_id}'
            result = _v4_request(method='GET' if parsed.team_command == 'inspect' else 'POST',
                                 path=path if parsed.team_command == 'inspect' else path+'/cancel')
        print(json.dumps(result))
        return
    if parsed.command == "cycles":
        if parsed.cycle_command == "goal-create":
            result = _v4_request(
                method="POST", path=f"/v1/workspaces/{parsed.workspace_id}/v4/goals",
                payload=json.loads(parsed.spec_json), idempotency_key=parsed.idempotency_key,
            )
        elif parsed.cycle_command == "goal-revise":
            result = _v4_request(
                method="POST", path=f"/v1/v4/goals/{parsed.goal_id}/revisions",
                payload={"spec": json.loads(parsed.spec_json),
                         "expected_revision": parsed.expected_revision,
                         "idempotency_key": parsed.idempotency_key,
                         "reason": parsed.reason},
            )
        elif parsed.cycle_command == "goal-state":
            result = _v4_request(
                method="POST", path=f"/v1/v4/goals/{parsed.goal_id}/state",
                payload={"state": parsed.state, "expected_revision": parsed.expected_revision,
                         "expected_state_revision": parsed.expected_state_revision,
                         "idempotency_key": parsed.idempotency_key, "reason": parsed.reason},
            )
        elif parsed.cycle_command == "goal-inspect":
            result = _v4_request(method="GET",path=f"/v1/v4/goals/{parsed.goal_id}")
        elif parsed.cycle_command == "baseline-approve":
            result = _v4_request(
                method="POST", path=f"/v1/v4/goals/{parsed.goal_id}/baseline",
                payload={"expected_revision": parsed.expected_revision,
                         "expires_at": parsed.expires_at, "reason": parsed.reason},
            )
        elif parsed.cycle_command == "baseline-revoke":
            result = _v4_request(
                method="POST", path=f"/v1/v4/goals/{parsed.goal_id}/baseline/{parsed.approval_id}/revoke",
                payload={"reason": parsed.reason},
            )
        elif parsed.cycle_command == "request":
            result = _v4_request(
                method="POST", path=f"/v1/v4/goals/{parsed.goal_id}/requests",
                payload=json.loads(parsed.request_json),
            )
        elif parsed.cycle_command == "cutover-prepare":
            result = _v4_request(
                method="POST", path=f"/v1/v4/goals/{parsed.goal_id}/schedule-cutover",
                payload={"legacy_schedule_id": parsed.legacy_schedule_id,
                         "expected_revision": parsed.expected_revision,
                         "first_v4_slot": parsed.first_v4_slot,
                         "idempotency_key": parsed.idempotency_key},
            )
        elif parsed.cycle_command == "cutover-inspect":
            result = _v4_request(method="GET", path=f"/v1/v4/goals/{parsed.goal_id}/schedule-cutover")
        elif parsed.cycle_command in {"cutover-activate", "cutover-rollback"}:
            action = parsed.cycle_command.split("-", 1)[1]
            result = _v4_request(
                method="POST", path=f"/v1/v4/goals/{parsed.goal_id}/schedule-cutover/{action}",
                payload={"idempotency_key": parsed.idempotency_key},
            )
        elif parsed.cycle_command == "cutover-poll":
            result = _v4_request(
                method="POST", path=f"/v1/v4/goals/{parsed.goal_id}/schedule-cutover/poll",
                payload={"expected_revision": parsed.expected_revision,
                         "idempotency_key": parsed.idempotency_key},
            )
        elif parsed.cycle_command == "intent-inspect":
            result = _v4_request(method="GET", path=f"/v1/v4/intents/{parsed.intent_id}")
        elif parsed.cycle_command == "admit":
            result = _v4_request(
                method="POST", path=f"/v1/v4/intents/{parsed.intent_id}/admit", payload={},
            )
        elif parsed.cycle_command == "inspect":
            result = _v4_request(method="GET", path=f"/v1/v4/cycles/{parsed.cycle_id}")
        elif parsed.cycle_command == "cancel":
            result = _v4_request(
                method="POST", path=f"/v1/v4/cycles/{parsed.cycle_id}/cancel",
                payload={"reason": parsed.reason},
            )
        elif parsed.cycle_command == "events":
            query = f"limit={parsed.limit}" + (f"&after={parsed.after}" if parsed.after else "")
            result = _v4_request(
                method="GET", path=f"/v1/v4/cycles/{parsed.cycle_id}/events?{query}",
            )
        elif parsed.cycle_command in {"stop-workspace", "stop-goal"}:
            path = (f"/v1/workspaces/{parsed.workspace_id}/v4/stop"
                    if parsed.cycle_command == "stop-workspace"
                    else f"/v1/v4/goals/{parsed.goal_id}/stop")
            result = _v4_request(
                method="POST", path=path,
                payload={"stopped": parsed.state == "stopped",
                         "expected_revision": parsed.expected_revision,
                         "idempotency_key": parsed.idempotency_key,
                         "reason": parsed.reason},
            )
        elif parsed.cycle_command == "case-open":
            result = _v4_request(
                method="POST", path=f"/v1/v4/{parsed.target}/{parsed.target_id}/cases",
                payload=json.loads(parsed.case_json),
            )
        elif parsed.cycle_command == "case-inspect":
            result = _v4_request(method="GET", path=f"/v1/v4/cases/{parsed.case_id}")
        elif parsed.cycle_command == "case-review":
            result = _v4_request(
                method="POST", path=f"/v1/v4/cases/{parsed.case_id}/review",
                payload=json.loads(parsed.review_json),
                idempotency_key=parsed.idempotency_key,
            )
        elif parsed.cycle_command in {"case-resume", "case-terminalize"}:
            action = "resume" if parsed.cycle_command == "case-resume" else "terminalize"
            result = _v4_request(
                method="POST", path=f"/v1/v4/cases/{parsed.case_id}/{action}",
                payload={"expected_revision": parsed.expected_revision,
                         "idempotency_key": parsed.idempotency_key},
            )
        elif parsed.cycle_command == "case-archive":
            result = _v4_request(
                method="POST", path=f"/v1/v4/cases/{parsed.case_id}/archive",
                payload=json.loads(parsed.archive_json),
            )
        else:
            result = _v4_request(
                method="POST", path=f"/v1/v4/notifications/{parsed.notification_id}/ack",
                payload={},
            )
    elif parsed.command == "jobs" and parsed.job_command == "start-dummy":
        result = _request(
            method="POST",
            path="/v1/jobs/dummy",
            payload={"dry_run": parsed.dry_run, "idempotency_key": parsed.idempotency_key},
        )
    elif parsed.command == "jobs":
        result = _request(method="GET", path=f"/v1/jobs/{parsed.job_id}/inspection")
    elif parsed.command == "intelligence" and parsed.intelligence_command == "start":
        video_fields = {}
        if parsed.video_intent_json is not None:
            try:
                intent = json.loads(parsed.video_intent_json.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                parser.error(f"cannot read video intent JSON: {error}")
            if not isinstance(intent, dict):
                parser.error("video intent JSON must contain an object")
            video_fields["video_intent"] = intent
        result = _request(
            method="POST",
            path="/v1/intelligence/runs",
            payload={
                "contract_version": "IntelligenceRunRequest@v1",
                "workspace_id": parsed.workspace_id,
                "content_program_id": parsed.program_id,
                "niche": parsed.niche,
                "dry_run": parsed.dry_run,
                "idempotency_key": parsed.idempotency_key,
                **video_fields,
            },
        )
    elif parsed.command == "intelligence" and parsed.intelligence_command == "inspect":
        result = _request(method="GET", path=f"/v1/intelligence/runs/{parsed.job_id}")
    elif parsed.command == "intelligence" and parsed.intelligence_command == "brief":
        result = _request(
            method="POST",
            path=f"/v1/intelligence/opportunities/{parsed.opportunity_id}/briefs",
            payload={
                "contract_version": "ContentBriefRequest@v1",
                "content_program_id": parsed.program_id,
                "idempotency_key": parsed.idempotency_key,
                "dry_run": parsed.dry_run,
            },
        )
    elif parsed.command == "intelligence" and parsed.intelligence_command == "resume-brief":
        run = _request(method="GET", path=f"/v1/intelligence/runs/{parsed.job_id}")
        if run.get("state") != "succeeded":
            parser.error(f"intelligence job must be succeeded (current state: {run.get('state')})")
        output = run.get("output")
        brief_id = output.get("content_brief_id") if isinstance(output, dict) else None
        if not isinstance(brief_id, str) or not brief_id.strip():
            parser.error("succeeded intelligence job has no output.content_brief_id")
        brief_path = f"/v1/intelligence/briefs/{brief_id}"
        result = {
            "content_brief_id": brief_id,
            "brief": _request(method="GET", path=brief_path),
            "lineage": _request(method="GET", path=f"{brief_path}/lineage"),
        }
    elif parsed.command == "intelligence" and parsed.intelligence_command == "inspect-brief":
        result = _request(method="GET", path=f"/v1/intelligence/briefs/{parsed.brief_id}")
    elif parsed.command == "intelligence":
        result = _request(
            method="POST",
            path="/v1/intelligence/schedules",
            payload={
                "workspace_id": parsed.workspace_id,
                "content_program_id": parsed.program_id,
                "name": parsed.name,
                "every_seconds": parsed.every_seconds,
                "niche": parsed.niche,
            },
        )
    elif parsed.command == "base":
        from salience.base_cli import run_base_command

        result = run_base_command(parsed)
        print(json.dumps(result, indent=2))
        return
    elif parsed.command == "creative" and parsed.creative_command == "avatar":
        from salience.creative.avatar_cli import run_avatar_command

        try:
            result = run_avatar_command(parsed)
        except (OSError, ValueError, httpx.HTTPError) as error:
            parser.error(str(error))
    elif parsed.command == "creative" and parsed.creative_command == "project":
        from salience.creative.project_cli import run_project_command

        try:
            result = run_project_command(parsed)
        except (OSError, ValueError) as error:
            parser.error(str(error))
        if result is None:
            return
    elif parsed.command == "creative" and parsed.creative_command == "render-local":
        from salience.creative.local_video import render_local_video

        try:
            result = render_local_video(
                parsed.plan, parsed.renderer, parsed.output, timeout_seconds=parsed.timeout_seconds,
            )
        except (OSError, ValueError) as error:
            parser.error(str(error))
    elif parsed.command == "creative" and parsed.creative_command == "verify-review":
        from salience.creative.production_plan import VideoProductionPlan
        from salience.creative.production_review import verify_video_review

        try:
            plan = VideoProductionPlan.model_validate_json(parsed.plan.read_text())
            result = verify_video_review(plan, parsed.asset, json.loads(parsed.review.read_text()))
        except (OSError, ValueError, TypeError) as error:
            parser.error(str(error))
        print(json.dumps(result, indent=2))
        if result["status"] != "complete":
            raise SystemExit(1)
        return
    elif parsed.command == "creative" and parsed.creative_command == "start":
        result = _request(
            method="POST",
            path="/v1/creative/runs",
            payload={
                "contract_version": "CreativeProductionRequest@v1",
                "workspace_id": parsed.workspace_id,
                "content_program_id": parsed.program_id,
                "brief_id": parsed.brief_id,
                "idempotency_key": parsed.idempotency_key,
                "target_profile_key": parsed.profile_key,
                "target_profile_version": parsed.profile_version,
                "dry_run": parsed.dry_run,
            },
        )
    elif parsed.command == "creative" and parsed.creative_command == "inspect":
        result = _request(method="GET", path=f"/v1/creative/runs/{parsed.job_id}")
    elif parsed.command == "creative":
        result = _request(
            method="GET",
            path=f"/v1/creative/packages/{parsed.ready_package_id}/lineage",
        )
    elif parsed.command == "publication" and parsed.publication_command == "start":
        result = _request(
            method="POST",
            path="/v1/publications/requests",
            payload={
                "contract_version": "PublicationWorkflowRequest@v1",
                "workspace_id": parsed.workspace_id,
                "content_program_id": parsed.program_id,
                "ready_package_id": parsed.ready_package_id,
                "publisher_account_id": parsed.publisher_account_id,
                "publication_approval_request_id": parsed.publication_approval_request_id,
                "budget_id": parsed.budget_id,
                "idempotency_key": parsed.idempotency_key,
            },
        )
    elif parsed.command == "publication" and parsed.publication_command == "schedule":
        result = _request(
            method="POST",
            path="/v1/publications/schedules",
            payload={
                "workspace_id": parsed.workspace_id,
                "content_program_id": parsed.program_id,
                "publication_request_id": parsed.publication_request_id,
                "publication_plan_id": parsed.publication_plan_id,
                "schedule_version": parsed.schedule_version,
                "name": parsed.name,
                "every_seconds": parsed.every_seconds,
                "budget_id": parsed.budget_id,
            },
        )
    elif parsed.command == "publication" and parsed.publication_command == "inspect":
        result = _request(method="GET", path=f"/v1/publications/runs/{parsed.job_id}")
    elif parsed.command == "publication":
        result = _request(method="POST", path=f"/v1/publications/runs/{parsed.job_id}/cancel")
    elif parsed.agent_command == "list":
        result = _request(method="GET", path="/v1/agents")
    elif parsed.agent_command == "describe":
        result = _request(method="GET", path=f"/v1/agents/{parsed.agent_id}")
    else:
        result = _request(
            method="POST",
            path=f"/v1/agents/{parsed.agent_id}/runs",
            payload={"input": {"niche": parsed.niche}, "mode": parsed.mode},
        )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
