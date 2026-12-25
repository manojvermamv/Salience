"""What the owner allowed ahead of time, in PostgreSQL.

Every step here locks the goal first. So a permission is not used while its goal is being changed, and one that is taken
back is not used any more once `take_back` has returned. A send holds its goal too while it begins (see
`posting.postgres`), so taking back waits for it, or was there first and is seen.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime

import psycopg

from salience.base import going_out
from salience.base.contracts import Approval, Goal, GoalSpec, read_spec
from salience.base.permissions import (
    BY_PERMISSION,
    Ahead,
    Permission,
    PermittedGate,
    goal_digest,
    new_permission,
    of_permission,
    refusal,
    require_started,
)
from salience.base.postgres import PERMISSION_COLUMNS, read_permission
from salience.posting.ledger import Row
from salience.shared.clock import utcnow
from salience.shared.postgres import Conn, Postgres, lookup, uuid_or_none
from salience.shared.postgres_append import note
from salience.told import NotFound

def _lock_goal(connection: Conn, goal_id: str, *, to_allow: bool = False) -> GoalSpec:
    statement = "SELECT spec, stopped FROM base_goals WHERE id = %s FOR UPDATE"
    row = lookup(connection, goal_id, statement, (goal_id,)).fetchone()
    if row is None:
        raise NotFound(goal_id)
    if to_allow:
        require_started(Goal(goal_id, read_spec(row["spec"]), row["stopped"], 0))
    return read_spec(row["spec"])


def _terms_change(connection: Conn, permission: Permission) -> None:
    """An earlier yes to paying does not outlive a change of what is allowed ahead of time."""
    if permission.gate == "create":
        connection.execute("UPDATE base_goals SET terms = terms + 1 WHERE id = %s", (permission.goal_id,))


class PostgresPermissions(Postgres):
    def __init__(self, database_url: str, clock: Callable[[], datetime] = utcnow) -> None:
        super().__init__(database_url)
        self._clock = clock

    def _connect(self) -> Conn:
        connection = super()._connect()
        # What is read after waiting for the goal has to be as the last one left it.
        connection.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
        return connection

    async def give(
        self,
        *,
        goal_id: str,
        gate: PermittedGate,
        most_micros: int,
        uses: int,
        until: datetime,
        places: Sequence[str],
        goal_sha256: str,
        given_by: str,
    ) -> Permission:
        def work(connection: Conn) -> Permission:
            spec = _lock_goal(connection, goal_id, to_allow=True)
            given = new_permission(
                goal_id=goal_id,
                gate=gate,
                most_micros=most_micros,
                uses=uses,
                until=until,
                places=places,
                goal_sha256=goal_sha256,
                given_by=given_by,
                given_at=self._clock(),
            )
            connection.execute(
                "UPDATE base_permissions SET taken_back_at = %s WHERE goal_id = %s AND gate = %s AND taken_back_at IS NULL",
                (given.given_at, goal_id, gate),
            )
            connection.execute(
                """
                INSERT INTO base_permissions (id, goal_id, gate, most_micros, uses, until, places, goal_sha256, given_by,
                                              given_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    given.permission_id, goal_id, gate, most_micros, uses, given.until, list(given.places), goal_sha256,
                    given_by, given.given_at,
                ),
            )
            _terms_change(connection, given)
            note(connection, spec.workspace_id, of_permission(given, given_by))
            return given

        return await self._run(work)

    async def counted(self, permission_id: str, request_id: str) -> bool:
        return await self._run(lambda connection: self._counted(connection, permission_id, request_id))

    @staticmethod
    def _counted(connection: Conn, permission_id: str, request_id: str) -> bool:
        found = connection.execute(
            "SELECT 1 FROM base_permission_uses WHERE permission_id = %s AND request_id = %s",
            (uuid_or_none(permission_id), request_id),
        )
        return found.fetchone() is not None

    @staticmethod
    def _load(connection: Conn, permission_id: str) -> Permission | None:
        row = connection.execute(
            f"SELECT {PERMISSION_COLUMNS} FROM base_permissions p WHERE p.id = %s", (uuid_or_none(permission_id),)
        ).fetchone()
        return None if row is None else read_permission(row)

    def _locked(self, connection: Conn, permission_id: str) -> Permission | None:
        """The permission as it is once its goal is locked."""
        permission = self._load(connection, permission_id)
        if permission is None:
            return None
        _lock_goal(connection, permission.goal_id)
        return self._load(connection, permission_id)

    def _count(self, connection: Conn, permission: Permission, request_id: str) -> bool:
        if not permission.stands(self._clock()):
            return False
        if self._counted(connection, permission.permission_id, request_id):
            return True
        if permission.used >= permission.uses:
            return False
        connection.execute(
            "INSERT INTO base_permission_uses (permission_id, request_id) VALUES (%s, %s)",
            (permission.permission_id, request_id),
        )
        connection.execute("UPDATE base_permissions SET used = used + 1 WHERE id = %s", (permission.permission_id,))
        return True

    async def use(self, permission_id: str, request_id: str) -> bool:
        def work(connection: Conn) -> bool:
            permission = self._locked(connection, permission_id)
            return permission is not None and self._count(connection, permission, request_id)

        return await self._run(work)

    async def use_on(
        self, goal: Goal, gate: PermittedGate, request_id: str, *, price_micros: int, places: Sequence[str]
    ) -> Permission | str | None:
        def work(connection: Conn) -> Permission | str | None:
            spec = _lock_goal(connection, goal.goal_id)
            row = connection.execute(
                f"SELECT {PERMISSION_COLUMNS} FROM base_permissions p WHERE goal_id = %s AND gate = %s AND taken_back_at IS NULL",
                (goal.goal_id, gate),
            ).fetchone()
            if row is None:
                return None
            standing = read_permission(row)
            why_not = refusal(
                standing,
                gate=gate,
                price_micros=price_micros,
                places=places,
                goal_sha256=goal_digest(spec),
                now=self._clock(),
                counted=self._counted(connection, standing.permission_id, request_id),
            )
            if why_not is None and not self._count(connection, standing, request_id):
                why_not = "The time for which this was allowed is over."  # in this very moment
            return why_not or self._load(connection, standing.permission_id)

        return await self._run(work)

    async def behind(self, request_id: str) -> Permission | None:
        return await self._run(lambda connection: self._behind(connection, request_id))

    @staticmethod
    def _behind(connection: Conn, request_id: str) -> Permission | None:
        row = connection.execute(
            f"""
            SELECT {PERMISSION_COLUMNS} FROM base_permissions p JOIN base_permission_uses u ON u.permission_id = p.id
            WHERE u.request_id = %s ORDER BY p.given_at DESC LIMIT 1
            """,
            (request_id,),
        ).fetchone()
        return None if row is None else read_permission(row)

    async def take_back(self, permission_id: str, *, who: str = "owner") -> Permission:
        def work(connection: Conn) -> Permission:
            permission = self._locked(connection, permission_id)
            if permission is None:
                raise NotFound(permission_id)
            if permission.taken_back_at is None:
                connection.execute(
                    "UPDATE base_permissions SET taken_back_at = %s WHERE id = %s", (self._clock(), permission_id)
                )
            taken_back = self._load(connection, permission_id)
            assert taken_back is not None
            if permission.taken_back_at is None:
                _terms_change(connection, permission)
                spec = _lock_goal(connection, permission.goal_id)
                note(connection, spec.workspace_id, of_permission(taken_back, who))
            return taken_back

        return await self._run(work)

    async def of_goal(self, goal_id: str) -> list[Permission]:
        def work(connection: Conn) -> list[Permission]:
            rows = connection.execute(
                f"SELECT {PERMISSION_COLUMNS} FROM base_permissions p WHERE goal_id = %s ORDER BY given_at, id",
                (uuid_or_none(goal_id),),
            )
            return [read_permission(row) for row in rows]

        return await self._run(work)

    def allows(self, spec: GoalSpec, approval: Approval | None, row: Row) -> bool:
        """`going_out.allows` for the ledger, which asks it inside the step that begins a send, with the goal held. What
        was allowed ahead of time is read anew for it, on a connection of its own."""
        ahead = None
        if approval is not None and approval.decided_by == BY_PERMISSION:
            with self._connect() as connection:
                permission = self._behind(connection, approval.approval_id)
            if permission is not None:
                ahead = Ahead(permission, goal_digest(spec), self._clock())
        return going_out.allows(spec, approval, row, ahead)
