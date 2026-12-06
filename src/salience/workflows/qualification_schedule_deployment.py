"""Compose the installed effects-disabled qualification schedule controller."""

import os
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID

from salience.cycles.production_routing import ProductionRouteManifestV1, RouteLease
from salience.cycles.production_schedule_control import (
    ProductionTemporalScheduleControl,
    ProductionScheduleBinding,
    ScheduleAlertSink,
    TemporalScheduleDescriptor,
)
from salience.workflows.qualification_route_authority import QualificationRouteAuthority
from salience.workflows.qualification_temporal import QualificationTemporalAdapter


class _QualificationScheduleControl(ProductionTemporalScheduleControl):
    def __init__(self, *args, source_approval_ids: Mapping[str, UUID], enrollment, **kwargs):
        super().__init__(*args, **kwargs)
        self._source_approval_ids = dict(source_approval_ids)
        self._bound_goals = {item.remote_schedule_id: item.goal_id for item in enrollment
                             if item.classification == "bound"}

    def _validate_binding_route(self, binding: ProductionScheduleBinding) -> None:
        super()._validate_binding_route(binding)
        if self._source_approval_ids.get(binding.remote_schedule_id) != binding.source_approval_id:
            raise PermissionError("canonical schedule approval differs from the deployment enrollment")
        if self._bound_goals.get(binding.remote_schedule_id) != binding.goal_id:
            raise PermissionError("canonical schedule goal differs from the deployment enrollment")


def build_schedule_control(
    database_url: str,
    *,
    workspace_id: UUID,
    route: ProductionRouteManifestV1,
    expected_lease: RouteLease,
    route_authority: QualificationRouteAuthority,
    temporal: QualificationTemporalAdapter,
    enrollment: tuple[TemporalScheduleDescriptor, ...],
    source_approval_ids: Mapping[str, UUID],
    action_sha256: Mapping[str, str],
    create_time_ns: Mapping[str, int],
    alerts: ScheduleAlertSink,
) -> ProductionTemporalScheduleControl:
    """Use the deployment's authenticated inputs and its current same-epoch lease."""
    if os.environ.get("SALIENCE_EFFECTS_ENABLED") != "false":
        raise PermissionError("qualification schedule control requires explicitly disabled effects")
    if not isinstance(route_authority, QualificationRouteAuthority):
        raise PermissionError("qualification schedule control requires PostgreSQL route authority")
    if not isinstance(temporal, QualificationTemporalAdapter) or temporal.route != route:
        raise PermissionError("qualification schedule control requires the exact authenticated Temporal route")
    if any(item.classification == "bound" and item.workspace_id != workspace_id for item in enrollment):
        raise PermissionError("schedule enrollment is outside the qualification workspace")

    observed = route_authority.read_slot(expected_lease.route_id, expected_lease.slot_id)
    lease = observed.lease
    if (
        not observed.available
        or observed.state != "leased"
        or lease is None
        or lease != replace(expected_lease, expires_at=lease.expires_at)
        or lease.expires_at <= datetime.now(timezone.utc)
    ):
        raise PermissionError("qualification schedule control requires the current exact lease")

    approvals = dict(source_approval_ids)
    target = temporal.build_schedule_target(
        enrollment,
        route_lease=lease,
        route_authority=route_authority,
        source_approval_ids=approvals,
        action_sha256=action_sha256,
        create_time_ns=create_time_ns,
    )
    return _QualificationScheduleControl(
        database_url,
        workspace_id=workspace_id,
        target_alias=route.route_tuple.temporal_endpoint_id,
        namespace=route.route_tuple.namespace,
        route=route,
        route_lease=lease,
        route_authority=route_authority,
        target=target,
        alerts=alerts,
        source_approval_ids=approvals,
        enrollment=enrollment,
    )
