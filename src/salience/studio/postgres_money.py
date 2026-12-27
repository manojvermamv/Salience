"""PostgreSQL: the ledger side of paid takes. The order in which its steps lock stands in `postgres.py`."""

from __future__ import annotations

import hashlib
from typing import Any

import psycopg
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

from salience.governance.cost_repository import CostReservationRepository, _to_micros
from salience.shared.postgres import Conn, Row, required
from salience.studio.money import NO_BUDGET, NotEnoughLeft, require_going, require_left, with_charge
from salience.studio.production import Take

_GOING = ("queued", "running")  # states of a run's job
_REFERENCE_LIMIT = 255  # what the ledger has room for


class LedgerMoney:
    """The base's own cost ledger, in one open transaction. Each paid take has one external effect and one reservation,
    so what a video holds and spends is in every figure the base already shows."""

    def __init__(self, connection: Conn) -> None:
        self._connection = connection

    def lock(self, budget_id: str) -> None:
        self._connection.execute("SELECT 1 FROM budgets WHERE id = %s FOR UPDATE", (budget_id,))

    def left(self, budget_id: str) -> int | None:
        row = self._connection.execute(
            "SELECT limit_amount, status FROM budgets WHERE id = %s", (budget_id,)
        ).fetchone()
        if row is None or row["status"] != "active":
            return None
        with self._connection.cursor(row_factory=tuple_row) as cursor:
            committed = CostReservationRepository._committed_micros(cursor, budget_id)
        return max(0, _to_micros(row["limit_amount"]) - committed)

    def hold(self, take: Take, micros: int) -> None:
        if take.budget_id is None:
            raise NotEnoughLeft(NO_BUDGET)
        if take.run_job_id is None:
            raise ValueError("a paid take needs the job of the run that starts it")
        self.lock(take.budget_id)
        run = self._lock_run(take)
        if run is not None:
            # A worker can lose its server and still reach this database. Its run may be over by now.
            require_going(is_over=run["state"] not in _GOING, is_dry=run["dry_run"])
        require_left(micros, self.left(take.budget_id))
        try:
            effect_id = self._new_effect(take)
        except psycopg.errors.ForeignKeyViolation:
            raise ValueError("a paid take needs a run of the same workspace") from None
        with self._connection.cursor(row_factory=tuple_row) as cursor:
            CostReservationRepository.hold_in_transaction(
                cursor,
                budget_id=take.budget_id,
                reservation_key=_key(take),
                job_id=take.run_job_id,
                external_effect_id=effect_id,
                estimated_micros=micros,
            )

    def _lock_run(self, take: Take) -> Row | None:
        """The run's job is locked by its audit trail in the end. Two budgets can be used in one run, so holding the
        budget does not keep others from it."""
        return self._connection.execute(
            "SELECT state, dry_run FROM jobs WHERE id = %s FOR UPDATE", (take.run_job_id,)
        ).fetchone()

    def _new_effect(self, take: Take) -> str:
        """The outside effect the take is about to have. It counts as sent from here on, since a crash may hide it."""
        row = self._connection.execute(
            """
            INSERT INTO external_effects (
                workspace_id, job_id, effect_type, effect_classification, idempotency_key, status, provider_name,
                request_fingerprint, reconciliation_state, attempted_at
            )
            SELECT workspace_id, %s, 'studio.take', 'write', %s, 'submitting', %s, %s, %s, clock_timestamp()
            FROM base_productions WHERE id = %s
            RETURNING id::text AS id
            """,
            (take.run_job_id, _key(take), take.tool_id, _fingerprint(take), _state("submitting"), take.production_id),
        ).fetchone()
        return str(required(row)["id"])

    def settle(self, take: Take, charged: int | None) -> Take:
        settled = with_charge(take, charged)
        self._lock_run(take)
        with self._connection.cursor(row_factory=tuple_row) as cursor:
            CostReservationRepository.settle_in_transaction(
                cursor, self._reservation(take), settled.charged_micros or 0
            )
        self._mark_effect(
            settled,
            "completed",
            {"charged_micros": settled.charged_micros, "charge_is_estimate": settled.charge_is_estimate},
        )
        return settled

    def keep_unknown(self, take: Take) -> None:
        self._mark_effect(take, "unknown")

    def give_back(self, take: Take) -> Take:
        self._lock_run(take)
        with self._connection.cursor(row_factory=tuple_row) as cursor:
            CostReservationRepository.release_in_transaction(cursor, self._reservation(take))
        self._mark_effect(take, "failed")
        return with_charge(take, 0)

    def _reservation(self, take: Take) -> str:
        row = self._connection.execute(
            "SELECT id::text AS id FROM budget_reservations WHERE budget_id = %s AND reservation_key = %s",
            (take.budget_id, _key(take)),
        ).fetchone()
        return str(required(row)["id"])

    def _mark_effect(self, take: Take, status: str, result: dict[str, Any] | None = None) -> None:
        self._connection.execute(
            """
            UPDATE external_effects SET
                status = %s, reconciliation_state = %s, effect_result = %s, provider_reference = %s,
                completed_at = CASE WHEN %s THEN clock_timestamp() END, updated_at = clock_timestamp()
            WHERE id = (
                SELECT external_effect_id FROM budget_reservations WHERE budget_id = %s AND reservation_key = %s
            )
            """,
            (
                status,
                _state(status),
                Jsonb(result) if result is not None else None,
                _reference(take.job_id) if result is not None else None,
                result is not None,
                take.budget_id,
                _key(take),
            ),
        )


def _key(take: Take) -> str:
    return f"studio-take:{take.take_id}"


def _state(status: str) -> Jsonb:
    return Jsonb({"state": status})


def _reference(job_id: str | None) -> str | None:
    if job_id is None or len(job_id) <= _REFERENCE_LIMIT:
        return job_id
    # The take has the whole number. The ledger only has to tell two jobs apart.
    return "sha256:" + hashlib.sha256(job_id.encode()).hexdigest()


def _fingerprint(take: Take) -> str:
    asked = take.model_dump_json(include={"tool_id", "tool_version", "order", "option"})
    return hashlib.sha256(asked.encode()).hexdigest()
