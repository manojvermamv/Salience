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
from urllib.parse import urlsplit

LOOPBACK = {"127.0.0.1", "localhost"}


def _host(value: str) -> str:
    # Accept "host:port" targets as well as full URLs.
    parts = urlsplit(value if "://" in value else f"//{value}")
    return (parts.hostname or "").lower()


def check_environment(environ=os.environ) -> list[str]:
    problems = []
    if environ.get("SALIENCE_DEPLOYMENT_MODE") != "fixture":
        problems.append("SALIENCE_DEPLOYMENT_MODE must be 'fixture'")
    for name in ("DATABASE_URL", "TEMPORAL_TARGET", "MOCK_EFFECT_PROVIDER_URL"):
        value = environ.get(name, "")
        if not value:
            problems.append(f"{name} is not set")
        elif _host(value) not in LOOPBACK:
            problems.append(f"{name} must point at 127.0.0.1 or localhost (host is {_host(value) or 'empty'!r})")
    return problems


async def main() -> None:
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
    problems = check_environment()
    if problems:
        print("dev_local_worker refused to start:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        sys.exit(2)
    asyncio.run(main())
