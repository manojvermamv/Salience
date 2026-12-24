"""Wiring for the base contract: build a runtime and run its background loop."""

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from salience.api.dependencies import ControlPlane
from salience.base import going_out
from salience.base.approvals import ApprovalService, FixtureAIReviewer
from salience.base.budgets import BudgetPort, InMemoryBudgets
from salience.base.notifications import LogNotifier, Notifier, WebhookNotifier, deliver_pending
from salience.base.orchestrator import Orchestrator
from salience.base.panic import PanicService
from salience.base.posting import Posting
from salience.base.postgres import PostgresBaseStore, PostgresEvidence
from salience.base.postgres_budgets import PostgresBudgets
from salience.base.setup import SetupCheck
from salience.base.store import BaseStore, EvidencePort, InMemoryBaseStore, InMemoryEvidence, utcnow
from salience.base.studio import Studio
from salience.posting.contracts import Place
from salience.posting.ledger import InMemoryLedger
from salience.posting.postgres import PostgresLedger
from salience.posting.postgres_records import PostgresPostRecords
from salience.posting.records import InMemoryPostRecords
from salience.posting.runtime import run_posting
from salience.posting.sender import Sender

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
    posting: Posting | None = None


def in_memory_runtime(
    control: ControlPlane,
    *,
    evidence: EvidencePort | None = None,
    goal_budgets: Mapping[str, int] | None = None,
    studio: Studio | None = None,
    places: Mapping[str, Place] | None = None,
    setup: Mapping[str, SetupCheck] | None = None,
    clock: Callable[[], datetime] = utcnow,
) -> BaseRuntime:
    """`goal_budgets` maps a goal budget id to its limit in micros; without it no cycle can spend. Without `places`
    nothing can be posted."""
    store = InMemoryBaseStore(clock=clock)
    evidence = evidence if evidence is not None else InMemoryEvidence()
    approvals = ApprovalService(store, ai=FixtureAIReviewer(), evidence=evidence, clock=clock)
    budgets = InMemoryBudgets(goal_budgets or {}, store=store, clock=clock)
    videos = studio.videos if studio is not None else None
    ledger = InMemoryLedger(store, clock, allows=going_out.allows)
    posting = Posting(
        places=places or {},
        ledger=ledger,
        sender=Sender(places or {}, ledger, clock),
        records=InMemoryPostRecords(store, ledger),
        evidence=evidence,
        studio=studio,
        clock=clock,
    )
    orchestrator = Orchestrator(
        store=store,
        control=control,
        approvals=approvals,
        evidence=evidence,
        budgets=budgets,
        videos=videos,
        posting=posting,
        setup=setup,
        clock=clock,
    )
    return BaseRuntime(
        store=store,
        orchestrator=orchestrator,
        approvals=approvals,
        notifiers=[LogNotifier()],
        budgets=budgets,
        panic=PanicService(
            store=store,
            orchestrator=orchestrator,
            control=control,
            budgets=budgets,
            videos=videos,
            posting=posting,
            clock=clock,
        ),
        posting=posting,
        studio=studio,
    )


def postgres_runtime(
    control: ControlPlane,
    database_url: str,
    *,
    webhook_url: str | None = None,
    studio: Studio | None = None,
    places: Mapping[str, Place] | None = None,
    setup: Mapping[str, SetupCheck] | None = None,
) -> BaseRuntime:
    store = PostgresBaseStore(database_url)
    evidence = PostgresEvidence(database_url)
    approvals = ApprovalService(store, ai=FixtureAIReviewer(), evidence=evidence)
    budgets = PostgresBudgets(database_url)
    videos = studio.videos if studio is not None else None
    ledger = PostgresLedger(database_url, allows=going_out.allows)
    posting = Posting(
        places=places or {},
        ledger=ledger,
        sender=Sender(places or {}, ledger),
        records=PostgresPostRecords(database_url),
        evidence=evidence,
        studio=studio,
    )
    orchestrator = Orchestrator(
        store=store,
        control=control,
        approvals=approvals,
        evidence=evidence,
        budgets=budgets,
        videos=videos,
        posting=posting,
        setup=setup,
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
            store=store,
            orchestrator=orchestrator,
            control=control,
            budgets=budgets,
            videos=videos,
            posting=posting,
        ),
        posting=posting,
        studio=studio,
    )


async def posting_loop(posting: Posting, interval_seconds: float = 2.0) -> None:
    """Sends, looks after and reads the posts of this runtime until cancelled. It works beside `run_forever`."""
    try:
        await posting.renew_addresses()
    except Exception as error:
        logger.error("Renewing the addresses of posts failed (%s).", type(error).__name__)
    await run_posting(posting.sender, posting.readings, interval_seconds)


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
