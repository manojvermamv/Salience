"""A PostgreSQL studio store with real budgets, and a view of the ledger rows behind it."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo

from salience.governance.cost_repository import CostReservationRepository
from salience.studio.postgres import PostgresStudioStore
from salience.studio.production import Production, Take
from salience.studio.store import StudioStore
from salience.workflows.persistence import CanonicalJobStore
from support.studio_productions import production

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


def sql(statement: str, values: tuple[Any, ...] = ()) -> list[Any]:
    with psycopg.connect(DATABASE_URL) as connection:
        cursor = connection.execute(statement, values)
        return cursor.fetchall() if cursor.description else []


class PostgresWorld:
    def __init__(self, store: PostgresStudioStore, workspace_id: str, program_id: str, run_job_id: str) -> None:
        self.store: StudioStore = store
        self.workspace_id = workspace_id
        self.program_id = program_id
        self.run_job_id = run_job_id

    @classmethod
    async def make(cls, *, isolation: str = "read committed") -> PostgresWorld:
        jobs = CanonicalJobStore(DATABASE_URL)
        workspace = await jobs.create_workspace(slug=f"studio-{uuid4().hex}", display_name="Studio")
        program = await jobs.create_content_program(
            workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="n"
        )
        run_job_id = new_run(workspace.workspace_id, program.content_program_id)
        level = isolation.replace(" ", "\\ ")  # a space ends an option unless it is escaped
        address = make_conninfo(DATABASE_URL, options=f"-c default_transaction_isolation={level}")
        return cls(PostgresStudioStore(address), workspace.workspace_id, program.content_program_id, run_job_id)

    async def video(self, limit_micros: int | None = None, **changes: Any) -> Production:
        if limit_micros is not None:
            changes["budget_id"] = new_budget(self.workspace_id, self.program_id, limit_micros)
        where = {"workspace_id": self.workspace_id, "content_program_id": self.program_id}
        return await self.store.create(production(**where | changes))

    async def committed(self, video: Production) -> int:
        assert video.budget_id is not None
        with psycopg.connect(DATABASE_URL) as connection, connection.cursor() as cursor:
            return CostReservationRepository._committed_micros(cursor, video.budget_id)

    async def close_budget(self, video: Production) -> None:
        sql("UPDATE budgets SET status = 'closed' WHERE id = %s", (video.budget_id,))

    async def end_run(self, *, dry: bool = False) -> None:
        sql(
            "UPDATE jobs SET dry_run = %s, state = CASE WHEN %s THEN state ELSE 'cancelled' END WHERE id = %s",
            (dry, dry, self.run_job_id),
        )


def new_budget(workspace_id: str, program_id: str | None, limit_micros: int) -> str:
    ((budget_id,),) = sql(
        """
        INSERT INTO budgets (workspace_id, content_program_id, name, scope, limit_amount, status)
        VALUES (%s, %s, %s, 'base_cycle', %s, 'active') RETURNING id::text
        """,
        (workspace_id, program_id, f"cycle-{uuid4()}", Decimal(limit_micros) / 1_000_000),
    )
    return str(budget_id)


def new_run(workspace_id: str, program_id: str) -> str:
    ((job_id,),) = sql(
        """
        INSERT INTO jobs (workspace_id, content_program_id, job_type, state, workflow_run_id, task_queue,
                          idempotency_key, trace_id, dry_run)
        VALUES (%s, %s, 'video', 'running', %s, 'q', %s, %s, FALSE) RETURNING id::text
        """,
        (workspace_id, program_id, f"run-{uuid4()}", f"key-{uuid4()}", uuid4().hex),
    )
    return str(job_id)


def ledger(take: Take) -> dict[str, Any]:
    """What the cost ledger says about one take."""
    reservations = sql(
        """
        SELECT r.id, r.status, (r.reserved_amount * 1000000)::bigint, r.budget_id::text, r.job_id::text,
               e.status, e.provider_name, e.provider_reference, e.job_id::text
        FROM budget_reservations r JOIN external_effects e ON e.id = r.external_effect_id
        WHERE r.reservation_key = %s
        """,
        (f"studio-take:{take.take_id}",),
    )
    assert len(reservations) == 1
    reservation_id, status, held, budget_id, job_id, effect, provider, reference, effect_job = reservations[0]
    assert (budget_id, job_id, effect_job) == (take.budget_id, take.run_job_id, take.run_job_id)
    entries = sql(
        """
        SELECT usage->>'kind', (actual_amount * 1000000)::bigint FROM cost_ledger_entries
        WHERE budget_reservation_id = %s ORDER BY recorded_at
        """,
        (reservation_id,),
    )
    return {
        "status": status,
        "held": held,
        "entries": entries,
        "effect": effect,
        "provider": provider,
        "reference": reference,
    }


def wait_until_blocked(backends: int) -> None:
    """Until so many connections to this database wait for a lock."""
    _wait_until("wait_event_type = 'Lock'", lambda found: found >= backends)


def wait_until_idle() -> None:
    """Until no other connection to this database is in the middle of anything."""
    _wait_until("state <> 'idle' AND pid <> pg_backend_pid()", lambda found: found == 0)


def _wait_until(condition: str, enough: Callable[[int], bool], seconds: float = 10) -> None:
    until, found = time.monotonic() + seconds, 0
    while time.monotonic() < until:
        ((found,),) = sql(f"SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND {condition}")
        if enough(found):
            return
        time.sleep(0.02)
    raise AssertionError(f"{found} connections were still there where {condition}")
