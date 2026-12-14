"""Temporal Cloud connector and conservative drain corroboration for qualification."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import UUID

from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest, DescribeTaskQueueRequest
from temporalio.client import Client
from temporalio.service import TLSConfig

from salience.cycles.production_routing import ProductionRouteManifestV1, RouteLease, route_manifest_sha256
from salience.cycles.production_schedule_control import TemporalScheduleDescriptor
from salience.workflows.qualification_route_authority import QualificationRouteAuthority
from salience.workflows.qualification_temporal_schedule import QualificationTemporalScheduleTarget
from salience.workflows.temporal_readback import WorkerReadback


_RPC_TIMEOUT = timedelta(seconds=4)
_READBACK_TIMEOUT_SECONDS = 8
_OBSERVATION_MAX_AGE = timedelta(seconds=20)
_TASK_QUEUE_TYPES = (TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW, TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY)


@dataclass(frozen=True, slots=True)
class QualificationWorkerIdentity:
    """Runtime identity independently observed for the candidate task."""

    build_id: str
    artifact_sha256: str
    image_sha256: str


@dataclass(frozen=True, slots=True)
class QualificationDrainObservation:
    """Independent active-work evidence and the verified polling stop time."""

    readback: WorkerReadback
    polling_stopped_at: datetime


class QualificationTemporalAdapter:
    """Bind the SDK to one exact mTLS namespace and corroborate independent readback."""

    def __init__(
        self,
        route: ProductionRouteManifestV1,
        namespace_id: UUID,
        tls: TLSConfig,
        runtime_identity: QualificationWorkerIdentity,
        observe_worker: Callable[[UUID, UUID], Awaitable[QualificationDrainObservation | None]],
    ) -> None:
        if not isinstance(route, ProductionRouteManifestV1) or not isinstance(namespace_id, UUID):
            raise ValueError("an authenticated qualification route and namespace UUID are required")
        binding = route.route_tuple
        endpoint = urlsplit("//" + binding.temporal_endpoint_id)
        if (
            binding.compatibility_mode != "exact-head" or binding.producer_bindings
            or endpoint.hostname is None or endpoint.port is None
            or endpoint.username is not None or endpoint.path or endpoint.query or endpoint.fragment
            or not isinstance(tls, TLSConfig) or not tls.client_cert or not tls.client_private_key
            or any(name not in (None, endpoint.hostname) for name in (tls.domain, tls.verification_server_name))
        ):
            raise ValueError("an exact effects-disabled route with pinned mTLS endpoint is required")
        if not isinstance(runtime_identity, QualificationWorkerIdentity) or (
            runtime_identity.build_id, runtime_identity.artifact_sha256, runtime_identity.image_sha256,
        ) != (route.worker_build_id, route.artifact_sha256, route.image_sha256):
            raise PermissionError("observed qualification task identity differs from the route")
        if not callable(observe_worker):
            raise ValueError("an independent worker readback is required")

        self._route = route
        self._namespace_id = namespace_id
        self._tls = replace(tls)
        self._runtime_identity = runtime_identity
        self._observe_worker = observe_worker

    @property
    def route(self) -> ProductionRouteManifestV1:
        return self._route

    def build_schedule_target(
        self,
        enrollment: tuple[TemporalScheduleDescriptor, ...],
        *,
        route_lease: RouteLease,
        action_sha256: Mapping[str, str],
        create_time_ns: Mapping[str, int],
        route_authority: QualificationRouteAuthority,
        source_approval_ids: Mapping[str, UUID],
    ) -> QualificationTemporalScheduleTarget:
        """Bind approved action digests and create-time nanoseconds to this lease.

        The target reserves each dispatch in the supplied PostgreSQL authority.
        Rebuild it from a freshly verified lease after renewal.
        """
        if not isinstance(route_authority, QualificationRouteAuthority):
            raise TypeError("qualification PostgreSQL route authority required for schedule dispatch")
        return QualificationTemporalScheduleTarget(
            self._route, route_lease, enrollment, action_sha256, create_time_ns, self.temporal_connect,
            source_approval_ids=source_approval_ids, reserve_dispatch=route_authority.reserve_schedule_dispatch,
        )

    async def temporal_connect(self, temporal_endpoint_id: str, *, namespace: str) -> Client:
        binding = self._route.route_tuple
        if (temporal_endpoint_id, namespace) != (binding.temporal_endpoint_id, binding.namespace):
            raise PermissionError("Temporal connector requires the exact qualification endpoint and namespace")
        async with asyncio.timeout(_RPC_TIMEOUT.total_seconds()):
            client = await Client.connect(temporal_endpoint_id, namespace=namespace, tls=self._tls)
            response = await client.workflow_service.describe_namespace(
                DescribeNamespaceRequest(namespace=namespace), timeout=_RPC_TIMEOUT,
            )
        if (
            client.namespace != namespace or response.namespace_info.name != namespace
            or response.namespace_info.id != str(self._namespace_id)
        ):
            raise PermissionError("Temporal server returned an unexpected namespace identity")
        client.route_endpoint_id = temporal_endpoint_id
        client.route_build_id = self._runtime_identity.build_id
        client.route_artifact_sha256 = self._runtime_identity.artifact_sha256
        client.route_image_sha256 = self._runtime_identity.image_sha256
        return client

    async def read_worker(self, route_id: UUID, slot_id: UUID) -> WorkerReadback:
        route = self._route
        binding = route.route_tuple
        if route_id != route.route_id or slot_id not in route.slots:
            raise PermissionError("worker readback is outside the qualification route")
        async with asyncio.timeout(_READBACK_TIMEOUT_SECONDS):
            async with asyncio.timeout(_RPC_TIMEOUT.total_seconds()):
                observation = await self._observe_worker(route_id, slot_id)
            observed = self._require_independent_readback(observation, route_id, slot_id)
            client = await self.temporal_connect(binding.temporal_endpoint_id, namespace=binding.namespace)
            results = await asyncio.gather(*(
                client.workflow_service.describe_task_queue(
                    DescribeTaskQueueRequest(
                        namespace=binding.namespace, task_queue=TaskQueue(name=binding.task_queue),
                        task_queue_type=task_type,
                    ), timeout=_RPC_TIMEOUT,
                )
                for task_type in _TASK_QUEUE_TYPES
            ))
        # DescribeTaskQueue can retain older poll events. Require independent stop
        # and active-work evidence before treating exact pre-stop entries as history.
        for result in results:
            for poller in result.pollers:
                if poller.identity != str(observed.readback.owner_id):
                    raise PermissionError("Temporal queue reports unexpected pollers during qualification drain")
                accessed = poller.last_access_time
                if (
                    not accessed.seconds
                    or poller.worker_version_capabilities.build_id != route.worker_build_id
                    or accessed.ToDatetime(tzinfo=timezone.utc) >= observed.polling_stopped_at
                ):
                    raise PermissionError("Temporal queue reports current or unverified pollers during qualification drain")
        self._require_independent_readback(observed, route_id, slot_id)
        return observed.readback

    def _require_independent_readback(
        self, observation: QualificationDrainObservation | None, route_id: UUID, slot_id: UUID,
    ) -> QualificationDrainObservation:
        route = self._route
        binding = route.route_tuple
        now = datetime.now(timezone.utc)
        if not isinstance(observation, QualificationDrainObservation):
            raise PermissionError("independent qualification worker readback is unavailable")
        observed = observation.readback
        stopped = observation.polling_stopped_at
        if (
            not isinstance(observed, WorkerReadback) or not observed.complete
            or not isinstance(stopped, datetime) or stopped.utcoffset() is None
            or (observed.route_id, observed.slot_id) != (route_id, slot_id)
            or observed.route_manifest_sha256 != route_manifest_sha256(route)
            or observed.artifact_lock_sha256 != route.artifact_lock_sha256
            or (observed.temporal_endpoint_id, observed.namespace, observed.task_queue)
            != (binding.temporal_endpoint_id, binding.namespace, binding.task_queue)
            or observed.registered_workflow_types != frozenset(binding.workflow_types)
            or observed.registered_activity_types != frozenset(binding.activity_types)
            or observed.poller_count != 0 or observed.active_task_count != 0
            or not now - _OBSERVATION_MAX_AGE <= stopped <= observed.observed_at <= now
        ):
            raise PermissionError("independent qualification worker readback is incomplete or mismatched")
        return observation
