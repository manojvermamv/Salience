"""Send and reconcile an exact claimed successor at the local fixture sink."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import psycopg

from salience.cycles._claimed_publication_successor_stage import (
    ProductionClaimedPublicationSuccessorStageCommand,
    _verify_source,
)
from salience.cycles._production_recovery_closure import ProductionClaimedPublicationClosureTrust
from salience.cycles._production_recovery_contracts import _require_aware, _require_uuid
from salience.fixtures.publication_send_barrier import (
    FixturePublicationNoEffectReceipt,
    FixturePublicationSend,
    FixturePublicationSendBarrier,
    FixturePublicationSuccessorSend,
)


_SEND_SCHEMA = "salience.p1-claimed-publication-successor-send.v1"
_READ = "SELECT public.v4_read_claimed_publication_successor_send_v1(%s,%s,%s,%s)"
_LOCK = "SELECT public.v4_lock_claimed_publication_successor_send_v1(%s,%s,%s,%s)"
_CANCEL = "SELECT public.v4_cancel_claimed_publication_successor_send_v1(%s,%s,%s,%s)"
_AUTHORIZE = "SELECT public.v4_authorize_claimed_publication_successor_send_v1(%s,%s,%s,%s,%s,%s,%s)"


@dataclass(frozen=True, slots=True)
class FixtureSuccessorSendCommand:
    claim_command_id: UUID
    workflow_namespace: str
    workflow_id: str
    run_id: str
    successor: FixturePublicationSuccessorSend


@dataclass(frozen=True, slots=True)
class FixtureSuccessorSendAuthorization:
    command: FixtureSuccessorSendCommand
    decision_id: UUID
    route_decision_id: UUID
    expires_at: datetime

    def __post_init__(self) -> None:
        if type(self.command) is not FixtureSuccessorSendCommand:
            raise ValueError("typed fixture successor send command required")
        _require_uuid(self.decision_id, "send decision ID")
        _require_uuid(self.route_decision_id, "send route decision ID")
        object.__setattr__(self, "expires_at", _require_aware(self.expires_at, "send authorization expiry"))


class FixtureClaimedPublicationSuccessorSender:
    """A fixture-only Temporal activity dependency with a separate route authority."""

    def __init__(
        self,
        database_url: str,
        trust: ProductionClaimedPublicationClosureTrust,
        gateway: FixturePublicationSendBarrier,
        authorize: Callable[
            [FixtureSuccessorSendCommand, FixtureSuccessorSendAuthorization | None],
            FixtureSuccessorSendAuthorization | None,
        ],
    ) -> None:
        if (
            not isinstance(trust, ProductionClaimedPublicationClosureTrust)
            or type(gateway) is not FixturePublicationSendBarrier
            or not callable(authorize)
        ):
            raise ValueError("configured fixture sink, closure trust and send authority required")
        self._database_url = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        self._trust = trust
        self._gateway = gateway
        self._authorize = authorize

    def _connect(self):
        return psycopg.connect(self._database_url, connect_timeout=5)

    def __call__(
        self,
        claim_command_id: UUID,
        workflow_namespace: str,
        workflow_id: str,
        run_id: str,
        send_allowed: bool,
        *,
        expected_operation_id: UUID,
        expected_predecessor_permit_id: UUID,
        cancel_requested: bool = False,
        send_cancelled: Callable[[], bool] | None = None,
    ) -> dict | None:
        from salience.cycles._claimed_publication_successor_settlement import (
            settle_claimed_publication_successor,
        )

        _require_uuid(claim_command_id, "fixture claim command ID")
        _require_uuid(expected_operation_id, "enrolled fixture operation")
        _require_uuid(expected_predecessor_permit_id, "enrolled fixture predecessor permit")
        if (
            any(not isinstance(value, str) or not value or len(value) > 512 or not value.isprintable()
                for value in (workflow_namespace, workflow_id, run_id))
            or type(send_allowed) is not bool
            or type(cancel_requested) is not bool
            or send_allowed and cancel_requested
            or send_cancelled is not None and not callable(send_cancelled)
        ):
            raise ValueError("exact fixture execution and send disposition required")

        scope = (claim_command_id, workflow_namespace, workflow_id, run_id)
        try:
            with self._connect() as connection:
                source, = connection.execute(_READ, scope).fetchone()
                command, predecessor, proof = self._verify_proof(scope, source)
                if (predecessor.operation_id, predecessor.permit_id) != (
                    expected_operation_id, expected_predecessor_permit_id,
                ):
                    raise PermissionError("retained claim differs from the enrolled fixture publication")
                if cancel_requested:
                    connection.execute(_CANCEL, scope).fetchone()

            with self._connect() as connection:
                source, = connection.execute(_LOCK, scope).fetchone()
                accepted = self._gateway.read_successor_acceptance(predecessor, proof, command.successor)
                if accepted is not None:
                    if source["dispatch"] is None:
                        raise PermissionError("fixture acceptance has no retained send authorization")
                    return settle_claimed_publication_successor(
                        connection, source=source, acceptance_id=accepted, reconciled=True,
                    )

            if (not send_allowed or source["cancellation"] is not None
                    or send_cancelled is not None and send_cancelled()):
                return None
            prior = self._read_authorization(command, source["dispatch"])
            decision = self._authorize(command, prior)
            if (
                type(decision) is not FixtureSuccessorSendAuthorization
                or decision.command != command
                or prior is not None and decision != prior
            ):
                raise PermissionError("fresh matching fixture send authority required")

            args = (*scope, decision.decision_id, decision.route_decision_id, decision.expires_at)
            # The grant is durable before the cross-store call. Replay after a
            # lost reply can recover the exact sink acceptance even after expiry.
            self._check_authorization(command, decision, args)
            with self._connect() as connection:
                stored, = connection.execute(_AUTHORIZE, args).fetchone()
                if self._read_authorization(command, stored) != decision:
                    raise PermissionError("durable fixture send grant differs from route authority")

                def before_accept():
                    # The authority may have changed while PostgreSQL or SQLite
                    # was waiting for locks. This callback rechecks the same grant.
                    if self._authorize(command, decision) != decision:
                        raise PermissionError("fixture send route changed before acceptance")
                    now, = connection.execute("SELECT clock_timestamp()").fetchone()
                    if now >= decision.expires_at:
                        raise PermissionError("fixture send authority expired at acceptance")
                    if send_cancelled is not None and send_cancelled():
                        raise PermissionError("fixture send was cancelled before acceptance")

                accepted = self._gateway.accept_successor(
                    predecessor, proof, command.successor, before_accept=before_accept,
                )

            with self._connect() as connection:
                source, = connection.execute(_LOCK, scope).fetchone()
                return settle_claimed_publication_successor(
                    connection, source=source, acceptance_id=accepted, reconciled=False,
                )
        except (psycopg.errors.InsufficientPrivilege, psycopg.errors.InvalidParameterValue) as error:
            raise PermissionError(error.diag.message_primary) from error

    def _check_authorization(self, command, decision, args):
        with self._connect() as connection:
            stored, = connection.execute(_AUTHORIZE, args).fetchone()
            if self._read_authorization(command, stored) != decision:
                raise PermissionError("durable fixture send grant differs from route authority")

    def _verify_proof(self, scope, source):
        claim_command_id, namespace, workflow_id, run_id = scope
        try:
            stage = source["stage"]
            closure = source["closure"]
            binding = ProductionClaimedPublicationSuccessorStageCommand(
                UUID(stage["work_id"]), UUID(stage["command_id"]), UUID(stage["closure_id"]),
                namespace, workflow_id, run_id, stage["case_revision"], stage["workspace_stop_revision"],
                stage["goal_stop_revision"], datetime.fromisoformat(stage["hold_deadline"]),
            )
            _verify_source(source, binding, self._trust)
            claim = source["claim"]
            if claim["command_id"] != str(claim_command_id):
                raise PermissionError("fixture send claim differs from retained evidence")
            predecessor = FixturePublicationSend(
                UUID(source["operation_id"]), source["request_fingerprint"], source["provider_id"],
                source["account_id"], source["original_key"], UUID(source["permit_id"]),
                UUID(source["claim_id"]), source["generation"],
            )
            successor = FixturePublicationSuccessorSend(
                predecessor.operation_id, predecessor.request_sha256, predecessor.provider_id,
                predecessor.account_id, predecessor.original_key, UUID(claim["successor_permit_id"]),
                UUID(claim["successor_claim_id"]), claim["generation"],
            )
            proof = FixturePublicationNoEffectReceipt(
                self._trust.scope, predecessor, binding.closure_id, bytes.fromhex(closure["signature_hex"]),
            )
            return FixtureSuccessorSendCommand(claim_command_id, namespace, workflow_id, run_id, successor), predecessor, proof
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise PermissionError("exact retained fixture send proof is unavailable") from error

    @staticmethod
    def _read_authorization(command, receipt):
        if receipt is None:
            return None
        try:
            if receipt["schema_version"] != _SEND_SCHEMA or receipt["claim_command_id"] != str(command.claim_command_id):
                raise ValueError("send grant binding changed")
            return FixtureSuccessorSendAuthorization(
                command, UUID(receipt["decision_id"]), UUID(receipt["route_decision_id"]),
                datetime.fromisoformat(receipt["expires_at"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PermissionError("retained fixture send authorization is invalid") from error
