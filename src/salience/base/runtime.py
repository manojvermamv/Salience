"""Wiring for the base contract: build a runtime and run its background loop."""

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from salience.base import going_out
from salience.base.approvals import ApprovalService, NoChecksReviewer
from salience.base.budgets import BudgetPort, InMemoryBudgets
from salience.base.contracts import Approval, GoalSpec
from salience.base.control import ControlPlane
from salience.base.channel import Channel
from salience.base.ideas import Ideas, InMemoryIdeas, PostgresIdeas
from salience.base.notifications import LogNotifier, Notifier, WebhookNotifier, deliver_pending
from salience.base.open_work import PostgresOpenWork
from salience.base.orchestrator import Orchestrator
from salience.base.panic import PanicService
from salience.base.permissions import Ahead, InMemoryPermissions, PermissionStore, goal_digest
from salience.base.posting import Posting
from salience.base.postgres import PostgresBaseStore
from salience.base.postgres_budgets import PostgresBudgets
from salience.base.postgres_evidence import PostgresEvidence
from salience.base.postgres_permissions import PostgresPermissions
from salience.base.postgres_record import PostgresRecord
from salience.base.postgres_starts import PostgresStarts
from salience.base.said import StillSaid, may_be_said_in
from salience.base.setup import SetupCheck
from salience.base.store import BaseStore, EvidencePort
from salience.base.store_memory import InMemoryBaseStore, InMemoryEvidence
from salience.base.starts import InMemoryStarts, Starts
from salience.posting.contracts import Place
from salience.posting.ledger import InMemoryLedger, Row
from salience.posting.loans import Asking
from salience.posting.postgres import PostgresLedger
from salience.posting.postgres_records import PostgresPostRecords
from salience.posting.records import InMemoryPostRecords
from salience.posting.runtime import _again_and_again, run_posting
from salience.posting.sender import Sender
from salience.posting.talk import Allowed, InMemoryTalk, Talk
from salience.posting.talk_postgres import PostgresTalk
from salience.shared.clock import utcnow
from salience.shared.record import Record
from salience.studio.board import Studio
from salience.studio.services import Artists
from salience.told import kind_and_place

logger = logging.getLogger("salience.base.runtime")
_READ_COMMENTS_EVERY = 10  # rounds: which posts are due is looked at every 20 seconds, and each is read far less often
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
    ideas: Ideas = field(default_factory=InMemoryIdeas)
    artists: Artists = field(default_factory=Artists.usual)  # whom the owner connected and chose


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

    async def workspace_of(goal_id: str) -> str:
        return (await store.get_goal(goal_id)).spec.workspace_id

    ledger = InMemoryLedger(store, clock, allows=allows, stands=stands)
    ideas, records = InMemoryIdeas(clock), InMemoryPostRecords(store, ledger, evidence=evidence, videos=videos)
    talk = InMemoryTalk(ledger, workspace_of)
    asking = Asking(clock)  # one for all, so that a place that asks for a pause has it from everybody
    posting = Posting(
        places=places or {},
        ledger=ledger,
        sender=Sender(places or {}, ledger, clock, asking=asking),
        records=records,
        evidence=evidence,
        studio=studio,
        said=said,
        talk=Talk(
            places or {}, talk, clock,
            allowed=replies_allowed(store, permissions, clock), asking=asking,
        ),
        asking=asking,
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
        channel=Channel(ideas, records, talk, clock),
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
        ideas=ideas,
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
    ideas, records, talk = PostgresIdeas(database_url), PostgresPostRecords(database_url), PostgresTalk(database_url)
    asking = Asking(utcnow)  # one for all, so that a place that asks for a pause has it from everybody
    posting = Posting(
        places=places or {},
        ledger=ledger,
        sender=Sender(places or {}, ledger, asking=asking),
        records=records,
        evidence=evidence,
        studio=studio,
        said=StillSaid(videos, evidence, store) if videos is not None else None,
        talk=Talk(
            places or {}, talk, utcnow,
            allowed=replies_allowed(store, permissions, utcnow), asking=asking,
        ),
        asking=asking,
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
        channel=Channel(ideas, records, talk),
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
        ideas=ideas,
    )


async def posting_loop(posting: Posting, interval_seconds: float = 2.0) -> None:
    """Sends, looks after and reads the posts of this runtime until cancelled. It works beside `run_forever`."""
    try:
        await posting.renew_addresses()
    except Exception as error:
        logger.error("Renewing the addresses of posts failed (%s).", type(error).__name__)
    await asyncio.gather(
        run_posting(posting.sender, posting.readings, interval_seconds),
        _tell_of_claims(posting, interval_seconds),
        _again_and_again("Answering comments", posting.talk.send_due, interval_seconds),
        _again_and_again("Reading comments", posting.talk.read_due, interval_seconds * _READ_COMMENTS_EVERY),
    )


def replies_allowed(store: BaseStore, permissions: PermissionStore, clock: Callable[[], datetime]) -> Allowed:
    """Whether what the owner allowed ahead of time covers a reply. Asked when it is written, which counts it as one use,
    and again right before it is sent."""

    async def allowed(row: Row, reply_id: str, use: bool) -> str | None:
        goal = await store.get_goal(row.goal_id)
        if goal.stopped:
            return "This goal is stopped."
        if use:
            given = await permissions.use_on(goal, "reply", reply_id, price_micros=0, places=[row.place_id])
            if given is None:
                return "Replies were not allowed ahead of time."
            return given if isinstance(given, str) else None
        behind = await permissions.behind(reply_id)
        ahead = Ahead(behind, goal_digest(goal.spec), clock()) if behind is not None else None
        covers = ahead is not None and ahead.covers("reply", 0, [row.place_id])
        return None if covers else "What was allowed ahead of time does not count any more."

    return allowed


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
