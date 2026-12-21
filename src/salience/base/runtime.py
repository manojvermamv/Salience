"""Wiring for the base contract: build a runtime and run its background loop."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from salience.api.dependencies import ControlPlane
from salience.base.approvals import ApprovalService, FixtureAIReviewer
from salience.base.notifications import LogNotifier, Notifier, WebhookNotifier, deliver_pending
from salience.base.orchestrator import Orchestrator
from salience.base.postgres import PostgresBaseStore, PostgresEvidence
from salience.base.store import BaseStore, EvidencePort, InMemoryBaseStore, InMemoryEvidence, utcnow

logger = logging.getLogger("salience.base.runtime")


@dataclass
class BaseRuntime:
    store: BaseStore
    orchestrator: Orchestrator
    approvals: ApprovalService
    notifiers: Sequence[Notifier]


def in_memory_runtime(
    control: ControlPlane,
    *,
    evidence: EvidencePort | None = None,
    clock: Callable[[], datetime] = utcnow,
) -> BaseRuntime:
    store = InMemoryBaseStore(clock=clock)
    evidence = evidence if evidence is not None else InMemoryEvidence()
    approvals = ApprovalService(store, ai=FixtureAIReviewer(), clock=clock)
    orchestrator = Orchestrator(store=store, control=control, approvals=approvals, evidence=evidence)
    return BaseRuntime(store=store, orchestrator=orchestrator, approvals=approvals, notifiers=[LogNotifier()])


def postgres_runtime(
    control: ControlPlane, database_url: str, *, webhook_url: str | None = None
) -> BaseRuntime:
    store = PostgresBaseStore(database_url)
    approvals = ApprovalService(store, ai=FixtureAIReviewer())
    orchestrator = Orchestrator(
        store=store, control=control, approvals=approvals, evidence=PostgresEvidence(database_url)
    )
    notifiers: list[Notifier] = [LogNotifier()]
    if webhook_url:
        notifiers.append(WebhookNotifier(webhook_url))
    return BaseRuntime(store=store, orchestrator=orchestrator, approvals=approvals, notifiers=notifiers)


async def run_forever(runtime: BaseRuntime, interval_seconds: float = 2.0) -> None:
    while True:
        try:
            await runtime.orchestrator.tick()
            await deliver_pending(runtime.store, runtime.notifiers)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Base runner iteration failed; continuing")
        await asyncio.sleep(interval_seconds)
