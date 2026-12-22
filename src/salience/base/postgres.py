"""PostgreSQL implementations of the base store and the evidence port."""

import asyncio
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from salience.base.contracts import (
    Approval,
    ApprovalStatus,
    ApproverKind,
    Cycle,
    Event,
    Gate,
    Goal,
    GoalSpec,
    Mode,
    subject_digest,
)
from salience.base.payloads import ClaimRecord, ClaimView, Subject, VerifiedClaim
from salience.base.store import Conflict, CycleLimitReached, NewEvent, Notification, NotFound

T = TypeVar("T")
Row = dict[str, Any]
Conn = psycopg.Connection[Row]
Cur = psycopg.Cursor[Row]

BASE_APPROVAL_SCHEMA = "salience.base-approval.v1"
_BASE_ONLY = "request_context->>'schema_version' = %(schema)s"
_APPROVAL_COLUMNS = """
    id::text AS id, workspace_id::text AS workspace_id, status, request_context,
    decided_by, decided_at, decision_reason
"""
_CYCLE_COLUMNS = "id::text AS id, goal_id::text AS goal_id, state, stage, data, revision, pending_approval_id::text AS pending_approval_id"


def _required(row: Row | None) -> Row:
    """A row a statement is certain to return (INSERT/UPDATE ... RETURNING on a row just checked)."""
    if row is None:
        raise RuntimeError("expected a row from the database")
    return row


def _sync_url(database_url: str) -> str:
    return database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _lookup(connection: Conn, record_id: str, statement: str, values: Any) -> Cur:
    """Run an id lookup; an id PostgreSQL cannot read (a DataError) is simply not found."""
    try:
        return connection.execute(statement, values)
    except psycopg.errors.DataError:
        raise NotFound(record_id) from None


def _uuid_or_none(value: str) -> str | None:
    try:
        return str(UUID(value))
    except ValueError:
        return None


class _Postgres:
    def __init__(self, database_url: str) -> None:
        self._database_url = _sync_url(database_url)

    def _connect(self) -> Conn:
        return psycopg.connect(self._database_url, row_factory=dict_row)

    async def _run(self, work: Callable[[Conn], T]) -> T:
        def call() -> T:
            with self._connect() as connection:
                return work(connection)

        return await asyncio.to_thread(call)


def _goal(row: dict[str, Any]) -> Goal:
    return Goal(
        goal_id=row["id"],
        spec=GoalSpec.model_validate(row["spec"]),
        stopped=row["stopped"],
        revision=row["revision"],
    )


def _cycle(row: dict[str, Any]) -> Cycle:
    return Cycle(
        cycle_id=row["id"],
        goal_id=row["goal_id"],
        state=row["state"],
        stage=row["stage"],
        data=row["data"],
        revision=row["revision"],
        pending_approval_id=row["pending_approval_id"],
    )


def _approval(row: dict[str, Any]) -> Approval:
    context = dict(row["request_context"])
    context.pop("schema_version", None)
    base = context.pop("base")
    return Approval(
        approval_id=row["id"],
        workspace_id=row["workspace_id"],
        cycle_id=base["cycle_id"],
        gate=base["gate"],
        status=row["status"],
        approver_kind=base["approver_kind"],
        # What is left is the subject create_approval stored for this gate.
        subject=cast(Subject, context),
        subject_sha256=base["subject_sha256"],
        summary=base["summary"],
        expires_at=datetime.fromisoformat(base["expires_at"]),
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        reason=row["decision_reason"],
    )


def _notification(row: dict[str, Any]) -> Notification:
    return Notification(
        notification_id=row["id"],
        workspace_id=row["workspace_id"],
        cycle_id=row["cycle_id"],
        kind=row["kind"],
        summary=row["summary"],
        detail=row["detail"],
        created_at=row["created_at"],
        delivered_at=row["delivered_at"],
        attempts=row["attempts"],
    )


def _append_events(
    connection: Conn, workspace_id: str, cycle_id: str, events: Sequence[NewEvent]
) -> None:
    if not events:
        return
    seq = _required(
        connection.execute(
            "SELECT COALESCE(max(seq), 0) AS seq FROM base_cycle_events WHERE cycle_id = %s", (cycle_id,)
        ).fetchone()
    )["seq"]
    for new in events:
        seq += 1
        connection.execute(
            """
            INSERT INTO base_cycle_events (workspace_id, cycle_id, seq, kind, summary, detail)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (workspace_id, cycle_id, seq, new.kind, new.summary, Jsonb(new.detail)),
        )
        if new.notify:
            connection.execute(
                """
                INSERT INTO base_notifications (workspace_id, cycle_id, kind, summary, detail)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (workspace_id, cycle_id, new.kind, new.summary, Jsonb(new.detail)),
            )


class PostgresBaseStore(_Postgres):
    async def create_goal(self, spec: GoalSpec) -> Goal:
        def work(connection: Conn) -> Goal:
            program = _lookup(
                connection,
                spec.content_program_id,
                "SELECT 1 FROM content_programs WHERE id = %s AND workspace_id = %s",
                (spec.content_program_id, spec.workspace_id),
            ).fetchone()
            if program is None:
                raise ValueError("workspace or program does not exist")
            try:
                row = connection.execute(
                    """
                    INSERT INTO base_goals (workspace_id, spec) VALUES (%s, %s)
                    RETURNING id::text AS id, spec, stopped, revision
                    """,
                    (spec.workspace_id, Jsonb(spec.model_dump(mode="json"))),
                ).fetchone()
            except psycopg.errors.ForeignKeyViolation:
                raise ValueError("workspace or program does not exist") from None
            return _goal(_required(row))

        return await self._run(work)

    @staticmethod
    def _load_goal(connection: Conn, goal_id: str, *, lock: bool = False) -> Row:
        row = _lookup(
            connection,
            goal_id,
            "SELECT id::text AS id, spec, stopped, revision FROM base_goals WHERE id = %s"
            + (" FOR UPDATE" if lock else ""),
            (goal_id,),
        ).fetchone()
        if row is None:
            raise NotFound(goal_id)
        return row

    async def get_goal(self, goal_id: str) -> Goal:
        return await self._run(lambda c: _goal(self._load_goal(c, goal_id)))

    async def list_goals(self, workspace_id: str) -> list[Goal]:
        workspace = _uuid_or_none(workspace_id)
        if workspace is None:
            return []

        def work(connection: Conn) -> list[Goal]:
            rows = connection.execute(
                "SELECT id::text AS id, spec, stopped, revision FROM base_goals "
                "WHERE workspace_id = %s ORDER BY created_at, id",
                (workspace,),
            ).fetchall()
            return [_goal(r) for r in rows]

        return await self._run(work)

    async def set_mode(self, goal_id: str, mode: Mode, overrides: dict[Gate, Literal["person"]]) -> Goal:
        def work(connection: Conn) -> Goal:
            current = _goal(self._load_goal(connection, goal_id, lock=True))
            spec = current.spec.model_copy(update={"mode": mode, "overrides": overrides})
            # Re-validate so invalid overrides cannot slip in through the update.
            spec = GoalSpec.model_validate(spec.model_dump())
            row = connection.execute(
                """
                UPDATE base_goals SET spec = %s, revision = revision + 1 WHERE id = %s
                RETURNING id::text AS id, spec, stopped, revision
                """,
                (Jsonb(spec.model_dump(mode="json")), goal_id),
            ).fetchone()
            return _goal(_required(row))

        return await self._run(work)

    async def stop_goal(self, goal_id: str) -> Goal:
        return await self._set_stopped(goal_id, True)

    async def reactivate_goal(self, goal_id: str) -> Goal:
        return await self._set_stopped(goal_id, False)

    async def _set_stopped(self, goal_id: str, stopped: bool) -> Goal:
        def work(connection: Conn) -> Goal:
            current = _goal(self._load_goal(connection, goal_id, lock=True))
            if current.stopped == stopped:
                return current
            row = connection.execute(
                """
                UPDATE base_goals SET stopped = %s, revision = revision + 1 WHERE id = %s
                RETURNING id::text AS id, spec, stopped, revision
                """,
                (stopped, goal_id),
            ).fetchone()
            return _goal(_required(row))

        return await self._run(work)

    async def create_cycle(self, goal_id: str, events: Sequence[NewEvent]) -> Cycle:
        def work(connection: Conn) -> Cycle:
            goal = _goal(self._load_goal(connection, goal_id, lock=True))
            limit = goal.spec.max_cycles
            if limit is not None:
                counted = connection.execute(
                    "SELECT count(*) AS n FROM base_cycles WHERE goal_id = %s", (goal_id,)
                ).fetchone()
                if _required(counted)["n"] >= limit:
                    raise CycleLimitReached()
            row = connection.execute(
                f"""
                INSERT INTO base_cycles (workspace_id, goal_id, state, stage, data)
                VALUES (%s, %s, 'running', 'research', %s)
                RETURNING {_CYCLE_COLUMNS}
                """,
                (goal.spec.workspace_id, goal_id, Jsonb({"attempts": {}})),
            ).fetchone()
            cycle = _cycle(_required(row))
            _append_events(connection, goal.spec.workspace_id, cycle.cycle_id, events)
            return cycle

        return await self._run(work)

    async def get_cycle(self, cycle_id: str) -> Cycle:
        def work(connection: Conn) -> Cycle:
            row = _lookup(
                connection, cycle_id, f"SELECT {_CYCLE_COLUMNS} FROM base_cycles WHERE id = %s", (cycle_id,)
            ).fetchone()
            if row is None:
                raise NotFound(cycle_id)
            return _cycle(row)

        return await self._run(work)

    async def save_cycle(self, cycle: Cycle, events: Sequence[NewEvent]) -> Cycle:
        def work(connection: Conn) -> Cycle:
            exists = _lookup(
                connection, cycle.cycle_id, "SELECT 1 FROM base_cycles WHERE id = %s", (cycle.cycle_id,)
            ).fetchone()
            if exists is None:
                raise NotFound(cycle.cycle_id)
            row = connection.execute(
                f"""
                UPDATE base_cycles
                SET state = %s, stage = %s, data = %s, pending_approval_id = %s, revision = revision + 1
                WHERE id = %s AND revision = %s
                RETURNING {_CYCLE_COLUMNS}, workspace_id::text AS workspace_id
                """,
                (
                    cycle.state,
                    cycle.stage,
                    Jsonb(cycle.data),
                    cycle.pending_approval_id,
                    cycle.cycle_id,
                    cycle.revision,
                ),
            ).fetchone()
            if row is None:
                raise Conflict(f"cycle {cycle.cycle_id} changed since it was read")
            _append_events(connection, row["workspace_id"], cycle.cycle_id, events)
            return _cycle(row)

        return await self._run(work)

    async def list_active_cycles(self) -> list[Cycle]:
        def work(connection: Conn) -> list[Cycle]:
            rows = connection.execute(
                f"SELECT {_CYCLE_COLUMNS} FROM base_cycles "
                "WHERE state IN ('running', 'waiting') ORDER BY created_at, id"
            ).fetchall()
            return [_cycle(r) for r in rows]

        return await self._run(work)

    async def list_cycles(self, goal_id: str) -> list[Cycle]:
        def work(connection: Conn) -> list[Cycle]:
            rows = _lookup(
                connection,
                goal_id,
                f"SELECT {_CYCLE_COLUMNS} FROM base_cycles WHERE goal_id = %s ORDER BY created_at, id",
                (goal_id,),
            ).fetchall()
            return [_cycle(r) for r in rows]

        return await self._run(work)

    async def list_events(self, cycle_id: str) -> list[Event]:
        def work(connection: Conn) -> list[Event]:
            rows = _lookup(
                connection,
                cycle_id,
                """
                SELECT cycle_id::text AS cycle_id, seq, created_at, kind, summary, detail
                FROM base_cycle_events WHERE cycle_id = %s ORDER BY seq
                """,
                (cycle_id,),
            ).fetchall()
            return [
                Event(
                    cycle_id=r["cycle_id"],
                    seq=r["seq"],
                    at=r["created_at"],
                    kind=r["kind"],
                    summary=r["summary"],
                    detail=r["detail"],
                )
                for r in rows
            ]

        return await self._run(work)

    async def create_approval(
        self,
        *,
        workspace_id: str,
        cycle_id: str,
        gate: Gate,
        approver_kind: ApproverKind,
        subject: Subject,
        summary: str,
        expires_at: datetime,
    ) -> Approval:
        context: dict[str, Any] = {
            **subject,
            "schema_version": BASE_APPROVAL_SCHEMA,
            "base": {
                "cycle_id": cycle_id,
                "gate": gate,
                "approver_kind": approver_kind,
                "summary": summary,
                "subject_sha256": subject_digest(subject),
                "expires_at": expires_at.isoformat(),
            },
        }
        effect_type = "publication" if gate == "publish" else f"base.{gate}"

        def work(connection: Conn) -> Approval:
            row = connection.execute(
                f"""
                INSERT INTO approval_requests (workspace_id, effect_type, request_context, requested_by)
                VALUES (%s, %s, %s, 'base-orchestrator')
                RETURNING {_APPROVAL_COLUMNS}
                """,
                (workspace_id, effect_type, Jsonb(context)),
            ).fetchone()
            return _approval(_required(row))

        return await self._run(work)

    @staticmethod
    def _load_approval(connection: Conn, approval_id: str) -> Approval:
        row = _lookup(
            connection,
            approval_id,
            f"SELECT {_APPROVAL_COLUMNS} FROM approval_requests WHERE id = %(id)s AND {_BASE_ONLY}",
            {"id": approval_id, "schema": BASE_APPROVAL_SCHEMA},
        ).fetchone()
        if row is None:
            raise NotFound(approval_id)
        return _approval(row)

    async def get_approval(self, approval_id: str) -> Approval:
        return await self._run(lambda c: self._load_approval(c, approval_id))

    async def list_approvals(
        self, status: ApprovalStatus | None = None, *, cycle_id: str | None = None
    ) -> list[Approval]:
        def work(connection: Conn) -> list[Approval]:
            rows = connection.execute(
                f"""
                SELECT {_APPROVAL_COLUMNS} FROM approval_requests
                WHERE {_BASE_ONLY} AND (%(status)s::text IS NULL OR status = %(status)s)
                  AND (%(cycle)s::text IS NULL OR request_context->'base'->>'cycle_id' = %(cycle)s)
                ORDER BY created_at, id
                """,
                {"schema": BASE_APPROVAL_SCHEMA, "status": status, "cycle": cycle_id},
            ).fetchall()
            return [_approval(r) for r in rows]

        return await self._run(work)

    async def resolve_approval(
        self,
        approval_id: str,
        *,
        status: ApprovalStatus,
        decided_by: str,
        reason: str,
        rejected_claim_ids: Sequence[str] = (),
    ) -> Approval:
        def work(connection: Conn) -> Approval:
            row = _lookup(
                connection,
                approval_id,
                f"""
                UPDATE approval_requests
                SET status = %(status)s, decided_by = %(by)s, decided_at = clock_timestamp(),
                    decision_reason = %(reason)s, updated_at = clock_timestamp()
                WHERE id = %(id)s AND status = 'pending' AND {_BASE_ONLY}
                RETURNING {_APPROVAL_COLUMNS}
                """,
                {
                    "status": status,
                    "by": decided_by,
                    "reason": reason,
                    "id": approval_id,
                    "schema": BASE_APPROVAL_SCHEMA,
                },
            ).fetchone()
            if row is None:
                current = self._load_approval(connection, approval_id)
                raise Conflict(f"approval {approval_id} is already {current.status}")
            # Same connection and transaction as the status change: both commit or neither does.
            for claim_id in sorted(set(rejected_claim_ids)):
                connection.execute(
                    """
                    INSERT INTO base_claim_decisions (approval_id, claim_id, decision, decided_by, reason)
                    VALUES (%s, %s, 'rejected', %s, %s)
                    """,
                    (approval_id, claim_id, decided_by, reason),
                )
            return _approval(row)

        return await self._run(work)

    async def rejected_claim_ids(self, approval_id: str) -> list[str]:
        def work(connection: Conn) -> list[str]:
            try:
                rows = connection.execute(
                    "SELECT claim_id::text AS claim_id FROM base_claim_decisions "
                    "WHERE approval_id = %s AND decision = 'rejected'",
                    (approval_id,),
                ).fetchall()
            except psycopg.errors.DataError:
                return []
            return sorted(r["claim_id"] for r in rows)

        return await self._run(work)

    async def escalate_approval(self, approval_id: str) -> Approval:
        def work(connection: Conn) -> Approval:
            row = _lookup(
                connection,
                approval_id,
                f"""
                UPDATE approval_requests
                SET request_context = jsonb_set(request_context, '{{base,approver_kind}}', '"person"'),
                    updated_at = clock_timestamp()
                WHERE id = %(id)s AND status = 'pending' AND {_BASE_ONLY}
                RETURNING {_APPROVAL_COLUMNS}
                """,
                {"id": approval_id, "schema": BASE_APPROVAL_SCHEMA},
            ).fetchone()
            if row is None:
                current = self._load_approval(connection, approval_id)
                raise Conflict(f"approval {approval_id} is already {current.status}")
            return _approval(row)

        return await self._run(work)

    async def list_due_approvals(self, now: datetime) -> list[Approval]:
        def work(connection: Conn) -> list[Approval]:
            rows = connection.execute(
                f"""
                SELECT {_APPROVAL_COLUMNS} FROM approval_requests
                WHERE {_BASE_ONLY} AND status = 'pending'
                  AND (request_context->'base'->>'expires_at')::timestamptz <= %(now)s
                ORDER BY created_at, id
                """,
                {"schema": BASE_APPROVAL_SCHEMA, "now": now},
            ).fetchall()
            return [_approval(r) for r in rows]

        return await self._run(work)

    async def add_member(self, name: str, token_sha256: str) -> str:
        def work(connection: Conn) -> str:
            goal = connection.execute(
                "SELECT workspace_id::text AS workspace_id FROM base_goals ORDER BY created_at, id LIMIT 1"
            ).fetchone()
            if goal is None:
                raise ValueError("create a goal first")
            try:
                connection.execute(
                    "INSERT INTO base_members (workspace_id, name, token_sha256) VALUES (%s, %s, %s)",
                    (goal["workspace_id"], name, token_sha256),
                )
            except psycopg.errors.UniqueViolation:
                raise Conflict(f"member {name} already exists") from None
            return name

        return await self._run(work)

    async def find_member(self, token_sha256: str) -> str | None:
        def work(connection: Conn) -> str | None:
            row = connection.execute(
                "SELECT name FROM base_members WHERE token_sha256 = %s", (token_sha256,)
            ).fetchone()
            return row["name"] if row else None

        return await self._run(work)

    async def add_notification(self, workspace_id: str, kind: str, summary: str) -> None:
        def work(connection: Conn) -> None:
            connection.execute(
                "INSERT INTO base_notifications (workspace_id, cycle_id, kind, summary) VALUES (%s, NULL, %s, %s)",
                (workspace_id, kind, summary),
            )

        await self._run(work)

    async def list_notifications(self, undelivered_only: bool = False) -> list[Notification]:
        def work(connection: Conn) -> list[Notification]:
            rows = connection.execute(
                """
                SELECT id::text AS id, workspace_id::text AS workspace_id, cycle_id::text AS cycle_id,
                       kind, summary, detail, created_at, delivered_at, attempts
                FROM base_notifications
                WHERE NOT %s OR delivered_at IS NULL
                ORDER BY created_at, id
                """,
                (undelivered_only,),
            ).fetchall()
            return [_notification(r) for r in rows]

        return await self._run(work)

    async def mark_notification(self, notification_id: str, *, delivered: bool) -> None:
        def work(connection: Conn) -> None:
            row = _lookup(
                connection,
                notification_id,
                """
                UPDATE base_notifications
                SET attempts = attempts + 1,
                    delivered_at = CASE WHEN %s THEN clock_timestamp() ELSE delivered_at END
                WHERE id = %s RETURNING 1
                """,
                (delivered, notification_id),
            ).fetchone()
            if row is None:
                raise NotFound(notification_id)

        await self._run(work)


class PostgresEvidence(_Postgres):
    async def claims_for(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]
    ) -> list[ClaimRecord]:
        ids = [i for i in (_uuid_or_none(i) for i in claim_ids) if i is not None]
        if not ids:
            return []

        def work(connection: Conn) -> list[ClaimRecord]:
            rows = connection.execute(
                """
                SELECT c.id::text AS claim_id, c.claim_text AS text, c.verification_status,
                       CASE WHEN c.verification_status = 'verified' THEN c.provenance->>'reviewed_by' END
                           AS reviewed_by,
                       count(e.id) FILTER (WHERE e.relation = 'supporting') AS supporting,
                       count(e.id) FILTER (WHERE e.relation = 'contradicting') AS contradicting
                FROM claims c
                LEFT JOIN claim_evidence e ON e.claim_id = c.id
                WHERE c.workspace_id = %s AND c.content_program_id = %s AND c.id = ANY(%s::uuid[])
                GROUP BY c.id
                ORDER BY c.created_at, c.id
                """,
                (workspace_id, content_program_id, ids),
            ).fetchall()
            return [
                ClaimRecord(
                    claim_id=r["claim_id"],
                    text=r["text"],
                    verification_status=r["verification_status"],
                    reviewed_by=r["reviewed_by"],
                    supporting=r["supporting"],
                    contradicting=r["contradicting"],
                )
                for r in rows
            ]

        return await self._run(work)

    async def pending_claims(self, workspace_id: str, content_program_id: str) -> list[ClaimView]:
        def work(connection: Conn) -> list[ClaimView]:
            rows = connection.execute(
                """
                SELECT c.id::text AS claim_id, c.claim_text AS text,
                       count(e.id) FILTER (WHERE e.relation = 'supporting') AS supporting,
                       count(e.id) FILTER (WHERE e.relation = 'contradicting') AS contradicting
                FROM claims c
                LEFT JOIN claim_evidence e ON e.claim_id = c.id
                WHERE c.workspace_id = %s AND c.content_program_id = %s
                  AND c.verification_status = 'unverified'
                GROUP BY c.id, c.claim_text, c.created_at
                ORDER BY c.created_at, c.id
                """,
                (workspace_id, content_program_id),
            ).fetchall()
            return [
                ClaimView(
                    claim_id=r["claim_id"],
                    text=r["text"],
                    supporting=r["supporting"],
                    contradicting=r["contradicting"],
                )
                for r in rows
            ]

        return await self._run(work)

    async def verify_claims(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str], reviewed_by: str
    ) -> int:
        if not claim_ids:
            return 0

        def work(connection: Conn) -> int:
            cursor = connection.execute(
                """
                UPDATE claims
                SET confidence = CASE WHEN verification_status = 'unverified' THEN 0.8 ELSE confidence END,
                    verification_status = 'verified',
                    provenance = provenance || jsonb_build_object('reviewed_by', %s::text, 'reviewed_at', now()),
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ANY(%s::uuid[]) AND workspace_id = %s AND content_program_id = %s
                  AND verification_status IN ('unverified', 'verified')
                """,
                (reviewed_by, list(claim_ids), workspace_id, content_program_id),
            )
            return cursor.rowcount

        return await self._run(work)

    async def verified_claims(self, workspace_id: str, content_program_id: str) -> list[VerifiedClaim]:
        def work(connection: Conn) -> list[VerifiedClaim]:
            rows = connection.execute(
                """
                SELECT id::text AS claim_id, claim_text AS text, provenance->>'reviewed_by' AS reviewed_by
                FROM claims
                WHERE workspace_id = %s AND content_program_id = %s AND verification_status = 'verified'
                ORDER BY created_at, id
                """,
                (workspace_id, content_program_id),
            ).fetchall()
            return [
                VerifiedClaim(claim_id=r["claim_id"], text=r["text"], reviewed_by=r["reviewed_by"])
                for r in rows
            ]

        return await self._run(work)

    async def _set_status(
        self,
        workspace_id: str,
        content_program_id: str,
        claim_ids: Sequence[str],
        *,
        new: str,
        only_from: str | None,
    ) -> int:
        ids = [i for i in (_uuid_or_none(i) for i in claim_ids) if i is not None]
        if not ids:
            return 0
        guard = "verification_status = %(only)s" if only_from else "verification_status <> %(new)s"

        def work(connection: Conn) -> int:
            try:
                cursor = connection.execute(
                    f"""
                    UPDATE claims SET verification_status = %(new)s, updated_at = CURRENT_TIMESTAMP
                    WHERE workspace_id = %(ws)s AND content_program_id = %(prog)s
                      AND id = ANY(%(ids)s::uuid[]) AND {guard}
                    """,
                    {"new": new, "only": only_from, "ws": workspace_id, "prog": content_program_id, "ids": ids},
                )
            except psycopg.errors.DataError:
                return 0
            return cursor.rowcount

        return await self._run(work)

    async def reject_claims(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> int:
        return await self._set_status(workspace_id, content_program_id, claim_ids, new="rejected", only_from=None)

    async def unverify_claims(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> int:
        return await self._set_status(
            workspace_id, content_program_id, claim_ids, new="unverified", only_from="verified"
        )

    async def claim_counts(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]
    ) -> dict[str, tuple[int, int]]:
        ids = [i for i in (_uuid_or_none(i) for i in claim_ids) if i is not None]
        if not ids:
            return {}

        def work(connection: Conn) -> dict[str, tuple[int, int]]:
            rows = connection.execute(
                """
                SELECT c.id::text AS claim_id,
                       count(e.id) FILTER (WHERE e.relation = 'supporting') AS supporting,
                       count(e.id) FILTER (WHERE e.relation = 'contradicting') AS contradicting
                FROM claims c
                LEFT JOIN claim_evidence e ON e.claim_id = c.id
                WHERE c.workspace_id = %s AND c.content_program_id = %s AND c.id = ANY(%s::uuid[])
                GROUP BY c.id
                """,
                (workspace_id, content_program_id, ids),
            ).fetchall()
            return {r["claim_id"]: (r["supporting"], r["contradicting"]) for r in rows}

        return await self._run(work)

    async def any_rejected(self, workspace_id: str, content_program_id: str) -> bool:
        def work(connection: Conn) -> bool:
            row = connection.execute(
                "SELECT EXISTS (SELECT 1 FROM claims WHERE workspace_id = %s AND content_program_id = %s "
                "AND verification_status = 'rejected') AS found",
                (workspace_id, content_program_id),
            ).fetchone()
            return bool(row and row["found"])

        return await self._run(work)
