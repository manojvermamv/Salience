"""Idempotent canonical writes for the Phase 5-6 intelligence loop."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg

from salience.intelligence.claims import claim_source, joined_provenance
from salience.intelligence.contracts import (
    ClaimInput,
    ContentBriefInput,
    FetchInput,
    OpportunityInput,
    PackageEvaluationInput,
    PackageInput,
    SignalInput,
    SourceInput,
)
from salience.agents.contracts import AgentManifest


def _sure_row(cursor: psycopg.Cursor, what: str) -> tuple[Any, ...]:
    """The row of a query that always gives one."""
    row: tuple[Any, ...] | None = cursor.fetchone()
    if row is None:
        raise TypeError(f"The database gave no row for {what}.")
    return row


class IntelligenceRepository:
    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    async def program_name(self, program_id: str) -> str:
        return await asyncio.to_thread(self._program_name, program_id)

    def _program_name(self, program_id: str) -> str:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT name FROM content_programs WHERE id = %s", (program_id,))
            row = cursor.fetchone()
        return "" if row is None else str(row[0])

    async def record_source(
        self, *, workspace_id: str, program_id: str, source: SourceInput, trace_id: str
    ) -> str:
        return await self._thread(
            """
            INSERT INTO research_sources (
                workspace_id, content_program_id, source_key, version, connector, trust_level,
                configuration, network_scope, rate_limit, protocol_metadata
            ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb)
            ON CONFLICT (content_program_id, source_key, version)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (
                workspace_id,
                program_id,
                source.source_key,
                source.version,
                source.connector,
                source.trust_level,
                _json(source.configuration),
                _json(source.network_scope),
                _json(source.rate_limit),
                _json({**source.protocol_metadata, "trace_id": trace_id}),
            ),
        )

    async def record_fetch(
        self, *, workspace_id: str, program_id: str, fetch: FetchInput, trace_id: str
    ) -> str:
        return await self._thread(
            """
            INSERT INTO research_fetches (
                workspace_id, content_program_id, research_source_id, resource_identity,
                window_key, request_fingerprint, canonical_url, raw_content_hash, cursor_value,
                status, provenance, trace_id
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s
            )
            ON CONFLICT (research_source_id, resource_identity, window_key)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (
                workspace_id,
                program_id,
                fetch.source_id,
                fetch.resource_identity,
                fetch.window_key,
                fetch.request_fingerprint,
                fetch.canonical_url,
                fetch.raw_hash,
                fetch.cursor,
                fetch.status,
                _json(fetch.provenance),
                trace_id,
            ),
        )

    async def record_evidence(
        self,
        *,
        workspace_id: str,
        program_id: str,
        source_id: str,
        fetch_id: str,
        source_uri: str,
        content: dict[str, Any],
        content_hash: str,
        idempotency_key: str,
        trace_id: str,
        source_identity: str | None = None,
        fetched_at: datetime | None = None,
        published_at: datetime | None = None,
    ) -> str:
        return await self._thread(
            """
            INSERT INTO research_evidence (
                workspace_id, content_program_id, source_uri, fetched_at, content, trust_level,
                verification_status, provenance, research_source_id, research_fetch_id,
                source_trust, content_hash, idempotency_key, source_identity, published_at
            ) VALUES (
                %s, %s, %s, COALESCE(%s, CURRENT_TIMESTAMP), %s::jsonb, 'untrusted_external',
                'unverified', %s::jsonb, %s, %s, 'untrusted_external', %s, %s, %s, %s
            )
            ON CONFLICT (content_program_id, idempotency_key)
            DO UPDATE SET provenance = research_evidence.provenance
            RETURNING id::text
            """,
            (
                workspace_id,
                program_id,
                source_uri,
                fetched_at,
                _json(content),
                _json({"trace_id": trace_id, "source_uri": source_uri}),
                source_id,
                fetch_id,
                content_hash,
                idempotency_key,
                source_identity or source_uri,
                published_at,
            ),
        )

    async def record_signal(
        self, *, workspace_id: str, program_id: str, signal: SignalInput, trace_id: str
    ) -> str:
        return await self._thread(
            """
            INSERT INTO signals (
                workspace_id, content_program_id, fingerprint, topic, features,
                feature_availability, provenance, trace_id
            ) VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s)
            ON CONFLICT (content_program_id, fingerprint)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (
                workspace_id,
                program_id,
                signal.fingerprint,
                signal.topic,
                _json(signal.features),
                _json(signal.availability),
                _json(signal.provenance),
                trace_id,
            ),
        )

    async def link_signal_support(
        self, *, signal_id: str, evidence_id: str, fetch_id: str, source_id: str, trace_id: str
    ) -> str:
        return await self._thread(
            """
            INSERT INTO signal_support (
                signal_id, research_evidence_id, research_fetch_id, research_source_id, provenance, trace_id
            ) VALUES (%s, %s, %s, %s, %s::jsonb, %s)
            ON CONFLICT (signal_id, research_evidence_id, research_fetch_id)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (signal_id, evidence_id, fetch_id, source_id, _json({}), trace_id),
        )

    async def record_opportunity(
        self,
        *,
        workspace_id: str,
        program_id: str,
        opportunity: OpportunityInput,
        trace_id: str,
    ) -> str:
        return await self._thread(
            """
            INSERT INTO topic_opportunities (
                workspace_id, content_program_id, fingerprint, topic, status, score, base_score,
                semantic_adjustment, supporting_signal_ids, feature_availability, explanation, risks,
                provenance, trace_id
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s::jsonb, %s::jsonb, %s
            )
            ON CONFLICT (content_program_id, fingerprint)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (
                workspace_id,
                program_id,
                opportunity.fingerprint,
                opportunity.topic,
                opportunity.status,
                opportunity.score,
                opportunity.base_score if opportunity.base_score is not None else opportunity.score,
                opportunity.semantic_adjustment,
                _json(opportunity.signal_ids),
                _json(opportunity.availability),
                opportunity.explanation,
                _json(opportunity.risks),
                _json(opportunity.provenance),
                trace_id,
            ),
        )

    async def record_package(
        self,
        *,
        workspace_id: str,
        program_id: str,
        opportunity_id: str,
        package: PackageInput,
        trace_id: str,
    ) -> str:
        return await self._thread(
            """
            INSERT INTO strategic_packages (
                workspace_id, content_program_id, topic_opportunity_id, diversity_fingerprint,
                status, package, provenance, trace_id
            ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s)
            ON CONFLICT (topic_opportunity_id, diversity_fingerprint)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (
                workspace_id,
                program_id,
                opportunity_id,
                package.diversity_fingerprint,
                package.status,
                _json(package.content),
                _json(package.provenance),
                trace_id,
            ),
        )

    async def record_evaluation(
        self, *, package_id: str, evaluation: PackageEvaluationInput, trace_id: str
    ) -> str:
        return await self._thread(
            """
            INSERT INTO package_evaluations (
                strategic_package_id, evaluation_key, deterministic_score, semantic_score,
                status, reason, provenance, trace_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
            ON CONFLICT (strategic_package_id, evaluation_key)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (
                package_id,
                evaluation.evaluation_key,
                evaluation.score,
                evaluation.semantic_score,
                evaluation.status,
                evaluation.reason,
                _json(evaluation.provenance),
                trace_id,
            ),
        )

    async def select_package(
        self, *, package_id: str, reason: str, trace_id: str
    ) -> None:
        await self._thread_no_result(
            """
            UPDATE strategic_packages
            SET status = 'selected',
                provenance = provenance || %s::jsonb,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (_json({"selection_reason": reason, "selection_trace_id": trace_id}), package_id),
        )

    async def record_claim(
        self, *, workspace_id: str, program_id: str, claim: ClaimInput, trace_id: str
    ) -> str:
        return await self._thread(
            """
            INSERT INTO claims (
                workspace_id, content_program_id, fingerprint, claim_text, verification_status,
                confidence, provenance, trace_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
            ON CONFLICT (content_program_id, fingerprint)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (
                workspace_id,
                program_id,
                claim.fingerprint,
                claim.text,
                claim.verification_status,
                claim.confidence,
                _json(claim.provenance),
                trace_id,
            ),
        )

    async def claim_status(self, claim_id: str) -> tuple[str, float]:
        return await asyncio.to_thread(self._claim_status, claim_id)

    def _claim_status(self, claim_id: str) -> tuple[str, float]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT verification_status, confidence FROM claims WHERE id = %s",
                (claim_id,),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(claim_id)
            status, confidence = row
            return status, float(confidence)

    async def claim_turned_down(self, *, program_id: str, fingerprint: str) -> bool:
        """Whether a person turned down the program's claim with this fingerprint. Only a person's no is stored so."""
        return await asyncio.to_thread(self._claim_turned_down, program_id, fingerprint)

    def _claim_turned_down(self, program_id: str, fingerprint: str) -> bool:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM claims WHERE content_program_id = %s AND fingerprint = %s"
                " AND verification_status = 'rejected'",
                (program_id, fingerprint),
            )
            return cursor.fetchone() is not None

    async def turned_down_texts(self, program_id: str) -> list[str]:
        """The words of every claim of the program that a person turned down, in any of its cycles."""
        return await asyncio.to_thread(self._turned_down_texts, program_id)

    def _turned_down_texts(self, program_id: str) -> list[str]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT claim_text FROM claims WHERE content_program_id = %s AND verification_status = 'rejected'"
                " ORDER BY created_at, id",
                (program_id,),
            )
            return [text for (text,) in cursor.fetchall()]

    async def articles_to_compare(self, program_id: str) -> list[tuple[str, list[dict[str, str]]]]:
        """The words of every claim of the program that may still be used, with the articles that say something close to
        it and were never compared with it, as `publisher` and `address`."""
        return await asyncio.to_thread(self._articles_to_compare, program_id)

    def _articles_to_compare(self, program_id: str) -> list[tuple[str, list[dict[str, str]]]]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT claim_text, provenance->'proof'->'not_compared_with' FROM claims"
                " WHERE content_program_id = %s AND verification_status NOT IN ('rejected', 'contradicted')"
                " AND jsonb_array_length(COALESCE(provenance->'proof'->'not_compared_with', '[]')) > 0"
                " ORDER BY updated_at DESC, id",
                (program_id,),
            )
            return [(text, articles) for text, articles in cursor.fetchall()]

    async def article_origin(self, program_id: str, address: str) -> dict[str, str] | None:
        """Which source and fetch the program last got the article from, as an observation names them."""
        return await asyncio.to_thread(self._article_origin, program_id, address)

    def _article_origin(self, program_id: str, address: str) -> dict[str, str] | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT research_source_id, research_fetch_id FROM research_evidence"
                " WHERE content_program_id = %s AND source_uri = %s"
                " AND research_source_id IS NOT NULL AND research_fetch_id IS NOT NULL"
                " ORDER BY created_at DESC, id LIMIT 1",
                (program_id, address),
            )
            row = cursor.fetchone()
        return None if row is None else {"source_id": str(row[0]), "fetch_id": str(row[1])}

    async def record_proof(
        self, claim_id: str, provenance: dict[str, Any], compared_with: AbstractSet[str] = frozenset()
    ) -> tuple[str, dict[str, Any]]:
        """Replace what an earlier run found about the claim, which `record_claim` leaves as it is; the claim's status
        and what is stored now. Who checked the claim stays.

        Two cycles of a program can meet the same claim at once. So the stored proof is read with its row locked, and
        what it holds beside this run's stays (`joined_provenance`). A claim that a source contradicts keeps the proof
        of that, unless this run found a contradiction too.
        """
        return await asyncio.to_thread(self._record_proof, claim_id, provenance, compared_with)

    def _record_proof(
        self, claim_id: str, provenance: dict[str, Any], compared_with: AbstractSet[str]
    ) -> tuple[str, dict[str, Any]]:
        kinds = ("proof", "evidence_relations", "source_excerpts")
        found = {kind: provenance[kind] for kind in kinds if kind in provenance}
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT verification_status, provenance FROM claims WHERE id = %s FOR UPDATE", (claim_id,)
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(claim_id)
            status, stored = row
            if status == "contradicted" and found["proof"]["label"] != "disputed":
                return status, stored
            against = [
                relation["evidence_id"] for relation in stored.get("evidence_relations", [])
                if relation["relation"] == "contradicting"
            ]
            cursor.execute(
                "SELECT id::text, source_uri FROM research_evidence WHERE id = ANY(%s::uuid[])", (against,)
            )
            joined = joined_provenance(stored, found, compared_with, dict(cursor.fetchall()))
            cursor.execute(
                "UPDATE claims SET provenance = provenance || %s::jsonb, updated_at = CURRENT_TIMESTAMP WHERE id = %s",
                (_json(joined), claim_id),
            )
            return status, {**provenance, **joined}

    async def update_claim_status(self, claim_id: str, status: str, confidence: float) -> None:
        await self._thread_no_result(
            """
            UPDATE claims SET verification_status = %s, confidence = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s AND verification_status <> 'rejected'
              AND NOT (%s = 'verified' AND verification_status = 'contradicted')
            """,
            (status, confidence, claim_id, status),
        )

    async def link_claim_evidence(
        self, *, claim_id: str, evidence_id: str, relation: str, trace_id: str
    ) -> str:
        return await self._thread(
            """
            INSERT INTO claim_evidence (claim_id, research_evidence_id, relation, provenance, trace_id)
            VALUES (%s, %s, %s, %s::jsonb, %s)
            ON CONFLICT (claim_id, research_evidence_id, relation)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (claim_id, evidence_id, relation, _json({}), trace_id),
        )

    async def record_content_brief(
        self, *, workspace_id: str, program_id: str, brief: ContentBriefInput, trace_id: str
    ) -> str:
        return await self._thread(
            """
            INSERT INTO content_brief_versions (
                workspace_id, content_program_id, brief_key, version, topic_opportunity_id,
                strategic_package_id, strategy_version_id, content, claim_ids, provenance, trace_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s)
            ON CONFLICT (content_program_id, brief_key, version)
            DO UPDATE SET updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (
                workspace_id,
                program_id,
                brief.brief_key,
                brief.version,
                brief.opportunity_id,
                brief.package_id,
                brief.strategy_version_id,
                _json(brief.content),
                _json(brief.claim_ids),
                _json(brief.provenance),
                trace_id,
            ),
        )

    async def record_queue_entry(
        self,
        *,
        workspace_id: str,
        program_id: str,
        opportunity_id: str,
        strategy_version_id: str,
        priority: int,
        trace_id: str,
    ) -> str:
        return await self._thread(
            """
            INSERT INTO content_queue_entries (
                workspace_id, content_program_id, topic_opportunity_id, strategy_version_id,
                priority, status, provenance
            ) VALUES (%s, %s, %s, %s, %s, 'queued', %s::jsonb)
            ON CONFLICT (content_program_id, topic_opportunity_id)
            DO UPDATE SET
                priority = EXCLUDED.priority,
                strategy_version_id = EXCLUDED.strategy_version_id,
                updated_at = CURRENT_TIMESTAMP
            RETURNING id::text
            """,
            (
                workspace_id,
                program_id,
                opportunity_id,
                strategy_version_id,
                priority,
                _json({"trace_id": trace_id}),
            ),
        )

    async def record_strategy(
        self,
        *,
        workspace_id: str,
        program_id: str,
        strategy: dict[str, Any],
        evidence_ids: list[str],
        idempotency_key: str,
        trace_id: str,
    ) -> str:
        return await self._thread(
            """
            WITH next_version AS (
                SELECT COALESCE(MAX(version), 0) + 1 AS version
                FROM strategy_versions WHERE content_program_id = %s
            )
            INSERT INTO strategy_versions (
                workspace_id, content_program_id, version, status, strategy, assumptions,
                evidence_ids, provenance, idempotency_key
            ) SELECT %s, %s, next_version.version, 'provisional', %s::jsonb, %s::jsonb,
                     %s::jsonb, %s::jsonb, %s
            FROM next_version
            ON CONFLICT (content_program_id, idempotency_key)
            DO UPDATE SET provenance = strategy_versions.provenance
            RETURNING id::text
            """,
            (
                program_id,
                workspace_id,
                program_id,
                _json(strategy),
                _json(strategy.get("assumptions", [])),
                _json(evidence_ids),
                _json({"trace_id": trace_id, "idempotency_key": idempotency_key}),
                idempotency_key,
            ),
        )

    async def record_agent_run(
        self,
        *,
        run_id: str,
        workspace_id: str,
        program_id: str,
        job_id: str,
        manifest: AgentManifest,
        input_payload: dict[str, Any],
        output_payload: dict[str, Any],
        trace_id: str,
        span_id: str,
        parent_run_id: str | None = None,
    ) -> str:
        return await asyncio.to_thread(
            self._record_agent_run,
            run_id,
            workspace_id,
            program_id,
            job_id,
            manifest,
            input_payload,
            output_payload,
            trace_id,
            span_id,
            parent_run_id,
        )

    async def record_delegation(
        self, *, parent_run_id: str, child_run_id: str, trace_id: str
    ) -> None:
        await self._thread_no_result(
            """
            INSERT INTO agent_delegations (
                parent_agent_run_id, child_agent_run_id, delegated_scopes, delegated_authority
            ) VALUES (%s, %s, '[]'::jsonb, %s::jsonb)
            ON CONFLICT (parent_agent_run_id, child_agent_run_id) DO NOTHING
            """,
            (parent_run_id, child_run_id, _json({"trace_id": trace_id})),
        )

    async def count_fetches_for_job(self, job_id: str) -> int:
        return await asyncio.to_thread(self._count_fetches_for_job, job_id)

    async def opportunity_details(
        self, *, opportunity_id: str, program_id: str
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._opportunity_details, opportunity_id, program_id
        )

    async def brief_details(self, brief_id: str) -> dict[str, Any] | None:
        return await asyncio.to_thread(self._brief_details, brief_id)

    async def content_brief_record(self, brief_id: str) -> dict[str, Any] | None:
        """The brief row with what it was assembled from: scope, opportunity, package, strategy, content."""
        return await asyncio.to_thread(self._content_brief_record, brief_id)

    async def package_details(self, *, package_id: str, program_id: str) -> dict[str, Any] | None:
        """The package's id and diversity fingerprint when it belongs to the program; None otherwise.

        Only the fingerprint and the program scope are read: a checked brief takes the package content from the
        research run's first brief.
        """
        return await asyncio.to_thread(self._package_details, package_id, program_id)

    async def claims_by_ids(
        self, *, workspace_id: str, program_id: str, claim_ids: list[str]
    ) -> list[dict[str, Any]]:
        """The listed claims that belong to this program, with their current status."""
        if not claim_ids:
            return []
        return await asyncio.to_thread(self._claims_by_ids, workspace_id, program_id, claim_ids)

    async def exact_content_brief(
        self, *, brief_id: str, workspace_id: str, program_id: str
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._exact_content_brief, brief_id, workspace_id, program_id
        )

    async def evidence_ids_for_signals(
        self, *, workspace_id: str, program_id: str, signal_ids: list[str],
    ) -> set[str]:
        return await asyncio.to_thread(
            self._evidence_ids_for_signals, workspace_id, program_id, signal_ids,
        )

    async def lineage_for_brief(self, brief_id: str) -> dict[str, object]:
        return await asyncio.to_thread(self._lineage_for_brief, brief_id)

    async def _thread(self, statement: str, values: tuple[Any, ...]) -> str:
        return await asyncio.to_thread(self._returning_id, statement, values)

    async def _thread_no_result(self, statement: str, values: tuple[Any, ...]) -> None:
        await asyncio.to_thread(self._execute, statement, values)

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(
            self._database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        )

    def _returning_id(self, statement: str, values: tuple[Any, ...]) -> str:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(statement, values)
            row_id: str = _sure_row(cursor, "the saved record")[0]
            return row_id

    def _execute(self, statement: str, values: tuple[Any, ...]) -> None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(statement, values)

    def _record_agent_run(
        self,
        run_id: str,
        workspace_id: str,
        program_id: str,
        job_id: str,
        manifest: AgentManifest,
        input_payload: dict[str, Any],
        output_payload: dict[str, Any],
        trace_id: str,
        span_id: str,
        parent_run_id: str | None,
    ) -> str:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO agent_versions (
                    agent_id, version, input_schema, output_schema, tool_scopes, memory_scopes,
                    effect_classification, supports_sync, supports_async, timeout_seconds,
                    protocol_compatibility, trust_classification, delegated_authority_scopes
                ) VALUES (
                    %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb,
                    %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb
                )
                ON CONFLICT (agent_id, version)
                DO UPDATE SET status = 'enabled'
                RETURNING id
                """,
                (
                    manifest.agent_id,
                    manifest.version,
                    _json(manifest.input_schema),
                    _json(manifest.output_schema),
                    _json(manifest.tool_scopes),
                    _json(manifest.memory_scopes),
                    manifest.effect_classification,
                    manifest.supports_sync,
                    manifest.supports_async,
                    manifest.timeout_seconds,
                    _json(manifest.protocol_compatibility),
                    manifest.trust_classification,
                    _json(manifest.delegated_authority_scopes),
                ),
            )
            agent_version_id = _sure_row(cursor, "the saved agent version")[0]
            cursor.execute(
                """
                INSERT INTO agent_runs (
                    id, workspace_id, content_program_id, agent_version_id, job_id,
                    parent_agent_run_id, state, input_payload, output_payload, runtime_mapping,
                    trace_id, span_id, started_at, finished_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, 'succeeded', %s::jsonb, %s::jsonb, %s::jsonb,
                    %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                ON CONFLICT (id) DO UPDATE SET
                    output_payload = EXCLUDED.output_payload,
                    finished_at = CURRENT_TIMESTAMP
                RETURNING id::text
                """,
                (
                    UUID(run_id),
                    UUID(workspace_id),
                    UUID(program_id),
                    agent_version_id,
                    UUID(job_id),
                    UUID(parent_run_id) if parent_run_id else None,
                    _json(input_payload),
                    _json(output_payload),
                    _json({"runtime": "native"}),
                    trace_id,
                    span_id,
                ),
            )
            saved_run_id: str = _sure_row(cursor, "the saved agent run")[0]
            return saved_run_id

    def _count_fetches_for_job(self, job_id: str) -> int:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*)
                FROM research_fetches research_fetch
                JOIN jobs job ON job.content_program_id = research_fetch.content_program_id
                WHERE job.id = %s
                """,
                (job_id,),
            )
            fetches: int = _sure_row(cursor, "the number of fetches")[0]
            return fetches

    def _opportunity_details(
        self, opportunity_id: str, program_id: str
    ) -> dict[str, Any]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT opportunity.id::text, opportunity.topic, opportunity.score,
                       opportunity.fingerprint, opportunity.supporting_signal_ids,
                       program.workspace_id::text, program.niche
                FROM topic_opportunities opportunity
                JOIN content_programs program ON program.id = opportunity.content_program_id
                WHERE opportunity.id = %s AND opportunity.content_program_id = %s
                  AND opportunity.workspace_id = program.workspace_id
                """,
                (opportunity_id, program_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(opportunity_id)
            keys = (
                "id",
                "topic",
                "score",
                "fingerprint",
                "signal_ids",
                "workspace_id",
                "niche",
            )
            details = dict(zip(keys, row, strict=True))
            # NUMERIC is returned as Decimal by psycopg. Opportunity scores
            # are typed floats; activity payloads must remain JSON encodable.
            details["score"] = float(details["score"])
            return details

    def _brief_details(self, brief_id: str) -> dict[str, Any] | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id::text, content_program_id::text, topic_opportunity_id::text,
                       strategic_package_id::text, content, claim_ids
                FROM content_brief_versions WHERE id = %s
                """,
                (brief_id,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            keys = (
                "brief_id",
                "content_program_id",
                "opportunity_id",
                "package_id",
                "content",
                "claim_ids",
            )
            return dict(zip(keys, row, strict=True))

    def _content_brief_record(self, brief_id: str) -> dict[str, Any] | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id::text, workspace_id::text, content_program_id::text,
                       topic_opportunity_id::text, strategic_package_id::text,
                       strategy_version_id::text, content, trace_id
                FROM content_brief_versions WHERE id = %s
                """,
                (brief_id,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            keys = (
                "brief_id",
                "workspace_id",
                "content_program_id",
                "opportunity_id",
                "package_id",
                "strategy_version_id",
                "content",
                "trace_id",
            )
            return dict(zip(keys, row, strict=True))

    def _package_details(self, package_id: str, program_id: str) -> dict[str, Any] | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id::text, diversity_fingerprint
                FROM strategic_packages WHERE id = %s AND content_program_id = %s
                """,
                (package_id, program_id),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return dict(zip(("id", "diversity_fingerprint"), row, strict=True))

    def _claims_by_ids(
        self, workspace_id: str, program_id: str, claim_ids: list[str]
    ) -> list[dict[str, Any]]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id::text, fingerprint, claim_text, verification_status, confidence, provenance
                FROM claims
                WHERE id = ANY(%s::uuid[]) AND workspace_id = %s AND content_program_id = %s
                """,
                (claim_ids, workspace_id, program_id),
            )
            keys = ("id", "fingerprint", "text", "verification_status", "confidence", "provenance")
            claims = [dict(zip(keys, row, strict=True)) for row in cursor.fetchall()]
        for claim in claims:
            # NUMERIC is returned as Decimal by psycopg; claim confidence is a float.
            claim["confidence"] = float(claim["confidence"])
        return claims

    def _exact_content_brief(
        self, brief_id: str, workspace_id: str, program_id: str
    ) -> dict[str, Any]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id::text, workspace_id::text, content_program_id::text, brief_key,
                       version, content, claim_ids, provenance, trace_id, span_id
                FROM content_brief_versions
                WHERE id = %s AND workspace_id = %s AND content_program_id = %s
                """,
                (brief_id, workspace_id, program_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError("content brief is outside the requested workspace/program")
            brief = dict(
                zip(
                    (
                        "brief_id",
                        "workspace_id",
                        "content_program_id",
                        "brief_key",
                        "version",
                        "content",
                        "claim_ids",
                        "provenance",
                        "trace_id",
                        "span_id",
                    ),
                    row,
                    strict=True,
                )
            )
            cursor.execute(
                """SELECT DISTINCT research_evidence_id::text FROM claim_evidence
                   WHERE claim_id = ANY(%s::uuid[]) ORDER BY research_evidence_id::text""",
                (brief["claim_ids"],),
            )
            brief["evidence_ids"] = [evidence_row[0] for evidence_row in cursor.fetchall()]
            cursor.execute(
                """
                SELECT c.id::text, c.claim_text, array_agg(DISTINCT e.id::text ORDER BY e.id::text), c.provenance
                FROM claims c JOIN claim_evidence link ON link.claim_id = c.id
                JOIN research_evidence e ON e.id = link.research_evidence_id
                WHERE c.id = ANY(%s::uuid[]) AND c.workspace_id = %s
                  AND c.content_program_id = %s AND c.verification_status = 'verified'
                  AND e.workspace_id = c.workspace_id AND e.content_program_id = c.content_program_id
                  AND link.relation = 'supporting'
                  AND (e.expires_at IS NULL OR e.expires_at > CURRENT_TIMESTAMP)
                GROUP BY c.id, c.claim_text
                ORDER BY c.id
                """,
                (brief["claim_ids"], workspace_id, program_id),
            )
            intent = brief["content"].get("video_intent") or {}
            language = intent.get("language", "en")
            brief["supported_claims"] = [
                {"id": claim_id, "text": text, "evidence_ids": evidence_ids, **claim_source(provenance, language)}
                for claim_id, text, evidence_ids, provenance in cursor.fetchall()
            ]
            return brief

    def _evidence_ids_for_signals(
        self, workspace_id: str, program_id: str, signal_ids: list[str],
    ) -> set[str]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT DISTINCT support.research_evidence_id::text
                FROM signal_support AS support
                JOIN signals AS signal ON signal.id = support.signal_id
                JOIN research_evidence AS evidence ON evidence.id = support.research_evidence_id
                WHERE signal.id = ANY(%s::uuid[])
                    AND signal.workspace_id = %s AND signal.content_program_id = %s
                    AND evidence.workspace_id = signal.workspace_id
                    AND evidence.content_program_id = signal.content_program_id
                """,
                (signal_ids, workspace_id, program_id),
            )
            return {row[0] for row in cursor.fetchall()}

    def _lineage_for_brief(self, brief_id: str) -> dict[str, object]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT topic_opportunity_id::text, strategic_package_id::text, claim_ids
                FROM content_brief_versions WHERE id = %s
                """,
                (brief_id,),
            )
            opportunity_id, package_id, claim_ids = _sure_row(cursor, "the content brief")
            cursor.execute(
                "SELECT supporting_signal_ids FROM topic_opportunities WHERE id = %s",
                (opportunity_id,),
            )
            signal_ids = _sure_row(cursor, "the opportunity of the content brief")[0]
            cursor.execute(
                """
                SELECT DISTINCT research_source_id::text, research_fetch_id::text
                FROM signal_support WHERE signal_id = ANY(%s::uuid[])
                """,
                (signal_ids,),
            )
            source_ids: list[str] = []
            fetch_ids: list[str] = []
            for source_id, fetch_id in cursor.fetchall():
                if source_id not in source_ids:
                    source_ids.append(source_id)
                if fetch_id not in fetch_ids:
                    fetch_ids.append(fetch_id)
        return {
            "source_ids": source_ids,
            "fetch_ids": fetch_ids,
            "signal_ids": signal_ids,
            "opportunity_id": opportunity_id,
            "package_id": package_id,
            "claim_ids": claim_ids,
        }


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, default=str)
