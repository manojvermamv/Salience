"""Transactional canonical cost reservation and settlement for external effects."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import psycopg

from salience.governance.costs import (
    BudgetExceeded,
    CostSettlementStatus,
    IdempotencyConflict,
    ReservationNotFound,
)


_MICROS_PER_UNIT = Decimal("1000000")


@dataclass(frozen=True)
class DurableCostReservation:
    reservation_id: str
    budget_id: str
    reservation_key: str
    estimated_micros: int
    reserved_micros: int
    status: CostSettlementStatus


@dataclass(frozen=True)
class CostSettlementOutcome:
    reservation_id: str
    status: CostSettlementStatus
    actual_micros: int | None


class CostReservationRepository:
    """Own durable monetary transitions; provider adapters never write these tables."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    async def settle(self, reservation_id: str, *, actual_micros: int) -> CostSettlementOutcome:
        if actual_micros < 0:
            raise ValueError("actual_micros must be non-negative")
        return await asyncio.to_thread(self._settle, reservation_id, actual_micros)

    async def release_unused(self, reservation_id: str) -> CostSettlementOutcome:
        return await asyncio.to_thread(self._release_unused, reservation_id)

    def _settle(self, reservation_id: str, actual_micros: int) -> CostSettlementOutcome:
        with psycopg.connect(self._database_url) as connection, connection.cursor() as cursor:
            return self.settle_in_transaction(cursor, reservation_id, actual_micros)

    @classmethod
    def settle_in_transaction(
        cls, cursor: psycopg.Cursor[Any], reservation_id: str, actual_micros: int,
    ) -> CostSettlementOutcome:
        reservation = cls._reservation_for_update(cursor, reservation_id)
        cursor.execute(
            """
            SELECT actual_amount, usage
            FROM cost_ledger_entries
            WHERE budget_reservation_id = %s AND usage ->> 'kind' = 'settlement'
            FOR UPDATE
            """,
            (reservation_id,),
        )
        settled = cursor.fetchone()
        if settled is not None:
            recorded_actual, usage = settled
            if _to_micros(recorded_actual) != actual_micros:
                raise IdempotencyConflict("reservation already settled with another actual cost")
            return CostSettlementOutcome(
                reservation_id,
                CostSettlementStatus(usage["status"]),
                actual_micros,
            )
        if reservation["status"] == CostSettlementStatus.RELEASED.value:
            raise IdempotencyConflict("released reservation cannot be settled")
        status = (
            CostSettlementStatus.OVERAGE_PENDING_APPROVAL
            if actual_micros > reservation["reserved_micros"]
            else CostSettlementStatus.SETTLED
        )
        cursor.execute(
            "UPDATE budget_reservations SET status = %s WHERE id = %s", (status.value, reservation_id)
        )
        cursor.execute(
            """
            INSERT INTO cost_ledger_entries (
                budget_reservation_id, job_id, estimated_amount, actual_amount, usage, recorded_at
            ) VALUES (%s, %s, %s, %s, %s::jsonb, CURRENT_TIMESTAMP)
            """,
            (
                reservation_id,
                reservation["job_id"],
                _to_amount(reservation["estimated_micros"]),
                _to_amount(actual_micros),
                _json({"kind": "settlement", "status": status.value, "actual_micros": actual_micros}),
            ),
        )
        cls._record_lineage(cursor, reservation["job_id"], "cost.settled", "denied" if status == CostSettlementStatus.OVERAGE_PENDING_APPROVAL else "allowed", {
            "reservation_id": reservation_id,
            "actual_micros": actual_micros,
            "status": status.value,
        })
        return CostSettlementOutcome(reservation_id, status, actual_micros)

    @classmethod
    def hold_in_transaction(
        cls,
        cursor: psycopg.Cursor[Any],
        *,
        budget_id: str,
        reservation_key: str,
        job_id: str,
        external_effect_id: str,
        estimated_micros: int,
    ) -> DurableCostReservation:
        """Reserve for an effect that has no creative job, in the caller's transaction.

        That transaction must be READ COMMITTED, so that what others reserved while it waited for the budget is seen.
        """
        if estimated_micros < 0:
            raise ValueError("estimated_micros must be non-negative")
        cursor.execute("SELECT limit_amount, status FROM budgets WHERE id = %s FOR UPDATE", (budget_id,))
        budget = cursor.fetchone()
        if budget is None:
            raise KeyError(f"budget not found: {budget_id}")
        limit_amount, budget_status = budget
        if budget_status != "active":
            raise BudgetExceeded("budget is not active")
        cursor.execute(
            """
            SELECT 1
            FROM budgets budget
            JOIN external_effects effect ON effect.id = %s AND effect.workspace_id = budget.workspace_id
            JOIN jobs job ON job.id = effect.job_id AND job.workspace_id = budget.workspace_id
            WHERE budget.id = %s AND job.id = %s
              AND (budget.content_program_id IS NULL OR budget.content_program_id = job.content_program_id)
            """,
            (external_effect_id, budget_id, job_id),
        )
        if cursor.fetchone() is None:
            raise ValueError("the budget, the external effect and its job must belong to the same workspace and program")
        if estimated_micros > _to_micros(limit_amount) - cls._committed_micros(cursor, budget_id):
            raise BudgetExceeded("reservation would exceed the available budget")
        amount = _to_amount(estimated_micros)
        cursor.execute(
            """
            INSERT INTO budget_reservations (
                budget_id, job_id, external_effect_id, reservation_key, estimated_amount, reserved_amount, status
            ) VALUES (%s, %s, %s, %s, %s, %s, 'reserved')
            RETURNING id::text
            """,
            (budget_id, job_id, external_effect_id, reservation_key, amount, amount),
        )
        reservation_id = str(cursor.fetchall()[0][0])
        cursor.execute(
            """
            INSERT INTO cost_ledger_entries (
                budget_reservation_id, job_id, estimated_amount, actual_amount, usage, recorded_at
            ) VALUES (%s, %s, %s, NULL, %s::jsonb, CURRENT_TIMESTAMP)
            """,
            (reservation_id, job_id, amount, _json({"kind": "estimated", "estimated_micros": estimated_micros})),
        )
        cls._record_lineage(cursor, job_id, "cost.reserved", "allowed", {
            "reservation_id": reservation_id,
            "estimated_micros": estimated_micros,
        })
        return DurableCostReservation(
            reservation_id, budget_id, reservation_key, estimated_micros, estimated_micros,
            CostSettlementStatus.RESERVED,
        )

    @classmethod
    def release_in_transaction(cls, cursor: psycopg.Cursor[Any], reservation_id: str) -> None:
        """Give back a reservation nothing was charged for, in the caller's transaction, as `release_unused` does."""
        reservation = cls._reservation_for_update(cursor, reservation_id)
        if reservation["status"] not in {
            CostSettlementStatus.RESERVED.value,
            CostSettlementStatus.PENDING_ACTUAL.value,
        }:
            raise IdempotencyConflict("reservation is already settled or released")
        cursor.execute("UPDATE budget_reservations SET status = 'released' WHERE id = %s", (reservation_id,))
        cursor.execute(
            """
            INSERT INTO cost_ledger_entries (
                budget_reservation_id, job_id, estimated_amount, actual_amount, usage, recorded_at
            ) VALUES (%s, %s, %s, NULL, %s::jsonb, CURRENT_TIMESTAMP)
            """,
            (
                reservation_id,
                reservation["job_id"],
                _to_amount(reservation["estimated_micros"]),
                _json({"kind": "released", "released_micros": reservation["reserved_micros"]}),
            ),
        )
        cls._record_lineage(cursor, reservation["job_id"], "cost.released", "allowed", {
            "reservation_id": reservation_id,
        })

    def _release_unused(self, reservation_id: str) -> CostSettlementOutcome:
        with psycopg.connect(self._database_url) as connection, connection.cursor() as cursor:
            reservation = self._reservation_for_update(cursor, reservation_id)
            if reservation["status"] == CostSettlementStatus.RELEASED.value:
                return CostSettlementOutcome(reservation_id, CostSettlementStatus.RELEASED, None)
            if reservation["status"] in {
                CostSettlementStatus.SETTLED.value,
                CostSettlementStatus.OVERAGE_PENDING_APPROVAL.value,
            }:
                return self._existing_outcome(cursor, reservation)
            cursor.execute("UPDATE budget_reservations SET status = 'released' WHERE id = %s", (reservation_id,))
            cursor.execute(
                """
                INSERT INTO cost_ledger_entries (
                    budget_reservation_id, job_id, estimated_amount, actual_amount, usage, recorded_at
                ) VALUES (%s, %s, %s, NULL, %s::jsonb, CURRENT_TIMESTAMP)
                """,
                (
                    reservation_id,
                    reservation["job_id"],
                    _to_amount(reservation["estimated_micros"]),
                    _json({"kind": "released", "released_micros": reservation["reserved_micros"]}),
                ),
            )
            self._record_lineage(cursor, reservation["job_id"], "cost.released", "allowed", {
                "reservation_id": reservation_id,
            })
            return CostSettlementOutcome(reservation_id, CostSettlementStatus.RELEASED, None)

    @staticmethod
    def _committed_micros(cursor: psycopg.Cursor[Any], budget_id: str) -> int:
        cursor.execute(
            """
            SELECT COALESCE(sum(reserved_amount), 0)
            FROM budget_reservations
            WHERE budget_id = %s
              AND status IN ('reserved', 'pending_actual', 'overage_pending_approval')
            """,
            (budget_id,),
        )
        reserved = _to_micros(_sure_row(cursor, "the reserved sum")[0])
        cursor.execute(
            """
            SELECT COALESCE(sum(entry.actual_amount), 0)
            FROM cost_ledger_entries entry
            JOIN budget_reservations reservation ON reservation.id = entry.budget_reservation_id
            WHERE reservation.budget_id = %s AND entry.usage ->> 'kind' = 'settlement'
            """,
            (budget_id,),
        )
        return reserved + _to_micros(_sure_row(cursor, "the settled sum")[0])

    @staticmethod
    def _reservation_for_update(cursor: psycopg.Cursor[Any], reservation_id: str) -> dict[str, Any]:
        cursor.execute("SELECT budget_id FROM budget_reservations WHERE id=%s", (reservation_id,))
        identity = cursor.fetchone()
        if identity is None:
            raise ReservationNotFound(reservation_id)
        cursor.execute("SELECT id FROM budgets WHERE id=%s FOR UPDATE", (identity[0],))
        cursor.execute(
            """
            SELECT id::text, job_id::text, estimated_amount, reserved_amount, status
            FROM budget_reservations WHERE id = %s FOR UPDATE
            """,
            (reservation_id,),
        )
        row = cursor.fetchone()
        if row is None:
            raise ReservationNotFound(reservation_id)
        persisted_reservation_id, job_id, estimated, reserved, status = row
        return {
            "reservation_id": persisted_reservation_id,
            "job_id": job_id,
            "estimated_micros": _to_micros(estimated),
            "reserved_micros": _to_micros(reserved),
            "status": status,
        }

    @staticmethod
    def _existing_outcome(cursor: psycopg.Cursor[Any], reservation: dict[str, Any]) -> CostSettlementOutcome:
        cursor.execute(
            """
            SELECT budget_reservation_id::text, actual_amount
            FROM cost_ledger_entries
            WHERE budget_reservation_id = %s AND usage ->> 'kind' = 'settlement'
            """,
            (reservation["reservation_id"],),
        )
        row = cursor.fetchone()
        actual_micros = _to_micros(row[1]) if row is not None and row[1] is not None else None
        return CostSettlementOutcome(
            reservation["reservation_id"], CostSettlementStatus(reservation["status"]), actual_micros
        )

    @staticmethod
    def _record_lineage(
        cursor: psycopg.Cursor[Any], job_id: str, action: str, outcome: str, details: dict[str, object]
    ) -> None:
        cursor.execute(
            """
            SELECT workspace_id, workflow_run_id, trace_id, span_id
            FROM jobs WHERE id = %s FOR UPDATE
            """,
            (job_id,),
        )
        workspace_id, workflow_run_id, trace_id, span_id = _sure_row(cursor, "the job of the reservation")
        cursor.execute(
            "SELECT COALESCE(max(sequence_no), 0) + 1 FROM audit_events WHERE run_id = %s",
            (workflow_run_id,),
        )
        sequence_no = _sure_row(cursor, "the next audit number")[0]
        cursor.execute(
            """
            INSERT INTO audit_events (
                workspace_id, job_id, run_id, sequence_no, actor_kind, action, resource_type,
                resource_id, outcome, trace_id, span_id, details
            ) VALUES (%s, %s, %s, %s, 'runtime', %s, 'budget_reservation', %s, %s, %s, %s, %s::jsonb)
            """,
            (workspace_id, job_id, workflow_run_id, sequence_no, action, details["reservation_id"], outcome, trace_id, span_id, _json(details)),
        )
        cursor.execute(
            """
            INSERT INTO provenance_records (
                workspace_id, job_id, origin_type, source_uri, source_hash, verification_status,
                c2pa_manifest, lineage, trace_id, span_id
            ) VALUES (%s, %s, 'cost_reservation', %s, %s, 'verified', '{}'::jsonb, %s::jsonb, %s, %s)
            """,
            (workspace_id, job_id, f"salience://cost-reservations/{details['reservation_id']}", details["reservation_id"], _json(details), trace_id, span_id),
        )


def _sure_row(cursor: psycopg.Cursor[Any], what: str) -> tuple[Any, ...]:
    """The row of a query that always gives one."""
    row: tuple[Any, ...] | None = cursor.fetchone()
    if row is None:
        raise TypeError(f"The database gave no row for {what}.")
    return row


def _to_amount(micros: int) -> Decimal:
    return Decimal(micros) / _MICROS_PER_UNIT


def _to_micros(amount: Decimal | int) -> int:
    return int(Decimal(amount) * _MICROS_PER_UNIT)


def _json(value: dict[str, object]) -> str:
    return json.dumps(value, sort_keys=True)
