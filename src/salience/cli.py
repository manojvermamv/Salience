"""The `content` command: the base, the connected model, the artists and the research tools, and a look at what research found."""

import argparse
import json
import os
from typing import Sequence

import httpx

from salience.config import API_ADDRESS


CONTROL_TIMEOUT_SECONDS = 10


def _control_url(path: str) -> str:
    base_url = os.environ.get("SALIENCE_CONTROL_URL", API_ADDRESS)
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
    answer: dict[str, object] = response.json()
    return answer


def main(arguments: Sequence[str] | None = None) -> None:
    from salience.base_cli import add_base_parser
    from salience.minds.cli import add_model_parser
    from salience.minds.research_tools_cli import add_research_parser
    from salience.studio.services_words import add_artist_parser

    parser = argparse.ArgumentParser(prog="content")
    subcommands = parser.add_subparsers(dest="command", required=True)
    add_base_parser(subcommands.add_parser("base", help="videos: open the page, make, see, change and stop them"))
    add_model_parser(subcommands.add_parser("model", help="connect a provider and choose the model that thinks"))
    add_artist_parser(subcommands.add_parser("artist", help="connect who makes the video and the audio, and choose the model"))
    add_research_parser(subcommands.add_parser("research", help="connect outside tools that search the internet and read pages"))
    intelligence = subcommands.add_parser("intelligence", help="for developers: what a research run found, and its brief")
    intelligence_commands = intelligence.add_subparsers(dest="intelligence_command", required=True)
    intelligence_inspect = intelligence_commands.add_parser("inspect")
    intelligence_inspect.add_argument("job_id")
    intelligence_inspect_brief = intelligence_commands.add_parser("inspect-brief")
    intelligence_inspect_brief.add_argument("brief_id")
    intelligence_resume_brief = intelligence_commands.add_parser("resume-brief")
    intelligence_resume_brief.add_argument("job_id")
    parsed = parser.parse_args(arguments)
    if parsed.command == "model":
        from salience.minds.cli import printed, run_model_command

        printed(run_model_command(parsed))
        return
    if parsed.command == "artist":
        from salience.minds.cli import printed
        from salience.studio.services_cli import run_artist_command

        printed(run_artist_command(parsed))
        return
    if parsed.command == "research":
        from salience.minds.cli import printed
        from salience.minds.research_tools_cli import run_research_command

        printed(run_research_command(parsed))
        return
    if parsed.command == "base":
        from salience.base_cli import run_base_command

        result = run_base_command(parsed)
        if result is not None:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    if parsed.intelligence_command == "inspect":
        result = _request(method="GET", path=f"/v1/intelligence/runs/{parsed.job_id}")
    elif parsed.intelligence_command == "resume-brief":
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
    else:
        result = _request(method="GET", path=f"/v1/intelligence/briefs/{parsed.brief_id}")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
