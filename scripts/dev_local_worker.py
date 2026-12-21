#!/usr/bin/env python
"""Run the fixture workflow worker on this machine without the container launch lock.

Mirrors salience.workflows.worker.run_worker (same states, same
build_deployable_worker) but skips the publication launch-lock check, and refuses to
start unless everything it would touch is a loopback fixture service.
Exit code 2 means a refused configuration.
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
    for name in ("RESEARCH_RSS_FEED_URLS", "RESEARCH_RSS_SEARCH_URLS"):
        if environ.get(name, "").strip():
            problems.append(f"{name} must be empty (no live research feeds)")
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


def main() -> None:
    guard()
    asyncio.run(_run())


async def _run() -> None:
    from temporalio.client import Client

    import salience.workflows.worker as w
    from salience.config import Settings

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
    worker = w.build_deployable_worker(
        client,
        task_queue=settings.worker_task_queue,
        dummy_state=state,
        intelligence_state=intelligence_state,
        creative_state=creative_state,
        publication_state=publication_state,
    )
    print(f"dev worker polling {settings.worker_task_queue}", flush=True)
    await worker.run()


if __name__ == "__main__":
    main()
