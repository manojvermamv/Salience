"""Deployable Temporal worker and a Compose-level crash/recovery verifier."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from hashlib import sha256
import inspect
import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

import httpx
from temporalio.client import Client
from temporalio.exceptions import ApplicationError

from salience.config import ConfigurationError, Settings, resolve_worker_queue
from salience.fixtures.mock_effect_provider import HttpMockEffectProvider
from salience.workflows.jobs import (
    TASK_QUEUE_PREFIX,
    DummyWorkflowRequest,
    DurableDummyWorkflow,
    DummyActivities,
    RestartScenarioResult,
    WorkflowScenarioState,
    build_worker,
)
from salience.workflows.intelligence import (
    HEARTBEAT_THROTTLE,
    IntelligenceActivities,
    IntelligenceLoopWorkflow,
    IntelligenceWorkflowState,
    PlainFailures,
)
from salience.workflows.creative import (
    CreativeActivities,
    CreativeProductionWorkflow,
    CreativeWorkflowState,
)
from salience.workflows.publication import (
    GovernedPublicationWorkflow,
    PublicationActivities,
    PublicationWorkflowState,
)
from salience.publication.repository import PublicationRepository
from salience.agents.fixtures import fixture_agent_service
from salience.creative.repository import CreativeRepository
from salience.governance.cost_repository import CostReservationRepository
from salience.intelligence.repository import IntelligenceRepository
from salience.minds.checks import ChosenClaimJudge, ChosenRelevanceJudge
from salience.minds.connections import Connections
from salience.research.articles import ArticleReader
from salience.research.claim_judge import ClaimJudge, CommandClaimJudge
from salience.research.relevance import CommandRelevanceJudge, RelevanceJudge
from salience.research.rss import ConfiguredRssResearchConnector
from salience.workflows.persistence import CanonicalJobStore
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor, Worker

from salience.cycles.production_dispatch import (
    ProductionEffectDispatch,
    ProductionPermitRequest,
    PublicationEffectBinding,
    RouteBinding,
)
from salience.cycles.production_routing import (
    PRODUCTION_ACTIVITY_ALLOWLIST,
    PRODUCTION_WORKER_KIND,
    PRODUCTION_WORKFLOW_ALLOWLIST,
    ProductionRouteManifestV1,
    RouteLease,
    RouteLeaseAuthority,
    route_manifest_sha256,
)
from salience.governance.production_policy import ProductionApprovalBinding
from salience.workflows.temporal_readback import (
    TemporalWorkerReadback,
    WorkerDrainReceipt,
    WorkerReadback,
)

if TYPE_CHECKING:
    from salience.workflows.video_steps import VideoWorkflowState

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ComposeRestartResult:
    status: str
    provider_effect_calls: int
    reconciled: bool
    canonical_checkpoint_count: int
    canonical_effect_count: int


class _CurrentRouteExecution(Protocol):
    @property
    def route(self) -> ProductionRouteManifestV1: ...
    @property
    def lease(self) -> RouteLease: ...
    @property
    def launch_lock_bytes(self) -> bytes: ...
    @property
    def expected_launch_lock_sha256(self) -> str: ...
    @property
    def database_url(self) -> str: ...
    @property
    def runtime_root(self) -> str: ...
    @property
    def interpreter_path(self) -> str: ...


class _DenyRehearsalActivity(ActivityInboundInterceptor):
    async def execute_activity(self, input: ExecuteActivityInput) -> object:
        raise ApplicationError(
            "routed worker rehearsal cannot execute workflow activities",
            type="RoutedRehearsalActivityDenied",
            non_retryable=True,
        )


class _RehearsalInterceptor(Interceptor):
    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return _DenyRehearsalActivity(next)


async def run_worker() -> None:
    from salience.cycles.publication_recovery_compatibility import (
        PUBLICATION_WORKER_START_MODE_ENV,
        ROLLBACK_MIGRATION_HEAD_V14,
        require_publication_worker_compatibility_from_environment,
    )

    deployment_mode = os.environ.get("SALIENCE_DEPLOYMENT_MODE", "fixture")
    if deployment_mode == "production" and os.environ.get(PUBLICATION_WORKER_START_MODE_ENV) == "rollback-restart-v2":
        database_url = os.environ.get("DATABASE_URL")
        if os.environ.get("SALIENCE_EFFECTS_ENABLED") != "false" or not database_url:
            raise ValueError("production rollback requires a database and explicitly disabled effects")
        require_publication_worker_compatibility_from_environment(
            database_url, required_rollback_head=ROLLBACK_MIGRATION_HEAD_V14,
        )
        return
    if deployment_mode != "fixture":
        raise ValueError("P0 does not authorize effect workers; production workers are not qualified")
    settings = Settings.for_worker()
    require_publication_worker_compatibility_from_environment(settings.database_url)
    client = await Client.connect(settings.temporal_target)
    state = WorkflowScenarioState(
        provider=HttpMockEffectProvider(settings.mock_effect_provider_url),
        store=CanonicalJobStore(settings.database_url),
    )
    intelligence_state = IntelligenceWorkflowState(
        store=CanonicalJobStore(settings.database_url),
        repository=IntelligenceRepository(settings.database_url),
        agents=_intelligence_agent_service(settings),
        **_claim_tools(settings),
    )
    creative_state = CreativeWorkflowState(
        store=CanonicalJobStore(settings.database_url),
        intelligence_repository=IntelligenceRepository(settings.database_url),
        creative_repository=CreativeRepository(settings.database_url),
        agents=fixture_agent_service(),
        cost_repository=CostReservationRepository(settings.database_url),
        provider_timeout_seconds=settings.creative_provider_timeout_seconds,
    )
    publication_state = PublicationWorkflowState(
        store=CanonicalJobStore(settings.database_url),
        repository=PublicationRepository(settings.database_url),
        cost_repository=CostReservationRepository(settings.database_url),
    )
    from salience.creative.project_host import ProjectHost

    video_state = await open_studio(settings, os.environ)
    try:
        worker = build_deployable_worker(
            client,
            project_host=ProjectHost.configured(),
            task_queue=settings.worker_task_queue,
            dummy_state=state,
            intelligence_state=intelligence_state,
            creative_state=creative_state,
            publication_state=publication_state,
            video_state=video_state,
        )
        async with telling_tools(settings, video_state, os.environ):
            await worker.run()
    finally:
        if video_state is not None:
            await video_state.maker.bench.toolbox.aclose()


@asynccontextmanager
async def telling_tools(
    settings: Settings, video_state: "VideoWorkflowState | None", environment: Mapping[str, str]
) -> AsyncIterator[None]:
    """While the worker runs, write down for the API what each of its tools says of itself."""
    if video_state is None or settings.studio_files_dir is None:
        yield
        return
    from salience.studio.board import BOARD, ToolsTold

    bench = video_state.maker.bench
    async with ToolsTold(bench.toolbox, bench.rests, settings.studio_files_dir / BOARD, environment):
        yield


async def open_studio(settings: Settings, environment: Mapping[str, str]) -> "VideoWorkflowState | None":
    """The studio with every tool in STUDIO_TOOLS, or None when there are none.

    A tool that cannot be loaded, or a missing FFmpeg, stops the worker's start with a sentence, so that it is seen at
    once and not when a video needs it. Tools find their keys in the environment, by the names on their cards.
    """
    if not settings.studio_tools or settings.studio_files_dir is None:
        return None
    # Only here, so that a worker without a studio loads nothing of it.
    from salience.shared.clock import utcnow
    from salience.studio.bench import Bench
    from salience.studio.claims import StoredClaims
    from salience.studio.contracts import ToolBroken
    from salience.studio.edit.ffmpeg import MediaMissing, find_media
    from salience.studio.files import StudioFiles
    from salience.studio.maker import Maker
    from salience.studio.postgres import PostgresRests, PostgresStudioStore
    from salience.studio.router import Router
    from salience.studio.slide_pictures import BrowserSlides
    from salience.studio.toolbox import load_toolbox
    from salience.workflows.video_steps import VideoWorkflowState

    try:
        media = find_media(environment)
        toolbox = await load_toolbox(settings.studio_tools, environment)
    except (MediaMissing, ToolBroken, ValueError) as error:
        raise ConfigurationError(f"The studio could not be opened. {error}") from None
    store = PostgresStudioStore(settings.database_url)
    rests = PostgresRests(settings.database_url)
    bench = Bench(
        store=store,
        files=StudioFiles(settings.studio_files_dir / "files"),
        toolbox=toolbox,
        router=Router(toolbox, rests, utcnow),
        rests=rests,
        media=media,
        claims=StoredClaims(IntelligenceRepository(settings.database_url)),
        folder=settings.studio_files_dir / "work",
        slides=BrowserSlides(environment),
    )
    return VideoWorkflowState(store=CanonicalJobStore(settings.database_url), maker=Maker(bench))


def build_deployable_worker(
    client: Client,
    *,
    task_queue: str,
    dummy_state: WorkflowScenarioState,
    intelligence_state: IntelligenceWorkflowState,
    creative_state: CreativeWorkflowState | None = None,
    publication_state: PublicationWorkflowState | None = None,
    project_host=None,
    video_state: "VideoWorkflowState | None" = None,
) -> Worker:
    """Register every owned workflow on one task queue without split ownership."""

    dummy = DummyActivities(dummy_state)
    intelligence = IntelligenceActivities(intelligence_state)
    creative = CreativeActivities(creative_state) if creative_state is not None else None
    publication = PublicationActivities(publication_state) if publication_state is not None else None
    workflows = [DurableDummyWorkflow, IntelligenceLoopWorkflow]
    activities = [
        dummy.checkpoint,
        dummy.external_effect,
        dummy.terminal,
        dummy.dead_letter,
        intelligence.fetch,
        intelligence.normalize,
        intelligence.rank,
        intelligence.strategy,
        intelligence.queue,
        intelligence.complete,
        intelligence.cancel,
        intelligence.fail,
        intelligence.packages,
        intelligence.claims,
        intelligence.prove,
        intelligence.brief,
    ]
    if project_host is not None:
        from salience.workflows.project import ProjectActivities, ProjectJobWorkflow

        workflows.append(ProjectJobWorkflow)
        activities.append(ProjectActivities(project_host).execute)
    if creative is not None:
        workflows.append(CreativeProductionWorkflow)
        activities.extend(
            [
                creative.load_brief,
                creative.script,
                creative.verify_script,
                creative.direction,
                creative.authorize,
                creative.submit_or_reconcile,
                creative.await_provider,
                creative.import_validate,
                creative.distribute,
                creative.final_gate,
                creative.complete,
                creative.denied,
                creative.cancel,
            ]
        )
    if publication is not None:
        workflows.append(GovernedPublicationWorkflow)
        activities.extend(
            [
                publication.request,
                publication.authorize,
                publication.delivery,
                publication.submit_or_reconcile,
                publication.await_publication,
                publication.complete,
                publication.denied,
                publication.cancel,
                publication.dead_letter,
            ]
        )
    if video_state is not None:
        from salience.workflows.video import VideoFollowUpWorkflow, VideoWorkflow
        from salience.workflows.video_steps import VideoActivities

        video = VideoActivities(video_state)
        workflows.extend([VideoWorkflow, VideoFollowUpWorkflow])
        activities.extend(
            [
                video.begin,
                video.ending,
                video.write,
                video.price,
                video.speak,
                video.shots,
                video.shoot,
                video.offer,
                video.music,
                video.edit,
                video.preview,
                video.inspect,
                video.stop,
                video.stop_late,
                video.follow_up,
                video.complete,
            ]
        )
    return Worker(
        client,
        task_queue=task_queue,
        max_heartbeat_throttle_interval=HEARTBEAT_THROTTLE,
        interceptors=[PlainFailures()],
        workflows=workflows,
        activities=activities,
    )


def _validate_routed_lease(
    route: ProductionRouteManifestV1,
    lease: RouteLease,
    route_authority: RouteLeaseAuthority,
    *,
    now: datetime,
) -> None:
    if not isinstance(route, ProductionRouteManifestV1) or not isinstance(lease, RouteLease):
        raise PermissionError("authenticated production route and lease are required")
    if not isinstance(route_authority, RouteLeaseAuthority):
        raise PermissionError("injected route lease authority is required")
    if route_authority.protocol_version != "salience.p1-route-fence.v1":
        raise PermissionError("route lease authority version is unsupported")
    if route.route_tuple.worker_kind != PRODUCTION_WORKER_KIND:
        raise PermissionError("route worker kind is outside the production publication allowlist")
    if set(route.route_tuple.workflow_types) != set(PRODUCTION_WORKFLOW_ALLOWLIST):
        raise PermissionError("route workflow registration is outside the closed allowlist")
    if set(route.route_tuple.activity_types) != set(PRODUCTION_ACTIVITY_ALLOWLIST):
        raise PermissionError("route activity registration is outside the closed allowlist")
    if (
        lease.route_id != route.route_id
        or lease.slot_id not in route.slots
        or lease.route_manifest_sha256 != route_manifest_sha256(route)
        or lease.artifact_lock_sha256 != route.artifact_lock_sha256
        or lease.expires_at <= now
    ):
        raise PermissionError("route lease does not match the authenticated route")
    current = route_authority.read_slot(route.route_id, lease.slot_id)
    if (
        not current.available
        or current.state != "leased"
        or current.lease != lease
        or current.fencing_epoch != lease.fencing_epoch
    ):
        raise PermissionError("route lease is not the current lease")


def _route_binding(route: ProductionRouteManifestV1, lease: RouteLease) -> RouteBinding:
    return RouteBinding(
        deployment_id=route.route_tuple.deployment_id,
        environment_id=route.route_tuple.environment_id,
        route_id=route.route_id,
        slot_id=lease.slot_id,
        owner_id=lease.owner_id,
        fencing_epoch=lease.fencing_epoch,
        route_manifest_sha256=lease.route_manifest_sha256,
        artifact_lock_sha256=lease.artifact_lock_sha256,
        route_tuple_sha256=route.route_tuple_sha256,
    )


def build_routed_worker(
    client: Client,
    *,
    route: ProductionRouteManifestV1,
    lease: RouteLease,
    route_authority: RouteLeaseAuthority,
    database_url: str,
    publication_state: PublicationWorkflowState,
    permit_request_factory: Callable[
        [ProductionApprovalBinding, PublicationEffectBinding], ProductionPermitRequest
    ],
    rehearsal_only: bool = False,
) -> Worker:
    """Assemble one route-bound publication worker after exact lease validation."""
    _validate_routed_lease(
        route,
        lease,
        route_authority,
        now=datetime.now(timezone.utc),
    )
    if getattr(client, "namespace", None) != route.route_tuple.namespace:
        raise PermissionError("Temporal client namespace does not match the authenticated route")
    required_attestations = (
        ("route_endpoint_id", route.route_tuple.temporal_endpoint_id),
        ("route_build_id", route.worker_build_id),
        ("route_artifact_sha256", route.artifact_sha256),
        ("route_image_sha256", route.image_sha256),
    )
    for name, expected in required_attestations:
        if getattr(client, name, None) != expected:
            raise PermissionError(
                f"Temporal client {name} attestation does not match the authenticated route"
            )
    if not isinstance(publication_state, PublicationWorkflowState):
        raise ValueError("routed publication workflow state is required")
    if not callable(permit_request_factory):
        raise ValueError("route-bound production permit request factory is required")

    publication_state.production_dispatch = ProductionEffectDispatch(
        database_url,
        route_authority,
    )
    expected_route_binding = _route_binding(route, lease)

    def route_bound_permit_request(
        approval: ProductionApprovalBinding,
        publication: PublicationEffectBinding,
    ) -> ProductionPermitRequest:
        proposed = permit_request_factory(approval, publication)
        if (
            not isinstance(proposed, ProductionPermitRequest)
            or proposed.route != expected_route_binding
            or proposed.publication_binding != publication
            or proposed.operation_id != approval.operation_id
        ):
            raise ValueError("production permit factory returned a mismatched route binding")
        return proposed

    publication_state.production_permit_request_factory = route_bound_permit_request

    publication = PublicationActivities(publication_state)
    workflow_handlers = {
        "GovernedPublicationWorkflow": GovernedPublicationWorkflow,
    }
    activity_handlers = {
        "salience.publication.request": publication.request,
        "salience.publication.authorize": publication.authorize,
        "salience.publication.delivery": publication.delivery,
        "salience.publication.submit_or_reconcile": publication.submit_or_reconcile,
        "salience.publication.await": publication.await_publication,
        "salience.publication.complete": publication.complete,
        "salience.publication.denied": publication.denied,
        "salience.publication.cancel": publication.cancel,
        "salience.publication.dead_letter": publication.dead_letter,
    }
    rehearsal_options = {}
    if rehearsal_only:
        rehearsal_options = {
            "identity": str(lease.owner_id),
            "build_id": route.worker_build_id,
            "interceptors": [_RehearsalInterceptor()],
        }
    return Worker(
        client,
        task_queue=route.route_tuple.task_queue,
        workflows=[workflow_handlers[name] for name in route.route_tuple.workflow_types],
        activities=[activity_handlers[name] for name in route.route_tuple.activity_types],
        **rehearsal_options,
    )


async def connect_routed_worker(
    *,
    route: ProductionRouteManifestV1,
    lease: RouteLease,
    route_authority: RouteLeaseAuthority,
    database_url: str,
    publication_state: PublicationWorkflowState,
    permit_request_factory: Callable[
        [ProductionApprovalBinding, PublicationEffectBinding], ProductionPermitRequest
    ],
    temporal_connect: Callable[..., object],
    compatibility_preflight: Callable[
        [str, ProductionRouteManifestV1, RouteLease], object
    ],
    rehearsal_only: bool = False,
) -> tuple[Client, Worker]:
    """Revalidate authenticated pins and lease before the injected Temporal connector."""
    preflight_result = compatibility_preflight(database_url, route, lease)
    if inspect.isawaitable(preflight_result):
        await preflight_result
    _validate_routed_lease(
        route,
        lease,
        route_authority,
        now=datetime.now(timezone.utc),
    )
    client_result = temporal_connect(
        route.route_tuple.temporal_endpoint_id,
        namespace=route.route_tuple.namespace,
    )
    client = await client_result if inspect.isawaitable(client_result) else client_result
    worker = build_routed_worker(
        client,
        route=route,
        lease=lease,
        route_authority=route_authority,
        database_url=database_url,
        publication_state=publication_state,
        permit_request_factory=permit_request_factory,
        rehearsal_only=rehearsal_only,
    )
    return client, worker


async def run_authenticated_current_route(
    execution: _CurrentRouteExecution,
    *,
    route_authority: RouteLeaseAuthority,
    temporal_connect: Callable[..., object],
    temporal_readback: TemporalWorkerReadback,
    stop_requested: asyncio.Event | None = None,
) -> WorkerDrainReceipt:
    """Rehearse registration and polling without executing publication activities."""
    from salience.cycles.publication_recovery_compatibility import (
        _launch_lock_from_json,
        require_production_worker_compatibility,
    )

    route, lease = execution.route, execution.lease
    if not isinstance(route, ProductionRouteManifestV1) or route.route_tuple.producer_bindings:
        raise PermissionError("routed worker rehearsal requires an authenticated route without producers")
    if route.route_tuple.compatibility_mode != "exact-head":
        raise PermissionError("routed worker rehearsal requires exact-head compatibility")
    if not callable(getattr(temporal_readback, "read_worker", None)):
        raise PermissionError("routed worker rehearsal requires Temporal readback")
    if not callable(temporal_connect):
        raise PermissionError("routed worker rehearsal requires a Temporal connector")

    raw_lock = execution.launch_lock_bytes
    observed_digest = sha256(raw_lock).hexdigest()
    lock = _launch_lock_from_json(json.loads(raw_lock))
    if lock.runtime_root != execution.runtime_root or lock.interpreter_path != execution.interpreter_path:
        raise PermissionError("routed worker runtime does not match the authenticated lock")

    async def compatibility_preflight(database_url, selected_route, _lease):
        verified = await asyncio.to_thread(
            require_production_worker_compatibility,
            database_url,
            launch_lock=lock,
            observed_launch_lock_sha256=observed_digest,
            expected_launch_lock_sha256=execution.expected_launch_lock_sha256,
            route_id=selected_route.route_id,
        )
        if verified != selected_route:
            raise PermissionError("routed worker handoff does not match the authenticated route")

    def deny_permit(_approval, _publication):
        raise PermissionError("routed worker rehearsal cannot authorize publication")

    database_url = execution.database_url
    _client, worker = await connect_routed_worker(
        route=route,
        lease=lease,
        route_authority=route_authority,
        database_url=database_url,
        publication_state=PublicationWorkflowState(
            store=CanonicalJobStore(database_url),
            repository=PublicationRepository(database_url),
        ),
        permit_request_factory=deny_permit,
        temporal_connect=temporal_connect,
        compatibility_preflight=compatibility_preflight,
        rehearsal_only=True,
    )
    return await run_routed_worker(
        worker,
        route=route,
        lease=lease,
        route_authority=route_authority,
        temporal_readback=temporal_readback,
        stop_requested=stop_requested,
    )


def _require_exact_drained_readback(
    readback: WorkerReadback,
    route: ProductionRouteManifestV1,
    lease: RouteLease,
    *,
    boundary_at: datetime,
    observed_no_later_than: datetime,
) -> None:
    expected_workflows = frozenset(route.route_tuple.workflow_types)
    expected_activities = frozenset(route.route_tuple.activity_types)
    if (
        not isinstance(readback, WorkerReadback)
        or not readback.complete
        or readback.route_id != route.route_id
        or readback.slot_id != lease.slot_id
        or readback.owner_id != lease.owner_id
        or readback.fencing_epoch != lease.fencing_epoch
        or readback.route_manifest_sha256 != lease.route_manifest_sha256
        or readback.artifact_lock_sha256 != lease.artifact_lock_sha256
        or readback.temporal_endpoint_id != route.route_tuple.temporal_endpoint_id
        or readback.namespace != route.route_tuple.namespace
        or readback.task_queue != route.route_tuple.task_queue
        or readback.registered_workflow_types != expected_workflows
        or readback.registered_activity_types != expected_activities
        or readback.poller_count != 0
        or readback.active_task_count != 0
        or readback.observed_at < boundary_at
        or readback.observed_at > observed_no_later_than
    ):
        raise PermissionError(
            "Temporal worker readback is incomplete, stale, future-dated, "
            "or does not match the drained route"
        )


async def _read_and_require_drained(
    temporal_readback: TemporalWorkerReadback,
    route: ProductionRouteManifestV1,
    lease: RouteLease,
    *,
    boundary_at: datetime,
    now: Callable[[], datetime],
) -> WorkerReadback:
    result = temporal_readback.read_worker(route.route_id, lease.slot_id)
    readback = await result if inspect.isawaitable(result) else result
    _require_exact_drained_readback(
        readback,
        route,
        lease,
        boundary_at=boundary_at,
        observed_no_later_than=now(),
    )
    return readback


async def _await_worker_shutdown(worker: Worker) -> None:
    """Honor async Temporal SDK shutdown while accepting synchronous test fakes."""
    result = worker.shutdown()
    if inspect.isawaitable(result):
        await result


def _consume_task_exception(task: asyncio.Task[None]) -> None:
    try:
        task.exception()
    except BaseException:
        pass


def _cancel_and_consume_task(task: asyncio.Task[None]) -> None:
    if not task.done():
        task.cancel()
    task.add_done_callback(_consume_task_exception)


async def _shutdown_drain_and_readback(
    worker: Worker,
    run_task: asyncio.Task[None],
    *,
    shutdown_requested: bool,
    temporal_readback: TemporalWorkerReadback,
    route: ProductionRouteManifestV1,
    lease: RouteLease,
    now: Callable[[], datetime],
) -> tuple[BaseException | None, datetime, datetime]:
    did_shutdown = shutdown_requested
    boundary_at: datetime | None = None
    if did_shutdown:
        boundary_at = now()
        await _await_worker_shutdown(worker)

    run_error: BaseException | None = None
    try:
        await asyncio.shield(run_task)
    except asyncio.CancelledError:
        raise
    except BaseException as error:
        run_error = error
        if not did_shutdown:
            boundary_at = now()
            await _await_worker_shutdown(worker)
    if boundary_at is None:
        # Natural completion is the drain boundary when no explicit shutdown
        # request was needed.
        boundary_at = now()

    readback = await _read_and_require_drained(
        temporal_readback,
        route,
        lease,
        boundary_at=boundary_at,
        now=now,
    )
    return run_error, boundary_at, readback.observed_at


async def run_routed_worker(
    worker: Worker,
    *,
    route: ProductionRouteManifestV1,
    lease: RouteLease,
    route_authority: RouteLeaseAuthority,
    temporal_readback: TemporalWorkerReadback,
    sleep: Callable[[float], object] = asyncio.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    stop_requested: asyncio.Event | None = None,
) -> WorkerDrainReceipt:
    """Renew a slot at one third of its remaining TTL and drain on lease loss."""
    current = lease
    _validate_routed_lease(route, current, route_authority, now=now())
    run_task = asyncio.create_task(worker.run())
    lease_lost = False
    stopping = False
    cancellation: asyncio.CancelledError | None = None
    try:
        while not run_task.done():
            remaining = (current.expires_at - now()).total_seconds()
            if remaining <= 0:
                lease_lost = True
                break
            interval = remaining / 3
            if stop_requested is None:
                pause = sleep(interval)
                if inspect.isawaitable(pause):
                    await pause
            else:
                try:
                    await asyncio.wait_for(stop_requested.wait(), timeout=interval)
                except TimeoutError:
                    pass
                else:
                    stopping = True
                    break
            if run_task.done():
                break
            remaining = (current.expires_at - now()).total_seconds()
            if remaining <= 0:
                raise PermissionError("route lease expired before renewal")
            # Reserve half of the trusted lease window for shutdown and readback.
            # A timed-out authority call may finish later. The worker still drains
            # under its last confirmed lease and cannot use the late response.
            async with asyncio.timeout(remaining / 2):
                renewed = await asyncio.to_thread(route_authority.renew_slot, current)
                if not isinstance(renewed, RouteLease):
                    raise PermissionError("route authority returned an invalid renewal")
                await asyncio.to_thread(
                    _validate_routed_lease, route, renewed, route_authority, now=now(),
                )
            if (
                renewed.route_id != current.route_id
                or renewed.slot_id != current.slot_id
                or renewed.owner_id != current.owner_id
                or renewed.fencing_epoch != current.fencing_epoch
                or renewed.route_manifest_sha256 != current.route_manifest_sha256
                or renewed.artifact_lock_sha256 != current.artifact_lock_sha256
            ):
                raise PermissionError("route lease renewal changed immutable lease identity")
            current = renewed
    except asyncio.CancelledError as error:
        cancellation = error
    except Exception:
        lease_lost = True
    remaining = (current.expires_at - now()).total_seconds()
    if remaining <= 0:
        _cancel_and_consume_task(run_task)
        raise TimeoutError(
            "routed worker shutdown, drain, and readback exceeded lease expiry"
        )

    drain_task = asyncio.create_task(
        _shutdown_drain_and_readback(
            worker,
            run_task,
            shutdown_requested=stopping or lease_lost or cancellation is not None,
            temporal_readback=temporal_readback,
            route=route,
            lease=current,
            now=now,
        )
    )
    try:
        done, _pending = await asyncio.wait((drain_task,), timeout=remaining)
    except asyncio.CancelledError:
        _cancel_and_consume_task(drain_task)
        _cancel_and_consume_task(run_task)
        raise
    if not done:
        _cancel_and_consume_task(drain_task)
        _cancel_and_consume_task(run_task)
        raise TimeoutError(
            "routed worker shutdown, drain, and readback exceeded lease expiry"
        )
    try:
        run_error, boundary_at, readback_observed_at = drain_task.result()
    except BaseException:
        _cancel_and_consume_task(run_task)
        raise
    if run_error is not None:
        raise run_error
    if cancellation is not None:
        raise cancellation
    return WorkerDrainReceipt(
        status="lease_lost" if lease_lost else "stopped",
        route_id=route.route_id,
        slot_id=current.slot_id,
        owner_id=current.owner_id,
        fencing_epoch=current.fencing_epoch,
        route_manifest_sha256=current.route_manifest_sha256,
        artifact_lock_sha256=current.artifact_lock_sha256,
        route_tuple_sha256=route.route_tuple_sha256,
        boundary_at=boundary_at,
        readback_observed_at=readback_observed_at,
    )


def transfer_routed_worker(
    *,
    route: ProductionRouteManifestV1,
    lease: RouteLease,
    drain_receipt: WorkerDrainReceipt,
    route_authority: RouteLeaseAuthority,
    temporal_readback: TemporalWorkerReadback,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
):
    """Release a routed slot only after a fresh readback follows its drain receipt."""
    _validate_routed_lease(route, lease, route_authority, now=now())
    if (
        not isinstance(drain_receipt, WorkerDrainReceipt)
        or drain_receipt.route_id != route.route_id
        or drain_receipt.slot_id != lease.slot_id
        or drain_receipt.owner_id != lease.owner_id
        or drain_receipt.fencing_epoch != lease.fencing_epoch
        or drain_receipt.route_manifest_sha256 != lease.route_manifest_sha256
        or drain_receipt.artifact_lock_sha256 != lease.artifact_lock_sha256
        or drain_receipt.route_tuple_sha256 != route.route_tuple_sha256
    ):
        raise PermissionError("worker drain receipt does not match the exact routed lease")
    readback = temporal_readback.read_worker(route.route_id, lease.slot_id)
    if inspect.isawaitable(readback):
        raise TypeError("synchronous route transfer requires synchronous Temporal readback")
    release_boundary_at = now()
    if (
        drain_receipt.boundary_at > release_boundary_at
        or drain_receipt.readback_observed_at > release_boundary_at
    ):
        raise PermissionError("worker drain receipt is future-dated at route release")
    _require_exact_drained_readback(
        readback,
        route,
        lease,
        boundary_at=drain_receipt.boundary_at,
        observed_no_later_than=release_boundary_at,
    )
    released = route_authority.release_slot(lease)
    if (
        not released.available
        or released.state != "released"
        or released.route_id != lease.route_id
        or released.slot_id != lease.slot_id
        or released.fencing_epoch != lease.fencing_epoch
    ):
        raise PermissionError("route authority release readback is incomplete")
    return released


def _intelligence_agent_service(settings: Settings):
    if not (settings.research_rss_feed_urls or settings.research_rss_search_urls):
        return fixture_agent_service()
    relevance_judge: RelevanceJudge | None = (
        CommandRelevanceJudge(settings.relevance_judge_command) if settings.relevance_judge_command is not None else None
    )
    if settings.model_connections_dir is not None:
        relevance_judge = ChosenRelevanceJudge(Connections(settings.model_connections_dir), relevance_judge)
    if relevance_judge is None:
        logger.warning(
            "RELEVANCE_JUDGE_COMMAND is not set, so research will use nothing from the RSS feeds: no program checks "
            "that their sources are about the topic"
        )
    return fixture_agent_service(
        relevance_judge=relevance_judge,
        research_connector=ConfiguredRssResearchConnector(
            feed_urls=settings.research_rss_feed_urls,
            search_urls=settings.research_rss_search_urls,
            allowed_domains=frozenset(settings.research_allowed_domains),
            timeout_seconds=settings.research_request_timeout_seconds,
            max_response_bytes=settings.research_max_response_bytes,
        ),
        research_source_label="configured-rss",
    )


def _claim_tools(settings: Settings) -> dict[str, Any]:
    """What takes claims out of articles and compares them; nothing when research is offline or no judge is set."""
    if not (settings.research_rss_feed_urls or settings.research_rss_search_urls):
        return {}
    claim_judge: ClaimJudge | None = (
        CommandClaimJudge(settings.claim_judge_command) if settings.claim_judge_command is not None else None
    )
    if settings.model_connections_dir is not None:
        claim_judge = ChosenClaimJudge(Connections(settings.model_connections_dir), claim_judge)
    if claim_judge is None:
        logger.warning(
            "CLAIM_JUDGE_COMMAND is not set, so no article is read and no claim is compared with other sources: a "
            "person has to check every claim"
        )
        return {}
    return {
        "claim_judge": claim_judge,
        "article_reader": ArticleReader() if settings.research_read_articles else None,
    }


def main() -> None:
    asyncio.run(run_worker())


def _compose(
    *, project_directory: Path, project_name: str, arguments: list[str]
) -> subprocess.CompletedProcess[str]:
    environment = os.environ | {"CONTROL_PLANE_TOKEN": "compose-verifier-token"}
    return subprocess.run(
        ["docker", "compose", "--project-name", project_name, *arguments],
        cwd=project_directory,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )


def _compose_worker_queue(*, project_directory: Path, project_name: str) -> str:
    rendered = _compose(
        project_directory=project_directory,
        project_name=project_name,
        arguments=["config", "--format", "json", "worker"],
    )
    return resolve_worker_queue(json.loads(rendered.stdout)["services"]["worker"]["environment"])


def _service_ip(*, project_directory: Path, project_name: str, service: str) -> str:
    container_id = _compose(
        project_directory=project_directory,
        project_name=project_name,
        arguments=["ps", "-q", service],
    ).stdout.strip()
    if not container_id:
        raise RuntimeError(f"Compose service {service} has no container")
    inspection = subprocess.run(
        [
            "docker",
            "inspect",
            "-f",
            "{{range.NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
            container_id,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return inspection.stdout.strip()


async def _wait_for_worker_exit(
    *, project_directory: Path, project_name: str, timeout_seconds: float = 20
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        state = _compose(
            project_directory=project_directory,
            project_name=project_name,
            arguments=["ps", "--all", "--format", "{{.State}}", "worker"],
        ).stdout.strip()
        if state == "exited":
            return
        await asyncio.sleep(0.25)
    raise TimeoutError("worker did not exit after the mock provider accepted the effect")


async def run_compose_restart_scenario(
    *, project_directory: Path
) -> ComposeRestartResult:
    """Hard-kill a real worker after remote acceptance and verify reconciliation."""

    project_name = f"salience-recovery-{uuid4().hex[:12]}"
    try:
        await asyncio.to_thread(
            _compose,
            project_directory=project_directory,
            project_name=project_name,
            arguments=["up", "-d", "--build", "postgres", "temporal", "mock-effect-provider"],
        )
        await asyncio.to_thread(
            _compose,
            project_directory=project_directory,
            project_name=project_name,
            arguments=["run", "--rm", "migrate"],
        )
        await asyncio.to_thread(
            _compose,
            project_directory=project_directory,
            project_name=project_name,
            arguments=["up", "-d", "worker"],
        )

        task_queue = await asyncio.to_thread(
            _compose_worker_queue,
            project_directory=project_directory,
            project_name=project_name,
        )
        temporal_ip = await asyncio.to_thread(
            _service_ip,
            project_directory=project_directory,
            project_name=project_name,
            service="temporal",
        )
        postgres_ip = await asyncio.to_thread(
            _service_ip,
            project_directory=project_directory,
            project_name=project_name,
            service="postgres",
        )
        provider_ip = await asyncio.to_thread(
            _service_ip,
            project_directory=project_directory,
            project_name=project_name,
            service="mock-effect-provider",
        )
        client = await Client.connect(f"{temporal_ip}:7233")
        store = CanonicalJobStore(
            f"postgresql://salience:salience@{postgres_ip}:5432/salience"
        )
        workflow_id = f"compose-restart-{uuid4()}"
        idempotency_key = f"compose-effect-{uuid4()}"
        run = await store.create_run(
            workflow_run_id=workflow_id,
            task_queue=task_queue,
            idempotency_key=idempotency_key,
        )
        handle = await client.start_workflow(
            DurableDummyWorkflow.run,
            DummyWorkflowRequest(
                idempotency_key=idempotency_key,
                crash_after_remote_acceptance=True,
            ),
            id=workflow_id,
            task_queue=task_queue,
        )
        await _wait_for_worker_exit(
            project_directory=project_directory, project_name=project_name
        )
        await asyncio.to_thread(
            _compose,
            project_directory=project_directory,
            project_name=project_name,
            arguments=["start", "worker"],
        )
        status = await asyncio.wait_for(handle.result(), timeout=30)
        counts = await store.counts(run)
        async with httpx.AsyncClient(timeout=5) as provider_client:
            provider_response = await provider_client.get(
                f"http://{provider_ip}:8081/health/live"
            )
        provider_response.raise_for_status()
        provider_effect_calls = provider_response.json()["accepted_effect_count"]
        return ComposeRestartResult(
            status=status,
            provider_effect_calls=provider_effect_calls,
            reconciled=await store.effect_was_reconciled(run, idempotency_key),
            canonical_checkpoint_count=counts.checkpoint_count,
            canonical_effect_count=counts.effect_count,
        )
    except Exception as error:
        logs = await asyncio.to_thread(
            _compose,
            project_directory=project_directory,
            project_name=project_name,
            arguments=["logs", "--no-color", "worker"],
        )
        raise RuntimeError(f"Compose worker recovery failed:\n{logs.stdout}") from error
    finally:
        await asyncio.to_thread(
            _compose,
            project_directory=project_directory,
            project_name=project_name,
            arguments=["down", "--volumes", "--remove-orphans"],
        )


if __name__ == "__main__":
    main()
