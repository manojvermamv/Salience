"""PostgreSQL implementation of the evidence port: the claims that the base checks."""

from collections.abc import Sequence
from typing import Any

import psycopg

from salience.base.payloads import ClaimRecord, proof_of
from salience.shared.postgres import Conn, Postgres, uuid_or_none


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
