"""Wiring for the base contract: build a runtime and run its background loop."""

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from salience.api.dependencies import ControlPlane
from salience.base import going_out
from salience.base.approvals import ApprovalService, NoChecksReviewer
from salience.base.budgets import BudgetPort, InMemoryBudgets
from salience.base.contracts import Approval, GoalSpec
from salience.base.notifications import LogNotifier, Notifier, WebhookNotifier, deliver_pending
from salience.base.open_work import PostgresOpenWork
from salience.base.orchestrator import Orchestrator
from salience.base.panic import PanicService
from salience.base.permissions import Ahead, InMemoryPermissions, PermissionStore, goal_digest
from salience.base.posting import Posting
from salience.base.postgres import PostgresBaseStore, PostgresEvidence
from salience.base.postgres_budgets import PostgresBudgets
from salience.base.postgres_permissions import PostgresPermissions
from salience.base.postgres_record import PostgresRecord
from salience.base.postgres_starts import PostgresStarts
from salience.base.record import Record
from salience.base.said import StillSaid, may_be_said_in
from salience.base.setup import SetupCheck
from salience.base.store import BaseStore, EvidencePort, InMemoryBaseStore, InMemoryEvidence, utcnow
from salience.base.starts import InMemoryStarts, Starts
from salience.base.studio import Studio
from salience.posting.contracts import Place
from salience.posting.ledger import InMemoryLedger, Row
from salience.posting.postgres import PostgresLedger
from salience.posting.postgres_records import PostgresPostRecords
from salience.posting.records import InMemoryPostRecords
from salience.posting.runtime import run_posting
from salience.posting.sender import Sender
from salience.told import kind_and_place

logger = logging.getLogger("salience.base.runtime")
_TELL_EVERY = 150  # rounds: every 5 minutes it is looked at whether posts that are there may still say what they say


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
    permissions: PermissionStore | None = None
    starts: Starts | None = None
    record: Record | None = None
    evidence: EvidencePort | None = None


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
    approvals = ApprovalService(store, ai=NoChecksReviewer(), evidence=evidence, clock=clock)
    budgets = InMemoryBudgets(goal_budgets or {}, store=store, clock=clock)
    videos = studio.videos if studio is not None else None
    permissions = InMemoryPermissions(clock, store)
    store.end_permissions = permissions.end_all

    def allows(spec: GoalSpec, approval: Approval | None, row: Row) -> bool:
        behind = permissions.behind_now(approval.approval_id) if approval is not None else None
        ahead = Ahead(behind, goal_digest(spec), clock()) if behind is not None else None
        return going_out.allows(spec, approval, row, ahead)

    said = StillSaid(videos, evidence, store) if videos is not None else None

    async def stands(spec: GoalSpec, production_id: str) -> bool:
        return said is None or not await said.doubts(spec, production_id)

    ledger = InMemoryLedger(store, clock, allows=allows, stands=stands)
    posting = Posting(
        places=places or {},
        ledger=ledger,
        sender=Sender(places or {}, ledger, clock),
        records=InMemoryPostRecords(store, ledger, evidence=evidence, videos=videos),
        evidence=evidence,
        studio=studio,
        said=said,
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
        permissions=permissions,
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
        permissions=permissions,
        starts=InMemoryStarts(store, budgets),
        record=store.record,
        evidence=evidence,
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
    approvals = ApprovalService(store, ai=NoChecksReviewer(), evidence=evidence)
    budgets = PostgresBudgets(database_url)
    videos = studio.videos if studio is not None else None
    permissions = PostgresPermissions(database_url)
    ledger = PostgresLedger(database_url, allows=permissions.allows, stands=may_be_said_in)
    posting = Posting(
        places=places or {},
        ledger=ledger,
        sender=Sender(places or {}, ledger),
        records=PostgresPostRecords(database_url),
        evidence=evidence,
        studio=studio,
        said=StillSaid(videos, evidence, store) if videos is not None else None,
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
        permissions=permissions,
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
            open_work=PostgresOpenWork(database_url),
        ),
        posting=posting,
        studio=studio,
        permissions=permissions,
        starts=PostgresStarts(database_url),
        record=PostgresRecord(database_url),
        evidence=evidence,
    )


async def posting_loop(posting: Posting, interval_seconds: float = 2.0) -> None:
    """Sends, looks after and reads the posts of this runtime until cancelled. It works beside `run_forever`."""
    try:
        await posting.renew_addresses()
    except Exception as error:
        logger.error("Renewing the addresses of posts failed (%s).", type(error).__name__)
    await asyncio.gather(
        run_posting(posting.sender, posting.readings, interval_seconds), _tell_of_claims(posting, interval_seconds)
    )


async def _tell_of_claims(posting: Posting, interval_seconds: float) -> None:
    while True:
        try:
            await posting.tell_of_claims()
        except Exception as error:
            logger.error("Looking at what the posts say failed (%s).", type(error).__name__)
        await asyncio.sleep(interval_seconds * _TELL_EVERY)


async def run_forever(runtime: BaseRuntime, interval_seconds: float = 2.0) -> None:
    while True:
        # Separate guards: a failed tick must not skip delivery, and a failed delivery must not skip the next tick.
        try:
            if runtime.starts is not None:
                await runtime.starts.start_due(utcnow())
        except Exception as error:
            logger.error("Starting cycles by their timetable failed; continuing: %s", kind_and_place(error))
        try:
            await runtime.orchestrator.tick()
        except Exception as error:
            logger.error("Base runner tick failed; continuing: %s", kind_and_place(error))
        try:
            await deliver_pending(runtime.store, runtime.notifiers, record=runtime.record)
        except Exception as error:
            logger.error("Base notification delivery failed; continuing: %s", kind_and_place(error))
        await asyncio.sleep(interval_seconds)
