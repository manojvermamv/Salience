"""PostgreSQL implementations of the base store and the evidence port."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Literal, cast

import psycopg
from psycopg.types.json import Jsonb

from salience.base.contracts import (
    TERMINAL_STATES,
    Approval,
    ApprovalStatus,
    ApproverKind,
    Cycle,
    Event,
    Gate,
    Goal,
    GoalSpec,
    Mode,
    PastStart,
    Reviewer,
    Stage,
    is_agent,
    only_when_held,
    read_spec,
    stored_spec,
    subject_digest,
)
from salience.base.holds import LONGEST_WAIT
from salience.base.payloads import ClaimRecord, CycleData, Subject, is_about_posts, proof_of
from salience.base.permissions import Permission, of_permission
from salience.base.store import (
    MOVED_ON,
    ONLY_THEY_START,
    TIMETABLE_GOES_ON,
    TIMETABLE_PAUSED,
    CycleLimitReached,
    NewEvent,
    Notification,
    SeenCycle,
    TimetableChanges,
    changed_says,
    keeps_its_pause,
    look_at_who,
    ordered_says,
    with_a_timetable,
    with_timetable,
)
from salience.shared.postgres import Conn, Postgres, Row, lookup, required, utc, uuid_or_none
from salience.shared.postgres_append import note
from salience.shared.record import (
    Note,
    of_decision,
    of_goal_start,
    of_goal_stop,
    of_invitation,
    of_removal,
    of_timetable,
)
from salience.told import Conflict, NotAllowed, NotFound, Refused

BASE_APPROVAL_SCHEMA = "salience.base-approval.v1"
_BASE_ONLY = "request_context->>'schema_version' = %(schema)s"
_APPROVAL_COLUMNS = """
    id::text AS id, workspace_id::text AS workspace_id, status, request_context,
    decided_by, decided_at, decision_reason
"""
_CYCLE_COLUMNS = """
    id::text AS id, goal_id::text AS goal_id, state, stage, data, revision,
    pending_approval_id::text AS pending_approval_id, hold_cause, retry_at
"""
_REVIEWER = "name, may_spend, may_publish, created_at AS invited_at"
_GOAL_COLUMNS = "id::text AS id, spec, stopped, revision, next_start_at, timetable_paused_reason, last_starts, terms"


def _goal(row: dict[str, Any]) -> Goal:
    return Goal(
        goal_id=row["id"],
        spec=read_spec(row["spec"]),
        stopped=row["stopped"],
        revision=row["revision"],
        next_start_at=utc(row["next_start_at"]),
        timetable_paused_reason=row["timetable_paused_reason"],
        last_starts=tuple(
            PastStart(datetime.fromisoformat(one["due_at"]), one["result"], one["says"], one["cycle_id"])
            for one in row["last_starts"]
        ),
        terms=row["terms"],
    )


PERMISSION_COLUMNS = """
    p.id::text AS permission_id, p.goal_id::text AS goal_id, p.gate, p.most_micros, p.uses, p.used, p.until, p.places,
    p.goal_sha256, p.given_by, p.given_at, p.taken_back_at
"""


def read_permission(row: dict[str, Any]) -> Permission:
    times = {name: utc(row[name]) for name in ("until", "given_at", "taken_back_at")}
    return Permission(**{**row, **times, "places": tuple(row["places"])})


def _end_permissions(connection: Conn, goal: Goal, who: str) -> tuple[str, ...]:
    """End every permission of a goal that is being changed or stopped, in that transaction, and give the gates of
    those that were still of use. Only these are told. The others end too, since a request that they answered may not
    have begun yet. Call it last, since it writes into the record."""
    rows = connection.execute(
        f"""
        UPDATE base_permissions p SET taken_back_at = clock_timestamp() WHERE goal_id = %s AND taken_back_at IS NULL
        RETURNING {PERMISSION_COLUMNS}
        """,
        (goal.goal_id,),
    ).fetchall()
    ended = [one for one in map(read_permission, rows) if one.was_of_use()]
    for permission in ended:
        note(connection, goal.spec.workspace_id, of_permission(permission, who))
    return tuple(permission.gate for permission in ended)


def _cycle(row: dict[str, Any]) -> Cycle:
    return Cycle(
        cycle_id=row["id"],
        goal_id=row["goal_id"],
        state=row["state"],
        stage=row["stage"],
        data=row["data"],
        revision=row["revision"],
        pending_approval_id=row["pending_approval_id"],
        hold_cause=row["hold_cause"],
        retry_at=utc(row["retry_at"]),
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
        terms=base.get("terms"),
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
        next_try_at=utc(row["next_try_at"]),
    )


def _append_events(
    connection: Conn, workspace_id: str, cycle_id: str, events: Sequence[NewEvent]
) -> None:
    """Write down what happened. Call it last, since it writes into the record too."""
    if not events:
        return
    seq = required(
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
    for told in (told for new in events for told in new.recorded):
        note(connection, workspace_id, told)


def _new_cycle(
    connection: Conn, goal: Goal, events: Sequence[NewEvent], begin: tuple[Stage, CycleData] | None = None
) -> Cycle:
    stage, data = begin or ("research", {"attempts": {}})
    row = connection.execute(
        f"""
        INSERT INTO base_cycles (workspace_id, goal_id, state, stage, data)
        VALUES (%s, %s, 'running', %s, %s)
        RETURNING {_CYCLE_COLUMNS}
        """,
        (goal.spec.workspace_id, goal.goal_id, stage, Jsonb(data)),
    ).fetchone()
    cycle = _cycle(required(row))
    _append_events(connection, goal.spec.workspace_id, cycle.cycle_id, events)
    return cycle


class PostgresBaseStore(Postgres):
    async def create_goal(self, spec: GoalSpec, *, who: str | None = None) -> Goal:
        def work(connection: Conn) -> Goal:
            program = lookup(
                connection,
                spec.content_program_id,
                "SELECT 1 FROM content_programs WHERE id = %s AND workspace_id = %s",
                (spec.content_program_id, spec.workspace_id),
            ).fetchone()
            if program is None:
                raise Refused("workspace or program does not exist")
            try:
                row = connection.execute(
                    f"INSERT INTO base_goals (workspace_id, spec) VALUES (%s, %s) RETURNING {_GOAL_COLUMNS}",
                    (spec.workspace_id, Jsonb(stored_spec(spec))),
                ).fetchone()
            except psycopg.errors.ForeignKeyViolation:
                raise Refused("workspace or program does not exist") from None
            goal = _goal(required(row))
            if who is not None:
                note(connection, spec.workspace_id, ordered_says(goal, who))
            return goal

        return await self._run(work)

    @staticmethod
    def _load_goal(connection: Conn, goal_id: str, *, lock: bool = False) -> Row:
        row = lookup(
            connection,
            goal_id,
            f"SELECT {_GOAL_COLUMNS} FROM base_goals WHERE id = %s"
            + (" FOR UPDATE" if lock else ""),
            (goal_id,),
        ).fetchone()
        if row is None:
            raise NotFound(goal_id)
        return row

    async def get_goal(self, goal_id: str) -> Goal:
        return await self._run(lambda c: _goal(self._load_goal(c, goal_id)))

    async def list_goals(self, workspace_id: str) -> list[Goal]:
        workspace = uuid_or_none(workspace_id)
        if workspace is None:
            return []

        def work(connection: Conn) -> list[Goal]:
            rows = connection.execute(
                f"SELECT {_GOAL_COLUMNS} FROM base_goals "
                "WHERE workspace_id = %s ORDER BY created_at, id",
                (workspace,),
            ).fetchall()
            return [_goal(r) for r in rows]

        return await self._run(work)

    async def set_mode(self, goal_id: str, mode: Mode, overrides: dict[Gate, Literal["person"]]) -> Goal:
        return await self.set_fields(goal_id, {"mode": mode, "overrides": overrides})

    async def set_fields(self, goal_id: str, changes: Mapping[str, object], *, who: str = "owner") -> Goal:
        def work(connection: Conn) -> Goal:
            current = _goal(self._load_goal(connection, goal_id, lock=True))
            spec = current.spec.model_copy(update=changes)
            # Re-validate so that nothing invalid can slip in through the update.
            spec = read_spec(stored_spec(spec))
            row = connection.execute(
                f"""
                UPDATE base_goals SET spec = %s, revision = revision + 1, terms = terms + 1 WHERE id = %s
                RETURNING {_GOAL_COLUMNS}
                """,
                (Jsonb(stored_spec(spec)), goal_id),
            ).fetchone()
            # What was allowed ahead of time was allowed for the goal as it was.
            _end_permissions(connection, current, who)
            return _goal(required(row))

        return await self._run(work)

    async def stop_goal(self, goal_id: str, *, who: str = "owner") -> Goal:
        return await self._set_stopped(goal_id, True, who)

    async def reactivate_goal(self, goal_id: str, *, who: str = "owner") -> Goal:
        return await self._set_stopped(goal_id, False, who)

    async def _set_stopped(self, goal_id: str, stopped: bool, who: str = "owner") -> Goal:
        def work(connection: Conn) -> Goal:
            current = _goal(self._load_goal(connection, goal_id, lock=True))
            if current.stopped == stopped:
                return current
            if not stopped and is_agent(who):
                raise NotAllowed(ONLY_THEY_START)
            row = connection.execute(
                f"""
                UPDATE base_goals SET stopped = %s, next_start_at = NULL, revision = revision + 1, terms = terms + %s
                WHERE id = %s RETURNING {_GOAL_COLUMNS}
                """,
                (stopped, int(stopped), goal_id),
            ).fetchone()
            if stopped:
                note(connection, current.spec.workspace_id, of_goal_stop(goal_id, who))
                return replace(_goal(required(row)), ended_permissions=_end_permissions(connection, current, who))
            note(connection, current.spec.workspace_id, of_goal_start(goal_id, who))
            return _goal(required(row))

        return await self._run(work)

    async def set_timetable(self, goal_id: str, changes: TimetableChanges, *, who: str = "owner") -> Goal:
        def change(goal: Goal) -> tuple[GoalSpec, str | None, bool]:
            look_at_who(goal, who, changes)
            return with_timetable(goal.spec, changes), None, True

        return await self._change_timetable(goal_id, change, lambda goal: changed_says(goal, who))

    async def pause_timetable(self, goal_id: str, reason: str, *, who: str = "owner") -> Goal:
        def change(goal: Goal) -> tuple[GoalSpec, str | None, bool] | None:
            with_a_timetable(goal)
            return None if keeps_its_pause(goal, who) else (goal.spec, reason, False)

        return await self._change_timetable(goal_id, change, lambda _: of_timetable(goal_id, who, TIMETABLE_PAUSED))

    async def unpause_timetable(self, goal_id: str, *, who: str = "owner") -> Goal:
        def change(goal: Goal) -> tuple[GoalSpec, str | None, bool]:
            look_at_who(with_a_timetable(goal), who)
            return goal.spec, None, True

        return await self._change_timetable(goal_id, change, lambda _: of_timetable(goal_id, who, TIMETABLE_GOES_ON))

    async def _change_timetable(
        self,
        goal_id: str,
        change: Callable[[Goal], tuple[GoalSpec, str | None, bool] | None],
        told: Callable[[Goal], Note],
    ) -> Goal:
        """`change` gives the settings, why the timetable is paused, and whether counting its starts begins anew, or None
        when all stays as it is. `told` is what the record says of the goal as it is then."""

        def work(connection: Conn) -> Goal:
            current = _goal(self._load_goal(connection, goal_id, lock=True))
            changed = change(current)
            if changed is None:
                return current
            spec, reason, anew = changed
            row = connection.execute(
                f"""
                UPDATE base_goals SET spec = %s, timetable_paused_reason = %s, next_start_at = NULL,
                    last_starts = CASE WHEN %s THEN '[]'::jsonb ELSE last_starts END, revision = revision + 1
                WHERE id = %s RETURNING {_GOAL_COLUMNS}
                """,
                (Jsonb(stored_spec(spec)), reason, anew, goal_id),
            ).fetchone()
            goal = _goal(required(row))
            note(connection, goal.spec.workspace_id, told(goal))
            return goal

        return await self._run(work)

    async def create_cycle(
        self, goal_id: str, events: Sequence[NewEvent], *, begin: tuple[Stage, CycleData] | None = None
    ) -> Cycle:
        def work(connection: Conn) -> Cycle:
            goal = _goal(self._load_goal(connection, goal_id, lock=True))
            limit = goal.spec.max_cycles
            if limit is not None:
                counted = connection.execute(
                    "SELECT count(*) AS n FROM base_cycles WHERE goal_id = %s", (goal_id,)
                ).fetchone()
                if required(counted)["n"] >= limit:
                    raise CycleLimitReached()
            return _new_cycle(connection, goal, events, begin)

        return await self._run(work)

    async def get_cycle(self, cycle_id: str) -> Cycle:
        def work(connection: Conn) -> Cycle:
            row = lookup(
                connection, cycle_id, f"SELECT {_CYCLE_COLUMNS} FROM base_cycles WHERE id = %s", (cycle_id,)
            ).fetchone()
            if row is None:
                raise NotFound(cycle_id)
            return _cycle(row)

        return await self._run(work)

    async def save_cycle(self, cycle: Cycle, events: Sequence[NewEvent]) -> Cycle:
        cycle = only_when_held(cycle)

        def work(connection: Conn) -> Cycle:
            exists = lookup(
                connection, cycle.cycle_id, "SELECT 1 FROM base_cycles WHERE id = %s", (cycle.cycle_id,)
            ).fetchone()
            if exists is None:
                raise NotFound(cycle.cycle_id)
            row = connection.execute(
                f"""
                UPDATE base_cycles
                SET state = %s, stage = %s, data = %s, pending_approval_id = %s, hold_cause = %s, retry_at = %s,
                    revision = revision + 1
                WHERE id = %s AND revision = %s
                RETURNING {_CYCLE_COLUMNS}, workspace_id::text AS workspace_id
                """,
                (
                    cycle.state,
                    cycle.stage,
                    Jsonb(cycle.data),
                    cycle.pending_approval_id,
                    cycle.hold_cause,
                    cycle.retry_at,
                    cycle.cycle_id,
                    cycle.revision,
                ),
            ).fetchone()
            if row is None:
                raise Conflict(MOVED_ON)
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

    async def list_due_cycles(self, now: datetime) -> list[Cycle]:
        def work(connection: Conn) -> list[Cycle]:
            rows = connection.execute(
                f"SELECT {_CYCLE_COLUMNS} FROM base_cycles "
                "WHERE state = 'held' AND retry_at IS NOT NULL AND (retry_at <= %s OR retry_at > %s) "
                "ORDER BY retry_at, id",
                (now, now + timedelta(seconds=LONGEST_WAIT)),
            ).fetchall()
            return [_cycle(r) for r in rows]

        return await self._run(work)

    async def cycles_with_video(self, production_id: str) -> list[Cycle]:
        def work(connection: Conn) -> list[Cycle]:
            rows = connection.execute(
                f"SELECT {_CYCLE_COLUMNS} FROM base_cycles WHERE data->>'production_id' = %s ORDER BY created_at, id",
                (production_id,),
            ).fetchall()
            return [_cycle(row) for row in rows]

        return await self._run(work)

    async def list_cycles(self, goal_id: str) -> list[Cycle]:
        def work(connection: Conn) -> list[Cycle]:
            rows = lookup(
                connection,
                goal_id,
                f"SELECT {_CYCLE_COLUMNS} FROM base_cycles WHERE goal_id = %s ORDER BY created_at, id",
                (goal_id,),
            ).fetchall()
            return [_cycle(r) for r in rows]

        return await self._run(work)

    async def list_events(self, cycle_id: str) -> list[Event]:
        def work(connection: Conn) -> list[Event]:
            rows = lookup(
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

    async def see_cycles(self, finished: int) -> list[SeenCycle]:
        def work(connection: Conn) -> list[SeenCycle]:
            rows = connection.execute(
                f"""
                WITH shown AS (
                    (SELECT * FROM base_cycles WHERE NOT state = ANY(%(over)s))
                    UNION ALL
                    (SELECT * FROM base_cycles WHERE state = ANY(%(over)s) ORDER BY created_at DESC, id DESC LIMIT %(n)s)
                )
                SELECT {_CYCLE_COLUMNS}, created_at AS started_at, last.at AS moved_at, last.summary AS last_said
                FROM shown LEFT JOIN LATERAL (
                    SELECT e.created_at AS at, e.summary FROM base_cycle_events e WHERE e.cycle_id = shown.id
                    ORDER BY e.seq DESC LIMIT 1
                ) last ON true
                ORDER BY shown.created_at DESC, shown.id DESC
                """,
                {"over": sorted(TERMINAL_STATES), "n": finished},
            ).fetchall()
            goals = {
                row["id"]: _goal(row)
                for row in connection.execute(
                    f"SELECT {_GOAL_COLUMNS} FROM base_goals WHERE id = ANY(%s::uuid[])",
                    ([row["goal_id"] for row in rows],),
                )
            }
            return [
                SeenCycle(
                    _cycle(row), goals[row["goal_id"]], row["started_at"], row["moved_at"] or row["started_at"],
                    row["last_said"] or "",
                )
                for row in rows
            ]

        return await self._run(work)

    async def goals_with_timetable(self) -> list[Goal]:
        def work(connection: Conn) -> list[Goal]:
            rows = connection.execute(
                f"SELECT {_GOAL_COLUMNS} FROM base_goals WHERE spec->>'every' IS NOT NULL ORDER BY created_at, id"
            ).fetchall()
            return [_goal(row) for row in rows]

        return await self._run(work)

    async def workspaces_with_goals(self) -> list[str]:
        def work(connection: Conn) -> list[str]:
            rows = connection.execute("SELECT DISTINCT workspace_id::text AS id FROM base_goals ORDER BY 1").fetchall()
            return [str(row["id"]) for row in rows]

        return await self._run(work)

    async def workspaces_going_on(self) -> list[str]:
        def work(connection: Conn) -> list[str]:
            rows = connection.execute(
                """
                SELECT workspace_id::text AS id FROM base_goals WHERE NOT stopped
                UNION SELECT workspace_id::text FROM base_cycles WHERE NOT state = ANY(%s) ORDER BY 1
                """,
                (sorted(TERMINAL_STATES),),
            ).fetchall()
            return [str(row["id"]) for row in rows]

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
        # Only what the frozen publication code can read has its name.
        effect_type = "publication" if gate == "publish" and not is_about_posts(subject) else f"base.{gate}"

        def work(connection: Conn) -> Approval:
            row = connection.execute(
                f"""
                INSERT INTO approval_requests (workspace_id, effect_type, request_context, requested_by)
                VALUES (%s, %s, %s, 'base-orchestrator')
                RETURNING {_APPROVAL_COLUMNS}
                """,
                (workspace_id, effect_type, Jsonb(context)),
            ).fetchone()
            return _approval(required(row))

        return await self._run(work)

    @staticmethod
    def _load_approval(connection: Conn, approval_id: str) -> Approval:
        row = lookup(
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
            row = lookup(
                connection,
                approval_id,
                f"""
                UPDATE approval_requests
                SET status = %(status)s, decided_by = %(by)s, decided_at = clock_timestamp(),
                    decision_reason = %(reason)s, updated_at = clock_timestamp(),
                    -- What the goal was like when a yes to paying was given is kept with it. What the frozen publication
                    -- code reads stays as it is.
                    request_context = CASE WHEN effect_type NOT LIKE 'base.%%' THEN request_context ELSE jsonb_set(
                        request_context, '{{base,terms}}', COALESCE((
                            SELECT to_jsonb(g.terms) FROM base_cycles c JOIN base_goals g ON g.id = c.goal_id
                            WHERE c.id::text = request_context->'base'->>'cycle_id'
                        ), 'null'::jsonb)
                    ) END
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
                raise Conflict(f"This request is already {current.status}.")
            # Same connection and transaction as the status change: both commit or neither does.
            for claim_id in sorted(set(rejected_claim_ids)):
                connection.execute(
                    """
                    INSERT INTO base_claim_decisions (approval_id, claim_id, decision, decided_by, reason)
                    VALUES (%s, %s, 'rejected', %s, %s)
                    """,
                    (approval_id, claim_id, decided_by, reason),
                )
            answered = _approval(row)
            told = of_decision(
                approval_id=approval_id, cycle_id=answered.cycle_id, gate=answered.gate, status=status, by=decided_by,
                reason=reason, subject_sha256=answered.subject_sha256,
            )
            note(connection, answered.workspace_id, told)
            return answered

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

    async def who_turned_down(self, claim_ids: Sequence[str]) -> dict[str, str]:
        ids = [one for one in map(uuid_or_none, claim_ids) if one is not None]

        def work(connection: Conn) -> dict[str, str]:
            rows = connection.execute(
                """
                SELECT claim_id::text AS claim_id, decided_by FROM base_claim_decisions
                WHERE claim_id = ANY(%s::uuid[]) AND decision = 'rejected' ORDER BY decided_at
                """,
                (ids,),
            ).fetchall()
            return {row["claim_id"]: row["decided_by"] for row in rows}

        return await self._run(work)

    async def escalate_approval(self, approval_id: str) -> Approval:
        def work(connection: Conn) -> Approval:
            row = lookup(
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
                raise Conflict(f"This request is already {current.status}.")
            return _approval(row)

        return await self._run(work)

    async def list_due_approvals(self, now: datetime) -> list[Approval]:
        def work(connection: Conn) -> list[Approval]:
            rows = connection.execute(
                f"""
                SELECT {_APPROVAL_COLUMNS} FROM approval_requests
                WHERE {_BASE_ONLY} AND status = 'pending' AND (
                    (request_context->'base'->>'expires_at')::timestamptz <= %(now)s
                    -- Its cycle was forgotten when the database was taken back and forward again.
                    OR NOT EXISTS (
                        SELECT 1 FROM base_cycles c WHERE c.id::text = request_context->'base'->>'cycle_id'
                    )
                )
                ORDER BY created_at, id
                """,
                {"schema": BASE_APPROVAL_SCHEMA, "now": now},
            ).fetchall()
            return [_approval(r) for r in rows]

        return await self._run(work)

    async def was_recorded(self, workspace_id: str) -> bool:
        def work(connection: Conn) -> bool:
            # Only an answer from before the record has no `terms`.
            row = connection.execute(
                f"SELECT 1 FROM approval_requests WHERE workspace_id = %(workspace)s AND {_BASE_ONLY} "
                "AND request_context->'base' ? 'terms' LIMIT 1",
                {"workspace": uuid_or_none(workspace_id), "schema": BASE_APPROVAL_SCHEMA},
            ).fetchone()
            return row is not None

        return await self._run(work)

    async def add_member(
        self, name: str, token_sha256: str, *, may_spend: bool = False, may_publish: bool = False
    ) -> Reviewer:
        def work(connection: Conn) -> Reviewer:
            goal = connection.execute(
                "SELECT workspace_id::text AS workspace_id FROM base_goals ORDER BY created_at, id LIMIT 1"
            ).fetchone()
            if goal is None:
                raise Refused("create a goal first")
            try:
                row = connection.execute(
                    f"""
                    INSERT INTO base_members (workspace_id, name, token_sha256, may_spend, may_publish)
                    VALUES (%s, %s, %s, %s, %s) RETURNING {_REVIEWER}
                    """,
                    (goal["workspace_id"], name, token_sha256, may_spend, may_publish),
                ).fetchone()
            except psycopg.errors.UniqueViolation:
                raise Conflict(f"There is somebody called {name} already.") from None
            told = of_invitation(name, may_spend=may_spend, may_publish=may_publish)
            note(connection, goal["workspace_id"], told)
            return Reviewer(**required(row))

        return await self._run(work)

    async def find_member(self, token_sha256: str) -> Reviewer | None:
        def work(connection: Conn) -> Reviewer | None:
            row = connection.execute(
                f"SELECT {_REVIEWER} FROM base_members WHERE token_sha256 = %s", (token_sha256,)
            ).fetchone()
            return Reviewer(**row) if row else None

        return await self._run(work)

    async def list_members(self) -> list[Reviewer]:
        def work(connection: Conn) -> list[Reviewer]:
            rows = connection.execute(f"SELECT {_REVIEWER} FROM base_members ORDER BY created_at, id").fetchall()
            return [Reviewer(**row) for row in rows]

        return await self._run(work)

    async def remove_member(self, name: str) -> None:
        def work(connection: Conn) -> None:
            row = connection.execute(
                "DELETE FROM base_members WHERE name = %s RETURNING workspace_id::text AS workspace_id", (name,)
            ).fetchone()
            if row is None:
                raise NotFound(name)
            note(connection, row["workspace_id"], of_removal(name))

        await self._run(work)

    async def add_notification(self, workspace_id: str, kind: str, summary: str) -> None:
        def work(connection: Conn) -> None:
            connection.execute(
                "INSERT INTO base_notifications (workspace_id, cycle_id, kind, summary) VALUES (%s, NULL, %s, %s)",
                (workspace_id, kind, summary),
            )

        await self._run(work)

    async def told_since(self) -> datetime | None:
        def work(connection: Conn) -> datetime | None:
            row = connection.execute("SELECT min(created_at) AS first FROM base_notifications").fetchone()
            return utc(required(row)["first"])

        return await self._run(work)

    async def tell_once(self, workspace_id: str, kind: str, summary: str, since: datetime) -> bool:
        def work(connection: Conn) -> bool:
            connection.execute("SELECT pg_advisory_xact_lock(hashtext('salience told'), hashtext(%s))", (kind,))
            told = connection.execute(
                """
                INSERT INTO base_notifications (workspace_id, cycle_id, kind, summary) SELECT %(w)s, NULL, %(kind)s, %(says)s
                WHERE NOT EXISTS (SELECT 1 FROM base_notifications WHERE kind = %(kind)s AND created_at > %(since)s)
                RETURNING 1 AS one
                """,
                {"w": workspace_id, "kind": kind, "says": summary, "since": since},
            ).fetchone()
            return told is not None

        return await self._run(work)

    async def last_notification(self, kind: str) -> Notification | None:
        def work(connection: Conn) -> Notification | None:
            row = connection.execute(
                """
                SELECT id::text AS id, workspace_id::text AS workspace_id, cycle_id::text AS cycle_id,
                       kind, summary, detail, created_at, delivered_at, attempts, next_try_at
                FROM base_notifications WHERE kind = %s ORDER BY created_at DESC, id LIMIT 1
                """,
                (kind,),
            ).fetchone()
            return None if row is None else _notification(row)

        return await self._run(work)

    async def list_notifications(self, undelivered_only: bool = False) -> list[Notification]:
        def work(connection: Conn) -> list[Notification]:
            rows = connection.execute(
                """
                SELECT id::text AS id, workspace_id::text AS workspace_id, cycle_id::text AS cycle_id,
                       kind, summary, detail, created_at, delivered_at, attempts, next_try_at
                FROM base_notifications
                WHERE NOT %s OR delivered_at IS NULL
                ORDER BY created_at, id
                """,
                (undelivered_only,),
            ).fetchall()
            return [_notification(r) for r in rows]

        return await self._run(work)

    async def mark_notification(
        self, notification_id: str, *, delivered: bool, next_try_at: datetime | None = None
    ) -> None:
        def work(connection: Conn) -> None:
            row = lookup(
                connection,
                notification_id,
                """
                UPDATE base_notifications
                SET attempts = attempts + 1,
                    delivered_at = CASE WHEN %s THEN clock_timestamp() ELSE delivered_at END,
                    next_try_at = %s
                WHERE id = %s RETURNING 1
                """,
                (delivered, None if delivered else next_try_at, notification_id),
            ).fetchone()
            if row is None:
                raise NotFound(notification_id)

        await self._run(work)


def _hold_claims(connection: Conn, claim_ids: Sequence[str]) -> None:
    """Everybody who holds more than one claim takes them in this order, as the step that begins a send does, so that no
    two wait for each other in a circle."""
    connection.execute("SELECT 1 FROM claims WHERE id = ANY(%s::uuid[]) ORDER BY id FOR UPDATE", (list(claim_ids),))


class PostgresEvidence(Postgres):
    async def claims_for(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]
    ) -> list[ClaimRecord]:
        ids = [i for i in (uuid_or_none(i) for i in claim_ids) if i is not None]
        if not ids:
            return []

        def work(connection: Conn) -> list[ClaimRecord]:
            rows = connection.execute(
                """
                SELECT c.id::text AS claim_id, c.claim_text AS text, c.verification_status,
                       CASE WHEN c.verification_status = 'verified' THEN c.provenance->>'reviewed_by' END
                           AS reviewed_by,
                       c.provenance->'proof' AS proof,
                       count(e.id) FILTER (WHERE e.relation = 'supporting') AS supporting,
                       count(e.id) FILTER (WHERE e.relation = 'contradicting') AS contradicting
                FROM claims c
                -- A claim with a proof is the same claim in every run, and each run links the articles it read. Only
                -- the latest run's count, one for each independent source; an article read twice is not two.
                LEFT JOIN claim_evidence e ON e.claim_id = c.id AND (
                    c.provenance->'proof' IS NULL
                    OR c.provenance->'evidence_relations' @> jsonb_build_array(
                        jsonb_build_object('evidence_id', e.research_evidence_id::text, 'relation', e.relation)
                    )
                )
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
                    **proof_of(r["proof"]),
                )
                for r in rows
            ]

        return await self._run(work)

    async def stored_claims(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        return await self._run(lambda connection: self.stored_in(connection, workspace_id, content_program_id, claim_ids))

    @staticmethod
    def stored_in(
        connection: Conn, workspace_id: str, content_program_id: str, claim_ids: Sequence[str], lock: str = ""
    ) -> dict[str, dict[str, Any]]:
        ids = [one for one in map(uuid_or_none, claim_ids) if one is not None]
        rows = connection.execute(
            f"""
            SELECT id::text AS id, claim_text AS text, verification_status, provenance FROM claims
            WHERE workspace_id = %s AND content_program_id = %s AND id = ANY(%s::uuid[]) ORDER BY id{lock}
            """,
            (workspace_id, content_program_id, ids),
        ).fetchall()
        return {row["id"]: dict(row) for row in rows}

    async def verify_claims(
        self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str], reviewed_by: str
    ) -> int:
        if not claim_ids:
            return 0

        def work(connection: Conn) -> int:
            _hold_claims(connection, claim_ids)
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

    async def _set_status(
        self,
        workspace_id: str,
        content_program_id: str,
        claim_ids: Sequence[str],
        *,
        new: str,
        only_from: str | None,
    ) -> int:
        ids = [i for i in (uuid_or_none(i) for i in claim_ids) if i is not None]
        if not ids:
            return 0
        guard = "verification_status = %(only)s" if only_from else "verification_status <> %(new)s"

        def work(connection: Conn) -> int:
            try:
                _hold_claims(connection, ids)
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
