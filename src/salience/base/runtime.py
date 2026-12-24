"""Wiring for the base contract: build a runtime and run its background loop."""

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from salience.api.dependencies import ControlPlane
from salience.base.approvals import ApprovalService, FixtureAIReviewer
from salience.base.budgets import BudgetPort, InMemoryBudgets
from salience.base.notifications import LogNotifier, Notifier, WebhookNotifier, deliver_pending
from salience.base.orchestrator import Orchestrator
from salience.base.panic import PanicService
from salience.base.postgres import PostgresBaseStore, PostgresEvidence
from salience.base.postgres_budgets import PostgresBudgets
from salience.base.store import BaseStore, EvidencePort, InMemoryBaseStore, InMemoryEvidence, utcnow
from salience.base.studio import Studio

logger = logging.getLogger("salience.base.runtime")


@dataclass
class BaseRuntime:
    store: BaseStore
    orchestrator: Orchestrator
    approvals: ApprovalService
    notifiers: Sequence[Notifier]
    budgets: BudgetPort
    panic: PanicService
    studio: Studio | None = None  # None on a stack without tools that make videos


def in_memory_runtime(
    control: ControlPlane,
    *,
    evidence: EvidencePort | None = None,
    goal_budgets: Mapping[str, int] | None = None,
    studio: Studio | None = None,
    clock: Callable[[], datetime] = utcnow,
) -> BaseRuntime:
    """`goal_budgets` maps a goal budget id to its limit in micros; without it no cycle can spend."""
    store = InMemoryBaseStore(clock=clock)
    evidence = evidence if evidence is not None else InMemoryEvidence()
    approvals = ApprovalService(store, ai=FixtureAIReviewer(), evidence=evidence, clock=clock)
    budgets = InMemoryBudgets(goal_budgets or {}, store=store, clock=clock)
    videos = studio.videos if studio is not None else None
    orchestrator = Orchestrator(
        store=store,
        control=control,
        approvals=approvals,
        evidence=evidence,
        budgets=budgets,
        videos=videos,
        clock=clock,
    )
    return BaseRuntime(
        store=store,
        orchestrator=orchestrator,
        approvals=approvals,
        notifiers=[LogNotifier()],
        budgets=budgets,
        panic=PanicService(
            store=store, orchestrator=orchestrator, control=control, budgets=budgets, videos=videos, clock=clock
        ),
        studio=studio,
    )


def postgres_runtime(
    control: ControlPlane, database_url: str, *, webhook_url: str | None = None, studio: Studio | None = None
) -> BaseRuntime:
    store = PostgresBaseStore(database_url)
    evidence = PostgresEvidence(database_url)
    approvals = ApprovalService(store, ai=FixtureAIReviewer(), evidence=evidence)
    budgets = PostgresBudgets(database_url)
    videos = studio.videos if studio is not None else None
    orchestrator = Orchestrator(
        store=store,
        control=control,
        approvals=approvals,
        evidence=evidence,
        budgets=budgets,
        videos=videos,
    )
    notifiers: list[Notifier] = [LogNotifier()]
    if webhook_url:
        notifiers.append(WebhookNotifier(webhook_url))
    return BaseRuntime(
        store=store,
        orchestrator=orchestrator,
        approvals=approvals,
        notifiers=notifiers,
        budgets=budgets,
        panic=PanicService(
            store=store, orchestrator=orchestrator, control=control, budgets=budgets, videos=videos
        ),
        studio=studio,
    )


async def run_forever(runtime: BaseRuntime, interval_seconds: float = 2.0) -> None:
    while True:
        # Separate guards: a failed tick must not skip delivery, and a failed delivery must not skip the next tick.
        try:
            await runtime.orchestrator.tick()
        except Exception:
            logger.exception("Base runner tick failed; continuing")
        try:
            await deliver_pending(runtime.store, runtime.notifiers)
        except Exception:
            logger.exception("Base notification delivery failed; continuing")
        await asyncio.sleep(interval_seconds)
