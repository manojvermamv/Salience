"""PostgreSQL lease authority for effects-disabled routed registration."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from salience.cycles.production_dispatch import RouteFenceDecision, RouteFenceRequest
from salience.cycles.production_routing import (
    ROUTE_FENCE_AUTHORITY_VERSION,
    RouteLease,
    RouteLeaseClaim,
    RouteSlotReadback,
)


class QualificationRouteAuthority:
    """Use a deployment-enrolled slot through its scoped PostgreSQL login."""

    protocol_version = ROUTE_FENCE_AUTHORITY_VERSION

    def __init__(self, database_url: str) -> None:
        if not database_url.strip():
            raise ValueError("qualification route lease database URL is required")
        self._database_url = database_url

    def _query(self, query: str, parameters: tuple[Any, ...]) -> dict[str, Any] | None:
        with psycopg.connect(
            self._database_url,
            row_factory=dict_row,
            connect_timeout=3,
            target_session_attrs="read-write",
            options="-c lock_timeout=2000 -c statement_timeout=3000 -c synchronous_commit=on",
        ) as connection:
            return connection.execute(query, parameters).fetchone()

    @staticmethod
    def _lease(row: dict[str, Any]) -> RouteLease:
        return RouteLease(
            route_id=row["route_id"],
            slot_id=row["slot_id"],
            owner_id=row["owner_id"],
            fencing_epoch=row["fencing_epoch"],
            expires_at=row["expires_at"],
            route_manifest_sha256=row["route_manifest_sha256"],
            artifact_lock_sha256=row["artifact_lock_sha256"],
        )

    def claim_slot(self, request: RouteLeaseClaim) -> RouteLease:
        try:
            row = self._query(
                "SELECT * FROM salience_route_qualification.claim_slot(%s, %s, %s, %s, %s, %s)",
                (
                    request.route_id,
                    request.slot_id,
                    request.owner_id,
                    request.route_manifest_sha256,
                    request.artifact_lock_sha256,
                    request.build_id,
                ),
            )
        except psycopg.Error:
            raise PermissionError("qualification route lease authority unavailable") from None
        if row is None:
            raise PermissionError("qualification route slot is ineligible for this claim")
        return self._lease(row)

    def renew_slot(self, lease: RouteLease) -> RouteLease:
        try:
            row = self._query(
                "SELECT * FROM salience_route_qualification.renew_slot(%s, %s, %s, %s, %s, %s, %s)",
                (
                    lease.route_id,
                    lease.slot_id,
                    lease.owner_id,
                    lease.fencing_epoch,
                    lease.expires_at,
                    lease.route_manifest_sha256,
                    lease.artifact_lock_sha256,
                ),
            )
        except psycopg.Error:
            raise PermissionError("qualification route lease authority unavailable") from None
        if row is None:
            raise PermissionError("qualification route lease is stale or unavailable")
        return self._lease(row)

    def authorize_action(self, request: RouteFenceRequest) -> RouteFenceDecision:
        return RouteFenceDecision(
            authorized=False,
            decision_id=None,
            reason_code="route_fence_denied",
            request=request,
        )

    def release_slot(self, lease: RouteLease) -> RouteSlotReadback:
        raise PermissionError("qualification route release requires independent stop and drain proof")

    def terminate_slot(self, lease: RouteLease) -> RouteSlotReadback:
        raise PermissionError("qualification route termination requires independent stop and drain proof")

    def read_slot(self, route_id: UUID, slot_id: UUID) -> RouteSlotReadback:
        try:
            row = self._query(
                "SELECT * FROM salience_route_qualification.read_slot(%s, %s)",
                (route_id, slot_id),
            )
        except psycopg.Error:
            return RouteSlotReadback(route_id, slot_id, False, "unavailable", None, None)
        if row is None or row["state"] == "unclaimed":
            return RouteSlotReadback(route_id, slot_id, True, "missing", None, None)
        state = row["state"]
        return RouteSlotReadback(
            route_id, slot_id, True, state,
            self._lease(row) if state == "leased" else None,
            row["fencing_epoch"],
        )
