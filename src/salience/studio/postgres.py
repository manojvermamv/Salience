"""PostgreSQL: the studio's store, the ledger side of paid takes, and which tools are resting.

Every step that touches money locks in one order: the production, its budget, the take, the run's job, and then the
ledger's own rows. Writing a row also locks what it refers to: a take its budget, and the ledger's rows the run's job.
So each of these is locked alone before anything that refers to it is written, or two steps could wait for each other.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from datetime import datetime, timedelta
from typing import Any, TypeVar, cast
from uuid import uuid4

import psycopg
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ValidationError

from salience.governance.cost_repository import CostReservationRepository, _to_micros
from salience.shared.clock import utcnow
from salience.shared.postgres import Conn, Postgres, Row, lookup, required
from salience.shared.postgres_append import note
from salience.shared.record import Note
from salience.shared.wording import dollars
from salience.studio.contracts import Check, Option, Order, Source, ToolCard
from salience.studio.library import Made, Shelf
from salience.studio.money import (
    NO_BUDGET,
    NotEnoughLeft,
    require_approved,
    require_going,
    require_left,
    require_nobody_missing,
    with_charge,
)
from salience.studio.production import MUSIC, Change, ChangeRecord, Production, Render, Take
from salience.studio.router import _LONGEST_WAIT_SECONDS, rest_after
from salience.studio.store import (
    CHANGED_MEANWHILE,
    Step,
    TakeSteps,
    make_changes,
    new_take,
    CannotRead,
    read_as,
    settle_unknown,
    storable,
)
from salience.told import Conflict, NotFound

T = TypeVar("T")


def of_take(take: Take, who: str = "studio") -> Note:
    """What the record says of a paid take: that it was started, or how it ended and what it cost. `who` says so: the studio, or a
    person about a job that nobody else knew the end of."""
    detail = {
        "take_id": take.take_id, "production_id": take.production_id, "part": take.part, "tool_id": take.tool_id,
        "run_job_id": take.run_job_id, "state": take.state, "price_micros": take.price_micros,
        "charged_micros": take.charged_micros, "charge_is_estimate": take.charge_is_estimate,
    }
    if take.state == "starting":
        says = f"{take.tool_name} was started, for up to {dollars(take.price_micros)}."
        return Note("paid_start", "studio", says, detail)
    if take.charged_micros is None:
        says = f"Nobody knows whether {take.tool_name} did its work. It may cost {dollars(take.price_micros)}."
    else:
        says = f"{take.tool_name} ended ({take.state}) and cost {dollars(take.charged_micros)}."
    return Note("paid_outcome", who, says, detail)

# What is a column of its own, by the field it fills. The rest of a record is its JSON document.
logger = logging.getLogger(__name__)

_PRODUCTION = {
    "production_id": "id::text",
    "workspace_id": "workspace_id::text",
    "content_program_id": "content_program_id::text",
    "cycle_id": "cycle_id::text",
    "budget_id": "budget_id::text",
    "revision": "revision",
    "doing": "doing",
    "progress_at": "progress_at",
}
_TAKE = {
    "take_id": "id::text",
    "production_id": "production_id::text",
    "part": "part",
    "recipe": "recipe",
    "try_number": "try_number",
    "state": "state",
    "job_id": "job_id",
    "run_job_id": "run_job_id::text",
    "budget_id": "budget_id::text",
    "price_micros": "price_micros",
    "charged_micros": "charged_micros",
    "charge_is_estimate": "charge_is_estimate",
    "made_at": "made_at",
}
_CHANGE = {
    "production_id": "production_id::text",
    "revision": "revision",
    "changed_by": "changed_by",
    "changed_at": "changed_at",
}
_RENDER = {
    "render_id": "id::text",
    "production_id": "production_id::text",
    "revision": "revision",
    "file_sha256": "file_sha256",
    "made_at": "made_at",
}

_NOT_THERE = (psycopg.errors.ForeignKeyViolation, psycopg.errors.InvalidTextRepresentation)
_MUST_EXIST = "the workspace, program, cycle and budget of a video must exist"

_TRIES = 4
_GOING = ("queued", "running")  # states of a run's job
_REFERENCE_LIMIT = 255  # what the ledger has room for


def _selected(columns: Mapping[str, str]) -> str:
    return ", ".join([*(f"{column} AS {field}" for field, column in columns.items()), "document"])


# Which shots were given up, by run, stands beside what the video is. It is no part of that, so it is not read with it.
# So does the file of its preview. Writing what the video is forgets both.
_GIVEN_UP, _PREVIEW = "given_up", "preview"
_PRODUCTION_ROW = f"{_selected(_PRODUCTION)} - '{_GIVEN_UP}'::text - '{_PREVIEW}'::text AS document"
_TAKE_ROW = _selected(_TAKE)
_CHANGE_ROW, _RENDER_ROW = _selected(_CHANGE), _selected(_RENDER)


def _document(record: BaseModel, columns: Mapping[str, str]) -> Jsonb:
    return Jsonb(_storable(record.model_dump(mode="json", exclude=set(columns))))


def _readable(rows: Sequence[Row], read: Callable[[Row], T]) -> list[T]:
    """All that this version can read. One that it cannot hides nothing else."""
    found = []
    for row in rows:
        try:
            found.append(read(row))
        except (CannotRead, ValidationError) as error:
            logger.warning("Something that was saved cannot be read, so the library leaves it out (%s).", type(error).__name__)
    return found


def _source(document: Any) -> Source | None:
    return None if document is None else Source.model_validate(document)


def _storable(value: Any) -> Any:
    if isinstance(value, str):
        return storable(value)
    if isinstance(value, dict):
        return {_storable(key): _storable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_storable(item) for item in value]
    return value


def _read[Kind: BaseModel](kind: type[Kind], row: Row) -> Kind:
    columns = dict(row)
    return read_as(kind, cast(dict[str, Any], columns.pop("document")) | columns)


class _OneByOne(Postgres):
    """Runs each step in one transaction that sees what others wrote while it waited for a lock.

    Under a stricter level it would go on reading what was there before it waited, and two takes could both hold the
    last of the money. So the level is set here rather than left to the database's default.
    """

    def _connect(self) -> Conn:
        connection = super()._connect()
        connection.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
        return connection

    async def _run(self, work: Callable[[Conn], T]) -> T:
        """Run a step. One that ended a deadlock is run again from its start, since nothing of it was kept.

        These steps lock in one order. But the budgets, the jobs and the ledger are shared with the rest of the
        program, and a paid job must not be lost because something else took two of them the other way round.
        """
        for _ in range(_TRIES - 1):
            try:
                return await super()._run(work)
            except psycopg.errors.DeadlockDetected:
                continue
        return await super()._run(work)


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


class PostgresStudioStore(_OneByOne, TakeSteps):
    """`StudioStore` in PostgreSQL."""

    def __init__(self, database_url: str) -> None:
        super().__init__(database_url)
        self._undoing: set[asyncio.Task[None]] = set()

    # --- The production

    async def create(self, production: Production) -> Production:
        def work(connection: Conn) -> Production:
            try:
                connection.execute(
                    """
                    INSERT INTO base_productions (id, workspace_id, content_program_id, cycle_id, budget_id, document)
                    VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        production.production_id,
                        production.workspace_id,
                        production.content_program_id,
                        production.cycle_id,
                        production.budget_id,
                        _document(production, _PRODUCTION),
                    ),
                )
            except _NOT_THERE:
                raise ValueError(_MUST_EXIST) from None
            self._require_its_own(connection, production.production_id)
            return self._load(connection, production.production_id)

        return await self._run(work)

    @staticmethod
    def _load(connection: Conn, production_id: str, lock: str = "") -> Production:
        row = lookup(
            connection,
            production_id,
            f"SELECT {_PRODUCTION_ROW} FROM base_productions WHERE id = %s {lock}",
            (production_id,),
        ).fetchone()
        if row is None:
            raise NotFound(production_id)
        return _read(Production, row)

    @staticmethod
    def _require_its_own(connection: Conn, production_id: str) -> None:
        """Refuse a video whose program, cycle or budget belongs elsewhere, before anything is planned with it."""
        fits = connection.execute(
            """
            SELECT 1 FROM base_productions video
            JOIN content_programs program
              ON program.id = video.content_program_id AND program.workspace_id = video.workspace_id
            LEFT JOIN base_cycles cycle ON cycle.id = video.cycle_id
            LEFT JOIN budgets budget ON budget.id = video.budget_id
            WHERE video.id = %s
              AND (video.cycle_id IS NULL OR cycle.workspace_id = video.workspace_id)
              AND (video.budget_id IS NULL OR budget.workspace_id = video.workspace_id)
              AND (budget.content_program_id IS NULL OR budget.content_program_id = video.content_program_id)
            """,
            (production_id,),
        ).fetchone()
        if fits is None:
            raise ValueError("the program, cycle and budget of a video must be of its own workspace and program")

    @classmethod
    def _write(cls, connection: Conn, production: Production, revision: int) -> Production:
        try:
            row = connection.execute(
                f"""
                UPDATE base_productions SET document = %s, cycle_id = %s, budget_id = %s, revision = %s
                WHERE id = %s RETURNING {_PRODUCTION_ROW}
                """,
                (
                    _document(production, _PRODUCTION),
                    production.cycle_id,
                    production.budget_id,
                    revision,
                    production.production_id,
                ),
            ).fetchone()
        except _NOT_THERE:
            raise ValueError(_MUST_EXIST) from None
        cls._require_its_own(connection, production.production_id)
        return _read(Production, required(row))

    async def get(self, production_id: str) -> Production:
        return await self._run(lambda connection: self._load(connection, production_id))

    async def save(self, production: Production) -> Production:
        def work(connection: Conn) -> Production:
            stored = self._load(connection, production.production_id, "FOR UPDATE")
            if stored.revision != production.revision:
                raise Conflict(CHANGED_MEANWHILE)
            return self._write(connection, production, stored.revision + 1)

        return await self._run(work)

    async def progress(self, production_id: str, doing: str) -> None:
        def work(connection: Conn) -> None:
            written = lookup(
                connection,
                production_id,
                "UPDATE base_productions SET doing = %s, progress_at = clock_timestamp() WHERE id = %s",
                (_storable(doing), production_id),
            )
            if written.rowcount == 0:
                raise NotFound(production_id)

        await self._run(work)

    async def change(
        self, production_id: str, *, expected_revision: int, changes: Sequence[Change], changed_by: str
    ) -> Production:
        def work(connection: Conn) -> Production:
            production = self._load(connection, production_id, "FOR UPDATE")
            if production.revision != expected_revision:
                raise Conflict(CHANGED_MEANWHILE)
            made = make_changes(
                production,
                changes,
                self._takes(connection, production_id),
                lambda change: self._step_in(connection, change.take_id, settle_unknown(change), changed_by),
            )
            for change, after in zip(changes, made, strict=True):
                record = ChangeRecord(
                    production_id=production_id,
                    revision=after.revision,
                    change=change,
                    changed_by=changed_by,
                    changed_at=utcnow(),  # not kept: the database says when it was
                )
                connection.execute(
                    """
                    INSERT INTO base_production_changes (production_id, revision, changed_by, document)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (production_id, after.revision, _storable(changed_by), _document(record, _CHANGE)),
                )
            connection.execute("UPDATE base_productions SET doing = '' WHERE id = %s", (production_id,))
            return self._write(connection, made[-1], made[-1].revision)

        return await self._run(work)

    async def changes(self, production_id: str) -> tuple[ChangeRecord, ...]:
        def work(connection: Conn) -> tuple[ChangeRecord, ...]:
            self._load(connection, production_id)
            return self._changes(connection, production_id)

        return await self._run(work)

    @staticmethod
    def _changes(connection: Conn, production_id: str) -> tuple[ChangeRecord, ...]:
        rows = connection.execute(
            f"SELECT {_CHANGE_ROW} FROM base_production_changes WHERE production_id = %s ORDER BY revision",
            (production_id,),
        ).fetchall()
        return tuple(_read(ChangeRecord, row) for row in rows)

    # --- Takes

    @staticmethod
    def _takes(connection: Conn, production_id: str) -> tuple[Take, ...]:
        rows = connection.execute(
            f"SELECT {_TAKE_ROW} FROM base_takes WHERE production_id = %s ORDER BY made_at, id", (production_id,)
        ).fetchall()
        return tuple(_read(Take, row) for row in rows)

    async def takes(self, production_id: str) -> tuple[Take, ...]:
        def work(connection: Conn) -> tuple[Take, ...]:
            self._load(connection, production_id)
            return self._takes(connection, production_id)

        return await self._run(work)

    async def films(self, limit: int = 60) -> tuple[Take, ...]:
        def work(connection: Conn) -> tuple[Take, ...]:
            rows = connection.execute(
                f"""
                SELECT {_TAKE_ROW} FROM base_takes WHERE id IN (
                    SELECT DISTINCT ON (t.document->>'file_sha256') t.id FROM base_takes t
                    WHERE t.document->>'file_sha256' IS NOT NULL
                      AND jsonb_typeof(t.document->'source') = 'object'
                    ORDER BY t.document->>'file_sha256', t.made_at DESC
                )
                ORDER BY made_at DESC, id LIMIT %s
                """,
                (limit,),
            ).fetchall()
            return tuple(_read(Take, row) for row in rows)

        return await self._run(work)

    async def shelf(self) -> Shelf:
        def work(connection: Conn) -> Shelf:
            # Only what the library lists, since the rest of a take is long and there can be many.
            made = connection.execute(
                """
                SELECT id::text AS take_id, production_id::text, part, document->>'tool_id' AS tool_id,
                       document->>'tool_name' AS tool_name, document->>'file_sha256' AS file_sha256,
                       coalesce(document->'order'->>'wanted', document->'order'->>'mood', '') AS wanted,
                       nullif(document->'source', 'null'::jsonb) AS source, (document->>'seconds')::float8 AS seconds,
                       coalesce((document->>'start_seconds')::float8, 0) AS start_seconds, made_at
                FROM base_takes
                WHERE state = 'ready' AND document->>'file_sha256' IS NOT NULL
                  AND (part = %s OR starts_with(part, 'shot:'))
                """,
                (MUSIC,),
            ).fetchall()
            renders = connection.execute(
                f"SELECT {_RENDER_ROW} FROM base_renders ORDER BY made_at, id"
            ).fetchall()
            videos = connection.execute(
                f"SELECT {_PRODUCTION_ROW} FROM base_productions p WHERE EXISTS "
                "(SELECT 1 FROM base_renders r WHERE r.production_id = p.id)"
            ).fetchall()
            known = {video.production_id: video for video in _readable(videos, lambda row: _read(Production, row))}
            files = _readable(renders, lambda row: _read(Render, row))
            return Shelf(
                made=tuple(_readable(made, lambda row: Made(source=_source(row.pop("source")), **row))),
                renders=tuple((known[one.production_id], one) for one in files if one.production_id in known),
            )

        return await self._run(work)

    async def claim_take(
        self,
        production_id: str,
        part: str,
        recipe: str,
        *,
        try_number: int,
        card: ToolCard,
        order: Order,
        option: Option,
        run_job_id: str | None = None,
        most_micros: int | None = None,
        instead_of: str | None = None,
    ) -> tuple[Take, bool]:
        def work(connection: Conn) -> tuple[Take, bool]:
            # Shared, so that shots can be claimed side by side while a change of what is wanted has to wait.
            production = self._load(connection, production_id, "FOR SHARE")
            take = new_take(
                production,
                part,
                recipe,
                try_number=try_number,
                card=card,
                order=order,
                option=option,
                run_job_id=run_job_id,
                instead_of=instead_of,
                made_at=utcnow(),  # not kept: the database says when it was, so that takes keep their order
            )
            money = LedgerMoney(connection)
            if take.budget_id is not None:
                money.lock(take.budget_id)
            before = self._takes(connection, production_id) if take.paid and most_micros is not None else ()
            if take.run_job_id is not None and not take.paid:
                # What is paid for asks this together with its money. Shared, so that shots do not wait for each other.
                run = connection.execute(
                    "SELECT state FROM jobs WHERE id = %s FOR SHARE", (take.run_job_id,)
                ).fetchone()
                require_going(is_over=run is not None and run["state"] not in _GOING, is_dry=False)
            while True:
                row = self._insert_take(connection, take)
                if row is not None:
                    break
                other = self._other_take(connection, take)
                if other is not None:
                    return other, False
                # The one that was in the way ended between the two statements, and it was another try.
            take = _read(Take, row)
            if take.paid:
                require_nobody_missing(part, self._given_up(connection, production_id).get(str(run_job_id), ()))
                if most_micros is not None:
                    require_approved(take.price_micros, before, most_micros)
                money.hold(take, take.price_micros)
                self._tell_the_record(connection, take)
            return take, True

        claiming = asyncio.ensure_future(self._run(work))
        try:
            return await asyncio.shield(claiming)
        except asyncio.CancelledError:
            undoing = asyncio.create_task(self._undo(claiming))
            # Held on to, so that it goes on when the caller is stopped once more and no longer waits for it.
            self._undoing.add(undoing)
            undoing.add_done_callback(self._undoing.discard)
            await asyncio.shield(undoing)
            raise

    async def give_up(self, production_id: str, part: str, run_job_id: str) -> None:
        await self._note_given_up(production_id, run_job_id, lambda parts: parts | {part})

    async def made_after_all(self, production_id: str, part: str, run_job_id: str) -> None:
        await self._note_given_up(production_id, run_job_id, lambda parts: parts - {part})

    async def _note_given_up(
        self, production_id: str, run_job_id: str, change: Callable[[set[str]], set[str]]
    ) -> None:
        def work(connection: Conn) -> None:
            # A claim holds the same row while it looks, so each of the two sees the other or comes before it.
            self._load(connection, production_id, "FOR UPDATE")
            given_up = self._given_up(connection, production_id)
            given_up[run_job_id] = sorted(change(set(given_up.get(run_job_id, ()))))
            connection.execute(
                "UPDATE base_productions SET document = document || %s WHERE id = %s",
                (Jsonb({_GIVEN_UP: given_up}), production_id),
            )

        await self._run(work)

    async def given_up(self, production_id: str, run_job_id: str) -> frozenset[str]:
        def work(connection: Conn) -> frozenset[str]:
            self._load(connection, production_id)
            return frozenset(self._given_up(connection, production_id).get(run_job_id, ()))

        return await self._run(work)

    @staticmethod
    def _given_up(connection: Conn, production_id: str) -> dict[str, list[str]]:
        row = connection.execute(
            "SELECT document -> %s::text AS given_up FROM base_productions WHERE id = %s", (_GIVEN_UP, production_id)
        ).fetchone()
        return dict(required(row)["given_up"] or {})

    async def keep_preview(self, production_id: str, revision: int, file_sha256: str) -> None:
        def work(connection: Conn) -> None:
            lookup(
                connection,
                production_id,
                "UPDATE base_productions SET document = document || %s WHERE id = %s AND revision = %s",
                (Jsonb({_PREVIEW: file_sha256}), production_id, revision),
            )

        await self._run(work)

    async def preview(self, production_id: str) -> str | None:
        def work(connection: Conn) -> str | None:
            self._load(connection, production_id)
            row = connection.execute(
                "SELECT document ->> %s::text AS preview FROM base_productions WHERE id = %s", (_PREVIEW, production_id)
            ).fetchone()
            return cast(str | None, required(row)["preview"])

        return await self._run(work)

    async def _undo(self, claiming: asyncio.Future[tuple[Take, bool]]) -> None:
        """Give a claim back that nobody will hear about. The database finishes it even when its caller is stopped, and
        then its money would be held for a tool that is never started."""
        try:
            take, mine = await claiming
        except Exception:
            return  # nothing was claimed
        if mine:
            # If this process slept meanwhile, another worker may have begun it. Then it is that one's.
            with suppress(Conflict):
                await self.take_not_started(take.take_id, "It was stopped before it was started.")

    @staticmethod
    def _insert_take(connection: Conn, take: Take) -> Row | None:
        """Write a new take, or nothing when this try exists or another one is unfinished."""
        return connection.execute(
            f"""
            INSERT INTO base_takes (id, production_id, part, recipe, try_number, state, run_job_id, budget_id,
                                    price_micros, document)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT DO NOTHING RETURNING {_TAKE_ROW}
            """,
            (
                take.take_id,
                take.production_id,
                take.part,
                take.recipe,
                take.try_number,
                take.state,
                take.run_job_id,
                take.budget_id,
                take.price_micros,
                _document(take, _TAKE),
            ),
        ).fetchone()

    @staticmethod
    def _other_take(connection: Conn, take: Take) -> Take | None:
        """The take that is in the way of this one: the unfinished one, or the same try."""
        row = connection.execute(
            f"""
            SELECT {_TAKE_ROW} FROM base_takes
            WHERE production_id = %s AND part = %s AND recipe = %s
              AND (state IN ('starting', 'working', 'unknown') OR try_number = %s)
            ORDER BY state IN ('starting', 'working', 'unknown') DESC LIMIT 1
            """,
            (take.production_id, take.part, take.recipe, take.try_number),
        ).fetchone()
        return None if row is None else _read(Take, row)

    async def _step(self, take_id: str, step: Step) -> Take:
        return await self._run(lambda connection: self._step_in(connection, take_id, step))

    @staticmethod
    def _step_in(connection: Conn, take_id: str, step: Step, who: str = "studio") -> Take:
        money = LedgerMoney(connection)
        # A take never changes its budget, so it can be read before anything is locked.
        found = lookup(
            connection, take_id, "SELECT budget_id::text AS budget_id FROM base_takes WHERE id = %s", (take_id,)
        ).fetchone()
        if found is None:
            raise NotFound(take_id)
        if found["budget_id"] is not None:
            money.lock(found["budget_id"])
        row = connection.execute(f"SELECT {_TAKE_ROW} FROM base_takes WHERE id = %s FOR UPDATE", (take_id,)).fetchone()
        before = _read(Take, required(row))
        after = step(before, money)
        if after == before:
            return before
        row = connection.execute(
            f"""
            UPDATE base_takes SET state = %s, job_id = %s, charged_micros = %s, charge_is_estimate = %s, document = %s
            WHERE id = %s RETURNING {_TAKE_ROW}
            """,
            (
                after.state,
                after.job_id,
                after.charged_micros,
                after.charge_is_estimate,
                _document(after, _TAKE),
                take_id,
            ),
        ).fetchone()
        took = _read(Take, required(row))
        is_told = (after.state, after.charged_micros) != (before.state, before.charged_micros)
        if took.paid and is_told and took.state not in ("starting", "working"):
            PostgresStudioStore._tell_the_record(connection, took, who)
        return took

    @staticmethod
    def _tell_the_record(connection: Conn, take: Take, who: str = "studio") -> None:
        """Write the start of a paid take, or what came of it, into the record. It is the last thing in its step, since
        others who write for this workspace wait from here on."""
        row = connection.execute(
            "SELECT workspace_id::text AS workspace_id FROM base_productions WHERE id = %s", (take.production_id,)
        ).fetchone()
        told = of_take(take, who)
        note(connection, required(row)["workspace_id"], told)

    async def left_micros(self, production_id: str) -> int:
        def work(connection: Conn) -> int:
            budget_id = self._load(connection, production_id).budget_id
            return 0 if budget_id is None else LedgerMoney(connection).left(budget_id) or 0

        return await self._run(work)

    # --- Finished files

    async def add_render(
        self,
        production: Production,
        *,
        file_sha256: str,
        seconds: float,
        takes: Mapping[str, str],
        captions_sha256: str | None = None,
        credits: Sequence[str] = (),
    ) -> Render:
        render = Render(
            render_id=str(uuid4()),
            production_id=production.production_id,
            revision=production.revision,
            file_sha256=file_sha256,
            seconds=seconds,
            takes=dict(takes),
            captions_sha256=captions_sha256,
            credits=tuple(credits),
            made_at=utcnow(),  # not kept: the database says when it was
        )

        def work(connection: Conn) -> Render:
            self._load(connection, render.production_id)
            connection.execute(
                """
                INSERT INTO base_renders (id, production_id, revision, file_sha256, document)
                VALUES (%s, %s, %s, %s, %s) ON CONFLICT (production_id, revision, file_sha256) DO NOTHING
                """,
                (
                    render.render_id,
                    render.production_id,
                    render.revision,
                    render.file_sha256,
                    _document(render, _RENDER),
                ),
            )
            row = connection.execute(
                f"""
                SELECT {_RENDER_ROW} FROM base_renders WHERE production_id = %s AND revision = %s AND file_sha256 = %s
                """,
                (render.production_id, render.revision, render.file_sha256),
            ).fetchone()
            return _read(Render, required(row))

        return await self._run(work)

    async def render_checked(self, render_id: str, checks: Sequence[Check]) -> Render:
        def work(connection: Conn) -> Render:
            row = lookup(
                connection, render_id, f"SELECT {_RENDER_ROW} FROM base_renders WHERE id = %s FOR UPDATE", (render_id,)
            ).fetchone()
            if row is None:
                raise NotFound(render_id)
            render = _read(Render, row).model_copy(update={"checks": tuple(checks)})
            row = connection.execute(
                f"UPDATE base_renders SET document = %s WHERE id = %s RETURNING {_RENDER_ROW}",
                (_document(render, _RENDER), render_id),
            ).fetchone()
            return _read(Render, required(row))

        return await self._run(work)

    async def renders(self, production_id: str) -> tuple[Render, ...]:
        def work(connection: Conn) -> tuple[Render, ...]:
            self._load(connection, production_id)
            rows = connection.execute(
                f"SELECT {_RENDER_ROW} FROM base_renders WHERE production_id = %s ORDER BY made_at, id",
                (production_id,),
            ).fetchall()
            return tuple(_read(Render, row) for row in rows)

        return await self._run(work)


class PostgresRests(_OneByOne):
    """`ToolRests` that every worker shares. The rules are those of `InMemoryRests`."""

    def __init__(self, database_url: str, clock: Callable[[], datetime] = utcnow) -> None:
        super().__init__(database_url)
        self._clock = clock

    async def resting_until(self, tool_id: str) -> datetime | None:
        def work(connection: Conn) -> datetime | None:
            row = connection.execute(
                "SELECT resting_until, asked_until FROM base_tool_rests WHERE tool_id = %s", (tool_id,)
            ).fetchone()
            return None if row is None else self._until(row)

        return await self._run(work)

    def _until(self, row: Row) -> datetime | None:
        now = self._clock()
        both: tuple[datetime | None, ...] = (row["resting_until"], row["asked_until"])
        return max((until for until in both if until is not None and until > now), default=None)

    async def worked(self, tool_id: str) -> None:
        def work(connection: Conn) -> None:
            connection.execute(
                "UPDATE base_tool_rests SET failures = 0, resting_until = NULL WHERE tool_id = %s", (tool_id,)
            )

        await self._run(work)

    async def failed(self, tool_id: str, wait_seconds: float | None) -> None:
        def work(connection: Conn) -> None:
            connection.execute("INSERT INTO base_tool_rests (tool_id) VALUES (%s) ON CONFLICT DO NOTHING", (tool_id,))
            row = required(
                connection.execute(
                    """
                    SELECT failures, resting_until, asked_until FROM base_tool_rests WHERE tool_id = %s FOR UPDATE
                    """,
                    (tool_id,),
                ).fetchone()
            )
            now = self._clock()
            failures, resting, asked = row["failures"], row["resting_until"], row["asked_until"]
            if wait_seconds and not math.isnan(wait_seconds):
                until = now + timedelta(seconds=min(wait_seconds, _LONGEST_WAIT_SECONDS))
                asked = max(asked or until, until)
            if self._until(row) is None:
                # During a rest it says nothing new: it was started before the rest.
                failures += 1
                rest = rest_after(failures)
                resting = now + rest if rest else None
            connection.execute(
                "UPDATE base_tool_rests SET failures = %s, resting_until = %s, asked_until = %s WHERE tool_id = %s",
                (failures, resting, asked, tool_id),
            )

        await self._run(work)
