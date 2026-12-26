#!/usr/bin/env python
"""Run the fixture workflow worker on this machine without the container launch lock.

Mirrors salience.workflows.worker.run_worker (same states, same
build_deployable_worker) but skips the publication launch-lock check, and refuses to
start unless everything it would touch is a loopback fixture service. The one
exception is opt-in: with SALIENCE_DEV_LIVE_RESEARCH=1 it also accepts RSS research
feeds whose hosts are listed in RESEARCH_ALLOWED_DOMAINS, given a program in
RELEVANCE_JUDGE_COMMAND that checks sources are about the topic. With
RESEARCH_READ_ARTICLES=1 it also reads the public pages that those sources link to.
It makes videos when STUDIO_TOOLS names programs on this machine, and with
SALIENCE_DEV_LIVE_STUDIO=1 also with built-in tools, which reach the internet.
Exit code 2 means a refused configuration. With --check-studio it only opens the
tools for videos as it would when it starts, and prints why it cannot.
"""
import asyncio
import os
import sys
from collections.abc import Mapping
from urllib.parse import urlsplit

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# libpq reads these to pick a server behind the URL's back.
LIBPQ_OVERRIDES = ("PGHOST", "PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE")


def _host(value: str) -> str:
    # Accept "host:port" targets as well as full URLs.
    parts = urlsplit(value if "://" in value else f"//{value}")
    return (parts.hostname or "").lower()


def _database_problems(url: str) -> list[str]:
    from psycopg.conninfo import conninfo_to_dict

    try:
        params = conninfo_to_dict(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    except Exception as error:  # psycopg raises ProgrammingError for a malformed URL
        return [f"DATABASE_URL could not be parsed ({type(error).__name__})"]
    problems = []
    if "service" in params:
        problems.append("DATABASE_URL must not name a service")
    hosts = [h.strip().lower() for h in str(params.get("host") or "").split(",")]
    if not any(hosts):
        problems.append("DATABASE_URL must name a loopback host")
    elif any(h not in LOOPBACK for h in hosts):
        problems.append(f"DATABASE_URL hosts must all be loopback (got {params.get('host')!r})")
    if params.get("hostaddr") is not None:
        addresses = [a.strip().lower() for a in str(params["hostaddr"]).split(",")]
        if any(a not in LOOPBACK for a in addresses):
            problems.append(f"DATABASE_URL hostaddr must be loopback (got {params['hostaddr']!r})")
    return problems


def _research_problems(environ: Mapping[str, str]) -> list[str]:
    from salience.research.contracts import NetworkScopeDenied
    from salience.research.http import assert_network_scope

    problems = []
    flag = environ.get("SALIENCE_DEV_LIVE_RESEARCH")
    if flag not in (None, "0", "1"):
        problems.append("SALIENCE_DEV_LIVE_RESEARCH must be unset, '0' or '1'")
    feeds = {
        name: [url.strip() for url in environ.get(name, "").split(",") if url.strip()]
        for name in ("RESEARCH_RSS_FEED_URLS", "RESEARCH_RSS_SEARCH_URLS")
    }
    if flag != "1":
        problems.extend(
            f"{name} must be empty unless SALIENCE_DEV_LIVE_RESEARCH=1 "
            "(no live research feeds by default)"
            for name in feeds
            if environ.get(name, "").strip()
        )
        if environ.get("RESEARCH_READ_ARTICLES", "").strip() not in ("", "0"):
            problems.append("RESEARCH_READ_ARTICLES must be empty or 0 unless SALIENCE_DEV_LIVE_RESEARCH=1")
        return problems
    # Matched as written, as the fetcher does; the URL host arrives lowercased.
    allowed = {
        domain.strip()
        for domain in environ.get("RESEARCH_ALLOWED_DOMAINS", "").split(",")
        if domain.strip()
    }
    if any(feeds.values()) and not allowed:
        problems.append(
            "RESEARCH_ALLOWED_DOMAINS must list the feed hosts when SALIENCE_DEV_LIVE_RESEARCH=1"
        )
    elif allowed:
        for name, urls in feeds.items():
            for url in urls:
                host = _host(url)
                if host not in allowed:
                    problems.append(
                        f"{name} host {host or 'empty'} is not in RESEARCH_ALLOWED_DOMAINS"
                    )
                elif url.startswith("https://"):  # Settings refuses any other scheme.
                    try:
                        assert_network_scope(url, frozenset(allowed))
                    except NetworkScopeDenied:
                        problems.append(f"{name} host {host} is a private network address")
    judge = environ.get("RELEVANCE_JUDGE_COMMAND", "")
    if any(feeds.values()) and not judge and not _model_checks(environ):
        problems.append(
            "RELEVANCE_JUDGE_COMMAND must name the program that checks sources are about the topic "
            "when SALIENCE_DEV_LIVE_RESEARCH=1, or a model has to be connected for it"
        )
    for name in ("RELEVANCE_JUDGE_COMMAND", "CLAIM_JUDGE_COMMAND"):
        judge = environ.get(name, "")
        if judge and not (os.path.isabs(judge) and os.path.isfile(judge) and os.access(judge, os.X_OK)):
            problems.append(f"{name} must be an absolute path to an executable file")
    return problems


def _model_checks(environ: Mapping[str, str]) -> bool:
    """Whether the owner chose a model for the checks."""
    from salience.minds.connections import SETTING, Connections, NotConnected

    try:
        return bool(environ.get(SETTING)) and Connections.usual(environ).model_for("checks") is not None
    except NotConnected:
        return False


# Built-in tools that reach nothing outside this computer.
_STAYS_HERE = frozenset({"three-scene", "drawn-graphic", "drawn-titles", "moving-titles"})


def _studio_problems(environ: Mapping[str, str]) -> list[str]:
    problems = []
    flag = environ.get("SALIENCE_DEV_LIVE_STUDIO")
    if flag not in (None, "0", "1"):
        problems.append("SALIENCE_DEV_LIVE_STUDIO must be unset, '0' or '1'")
    tools = [tool.strip() for tool in environ.get("STUDIO_TOOLS", "").split(",") if tool.strip()]
    tools = [] if tools == ["none"] else tools
    built_in = [tool for tool in tools if not os.path.isabs(tool) and tool not in _STAYS_HERE]
    if built_in and flag != "1":
        problems.append(
            "STUDIO_TOOLS may name only programs on this computer unless SALIENCE_DEV_LIVE_STUDIO=1 "
            f"(got {', '.join(built_in)})"
        )
    for tool in tools:
        if os.path.isabs(tool) and not (os.path.isfile(tool) and os.access(tool, os.X_OK)):
            problems.append(f"STUDIO_TOOLS names {tool}, which is no program that can be run")
    if tools and not os.path.isabs(environ.get("STUDIO_FILES_DIR", "").strip()):
        problems.append("STUDIO_FILES_DIR must be an absolute path when STUDIO_TOOLS is set")
    return problems


def check_environment(environ: Mapping[str, str] = os.environ) -> list[str]:
    problems = []
    if environ.get("SALIENCE_DEPLOYMENT_MODE") != "fixture":
        problems.append("SALIENCE_DEPLOYMENT_MODE must be 'fixture'")
    for name in LIBPQ_OVERRIDES:
        if name in environ:
            problems.append(f"{name} must not be set")
    database_url = environ.get("DATABASE_URL", "")
    if not database_url:
        problems.append("DATABASE_URL is not set")
    else:
        problems.extend(_database_problems(database_url))
    for name in ("TEMPORAL_TARGET", "MOCK_EFFECT_PROVIDER_URL", "OBJECT_STORE_ENDPOINT"):
        value = environ.get(name, "")
        if not value:
            if name != "OBJECT_STORE_ENDPOINT":
                problems.append(f"{name} is not set")
        elif _host(value) not in LOOPBACK:
            problems.append(f"{name} must point at a loopback host (host is {_host(value) or 'empty'!r})")
    problems.extend(_research_problems(environ))
    problems.extend(_studio_problems(environ))
    effects = environ.get("SALIENCE_EFFECTS_ENABLED")
    if effects is not None and effects != "false":
        problems.append("SALIENCE_EFFECTS_ENABLED must be unset or 'false'")
    return problems


def guard(environ: Mapping[str, str] = os.environ) -> None:
    """Exit with code 2 and a one-line reason unless every endpoint is a loopback fixture service."""
    problems = check_environment(environ)
    if problems:
        print(f"dev_local_worker refused to start: {'; '.join(problems)}", file=sys.stderr)
        sys.exit(2)


def check_studio(environ: Mapping[str, str] = os.environ) -> str | None:
    """Why no videos can be made with these settings, or None. Starts nothing."""
    from salience.studio.contracts import ToolBroken
    from salience.studio.edit.ffmpeg import MediaMissing, find_media
    from salience.studio.toolbox import load_toolbox

    problems = _studio_problems(environ)
    if problems:
        return "; ".join(problems)

    async def open_and_close() -> None:
        tools = [tool.strip() for tool in environ.get("STUDIO_TOOLS", "").split(",") if tool.strip()]
        await (await load_toolbox(tools, environ)).aclose()

    try:
        find_media(environ)
        asyncio.run(open_and_close())
    except (MediaMissing, ToolBroken, ValueError) as error:
        return str(error)
    return None


def main() -> None:
    if sys.argv[1:] == ["--check-studio"]:
        why_not = check_studio()
        if why_not is not None:
            print(why_not)
            sys.exit(1)
        return
    guard()
    asyncio.run(_run())


async def _run() -> None:
    from temporalio.client import Client

    import salience.workflows.worker as w
    from salience.config import ConfigurationError, Settings

    settings = Settings.for_worker()
    client = await Client.connect(settings.temporal_target)
    url = settings.database_url
    state = w.WorkflowScenarioState(
        provider=w.HttpMockEffectProvider(settings.mock_effect_provider_url),
        store=w.CanonicalJobStore(url),
    )
    intelligence_state = w.IntelligenceWorkflowState(
        store=w.CanonicalJobStore(url),
        repository=w.IntelligenceRepository(url),
        # Private helper, called the same way run_worker calls it.
        agents=w._intelligence_agent_service(settings),
        **w._claim_tools(settings),
    )
    creative_state = w.CreativeWorkflowState(
        store=w.CanonicalJobStore(url),
        intelligence_repository=w.IntelligenceRepository(url),
        creative_repository=w.CreativeRepository(url),
        agents=w.fixture_agent_service(),
        cost_repository=w.CostReservationRepository(url),
        provider_timeout_seconds=settings.creative_provider_timeout_seconds,
    )
    publication_state = w.PublicationWorkflowState(
        store=w.CanonicalJobStore(url),
        repository=w.PublicationRepository(url),
        cost_repository=w.CostReservationRepository(url),
    )
    try:
        video_state = await w.open_studio(settings, os.environ)
    except ConfigurationError as error:
        print(f"dev_local_worker refused to start: {error}", file=sys.stderr)
        sys.exit(2)
    worker = w.build_deployable_worker(
        client,
        task_queue=settings.worker_task_queue,
        dummy_state=state,
        intelligence_state=intelligence_state,
        creative_state=creative_state,
        publication_state=publication_state,
        video_state=video_state,
    )
    print(f"dev worker polling {settings.worker_task_queue}", flush=True)
    try:
        async with w.telling_tools(settings, video_state, os.environ):
            await worker.run()
    finally:
        if video_state is not None:
            await video_state.maker.bench.toolbox.aclose()


if __name__ == "__main__":
    main()
