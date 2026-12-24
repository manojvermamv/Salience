import asyncio
import json
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

import psycopg

from salience.observability.tracing import TraceContext


@dataclass(frozen=True)
class CanonicalRun:
    workspace_id: UUID
    content_program_id: UUID
    job_id: UUID
    workflow_run_id: str
    trace_context: TraceContext
    task_queue: str | None = None
    dry_run: bool = False  # only told by `run_for_workflow`


@dataclass(frozen=True)
class OtherVideoRun:
    """A run of the same video that has not told its end."""

    workflow_id: str
    has_begun: bool
    is_earlier: bool  # ordered before the one that asks


@dataclass(frozen=True)
class CanonicalCounts:
    checkpoint_count: int
    effect_count: int
    audit_count: int
    provenance_count: int
    dead_letter_count: int


@dataclass(frozen=True)
class CanonicalEffect:
    effect_id: str
    status: str
    external_id: str | None


@dataclass(frozen=True)
class CanonicalJobSnapshot:
    job_id: str
    state: str
    dry_run: bool
    trace_id: str
    audit_events: list[dict[str, object]]
    provenance_records: list[dict[str, object]]
    cost_entries: list[dict[str, object]]
    output_payload: dict[str, object]


@dataclass(frozen=True)
class CanonicalWorkspace:
    workspace_id: str
    slug: str
    display_name: str


@dataclass(frozen=True)
class CanonicalContentProgram:
    content_program_id: str
    workspace_id: str
    slug: str
    name: str
    niche: str


@dataclass(frozen=True)
class CanonicalSchedule:
    schedule_id: str
    workspace_id: str
    content_program_id: str
    name: str
    job_type: str
    schedule_expression: str


class CanonicalJobStore:
    """Synchronous Psycopg operations dispatched off Temporal's activity event loop."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    async def create_run(
        self,
        *,
        workflow_run_id: str,
        task_queue: str,
        idempotency_key: str,
        dry_run: bool = False,
    ) -> CanonicalRun:
        return await asyncio.to_thread(
            self._create_run, workflow_run_id, task_queue, idempotency_key, dry_run
        )

    async def create_intelligence_run(
        self,
        *,
        workflow_run_id: str,
        task_queue: str,
        workspace_id: str,
        content_program_id: str,
        niche: str,
        idempotency_key: str,
        dry_run: bool,
        video_intent: dict[str, object] | None = None,
        selected_opportunity_id: str | None = None,
    ) -> CanonicalRun:
        return await asyncio.to_thread(
            self._create_intelligence_run,
            workflow_run_id,
            task_queue,
            workspace_id,
            content_program_id,
            niche,
            idempotency_key,
            dry_run,
            video_intent,
            selected_opportunity_id,
        )

    async def create_creative_run(
        self,
        *,
        workflow_run_id: str,
        task_queue: str,
        workspace_id: str,
        content_program_id: str,
        brief_id: str,
        idempotency_key: str,
        dry_run: bool,
    ) -> CanonicalRun:
        return await asyncio.to_thread(
            self._create_creative_run,
            workflow_run_id,
            task_queue,
            workspace_id,
            content_program_id,
            brief_id,
            idempotency_key,
            dry_run,
        )

    async def create_video_run(
        self,
        *,
        workflow_run_id: str,
        task_queue: str,
        workspace_id: str,
        content_program_id: str,
        production_id: str,
        phase: str,
        revision: int | None,
        idempotency_key: str,
        dry_run: bool,
        plan_job_id: str | None = None,
    ) -> CanonicalRun:
        """The job of one run that plans or makes a video. The same key gives the same job again.

        `plan_job_id` is for "make": the job of the run whose plan somebody said yes to. A dry run pays for nothing.
        Raises KeyError for a video that is not in this program, and ValueError when the key belongs to another run.
        """
        return await asyncio.to_thread(
            self._create_video_run,
            workflow_run_id,
            task_queue,
            workspace_id,
            content_program_id,
            production_id,
            phase,
            revision,
            idempotency_key,
            dry_run,
            plan_job_id,
        )

    async def approved_plan(self, plan_job_id: str, production_id: str) -> dict[str, object] | None:
        """The plan that a finished "plan" run of this video gave, or None when that job is not such a run."""
        return await asyncio.to_thread(self._approved_plan, plan_job_id, production_id)

    async def other_video_runs(self, run: CanonicalRun, production_id: str) -> list[OtherVideoRun]:
        """The other runs of this video that have not told their end."""
        return await asyncio.to_thread(self._other_video_runs, run, production_id)

    async def begin_video_run(
        self, run: CanonicalRun, production_id: str, over: list[str]
    ) -> Literal["begun", "another", "over"]:
        """Let a run begin, unless it was ended before that, or another one of this video has begun. `over` are
        workflows that are known to have ended without a word."""
        return await asyncio.to_thread(self._begin_video_run, run, production_id, over)

    async def give_up_video_run(self, workflow_id: str) -> None:
        """See to it that a run whose workflow is not there cannot begin any more."""
        await asyncio.to_thread(self._end_video_run_as, "cancelled", workflow_id)

    async def end_lost_video_run(self, workflow_id: str) -> bool:
        """End the job of a run whose workflow is gone and never told its end, also one that was being stopped. Only
        for a caller who has made sure that no such workflow is running. False when there was none to end."""
        return await asyncio.to_thread(self._end_video_run_as, "cancelled", workflow_id, ("queued", "running", "stopping"))

    async def end_lost_run(self, workflow_id: str) -> bool:
        """End the job of a research or creative run whose workflow is gone and never told its end. Only for a caller who
        has made sure of that. False when there was none to end: it has told its end, or was booked just now."""
        return await asyncio.to_thread(self._end_lost_run, workflow_id)

    def _end_lost_run(self, workflow_id: str) -> bool:
        with self._connect() as connection:
            ended = connection.execute(
                """
                UPDATE jobs SET state = 'cancelled'
                WHERE workflow_run_id = %s AND job_type NOT IN ('video_production', 'publication')
                  AND state IN ('queued', 'running') AND output_payload IS NULL
                  AND created_at < clock_timestamp() - interval '1 minute'
                """,
                (workflow_id,),
            )
            return ended.rowcount == 1

    async def mark_video_run_ending(self, run: CanonicalRun) -> None:
        """From here on the studio's store claims nothing for this run. Its state is told once it has ended."""
        await asyncio.to_thread(self._end_video_run_as, "stopping", run.workflow_run_id)

    async def create_publication_run(
        self,
        *,
        workflow_run_id: str,
        task_queue: str,
        workspace_id: str,
        content_program_id: str,
        ready_package_id: str,
        publisher_account_id: str,
        idempotency_key: str,
    ) -> CanonicalRun:
        return await asyncio.to_thread(
            self._create_publication_run,
            workflow_run_id,
            task_queue,
            workspace_id,
            content_program_id,
            ready_package_id,
            publisher_account_id,
            idempotency_key,
        )

    async def create_scheduled_publication_run(
        self,
        *,
        workflow_run_id: str,
        task_queue: str,
        workspace_id: str,
        content_program_id: str,
        ready_package_id: str,
        publisher_account_id: str,
        idempotency_key: str,
    ) -> CanonicalRun:
        """Materialize one durable canonical job for a scheduler firing.

        Temporal schedule actions can start a workflow without an API caller
        first creating a job row.  The scheduler's immutable execution/run
        identity is therefore used as the job workflow identity, while the
        schedule-scoped idempotency key makes retries safe.
        """
        return await self.create_publication_run(
            workflow_run_id=workflow_run_id,
            task_queue=task_queue,
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            ready_package_id=ready_package_id,
            publisher_account_id=publisher_account_id,
            idempotency_key=idempotency_key,
        )

    async def checkpoint(self, run: CanonicalRun, checkpoint_name: str) -> None:
        await asyncio.to_thread(self._checkpoint, run, checkpoint_name)

    async def plan_effect(self, run: CanonicalRun, idempotency_key: str) -> None:
        await asyncio.to_thread(self._plan_effect, run, idempotency_key)

    async def begin_effect_submission(self, run: CanonicalRun, idempotency_key: str) -> bool:
        return await asyncio.to_thread(self._begin_effect_submission, run, idempotency_key)

    async def effect(self, run: CanonicalRun, idempotency_key: str) -> CanonicalEffect | None:
        return await asyncio.to_thread(self._effect, run, idempotency_key)

    async def complete_effect(
        self, run: CanonicalRun, *, idempotency_key: str, external_id: str, reconciled: bool,
        publication_effect_id: str | None = None,
    ) -> None:
        await asyncio.to_thread(
            self._complete_effect, run, idempotency_key, external_id, reconciled, publication_effect_id,
        )

    async def terminal(
        self, run: CanonicalRun, status: str, *, output: dict[str, object] | None = None
    ) -> None:
        await asyncio.to_thread(self._terminal, run, status, output)

    async def complete_with_output(
        self, run: CanonicalRun, *, status: str, output: dict[str, object]
    ) -> None:
        await asyncio.to_thread(self._complete_with_output, run, status, output)

    async def dead_letter(
        self,
        run: CanonicalRun,
        *,
        attempt: int,
        error_type: str,
        error_message: str,
    ) -> None:
        await asyncio.to_thread(
            self._dead_letter, run, attempt, error_type, error_message
        )

    async def counts(self, run: CanonicalRun) -> CanonicalCounts:
        return await asyncio.to_thread(self._counts, run)

    async def run_for_workflow(
        self, workflow_id: str, workflow_run_id: str | None = None
    ) -> CanonicalRun:
        return await asyncio.to_thread(self._run_for_workflow, workflow_id, workflow_run_id)

    async def workflow_run_id_for_job(self, job_id: str) -> str | None:
        return await asyncio.to_thread(self._workflow_run_id_for_job, job_id)

    async def content_program_id_for_job(self, job_id: str) -> str | None:
        """The program a job was for, read from its own row; None when the row names no program.

        Raises KeyError for an unknown job.
        """
        return await asyncio.to_thread(self._content_program_id_for_job, job_id)

    async def effect_was_reconciled(
        self, run: CanonicalRun, idempotency_key: str
    ) -> bool:
        return await asyncio.to_thread(
            self._effect_was_reconciled, run, idempotency_key
        )

    async def job_snapshot(self, job_id: str) -> CanonicalJobSnapshot | None:
        return await asyncio.to_thread(self._job_snapshot, job_id)

    async def job_by_idempotency_key(
        self, idempotency_key: str
    ) -> CanonicalJobSnapshot | None:
        return await asyncio.to_thread(self._job_by_idempotency_key, idempotency_key)

    async def create_workspace(
        self, *, slug: str, display_name: str
    ) -> CanonicalWorkspace:
        return await asyncio.to_thread(self._create_workspace, slug, display_name)

    async def create_content_program(
        self, *, workspace_id: str, slug: str, name: str, niche: str
    ) -> CanonicalContentProgram:
        return await asyncio.to_thread(
            self._create_content_program, workspace_id, slug, name, niche
        )

    async def create_schedule(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        name: str,
        schedule_expression: str,
        job_type: str,
        payload: dict[str, object],
    ) -> CanonicalSchedule:
        return await asyncio.to_thread(
            self._create_schedule,
            workspace_id,
            content_program_id,
            name,
            schedule_expression,
            job_type,
            payload,
        )

    async def publication_schedule_matches(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        name: str,
        schedule_expression: str,
        payload: dict[str, object],
    ) -> bool | None:
        return await asyncio.to_thread(
            self._publication_schedule_matches,
            workspace_id,
            content_program_id,
            name,
            schedule_expression,
            payload,
        )

    def _connect(self) -> psycopg.Connection:
        dsn = self._database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        return psycopg.connect(dsn)

    def _create_run(
        self,
        workflow_run_id: str,
        task_queue: str,
        idempotency_key: str,
        dry_run: bool,
    ) -> CanonicalRun:
        workspace_id, content_program_id, job_id = uuid4(), uuid4(), uuid4()
        trace_context = TraceContext.new_root()
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO workspaces (id, slug, display_name) VALUES (%s, %s, %s)",
                (workspace_id, f"restart-workspace-{workspace_id}", "Restart reconciliation contract"),
            )
            cursor.execute(
                """
                INSERT INTO content_programs (id, workspace_id, slug, name, niche)
                VALUES (%s, %s, 'durable-dummy', 'Durable dummy', 'test fixture')
                """,
                (content_program_id, workspace_id),
            )
            cursor.execute(
                """
                INSERT INTO jobs (
                    id, workspace_id, content_program_id, job_type, state, workflow_run_id,
                    task_queue, idempotency_key, input_payload, retry_policy, trace_id, span_id, dry_run
                ) VALUES (
                    %s, %s, %s, 'durable_dummy', 'running', %s,
                    %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s
                )
                """,
                (
                    job_id,
                    workspace_id,
                    content_program_id,
                    workflow_run_id,
                    task_queue,
                    idempotency_key,
                    json.dumps({"idempotency_key": idempotency_key}),
                    json.dumps({"maximum_attempts": 3}),
                    trace_context.trace_id,
                    trace_context.span_id,
                    dry_run,
                ),
            )
            self._insert_audit(
                cursor, workspace_id, job_id, workflow_run_id, trace_context, "job.started",
                "allowed", {"task_queue": task_queue}
            )
        return CanonicalRun(
            workspace_id, content_program_id, job_id, workflow_run_id, trace_context
        )

    def _create_intelligence_run(
        self,
        workflow_run_id: str,
        task_queue: str,
        workspace_id: str,
        content_program_id: str,
        niche: str,
        idempotency_key: str,
        dry_run: bool,
        video_intent: dict[str, object] | None,
        selected_opportunity_id: str | None,
    ) -> CanonicalRun:
        input_payload = {"niche": niche, "contract_version": "IntelligenceRunRequest@v1"}
        if video_intent is not None:
            input_payload["video_intent"] = video_intent
        if selected_opportunity_id is not None:
            input_payload["selected_opportunity_id"] = selected_opportunity_id
        trace_context = TraceContext.new_root()
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id FROM content_programs
                WHERE id = %s AND workspace_id = %s
                """,
                (content_program_id, workspace_id),
            )
            if cursor.fetchone() is None:
                raise KeyError("content program does not belong to workspace")
            cursor.execute(
                """
                INSERT INTO jobs (
                    workspace_id, content_program_id, job_type, state, workflow_run_id,
                    task_queue, idempotency_key, input_payload, retry_policy, trace_id, span_id,
                    dry_run, started_at
                ) VALUES (
                    %s, %s, 'intelligence_research', 'running', %s,
                    %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, CURRENT_TIMESTAMP
                )
                ON CONFLICT (workspace_id, idempotency_key) DO NOTHING
                RETURNING id, trace_id, span_id
                """,
                (
                    workspace_id,
                    content_program_id,
                    workflow_run_id,
                    task_queue,
                    idempotency_key,
                    json.dumps(input_payload),
                    json.dumps({"maximum_attempts": 3, "initial_backoff_ms": 100}),
                    trace_context.trace_id,
                    trace_context.span_id,
                    dry_run,
                ),
            )
            inserted = cursor.fetchone()
            if inserted is None:
                cursor.execute(
                    """
                    SELECT id, workflow_run_id, trace_id, span_id, content_program_id, job_type, input_payload, task_queue
                    FROM jobs
                    WHERE workspace_id = %s AND idempotency_key = %s
                    """,
                    (workspace_id, idempotency_key),
                )
                job_id, existing_workflow_id, trace_id, span_id, existing_program, job_type, stored_input, existing_queue = cursor.fetchone()
                if (
                    existing_program != UUID(content_program_id)
                    or job_type != "intelligence_research"
                    or stored_input != input_payload
                ):
                    raise ValueError("idempotency key already binds a different intelligence request")
                return CanonicalRun(
                    workspace_id=UUID(workspace_id),
                    content_program_id=UUID(content_program_id),
                    job_id=job_id,
                    workflow_run_id=existing_workflow_id,
                    task_queue=existing_queue,
                    trace_context=TraceContext(trace_id=trace_id, span_id=span_id),
                )
            job_id, trace_id, span_id = inserted
            run = CanonicalRun(
                workspace_id=UUID(workspace_id),
                content_program_id=UUID(content_program_id),
                job_id=job_id,
                workflow_run_id=workflow_run_id,
                task_queue=task_queue,
                trace_context=TraceContext(trace_id=trace_id, span_id=span_id),
            )
            self._insert_audit(
                cursor,
                run.workspace_id,
                run.job_id,
                run.workflow_run_id,
                run.trace_context,
                "intelligence_run.started",
                "allowed",
                {"task_queue": task_queue, "dry_run": dry_run},
            )
        return run

    def _create_creative_run(
        self,
        workflow_run_id: str,
        task_queue: str,
        workspace_id: str,
        content_program_id: str,
        brief_id: str,
        idempotency_key: str,
        dry_run: bool,
    ) -> CanonicalRun:
        trace_context = TraceContext.new_root()
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id
                FROM content_brief_versions
                WHERE id = %s AND workspace_id = %s AND content_program_id = %s
                """,
                (brief_id, workspace_id, content_program_id),
            )
            if cursor.fetchone() is None:
                raise KeyError("content brief is outside the requested workspace/program")
            cursor.execute(
                """
                INSERT INTO jobs (
                    workspace_id, content_program_id, job_type, state, workflow_run_id,
                    task_queue, idempotency_key, input_payload, retry_policy, trace_id, span_id,
                    dry_run, started_at
                ) VALUES (
                    %s, %s, 'creative_production', 'running', %s,
                    %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, CURRENT_TIMESTAMP
                )
                ON CONFLICT (workspace_id, idempotency_key) DO NOTHING
                RETURNING id, trace_id, span_id
                """,
                (
                    workspace_id,
                    content_program_id,
                    workflow_run_id,
                    task_queue,
                    idempotency_key,
                    json.dumps(
                        {
                            "brief_id": brief_id,
                            "contract_version": "CreativeProductionRequest@v1",
                        }
                    ),
                    json.dumps({"maximum_attempts": 3, "initial_backoff_ms": 100}),
                    trace_context.trace_id,
                    trace_context.span_id,
                    dry_run,
                ),
            )
            inserted = cursor.fetchone()
            if inserted is None:
                cursor.execute(
                    """
                    SELECT id, workflow_run_id, trace_id, span_id, content_program_id, job_type, input_payload, dry_run, task_queue
                    FROM jobs
                    WHERE workspace_id = %s AND idempotency_key = %s
                    """,
                    (workspace_id, idempotency_key),
                )
                job_id, existing_workflow_id, trace_id, span_id, existing_program, job_type, stored_input, existing_dry_run, existing_queue = cursor.fetchone()
                if (
                    existing_program != UUID(content_program_id)
                    or job_type != "creative_production"
                    or stored_input.get("brief_id") != brief_id
                    or existing_dry_run != dry_run
                ):
                    raise ValueError("idempotency key already binds a different creative request")
                return CanonicalRun(
                    workspace_id=UUID(workspace_id),
                    content_program_id=UUID(content_program_id),
                    job_id=job_id,
                    workflow_run_id=existing_workflow_id,
                    task_queue=existing_queue,
                    trace_context=TraceContext(trace_id=trace_id, span_id=span_id),
                )
            job_id, trace_id, span_id = inserted
            run = CanonicalRun(
                workspace_id=UUID(workspace_id),
                content_program_id=UUID(content_program_id),
                job_id=job_id,
                workflow_run_id=workflow_run_id,
                task_queue=task_queue,
                trace_context=TraceContext(trace_id=trace_id, span_id=span_id),
            )
            self._insert_audit(
                cursor,
                run.workspace_id,
                run.job_id,
                run.workflow_run_id,
                run.trace_context,
                "creative_run.started",
                "allowed",
                {"task_queue": task_queue, "dry_run": dry_run, "brief_id": brief_id},
            )
        return run

    def _create_video_run(
        self,
        workflow_run_id: str,
        task_queue: str,
        workspace_id: str,
        content_program_id: str,
        production_id: str,
        phase: str,
        revision: int | None,
        idempotency_key: str,
        dry_run: bool,
        plan_job_id: str | None,
    ) -> CanonicalRun:
        input_payload = {
            "contract_version": "VideoRunRequest@v1",
            "production_id": production_id,
            "phase": phase,
            "revision": revision,
            "plan_job_id": plan_job_id,
        }
        trace_context = TraceContext.new_root()
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM base_productions WHERE id = %s AND workspace_id = %s AND content_program_id = %s",
                (production_id, workspace_id, content_program_id),
            )
            if cursor.fetchone() is None:
                raise KeyError("video is outside the requested workspace/program")
            cursor.execute(
                """
                INSERT INTO jobs (
                    workspace_id, content_program_id, job_type, state, workflow_run_id,
                    task_queue, idempotency_key, input_payload, retry_policy, trace_id, span_id,
                    dry_run, started_at
                ) VALUES (
                    %s, %s, 'video_production', 'queued', %s,
                    %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, CURRENT_TIMESTAMP
                )
                ON CONFLICT (workspace_id, idempotency_key) DO NOTHING
                RETURNING id
                """,
                (
                    workspace_id,
                    content_program_id,
                    workflow_run_id,
                    task_queue,
                    idempotency_key,
                    json.dumps(input_payload),
                    json.dumps({"maximum_attempts": 5, "initial_backoff_ms": 2000}),
                    trace_context.trace_id,
                    trace_context.span_id,
                    dry_run,
                ),
            )
            inserted = cursor.fetchone()
            if inserted is None:
                cursor.execute(
                    """
                    SELECT id, workflow_run_id, trace_id, span_id, content_program_id, job_type, input_payload,
                           dry_run, task_queue
                    FROM jobs
                    WHERE workspace_id = %s AND idempotency_key = %s
                    """,
                    (workspace_id, idempotency_key),
                )
                (
                    job_id, existing_workflow_id, trace_id, span_id, existing_program, job_type, stored_input,
                    existing_dry_run, existing_queue,
                ) = cursor.fetchone()
                if (existing_program, job_type, stored_input, existing_dry_run) != (
                    UUID(content_program_id), "video_production", input_payload, dry_run,
                ):
                    raise ValueError("idempotency key already binds a different video request")
                return CanonicalRun(
                    workspace_id=UUID(workspace_id),
                    content_program_id=UUID(content_program_id),
                    job_id=job_id,
                    workflow_run_id=existing_workflow_id,
                    task_queue=existing_queue,
                    trace_context=TraceContext(trace_id=trace_id, span_id=span_id),
                )
            run = CanonicalRun(
                workspace_id=UUID(workspace_id),
                content_program_id=UUID(content_program_id),
                job_id=inserted[0],
                workflow_run_id=workflow_run_id,
                task_queue=task_queue,
                trace_context=trace_context,
            )
            self._insert_audit(
                cursor,
                run.workspace_id,
                run.job_id,
                run.workflow_run_id,
                run.trace_context,
                "video_run.started",
                "allowed",
                {"task_queue": task_queue, "dry_run": dry_run, "production_id": production_id, "phase": phase},
            )
        return run

    def _approved_plan(self, plan_job_id: str, production_id: str) -> dict[str, object] | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT output_payload->'plan' FROM jobs
                WHERE id::text = %s AND job_type = 'video_production' AND state = 'succeeded'
                  AND input_payload->>'production_id' = %s AND input_payload->>'phase' = 'plan'
                """,
                (plan_job_id, production_id),
            )
            row = cursor.fetchone()
            return row[0] if row is not None and isinstance(row[0], dict) else None

    def _other_video_runs(self, run: CanonicalRun, production_id: str) -> list[OtherVideoRun]:
        with self._connect() as connection, connection.cursor() as cursor:
            # One that is not queued may have begun, also when somebody marked it as cancelled since.
            cursor.execute(
                """
                SELECT workflow_run_id, state <> 'queued',
                       (created_at, id) < (SELECT created_at, id FROM jobs WHERE id = %s)
                FROM jobs
                WHERE job_type = 'video_production' AND workspace_id = %s AND input_payload->>'production_id' = %s
                  AND output_payload IS NULL AND id <> %s
                ORDER BY created_at DESC LIMIT 50
                """,
                (run.job_id, run.workspace_id, production_id, run.job_id),
            )
            return [OtherVideoRun(str(name), bool(begun), bool(earlier)) for name, begun, earlier in cursor.fetchall()]

    def _begin_video_run(
        self, run: CanonicalRun, production_id: str, over: list[str]
    ) -> Literal["begun", "another", "over"]:
        with self._connect() as connection, connection.cursor() as cursor:
            # One at a time for each video, so that of two that begin at once the second sees the first.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"video-run:{production_id}",))
            cursor.execute(
                """
                SELECT 1 FROM jobs
                WHERE job_type = 'video_production' AND workspace_id = %s AND input_payload->>'production_id' = %s
                  AND state IN ('running', 'stopping') AND output_payload IS NULL AND id <> %s
                  AND workflow_run_id <> ALL(%s)
                LIMIT 1
                """,
                (run.workspace_id, production_id, run.job_id, over),
            )
            if cursor.fetchone() is not None:
                return "another"
            cursor.execute(
                "UPDATE jobs SET state = 'running' WHERE id = %s AND state IN ('queued', 'running') RETURNING id",
                (run.job_id,),
            )
            return "over" if cursor.fetchone() is None else "begun"

    def _end_video_run_as(
        self, state: str, workflow_id: str, among: tuple[str, ...] = ("queued", "running")
    ) -> bool:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE jobs SET state = %s
                WHERE workflow_run_id = %s AND job_type = 'video_production' AND state = ANY(%s)
                  AND output_payload IS NULL
                """,
                (state, workflow_id, list(among)),
            )
            return cursor.rowcount == 1

    def _create_publication_run(
        self,
        workflow_run_id: str,
        task_queue: str,
        workspace_id: str,
        content_program_id: str,
        ready_package_id: str,
        publisher_account_id: str,
        idempotency_key: str,
    ) -> CanonicalRun:
        trace_context = TraceContext.new_root()
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT ready.id
                FROM ready_to_publish_packages ready
                JOIN publisher_accounts account ON account.id = %s
                WHERE ready.id = %s
                  AND ready.workspace_id = %s
                  AND ready.content_program_id = %s
                  AND ready.approval_state = 'approved'
                  AND account.workspace_id = ready.workspace_id
                  AND account.status = 'active'
                """,
                (publisher_account_id, ready_package_id, workspace_id, content_program_id),
            )
            if cursor.fetchone() is None:
                raise KeyError("ready package and publisher account are not publishable together")
            cursor.execute(
                """
                INSERT INTO jobs (
                    workspace_id, content_program_id, job_type, state, workflow_run_id,
                    task_queue, idempotency_key, input_payload, retry_policy, trace_id, span_id,
                    dry_run, started_at
                ) VALUES (
                    %s, %s, 'governed_publication', 'running', %s,
                    %s, %s, %s::jsonb, %s::jsonb, %s, %s, FALSE, CURRENT_TIMESTAMP
                )
                ON CONFLICT (workspace_id, idempotency_key) DO NOTHING
                RETURNING id, trace_id, span_id
                """,
                (
                    workspace_id,
                    content_program_id,
                    workflow_run_id,
                    task_queue,
                    idempotency_key,
                    json.dumps(
                        {
                            "ready_package_id": ready_package_id,
                            "publisher_account_id": publisher_account_id,
                            "contract_version": "PublicationWorkflowRequest@v1",
                        }
                    ),
                    json.dumps({"maximum_attempts": 3, "initial_backoff_ms": 100}),
                    trace_context.trace_id,
                    trace_context.span_id,
                ),
            )
            inserted = cursor.fetchone()
            if inserted is None:
                cursor.execute(
                    """
                    SELECT id, workflow_run_id, trace_id, span_id
                    FROM jobs
                    WHERE workspace_id = %s AND idempotency_key = %s
                    """,
                    (workspace_id, idempotency_key),
                )
                job_id, existing_workflow_id, trace_id, span_id = cursor.fetchone()
                return CanonicalRun(
                    workspace_id=UUID(workspace_id),
                    content_program_id=UUID(content_program_id),
                    job_id=job_id,
                    workflow_run_id=existing_workflow_id,
                    trace_context=TraceContext(trace_id=trace_id, span_id=span_id),
                )
            job_id, trace_id, span_id = inserted
            run = CanonicalRun(
                workspace_id=UUID(workspace_id),
                content_program_id=UUID(content_program_id),
                job_id=job_id,
                workflow_run_id=workflow_run_id,
                trace_context=TraceContext(trace_id=trace_id, span_id=span_id),
            )
            self._insert_audit(
                cursor,
                run.workspace_id,
                run.job_id,
                run.workflow_run_id,
                run.trace_context,
                "publication_run.started",
                "allowed",
                {
                    "task_queue": task_queue,
                    "ready_package_id": ready_package_id,
                    "publisher_account_id": publisher_account_id,
                },
            )
        return run

    def _checkpoint(self, run: CanonicalRun, checkpoint_name: str) -> None:
        with self._connect() as connection, connection.cursor() as cursor:
            self._write_checkpoint(cursor, run, checkpoint_name)
            if checkpoint_name == "after_external_effect":
                self._update_terminal(cursor, run, "succeeded")

    @classmethod
    def _write_checkpoint(cls, cursor, run: CanonicalRun, checkpoint_name: str) -> None:
        cursor.execute(
            """
            INSERT INTO job_checkpoints (
                job_id, sequence_no, state, checkpoint_payload, trace_id, span_id
            ) SELECT %s, COALESCE(MAX(sequence_no), 0) + 1, %s, %s::jsonb, %s, %s
              FROM job_checkpoints WHERE job_id = %s
            """,
            (
                run.job_id,
                checkpoint_name,
                json.dumps({"checkpoint": checkpoint_name}),
                run.trace_context.trace_id,
                run.trace_context.span_id,
                run.job_id,
            ),
        )
        cls._insert_audit(
            cursor, run.workspace_id, run.job_id, run.workflow_run_id, run.trace_context,
            "job.checkpointed", "allowed", {"checkpoint": checkpoint_name}
        )

    def _plan_effect(self, run: CanonicalRun, idempotency_key: str) -> None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO external_effects (
                    workspace_id, job_id, effect_type, effect_classification, idempotency_key,
                    status, request_fingerprint, reconciliation_state
                ) VALUES (%s, %s, 'mock.write', 'write', %s, 'planned', %s, %s::jsonb)
                ON CONFLICT (workspace_id, idempotency_key) DO NOTHING
                """,
                (run.workspace_id, run.job_id, idempotency_key, idempotency_key, json.dumps({"state": "planned"})),
            )

    def _complete_effect(
        self, run: CanonicalRun, idempotency_key: str, external_id: str, reconciled: bool,
        publication_effect_id: str | None,
    ) -> None:
        with self._connect() as connection, connection.cursor() as cursor:
            self.complete_effect_in_transaction(
                cursor, run, idempotency_key, external_id, reconciled, publication_effect_id,
            )

    @classmethod
    def complete_effect_in_transaction(
        cls, cursor: psycopg.Cursor, run: CanonicalRun, idempotency_key: str,
        external_id: str, reconciled: bool, publication_effect_id: str | None,
    ) -> None:
        if publication_effect_id is None:
            cls._write_effect_completion(cursor, run, idempotency_key, external_id, reconciled)
            return

        cursor.execute(
            """
            SELECT status, provider_reference FROM external_effects
            WHERE id = %s AND workspace_id = %s AND job_id = %s AND idempotency_key = %s
            FOR UPDATE
            """,
            (publication_effect_id, run.workspace_id, run.job_id, idempotency_key),
        )
        effect = cursor.fetchone()
        if effect is None or effect[0] not in {"submitting", "unknown", "accepted", "completed"}:
            raise PermissionError("original submitted publication effect required")
        status, provider_reference = effect
        if provider_reference is not None and provider_reference != external_id:
            raise PermissionError("original publication receipt conflicts with the effect")
        if status == "completed" and provider_reference is None:
            raise PermissionError("completed publication effect lacks its original receipt")
        # Match the publication repository's lock order. The dispatch query
        # can acquire both rows at once, so retry if it already owns the job.
        cursor.execute(
            """
            SELECT id FROM jobs WHERE id = %s AND workflow_run_id = %s
              AND state IN ('queued', 'running')
            FOR NO KEY UPDATE NOWAIT
            """,
            (run.job_id, run.workflow_run_id),
        )
        if cursor.fetchone() is None:
            raise PermissionError("original active publication workflow run required")
        if status != "completed":
            cls._write_effect_completion(
                cursor, run, idempotency_key, external_id, reconciled,
                effect_id=publication_effect_id,
            )
        cursor.execute(
            "SELECT 1 FROM job_checkpoints WHERE job_id = %s AND state = 'publication.accepted' LIMIT 1",
            (run.job_id,),
        )
        if cursor.fetchone() is None:
            cls._write_checkpoint(cursor, run, "publication.accepted")

    @classmethod
    def _write_effect_completion(
        cls, cursor, run: CanonicalRun, idempotency_key: str, external_id: str, reconciled: bool,
        *, effect_id: str | None = None,
    ) -> None:
        cursor.execute(
            """
            UPDATE external_effects
            SET status = 'completed', provider_name = 'mock', provider_reference = %s,
                reconciliation_state = %s::jsonb, effect_result = %s::jsonb,
                completed_at = CURRENT_TIMESTAMP
            WHERE workspace_id = %s AND idempotency_key = %s
              AND (%s::uuid IS NULL OR id = %s)
            """,
            (
                external_id,
                json.dumps({"reconciled": reconciled}),
                json.dumps({"external_id": external_id}),
                run.workspace_id,
                idempotency_key,
                effect_id,
                effect_id,
            ),
        )
        cls._insert_audit(
            cursor, run.workspace_id, run.job_id, run.workflow_run_id, run.trace_context,
            "external_effect.reconciled" if reconciled else "external_effect.completed",
            "allowed", {"external_id": external_id, "reconciled": reconciled},
        )
        cursor.execute(
            """
            INSERT INTO provenance_records (
                workspace_id, job_id, origin_type, source_uri, source_hash,
                verification_status, c2pa_manifest, lineage, trace_id, span_id
            ) VALUES (%s, %s, 'mock_provider', %s, %s, 'verified', '{}'::jsonb, %s::jsonb, %s, %s)
            """,
            (
                run.workspace_id, run.job_id, f"mock://external-effects/{external_id}",
                external_id, json.dumps({"idempotency_key": idempotency_key}),
                run.trace_context.trace_id, run.trace_context.span_id,
            ),
        )

    def _begin_effect_submission(self, run: CanonicalRun, idempotency_key: str) -> bool:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE external_effects
                SET status = 'submitting', attempted_at = CURRENT_TIMESTAMP,
                    reconciliation_state = %s::jsonb, updated_at = CURRENT_TIMESTAMP
                WHERE workspace_id = %s AND idempotency_key = %s AND status = 'planned'
                RETURNING id
                """,
                (json.dumps({"state": "submitting"}), run.workspace_id, idempotency_key),
            )
            return cursor.fetchone() is not None

    def _effect(self, run: CanonicalRun, idempotency_key: str) -> CanonicalEffect | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id::text, status, provider_reference
                FROM external_effects
                WHERE workspace_id = %s AND idempotency_key = %s
                """,
                (run.workspace_id, idempotency_key),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return CanonicalEffect(effect_id=row[0], status=row[1], external_id=row[2])

    def _terminal(
        self, run: CanonicalRun, status: str, output: dict[str, object] | None = None
    ) -> None:
        with self._connect() as connection, connection.cursor() as cursor:
            self._update_terminal(cursor, run, status, output)
            self._insert_audit(
                cursor,
                run.workspace_id,
                run.job_id,
                run.workflow_run_id,
                run.trace_context,
                f"job.{status}",
                "denied" if status == "denied" else "completed",
                {"status": status},
            )

    def _complete_with_output(
        self, run: CanonicalRun, status: str, output: dict[str, object]
    ) -> None:
        with self._connect() as connection, connection.cursor() as cursor:
            self.complete_with_output_in_transaction(cursor, run, status, output)

    @classmethod
    def complete_with_output_in_transaction(
        cls, cursor: psycopg.Cursor, run: CanonicalRun, status: str, output: dict[str, object],
    ) -> None:
        cursor.execute(
            """
            UPDATE jobs
            SET state = %s, output_payload = %s::jsonb, finished_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (status, json.dumps(output), run.job_id),
        )
        cls._insert_audit(
            cursor,
            run.workspace_id,
            run.job_id,
            run.workflow_run_id,
            run.trace_context,
            f"intelligence_run.{status}",
            "completed" if status == "succeeded" else "failed",
            output,
        )

    def _dead_letter(
        self,
        run: CanonicalRun,
        attempt: int,
        error_type: str,
        error_message: str,
    ) -> None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO job_dead_letters (
                    job_id, attempt, error_type, error_message, retryable, failed_at
                ) VALUES (%s, %s, %s, %s, FALSE, CURRENT_TIMESTAMP)
                ON CONFLICT (job_id, attempt) DO NOTHING
                """,
                (run.job_id, attempt, error_type, error_message),
            )
            cursor.execute(
                "UPDATE jobs SET attempt = %s WHERE id = %s",
                (attempt, run.job_id),
            )
            self._update_terminal(cursor, run, "dead_lettered")
            self._insert_audit(
                cursor,
                run.workspace_id,
                run.job_id,
                run.workflow_run_id,
                run.trace_context,
                "job.dead_lettered",
                "failed",
                {"attempt": attempt, "error_type": error_type},
            )

    @staticmethod
    def _update_terminal(
        cursor: psycopg.Cursor,
        run: CanonicalRun,
        status: str,
        output: dict[str, object] | None = None,
    ) -> None:
        cursor.execute(
            """
            UPDATE jobs
            SET state = %s, finished_at = CURRENT_TIMESTAMP,
                output_payload = COALESCE(%s::jsonb, output_payload)
            WHERE id = %s
            """,
            (status, json.dumps(output) if output is not None else None, run.job_id),
        )

    def _counts(self, run: CanonicalRun) -> CanonicalCounts:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM job_checkpoints WHERE job_id = %s),
                    (SELECT COUNT(*) FROM external_effects WHERE job_id = %s),
                    (SELECT COUNT(*) FROM audit_events WHERE job_id = %s),
                    (SELECT COUNT(*) FROM provenance_records WHERE job_id = %s),
                    (SELECT COUNT(*) FROM job_dead_letters WHERE job_id = %s)
                """,
                (run.job_id, run.job_id, run.job_id, run.job_id, run.job_id),
            )
            return CanonicalCounts(*cursor.fetchone())

    def _run_for_workflow(
        self, workflow_id: str, workflow_run_id: str | None = None
    ) -> CanonicalRun:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT workspace_id, content_program_id, id, workflow_run_id, trace_id, span_id, dry_run
                FROM jobs
                WHERE workflow_run_id = %s OR workflow_run_id = %s
                ORDER BY CASE WHEN workflow_run_id = %s THEN 0 ELSE 1 END
                LIMIT 1
                """,
                (workflow_run_id or workflow_id, workflow_id, workflow_run_id or workflow_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(f"canonical job not found for workflow {workflow_id}")
            workspace_id, content_program_id, job_id, run_id, trace_id, span_id, dry_run = row
            return CanonicalRun(
                workspace_id=workspace_id,
                content_program_id=content_program_id,
                job_id=job_id,
                workflow_run_id=run_id,
                trace_context=TraceContext(trace_id=trace_id, span_id=span_id),
                dry_run=dry_run,
            )

    def _workflow_run_id_for_job(self, job_id: str) -> str | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT workflow_run_id FROM jobs WHERE id = %s", (job_id,))
            row = cursor.fetchone()
            return row[0] if row is not None else None

    def _content_program_id_for_job(self, job_id: str) -> str | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SELECT content_program_id::text FROM jobs WHERE id = %s", (job_id,))
            row = cursor.fetchone()
            if row is None:
                raise KeyError(job_id)
            return row[0]

    def _effect_was_reconciled(self, run: CanonicalRun, idempotency_key: str) -> bool:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT reconciliation_state ->> 'reconciled'
                FROM external_effects
                WHERE workspace_id = %s AND idempotency_key = %s
                """,
                (run.workspace_id, idempotency_key),
            )
            row = cursor.fetchone()
            return row is not None and row[0] == "true"

    def _job_snapshot(self, job_id: str) -> CanonicalJobSnapshot | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT state, dry_run, trace_id, COALESCE(output_payload, '{}'::jsonb) FROM jobs WHERE id = %s",
                (job_id,),
            )
            job = cursor.fetchone()
            if job is None:
                return None
            state, dry_run, trace_id, output_payload = job
            cursor.execute(
                """
                SELECT action, outcome, details
                FROM audit_events WHERE job_id = %s ORDER BY sequence_no
                """,
                (job_id,),
            )
            audit_events = [
                {"action": action, "outcome": outcome, "details": details}
                for action, outcome, details in cursor.fetchall()
            ]
            cursor.execute(
                """
                SELECT origin_type, source_uri, verification_status, lineage
                FROM provenance_records WHERE job_id = %s ORDER BY created_at
                """,
                (job_id,),
            )
            provenance_records = [
                {
                    "origin_type": origin_type,
                    "source_uri": source_uri,
                    "verification_status": verification_status,
                    "lineage": lineage,
                }
                for origin_type, source_uri, verification_status, lineage in cursor.fetchall()
            ]
            cursor.execute(
                """
                SELECT estimated_amount, actual_amount, currency, usage
                FROM cost_ledger_entries WHERE job_id = %s ORDER BY recorded_at
                """,
                (job_id,),
            )
            cost_entries = [
                {
                    "estimated_amount": str(estimated_amount),
                    "actual_amount": str(actual_amount) if actual_amount is not None else None,
                    "currency": currency,
                    "usage": usage,
                }
                for estimated_amount, actual_amount, currency, usage in cursor.fetchall()
            ]
            return CanonicalJobSnapshot(
                job_id=job_id,
                state=state,
                dry_run=dry_run,
                trace_id=trace_id,
                audit_events=audit_events,
                provenance_records=provenance_records,
                cost_entries=cost_entries,
                output_payload=output_payload,
            )

    def _job_by_idempotency_key(
        self, idempotency_key: str
    ) -> CanonicalJobSnapshot | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id::text FROM jobs
                WHERE idempotency_key = %s
                ORDER BY created_at DESC LIMIT 1
                """,
                (idempotency_key,),
            )
            row = cursor.fetchone()
        return self._job_snapshot(row[0]) if row is not None else None

    def _create_workspace(self, slug: str, display_name: str) -> CanonicalWorkspace:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO workspaces (slug, display_name)
                VALUES (%s, %s)
                ON CONFLICT (slug) DO UPDATE SET display_name = EXCLUDED.display_name
                RETURNING id::text, slug, display_name
                """,
                (slug, display_name),
            )
            workspace_id, persisted_slug, persisted_display_name = cursor.fetchone()
        return CanonicalWorkspace(workspace_id, persisted_slug, persisted_display_name)

    def _create_content_program(
        self, workspace_id: str, slug: str, name: str, niche: str
    ) -> CanonicalContentProgram:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO content_programs (workspace_id, slug, name, niche)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (workspace_id, slug)
                DO UPDATE SET name = EXCLUDED.name, niche = EXCLUDED.niche
                RETURNING id::text, workspace_id::text, slug, name, niche
                """,
                (workspace_id, slug, name, niche),
            )
            program_id, persisted_workspace_id, persisted_slug, persisted_name, persisted_niche = (
                cursor.fetchone()
            )
        return CanonicalContentProgram(
            program_id,
            persisted_workspace_id,
            persisted_slug,
            persisted_name,
            persisted_niche,
        )

    def _create_schedule(
        self,
        workspace_id: str,
        content_program_id: str,
        name: str,
        schedule_expression: str,
        job_type: str,
        payload: dict[str, object],
    ) -> CanonicalSchedule:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO job_schedules (
                    workspace_id, content_program_id, name, schedule_expression, job_type, payload
                ) VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (workspace_id, name)
                DO UPDATE SET
                    content_program_id = EXCLUDED.content_program_id,
                    schedule_expression = EXCLUDED.schedule_expression,
                    job_type = EXCLUDED.job_type,
                    payload = EXCLUDED.payload,
                    updated_at = CURRENT_TIMESTAMP
                RETURNING id::text, workspace_id::text, content_program_id::text, name,
                          job_type, schedule_expression
                """,
                (
                    workspace_id,
                    content_program_id,
                    name,
                    schedule_expression,
                    job_type,
                    json.dumps(payload),
                ),
            )
            return CanonicalSchedule(*cursor.fetchone())

    def _publication_schedule_matches(
        self,
        workspace_id: str,
        content_program_id: str,
        name: str,
        schedule_expression: str,
        payload: dict[str, object],
    ) -> bool | None:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT content_program_id::text, job_type, schedule_expression, payload
                FROM job_schedules
                WHERE workspace_id = %s AND name = %s
                """,
                (workspace_id, name),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            existing_program, existing_type, existing_expression, existing_payload = row
            return (
                existing_program == content_program_id
                and existing_type == "governed_publication"
                and existing_expression == schedule_expression
                and existing_payload == payload
            )

    @staticmethod
    def _insert_audit(
        cursor: psycopg.Cursor,
        workspace_id: UUID,
        job_id: UUID,
        run_id: str,
        trace_context: TraceContext,
        action: str,
        outcome: str,
        details: dict[str, object],
    ) -> None:
        cursor.execute(
            "SELECT COALESCE(MAX(sequence_no), 0) + 1 FROM audit_events WHERE run_id = %s",
            (run_id,),
        )
        sequence_no = cursor.fetchone()[0]
        cursor.execute(
            """
            INSERT INTO audit_events (
                workspace_id, job_id, run_id, sequence_no, actor_kind, action,
                resource_type, resource_id, outcome, trace_id, span_id, details
            ) VALUES (
                %s, %s, %s, %s, 'system', %s,
                'job', %s, %s, %s, %s, %s::jsonb
            )
            """,
            (
                workspace_id,
                job_id,
                run_id,
                sequence_no,
                action,
                str(job_id),
                outcome,
                trace_context.trace_id,
                trace_context.span_id,
                json.dumps(details),
            ),
        )
